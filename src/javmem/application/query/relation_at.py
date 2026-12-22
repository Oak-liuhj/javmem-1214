"""根据查询日期及证据精度区分确定关系与可能关系。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from javmem.application.query.common import (
    UNKNOWN_RELATION,
    ToolError,
    check_names,
    invalid,
    is_date,
    partitions_argument,
    text_argument,
    time_bound,
)
from javmem.application.query.execution import LEDGER, RAW_SEARCH, RELATION_AT, not_found, ordered_result, run_tool
from javmem.application.query.periods import RelationBounds, relation_bounds
from javmem.application.query.targets import (
    EntityTarget,
    candidates,
    entity_summary,
    parse_target,
    relations_of,
    resolve_target,
)
from javmem.application.query.view import LedgerView
from javmem.domain.extraction.schema import RELATION_TYPES
from javmem.shared.runtime.config import Settings
from javmem.shared.runtime.timeutil import epoch


@dataclass(frozen=True)
class _RelationAtRequest:
    target: EntityTarget
    relation: str
    at_text: str
    at_start: int
    at_end: int
    whole_day: bool
    roles: tuple[str, ...]
    partitions: list[str] | None


def _parse_relation_at(arguments: Mapping[str, object], settings: Settings) -> _RelationAtRequest:
    check_names(arguments, {"entity", "entity_id", "relation", "at", "role", "partitions"})
    target = parse_target(arguments)
    relation = text_argument(arguments, "relation")
    if relation is None:
        raise invalid("缺 relation。")
    at_text = text_argument(arguments, "at")
    if at_text is None:
        raise invalid("缺 at。")
    role = text_argument(arguments, "role") or "any"
    if role not in ("subject", "object", "any"):
        raise invalid("role 要写 subject、object 或 any。")
    partitions = partitions_argument(arguments)
    moment = time_bound("at", at_text, settings)
    assert moment is not None
    whole_day = is_date(at_text)
    try:
        finish = moment + (timedelta(days=1) if whole_day else timedelta(seconds=1))
    except OverflowError:
        raise invalid("at 的时间格式不对。") from None
    if relation not in RELATION_TYPES:
        raise ToolError(UNKNOWN_RELATION, "关系名不在关系清单里。", allowed=list(RELATION_TYPES))
    return _RelationAtRequest(
        target=target,
        relation=relation,
        at_text=at_text.strip(),
        at_start=epoch(moment),
        at_end=epoch(finish),
        whole_day=whole_day,
        roles=("subject", "object") if role == "any" else (role,),
        partitions=partitions,
    )


def _time_match(bounds: RelationBounds, start: int, end: int, whole_day: bool) -> str | None:
    """certain：开始那一段整个在问的时间以前（按天问时，开始那一段在问的那一天结束以前就完了的也算：那一天它已经在了，
    审阅第 5 条）、结束那一段整个在以后；possible：照精度说不准的。被纠正掉的最多 possible，纠正那一句以后不算
    （规矩题 4，主会话 11-18 照建议定）。"""
    began_surely = bounds.start[1] <= start or (whole_day and bounds.start[1] <= end)
    began_maybe = bounds.start[0] < end
    if bounds.end == (start, end):  # 结束那天就是问的那一天：不含 to，那一天不算
        lasted_surely = lasted_maybe = False
    else:
        lasted_surely = end <= bounds.end[0]
        lasted_maybe = start < bounds.end[1]
    if not (began_maybe and lasted_maybe):
        return None
    if bounds.corrected:
        return "possible"
    return "certain" if began_surely and lasted_surely else "possible"


def _answer_relation_at(view: LedgerView, request: _RelationAtRequest, out: dict[str, Any]) -> dict[str, Any]:
    out["degraded"] = []
    resolved = resolve_target(view, request.target)
    if isinstance(resolved, list):  # 只有候选，没有结果列表（5.2）
        out["result"] = "ambiguous"
        out["candidates"] = candidates(view, resolved)
        return ordered_result(out)
    out["at"] = request.at_text
    if resolved is None:
        out.update(result="none", items=[])
        out["not_found"] = not_found("no_entity", [LEDGER], [RAW_SEARCH])
        return ordered_result(out)
    entity_id, matched = resolved
    out["entity"] = entity_summary(view, entity_id, matched)
    rows = relations_of(view, entity_id, roles=request.roles, relation=request.relation)
    hits: list[tuple[int, int, str, sqlite3.Row, str]] = []
    before: tuple[int, str, sqlite3.Row] | None = None
    after: tuple[int, str, sqlite3.Row] | None = None
    for row in rows:
        bounds = relation_bounds(view, row, request.whole_day)
        match = _time_match(bounds, request.at_start, request.at_end, request.whole_day)
        if match is not None:
            hits.append((0 if match == "certain" else 1, -bounds.start[0], row["relation_id"], row, match))
            continue
        if view.never_began(row):
            continue  # 没开始过的，不拿来当前后最近的一条
        if bounds.start[0] >= request.at_end:
            if after is None or (bounds.start[0], row["relation_id"]) < (after[0], after[1]):
                after = (bounds.start[0], row["relation_id"], row)
        elif bounds.end[1] <= request.at_start or bounds.end == (request.at_start, request.at_end):
            if before is None or (bounds.end[1], row["relation_id"]) > (before[0], before[1]):
                before = (bounds.end[1], row["relation_id"], row)
    hits.sort(key=lambda one: one[:3])
    items = []
    for *_order, row, match in hits:
        item = view.relation_item(row)
        items.append(
            {
                "id": item["id"],
                "kind": item["kind"],
                "time_match": match,
                **{key: value for key, value in item.items() if key not in ("id", "kind")},
            }
        )
    out["items"] = items
    out["result"] = "hit" if items else "none"
    if not items:
        found = not_found("no_relation_at_time", [LEDGER], [RAW_SEARCH])
        found["nearest"] = {
            "before": view.relation_item(before[2]) if before else None,
            "after": view.relation_item(after[2]) if after else None,
        }
        out["not_found"] = found
    return ordered_result(out)


def relation_at(arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
    """某个时间点某种关系是谁（5.4）。items[].relation.state 是现在的状态，不是那个时间点的。"""
    return run_tool(RELATION_AT, arguments, settings, _parse_relation_at, _answer_relation_at)
