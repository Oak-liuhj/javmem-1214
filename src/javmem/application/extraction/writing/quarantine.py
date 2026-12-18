"""记录未通过核验的说法，已经转人工的条目不重复隔离。"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from javmem.application.extraction.relcheck import RelationCheck
from javmem.application.extraction.verify import Checked, WindowCheck
from javmem.application.extraction.writing.records import WriteStats, ledger_json
from javmem.domain.extraction.merge import L5_VERSION
from javmem.domain.extraction.window import Window

L5_RELATION_ENDS = "end_not_entity"  # 关系的一头 L5 不建实体：写不进账本（关系表两头都要是实体），进隔离表
L5_RELATION_SAME = "same_ends"  # 两头对齐成了同一个实体


def _proofs(raw: Mapping[str, object]) -> list[Mapping[str, object]]:
    evidence = raw.get("evidence")
    return [proof for proof in evidence if isinstance(proof, Mapping)] if isinstance(evidence, list) else []


def _origin(window: Window, evidence: Iterable[Mapping[str, object]]) -> tuple[str, int]:
    """证据中的包号只在当前窗口内有效，不能把隔离记录写到其他包。"""
    revisions = dict(window.packets)
    for proof in evidence:
        packet_id = proof.get("packet_id")
        if isinstance(packet_id, str) and packet_id in revisions:
            return packet_id, revisions[packet_id]
    target = window.targets[0]
    return target.packet_id, target.revision


@dataclass(slots=True)
class QuarantineWriter:
    """记录未通过核验的说法，已经转人工的条目不重复隔离。"""

    conn: sqlite3.Connection
    checked_by: str
    stats: WriteStats

    # ---------- 隔离 ----------

    def rejected_relation(
        self, window: Window, relation: RelationCheck, reason: str, *, corrected_by: str | None = None
    ) -> tuple[object, ...]:
        """汇总未对齐或被当场纠正的关系。调用方在本窗口完成时批量写入。"""
        revisions = dict(window.packets)
        first_target = window.targets[0]
        packet = next(
            (
                (proof.packet_id, revisions[proof.packet_id])
                for proof in relation.proofs
                if proof.packet_id in revisions
            ),
            (first_target.packet_id, first_target.revision),
        )
        payload = {
            "window_id": window.window_id,
            "index": relation.index,
            "relation": relation.raw,
            "failures": [f"L5:{reason}"],
            "notes": relation.notes,
            "dropped": [],
            "proofs": [
                {"sentence_id": proof.sentence_id, "packet_id": proof.packet_id, "revision": proof.revision}
                for proof in relation.proofs
            ],
        }
        if corrected_by is not None:
            payload["corrected_by"] = corrected_by
            self.stats.corrected_on_spot += 1
        self.stats.quarantined_relations += 1
        self.stats.relation_by_rule["L5"] = self.stats.relation_by_rule.get("L5", 0) + 1
        return (*packet, "relation", ledger_json(payload), f"L5:{reason}", "L5", L5_VERSION)

    def record(
        self,
        item: Checked,
        now: str,
        *,
        moved_facts: Collection[tuple[str, int]],
        moved_relations: Collection[tuple[str, int]],
    ) -> None:
        """将本次核验失败的事实、关系和证据批量写入隔离表。"""
        check = item.check
        assert check is not None
        window = item.window
        first_target = window.targets[0]
        rows: list[tuple[object, ...]] = []
        self._facts(window, check, moved_facts, rows)
        for entity, finding in check.bad_entities:
            payload = {"window_id": window.window_id, "entity": entity}
            rows.append(
                (
                    first_target.packet_id,
                    first_target.revision,
                    "entity",
                    ledger_json(payload),
                    finding.as_text(),
                    finding.rule,
                    self.checked_by,
                )
            )
            self.stats.quarantined_entities += 1
        self._relations(window, check, moved_relations, rows)
        self.conn.executemany(
            "INSERT INTO quarantine (packet_id, revision, item_kind, payload, reason, rule_id, rule_version, created_at, window_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*row, now, window.window_id) for row in rows],
        )

    def _facts(
        self,
        window: Window,
        check: WindowCheck,
        moved_facts: Collection[tuple[str, int]],
        rows: list[tuple[object, ...]],
    ) -> None:
        for fact in check.facts:
            # 进图前检查转人工、写成待确认的事实（J5.3）不进隔离表；L4 去掉的证据照过了的事实一样记
            if not fact.passed and (window.window_id, fact.index) not in moved_facts:
                packet_id, revision = _origin(window, _proofs(fact.raw))
                codes = [finding.as_text() for finding in fact.failures]
                payload = {
                    "window_id": window.window_id,
                    "index": fact.index,
                    "fact": fact.raw,
                    "failures": codes,
                    "notes": fact.notes,
                    "dropped": [{"evidence": proof, "finding": finding.as_text()} for proof, finding in fact.dropped],
                }
                if fact.recheck is not None:  # 模型复核判的，和它说的问题
                    payload["recheck"] = dict(fact.recheck)
                if (
                    fact.judge is not None
                ):  # 进图前检查判的经过（J5.3）：P、哪一档定的、第二档的回答和理由、发过去的每一行
                    payload["judge"] = fact.judge
                    payload["proofs"] = [
                        {"sentence_id": proof.sentence_id, "packet_id": proof.packet_id, "revision": proof.revision}
                        for proof in fact.proofs
                    ]
                rows.append(
                    (
                        packet_id,
                        revision,
                        "fact",
                        ledger_json(payload),
                        ",".join(codes),
                        fact.first_rule,
                        self.checked_by,
                    )
                )
                self.stats.quarantined_facts += 1
                for rule in {finding.rule for finding in fact.failures}:
                    self.stats.by_rule[rule] = self.stats.by_rule.get(rule, 0) + 1
                continue
            for proof, finding in fact.dropped:
                packet_id, revision = _origin(window, [proof])
                payload = {
                    "window_id": window.window_id,
                    "index": fact.index,
                    "fact_text": fact.raw.get("text"),
                    "evidence": proof,
                }
                rows.append(
                    (
                        packet_id,
                        revision,
                        "evidence",
                        ledger_json(payload),
                        finding.as_text(),
                        finding.rule,
                        self.checked_by,
                    )
                )
                self.stats.quarantined_evidence += 1

    def _relations(
        self,
        window: Window,
        check: WindowCheck,
        moved_relations: Collection[tuple[str, int]],
        rows: list[tuple[object, ...]],
    ) -> None:
        for relation in check.relations:  # J4.3：没过的关系、过了的关系上去掉的证据（过了的关系 J4.4 再写）
            if not relation.passed and (window.window_id, relation.index) in moved_relations:
                continue  # 判断 C 拿不准的：写成待确认的关系了（_relation_claims），不进隔离表
            if not relation.passed:
                packet_id, revision = _origin(window, _proofs(relation.raw))
                codes = [finding.as_text() for finding in relation.failures]
                payload = {
                    "window_id": window.window_id,
                    "index": relation.index,
                    "relation": relation.raw,
                    "failures": codes,
                    "notes": relation.notes,
                    "dropped": [
                        {"evidence": proof, "finding": finding.as_text()} for proof, finding in relation.dropped
                    ],
                    # 过了 R1 的证据在哪几句：R1 改指过的句子 L3 原样里没有，单条撤回按句子编号清隔离表要找得到
                    "proofs": [
                        {"sentence_id": proof.sentence_id, "packet_id": proof.packet_id, "revision": proof.revision}
                        for proof in relation.proofs
                    ],
                }
                if relation.judge is not None:  # 判断 C 判的经过：P、哪一档定的、第二档的回答和理由
                    payload["judge"] = relation.judge
                rows.append(
                    (
                        packet_id,
                        revision,
                        "relation",
                        ledger_json(payload),
                        ",".join(codes),
                        relation.first_rule,
                        self.checked_by,
                    )
                )
                self.stats.quarantined_relations += 1
                for rule in {finding.rule for finding in relation.failures}:
                    self.stats.relation_by_rule[rule] = self.stats.relation_by_rule.get(rule, 0) + 1
                continue
            for proof, finding in relation.dropped:
                packet_id, revision = _origin(window, [proof])
                payload = {
                    "window_id": window.window_id,
                    "index": relation.index,
                    "relation": {name: relation.raw.get(name) for name in ("subject", "relation", "object")},
                    "evidence": proof,
                }
                rows.append(
                    (
                        packet_id,
                        revision,
                        "relation_evidence",
                        ledger_json(payload),
                        finding.as_text(),
                        finding.rule,
                        self.checked_by,
                    )
                )
                self.stats.quarantined_relation_evidence += 1
