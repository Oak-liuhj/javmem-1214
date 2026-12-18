"""带时区的时间。不同时区的文本不能直接比，比较和排序用 epoch。"""

from __future__ import annotations

from datetime import date, datetime, timedelta


def parse_aware(value: object) -> datetime | None:
    """解析带时区的 ISO 8601。不是文本、格式不对、没带时区，都返回 None。"""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def epoch(moment: datetime) -> int:
    return int(moment.timestamp())


def safe_date(year: int, month: int, day: int | None) -> date | None:
    """这一天（day 是 None、日子不存在、超出范围的都是 None）。"""
    try:
        return date(year, month, day) if day is not None else None
    except (ValueError, OverflowError):
        return None


def add_days(day: date, days: int) -> date | None:
    """往后（负的往前）几天；超出范围的是 None。"""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return None


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    """往后（负的往前）几个月的（年, 月）。"""
    index = year * 12 + month - 1 + delta
    return index // 12, index % 12 + 1
