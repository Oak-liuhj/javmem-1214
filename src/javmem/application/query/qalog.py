"""问答日志（D243 ③，loop 要的）：查询服务每问一次记一行。不配 JAVMEM_QUERY_LOG 就是关，和以前一字不差。

- **记在哪：** 数据目录 `logs/` 底下的一个 `.jsonl`（JAVMEM_QUERY_LOG 写相对数据目录的路径，比如 `logs/query-log.jsonl`；
  写法、拒哪些见 `javmem.shared.runtime.config.query_log_relative`）。只放这台机器，跟着数据目录备份。一行一条 JSON，`format` 打头，只往后加；
  文件已经有了、开头却不是这个样子的（别的程序的文件、SQLite 库）一个字不往里写（`NotAQueryLog`）。上一行只写了一半的
  （进程被杀、盘满），这一行另起一行。头一回写的时候在 `logs/query-log-files.json` 记一笔这一本的路径（`INDEX_FILE`）：
  撤回、彻底删除不管这个进程配没配 JAVMEM_QUERY_LOG，都照它、再加上 `logs/` 底下开头是问答日志样子的（`found_in_logs`），
  把这个数据目录里有过的每一本清一遍（`clean_logs`）。`logs` 换成链接、联接，真正落到别处的不写（`_check_place`）。
- **锁：** 追加、重写都拿旁边的 `.lock`，几个查询服务一起写、撤回同时在清也不会写坏（Windows 上锁远处的一个字节，
  `LOCK_BYTE`：一问拿着锁时备份照样读得了这个锁文件；备份、删除演练也不拷它）。记一行最多等 `APPEND_WAIT` 秒（撤回
  正在重写这一本），还拿不到这一行不记，标准错误打一行；撤回真有要删的行才重写，一行都不删的也拿一下锁（等正在写的
  那一行写完再看一眼）。问话里的 U+2028、U+2029、U+0085 照 JSON 的转义写，按行读的程序不会把一行断开。
- **记什么：** 什么时候（`time`）、哪个身份（`caller`，就是哪个 Bot）、哪个工具（`tool`）、问的哪个库（`library`）、问话
  （`arguments`：入参原样，每一段字先照打码模式表打码，最长记 2,000 字）、过没过（`ok`，没过的 `error` 记错误码）、查到没有
  （`result`）、用的哪一档（`answered_from`：`graph` 是主图和账本视图答的、`raw` 是回退到原文层、`null` 是哪一层都没有；
  `degraded`：这一次没用上的，`graph` 就是主图没用上、只用了账本视图）、查回来的编号（`items`：每条 `kind`、`id`、在返回的
  哪一栏 `in`，先后就是名次；事实、关系、别名另记它在账本里的全部证据句 `sentences`，在答的那个读事务里取（`Evidence`），
  原文句的证据就是它自己；`packets` 是返回里出处写着的包号，带证据的条目还保留 `packet_revisions` 供历史版本删除精确清理）、
  查回来的在哪几个分区（`partitions`）、敏感标记
  （`sensitive`：查回来的这几条的合在一起；这两栏空的只说明查回来的没有，不说明问话不敏感）、用了多久（`ms`）。
  查回来的字（内容、出处的原话）不记：要看照编号去账本里取。被拒的（身份不认得、没权限）只记 `time`、`caller`、
  `tool`、`ok`、`error`，不记问话（D244 ⑤，照 query-api 第 7 节）。
- **撤回前后那一下：** 拿到日志的锁以后照账本再核一遍，这一行查回来的东西已经撤回了的（撤回正好在答完以后、记下以前
  做完），这一行不记：撤回清的就是这种行。
- **写不进去**（磁盘满、文件被锁着、数据目录没设）：这一问照常答，只往标准错误打一行“问答日志没记上”（不带问话）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from javmem.shared.runtime.config import QUERY_LOG_SUFFIX, ConfigError, Settings, query_log_relative

FORMAT = "javmem-query-log/1"
ROW_PREFIX = b'{"format": "javmem-query-log/'  # 每一行都这样开头（format 排第一）：开头不是这样的文件不往里写
HEAD_BYTES = 2 * len(ROW_PREFIX) + 8  # 看文件开头看这么多：头一行断得很短的，连它后面另起的那一行的开头也看到
ITEMS_KEY = b'"items": ['  # 一行里 items 从这里起（问话里的这几个字会被转义，不会撞上）
INDEX_FILE = "query-log-files.json"  # 数据目录 logs/ 下：这个数据目录里有过的问答日志（相对路径），撤回照它清
INDEX_FORMAT = "javmem-query-log-files/1"
KINDS = ("fact", "relation", "alias", "raw")  # 查回来的条目（query-api 4.2）
SKIP = frozenset({"evidence", "scope", "valid_time", "not_found", "error"})  # 这几栏底下不是查回来的条目
MAX_TEXT = 2000  # 入参里一段字最多记这么长（工具自己收的问话最多 500 字）
MAX_ITEMS = 50  # 入参里一个列表、一个对象最多记这么多项
MAX_DEPTH = 8
LOCK_SUFFIX = ".lock"
APPEND_WAIT = 1.0  # 记一行、记一笔路径等锁最多这么久：撤回正在重写这一本，这一问最多晚这么久
CLEAN_WAIT = 10.0  # 撤回重写等锁最多这么久（追加一行只拿一下）
REPLACE_WAIT = 2.0  # 重写完换上去：Windows 上别的程序开着它时换不了，隔一会儿再试，最多这么久
LOCK_RETRY = 0.002  # 拿不到锁隔这么久再试：隔得太久，几个查询服务一起写时抢不过的会等满 APPEND_WAIT、丢了那一行
LOCK_BYTE = (
    1 << 30
)  # Windows 上锁 .lock 文件远处的这一个字节（照 backup.FAR_BYTE）：锁是硬的，锁第 0 个字节，别的进程（备份）连读都读不了
# 这几个字 json.dumps 原样写，按 str.splitlines() 读的程序会把一行断成几截：照 JSON 的转义写（它们只会出现在字符串里）
_LINE_BREAKS = {" ": "\\u2028", " ": "\\u2029", "\x85": "\\u0085"}

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class LogBusy(OSError):
    """日志的锁一直被别的进程拿着（撤回正在重写这一本）。"""


class NotAQueryLog(Exception):
    """配的那个文件已经有了、开头却不是问答日志的样子（别的程序的文件、SQLite 库）。消息里只有相对数据目录的路径。"""


@contextmanager
def _locked(path: Path, wait: float = CLEAN_WAIT) -> Iterator[None]:
    """问答日志的锁（旁边的 .lock）：追加一行、撤回时重写都拿它。拿不到每 LOCK_RETRY 秒再试，过了 wait 秒还拿不到抛 LogBusy。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path.with_name(path.name + LOCK_SUFFIX), "a+b")  # 锁要一直拿着，到 finally 才关
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                if os.name == "nt":
                    handle.seek(LOCK_BYTE)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LogBusy(f"{path.name} 的锁一直被占着") from None
                time.sleep(LOCK_RETRY)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(LOCK_BYTE)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _replace(temp: Path, path: Path) -> None:
    """重写好的换上去。Windows 上有别的程序开着它（读日志的）时换不了：隔 0.1 秒再试，过了 REPLACE_WAIT 秒还不行就抛。"""
    deadline = time.monotonic() + REPLACE_WAIT
    while True:
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def _write_whole(path: Path, data: bytes) -> None:
    temp = path.with_name(path.name + ".part")
    try:
        temp.write_bytes(data)
        _replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# ---------- 有过哪几本：logs/query-log-files.json ----------

# 这个进程里核过记着的（数据目录, 日志）→ 那时候那一笔的 (修改时刻, 大小)：没变就不用每问都去读，改过（手改坏了）再读一遍
_REGISTERED: dict[tuple[str, str], tuple[int, int] | None] = {}


def _index_path(data_dir: Path) -> Path:
    return data_dir / "logs" / INDEX_FILE


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def is_lock_name(name: str) -> bool:
    """问答日志旁边的锁文件（`*.jsonl.lock`、`query-log-files.json.lock`）：备份、删除演练拷数据目录时不拷。"""
    return name.endswith(QUERY_LOG_SUFFIX + LOCK_SUFFIX) or name == INDEX_FILE + LOCK_SUFFIX


def _read_index(index: Path) -> list[str]:
    """记着的那几本（相对数据目录）。读不了、样子不对、里面有不收的写法的，抛 ConfigError（消息里不抄里面写的）。
    带 BOM 的照读（PowerShell 5.1、老记事本存出来的）。"""
    try:
        found = json.loads(index.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise ConfigError(f"logs/{INDEX_FILE} 读不了（{type(error).__name__}）") from None
    files = found.get("files") if isinstance(found, dict) and found.get("format") == INDEX_FORMAT else None
    if not isinstance(files, list) or not all(isinstance(one, str) for one in files):
        raise ConfigError(f"logs/{INDEX_FILE} 的样子不对（要写 format: {INDEX_FORMAT} 和 files）")
    try:
        checked = [query_log_relative(one) for one in files]
    except ConfigError:
        raise ConfigError(f"logs/{INDEX_FILE} 里有不收的写法（问答日志只放 logs/ 底下的 .jsonl）") from None
    return list(dict.fromkeys(checked))


def _register(data_dir: Path, relative: str) -> None:
    """头一回往这一本里写以前，在 logs/query-log-files.json 记一笔它的路径（已经记着的不动）。记不上抛错：这一行就不写，
    不然撤回的时候没配这个变量的进程找不到它。"""
    index = _index_path(data_dir)
    key = (str(data_dir), relative)
    stamp = _stamp(index)
    if stamp is not None and _REGISTERED.get(key) == stamp:
        return
    with _locked(index, APPEND_WAIT):
        files = _read_index(index) if index.exists() else []
        if relative not in files:
            data = {"format": INDEX_FORMAT, "files": sorted({*files, relative})}
            _write_whole(index, (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
        _REGISTERED[key] = _stamp(index)


def _linked(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def found_in_logs(data_dir: Path) -> list[str]:
    """`logs/` 底下开头是问答日志样子的 `.jsonl`（相对数据目录；不跟链接、联接）：`logs/query-log-files.json` 丢了、
    手改少了一本，撤回、删除演练照样找得到。"""
    logs = data_dir / "logs"
    found: list[str] = []
    if not logs.is_dir() or _linked(logs):
        return found
    for root, dirs, files in os.walk(logs):
        here = Path(root)
        dirs[:] = sorted(name for name in dirs if not _linked(here / name))
        for name in sorted(files):
            path = here / name
            if name.endswith(QUERY_LOG_SUFFIX) and not path.is_symlink() and looks_like_log(path):
                try:
                    found.append(query_log_relative(path.relative_to(data_dir).as_posix()))
                except ConfigError:
                    continue
    return found


def log_files(settings: Settings) -> tuple[list[str], list[str]]:
    """这个数据目录里有过的问答日志（相对数据目录）：这个进程配的那一本，`logs/query-log-files.json` 记着的，再加上
    `logs/` 底下开头是问答日志样子的（found_in_logs）。回 (日志, 读不了那一笔时的一句话)。"""
    data_dir = settings.require_data_dir()
    files: list[str] = [settings.query_log] if settings.query_log is not None else []
    problems: list[str] = []
    index = _index_path(data_dir)
    if index.exists():
        try:
            with _locked(index, CLEAN_WAIT):  # 拿着它的锁读：头一回记一笔的那一问换上新的那一份时，这边不能开着它
                files += _read_index(index)
        except LogBusy:
            problems.append(
                f"logs/{INDEX_FILE} 的锁一直被占着：只照 logs/ 底下的样子找了一遍，再撤回一次（不写目标也行）"
            )
        except ConfigError as error:
            problems.append(
                f"{error}：只照 logs/ 底下的样子找了一遍；修好它（或者删掉，下一问会记回去）以后再撤回一次"
                "（不写目标也行）"
            )
    files += found_in_logs(data_dir)
    return list(dict.fromkeys(files)), problems


# ---------- 记一行 ----------


def _redacted(value: object, patterns: object, depth: int = 0) -> object:
    """入参照原样记，每一段字先打码（密码、验证码、密钥、令牌，照打包规范第 7 节的打码模式表），太长的截掉。"""
    from javmem.domain.governance.redaction import redact

    if isinstance(value, str):
        text, _ = redact(value[: MAX_TEXT * 2], patterns)  # type: ignore[arg-type]
        return text[:MAX_TEXT] + ("…" if len(value) > MAX_TEXT or len(text) > MAX_TEXT else "")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= MAX_DEPTH:
        return "…"
    if isinstance(value, Mapping):
        return {
            str(_redacted(str(key), patterns, MAX_DEPTH)): _redacted(item, patterns, depth + 1)
            for key, item in list(value.items())[:MAX_ITEMS]
        }
    if isinstance(value, (list, tuple)):
        return [_redacted(item, patterns, depth + 1) for item in list(value)[:MAX_ITEMS]]
    return "…"


def _items(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """查回来的条目，照返回里的先后：实体（entity、对到不止一个时的 candidates）、事实、关系、别名、原文句（在哪一栏都算，
    待确认里列着的也算）。出处、范围底下的不算。"""
    out: list[dict[str, Any]] = []
    entity = result.get("entity")
    if isinstance(entity, Mapping) and isinstance(entity.get("id"), str):
        out.append({"kind": "entity", "id": entity["id"], "in": "entity"})
    for one in result.get("candidates") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            out.append({"kind": "entity", "id": one["id"], "in": "candidates"})

    def visit(value: object, where: str) -> None:
        if isinstance(value, Mapping):
            item = _query_item(value, where)
            if item is not None:
                out.append(item)
            for key, inner in value.items():
                if key not in SKIP:
                    visit(inner, where)
        elif isinstance(value, list):
            for inner in value:
                visit(inner, where)

    for key, value in result.items():
        if key not in SKIP and key not in ("entity", "candidates") and isinstance(value, (list, Mapping)):
            visit(value, key)
    return out


def _query_item(value: Mapping[str, Any], where: str) -> dict[str, Any] | None:
    """把一个带 kind/id 的结果条目整理成查询日志引用。"""
    kind, item_id = value.get("kind"), value.get("id")
    if kind not in KINDS or not isinstance(item_id, str):
        return None
    packets, revisions = _evidence_references(value.get("evidence"))
    item: dict[str, Any] = {"kind": kind, "id": item_id, "in": where, "packets": sorted(packets)}
    # 彻底删除替换下来的旧版本时，包号仍可能对应一个有效的新版本。
    # 新日志保留证据版本，清理历史数据时可以精准匹配；没有这栏的旧日志继续按包号兜底。
    if revisions:
        item["packet_revisions"] = [
            {"packet_id": packet_id, "revision": revision} for packet_id, revision in sorted(revisions)
        ]
    return item


def _evidence_references(value: object) -> tuple[set[str], set[tuple[str, int]]]:
    """提取证据中的包号和有效版本号。"""
    packets: set[str] = set()
    revisions: set[tuple[str, int]] = set()
    for proof in value if isinstance(value, list) else []:
        if not isinstance(proof, Mapping):
            continue
        packet_id = proof.get("packet_id")
        if not isinstance(packet_id, str):
            continue
        packets.add(packet_id)
        revision = proof.get("revision")
        if type(revision) is int and revision >= 1:
            revisions.add((packet_id, revision))
    return packets, revisions


_EVIDENCE_SQL = {
    "fact": "SELECT fact_id, sentence_id FROM evidence WHERE fact_id IN ({})",
    "alias": "SELECT alias_id, sentence_id FROM evidence WHERE alias_id IN ({})",
    "relation": "SELECT relation_id, sentence_id FROM relation_evidence WHERE relation_id IN ({})",
}


def _lookup(conn: sqlite3.Connection, items: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    """事实、关系、别名在账本里的全部证据句（返回里的出处最多 5 条，撤回时要照全的认）。"""
    wanted = {kind: sorted({item["id"] for item in items if item["kind"] == kind}) for kind in _EVIDENCE_SQL}
    found: dict[tuple[str, str], set[str]] = {}
    for kind, ids in wanted.items():
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            for item_id, sentence_id in conn.execute(_EVIDENCE_SQL[kind].format(", ".join("?" * len(chunk))), chunk):
                found.setdefault((kind, str(item_id)), set()).add(str(sentence_id))
    return {key: sorted(value) for key, value in found.items()}


class Evidence:
    """答的那个读事务里取的证据句（execution.run_tool 答完、关连接以前交给它）：撤回正好提交在答完以后的，日志里记的照样是
    答的时候的证据。取不到（出了错）的照以前另开连接取。"""

    def __init__(self) -> None:
        self.found: dict[tuple[str, str], list[str]] | None = None

    def collect(self, conn: sqlite3.Connection, result: Mapping[str, Any]) -> None:
        try:
            self.found = _lookup(conn, _items(result)) if result.get("ok") else {}
        except Exception:  # noqa: BLE001 - 取不到不能让这一问出错
            self.found = None


def _read_evidence(settings: Settings, library: str, items: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    """另开一个只读连接取证据句（不从 execution.run_tool 过的、在答的时候没取成的）。"""
    from javmem.infrastructure.storage.ledger import connect_readonly

    conn = connect_readonly(settings.library(library).db_path)
    try:
        return _lookup(conn, items)
    finally:
        conn.close()


def _sentences(settings: Settings, library: str, items: list[dict[str, Any]], evidence: Evidence | None) -> None:
    """每条事实、关系、别名记上它的全部证据句；原文句就是它自己。"""
    if any(item["kind"] in _EVIDENCE_SQL for item in items):
        found = evidence.found if evidence is not None and evidence.found is not None else None
        if found is None:
            found = _read_evidence(settings, library, items)
    else:
        found = {}
    for item in items:
        if item["kind"] == "raw":
            item["sentences"] = [item["id"]]
        elif item["kind"] != "entity":
            item["sentences"] = list(found.get((item["kind"], item["id"]), ()))


def _scope_marks(result: object, partitions: set[str], sensitive: set[str]) -> None:
    """查回来的条目的范围（scope）合在一起：在哪几个分区、有哪几种敏感标记。出处底下的不算。"""
    if isinstance(result, Mapping):
        scope = result.get("scope")
        if isinstance(scope, Mapping):
            for into, key in ((partitions, "partitions"), (sensitive, "sensitive")):
                found = scope.get(key)
                if isinstance(found, list):
                    into.update(str(one) for one in found if isinstance(one, str))
        for key, value in result.items():
            if key not in ("evidence", "scope"):
                _scope_marks(value, partitions, sensitive)
    elif isinstance(result, list):
        for value in result:
            _scope_marks(value, partitions, sensitive)


def row_for(
    settings: Settings,
    tool: str,
    arguments: Mapping[str, object],
    result: Mapping[str, Any],
    seconds: float,
    at: str,
    *,
    evidence: Evidence | None = None,
) -> dict[str, Any]:
    """一问记的那一行（还没写进文件）。被拒的（身份不认得、没权限）只记时间、哪个身份、哪个工具、为什么拒，不记问话
    （D244 ⑤，照 query-api 第 7 节）。"""
    from javmem.application.query.common import FORBIDDEN, UNKNOWN_IDENTITY
    from javmem.domain.governance.redaction import load_patterns

    error = result.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    if not result.get("ok") and code in (UNKNOWN_IDENTITY, FORBIDDEN):
        return {
            "format": FORMAT,
            "time": result.get("as_of") or at,
            "caller": (settings.caller or "")[:100],
            "tool": tool,
            "ok": False,
            "error": code,
        }
    try:
        patterns = load_patterns(settings.redaction_file)
        asked: object = _redacted(arguments, patterns)
    except ConfigError:  # 打码模式表读不了：问话不记，只记有哪几个入参
        asked = {str(key)[:100]: "[没记：打码模式表读不了]" for key in list(arguments)[:MAX_ITEMS]}
    library = result.get("library") if isinstance(result.get("library"), str) else None
    items = _items(result) if result.get("ok") else []
    if library is not None and items:
        _sentences(settings, library, items, evidence)
    partitions: set[str] = set()
    sensitive: set[str] = set()
    _scope_marks(result, partitions, sensitive)
    return {
        "format": FORMAT,
        "time": result.get("as_of") or at,
        "caller": (settings.caller or "")[:100],
        "tool": tool,
        "library": library,
        "arguments": asked,
        "ok": bool(result.get("ok")),
        "error": code,
        "result": result.get("result"),
        "answered_from": result.get("answered_from"),
        "degraded": result.get("degraded"),
        "items": items,
        "partitions": sorted(partitions),
        "sensitive": sorted(sensitive),
        "ms": round(seconds * 1000),
    }


def _referenced(row: Mapping[str, object]) -> tuple[set[str], set[str]]:
    """一行查回来的东西碰到的包号、句子编号（证据句、原文句，加上出处写着的包号；句子编号前半截就是包号）。"""
    packets: set[str] = set()
    sentences: set[str] = set()
    items = row.get("items")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        found = item.get("sentences")
        ids = [item.get("id")] if item.get("kind") == "raw" else []
        ids += found if isinstance(found, list) else []
        sentences.update(one for one in ids if isinstance(one, str))
        shown = item.get("packets")
        packets.update(one for one in (shown if isinstance(shown, list) else []) if isinstance(one, str))
        packets.update(packet_id for packet_id, _revision in _packet_revisions(item))
    packets |= {sentence.split("#", 1)[0] for sentence in sentences}
    return packets, sentences


def _packet_revisions(item: Mapping[str, object]) -> set[tuple[str, int]]:
    """读取查询日志条目中的包版本关联，兼容旧日志和人工编辑的日志。"""
    found: set[tuple[str, int]] = set()
    values = item.get("packet_revisions")
    if not isinstance(values, list):
        return found
    for value in values:
        if not isinstance(value, Mapping):
            continue
        packet_id, revision = value.get("packet_id"), value.get("revision")
        if isinstance(packet_id, str) and type(revision) is int and revision >= 1:
            found.add((packet_id, revision))
    return found


def _references(row: Mapping[str, object]) -> tuple[set[str], set[str], set[tuple[str, int]], set[str]]:
    """返回包、句子、明确版本和旧格式条目中的包号。"""
    packets: set[str] = set()
    sentences: set[str] = set()
    revisions: set[tuple[str, int]] = set()
    legacy_packets: set[str] = set()
    items = row.get("items")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        found = item.get("sentences")
        ids = [item.get("id")] if item.get("kind") == "raw" else []
        sentences.update(one for one in ids + (found if isinstance(found, list) else []) if isinstance(one, str))
        shown = (
            {one for one in item.get("packets", []) if isinstance(one, str)}
            if isinstance(item.get("packets"), list)
            else set()
        )
        packets.update(shown)
        item_revisions = _packet_revisions(item)
        revisions.update(item_revisions)
        if not item_revisions:
            legacy_packets.update(shown)
    packets |= {sentence.split("#", 1)[0] for sentence in sentences}
    return packets, sentences, revisions, legacy_packets


def _withdrawn_now(settings: Settings, row: Mapping[str, object]) -> bool:
    """这一行查回来的东西，照账本现在的样子有没有撤回了的（撤回正好在答完以后、记下以前做完）。和撤回时清日志认的一样：
    撤回了的包（包登记标了撤回、彻底删除过的），单条撤回了的句子。"""
    library = row.get("library")
    if not isinstance(library, str):
        return False
    packets, sentences, revisions, _legacy_packets = _references(row)
    path = settings.library(library).db_path
    if not (packets or sentences) or not path.is_file():
        return False
    from javmem.infrastructure.storage.ledger import connect_readonly

    queries = (
        ("SELECT 1 FROM packets WHERE withdrawn_at IS NOT NULL AND packet_id IN ({}) LIMIT 1", sorted(packets)),
        ("SELECT 1 FROM withdrawn_packets WHERE packet_id IN ({}) LIMIT 1", sorted(packets)),
        (
            "SELECT 1 FROM raw_sentences WHERE withdrawn_at IS NOT NULL AND sentence_id IN ({}) LIMIT 1",
            sorted(sentences),
        ),
    )
    conn = connect_readonly(path)
    try:
        for start in range(0, len(revisions), 500):
            revision_chunk = sorted(revisions)[start : start + 500]
            if any(
                conn.execute(
                    "SELECT 1 FROM packets WHERE packet_id = ? AND revision = ?"
                    " AND (withdrawn_at IS NOT NULL OR purged_at IS NOT NULL)",
                    reference,
                ).fetchone()
                is not None
                for reference in revision_chunk
            ):
                return True
        for sql, ids in queries:
            for start in range(0, len(ids), 500):
                id_chunk = ids[start : start + 500]
                if conn.execute(sql.format(", ".join("?" * len(id_chunk))), id_chunk).fetchone() is not None:
                    return True
    finally:
        conn.close()
    return False


def _head_ok(head: bytes) -> bool:
    """文件开头（读到的前 HEAD_BYTES 个字节）是不是问答日志的样子：头一行是问答日志一行的开头。头一行只写了一点点就断了的
    （比 format 那一截还短）也算，可后面要么还什么都没有，要么另起一行接着是完整的一行（缩进写的 JSON 头一行就是一个
    “{”，后面跟着的不是这样，不算）。头一行是空的不算。"""
    first, newline, rest = head.partition(b"\n")
    if not first:
        return False
    if len(first) >= len(ROW_PREFIX):
        return first.startswith(ROW_PREFIX)
    return ROW_PREFIX.startswith(first) and (not newline or ROW_PREFIX.startswith(rest[: len(ROW_PREFIX)]))


def _check_head(head: bytes, relative: str) -> None:
    """文件开头要是问答日志的样子（_head_ok）：不是的抛 NotAQueryLog。"""
    if not _head_ok(head):
        raise NotAQueryLog(f"{relative} 已经有了、开头不是问答日志的样子")


def _foreign(path: Path, relative: str) -> None:
    """记一笔路径以前先看一眼：已经有了、不是问答日志的（别的程序的文件、SQLite 库），不记、不写（抛 NotAQueryLog）。
    空文件照收（撤回把行全删了就剩一个空文件）。"""
    if path.is_file():
        with open(path, "rb") as handle:
            head = handle.read(HEAD_BYTES)
        if head:
            _check_head(head, relative)


def _check_place(data_dir: Path, relative: str) -> None:
    """这一本真正落在数据目录的 logs/ 底下、不在仓库里：logs（或者里面哪一层、这个文件自己）是链接、联接、指到别处的，
    不写（抛 NotAQueryLog）。配置时只核写法，配置以后才换成联接的要靠这里拦。"""
    from javmem.shared.runtime.paths import inside_repo

    real = (data_dir / relative).resolve()
    if not real.is_relative_to(data_dir.resolve() / "logs") or inside_repo(real):
        raise NotAQueryLog(f"{relative} 真正落在数据目录的 logs/ 外面（logs 是链接、联接？）")


def _append(path: Path, relative: str, line: bytes) -> None:
    """追加一行（拿着锁的时候调）。文件已经有了、开头不是问答日志的样子：抛 NotAQueryLog，一个字不写。上一行只写了一半
    （最后一个字节不是换行）：先补一个换行，这一行另起一行。"""
    with open(path, "a+b") as handle:
        size = handle.seek(0, os.SEEK_END)
        if size:
            handle.seek(0)
            _check_head(handle.read(HEAD_BYTES), relative)
            handle.seek(size - 1)
            if handle.read(1) != b"\n":
                line = b"\n" + line
        handle.write(line)


def _why(error: Exception) -> str:
    if isinstance(error, LogBusy):
        return f"锁一直被占着，等了 {APPEND_WAIT:g} 秒：撤回正在清它"
    if isinstance(error, NotAQueryLog):
        return f"{error}，不往里写"
    return type(error).__name__


def record(
    settings: Settings,
    tool: str,
    arguments: Mapping[str, object],
    result: Mapping[str, Any],
    seconds: float,
    at: str,
    *,
    evidence: Evidence | None = None,
) -> None:
    """记一行。出了什么错都不影响这一问：只往标准错误打一行（不带问话）。"""
    try:
        path = settings.query_log_file
        if path is None or settings.query_log is None:
            return
        row = row_for(settings, tool, arguments, result, seconds, at, evidence=evidence)
        text = json.dumps(row, ensure_ascii=False)
        for char, escaped in _LINE_BREAKS.items():
            text = text.replace(char, escaped)
        line = (text + "\n").encode("utf-8", errors="backslashreplace")
        _check_place(settings.require_data_dir(), settings.query_log)  # 拿锁以前：锁文件也不往别处建
        # 都在日志的锁里：撤回重写完换上去的时候，不能有这边开着这个文件（Windows 上会换不上去）
        with _locked(path, APPEND_WAIT):
            _foreign(path, settings.query_log)
            _register(settings.require_data_dir(), settings.query_log)
            if _withdrawn_now(settings, row):
                return  # 撤回在答完以后、记下以前做完了：这一行指着撤回的内容，撤回清的就是它
            _append(path, settings.query_log, line)
    except Exception as error:  # noqa: BLE001 - 记不上不能让这一问出错
        print(f"javmem 查询服务：问答日志没记上（{_why(error)}）", file=sys.stderr, flush=True)


# ---------- 撤回时清 ----------


def _touches(
    row: Mapping[str, object],
    packets: Collection[str],
    sentences: Collection[str],
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> bool:
    """这一行查回来的东西指没指着撤回的内容：原文句、证据句是撤回了的，或者是撤回了的包里的；出处写着撤回了的包。
    样子不对的（items 不是列表、编号不是字）当没有。"""
    target_revisions = set(revisions)
    legacy_packets = set(legacy_packets)
    items = row.get("items")
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        item_revisions = _packet_revisions(item)
        if item_revisions & target_revisions:
            return True
        found = item.get("sentences")
        ids = [item.get("id")] if item.get("kind") == "raw" else []
        for sentence_id in ids + (found if isinstance(found, list) else []):
            if isinstance(sentence_id, str) and (sentence_id in sentences or sentence_id.split("#", 1)[0] in packets):
                return True
        shown = item.get("packets")
        if any(isinstance(packet, str) and packet in packets for packet in (shown if isinstance(shown, list) else [])):
            return True
        if not item_revisions and any(
            isinstance(packet, str) and packet in legacy_packets
            for packet in (shown if isinstance(shown, list) else [])
        ):
            return True
    return False


def _mentions(raw: bytes, packets: Collection[str], sentences: Collection[str]) -> bool:
    """写了一半、认不出来的一行，查回来的那一截（`"items": [` 以后）里有没有撤回了的包号、句子编号（照 JSON 里的写法：
    "包号、"包号#…、"句子编号"）。问话里提到的不算（D244 ②：问话里提到的不删）；还没写到 items 的一行不删。"""
    at = raw.find(ITEMS_KEY)
    if at < 0:
        return False
    text = raw[at:].decode("utf-8", errors="ignore")
    return any(f'"{packet}' in text for packet in packets) or any(f'"{sentence}"' in text for sentence in sentences)


def _doomed(
    raw: bytes,
    library: str,
    packets: Collection[str],
    sentences: Collection[str],
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> bool:
    """这一行要不要删：这个格式、这个库的，查回来的东西指着撤回的内容；写了一半的问答日志行（认不出来，开头是这个格式），
    查回来的那一截里提到撤回了的包、句子的也删。别的（不是 JSON、别的格式、别的库的）照原样留着。"""
    try:
        row = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return raw.startswith(ROW_PREFIX) and _mentions(raw, [*packets, *legacy_packets], sentences)
    return (
        isinstance(row, dict)
        and row.get("format") == FORMAT
        and row.get("library") == library
        and _touches(row, packets, sentences, revisions, legacy_packets)
    )


def points_at(
    raw: bytes,
    library: str,
    packets: Collection[str],
    sentences: Collection[str] = (),
    *,
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> bool:
    """一行（原样的字节）是不是撤回这些包、句子时要删的那种：查回来的东西指着它们（删除演练拿它核拷贝里的日志）。"""
    return _doomed(raw, library, set(packets), set(sentences), set(revisions), set(legacy_packets))


def looks_like_log(path: Path) -> bool:
    """开头是问答日志一行的样子（删除演练找拷贝里没记着的日志用：没记着的撤回清不到，要看得出来）。"""
    try:
        with open(path, "rb") as handle:
            head = handle.read(HEAD_BYTES)
    except OSError:
        return False
    return _head_ok(head)


def _scan(
    path: Path,
    library: str,
    packets: Collection[str],
    sentences: Collection[str],
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> tuple[bool, int]:
    """不拿锁只读地看一遍：有没有要删的行，回 (有没有, 看到哪个字节为止)。最后那一行要是还没写完（没有换行），不算看过：
    留给拿着锁再看。"""
    seen = 0
    with open(path, "rb") as source:
        for raw in source:
            if not raw.endswith(b"\n"):
                break
            if _doomed(raw, library, packets, sentences, revisions, legacy_packets):
                return True, seen
            seen += len(raw)
    return False, seen


def clean_file(
    path: Path,
    library: str,
    packets: Collection[str],
    sentences: Collection[str],
    *,
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> int:
    """一本问答日志里这个库的、查回来的东西指着撤回内容的行，整行删掉，回删了几行。先不拿锁只读地看一遍；一行都不删的
    也要拿一下锁：一问可能正拿着锁、照账本核过“没撤回”、正要追加（撤回就在这时候提交了），等它写完再看一眼那以后添的。
    一行都不删的不重写、不写临时文件。重写不成（别的程序开着、写不进去）抛错，什么都没动。"""
    if not path.is_file():
        return 0
    packets, sentences = set(packets), set(sentences)
    found, seen = _scan(path, library, packets, sentences, revisions, legacy_packets)
    temp = path.with_name(path.name + ".part")
    with _locked(path, CLEAN_WAIT):
        if not found:
            with open(path, "rb") as source:
                source.seek(seen)
                if not any(_doomed(raw, library, packets, sentences, revisions, legacy_packets) for raw in source):
                    return 0
        dropped = 0
        try:
            with open(path, "rb") as source, open(temp, "wb") as target:  # 边读边写：日志攒得再大也不占内存
                for raw in source:
                    if _doomed(raw, library, packets, sentences, revisions, legacy_packets):
                        dropped += 1
                    else:
                        target.write(raw)
            if dropped:
                _replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return dropped


@dataclass
class Cleaned:
    deleted: int | None  # 删了几行；None：这个数据目录没有问答日志（没配、也没记过一笔）
    problems: list[str] = field(default_factory=list)  # 没清成的（哪一本、为什么），再撤回一次接着清


def clean_logs(
    settings: Settings,
    library: str,
    packets: Collection[str],
    sentences: Collection[str],
    *,
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> Cleaned:
    """撤回、彻底删除：这个数据目录里有过的每一本问答日志（log_files），把这个库的、查回来的东西指着撤回内容的行整行删掉。
    packets、sentences 是这个库里撤回了的包号、原文句（全部的，不只这一次的：上一次没清成的这一次接着清）。
    一本清不成的不影响别的几本，记一句为什么。"""
    files, problems = log_files(settings)
    if not files and not problems:
        return Cleaned(None)
    data_dir = settings.require_data_dir()
    deleted = 0
    for relative in files:
        try:
            deleted += clean_file(
                data_dir / relative,
                library,
                packets,
                sentences,
                revisions=revisions,
                legacy_packets=legacy_packets,
            )
        except Exception as error:  # noqa: BLE001 - 一本清不成，照实报出来，撤回的别的几步照常做完
            reason = "可能有别的程序开着它" if isinstance(error, PermissionError) else "没清成的行还在"
            problems.append(
                f"问答日志 {relative} 没清成（{type(error).__name__}：{reason}）：再撤回一次（不写目标也行）接着清"
            )
    return Cleaned(deleted, problems)
