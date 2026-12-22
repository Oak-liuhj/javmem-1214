"""规35（属性测试）：数据多一倍，活最多多一倍多一点；问一样东西，不随账本里不相干的数据变多而变慢。

量的是 SQLite 干了多少活（进度回调数 VM 的步数，跟机器忙不忙没关系），不是秒数。
- 写账：同一个样子的包，收一份写一回、收两份写一回（第二份是同样的话、晚几天、换个东西的名字），两份的活不超过一份的 2.6 倍；
- 查询：账本里只有那几包时问一回，再塞进一倍、两倍不相干的包（别的东西、别的日子）以后问同样的话，活不超过原来的 1.6 倍（问的那几样
  的条数没变）。

钉的老毛病：体检 bug 清单规35 那 23 条（整张表反复扫、随账本里无关数据增长、平方级回溯这一类）。管的代码：pipeline/write.py、
query/、raw/search.py 的那几句 SQL 和索引。
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, desk, sqlite_steps, tier


def shaped(days: list[int], name: str, lines: int) -> list[Packet]:
    """几天的包，每包几句“某某的尾款是……”“某某……到了”，东西的名字是 name。"""
    return [Packet(day, tuple(Line(30 + number, OWNER, f"{name}的尾款是 {6173 + number * 7 + day} 元。") for number in range(lines)))
            for day in days]


def write_steps(here: Desk, packets: list[Packet]) -> int:
    here.deliver(packets)
    here.must("extract", "--library", "prod", "--fake")
    with sqlite_steps(every=100) as count:
        here.must("write", "--library", "prod", "--fake", "--fake-embeddings")
    return count[0]


@tier(ci=4)
@given(days=st.integers(2, 4), lines=st.integers(2, 6))
def test_twice_the_data_is_at_most_a_bit_more_than_twice_the_work(template: Path, days: int, lines: int) -> None:
    one_shape = shaped(list(range(2, 2 + days)), "K9 货柜", lines)
    two_shapes = one_shape + shaped(list(range(12, 12 + days)), "Ostra 订单", lines)
    with desk(template) as here:
        once = write_steps(here, one_shape)
    with desk(template) as here:
        twice = write_steps(here, two_shapes)
    event(f"一份 {once} 回、两份 {twice} 回")
    assert twice <= 2.6 * once + 5, f"数据多一倍，写账的活多了 {twice / max(once, 1):.1f} 倍（{once} → {twice}）"


QUESTIONS = [("raw_search", {"query": "K9 货柜"}), ("memory_search", {"query": "K9 货柜"}), ("entity_card", {"entity": "K9 货柜"}),
             ("timeline", {"entity": "K9 货柜", "time_from": "2031-03-01T00:00:00+08:00"})]


def query_steps(here: Desk) -> int:
    with sqlite_steps(every=100) as count:
        for tool, arguments in QUESTIONS:
            here.query(tool, arguments)
    return count[0]


@tier(ci=4)
@given(lines=st.integers(2, 5), extra=st.sampled_from((1, 2)))
def test_asking_about_one_thing_does_not_slow_down_with_unrelated_data(template: Path, lines: int, extra: int) -> None:
    asked = shaped([2, 3], "K9 货柜", lines)
    with desk(template) as here:
        here.deliver(asked)
        here.write()
        small = query_steps(here)
        noise = [packet for round_ in range(extra) for packet in shaped([5 + round_ * 4, 6 + round_ * 4, 7 + round_ * 4, 8 + round_ * 4],
                                                                         f"Vardo 船期{round_}", lines * 3)]
        here.deliver(noise)
        here.write()
        big = query_steps(here)
    event(f"不相干的多了 {extra} 份：{small} → {big} 回")
    assert big <= 1.6 * small + 5, f"塞进不相干的包以后，问同样的话活多了 {big / max(small, 1):.1f} 倍（{small} → {big}）"
