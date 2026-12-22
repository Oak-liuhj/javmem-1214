"""隐式不变量第 7 块：关系的时间段（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

走一遍是一个纯函数（下面 import 的 relation_timeline，在 pipeline/merge.py；减肥搬家了只改 import 那一行）。账本上每一段
的几列照写账那边算（pipeline/write.py 的 _refresh_family：summarize_segment，被顶掉的在顶掉那天结束），这里的 rows() 照抄
那几行。规矩（merge.py 走一遍那一大段说明、写账下笔记）：
- 同一时间一个的组里，没结束、不在等主人定的，最多一段（两段都冻结着的例外）；
- 每处说法正好在一段里，不丢、不重；顶掉的关系不绕圈；
- 一段的结束不早于开始；同一条关系的两段时间不重叠；
- 说法换个先后列（几条关系谁先、一条关系的几处说法谁先），结果一样；
- 最后说的那一处是“在、没写日子”的，现行的就是它说的那一家；
- 冻结着、没结束的那一段，不被别人的话顶掉、结束。

怎么证：小范围里全走。一组两条关系（A、B，同一时间一个），几处说法分别在第 10、20、30 天说，每处说的是 A 或 B、生效或
已结束或暂停、开始和结束日子各取 没写 / 第 5、15、25、35 天（结束不早于开始；已结束的日子不晚于说话那天）。平时两处说法
全排、三处说法缩小日子全排；深的那一档三处全排，再加“后两处是同一句话里说的”和冻结。上面这些都是 Bot 说的。
谁说的另走：Bot、主人、外部内容、主人在纠正，平时两处说法缩小日子，深的那一档两处全排再配冻哪几处、三处缩小日子（外部内容说的
现不现行、问不问主人是 D204 那一套，反例在体检 A9、B15 里，这里只看段本身站不站得住）。

倒着的两种（INV-7-1 说好以后才开始、没到那天就换了；INV-7-2 说好的到期日以后又说从更晚的一天开始，合成了一段）D342 修了，走的时候
一种都不许有；日子最后写成什么样，下面点名的几条钉着，从包到查询的那一半在 tests/test_relations_stints.py。

说好的日子反复改：一条关系，三处都在说的日子以前说（都是说好的），最后一处也可以是过了以后说它哪天就结束了，全排（深的那一档四处、
五处）：分成的几段不重叠（没写开始的当从头算，没写结束的当一直在），不倒着，现行的最多一段。两条关系的另走：同一天最多在一家。
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

import pytest
from inv_scope import FULL

from javmem.domain.extraction.merge import (  # 走一遍那一个纯函数
    RelationClaimView,
    date_bounds,
    relation_timeline,
    summarize_segment,
)

D0 = date(2031, 3, 1)
SAID = (10, 20, 30)


def day(n: int) -> str:
    return (D0 + timedelta(days=n)).isoformat()


@dataclass(frozen=True)
class Spoken:
    """一处说法的样子：说的是哪一条关系、什么状态、开始结束日子（第几天，None 是没写）。"""

    identity: str
    state: str
    start: int | None
    end: int | None


def options(days: Sequence[int | None], states: Sequence[str] = ("active", "ended", "paused"),
            identities: Sequence[str] = ("A", "B")) -> list[Spoken]:
    found = []
    for identity, state, start, end in itertools.product(identities, states, days, days):
        if start is not None and end is not None and end < start:
            continue  # 一处说法自己不倒着（L3、L4 这样给）
        found.append(Spoken(identity, state, start, end))
    return found


def sane(one: Spoken, said: int) -> bool:
    """说得通：说已结束的，写的日子都不晚于说话那天。"""
    return one.state != "ended" or all(value is None or value <= said for value in (one.start, one.end))


def claim(number: int, one: Spoken, said: int, sentence: str) -> RelationClaimView:
    moment = f"{day(said)}T10:00:00+08:00"
    epoch = (D0 + timedelta(days=said)).toordinal() * 86400
    return RelationClaimView(
        claim_id=f"c{number}", state=one.state,
        valid_from=day(one.start) if one.start is not None else None,
        valid_from_precision="day" if one.start is not None else "unknown", valid_from_basis=None,
        valid_to=day(one.end) if one.end is not None else None,
        valid_to_precision="day" if one.end is not None else "unknown", valid_to_basis=None,
        status="verified", speaker="desk-bot", speaker_role="bot", attributed_to=None,
        said_from=moment, said_from_epoch=epoch, said_to=moment, said_to_epoch=epoch,
        anchor=sentence, said_day=D0 + timedelta(days=said), sentences=(sentence,),
        paused_at=day(said) if one.state == "paused" else None,
        paused_at_precision="day" if one.state == "paused" else "unknown")


WHO: dict[str, dict[str, object]] = {  # 谁说的
    "Bot": {},
    "主人": {"speaker": "我", "speaker_role": "owner", "owner": True},
    "外部": {"speaker": "货代", "speaker_role": "external", "external": True},
    "纠正": {"speaker": "我", "speaker_role": "owner", "owner": True, "correction": "P#1.9.1"},
}


def group(spoken: Sequence[Spoken], *, same_sentence: bool = False, who: Sequence[str] = (),
          days: Sequence[int] = SAID) -> dict[str, list[RelationClaimView]]:
    """几处说法放进一组：第 k 处在 days[k] 那天说、句子编号各不一样；same_sentence 的，最后两处是同一句话里说的。who 是每一处谁说的，
    没给的都是 Bot。"""
    members: dict[str, list[RelationClaimView]] = {}
    for number, one in enumerate(spoken):
        index = number - 1 if same_sentence and number == len(spoken) - 1 else number
        told = claim(number, one, days[index], f"P#1.{index + 1}.1")
        members.setdefault(one.identity, []).append(replace(told, **WHO[who[number]]) if who else told)  # type: ignore[arg-type]
    return members


@dataclass(frozen=True)
class Row:
    identity: str
    claims: tuple[str, ...]
    state: str
    valid_from: str | None
    valid_to: str | None
    superseded_by: int | None
    pending: str | None
    frozen: bool


def rows(segments: Sequence) -> list[Row]:
    """每一段写进账本的那几列，照 write.py 的 _refresh_family：被顶掉的（cut）在那天结束，状态是已结束。"""
    found = []
    for segment in segments:
        cut = segment.cut[0] if segment.cut else None
        summary = summarize_segment(segment.members, cut)
        state, valid_to = summary.state, summary.valid_to
        if segment.cut is not None:
            state, valid_to = "ended", segment.cut[0]
        found.append(Row(segment.identity, tuple(sorted(c.claim_id for c in segment.members if not c.pseudo)), state,
                         summary.valid_from, valid_to, segment.superseded_by, segment.pending, segment.frozen))
    return found


def canonical(found: Iterable[Row]) -> list[tuple[object, ...]]:
    """比结果用：不看段的下标（顶掉谁换成被顶掉的那一段的说法）。"""
    listed = list(found)
    return sorted((row.identity, row.claims, row.state, row.valid_from, row.valid_to,
                   listed[row.superseded_by].claims if row.superseded_by is not None else None, row.pending, row.frozen)
                  for row in listed)


def run(members: Mapping[str, Sequence[RelationClaimView]], frozen: frozenset[str] = frozenset()) -> list[Row]:
    guarded = {claim.claim_id for claims in members.values() for claim in claims if claim.claim_id in frozen and claim.state != "ended"}
    return rows(relation_timeline(members, one_at_a_time=True, frozen_claims=frozen, guarded_claims=guarded))


def problems(spoken: Sequence[Spoken], *, same_sentence: bool = False, frozen: frozenset[str] = frozenset(),
             who: Sequence[str] = ()) -> list[str]:
    members = group(spoken, same_sentence=same_sentence, who=who)
    found_rows = run(members, frozen)
    found: list[str] = []
    every = sorted(f"c{number}" for number in range(len(spoken)))
    if sorted(c for row in found_rows for c in row.claims) != every:
        found.append("说法丢了或者重了")
    for start, row in enumerate(found_rows):
        seen = {start}
        current = row.superseded_by
        while current is not None:
            if current in seen:
                found.append("顶掉的绕成了圈")
                break
            seen.add(current)
            current = found_rows[current].superseded_by
    current_rows = [row for row in found_rows if row.state != "ended" and row.pending is None]
    if len(current_rows) > 1 and not all(row.frozen for row in current_rows):
        found.append("同一时间一个的组里现行的不止一段")
    for row in found_rows:
        begin, finish = date_bounds(row.valid_from), date_bounds(row.valid_to)
        if begin and finish and finish[1] < begin[0]:
            found.append("一段的结束早于开始")
    for one, other in itertools.combinations(found_rows, 2):
        if one.identity != other.identity:
            continue
        spans = [(date_bounds(row.valid_from), date_bounds(row.valid_to)) for row in (one, other)]
        if all(begin and finish for begin, finish in spans):
            (a_from, a_to), (b_from, b_to) = ((begin[0], finish[1]) for begin, finish in spans)
            if a_from < b_to and b_from < a_to:
                found.append(OVERLAP)
    for listed in (dict(reversed(list(members.items()))), {key: list(reversed(value)) for key, value in members.items()}):
        if canonical(run(listed, frozen)) != canonical(found_rows):
            found.append("说法换个先后列，结果不一样")
            break
    last = spoken[-1]
    if (not frozen and not same_sentence and not who and last.state == "active" and last.start is None and last.end is None
            and [row.identity for row in current_rows] != [last.identity]):
        found.append("最后说“在、没写日子”的，现行的不是它")
    for row in found_rows:
        if row.frozen and set(row.claims) & frozen and row.state == "ended" and not any(
                spoken[int(c[1:])].state == "ended" or spoken[int(c[1:])].end is not None for c in row.claims if c in frozen):
            found.append("冻结着、没结束的被别人结束了")
    return sorted(set(found))


def walk(cases: Iterable[tuple[Sequence[Spoken], dict[str, object]]]) -> tuple[int, Counter[str], dict[str, object]]:
    count = 0
    broken: Counter[str] = Counter()
    first: dict[str, object] = {}
    for spoken, extra in cases:
        count += 1
        for label in problems(spoken, **extra):
            broken[label] += 1
            first.setdefault(label, (spoken, extra))
    return count, broken, first


DAYS = (None, 5, 15, 25, 35)
OVERLAP = "同一条关系的两段时间重叠"
KNOWN = {  # 已经知道会破的，单独钉在最下面的预期失败里，这里先不算（找到的反例写在《隐式不变量-找到的反例》）
    OVERLAP: "INV-7-3",  # 三处说法才碰得上，平时那一档走不到
}


def cases(size: int, days: Sequence[int | None], states: Sequence[str], *, same_sentence: bool = False,
          frozen: bool = False) -> Iterable[tuple[Sequence[Spoken], dict[str, object]]]:
    choices = [[one for one in options(days, states) if sane(one, SAID[index if not (same_sentence and index == size - 1) else index - 1])]
               for index in range(size)]
    choices[0] = [one for one in choices[0] if one.identity == "A"]  # 两条关系对调是一样的：第一处固定说 A
    for spoken in itertools.product(*choices):
        if same_sentence and spoken[-1].identity == spoken[-2].identity:
            continue
        if frozen:
            for chosen in itertools.chain.from_iterable(itertools.combinations(range(size), n) for n in (1, 2)):
                yield spoken, {"frozen": frozenset(f"c{number}" for number in chosen)}
        else:
            yield spoken, {"same_sentence": same_sentence}


def labels(broken: Counter[str]) -> Counter[str]:
    return Counter({label: n for label, n in broken.items() if label not in KNOWN})


def spoken_by(size: int, days: Sequence[int | None], states: Sequence[str], *, frozen: bool = False,
              speakers: Sequence[str] = tuple(WHO)) -> Iterable[tuple[Sequence[Spoken], dict[str, object]]]:
    """几处说法全排，再配上谁说的、冻哪几处（frozen）。"""
    chosen = [frozenset(f"c{number}" for number in some) for n in range(size + 1 if frozen else 1)
              for some in itertools.combinations(range(size), n)]
    for spoken, _ in cases(size, days, states):
        for who in itertools.product(speakers, repeat=size):
            for some in chosen:
                yield spoken, {"who": who, "frozen": some}


@pytest.mark.parametrize("size, days, states, same", [
    (2, DAYS, ("active", "ended", "paused"), False),
    (3, (None, 25), ("active", "ended"), False),
    (3, (None, 15, 25), ("active", "ended"), True),
] if not FULL else [
    (2, DAYS, ("active", "ended", "paused"), False),
    (3, DAYS, ("active", "ended", "paused"), False),
    (3, DAYS, ("active", "ended", "paused"), True),
])
def test_every_way_of_saying_it(size: int, days: Sequence[int | None], states: Sequence[str], same: bool) -> None:
    count, broken, first = walk(cases(size, days, states, same_sentence=same))
    assert count > 0
    bad = labels(broken)
    assert not bad, f"{count} 组里：{dict(bad)}；头一个：{ {label: first[label] for label in bad} }"


def test_frozen_ones_are_not_pushed_out() -> None:
    """冻结一到两处说法（冻结着、没结束的那几行），全排：冻结着的不被别人结束；别的规矩照旧。"""
    size, days = (3, DAYS) if FULL else (2, (None, 15, 25))
    count, broken, first = walk(cases(size, days, ("active", "ended"), frozen=True))
    assert count > 0
    bad = labels(broken)
    assert not bad, f"{count} 组里：{dict(bad)}；头一个：{ {label: first[label] for label in bad} }"


@pytest.mark.parametrize("size, days, states, frozen, speakers", [
    (2, (None, 15, 25), ("active", "ended"), False, tuple(WHO)),
] if not FULL else [
    (2, DAYS, ("active", "ended", "paused"), True, tuple(WHO)),
    (3, (None, 15, 25, 35), ("active", "ended"), False, ("Bot", "主人", "外部")),
])
def test_whoever_says_it(size: int, days: Sequence[int | None], states: Sequence[str], frozen: bool, speakers: Sequence[str]) -> None:
    """谁说的都配一遍：段还是站得住（不倒着、说法不丢、不绕圈、现行的最多一段、换个先后列一样、冻结着的不被别人结束）。"""
    count, broken, first = walk(spoken_by(size, days, states, frozen=frozen, speakers=speakers))
    assert count > 0
    bad = labels(broken)
    assert not bad, f"{count} 组里：{dict(bad)}；头一个：{ {label: first[label] for label in bad} }"


# ---------- 说好的日子反复改（D342） ----------


def overlapping(found: Sequence[Row]) -> list[str]:
    """同一条关系的几段里，倒着的、重叠的（没写开始的当从头算，没写结束的当一直在）、现行不止一段的。"""
    wrong = ["倒着" for row in found if row.valid_from and row.valid_to and row.valid_to < row.valid_from]
    wrong += ["重叠" for one, other in itertools.combinations(found, 2) if one.identity == other.identity
              and max(one.valid_from or "", other.valid_from or "") < min(one.valid_to or "9", other.valid_to or "9")]
    return wrong + (["现行两段"] if sum(row.state != "ended" for row in found) > 1 else [])


@pytest.mark.parametrize("size", [3, 4, 5] if FULL else [3])
def test_plans_about_one_place_never_overlap(size: int) -> None:
    """先说到 15 号、又说 25 号起、再改成到 18 号，来回改几遍：几段都接得上，不重叠。以前每说一回到哪天就另起一段（三处里 34 组重叠）。"""
    days = (None, 15, 25, 35)
    plans = options(days, ("active",), ("A",))
    last = plans + [one for one in options(days, ("ended",), ("A",)) if one.end is not None]
    count, bad = 0, []
    for spoken in itertools.product(*[plans] * (size - 1), last):
        count += 1
        when = (*range(1, size), 40 if spoken[-1].state == "ended" else size)
        found = run(group(spoken, days=when))
        bad += [(spoken, found)] if overlapping(found) else []
    assert count > 3000 and not bad, f"{count} 组里 {len(bad)} 组；头一个：{bad[0]}"


@pytest.mark.parametrize("size", [3, 4] if FULL else [3])
def test_plans_about_one_place_never_overlap_whoever_says_them(size: int) -> None:
    """上一条都是 Bot 说的，这里主人、Bot、来信随便配：哪天都不答两遍（没写开始的，从最早说它那天算，查询就这么算）。来信说第 22 天起，主人说到
    第 12 天，又说到第 22 天以后、或者过了第 12 天还在：来信那个日子不算了，以前两段都从来信那天算起（三处里 45 组重叠）。"""
    plans = [Spoken("A", "active", start, end) for start, end in ((None, None), (None, 12), (None, 22), (12, None), (12, 22), (22, None))]
    mixed = [who for who in itertools.product(("Bot", "主人", "外部"), repeat=size) if "外部" in who and len(set(who)) > 1]
    count, bad = 0, []
    for when in (tuple(range(1, size + 1)), (5, 8, 14, 16)[:size], (8, 14, 16, 24)[:size]):
        for spoken in itertools.product(plans, repeat=size):
            if any(one.end is not None and one.end <= said for one, said in zip(spoken, when)):
                continue  # 到期日已经过了的，是说它结束了
            for who in mixed:
                count += 1
                found = [replace(row, valid_from=row.valid_from or day(min(when[int(one[1:])] for one in row.claims)))
                         for row in run(group(spoken, who=who, days=when)) if row.pending is None and (row.state != "ended" or row.valid_to)]
                bad += [(spoken, who, when, found)] if overlapping(found) else []
    assert count > 9000 and not bad, f"{count} 组里 {len(bad)} 组；头一个：{bad[0]}"


def both_places(spoken: Sequence[Spoken], when: Sequence[int]) -> bool:
    """有没有哪天两家都在：没写开始的从最早一句说它那天算起，结束了不知道哪天的算到最后一句；没开始过的、等主人定的不算。"""
    def number(text: str) -> int:
        return (date.fromisoformat(text) - D0).days

    spans = []
    for row in run(group(spoken, days=when)):
        said = [when[int(one[1:])] for one in row.claims]
        start = number(row.valid_from) if row.valid_from else min(said)
        stop = number(row.valid_to) if row.valid_to else max(said) if row.state == "ended" else 999
        if row.pending is None and not (row.state == "ended" and row.valid_from and stop < start):
            spans.append((row.identity, start, stop))
    return any(one[0] != other[0] and max(one[1], other[1]) < min(one[2], other[2]) for one, other in itertools.combinations(spans, 2))


@pytest.mark.parametrize("size", [3, 4] if FULL else [3])
def test_plans_about_two_places_never_share_a_day(size: int) -> None:
    """都是提前说的几处，说来说去在两家：同一天最多在一家。先说到 15 号、又说 25 号起，没到 15 号就换了一家的，前一段只到换的那天（以前照旧写到
    15 号，三处里 144 组同一天在两家）。"""
    plans = options((None, 15, 25, 35), ("active",))
    count, bad = 0, []
    for spoken in itertools.product([one for one in plans if one.identity == "A"], *[plans] * (size - 1)):
        count += 1
        bad += [spoken] if both_places(spoken, range(1, size + 1)) else []
    assert count > 5000 and not bad, f"{count} 组里 {len(bad)} 组；头一个：{bad[0]}"


# ---------- 说好的日子和后来说的对不上（INV-7-1、INV-7-2，D342）：账上写成什么样 ----------

A_FROM_25, A_TO_15, A_FROM_35, A_TO_25 = (
    Spoken("A", "active", 25, None), Spoken("A", "active", None, 15), Spoken("A", "active", 35, None), Spoken("A", "active", None, 25))
A_NOW, B_NOW = Spoken("A", "active", None, None), Spoken("B", "active", None, None)


def told(*spoken: Spoken, who: Sequence[str] = (), frozen: frozenset[str] = frozenset(), days: Sequence[int] = SAID) -> list[tuple[object, ...]]:
    """每一段：哪一条、开始、结束（第几天）、状态、被哪一段替代、待不待确认。"""
    def number(text: str | None) -> int | None:
        return (date.fromisoformat(text) - D0).days if text else None

    return [(row.identity, number(row.valid_from), number(row.valid_to), row.state, row.superseded_by, row.pending)
            for row in run(group(spoken, who=who, days=days), frozen)]


def test_a_plan_changed_before_its_day_has_no_end() -> None:
    """第 10 天说 A 第 25 天开始，第 20 天说 B：A 开始照原话写，哪天结束的空着。就是那天（第 20 天）、到了那天以后才换的，照旧写换的那天。"""
    assert told(A_FROM_25, B_NOW) == [("A", 25, None, "ended", 1, None), ("B", None, None, "active", None, None)]
    for start in (20, 15):
        assert told(Spoken("A", "active", start, None), B_NOW) == [
            ("A", start, 20, "ended", 1, None), ("B", None, None, "active", None, None)]


def test_a_later_start_after_the_agreed_end_opens_another_stint() -> None:
    """第 10 天说 A 到第 15 天，第 20 天说 A 第 25 天开始：两段。没到期就说了的（到第 25 天、第 35 天开始）、先说后一段的，一样。"""
    assert told(A_TO_15, A_FROM_25) == [("A", None, 15, "ended", None, None), ("A", 25, None, "active", None, None)]
    assert told(A_TO_25, A_FROM_35) == [("A", None, 25, "ended", None, None), ("A", 35, None, "active", None, None)]
    assert told(A_FROM_35, A_TO_25) == [("A", 35, None, "active", None, None), ("A", None, 25, "ended", None, None)]
    # 后来换成了 B：B 顶掉的是后一段，前一段还是到第 15 天，跟 B 没关系
    assert told(A_TO_15, A_FROM_25, B_NOW) == [
        ("A", None, 15, "ended", None, None), ("A", 25, 30, "ended", 2, None), ("B", None, None, "active", None, None)]


def test_changing_the_agreed_end_changes_the_stint_it_is_about() -> None:
    """分成几段以后又说到哪天：改的是开始不晚于那天、开始得最晚的那一段，后一段不动。"""
    plan = [Spoken("A", "active", 5, 10), Spoken("A", "active", 15, 25), Spoken("A", "active", 35, None)]
    soon = (1, 2, 3, 4)
    for end, spans in ((8, [(5, 8), (15, 25), (35, None)]), (12, [(5, 12), (15, 25), (35, None)]), (20, [(5, 10), (15, 20), (35, None)]),
                       (30, [(5, 10), (15, 30), (35, None)]), (4, [(None, 4), (5, 10), (15, 25), (35, None)])):
        found = told(*plan, Spoken("A", "active", None, end), days=soon)
        assert sorted(((start, stop) for _, start, stop, *_ in found), key=lambda span: span[0] or 0) == spans, end
    # 两头都写了的，也归那一段；写的那天碰着后一段开始了的，不拿它改
    assert told(A_TO_15, A_FROM_25, Spoken("A", "active", 5, 18), days=soon)[0][1:3] == (5, 18)
    assert told(A_TO_15, A_FROM_25, Spoken("A", "active", 5, 30), days=soon)[0][1:3] == (5, 15)
    # 其实第 8 天就结束了：改它；结束了以后又说到第 18 天的，是又回来了，另起一段；中间换过别家的也是
    gone = told(A_TO_15, A_FROM_25, Spoken("A", "ended", None, 8), Spoken("A", "active", None, 18), days=(1, 2, 9, 12))
    assert sorted(row[1:3] for row in gone if row[1] is None) == [(None, 8), (None, 18)]
    back = told(A_TO_15, B_NOW, A_FROM_25, Spoken("A", "active", None, 18), days=(1, 3, 4, 5))
    assert [row[1:3] for row in back if row[0] == "A"] == [(None, 3), (25, None), (None, 18)]


def test_a_settled_stint_is_not_changed_by_a_plan() -> None:
    """冻结着的、主人纠正掉的那一段，后来说的日子不改它：自己一段。"""
    to_18 = Spoken("A", "active", None, 18)
    found = told(Spoken("A", "ended", None, 5), A_FROM_25, to_18, frozen=frozenset({"c0"}), days=(10, 11, 12))
    assert ("A", None, 5, "ended", None, None) in found and len(found) == 3
    found = told(A_TO_15, A_FROM_25, to_18, frozen=frozenset({"c0", "c1"}), days=(1, 2, 3))  # 两段都冻结着
    assert sorted(row[1:3] for row in found if row[1] is None) == [(None, 15), (None, 18)] and len(found) == 3
    found = told(A_TO_15, A_FROM_25, Spoken("A", "ended", None, 9), to_18, who=("主人", "主人", "纠正", "Bot"), days=(1, 2, 10, 12))  # 分段以后纠正的
    assert sorted(row[1:3] for row in found if row[1] is None) == [(None, 9), (None, 18)] and len(found) == 3
    found = told(A_TO_15, Spoken("A", "ended", None, 9), A_FROM_25, to_18, who=("主人", "纠正", "主人", "Bot"), days=(8, 10, 11, 12))
    assert ("A", None, 9, "ended", None, None) in found and len(found) == 3


def test_the_last_agreed_end_counts() -> None:
    """先说到第 15 天，又说到第 35 天（延了），再说第 25 天开始：照后说的那个到期日看，还是一段。"""
    assert told(A_TO_15, Spoken("A", "active", None, 35), A_FROM_25) == [("A", 25, 35, "active", None, None)]


def test_questions_about_the_finished_stint_are_dropped() -> None:
    """主人说 A 到第 25 天；来信说 A 先停了，等他定；他又说 A 第 35 天开始：头一段照他说的到第 25 天为止，停没停不用问了。"""
    found = told(A_TO_25, Spoken("A", "paused", None, None), A_FROM_35, who=("主人", "外部", "主人"))
    assert found == [("A", None, 25, "ended", None, None), ("A", None, None, "ended", 0, None), ("A", 35, None, "active", None, None)]


def test_the_owner_correcting_the_day_changes_that_stint() -> None:
    """主人在纠正的（“不对，是 25 号起”）不分两段，改的是那一段的日子：听后说的，到第 15 天的那个不要了。"""
    assert told(A_TO_15, A_FROM_25, who=("主人", "纠正")) == [("A", 25, None, "active", None, None)]


def test_outside_dates_give_way() -> None:
    """外部内容写的日子跟别人说的对不上，不要它（三处是全走时撞出来的）；都是外部内容写的，听后说的。"""
    assert told(A_NOW, A_FROM_35, B_NOW, who=("Bot", "外部", "主人"))[0] == ("A", None, 30, "ended", 1, None)
    assert told(A_NOW, Spoken("B", "active", None, 25), Spoken("B", "active", 35, None), who=("主人", "外部", "Bot"))[1] == (
        "B", 35, None, "active", None, None)
    assert told(Spoken("A", "ended", None, None), A_TO_25, A_FROM_35, who=("主人", "外部", "外部"))[1] == (
        "A", 35, None, "active", None, "frozen_conflict")
    assert told(A_TO_15, A_FROM_25, who=("主人", "外部")) == [("A", None, 15, "active", None, None)]  # 主人说过的那一段一个字不动
    assert told(A_TO_15, A_FROM_25, who=("Bot", "外部"), frozen=frozenset({"c0"})) == [("A", None, 15, "active", None, None)]  # 冻结着的也是
    # 主人说过的一段，来信写的到期日不拿来分段，跟他后来写的开始对不上，不要它
    assert told(A_NOW, A_TO_25, A_FROM_35, who=("主人", "外部", "主人")) == [("A", 35, None, "active", None, None)]


def test_a_frozen_stint_is_not_ended_by_others() -> None:
    """冻结着的“到第 15 天”，后来说第 25 天开始：冻结的不动，后说的自己一段，等主人定。两处都冻结着、到期日是别人写的（全走时撞出来
    的）：不拿别人写的日子结束它，照旧接在一起，日子听后说的。"""
    assert told(A_TO_15, A_FROM_25, frozen=frozenset({"c0"})) == [
        ("A", None, 15, "active", None, None), ("A", 25, None, "active", None, "frozen_conflict")]
    assert told(A_NOW, A_TO_25, A_FROM_35, frozen=frozenset({"c0", "c2"})) == [("A", 35, None, "active", None, None)]
    # 后一段冻结着，说换了 B 的要等主人定：定以前，没冻结的前一段也照旧到第 15 天
    assert told(A_TO_15, A_FROM_25, B_NOW, frozen=frozenset({"c1"}), days=(1, 2, 3)) == [
        ("A", None, 15, "ended", None, None), ("A", 25, None, "active", None, None), ("B", None, None, "active", None, "frozen_conflict")]


def test_the_running_stint_stops_when_something_changes() -> None:
    """第 1 天说 A 到第 15 天，第 2 天说 A 第 25 天起；没到第 15 天就变了的几种。"""
    to_15, soon = A_TO_15, (1, 2, 3)
    assert told(to_15, A_FROM_25, B_NOW, days=soon) == [
        ("A", None, 3, "ended", 2, None), ("A", 25, None, "ended", 2, None), ("B", None, None, "active", None, None)]
    # B 第 3 天起（写了的）：25 号那一段照旧，B 到那天为止；A 第 5 到 15 天的还没开始，B 只到第 5 天
    assert told(to_15, A_FROM_25, Spoken("B", "active", 3, None), days=soon) == [
        ("A", None, 3, "ended", 2, None), ("A", 25, None, "active", None, None), ("B", 3, 25, "ended", 1, None)]
    assert told(Spoken("A", "active", 5, 15), A_FROM_25, Spoken("B", "active", 3, None), days=soon) == [
        ("A", 5, 15, "ended", None, None), ("A", 25, None, "active", None, None), ("B", 3, 5, "ended", 0, None)]
    # 说它结束了：没写哪天、写了哪天的；后一段照旧
    assert told(to_15, A_FROM_25, Spoken("A", "ended", None, None), days=(1, 2, 12)) == [
        ("A", None, None, "ended", None, None), ("A", 25, None, "active", None, None)]
    assert told(to_15, A_FROM_25, Spoken("A", "ended", None, 12), days=(1, 2, 13)) == [
        ("A", None, 12, "ended", None, None), ("A", 25, None, "active", None, None)]
    # B 先说第 25 天起、A 就写到第 25 天，又说 B 现在就在、到第 15 天：A 只到现在，隔着几段也一样；A 说好的一段改早了开始，给 B 让位的也跟着
    assert told(A_NOW, Spoken("B", "active", 25, 25), Spoken("B", "active", 35, None), Spoken("B", "active", None, 15), days=(1, 2, 3, 4))[0] == (
        "A", None, 4, "ended", 3, None)
    assert told(Spoken("A", "active", 25, None), Spoken("B", "active", 35, None), Spoken("B", "active", None, 25), Spoken("A", "active", 15, 35),
                days=(1, 2, 3, 4))[2] == ("B", None, 15, "ended", 0, None)
    # 过了说好的那天才说 B 从第 3 天起：A 一样只到第 3 天
    assert told(Spoken("A", "active", None, 5), Spoken("A", "active", 15, None), Spoken("B", "active", 3, None), days=(2, 10, 12))[0] == (
        "A", None, 3, "ended", 2, None)
    # A 第 1 到 10 天早完了，第 11 天说 B 到第 15 天；后来又提一句“A 第 3 天起”，说的是老的那一段，B 不动
    assert told(Spoken("A", "ended", 1, 10), Spoken("B", "active", None, 15), Spoken("B", "active", 25, None), Spoken("A", "active", 3, None),
                days=(10, 11, 12, 13))[1] == ("B", None, 15, "ended", None, None)
    # 过了第 15 天才说的，跟前一段没关系：结束的是后一段
    assert told(to_15, A_FROM_25, Spoken("A", "ended", None, None), days=(1, 2, 26))[0] == ("A", None, 15, "ended", None, None)


def test_letters_are_asked_about_while_the_owner_s_stint_runs() -> None:
    """主人说 A 到第 15 天，Bot 说 A 第 25 天起：没到第 15 天，来信说在 B、说 A 结束了，都等主人定；过了第 15 天，来信说的照常算。来信说过
    在 B、还在等他定的：他自己又说了后一段就不用问了，Bot 说的照旧问。"""
    his, ended = ("主人", "Bot", "外部"), Spoken("A", "ended", None, None)
    assert told(A_TO_15, A_FROM_25, B_NOW, who=his, days=(1, 2, 3))[2] == ("B", None, None, "active", None, "frozen_conflict")
    assert told(A_TO_15, A_FROM_25, Spoken("B", "active", 3, None), who=his, days=(1, 2, 3))[2] == ("B", 3, None, "active", None, "frozen_conflict")
    assert told(A_TO_15, A_FROM_25, ended, who=his, days=(1, 2, 3))[2] == ("A", None, None, "ended", None, "frozen_conflict")
    assert told(A_TO_15, A_FROM_25, B_NOW, who=his, days=(1, 2, 20))[2] == ("B", None, None, "active", None, None)
    assert told(A_TO_15, Spoken("B", "active", 3, None), A_FROM_25, who=("主人", "外部", "Bot"), days=(1, 3, 4))[1][5] == "frozen_conflict"
    assert told(A_TO_15, B_NOW, A_FROM_25, who=("主人", "外部", "主人"), days=(1, 2, 3))[1] == ("B", None, None, "ended", 2, None)
    # 来信说第 5 天就结束了：日子改不了他说过的；他再说“第 3 天起”，还是前一段
    assert told(A_TO_15, A_FROM_25, Spoken("A", "ended", None, 5), Spoken("A", "active", 3, None), who=("主人", "主人", "外部", "主人"),
                days=(1, 2, 6, 7)) == [("A", 3, 15, "ended", None, None), ("A", 25, None, "active", None, None)]
    # 过了他说的那天，来信说第 3 天起就在 B 了：他说的 A 到第 5 天还是到第 5 天
    assert told(Spoken("A", "active", None, 5), Spoken("A", "active", 15, None), Spoken("B", "active", 3, None), who=his, days=(2, 10, 12))[0] == (
        "A", None, 5, "ended", None, None)
    # 来信写的那几天，主人说的是在别家：日子不算，不多出一段
    assert told(A_NOW, Spoken("B", "active", 25, None), Spoken("B", "active", None, 15), who=("主人", "Bot", "外部"), days=(1, 2, 3)) == [
        ("A", None, 25, "ended", 1, None), ("B", 25, None, "active", None, None)]
    # 后一段只有来信说过、还没到：主人说的“在 A”是前一段
    assert told(A_TO_15, A_FROM_25, A_NOW, who=("Bot", "外部", "主人"), days=(1, 2, 3)) == [
        ("A", None, 15, "ended", None, None), ("A", 25, None, "active", None, None)]


def test_a_start_only_a_letter_gave_is_dropped_when_the_owner_says_otherwise() -> None:
    """来信说 A 第 25 天起，主人说到第 15 天，分成两段；他又说到第 28 天、先停一下：那个日子不算了，合回一段。"""
    letter, until_28 = ("外部", "主人", "主人"), Spoken("A", "active", None, 28)
    assert told(A_FROM_25, A_TO_15, until_28, who=letter, days=(1, 2, 3)) == [("A", None, 28, "active", None, None)]
    assert told(A_FROM_25, A_TO_15, until_28, who=letter, days=(1, 2, 20)) == [("A", None, 28, "active", None, None)]
    assert told(A_FROM_25, A_TO_15, Spoken("A", "paused", None, None), who=letter, days=(1, 2, 3)) == [("A", None, 15, "paused", None, None)]
    # Bot 说第 16 到 20 天去 B，还没到：他说到第 28 天都在 A，去 B 的安排就没了，不算中间到过
    assert told(A_FROM_25, A_TO_15, Spoken("B", "active", 16, 20), until_28, who=("外部", "主人", "Bot", "主人"), days=(1, 2, 3, 4)) == [
        ("A", None, 28, "active", None, None), ("B", 16, None, "ended", 0, None)]
    # 早先还有一段的，合的是挨着的那一段
    assert told(Spoken("A", "active", 4, 6), A_FROM_25, Spoken("A", "active", 10, 15), until_28, who=("Bot", "外部", "Bot", "主人"), days=(1, 2, 3, 4)) == [
        ("A", 4, 6, "ended", None, None), ("A", 10, 28, "active", None, None)]
    # 原来让着前一段的那一家，改指到合好的这一段
    assert told(Spoken("B", "active", None, 20), A_FROM_25, A_TO_15, until_28, who=("Bot", *letter), days=(1, 2, 3, 4)) == [
        ("B", None, 3, "ended", 1, None), ("A", None, 28, "active", None, None)]


def test_the_owner_saying_it_is_there_after_the_agreed_day_opens_another_stint() -> None:
    """来信说 A 第 25 天起，主人说到第 15 天。过了第 15 天他又说在 A、说到第 28 天，中间去过 B：是又说在了，照旧两段，第 15 天以后问得出来。来信那一处归
    前一段；留在后一段，查询会从来信那天（第 1 天）算起，第 15 天以前答两遍。"""
    for last, who, days in ((A_NOW, ("外部", "主人", "主人"), (1, 2, 20)), (Spoken("A", "paused", None, None), ("外部", "主人", "主人"), (1, 2, 20))):
        found = run(group([A_FROM_25, A_TO_15, last], who=who, days=days))
        assert [(row.valid_from, row.valid_to, row.state, row.claims) for row in found] == [
            (None, day(15), "ended", ("c0", "c1")), (None, None, last.state, ("c2",))]
    # 到第 15 天也是来信说的，一样：来信写的到期日压不住他说的“在 A”
    assert told(A_FROM_25, A_TO_15, A_NOW, who=("外部", "外部", "主人"), days=(1, 2, 20)) == [
        ("A", None, 15, "ended", None, None), ("A", None, None, "active", None, None)]
    found = run(group([A_FROM_25, A_TO_15, Spoken("B", "active", 16, None), Spoken("A", "active", None, 28)], who=("外部", "主人", "Bot", "主人"),
                      days=(1, 2, 3, 20)))
    assert [(row.identity, row.valid_to, row.claims) for row in found] == [
        ("A", day(15), ("c0", "c1")), ("B", day(20), ("c2",)), ("A", day(28), ("c3",))]
    # 再说第 15 到 25 天在 A：碰着后一段了（第 20 天就说在了），前一段不跟着改到第 25 天
    assert told(A_FROM_25, A_TO_15, A_NOW, Spoken("A", "active", 15, 25), who=("外部", "主人", "主人", "Bot"), days=(1, 2, 20, 21)) == [
        ("A", 15, 15, "ended", None, None), ("A", None, None, "active", None, None)]



def test_the_owner_saying_it_is_still_there_after_the_due_day_is_not_capped_by_it() -> None:
    """INV-7-4 那一种（12-16 补，主会话交接“说好到 12 号、14 号亲口说还在”）：来信说 A 到第 12 天，主人第 14 天亲口说在 A（没写日子）。原来
    还是一段、写着到第 12 天，查第 12 天以后哪天都答不出。他亲口说的没有第二种读法：是又说在了，前一段到说好的那天为止，另起一段，过了的
    到期日不算（和 rejoin 里“合起来也早到头了”的一样）。Bot、来信照旧表念一遍的分不出是延了还是早到期了，不动；那天还没过的不动。"""
    to_12, now = Spoken("A", "active", None, 12), Spoken("A", "active", None, None)
    for first in ("外部", "主人", "Bot"):
        assert told(to_12, now, who=(first, "主人"), days=(2, 14)) == [
            ("A", None, 12, "ended", None, None), ("A", None, None, "active", None, None)], first
    for second in ("Bot", "外部"):  # 照旧表念一遍的：分不出，不动
        assert told(to_12, now, who=("外部", second), days=(2, 14)) == [("A", None, 12, "active", None, None)], second
    assert told(to_12, now, who=("外部", "主人"), days=(2, 11)) == [("A", None, 12, "active", None, None)]  # 还没到那天
    assert told(to_12, now, who=("外部", "主人"), days=(2, 12)) == [("A", None, 12, "active", None, None)]  # 正好那天，也还没过
    # 分了以后又有人照旧表念一遍“12 号结束”（第六任 12-19 审阅）：说的是到 12 号为止的前一段，归它；原来结束的是主人第 14 天说起的后一段，
    # 多出一段说法是 14、16 号、结束却写 12 号的坏段
    ended_12 = Spoken("A", "ended", None, 12)
    for third in ("Bot", "主人", "外部"):
        assert told(to_12, now, ended_12, who=("外部", "主人", third), days=(2, 14, 16)) == [
            ("A", None, 12, "ended", None, None), ("A", None, None, "active", None, None)], third
        found = run(group([to_12, now, ended_12], who=("外部", "主人", third), days=(2, 14, 16)))
        assert [row.claims for row in found] == [("c0", "c2"), ("c1",)], third
    # 上面那一条只管主人过了日子又说在、另起的那一段（没写开始的）。D342 那种“到 15 号”“17 号起”的后一段写了开始：主人第 19 天说在、第 21 天
    # 说“18 号结束”，结束的是后一段（17 到 18），不挂到到 15 号的前一段上（第六任 12-19 二审）。Bot、外部说也照原来的办
    plan = (Spoken("A", "active", None, 15), Spoken("A", "active", 17, None), now, Spoken("A", "ended", None, 18))
    for last, expected in (("主人", [("A", None, 15, "ended", None, None), ("A", 17, 18, "ended", None, None)]),
                           ("Bot", [("A", None, 15, "ended", None, None), ("A", 17, 18, "ended", None, None)]),
                           ("外部", [("A", None, 15, "ended", None, None), ("A", 17, None, "active", None, None),
                                     ("A", None, 18, "ended", None, "frozen_conflict")])):
        assert told(*plan, who=("Bot", "Bot", "主人", last), days=(1, 2, 19, 21)) == expected, last
    # 这一段里已经有 Bot 写的“22 号起”（说好的那天以后的开始）：另一种说不清的，照原来的办，不分（深档随机串找到的：分了以后前一段从 22 号
    # 起、到 12 号止，倒着）
    planned = (to_12, Spoken("A", "active", None, 22), Spoken("A", "active", 22, None), now)
    assert told(*planned, who=("Bot", "外部", "Bot", "主人"), days=(5, 8, 14, 16)) == [("A", 22, None, "active", None, None)]

def test_each_statement_goes_with_the_stint_it_is_about() -> None:
    """拆成两段的时候，每一处归它说的那一段；前一段只有来信说过的，主人写明两头的照样归它，不多出一段。"""
    # 来信说的第 19 天，是前一段的；Bot 说的第 28 天，是后一段的
    assert told(Spoken("A", "active", 28, None), Spoken("A", "active", 19, None), Spoken("A", "active", None, 21), who=("Bot", "外部", "主人"),
                days=(2, 3, 11)) == [("A", 28, None, "active", None, None), ("A", None, 21, "ended", None, None)]
    # 原来在 B：主人第 11 天说在 A，B 就到第 11 天，不到来信说的第 19 天
    assert told(B_NOW, Spoken("A", "active", 28, None), Spoken("A", "active", 19, None), Spoken("A", "active", None, 21),
                who=("Bot", "Bot", "外部", "主人"), days=(1, 2, 3, 11))[0] == ("B", None, 11, "ended", 2, None)
    # Bot 早说过在 A：说的是前一段。第 5 天换了 B，来信说的后一段没开始过，不写成到第 5 天
    assert told(A_NOW, A_FROM_25, A_TO_15, B_NOW, who=("Bot", "外部", "Bot", "主人"), days=(1, 2, 3, 5)) == [
        ("A", None, 5, "ended", 2, None), ("A", 25, None, "ended", 2, None), ("B", None, None, "active", None, None)]
    # 说过“现在就在 B”那天（第 3 天）起就在 B 了，A 只到那天，不到后来说“到第 15 天”的第 4 天
    assert told(A_NOW, Spoken("B", "active", 25, None), B_NOW, Spoken("B", "active", None, 15), days=(1, 2, 3, 4)) == [
        ("A", None, 3, "ended", 2, None), ("B", 25, None, "active", None, None), ("B", None, 15, "ended", None, None)]
    # 来信说到第 25 天，Bot 说的第 25 天起当时接得上；主人也说第 25 天起，拿 Bot 说的第 15 天比，是后一段
    assert told(A_TO_15, Spoken("A", "active", None, 25), A_FROM_25, A_FROM_25, who=("Bot", "外部", "Bot", "主人"), days=(1, 2, 3, 4)) == [
        ("A", None, 15, "ended", None, None), ("A", 25, None, "active", None, None)]
    # 没写哪天开始的照到期日分：到第 15 天的是前一段，到第 30 天的是后一段
    assert told(A_TO_15, Spoken("A", "active", None, 30), A_FROM_25, A_TO_15, days=(1, 2, 3, 4)) == [
        ("A", None, 15, "ended", None, None), ("A", 25, 30, "active", None, None)]
    assert told(Spoken("A", "active", 15, None), A_FROM_25, A_TO_15, A_TO_15, who=("外部", "Bot", "Bot", "主人"), days=(1, 2, 3, 4)) == [
        ("A", None, 15, "ended", None, None), ("A", 25, None, "active", None, None)]
    assert told(Spoken("A", "active", None, 20), A_FROM_25, Spoken("A", "active", 18, 20), who=("外部", "外部", "主人"), days=(1, 8, 13)) == [
        ("A", 18, 20, "ended", None, None), ("A", 25, None, "active", None, None)]


def test_stints_that_stay_apart() -> None:
    """等主人定的、冻结着的，不合；冻结着的那一段也不拆，说法留在原处。"""
    until_28 = Spoken("A", "active", None, 28)
    views = {"A": [claim(number, one, said, f"P#1.{said}.1") for number, one, said in ((0, A_TO_15, 1), (1, A_FROM_25, 2), (3, until_28, 3))],
             "B": [replace(claim(2, Spoken("B", "active", 25, None), 2, "P#1.2.1"), **WHO["外部"])]}  # type: ignore[arg-type]
    views["A"][1], views["A"][2] = replace(views["A"][1], **WHO["外部"]), replace(views["A"][2], **WHO["主人"])  # type: ignore[arg-type]
    assert [(row.claims, row.pending) for row in run(views)] == [(("c0",), None), (("c1", "c3"), "other"), (("c2",), "other")]
    split = group([A_TO_15, A_FROM_25, until_28], who=("Bot", "外部", "主人"), days=(1, 2, 3))
    for frozen, guarded in (({"c0"}, set()), ({"c1"}, {"c1"})):  # 冻结的是前一段（账上已经结束，不用护着）、是后一段
        found = rows(relation_timeline(split, one_at_a_time=True, frozen_claims=frozen, guarded_claims=guarded))
        assert [row.claims for row in found] == [("c0",), ("c1", "c2")], frozen
    kept = run(group([A_NOW, A_FROM_25, A_TO_15], who=("Bot", "Bot", "主人"), days=(1, 2, 3)), frozenset({"c0", "c1"}))
    assert [(row.claims, row.frozen) for row in kept] == [(("c0", "c1"), True), (("c2",), False)]


def test_saying_the_earlier_stint_is_over_ends_it() -> None:
    """A 第 3 到 15 天、第 25 天起，第 10 天说“第 3 天起的那段已经结束了”：主人说的，前一段就没了（哪天不知道，空着），他再说在 A 是另一段；过了
    第 15 天才说的，还是到第 15 天。来信说的，没到第 15 天先问他。"""
    first, over = Spoken("A", "active", 3, 15), Spoken("A", "ended", 3, None)
    later = ("A", 25, None, "active", None, None)
    assert told(first, A_FROM_25, over, who=("主人",) * 3, days=(1, 2, 10)) == [("A", 3, None, "ended", None, None), later]
    assert told(first, A_FROM_25, over, who=("主人",) * 3, days=(1, 2, 20)) == [("A", 3, 15, "ended", None, None), later]
    assert told(first, A_FROM_25, over, Spoken("A", "active", None, 18), who=("Bot", "外部", "Bot", "Bot"), days=(1, 2, 10, 12)) == [
        ("A", 3, None, "ended", None, None), later, ("A", None, 18, "ended", None, None)]
    for ended in (over, Spoken("A", "ended", 3, 9)):
        assert told(first, A_FROM_25, ended, who=("主人", "主人", "外部"), days=(1, 2, 10)) == [
            ("A", 3, 15, "ended", None, None), later, ("A", 3, ended.end, "ended", None, "frozen_conflict")]
        assert told(first, A_FROM_25, ended, who=("主人", "主人", "外部"), days=(1, 2, 20)) == [("A", 3, 15, "ended", None, None), later]  # 过了就不问


def test_letters_about_now_are_asked_before_the_owner_s_stint_begins() -> None:
    """来信说 A 第 23 天起；主人说好第 13 到 21 天在 A；来信说现在在 B：还没到第 13 天，也先问他。说的是第 5 天起在 B 的是旧事，补到第 13 天。"""
    his = (Spoken("A", "active", 23, None), Spoken("A", "active", 13, 21))
    who, days = ("外部", "主人", "外部"), (3, 10, 11)
    assert told(*his, B_NOW, who=who, days=days)[2] == ("B", None, None, "active", None, "frozen_conflict")
    assert told(*his, Spoken("B", "active", 5, None), who=who, days=days)[2] == ("B", 5, 13, "ended", 1, None)


# ---------- 已经知道会破的（严格的预期失败：修好那天会变红，提醒把标撤掉） ----------


def test_moving_a_planned_start_moves_the_end_of_the_other_place() -> None:
    assert not both_places([A_NOW, Spoken("B", "active", 25, None), Spoken("B", "active", 15, None)], (1, 2, 3))


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-7-7（D342 以前就有，没修）：说在 A，又说第 25 天起在 B，没到那天改了主意，说还在 A：A 成了两段，一段"
                                                                "写到第 25 天，一段现行，都没写哪天开始，中间哪天都答两遍")
def test_staying_after_all_is_still_one_stint() -> None:
    assert [row for row in told(A_NOW, Spoken("B", "active", 25, None), A_NOW, days=(1, 2, 3)) if row[0] == "A"] == [
        ("A", None, None, "active", None, None)]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-7-3（体检记过“万分之二”，没修）：第 10 天说 A 到第 5 天（已经过了，这一段结束），第 20 天说 A 第 15 到 "
                                       "25 天（另起一段），第 30 天说 A 第 5 到 25 天：它的开始不晚于第一段的结束，归了第一段，第一段变成第 5 到 25 天，"
                                       "和第二段重叠。见《隐式不变量-找到的反例》")
def test_two_stretches_of_one_relation_do_not_overlap() -> None:
    found = run(group([Spoken("A", "active", None, 5), Spoken("A", "active", 15, 25), Spoken("A", "active", 5, 25)]))
    spans = [(date_bounds(row.valid_from), date_bounds(row.valid_to)) for row in found if row.identity == "A"]
    closed = [(begin[0], finish[1]) for begin, finish in spans if begin and finish]
    assert not any(a[0] < b[1] and b[0] < a[1] for a, b in itertools.combinations(closed, 2))
