"""按原文精度推算关系有效期，供时间线、历史关系和综合检索共用。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from javmem.application.query.view import LedgerView, period, said_epoch
from javmem.shared.runtime.timeutil import SECONDS_PER_DAY, epoch

NEVER = 2**62  # 没有结束：比哪个时间都晚
FOREVER_AGO = -(2**62)


def overlaps(span: tuple[int, int], start: int, end: int) -> bool:
    """判断两个左闭右开的时间段是否有交集。"""
    return span[0] < end and start < span[1]


def end_said(view: LedgerView, row: sqlite3.Row) -> tuple[int, str] | None:
    """优先使用替代或纠正时间，其次使用最早明确结束的原话。"""
    for column in ("superseded_at", "corrected_at"):
        moment = said_epoch(row[column])
        if moment is not None:
            return moment, str(row[column])
    found = view.conn.execute(
        "SELECT said_from_epoch, said_from FROM relation_claims WHERE relation_id = ? AND state = 'ended'"
        " ORDER BY said_from_epoch LIMIT 1",
        (row["relation_id"],),
    ).fetchone()
    return None if found is None else (int(found[0]), str(found[1]))


def _day_of(span: tuple[int, int], view: LedgerView) -> tuple[int, int]:
    """按那一天比（5.4）：比一天还细的时间换成它所在的那一天（服务配置的时区）。"""
    if span[1] - span[0] >= SECONDS_PER_DAY:
        return span
    moment = datetime.fromtimestamp(span[0], view.settings.timezone)
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return epoch(start), epoch(start + timedelta(days=1))


@dataclass(frozen=True)
class RelationBounds:
    """关系起止时间的可能区间及人工纠正标记。"""

    start: tuple[int, int]  # 开始在这一段里
    end: tuple[int, int]  # 结束在这一段里（[起, 止)：起以前一定还在，止以后一定不在了）
    corrected: bool  # 被主人纠正掉的（J4.6）


def relation_bounds(view: LedgerView, row: sqlite3.Row, whole_day: bool) -> RelationBounds:
    """保留日期精度和未知边界，避免把推测日期当成精确时间。"""
    tz = view.settings.timezone
    start = period(row["valid_from"], tz)
    if start is None:  # 开始不知道：最早一处说法的时候一定已经开始了，再早说不准
        first = row["first_said"] if row["first_said"] is not None else (said_epoch(row["as_of"]) or 0)
        start = (FOREVER_AGO, int(first) + 1)
    elif whole_day:
        start = _day_of(start, view)
    end = period(row["valid_to"], tz)
    corrected = row["corrected_at"] is not None and view.relation_state(row) == "ended"
    if end is not None:
        if whole_day:
            end = _day_of(end, view)
    elif view.relation_state(row) == "ended":  # 结束了，不知道哪天：最后有人说它还在的时候以前一定还在
        last = view.conn.execute(
            "SELECT max(said_to_epoch) FROM relation_claims WHERE relation_id = ? AND state IN ('active', 'paused')",
            (row["relation_id"],),
        ).fetchone()[0]
        ended = end_said(view, row)
        high = ended[0] if ended is not None else (said_epoch(row["as_of"]) or 0)
        low = min(int(last), high) if last is not None else high
        end = (low, max(high, low))
    else:
        end = (NEVER, NEVER)
    return RelationBounds(start, end, corrected)
