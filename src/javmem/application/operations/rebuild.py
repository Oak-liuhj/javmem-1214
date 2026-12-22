"""整本重建（H3.1，D244 ④）：把开发说明“整本重建”那一串现成的命令串成一条。

`javmem rebuild --from 快照 --to 新数据目录 [--caches 数据目录] [--library 库 …] [--budget N] [--tag 标签]
[--max-minutes M] [--corrections 补包目录] [--dry-run] [--fake] [--fake-embeddings] [--json 文件]`

用跑这条命令的这一份代码、现在的配置（来源登记、身份、主人的名字、别名表连同合并记录；`JAVMEM_*` 照这个进程的），
把一份备份快照（`javmem backup --to` 的暂存：`data/`、`exports/`、清单 `javmem-backup.json`）里的原包重新收、抽、
写成一个新的数据目录。换版本、退回去（正式库那边的 `release.py`）都走它：换上去用新代码建，退回去用旧代码建；
快照由原来那一份代码做（`javmem backup`），所以导出是原来的代码读原来的账本写的。

先后（正式库在前）：

1. **核：** 快照的清单在；每个要建的库，快照里有账本也有两份导出（`exports/withdrawals-库.json`、
   `exports/decisions-库.json`）。`--to` 不在仓库里，不是现在用的数据目录（`JAVMEM_DATA_DIR`），和快照、`--caches`
   谁也不在谁里面；是新的、空的，或者是这条命令拿同一份快照建了一半的（`rebuild/state.json`）。
2. `javmem init`。
3. **每个库：撤回记录**（`withdraw --library 库 --import`，快照的 `exports/withdrawals-库.json`，补上照快照账本算的、认“Bot 又说了
   一遍”的指纹，见 javmem.application.governance.repeats；收包以前，撤回过的包号照样不收），
   **原包：** 快照里这个库归档里留着的各版（现行的 `<包号>.md`、替换下来的 `<包号>.rN.md`；`skipped/`、冲突副本
   `.conflict….md` 不要），撤回过的包号、彻底删除过的那一版不拷，照包头的来源放进 `--to` 这个库的收件目录，一轮一轮
   `javmem intake`：先每个包最早留着的那一版，收完再放下一版（收件不收比现行旧的），替换下来的照正式库当初那样让位、登记成
   旧版本，换上以后 `purge --revision` 照常删得掉。每一轮收件目录要收空、`failed/` 要空；现行的包数要和放进去的一样、
   快照账本里现行没撤回的包号一个不少，不然停。**补包**（`--corrections 目录`，里面只有 `<来源>/<包号>.md`）：现行的包正好
   高一版的改正版（比如说话人标错了），排在它归档里的各版后面收，成了新的现行版本；别的包照旧。建以前先照收件那一套核一遍，
   再跟现行那一版比，对不上的（收件会拒的、不是现行的、版本不是正好高一版、包头除了第几版、打包时刻、实体还有一栏不一样、混着
   别的文件）什么都不建。接着建要给第一回那一份。换上以后补包就在归档里，以后拍快照重建（退回去、下一回换版）不用再给。
   **抽取以前再核一遍撤回的：** 快照里标着撤回的每一句（包号、时刻、原话），新账本里要还在、还是撤回的；补包换了说话人、动了标点还
   认得出，并成一句、拆成两句的认不出来、会跟着回来。保不住的停下、说是哪个包几句，一个字都不发给模型。因为 Bot 又说了才挡下的，
   各版都收完以后现行的包整个重新认一遍（settle_repeats），不在这一核里。
4. **结果库、向量缓存**从 `--caches` 那个数据目录（不给就是快照的 `data/`）照在线备份拷进来；软变化的 `soft.db` 只从快照拷。
   接着**只在结果库里清一遍**（`scrub_store`，不动账本：这时一条说法都还没写）：窗口里装着撤回了的包、彻底删除过的那一版
   （照快照导出的撤回记录里的 `revisions`，不在结果库里现算），或者有撤回了的句子的，连同只被它用的结果、标注删掉；替换
   下来、没删的旧版本照正式库的做法留着（键没变的窗口还用得上）。`--caches` 可能比快照旧（换版本时是早先建的那一份），
   撤回过、删干净过的原文不能跟着回来。`soft.db` 再照快照那几本账清一遍（`scrub_soft`：撤回时判定正在跑、没清成的）。
5. **每个库：抽取**（`extract --library 库 --tag 标签 [--budget] [--max-minutes] --summary`；`--dry-run` 这里只空跑出数、
   停下）、**写账**（`write --library 库 --tag 标签-vectors --summary`）。封顶、到点停下的、写账还有包在等结果的：没建完，
   再跑一遍接着抽（同一个标签，`--budget` 照这个标签一共算）。
6. **每个库：合并记录补生效**（`entities --library 库 --sync`，没配别名表的没有；写账时就是照它们写的，这一步只记下来、补上跳转）、**冻结和主人的决定**（`review --library 库
   --import exports/decisions-库.json`，退出码 1 是要人看一下的：报告在 `rebuild/decisions-库.txt`；没打“导回：”那一行、
   新账本里也没导进来的，是导入崩了，停下）。
7. 向量缓存只留新账本还用着的（和撤回时一样），结果库、向量缓存、`soft.db` `secure_delete` 加 `VACUUM` 整理一遍。

每一步做完记进 `--to/rebuild/state.json`，断了（封顶、到点、出错）再跑，从没做完的那一步接着做。每条命令都起子进程跑
（和手动跑的一字不差），输出整个进 `rebuild/steps.log`（里面可能有原文，屏幕上不打）。

**不接主图：** 子进程的环境里去掉主图的设置（`JAVMEM_GRAPH_*`，再设 `JAVMEM_GRAPH_SYNC=off`），也去掉问答日志的
（`JAVMEM_QUERY_LOG`）：新的账本还没换上，写账不能去动正在用的图。换上以后主图照“换了一本账”整张同步。

**记账：** 子进程照这个进程的 `JAVMEM_TOKEN_LEDGER`；没设的记进新数据目录的 `logs/token-ledger.csv`。正式库换版本时
那边设成正式那本账，花的钱一行不少地记在一处。

**退出码：** 0 建完了，没有要看的；1 建完了、有要看的（决定导回去有认不出的、有窗口没抽成），或者还没建完（封顶、
到点、`--dry-run`：`finished` 是 false）；2 设置不对、快照不对（什么都没动，或者停在没做的那一步以前）；3 有一步说
别的在跑；4 模型、向量服务调不通；5 有一步出错（被拒的包、写账没写全、子进程崩了）。`--json` 写报告（只有编号和数）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from javmem.shared.runtime.config import ENV_DATA_DIR, LIBRARY_NAMES, PROD, TEST, ConfigError, Settings

PACKET_PATH_PARTS = 2
PACKET_PREVIEW_LIMIT = 10
WARNING_PREVIEW_LIMIT = 5

if TYPE_CHECKING:
    from javmem.application.operations.patrol import AckCarry, Gap
    from javmem.domain.intake.sources import Registry

STATE_DIR = "rebuild"
STATE_FILE = "state.json"
STATE_FORMAT = "javmem-rebuild/1"
STEPS_LOG = "steps.log"
MANIFEST = "javmem-backup.json"  # 和 javmem.application.operations.backup.MANIFEST 一样（不引它：那边一引一大串）
SOFT_FILE = "soft/soft.db"
COPIED = (
    "l3/l3.db",
    "vectors/vectors.db",
)  # 拷来接着用的：抽取结果库、向量缓存。软变化的 soft.db 不拷（判定里引着原话，
# 清不干净撤回了的那几句：审阅第二轮 S1），要用的照常重判
DROPPED_ENV_PREFIXES = ("JAVMEM_GRAPH_",)
DROPPED_ENV = ("JAVMEM_QUERY_LOG",)
OLD_REVISION = re.compile(r"\.r\d+\.md$", re.IGNORECASE)
STEPS = ("withdrawals", "packets", "extract", "write", "entities", "decisions", "acks")
CONFLICT = re.compile(r"\.conflict[^.]*\.md$", re.IGNORECASE)  # 收件留在归档里的冲突副本，从来不是现行版本

EXIT_OK, EXIT_ATTENTION, EXIT_CONFIG, EXIT_BUSY, EXIT_STOPPED, EXIT_RUNTIME = 0, 1, 2, 3, 4, 5

Out = Callable[[str], None]


class Stop(Exception):
    """这一步没成，停在这里：exit 是这条命令的退出码，why 是给人看的一句（不带原文）。"""

    def __init__(self, exit_code: int, why: str) -> None:
        super().__init__(why)
        self.exit = exit_code
        self.why = why


@dataclass
class Report:
    snapshot: str = ""
    target: str = ""
    tag: str = ""
    finished: bool = False
    stopped: str | None = None
    libraries: dict[str, dict[str, object]] = field(default_factory=dict)
    attention: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    exit: int = EXIT_OK

    def to_json(self) -> dict[str, object]:
        return {
            "format": "javmem-rebuild-report/1",
            "snapshot": self.snapshot,
            "target": self.target,
            "tag": self.tag,
            "finished": self.finished,
            "stopped": self.stopped,
            "libraries": self.libraries,
            "attention": self.attention,
            "problems": self.problems,
            "exit": self.exit,
        }


# ---------- 参数 ----------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """注册命令参数，实际执行前由应用层校验配置。"""
    parser.add_argument(
        "--from",
        dest="source",
        required=True,
        metavar="快照",
        help="javmem backup --to 的暂存目录（data/、exports/、清单都在）",
    )
    parser.add_argument(
        "--to",
        dest="target",
        required=True,
        metavar="新数据目录",
        help="建在这里：新的、空的，或者这条命令拿同一份快照建了一半的",
    )
    parser.add_argument("--caches", metavar="数据目录", help="从这个数据目录拷结果库、向量缓存（不给就是快照的 data/）")
    parser.add_argument(
        "--library", action="append", choices=LIBRARY_NAMES, help="只建这个库，可以写两次（默认快照里有账本的都建）"
    )
    parser.add_argument(
        "--budget",
        type=int,
        help="抽取封顶：这个标签一共最多用多少 token（记账里已经有的也算）。不是 --fake、--dry-run 的一定要给",
    )
    parser.add_argument("--tag", help="记账的标签（默认 rebuild-日子-时分秒；接着建的照第一回的）")
    parser.add_argument("--max-minutes", type=float, help="抽取过了这么多分钟不再开始新的调用")
    parser.add_argument(
        "--corrections",
        metavar="补包目录",
        help="现行的包高一版的改正版：只有 <来源>/<包号>.md，排在归档里的各版后面收（接着建要给第一回那一份）",
    )
    parser.add_argument("--dry-run", action="store_true", help="做到收完包，抽取只空跑出数，不调模型、不写账")
    parser.add_argument("--fake", action="store_true", help="抽取、写账用假模型（试流程用，只给测试）")
    parser.add_argument("--fake-embeddings", action="store_true", help="写账用假的向量（试流程用）")
    parser.add_argument("--json", metavar="文件", help="把报告写成 JSON（只有编号和数）")


# ---------- 核 ----------


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Correction:
    """补包里的一个：哪个库、哪个包、第几版（比快照里现行的高一版）、来源、原样的字节。"""

    library: str
    packet_id: str
    revision: int
    source: str
    raw: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()


@dataclass(frozen=True)
class Plan:
    source: Path  # 快照目录
    target: Path  # 新数据目录
    caches: Path  # 拷结果库、向量缓存的那个数据目录
    libraries: tuple[str, ...]
    snapshot_id: str  # 快照清单的 sha256
    corrections: tuple[Correction, ...] = ()  # 补包（--corrections）

    @property
    def correction_marks(self) -> dict[str, str]:
        """记进 state.json 的：{包号: sha256}，接着建的时候照它核是不是同一份。"""
        return {one.packet_id: one.sha256 for one in self.corrections}


# 补包的包头只有这几栏可以跟现行那一版不一样：第几版、打包时刻、实体（打包时照正文认的）
CORRECTION_MAY_CHANGE = frozenset({"revision", "created_at", "entities"})


def _same(was: object, now: object) -> bool:
    """包头的一栏一样不一样。时刻连时区一起比：只写几点几分的行，日期和时区照 covers_to 认，同一刻换个时区写，每句话都跟着挪。"""
    return was == now and not (
        isinstance(was, datetime) and isinstance(now, datetime) and was.utcoffset() != now.utcoffset()
    )


def read_corrections(
    folder: Path, staged: Settings, libraries: Sequence[str], registry: Registry
) -> tuple[Correction, ...]:
    """补包目录：只能有 <来源>/<包号>.md。照包头的 env 认库，先照收件那一套（登记表、分区、时间、原话小节）核，再跟那个库里快照现行
    （没撤回）的那一版比：正好高一版，包头除了 CORRECTION_MAY_CHANGE 都一样。对不上的报设置错误，说是哪个包。"""
    from javmem.domain.intake.packet import Rejected, parse_packet, validate_packet

    if not folder.is_dir():
        raise ConfigError("--corrections 不是一个目录（补包要放成 <来源>/<包号>.md）")
    current: dict[tuple[str, str], tuple[int, str]] = {}  # (库, 包号) → (第几版, 归档里的位置)
    for name in libraries:
        for packet_id, revision, archived in _rows(
            staged.library(name).db_path,
            "SELECT packet_id, revision, archive_path FROM packets WHERE state = 'current' AND withdrawn_at IS NULL",
        ):
            current[name, str(packet_id)] = (int(revision), str(archived))
    found: list[Correction] = []
    for path in sorted(item for item in folder.rglob("*") if item.is_file()):
        relative = path.relative_to(folder)
        if len(relative.parts) != PACKET_PATH_PARTS or path.suffix != ".md":
            raise ConfigError(f"补包目录里只能有 <来源>/<包号>.md，多出来 {relative.as_posix()}：目录填错了？")
        raw = path.read_bytes()
        try:  # 收件会拒的建以前就说，别建到一半才停在 failed/ 上
            env = parse_packet(raw, filename=path.name).header.env
            name = TEST if env == "test" else PROD  # 正式库、测试库可以有同一个包号
            header = validate_packet(
                raw, filename=path.name, directory=relative.parts[0], library=name, registry=registry
            ).header
        except Rejected as rejected:
            raise ConfigError(f"补包 {relative.as_posix()} 收件会拒（{rejected}）") from None
        except Exception as error:  # noqa: BLE001 坏了的包不猜，停下
            raise ConfigError(f"补包解析不了（{type(error).__name__}）：{relative.as_posix()}") from None
        if (name, header.packet_id) not in current:
            raise ConfigError(
                f"补包 {header.packet_id} 不在快照 {name} 库现行的包里（没有、撤回过，或者这个库不在要建的里面）"
            )
        revision, archived = current[name, header.packet_id]
        if header.revision != revision + 1:
            raise ConfigError(
                f"补包 {header.packet_id} 是第 {header.revision} 版，快照里现行的是第 {revision} 版：要正好高一版"
            )
        try:
            before = (staged.require_data_dir() / archived).read_bytes()
        except (
            FileNotFoundError
        ):  # 别的 OSError（被别的程序占着）照抛：run_rebuild 报读写出错，再跑一回就过，不叫人换编号（审阅 -2 低 4）
            raise ConfigError(f"补包 {header.packet_id} 在快照归档里现行的那一版没有：比不了包头") from None
        try:
            was = parse_packet(before, filename=path.name).header
        except Exception as error:  # noqa: BLE001 坏了：比不了就不收
            raise ConfigError(
                f"补包 {header.packet_id} 在快照归档里现行的那一版解析不了（{type(error).__name__}）：比不了包头"
            ) from None
        moved = [
            one.name
            for one in fields(was)
            if one.name not in CORRECTION_MAY_CHANGE and not _same(getattr(was, one.name), getattr(header, one.name))
        ]
        if moved:
            raise ConfigError(
                f"补包 {header.packet_id} 的包头跟现行那一版不一样（{'、'.join(moved)}）：谁看得到、送不送模型、日期都跟着变，"
                "补包只改正文"
            )
        found.append(Correction(name, header.packet_id, header.revision, header.source, raw))
    if not found:
        raise ConfigError("补包目录里一个 <来源>/<包号>.md 都没有：目录填错了？")
    return tuple(found)


def make_plan(args: argparse.Namespace, settings: Settings) -> Plan:
    """根据归档和修订记录生成重建计划。"""
    from javmem.domain.intake.sources import load_registry
    from javmem.shared.runtime.config import inside_repo

    source = Path(args.source).resolve()
    target = Path(args.target).resolve()
    if not (source / MANIFEST).is_file():
        raise ConfigError(f"--from 不是一份做完了的备份快照：没有清单 {MANIFEST}")
    if not (source / "data").is_dir():
        raise ConfigError("--from 底下没有 data/")
    caches = Path(args.caches).resolve() if args.caches else source / "data"
    if not caches.is_dir():
        raise ConfigError("--caches 不是一个目录")
    if inside_repo(target):
        raise ConfigError("--to 在仓库里：新的数据目录里有原文，要放仓库外")
    live = settings.data_dir.resolve() if settings.data_dir is not None else None
    if live is not None and (_inside(target, live) or _inside(live, target)):
        raise ConfigError(
            f"--to 和现在用的数据目录（{ENV_DATA_DIR}）是同一个，或者一个在另一个里面：不在正在用的上面建"
        )
    for other, what in ((source, "--from"), (caches, "--caches")):
        if _inside(target, other) or _inside(other, target):
            raise ConfigError(f"--to 和 {what} 是同一个，或者一个在另一个里面")
    if target.is_symlink() or target.is_junction():
        raise ConfigError("--to 是链接、联接")
    if target.exists() and not target.is_dir():
        raise ConfigError("--to 不是目录")
    if not args.fake and not args.dry_run and args.budget is None:
        raise ConfigError("要给 --budget（抽取最多花多少 token）；只看要调几个窗口的加 --dry-run")
    if args.budget is not None and args.budget < 0:
        raise ConfigError("--budget 不能是负的")
    staged = replace(settings, data_dir=source / "data")
    names = (
        tuple(args.library)
        if args.library
        else tuple(library.name for library in staged.libraries() if library.db_path.is_file())
    )
    names = tuple(name for name in LIBRARY_NAMES if name in names)  # 正式库在前，写两次的只算一次
    if not names:
        raise ConfigError("快照里一本账本都没有")
    for name in names:
        if not staged.library(name).db_path.is_file():
            raise ConfigError(f"快照里没有 {name} 库的账本")
        for kind in ("withdrawals", "decisions"):
            if not (source / "exports" / f"{kind}-{name}.json").is_file():
                raise ConfigError(f"快照里没有 {name} 库的导出 exports/{kind}-{name}.json（备份没做完？）")
    corrections = (
        read_corrections(Path(args.corrections).resolve(), staged, names, load_registry(settings.sources_file))
        if args.corrections
        else ()
    )
    return Plan(source, target, caches, names, _sha256(source / MANIFEST), corrections)


# ---------- 记着做到哪了 ----------


def _state_path(target: Path) -> Path:
    return target / STATE_DIR / STATE_FILE


def load_state(plan: Plan, tag: str | None) -> dict[str, object]:
    """新的、空的目录：从头建。建了一半的：同一份快照才接着建，标签照第一回的（给了不一样的报设置错误）。"""
    path = _state_path(plan.target)
    if path.is_file():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ConfigError(f"{STATE_DIR}/{STATE_FILE} 读不了：不知道建到哪了，不接着建") from None
        if not isinstance(state, dict) or state.get("format") != STATE_FORMAT:
            raise ConfigError(f"{STATE_DIR}/{STATE_FILE} 的样子不对")
        if state.get("snapshot") != plan.snapshot_id:
            raise ConfigError("--to 是拿另一份快照建了一半的：换一个新的目录")
        if tag is not None and tag != state.get("tag"):
            raise ConfigError(f"接着建要用第一回的标签 {state.get('tag')}")
        if state.get("caches") and state.get("caches_from") not in (None, str(plan.caches)):
            raise ConfigError(
                f"结果库头一回是从 {state.get('caches_from')} 拷的，接着建不换（给了别的 --caches）：要换就用一个新的 --to"
            )
        if (state.get("corrections") or {}) != plan.correction_marks:
            raise ConfigError("接着建要给第一回那一份补包（--corrections）：这回给的不一样，或者少给了、多给了")
        if isinstance(state.get("attention"), list):  # 以前的样子：一句一句的列表，换成照哪个库哪一步记
            state["attention"] = {f"old:{index}": line for index, line in enumerate(state["attention"])}  # type: ignore[arg-type]
        return state
    if plan.target.exists() and any(plan.target.iterdir()):
        raise ConfigError("--to 不是空的，也不是这条命令建了一半的：里面的东西不动")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return {
        "format": STATE_FORMAT,
        "snapshot": plan.snapshot_id,
        "source": str(plan.source),
        "tag": tag or f"rebuild-{stamp}",
        "init": False,
        "caches": False,
        "caches_from": str(plan.caches),
        "libraries": {name: {"done": []} for name in plan.libraries},
        "placed": {},
        "corrections": plan.correction_marks,
    }


def save_state(target: Path, state: Mapping[str, object]) -> None:
    path = _state_path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(part, path)


def _state_section(state: dict[str, object], name: str) -> dict[str, object]:
    """恢复断点前校验状态结构，不能把损坏的阶段当作未开始。"""
    section = state.setdefault(name, {})
    if not isinstance(section, dict):
        raise ConfigError(f"重建状态中的 {name} 格式无效")
    return section


def _done(state: dict[str, object], library: str) -> list[str]:
    progress = _state_section(_state_section(state, "libraries"), library)
    done = progress.setdefault("done", [])
    if not isinstance(done, list) or not all(isinstance(step, str) for step in done):
        raise ConfigError(f"重建状态中 {library} 的完成清单格式无效")
    return done


# ---------- 子进程 ----------


def _src_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def child_env(target: Path, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """子进程的环境：这个进程的，数据目录换成新的；去掉主图、问答日志的设置，主图同步关掉。"""
    environ = os.environ if environ is None else environ
    env = {
        key: value
        for key, value in environ.items()
        if not key.startswith(DROPPED_ENV_PREFIXES) and key not in DROPPED_ENV
    }
    env.update(
        {ENV_DATA_DIR: str(target), "JAVMEM_GRAPH_SYNC": "off", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    )
    env.pop("JAVMEM_OUTWARD_REBUILD", None)  # 老版本用的开关：现在收件不看它，也不往子进程带（复审 5-2）
    src = str(_src_dir())
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def javmem(env: Mapping[str, str], log: Path, *args: str, stdout_file: Path | None = None) -> tuple[int, str]:
    """跑一条 javmem 命令，输出整个写进日志（里面可能有原文），返回 (退出码, 标准输出)。给了 stdout_file 的，子进程的
    标准输出直接写进那个文件（子进程一跑完就在盘上，这边接着断了也不丢）。"""
    started = time.monotonic()
    command = [sys.executable, "-X", "utf8", "-m", "javmem", *args]
    if stdout_file is None:
        done = subprocess.run(
            command, env=dict(env), cwd=str(log.parent), capture_output=True, encoding="utf-8", errors="replace"
        )
        code, stdout, stderr = done.returncode, done.stdout, done.stderr
    else:
        with stdout_file.open("w", encoding="utf-8") as handle:
            done = subprocess.run(
                command,
                env=dict(env),
                cwd=str(log.parent),
                stdout=handle,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
            )
        code, stdout, stderr = done.returncode, stdout_file.read_text(encoding="utf-8", errors="replace"), done.stderr
    with log.open("a", encoding="utf-8") as handle:
        handle.write(
            f"\n$ javmem {' '.join(args)} -> {code}（{time.monotonic() - started:.1f} 秒）\n"
            f"{stdout}\n--- stderr ---\n{stderr}\n"
        )
    return code, stdout


def _check(code: int, step: str, library: str | None = None) -> None:
    """一步的退出码：0 往下；1 当这一步出错（这几步正常都是 0）；2、3、4 照传；别的当 5。"""
    where = f"{library} 库" if library else ""
    if code == EXIT_OK:
        return
    if code == EXIT_BUSY:
        raise Stop(EXIT_BUSY, f"{where}{step}：别的在跑（退出码 3），过一会儿再跑接着建")
    if code == EXIT_CONFIG:
        raise Stop(EXIT_CONFIG, f"{where}{step}：设置不对（退出码 2，看 {STATE_DIR}/{STEPS_LOG}）")
    if code == EXIT_STOPPED:
        raise Stop(EXIT_STOPPED, f"{where}{step}：模型或者向量服务调不通（退出码 4）")
    raise Stop(EXIT_RUNTIME, f"{where}{step}：退出码 {code}（看 {STATE_DIR}/{STEPS_LOG}）")


# ---------- 几步 ----------


def copy_caches(caches: Path, target: Path, snapshot_data: Path | None = None) -> list[str]:
    """抽取结果库、向量缓存从 --caches 照在线备份拷进来（拷来以后 scrub_store 照新账本清）；软变化的 soft.db 只从快照拷
    （判定里引着原话，撤回了的几句清不干净：快照那一份是正式库撤回时清过的，审阅第二轮 S1）。返回拷了哪几个。"""
    from javmem.application.operations.backup import online_backup

    copied = []
    for relative in COPIED:
        source = caches / relative
        if source.is_file():
            online_backup(source, target / relative)
            copied.append(relative)
    if snapshot_data is not None and (snapshot_data / SOFT_FILE).is_file():
        online_backup(snapshot_data / SOFT_FILE, target / SOFT_FILE)
        copied.append(f"{SOFT_FILE}（快照的）")
    return copied


def _withdrawn_ids(source: Path, library: str) -> set[str]:
    records = json.loads((source / "exports" / f"withdrawals-{library}.json").read_text(encoding="utf-8"))
    packets = records.get("packets") if isinstance(records, dict) else None
    if not isinstance(packets, list):
        raise Stop(EXIT_CONFIG, f"快照里 {library} 库的撤回清单样子不对")
    return {str(item.get("packet_id")) for item in packets if isinstance(item, dict)}


def current_packets(archive: Path) -> list[Path]:
    """归档里的现行版本：`<包号>.md`。替换下来的旧版本（`<包号>.rN.md`）、跳过的副本（`skipped/`）不要。"""
    from javmem.application.intake.intake import SKIPPED_DIR

    if not archive.is_dir():
        return []
    found = []
    for path in sorted(archive.rglob("*.md")):
        relative = path.relative_to(archive)
        if (
            relative.parts[0] == SKIPPED_DIR
            or OLD_REVISION.search(path.name)
            or CONFLICT.search(path.name)
            or not path.is_file()
        ):
            continue
        found.append(path)
    return found


def conflict_copies(archive: Path) -> int:
    """归档里收件留下的冲突副本（`<包号>.conflict….md`）有几个：不收，报一句。"""
    return sum(1 for path in archive.rglob("*.md") if CONFLICT.search(path.name)) if archive.is_dir() else 0


def _rows(db_path: Path, sql: str) -> list[tuple[Any, ...]]:
    """一本账里查一句（只读，生 SQL：快照那本是原来的代码写的，不能拿这一份代码去升它）。"""
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return [tuple(row) for row in conn.execute(sql)]
    finally:
        conn.close()


def _versions(db_path: Path, sql: str) -> set[tuple[str, int]]:
    """一本账里查一句（包号, 第几版）。"""
    return {(str(row[0]), int(row[1])) for row in _rows(db_path, sql)}


def current_versions(db_path: Path) -> set[tuple[str, int]]:
    """一本账里现行、没撤回的（包号, 第几版）（只读，生 SQL）。"""
    return _versions(
        db_path, "SELECT packet_id, revision FROM packets WHERE state = 'current' AND withdrawn_at IS NULL"
    )


def _registered(db_path: Path) -> set[tuple[str, int]]:
    """一本账里登记过的（包号, 第几版），什么状态都算（只读，生 SQL）。"""
    return _versions(db_path, "SELECT packet_id, revision FROM packets")


def set_aside_old(failed_dir: Path, packet_ids: Collection[str], aside: Path) -> int:
    """收件拒了的旧版本（第六轮审阅新M）：这几个包在 failed/ 里的文件（包和说明，<包号>.md、<包号>_2.md、<包号>.error.txt……）
    挪到 aside，不留在新目录的 failed/（换上以后巡检会一直报）。回挪了几个文件。"""
    moved = 0
    if not failed_dir.is_dir() or not packet_ids:
        return moved
    names = [re.compile(rf"^{re.escape(packet_id)}(_\d+)?(\.md|\.error\.txt)$") for packet_id in packet_ids]
    for path in sorted(failed_dir.rglob("*")):
        if path.is_file() and any(name.match(path.name) for name in names):
            target = aside / path.relative_to(failed_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
            moved += 1
    return moved


def vacuum(path: Path) -> None:
    """整理一遍：拷来的结果库、向量缓存清掉撤回的以后，删掉的字不留在空页、日志里（照彻底删除）。"""
    conn = sqlite3.connect(path, timeout=60)
    try:
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


Version = tuple[int, str, bytes]  # (第几版, 包头的来源, 原样的字节)


def archive_versions(
    archive: Path, withdrawn: Collection[str], purged: Collection[tuple[str, int]] = ()
) -> tuple[dict[str, list[Version]], int]:
    """快照归档里每个包留着的各版，照版本先后：(包号 → [(第几版, 来源, 字节)]，跳过的撤回过的包有几个)。现行的 <包号>.md、
    替换下来的 <包号>.rN.md 都要：正式库当初就是一版一版收的，旧版本也登记进新账本，换上以后 purge --revision 照常删得掉
    （第五轮审阅新A1、A2；结果库里它的窗口一个都不为它删）。skipped/、冲突副本不要；撤回过的包号、彻底删除过的那一版不要。
    解析不了的停下：快照里的归档是收下过的，解析不了是坏了。"""
    from javmem.application.intake.intake import SKIPPED_DIR
    from javmem.domain.intake.packet.validate import parse_packet

    found: dict[str, list[Version]] = {}
    skipped: set[str] = set()
    if not archive.is_dir():
        return found, 0
    gone = {(str(packet_id), int(revision)) for packet_id, revision in purged}
    for path in sorted(archive.rglob("*.md")):
        relative = path.relative_to(archive)
        if relative.parts[0] == SKIPPED_DIR or CONFLICT.search(path.name) or not path.is_file():
            continue
        raw = path.read_bytes()
        try:  # 包头核文件名是不是 <包号>.md：替换下来的那一版去掉 .rN 再核
            header = parse_packet(raw, filename=OLD_REVISION.sub(".md", path.name)).header
        except Exception as error:  # noqa: BLE001 坏了的包不猜，停下
            raise Stop(EXIT_RUNTIME, f"快照归档里有一个包解析不了（{type(error).__name__}）：{path.name}") from None
        if header.packet_id in withdrawn:
            skipped.add(header.packet_id)
            continue
        if (header.packet_id, header.revision) not in gone:
            found.setdefault(header.packet_id, []).append((header.revision, header.source, raw))
    for versions in found.values():
        versions.sort(key=lambda version: version[0])
    return found, len(skipped)


def place_round(versions: Mapping[str, Sequence[Version]], index: int, inbox: Path) -> int:
    """第 index 轮：每个包放它第 index 早的那一版（一个包一轮只能放一版：文件名都是 <包号>.md，收件也不收比现行旧的），照包头的
    来源放进收件目录（先写 .tmp 再改名，和打包方投递一样）。回放了几个。"""
    placed = 0
    for packet_id, items in sorted(versions.items()):
        if index >= len(items):
            continue
        _revision, source, raw = items[index]
        folder = inbox / source
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / ".tmp"
        temporary.mkdir(exist_ok=True)
        part = temporary / f"{packet_id}.md"
        part.write_bytes(raw)
        os.replace(part, folder / f"{packet_id}.md")
        placed += 1
    for folder in inbox.glob("*/.tmp"):
        shutil.rmtree(folder, ignore_errors=True)
    return placed


_LIVE_PACKETS = (
    "FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
    " WHERE p.state = 'current' AND p.withdrawn_at IS NULL"
)


def withdrawn_lines_back(snapshot_db: Path, new_db: Path, corrected: Collection[str] = ()) -> dict[str, int]:
    """快照里撤回了、新账本里保不住的原话（只读，两本都不升）：{包号: 几句}。比的是归一以后的话（javmem.domain.intake.said：标点、空白、转发标记
    不算）。一句话从哪几样上认出来都只算一句：一，快照里撤回了的每一句（包号、时刻、原话），新账本里要还在、还是撤回的，一句不少：两句
    并一句、一句拆两句都数得到（补包把它删掉的也算，要原样留着）。二，同一句原话没撤回的不能比快照里多：撤回的那句留着、另加一行别人说的
    也算。三，补包（corrected）里没撤回的话，现行那一版里没有的，不能是这个包里以前单条撤回过的（老版本里撤回的、现行那一版里已经没有了）：
    照撤回了的话的指纹认，不带说话人；指纹没记是哪个包的（以前的代码记的），当是这个包。

    因为 Bot 又说了一遍才挡下的、跟着它标上的不在里头：它们照规矩认（javmem.application.governance.repeats），新账本已经整个认过一遍，补包改成主人说的就该放回来。
    挪走撤的（MOVED_CAUSE：批注挪了格、删了重写，新的那条还说着，D496、D500）在里头：它是照撤回记录导进来标的，新账本不会自己重认，
    跟主人点名撤回的一样要原样在（D482 第十五节第 4 条：原来带 cause 的一律不算，导丢了也不停）。"""
    from javmem.application.governance.withdraw import quote_key, withdrawn_text_hash
    from javmem.domain.intake.said import said
    from javmem.infrastructure.storage.raw_index import MOVED_CAUSE, covered, sentence_hash

    def lines(db: sqlite3.Connection) -> tuple[Counter, Counter, Counter, dict]:  # type: ignore[type-arg]
        """(主人撤回的（连挪走撤的）、引用行，标着撤回的全部, 没撤回的 (包号, 话), 补包里没撤回的 (包号, 话) → 原话)。"""
        caused: dict[
            str, set[tuple[str, str]]
        ] = {}  # 照规矩认、新账本会重认的（Bot 复述挡下的、跟着标的）；挪走撤的不算
        for packet_id, mail, hashed in db.execute(
            "SELECT packet_id, message_id, sentence_hash FROM withdrawn_sentences"
            " WHERE cause IS NOT NULL AND cause != ?",
            (MOVED_CAUSE,),
        ):
            caused.setdefault(packet_id, set()).add((mail, hashed))
        owners, marked, live, texts = Counter(), Counter(), Counter(), {}  # type: ignore[var-annotated]
        for packet_id, when, text, speaker, mail, quoted, gone in db.execute(
            f"SELECT s.packet_id, s.said_at_epoch, s.text, s.speaker, s.message_id, s.quoted, s.withdrawn_at IS NOT NULL {_LIVE_PACKETS}"
            " AND (s.withdrawn_at IS NOT NULL OR s.packet_id IN (SELECT packet_id FROM withdrawn_sentences)"
            " OR s.packet_id IN (SELECT value FROM json_each(?)))",
            (json.dumps(sorted(corrected)),),
        ):
            key = said(text).key
            if not gone:
                live[packet_id, key] += 1
                if packet_id in corrected:
                    texts[packet_id, key] = text
                continue
            marked[packet_id, when, key] += 1
            if quoted or not covered(caused.get(packet_id, set()), mail, sentence_hash(speaker, text)):
                owners[packet_id, when, key] += 1
        return owners, marked, live, texts

    old = sqlite3.connect(f"{snapshot_db.resolve().as_uri()}?mode=ro", uri=True)
    new = sqlite3.connect(f"{new_db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        (owners, _, was, _), (_, marked, now, texts) = lines(old), lines(new)
        places: dict[str, set[str]] = {}  # 单条撤回过的话的指纹 → 哪几个包里的
        for (key,) in new.execute(
            "SELECT key_hash FROM withdrawn_texts WHERE cause IS NULL"
            " AND (key_hash LIKE 'named::%' OR key_hash NOT LIKE '%:%')"
        ):
            plain, _, packet_id = key.removeprefix("named::").partition(":")
            places.setdefault(plain, set()).update({packet_id} - {""})
    finally:
        old.close()
        new.close()
    lost, more, again = Counter(), Counter(), Counter()  # type: ignore[var-annotated] # (包号, 话) → 几句
    for (packet_id, _when, key), count in (owners - marked).items():
        lost[packet_id, key] += count
    for one in {(packet_id, key) for packet_id, _when, key in owners}:
        if now[one] > was[one]:
            more[one] = now[one] - was[one]
    for one, text in texts.items():
        found = places.get(withdrawn_text_hash(quote_key(text)))
        if now[one] > was[one] and found is not None and (not found or one[0] in found):
            again[one] = now[one] - was[one]
    back: dict[str, int] = {}
    for one in lost.keys() | more.keys() | again.keys():
        back[str(one[0])] = back.get(str(one[0]), 0) + max(lost[one], more[one], again[one])
    return back


def settle_repeats(settings: Settings, name: str, snapshot_db: Path) -> None:
    """各版都收完了：现行的包整个认一遍，Bot 又说了撤回过的话的挡住（javmem.application.governance.repeats）。一轮一轮收的时候，中间那一版里算数的话，最后一版里可能
    已经没有了，那会儿放回来的要再挡上；最后一版收进来以前说的，照快照里那一版让位的时刻认，还是算数。"""
    from javmem.application.governance import repeats
    from javmem.application.governance.withdraw import WithdrawReport, settle_all
    from javmem.infrastructure.storage.ledger import open_ledger, transaction
    from javmem.shared.runtime.timeutil import iso

    old = sqlite3.connect(f"{snapshot_db.resolve().as_uri()}?mode=ro", uri=True)
    conn = open_ledger(settings.library(name))
    try:
        with transaction(conn):
            repeats.replaced_at(conn, old)
            settle_all(conn, settings, iso(settings.now()), WithdrawReport(name))
    finally:
        conn.close()
        old.close()


def _unkept(name: str, back: Mapping[str, int], corrected: Collection[str]) -> str:
    """撤回那一核停下时说的：哪个包几句、怎么办。release.py 照退出码 2 加“补包”两个字叫人改好补包、换编号，所以毛病不在补包里的
    不提补包（审阅 -2 低 4）。"""

    def told(items: Mapping[str, int]) -> str:
        more = f"，还有 {len(items) - 10} 个包" if len(items) > PACKET_PREVIEW_LIMIT else ""
        return "、".join(f"{packet_id} {count} 句" for packet_id, count in sorted(items.items())[:10]) + more

    ours = {packet_id: count for packet_id, count in back.items() if packet_id in corrected}
    rest = {packet_id: count for packet_id, count in back.items() if packet_id not in corrected}
    parts = []
    if ours:
        parts.append(
            f"补包动了撤回过的原话（{told(ours)}）：换了说话人、动了一个标点、删掉，撤回记录都认不出来，那句会跟着回来。那几句照快照里"
            "的样子原样留着（说话人、时刻、原话一个字都别动），换一个新的 --to 再建"
        )
    if rest:
        parts.append(
            f"撤回过的原话没照样撤回着（{told(rest)}）：撤回记录没照上，收件或者导入出了毛病，先别换，看 {STATE_DIR}/{STEPS_LOG}"
        )
    return f"{name} 库{'；'.join(parts)}。还没抽、没发给模型"


def _left_in(inbox: Path) -> int:
    return sum(1 for path in inbox.rglob("*.md") if ".tmp" not in path.parts) if inbox.is_dir() else 0


def _failed_files(failed: Path) -> int:
    return sum(1 for path in failed.rglob("*") if path.is_file()) if failed.is_dir() else 0


def _current_count(db_path: Path) -> int:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return int(conn.execute("SELECT count(*) FROM packets WHERE state = 'current'").fetchone()[0])
    finally:
        conn.close()


_DRY = re.compile(r"(\d+) 个窗口：存过的 (\d+)，.*?要调的 (\d+)，一共 (\d+) 字")


def parse_dry_run(text: str) -> dict[str, int] | None:
    """extract --dry-run 打的那一行：一共几个窗口、存过的、要调的、要调的一共多少字。"""
    found = _DRY.search(text)
    if found is None:
        return None
    windows, stored, to_call, chars = (int(value) for value in found.groups())
    return {"windows": windows, "stored": stored, "to_call": to_call, "chars": chars}


def _read_json(path: Path) -> dict[str, object]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# ---------- 整条 ----------


def run_rebuild(args: argparse.Namespace, settings: Settings, out: Out = print) -> int:
    """执行账本重建命令并返回退出码。"""
    report = Report()
    state: dict[str, object] = {}
    try:
        plan = make_plan(args, settings)
        report.snapshot, report.target = plan.snapshot_id[:12], str(plan.target)
        state = load_state(plan, args.tag)
        report.tag = str(state["tag"])
        plan.target.mkdir(parents=True, exist_ok=True)
        save_state(plan.target, state)
        _build(plan, state, args, report, out)
    except ConfigError as error:
        report.exit = EXIT_CONFIG
        report.problems.append(str(error))
    except Stop as stop:
        report.exit = stop.exit
        report.problems.append(stop.why)
    except (OSError, sqlite3.Error) as error:  # 新的数据目录、快照读写不了：停下，记着的步数不动，修好了接着建
        report.exit = EXIT_RUNTIME
        report.problems.append(f"读写出错（{type(error).__name__}）：{error}")
    info = state.get("info")
    report.libraries = dict(info) if isinstance(info, dict) else {}
    found = state.get("attention") or {}
    if isinstance(found, (list, dict)):
        report.attention = [str(line) for line in (found.values() if isinstance(found, dict) else found)]
    else:
        report.exit = EXIT_CONFIG
        report.problems.append("重建状态中的提醒列表格式无效")
    _finish(args, report, out)
    return report.exit


def _build(plan: Plan, state: dict[str, object], args: argparse.Namespace, report: Report, out: Out) -> None:
    """先后（审阅第二轮改过）：两个库都先导撤回记录、收完包 → 拷结果库、只在结果库里照新账本清一遍（不动账本：这时还没有
    抽出来写进去的说法，清的时候不会碰到）→ 两个库抽取、写账 → 合并记录补生效、导冻结和决定、带巡检标的“看过了”
    → 清向量缓存、整理文件。"""
    log = plan.target / STATE_DIR / STEPS_LOG
    env = child_env(plan.target)
    target_settings = Settings.from_env(env)
    staged = replace(target_settings, data_dir=plan.source / "data")
    out(
        f"整本重建：快照 {plan.snapshot_id[:12]}，建到 {plan.target}，标签 {state['tag']}，库 {'、'.join(plan.libraries)}"
        + (f"，补包 {len(plan.corrections)} 个" if plan.corrections else "")
    )
    if not state.get("init"):
        _check(javmem(env, log, "init")[0], "init")
        state["init"] = True
        save_state(plan.target, state)
    for name in plan.libraries:
        _collect(plan, state, env, log, name, target_settings, staged)
    if not state.get("caches"):
        state["caches_copied"] = copy_caches(plan.caches, plan.target, plan.source / "data")
        state["caches"] = True
        save_state(plan.target, state)
    snapshot_libraries = [
        name for name in libraries_in(plan.source) if (plan.source / "exports" / f"withdrawals-{name}.json").is_file()
    ]  # 没建的库的窗口也在结果库里
    if not state.get("scrubbed"):
        withdrawn = {packet for name in snapshot_libraries for packet in _withdrawn_ids(plan.source, name)}
        state["scrubbed"] = scrub_store(
            plan.target, target_settings, purged_revisions(plan.source, snapshot_libraries), withdrawn
        )
        save_state(plan.target, state)
    if not state.get("soft_scrubbed"):
        state["soft_scrubbed"] = {
            "verdicts": scrub_soft(
                plan.target, target_settings, [staged.library(name).db_path for name in snapshot_libraries]
            )
        }
        save_state(plan.target, state)
    for name in plan.libraries:
        info = _info(state, name)
        if args.dry_run:
            code, text = javmem(env, log, "extract", "--library", name, "--dry-run")
            _check(code, "空跑抽取", name)
            info["dry_run"] = parse_dry_run(text) or {}
            _attention(
                state,
                f"{name}:dry_run",
                None if info["dry_run"] else f"{name} 库空跑的数没认出来（看 {STATE_DIR}/{STEPS_LOG}）",
            )
            continue
        done = _done(state, name)
        if "extract" not in done:
            _extract(plan, state, args, env, log, name, info, report)
            done.append("extract")
            save_state(plan.target, state)
        if "write" not in done:
            _write(plan, state, args, env, log, name, info, report)
            done.append("write")
            save_state(plan.target, state)
    if args.dry_run:
        report.stopped = "dry_run"
        report.exit = EXIT_ATTENTION
        return
    for name in plan.libraries:
        _finish_library(plan, state, env, log, name, target_settings)
    if not state.get("vectors_cleaned"):
        state["vectors_cleaned"] = clean_vectors(plan.target, target_settings)
        save_state(plan.target, state)
    if not state.get("vacuumed"):
        for relative in (*COPIED, SOFT_FILE):
            if (plan.target / relative).is_file():
                vacuum(plan.target / relative)
        state["vacuumed"] = True
    if (
        "entries" not in state
    ):  # 建完的时候有哪几样：对调以前照着核，少了一样都不换（复核 m57b 低5）。只记头一回，后来丢了的看得出
        from javmem.application.operations.release import SWAP_ENTRIES

        state["entries"] = [name for name in SWAP_ENTRIES if (plan.target / name).exists()]
    report.finished = True
    state["finished"] = True
    save_state(plan.target, state)
    report.exit = EXIT_ATTENTION if state.get("attention") else EXIT_OK


def _info(state: dict[str, object], name: str) -> dict[str, object]:
    return _state_section(_state_section(state, "info"), name)


def _collect(
    plan: Plan,
    state: dict[str, object],
    env: Mapping[str, str],
    log: Path,
    name: str,
    target_settings: Settings,
    staged: Settings,
) -> None:
    """一个库：导撤回记录（收包以前，撤回过的包号照样不收）、收快照归档里的现行包，核一个不少。"""
    from javmem.domain.intake.packet import content_hash

    library = target_settings.library(name)
    done = _done(state, name)
    info = _info(state, name)
    if "withdrawals" not in done:
        records = plan.target / STATE_DIR / f"withdrawals-{name}.json"
        records.write_text(
            json.dumps(_with_fingerprints(plan.source, staged, name), ensure_ascii=False), encoding="utf-8"
        )
        _check(javmem(env, log, "withdraw", "--library", name, "--import", str(records))[0], "导撤回记录", name)
        done.append("withdrawals")
        save_state(plan.target, state)
    if "packets" not in done:
        versions, skipped = archive_versions(
            staged.library(name).archive, _withdrawn_ids(plan.source, name), purged_revisions(plan.source, [name])
        )
        fixes = {
            one.packet_id: one for one in plan.corrections if one.library == name
        }  # 补包：排在各版后面收（make_plan 核过）
        for packet_id, one in fixes.items():
            versions.setdefault(packet_id, []).append((one.revision, one.source, one.raw))
        rejected: list[str] = []
        for index in range(max((len(items) for items in versions.values()), default=0)):
            # 一轮一轮收：先每个包最早留着的那一版，收完再放下一版（替换下来的照正式库当初那样让位、登记成旧版本）
            place_round(versions, index, library.inbox)
            code, _ = javmem(
                env, log, "intake", "--outward-rebuild"
            )  # 明说才放的小包照归档收（放出清单导回以后每一轮照指纹核）
            if code == EXIT_BUSY:
                _check(code, "收件", name)
            # 旧版本（不是这个包最后那一版）照今天的登记表、今天的代码收，被拒了的不停整本重建（第六轮审阅新M）：它当初是照当时的
            # 规矩收的，后来发的新版本好好的；挪出 failed/、记成要看。现行那一版被拒的照常停
            registered = _registered(library.db_path)
            old_ones = [
                (packet_id, items[index][0])
                for packet_id, items in versions.items()
                if index < len(items) - 1 and (packet_id, items[index][0]) not in registered
            ]
            if old_ones:
                set_aside_old(
                    target_settings.failed_dir,
                    {packet_id for packet_id, _ in old_ones},
                    plan.target / STATE_DIR / f"old-rejected-{name}",
                )
                rejected += [f"{packet_id} 第 {revision} 版" for packet_id, revision in old_ones]
            left, failed = _left_in(library.inbox), _failed_files(target_settings.failed_dir)
            if code not in (EXIT_OK, EXIT_ATTENTION) or left or failed:
                raise Stop(
                    EXIT_RUNTIME,
                    f"{name} 库收包没收全（第 {index + 1} 轮）：收件目录里剩 {left} 个，failed/ 里 {failed} 个"
                    f"（收件退出码 {code}；被拒的原因在 failed/）",
                )
        placed, older = len(versions), sum(len(items) - 1 for items in versions.values())
        current = _current_count(library.db_path)
        if current != placed:
            raise Stop(EXIT_RUNTIME, f"{name} 库收包没收全：现行的放进去 {placed} 个，账本里现行的 {current} 个")
        # 快照那本账里现行、没撤回的包，一个都不能少，现行的也要是同一版（归档里少了现行那一版的文件，旧版本会被当成现行的收进来：
        # 照（包号, 第几版）比，第六轮审阅新K）
        withdrawn_ids = _withdrawn_ids(plan.source, name)
        expected = {
            (packet_id, fixes[packet_id].revision if packet_id in fixes else revision)
            for packet_id, revision in current_versions(staged.library(name).db_path)
            if packet_id not in withdrawn_ids
        }
        missing = sorted(expected - current_versions(library.db_path))
        if missing:
            raise Stop(
                EXIT_RUNTIME,
                f"{name} 库有 {len(missing)} 个现行的包没照快照那一版收进来（快照归档里没有那一版的文件）："
                f"{'、'.join(f'{packet_id} 第 {revision} 版' for packet_id, revision in missing[:10])}",
            )
        # 归档里已经有同一版的，收件当成收过了跳过补包（拍快照正好落在收件归档了、还没转正的那一下）：比内容的指纹
        stored = {
            str(packet_id): digest
            for packet_id, digest in _rows(
                library.db_path, "SELECT packet_id, content_hash FROM packets WHERE state = 'current'"
            )
        }
        shadowed = sorted(
            packet_id for packet_id, one in fixes.items() if stored.get(packet_id) != content_hash(one.raw)
        )
        if shadowed:  # 2：快照没换，再跑多少回都一样（审阅 -2 低 4）
            raise Stop(
                EXIT_CONFIG,
                f"{name} 库有 {len(shadowed)} 个补包没收成现行的，内容对不上（快照归档里已经有同一版？）："
                f"{'、'.join(shadowed[:10])}",
            )
        settle_repeats(target_settings, name, staged.library(name).db_path)
        back = withdrawn_lines_back(staged.library(name).db_path, library.db_path, fixes)  # 抽取以前：一句都不发给模型
        if back:
            raise Stop(EXIT_CONFIG, _unkept(name, back, fixes))
        _attention(
            state,
            f"{name}:old_revisions",
            f"{name} 库有 {len(rejected)} 个替换下来的旧版本今天的登记表不收（{'、'.join(rejected[:10])}）：没登记进新账本，"
            f"文件在 {STATE_DIR}/old-rejected-{name}/；它们在结果库里的窗口换上以后 purge --revision 删不了（要删先在正式库删）"
            if rejected
            else None,
        )
        conflicts = conflict_copies(staged.library(name).archive)
        _attention(
            state,
            f"{name}:packets",
            f"{name} 库归档里有 {conflicts} 个收件留下的冲突副本（.conflict），不是现行版本，没收"
            if conflicts
            else None,
        )
        _state_section(state, "placed")[name] = {
            "packets": placed,
            "old_revisions": older,  # type: ignore[union-attr]
            "withdrawn_skipped": skipped,
            **({"corrected": len(fixes)} if fixes else {}),
        }
        done.append("packets")
        save_state(plan.target, state)
    info.update(_state_section(_state_section(state, "placed"), name))


def _finish_library(
    plan: Plan, state: dict[str, object], env: Mapping[str, str], log: Path, name: str, target_settings: Settings
) -> None:
    """一个库：合并记录补生效（没配别名表的没有）、导冻结和决定（报告子进程直接写文件；头一回的不盖）、带巡检标的“看过了”
    （12-10：照快照里那一本带，换上以后巡检报的 daily 缺口、警告和换以前一样；边界变了的照报、记几条，真不报了的记成要看）。"""
    done = _done(state, name)
    info = _info(state, name)
    if "entities" not in done:
        if target_settings.lexicon_file is None:  # 没配别名表就没有合并记录（它写在别名表旁边）：没有要补的
            info["entities"] = "没配别名表，没有合并记录"
        else:
            _check(javmem(env, log, "entities", "--library", name, "--sync")[0], "合并记录补生效", name)
        done.append("entities")
        save_state(plan.target, state)
    if "decisions" not in done:
        decisions = plan.source / "exports" / f"decisions-{name}.json"
        first = plan.target / STATE_DIR / f"decisions-{name}.txt"
        report_file = first
        if first.exists():  # 上一回跑到导决定了：头一回的报告（补回来、没搬的那几条）留着，这一回的另放
            report_file = first.with_name(f"decisions-{name}.rerun.txt")
        code, _ = javmem(env, log, "review", "--library", name, "--import", str(decisions), stdout_file=report_file)
        text = report_file.read_text(encoding="utf-8") if report_file.is_file() else ""
        if code not in (EXIT_OK, EXIT_ATTENTION):  # 2、3、4 照传，别的当 5
            _check(code, "导冻结和决定", name)
        if "导回：" in text:  # 导完的总会打这一行：照退出码认有没有要看的
            line: str | None = (
                f"{name} 库冻结和决定导回来有要看的（认不出来、补回来、没搬的：看 {STATE_DIR}/{report_file.name}）"
                if code == EXIT_ATTENTION
                else None
            )
        elif report_file != first and any(_carried(target_settings.library(name).db_path)):
            # 第二回被拒、新账本里确实有导进来的冻结标记、定过的决定（导入拒绝用的就是这一条）：上一回其实导完了，只是没记上
            # 就断了。不知道那一回有没有要看的，照有算，指头一回的报告（第三轮审阅新-3）
            report_file.unlink(missing_ok=True)
            line = (
                f"{name} 库冻结和决定上一回导完、没记上就断了：看 {STATE_DIR}/{first.name}"
                "（头一回的报告；认不出来、补回来、没搬的在那里）"
            )
        else:  # 没打“导回：”、新账本里也没导进来的：导入崩了（第四轮审阅新B），一条都没导进去，不能算建完
            raise Stop(
                EXIT_RUNTIME,
                f"{name} 库导冻结和决定出错（退出码 {code}，没打“导回：”那一行，新账本里也没有导进来的"
                f"冻结标记、决定）：一条都没导进去，看 {STATE_DIR}/{STEPS_LOG}",
            )
        _attention(state, f"{name}:decisions", line)
        done.append("decisions")
        save_state(plan.target, state)
    if "acks" not in done:
        snapshot_db = replace(target_settings, data_dir=plan.source / "data").library(name).db_path
        carried = carry_acks(snapshot_db, target_settings, name)
        # 换上以后巡检报的缺口还会和换以前不一样的：边界变了的（旧的没看过的缺口并进了新账本里还在报的一段）照报，只记几条，
        # 不拦（造的包天和天之间都差半小时，正式库也常这样，撤回一包就会变）；真不报了的（第一个、最后一个 daily 包撤回过，挨着它）
        # 记成要看，说清哪几段（复核 m56 中1）。警告报的多了、少了也记几条（低7）
        info["acks"] = {
            "gaps": carried.gaps,
            "covered": carried.covered,
            "warnings": carried.warnings,
            "more": len(carried.more),
            "reshaped": len(carried.reshaped),
            "silenced": len(carried.silenced),
            "warnings_more": carried.warnings_more,
            "warnings_less": carried.warnings_less,
        }
        # 复核 m56b 低E、低F：真不报了的缺口一段不落都记下（只有来源和起止）；换上以后不再报的警告记是哪几条（种类、包号、第几版、
        # 第几行，不带细节），release.py build 照它打出来，写卡的人换以前就看得到。警告不拦：都是收件当时记的（撤回过的包号又来了
        # 这类），整本重建不会再记，换以前巡检一直在报。撤回一个包的时候它自己的警告当场就标成处理过了，不会出现在这里（m57 低8）
        info["acks_silenced"] = [[gap.source, gap.start, gap.end] for gap in carried.silenced]
        info["acks_warnings_gone"] = [list(item) for item in carried.warnings_gone]
        _attention(state, f"{name}:acks", silenced_line(name, carried.silenced))
        done.append("acks")
        save_state(plan.target, state)


def carry_acks(snapshot_db: Path, settings: Settings, name: str) -> AckCarry:
    """巡检标的“看过了”从快照那一本（只读）带进新账本（patrol.carry_acks，新账本这边一个事务）。快照里没有这个库的账本的，
    没有要带的。"""
    from javmem.application.operations.patrol import AckCarry, hidden_kinds
    from javmem.application.operations.patrol import carry_acks as carry
    from javmem.infrastructure.storage.ledger import connect_readonly, open_ledger, transaction
    from javmem.shared.runtime.timeutil import iso

    if not snapshot_db.is_file():
        return AckCarry()
    old = connect_readonly(snapshot_db)
    try:
        new = open_ledger(settings.library(name))
        try:
            with transaction(new):
                return carry(old, new, iso(settings.now()), hidden_kinds(settings))
        finally:
            new.close()
    finally:
        old.close()


def silenced_line(name: str, silenced: Sequence[Gap]) -> str | None:
    """换上以后巡检真不报了的没看过的缺口（复核 m56 中1）：说清是哪几段，主人看过点头再换；没有的回 None。"""
    if not silenced:
        return None
    shown = "；".join(f"{gap.source} {gap.start} 到 {gap.end}" for gap in silenced[:5])
    rest = (
        f"，还有 {len(silenced) - 5} 段（全部的来源和起止记在 {STATE_DIR}/state.json、--json 报告里，叫 acks_silenced）"
        if len(silenced) > WARNING_PREVIEW_LIMIT
        else ""
    )
    return (
        f"{name} 库有 {len(silenced)} 段没看过的 daily 缺口，换上以后巡检不报了（新账本里没有跟它重叠的缺口；多半是这个来源"
        f"第一个或最后一个 daily 包撤回过、挨着它，归档里的孤儿把它整段盖住也会这样）：{shown}{rest}。换以前记下来，要查的换完"
        "照这几段去查"
    )


def _carried(db_path: Path) -> tuple[int, int]:
    """新账本里已经有的冻结标记、定过的决定（和导入拒导照的同一条，decisions.carried）；只读。"""
    from javmem.application.governance.decisions import carried
    from javmem.infrastructure.storage.ledger import connect_readonly

    conn = connect_readonly(db_path)
    try:
        return carried(conn)
    finally:
        conn.close()


def _records(source: Path, library: str) -> dict[str, object]:
    path = source / "exports" / f"withdrawals-{library}.json"
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Stop(EXIT_CONFIG, f"快照里 {library} 库的撤回清单读不了") from None
    if not isinstance(records, dict):
        raise Stop(EXIT_CONFIG, f"快照里 {library} 库的撤回清单样子不对")
    return records


def _with_fingerprints(source: Path, staged: Settings, library: str) -> dict[str, object]:
    """快照里那份撤回清单，补上认“Bot 又说了一遍”的指纹（javmem.application.governance.repeats，D343）和记下指纹的时刻：清单是以前的代码导的就没有。撤回了的包
    不再收进新账本，以后算不出来，所以照快照账本里的原文现算（只读，不升）。"""
    from javmem.application.governance.repeats import bot_names, fingerprints

    records, snapshot_db = _records(source, library), staged.library(library).db_path
    texts = records.get("texts")
    if not isinstance(texts, list) or not snapshot_db.is_file():  # 样子不对的照原样给，导的那一步会说
        return records
    conn = sqlite3.connect(f"{snapshot_db.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        when = {row[0]: row[1] for row in conn.execute("SELECT key_hash, withdrawn_at FROM withdrawn_texts")}
        known = {one["key_hash"] for one in texts if isinstance(one, dict) and "key_hash" in one}
        records["texts"] = [
            {"withdrawn_at": when.get(one.get("key_hash")), **one} if isinstance(one, dict) else one for one in texts
        ] + [
            {"key_hash": key, "cause": cause, "withdrawn_at": moment}
            for key, (cause, moment) in {
                key: (cause, moment) for key, cause, moment in fingerprints(conn, bot_names(staged))
            }.items()
            if key not in known
        ]
    finally:
        conn.close()
    return records


def purged_revisions(source: Path, libraries: Sequence[str]) -> set[tuple[str, int]]:
    """快照导出的撤回记录里彻底删除过的每一版（包号, 第几版；单删替换下来的旧版本也在里面）。要清哪几版照它，不在结果库里
    现算：清到一半停了再跑，算出来的还是这几版（第三轮审阅新-1）。"""
    found: set[tuple[str, int]] = set()
    for name in libraries:
        revisions = _records(source, name).get("revisions", [])
        if not isinstance(revisions, list):
            raise Stop(EXIT_CONFIG, f"快照里 {name} 库的撤回清单样子不对（revisions）")
        for item in revisions:
            if isinstance(item, dict) and item.get("packet_id") is not None and item.get("revision") is not None:
                found.add((str(item["packet_id"]), int(item["revision"])))
    return found


def scrub_store(
    target: Path, settings: Settings, purged: Collection[tuple[str, int]] = (), withdrawn: Collection[str] = ()
) -> dict[str, int]:
    """拷来的结果库照撤回记录清一遍，只动结果库、不动账本（审阅第一轮 S1、第二轮 S1、M1，第三轮新-1、新-2）：--caches 可能
    比快照旧，里面有后来撤回了的包、彻底删除了的旧版本、撤回了的句子。窗口里装着撤回了的包、彻底删除过的那一版（purged：
    快照导出的撤回记录里的，不在结果库里现算），或者有撤回了的句子的，整个窗口连同只被它用的结果、判定、标注删掉；从这些
    内容里学来的名字、没有窗口的标注也删（和撤回时一样的那几个函数，只是不去改回排队、删账本里的说法：这时还一条说法都没写）。
    替换下来、没删的旧版本照正式库的做法留着：别的包接着它的窗口、跨它的往来串，键没变的还用得上，删了要花钱重抽。
    withdrawn：快照里撤回过的包号（几个库的都算，没建的那个库的窗口也在这个结果库里）。"""
    from javmem.application.governance.withdraw import withdrawn_in
    from javmem.infrastructure.storage.ledger import connect_readonly
    from javmem.infrastructure.storage.store import ResultStore

    store_file = target / "l3" / "l3.db"
    if not store_file.is_file():
        return {"windows": 0, "results": 0, "purged_revisions": len(purged)}
    packets: set[str] = set(withdrawn)
    sentences: set[str] = set()
    for library in settings.libraries():
        if not library.db_path.is_file():
            continue
        conn = connect_readonly(library.db_path)
        try:
            withdrawn_packets, withdrawn_sentences, _ = withdrawn_in(conn)
            packets |= withdrawn_packets
            sentences |= withdrawn_sentences
        finally:
            conn.close()
    with ResultStore(store_file.parent, exclusive=True) as store:
        found = store.doomed_windows(packets=packets, sentences=sentences, revisions=purged)
        results = store.forget(
            [(one.window_id, one.cache_key) for one in found], packets=packets, sentences=sentences, revisions=purged
        )
    return {"windows": len(found), "results": results, "purged_revisions": len(purged)}


def scrub_soft(target: Path, settings: Settings, snapshot_ledgers: Sequence[Path]) -> int:
    """拷来的 soft.db 照快照那几本账清一遍（第三轮审阅新-6）：正式库撤回时软变化判定正在跑，那一回没清成，还没接着清就拍了
    快照的，带着撤回原话的判定会跟进来；新账本里整包撤回的包没有原文句，以后撤回、彻底删除都认不出它。快照那本账里撤回了的
    包的原文句还在，照撤回时的写法（withdraw.soft_texts）找、删（secure_delete 开着，最后整理文件时 VACUUM）。回删了几条。"""
    from javmem.application.extraction.soft.verdicts import SoftStore
    from javmem.application.governance.withdraw import soft_doomed, soft_texts
    from javmem.infrastructure.storage.ledger import connect_readonly

    if not (target / SOFT_FILE).is_file():
        return 0
    texts: set[str] = set()
    for db_path in snapshot_ledgers:
        conn = connect_readonly(db_path)
        try:
            texts |= soft_texts(conn, settings)
        finally:
            conn.close()
    if not texts:
        return 0
    with SoftStore((target / SOFT_FILE).parent, exclusive=True) as soft:
        doomed = soft_doomed(soft, texts)
        return soft.delete_verdicts(doomed) if doomed else 0


def clean_vectors(target: Path, settings: Settings) -> int:
    """向量缓存只留新账本里事实、说法还用着的文字（和撤回时一样；没接主图，关系那一句的向量不留，换上以后主图整张装时重算）。
    缓存里只有文字的指纹和向量，没有字。"""
    from javmem.application.governance.withdraw import clean_vectors

    return clean_vectors(settings, target / "vectors")


def _attention(state: dict[str, object], key: str, line: str | None) -> None:
    """要人看的照“哪个库哪一步”记进 state（接着建的那一回也报得出来）；那一步再跑一回就照那一回的结果换掉，
    line 是 None 就是这一回没有要看的（一时的失败再跑好了，不留着）。"""
    found = state.setdefault("attention", {})
    assert isinstance(found, dict)
    if line is None:
        found.pop(key, None)
    else:
        found[key] = line


def _extract(
    plan: Plan,
    state: dict[str, object],
    args: argparse.Namespace,
    env: Mapping[str, str],
    log: Path,
    name: str,
    info: dict[str, object],
    report: Report,
) -> None:
    """抽取：封顶、到点停下的、还有没开始的窗口算没建完（再跑接着抽）；没抽成的窗口（拒答、太长这类，重调也没用）记成
    要看的、往下写账（写账把挡住的包标成 failed，和原来那一份一样处理）。"""
    summary = plan.target / STATE_DIR / f"extract-{name}.json"
    summary.unlink(missing_ok=True)
    extract = ["extract", "--library", name, "--tag", str(state["tag"]), "--summary", str(summary)]
    if args.budget is not None:
        extract += ["--budget", str(args.budget)]
    if args.max_minutes is not None:
        extract += ["--max-minutes", str(args.max_minutes)]
    if args.fake:
        extract.append("--fake")
    code, _ = javmem(env, log, *extract)
    found = _read_json(summary)
    this_run = found.get("this_run") if isinstance(found.get("this_run"), dict) else {}
    assert isinstance(this_run, dict)
    info["extract"] = {
        "windows": found.get("windows"),
        "done": found.get("done"),
        "missing": found.get("missing"),
        "calls": found.get("calls"),
        "new": this_run.get("done"),
        "cached": this_run.get("cached"),
        "failed": this_run.get("failed"),
        "stopped": found.get("stopped"),
    }
    if code not in (EXIT_OK, EXIT_ATTENTION) or not found:
        _check(
            code if code not in (EXIT_OK, EXIT_ATTENTION) else EXIT_RUNTIME,
            "抽取（没有摘要）" if not found else "抽取",
            name,
        )
    if found.get("stopped") or int(this_run.get("not_started") or 0):
        report.stopped = str(found.get("stopped") or "not_started")
        raise Stop(
            EXIT_ATTENTION,
            f"{name} 库没抽完（{report.stopped}；还没有结果的窗口 {found.get('missing')} 个）：再跑一遍接着抽",
        )
    failed = int(this_run.get("failed") or 0)
    _attention(
        state,
        f"{name}:extract",
        f"{name} 库有 {failed} 个窗口这一回没抽成（{this_run.get('failed_by')}）：写账会把挡住的包标成 failed"
        if failed
        else None,
    )


def _write(
    plan: Plan,
    state: dict[str, object],
    args: argparse.Namespace,
    env: Mapping[str, str],
    log: Path,
    name: str,
    info: dict[str, object],
    report: Report,
) -> None:
    """写账：还有包在等结果（重调还有用的）算没建完；标成 failed 的包（重调也没用）记成要看的。"""
    summary = plan.target / STATE_DIR / f"write-{name}.json"
    summary.unlink(missing_ok=True)
    write = ["write", "--library", name, "--tag", f"{state['tag']}-vectors", "--summary", str(summary)]
    if args.fake:
        write.append("--fake")
    if args.fake_embeddings:
        write.append("--fake-embeddings")
    code, _ = javmem(env, log, *write)
    found = _read_json(summary)
    this_run = found.get("this_run") if isinstance(found.get("this_run"), dict) else {}
    assert isinstance(this_run, dict)
    waiting = int(this_run.get("packets_waiting") or 0)
    failed = int(this_run.get("packets_failed") or 0)
    unjudged = int(this_run.get("windows_without_judgment") or 0) + int(this_run.get("windows_without_recheck") or 0)
    info["write"] = {
        "windows": this_run.get("windows"),
        "written": this_run.get("windows_written"),
        "without_result": this_run.get("windows_without_result"),
        "packets_done": this_run.get("packets_done"),
        "packets_waiting": waiting,
        "packets_failed": failed,
    }
    if code not in (EXIT_OK, EXIT_ATTENTION) or not found:
        _check(
            code if code not in (EXIT_OK, EXIT_ATTENTION) else EXIT_RUNTIME,
            "写账（没有摘要）" if not found else "写账",
            name,
        )
    broken = this_run.get("windows_write_failed")
    if (
        isinstance(broken, dict) and broken
    ):  # H3.23 A6：别的窗口照写了，可后面导主人的决定要对着写全了的账，不能缺着几段往下走
        report.stopped = "write_failed"
        listed = "、".join(f"{what} {count}" for what, count in sorted(broken.items()))
        raise Stop(
            EXIT_RUNTIME,
            f"{name} 库写账出错，{sum(broken.values())} 个窗口没写（{listed}）：导决定要对着写全了的账，停在这里；"
            "修好程序再跑一遍，接着写",
        )
    if waiting > failed or unjudged:
        report.stopped = "write_waiting"
        done = _done(state, name)
        if "extract" in done:  # 再跑一遍要从抽取接着来，不然只会一遍遍重写
            done.remove("extract")
        save_state(plan.target, state)
        raise Stop(
            EXIT_ATTENTION,
            f"{name} 库写账还有包在等结果（排队的 {waiting} 个，其中标成 failed 的 {failed} 个；"
            f"判断、复核没判完的窗口 {unjudged} 个）：再跑一遍接着抽、接着写",
        )
    _attention(
        state,
        f"{name}:write",
        f"{name} 库有 {failed} 个包标成了 failed（重调也没用的窗口挡着，巡检会报原因）" if failed else None,
    )


def _finish(args: argparse.Namespace, report: Report, out: Out) -> None:
    for name, info in report.libraries.items():
        parts = [f"{key} {value}" for key, value in info.items()]
        out(f"[{name}] " + "；".join(parts))
    for line in report.attention:
        out(f"要看：{line}")
    for line in report.problems:
        out(f"停下：{line}")
    if report.finished:
        out(f"建完了，退出码 {report.exit}")
    elif report.stopped == "dry_run":
        out("空跑：做到收完包，抽取只出了数；去掉 --dry-run 再跑接着往下")
    else:
        out(f"没建完，退出码 {report.exit}：照上面的原因处理了再跑一遍，从没做完的那一步接着建")
    if args.json:
        Path(args.json).write_text(json.dumps(report.to_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def libraries_in(source: Path) -> Sequence[str]:
    """快照里有账本的库（给别的程序用：先建哪几个）。"""
    staged = Settings.from_env({ENV_DATA_DIR: str(source / "data")})
    return [library.name for library in staged.libraries() if library.db_path.is_file()]


__all__ = [
    "PROD",
    "add_arguments",
    "archive_versions",
    "child_env",
    "current_packets",
    "libraries_in",
    "make_plan",
    "parse_dry_run",
    "place_round",
    "run_rebuild",
]
