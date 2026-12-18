"""从账本读取实体档案、别名、近期事实与待确认记录。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from javmem.application.query.common import check_names, int_argument, partitions_argument
from javmem.application.query.execution import ENTITY_CARD, LEDGER, RAW_SEARCH, not_found, ordered_result, run_tool
from javmem.application.query.targets import (
    EntityTarget,
    candidates,
    current_relations,
    entity_summary,
    facts_of,
    parse_target,
    resolve_target,
    sort_key_fact,
)
from javmem.application.query.view import LedgerView
from javmem.domain.extraction.merge import name_key
from javmem.shared.runtime.config import Settings


@dataclass(frozen=True)
class _CardRequest:
    target: EntityTarget
    recent_limit: int
    partitions: list[str] | None


def _parse_card(arguments: Mapping[str, object], settings: Settings) -> _CardRequest:
    check_names(arguments, {"entity", "entity_id", "recent_limit", "partitions"})
    return _CardRequest(
        parse_target(arguments), int_argument(arguments, "recent_limit", 5, 0, 20), partitions_argument(arguments)
    )


def _answer_card(view: LedgerView, request: _CardRequest, out: dict[str, Any]) -> dict[str, Any]:
    resolved = resolve_target(view, request.target)
    out["degraded"] = []
    if isinstance(resolved, list):
        out["result"] = "ambiguous"
        out["candidates"] = candidates(view, resolved)
        return ordered_result(out)
    if resolved is None:
        out.update(result="none", aliases=[], relations=[], recent=[])
        out["not_found"] = not_found("no_entity", [LEDGER], [RAW_SEARCH])
        return ordered_result(out)
    entity_id, matched = resolved
    out["result"] = "hit"
    out["entity"] = entity_summary(view, entity_id, matched)
    shown = name_key(out["entity"]["name"])
    out["aliases"] = [view.alias_item(row) for row in view.aliases_of(entity_id) if row["alias_key"] != shown]
    out["relations"] = [view.relation_item(row) for row in current_relations(view, entity_id)]
    facts = sorted(
        facts_of(view, entity_id, current_only=True),
        key=lambda row: (-sort_key_fact(view, row), -(row["as_of_epoch"] or 0), row["fact_id"]),
    )
    out["recent"] = [view.fact_item(row) for row in facts[: request.recent_limit]]
    from javmem.application.query.pending import (
        pending_for,  # D83：和这个实体有关、这个身份看得到的没处理的待确认（5.2 最后一段）
    )

    out["pending"] = pending_for(view, entity_id)
    return ordered_result(out)


def entity_card(arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
    """一个人、公司、项目的当前情况：别名、当前关系、最近的事（5.2）。"""
    return run_tool(ENTITY_CARD, arguments, settings, _parse_card, _answer_card)
