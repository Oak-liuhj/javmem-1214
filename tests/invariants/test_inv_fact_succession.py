"""隐式不变量第 6 块：事实的新旧（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

判新旧是一个纯函数（下面 import 的 succession，在 pipeline/merge.py；减肥搬家了只改 import 那一行）。规矩（它的说明、
D204、D322、写账下笔记）：
- 一组事实换个先后传进去，谁替代谁、和谁冲突都一样；
- 冻结的不被替代；替代它的是组里别的一条，替代的时刻是那一条在它最后一次被说之后说的一句（不是“又念了一遍”的那种）；
- 顺着“被谁替代”走不绕圈；组里至少一条现行；
- 冲突：同一对只记一次；原值没被替代，是冻结的或者有主人原话的；冲突的那一条不是冻结的，在原值之后说过；
- 没有冻结、主人原话、外部内容时，和照定义写的笨办法一样：一条事实最后一次被说之后，同组别的值第一次被说的那一句替代它；
  “之后”：不在同一分钟的比分钟，同一分钟的只有同一个包里的两条消息照小节、行号分得出（第 10 行在第 9 行后面）；
- 外部内容不替代主人原话（D204）：别的值全是外部内容说的，主人说过的那条一直现行，它最后一次被说以后外部说的每个值都进冲突。

怎么证：小范围里全走。每条事实在时刻 1、2、3 的任意几个说过，每句是主人、外部、别人说的，冻没冻（一条事实 126 种）。
平时 2 条事实（1.6 万组），深的那一档 3 条（200 万组，几分钟）。另走一组“同一分钟”的：2 条事实，同一分钟里的几句放在
同一个包的第 9、10 行或者别的包、不知道哪一条，加上“Bot 又念了一遍”（echo）、主人点过“两边都留”（kept、beside）。
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Sequence

from inv_scope import FULL

from javmem.domain.extraction.merge import GroupFact, Statement, said_key, succession  # 判新旧那一个纯函数

KINDS = ("owner", "external", "other")


def said(t: int, kind: str, place: tuple[str, int, int] | None = None, *, echo: bool = False) -> Statement:
    return Statement(t, f"2031-03-07T10:{t:02d}", place, owner=kind == "owner", external=kind == "external", echo=echo)


def variants(fact_id: str, times: Sequence[int] = (1, 2, 3)) -> list[GroupFact]:
    """一条事实的所有样子：在 times 里的任意几个时刻说过（至少一个），每句主人、外部、别人，冻没冻。"""
    found = []
    for marks in itertools.product((None, *KINDS), repeat=len(times)):
        spoken = tuple(said(t, kind) for t, kind in zip(times, marks) if kind is not None)
        if spoken:
            found.extend(GroupFact(fact_id, spoken, frozen) for frozen in (False, True))
    return found


def after(one: Statement, other: Statement) -> bool:
    """照规矩写的“one 在 other 之后说”：不在同一分钟的比分钟；同一分钟的，只有同一个包里的两条消息照小节、行号分得出。"""
    if one.epoch != other.epoch:
        return one.epoch > other.epoch
    return one.place is not None and other.place is not None and one.place[0] == other.place[0] and one.place[1:] > other.place[1:]


def latest(fact: GroupFact) -> list[Statement]:
    last = max(one.epoch for one in fact.statements)
    return [one for one in fact.statements if one.epoch == last]


def by_definition(facts: Sequence[GroupFact]) -> dict[str, tuple[str, str]]:
    """笨办法：每条事实，从头一句一句看（照说的先后，分不出的照写法、再照事实编号），第一句是别的值、又在它最后那几句之后
    说的，就是它被替代的那一句。不二分、不缓存，就是定义。"""
    spoken = sorted(((one, fact.fact_id) for fact in facts for one in fact.statements), key=lambda item: (said_key(item[0]), item[1]))
    found: dict[str, tuple[str, str]] = {}
    for fact in facts:
        for one, other in spoken:
            if other != fact.fact_id and all(after(one, mine) for mine in latest(fact)):
                found[fact.fact_id] = (other, one.at)
                break
    return found


def plain(facts: Sequence[GroupFact]) -> bool:
    return all(not fact.frozen and fact.kept is None and not fact.beside
               and not any(one.owner or one.external or one.echo for one in fact.statements) for fact in facts)


def problems(facts: list[GroupFact], *, orders: int = 2) -> list[str]:
    """这一组破了哪几条（一条只报一次）。"""
    found: list[str] = []
    result = succession(facts)
    by = {fact.fact_id: fact for fact in facts}
    for order in (facts[::-1], facts[1:] + facts[:1])[: orders]:
        other = succession(order)
        if other.superseded != result.superseded or sorted(other.conflicts) != sorted(result.conflicts):
            found.append("换个先后结果不一样")
    for old, (new, moment) in result.superseded.items():
        if by[old].frozen:
            found.append("冻结的被替代了")
        if new == old or new not in by:
            found.append("替代它的不是组里别的一条")
        elif not any(one.at == moment and not one.echo and all(after(one, mine) for mine in latest(by[old]))
                     for one in by[new].statements):
            found.append("替代的那一刻不是新的那条在它最后一次被说之后说的一句")
    for start in by:
        seen: set[str] = set()
        current = start
        while current in result.superseded:
            if current in seen:
                found.append("替代绕成了圈")
                break
            seen.add(current)
            current = result.superseded[current][0]
    if not set(by) - set(result.superseded):
        found.append("一条现行的都没有")
    if len(result.conflicts) != len(set(result.conflicts)):
        found.append("同一对冲突记了两回")
    for first, second in result.conflicts:
        if first in result.superseded:
            found.append("冲突的原值已经被替代")
        if not (by[first].frozen or by[first].kept is not None or any(one.owner for one in by[first].statements)):
            found.append("冲突的原值既没冻结、也没有主人原话")
        if by[second].frozen:
            found.append("冲突的那一条是冻结的")
        if not any(after(one, mine) for one in by[second].statements for mine in by[first].statements):
            found.append("冲突的那一条没在原值之后说过")
    if plain(facts) and (result.superseded != by_definition(facts) or result.conflicts):
        found.append("没有冻结、主人原话、外部内容时，和照定义的笨办法不一样")
    for fact in facts:
        others = [one for one in facts if one.fact_id != fact.fact_id]
        if fact.frozen or fact.kept is not None or not any(one.owner for one in fact.statements) or not others:
            continue
        if all(not one.frozen and not one.beside and all(s.external and not s.echo for s in one.statements) for one in others):
            if fact.fact_id in result.superseded:
                found.append("外部内容替代了主人原话")
            later = {one.fact_id for one in others if any(s.epoch > max(m.epoch for m in fact.statements) for s in one.statements)}
            if not later <= {second for first, second in result.conflicts if first == fact.fact_id}:
                found.append("主人原话之后外部说的别的值没进冲突")
    return sorted(set(found))


def walk(groups: itertools.product | list, *, orders: int = 2) -> tuple[int, Counter[str], dict[str, list[GroupFact]]]:
    count = 0
    broken: Counter[str] = Counter()
    first: dict[str, list[GroupFact]] = {}
    for group in groups:
        count += 1
        for label in problems(list(group), orders=orders):
            broken[label] += 1
            first.setdefault(label, list(group))
    return count, broken, first


def test_two_facts_every_way() -> None:
    """2 条事实，每条 126 种样子，全排（15,876 组）。"""
    count, broken, first = walk(itertools.product(variants("FA"), variants("FB")))
    assert count == 126 * 126
    assert not broken, f"{dict(broken)}；头一个：{ {label: group for label, group in first.items()} }"


def test_three_facts_every_way() -> None:
    """3 条事实：深的那一档全排（126³ = 200 万组，只比倒过来那一种先后）；平时只走在时刻 1、3 说过的（30³ = 2.7 万组）。"""
    if FULL:
        groups = itertools.product(variants("FA"), variants("FB"), variants("FC"))
        expect = 126 ** 3
        orders = 1
    else:
        few = [fact for fact in variants("FA", (1, 3)) if len(fact.statements) <= 2]
        groups = itertools.product(few, [GroupFact("FB", f.statements, f.frozen) for f in few],
                                   [GroupFact("FC", f.statements, f.frozen) for f in few])
        expect = len(few) ** 3
        orders = 2
    count, broken, first = walk(groups, orders=orders)
    assert count == expect
    assert not broken, f"{dict(broken)}；头一个：{ {label: group for label, group in first.items()} }"


# ---------- 同一分钟、又念了一遍、两边都留 ----------

PLACES = (None, ("p", 1, 9), ("p", 1, 10), ("p", 2, 1), ("q", 1, 9)) if FULL else (None, ("p", 1, 9), ("p", 1, 10), ("q", 1, 9))


def minute_variants(fact_id: str) -> list[GroupFact]:
    """在第 1、2 分钟说过；第 2 分钟那一句可能在包 p 的第 9 行、第 10 行、第二小节，包 q，或者不知道哪一条；
    每句主人、外部、别人，Bot 又念的（echo，只给别人说的），冻没冻。"""
    found = []
    for first, second in itertools.product((None, *KINDS), repeat=2):
        for place in PLACES if second else (None,):
            for echo in (False, True) if second == "other" else (False,):
                spoken = tuple(one for one in (said(1, first) if first else None,
                                               said(2, second, place, echo=echo) if second else None) if one)
                if spoken:
                    found.extend(GroupFact(fact_id, spoken, frozen) for frozen in (False, True))
    return found


def test_same_minute_echo_and_kept() -> None:
    """2 条事实，“同一分钟”的样子全排；再给每组加上“主人在第 1、2 分钟点过两边都留”的几种（kept、beside）。"""
    plain_groups = list(itertools.product(minute_variants("FA"), minute_variants("FB")))
    count, broken, first = walk(plain_groups)
    assert count == len(minute_variants("FA")) ** 2
    assert not broken, f"{dict(broken)}；头一个：{ {label: group for label, group in first.items()} }"
    kept_groups = []
    for a, b in plain_groups if FULL else plain_groups[::15]:
        for moment in (1, 2):
            kept_groups.append([GroupFact(a.fact_id, a.statements, a.frozen, moment, frozenset({b.fact_id})),
                                GroupFact(b.fact_id, b.statements, b.frozen, moment, frozenset({a.fact_id}))])
            kept_groups.append([GroupFact(a.fact_id, a.statements, a.frozen, moment), b])
    count, broken, first = walk(kept_groups)
    assert not broken, f"{dict(broken)}；头一个：{ {label: group for label, group in first.items()} }"


def test_line_ten_comes_after_line_nine() -> None:
    """钉一个点名的例子（体检 A2）：同一分钟、同一个包，第 9 行说 A、第 10 行说 B，A 被 B 替代，反过来不行。"""
    a = GroupFact("FA", (said(5, "other", ("p", 1, 9)),), False)
    b = GroupFact("FB", (said(5, "other", ("p", 1, 10)),), False)
    assert succession([a, b]).superseded == {"FA": ("FB", "2031-03-07T10:05")}
    assert succession([b, a]).superseded == {"FA": ("FB", "2031-03-07T10:05")}
