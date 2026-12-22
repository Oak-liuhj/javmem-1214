"""后来补说更早的一段，后一段的日子还在（H3.23 A8）：先说“11 月 1 日到 20 日放在海港银行”，再说“9 月 1 日到 15 日也放过”，是两段。
以前只看“开始不晚于那一段的结束”，补说的归进后一段，账上只剩 9 月那几天，11 月那一段查不到了。
话是编的；后一半随机造几段互不重叠的日子，换着先后说，走出来总是那几段。"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, timedelta

import pytest
from helpers import World
from hypothesis import assume, example, given
from hypothesis import strategies as st
from test_relations_write import view
from test_relcheck import BANK, NOTE, relation
from test_write import day_packet, deliver, write

from javmem.domain.extraction.merge import TimelineSegment, relation_timeline, summarize_segment

FIRST = "我：X1 票据 9 月 1 日到 9 月 15 日放在海港银行。"
SECOND = "我：X1 票据 11 月 1 日到 11 月 20 日放在海港银行。"


def spans_extract(window) -> dict[str, object]:  # noqa: ANN001
    """“a 月 b 日到 c 月 d 日放在海港银行”：一处已结束、两头都写了日子。“c 月 d 日起”的只写开始。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        days = [f"2026-{int(month):02d}-{int(day):02d}" for month, day in re.findall(r"(\d+) 月 (\d+) 日", text)]
        if "X1 票据" in text and len(days) == 2:
            found.append(relation(NOTE, "托管于", BANK, (line.ref, text), state="已结束", valid_from=days[0], valid_to=days[1], time_precision="day"))
        elif "X1 票据" in text and len(days) == 1:
            found.append(relation(NOTE, "托管于", BANK, (line.ref, text), valid_from=days[0], time_precision="day"))
    return {"entities": [NOTE, BANK], "facts": [], "relations": found}


def stints(world: World) -> list[tuple[str, str | None, str]]:
    return [(row["valid_from"], row["valid_to"], row["state"])
            for row in world.rows("SELECT valid_from, valid_to, state FROM relations ORDER BY valid_from")]


@pytest.mark.parametrize("lines", [(FIRST, SECOND), (SECOND, FIRST)])
def test_two_stints_stay_two_whichever_is_told_first(world: World, lines: tuple[str, str]) -> None:
    deliver(world, day_packet("2026-11-22", lines[0]), day_packet("2026-11-25", lines[1]))
    write(world, spans_extract).close()
    assert stints(world) == [("2026-09-01", "2026-09-15", "ended"), ("2026-11-01", "2026-11-20", "ended")]


def test_an_earlier_stint_told_while_another_is_open(world: World) -> None:
    """现在还放着（11-25 起），先后补说了 11 月、9 月两段：三段，现在这一段照旧。"""
    deliver(world, day_packet("2026-11-26", "我：X1 票据 11 月 25 日起又放回海港银行了。"), day_packet("2026-11-27", SECOND),
            day_packet("2026-11-28", FIRST))
    write(world, spans_extract).close()
    assert stints(world) == [("2026-09-01", "2026-09-15", "ended"), ("2026-11-01", "2026-11-20", "ended"), ("2026-11-25", None, "active")]


# ---------- 走一遍（纯函数），随机造 ----------

ZERO = date(2030, 1, 1)
TOLD = date(2031, 6, 1)  # 都是这以后说的：那几段早结束了


def told(number: int, start: date | None, end: date | None, *, said: int) -> object:
    return view(f"c{number:02d}", (TOLD + timedelta(days=said)).isoformat(), "ended" if end else "active",
                start=start.isoformat() if start else None, end=end.isoformat() if end else None)


def walked(claims: list) -> list[tuple[str | None, str | None]]:  # type: ignore[type-arg]
    def dates(segment: TimelineSegment) -> tuple[str | None, str | None]:
        found = summarize_segment(segment.members)
        return found.valid_from, found.valid_to
    return sorted((dates(one) for one in relation_timeline({"": claims})), key=str)


def cut_into_stints(days: list[int]) -> list[tuple[date, date]]:
    """一串不一样的日子从小到大两个两个配成一段：互不重叠。"""
    ordered = sorted(days)
    return [(ZERO + timedelta(days=first), ZERO + timedelta(days=last)) for first, last in zip(ordered[::2], ordered[1::2])]


some_days = st.lists(st.integers(0, 400), min_size=2, max_size=10, unique=True).filter(lambda days: len(days) % 2 == 0)


@given(days=some_days, order=st.randoms(use_true_random=False))
@example(days=[0, 14, 61, 80], order=None)
def test_stints_come_out_whole_in_any_telling_order(days: list[int], order) -> None:  # noqa: ANN001
    whole = cut_into_stints(days)
    said = whole[::-1]
    if order is not None:
        order.shuffle(said)
    assert walked([told(number, *stint, said=number) for number, stint in enumerate(said)]) == [
        (first.isoformat(), last.isoformat()) for first, last in whole]


@given(days=some_days, order=st.randoms(use_true_random=False), again=st.data())
def test_saying_a_stint_again_changes_nothing(days: list[int], order, again: st.DataObject) -> None:  # noqa: ANN001
    """几段说全了以后，又说了一遍其中一段（整段、里面的几天、只说“从那天起”）：归那一段，哪一段的日子都不变。"""
    whole = cut_into_stints(days)
    said = list(whole)
    order.shuffle(said)
    claims = [told(number, *stint, said=number) for number, stint in enumerate(said)]
    before = walked(claims)
    first, last = again.draw(st.sampled_from(whole))
    inside = again.draw(st.integers(0, (last - first).days))
    start = first + timedelta(days=inside)
    end = again.draw(st.sampled_from([None, last]))
    assume(end is None or start <= end)
    assert walked([*claims, told(99, start, end, said=99)]) == before


@given(days=some_days, order=st.randoms(use_true_random=False), hidden=st.data())
@example(days=[0, 29, 61, 90], order=None, hidden=None)
def test_stints_known_only_by_their_last_day_stay_apart_too(days: list[int], order, hidden) -> None:  # noqa: ANN001
    """有几段只说了哪天结束（“11 月 30 日转走了”），别的两头都说了，换着先后说：补说的更早的一段不归进去，两段的日子都在（H3.23 复核）。"""
    whole = cut_into_stints(days)
    vague = {len(whole) - 1} if hidden is None else hidden.draw(st.sets(st.integers(0, len(whole) - 1)))
    said = [(None if number in vague else first, last) for number, (first, last) in enumerate(whole)]
    expected = sorted(((first.isoformat() if first else None, last.isoformat()) for first, last in said), key=str)
    if order is not None:
        order.shuffle(said)
    else:
        said.reverse()
    assert walked([told(number, first, last, said=number) for number, (first, last) in enumerate(said)]) == expected


def test_a_stint_said_to_be_on_that_day_tells_an_earlier_one_apart() -> None:
    """没写哪天开始的一段，说那句话的那天它在：11 月 1 日说在海港、11 月 30 日转走了；补说的“9 月 1 日到 30 日”是另一段，“9 月 1 日到
    11 月 15 日”盖着 11 月 1 日，还是这一段（改它的日子）。"""
    there, gone = view("a", "2026-11-01"), view("b", "2026-12-01", "ended", end="2026-11-30")
    assert walked([there, gone, view("c", "2026-12-02", "ended", start="2026-09-01", end="2026-09-30")]) == [
        ("2026-09-01", "2026-09-30"), (None, "2026-11-30")]
    assert walked([there, gone, view("c", "2026-12-02", "ended", start="2026-09-01", end="2026-11-15")]) == [("2026-09-01", "2026-11-15")]


def test_an_end_known_only_to_the_month_is_not_split_within_it() -> None:
    """只说了“11 月转走了”，又说“9 月 1 日到 11 月 15 日放过”：都在 11 月里，分不出是两段，还归一段。“到 10 月 31 日”的是更早的一段。"""
    gone = view("a", "2026-12-01", "ended", end="2026-11", precision="month")
    assert walked([gone, view("b", "2026-12-02", "ended", start="2026-09-01", end="2026-11-15")]) == [("2026-09-01", "2026-11-15")]
    assert walked([gone, view("b", "2026-12-02", "ended", start="2026-09-01", end="2026-10-31")]) == [
        ("2026-09-01", "2026-10-31"), (None, "2026-11")]


def test_a_vague_earlier_stint_is_its_own() -> None:
    """只写到月的也一样：9 月那一段的最后一天早于 11 月那一段的头一天，是另一段；碰到一起的（9 月到 11 月）还归那一段。"""
    later = view("a", "2026-12-01", "ended", start="2026-11", end="2026-11", precision="month")
    earlier = view("b", "2026-12-02", "ended", start="2026-09", end="2026-09", precision="month")
    touching = view("c", "2026-12-03", "ended", start="2026-09", end="2026-11", precision="month")
    assert walked([later, earlier]) == [("2026-09", "2026-09"), ("2026-11", "2026-11")]
    assert walked([later, touching]) == [("2026-09", "2026-11")]


def test_an_earlier_stint_is_no_soft_change() -> None:
    """软变化的候选（主人没明说，先判）：补说的是更早的一段，改不到现在这一段，不用挡。"""
    current = view("a", "2026-11-26", start="2026-11-25")
    later = view("b", "2026-11-27", "ended", start="2026-11-01", end="2026-11-20")
    earlier = view("c", "2026-11-28", "ended", start="2026-09-01", end="2026-09-15")
    segments = relation_timeline({"": [current, later, earlier]}, candidates={"c"})
    assert [(one.held, one.closed) for one in segments] == [(False, False), (False, True), (False, True)]


def test_a_stint_told_again_from_an_earlier_day_reaches_back_to_it() -> None:
    """又说了一遍、开始写得更早的，那一段从更早那天算起；后面再认“是不是更早的一段”也照更早那天，不多出重叠的一段。"""
    stint = view("a", "2026-11-21", "ended", start="2026-11-01", end="2026-11-20")
    again = view("b", "2026-11-22", start="2026-10-20")
    overlapping = view("c", "2026-11-23", "ended", start="2026-10-18", end="2026-10-25")
    assert len(relation_timeline({"": [stint, again, overlapping]})) == 1
    assert len(relation_timeline({"": [stint, replace(again, state="ended", valid_to="2026-11-20"), overlapping]})) == 1


def test_a_mention_prefers_the_stint_whose_days_are_known() -> None:
    """从某天起的一句，对得上两段：一段写了开始、一段没写。归写了开始的那一段；没写的那一段和它重不重叠看不出来。"""
    known = view("a", "2026-11-09", "ended", start="2026-10-31", end="2026-11-08")
    unknown = view("b", "2026-11-14", "ended", end="2026-11-05")
    mention = view("c", "2026-11-18", start="2026-10-29")
    segments = relation_timeline({"": [known, unknown, mention]})
    assert [[claim.claim_id for claim in one.members] for one in segments] == [["a", "c"], ["b"]]


def test_an_earlier_stint_does_not_end_the_one_open_now() -> None:
    """11 月那一段结束了，后来又说放回去了（没写哪天起），再补说 9 月那一段：现在这一段是 11 月以后的，不能被 9 月的结束结束掉。"""
    later = view("a", "2026-11-22", "ended", start="2026-11-01", end="2026-11-20")
    back = view("b", "2026-11-24")
    earlier = view("c", "2026-11-28", "ended", start="2026-09-01", end="2026-09-15")
    for candidates in (set(), {"c"}):  # 软变化的候选也一样：改不到现在这一段，不挡
        segments = relation_timeline({"": [later, back, earlier]}, candidates=candidates)
        assert [([claim.claim_id for claim in one.members], one.closed, one.held) for one in segments] == [
            (["a"], True, False), (["b"], False, False), (["c"], True, False)]


def test_the_owner_correcting_the_days_of_a_stint_is_not_another_stint() -> None:
    """主人说“不对，是 9 月 1 日到 15 日”：改的是记着的那一段的日子，不是补说更早的一段。"""
    wrong = view("a", "2026-11-22", "ended", start="2026-11-01", end="2026-11-20")
    fixed = replace(view("b", "2026-11-25", "ended", start="2026-09-01", end="2026-09-15"), correction="S-b")
    assert walked([wrong, fixed]) == [("2026-09-01", "2026-09-15")]


def test_two_stints_meeting_on_one_day_are_one() -> None:
    """一段的最后一天就是另一段的头一天：挨着的，照又说了一遍算一段（和以前一样）；差一天就是两段。"""
    later = view("a", "2026-11-22", "ended", start="2026-11-01", end="2026-11-20")
    assert len(walked([later, view("b", "2026-11-25", "ended", start="2026-10-20", end="2026-11-01")])) == 1
    assert len(walked([later, view("b", "2026-11-25", "ended", start="2026-10-20", end="2026-10-31")])) == 2
