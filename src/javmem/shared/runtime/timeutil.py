"""带时区的时间。不同时区的文本不能直接比，比较和排序用 epoch。"""

from __future__ import annotations

from datetime import datetime, timezone

MONTHS_PER_QUARTER = 3
QUARTERS_PER_YEAR = 4
MONTHS_PER_YEAR = MONTHS_PER_QUARTER * QUARTERS_PER_YEAR

# 月份实际天数仍由 date 校验。
MAX_MONTH = MONTHS_PER_YEAR
MAX_DAY = 31
MAX_HOUR = 23
MAX_MINUTE = 59
MAX_UTC_OFFSET_HOURS = 14
SECONDS_PER_DAY = 86_400


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """月份从 1 开始，按月偏移并跨年进退，日期范围由调用方校验。"""
    year_delta, month_index = divmod(month - 1 + delta, MONTHS_PER_YEAR)
    return year + year_delta, month_index + 1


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


def local_timestamp() -> str:
    """按本机时区记录含偏移量的写入时间，业务排序仍使用 epoch。"""
    return iso(datetime.now(timezone.utc).astimezone())


def safe_date(year: int, month: int, day: int | None):
    """返回合法日期；输入超出日历范围时返回 None。"""
    from datetime import date

    try:
        return date(year, month, day) if day is not None else None
    except (ValueError, OverflowError):
        return None


def add_days(day, days: int):
    """按天偏移，超出日期范围时返回 None。"""
    from datetime import timedelta

    try:
        return day + timedelta(days=days)
    except OverflowError:
        return None


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    """按月偏移，返回新的年和月。"""
    index = year * 12 + month - 1 + delta
    return index // 12, index % 12 + 1
