"""换版本、退回去（H3.1，D244 ④）在 javmem 这边的三样：对调“账本这一摊”、记一笔现在是哪一套、巡检盯着。

正式库专用的那一层（切代码、换设置、起备份、调 `javmem rebuild`、出卡）在仓库 `ops/` 的 `release.py`，只在私有库。
做法全文在设计目录 `子会话\\报告\\换版本和退回去-做法.md`：新的一套用 `javmem rebuild` 在旁边建好，换的那一下对调进来；
退回去就是“换到上一套”，照旧版本再建一回，不在旧账本上打补丁。

**`javmem release swap --with 建好的 --park 放换下来的 --snapshot 快照 [--record 一笔.json] [--wait 秒] [--json 文件]`**

1. **核：** `--with` 是 `javmem rebuild` 建完了的（`rebuild/state.json` 的 `finished`，快照清单的 sha256 跟 `--snapshot`
   那一份一样）；`--park` 是新的、空的；它们和现在的数据目录、快照谁也不在谁里面，都不是链接、联接。
2. **拿锁：** 现在的数据目录的一轮的锁、收件、写账、L3 结果库、两个库的主图同步，`--wait` 秒内拿不全退出码 3，什么都不动。
3. **核拍快照以后没变：** 两个库的账本里包登记、撤回记录、待确认、冻结标记算一个指纹（`ledger_digest`，只读），和快照里
   那两本比。不一样（拍快照以后又收了包、定了事、撤回了）退出码 1，什么都不动：重新拍快照、重建再换。
4. **对调：** 账本这一摊（`SWAP_ENTRIES`）现在的挪进 `--park`，`--with` 里的挪进来。日志（`logs/`：token 账、问答日志、
   按时跑的状态）、收件目录、`failed/` 不动，一直接着记。结果库的锁文件在 `l3/` 里，挪以前先放它（一轮、收件、写账的锁
   还拿着）。挪不动的（查询进程正开着账本）隔一会儿再试，最多 `--wait` 秒；还是不行，挪过的照原样挪回去，退出码 5。
5. **主图：** 换下来的那本账接着主图的（`graph_state` 记着标记），新账本接上同一个标记（`graph.sync.enable`：装上记欠账
   的触发器、清掉以前的指纹）。接着要跑 `javmem graph rebuild --library 库 --yes`（清空、整张装；不带 `--yes` 不做），没跑以前
   查询不走图。
6. **记一笔：** 给了 `--record` 的，核过样子写成 `logs/release.json`（巡检、loop 读它）。

**`javmem release record --file 一笔.json`**：只换代码的那种（账本不动）换完记一笔。**`javmem release status [--json]`**：
现在是哪一套、盯到哪天。

**巡检**（`watch_items`）：`logs/release.json` 的 `watch_until` 还没过，报一条 `release_watch`（第几天、盯到哪天），
再拿换上以后和换上以前 7 天比三样，出了的各报一条 `release_drop`（建议看要不要退回去）：一轮出了换上以前 7 天没有的
退出码 2、5；某一天查询报错（`ok` 是 false）、降了级的（`degraded` 里有 `"vector"` 以外的）、一条都没查到的，至少 5 回、
占那一天的问的比例是换上以前的两倍以上。一条都没查到的只数正经的查询，逐字找词 `raw_search` 不算（找不到是常事，分子分母、
换上以前的都不数它；12-17 它把正经查询全中的一天报成没查到占 43%，D386）。没走向量那一路的（`degraded` 里的 `"vector"`，H3.23 第四段才记，换上以前的老代码
记不下）另算一样，不跟换上以前比：某一天至少 5 回、超过那天走了主图的 memory_search 问的一半才报（向量那一路只有这些问走，
别的工具、主图没用上的、报错的问不算进去），叫人先看向量服务开着没有。掉的是哪一样、哪天、几回、占多少，话里说，`stats` 里也各有一栏（`_drop`），外面的程序不用拆那句话。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from javmem.application.query.graphhook import VECTOR
from javmem.infrastructure.operations.filelock import held
from javmem.shared.runtime.config import LIBRARY_NAMES, ConfigError, Settings

if TYPE_CHECKING:
    from javmem.application.operations.patrol import PatrolItem

RECORD_FILE = "release.json"  # 数据目录 logs/ 下：现在是哪一套
BROKEN_FILE = "release-swap-broken.json"  # 对调挪到一半、挪不回去时记的一笔：巡检报“!!”，人处理完删掉
RECORD_FORMAT = "javmem-release/1"
SWAP_ENTRIES = ("ledger", "l3", "vectors", "archive", "archive-test", "soft")  # 账本这一摊：一套一份
MANIFEST = "javmem-backup.json"
WATCH_BEFORE_DAYS = 7  # 拿换上以前几天比
DROP_MIN_COUNT = 5  # 一天里至少几回才算
DROP_FACTOR = 2.0  # 占比是以前的几倍才算
VECTOR_SHARE = 0.5  # 没走向量那一路的：一天里超过那天走了主图的 memory_search 问的这么多（至少 DROP_MIN_COUNT 回）才报，不跟换上以前比
SEARCH_TOOL = "memory_search"  # 向量那一路只有它走（javmem.application.query.execution.MEMORY_SEARCH；不为一个名字载查询那一大摊）
RAW_TOOL = "raw_search"  # 逐字找词（javmem.application.query.execution.RAW_SEARCH）：找不到是常事，“一条都没查到”不数它（D386）
GRAPH_MISSED = (
    "graph"  # degraded 里有它：这一问主图没用上，向量那一路也轮不到它（javmem.application.query.search.GRAPH）
)
BAD_ROUND_EXITS = (2, 5)  # 一轮的这几个退出码算出错（1 是有要看的、3 是让开、4 是模型调不通，跟换版本无关）
ROUND_YIELDED = 3  # 让开了的不是真跑了一轮：算占多少的时候不数
DEFAULT_WAIT = 120.0
MIN_MOVE_WAIT = 10.0
RETRY_SECONDS = 1.0

EXIT_OK, EXIT_CHANGED, EXIT_CONFIG, EXIT_BUSY, EXIT_RUNTIME = 0, 1, 2, 3, 5

# 指纹算哪几样（只读；表没有的跳过，两边同一份代码算、同一种账本，跳过的也一样）
DIGEST_QUERIES = (
    (
        "packets",
        "SELECT packet_id, revision, state, content_hash, withdrawn_at, purged_at FROM packets"
        " ORDER BY packet_id, revision",
    ),
    ("withdrawn_packets", "SELECT * FROM withdrawn_packets ORDER BY packet_id"),
    ("withdrawn_sentences", "SELECT * FROM withdrawn_sentences ORDER BY packet_id, message_id, sentence_hash"),
    ("review_queue", "SELECT * FROM review_queue ORDER BY review_id"),
    ("frozen_facts", "SELECT fact_id FROM facts WHERE frozen = 1 ORDER BY fact_id"),
    ("frozen_relations", "SELECT relation_id FROM relations WHERE frozen = 1 ORDER BY relation_id"),
    # 巡检标的“看过了”（12-10）：整本重建照快照带过去，拍快照以后又标的要重新拍、再建，不然换上去就丢了
    ("patrol_acks", "SELECT kind, key FROM patrol_acks ORDER BY kind, key"),
    (
        "acknowledged_warnings",
        "SELECT kind, packet_id, revision, line, detail FROM patrol_warnings"
        " WHERE acknowledged_at IS NOT NULL ORDER BY kind, packet_id, revision, line, detail",
    ),
)

Out = Callable[[str], None]


# ---------- 记一笔 ----------


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        found = datetime.fromisoformat(value)
    except ValueError:
        return None
    return found if found.tzinfo is not None else None


def check_record(record: object) -> dict[str, object]:
    """logs/release.json 的样子：format、id、switched_at（带时区）一定要有；watch_until 空的是不盯；别的照存。"""
    if not isinstance(record, dict) or record.get("format") != RECORD_FORMAT:
        raise ConfigError(f"一笔的 format 要是 {RECORD_FORMAT}")
    if not isinstance(record.get("id"), str) or not str(record["id"]).strip():
        raise ConfigError("一笔要有 id（这一套的编号）")
    if _parse_time(record.get("switched_at")) is None:
        raise ConfigError("一笔的 switched_at 要是带时区的时刻")
    if record.get("watch_until") is not None and _parse_time(record.get("watch_until")) is None:
        raise ConfigError("一笔的 watch_until 要是带时区的时刻，或者空的（不盯）")
    return dict(record)


def read_record(settings: Settings) -> dict[str, object] | None:
    """现在是哪一套：没有这个文件是 None；读不了、样子不对抛 ConfigError。"""
    path = settings.logs_dir / RECORD_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return check_record(json.loads(text))
    except ValueError:
        raise ConfigError(f"logs/{RECORD_FILE} 不是 JSON") from None


def write_record(settings: Settings, record: Mapping[str, object]) -> Path:
    """落盘记录当前切换步骤，供检查和恢复使用。"""
    checked = check_record(dict(record))
    path = settings.logs_dir / RECORD_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(checked, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(part, path)
    return path


# ---------- 账本的指纹 ----------


def ledger_digest(db_path: Path) -> str:
    """包登记、撤回记录、待确认、冻结标记、巡检标的“看过了”算一个 sha256。只读打开（不升账本，不建 -wal 以外的东西）；没有账本
    是 "none"。"""
    if not db_path.is_file():
        return "none"
    from javmem.infrastructure.storage.ledger import connect_readonly

    digest = hashlib.sha256()
    conn = connect_readonly(db_path)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for name, sql in DIGEST_QUERIES:
            table = sql.split(" FROM ", 1)[1].split()[0]
            digest.update(f"\n[{name}]".encode())
            if table not in tables:
                digest.update(b"-")
                continue
            for row in conn.execute(sql):
                digest.update(json.dumps(list(row), ensure_ascii=False, default=str).encode("utf-8") + b"\n")
    finally:
        conn.close()
    return digest.hexdigest()


# ---------- 对调 ----------


@dataclass
class SwapReport:
    """发布切换的操作结果及恢复信息。"""

    moved_out: list[str] = field(default_factory=list)
    moved_in: list[str] = field(default_factory=list)
    graph: dict[str, str] = field(default_factory=dict)  # 库 → 接上的标记（没接图的不在里面）
    record: str | None = None
    problems: list[str] = field(default_factory=list)
    not_moved_back: list[dict[str, str]] = field(default_factory=list)  # 挪不动、挪回去也没成的：{"from", "to", "why"}
    exit: int = EXIT_OK

    def to_json(self) -> dict[str, object]:
        """输出可保存的结构化执行结果。"""
        return {
            "format": "javmem-release-swap/1",
            "moved_out": self.moved_out,
            "moved_in": self.moved_in,
            "graph": self.graph,
            "record": self.record,
            "problems": self.problems,
            "not_moved_back": self.not_moved_back,
            "exit": self.exit,
        }


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _plain_dir(path: Path, what: str) -> None:
    if path.is_symlink() or path.is_junction():
        raise ConfigError(f"{what}是链接、联接")


def _check_paths(data_dir: Path, built: Path, park: Path, snapshot: Path) -> None:
    for path, what in ((data_dir, "数据目录"), (built, "--with"), (park, "--park"), (snapshot, "--snapshot")):
        _plain_dir(path, what)
    paths = [(data_dir, "数据目录"), (built, "--with"), (park, "--park"), (snapshot, "--snapshot")]
    for index, (one, one_name) in enumerate(paths):
        for other, other_name in paths[index + 1 :]:
            if _inside(one, other) or _inside(other, one):
                raise ConfigError(f"{one_name}和{other_name}是同一个，或者一个在另一个里面")
    if (data_dir / "logs" / BROKEN_FILE).is_file():  # 复核 m56 低1：半截没处理好，谁都别再换
        raise ConfigError(f"数据目录里记着上一回对调到一半、没挪回去（logs/{BROKEN_FILE}）：先照它挪回去、删掉它再换")
    if not (snapshot / MANIFEST).is_file():
        raise ConfigError(f"--snapshot 不是一份做完了的备份快照（没有 {MANIFEST}）")
    state_path = built / "rebuild" / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ConfigError("--with 不是 javmem rebuild 建的（rebuild/state.json 读不了）") from None
    if not isinstance(state, dict) or not state.get("finished"):
        raise ConfigError("--with 还没建完（rebuild/state.json 没有 finished）")
    if state.get("snapshot") != _sha256(snapshot / MANIFEST):
        raise ConfigError("--with 是拿另一份快照建的：拿建它的那一份快照核")
    from javmem.application.operations.rebuild import STEPS

    libraries = state.get("libraries") if isinstance(state.get("libraries"), dict) else {}
    for name in LIBRARY_NAMES:  # 对调换的是两个库的账本、归档：快照里有账本的库都要建全了，不然换进来的是空的
        if not (snapshot / "data" / "ledger" / f"{name}.db").is_file():
            continue
        done = (libraries.get(name) or {}).get("done") or []  # type: ignore[union-attr]
        if not set(STEPS) <= set(done):
            raise ConfigError(
                f"--with 没建 {name} 库（或者没建全）：快照里有它的账本，换进来就成了空的；两个库都建了再换"
            )
        if not (built / "ledger" / f"{name}.db").is_file():  # 建全了、账本却不在：上一回对调挪进去又没挪回来
            raise ConfigError(
                f"--with 里没有 {name} 库的账本（上一回对调挪到一半、没挪全回来？）：换进来就没有账本了；找回来，或者重新建"
            )
    entries = state.get("entries")  # 建完那一刻有哪几样（复核 m57b 低5：不只核账本）；以前建的没有这一栏，只核账本
    gone = [str(name) for name in (entries if isinstance(entries, list) else []) if not (built / str(name)).exists()]
    if gone:
        raise ConfigError(
            f"--with 里少了 {'、'.join(gone)}（建完的时候有；上一回对调挪到一半、没挪全回来？）：换进来就没有了；找回来，或者重新建"
        )
    if park.exists() and (not park.is_dir() or any(park.iterdir())):
        raise ConfigError("--park 不是空的：换下来的放到一个新的目录")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _locks(data_dir: Path, wait: float) -> tuple[ExitStack, ExitStack]:
    """一轮的、收件、写账、结果库、两个库的主图同步，全拿到才回；wait 秒内拿不全抛 Busy。回 (全部的, 只有结果库那一把的)：
    结果库的锁文件在 l3/ 里，挪 l3 以前先放它（全部的那一份关的时候也会放，放两回没事）。"""
    from javmem.application.extraction.soft.verdicts import StoreBusy as SoftBusy
    from javmem.application.extraction.write import WriteBusy, WriteLock
    from javmem.application.graph.sync import GraphBusy, graph_lock
    from javmem.application.intake.intake import IntakeBusy, intake_lock
    from javmem.application.operations.backup import store_lock
    from javmem.application.operations.cycle import CycleBusy, cycle_lock
    from javmem.infrastructure.storage.store import StoreBusy

    deadline = time.monotonic() + wait
    while True:
        stack = ExitStack()
        try:
            stack.enter_context(cycle_lock(data_dir))
            stack.enter_context(intake_lock(data_dir))
            stack.enter_context(WriteLock(data_dir))
            for name in LIBRARY_NAMES:
                stack.enter_context(graph_lock(data_dir, name))
            store = ExitStack()
            stack.callback(store.close)
            store.enter_context(store_lock(data_dir / "l3"))
            store.enter_context(_soft_lock(data_dir))
            return stack, store
        except (CycleBusy, IntakeBusy, WriteBusy, GraphBusy, StoreBusy, SoftBusy) as busy:
            stack.close()
            if time.monotonic() >= deadline:
                raise Busy(str(busy)) from None
            time.sleep(RETRY_SECONDS)


class Busy(Exception):
    """另一个进程持有本次操作所需的锁。"""

    pass


@contextmanager
def _soft_lock(data_dir: Path) -> Iterator[None]:
    """软变化判定的锁（soft/soft.lock，和 SoftStore(exclusive=True) 同一把）；没有 soft/ 的不建它、不拿。"""
    folder = data_dir / "soft"
    if not folder.is_dir():
        yield
        return
    from javmem.application.extraction.soft.verdicts import LOCK_FILE, StoreBusy

    with held(folder / LOCK_FILE, StoreBusy("软变化判定正在跑")):
        yield


def _move(source: Path, target: Path, wait: float, sleep: Callable[[float], None] = time.sleep) -> None:
    """改名挪过去；Windows 上有进程开着里面的文件挪不动，隔一会儿再试，最多 wait 秒（至少 MIN_MOVE_WAIT 秒：刚建、刚挪的
    目录，杀毒、索引会短短地占一下）。"""
    deadline = time.monotonic() + max(wait, MIN_MOVE_WAIT)
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            sleep(RETRY_SECONDS)


def _aside(path: Path, park: Path, wait: float) -> Path:
    """挪的空档里有命令在这儿新建了东西（init、share --list 会建一本空账本、手动抽取会建结果库）：挪到 --park/intruded/ 底下，不当真的。"""
    folder = park / "intruded"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / path.name
    number = 1
    while target.exists():
        number += 1
        target = folder / f"{path.name}-{number}"
    _move(path, target, wait)
    return target


def _graph_markers(park: Path) -> dict[str, str]:
    """换下来的那几本账接着主图的：库 → 标记编号（只读）。"""
    found: dict[str, str] = {}
    for name in LIBRARY_NAMES:
        db_path = park / "ledger" / f"{name}.db"
        if not db_path.is_file():
            continue
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "graph_state" not in tables:
                continue
            row = conn.execute("SELECT enabled, marker_id FROM graph_state WHERE id = 1").fetchone()
        finally:
            conn.close()
        if row is not None and row[0] and row[1]:
            found[name] = str(row[1])
    return found


def _undo(moved: list[tuple[str, Path, Path]], park: Path, wait: float, report: SwapReport) -> None:
    """挪到一半挪不动了：照倒过来的先后挪回去。挪回原处时那儿又被新建了的，先挪开再挪回。还是不行的，记进报告的 not_moved_back
    （从哪、到哪：正式库的 release.py 照它认数据目录是不是半截的，不认 problems 里的话），在数据目录的 logs/ 记一笔（巡检报“!!”），
    要人照原样挪回去。挪开的要是前一步没挪回去的那一样（新账本还在数据目录里），那一条的“从哪”改成挪开以后的地方：不然照着单子挪，
    挪走的是刚挪回来的那本旧账（复核 m57b 低4）。"""
    stuck = report.not_moved_back
    for kind, source, target in reversed(moved):
        try:
            if source.exists():  # 原处又被人新建了，或者挪进来的那一样没挪回去
                aside = _aside(source, park, wait)
                for item in stuck:
                    if item["from"] == str(source):
                        item["from"] = str(aside)
            _move(target, source, wait)
        except OSError as again:
            stuck.append({"from": str(target), "to": str(source), "why": type(again).__name__})
    broken = [f"{item['from']} → {item['to']}（{item['why']}）" for item in stuck]
    for line in broken:
        report.problems.append(f"!! 挪回去也没成：{line}，要人照原样挪回去")
    if broken:
        data_dir = next((source.parent for kind, source, _ in moved if kind == "out"), None)
        if data_dir is not None:
            try:
                (data_dir / "logs").mkdir(parents=True, exist_ok=True)
                (data_dir / "logs" / BROKEN_FILE).write_text(
                    json.dumps(
                        {
                            "format": "javmem-release-broken/1",
                            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                            "park": str(park),
                            "not_moved_back": broken,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except OSError:
                report.problems.append("!! 连这一笔都记不上：马上看数据目录")


def swap(
    settings: Settings,
    built: Path,
    park: Path,
    snapshot: Path,
    *,
    wait: float = DEFAULT_WAIT,
    record: Mapping[str, object] | None = None,
    graph: bool = True,
    out: Out = print,
) -> SwapReport:
    """持锁切换已核对的发布目录。"""
    from javmem.application.graph.sync import enable
    from javmem.infrastructure.storage.ledger import open_ledger

    report = SwapReport()
    data_dir = settings.require_data_dir().resolve()
    built, park, snapshot = built.resolve(), park.resolve(), snapshot.resolve()
    _check_paths(data_dir, built, park, snapshot)
    if record is not None:
        record = check_record(dict(record))
    staged = replace(settings, data_dir=snapshot / "data")
    try:
        locks, store = _locks(data_dir, wait)
    except Busy as busy:
        report.exit = EXIT_BUSY
        report.problems.append(f"拿不全锁（{busy}）：等一轮、收件、写账、同步做完再换")
        return report
    with locks:
        changed = [
            library.name
            for library in settings.libraries()
            if ledger_digest(library.db_path) != ledger_digest(staged.library(library.name).db_path)
        ]
        if changed:
            report.exit = EXIT_CHANGED
            report.problems.append(
                f"拍快照以后 {'、'.join(changed)} 库又变了（收了包、定了事、撤回了、标了“看过了”）：什么都没动，"
                "重新拍快照、重建再换"
            )
            return report
        park.mkdir(parents=True, exist_ok=True)
        store.close()  # 结果库、软变化的锁文件在 l3/、soft/ 里：开着挪不动（一轮、收件、写账的锁还拿着）
        moved: list[tuple[str, Path, Path]] = []  # (哪一种, 从, 到)：out 挪出去的、in 挪进来的
        try:
            for name in SWAP_ENTRIES:  # 一样一样：挪出一样、马上挪进一样，空档最短
                if (data_dir / name).exists():
                    _move(data_dir / name, park / name, wait)
                    moved.append(("out", data_dir / name, park / name))
                    report.moved_out.append(name)
                if (built / name).exists():
                    if (data_dir / name).exists():  # 空档里被人新建了：挪开，不当真的
                        report.problems.append(
                            f"{name} 在挪的空档里被新建了一份，挪到了 {_aside(data_dir / name, park, wait)}"
                        )
                    _move(built / name, data_dir / name, wait)
                    moved.append(("in", built / name, data_dir / name))
                    report.moved_in.append(name)
        except OSError as error:
            report.exit = EXIT_RUNTIME
            report.problems.append(f"挪不动（{type(error).__name__}）：{error}")
            _undo(moved, park, wait, report)
            report.moved_in.clear()
            report.moved_out.clear()
            return report
        # 挪完了：新的一套已经在数据目录里。后面几步出错也照实写进报告（退出码 5、挪了哪些都在），不能看着像没换
        # （第三轮审阅外-2）；一样没成不拦另一样
        after: list[str] = []
        try:
            markers = _graph_markers(park) if graph else {}
        except (OSError, sqlite3.Error) as error:
            markers = {}
            after.append(
                f"读不了换下来那几本账的主图标记（{type(error).__name__}）：新账本都没接主图，查询先不走图；"
                "照部署说明第 8 节换一张新图（graph init --reset、整张同步）"
            )
        for name, marker in markers.items():
            try:
                conn = open_ledger(settings.library(name))
                try:
                    enable(conn, marker, used=True)
                finally:
                    conn.close()
            except Exception as error:  # noqa: BLE001 挪完了，别的照做
                after.append(
                    f"{name} 库没接上主图（{type(error).__name__}：{error}）：查询先不走图；照部署说明第 8 节"
                    "换一张新图（graph init --reset、整张同步）"
                )
                continue
            report.graph[name] = marker
        if record is not None:
            try:
                report.record = str(write_record(settings, record))
            except Exception as error:  # noqa: BLE001
                after.append(
                    f"logs/{RECORD_FILE} 没写成（{type(error).__name__}：{error}）：巡检还不知道换了，"
                    "javmem release record --file 那一笔 补上"
                )
        if after:
            report.exit = EXIT_RUNTIME
            report.problems += ["对调挪完了（新的一套已经在数据目录里），后面几步没做完：", *after]
    out(
        f"对调好了：换下来的在 {park}（{'、'.join(report.moved_out) or '没有'}），换进来的 {'、'.join(report.moved_in)}"
    )
    for name in report.graph:
        out(
            f"{name} 库接着主图：接下来跑 javmem graph rebuild --library {name} --yes（清空、整张装），没跑以前查询不走图"
        )
    return report


# ---------- 巡检盯着 ----------


def _query_lines(settings: Settings) -> Iterable[dict[str, object]]:
    from javmem.application.query.qalog import log_files

    try:
        files, _ = log_files(settings)
    except ConfigError:
        return
    data_dir = settings.require_data_dir()
    for relative in files:
        path = data_dir / relative
        try:
            handle = path.open("r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with handle:
            for line in handle:
                try:
                    found = json.loads(line)
                except ValueError:
                    continue
                if isinstance(found, dict):
                    yield found


def _round_exits(settings: Settings) -> list[tuple[datetime, int]]:
    path = settings.logs_dir / "cycle-status.json"
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found: list[tuple[datetime, int]] = []
    recent = status.get("recent") if isinstance(status, dict) else None
    for entry in recent if isinstance(recent, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("exit"), int):
            at = _parse_time(entry.get("at"))
            if at is not None:
                found.append((at, int(entry["exit"])))
    return found


def _drop(what: str, date: str, count: int, total: int, before_share: float = 0.0) -> dict[str, object]:
    """一条 release_drop 在 stats 里的几栏：掉的是哪一样（round_exit、query_error、query_degraded、query_empty、query_vector）、
    哪天、几回、那天一共问了几回（一轮的是换上以后真跑了几轮；query_vector 的只数走了主图的 memory_search；query_empty 的不数
    逐字找词 raw_search，D386）、占多少、换上以前 7 天
    占多少（query_vector 不拿它比，只是给人看）。"""
    return {
        "what": what,
        "date": date,
        "count": count,
        "all": total,
        "share": round(count / total, 4),
        "before_share": round(before_share, 4),
    }


def _round_signal(settings: Settings, switched: datetime) -> tuple[str, dict[str, object]] | None:
    """换上以后一轮出了换上以前 7 天没有的退出码 2、5：一句话和 stats 的几栏。几回只数新冒出来的那几个退出码，换上以前就有的
    不数进去。"""
    rounds = _round_exits(settings)
    since = switched - timedelta(days=WATCH_BEFORE_DAYS)
    before = {code for at, code in rounds if since <= at < switched}
    after = [(at, code) for at, code in rounds if at >= switched and code != ROUND_YIELDED]
    fresh = [(at, code) for at, code in after if code in BAD_ROUND_EXITS and code not in before]
    if not fresh:
        return None
    exits = sorted({code for _, code in fresh})
    last = max(at for at, _ in fresh).astimezone(settings.timezone).date().isoformat()  # 哪天：最近那一回
    said = (
        f"换上以后一轮出过退出码 {'、'.join(map(str, exits))}（{len(fresh)} 回），换上以前 {WATCH_BEFORE_DAYS} 天没有"
    )
    return said, {**_drop("round_exit", last, len(fresh), len(after)), "exits": exits}


def _query_signals(settings: Settings, switched: datetime, now: datetime) -> list[tuple[str, dict[str, object]]]:
    """换上以后的每一天，和换上以前 7 天合起来比：报错、降级、一条都没查到的占比。一条是一句话和 stats 的几栏。
    没走向量那一路的（degraded 里的 "vector"）另算（第五任 12-14 定的甲）：换上以前的老代码记不下它，拿它比，头一回换上就报
    “降了级（没走图这类）”，说的是图。所以“降了级”只数 vector 以外的（说法一字不改）；vector 不跟以前比，一天里至少
    DROP_MIN_COUNT 回、超过那天走了主图的 memory_search 问的 VECTOR_SHARE 才报 query_vector（新代码把向量那一路弄坏了、向量服务
    停了大半天才会这样）。分母只数走了主图的 memory_search（searched）：别的工具、主图没用上的、报错的问向量那一路本来就轮不到，
    数进去的话，memory_search 占不到一半的日子，向量那一路整个坏了也报不出来（提速七审阅 低 3）。"""
    since = switched - timedelta(days=WATCH_BEFORE_DAYS)
    zero = {"all": 0, "error": 0, "degraded": 0, "empty": 0, "asked": 0, "searched": 0, "vector": 0}
    before = dict(zero)
    days: dict[str, dict[str, int]] = {}
    for line in _query_lines(settings):
        at = _parse_time(line.get("time"))
        if at is None or at < since or at > now:
            continue
        ok = line.get("ok") is True
        degraded = line.get("degraded")
        rest = [kind for kind in degraded if kind != VECTOR] if isinstance(degraded, list) else degraded
        searched = (
            ok and line.get("tool") == SEARCH_TOOL and isinstance(degraded, list) and GRAPH_MISSED not in degraded
        )
        asked = line.get("tool") != RAW_TOOL  # 正经的查询：逐字找词不算（D386）
        flags = {
            "error": not ok,
            "degraded": bool(rest),
            "searched": searched,
            "vector": searched and isinstance(degraded, list) and VECTOR in degraded,
            "asked": asked,
            "empty": asked and ok and isinstance(line.get("items"), list) and not line.get("items"),
        }
        bucket = (
            before
            if at < switched
            else days.setdefault(at.astimezone(settings.timezone).date().isoformat(), dict(zero))
        )
        bucket["all"] += 1
        for key, value in flags.items():
            bucket[key] += int(value)
    names = {"error": "查询报错", "degraded": "降了级（没走图这类）", "empty": "一条都没查到"}
    bases = {"empty": "asked"}  # 一条都没查到的只拿正经的查询比，别的拿那天所有的问比
    signals = []
    for day, bucket in sorted(days.items()):
        for key, name in names.items():
            count, base = bucket[key], bases.get(key, "all")
            if count < DROP_MIN_COUNT:
                continue
            share = count / bucket[base]  # count 够 5 回，base 就不是 0（empty 的都在 asked 里）
            old = before[key] / before[base] if before[base] else 0.0
            if old == 0.0 or share >= DROP_FACTOR * old:
                note = (
                    "（逐字找词不算）" if bucket[base] < bucket["all"] else ""
                )  # 那天有逐字找词的：说清分母不是那天全部的问
                said = (
                    f"{day} {name}的问 {count} 回，占那天 {bucket[base]} 问{note}的 {share:.0%}"
                    f"（换上以前 {WATCH_BEFORE_DAYS} 天 {old:.0%}）"
                )
                signals.append((said, _drop(f"query_{key}", day, count, bucket[base], old)))
        count, search_count = (
            bucket["vector"],
            bucket["searched"],
        )  # vector 的都在 searched 里：够 5 回，search_count 就不是 0
        if count >= DROP_MIN_COUNT and count > VECTOR_SHARE * search_count:  # 正好一半的不报
            said = (
                f"{day} 没走向量那一路的问 {count} 回，占那天走了主图的 {SEARCH_TOOL} {search_count} 问的 {count / search_count:.1%}"
                "（先看向量服务开着没有）"
            )  # 带一位小数：刚过一半的不显示成 50%
            old = before["vector"] / before["searched"] if before["searched"] else 0.0
            signals.append((said, _drop("query_vector", day, count, search_count, old)))
    return signals


WATCH_KINDS = ("release_watch", "release_drop")


def watch_items(settings: Settings) -> tuple[list[PatrolItem], list[PatrolItem]]:
    """巡检：盯着的那一套（logs/release.json 里 watch_until 还没过）。回 (要看的, 这回没看的)：读不了 release.json、问答日志的，
    照巡检的规矩记 checks_skipped（说为什么、哪几种这回没看），不当成要看的那一种（和 H3.5 身份配置读不了一样）。"""
    from javmem.application.operations.patrol import PatrolItem, skipped_packets

    broken = settings.logs_dir / BROKEN_FILE
    head = (
        [
            PatrolItem(
                "release_watch",
                f"!! 上一回换版本对调到一半、没挪回去（logs/{BROKEN_FILE}）：马上照它记的挪回去，处理完删掉这个文件",
            )
        ]
        if broken.exists()
        else []
    )
    try:
        record = read_record(settings)
    except (ConfigError, OSError) as error:
        return head, [
            skipped_packets(
                "release_unreadable",
                WATCH_KINDS,
                f"logs/{RECORD_FILE} 读不了（{error}），看不出现在是哪一套、盯没盯，这几样这回没看",
            )
        ]
    if record is None:
        return head, []
    now = settings.now()
    switched = _parse_time(record.get("switched_at"))
    until = _parse_time(record.get("watch_until"))
    if switched is None or until is None or now > until:
        return head, []
    day = (now - switched).days + 1
    commit = str(record.get("commit") or "")[:7]
    what = f"{record['id']}" + (f"（提交 {commit}）" if commit else "")
    stats = {
        "id": record["id"],
        "switched_at": record.get("switched_at"),
        "watch_until": record.get("watch_until"),
        "day": day,
    }
    items = [
        *head,
        PatrolItem(
            "release_watch", f"正在盯：{what} 换上第 {day} 天，盯到 {until.isoformat(timespec='minutes')}", stats=stats
        ),
    ]
    skipped, round_signal = [], _round_signal(settings, switched)
    signals = [round_signal] if round_signal else []
    try:
        signals += _query_signals(settings, switched, now)
    except Exception as error:  # noqa: BLE001 盯着的那几样读不了，记一条这回没看，巡检照样往下
        skipped.append(
            skipped_packets(
                "query_log_unreadable",
                ("release_drop",),
                f"问答日志这回没读成（{type(error).__name__}），换上以后查询的那几样这回没比",
            )
        )
    for said, drop in signals:
        items.append(PatrolItem("release_drop", f"建议看要不要退回去：{said}", stats={**stats, **drop}))
    return items, skipped


# ---------- 命令 ----------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """注册命令参数，实际执行前由应用层校验配置。"""
    actions = parser.add_subparsers(dest="release_action", required=True)
    swap_cmd = actions.add_parser(
        "swap", help="把 javmem rebuild 建好的账本这一摊对调进现在的数据目录（拿锁、核拍快照以后没变）"
    )
    swap_cmd.add_argument("--with", dest="built", required=True, metavar="建好的", help="javmem rebuild 建完的那个目录")
    swap_cmd.add_argument("--park", required=True, metavar="目录", help="换下来的放这里（新的、空的）")
    swap_cmd.add_argument("--snapshot", required=True, metavar="快照", help="建它的那一份备份快照")
    swap_cmd.add_argument("--record", metavar="一笔.json", help="对调好了写成 logs/release.json")
    swap_cmd.add_argument(
        "--wait", type=float, default=DEFAULT_WAIT, help=f"锁、挪不动的最多等几秒（默认 {DEFAULT_WAIT:.0f}）"
    )
    swap_cmd.add_argument("--json", metavar="文件", help="把结果写成 JSON")
    swap_cmd.add_argument(
        "--no-graph", action="store_true", help="不把换下来那本账的主图标记交给新账本（演练的拷贝用）"
    )
    record_cmd = actions.add_parser("record", help="记一笔现在是哪一套（只换代码的那种换完记）")
    record_cmd.add_argument("--file", required=True, metavar="一笔.json")
    status_cmd = actions.add_parser("status", help="现在是哪一套、盯到哪天")
    status_cmd.add_argument("--json", action="store_true", help="输出 JSON")


def run(args: argparse.Namespace, settings: Settings, out: Out = print) -> int:
    """解析发布操作并返回约定的进程退出码。"""
    if args.release_action == "swap":
        record = None
        if args.record:
            try:
                record = json.loads(Path(args.record).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise ConfigError("--record 读不了，或者不是 JSON") from None
        report = swap(
            settings,
            Path(args.built),
            Path(args.park),
            Path(args.snapshot),
            wait=args.wait,
            record=record,
            graph=not args.no_graph,
            out=out,
        )
        for line in report.problems:  # 挪完了才出的错是“换了、后面没做完”，不是没换
            out(f"!! {line}" if report.exit and report.moved_in else f"没换：{line}" if report.exit else line)
        if args.json:
            try:
                Path(args.json).write_text(
                    json.dumps(report.to_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
            except OSError as error:
                if not report.moved_in:
                    raise
                # 盘满这类（第四轮审阅新C）：挪完了，--json 也写不进去。照实说挪完了、退出码 5，不能落成命令行的 2（像没换）；
                # 正式库的 release.py 读不到 --json 时再照目录认一遍
                out(
                    f"!! 对调挪完了（换进来的 {'、'.join(report.moved_in)}，换下来的在 {args.park}），--json 没写成"
                    f"（{type(error).__name__}）：正式库这时已经是新的一套"
                )
                return EXIT_RUNTIME
        return report.exit
    if args.release_action == "record":
        try:
            record = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ConfigError("--file 读不了，或者不是 JSON") from None
        out(f"记好了：{write_record(settings, record)}")
        return EXIT_OK
    record = read_record(settings)
    if args.json:
        out(json.dumps(record, ensure_ascii=False, indent=2))
    elif record is None:
        out(f"还没有记过（logs/{RECORD_FILE} 没有）")
    else:
        until = record.get("watch_until")
        out(
            f"现在是 {record['id']}（提交 {str(record.get('commit') or '')[:12] or '没记'}），换上 {record['switched_at']}，"
            + (f"盯到 {until}" if until else "不盯")
        )
    return EXIT_OK
