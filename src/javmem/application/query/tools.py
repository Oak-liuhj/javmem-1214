"""五个只读工具的统一注册和可选问答日志。CLI 与 MCP 均从这里分发。"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from javmem.application.query.entity_card import entity_card
from javmem.application.query.execution import (
    ENTITY_CARD,
    LOG_EVIDENCE,
    MEMORY_SEARCH,
    RAW_SEARCH,
    RELATION_AT,
    TIMELINE,
)
from javmem.application.query.execution import run_tool as run_tool
from javmem.application.query.raw_search import raw_search
from javmem.application.query.relation_at import relation_at
from javmem.application.query.search import memory_search
from javmem.application.query.timeline import timeline
from javmem.domain.extraction.schema import RELATION_TYPES as RELATION_TYPES
from javmem.shared.runtime.config import Settings
from javmem.shared.runtime.timeutil import iso


def _logged(tool: str, answer: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """配了问答日志（JAVMEM_QUERY_LOG，D243 ③）的，每问一次记一行（javmem.application.query.qalog）；没配的原样答，一字不差。
    查询服务（serve）、javmem query、javmem raw-search 都从 TOOLS 过；回归、演练、quiz 这些量的程序直接调工具，不记。"""

    def run(arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
        if settings.query_log is None:
            return answer(arguments, settings=settings)
        from javmem.application.query import qalog

        at = iso(settings.now())
        started = time.perf_counter()
        evidence = qalog.Evidence()
        token = LOG_EVIDENCE.set(evidence)
        try:
            result = answer(arguments, settings=settings)
        finally:
            LOG_EVIDENCE.reset(token)
        qalog.record(settings, tool, arguments, result, time.perf_counter() - started, at, evidence=evidence)
        return result

    run.__name__ = run.__qualname__ = getattr(answer, "__name__", tool)
    run.__doc__ = answer.__doc__
    return run


TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    MEMORY_SEARCH: _logged(MEMORY_SEARCH, memory_search),
    ENTITY_CARD: _logged(ENTITY_CARD, entity_card),
    TIMELINE: _logged(TIMELINE, timeline),
    RELATION_AT: _logged(RELATION_AT, relation_at),
    RAW_SEARCH: _logged(RAW_SEARCH, raw_search),
}


def call_tool(name: str, arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
    """按名字调一个工具。名字不认抛 KeyError（MCP 那一层当协议错）。"""
    return TOOLS[name](arguments, settings=settings)
