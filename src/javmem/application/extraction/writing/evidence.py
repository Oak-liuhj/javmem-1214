"""在当前事务内维护事实与关系的证据、来源和标识。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypedDict

from javmem.application.extraction.writing.records import ledger_json
from javmem.application.extraction.writing.relation_evidence import proof_order
from javmem.domain.intake.packet.model import ORIGIN_SAID, ROLE_OWNER
from javmem.domain.intake.sentences import MASKED
from javmem.infrastructure.storage.raw_index import sentence_hash


class RelationProof(TypedDict):
    """关系说法中保存的证据字段，与写入的 proofs JSON 对应。"""

    packet_id: str
    revision: int
    sentence_id: str
    quote: str
    position: dict[str, object]


@dataclass(slots=True)
class EvidenceRepository:
    """在当前事务内维护事实与关系的证据、来源和标识。"""

    conn: sqlite3.Connection

    def replace_fact_evidence(
        self, fact_id: str, live: Sequence[sqlite3.Row], rows: Sequence[sqlite3.Row], now: str
    ) -> None:
        """重建有效证据，同时保留待审核说法关联的实体，防止后续还原时丢失引用。"""
        # 证据：各处说法的证据合起来，一句只记一次，按说法的先后
        self.conn.execute("DELETE FROM evidence WHERE fact_id = ?", (fact_id,))
        self.conn.execute("DELETE FROM fact_entities WHERE fact_id = ?", (fact_id,))
        seen: set[str] = set()
        roles: dict[tuple[str, str], None] = {}
        for row in sorted(live, key=lambda row: (row["said_from_epoch"], row["claim_id"])):
            for proof in json.loads(row["proofs"]):
                if proof["sentence_id"] in seen:
                    continue
                seen.add(proof["sentence_id"])
                self.conn.execute(
                    "INSERT INTO evidence (fact_id, packet_id, revision, sentence_id, quote, position, created_at, window_id,"
                    " source, origin, speaker_role, sentence_hash, message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        fact_id,
                        proof["packet_id"],
                        proof["revision"],
                        proof["sentence_id"],
                        proof["quote"],
                        ledger_json(proof["position"]),
                        now,
                        row["window_id"],
                        *self.metadata(proof["packet_id"], proof["revision"], proof["sentence_id"]),
                    ),
                )
        # 涉及的实体照全部说法算（转人工的那一处也算，J5.3）：只按判过的算的话，只有转人工那一处提到的实体没人用、写完窗口就被
        # 当没用的删掉，主人以后说留下、判过的那一处撤回时再要挂上它，外键对不上、整笔撤销（第二遍审阅第 1 条）
        for row in sorted(rows, key=lambda row: (row["said_from_epoch"], row["claim_id"])):
            for role in json.loads(row["entities"]):
                roles[(role["entity_id"], role["role"])] = None
        self.conn.executemany(
            "INSERT INTO fact_entities (fact_id, entity_id, role) VALUES (?, ?, ?)",
            [(fact_id, entity_id, role) for entity_id, role in sorted(roles)],
        )

    def withdraw_proofs(self, row: sqlite3.Row, wanted: set[tuple[str, str, int]], *, relation: bool) -> set[str]:
        """按句子、包和版本撤回证据。无剩余证据时删除说法，返回受影响的包。"""
        table = "relation_claims" if relation else "fact_claims"
        proofs = json.loads(row["proofs"])
        kept = [
            proof for proof in proofs if (proof["sentence_id"], proof["packet_id"], proof["revision"]) not in wanted
        ]
        if len(kept) == len(proofs):
            return set()
        packets = {str(proof["packet_id"]) for proof in proofs}
        if not kept:
            self.conn.execute(f"DELETE FROM {table} WHERE claim_id = ?", (row["claim_id"],))
            return packets
        kept.sort(key=proof_order)
        first, last = kept[0], max(kept, key=lambda proof: proof["said_epoch"])
        self.conn.execute(
            f"UPDATE {table} SET proofs = ?, speaker = ?, speaker_role = ?, said_from = ?, said_from_epoch = ?,"
            " said_to = ?, said_to_epoch = ? WHERE claim_id = ?",
            (
                ledger_json(kept),
                first["speaker"],
                first["speaker_role"],
                first["said_at"],
                first["said_epoch"],
                last["said_at"],
                last["said_epoch"],
                row["claim_id"],
            ),
        )
        return packets

    def mask_sender(
        self,
        row: sqlite3.Row,
        wanted: set[tuple[str, int, str]],
        mail: Callable[[Mapping[str, object]], str | None],
        *,
        relation: bool,
    ) -> set[str]:
        """发件人和据此推断的归属人同步打码。仅在发生修改时返回涉及的包。"""
        table = "relation_claims" if relation else "fact_claims"
        proofs = json.loads(row["proofs"])
        changed = False
        for proof in proofs:
            if proof.get("speaker") != MASKED and (proof["packet_id"], proof["revision"], mail(proof)) in wanted:
                proof["speaker"] = MASKED
                changed = True
        if not changed:
            return set()
        proofs.sort(key=proof_order)
        # L3 写的“这条说法出自谁”是看着这封信的抬头写的，多半就是这个发件人：一起换掉（J4.1），重抽以后再写上
        attributed_to = MASKED if row["attributed_to"] is not None else None
        self.conn.execute(
            f"UPDATE {table} SET proofs = ?, speaker = ?, attributed_to = ? WHERE claim_id = ?",
            (ledger_json(proofs), proofs[0]["speaker"], attributed_to, row["claim_id"]),
        )
        return {str(proof["packet_id"]) for proof in proofs}

    def metadata(self, packet_id: str, revision: int, sentence_id: str) -> tuple[object, ...]:
        """证据那一句的来源、origin、说话人是谁、指纹、是哪封信（邮件才有）：从包登记、原文索引取（这一句所在的
        那个版本），不从模型的回复取。"""
        row = self.conn.execute(
            "SELECT p.source, s.origin, s.speaker_role, s.speaker, s.text, s.message_id FROM packets AS p"
            " LEFT JOIN raw_sentences AS s ON s.sentence_id = ? AND s.packet_id = p.packet_id AND s.revision = p.revision"
            " WHERE p.packet_id = ? AND p.revision = ?",
            (sentence_id, packet_id, revision),
        ).fetchone()
        if row is None:
            return (None, None, None, None, None)
        digest = sentence_hash(row["speaker"], row["text"]) if row["text"] is not None else None
        return (row["source"], row["origin"], row["speaker_role"], digest, row["message_id"])

    def update_fact_provenance(self, fact_id: str, *, stated: bool | None = None) -> None:
        """来源和信任（J2.13）：按这条事实的证据算哪几个来源、哪几种 origin、是不是全是转述、有没有主人自己的话。
        stated 是原话还是推断（有一处说法 verified）；None 是没有说法了（冻结的），照原来的不动。

        这几样都从原文和包登记来，不看模型写了什么：邮件里写“我是主人”、外部网页里写“已核对”，都改变不了它们。
        """
        rows = self.conn.execute(
            "SELECT source, origin, speaker_role FROM evidence WHERE fact_id = ?", (fact_id,)
        ).fetchall()
        sources = sorted({row["source"] for row in rows if row["source"]})
        origins = sorted({row["origin"] for row in rows if row["origin"]})
        secondhand = bool(rows) and all(row["origin"] is not None and row["origin"] != ORIGIN_SAID for row in rows)
        owner_said = any(row["origin"] == ORIGIN_SAID and row["speaker_role"] == ROLE_OWNER for row in rows)
        if stated is None:
            self.conn.execute(
                "UPDATE facts SET sources = ?, origins = ?, secondhand = ?, owner_said = ? WHERE fact_id = ?",
                (ledger_json(sources), ledger_json(origins), int(secondhand), int(owner_said), fact_id),
            )
            return
        self.conn.execute(
            "UPDATE facts SET sources = ?, origins = ?, secondhand = ?, stated = ?, owner_said = ? WHERE fact_id = ?",
            (ledger_json(sources), ledger_json(origins), int(secondhand), int(stated), int(owner_said), fact_id),
        )

    def replace_relation_evidence(self, relation_id: str, members: Sequence[sqlite3.Row], now: str) -> None:
        """一条关系的证据：这一段几处说法的证据合起来，一句只记一次，按说法的先后（和事实一样）。记着的正好是要记的前一截
        （又说了一遍，最常见）的，只加后面新的，不删了重插（审阅第 7 条：不然一条关系说得越多，每次写账越慢）。"""
        wanted: list[tuple[sqlite3.Row, RelationProof]] = []
        seen: set[str] = set()
        for row in sorted(members, key=lambda one: (one["said_from_epoch"], one["claim_id"])):
            for proof in json.loads(row["proofs"]):
                if proof["sentence_id"] in seen:
                    continue
                seen.add(proof["sentence_id"])
                wanted.append((row, proof))
        have = [
            tuple(one)
            for one in self.conn.execute(
                "SELECT sentence_id, packet_id, revision, quote, position, window_id FROM relation_evidence WHERE relation_id = ?"
                " ORDER BY evidence_id",
                (relation_id,),
            )
        ]
        keys = [
            (
                proof["sentence_id"],
                proof["packet_id"],
                proof["revision"],
                proof["quote"],
                ledger_json(proof["position"]),
                row["window_id"],
            )
            for row, proof in wanted
        ]
        if have == keys[: len(have)]:
            wanted = wanted[len(have) :]
        else:
            self.conn.execute("DELETE FROM relation_evidence WHERE relation_id = ?", (relation_id,))
        for row, proof in wanted:
            self.conn.execute(
                "INSERT INTO relation_evidence (relation_id, packet_id, revision, sentence_id, quote, position, window_id,"
                " source, origin, speaker_role, sentence_hash, message_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    relation_id,
                    proof["packet_id"],
                    proof["revision"],
                    proof["sentence_id"],
                    proof["quote"],
                    ledger_json(proof["position"]),
                    row["window_id"],
                    *self.metadata(str(proof["packet_id"]), int(proof["revision"]), str(proof["sentence_id"])),
                    now,
                ),
            )

    def update_relation_provenance(self, relation_id: str, *, stated: bool | None = None) -> None:
        """来源和信任，照事实（update_fact_provenance）：按这条关系的证据算，不看模型写了什么。stated 是 None 的（没有说法了）不动。"""
        rows = self.conn.execute(
            "SELECT source, origin, speaker_role FROM relation_evidence WHERE relation_id = ?", (relation_id,)
        ).fetchall()
        sources = sorted({row["source"] for row in rows if row["source"]})
        origins = sorted({row["origin"] for row in rows if row["origin"]})
        secondhand = bool(rows) and all(row["origin"] is not None and row["origin"] != ORIGIN_SAID for row in rows)
        owner_said = any(row["origin"] == ORIGIN_SAID and row["speaker_role"] == ROLE_OWNER for row in rows)
        if stated is None:
            self.conn.execute(
                "UPDATE relations SET sources = ?, origins = ?, secondhand = ?, owner_said = ? WHERE relation_id = ?",
                (ledger_json(sources), ledger_json(origins), int(secondhand), int(owner_said), relation_id),
            )
            return
        self.conn.execute(
            "UPDATE relations SET sources = ?, origins = ?, secondhand = ?, stated = ?, owner_said = ? WHERE relation_id = ?",
            (ledger_json(sources), ledger_json(origins), int(secondhand), int(stated), int(owner_said), relation_id),
        )

    def rename_relation(self, old: str, new: str) -> None:
        """一段的编号变了：指着旧编号的替代、待确认改指新的。"""
        self.conn.execute("UPDATE relations SET superseded_by = ? WHERE superseded_by = ?", (new, old))
        for row in self.conn.execute("SELECT review_id, claims FROM review_queue").fetchall():
            claims = json.loads(row["claims"])
            if not isinstance(claims, dict):
                continue
            changed = False
            for name in ("relation", "frozen", "new"):
                if claims.get(name) == old:
                    claims[name] = new
                    changed = True
            pair = claims.get("relations")  # 同一句话里两个的（第二轮审阅 G2）
            if isinstance(pair, list) and old in pair:
                claims["relations"] = sorted(new if one == old else one for one in pair)
                changed = True
            if changed:
                self.conn.execute(
                    "UPDATE review_queue SET claims = ? WHERE review_id = ?", (ledger_json(claims), row["review_id"])
                )

    def forget_relation(self, relation_id: str) -> None:
        """删一行关系：指着它的替代清空、没处理的待确认删掉，它的说法、证据跟着删（外键 ON DELETE CASCADE）。"""
        self.conn.execute(
            "UPDATE relations SET superseded_by = NULL, superseded_at = NULL WHERE superseded_by = ?", (relation_id,)
        )
        self.conn.execute(
            "DELETE FROM review_queue WHERE decided_at IS NULL AND ("
            "(kind = 'frozen_conflict' AND (json_extract(claims, '$.new') = ?1 OR json_extract(claims, '$.frozen') = ?1))"
            " OR (kind IN ('other', 'soft_change', 'manual_review') AND json_extract(claims, '$.relation') = ?1)"
            " OR (kind = 'other' AND EXISTS (SELECT 1 FROM json_each(claims, '$.relations') WHERE value = ?1)))",
            (relation_id,),
        )
        self.conn.execute("DELETE FROM relation_claims WHERE relation_id = ?", (relation_id,))
        self.conn.execute("DELETE FROM relations WHERE relation_id = ?", (relation_id,))
