"""软变化判定（J4.5）里正式库也要用的那一半（D314 ③，H3.23 减肥：从 javmem.soft.judge 原样劈出来）：提示词的版本和指纹、
发出去的写法（shown_text）、结论的格式和认日子（normal_date）、soft.db 的开、锁、读、清（SoftStore、store_signature、
stored_items）。写账照存下的结论执行、主人答软变化、撤回、彻底删除、整本重建、换版本都只用这一半。

发题、校验回复、写结论、一批调用、结论文件在额外那一份的 javmem.soft.judge（它从这里转手这些名字，离线代码、测试照旧从
javmem.soft.judge import）。规矩写在那一份开头。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path

from javmem.llm import ModelReply, Usage
from javmem.pipeline.extract import _now
from javmem.pipeline.render import escape_raw
from javmem.pipeline.store import FORMAT_ATTEMPTS, final_failure
from javmem.redaction import RedactionPattern, redact, scan_types
from javmem.soft import rules
from javmem.soft.cases import Case
from javmem.timeutil import parse_aware

if os.name == "nt":
    import msvcrt
else:
    import fcntl


PROMPT_VERSION = "soft-v3"  # v2：看不出是哪一条的暂停都判 B（主人 11-17 定的）；v3：经手的人亲口宣布的算数，sure 照规矩判得出来就写 true（只对着调试 10 题调的）


PROMPT_SHA256 = "91b4ace8361ba819ef3c0214657847563e02ef99463e094a824d9b7cdc1ffe6b"  # prompt_fingerprint() 算的


STORE_FILE = "soft.db"


LOCK_FILE = "soft.lock"


PRECISIONS = ("minute", "day", "month", "quarter", "year", "unknown")


def _nullable(kind: str, **extra: object) -> dict[str, object]:
    return {"anyOf": [{"type": kind, **extra}, {"type": "null"}]}


_ITEM_FIELDS = (
    "target", "about", "verdict", "condition", "effective_at", "effective_precision", "new_value", "sure", "finance",
    "quote", "reason",
)


SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "about": {"type": "boolean"},
                    "verdict": {"type": "string", "enum": list(rules.VERDICTS)},
                    "condition": _nullable("string"),
                    "effective_at": _nullable("string"),
                    "effective_precision": {"type": "string", "enum": list(PRECISIONS)},
                    "new_value": _nullable("string"),
                    "sure": {"type": "boolean"},
                    "finance": {"type": "boolean"},
                    "quote": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": list(_ITEM_FIELDS),
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def load_prompt() -> str:
    return resources.files("javmem.pipeline").joinpath("prompts", f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")


def prompt_fingerprint() -> str:
    """提示词连同输出结构的指纹：改了任何一样都要换版本号、更新 PROMPT_SHA256（测试会提醒）。"""
    text = load_prompt() + "\n" + json.dumps(SCHEMA, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------- 发什么 ----------


@dataclass(frozen=True)
class SoftRequest:
    """一道题要发的文字。shown：每个 T 编号写出来的样子（打过码、［］换过），比引文用。"""

    case_id: str
    text: str
    olds: tuple[str, ...]
    targets: tuple[str, ...]
    shown: Mapping[str, str]
    said_at: str
    private: bool = False
    leftover: tuple[str, ...] = ()
    redactions: Mapping[str, int] = field(default_factory=dict)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def shown_text(text: str, patterns: Sequence[RedactionPattern] = ()) -> str:
    """一行原文在题里写出来的样子（〔〕换成［］、换行换成空格，再打码），和 render_case 里每一行一样。撤回、彻底删除时
    拿撤回句子的这个样子去比 soft.db 里存着的题（javmem.withdraw），tests/test_withdraw_soft.py 钉着两边一样。"""
    return redact(escape_raw(text), patterns)[0]


def _key_of(request_sha: str, model: str, repeat: int = 0) -> str:
    parts: dict[str, object] = {"prompt": PROMPT_VERSION, "prompt_sha": PROMPT_SHA256, "model": model, "request": request_sha}
    if repeat:
        parts["repeat"] = repeat
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def store_signature(path: Path, model: str) -> str | None:
    """soft.db 里这一版提示词、这个模型的结论是什么样子（几行、最后一行建的时间）。L5 写账最后一步拿它比上一次看过的：
    没变就不再出一遍题找结论（J4.4）。没有结论是 None。"""
    if not path.exists():
        return None
    conn = sqlite3.connect(path, timeout=30)
    try:
        row = conn.execute(
            "SELECT count(*), max(created_at) FROM verdicts WHERE prompt_version = ? AND model = ?", (PROMPT_VERSION, model)
        ).fetchone()
    except sqlite3.OperationalError:  # 还没判过一道（表都没有）
        return None
    finally:
        conn.close()
    if not row or not row[0]:
        return None
    return f"{PROMPT_VERSION}|{model}|{row[0]}|{row[1]}"


def stored_items(path: Path, case_id: str, model: str) -> list[dict[str, object]] | None:
    """L5 照结论执行时找结论（J4.4 第 4 段）：这道题平常那一遍（不是 --repeat 的）、这一版提示词、这个模型存下来的，
    取最新的那一份的 items（parse_reply 校验过的样子）。没有是 None。按题号找，不按发出去的文字：执行完旧的状态变了，
    再出题文字就变了，按文字的键会找不到、又要重新付钱判。只读，不建表。"""
    if not path.exists():
        return None
    conn = sqlite3.connect(path, timeout=30)
    try:
        rows = conn.execute(
            "SELECT key, request_sha, parsed FROM verdicts WHERE case_id = ? AND prompt_version = ? AND model = ?"
            " ORDER BY created_at DESC, key",
            (case_id, PROMPT_VERSION, model),
        ).fetchall()
    except sqlite3.OperationalError:  # 还没判过一道（表都没有）
        return None
    finally:
        conn.close()
    for key, request_sha, parsed in rows:
        if key != _key_of(str(request_sha), model):
            continue  # --repeat 的那几遍不算
        items = json.loads(parsed).get("items")
        return [dict(item) for item in items if isinstance(item, dict)] if isinstance(items, list) else None
    return None


# ---------- 回什么 ----------


_DATE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?")


_SHAPES = (
    (re.compile(r"\d{4}"), "year"),
    (re.compile(r"\d{4}-Q[1-4]"), "quarter"),
    (re.compile(r"\d{4}-(0[1-9]|1[0-2])"), "month"),
)


def normal_date(value: str, said_at: str) -> tuple[str, str] | None:
    """effective_at 换成认得的写法和它的精度；认不出返回 None。带时刻没写时区的，用要判那几行的时区。"""
    value = value.strip()
    for pattern, precision in _SHAPES:
        if pattern.fullmatch(value):
            return value, precision
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            return None
        return value, "day"
    match = _DATE_TIME.fullmatch(value)
    if match is None:
        return None
    zone = match.group(3)
    if zone is None:
        said = parse_aware(said_at)
        zone = said.strftime("%z") if said is not None else "+00:00"
        zone = zone if ":" in zone else f"{zone[:3]}:{zone[3:]}"
    elif zone == "Z":
        zone = "+00:00"
    elif ":" not in zone:
        zone = f"{zone[:3]}:{zone[3:]}"  # +0800 写成 +08:00
    text = f"{match.group(1)}T{match.group(2)}{zone}"
    if parse_aware(text) is None:
        return None
    return text, "minute"


# ---------- 存 ----------


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS verdicts (
    key            TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model          TEXT NOT NULL,
    request_sha    TEXT NOT NULL,
    request        TEXT NOT NULL,
    output         TEXT NOT NULL,
    parsed         TEXT NOT NULL,
    response_model TEXT,
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens  INTEGER NOT NULL DEFAULT 0,
    seconds        REAL NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id             INTEGER PRIMARY KEY,
    run_id         TEXT NOT NULL,
    case_id        TEXT NOT NULL,
    key            TEXT NOT NULL,
    attempt        INTEGER NOT NULL,
    status         TEXT NOT NULL,
    detail         TEXT NOT NULL DEFAULT '',
    input_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens  INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens  INTEGER NOT NULL DEFAULT 0,
    seconds        REAL NOT NULL DEFAULT 0,
    at             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_by_key ON calls (key, id);
CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    options     TEXT NOT NULL,
    summary     TEXT
);
"""


class StoreBusy(Exception):
    """这个 soft.db 已经有一个判定在跑：两个一起跑，并发就翻倍了，预算也各算各的。"""


@dataclass(frozen=True)
class StoredVerdict:
    key: str
    case_id: str
    parsed: dict[str, object]
    response_model: str | None
    usage: Usage
    created_at: str


class SoftStore:
    """数据目录里的 soft.db。几个线程可以一起写，一把锁管着一个连接。exclusive：要调模型的这样打开，同一时间只能有一个。"""

    def __init__(self, directory: Path, *, exclusive: bool = False) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self._handle = None
        if exclusive:
            handle = open(directory / LOCK_FILE, "a+b")  # noqa: SIM115
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                raise StoreBusy("这个 soft.db 已经有一个判定在跑") from None
            self._handle = handle
        self.path = directory / STORE_FILE
        self._conn = sqlite3.connect(self.path, autocommit=True, timeout=30, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA_SQL)
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
        if self._handle is not None:
            if os.name == "nt":
                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(self._handle, fcntl.LOCK_UN)
            self._handle.close()
            self._handle = None

    def __enter__(self) -> SoftStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def save_verdict(
        self, *, key: str, request: SoftRequest, model: str, reply: ModelReply, parsed: Mapping[str, object], usage: Usage
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO verdicts (key, case_id, prompt_version, model, request_sha, request, output, parsed, response_model,"
                " input_tokens, output_tokens, reasoning_tokens, cached_tokens, seconds, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (key) DO UPDATE SET output = excluded.output, parsed = excluded.parsed,"
                " response_model = excluded.response_model, created_at = excluded.created_at",
                (
                    key, request.case_id, PROMPT_VERSION, model, request.sha256, request.text, reply.content,
                    json.dumps(parsed, ensure_ascii=False, sort_keys=True), reply.model, usage.input_tokens,
                    usage.output_tokens, usage.reasoning_tokens, usage.cached_tokens, round(reply.seconds, 3), _now(),
                ),
            )

    # ---- 撤回、彻底删除用（javmem.withdraw，U3）----

    def verdict_texts(self) -> list[tuple[str, str, str]]:
        """每条判定的 (键, 发出去的题, 原样的回复)：撤回时拿撤回句子的写法来比。"""
        with self._lock:
            return [(str(row["key"]), str(row["request"]), str(row["output"]))
                    for row in self._conn.execute("SELECT key, request, output FROM verdicts")]

    def delete_verdicts(self, keys: Sequence[str]) -> int:
        """删这几条判定（删的时候就把内容抹成 0），返回删了几条。调用记录（calls，只有状态和 token）留着。"""
        deleted = 0
        with self._lock:
            self._conn.execute("PRAGMA secure_delete = ON")
            self._conn.execute("BEGIN")
            try:
                for start in range(0, len(keys), 500):
                    chunk = list(keys[start : start + 500])
                    marks = ", ".join("?" for _ in chunk)
                    deleted += self._conn.execute(f"DELETE FROM verdicts WHERE key IN ({marks})", chunk).rowcount  # noqa: S608
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        return deleted

    def scrub(self) -> bool:
        """彻底删除以后：整理文件（VACUUM）、把日志写回去截掉，删掉的字不留在空页、日志里。有人正读着、做不完的返回 False。"""
        with self._lock:
            try:
                self._conn.execute("PRAGMA secure_delete = ON")
                self._conn.execute("VACUUM")
                busy = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            except sqlite3.OperationalError:
                return False
        return busy is None or not busy[0]

    def verdict(self, key: str) -> StoredVerdict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM verdicts WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        usage = Usage(row["input_tokens"], row["output_tokens"], row["reasoning_tokens"], row["cached_tokens"])
        return StoredVerdict(row["key"], row["case_id"], json.loads(row["parsed"]), row["response_model"], usage, row["created_at"])

    def record_call(self, row: Mapping[str, object]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO calls (run_id, case_id, key, attempt, status, detail, input_tokens, output_tokens,"
                " reasoning_tokens, cached_tokens, seconds, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["run_id"], row["window_id"], row["cache_key"], row["attempt"], row["status"], row.get("detail", ""),
                    row.get("input_tokens", 0), row.get("output_tokens", 0), row.get("reasoning_tokens", 0),
                    row.get("cached_tokens", 0), row.get("seconds", 0.0), row["at"],
                ),
            )

    def last_failure(self, key: str) -> str | None:
        """这个键是不是重调也没用了（和 L3 同一份：pipeline.store.final_failure）：是的返回哪一种，不是的 None。"""
        with self._lock:
            rows = self._conn.execute("SELECT status FROM calls WHERE key = ? ORDER BY id DESC LIMIT ?", (key, FORMAT_ATTEMPTS)).fetchall()
        return final_failure([str(row["status"]) for row in rows])

    def calls(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute("SELECT * FROM calls ORDER BY id").fetchall()

    def start_run(self, run_id: str, options: Mapping[str, object]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO runs (run_id, started_at, options) VALUES (?, ?, ?)",
                (run_id, _now(), json.dumps(options, ensure_ascii=False, sort_keys=True)),
            )

    def finish_run(self, run_id: str, summary: Mapping[str, object]) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE runs SET finished_at = ?, summary = ? WHERE run_id = ?",
                (_now(), json.dumps(summary, ensure_ascii=False, sort_keys=True), run_id),
            )


# ---------- 发出去的写法（发题时照它写；撤回照 shown_text 比；测试照它编存下的结论） ----------


def _clock(value: str) -> str:
    moment = parse_aware(value)
    return moment.strftime("%Y-%m-%d %H:%M") if moment is not None else value


def render_case(case: Case, patterns: Sequence[RedactionPattern] = ()) -> SoftRequest:
    """一道题写成发给模型的文字。打完码还扫得出来的记在 leftover（这道题不发）。"""
    counts: dict[str, int] = {}
    leftover: set[str] = set()

    def clean(text: str) -> str:
        shown, found = redact(escape_raw(text), patterns)
        for kind, count in found.items():
            counts[kind] = counts.get(kind, 0) + count
        leftover.update(scan_types(shown, patterns))
        return shown

    said = parse_aware(case.said_at)
    day = clean(case.packet_date) if case.packet_date else (said.date().isoformat() if said is not None else case.said_at[:10])
    out = [f"【包日期】{day}（要判的那几行是 {_clock(case.said_at)} 说的）", "【旧的】"]
    for item in case.old:
        pieces = [piece for piece in (
            clean(item.state) if item.state else None,
            f"{clean(item.since)} 起" if item.since else None,
            f"最后一次说到 {clean(item.last_said)}" if item.last_said else None,
        ) if piece]
        kind = "关系" if item.kind == "relation" else "事实"
        body = clean(item.text).rstrip("。")
        out.append(f"{item.ref} {kind}：{body}。" + ("；".join(pieces) + "。" if pieces else ""))
    out.append("【前后文】")
    shown: dict[str, str] = {}
    for line in case.lines:
        speaker = "我" if line.role == "owner" else clean(line.speaker)
        text = clean(line.text)
        shown[line.ref] = text
        out.append(f"{line.ref} [{_clock(line.at)}] {speaker}{'〔引用〕' if line.quoted else ''}：{text}")
    out.append(f"【要判的】{'、'.join(case.target)}")
    # 照 L3（render_window）：写出来的每一行再扫一遍。每一段单独扫不出来的，拼成“说话人：原文”可能就是一个验证码
    leftover.update(kind for row in out for kind in scan_types(row, patterns))
    return SoftRequest(
        case.id, "\n".join(out) + "\n", tuple(item.ref for item in case.old), case.target, shown, case.said_at,
        case.private, tuple(sorted(leftover)), dict(sorted(counts.items())),
    )


def case_key(request: SoftRequest, model: str, *, repeat: int = 0) -> str:
    """结论的键：提示词版本和指纹、模型（带 effort）、发出去的文字，第几遍（0 是平常的那一遍）。"""
    return _key_of(request.sha256, model, repeat)
