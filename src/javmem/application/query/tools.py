"""五个只读工具的统一注册和可选问答日志。CLI 与 MCP 均从这里分发。"""

from __future__ import annotations

import functools
import os
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from typing import Any

from javmem.application.query.common import (
    FORBIDDEN,
    failure,
    log_denied,
)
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
from javmem.domain.governance.access import (
    SEE_ALL_ENV,
    SEE_ALL_REFUSED,
    UnknownIdentity,
    load_identity,
    see_all_allowed,
)
from javmem.shared.runtime.config import Settings
from javmem.shared.runtime.timeutil import iso

# 不写，免得同一问记两行；审阅 12-14 第 8 条）。别的程序一直是 None，照旧当场写。
DEFER_LOG: ContextVar[list[Callable[[], None]] | None] = ContextVar("javmem_defer_query_log", default=None)


def _see_all_gate(tool: str, answer: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """看全部的身份（javmem.domain.governance.access：cc、supervisor，身份配置里 partitions 或 sensitive 写 "*" 的）这个进程里给不给用：照
    JAVMEM_SEE_ALL（see_all_allowed）。五个工具都过这一道（第三回专审第 1 条：原来只在 run_tool 里，raw_search 不过它）；拒了的
    记 log_denied，回 forbidden。没设 JAVMEM_SEE_ALL 的（开发、测试、loop）一样都不读，照旧。认不得的身份交给工具自己说。"""

    @functools.wraps(answer)
    def gated(arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
        if SEE_ALL_ENV not in os.environ:
            return answer(arguments, settings=settings)
        try:
            identity = load_identity(settings)
        except UnknownIdentity:
            return answer(arguments, settings=settings)
        if not see_all_allowed(identity):
            log_denied(settings, identity.name, tool, FORBIDDEN, iso(settings.now()))
            return failure(tool, FORBIDDEN, SEE_ALL_REFUSED)
        return answer(arguments, settings=settings)

    return gated


def _logged(tool: str, answer: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """配了问答日志（JAVMEM_QUERY_LOG，D243 ③）的，每问一次记一行（javmem.application.query.qalog）；没配的原样答，一字不差。
    查询服务（serve）、javmem query、javmem raw-search 都从 TOOLS 过；回归、演练、quiz 这些量的程序直接调工具，不记。
    看全部的那一道（_see_all_gate）也在这里，拒了的照样记进问答日志。"""
    answer = _see_all_gate(tool, answer)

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
        spent = time.perf_counter() - started
        deferred = DEFER_LOG.get()
        if deferred is None:
            qalog.record(settings, tool, arguments, result, spent, at, evidence=evidence)
        else:
            deferred.append(lambda: qalog.record(settings, tool, arguments, result, spent, at, evidence=evidence))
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
