"""规12（属性测试）：日子换一种写法，核对（L4）的结果不变。

两个世界，各收一包话，只差交货那天的写法：“青柚那批瓷砖改到 3月7日 交货。”和“……改到 三月七号 交货。”这类（2031 年 3 月 2 号说的，
说的都是 2031 年 3 月 7 号）。假模型照话里写的抽：交货日期都是 2031-03-07，这件事发生在 2031-03-07（精度到天，
核对要拿句子里写的日子对它）。对照：两个世界里这条事实核对的结果一样：要么都写进了账（状态一样），要么都进了隔离表（原因一样）。

“5 天后”这类从说话那天数的，写几天、写成哪种都和写明了的那一天一样，模型算错了的也一样：照旧进隔离表。

最后几条直接拿核对认日子的那个函数比（不造账本，快）：冒号后面的、连着写的几天的两头，认出来的正好是写着的那几天，多一天都不认；
单号、规格、价钱、学年、电话、版本号这些像日子的数，一天都不认；只写了数字的年份、没写年份的月日（D347）。

钉的老毛病：体检报告第六节“日子、数字换写法，核对结果不变：15 种写法两两换，225 对里 6 对不稳”、bug 清单规12 那 17 条；
属性测试找到的毛病 8（核对认不出“5天后、五天后、5 天以后”，算对了的日子整条进隔离表），D340 修的；正式库因为日子进隔离的事实
分过类，原文里写着、核对认不出的五种（D347）。
管的代码：pipeline/verify.py 认日子的那几段（_date_matches、_days_away、_range_days、_bare_years、sentence_times）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI
from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import OWNER, TILES, Desk, Line, Packet, desk, tier
from test_verify import check, codes, fact

import javmem.infrastructure.models.llm
from javmem.application.extraction.verify import sentence_times

# 2031 年 3 月 7 号的几种写法（都是说的这一天；说话那天是 3 月 2 号，同一年）
DAYS_LATER = ("5天后", "五天后", "5 天以后", "5 天之后")
WRITTEN_OTHERWISE = ("（日期：3/7）", "3月7-9日", "03-07~03-09")  # D347：冒号后面的、连着写的几天（别的写法在最后几条随机的里）
FORMS = ("3月7日", "3 月 7 日", "3月7号", "3 月 7 号", "2031年3月7日", "2031 年 3 月 7 日", "2031-03-07", "2031/3/7", "2031.3.7",
         "三月七日", "三月七号", "3/7", "7号", "7 号", "本月7号", "这个月7号", *DAYS_LATER, *WRITTEN_OTHERWISE)
SAID = date(2031, 3, 2)
DAY = "2031-03-07"
_TARGET = re.compile(r"^(T\d+) (?:〔[^〕]*〕)?(.*)$", re.MULTILINE)


def model(day: str, words: str) -> Callable[[str], dict[str, object]]:
    """假模型：写着“交货”的那一行抽一条青柚那批瓷砖的交货日期，日子都写成 day；words 是事实那句话里写的（平时就是 day）。"""

    def extract(user: str) -> dict[str, object]:
        facts = []
        for ref, text in _TARGET.findall(user):
            quote = text.rstrip("。")
            if "交货" in quote:
                facts.append({"text": f"{TILES.name}交货日期是 {words}", "subject": TILES.key, "attribute": "交货日期", "value": day,
                              "occurred_at": day, "time_precision": "day", "certainty": "stated", "speaker": "",
                              "entities": [{"key": TILES.key, "role": "subject"}], "evidence": [{"ref": ref, "quote": quote}]})
        return {"entities": [TILES.entity()] if facts else [], "facts": facts, "relations": []}

    return extract


def outcome(template: Path, form: str, day: str = DAY, words: str | None = None) -> tuple:
    with desk(template) as here:
        here.patch.setattr(javmem.infrastructure.models.llm, "fake_extract", model(day, words or day))  # type: ignore[union-attr]
        here.deliver([Packet(2, (Line(45, OWNER, f"{TILES.name}改到 {form} 交货。"),))])
        here.write()
        return result_of(here)


def result_of(here: Desk) -> tuple:
    facts = [(row["value"], row["status"], row["time_precision"]) for row in here.rows("SELECT value, status, time_precision FROM facts")]
    held = sorted(row["reason"] for row in here.rows("SELECT reason FROM quarantine"))
    return tuple(facts), tuple(held)


@tier(ci=12)
@given(one=st.sampled_from(FORMS), other=st.sampled_from(FORMS))
def test_the_same_day_written_another_way_checks_out_the_same(template: Path, one: str, other: str) -> None:
    first, second = outcome(template, one), outcome(template, other)
    event("写进了账" if first[0] else f"进了隔离表：{first[1]}")
    assert first == second, f"同一天两种写法，核对结果不一样：“{one}” → {first}，“{other}” → {second}"


@pytest.mark.parametrize("form", (*DAYS_LATER, *WRITTEN_OTHERWISE))
def test_days_later_checks_out_like_the_date_it_means(template: Path, form: str) -> None:
    facts, held = outcome(template, form)
    assert len(facts) == 1 and not held
    assert (facts, held) == outcome(template, "3月7日")


HELD_BACK = ((), ("G6:time_unsupported",))  # 没写进账，进了隔离表


@pytest.mark.parametrize("day", ["2031-03-06", "2031-03-08"])
@pytest.mark.parametrize("form", ["3月7日", "五天后", "（日期：3/7）", "3月7-9日"])
def test_a_day_off_is_still_held_back(template: Path, form: str, day: str) -> None:
    assert outcome(template, form, day) == HELD_BACK


def test_three_days_later_is_not_the_day_after_tomorrow(template: Path) -> None:
    """话里说三天后（3 月 5 号），模型写成了后天（3 月 4 号）：照旧隔离。"""
    assert outcome(template, "三天后", "2031-03-05")[1] == ()
    assert outcome(template, "三天后", "2031-03-04", words="后天") == HELD_BACK


_CN = "零一二三四五六七八九"


def spelled(count: int) -> str:
    """1 到 99 的汉字写法（两天，不写二天）。"""
    if count == 2:
        return "两"
    tens, ones = divmod(count, 10)
    return ("" if tens == 0 else "十" if tens == 1 else _CN[tens] + "十") + (_CN[ones] if ones else "")


@tier(ci=10)
@given(count=st.integers(1, 99), cn=st.booleans(), space=st.booleans(), side=st.sampled_from(("后", "以后", "之后", "前", "以前", "之前")),
       off=st.integers(-2, 2))
@example(count=3, cn=True, space=False, side="后", off=-1)
@example(count=2, cn=True, space=False, side="后", off=-2)  # 模型写成了说话那天
@example(count=10, cn=False, space=True, side="之前", off=0)
def test_days_away_checks_out_like_the_date_written_out(
    template: Path, count: int, cn: bool, space: bool, side: str, off: int
) -> None:
    """几天后、几天前，哪种写法都和写明了的那一天（年月日写全）核对结果一样；模型算错一两天的（off）也一样。"""
    gap = " " if space else ""
    form = f"{spelled(count) if cn else count}{gap}天{gap}{side}"
    meant = SAID + timedelta(days=count if side.endswith("后") else -count)
    day = (meant + timedelta(days=off)).isoformat()
    relative, written = outcome(template, form, day), outcome(template, meant.isoformat(), day)
    event("算对了" if off == 0 else "写成了说话那天" if day == SAID.isoformat() else "算错了")
    assert relative == written, f"“{form}”（{meant}），模型写成 {day}：{relative}；写明了日子：{written}"
    assert bool(relative[0]) == (day in (meant.isoformat(), SAID.isoformat())), f"“{form}”（{meant}），模型写成 {day}：{relative}"


# ---------- 直接比认日子的那个函数 ----------

DAYS = st.dates(date(2030, 1, 1), date(2032, 12, 31))
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def days_in(text: str, said: date) -> set[date]:
    """这一句里写着的日子（说话那天不算）。"""
    return sentence_times(text, datetime(said.year, said.month, said.day, 9, 45, tzinfo=SHANGHAI), said_day=False).days


def both(first: date, last: date) -> str:
    """后一天写不写月份：同一个月的不写。"""
    return f"{last.day}" if last.month == first.month else f"{last.month}/{last.day}"


WRITINGS: dict[str, Callable[[date, date], str]] = {  # 头一天、最后一天 → 这一句；单写一天的只用头一天
    "冒号，斜杠": lambda a, b: f"到货日期：{a.month}/{a.day}，先备车",
    "冒号，连字号": lambda a, b: f"盘点：{a.month:02d}-{a.day:02d} 剩 120 箱",
    "冒号两头": lambda a, b: f"盘点（{a.month}/{a.day}：1,260 箱）",
    "几月几号到几号": lambda a, b: f"展会{a.month}月{a.day}-{b.day}日开" if a.month == b.month else f"展会{a.month}月{a.day}日到{b.month}月{b.day}日开",
    "几月几日至": lambda a, b: f"展会 {a.month} 月 {a.day} 日至 {b.month} 月 {b.day} 日",
    "斜杠到": lambda a, b: f"展会 {a.month}/{a.day}–{both(a, b)} 开",
    "波浪号": lambda a, b: f"预计到货：{a.month:02d}-{a.day:02d}~{b.month:02d}-{b.day:02d}",
    "英文": lambda a, b: f"fair on {a.day}–{b.day} {MONTHS[a.month - 1]}" if a.month == b.month else f"展会 {a.month}/{a.day} 至 {b.month}/{b.day}",
}


@tier(ci=250)
@given(said=DAYS, away=st.integers(-80, 80), longer=st.integers(1, 20), how=st.sampled_from(sorted(WRITINGS)))
@example(said=date(2031, 12, 20), away=16, longer=5, how="冒号，斜杠")  # 12 月说 1 月 5 号
@example(said=date(2032, 1, 8), away=-9, longer=4, how="几月几号到几号")  # 1 月说去年 12 月 30 号到 1 月 3 号
def test_what_is_written_is_read_and_nothing_else(said: date, away: int, longer: int, how: str) -> None:
    first = said + timedelta(days=away)
    last = first + timedelta(days=longer)
    text = WRITINGS[how](first, last)
    written = {first} if how.startswith("冒号") else {first, last}
    event(how)
    assert days_in(text, said) == written, f"{said} 说“{text}”：写的是 {sorted(map(str, written))}，认成了 {sorted(map(str, days_in(text, said)))}"


NUMBERS: dict[str, Callable[[int, int, int], str]] = {  # 像日子的数：月、日、年各拿来当别的数用
    "单号": lambda m, d, y: f"单号：{m}-{d}",
    "规格": lambda m, d, y: f"规格：{m}/{d}",
    "比例": lambda m, d, y: f"比例：{m}/{d}",
    "价钱": lambda m, d, y: f"报价：{m}-{d} 元",
    "价钱几到几": lambda m, d, y: f"报价 {m}.{d}–{m}.{d + 2} 元",
    "汇率": lambda m, d, y: f"美元汇率 {m}.{d}–{m}.{d + 2}",
    "数量": lambda m, d, y: f"用量：{m}/{d} 杯",
    "电话": lambda m, d, y: f"电话：{m}-{d}",
    "区号": lambda m, d, y: f"客服 0371-{d} 转 {m}",
    "学年": lambda m, d, y: f"{y - 25}-{(y - 24) % 100:02d} 学年的校历",  # 2001-02 到 2024-25：短的那一半也可能像月份
    "编号": lambda m, d, y: f"工单 7720-0{300 + d}-{50 + m}b4",
    "合同号": lambda m, d, y: f"{2300 + m}-{m:02d} 合同",
    "版本": lambda m, d, y: f"装的是 v{m}.{d}-{m}.{d + 1}",
    "版本号": lambda m, d, y: f"版本：{m}-{d}",
    "得分": lambda m, d, y: f"比分：{m}-{d}",
    "涨幅": lambda m, d, y: f"涨了 {m}/{d}-{d + 1}%",
}


@tier(ci=250)
@given(said=DAYS, month=st.integers(1, 12), day=st.integers(1, 26), year=st.integers(2026, 2049), how=st.sampled_from(sorted(NUMBERS)))
def test_numbers_that_only_look_like_days_are_not_read(said: date, month: int, day: int, year: int, how: str) -> None:
    text = NUMBERS[how](month, day, year)
    event(how)
    found = sentence_times(text, datetime(said.year, said.month, said.day, 9, 45, tzinfo=SHANGHAI), said_day=False)
    assert found.empty, f"“{text}”认成了日子：{sorted(map(str, found.days))} {sorted(found.months)} {sorted(found.years)}"


YEARS = {"句末": "合同签于 {}。", "括号": "那份合同（{}）", "到哪年": "合同到 {}–{next}", "从哪年": "从 {} 到现在", "英文": "signed in {}"}
NOT_YEARS = {"价钱": "定金 {} 元", "美元": "定金 ${}", "数量": "一共 {} 箱", "编号": "合同编号 {}", "单号": "单号：{}", "学年": "{}-{short} 学年", "版本": "装的是 v{}.1", "电话": "电话 {}-5566",
             "型号": "型号 A{}", "容量": "内存 {}GB", "点位": "涨到 {}",
             "房号": "{} 号房", "期号": "第 {} 期", "订单": "订单 {}", "人数": "有 {} 粉丝"}


@tier(ci=150)
@given(year=st.integers(1990, 2048).filter(lambda year: year != 2026),  # 2026：说这句话的那一年总是算的
       how=st.sampled_from(sorted(YEARS) + sorted(NOT_YEARS)))
def test_bare_digits_back_a_year_only_where_they_are_one(year: int, how: str) -> None:
    """事实写“2031 年签的合同”：原文光写了 2031、说的是年份的，有出处；是价钱、编号、学年这些的，没有。"""
    source = {**YEARS, **NOT_YEARS}[how].format(year, next=year + 1, short=f"{(year + 1) % 100:02d}").rstrip("。")
    failures = codes(check([f"desk-bot：{source}。"], fact(f"合同是 {year} 年签的", ("T1", source))))
    event(how)
    assert ("G6:time_unsupported" in failures) == (how in NOT_YEARS), f"“{source}”：{failures}"


@tier(ci=150)
@given(said=DAYS, month=st.integers(1, 12), day=st.integers(1, 28))
def test_a_day_without_a_year_means_one_nearby(said: date, month: int, day: int) -> None:
    """没写年份的月日：离说话那天最近的那一次总认得出来；近在三个月以内的只认那一次；别的最多再认今年的那一次。"""
    found = days_in(f"{month}月{day}日那一笔", said)
    every = [date(year, month, day) for year in (said.year - 1, said.year, said.year + 1)]
    nearest = min(every, key=lambda one: abs((one - said).days))
    event("三个月以内" if abs((nearest - said).days) <= 92 else "隔得远")
    assert nearest in found and found <= {nearest, date(said.year, month, day)}
    if abs((nearest - said).days) <= 92:
        assert found == {nearest}
    else:
        assert date(said.year, month, day) in found
