"""关系写入前的证据核验、时间判定与相邻纠正。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from javmem.application.extraction.relcheck import RelationCheck
from javmem.application.extraction.verify import Proof, sentence_times
from javmem.application.extraction.writing.families import RelationFamilies
from javmem.application.extraction.writing.records import evidence_position, ledger_json
from javmem.domain.extraction.merge import (
    KINSHIP,
    L3_RELATION_STATES,
    date_bounds,
    relation_group_key,
    relation_identity,
    scope_key,
)
from javmem.domain.extraction.soft import words as soft_words
from javmem.domain.extraction.window import Window
from javmem.domain.governance import correct
from javmem.shared.runtime.timeutil import epoch, iso, parse_aware


def proof_order(proof: Mapping[str, object]) -> tuple[int, str]:
    """按原话时间和句子编号稳定排序，保证同一批证据重放后顺序不变。"""
    return (int(cast(int, proof["said_epoch"])), str(proof["sentence_id"]))


@dataclass(frozen=True, slots=True)
class PreparedRelation:
    """同一条关系的原始核验、有效证据与纠正依据，一起交给写账和隔离逻辑。"""

    relation: RelationCheck
    judge_hold: str | None
    subject: str
    target: str
    proofs: list[dict[str, object]]
    soft: str | None
    correction: str | None
    dropped: list[dict[str, object]]


@dataclass(slots=True)
class RelationEvidence:
    """在窗口事务内读取原话，识别发言者、时间和当场纠正，保留被剔除的原句用于审计。"""

    conn: sqlite3.Connection
    families: RelationFamilies

    def prepare(self, relation: RelationCheck, judge_hold: str | None, subject: str, target: str) -> PreparedRelation:
        """先排除紧邻纠正的助手发言，再用用户自己的措辞判定是否需要复核。"""
        proofs = self.proof_rows(relation.proofs)
        state = L3_RELATION_STATES.get(str(relation.raw.get("state")), "active")
        vague = state == "paused" or str(relation.raw.get("certainty") or "stated") == "vague"
        claimed = correct.correction_sentence(self.conn, proofs)
        # R05 的另一半（真调测试题 K05、K02）：主人纠正的这一处，L3 把 Bot 紧挨着的上一条也放进了证据（_on_spot）。那几句
        # 不拿来认软变化（Bot 问的“……吗？”、Bot 的“先暂缓”不是主人拿不准）；说它结束了的这一处，其中 Bot 说的（不是问话，
        # 当场说错的那句）也不算证据，写成说法以后记进隔离表。主人自己的话有犹豫词、照软变化办的，Bot 那句照旧在证据里，
        # 候选句挑主人的话（审阅第 6 条）
        adjacent = self._on_spot(proofs, claimed)
        soft = self.soft_sentence([proof for number, proof in enumerate(proofs) if number not in adjacent], vague)
        closes = self._closes(state, relation.valid_to, proofs)
        spot = [
            number
            for number in adjacent
            if closes and not correct.is_question(correct.said_text(self.conn, proofs[number]) or "")
        ]
        if soft is not None or len(spot) == len(proofs):
            spot = []
        kept = [proof for number, proof in enumerate(proofs) if number not in spot]
        fix = None if soft else claimed
        return PreparedRelation(relation, judge_hold, subject, target, kept, soft, fix, [proofs[i] for i in spot])

    def proof_rows(self, proofs: Iterable[Proof]) -> list[dict[str, object]]:
        """核过的证据写成说法里存的样子（和事实的说法一样），按说话时间排。"""
        out = []
        for proof in proofs:
            sentence_id = proof.sentence_id
            row = self.conn.execute("SELECT * FROM raw_sentences WHERE sentence_id = ?", (sentence_id,)).fetchone()
            if row is None:  # 原文索引里没有这一句：取包时就核对过，不该出现
                raise sqlite3.IntegrityError("证据的句子不在原文索引里")
            said_at = proof.said_at
            out.append(
                {
                    "sentence_id": sentence_id,
                    "packet_id": proof.packet_id,
                    "revision": proof.revision,
                    "quote": proof.quote,
                    "position": evidence_position(row),
                    "said_at": iso(said_at),
                    "said_epoch": epoch(said_at),
                    "speaker": proof.speaker,
                    "speaker_role": proof.speaker_role,
                }
            )
        out.sort(key=proof_order)
        return out

    def _echo_group(self, window: Window, relation: RelationCheck, subject: str, target: str) -> str:
        """R05 认“同一组”：判新旧的组（负责照代表哪一家分开）；亲属是同一对人，不管哪一种（纠正成另一种亲属也算）。"""
        relation_type = str(relation.raw.get("relation"))
        if relation_type == KINSHIP:
            return "\n".join(("kin", scope_key(window.scope), subject, target))
        identity = relation_identity(window.scope, subject, relation_type, target)
        org = (
            self.families.employer(
                subject, ledger_json(list(window.scope.partitions)), ledger_json(list(window.scope.sensitive))
            )
            if relation_type == "负责"
            else None
        )
        return relation_group_key(window.scope, relation_type, subject, target, org_id=org, identity=identity)

    def _on_spot(self, proofs: Sequence[Mapping[str, object]], fix: str | None) -> list[int]:
        """R05 的另一半（J4.6，真调测试题 K05、K02）：主人纠正的这一处说法（fix 是带纠正词的那一句），证据里 Bot 自己说的、
        所在的那条消息后面紧接着就是带纠正词那一句所在的那条消息的那几句：下标（问话也在里面，去不去由 _relation_claims 定）。
        证据里主人后来说的别的（“对，是他”）不算（审阅第 2 条）。"""
        if fix is None:
            return []
        fixing = correct.message_of(self.conn, fix, proofs)
        if fixing is None:
            return []
        out = []
        for number, proof in enumerate(proofs):
            message = correct.bot_message(self.conn, [proof])
            if message is not None and (message[0], message[1], message[2], message[3] + 1) == fixing:
                out.append(number)
        return out

    @staticmethod
    def _closes(state: str, valid_to: str | None, proofs: Sequence[Mapping[str, object]]) -> bool:
        """这一处说的是这条关系结束了：标了已结束，或者结束日子最晚也在说第一句那天或以前（和 _relation_claim、merge 的一样）。"""
        if state == "ended":
            return True
        bounds = date_bounds(valid_to)
        said = parse_aware(str(proofs[0]["said_at"])) if proofs else None
        return bounds is not None and said is not None and bounds[1] <= said.date()

    def echoes(self, window: Window, prepared: Sequence[PreparedRelation]) -> dict[int, str]:
        """R05（J4.6）：这个窗口里，证据全在 Bot 的一条消息里、主人紧接着的下一条就是纠正同一组的那几处：下标 → 纠正那一句。"""
        fixes = [
            (
                self._echo_group(window, entry.relation, entry.subject, entry.target),
                correct.owner_messages(self.conn, entry.proofs, entry.correction),
                entry.correction,
            )
            for entry in prepared
            if entry.correction is not None
        ]
        if not fixes:
            return {}
        out: dict[int, str] = {}
        for index, entry in enumerate(prepared):
            if entry.correction is not None:
                continue
            message = correct.bot_message(self.conn, entry.proofs)
            if message is None:
                continue
            following = (message[0], message[1], message[2], message[3] + 1)
            group = self._echo_group(window, entry.relation, entry.subject, entry.target)
            found = next(
                (sentence for other, messages, sentence in fixes if other == group and following in messages), None
            )
            if found is not None:
                out[index] = found
        return out

    def undated(self, proofs: Sequence[Mapping[str, object]]) -> bool:
        """证据那几句里一个日子都没写（和 said_day_only 一样照 sentence_times 认；原文找不到的当写了）。"""
        for proof in proofs:
            said = parse_aware(str(proof["said_at"]))
            row = self.conn.execute(
                "SELECT text FROM raw_sentences WHERE sentence_id = ? AND revision = ?",
                (proof["sentence_id"], proof["revision"]),
            ).fetchone()
            if said is None or row is None or not sentence_times(str(row["text"]), said, said_day=False).empty:
                return False
        return True

    def said_day_only(self, value: str | None, precision: str, proofs: Sequence[Mapping[str, object]]) -> bool:
        """纠正的那一处（J4.6，第 1 题 A）：这个日子就是说这句话那天，证据那几句又一个日子都没写——L3 照“当场交代”写的
        说话那天，可说“不对”的那天不是换的那天，去掉。"""
        if not value or precision not in ("day", "minute"):
            return False
        bounds = date_bounds(value)
        if bounds is None or bounds[0] != bounds[1]:
            return False
        days = set()
        for proof in proofs:
            said = parse_aware(str(proof["said_at"]))
            row = self.conn.execute(
                "SELECT text FROM raw_sentences WHERE sentence_id = ? AND revision = ?",
                (proof["sentence_id"], proof["revision"]),
            ).fetchone()
            if said is None or row is None or not sentence_times(str(row["text"]), said, said_day=False).empty:
                return False
            days.add(said.date())
        return bounds[0] in days

    def soft_sentence(self, proofs: Sequence[Mapping[str, object]], soft: bool) -> str | None:
        """软变化的候选句（和 javmem.application.extraction.soft.find 同一套）：这一处说法的证据里原文里新写的话（不是引用、没撤回），有犹豫词的
        那一句（javmem.domain.extraction.soft.words：前三组的先挑，再挑后四组的）；L3 标了暂停、含糊的（soft）一句有犹豫词的都没有，取第一句
        新写的话。照这一句出的题执行，所以要挑说得不干脆的那一句（第三轮审阅 N3）。没有的是 None。"""
        fresh: list[tuple[str, tuple[str, ...]]] = []
        for proof in proofs:
            row = self.conn.execute(
                "SELECT text, quoted FROM raw_sentences WHERE sentence_id = ? AND revision = ? AND section_kind = 'raw'"
                " AND field IS NULL AND withdrawn_at IS NULL",
                (proof["sentence_id"], proof["revision"]),
            ).fetchone()
            if row is not None and not row["quoted"]:
                fresh.append((str(proof["sentence_id"]), soft_words.hedges(str(row["text"]))))
        for wanted in (lambda groups: soft_words.is_strong(groups), bool):
            chosen = next((sentence for sentence, groups in fresh if wanted(groups)), None)
            if chosen is not None:
                return chosen
        return fresh[0][0] if soft and fresh else None
