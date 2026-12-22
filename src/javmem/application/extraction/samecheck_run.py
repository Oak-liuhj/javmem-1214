"""合并卡片上模型的看法（第五轮第 54 条）调模型的那一半（D314 ③，H3.23 减肥：从 javmem.application.extraction.samecheck 原样劈出来，
连 javmem.application.governance.entities 的 sendable_of）：送什么（Sendable、JudgeRequest、build_request、sendable_of）、读回复、存过的、一次调用（judge）。
规矩写在 javmem.application.extraction.samecheck 开头。

正式库没开过（卡片都是 --no-model 出的），不装这一半：主包的 samecheck 留着版本、提示词指纹、输出结构、几种状态、
Judgment（卡片上那一行）、撤回要用的 forget_judgments。没装时 entities --show 照出卡片，模型那一行写“没调模型（这里没装）”。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass
from typing import TYPE_CHECKING

from javmem.application.extraction.extract import DONE, ExtractOptions, FormatError, Model, ModelRun
from javmem.application.extraction.samecheck import (
    BUDGET,
    CACHED,
    FAILED,
    JUDGE_PROMPT_VERSION,
    JUDGE_SCHEMA,
    NOT_SENT,
    OK,
    SAME,
    Judgment,
    load_judge_prompt,
)
from javmem.domain.extraction.merge import name_key
from javmem.domain.governance.redaction import REDACTION_TYPES, RedactionPattern, redact, scan_types
from javmem.domain.language.names import swap_names
from javmem.infrastructure.models.llm import ModelReply, Usage
from javmem.shared.runtime.timeutil import iso
from javmem.shared.runtime.usage import TokenLedger

if TYPE_CHECKING:
    from javmem.application.governance.entities import EntityInfo

JUDGE_SCHEMA_NAME = "javmem_m1_v1"


PURPOSE = "merge_judgment"


TAG = "javmem-merge"


QUOTES_PER_ENTITY = 2


OUTPUT_ESTIMATE = 1000  # 开调前估这一次要多少：输入按字数估，输出按这么多


@dataclass(frozen=True)
class Sendable:
    """一个实体能送出去的：名字、类型、别的叫法、事实的条数和起止日子、原话 (句子编号, 包号, 日子, 说话人, 原句)。"""

    name: str
    type: str
    aliases: tuple[str, ...]
    facts: int
    first: str | None
    last: str | None
    quotes: tuple[tuple[str, str, str, str, str], ...]


@dataclass(frozen=True)
class JudgeRequest:
    """待判断的实体合并候选及其证据。"""

    proposal_id: str
    entities: tuple[str, ...]
    text: str
    sentences: tuple[str, ...]
    packets: tuple[str, ...]
    leftover: tuple[str, ...] = ()

    def key(self, model: str, prompt_version: str = JUDGE_PROMPT_VERSION) -> str:
        """返回与模型、版本和输入绑定的缓存键。"""
        sha = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        parts = ("javmem-merge-judgment", *sorted(self.entities), sha, prompt_version, model)
        return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


# ---------- 送什么 ----------


def _clean(text: str) -> str:
    """一行里不能有换行和我们的标注括号：伪造不了别的行。"""
    return " ".join(unicodedata.normalize("NFKC", text).replace("【", "[").replace("】", "]").split())


def build_request(
    proposal_id: str,
    entities: Mapping[str, Sendable | None],
    patterns: Sequence[RedactionPattern],
    owner_keys: Collection[str],
) -> JudgeRequest | str:
    """这条提议要发去问模型的文字。发不了的返回原因（卡片上写“没调模型（原因）”）。"""
    if any(item is None for item in entities.values()):
        return "有实体的名字只在 private 的包里出现过"
    blocks = []
    sentences: list[str] = []
    packets: list[str] = []
    for number, (entity_id, item) in enumerate(entities.items(), start=1):
        assert item is not None
        aliases = [alias for alias in item.aliases if alias != item.name]
        days = (
            f"，{item.first} 到 {item.last}"
            if item.first and item.last and item.first != item.last
            else (f"，{item.first}" if item.first else "")
        )
        head = f"【实体 {number}】名字：{_clean(item.name)}；类型：{item.type}"
        if aliases:
            head += f"；别的叫法：{'、'.join(_clean(alias) for alias in aliases)}"
        head += f"；事实 {item.facts} 条{days}"
        lines = [head]
        for index, (sentence_id, packet_id, day, speaker, text) in enumerate(item.quotes[:QUOTES_PER_ENTITY], start=1):
            lines.append(f"{number}.{index}（{day}，{_clean(speaker)}）{_clean(text)}")
            sentences.append(sentence_id)
            packets.append(packet_id)
        blocks.append("\n".join(lines))
    text = "下面这几个实体是不是同一个？\n\n" + "\n\n".join(blocks) + "\n"
    text, _ = redact(text, patterns)  # 先打码：“密码是”后面带着主人名字的那一串，先换了名字就断开、认不出来了
    text = swap_names(text, dict.fromkeys(owner_keys, "主人"), "[某]")
    found = set(scan_types(text, patterns))
    leftover = tuple(kind for kind in REDACTION_TYPES if kind in found)
    return JudgeRequest(
        proposal_id, tuple(entities), text, tuple(dict.fromkeys(sentences)), tuple(sorted(set(packets))), leftover
    )


# ---------- 回来的 ----------


def parse_judgment(content: str) -> dict[str, object]:
    """模型的回复：是 JSON、字段对、same 是三个之一、理由不是空的。不对算格式错误，消息里不抄回复的内容。"""
    try:
        data = json.loads(content)
    except (ValueError, TypeError, RecursionError):
        raise FormatError("回复不是 JSON") from None
    if not isinstance(data, dict) or set(data) != {"same", "reason"}:
        raise FormatError("回复的字段不对")
    if data["same"] not in SAME or not isinstance(data["reason"], str) or not data["reason"].strip():
        raise FormatError("回复的取值不对")
    try:
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise FormatError("回复里有写不进库的字符") from None
    return {"same": data["same"], "reason": data["reason"].strip()[:500]}


def cached(conn: sqlite3.Connection, key: str) -> Judgment | None:
    """查询与本次判断条件一致的已有结论。"""
    row = conn.execute("SELECT same, reason FROM merge_judgments WHERE judgment_key = ?", (key,)).fetchone()
    return Judgment(CACHED, row["same"], row["reason"]) if row is not None else None


def _now() -> str:
    return iso(datetime.now(timezone.utc).astimezone())


class _JudgeRun(ModelRun):
    """L3 那一套调用的规矩，换掉输出结构、解析、存结果、记调用这几处。在调用它的线程里跑，结果写进账本。"""

    purpose = PURPOSE
    schema = JUDGE_SCHEMA
    schema_name = JUDGE_SCHEMA_NAME

    def __init__(
        self, conn: sqlite3.Connection, model: Model, ledger: TokenLedger | None, options: ExtractOptions
    ) -> None:
        super().__init__(model, None, ledger, options, None, system=load_judge_prompt())  # type: ignore[arg-type]
        self.conn = conn

    def parse(self, content: str, request: object) -> dict[str, object]:
        return parse_judgment(content)

    def save(
        self, window: object, request: object, key: str, reply: ModelReply, parsed: Mapping[str, object], usage: Usage
    ) -> None:
        assert isinstance(request, JudgeRequest)
        self.conn.execute(
            "INSERT OR REPLACE INTO merge_judgments (judgment_key, proposal_id, entities, sentences, packets, prompt_version, model,"
            " same, reason, input_tokens, output_tokens, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                key,
                request.proposal_id,
                json.dumps(list(request.entities)),
                json.dumps(list(request.sentences), ensure_ascii=False),
                json.dumps(list(request.packets), ensure_ascii=False),
                JUDGE_PROMPT_VERSION,
                self.model.cache_name,
                parsed["same"],
                parsed["reason"],
                usage.input_tokens,
                usage.output_tokens,
                _now(),
            ),
        )

    def record_call(self, row: Mapping[str, object]) -> None:  # 调用记在 token 账里就够了
        return None


def judge(
    conn: sqlite3.Connection,
    request: JudgeRequest,
    model: Model,
    *,
    ledger: TokenLedger | None,
    budget: int | None,
    tag: str = TAG,
    options: ExtractOptions | None = None,
) -> Judgment:
    """问一次模型（存过的不再问）。模型说什么都只是卡片上的一行，这里不动别的。"""
    key = request.key(model.cache_name)
    found = cached(conn, key)
    if found is not None:
        return found
    if request.leftover:
        return Judgment(NOT_SENT, detail="打码没打干净")
    options = replace(options or ExtractOptions(concurrency=1), tag=tag, budget=None)  # 额度按总数在上面看
    system = load_judge_prompt()
    if ledger is not None and budget is not None:
        estimate = int((len(system) + len(request.text)) * options.tokens_per_char) + OUTPUT_ESTIMATE
        if ledger.used() + estimate > budget:
            return Judgment(BUDGET)
    run = _JudgeRun(conn, model, ledger, options)
    outcome = run.work(SimpleNamespace(window_id=request.proposal_id), request, key)  # type: ignore[arg-type]
    if outcome.status != DONE:
        return Judgment(FAILED, detail=outcome.detail or outcome.status, usage=outcome.usage)
    found = cached(conn, key)
    assert found is not None
    return Judgment(OK, found.same, found.reason, usage=outcome.usage)


# ---------- 一个实体能送什么（从 javmem.application.governance.entities 挪过来） ----------


def sendable_of(conn: sqlite3.Connection, info: EntityInfo) -> Sendable | None:
    """这个实体能送去问模型的：名字和叫法要在不是 private 的包里有出处（标准名没有的用有出处的叫法代替），原话不送
    private 的。一个能送的名字都没有的返回 None。"""
    from javmem.application.governance.entities import quotes_of

    names = [
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT a.alias FROM aliases AS a JOIN evidence AS v ON v.alias_id = a.alias_id"
            " JOIN packets AS p ON p.packet_id = v.packet_id AND p.revision = v.revision"
            " WHERE a.entity_id = ? AND p.privacy = 'normal' AND p.withdrawn_at IS NULL ORDER BY v.evidence_id",
            (info.entity_id,),
        )
    ]
    if not names:
        return None
    name = next((alias for alias in names if name_key(alias) == name_key(info.name)), names[0])
    quotes = quotes_of(conn, info.entity_id, QUOTES_PER_ENTITY, sendable=True)
    return Sendable(
        name,
        info.type,
        tuple(alias for alias in dict.fromkeys(names) if alias != name),
        info.facts,
        info.first,
        info.last,
        tuple((quote.sentence_id, quote.packet_id, quote.day, quote.speaker, quote.text) for quote in quotes),
    )
