"""规25（属性测试）：查询答得对：翻页不漏不重；时间段对、先筛后截；数不会查到更长的数里；和照定义一句一句看的笨办法一样。

随机几包话，每句是“货号 N 到了。”（N 在 15、150、1500、51、50、5 里挑：互相是前后缀）或者“青柚那批瓷砖 12-03 到港。”这类，
撞在不同的天、不同的分钟。主人身份拿 raw_search 问：

- 一次要一百条，和每页随机 1 到 4 条一页页翻到头，拼起来一样（先后也一样），没有重复；
- 带时间段（随机的开头、结尾）问，每条的说话时刻都在这一段里，而且正好是不带时间段的那份里落在这一段的那些（先筛后截）。含开头；
  结尾写到秒的含那一秒（query/common.py 的 time_range：结尾只写日期的含那一整天，写完整时间的含这一秒，中档随机撞出来的，不是毛病）；
- 问一个数，命中的句子里这个数前后都不挨着别的数字，该命中的一句不少（笨办法：一句一句看）。

钉的老毛病：体检 bug 清单规25 那 13 条（翻页重复、时间段边界、5万 查到 15万、筛选放在截断以后这一类）。管的代码：query/（raw_search、翻页、
时间段、数的写法）。
"""

from __future__ import annotations

import re
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from props_world import BOT, OWNER, Line, Packet, arrival, desk, tier

NUMBERS = ("15", "150", "1500", "51", "50", "5")
ASKED = tuple(number for number in NUMBERS if len(number) >= 2)  # 不到两个字的不能问


@st.composite
def packets(draw: st.DrawFn) -> list[Packet]:
    found = []
    for day in sorted(draw(st.lists(st.integers(2, 6), min_size=1, max_size=3, unique=True))):
        lines = []
        for minute in sorted(draw(st.lists(st.integers(30, 50), min_size=1, max_size=6))):
            who = draw(st.sampled_from((OWNER, BOT)))
            if draw(st.booleans()):
                lines.append(Line(minute, who, f"货号 {draw(st.sampled_from(NUMBERS))} 到了。"))
            else:
                lines.append(Line(minute, who, arrival(draw(st.sampled_from(("12-03", "12-09"))), who)))
        found.append(Packet(day, tuple(lines)))
    return found


def every_page(here, arguments: dict, limit: int) -> list[str]:  # noqa: ANN001
    found, cursor = [], None
    for _ in range(200):
        reply = here.query("raw_search", {**arguments, "limit": limit, **({"cursor": cursor} if cursor else {})})
        found += [item["id"] for item in reply.get("items", [])]
        cursor = reply.get("next_cursor")
        if not cursor:
            return found
    raise AssertionError("翻了两百页还没翻完")


def said_at(here, ids: list[str]) -> dict[str, str]:  # noqa: ANN001
    return {row["sentence_id"]: row["said_at"] for row in here.rows("SELECT sentence_id, said_at FROM raw_sentences")} if ids else {}


@tier(ci=12)
@given(chosen=packets(), limit=st.integers(1, 4), query=st.sampled_from(("货号", "到港", *ASKED)),
       window=st.tuples(st.integers(2, 6), st.integers(30, 50), st.integers(0, 3), st.integers(0, 20)))
def test_pages_windows_and_numbers_answer_right(template: Path, chosen: list[Packet], limit: int, query: str, window: tuple) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        whole = [item["id"] for item in here.query("raw_search", {"query": query, "limit": 100}).get("items", [])]
        paged = every_page(here, {"query": query}, limit)
        assert paged == whole, f"每页 {limit} 条翻到头和一次要一百条不一样：{paged} 对 {whole}"
        assert len(paged) == len(set(paged)), f"翻页重复了：{paged}"
        texts = {row["sentence_id"]: row["text"] for row in here.rows("SELECT sentence_id, text FROM raw_sentences")}
        if query in ASKED:  # 笨办法：一句一句看，这个数前后不挨着别的数字
            expected = {sentence for sentence, text in texts.items() if re.search(rf"(?<!\d){query}(?!\d)", text)}
            assert set(whole) == expected, f"问 {query}：查到 {sorted(texts[one] for one in whole)}，该是 {sorted(texts[one] for one in expected)}"
        else:
            assert set(whole) == {sentence for sentence, text in texts.items() if query in text}
        day, minute, span_days, span_minutes = window
        start = f"2031-03-{day:02d}T{9 + minute // 60:02d}:{minute % 60:02d}:00+08:00"
        end_minute = minute + span_minutes
        end = f"2031-03-{min(day + span_days, 28):02d}T{9 + end_minute // 60:02d}:{end_minute % 60:02d}:00+08:00"
        inside = every_page(here, {"query": query, "time_from": start, "time_to": end}, limit)
        times = said_at(here, whole)
        # 说话时刻都在整分（秒是 00），结尾写到秒、含那一秒：落在 [开头, 结尾] 里
        assert all(start <= times[one] <= end for one in inside), f"[{start}, {end}] 外面的也查出来了：{[times[one] for one in inside]}"
        assert inside == [one for one in whole if start <= times[one] <= end], "带时间段查的不是不带时间段那份里落在这一段的（先截后筛了？）"
