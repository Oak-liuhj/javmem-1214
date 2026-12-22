"""时间证据：识别范围、相对日期和时间精度，供事实核验使用。"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

from javmem.domain.extraction.evidence import Occurred, normalize_quantity
from javmem.domain.language import clock as zh_clock
from javmem.domain.language import numbers as zh_numbers
from javmem.shared.runtime.timeutil import add_days as _shift
from javmem.shared.runtime.timeutil import add_months as _add_months
from javmem.shared.runtime.timeutil import safe_date as _valid

MAX_DATE_YEAR = 2100
MAX_HOUR = 23
MAX_MINUTE = 59
MAX_MONTH = 12
MAX_YEAR = 9999
MIN_DATE_YEAR = 1900
QUARTERS_PER_YEAR = 4
SHORT_YEAR_WIDTH = 2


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
        """记录日期及其所属的月份和年份。"""
        self.days.add(day)
        self.add_month(day.year, day.month)

    def add_month(self, year: int, month: int) -> None:
        """登记可由原文支持的月份。"""
        self.months.add((year, month))
        self.quarters.add((year, (month - 1) // 3 + 1))
        self.years.add(year)

    def add_quarter(self, year: int, quarter: int) -> None:
        """登记可由原文支持的季度。"""
        self.quarters.add((year, quarter))
        self.years.add(year)

    def add_minute(self, day: date, hour: int, minute: int) -> None:
        """按分钟精度登记可核验的时间点。"""
        self.minutes.add((day, hour, minute))
        self.add_day(day)

    def update(self, other: Times) -> None:
        """合并另一段原文中出现的时间证据。"""
        self.minutes |= other.minutes
        self.days |= other.days
        self.months |= other.months
        self.quarters |= other.quarters
        self.years |= other.years
        self.clock |= other.clock

    @property
    def empty(self) -> bool:
        """判断是否还没有可核验的时间证据。"""
        return not (self.days or self.months or self.quarters or self.years)


_NEXT_DOOR = 92  # 三个月


def _likely_years(month: int, day: int, said: date) -> list[date]:
    """没写年份的月日（光写了月份的 day 是 1）说的是哪一年：离说话那天最近的那一次。最近的落在去年、明年，又隔了三个月以上的，
    今年的那一次也算（D347）：9 月说“2 月成交过”，明年 2 月近一点，可说的多半是今年 2 月。隔得近的只认最近的：12 月说的“1 月 5 号”
    是明年的，1 月说的“12 月 30 号”是去年的。"""
    options = [_valid(year, month, day) for year in (said.year - 1, said.year, said.year + 1)]
    dates = [option for option in options if option is not None]
    if not dates:
        return []
    near = min(dates, key=lambda option: abs((option - said).days))
    far = near.year != said.year and abs((near - said).days) > _NEXT_DOOR
    return [near, *(option for option in dates if far and option.year == said.year)]


def _nearest_month(day: int, said: date) -> date | None:
    """只写了几号：取离说话那天最近的那个月的这一天。"""
    options = []
    for shift in (-1, 0, 1):
        year, month = _add_months(said.year, said.month, shift)
        option = _valid(year, month, day)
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
    ("md", re.compile(r"(?<![\d./-])(?<!\d:)(\d{1,2})[/-](\d{1,2})(?![\d/.]|-\d|:\d\d(?!\d))")),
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


# 一段数紧挨着的前面是这些（中间隔不隔冒号都算），是编号、规格、比例，不是日子：单号：3-7、规格：3-7、比例：3/7、进度：3/7
_NUMBER_LABEL = re.compile(
    r"(?:(?<!几)号|码|机型|车型|款式|规格|尺寸|大小|比例|比分|比率|概率|得分|分数|进度|完成|页|电话|手机|传真|版本"
    r"|(?<![a-z])(?:no\.?|ver|version|id|tel|phone|sku|size|model|ratio|score))\s?[:#]?\s?$",
    re.I,
)
# 前面是价钱、数量的，写成“3-7”是从几到几；写成“3/7”的照旧当日子（报价：3/7 更新）
_PRICE_LABEL = re.compile(r"(?:价|价格|报价|单价|金额|数量|用量|剂量|(?<![a-z])(?:price|qty|amount))\s?:?\s?$", re.I)
_UNIT_CHARS = "元块角个人位名次回件箱台套条项家笔张份股只支本页杯勺碗瓶袋包盒片粒颗寸尺米斤克吨升倍折成万千百亿"
# 后面跟着单位、币种的：3/7 寸、1/2 箱。一个字的量词后面还连着字的不算（3/7 支付、3/7 成交、3/7 张三到）
_NUMBER_UNIT = re.compile(
    rf"\s?(?:[{_UNIT_CHARS}](?=[\s,。;:!?、)）]|的|$)|[%％]|美元|美金|港币|日元|欧元|英寸|厘米|毫米|公斤|公里|毫升"
    r"|(?:usd|hkd|cny|rmb|mm|cm|kg|ml|gb|mb|inch|pcs)(?![a-z]))",
    re.I,
)
_TWO_YEARS = re.compile(r"\s?(?:学年|学期|财年|年度|赛季)")  # “2008-09 学年”是两年，不是 2008 年 9 月


def _number_around(text: str, start: int, end: int, *, dash: bool) -> bool:
    """[start, end) 那一段数，照紧挨着的前后看，是编号、规格、比例、价钱、数量，不是日子（D347）。dash：中间是连字号。"""
    before = text[max(0, start - 12) : start]
    return bool(_NUMBER_LABEL.search(before) or (dash and _PRICE_LABEL.search(before)) or _NUMBER_UNIT.match(text, end))


def _could_be_date(kind: str, match: re.Match[str]) -> bool:
    """这一处是不是日子（D347）。数字写的年月（日），年份不在 1900 到 2100 的、月份不在 1 到 12 的、后面写着学年的不是：学年
    “2031-32”、编号里的“0316-52”、合同号“2304-07”。不当日子认，事实里的照数交给 G2 比。写全了年月日、可是没有这一天的
    （2031-02-30）照旧算写错了日子。紧跟在冒号后面的月日（到货日期：3/7）是，前后一看是编号、规格、数量的不是。"""
    if kind == "md" and match.string[: match.start()].endswith(":"):
        return not _number_around(match.string, *match.span(), dash="-" in match.group(0))
    if kind not in ("ymd", "ym"):
        return True
    if not MIN_DATE_YEAR <= int(match.group(1)) <= MAX_DATE_YEAR:
        return False
    return kind == "ymd" or (1 <= int(match.group(2)) <= MAX_MONTH and not _TWO_YEARS.match(match.string, match.end()))


# 事实文字里查的写法。月日（11-20）、几号（20 号）、季度（Q4）可能是分数、编号、楼号，按数交给 G2 比
_TEXT_DATE_KINDS = frozenset(kind for kind, _ in _DATE_PATTERNS) - {"md", "cn_d", "q"}
zh_clock.RANGE_TAIL = zh_clock.RANGE_TAIL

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
_TODAY = frozenset(word for word, shift in _RELATIVE_DAYS.items() if shift == 0) - {"当天", "当日"}  # 说的就是说话那天
# 英文的几个按 ASCII 不分大小写认：tonıght 这种土耳其字母不算
_RELATIVE_DAY = re.compile(
    "|".join(sorted((re.escape(word) for word in _RELATIVE_DAYS if not word.isascii()), key=len, reverse=True))
    + r"|(?a:(?i:\b(?:tomorrow|today|tonight|yesterday)\b))"
)
# 事实文字里碰巧夹着这几个词、其实连成了别的词的（D347）：前面一个字、后面一个字各是什么（“说明日本”“注明日期”要两头都对上）
_GLUED_BEFORE = {
    "明": frozenset("说表证声标注阐查发光文透英聪鲜分简辨失清严申详开精"),
    "前": frozenset("之以提目眼当面事空史年"),
    "后": frozenset("之以然最先背落往此"),
}
_GLUED_AFTER = {
    "明天": frozenset("数气然空地使堂生才价线赋文"),
    "明日": frozenset("期志记历常元本语报均"),
    "明早": frozenset("期"),
}
# “三天后、5 天以后、十天之前”：从说话那天数（_days_away）。“三天前后”“7 天后悔期”“5 天后续费”不是
_DAYS_AWAY = re.compile(
    r"(?<![\d.零〇一二两三四五六七八九十百千万亿几数])"
    r"(?P<count>\d{1,3}|[一二两三四五六七八九]|[一二两三四五六七八九]?[十百][零一二三四五六七八九十]{0,4})\s?天\s?"
    r"(?:(?P<later>以后|之后|后(?![续面悔]))|以前|之前|前(?![往后面]))"
)
# 从说话那天数的，只认紧挨着的前面是这些：一句、一小句的开头，大约、将、会、再、就、说、需要，改到、推迟到、定在这类。别的都当从那件事数
# （出差 3 天后、上次见面 3 天后、到期 3 天前），或者数不准（第三天后、3 到 5 天后、至少三天后），不认：光列“那件事”列不全
_STOP = r",。;:!?、()“”\"'《》【】\[\]…\n"
_FROM_SAID_DAY = re.compile(
    rf"(?:^|[{_STOP}]|大约|大概|差不多|(?<![签违履解毁合])约|预计|估计|计划|打算|准备|可能|应该|尽量|争取|最[快慢早晚迟]|将|再|就|也|都|还|才"
    rf"|说|表示|需|(?<![主重])要|(?<!于)是|为|在|[将定拟计]于|(?:^|[{_STOP}]|再)过|(?:^|[{_STOP}再先要得])等"
    rf"|(?:^|[{_STOP}我你他她它们就将也都还才该能])会|(?:改|推|延|拖|挪|移|调|换|提前|推迟|延期|延后|顺延|定|约|排)到)\s?$"
)
# 标点前面是这些的，还是从别的事数，或者是几到几：到货后，三天后付；三、五天后
_STILL_NOT = re.compile(r"(?:(?:(?<!天)(?<!天[以之])后|起)[,、]|[\d零一二两三四五六七八九十百天]\s?、)\s?$")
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


def _anchor(text: str, day0: date, position: int | None = None) -> _Anchor:
    """position 处的日期用哪个相对的年、月当锚：它前面离它最近的那个；前面没有，用这一句里第一个。
    “这个月 20 号付首款，下个月 20 号付尾款”两个 20 号各有各的月。"""
    years = [
        (match.start(), day0.year + _YEAR_DELTA[(match.group(1) or match.group(3)).lower()])
        for match in _YEAR_REL.finditer(text)
        if match.group(1) or match.group(3)
    ]
    months = [
        (match.start(), _add_months(day0.year, day0.month, _MONTH_DELTA[(match["rel"] or match["en"]).lower()]))
        for match in _MONTH_REL.finditer(text)
        if match["rel"] or match["en"]
    ]

    def pick(marks: list[tuple[int, object]]) -> object:
        before = [value for start, value in marks if position is not None and start < position]
        if before:
            return before[-1]
        return marks[0][1] if marks else None

    return _Anchor(pick(years), pick(months))  # type: ignore[arg-type]


def _years_in(text: str) -> set[int]:
    """这一句里写过的年份：没写年份的月日，这几年也算。"""
    return {int(year) for year in re.findall(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)", text)}


def _explicit_dates(text: str, day0: date, times: Times) -> bool:
    """写明了的日期加进 times。text 是 normalize_quantity 以后的。返回有没有。"""
    explicit = False
    for _, one, found in date_matches(text, day0):
        times.update(one)
        times.invalid = times.invalid or one.invalid
        explicit = explicit or found
    return explicit


def date_matches(text: str, day0: date, spans: list[tuple[int, int]] | None = None) -> list[tuple[str, Times, bool]]:
    """一句里每一处写明的日期：(写法, 能是哪些时间, 认没认出来)。text 是 normalize_quantity 以后的。给了 spans 的，每一处的
    (起点, 终点) 按同样的顺序放进去。

    从具体到笼统认，认过的那一段后面的写法不再认（“2026 年 11 月 9 日”里的“11 月 9 日”）。没写年月的按这一句里
    相对的年、月算（“下个月 3 号”“明年 11 月”），没有就取离说话那天最近的；这一句里写过年份的，那几年也算。
    写了不存在的日期，那一处的 invalid。
    """
    results: list[tuple[str, Times, bool]] = []
    years = _years_in(text)
    claimed: list[tuple[int, int]] = []
    for kind, pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < other_end and other_start < end for other_start, other_end in claimed):
                continue
            claimed.append((start, end))
            if not _could_be_date(kind, match):
                continue  # 这一段占着，别的写法也不从里面认出日子来
            if spans is not None:
                spans.append((start, end))  # 下面每一处正好放一个结果
            anchor = _anchor(text, day0, start)
            times = Times()
            explicit = False
            groups = match.groups()
            found: list[date] = []
            invalid = False
            if kind == "ymd":
                day = _valid(int(groups[0]), int(groups[1]), int(groups[2]))
                invalid = day is None
                if day is not None:
                    found.append(day)
                    if groups[3] is not None and int(groups[3]) <= MAX_HOUR and int(groups[4]) <= MAX_MINUTE:
                        times.minutes.add((day, int(groups[3]), int(groups[4])))
            elif kind == "dmy":
                first, second, year = int(groups[0]), int(groups[1]), int(groups[2])
                found = [
                    option for day, month in {(first, second), (second, first)} if (option := _valid(year, month, day))
                ]
                invalid = not found
            elif kind == "en_dmy":
                month = _EN_MONTHS.get(groups[1][:3].title())
                year = int(groups[2]) + (2000 if len(groups[2]) == SHORT_YEAR_WIDTH else 0)
                day = _valid(year, month, int(groups[0])) if month else None
                invalid = day is None
                found = [day] if day else []
            elif kind == "cn_ymd":
                day = _valid(int(groups[0]), _cn_or_int(groups[1]) or 0, _cn_or_int(groups[2]) or 0)
                invalid = day is None
                found = [day] if day else []
            elif kind in ("cn_md", "md", "en_md", "en_dm"):
                if kind in ("cn_md", "md"):
                    month, day_number, year_text = _cn_or_int(groups[0]), _cn_or_int(groups[1]), None
                elif kind == "en_md":
                    month, day_number, year_text = _EN_MONTHS.get(groups[0][:3].title()), int(groups[1]), groups[2]
                else:
                    month, day_number, year_text = _EN_MONTHS.get(groups[1][:3].title()), int(groups[0]), groups[2]
                if not month or not day_number or not 1 <= month <= MAX_MONTH:
                    invalid = kind == "cn_md"
                else:
                    candidates = {int(year_text)} if year_text else ({anchor.year} if anchor.year else set()) | years
                    options = [option for year in candidates if (option := _valid(year, month, day_number))]
                    if not year_text and anchor.year is None:
                        options += _likely_years(month, day_number, day0)
                    invalid = not options and kind != "md"
                    found = options

            elif kind in ("cn_ym", "ym"):
                month = _cn_or_int(groups[1])
                if month and 1 <= month <= MAX_MONTH:
                    times.add_month(int(groups[0]), month)
                    explicit = True
                else:
                    times.invalid = True
                results.append((kind, times, explicit))
                continue
            elif kind == "yq":
                times.add_quarter(int(groups[0]), int(groups[1]))
                results.append((kind, times, True))
                continue
            elif kind == "cn_y":
                times.years.add(int(groups[0]))
                results.append((kind, times, True))
                continue
            elif kind in ("cn_m", "en_m"):
                month = _cn_or_int(groups[0]) if kind == "cn_m" else _EN_MONTHS.get(groups[0][:3].title())
                if not month or not 1 <= month <= MAX_MONTH:
                    times.invalid = kind == "cn_m"
                    results.append((kind, times, False))
                    continue
                if anchor.year is not None:
                    times.add_month(anchor.year, month)
                else:
                    for year in years | {
                        near.year for near in _likely_years(month, 1, day0)
                    }:  # “2031 年 5–7 月”的 7 月也是 2031 年的
                        times.add_month(year, month)
                results.append((kind, times, True))
                continue
            elif kind == "cn_d":
                number = int(groups[0])
                if anchor.month is not None:
                    day = _valid(anchor.month[0], anchor.month[1], number)
                else:
                    day = _nearest_month(number, day0)
                found = [day] if day else []
                invalid = not found
            elif kind == "q":
                quarter = _cn_or_int(groups[0] or groups[1])
                if quarter and 1 <= quarter <= QUARTERS_PER_YEAR:
                    for year in {anchor.year} if anchor.year else {day0.year, day0.year + 1}:
                        times.add_quarter(year, quarter)
                    explicit = True
                results.append((kind, times, explicit))
                continue
            if invalid:
                times.invalid = True
            for day in found:
                times.add_day(day)
                explicit = True
            results.append((kind, times, explicit))
    return results


def _relative_dates(text: str, day0: date, times: Times) -> bool:
    """相对的说法按说话那天换算，加进 times。返回有没有。"""
    explicit = False
    for match in _RELATIVE_DAY.finditer(text):
        shift = _RELATIVE_DAYS.get(match.group(0).lower())
        day = _shift(day0, shift) if shift is not None else None
        if day is not None:
            explicit = True
            times.add_day(day)
    start_of_week = _shift(day0, -day0.weekday())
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
    for match in _WEEK.finditer(text):
        word = (match.group(1) or match.group(2) or "").lower()
        start = (
            _shift(start_of_week, {"上": -7, "last": -7, "下": 7, "next": 7}.get(word, 0)) if start_of_week else None
        )
        for offset in range(7):
            day = _shift(start, offset) if start else None
            if day is not None:
                explicit = True
                times.add_day(day)
    for match in _MONTH_REL.finditer(text):
        explicit = True
        word = (match["rel"] or match["en"] or "").lower()
        if word:
            year, month = _add_months(day0.year, day0.month, _MONTH_DELTA[word])
        else:
            year, month = _anchor(text, day0, match.start()).month or (day0.year, day0.month)
        if not 1 <= year <= MAX_YEAR:
            continue
        times.add_month(year, month)
        edge = match["alone"] or (f"月{match['edge']}" if match["edge"] else None)
        if edge in ("月底", "月末"):
            last = calendar.monthrange(year, month)[1]
            for offset in range(3):
                times.add_day(date(year, month, last - offset))
        elif edge == "月初":
            for offset in range(3):
                times.add_day(date(year, month, 1 + offset))
    for match in _YEAR_REL.finditer(text):
        explicit = True
        word = (match.group(1) or match.group(3) or "").lower()
        if word:
            times.years.add(day0.year + _YEAR_DELTA[word])
            continue
        anchor = _anchor(text, day0, match.start())
        year = anchor.year if anchor.year is not None else day0.year  # “明年年底”是明年的年底
        if 1 <= year <= MAX_YEAR:
            times.add_month(year, 12 if match.group(2) in ("年底", "年末") else 1)
    for match in _QUARTER_REL.finditer(text):
        explicit = True
        index = day0.year * 4 + (day0.month - 1) // 3 + {"下": 1, "上": -1}.get(match.group(1), 0)
        times.add_quarter(index // 4, index % 4 + 1)
    return explicit


def mask_spans(text: str, spans: Iterable[tuple[int, int]]) -> str:
    """把这几段换成一样长的空格。"""
    for start, end in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    return text


# 连着写的几天（D347）：两头都认，中间的不认（原文没写）。只管原文这一边，事实里的范围照数比
_TO = r"\s?(?:[-–—~]|至|到)\s?"
_RANGES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # 3月1-4日、3月1日至4日、2 月 27 日到 3 月 2 日
    (
        "cn",
        re.compile(
            rf"(?<!\d)(?P<m>{_CN_SMALL})\s?月\s?(?P<d>{_CN_SMALL})\s?[日号]?{_TO}(?:(?P<m2>{_CN_SMALL})\s?月\s?)?(?P<d2>{_CN_SMALL})\s?[日号]"
        ),
    ),
    # 3/1–4、3/1-3/4
    (
        "slash",
        re.compile(
            rf"(?<![\d./-])(?<!\d:)(?P<m>\d{{1,2}})/(?P<d>\d{{1,2}}){_TO}(?:(?P<m2>\d{{1,2}})/)?(?P<d2>\d{{1,2}})(?![\d/.:%-])"
        ),
    ),
    # 03-01~03-04、3-1~4；中间也是“-”的，两边要有空格
    (
        "dash",
        re.compile(
            r"(?<![\d./-])(?<!\d:)(?P<m>\d{1,2})-(?P<d>\d{1,2})(?:\s?(?:[–—~]|至|到)\s?|\s-\s)(?:(?P<m2>\d{1,2})-)?(?P<d2>\d{1,2})(?![\d/.:%-])"
        ),
    ),
    # 3-1/2：连着的两天写在一起
    ("two", re.compile(r"(?<![\d./-])(?<!\d:)(?P<m>\d{1,2})-(?P<d>\d{1,2})/(?P<d2>\d{1,2})(?![\d/.:%-])")),
    # 3.1–3.4：和价钱、汇率分不开，紧挨着“第几周”“周报”这些的才认
    (
        "dots",
        re.compile(
            rf"(?<![\d./:-])(?P<m>\d{{1,2}})\.(?P<d>\d{{1,2}}){_TO}(?P<m2>\d{{1,2}})\.(?P<d2>\d{{1,2}})(?![\d.%])"
        ),
    ),
    (
        "en",
        re.compile(rf"(?<![\d./:-])(?P<d>\d{{1,2}})\s?[-–—]\s?(?P<d2>\d{{1,2}})\s(?P<m>{_EN_MONTH})\b", re.I),
    ),  # 1–4 Mar
    (
        "en",
        re.compile(rf"\b(?P<m>{_EN_MONTH})\.?\s(?P<d>\d{{1,2}})\s?[-–—]\s?(?P<d2>\d{{1,2}})(?![\d./:-])", re.I),
    ),  # Mar 1–4
)
_WEEK_BEFORE = re.compile(r"(?:周|周报|日报|日期|行程|假期)\s?[(:]\s?$")
_WEEK_AFTER = re.compile(r".{0,16}?(?:第[\d一二三四五六七八九十]{1,3}周|周报|日报|工作总结)")


def _range_days(text: str, day0: date, times: Times) -> tuple[bool, str]:
    """连着写的几天的头一天、最后一天，加进 times。返回 (这一句算不算写了日子, 把认过的那几段换成空格的 text)：剩下的再认别的，不然
    “2月1日至17日”的“17日”会另认成说话那个月的 17 号。3.1–3.4 这种认了也不算写了日子：说话那天照旧算。text 是 normalize_quantity 以后的。
    前后一看是编号、规格、价钱、数量的不认；没写年份的照 date_matches 的规矩取年。"""
    found = False
    claimed: list[tuple[int, int]] = []
    years = _years_in(text)
    for kind, pattern in _RANGES:
        for match in pattern.finditer(text):
            start_at, end_at = match.span()
            if kind == "en":
                month = (
                    _EN_MONTHS[match["m"][:3].title()] if match["m"][0].isupper() else 0
                )  # “3-4 may come”的 may 不是五月
            else:
                month = _cn_or_int(match["m"]) or 0
                if kind != "cn" and _number_around(text, start_at, end_at, dash=True):
                    continue
            first, last = _cn_or_int(match["d"]) or 0, _cn_or_int(match["d2"]) or 0
            other = match.groupdict().get("m2")
            last_month = (_cn_or_int(other) or 0) if other else month
            if not 1 <= month <= MAX_MONTH or (kind == "two" and last != first + 1):
                continue
            if kind == "dots" and not (
                _WEEK_BEFORE.search(text[max(0, start_at - 6) : start_at]) or _WEEK_AFTER.match(text, end_at)
            ):
                continue
            anchor = _anchor(text, day0, start_at)
            starts = [day for year in ({anchor.year} if anchor.year else years) if (day := _valid(year, month, first))]
            if anchor.year is None:
                starts += _likely_years(month, first, day0)
            for start in starts:
                end = _valid(start.year + (last_month < month), last_month, last)  # 12月30日到1月2日：后一天是明年的
                if end is not None and start < end:
                    found = found or kind != "dots"
                    claimed.append((start_at, end_at))
                    times.add_day(start)
                    times.add_day(end)
    return found, mask_spans(text, claimed)


def _first_other_day(text: str, day0: date) -> int:
    """这一句里头一处写日子的地方（“三天后”这类、说的就是说话那天的“今天”不算），一处都没有的是这一句的长度。"""
    spans: list[tuple[int, int]] = []
    date_matches(text, day0, spans)
    starts = [start for start, _ in spans]
    starts += [match.start() for match in _RELATIVE_DAY.finditer(text) if match.group(0).lower() not in _TODAY]
    for pattern in (_WEEKDAY, _WEEK, _MONTH_REL, _YEAR_REL, _QUARTER_REL):
        match = pattern.search(text)
        if match is not None:
            starts.append(match.start())
    return min(starts, default=len(text))


def _days_away(text: str, day0: date, times: Times) -> bool:
    """“三天后”“5 天以前”从说话那天数出来的日子，加进 times。返回有没有。text 是 normalize_quantity 以后的。

    分不清从哪天数的不认，照没写算：紧挨着的前面是一件事（到货三天后付款），前面写了别的日子（15 号到货，三天后付款）。
    """
    matches = [
        match
        for match in _DAYS_AWAY.finditer(text)
        if _FROM_SAID_DAY.search(before := text[max(0, match.start() - 12) : match.start()])
        and not _STILL_NOT.search(before)
    ]
    if not matches:
        return False
    other = _first_other_day(text, day0)
    found = False
    for match in matches:
        count = _cn_or_int(match["count"])
        day = _shift(day0, count if match["later"] else -count) if count and match.start() < other else None
        if day is not None:
            found = True
            times.add_day(day)
    return found


# 光写了四位数的年份（“租约签于 2031。”“(2031)”，D347）：前后都要像年份才认，“2031 号房”“第 2031 期”“共有 2031”都不是
# - 前面是于、在、自、从、至、到、括号（里头可以有个“约”）、“~”、in 和 since 这些，或者是一句的开头；后面是标点、一句的末尾，
#   “到现在”“以前”“及更早”这些；“涨到 2031”“收在 2031”是价钱；
# - early 2031、“还有 3 年 ~2031”：光看前面就是年份；两头都是年份的：2031–2032、2031 和 2033 的两年期
_YEAR = r"(?:19|20)\d{2}(?!\d)"
_YEAR_STOP = r"(?=\s?(?:$|[,。;!?、)]|[到至](?:现在|今|目前)|[以之][前后]|以来|及更[早晚]))"
_BARE_YEAR = re.compile(
    rf"(?:^|[自从至(]\s?|(?<![收报])[于在]\s?|(?<![涨跌升降增加减达收买卖花])到\s?|\((?:大|大概)?约\s?|(?:^|[\s,。])~|\b(?:in|since|by|until|from)\s)(?P<one>{_YEAR}){_YEAR_STOP}"
    rf"|(?:\b(?:early|mid|late)[\s-]|\d\s?年\s?~)(?P<sure>{_YEAR})"
    rf"|(?<![\dA-Za-z.,/$¥€£#_-])(?P<first>{_YEAR})\s?(?:[-–—~至到]\s?(?P<last>{_YEAR}){_YEAR_STOP}"
    rf"|[和与、]\s?(?P<other>{_YEAR})(?=\s?的?[一二两三四五六七八九十]{{0,3}}年期))",
    re.I,
)


def bare_years(text: str) -> set[int]:
    """原文里光写了四位数的年份，给事实里的“2031 年”当出处。只拿来比年份，不算这一句写了日子。"""
    clean = normalize_quantity(text).strip()
    return {
        int(year)
        for match in _BARE_YEAR.finditer(clean)
        if not _NUMBER_LABEL.search(clean[: match.start()][-12:])
        for year in match.groups()
        if year
    }


def _clock_pairs(text: str) -> set[tuple[int, int]]:
    """事实里写成 HH:MM 的时刻，时间段 10:00-12:00 的后一个也算（它前面的 - 是连接号）。"""
    return zh_clock.hhmm(text)


def _clocks(text: str) -> set[tuple[int, int]]:
    """原文里的时刻：HH:MM（带 PM、“下午”的也算加 12 小时的那个）、三点一刻、3 点 15、六点半……（javmem.domain.language.clock）。"""
    return zh_clock.clocks(text)


def sentence_times(text: str, said: datetime, *, said_day: bool = True) -> Times:
    """一句话对得上的时间：写明了的日期、相对的说法；都没有就是说话那天（said_day 是 False 时不算）。

    写了几点几分的配上这几天。
    """
    times = Times()
    day0 = said.date()
    clean = normalize_quantity(text)
    explicit, rest = _range_days(clean, day0, times)
    explicit = _explicit_dates(rest, day0, times) or explicit
    explicit = _relative_dates(rest, day0, times) or explicit
    explicit = _days_away(clean, day0, times) or explicit
    clocks = _clocks(clean)
    times.clock = set(clocks)
    if not explicit and not said_day:
        return times
    if not explicit:
        times.add_day(day0)
        if not clocks:
            times.add_minute(day0, said.hour, said.minute)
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


def _glued(match: re.Match[str]) -> bool:
    """这个词是从别的词里切出来的，不是日子：说明日本、目前天气、以后天天。"""
    word, text = match.group(0), match.string
    before, after = text[max(0, match.start() - 1) : match.start()], text[match.end() : match.end() + 1]
    if not before or before not in _GLUED_BEFORE.get(word[0], ()):
        return False
    return word[0] != "明" or (bool(after) and after in _GLUED_AFTER.get(word, ()))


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
            if pattern is _RELATIVE_DAY and _glued(match):
                continue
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
    """按声明的精度核对时间是否有原文支持。"""
    if precision == "minute":
        moment = _valid(value.year, value.month or 1, value.day or 1)
        return moment is not None and (moment, value.hour, value.minute) in times.minutes
    if precision == "day":
        moment = _valid(value.year, value.month or 1, value.day or 1)
        return moment is not None and moment in times.days
    if precision == "month":
        return (value.year, value.month) in times.months
    if precision == "quarter":
        quarter = value.quarter or ((value.month or 1) - 1) // 3 + 1
        return (value.year, quarter) in times.quarters
    return value.year in times.years


# ---------- 窗口：证据之外，“窗口里别处有”用 ----------


def days_of(text: str, said: datetime) -> set[date]:
    """一段话里写的日子（写明的、月日、几号、连着的几天的两头、相对的说法），按说话那天换算。"""
    clean = normalize_quantity(text)
    times = Times()
    _, rest = _range_days(clean, said.date(), times)
    for _, one, _ in date_matches(rest, said.date()):
        times.update(one)
    _relative_dates(rest, said.date(), times)
    return times.days


_TIME_SPANS = tuple(pattern for _, pattern in (*_RANGES, *_DATE_PATTERNS)) + (
    _RELATIVE_DAY,
    _DAYS_AWAY,
    _WEEKDAY,
    _WEEK,
    _MONTH_REL,
    _YEAR_REL,
)


def strip_times(text: str) -> str:
    """去掉写日子的那几段（写明的、月日、相对的说法），比别的内容用。"""
    clean = normalize_quantity(text)
    for pattern in _TIME_SPANS:
        clean = pattern.sub(lambda match: " " * len(match.group(0)), clean)
    return clean


def same_days(one: str, other: str, said: datetime) -> bool:
    """两边写的有同一天（“可能三天后发货”和“11/11 发货”也算）。“三天后”只拿来认一样的，不拿来认不一样的（_times_differ）：
    切成一小句一小句以后，看不见前面写的日子，数出来的不一定准。"""
    mine, theirs = Times(), Times()
    for text, times in ((one, mine), (other, theirs)):
        times.days |= days_of(text, said)
        _days_away(normalize_quantity(text), said.date(), times)
    return bool(mine.days & theirs.days)


def mask_dates(masked: str) -> str:
    """只掩去有效的日期或时刻，保留数字核验依赖的原文偏移。"""
    for kind, pattern in _DATE_PATTERNS:
        if kind in _TEXT_DATE_KINDS:
            for match in pattern.finditer(masked):
                if _could_be_date(kind, match):
                    masked = masked[: match.start()] + " " * (match.end() - match.start()) + masked[match.end() :]
    for match in zh_clock.written(masked):
        end = match.end()
        tail = zh_clock.RANGE_TAIL.match(masked, end)  # 10:00-12:00 的后一个时刻
        if tail is not None:
            end = tail.end()
        masked = masked[: match.start()] + " " * (end - match.start()) + masked[end:]
    return masked
