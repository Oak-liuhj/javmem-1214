"""按可见范围解析实体、别名和同名歧义。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from javmem.application.extraction.verify import (
    Checked,
    Proof,
    fold_map,
)
from javmem.application.extraction.writing.evidence import EvidenceRepository
from javmem.application.extraction.writing.records import (
    WriteStats,
    evidence_position,
    ledger_json,
    scope_from_row,
)
from javmem.domain.extraction.merge import (
    FIRST_PERSON,
    OWNER_NAME,
    OWNER_NAMES,
    SECOND_PERSON,
    NameParts,
    alias_id_of,
    entity_id_of,
    name_key,
    name_parts,
    owner_by_name,
    scope_key,
    usable_alias,
)
from javmem.domain.extraction.normalize import (
    ATTACHMENT,
    Scope,
)
from javmem.domain.extraction.window import Window
from javmem.domain.intake.packet.model import ORIGIN_SAID, ROLE_BOT, ROLE_OWNER
from javmem.domain.intake.sentences import MASKED
from javmem.domain.language.lexicon import BOT, Lexicon


def _speaker_roles(item: Checked, *, said_only: bool = False) -> dict[str, set[str]]:
    """每个 L3 实体：提到它的、过了 L4 的事实和关系（J4.4，关系的两头），证据是谁说的（主人、Bot、别人）。

    附件的正文不算（D72 审阅）：附件的句子的说话人是发它的人，可文件里的“我”是写文件的人。主人转来的供应商回信里
    “我同意……”不是主人。"""
    assert item.check is not None
    roles: dict[str, set[str]] = {}
    mentions: list[tuple[set[str], Sequence[Proof]]] = []
    for fact in item.check.passed:
        keys = {str(fact.raw["subject"])} if fact.raw.get("subject") is not None else set()
        listed = fact.raw.get("entities")
        for role in listed if isinstance(listed, list) else []:
            if isinstance(role, Mapping) and role.get("key") is not None:
                keys.add(str(role["key"]))
        mentions.append((keys, fact.proofs))
    for relation in item.check.passed_relations:  # 只出现在关系里的“我”也看证据是谁说的（J4.4）
        mentions.append(
            (
                {str(relation.raw[end]) for end in ("subject", "object") if relation.raw.get(end) is not None},
                relation.proofs,
            )
        )
    for keys, proofs in mentions:
        for key in keys:
            roles.setdefault(key, set()).update(
                proof.speaker_role
                for proof in proofs
                if proof.kind != ATTACHMENT and (not said_only or proof.origin == ORIGIN_SAID)
            )
    return roles


def _other_speakers(window: Window) -> set[str]:
    """发件人显示名可由外部修改。识别主人时必须排除显示名和地址。"""
    others: set[str] = set()
    for block in window.blocks:
        if block.speaker_role != ROLE_OWNER:
            others.add(name_key(block.speaker))
            if " <" in block.speaker:  # 邮件的发件人是“名字 <地址>”，显示名谁都能改，名字和地址都算别人
                display, _, address = block.speaker.rpartition(" <")
                others |= {name_key(display), name_key(address.rstrip(">"))}
    return others


def _is_owner(
    item: Checked,
    name: str,
    mention: str,
    entity_type: str,
    roles: set[str],
    owner_names: frozenset[str] = frozenset(),
    said_roles: set[str] | None = None,
) -> bool:
    """这个人是不是记忆的主人（规范第 5 节）。

    - L3 认成了窗口里别的说话人（Bot、别人、邮件的发件人）的，不是：那是他自己说的“我”。
    - L3 给的名字（name，最完整的叫法）是主人的名字的（D62，配置里的中文名、英文名，或者只由它们拼成的写法），是，
      对话、邮件都一样。只看写法（mention）不算：“Ming Zhou”写成“Ming”的是别人。邮件的发件人是别的说话人：
      显示名谁都能改，发件人就叫主人的名字也不算（主人自己发的信也一样，认不出来）。
    - 对话里 L3 叫它“主人”“记忆主人”的，是，不管是谁说的。
    - 对话里名字或写法是“我”这类第一人称的，提到它的事实的证据里有主人说的话才是；只有 Bot、别人说的，是他们自己。
      不要求证据全是主人说的：Bot 转述主人的要求、主人自己说的，L3 常常记成同一个“我”。邮件里的“我”是发件人。
    - 对话里名字是“你”“您”的（D78）：窗口里只有主人和一个 Bot 说话、提到它的事实的证据全是这个 Bot 自己的话
      （转发、外部内容里的“你”不算），是主人；有第三个人说话、主人自己说的“你”（说的是 Bot），照旧是泛称。
      只看 name：L3 已经认成具体的人的（name 是名字、写法是“你”），照名字走。这条还是 Bot 说的，来源、原话、
      推断这些标记照旧，只是实体挂到主人上。
    """
    if entity_type != "人":
        return False
    others = _other_speakers(item.window)
    if name_key(name) in others or (mention and name_key(mention) in others):
        return False
    if item.window.channel != "chat" and any(block.speaker == MASKED for block in item.window.blocks):
        # 发件人那一句撤回了的信（“[已撤回]”，D73 第 16 条）：看不出发件人叫什么，他就叫主人的名字也认不出来。
        # 邮件的发件人不挂到主人上（D62），这样的窗口里主人的名字一律不按名字挂
        return False
    if owner_by_name(name, owner_names):
        return True
    if item.window.channel != "chat":
        return False
    if name in OWNER_NAMES:
        return True
    if name in FIRST_PERSON or mention in FIRST_PERSON:
        return ROLE_OWNER in roles
    if name in SECOND_PERSON:  # 只看 name：L3 已经认成具体的人的（name 是名字、mention 是“你”），照名字走
        said = roles if said_roles is None else said_roles
        return roles == {ROLE_BOT} and said == {ROLE_BOT} and _one_on_one(item.window)
    return False


def _one_on_one(window: Window) -> bool:
    """窗口里只有主人和一个 Bot 说话（D78）。"""
    bots = set()
    for block in window.blocks:
        if block.speaker_role == ROLE_OWNER:
            continue
        if block.speaker_role != ROLE_BOT:
            return False
        bots.add(block.speaker)
    return len(bots) == 1


@dataclass(slots=True)
class EntityResolver:
    """按可见范围解析实体、别名和同名歧义。"""

    conn: sqlite3.Connection
    lexicon: Lexicon
    owner_names: frozenset[str]
    stats: WriteStats
    evidence: EvidenceRepository

    # ---------- 实体和别名 ----------

    def resolve(self, item: Checked, now: str) -> tuple[dict[str, str | None], set[str]]:
        """L3 的实体对到账本里的实体。返回 (key → 实体编号, 有歧义的实体编号)。"""
        assert item.check is not None
        keys: dict[str, str | None] = {}
        ambiguous: set[str] = set()
        roles = _speaker_roles(item)
        said_roles = _speaker_roles(item, said_only=True)
        scope = item.window.scope
        speakers = sorted({block.speaker for block in item.window.blocks})
        for entity in item.check.entities:
            name = str(entity.get("name") or "").strip() or str(entity.get("mention") or "").strip()
            mention = str(entity.get("mention") or "").strip()
            entity_type = str(entity.get("type") or "")
            entity_key = str(entity["key"])
            if _is_owner(
                item,
                name,
                mention,
                entity_type,
                roles.get(entity_key, set()),
                self.owner_names,
                said_roles.get(entity_key, set()),
            ):
                keys[entity_key] = self._owner(now)
                continue
            key = name_key(name)
            if not key or not usable_alias(name) or self.lexicon.not_entity(name):
                keys[entity_key] = None  # 泛称、一个字的名字、别名表里不建实体的：不建实体，主体是空的
                continue
            bot = self.lexicon.bot_of(name, mention, entity_type, speakers)
            if bot is not None:  # Bot 名单（D13、D92）：L3 给什么类型都改成 Bot，编号按 Bot 加标准名算
                entity_id = self._standard_entity(BOT, bot.standard, now)
                keys[entity_key] = entity_id
                self._remember_names(item, entity_id, now, name, mention)
                continue
            group = self.lexicon.group_of(name, entity_type, scope.partitions)
            if group is not None:  # 别名表第二版的组：对到标准名算出来的编号，和先后无关（J3.6）
                entity_type = group.type
                parts = name_parts(name, entity_type)
                entity_id = self._standard_entity(group.type, group.standard, now)
                if self.open_ambiguity(entity_id, scope):
                    ambiguous.add(entity_id)
                keys[entity_key] = entity_id
                self._remember_names(item, entity_id, now, name, mention, *parts.every)
                continue
            parts = name_parts(name, entity_type)
            entity_id = self._resolve_by_name(item, name, entity_type, parts, now)
            if self.open_ambiguity(entity_id, scope):
                ambiguous.add(entity_id)
            keys[entity_key] = entity_id
            self._remember_names(item, entity_id, now, name, mention, *parts.every)
        return keys, ambiguous

    def _remember_names(self, item: Checked, entity_id: str, now: str, *names: str) -> None:
        """每种有效叫法只记一次，保留原文中首次出现的顺序。"""
        for text in dict.fromkeys(names):
            if text and usable_alias(text):
                self._alias(item, entity_id, text, now)

    def _resolve_by_name(self, item: Checked, name: str, entity_type: str, parts: NameParts, now: str) -> str:
        """仅在当前权限范围内按别名归并；多个候选保留歧义，交由主人确认。"""
        key = name_key(name)
        scope = item.window.scope
        entity_id = entity_id_of(entity_type, key)
        if not self.used_in(entity_id, scope):  # 这个范围里还没用着：和没建过一样，先照这个范围的别名找
            candidates = self._alias_candidates(key, entity_type, scope)
            if not candidates:
                candidates = self._other_name_candidates(key, parts, entity_type, scope)
            candidates = self._not_apart(candidates, key, entity_type)
            if len(candidates) == 1:
                entity_id = candidates[0]
            else:
                cursor = self.conn.execute(  # 别的范围里先有了同名的，用的是同一行
                    "INSERT OR IGNORE INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (entity_id, name, entity_type, now, now, key),
                )
                self.stats.entities_created += cursor.rowcount
                if candidates:
                    self._ambiguous(entity_id, name, entity_type, candidates, item.window, now)
        return entity_id

    def _other_name_candidates(self, key: str, parts: NameParts, entity_type: str, scope: Scope) -> list[str]:
        """名字、别名都对不上时（J2.14）：按名字里拆出来的叫法（merge.name_parts）、仓库外别名表里同组的名字找，
        也只认同一可见范围的别名。括号外面那段、代码、别名表里的名字按别名找；括号里的另一个叫法只对实体自己的名字，
        或者它名字里括号外面那段（“松岚（Corvalis）”的“松岚”）：别的实体括号里拆出来的别名不算，免得括号里的说明
        把不同的人连起来。"""
        by_alias = {name_key(part) for part in (*parts.outer, *parts.codes)}
        by_name = {name_key(part) for part in parts.inner}
        for one in [key, *sorted(by_alias | by_name)]:
            by_alias |= self.lexicon.same_as(one, entity_type, name_key)
        found: set[str] = set()
        for one in sorted(by_alias - {key, ""}):
            found.update(self._alias_candidates(one, entity_type, scope))
        for one in sorted(by_name - by_alias - {key, ""}):
            for candidate in self._alias_candidates(one, entity_type, scope):
                row = self.conn.execute(
                    "SELECT canonical_name FROM entities WHERE entity_id = ?", (candidate,)
                ).fetchone()
                own = {
                    name_key(row["canonical_name"]),
                    *(name_key(part) for part in name_parts(row["canonical_name"], entity_type).outer),
                }
                if one in own:
                    found.add(candidate)
        return sorted(found)

    def _not_apart(self, candidates: Sequence[str], key: str, entity_type: str) -> list[str]:
        """按别名、拆名字找到的候选里，和这个名字记成“不是同一个”的去掉（别名表的 apart、合并工具记的，J3.6）。"""
        apart = self.lexicon.apart_from(key, entity_type)
        if not apart:
            return list(candidates)
        kept = []
        for candidate in candidates:
            row = self.conn.execute("SELECT name_key FROM entities WHERE entity_id = ?", (candidate,)).fetchone()
            if row is None or row["name_key"] not in apart:
                kept.append(candidate)
        return kept

    def _standard_entity(self, entity_type: str, standard: str, now: str) -> str:
        """别名表里一组（或者一个 Bot）的实体：编号按类型和标准名算，标准名就是组里第一个名字，不看先出现的是哪个写法。"""
        key = name_key(standard)
        entity_id = entity_id_of(entity_type, key)
        cursor = self.conn.execute(
            "INSERT OR IGNORE INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (entity_id, standard, entity_type, now, now, key),
        )
        self.stats.entities_created += cursor.rowcount
        if not cursor.rowcount:  # 以前按名字建过（写法的大小写、空白可能不一样）：标准名照别名表
            self.conn.execute(
                "UPDATE entities SET canonical_name = ?, updated_at = ? WHERE entity_id = ? AND canonical_name != ?",
                (standard, now, entity_id, standard),
            )
        return entity_id

    def _owner(self, now: str) -> str:
        entity_id = entity_id_of("人", OWNER_NAME)
        cursor = self.conn.execute(
            "INSERT OR IGNORE INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key)"
            " VALUES (?, ?, '人', ?, ?, ?)",
            (entity_id, OWNER_NAME, now, now, OWNER_NAME),
        )
        self.stats.entities_created += cursor.rowcount
        return entity_id

    def used_in(self, entity_id: str, scope: Scope) -> bool:
        """这个可见范围里用着这个实体没有：有它的事实、关系、别名的出处，或者没处理的歧义（和 _drop_orphan_entities 留不留一个
        实体看的一样，只是只看这个范围的）。实体照名字算编号，几个范围共用一行：只在别的范围里有的，当这里没有，不然看不到的
        一包话先用了同一个名字，就能把这边按别名认出来的一个人拆成两个（D30；H3.23 A3）。"""
        mine = (entity_id, ledger_json(list(scope.partitions)), ledger_json(list(scope.sensitive)))
        if self.conn.execute(
            "SELECT 1 FROM facts WHERE subject_entity_id = ?1 AND scope_partitions = ?2 AND scope_sensitive = ?3"
            " UNION ALL SELECT 1 FROM fact_entities AS x JOIN facts AS f ON f.fact_id = x.fact_id"
            " WHERE x.entity_id = ?1 AND f.scope_partitions = ?2 AND f.scope_sensitive = ?3"
            " UNION ALL SELECT 1 FROM relations WHERE subject_entity_id = ?1 AND scope_partitions = ?2 AND scope_sensitive = ?3"
            " UNION ALL SELECT 1 FROM relations WHERE object_entity_id = ?1 AND scope_partitions = ?2 AND scope_sensitive = ?3"
            " UNION ALL SELECT 1 FROM relations WHERE org_entity_id = ?1 AND scope_partitions = ?2 AND scope_sensitive = ?3"
            " LIMIT 1",
            mine,
        ).fetchone():
            return True
        rows = self.conn.execute(
            "SELECT DISTINCT p.partitions, p.sensitive FROM aliases AS a JOIN evidence AS v ON v.alias_id = a.alias_id"
            " JOIN packets AS p ON p.packet_id = v.packet_id AND p.revision = v.revision WHERE a.entity_id = ?",
            (entity_id,),
        ).fetchall()
        return any(scope_from_row(row["partitions"], row["sensitive"]) == scope for row in rows) or self.open_ambiguity(
            entity_id, scope
        )

    def _alias_candidates(self, key: str, entity_type: str, scope: Scope) -> list[str]:
        """按别名找实体：只认出处和这个窗口可见范围一样的别名（D30：看不到的内容不能把两个叫法连起来）。"""
        rows = self.conn.execute(
            "SELECT DISTINCT a.entity_id, p.partitions, p.sensitive FROM aliases AS a"
            " JOIN entities AS e ON e.entity_id = a.entity_id"
            " JOIN evidence AS v ON v.alias_id = a.alias_id"
            " JOIN packets AS p ON p.packet_id = v.packet_id AND p.revision = v.revision"
            " WHERE a.alias_key = ? AND e.type = ? AND a.withdrawn_at IS NULL AND p.state = 'current'"
            " AND p.withdrawn_at IS NULL ORDER BY a.entity_id",
            (key, entity_type),
        ).fetchall()
        return sorted(
            {row["entity_id"] for row in rows if scope_from_row(row["partitions"], row["sensitive"]) == scope}
        )

    def open_ambiguity(self, entity_id: str, scope: Scope, known: dict[tuple[str, str], bool] | None = None) -> bool:
        """这个实体在这个可见范围里有没有处理的歧义（D30：别的范围里的歧义不算）。没记范围的旧条目哪个范围都算。

        known 不是 None 时，查过的（实体、范围）记在里面，再问就不再查：调用的地方要保证这期间待确认没有变（_supersede）。"""
        key = scope_key(scope)
        if known is not None and (entity_id, key) in known:
            return known[(entity_id, key)]
        found = (
            self.conn.execute(
                "SELECT 1 FROM review_queue WHERE kind = 'ambiguous_entity' AND decided_at IS NULL"
                " AND json_extract(claims, '$.entity_id') = ? AND coalesce(json_extract(claims, '$.scope'), ?) = ?",
                (entity_id, key, key),
            ).fetchone()
            is not None
        )
        if known is not None:
            known[(entity_id, key)] = found
        return found

    def _decided_ambiguity(self, entity_id: str, scope: Scope) -> bool:
        key = scope_key(scope)
        return (
            self.conn.execute(
                "SELECT 1 FROM review_queue WHERE kind = 'ambiguous_entity' AND decided_at IS NOT NULL"
                " AND json_extract(claims, '$.entity_id') = ? AND coalesce(json_extract(claims, '$.scope'), ?) = ?",
                (entity_id, key, key),
            ).fetchone()
            is not None
        )

    def _ambiguous(
        self, entity_id: str, name: str, entity_type: str, candidates: Sequence[str], window: Window, now: str
    ) -> None:
        if self.open_ambiguity(entity_id, window.scope) or self._decided_ambiguity(entity_id, window.scope):
            return  # 还没处理的不重复进；主人定过的（两边都留）不再问：包重发以后实体删了又建，决定还算数
        claims = {
            "entity_id": entity_id,
            "name": name,
            "type": entity_type,
            "candidates": list(candidates),
            "window_id": window.window_id,
            "scope": scope_key(window.scope),
        }
        self.conn.execute(
            "INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES ('ambiguous_entity', ?, '[]', ?)",
            (ledger_json(claims), now),
        )
        self.stats.ambiguous_entities += 1

    def _alias(self, item: Checked, entity_id: str, text: str, now: str) -> None:
        """别名连同出处：窗口里第一句写着它的话，能当证据的行优先。窗口里找不到的不记。"""
        needle, _ = fold_map(text)
        if not needle:
            return
        redacted = set(item.rendered.redacted_refs)
        for line in sorted(item.window.lines, key=lambda line: not line.target):
            shown = item.rendered.shown.get(line.ref, "")
            folded, where = fold_map(shown)
            position = folded.find(needle)
            if position < 0:
                continue
            start, end = where[position], where[position + len(needle) - 1] + 1
            clean = line.ref not in redacted and not line.clipped and len(line.text) == len(shown)
            quote = line.text[start:end] if clean else shown[start:end]
            raw = self.conn.execute("SELECT * FROM raw_sentences WHERE sentence_id = ?", (line.sentence_id,)).fetchone()
            if raw is None:
                continue
            self.put_alias(
                entity_id,
                text,
                now,
                line.packet_id,
                line.revision,
                line.sentence_id,
                quote,
                ledger_json(evidence_position(raw)),
                item.window.window_id,
            )
            return

    def put_alias(
        self,
        entity_id: str,
        name: str,
        now: str,
        packet_id: str,
        revision: int,
        sentence_id: str,
        quote: str,
        position: str,
        window_id: str,
    ) -> None:
        """记一个“也叫”（编号照写法算；同一个实体、同一个写法以前记过的，编号可能是旧规则算的，用它实际的编号），连同它出自
        的那一句（证据：来源这些照包登记、原文索引）。写账认出来的、共享带出去的名字一样（减肥块 5 并的两处）。"""
        key = name_key(name)
        alias_id = alias_id_of(entity_id, key)
        cursor = self.conn.execute(
            "INSERT OR IGNORE INTO aliases (alias_id, entity_id, alias, status, created_at, alias_key)"
            " VALUES (?, ?, ?, 'verified', ?, ?)",
            (alias_id, entity_id, name, now, key),
        )
        self.stats.aliases_created += cursor.rowcount
        existing = self.conn.execute(
            "SELECT alias_id FROM aliases WHERE alias_id = ? OR (entity_id = ? AND alias = ?) ORDER BY alias_id = ? DESC",
            (alias_id, entity_id, name, alias_id),
        ).fetchone()
        if existing is None:
            return
        self.conn.execute(
            "INSERT OR IGNORE INTO evidence (alias_id, packet_id, revision, sentence_id, quote, position, created_at, window_id,"
            " source, origin, speaker_role, sentence_hash, message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                existing["alias_id"],
                packet_id,
                revision,
                sentence_id,
                quote,
                position,
                now,
                window_id,
                *self.evidence.metadata(packet_id, revision, sentence_id),
            ),
        )
