"""按时间段列出实体的事实及关系变动。"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from javmem.application.query.common import (
    check_names,
    cursor_offset,
    int_argument,
    invalid,
    partitions_argument,
    text_argument,
    time_range,
)
from javmem.application.query.execution import LEDGER, RAW_SEARCH, TIMELINE, not_found, ordered_result, run_tool
from javmem.application.query.periods import overlaps
from javmem.application.query.targets import (
    EntityTarget,
    candidates,
    entity_summary,
    fact_at,
    facts_of,
    parse_target,
    relations_of,
    resolve_target,
)
from javmem.application.query.view import LedgerView, period
from javmem.shared.runtime.config import Settings
from javmem.shared.runtime.timeutil import epoch, iso


@dataclass(frozen=True)
class _TimelineRequest:
    target: EntityTarget
    time_from: int
    time_to: int | None
    from_text: str
    to_text: str | None
    include: tuple[str, ...]
    descending: bool
    limit: int
    offset: int
    partitions: list[str] | None


def _parse_timeline(arguments: Mapping[str, object], settings: Settings) -> _TimelineRequest:
    check_names(
        arguments, {"entity", "entity_id", "time_from", "time_to", "include", "order", "limit", "partitions", "cursor"}
    )
    target = parse_target(arguments)
    if text_argument(arguments, "time_from") is None:
        raise invalid("缺 time_from。")
    include = arguments.get("include")
    if include is None:  # 写 null 当没写，和别的可选入参一样（审阅第 9 条）
        include = ["fact", "relation"]
    if not (isinstance(include, list) and include and all(kind in ("fact", "relation") for kind in include)):
        raise invalid("include 要写 fact、relation 里的一种或两种。")
    order = text_argument(arguments, "order") or "asc"
    if order not in ("asc", "desc"):
        raise invalid("order 要写 asc 或 desc。")
    partitions = partitions_argument(arguments)
    offset = cursor_offset(arguments)
    start, end = time_range(arguments, settings)
    if end is None and start is not None and start >= epoch(settings.now()):
        raise invalid("time_from 晚于 time_to。")  # 终点没写就是现在（审阅第 9 条）
    return _TimelineRequest(
        target=target,
        time_from=int(start),  # type: ignore[arg-type]
        time_to=end,
        from_text=str(arguments["time_from"]).strip(),
        to_text=text_argument(arguments, "time_to"),
        include=tuple(dict.fromkeys(include)),
        descending=order == "desc",
        limit=int_argument(arguments, "limit", 20, 1, 100),
        offset=offset,
        partitions=partitions,
    )


def _relation_events(view: LedgerView, row: sqlite3.Row) -> list[tuple[str, int, int, str]]:
    """一条关系在时间线上的几个点：(change, 起, 止, at 的写法)。开始不知道用最早一句证据的时间；结束了又不知道哪天的，
    用被替代、被纠正的时间，再没有用最早说它结束的那一处的时间（view.end_said）。说好哪天开始、没到那天就换了、不算了的，没开始过：
    只有没了的那一条，正文里写着本来定的哪天。"""
    tz = view.settings.timezone
    events: list[tuple[str, int, int, str]] = []
    start = period(row["valid_from"], tz)
    if view.never_began(row):
        pass
    elif start is not None:
        events.append(("started", start[0], start[1], str(row["valid_from"])))
    else:
        said = view.earliest_said("relation_evidence", "relation_id", row["relation_id"])
        if said is not None:
            events.append(("started", said[0], said[0] + 1, said[1]))
    paused = period(row["paused_at"], tz) if row["state"] == "paused" else None
    if paused is not None:
        events.append(("paused", paused[0], paused[1], str(row["paused_at"])))
    end = period(row["valid_to"], tz)
    if end is not None and (row["state"] == "ended" or end[1] <= view.as_of_epoch):
        events.append(("ended", end[0], end[1], str(row["valid_to"])))
    elif end is None and view.relation_state(row) == "ended":
        when = view.end_said(row)
        if when is not None:
            events.append(("ended", when[0], when[0] + 1, when[1]))
    return events


# 同一个时间的几条：旧的先结束、再暂停、新的再开始，事实排在后面（文档 5.3 例子里 11 月 9 日那三条的先后），再按编号
_CHANGE_ORDER = {"ended": 0, "paused": 1, "started": 2}
_FACT_RANK = 3


_Event = tuple[int, int, str, str, Callable[[], dict[str, Any]], str | None]


def _collect_events(view: LedgerView, request: _TimelineRequest, entity_id: str, end: int) -> list[_Event]:
    """先合并事实和关系再统一分页，只为当前页加载证据。"""
    events: list[_Event] = []
    if "fact" in request.include:
        for row in facts_of(view, entity_id, current_only=False):  # 被替代的也带（规矩题 3，主会话 11-18 照建议定）
            moment, text = fact_at(view, row)
            span = period(row["occurred_from"], view.settings.timezone) or (moment, moment + 1)
            if overlaps(span, request.time_from, end):
                events.append((moment, _FACT_RANK, row["fact_id"], text, partial(view.fact_item, row), None))
    if "relation" in request.include:
        for row in relations_of(view, entity_id):
            for change, low, high, text in _relation_events(view, row):
                if overlaps((low, high), request.time_from, end):
                    events.append(
                        (
                            low,
                            _CHANGE_ORDER[change],
                            row["relation_id"],
                            text,
                            partial(view.relation_item, row),
                            change,
                        )
                    )
    events.sort(key=lambda one: (one[0], one[1], one[2]), reverse=request.descending)
    return events


def _answer_timeline(view: LedgerView, request: _TimelineRequest, out: dict[str, Any]) -> dict[str, Any]:
    end = request.time_to if request.time_to is not None else view.as_of_epoch
    out["degraded"] = []
    resolved = resolve_target(view, request.target)
    if isinstance(resolved, list):  # 只有候选，没有结果列表（5.2）
        out["result"] = "ambiguous"
        out["candidates"] = candidates(view, resolved)
        return ordered_result(out)
    out["range"] = {"from": request.from_text, "to": request.to_text.strip() if request.to_text else iso(view.as_of)}
    if resolved is None:
        out.update(result="none", items=[], next_cursor=None)
        out["not_found"] = not_found("no_entity", [LEDGER], [RAW_SEARCH])
        return ordered_result(out)
    entity_id, matched = resolved
    out["entity"] = entity_summary(view, entity_id, matched)
    events = _collect_events(view, request, entity_id, end)
    page = events[request.offset : request.offset + request.limit]
    items = []
    for _moment, _rank, item_id, text, build, change in page:
        item = build()
        shaped = {"id": item_id, "kind": item["kind"], "at": text}
        if change is not None:
            shaped["change"] = change
        shaped.update((key, value) for key, value in item.items() if key not in ("id", "kind"))
        items.append(shaped)
    out["items"] = items
    out["result"] = "hit" if items else "none"
    if not items:
        out["not_found"] = not_found("no_events_in_range", [LEDGER], [RAW_SEARCH])
    more = len(events) > request.offset + request.limit
    out["next_cursor"] = f"c{request.offset + request.limit}" if more else None
    return ordered_result(out)


def timeline(arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
    """一个实体一段时间里发生的事、关系怎么变的（5.3）。按事情发生的时间排，不按包到的时间排。"""
    return run_tool(TIMELINE, arguments, settings, _parse_timeline, _answer_timeline)
