"""读取账本统计，为写账和巡检提供一致的计数口径。"""

from __future__ import annotations

import sqlite3


def ledger_summary(conn: sqlite3.Connection) -> dict[str, object]:
    """账本里现在的数。不抄原文。"""

    def one(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])

    def grouped(sql: str) -> dict[str, int]:
        return {str(row[0]): int(row[1]) for row in conn.execute(sql)}

    facts = one("SELECT count(*) FROM facts")
    claims = one("SELECT count(*) FROM fact_claims")
    return {
        "facts": facts,
        "facts_current": one("SELECT count(*) FROM facts WHERE superseded_by IS NULL AND withdrawn_at IS NULL"),
        "facts_superseded": one("SELECT count(*) FROM facts WHERE superseded_by IS NOT NULL"),
        "facts_by_status": grouped("SELECT status, count(*) FROM facts GROUP BY status ORDER BY status"),
        "pending_reasons": grouped(
            "SELECT pending_reason, count(*) FROM facts WHERE pending_reason IS NOT NULL GROUP BY pending_reason ORDER BY 1"
        ),
        "facts_in_groups": one("SELECT count(*) FROM facts WHERE group_key IS NOT NULL"),
        "facts_without_subject": one("SELECT count(*) FROM facts WHERE subject_entity_id IS NULL"),
        "claims": claims,
        "claims_merged": claims - facts,  # 合到已经有的事实上的说法（冻结的、没说法的事实不算）
        "facts_with_several_claims": one(
            "SELECT count(*) FROM (SELECT fact_id FROM fact_claims GROUP BY fact_id HAVING count(*) > 1)"
        ),
        "evidence_for_facts": one("SELECT count(*) FROM evidence WHERE fact_id IS NOT NULL"),
        "evidence_for_aliases": one("SELECT count(*) FROM evidence WHERE alias_id IS NOT NULL"),
        "entities": one("SELECT count(*) FROM entities"),
        "entities_by_type": grouped("SELECT type, count(*) FROM entities GROUP BY type ORDER BY type"),
        "aliases": one("SELECT count(*) FROM aliases"),
        "vectors": one("SELECT count(*) FROM fact_vectors"),
        "vector_dims": grouped("SELECT dim, count(*) FROM fact_vectors GROUP BY dim"),
        "facts_without_vector": one(
            "SELECT count(*) FROM facts WHERE NOT EXISTS (SELECT 1 FROM fact_vectors AS v WHERE v.fact_id = facts.fact_id)"
        ),
        "relations": one("SELECT count(*) FROM relations"),  # J4.4：关系（一段一行）
        "relations_by_type": grouped("SELECT relation_type, count(*) FROM relations GROUP BY relation_type ORDER BY 1"),
        "relations_by_state": grouped("SELECT state, count(*) FROM relations GROUP BY state ORDER BY state"),
        "relations_by_status": grouped("SELECT status, count(*) FROM relations GROUP BY status ORDER BY status"),
        "relations_superseded": one("SELECT count(*) FROM relations WHERE superseded_by IS NOT NULL"),
        "relation_pending_reasons": grouped(
            "SELECT pending_reason, count(*) FROM relations WHERE pending_reason IS NOT NULL GROUP BY pending_reason ORDER BY 1"
        ),
        "relation_claims": one("SELECT count(*) FROM relation_claims"),
        "relations_with_several_segments": one(
            "SELECT count(*) FROM (SELECT identity_key FROM relations WHERE identity_key IS NOT NULL"
            " GROUP BY identity_key HAVING count(*) > 1)"
        ),
        "evidence_for_relations": one("SELECT count(*) FROM relation_evidence"),
        "quarantine": grouped("SELECT item_kind, count(*) FROM quarantine GROUP BY item_kind ORDER BY item_kind"),
        "quarantined_facts_by_first_rule": grouped(
            "SELECT rule_id, count(*) FROM quarantine WHERE item_kind = 'fact' GROUP BY rule_id ORDER BY rule_id"
        ),
        "quarantined_relations_by_first_rule": grouped(
            "SELECT rule_id, count(*) FROM quarantine WHERE item_kind = 'relation' GROUP BY rule_id ORDER BY rule_id"
        ),
        "review_queue": grouped("SELECT kind, count(*) FROM review_queue GROUP BY kind ORDER BY kind"),
        "packets_by_extraction": grouped(
            "SELECT extraction, count(*) FROM packets WHERE state = 'current' GROUP BY extraction ORDER BY extraction"
        ),
    }
