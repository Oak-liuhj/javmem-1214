"""规28（属性测试）：巡检该报的一定报；看过了的、没变的不再报；变了的（新的缺口、补了一半的缺口）又报，而且只报这些。

随机几天的日报包（每包从那天 00:00 管到 23:30）收进来，跑巡检（patrol --json）。对照用笨办法：收到的天排好，前后两包之间没盖住的
就是一处缺口（前一天 23:30 到后一天 00:00；连着两天中间那半个钟头也算，patrol.daily_gaps 不留余量）。
- 报的缺口正好是这些；
- 全标看过了（--ack-kind daily_gap）以后，再巡检一处都不报；
- 再随机收几天（有的落在原来的缺口里，把它补了一半），再巡检：只报新出来的、变了样的缺口，原来看过、没变的不报。

钉的老毛病：体检 bug 清单规28 那 29 条（看过的没变又报、变了不报、没查成的当成好了这一类）。管的代码：patrol.py（daily_gap、看过的记号）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, arrival, desk, tier

GAP = re.compile(r"缺口：(\S+) 到 (\S+)")


def gaps(days: set[int]) -> set[tuple[str, str]]:
    ordered = sorted(days)
    return {(f"2031-03-{one:02d}T23:30:00+08:00", f"2031-03-{two:02d}T00:00:00+08:00") for one, two in zip(ordered, ordered[1:])}


def reported(here: Desk) -> set[tuple[str, str]]:
    here.run("patrol", "--json")
    items = json.loads(here.outputs[-1].split("\n", 1)[1])
    return {GAP.search(item["message"]).groups() for item in items if item.get("kind") == "daily_gap"}


def daily(days: set[int]) -> list[Packet]:
    return [Packet(day, (Line(45, OWNER, arrival("12-03")),)) for day in sorted(days)]


@tier(ci=15)
@given(first=st.sets(st.integers(2, 9), min_size=1, max_size=4), later=st.sets(st.integers(2, 12), min_size=1, max_size=2))
def test_gaps_are_reported_once_and_again_only_when_they_change(template: Path, first: set[int], later: set[int]) -> None:
    later -= first
    with desk(template) as here:
        here.deliver(daily(first))
        assert reported(here) == gaps(first), f"收了 {sorted(first)} 这几天，报的缺口不对\n{here.transcript()}"
        here.must("patrol", "--ack-kind", "daily_gap")
        assert reported(here) == set(), f"都标看过了还报\n{here.transcript()}"
        if later:
            here.deliver(daily(later))
            fresh = gaps(first | later) - gaps(first)
            assert reported(here) == fresh, (f"又收了 {sorted(later)}：该只报新出来、变了样的 {sorted(fresh)}，报的是 {sorted(reported(here))}"
                                             f"\n{here.transcript()}")
