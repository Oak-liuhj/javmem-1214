"""按当前身份可见的实体名、别名或编号解析对象，构建重名候选。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from javmem.application.query.common import invalid, text_argument
from javmem.application.query.view import LedgerView, NameMatch, period, said_epoch


@dataclass(frozen=True)
class EntityTarget:
    """通过名称或唯一编号指定的实体。"""

    name: str | None
    entity_id: str | None


def parse_target(arguments: Mapping[str, object]) -> EntityTarget:
    """entity、entity_id 二选一（第 5 节）。"""
    name = text_argument(arguments, "entity")
    entity_id = text_argument(arguments, "entity_id")
    if (name is None) == (entity_id is None):
        raise invalid("entity 和 entity_id 要写一个，也只能写一个。")
    if name is not None and not name.strip():
        raise invalid("entity 不能是空的。")
    return EntityTarget(name, entity_id)


def relations_of(
    view: LedgerView,
    entity_id: str,
    *,
    roles: tuple[str, ...] = ("subject", "object", "org"),
    relation: str | None = None,
) -> list[sqlite3.Row]:
    """这个实体是主体、客体或者代表的那一家的、看得到的关系（结束了的也在），带最早一处说法的时间。"""
    conditions, params = view.relation_conditions("r")
    sides = " OR ".join(f"r.{role}_entity_id = ?" for role in roles)
    values: list[object] = [entity_id] * len(roles)
    if relation is not None:
        conditions.append("r.relation_type = ?")
        params = [*params, relation]
    return view.conn.execute(
        "SELECT r.*, (SELECT min(c.said_from_epoch) FROM relation_claims AS c WHERE c.relation_id = r.relation_id) AS first_said"
        f" FROM relations AS r WHERE ({sides}) AND {' AND '.join(conditions)} ORDER BY r.relation_id",
        [*values, *params],
    ).fetchall()


def facts_of(view: LedgerView, entity_id: str, *, current_only: bool) -> list[sqlite3.Row]:
    """这个实体是主体或者涉及的、看得到的事实，带最早一处说法的时间。"""
    conditions, params = view.fact_conditions("f")
    if current_only:
        current, current_params = view.current_fact_condition("f")
        conditions = [*conditions, current]
        params = [*params, *current_params]
    return view.conn.execute(
        "SELECT f.*, (SELECT min(c.said_from_epoch) FROM fact_claims AS c WHERE c.fact_id = f.fact_id) AS first_said"
        " FROM facts AS f WHERE (f.subject_entity_id = ? OR f.fact_id IN (SELECT x.fact_id FROM fact_entities AS x"
        f" WHERE x.entity_id = ?)) AND {' AND '.join(conditions)} ORDER BY f.fact_id",
        [entity_id, entity_id, *params],
    ).fetchall()


def fact_at(view: LedgerView, row: sqlite3.Row) -> tuple[int, str]:
    """一条事实排在什么时间（5.3 的 at）：发生时间；不知道的用最早一句证据的时间。"""
    found = period(row["occurred_from"], view.settings.timezone)
    if found is not None:
        return found[0], str(row["occurred_from"])
    said = view.earliest_said("evidence", "fact_id", row["fact_id"])
    if said is not None:
        return said
    moment = said_epoch(row["as_of"])
    return (moment if moment is not None else 0), str(row["as_of"] or "")


def sort_key_fact(view: LedgerView, row: sqlite3.Row) -> int:
    """排序用的时间（不回原文找最早一句，用说法里记着的最早时间）。"""
    found = period(row["occurred_from"], view.settings.timezone)
    if found is not None:
        return found[0]
    if row["first_said"] is not None:
        return int(row["first_said"])
    return int(row["as_of_epoch"] or 0)


def current_relations(view: LedgerView, entity_id: str) -> list[sqlite3.Row]:
    """现在的关系（5.2）：现在的状态是 active 或 paused 的，最近有人说的在前。"""
    rows = [row for row in relations_of(view, entity_id) if view.relation_state(row) in ("active", "paused")]
    return sorted(rows, key=lambda row: (-(row["as_of_epoch"] or 0), row["relation_id"]))


def _hint(view: LedgerView, entity_id: str) -> str:
    """候选的一句提示（5.2）：只用看得到的。先挑一条现在的关系，没有就最近一条事实，再没有写类型。"""
    for row in current_relations(view, entity_id):
        kind = f"{row['relation_type']}（{row['kinship']}）" if row["kinship"] else str(row["relation_type"])
        if row["subject_entity_id"] == entity_id:
            return f"{kind} {view.entity_name(row['object_entity_id'])}"
        if row["object_entity_id"] == entity_id:
            return f"{view.entity_name(row['subject_entity_id'])} {kind}"
    facts = facts_of(view, entity_id, current_only=True)
    if facts:
        latest = max(facts, key=lambda row: (row["as_of_epoch"] or 0, row["fact_id"]))
        return view.fact_content(latest)  # 看不到的叫法换掉了的那一份（审阅第 2 条）
    return view.entity_type(entity_id) or ""


def entity_summary(view: LedgerView, entity_id: str, matched_alias: str | None) -> dict[str, Any]:
    """返回可见的实体信息，别名仅在命中时附上。"""
    return {
        "id": entity_id,
        "name": view.entity_name(entity_id),
        "type": view.entity_type(entity_id),
        "matched_alias": matched_alias,
    }


def resolve_target(view: LedgerView, target: EntityTarget) -> tuple[str, str | None] | list[NameMatch] | None:
    """对到一个：(编号, 按哪个别名对上的)；对到几个：候选；对不上：None。都只从看得到的里出。"""
    if target.entity_id is not None:
        found = view.find_by_id(target.entity_id)
        return None if found is None else (found, None)
    matches = view.find_by_name(target.name or "")
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0].entity_id, matches[0].matched_alias
    return matches


def candidates(view: LedgerView, matches: list[NameMatch]) -> list[dict[str, Any]]:
    """同名时列出可见的候选对象，由调用方消除歧义。"""
    return [
        {
            "entity_id": match.entity_id,
            "name": view.entity_name(match.entity_id),
            "type": view.entity_type(match.entity_id),
            "matched_alias": match.matched_alias,
            "hint": _hint(view, match.entity_id),
        }
        for match in matches
    ]
