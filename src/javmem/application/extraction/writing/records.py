"""写账计数、范围和证据行的持久化格式。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field

from javmem.domain.extraction.normalize import Scope


@dataclass
class WriteStats:
    """同一批写入共享的计数，按窗口累计。"""

    asking_dropped: int = 0  # 问句推断的说法不能作为新证据。
    windows: int = 0
    windows_skipped: int = 0  # 同一个结果库的键、同一版规则已经写过的，不重写
    windows_stale: int = 0  # 取窗口以后包换了版本、撤回了，不写
    claims: int = 0
    quarantined_facts: int = 0
    quarantined_evidence: int = 0
    quarantined_entities: int = 0
    quarantined_relations: int = 0  # 没过 L4 的关系（J4.3），加上 L5 写不进去的（一头不建实体、两头是同一个，J4.4）
    quarantined_relation_evidence: int = 0  # 过了的关系上去掉的证据
    relation_claims: int = 0  # 写进账本的关系的说法（J4.4）
    entities_created: int = 0
    entities_dropped: int = 0  # 没有事实、别名、待确认的实体
    aliases_created: int = 0
    ambiguous_entities: int = 0
    frozen_conflicts: int = 0
    soft_held: int = 0  # 软变化的候选先挡住、进了待确认的（J4.4 第 4 段）
    soft_applied: int = 0  # 照软变化的结论执行了的
    corrections: int = 0  # 主人在纠正的关系的说法（J4.6）
    corrections_held: int = 0  # 财务投资的纠正先挡住、进了待确认的
    corrected_on_spot: int = 0  # Bot 当场说错、主人紧接着纠正的，Bot 那句不记（进隔离表，R05）
    corrections_unmatched: int = 0  # 抽取没抽出来、对上了唯一一条现行关系的纠正，进了待确认的
    corrections_other: int = 0  # 可以有几条的关系只说了新的那一条，问旧的那一条还算不算、进了待确认的
    chat_answers: int = 0  # 主人在对话里答了 Bot 问的待确认、认出来照答的定了的（D83，J4.6 第 2 段）
    chat_answers_unclear: int = 0  # 答了、编号也对得上，可答的话认不出来的（待确认照旧）
    packets_done: int = 0
    vectors_filled: int = 0
    stale_claims: int = 0  # 写完的包里以前的窗口这一批已经没有了，只来自它的说法删掉
    by_rule: dict[str, int] = field(default_factory=dict)
    relation_by_rule: dict[str, int] = field(default_factory=dict)  # 关系每条规则拦下多少（一条没过几条就各算一次）


def ledger_json(value: object) -> str:
    """稳定序列化账本值，相同内容始终采用相同键序。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def evidence_position(row: sqlite3.Row) -> dict[str, object]:
    """query-api 4.5 的 position。"""
    if row["field"] is not None:
        return {"section": row["section_no"], "field": row["field"]}
    section: object = "attachment" if row["section_kind"] == "attachment" else row["section_no"]
    return {"section": section, "line": row["line_no"], "sentence": row["sentence_no"]}


def scope_from_row(partitions: str, sensitive: str) -> Scope:
    """将两列权限集合还原为可比较的可见范围。"""
    return Scope(tuple(sorted(set(json.loads(partitions)))), tuple(sorted(set(json.loads(sensitive)))))


def placeholders(items: Sequence[object]) -> str:
    """只生成参数占位符，实际值在执行 SQL 时绑定。"""
    return ", ".join("?" for _ in items)
