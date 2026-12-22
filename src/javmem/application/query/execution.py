"""本机只读查询共用的身份解析、事务、证据采集与返回格式。"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from typing import Any

from javmem.application.query.common import (
    FORBIDDEN,
    NOT_FOUND_MESSAGE,
    UNAVAILABLE,
    UNKNOWN_IDENTITY,
    ToolError,
    failure,
    log_denied,
)
from javmem.application.query.view import LedgerView
from javmem.domain.governance.access import (
    SEE_ALL_REFUSED,
    Identity,
    UnknownIdentity,
    load_identity,
    see_all_allowed,
)
from javmem.infrastructure.storage.ledger import connect_readonly, latest_version, schema_version
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.timeutil import iso

ENTITY_CARD = "entity_card"
TIMELINE = "timeline"
RELATION_AT = "relation_at"
RAW_SEARCH = "raw_search"
MEMORY_SEARCH = "memory_search"

LEDGER = "ledger"


# 配了问答日志的这一问（_logged 设、答完撤掉）：run_tool 答完、关连接以前，在同一个读事务里把查回来的事实、关系、别名的
# 全部证据句交给它（javmem.application.query.qalog.Evidence）。没配的一直是 None，什么都不多做。
LOG_EVIDENCE: ContextVar[Any] = ContextVar("javmem_query_log_evidence", default=None)


def _open(view_args: dict[str, Any], settings: Settings, identity: Identity) -> sqlite3.Connection:
    library = settings.library(identity.env)
    conn = connect_readonly(library.db_path)
    try:
        conn.execute("BEGIN")
        if schema_version(conn) != latest_version():
            raise sqlite3.OperationalError("账本版本不对")
    except BaseException:
        conn.close()
        raise
    view_args["library"] = library.name
    return conn


def run_tool(
    tool: str,
    arguments: Mapping[str, object],
    settings: Settings,
    parse: Callable[[Mapping[str, object], Settings], Any],
    answer: Callable[[LedgerView, Any, dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """几个工具都一样的那一套：先认身份（D33 第一种），再看入参，明着要看不到的分区报 forbidden（第二种），然后在一个读事务
    里答；账本连不上报 unavailable。"""
    now = settings.now()
    as_of = iso(now)
    try:
        identity = load_identity(settings)
    except UnknownIdentity:
        log_denied(settings, settings.caller, tool, UNKNOWN_IDENTITY, as_of)
        return failure(tool, UNKNOWN_IDENTITY, "不认识这个身份。")
    if not see_all_allowed(
        identity
    ):  # 拿这一回读好的身份再核一回：直接调的也挡住，跟 TOOLS 那一道之间也没有空子（第四回专审第 3 条）
        log_denied(settings, identity.name, tool, FORBIDDEN, as_of)
        return failure(tool, FORBIDDEN, SEE_ALL_REFUSED)
    try:
        request = parse(arguments, settings)
        forbidden = identity.forbidden_partitions(getattr(request, "partitions", None) or [])
        if forbidden:
            raise ToolError(FORBIDDEN, f"这个身份不能查分区 {'、'.join(forbidden)}。")  # 错误里只提它自己写的分区名
    except ToolError as error:
        if error.code == FORBIDDEN:
            log_denied(settings, identity.name, tool, FORBIDDEN, as_of)
        return failure(tool, error.code, error.message, **error.extra)
    try:
        envelope: dict[str, Any] = {"ok": True, "tool": tool}
        conn = _open(envelope, settings, identity)
        try:
            view = LedgerView(conn, identity, settings, as_of=now, partitions=getattr(request, "partitions", None))
            envelope["as_of"] = as_of
            result = answer(view, request, envelope)
            evidence = LOG_EVIDENCE.get()
            if evidence is not None:  # 配了问答日志（D243 ③）：证据句在答的这个读事务里取
                evidence.collect(conn, result)
            return result
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ConfigError):
        return failure(tool, UNAVAILABLE, "账本连不上，这次答不了。")


def not_found(reason: str, searched: list[str], try_tools: list[str]) -> dict[str, Any]:
    """为无结果的查询提供实际检索范围和可尝试的工具。"""
    return {"reason": reason, "searched": searched, "try": try_tools, "message": NOT_FOUND_MESSAGE}


_ORDER = (
    "ok",
    "tool",
    "library",
    "as_of",
    "result",
    "answered_from",
    "degraded",
    "entity",
    "range",
    "at",
    "candidates",
    "aliases",
    "relations",
    "recent",
    "pending",
    "items",
    "not_found",
    "next_cursor",
)


def ordered_result(out: dict[str, Any]) -> dict[str, Any]:
    """字段照文档例子的先后排（JSON 不在乎先后，人看着顺）。"""
    return {key: out[key] for key in sorted(out, key=lambda key: _ORDER.index(key) if key in _ORDER else len(_ORDER))}
