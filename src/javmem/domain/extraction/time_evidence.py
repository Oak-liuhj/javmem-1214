"""时间证据。按原句的发言日解析绝对与相对日期，保留歧义和可支持的精度。"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import MAXYEAR, date, datetime, timedelta

from javmem.domain.extraction.evidence import Occurred, normalize_quantity, valid_day
from javmem.domain.language import clock as zh_clock
from javmem.domain.language import numbers as zh_numbers
from javmem.shared.runtime.timeutil import (
    MAX_HOUR,
    MAX_MINUTE,
    MAX_MONTH,
    MONTHS_PER_QUARTER,
    QUARTERS_PER_YEAR,
    shift_month,
)

_SHORT_YEAR_DIGITS = 2
_SHORT_YEAR_BASE = 2000
_MONTH_EDGE_DAYS = 3
_DAYS_PER_WEEK = 7


def _cn_or_int(text: str) -> int | None:
    if text.isdigit():
        return int(text) if len(text) <= zh_numbers.MAX_LENGTH else None
    return zh_numbers.cn_number(text)


# ---------- 时间（G6），G2 也要用它挡掉日期里的数 ----------

_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_EN_MONTHS = {name: number for number, name in enumerate(calendar.month_abbr) if name}
_EN_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


@dataclass
class Times:
    """对得上的时间：每一级各一个集合。细的一级对上了，粗的几级也算对上。invalid：写了一个不存在的日期。"""

    minutes: set[tuple[date, int, int]] = field(default_factory=set)
    days: set[date] = field(default_factory=set)
    months: set[tuple[int, int]] = field(default_factory=set)
    quarters: set[tuple[int, int]] = field(default_factory=set)
    years: set[int] = field(default_factory=set)
    clock: set[tuple[int, int]] = field(default_factory=set)  # 只写了几点几分、没写哪天的
    invalid: bool = False

    def add_day(self, day: date) -> None:
        """记录日及其所属年月、季度。"""
        self.days.add(day)
        self.add_month(day.year, day.month)

    def add_month(self, year: int, month: int) -> None:
        """记录月及其所属季度、年。"""
        self.months.add((year, month))
        self.quarters.add((year, (month - 1) // MONTHS_PER_QUARTER + 1))
        self.years.add(year)

    def add_quarter(self, year: int, quarter: int) -> None:
        """记录季度及对应年份。"""
        self.quarters.add((year, quarter))
        self.years.add(year)

    def add_minute(self, day: date, hour: int, minute: int) -> None:
        """记录带日期的时刻，并保留日级证据。"""
        self.minutes.add((day, hour, minute))
        self.add_day(day)

    def update(self, other: Times) -> None:
        """合并可支持的时间。无效标记由调用方按原句单独判断。"""
        self.minutes |= other.minutes
        self.days |= other.days
        self.months |= other.months
        self.quarters |= other.quarters
        self.years |= other.years
        self.clock |= other.clock

    @property
    def empty(self) -> bool:
        """未识别出日期时为真，单独的钟点不提供日期。"""
        return not (self.days or self.months or self.quarters or self.years)


def _shift(day: date, days: int) -> date | None:
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return None


def _nearest_year(month: int, day: int, said: date) -> date | None:
    """没写年份的月日：取离说话那天最近的那一年。"""
    options = [valid_day(year, month, day) for year in (said.year - 1, said.year, said.year + 1)]
    dates = [option for option in options if option is not None]
    return min(dates, key=lambda option: abs((option - said).days)) if dates else None


def _nearest_month(day: int, said: date) -> date | None:
    """只写了几号：取离说话那天最近的那个月的这一天。"""
    options = []
    for shift in (-1, 0, 1):
        year, month = shift_month(said.year, said.month, shift)
        option = valid_day(year, month, day)
        if option is not None:
            options.append(option)
    return min(options, key=lambda option: abs((option - said).days)) if options else None


_S = r"\s?"  # 日期里允许的空白：normalize_quantity 已经把连着的空白并成一个
_CN_SMALL = r"(?:\d{1,2}|[一二三四五六七八九十]{1,3})"
# 写明了的日期，从具体到笼统排：前面认过的那一段，后面的不再认（“2026 年 11 月 9 日”里的“11 月 9 日”）
_DATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ymd", re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ](\d{1,2}):(\d{2}))?(?!\d)")),
    ("dmy", re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")),
    ("en_dmy", re.compile(rf"(?<!\d)(\d{{1,2}})[- ]{_EN_MONTH}\.?[- ](\d{{4}}|\d{{2}})(?!\d)", re.I)),
    ("cn_ymd", re.compile(rf"(\d{{4}}){_S}年{_S}({_CN_SMALL}){_S}月{_S}({_CN_SMALL}){_S}[日号]")),
    ("cn_ym", re.compile(rf"(\d{{4}}){_S}年{_S}({_CN_SMALL}){_S}月")),
    ("ym", re.compile(r"(?<![\d.])(\d{4})-(\d{1,2})(?![\d-])")),
    ("yq", re.compile(rf"(?<!\d)(\d{{4}}){_S}-?{_S}[qQ]([1-4])(?!\d)")),
    ("cn_y", re.compile(rf"(?<!\d)(\d{{4}}){_S}年")),
    ("cn_md", re.compile(rf"(?<!\d)({_CN_SMALL}){_S}月{_S}({_CN_SMALL}){_S}[日号]")),
    ("en_md", re.compile(rf"\b{_EN_MONTH}\.?\s(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s(\d{{4}}))?\b(?![- ]\d)", re.I)),
    ("en_dm", re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s{_EN_MONTH}\b\.?(?:,?\s(\d{{4}}))?(?![- ]\d)", re.I)),
    ("md", re.compile(r"(?<![\d./:-])(\d{1,2})[/-](\d{1,2})(?![\d/.]|-\d|:\d)")),
    ("cn_m", re.compile(rf"(?<!\d)({_CN_SMALL}){_S}月(?:份)?")),
    ("cn_d", re.compile(r"(?<![\d./-])(\d{1,2})\s?[日号](?![A-Za-z0-9元圆币楼])")),
    ("q", re.compile(rf"(?<![\dA-Za-z])[qQ]([1-4])(?!\d)|第?{_S}([一二三四1-4]){_S}季度")),
    # 只写了月份的英文：首字母大写才算，May 和情态动词撞，不认
    (
        "en_m",
        re.compile(
            r"\b(Jan|January|Feb|February|Mar|March|Apr|April|Jun|June|Jul|July|Aug|August|Sep|Sept|September|Oct|October|Nov|November|Dec|December)\b(?!\.?\s?\d)"
        ),
    ),
)
# 事实文字里查的写法。月日（11-20）、几号（20 号）、季度（Q4）可能是分数、编号、楼号，按数交给 G2 比
_TEXT_DATE_KINDS = frozenset(kind for kind, _ in _DATE_PATTERNS) - {"md", "cn_d", "q"}
_CLOCK = zh_clock.HHMM
_CLOCK_RANGE_TAIL = zh_clock.RANGE_TAIL

# 相对的说法，按说话那天换算
_RELATIVE_DAYS = {
    "大后天": 3,
    "后天": 2,
    "明天": 1,
    "明日": 1,
    "明早": 1,
    "明晚": 1,
    "明儿": 1,
    "今天": 0,
    "今日": 0,
    "今早": 0,
    "今晚": 0,
    "今晨": 0,
    "今夜": 0,
    "今儿": 0,
    "当天": 0,
    "当日": 0,
    "昨天": -1,
    "昨日": -1,
    "昨晚": -1,
    "昨夜": -1,
    "前天": -2,
    "大前天": -3,
    "tomorrow": 1,
    "today": 0,
    "tonight": 0,
    "yesterday": -1,
}
# 英文的几个按 ASCII 不分大小写认：tonıght 这种土耳其字母不算
_RELATIVE_DAY = re.compile(
    "|".join(sorted((re.escape(word) for word in _RELATIVE_DAYS if not word.isascii()), key=len, reverse=True))
    + r"|(?a:(?i:\b(?:tomorrow|today|tonight|yesterday)\b))"
)
_WEEKDAY = re.compile(r"(上个|下个|这个|上|下|本|这)?\s?(?:周|星期|礼拜)\s?([一二三四五六日天])(?![次回遍趟])")
_WEEK = re.compile(r"(上|下|本|这)\s?个?\s?(?:周|星期|礼拜)(?![一二三四五六日天])|(?a:(?i:\b(last|this|next) week\b))")
# “下个月底”的“底”跟着它前面的那个月（J2.14）
_MONTH_REL = re.compile(
    r"(?P<rel>上|下|本|这)\s?个?\s?月(?:份)?(?P<edge>底|末|初)?|(?a:(?i:\b(?P<en>last|this|next) month\b))|(?P<alone>月底|月末|月初|月中)"
)
_YEAR_REL = re.compile(r"(今年|明年|去年|前年|后年)|(年底|年末|年初)|(?a:(?i:\b(last|this|next) year\b))")
_QUARTER_REL = re.compile(r"(本|这|下|上)\s?个?\s?季度")
_YEAR_DELTA = {"今年": 0, "明年": 1, "去年": -1, "前年": -2, "后年": 2, "this": 0, "next": 1, "last": -1}
_MONTH_DELTA = {"上": -1, "下": 1, "本": 0, "这": 0, "last": -1, "next": 1, "this": 0}


@dataclass(frozen=True)
class _Anchor:
    """一句里相对的年、月：“下个月 3 号”“明年 11 月”拿它当锚。"""

    year: int | None = None
    month: tuple[int, int] | None = None


def _anchor(text: str, reference_day: date, position: int | None = None) -> _Anchor:
    """position 处的日期用哪个相对的年、月当锚：它前面离它最近的那个；前面没有，用这一句里第一个。
    “这个月 20 号付首款，下个月 20 号付尾款”两个 20 号各有各的月。"""
    years = [
        (match.start(), reference_day.year + _YEAR_DELTA[(match.group(1) or match.group(3)).lower()])
        for match in _YEAR_REL.finditer(text)
        if match.group(1) or match.group(3)
    ]
    months = [
        (
            match.start(),
            shift_month(reference_day.year, reference_day.month, _MONTH_DELTA[(match["rel"] or match["en"]).lower()]),
        )
        for match in _MONTH_REL.finditer(text)
        if match["rel"] or match["en"]
    ]

    def pick[T](marks: list[tuple[int, T]]) -> T | None:
        before = [value for start, value in marks if position is not None and start < position]
        if before:
            return before[-1]
        return marks[0][1] if marks else None

    return _Anchor(pick(years), pick(months))


def _explicit_dates(text: str, reference_day: date, times: Times) -> bool:
    """写明了的日期加进 times。text 是 normalize_quantity 以后的。返回有没有。"""
    explicit = False
    for _, one, found in date_matches(text, reference_day):
        times.update(one)
        times.invalid = times.invalid or one.invalid
        explicit = explicit or found
    return explicit


def _full_date(kind: str, match: re.Match[str], times: Times) -> None:
    groups = match.groups()
    if kind == "ymd":
        day = valid_day(int(groups[0]), int(groups[1]), int(groups[2]))
        times.invalid = day is None
        if day is not None:
            times.add_day(day)
            if groups[3] is not None and int(groups[3]) <= MAX_HOUR and int(groups[4]) <= MAX_MINUTE:
                times.minutes.add((day, int(groups[3]), int(groups[4])))
    elif kind == "dmy":
        first, second, year = int(groups[0]), int(groups[1]), int(groups[2])
        found = [option for day, month in {(first, second), (second, first)} if (option := valid_day(year, month, day))]
        times.invalid = not found
        for option in found:
            times.add_day(option)
    elif kind == "en_dmy":
        month = _EN_MONTHS.get(groups[1][:3].title())
        year = int(groups[2]) + (_SHORT_YEAR_BASE if len(groups[2]) == _SHORT_YEAR_DIGITS else 0)
        day = valid_day(year, month, int(groups[0])) if month else None
        times.invalid = day is None
        if day:
            times.add_day(day)
    elif kind == "cn_ymd":
        day = valid_day(int(groups[0]), _cn_or_int(groups[1]) or 0, _cn_or_int(groups[2]) or 0)
        times.invalid = day is None
        if day:
            times.add_day(day)


def _month_day(
    kind: str, match: re.Match[str], reference_day: date, anchor: _Anchor, years: set[int], times: Times
) -> None:
    groups = match.groups()
    year_text: str | None
    if kind in ("cn_md", "md"):
        month, day_number, year_text = _cn_or_int(groups[0]), _cn_or_int(groups[1]), None
    elif kind == "en_md":
        month, day_number, year_text = _EN_MONTHS.get(groups[0][:3].title()), int(groups[1]), groups[2]
    else:
        month, day_number, year_text = _EN_MONTHS.get(groups[1][:3].title()), int(groups[0]), groups[2]
    if not month or not day_number or not 1 <= month <= MAX_MONTH:
        times.invalid = kind == "cn_md"
    else:
        candidates = {int(year_text)} if year_text else ({anchor.year} if anchor.year else set()) | years
        options = [option for year in candidates if (option := valid_day(year, month, day_number))]
        if not year_text and anchor.year is None:
            near = _nearest_year(month, day_number, reference_day)
            if near is not None:
                options.append(near)
        times.invalid = not options and kind != "md"
        for day in options:
            times.add_day(day)


def _partial_date(kind: str, match: re.Match[str], reference_day: date, anchor: _Anchor, times: Times) -> None:
    groups = match.groups()
    if kind in ("cn_ym", "ym"):
        month = _cn_or_int(groups[1])
        if month and 1 <= month <= MAX_MONTH:
            times.add_month(int(groups[0]), month)
        else:
            times.invalid = True
    elif kind == "yq":
        times.add_quarter(int(groups[0]), int(groups[1]))
    elif kind == "cn_y":
        times.years.add(int(groups[0]))
    elif kind == "cn_d":
        number = int(groups[0])
        day = valid_day(*anchor.month, number) if anchor.month is not None else _nearest_month(number, reference_day)
        times.invalid = day is None
        if day:
            times.add_day(day)
    elif kind == "q":
        quarter = _cn_or_int(groups[0] or groups[1])
        if quarter and 1 <= quarter <= QUARTERS_PER_YEAR:
            for year in {anchor.year} if anchor.year else {reference_day.year, reference_day.year + 1}:
                times.add_quarter(year, quarter)


def _standalone_month(kind: str, match: re.Match[str], reference_day: date, anchor: _Anchor, times: Times) -> None:
    groups = match.groups()
    month = _cn_or_int(groups[0]) if kind == "cn_m" else _EN_MONTHS.get(groups[0][:3].title())
    if not month or not 1 <= month <= MAX_MONTH:
        times.invalid = kind == "cn_m"
        return
    if anchor.year is not None:
        times.add_month(anchor.year, month)
    else:
        near = _nearest_year(month, 1, reference_day)
        if near is not None:
            times.add_month(near.year, month)


def date_matches(
    text: str, reference_day: date, spans: list[tuple[int, int]] | None = None
) -> list[tuple[str, Times, bool]]:
    """一句里每一处写明的日期：(写法, 能是哪些时间, 认没认出来)。text 是 normalize_quantity 以后的。给了 spans 的，每一处的
    (起点, 终点) 按同样的顺序放进去。

    从具体到笼统认，认过的那一段后面的写法不再认（“2026 年 11 月 9 日”里的“11 月 9 日”）。没写年月的按这一句里
    相对的年、月算（“下个月 3 号”“明年 11 月”），没有就取离说话那天最近的；这一句里写过年份的，那几年也算。
    写了不存在的日期，那一处的 invalid。
    """
    results: list[tuple[str, Times, bool]] = []
    years = {int(year) for year in re.findall(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)", text)}
    claimed: list[tuple[int, int]] = []
    for kind, pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < other_end and other_start < end for other_start, other_end in claimed):
                continue
            claimed.append((start, end))
            if spans is not None:
                spans.append((start, end))  # 下面每一处正好放一个结果
            anchor = _anchor(text, reference_day, start)
            times = Times()
            if kind in ("ymd", "dmy", "en_dmy", "cn_ymd"):
                _full_date(kind, match, times)
            elif kind in ("cn_md", "md", "en_md", "en_dm"):
                _month_day(kind, match, reference_day, anchor, years, times)
            elif kind in ("cn_m", "en_m"):
                _standalone_month(kind, match, reference_day, anchor, times)
            else:
                _partial_date(kind, match, reference_day, anchor, times)
            results.append((kind, times, not times.empty))
    return results


def _relative_days(text: str, reference_day: date, times: Times) -> bool:
    explicit = False
    for match in _RELATIVE_DAY.finditer(text):
        shift = _RELATIVE_DAYS.get(match.group(0).lower())
        day = _shift(reference_day, shift) if shift is not None else None
        if day is not None:
            explicit = True
            times.add_day(day)
    start_of_week = _shift(reference_day, -reference_day.weekday())
    for match in _WEEKDAY.finditer(text):
        prefix, name = match.group(1) or "", match.group(2)
        shifts = {"上": (-7,), "上个": (-7,), "下": (7,), "下个": (7,), "本": (0,), "这": (0,), "这个": (0,)}.get(
            prefix, (-7, 0, 7)
        )
        for shift in shifts:
            day = _shift(start_of_week, shift + _WEEKDAYS[name]) if start_of_week else None
            if day is not None:
                explicit = True
                times.add_day(day)
    return explicit


def _whole_weeks(text: str, reference_day: date, times: Times) -> bool:
    explicit = False
    start_of_week = _shift(reference_day, -reference_day.weekday())
    for match in _WEEK.finditer(text):
        word = (match.group(1) or match.group(2) or "").lower()
        start = (
            _shift(start_of_week, {"上": -7, "last": -7, "下": 7, "next": 7}.get(word, 0)) if start_of_week else None
        )
        for offset in range(_DAYS_PER_WEEK):
            day = _shift(start, offset) if start else None
            if day is not None:
                explicit = True
                times.add_day(day)
    return explicit


def _relative_months(text: str, reference_day: date, times: Times) -> bool:
    explicit = False
    for match in _MONTH_REL.finditer(text):
        explicit = True
        word = (match["rel"] or match["en"] or "").lower()
        if word:
            year, month = shift_month(reference_day.year, reference_day.month, _MONTH_DELTA[word])
        else:
            year, month = _anchor(text, reference_day, match.start()).month or (reference_day.year, reference_day.month)
        if not 1 <= year <= MAXYEAR:
            continue
        times.add_month(year, month)
        edge = match["alone"] or (f"月{match['edge']}" if match["edge"] else None)
        if edge in ("月底", "月末"):
            last = calendar.monthrange(year, month)[1]
            for offset in range(_MONTH_EDGE_DAYS):
                times.add_day(date(year, month, last - offset))
        elif edge == "月初":
            for offset in range(_MONTH_EDGE_DAYS):
                times.add_day(date(year, month, 1 + offset))
    return explicit


def _relative_years(text: str, reference_day: date, times: Times) -> bool:
    explicit = False
    for match in _YEAR_REL.finditer(text):
        explicit = True
        word = (match.group(1) or match.group(3) or "").lower()
        if word:
            times.years.add(reference_day.year + _YEAR_DELTA[word])
            continue
        anchor = _anchor(text, reference_day, match.start())
        year = anchor.year if anchor.year is not None else reference_day.year  # “明年年底”是明年的年底
        if 1 <= year <= MAXYEAR:
            times.add_month(year, MAX_MONTH if match.group(2) in ("年底", "年末") else 1)
    for match in _QUARTER_REL.finditer(text):
        explicit = True
        index = (
            reference_day.year * QUARTERS_PER_YEAR
            + (reference_day.month - 1) // MONTHS_PER_QUARTER
            + {"下": 1, "上": -1}.get(match.group(1), 0)
        )
        times.add_quarter(index // QUARTERS_PER_YEAR, index % QUARTERS_PER_YEAR + 1)
    return explicit


def _relative_dates(text: str, reference_day: date, times: Times) -> bool:
    # 同句可能包含多个时间范围，所有匹配器都要运行，不能在首次命中后短路。
    explicit = False
    for parse in (_relative_days, _whole_weeks, _relative_months, _relative_years):
        explicit = parse(text, reference_day, times) or explicit
    return explicit


def _clocks(text: str) -> set[tuple[int, int]]:
    """原文里的时刻：HH:MM（带 PM、“下午”的也算加 12 小时的那个）、三点一刻、3 点 15、六点半……（javmem.domain.language.clock）。"""
    return zh_clock.clocks(text)


def sentence_times(text: str, said: datetime, *, said_day: bool = True) -> Times:
    """一句话对得上的时间：写明了的日期、相对的说法；都没有就是说话那天（said_day 是 False 时不算）。

    写了几点几分的配上这几天。
    """
    times = Times()
    reference_day = said.date()
    clean = normalize_quantity(text)
    explicit = _explicit_dates(clean, reference_day, times)
    explicit = _relative_dates(clean, reference_day, times) or explicit
    clocks = _clocks(clean)
    times.clock = set(clocks)
    if not explicit and not said_day:
        return times
    if not explicit:
        times.add_day(reference_day)
        if not clocks:
            times.add_minute(reference_day, said.hour, said.minute)
    for hour, minute in clocks:
        for known in list(times.days):
            times.minutes.add((known, hour, minute))
    return times


def said_times(moments: Iterable[datetime]) -> Times:
    """说话的那一天、那一刻。只到天：事实写“2026 年 11 月交货”不能因为是 11 月说的就算对上。"""
    times = Times()
    for moment in moments:
        times.days.add(moment.date())
        times.minutes.add((moment.date(), moment.hour, moment.minute))
    return times


def text_times(text: str, said: datetime) -> list[Times]:
    """事实文字里每一处写明的日期、相对的说法各自能是哪些时间。认法和原文的一样。"""
    clean = normalize_quantity(text)
    found = [
        times
        for kind, times, _ in date_matches(clean, said.date())
        if kind in _TEXT_DATE_KINDS and (times.invalid or not times.empty)
    ]
    for pattern in (_RELATIVE_DAY, _WEEKDAY):
        for match in pattern.finditer(clean):
            times = Times()
            _relative_dates(match.group(0), said.date(), times)
            if not times.empty:
                found.append(times)
    return found


def fits_time(one: Times, allowed: Times) -> bool:
    """文字里的一处日期（可能是几种）至少有一种在允许的里面，按它自己最细的一级比。不存在的日期对不上。"""
    if one.invalid:
        return False
    if one.days:
        return bool(one.days & allowed.days)
    if one.months:
        return bool(one.months & allowed.months)
    if one.quarters:
        return bool(one.quarters & allowed.quarters)
    return bool(one.years & allowed.years)


COARSER_PRECISION = {"minute": "day", "day": "month", "month": "year", "quarter": "year", "year": None}


def matches_time(value: Occurred, precision: str, times: Times) -> bool:
    """按声明的时间精度比对原文证据。"""
    if precision == "minute":
        moment = valid_day(value.year, value.month or 1, value.day or 1)
        return moment is not None and (moment, value.hour, value.minute) in times.minutes
    if precision == "day":
        moment = valid_day(value.year, value.month or 1, value.day or 1)
        return moment is not None and moment in times.days
    if precision == "month":
        return (value.year, value.month) in times.months
    if precision == "quarter":
        quarter = value.quarter or ((value.month or 1) - 1) // MONTHS_PER_QUARTER + 1
        return (value.year, quarter) in times.quarters
    return value.year in times.years


def days_of(text: str, said: datetime) -> set[date]:
    """一段话里写的日子（写明的、月日、几号、相对的说法），按说话那天换算。"""
    clean = normalize_quantity(text)
    times = Times()
    for _, one, _ in date_matches(clean, said.date()):
        times.update(one)
    _relative_dates(clean, said.date(), times)
    return times.days


_TIME_SPANS = tuple(pattern for _, pattern in _DATE_PATTERNS) + (_RELATIVE_DAY, _WEEKDAY, _WEEK, _MONTH_REL, _YEAR_REL)


def strip_times(text: str) -> str:
    """去掉写日子的那几段（写明的、月日、相对的说法），比别的内容用。"""
    clean = normalize_quantity(text)
    for pattern in _TIME_SPANS:
        clean = pattern.sub(lambda match: " " * len(match.group(0)), clean)
    return clean


def mask_dates(masked: str) -> str:
    """掩去已由时间核验负责的日期和时刻，保留原始偏移，供数字核验使用。"""
    for kind, pattern in _DATE_PATTERNS:
        if kind in _TEXT_DATE_KINDS:
            for match in pattern.finditer(masked):
                masked = masked[: match.start()] + " " * (match.end() - match.start()) + masked[match.end() :]
    for match in _CLOCK.finditer(masked):
        end = match.end()
        tail = _CLOCK_RANGE_TAIL.match(masked, end)  # 10:00-12:00 的后一个时刻
        if tail is not None:
            end = tail.end()
        masked = masked[: match.start()] + " " * (end - match.start()) + masked[end:]
    return masked
