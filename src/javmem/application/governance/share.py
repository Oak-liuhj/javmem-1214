"""点名共享（H3.4，D256 第 4 节 C；做法里要主人定的四件，主人 12-09 都照推荐）。

主人点名一条事实，javmem 在通用区 `general` 写一条新的，原来那条一个字不动。管理命令，只给主人和 CC，不是查询工具
（Bot 第一版不能提议共享）。

**怎么写：** 共享出去的那句话，javmem 替主人打成一个只有一句话的小包（“我：……”，说话的时间是共享那一刻），投进来源
登记里 `share: true` 的那条来源的目录，当场收进来；这种包只进原文层，不送模型抽（javmem.domain.intake.sources、javmem.application.intake.intake）。
共享出去的事实照主人点头的那一份写成一处说法，证据就是小包里那一句（LedgerWriter.write_share_fact）。所以：

- 谁看得到、看得到哪些名字，全照包的区算，查询那一块一行不改：通用区的身份看得到它；同事入口、群里用的身份这种不看
  `general` 的看不到；原条那个区以外的身份看不到原条、原句、原条在哪个区、原来的编号；
- 原来的对话不跟过去：证据只有小包那一句；
- 收回就是撤回这个小包（javmem.application.governance.withdraw 现成的那一套：账本、结果库、向量、问答日志、主图都跟着清；撤回清单里有它，
  恢复备份时照清单再撤一遍）。

**点名、出卡、点头：** `javmem share --library 库 --fact 编号` 只打出卡上要的那一份（共享出去的话、带出去的名字、
谁看得到、敏感标记）和这一份的指纹，什么都不写；主人看过、点了头，加 `--yes --confirm 指纹` 才写（和
`javmem sources add` 一样：拟好以后账本、身份配置变了，指纹就对不上，不写）。改写那句话用 `--text`，改值用 `--value`，
指定带出去的名字用 `--name 实体编号=叫法`。

**不让共享的：** 待确认的（先定了）、被替代了的（共享新的那条）、藏着的、已经在通用区的、同一条已经共享着的（要换说法先
收回）。原条带敏感标记的，共享出去的不带标记，看通用区的身份都看得到：要加 `--allow-sensitive` 多确认
一次（主人 12-09 第 3 件）；带 `private`（不上云）的一律不能：看通用区的 Bot 都跑在云上的模型上。

**中途断了：** 共享清单先记一笔（pending），再投包、收包，最后写说法、记成 active。断在哪一步，下一次 `javmem share`
（不管做什么）先把它接着做完。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from javmem.application.extraction.verify import fold_map
from javmem.application.extraction.write import (
    SHARE_WINDOW_PREFIX,
    LedgerWriter,
    WriteBusy,
    admin_ledger,
    writer_options,
)
from javmem.application.intake.intake import IntakeBusy, ingest_one, reconcile_library
from javmem.domain.extraction.merge import OWNER_NAME, entity_id_of, name_key, usable_alias
from javmem.domain.governance.access import ALL
from javmem.domain.governance.redaction import load_patterns, scan_types
from javmem.domain.intake.packet import Rejected, validate_packet
from javmem.domain.intake.packet.model import ORIGIN_SAID, ROLE_OWNER
from javmem.domain.intake.packet.render import deliver, front_matter, next_packet_id
from javmem.domain.intake.sentences import iter_sentences
from javmem.domain.intake.sources import FROM_PRIVATE_TAG, RESERVED_TAG, SHARE_ZONE, Registry, Source, load_registry
from javmem.domain.language.names import name_spans
from javmem.infrastructure.models.embedding import (
    EMBEDDING_DIM,
    Embedder,
    EmbeddingError,
    EmbeddingSettings,
    FakeEmbeddings,
    OpenAIEmbeddings,
    embed_all,
)
from javmem.infrastructure.storage.ledger import open_ledger, transaction
from javmem.infrastructure.storage.vectors import VectorCache, text_sha256
from javmem.shared.runtime.config import PROD, ConfigError, Library, Settings
from javmem.shared.runtime.timeutil import iso, parse_aware
from javmem.shared.runtime.usage import TokenLedger
from javmem.shared.runtime.yamlio import load_yaml

if TYPE_CHECKING:
    from javmem.application.governance.withdraw import WithdrawReport

MAX_TEXT = 500  # 共享出去的一句话最多这么长：要说的多，拆成几次共享
FINGERPRINT_CHARS = 12
OWNER_ID = entity_id_of("人", name_key(OWNER_NAME))  # 主人：名字照主人的配置显示，不用带出去
PENDING, ACTIVE, HIDDEN, UNDONE, PURGED = "pending", "active", "hidden", "undone", "purged"
STATUS_TEXT = {"verified": "原条是核对过的", "inferred": "原条是推断的"}
LIVE_STATES = (PENDING, ACTIVE, HIDDEN)  # 同一条原条有这几种的，不让再共享


class ShareError(Exception):
    """这一条现在不能共享（待确认、被替代、已经共享着、敏感标记没放行……），或者指纹对不上：什么都没写。"""


@dataclass(frozen=True)
class NameUse:
    """带出去的一个名字：小包那句话里写着它，记成这个实体的别名，出处就是那一句。"""

    entity_id: str
    name: str
    canonical: str
    role: str


@dataclass(frozen=True)
class Draft:
    """卡上要的那一份：主人看的就是它，写进去的也是它（指纹照它算）。"""

    library: str
    kind: str
    origin_id: str
    origin_partitions: tuple[str, ...]
    origin_sensitive: tuple[str, ...]
    origin_content: str
    origin_value: str | None
    origin_status: str
    text: str
    rewritten: bool
    subject: str | None
    subject_name: str | None
    attribute: str | None
    value: str | None
    occurred_at: str | None
    time_precision: str
    entities: tuple[tuple[str, str], ...]
    types: tuple[tuple[str, str], ...]  # (实体, 类型)：放回来时实体已经被清掉了，照共享那句话里的名字重建要它
    names: tuple[NameUse, ...]
    unnamed: tuple[tuple[str, str], ...]  # (实体, 现在的标准名)：这句话里没写它的名字
    sensitive_ok: bool
    seen: tuple[str, ...] | None  # 看得到通用区的身份；None 是身份配置没配，看不出
    wide: tuple[str, ...] | None  # 看全部的身份
    unseen: tuple[str, ...] | None  # 这个库的身份里看不到通用区的
    origin_prints: tuple[tuple[str, int, str, str, str | None], ...]  # 原条证据：包、版本、句子、指纹、哪封信
    fingerprint: str = ""
    # 关系（第 5 步）才有：关系、客体、亲属的具体说法、状态、开始结束的日子和精度（照原条，不改）
    relation: dict[str, object] | None = None

    def as_dict(self) -> dict[str, object]:
        """转为可写入操作报告的结构化数据。"""
        return {
            "library": self.library,
            "kind": self.kind,
            "origin": self.origin_id,
            "relation": self.relation,
            "origin_scope": {"partitions": list(self.origin_partitions), "sensitive": list(self.origin_sensitive)},
            "origin_content": self.origin_content,
            "origin_value": self.origin_value,
            "origin_status": self.origin_status,
            "text": self.text,
            "rewritten": self.rewritten,
            "subject": self.subject,
            "subject_name": self.subject_name,
            "attribute": self.attribute,
            "value": self.value,
            "occurred_at": self.occurred_at,
            "time_precision": self.time_precision,
            "entities": [list(item) for item in self.entities],
            "types": [list(item) for item in self.types],
            "names": [
                {"entity_id": use.entity_id, "name": use.name, "canonical": use.canonical, "role": use.role}
                for use in self.names
            ],
            "unnamed": [{"entity_id": entity_id, "canonical": name} for entity_id, name in self.unnamed],
            "sensitive_ok": self.sensitive_ok,
            "seen": None if self.seen is None else list(self.seen),
            "wide": None if self.wide is None else list(self.wide),
            "unseen": None if self.unseen is None else list(self.unseen),
            "fingerprint": self.fingerprint,
        }


@dataclass
class ShareReport:
    """共享操作的处理状态及涉及的包。"""

    library: str
    share_id: int | None = None
    packet_id: str | None = None
    item_id: str | None = None
    resumed: list[int] = field(default_factory=list)  # 上一次没做完、这一次接着做完的共享
    vectors: int = 0
    problems: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        """转为可写入操作报告的结构化数据。"""
        return {
            "library": self.library,
            "share": self.share_id,
            "packet": self.packet_id,
            "item": self.item_id,
            "resumed": self.resumed,
            "vectors": self.vectors,
            "problems": self.problems,
        }


# ---------- 来源和身份 ----------


def share_source(registry: Registry, library: str) -> Source:
    """登记表里点名共享用的来源。没有的、测试来源往正式库投的，报配置错误。"""
    source = registry.share_source()
    if source is None:
        raise ConfigError("来源登记表里没有点名共享用的来源：加一条 share: true 的（对话来源、区 [general]、不带标记）")
    if library == PROD and source.env != PROD:
        raise ConfigError(f"点名共享用的来源 {source.id} 是测试来源，往正式库共享要登记成 env: prod")
    if SHARE_ZONE not in registry.domains:
        raise ConfigError(f"来源登记表的 domains 里没有 {SHARE_ZONE}")
    return source


def who_sees(settings: Settings, library: str) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
    """这个库的身份里：看得到通用区的、看全部的、看不到通用区的（照身份配置，和查询接口一样读）。共享出去的不带敏感标记，
    分区这一关过了就看得到。身份配置没配、读不了的是 None（卡上说看不出）。"""
    if settings.access_file is None:
        return None
    try:
        data = load_yaml(settings.access_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, RecursionError):
        return None
    identities = data.get("identities") if isinstance(data, Mapping) else None
    if not isinstance(identities, Mapping):
        return None
    seen: list[str] = []
    wide: list[str] = []
    unseen: list[str] = []
    for name, fields in sorted(identities.items(), key=lambda item: str(item[0])):
        if not isinstance(fields, Mapping) or fields.get("env") != library:
            continue
        partitions = fields.get("partitions")
        if partitions == ALL:
            wide.append(str(name))
        elif isinstance(partitions, list) and SHARE_ZONE in partitions:
            seen.append(str(name))
        else:
            unseen.append(str(name))
    return tuple(seen), tuple(wide), tuple(unseen)


# ---------- 拟卡上那一份 ----------


def _fingerprint(draft: Draft) -> str:
    body = {**draft.as_dict(), "fingerprint": "", "prints": [list(item) for item in draft.origin_prints]}
    digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return digest.hexdigest()[:FINGERPRINT_CHARS]


def _entity_names(conn: sqlite3.Connection, entity_id: str) -> tuple[str, list[str]]:
    """一个实体现在的标准名，和它全部的叫法（标准名、没撤回的别名；只给拟卡用，管理命令看得到全部）。"""
    row = conn.execute("SELECT canonical_name FROM entities WHERE entity_id = ?", (entity_id,)).fetchone()
    canonical = str(row["canonical_name"]) if row is not None else entity_id
    names = [canonical] if row is not None else []
    names += [
        str(one[0])
        for one in conn.execute(
            "SELECT alias FROM aliases WHERE entity_id = ? AND withdrawn_at IS NULL ORDER BY alias", (entity_id,)
        )
    ]
    return canonical, list(dict.fromkeys(names))


def _find_names(
    conn: sqlite3.Connection, text: str, entities: Sequence[tuple[str, str]], chosen: Mapping[str, Sequence[str]]
) -> tuple[list[NameUse], list[tuple[str, str]]]:
    """这句话里写着的、牵涉的每个实体的名字（照 javmem.domain.language.names.name_spans，宁可少认：“email”
    “Mai2026年”里的 Mai 都不算，审阅第 7 条、H3.23 A4）。chosen 是主人指定的（实体 → 叫法），指定了的只用指定的。一个名字整个落在另一个
    更长的名字里面的不算（“李明”在“李明德”里）；同一段字对到两个人的，要主人用 --name 指定。返回 (带出去的名字,
    这句话里没写名字的实体)。"""
    roles = dict(reversed(entities))  # 一个实体有几种角色的，记它排在最前的那一种
    order = list(dict.fromkeys(entity_id for entity_id, _ in entities))
    canonical = {entity_id: _entity_names(conn, entity_id)[0] for entity_id in order}
    candidates: list[tuple[int, int, str, str]] = []  # (起, 止, 实体, 名字)：原文里的位置
    for entity_id in order:
        if entity_id == OWNER_ID:
            continue
        wanted = chosen.get(entity_id)
        for name in wanted if wanted is not None else _entity_names(conn, entity_id)[1]:
            needle, _ = fold_map(name)
            if not needle or not usable_alias(name):
                if wanted is not None:
                    raise ShareError(f"--name 给 {entity_id} 的叫法“{name}”太短，或者不能当名字用")
                continue
            spans = name_spans(text, needle)
            if not spans and wanted is not None:
                raise ShareError(f"--name 给 {entity_id} 的叫法“{name}”不在共享出去的那句话里")
            candidates += [(start, end, entity_id, name) for start, end in spans]
    # 一段被另一段更长的整个盖住的不算（“周建”在“周建华”里，“李明”在“李明德”里）
    kept = [
        one
        for one in candidates
        if not any(
            other[0] <= one[0] and one[1] <= other[1] and other[1] - other[0] > one[1] - one[0] for other in candidates
        )
    ]
    owners: dict[tuple[int, int], set[str]] = {}
    for start, end, entity_id, _ in kept:
        owners.setdefault((start, end), set()).add(entity_id)
    for (start, end), who in sorted(owners.items()):
        if len(who) > 1:
            raise ShareError(
                f"共享出去的那句话里有一个名字对到不止一个人（{'、'.join(sorted(who))}）："
                "用 --name 实体编号=叫法 指定，或者改写这句话"
            )
    uses: dict[tuple[str, str], NameUse] = {}
    for _, _, entity_id, name in sorted(kept, key=lambda one: (order.index(one[2]), one[3])):
        uses.setdefault((entity_id, name), NameUse(entity_id, name, canonical[entity_id], roles[entity_id]))
    named = {use.entity_id for use in uses.values()}
    unnamed = [
        (entity_id, canonical[entity_id]) for entity_id in order if entity_id != OWNER_ID and entity_id not in named
    ]
    return list(uses.values()), unnamed


def _check_text(text: str) -> str:
    text = text.strip()
    if not text:
        raise ShareError("共享出去的那句话是空的")
    if len(text) > MAX_TEXT:
        raise ShareError(f"共享出去的那句话太长（{len(text)} 字，最多 {MAX_TEXT} 字）：拆成几次共享")
    if any(char in text for char in "\r\n  \x85") or any(ord(char) < ord(" ") for char in text):
        raise ShareError("共享出去的那句话要写成一行（不能有换行、控制字符）")
    return text


def kind_of(item_id: str) -> str:
    """编号是事实（F 开头）还是关系（R 开头）。别的不认。"""
    if item_id.startswith("F"):
        return "fact"
    if item_id.startswith("R"):
        return "relation"
    raise ShareError(f"{item_id} 不是事实（F 开头）也不是关系（R 开头）的编号")


def _origin(conn: sqlite3.Connection, item_id: str) -> sqlite3.Row:
    kind = kind_of(item_id)
    what = "事实" if kind == "fact" else "关系"
    row = conn.execute(
        "SELECT * FROM facts WHERE fact_id = ?" if kind == "fact" else "SELECT * FROM relations WHERE relation_id = ?",
        (item_id,),
    ).fetchone()
    if row is None:
        raise ShareError(f"库里没有这条{what}：{item_id}")
    if row["withdrawn_at"] is not None:
        raise ShareError(f"{item_id} 藏着（证据都撤回了，等主人定）：先处理那条待确认")
    if row["status"] == "pending":
        raise ShareError(f"{item_id} 是待确认的：先定了再共享")
    if row["superseded_by"] == item_id:
        raise ShareError(f"{item_id} 是主人否掉的：不能共享")
    if row["superseded_by"] is not None:
        raise ShareError(f"{item_id} 已经被 {row['superseded_by']} 替代了：要共享就共享新的那条")
    if kind == "relation" and row["state"] == "ended":
        raise ShareError(f"{item_id} 这条关系已经结束了：共享现在还算数的（要说以前的事，共享一条说它的事实）")
    if SHARE_ZONE in json.loads(row["scope_partitions"]):
        raise ShareError(f"{item_id} 本来就在通用区（{SHARE_ZONE}），不用共享")
    live = conn.execute(
        f"SELECT share_id FROM shares WHERE origin_id = ? AND state IN ({', '.join('?' for _ in LIVE_STATES)})",
        (item_id, *LIVE_STATES),
    ).fetchone()
    if live is not None:
        raise ShareError(
            f"{item_id} 已经共享着（共享 #{live['share_id']}）：要换说法先收回（javmem share --undo {live['share_id']}）"
        )
    return row


def _prints(conn: sqlite3.Connection, item_id: str) -> tuple[tuple[str, int, str, str, str | None], ...]:
    """原条证据的指纹（不抄原句）：原条以后编号变了（重抽、整本重建），照它认回来。"""
    out = []
    table, column = ("evidence", "fact_id") if kind_of(item_id) == "fact" else ("relation_evidence", "relation_id")
    for row in conn.execute(
        f"SELECT packet_id, revision, sentence_id, sentence_hash, message_id FROM {table} WHERE {column} = ? ORDER BY evidence_id",
        (item_id,),
    ):
        out.append(
            (
                str(row["packet_id"]),
                int(row["revision"]),
                str(row["sentence_id"]),
                str(row["sentence_hash"] or ""),
                row["message_id"],
            )
        )
    return tuple(out)


def make_draft(
    conn: sqlite3.Connection,
    settings: Settings,
    library: str,
    fact_id: str,
    *,
    text: str | None = None,
    value: str | None = None,
    names: Mapping[str, Sequence[str]] | None = None,
    allow_sensitive: bool = False,
) -> Draft:
    """照账本现在的样子拟卡上那一份（只读）。fact_id 也可以是关系的编号（R 开头，第 5 步）。这一条现在不能共享的抛
    ShareError。"""
    row = _origin(conn, fact_id)
    if kind_of(fact_id) == "relation":
        return _relation_draft(
            conn, settings, library, row, text=text, names=names, allow_sensitive=allow_sensitive, value=value
        )
    partitions = tuple(sorted(json.loads(row["scope_partitions"])))
    sensitive = _sensitive(row, fact_id, allow_sensitive)
    original = str(row["content"])
    shared = _check_text(text if text is not None else original)
    rewritten = text is not None and shared != original.strip()
    attribute = row["attribute"]
    final_value = row["value"]
    if value is not None:
        if not attribute:
            raise ShareError(f"{fact_id} 没有属性，只有一句话：改值用不上，改写那句话就行（--text）")
        final_value = value.strip() or None
        if final_value is None:
            raise ShareError("--value 是空的")
    if (rewritten or value is not None) and final_value:
        needle, _ = fold_map(final_value)
        folded, _ = fold_map(shared)
        if needle and needle not in folded:
            raise ShareError(
                f"共享出去的那句话里没有这条的值（{final_value}）：Bot 照样看得到这个值。要么把值写进这句话，"
                "要么用 --value 改成话里写的那个"
            )
    entities: dict[tuple[str, str], None] = {}
    if row["subject_entity_id"]:
        entities[(str(row["subject_entity_id"]), "subject")] = None
    for one in conn.execute(
        "SELECT entity_id, role FROM fact_entities WHERE fact_id = ? ORDER BY role, entity_id", (fact_id,)
    ):
        entities[(str(one["entity_id"]), str(one["role"]))] = None
    ordered = list(entities)
    chosen: dict[str, list[str]] = {}
    for entity_id, spelled in (names or {}).items():
        if entity_id not in {item for item, _ in ordered}:
            raise ShareError(f"--name 写的 {entity_id} 不是这条事实牵涉的实体")
        chosen[entity_id] = [one.strip() for one in spelled if one.strip()]
    uses, unnamed = _find_names(conn, shared, ordered, chosen)
    types = []
    for entity_id in dict.fromkeys(item for item, _ in ordered):
        found = conn.execute("SELECT type FROM entities WHERE entity_id = ?", (entity_id,)).fetchone()
        types.append((entity_id, str(found["type"]) if found is not None else ""))
    subject = str(row["subject_entity_id"]) if row["subject_entity_id"] else None
    subject_name = _entity_names(conn, subject)[0] if subject else None
    sees = who_sees(settings, library)
    draft = Draft(
        library=library,
        kind="fact",
        origin_id=fact_id,
        origin_partitions=partitions,
        origin_sensitive=sensitive,
        origin_content=original,
        origin_value=row["value"],
        origin_status=str(row["status"]),
        text=shared,
        rewritten=rewritten,
        subject=subject,
        subject_name=subject_name,
        attribute=attribute,
        value=final_value,
        occurred_at=row["occurred_from"],
        time_precision=str(row["time_precision"]),
        entities=tuple(ordered),
        types=tuple(types),
        names=tuple(uses),
        unnamed=tuple(unnamed),
        sensitive_ok=bool(sensitive),
        seen=None if sees is None else sees[0],
        wide=None if sees is None else sees[1],
        unseen=None if sees is None else sees[2],
        origin_prints=_prints(conn, fact_id),
    )
    return replace(draft, fingerprint=_fingerprint(draft))


def _sensitive(row: sqlite3.Row, item_id: str, allow_sensitive: bool) -> tuple[str, ...]:
    """原条的敏感标记（主人 12-09 第 3 件）：private 一律不能；主人从 private 放到哪个群的（from-private，D424）跟 private
    一样一律不能；别的要主人另起一张卡确认过、加 --allow-sensitive。"""
    sensitive = tuple(sorted(json.loads(row["scope_sensitive"] or "[]")))
    if RESERVED_TAG in sensitive:
        raise ShareError(f"{item_id} 出自标了 private（不上云）的包：一律不能共享（看通用区的 Bot 都跑在云上的模型上）")
    if FROM_PRIVATE_TAG in sensitive:
        raise ShareError(
            f"{item_id} 出自主人从 private 放到群里的那几句（{FROM_PRIVATE_TAG}）：一律不能共享，放进哪个群就只在哪个群"
        )
    if sensitive and not allow_sensitive:
        raise ShareError(
            f"{item_id} 带着敏感标记（{'、'.join(sensitive)}）：共享出去的不带标记，看通用区的身份都看得到。"
            "主人另起一张卡确认过了，再加 --allow-sensitive"
        )
    return sensitive


def _relation_line(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    """一条关系照管理命令看的写法写成一句（标准名）：主体 关系 客体，亲属带具体说法。卡上默认共享出去的就是这一句。"""
    subject = _entity_names(conn, str(row["subject_entity_id"]))[0]
    target = _entity_names(conn, str(row["object_entity_id"]))[0]
    kinship = f"（{row['kinship']}）" if row["kinship"] else ""
    return f"{subject} {row['relation_type']}{kinship} {target}"


def _relation_draft(
    conn: sqlite3.Connection,
    settings: Settings,
    library: str,
    row: sqlite3.Row,
    *,
    text: str | None,
    names: Mapping[str, Sequence[str]] | None,
    allow_sensitive: bool,
    value: str | None,
) -> Draft:
    """共享一条关系（第 5 步）：主体、关系、客体、亲属的具体说法、状态、开始结束的日子照原条；共享出去的那句话默认是
    “主体 关系 客体”，可以改写，两头的名字都要写在话里（关系的那一句照名字写，没写的那一头别的 Bot 看到的是
    “[没有看得到的叫法]”）。"""
    relation_id = str(row["relation_id"])
    if value is not None:
        raise ShareError("关系没有值：--value 只给事实用")
    partitions = tuple(sorted(json.loads(row["scope_partitions"])))
    sensitive = _sensitive(row, relation_id, allow_sensitive)
    original = _relation_line(conn, row)
    shared = _check_text(text if text is not None else original)
    rewritten = text is not None and shared != original
    subject, target = str(row["subject_entity_id"]), str(row["object_entity_id"])
    ordered = [(subject, "subject"), (target, "object")]
    chosen: dict[str, list[str]] = {}
    for entity_id, spelled in (names or {}).items():
        if entity_id not in (subject, target):
            raise ShareError(f"--name 写的 {entity_id} 不是这条关系的两头")
        chosen[entity_id] = [one.strip() for one in spelled if one.strip()]
    uses, unnamed = _find_names(conn, shared, ordered, chosen)
    if unnamed:
        missing = "、".join(f"{name}（{entity_id}）" for entity_id, name in unnamed)
        raise ShareError(f"关系的两头都要写在共享出去的那句话里，没写的：{missing}")
    types = []
    for entity_id in (subject, target):
        found = conn.execute("SELECT type FROM entities WHERE entity_id = ?", (entity_id,)).fetchone()
        types.append((entity_id, str(found["type"]) if found is not None else ""))
    relation = {
        "relation_type": row["relation_type"],
        "object": target,
        "object_name": _entity_names(conn, target)[0],
        "kinship": row["kinship"],
        "state": row["state"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "valid_from_precision": row["valid_from_precision"],
        "valid_to_precision": row["valid_to_precision"],
    }
    sees = who_sees(settings, library)
    draft = Draft(
        library=library,
        kind="relation",
        origin_id=relation_id,
        origin_partitions=partitions,
        origin_sensitive=sensitive,
        origin_content=original,
        origin_value=None,
        origin_status=str(row["status"]),
        text=shared,
        rewritten=rewritten,
        subject=subject,
        subject_name=_entity_names(conn, subject)[0],
        attribute=None,
        value=None,
        occurred_at=row["valid_from"],
        time_precision=str(row["valid_from_precision"]),
        entities=tuple(ordered),
        types=tuple(types),
        names=tuple(uses),
        unnamed=(),
        sensitive_ok=bool(sensitive),
        seen=None if sees is None else sees[0],
        wide=None if sees is None else sees[1],
        unseen=None if sees is None else sees[2],
        origin_prints=_prints(conn, relation_id),
        relation=relation,
    )
    return replace(draft, fingerprint=_fingerprint(draft))


def card_lines(draft: Draft) -> list[str]:
    """卡上那一份，一行一样（CC 照它做成主人看的选择卡）。"""
    zone = "、".join(draft.origin_partitions)
    tags = f"，敏感标记 {'、'.join(draft.origin_sensitive)}" if draft.origin_sensitive else ""
    what = "事实" if draft.kind == "fact" else "关系"
    lines = [
        f"点名共享（还没写）：{draft.library} 库的{what} {draft.origin_id}（在 {zone} 区{tags}）→ 通用区 {SHARE_ZONE}，原条不动",
        f"  原条：{draft.origin_content}（{STATUS_TEXT.get(draft.origin_status, draft.origin_status)}；"
        "共享出去的算主人自己说的、核对过）",
        f"  共享出去的那句话（{'主人改写的' if draft.rewritten else '照原条'}）：{draft.text}",
    ]
    if draft.relation is not None:
        relation = draft.relation
        kinship = f"（{relation['kinship']}）" if relation.get("kinship") else ""
        lines.append(
            f"  关系：{draft.subject_name} {relation['relation_type']}{kinship} {relation['object_name']}；状态：{relation['state']}；"
            f"开始：{relation['valid_from'] or '不知道'}（{relation['valid_from_precision']}）；"
            f"结束：{relation['valid_to'] or '没写'}（{relation['valid_to_precision']}）"
        )
    else:
        lines.append(
            f"  主体：{draft.subject_name or '没有'}；属性：{draft.attribute or '没有'}；值：{draft.value or '没有'}"
            f"{'（原条是 ' + str(draft.origin_value) + '）' if draft.value != draft.origin_value else ''}；"
            f"时间：{draft.occurred_at or '不知道'}（{draft.time_precision}）"
        )
    if draft.names:
        lines.append(
            "  带出去的名字："
            + "；".join(
                f"{use.name}（{use.canonical if use.canonical != use.name else '就是标准名'}）" for use in draft.names
            )
        )
    for entity_id, canonical in draft.unnamed:
        lines.append(
            f"  这句话里没写 {canonical}（{entity_id}）的名字：别的 Bot 那里显示成“[没有看得到的叫法]”，要显示就写进这句话"
        )
    if draft.seen is None:
        lines.append("  谁看得到：身份配置没配，看不出（JAVMEM_ACCESS_FILE）")
    else:
        lines.append(
            f"  谁看得到：{'、'.join(draft.seen) or '没有'}；看全部的：{'、'.join(draft.wide or ()) or '没有'}"
        )
        lines.append(f"  看不到（不看通用区）：{'、'.join(draft.unseen or ()) or '没有'}")
    if draft.origin_sensitive:
        lines.append(
            f"  注意：原条带着敏感标记 {'、'.join(draft.origin_sensitive)}，共享出去的不带，上面看得到的身份都看得到"
        )
    lines.append(f"  指纹：{draft.fingerprint}")
    return lines


# ---------- 写进去 ----------


def _render(source: Source, library: Library, packet_id: str, moment: datetime, text: str) -> str:
    """一个只有一句话的对话包：说话人是主人，时间是共享那一刻（到分钟），区是通用区，不带标记。"""
    minute = moment.replace(second=0, microsecond=0)
    clock = f"{minute.hour:02d}:{minute.minute:02d}"
    header = front_matter(
        packet_id=packet_id,
        created_at=moment,
        source=source.id,
        framework=source.framework or "javmem",
        channel="chat",
        env=library.name,
        kind="adhoc",
        covers_from=minute,
        covers_to=minute,
        domain=[SHARE_ZONE],
    )
    return f"{header}\n## 原话 · {clock}\n- [{clock}] 我：{text}\n"


def _check_rendered(
    settings: Settings, registry: Registry, source: Source, library: Library, packet_id: str, rendered: str
) -> None:
    """投之前照收件的读法读一遍：合规，每一句都是主人自己说的原话（不是转发、外部、引用，没有附件），也没碰上要打码的东西。
    话里写的“[转发 …]”“[外部:…]”这类会变成标记，就不是主人点头的那样了。"""
    try:
        packet = validate_packet(
            rendered.encode("utf-8"),
            filename=f"{packet_id}.md",
            directory=source.id,
            library=library.name,
            registry=registry,
        )
    except Rejected as rejection:
        raise ShareError(f"共享出去的那句话打成包以后不合规（{rejection.code}）：改写一下") from None
    sentences = list(iter_sentences(packet))
    if not sentences or any(
        one.origin != ORIGIN_SAID or one.speaker_role != ROLE_OWNER or one.quoted or one.section_kind != "raw"
        for one in sentences
    ):
        raise ShareError(
            "共享出去的那句话打成包以后不是主人自己说的原话的样子（开头写了 [转发 …]、[外部:…] 这类标记）：改写一下"
        )
    hits = scan_types(packet.text, load_patterns(settings.redaction_file))
    if hits:
        raise ShareError(f"共享出去的那句话里有要打码的东西（{'、'.join(sorted(hits))}）：改写一下，别把它共享出去")


def _used_ids(conn: sqlite3.Connection, folder: Path) -> set[str]:
    used = {
        str(row[0])
        for row in conn.execute("SELECT packet_id FROM packets UNION SELECT packet_id FROM withdrawn_packets")
    }
    used |= {str(row[0]) for row in conn.execute("SELECT packet_id FROM shares")}
    if folder.is_dir():
        used |= {path.stem for path in folder.glob("*.md")}
    return used


def write_share_claim(
    conn: sqlite3.Connection, writer: LedgerWriter, row: sqlite3.Row, vectors: Mapping[str, bytes], now: str
) -> str:
    """照共享清单那一行写说法（第一次写、中途断了接着写、放回来重写都走这里）。不自己开事务。"""
    packet = conn.execute(
        "SELECT revision FROM packets WHERE packet_id = ? AND state = 'current' AND withdrawn_at IS NULL",
        (row["packet_id"],),
    ).fetchone()
    if packet is None:
        raise ShareError(f"共享 #{row['share_id']} 的小包 {row['packet_id']} 没收进来：看 failed/ 底下它的 .error.txt")
    shape = json.loads(row["shape"])
    names = [(str(one["entity_id"]), str(one["name"])) for one in json.loads(row["names"])]
    moved = _entities_back(conn, shape, names, now)
    subject = moved.get(shape["subject"]) if shape["subject"] else None
    entities = [
        (restored, str(role)) for entity_id, role in shape["entities"] if (restored := moved.get(str(entity_id)))
    ]
    restored_names = [(restored, name) for entity_id, name in names if (restored := moved.get(entity_id))]
    if row["kind"] == "relation":
        target = moved.get(str(shape["object"]))
        if subject is None or target is None:
            raise ShareError(f"共享 #{row['share_id']} 这条关系的一头不在了，写不回去")
        return writer.write_share_relation(
            share_id=int(row["share_id"]),
            packet_id=str(row["packet_id"]),
            revision=int(packet["revision"]),
            subject=subject,
            relation_type=str(shape["relation_type"]),
            target=target,
            kinship=shape.get("kinship"),
            state=str(shape["state"]),
            valid_from=shape.get("valid_from"),
            valid_to=shape.get("valid_to"),
            valid_from_precision=str(shape.get("valid_from_precision") or "unknown"),
            valid_to_precision=str(shape.get("valid_to_precision") or "unknown"),
            names=restored_names,
            now=now,
        )
    return writer.write_share_fact(
        share_id=int(row["share_id"]),
        packet_id=str(row["packet_id"]),
        revision=int(packet["revision"]),
        content=str(row["content"]),
        subject=subject,
        attribute=shape["attribute"],
        value=shape["value"],
        occurred_at=shape["occurred_at"],
        time_precision=shape["time_precision"],
        entities=entities,
        names=restored_names,
        vectors=vectors,
        now=now,
    )


def _entities_back(
    conn: sqlite3.Connection, shape: Mapping[str, object], names: Sequence[tuple[str, str]], now: str
) -> dict[str, str | None]:
    """共享那时牵涉的实体现在是谁：还在的照旧；被清掉了的（原条撤回了，只被它用着的实体跟着删了，主人又说放回来）照共享
    那句话里带出去的第一个名字重建（编号照名字算，和写账按名字建实体一样），不把原条那边的标准名带回来；这句话里没写它的
    名字的不挂（None）。主人照旧挂回去。"""
    types = shape.get("types")
    if not isinstance(types, dict):
        types = {}
    first: dict[str, str] = {}
    for entity_id, label in names:
        first.setdefault(entity_id, label)
    moved: dict[str, str | None] = {}
    wanted = [str(shape["subject"])] if shape.get("subject") else []
    entities = shape.get("entities") or []
    if not isinstance(entities, list):
        raise ShareError("共享记录的实体列表格式不正确")
    wanted.extend(str(entity_id) for entity_id, _ in entities)
    for entity_id in dict.fromkeys(wanted):
        if conn.execute("SELECT 1 FROM entities WHERE entity_id = ?", (entity_id,)).fetchone() is not None:
            moved[entity_id] = entity_id
            continue
        if entity_id == OWNER_ID:
            conn.execute(
                "INSERT OR IGNORE INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key)"
                " VALUES (?, ?, '人', ?, ?, ?)",
                (OWNER_ID, OWNER_NAME, now, now, name_key(OWNER_NAME)),
            )
            moved[entity_id] = OWNER_ID
            continue
        name, kind = first.get(entity_id), str(types.get(entity_id) or "")  # type: ignore[union-attr]
        if not name or not kind:
            moved[entity_id] = None
            continue
        rebuilt = entity_id_of(kind, name_key(name))
        conn.execute(
            "INSERT OR IGNORE INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (rebuilt, name, kind, now, now, name_key(name)),
        )
        moved[entity_id] = rebuilt
    return moved


def _deliver_and_ingest(
    settings: Settings, conn: sqlite3.Connection, source: Source, library: Library, row: sqlite3.Row
) -> None:
    """小包投进来源目录、当场收进来。已经收进来的不再投（中途断了接着做时）。"""
    current = conn.execute(
        "SELECT 1 FROM packets WHERE packet_id = ? AND state = 'current'", (row["packet_id"],)
    ).fetchone()
    if current is not None:
        return
    folder = library.inbox / source.id
    path = folder / f"{row['packet_id']}.md"
    if not path.is_file():
        shared_at = parse_aware(row["shared_at"])
        if shared_at is None:
            raise ShareError("共享记录的时间无效")
        rendered = _render(source, library, str(row["packet_id"]), shared_at, str(row["content"]))
        path = deliver(folder, path.name, rendered)
    report = ingest_one(settings, library, conn, path)
    accepted = conn.execute(
        "SELECT extraction FROM packets WHERE packet_id = ? AND state = 'current'", (row["packet_id"],)
    ).fetchone()
    if accepted is None:
        codes = "、".join(
            sorted({outcome.result + (f":{outcome.code}" if outcome.code else "") for outcome in report.outcomes})
        )
        codes = codes or "没收"
        raise ShareError(
            f"共享 #{row['share_id']} 的小包 {row['packet_id']} 没收进来（{codes}）：看 failed/ 底下它的 .error.txt"
        )
    if accepted["extraction"] != "skipped":
        raise ShareError(f"小包 {row['packet_id']} 收进来却排了队等抽取：来源登记里 {source.id} 要写 share: true")


def _resume(
    settings: Settings, conn: sqlite3.Connection, writer: LedgerWriter, source: Source, library: Library, now: str
) -> list[int]:
    """上一次没做完的接着做完，共享清单和账本对上：

    - pending：投包、收包、写说法、记成 active；
    - active、小包却撤回了的（有人直接撤回了这个小包，或者恢复备份时照撤回清单又撤了一遍）：记成收回了。
    收回了、小包还没撤回的（收回断在中间）不在这里撤：撤回要自己拿锁，见 resume、undo_share。"""
    for row in conn.execute(
        "SELECT s.* FROM shares AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.state = 'current'"
        " WHERE s.state = ? AND p.withdrawn_at IS NOT NULL ORDER BY s.share_id",
        (ACTIVE,),
    ).fetchall():
        with transaction(conn):
            writer._share_undone(row, now)  # 开着的待确认跟着关掉
    done = []
    for row in conn.execute("SELECT * FROM shares WHERE state = ? ORDER BY share_id", (PENDING,)).fetchall():
        if writer._origin_withdrawn(row):  # 没写完、原条就撤回了：不再共享出去（小包由 _left_to_withdraw 收拾）
            with transaction(conn):
                writer._share_undone(row, now)
            continue
        _deliver_and_ingest(settings, conn, source, library, row)
        with transaction(conn):
            item = share_written(conn, row) or write_share_claim(conn, writer, row, {}, now)
            conn.execute(
                "UPDATE shares SET state = ?, item_id = ?, updated_at = ? WHERE share_id = ?",
                (ACTIVE, item, now, row["share_id"]),
            )
            _audit(conn, int(row["share_id"]), str(row["kind"]), item, str(row["packet_id"]), now)
        done.append(int(row["share_id"]))
    return done


def share_written(conn: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    """这一次共享的说法已经写了的，它现在挂在哪条事实、关系上；没写的 None。"""
    window = f"{SHARE_WINDOW_PREFIX}{row['share_id']}"
    found = conn.execute(
        "SELECT fact_id FROM fact_claims WHERE window_id = ?"
        if row["kind"] == "fact"
        else "SELECT relation_id FROM relation_claims WHERE window_id = ?",
        (window,),
    ).fetchone()
    return str(found[0]) if found is not None else None


def _audit(conn: sqlite3.Connection, share_id: int, kind: str, item: str, packet_id: str, now: str) -> None:
    """留痕：主人点名共享的这一条（tier owner）。依据只写共享编号和小包号，不抄那句话：留痕不跟着撤回、彻底删除走，
    抄了字的话，小包彻底删除以后账本里还留着它。"""
    conn.execute(
        "INSERT INTO audit_log (check_kind, item_kind, item_id, trusted, basis, created_at, tier, judge)"
        " VALUES ('share', ?, ?, 'owner', ?, ?, 'owner', ?)",
        (kind, item, f"共享 #{share_id}，小包 {packet_id}", now, f"share #{share_id}"),
    )


def default_embedder() -> Embedder | None:
    """本机向量服务（JAVMEM_EMBEDDING_*）。没配好的不调：缺的向量下一次 javmem write 补。"""
    try:
        return OpenAIEmbeddings(EmbeddingSettings.from_env())
    except ConfigError:
        return None


def _fill(
    settings: Settings, conn: sqlite3.Connection, embedder: Embedder | None, library: str, fact_id: str | None
) -> tuple[int, str | None]:
    """共享的那条的向量：缓存里有的直接用，没有的问本机向量服务（一条）。只补它一条：这本账里别的缺着的，照旧由
    javmem write 补（共享不顺手拉一大批，向量服务线上也在用）。调不通只记一句，账照写了，下一次 javmem write 补。"""
    if embedder is None or fact_id is None:
        return 0, None
    row = conn.execute("SELECT content FROM facts WHERE fact_id = ?", (fact_id,)).fetchone()
    if row is None:
        return 0, None
    text = str(row["content"])
    have = conn.execute(
        "SELECT 1 FROM fact_vectors WHERE fact_id = ? AND model = ? AND text_sha256 = ?",
        (fact_id, embedder.name, text_sha256(text)),
    ).fetchone()
    if have is not None:  # 同一条事实（别的共享、别的包也说过）早就有这段文字的向量
        return 0, None
    record = None
    if not isinstance(embedder, FakeEmbeddings):
        ledger = TokenLedger(_token_ledger(settings))

        def record(digest: str, attempt: int, status: str, tokens: int, seconds: float, estimated: bool) -> None:
            ledger.append(
                {
                    "at": iso(datetime.now(timezone.utc).astimezone()),
                    "tag": f"share-{library}",
                    "purpose": "embedding",
                    "model": embedder.name,
                    "window_id": "",
                    "cache_key": digest,
                    "attempt": attempt,
                    "status": status,
                    "input_tokens": tokens,
                    "output_tokens": 0,
                    "reasoning_tokens": 0,
                    "cached_tokens": 0,
                    "seconds": round(seconds, 3),
                }
            )

    try:
        with VectorCache(settings.require_data_dir() / "vectors") as cache:
            found = cache.get(embedder.name, [text])
            if text not in found:
                found.update(
                    embed_all([text], embedder, record=record, store=lambda done: cache.put(embedder.name, done))
                )
    except EmbeddingError as error:
        return 0, f"向量服务没调通（{error.kind}）：共享的那条先没有向量，下一次 javmem write 补"
    vector = found.get(text)
    if vector is None or len(vector) != 4 * EMBEDDING_DIM:
        return 0, "向量服务没给这一条的向量：共享的那条先没有向量，下一次 javmem write 补"
    with transaction(conn):  # 只写文字没变的（问服务的这一会儿里文字不会变：写账的锁拿着）
        cursor = conn.execute(
            "INSERT OR REPLACE INTO fact_vectors (fact_id, model, dim, text_sha256, vector, created_at)"
            " SELECT ?1, ?2, ?3, ?4, ?5, ?6 WHERE EXISTS (SELECT 1 FROM facts WHERE fact_id = ?1 AND content = ?7)",
            (fact_id, embedder.name, EMBEDDING_DIM, text_sha256(text), vector, iso(settings.now()), text),
        )
    return max(cursor.rowcount, 0), None


def _token_ledger(settings: Settings) -> Path:
    from javmem.shared.runtime.usage import token_ledger_path  # 和写账、主图记同一本 token 账

    return token_ledger_path(settings)


def share_fact(
    settings: Settings,
    library_name: str,
    fact_id: str,
    *,
    confirm: str,
    text: str | None = None,
    value: str | None = None,
    names: Mapping[str, Sequence[str]] | None = None,
    allow_sensitive: bool = False,
    embedder: Embedder | None = None,
) -> ShareReport:
    """主人点了头的那一份写进去：拿收件锁、写账的锁，对账，先把上一次没做完的接着做完，照现在的账本再拟一遍、核指纹，
    记共享清单、投包、收包、写说法。拿不到锁抛 IntakeBusy、WriteBusy；指纹对不上、现在不能共享抛 ShareError。"""
    library = settings.library(library_name)
    registry = load_registry(settings.sources_file)
    source = share_source(registry, library_name)
    options = writer_options(settings)
    report = ShareReport(library_name)
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        now = iso(settings.now())
        writer = LedgerWriter(
            conn, extracted_by="", embedding_model=embedder.name if embedder else "", register=False, **options
        )  # type: ignore[arg-type]
        report.resumed = _resume(settings, conn, writer, source, library, now)
        draft = make_draft(
            conn, settings, library_name, fact_id, text=text, value=value, names=names, allow_sensitive=allow_sensitive
        )
        if draft.fingerprint != confirm:
            raise ShareError(
                f"指纹对不上（现在是 {draft.fingerprint}，给的是 {confirm}）：拟好以后账本或者身份配置变了，"
                "不加 --yes 再跑一遍，照新的那一份再问主人"
            )
        moment = settings.now()
        folder = library.inbox / source.id
        minute = moment.replace(second=0, microsecond=0)
        packet_id = next_packet_id(minute, source.id, _used_ids(conn, folder))
        rendered = _render(source, library, packet_id, moment, draft.text)
        _check_rendered(settings, registry, source, library, packet_id, rendered)
        shape: dict[str, object] = {
            "subject": draft.subject,
            "attribute": draft.attribute,
            "value": draft.value,
            "occurred_at": draft.occurred_at,
            "time_precision": draft.time_precision,
            "entities": [list(item) for item in draft.entities],
            "types": dict(draft.types),
        }
        origin_shape: dict[str, object] = {
            "subject": draft.subject,
            "attribute": draft.attribute,
            "value": draft.origin_value,
            "occurred_at": draft.occurred_at,
            "time_precision": draft.time_precision,
            "status": draft.origin_status,
        }
        if draft.relation is not None:  # 关系（第 5 步）：关系、客体、状态、日子照原条
            shape.update(
                {
                    name: draft.relation[name]
                    for name in (
                        "relation_type",
                        "object",
                        "kinship",
                        "state",
                        "valid_from",
                        "valid_to",
                        "valid_from_precision",
                        "valid_to_precision",
                    )
                }
            )
            origin_shape.update(
                {
                    "relation_type": draft.relation["relation_type"],
                    "object": draft.relation["object"],
                    "state": draft.relation["state"],
                }
            )
        with transaction(conn):
            cursor = conn.execute(
                "INSERT INTO shares (kind, state, packet_id, origin_id, origin_partitions, origin_sensitive, origin_prints,"
                " origin_shape, content, shape, names, rewritten, sensitive_ok, fingerprint, shared_at, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    draft.kind,
                    PENDING,
                    packet_id,
                    draft.origin_id,
                    json.dumps(list(draft.origin_partitions), ensure_ascii=False),
                    json.dumps(list(draft.origin_sensitive), ensure_ascii=False),
                    json.dumps([list(item) for item in draft.origin_prints], ensure_ascii=False),
                    json.dumps(origin_shape, ensure_ascii=False, sort_keys=True),
                    draft.text,
                    json.dumps(shape, ensure_ascii=False, sort_keys=True),
                    json.dumps(
                        [{"entity_id": use.entity_id, "name": use.name} for use in draft.names], ensure_ascii=False
                    ),
                    int(draft.rewritten),
                    int(draft.sensitive_ok),
                    draft.fingerprint,
                    iso(moment),
                    now,
                    now,
                ),
            )
            report.share_id = int(cursor.lastrowid or 0)
            report.packet_id = packet_id
        report.resumed += [
            one for one in _resume(settings, conn, writer, source, library, now) if one != report.share_id
        ]
        item = conn.execute("SELECT item_id FROM shares WHERE share_id = ?", (report.share_id,)).fetchone()
        report.item_id = str(item["item_id"]) if item is not None and item["item_id"] else None
        report.vectors, problem = _fill(settings, conn, embedder, library_name, report.item_id)
        if problem:
            report.problems.append(problem)
    return report


def resume(
    settings: Settings, library_name: str, *, store_dir: Path | None = None, vectors_dir: Path | None = None
) -> list[int]:
    """把上一次没做完的接着做完：没写完的共享写完（_resume），收回了、小包还没撤回的接着撤回。返回写完的共享编号。"""
    library = settings.library(library_name)
    source = share_source(load_registry(settings.sources_file), library_name)
    options = writer_options(settings)
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False, **options)  # type: ignore[arg-type]
        done = _resume(settings, conn, writer, source, library, iso(settings.now()))
        leftover = _left_to_withdraw(conn, library, source)
    if leftover:
        _withdraw_packets(settings, library_name, leftover, store_dir=store_dir, vectors_dir=vectors_dir)
    return done


# ---------- 收回 ----------


def _left_to_withdraw(conn: sqlite3.Connection, library: Library, source: Source) -> list[str]:
    """收回了（undone、purged）的共享里，小包还没撤回的：收了的返回包号（要撤回）；还没收进来的（没写完就收回了），收件
    目录里那个文件删掉，免得下一次收件把它收进来。"""
    todo: list[str] = []
    for row in conn.execute(
        "SELECT share_id, packet_id FROM shares WHERE state IN (?, ?) ORDER BY share_id", (UNDONE, PURGED)
    ):
        packet = conn.execute(
            "SELECT withdrawn_at FROM packets WHERE packet_id = ? AND state = 'current'", (row["packet_id"],)
        ).fetchone()
        if packet is None:
            stray = library.inbox / source.id / f"{row['packet_id']}.md"
            if stray.is_file():
                stray.unlink()
        elif packet["withdrawn_at"] is None:
            todo.append(str(row["packet_id"]))
    return todo


def _withdraw_packets(
    settings: Settings,
    library_name: str,
    packets: Sequence[str],
    *,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> WithdrawReport:
    from javmem.application.governance.withdraw import withdraw  # 撤回那边要引用这边（跟着原条），放这里免得互相引用

    return withdraw(settings, library_name, packets=packets, store_dir=store_dir, vectors_dir=vectors_dir)


@dataclass
class UndoShareReport:
    """共享撤销结果及需继续清理的对象。"""

    library: str
    share_id: int
    packet_id: str
    item_id: str | None
    withdrawn: WithdrawReport | None = None  # 撤回小包的报告；小包还没收进来（没写完就收回了）的是 None

    def as_dict(self) -> dict[str, object]:
        """转为可写入操作报告的结构化数据。"""
        return {
            "library": self.library,
            "share": self.share_id,
            "packet": self.packet_id,
            "item": self.item_id,
            "withdraw": None if self.withdrawn is None else self.withdrawn.to_dict(),
        }


def _live_packet(conn: sqlite3.Connection, packet_id: str) -> bool:
    """小包收进来了、现行、没撤回。"""
    return (
        conn.execute(
            "SELECT 1 FROM packets WHERE packet_id = ? AND state = 'current' AND withdrawn_at IS NULL", (packet_id,)
        ).fetchone()
        is not None
    )


def _close_share_reviews(conn: sqlite3.Connection, writer: LedgerWriter, share_id: int, now: str, *, by: str) -> None:
    """这一条共享开着的待确认照“删掉”关掉（收回了、彻底删除了，没什么要定的了）。不自己开事务。"""
    from javmem.application.extraction.write import DROP

    for review in conn.execute(
        "SELECT review_id FROM review_queue WHERE kind = 'other' AND decided_at IS NULL AND json_extract(claims, '$.share') = ?",
        (share_id,),
    ).fetchall():
        writer.close_share_review(int(review["review_id"]), DROP, now, by=by, done=True)


def _mark_undone(settings: Settings, library: Library, source: Source, share_id: int, *, by: str = "owner") -> None:
    """共享清单记成收回了（小包已经撤回、或者没收进来）：这一条共享开着的待确认照“删掉”关掉，没收进来的小包文件删掉。
    看小包收没收进来（undo_share 那一步）和这里拿到锁中间，收件正好把没写完的小包收进来了的，在锁里撤回（复审：不然清单
    说收回了、原文层里还查得到，要等下一次跟着原条才撤）。"""
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        now = iso(settings.now())
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
        with transaction(conn):
            _close_share_reviews(conn, writer, share_id, now, by=by)
            conn.execute(
                "UPDATE shares SET state = ?, undone_at = coalesce(undone_at, ?), updated_at = ?"
                " WHERE share_id = ? AND state != ?",
                (UNDONE, now, now, share_id, PURGED),
            )
            # 没收进来的小包文件删掉；收进来了、还看得到的撤回（只在账本里：这种小包没有说法、向量、结果库的窗口）
            for packet_id in _left_to_withdraw(conn, library, source):
                for row in conn.execute("SELECT * FROM shares WHERE packet_id = ?", (packet_id,)).fetchall():
                    writer._withdraw_share_packet(row, now)


def undo_share(
    settings: Settings,
    library_name: str,
    share_id: int,
    *,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> UndoShareReport:
    """收回共享：先撤回小包（javmem.application.governance.withdraw 自己拿收件锁、写账的锁、结果库的锁：通用区里的那条、带出去的名字、结果库、
    向量、问答日志照撤回的规矩清；撤回清单里记着它，恢复备份时照清单再撤一遍；撤回里跟着原条那一步看到小包撤回了，共享
    清单就记成收回了），再把共享清单、这一条开着的待确认收拾好。原条不动。先撤回再记：结果库被占着（一轮抽取正在跑）的，
    撤回拿不到锁、什么都不动、照实说忙（审阅第 1 条：不会留下“清单说收回了、别的 Bot 还看得到”）。没有这一条、早就收回了的
    抛 ShareError。"""
    library = settings.library(library_name)
    source = share_source(load_registry(settings.sources_file), library_name)
    conn = open_ledger(library)
    try:
        row = conn.execute("SELECT * FROM shares WHERE share_id = ?", (share_id,)).fetchone()
        live = row is not None and _live_packet(conn, str(row["packet_id"]))
    finally:
        conn.close()
    if row is None:
        raise ShareError(f"这本账里没有共享 #{share_id}（javmem share --library {library_name} --list 看共享过的）")
    if row["state"] in (UNDONE, PURGED) and not live:
        raise ShareError(f"共享 #{share_id} 早就收回了")
    report = UndoShareReport(library_name, share_id, str(row["packet_id"]), row["item_id"])
    if live:
        report.withdrawn = _withdraw_packets(
            settings, library_name, [str(row["packet_id"])], store_dir=store_dir, vectors_dir=vectors_dir
        )
    _mark_undone(settings, library, source, share_id)
    return report


# ---------- 原条变了：处理那条待确认、彻底删除以后 ----------


def share_review(conn: sqlite3.Connection, review_id: int) -> tuple[int, str] | None:
    """这一条待确认是不是点名共享的：是的返回 (共享编号, 细分的种类)，不是 None。"""
    from javmem.application.extraction.write import SHARE_REASONS, review_type

    row = conn.execute("SELECT kind, claims FROM review_queue WHERE review_id = ?", (review_id,)).fetchone()
    if row is None:
        return None
    claims = json.loads(row["claims"])
    reason = review_type(row["kind"], claims) if isinstance(claims, dict) else row["kind"]
    if reason not in SHARE_REASONS:
        return None
    return int(claims["share"]), reason


_PRIVATE_NOW = (
    "共享出去的那句话照的那几句，所在的包现在标成了 private（不上云），又没有别的包这么说：一律不能共享，放不回来。"
    "可以删掉、接着藏着"
)


def decide(
    settings: Settings,
    library_name: str,
    review_id: int,
    decision: str,
    *,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> int:
    """处理一条点名共享的待确认（javmem review --decide 认出是共享的转到这里；主人 12-09 第 2 件）：

    - 原条撤回了（共享的那条藏着）：放回来（keep_frozen：解除小包的撤回，照共享清单重写说法，不调模型；主人担保，以后不再
      跟着原条）、删掉（drop：小包照旧撤回着，共享清单记收回）、接着藏着（keep_hidden）；
    - 原条被替代了、没了（共享的那条照旧在）：照旧留着（keep_frozen：同一个样子不再问）、收回（drop：撤回小包）。
    收回先撤回小包、再记（撤回拿不到结果库的锁就什么都不动、说忙，审阅第 1 条）。放回来：小包撤回着的先解除撤回；整本重建
    以后小包不在新账本里的（撤回记录先导进来、收包时没收），照共享清单重投、当场收（审阅第 5 条），再重写说法；断在中间的，
    下一次撤回、写账、每天的提醒看到它还藏着、小包又看得到，把小包撤回，再定一次就是。返回共享编号。不能这样定的抛
    ValueError；拿不到锁抛 IntakeBusy、WriteBusy、StoreBusy；小包重投、收不进来抛 ShareError。"""
    from javmem.application.extraction.write import DECISIONS, DROP, KEEP_FROZEN, KEEP_HIDDEN, SHARE_ORIGIN_WITHDRAWN
    from javmem.application.governance.withdraw import unwithdraw

    library = settings.library(library_name)
    source = share_source(load_registry(settings.sources_file), library_name)
    options = writer_options(settings)
    data_dir = settings.require_data_dir()
    conn = open_ledger(library)
    try:
        found = share_review(conn, review_id)
        open_row = conn.execute("SELECT decided_at FROM review_queue WHERE review_id = ?", (review_id,)).fetchone()
        share = conn.execute("SELECT * FROM shares WHERE share_id = ?", (found[0],)).fetchone() if found else None
        # INV-S-3：照现在的账本判（审阅第 1 条）：问的时候不带 private、后来那一包才成了 private 的，也不放回来
        private = share is not None and LedgerWriter(
            conn, extracted_by="", embedding_model="", register=False
        ).share_turned_private(share)
        live = share is not None and _live_packet(conn, str(share["packet_id"]))
        withdrawn = (
            share is not None
            and conn.execute(
                "SELECT 1 FROM packets WHERE packet_id = ?1 AND state = 'current' AND withdrawn_at IS NOT NULL"
                " UNION ALL SELECT 1 FROM withdrawn_packets WHERE packet_id = ?1 LIMIT 1",
                (share["packet_id"],),
            ).fetchone()
            is not None
        )
    finally:
        conn.close()
    if found is None or share is None or open_row is None or open_row["decided_at"] is not None:
        raise ValueError("没有这条点名共享的待确认，或者已经定过了")
    share_id, reason = found
    if decision not in DECISIONS[reason]:  # 先核：不能这样定的什么都不动（不先解除撤回）
        raise ValueError(f"这种待确认不能这样定（可以定成：{'、'.join(DECISIONS[reason])}）")
    back = reason == SHARE_ORIGIN_WITHDRAWN and decision == KEEP_FROZEN
    hide = reason == SHARE_ORIGIN_WITHDRAWN and decision == KEEP_HIDDEN
    if back and private:  # INV-S-3：照着写的那几句成了 private、又没有别的包撑着的，一律不能共享，主人也放不回来
        raise ValueError(_PRIVATE_NOW)
    if live and (decision == DROP or hide):
        # 收回、删掉：先撤回小包（拿不到锁什么都不动），撤回里跟着原条那一步把清单记成收回了。接着藏着、小包却看得到的
        # （上一次放回来断在中间：解除了撤回、还没重写）：也先撤回，不等下一次跟着原条（复审）
        _withdraw_packets(
            settings, library_name, [str(share["packet_id"])], store_dir=store_dir, vectors_dir=vectors_dir
        )
    if back and withdrawn:  # 放回来：先解除小包的撤回（它自己拿锁），再照共享清单重写说法
        unwithdraw(settings, library_name, [str(share["packet_id"])], shared=True)
    turned = visible = False
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        now = iso(settings.now())
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False, **options)  # type: ignore[arg-type]
        if back:
            row = conn.execute("SELECT * FROM shares WHERE share_id = ?", (share_id,)).fetchone()
            # 拿到锁以后再判一次（复审）：上面判过以后、拿锁以前正好一轮写账，那一包成了 private 的，不放
            turned = writer.share_turned_private(row)
            visible = turned and _live_packet(conn, str(row["packet_id"]))
        if back and not turned:
            _deliver_and_ingest(settings, conn, source, library, row)  # 整本重建以后小包不在新账本里的：照清单重投
            if not _live_packet(conn, str(row["packet_id"])):  # 解除撤回和这里中间，正好一轮写账、提醒把它又撤回了
                raise ShareError(
                    f"共享 #{share_id} 的小包刚解除撤回又被撤回了（正好有一轮写账、撤回在跑）：再定一次就是"
                )
        if not turned:
            with transaction(conn):
                if back:
                    row = conn.execute("SELECT * FROM shares WHERE share_id = ?", (share_id,)).fetchone()
                    item = share_written(conn, row) or write_share_claim(conn, writer, row, {}, now)
                    conn.execute("UPDATE shares SET item_id = ? WHERE share_id = ?", (item, share_id))
                writer.close_share_review(review_id, decision, now, done=True)
    if turned:
        if visible:  # 小包看得到（刚解除了撤回，或者以前断在中间）：撤回去（它自己拿锁），待确认还开着
            _withdraw_packets(
                settings, library_name, [str(share["packet_id"])], store_dir=store_dir, vectors_dir=vectors_dir
            )
        raise ValueError(_PRIVATE_NOW)
    return share_id


def after_purge(
    settings: Settings,
    library_name: str,
    packet_id: str,
    *,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> list[str]:
    """彻底删除一个包以后（javmem.application.governance.withdraw.purge 调；主人 12-09 第 2 件“原条彻底删除了，还没定的跟着删”）：

    - 删的是共享的小包：这一条共享开着的待确认关掉，共享清单那一行的字抹掉（那句话、名字、两份样子），记成 purged；
    - 删的是某条共享的原条证据所在的包：藏着还没定的（接着藏着的也算）、收回了的、没写完的（审阅第 2、6 条），开着的
      待确认关掉（删掉），共享的小包也彻底删除（还看得到的先撤回；没收进来的，收件目录里那个文件删掉、那一行的字抹掉）；
      主人放回来过（担保了）的照旧共享着，只把共享清单里原条那份样子（里面有原条的值）抹掉；
    - 抹了字的，再整理一遍账本，不留在空页、日志里（有查询正读着的，下一次彻底删除、整理时再清）。
    返回跟着彻底删除的共享小包。没有共享清单（老账本）、没有共享的，什么都不做。"""
    from javmem.application.governance.withdraw import purge, vacuum

    library = settings.library(library_name)
    data_dir = settings.require_data_dir()
    source = load_registry(settings.sources_file).share_source()
    doomed: list[str] = []
    with admin_ledger(data_dir, library) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'shares'").fetchone() is None:
            return []
        now = iso(settings.now())
        wiped = False
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
        with transaction(conn):
            for row in conn.execute(
                "SELECT share_id FROM shares WHERE packet_id = ? AND state != ?", (packet_id, PURGED)
            ).fetchall():
                _close_share_reviews(conn, writer, int(row["share_id"]), now, by="auto")
                _wipe(conn, int(row["share_id"]), now)
                wiped = True
            for row in conn.execute("SELECT * FROM shares WHERE state != ? ORDER BY share_id", (PURGED,)).fetchall():
                if not any(one[0] == packet_id for one in json.loads(row["origin_prints"] or "[]")):
                    continue
                if row["state"] == ACTIVE:
                    if json.loads(row["followed"] or "{}").get("vouched"):
                        conn.execute(
                            "UPDATE shares SET origin_shape = '{}', updated_at = ? WHERE share_id = ?",
                            (now, row["share_id"]),
                        )
                        wiped = True
                    # 没担保的还共享着：原条还有别的证据，说的也还是共享出去的那些（不然撤回时就藏起来了，H3.23 B3），照旧跟着它
                    continue
                _close_share_reviews(conn, writer, int(row["share_id"]), now, by="auto")
                writer._withdraw_share_packet(row, now)  # 还看得到的先撤回（彻底删除只删撤回了的）
                if _purgeable(conn, str(row["packet_id"])):
                    doomed.append(str(row["packet_id"]))  # 彻底删除它时，回到这里把那一行的字抹掉
                    continue
                if source is not None:
                    stray = library.inbox / source.id / f"{row['packet_id']}.md"
                    if stray.is_file():
                        stray.unlink()
                _wipe(conn, int(row["share_id"]), now)
                wiped = True
        if wiped:
            vacuum(conn)
    from javmem.application.governance.withdraw import WithdrawError
    from javmem.infrastructure.storage.store import StoreBusy

    for share_packet in doomed:
        try:
            purge(settings, library_name, share_packet, store_dir=store_dir, vectors_dir=vectors_dir)
        except (IntakeBusy, WriteBusy, StoreBusy, WithdrawError) as error:
            # 原条那个包已经删完了，跟着删的共享小包没删成（复审：一轮抽取正好占着结果库……）。小包已经撤回、别的 Bot 看不到；
            # 再跑一次同一条彻底删除（删过的再跑没事）就接着删完。说清楚，不然只看到“忙”，以为原条那个包也没删
            raise type(error)(
                f"{packet_id} 删完了；跟着删的共享小包 {share_packet} 没删成（{error}）：过一会儿再跑一次同一条彻底删除就删完"
            ) from None
    return doomed


def _purgeable(conn: sqlite3.Connection, packet_id: str) -> bool:
    """这个包登记过（包登记，或者整本重建时导进来的撤回记录），还没彻底删除。"""
    rows = conn.execute("SELECT purged_at FROM packets WHERE packet_id = ?", (packet_id,)).fetchall()
    if rows:
        return any(row["purged_at"] is None for row in rows)
    record = conn.execute("SELECT purged_at FROM withdrawn_packets WHERE packet_id = ?", (packet_id,)).fetchone()
    return record is not None and record["purged_at"] is None


def _wipe(conn: sqlite3.Connection, share_id: int, now: str) -> None:
    """小包彻底删除了：共享清单这一行只留编号、指纹、时刻，那句话、名字、两份样子（里面有值）抹掉。"""
    conn.execute(
        "UPDATE shares SET state = ?, content = '', names = '[]', shape = '{}', origin_shape = '{}', updated_at = ?"
        " WHERE share_id = ?",
        (PURGED, now, share_id),
    )


# ---------- 列出来 ----------


def list_shares(settings: Settings, library_name: str) -> list[dict[str, object]]:
    """共享过的，先共享的在前：编号、状态、原条、共享出去的那条、小包、那句话、时刻。管理命令（有原条的编号和话）。"""
    conn = open_ledger(settings.library(library_name))
    try:
        rows = conn.execute("SELECT * FROM shares ORDER BY share_id").fetchall()
        out = []
        for row in rows:
            out.append(
                {
                    "share": int(row["share_id"]),
                    "kind": row["kind"],
                    "state": row["state"],
                    "origin": row["origin_id"],
                    "origin_scope": {
                        "partitions": json.loads(row["origin_partitions"]),
                        "sensitive": json.loads(row["origin_sensitive"]),
                    },
                    "item": row["item_id"],
                    "packet": row["packet_id"],
                    "text": row["content"],
                    "names": [one["name"] for one in json.loads(row["names"])],
                    "rewritten": bool(row["rewritten"]),
                    "shared_at": row["shared_at"],
                    "hidden_at": row["hidden_at"],
                    "undone_at": row["undone_at"],
                }
            )
        return out
    finally:
        conn.close()


STATE_TEXT = {
    PENDING: "没写完（javmem share --library 库 --resume 接着做）",
    ACTIVE: "共享着",
    HIDDEN: "原条撤回了、或者照的话成了 private，藏着等主人定",
    UNDONE: "收回了",
    PURGED: "小包彻底删除了",
}


def summarize(item: Mapping[str, object]) -> str:
    """为管理命令汇总处理状态与待办事项。"""
    zone = "、".join(item["origin_scope"]["partitions"])  # type: ignore[index]
    return (
        f"#{item['share']} {STATE_TEXT.get(str(item['state']), str(item['state']))}：{item['origin']}（{zone}）"
        f" → {item['item'] or '还没写'}，{item['shared_at']}，“{item['text']}”"
    )


__all__ = [
    "Draft",
    "NameUse",
    "ShareError",
    "ShareReport",
    "UndoShareReport",
    "IntakeBusy",
    "WriteBusy",
    "card_lines",
    "default_embedder",
    "list_shares",
    "make_draft",
    "resume",
    "share_fact",
    "share_source",
    "summarize",
    "undo_share",
    "who_sees",
]
