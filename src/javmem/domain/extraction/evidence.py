"""证据比较和时间精度。核验和事实合并必须使用完全相同的归一规则。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from javmem.shared.runtime.timeutil import MAX_HOUR, MAX_MINUTE, MAX_MONTH, MAX_UTC_OFFSET_HOURS

_MAX_TIMESTAMP_CHARS = 40


QUOTE_MARKS = str.maketrans(
    {"“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "〃": '"', "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'"}
)
_MARKUP = frozenset("*`|｜")  # markdown 的强调、代码记号和表格竖线，模型常常顺手去掉或者多写
_RULE_LINE = re.compile(r"[-—:]{3,}")  # 表格的分隔线 --- ---: :---，模型常常多写或者少写一段
DASHES = str.maketrans({char: "-" for char in "‐‑‒–—―−"})  # 各种横线、减号都当成 -


_SPACES = re.compile(r"\s+")
_MARKUP_RUN = re.compile(r"[*`|｜]+")


def soft(text: str) -> str:
    """G2 到 G7 按词看的写法：NFKC、引号统一、不分大小写，markdown 记号换成空格，连着的空白并成一个。"""
    cleaned = _MARKUP_RUN.sub(" ", unicodedata.normalize("NFKC", text).translate(QUOTE_MARKS).casefold())
    return _SPACES.sub(" ", cleaned).strip()


_MINUS = str.maketrans({"−": "-", "－": "-"})


def normalize_quantity(text: str) -> str:
    """找数字、日期用的写法：全角换半角，减号统一，markdown 记号换成空格，连着的空白并成一个。"""
    cleaned = _MARKUP_RUN.sub(" ", unicodedata.normalize("NFKC", text).translate(QUOTE_MARKS).translate(_MINUS))
    return _SPACES.sub(" ", cleaned)


def fold_map(text: str) -> tuple[str, list[int]]:
    """G1 比对用的写法：NFKC、不分大小写、引号和横线统一、去掉空白、markdown 记号和表格分隔线。

    返回新文字，以及新文字里每个字在 text 里的位置，对上以后能找回原样的那一段。
    """
    chars: list[str] = []
    where: list[int] = []
    skip = {index for match in _RULE_LINE.finditer(text) for index in range(*match.span())}
    for index, char in enumerate(text):
        if index in skip:
            continue
        for piece in unicodedata.normalize("NFKC", char).translate(QUOTE_MARKS).translate(DASHES).casefold():
            if piece.isspace() or piece in _MARKUP:
                continue
            chars.append(piece)
            where.append(index)
    return "".join(chars), where


def fold(text: str) -> str:
    """统一证据的比对写法，不保留原文位置。"""
    return fold_map(text)[0]


def valid_day(year: int, month: int, day: int) -> date | None:
    """只接受真实的公历日期，非法日期不提供时间证据。"""
    try:
        return date(year, month, day)
    except (ValueError, OverflowError):
        return None


_OCCURRED = re.compile(
    r"(?P<y>\d{4})(?:-(?P<m>\d{1,2})(?:-(?P<d>\d{1,2})(?:[T ](?P<H>\d{1,2}):(?P<M>\d{2})(?::\d{2}(?:\.\d+)?)?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?)?)?|-?[qQ](?P<q>[1-4]))?"
)


@dataclass(frozen=True)
class Occurred:
    """带原始精度的发生时间，缺失的月日不能推断为一月一日。"""

    precision: str
    year: int
    month: int | None = None
    day: int | None = None
    hour: int | None = None
    minute: int | None = None
    quarter: int | None = None
    offset: timedelta | None = None

    def at(self, precision: str) -> str:
        """写成这一级的 ISO 写法。"""
        if precision == "year":
            return f"{self.year:04d}"
        if precision == "quarter":
            quarter = self.quarter or ((self.month or 1) - 1) // 3 + 1
            return f"{self.year:04d}-Q{quarter}"
        if precision == "month":
            return f"{self.year:04d}-{self.month:02d}"
        if precision == "day":
            return f"{self.year:04d}-{self.month:02d}-{self.day:02d}"
        text = f"{self.year:04d}-{self.month:02d}-{self.day:02d}T{self.hour:02d}:{self.minute:02d}"
        if self.offset is not None:
            total = int(self.offset.total_seconds()) // 60
            sign = "-" if total < 0 else "+"
            hours, minutes = divmod(abs(total), 60)
            text += f"{sign}{hours:02d}:{minutes:02d}"
        return text

    def local(self, offset: timedelta | None) -> Occurred | None:
        """带时区的时刻换成说话人那边的时区。换不了（年份在日历两头）返回 None。"""
        if self.precision != "minute" or self.offset is None or offset is None or self.offset == offset:
            return self
        try:
            moment = datetime(self.year, self.month or 1, self.day or 1, self.hour or 0, self.minute or 0)
            moment = moment - self.offset + offset
        except (OverflowError, ValueError):
            return None
        return Occurred("minute", moment.year, moment.month, moment.day, moment.hour, moment.minute, offset=offset)


def parse_occurred(value: object) -> Occurred | None:
    """解析模型日期，保留精度与时区，格式错误时返回空值。"""
    if not isinstance(value, str) or len(value) > _MAX_TIMESTAMP_CHARS:
        return None
    match = _OCCURRED.fullmatch(value.strip())
    if match is None:
        return None
    year = int(match["y"])
    if match["q"]:
        return Occurred("quarter", year, quarter=int(match["q"]))
    if not match["m"]:
        return Occurred("year", year)
    month = int(match["m"])
    if not 1 <= month <= MAX_MONTH:
        return None
    if not match["d"]:
        return Occurred("month", year, month)
    day = int(match["d"])
    if valid_day(year, month, day) is None:
        return None
    if not match["H"]:
        return Occurred("day", year, month, day)
    return _parse_minute(match, year, month, day)


def _parse_minute(match: re.Match[str], year: int, month: int, day: int) -> Occurred | None:
    """校验时分及时区偏移，避免把无效时间当作只有日期的证据。"""
    hour, minute = int(match["H"]), int(match["M"])
    if hour > MAX_HOUR or minute > MAX_MINUTE:
        return None
    offset = None
    if match["tz"]:
        tz = match["tz"]
        if tz == "Z":
            offset = timedelta(0)
        else:
            digits = tz[1:].replace(":", "")
            if int(digits[:2]) > MAX_UTC_OFFSET_HOURS or int(digits[2:]) > MAX_MINUTE:
                return None
            offset = (-1 if tz[0] == "-" else 1) * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return Occurred("minute", year, month, day, hour, minute, offset=offset)
