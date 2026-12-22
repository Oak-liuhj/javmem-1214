"""准备关系证据，识别复述和当场纠正。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from javmem.application.extraction.relcheck import RelationCheck
from javmem.application.extraction.verify import (
    Proof,
    sentence_times,
)
from javmem.application.extraction.writing.families import RelationFamilies
from javmem.application.extraction.writing.records import (
    evidence_position,
    ledger_json,
)
from javmem.domain.extraction.merge import (
    KINSHIP,
    date_bounds,
    relation_group_key,
    relation_identity,
    scope_key,
)
from javmem.domain.extraction.soft import words as soft_words
from javmem.domain.extraction.window import Window
from javmem.domain.governance import correct
from javmem.domain.intake.sentences import sentence_order
from javmem.shared.runtime.timeutil import epoch, iso, parse_aware

Prepared = tuple[
    RelationCheck, str | None, str, str, list[dict[str, object]], str | None, str | None, list[dict[str, object]]
]


def proof_epoch(proof: Mapping[str, object]) -> int:
    """兼容旧证据中以十进制文本保存的时间戳。"""
    value = proof["said_epoch"]
    if not isinstance(value, (int, str)):
        raise ValueError("证据时间戳无效")
    return int(value)


def proof_order(proof: Mapping[str, object]) -> tuple[object, ...]:
    """证据那几句按说的先后排：同一分钟里照在哪一行，按数比。"""
    return (proof_epoch(proof), sentence_order(str(proof["sentence_id"])))


@dataclass
class RelationEvidence:
    """让证据读取与关系写入共享账本快照。"""

    conn: sqlite3.Connection
    families: RelationFamilies

    def echo_group(self, window: Window, relation: RelationCheck, subject: str, target: str) -> str:
        """R05 认“同一组”：判新旧的组（负责照代表哪一家分开）；亲属是同一对人，不管哪一种（纠正成另一种亲属也算）。"""
        relation_type = str(relation.raw.get("relation"))
        if relation_type == KINSHIP:
            return "\n".join(("kin", scope_key(window.scope), subject, target))
        identity = relation_identity(window.scope, subject, relation_type, target)
        org = (
            self.families.employer(
                subject,
                ledger_json(list(window.scope.partitions)),
                ledger_json(list(window.scope.sensitive)),
                outside=False,
            )
            if relation_type == "负责"
            else None
        )  # 主人正在纠正的那一组：他在哪家只有外部内容说的不算（_employer）
        return relation_group_key(window.scope, relation_type, subject, target, org_id=org, identity=identity)

    def on_spot(self, proofs: Sequence[Mapping[str, object]], fix: str | None) -> list[int]:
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
    def closes(state: str, valid_to: str | None, proofs: Sequence[Mapping[str, object]]) -> bool:
        """这一处说的是这条关系结束了：标了已结束，或者结束日子最晚也在说第一句那天或以前（和 _relation_claim、merge 的一样）。"""
        if state == "ended":
            return True
        bounds = date_bounds(valid_to)
        said = parse_aware(str(proofs[0]["said_at"])) if proofs else None
        return bounds is not None and said is not None and bounds[1] <= said.date()

    def echoes(self, window: Window, prepared: Sequence[Prepared]) -> dict[int, str]:
        """R05（J4.6）：这个窗口里，证据全在 Bot 的一条消息里、主人紧接着的下一条就是纠正同一组的那几处：下标 → 纠正那一句。"""
        fixes = [
            (self.echo_group(window, relation, subject, target), correct.owner_messages(self.conn, proofs, fix), fix)
            for relation, _, subject, target, proofs, _, fix, _ in prepared
            if fix is not None
        ]
        if not fixes:
            return {}
        out: dict[int, str] = {}
        for index, (relation, _, subject, target, proofs, _, fix, _) in enumerate(prepared):
            if fix is not None:
                continue
            message = correct.bot_message(self.conn, proofs)
            if message is None:
                continue
            following = (message[0], message[1], message[2], message[3] + 1)
            group = self.echo_group(window, relation, subject, target)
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
