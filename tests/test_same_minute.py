"""同一分钟里先后说的两句（H3.23 A1、A2）：包里的时间只到分钟，同一个包里的几条消息照小节、行号还分得出先后。

A1：事实，后说的替代先说的（以前一分钟算一刻，两个值都现行）。同一条消息里列的几档、两个 Bot 同一分钟说的，照旧并列。
A2：关系、证据，小节、行按数排，不按编号的字排（以前第 10 行排在第 9 行前面，后说的当成先说的）。
话和名字都是编的；后一半随机造一组说法，和照定义一条一条比的笨办法对。
"""

from __future__ import annotations

import re
from contextlib import closing
from dataclasses import replace

import pytest
from helpers import World, build_packet
from hypothesis import example, given
from hypothesis import strategies as st
from test_owner_words import mail_packet
from test_relations_newold import by_bank, moved_extract
from test_relations_write import view
from test_relcheck import BANK, BROKER
from test_write import deliver, facts, l3_fact, ship_extract, write

from javmem.application.governance.review import freeze
from javmem.domain.extraction.merge import (
    GroupFact,
    Statement,
    Succession,
    relation_timeline,
    said_after,
    said_key,
    succession,
)
from javmem.domain.governance.correct import correction_sentence
from javmem.domain.intake.sentences import sentence_order

DAY = "2031-02-01"
TILES = {"key": "e1", "mention": "青柚那批瓷砖", "name": "青柚那批瓷砖", "type": "订单或合同"}


def minutes(*lines: tuple[str, str], day: str = DAY, source: str = "desk-bot", stamp: str = "2330", revision: int = 1) -> str:
    """一包对话：每句 (时分, 说话人：原话)，同一分钟可以有好几句。"""
    body = f"## 原话 · {lines[0][0]}–{lines[-1][0]}\n" + "".join(f"- [{at}] {text}\n" for at, text in lines)
    return build_packet(source=source, stamp=f"{day}_{stamp}", body=body, created_at=f"{day}T23:30:00+08:00",
                        covers_from=f"{day}T00:00:00+08:00", covers_to=f"{day}T23:30:00+08:00", domain="[business]",
                        revision=revision)


def tiles_extract(window) -> dict[str, object]:
    """写着“到港 月-日”的，一个日子一条事实：主体、属性都一样。一条消息里写了几个日子的，就是几条。“可能”的是拿不准。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        for day in re.findall(r"\d\d-\d\d", text) if "到港" in text else ():
            found.append(l3_fact(window, text, f"青柚那批瓷砖到港日期是 {day}", subject="e1", attribute="到港日期", value=day,
                                 certainty="vague" if "可能" in text else "stated"))
    return {"entities": [TILES], "facts": found}


def current(world: World) -> list[str]:
    return sorted(row["value"] for row in world.rows("SELECT value FROM facts WHERE superseded_by IS NULL AND status != 'pending'"))


# ---------- A1：事实 ----------


def test_a_fact_corrected_within_the_minute_is_replaced(world: World) -> None:
    deliver(world, minutes(("10:45", "我：越南那批订单 11-15 出货。"), ("10:45", "我：说错了，越南那批订单 11-20 出货。")))
    conn = write(world, ship_extract)
    old, new = sorted(facts(conn), key=lambda row: row["value"])
    assert (old["superseded_by"], old["superseded_at"]) == (new["fact_id"], f"{DAY}T10:45:00+08:00")
    assert new["superseded_by"] is None
    conn.close()


def test_three_values_in_one_minute_leave_only_the_last(world: World) -> None:
    """第 9、10、11 行：照行号的数排，不照字排。"""
    chatter = [(f"10:{30 + number}", "我：今天没别的。") for number in range(8)]
    deliver(world, minutes(*chatter, ("10:45", "我：青柚那批瓷砖 12-03 到港。"), ("10:45", "我：不对，到港是 12-09。"),
                           ("10:45", "我：又改了，到港 12-11。")))
    write(world, tiles_extract).close()
    assert current(world) == ["12-11"]


def test_values_listed_in_one_message_stay_side_by_side(world: World) -> None:
    deliver(world, minutes(("10:45", "我：青柚那批瓷砖分两柜到港，12-03、12-09。")))
    write(world, tiles_extract).close()
    assert current(world) == ["12-03", "12-09"]


def test_two_bots_in_the_same_minute_stay_side_by_side(world: World) -> None:
    """两个包里的两句，同一分钟分不出谁先谁后：照旧两条都现行，不拿包号、Bot 的名字定。"""
    deliver(world, minutes(("10:45", "我：青柚那批瓷砖 12-03 到港。")), minutes(("10:45", "我：青柚那批瓷砖 12-09 到港。"), stamp="2331"))
    write(world, tiles_extract).close()
    assert current(world) == ["12-03", "12-09"]


def test_a_frozen_value_is_asked_about_within_the_minute(world: World) -> None:
    deliver(world, minutes(("10:45", "我：青柚那批瓷砖 12-03 到港。")))
    write(world, tiles_extract).close()
    freeze(world.settings, "prod", [world.rows("SELECT fact_id FROM facts")[0]["fact_id"]])
    deliver(world, minutes(("10:45", "我：青柚那批瓷砖 12-03 到港。"), ("10:45", "我：青柚那批瓷砖改到 12-09 到港。"), revision=2))
    write(world, tiles_extract).close()
    assert current(world) == ["12-03"]
    assert [row["kind"] for row in world.rows("SELECT kind FROM review_queue WHERE decided_at IS NULL")] == ["frozen_conflict"]


def test_external_content_in_the_same_minute_does_not_replace_the_owner(world: World) -> None:
    """D204 照旧：主人说完，同一分钟 Bot 贴了一段邮件说别的日子，主人的现行，邮件那条等主人定。"""
    deliver(world, minutes(("10:45", "我：青柚那批瓷砖 12-03 到港。"), ("10:45", "desk-bot：[外部:邮件] 青柚那批瓷砖改到 12-09 到港。")))
    write(world, tiles_extract).close()
    assert current(world) == ["12-03"]
    assert [row["value"] for row in world.rows("SELECT value FROM facts WHERE pending_reason = 'frozen_conflict'")] == ["12-09"]


def test_a_tentative_change_in_the_same_minute_still_waits(world: World) -> None:
    """软变化照旧先挡住：同一分钟里紧接着说“可能改到”的，不能因为分得出先后就直接换掉。"""
    deliver(world, minutes(("10:45", "我：青柚那批瓷砖 12-03 到港。"), ("10:45", "我：可能改到 12-09 到港。")))
    write(world, tiles_extract).close()
    assert current(world) == ["12-03"]
    assert [row["pending_reason"] for row in world.rows("SELECT pending_reason FROM facts WHERE value = '12-09'")] == ["soft_change"]


def test_lines_of_one_mail_stay_side_by_side(world: World) -> None:
    """一封邮件一个时间，信里的几行不是先后说的：两个值照旧都现行。"""
    world.drop("inbox/mail-sales-a", mail_packet(DAY, "青柚那批瓷砖 12-03 到港。\n  青柚那批瓷砖 12-09 到港。"))
    world.intake()
    write(world, tiles_extract).close()
    assert current(world) == ["12-03", "12-09"]


# ---------- A2：关系、证据 ----------


def test_the_tenth_line_comes_after_the_ninth(world: World) -> None:
    """同一分钟里第 9 行说在海港银行，第 10 行说在东岸证券了：现在在东岸证券。"""
    chatter = [(f"10:{30 + number}", "我：今天没别的。") for number in range(8)]
    deliver(world, minutes(*chatter, ("10:45", "我：X1 票据在海港银行。"), ("10:45", "我：X1 票据在东岸证券了。")))
    write(world, moved_extract).close()
    found = by_bank(world)
    assert (found["东岸证券"]["state"], found["海港银行"]["state"]) == ("active", "ended")
    assert found["海港银行"]["superseded_by"] == found["东岸证券"]["relation_id"]


def test_the_first_sentence_of_a_claim_is_the_one_said_first(world: World) -> None:
    """一处说法有第 9、10 两行的证据：最早的那一句是第 9 行，说话人照它取。"""
    def extract(window) -> dict[str, object]:
        lines = [line for line in window.targets if "到港" in line.text]
        found = l3_fact(window, lines[0].text.rstrip("。"), "青柚那批瓷砖到港日期是 12-03", subject="e1", attribute="到港日期", value="12-03")
        found["evidence"] = [{"ref": line.ref, "quote": line.text.rstrip("。")} for line in lines]
        return {"entities": [TILES], "facts": [found]}

    chatter = [(f"10:{30 + number}", "我：今天没别的。") for number in range(8)]
    deliver(world, minutes(*chatter, ("10:45", "老周：青柚那批瓷砖 12-03 到港。"), ("10:45", "我：对，到港是 12-03。")))
    write(world, extract).close()
    assert [row["speaker"] for row in world.rows("SELECT speaker FROM facts")] == ["老周"]
    assert [row["sentence_id"].rpartition("#")[2] for row in world.rows("SELECT sentence_id FROM evidence WHERE fact_id IS NOT NULL ORDER BY evidence_id")
            ] == ["1.9.1", "1.10.1"]


def moved_over(window) -> dict[str, object]:
    """“从甲转到乙”抽成两处：甲已结束、在乙；“在甲或者乙”两处都在。"""
    found = moved_extract(window)
    for one in found["relations"]:  # type: ignore[attr-defined]
        if any(f"从{bank['name']}" in one["evidence"][0]["quote"] and one["object"] == bank["key"] for bank in (BANK, BROKER)):
            one["state"] = "已结束"
    return found


@pytest.mark.parametrize(("was", "moved_to"), [("海港银行", "东岸证券"), ("东岸证券", "海港银行")])
@pytest.mark.parametrize("who", ["我", "desk-bot"])
def test_moved_from_one_to_the_other_is_a_move_not_a_question(world: World, who: str, was: str, moved_to: str) -> None:
    """一句话“从甲转到乙”，抽成“甲结束了”“在乙”两处：就是换了。以前哪一处先走照编号的字排，有一半的方向当成“A 或 B”去问主人。"""
    deliver(world, minutes(("10:45", f"我：X1 票据在{was}。")), minutes(("10:45", f"{who}：X1 票据从{was}转到{moved_to}了。"), day="2031-02-03"))
    write(world, moved_over).close()
    found = by_bank(world)
    assert {bank: (row["state"], row["pending_reason"]) for bank, row in found.items()} == {was: ("ended", None), moved_to: ("active", None)}
    assert not world.rows("SELECT 1 FROM review_queue")


@given(named=st.permutations(["c1", "c2", "c3"]), other=st.sampled_from(["active", "paused"]))
def test_which_half_is_numbered_first_does_not_matter(named: list[str], other: str) -> None:
    """同一句话抽成的两处，编号怎么排，走出来都一样；两处都说在的，还是“A 或 B”。"""
    def walk(half: str) -> list[tuple[str, bool, str | None]]:
        members = {"海港": [view(named[0], DAY), replace(view(named[1], "2031-02-03", half), sentences=("S1",), anchor="S1")],
                   "东岸": [replace(view(named[2], "2031-02-03", other), sentences=("S1",), anchor="S1")]}
        return [(one.identity, one.closed, one.pending) for one in relation_timeline(members, one_at_a_time=True)]

    assert walk("ended") == [("海港", True, None), ("东岸", False, None)]
    assert walk("active") == [("海港", False, "other"), ("东岸", False, "other")]


def test_one_sentence_about_one_place_keeps_its_order() -> None:
    """“在海港放过，已经转走了”抽成同一条关系的两处：还是一段、已经结束，说结束的那一处不挪到前头去。"""
    was, gone = (replace(view(name, DAY, kind), sentences=("S1",), anchor="S1") for name, kind in (("c1", "active"), ("c2", "ended")))
    assert [(one.closed, len(one.members)) for one in relation_timeline({"海港": [was, gone]}, one_at_a_time=True)] == [(True, 2)]


def test_a_move_told_about_days_before_the_present_stint_is_still_a_move() -> None:
    """现在在海港（2 月 1 日起）。一句“1 月 10 日从海港转到东岸了”：说海港结束的是以前那一段，可这句话没说“海港或者东岸”：不问 A 或 B，照先后
    换成东岸。"""
    now = view("c1", DAY, start="2031-02-01")
    gone = replace(view("c2", "2031-02-05", "ended", end="2031-01-10"), sentences=("S2",), anchor="S2")
    there = replace(view("c3", "2031-02-05"), sentences=("S2",), anchor="S2")
    segments = relation_timeline({"海港": [now, gone], "东岸": [there]}, one_at_a_time=True)
    assert [(one.identity, one.closed, one.pending) for one in segments] == [("海港", True, None), ("海港", True, None), ("东岸", False, None)]


def maybe_moved(window) -> dict[str, object]:
    """X1 票据放在哪家照写（写着“可能”的，L4 认成软变化）。"""
    return moved_extract(window)


@pytest.mark.parametrize("second", ["10:45", "10:46"])
def test_a_tentative_move_waits_whether_or_not_the_minute_changed(world: World, second: str) -> None:
    """“X1 在海港银行”，紧接着“可能要放到东岸证券”：在不在同一分钟里说的都先放着，不直接换（事实早就这样，H3.23 复核）。"""
    deliver(world, minutes(("10:45", "我：X1 票据在海港银行。"), (second, "我：X1 票据可能要放到东岸证券。")))
    write(world, maybe_moved).close()
    found = by_bank(world)
    assert found["海港银行"]["state"] == "active" and found["海港银行"]["superseded_by"] is None
    assert (found["东岸证券"]["status"], found["东岸证券"]["pending_reason"]) == ("pending", "soft_change")


def test_a_tentative_line_in_the_same_message_or_mail_is_no_change(world: World) -> None:
    """同一封邮件里的两行分不出先后，后一行的“可能”不是在改前一行说的：照旧当成一起说的。"""
    world.drop("inbox/mail-sales-a", mail_packet(DAY, "X1 票据在海港银行。\n  X1 票据可能要放到东岸证券。"))
    world.intake()
    write(world, maybe_moved).close()
    assert {row["pending_reason"] for row in world.rows("SELECT pending_reason FROM relations")} == {None}


def test_the_first_of_two_corrections_is_the_one_on_the_ninth_line(world: World) -> None:
    """一处说法的证据是第 9、10 两行、都带纠正词：记的是先说的第 9 行，不按编号的字排。"""
    chatter = [(f"10:{30 + number}", "我：今天没别的。") for number in range(8)]
    deliver(world, minutes(*chatter, ("10:45", "我：不对，X1 票据不在海港银行。"), ("10:45", "我：不对，是在东岸证券。")))
    with closing(world.ledger()) as conn:
        rows = conn.execute("SELECT sentence_id, revision, said_at_epoch FROM raw_sentences WHERE text LIKE '不对%' ORDER BY seq").fetchall()
        proofs = [{"sentence_id": row["sentence_id"], "revision": row["revision"], "said_epoch": row["said_at_epoch"]} for row in rows]
        assert [str(row["sentence_id"]).rpartition("#")[2].split(".")[1] for row in rows] == ["9", "10"]
        assert correction_sentence(conn, proofs[::-1]) == proofs[0]["sentence_id"]


@given(places_=st.lists(st.tuples(st.integers(1, 120), st.integers(1, 120), st.integers(1, 120)), max_size=8))
def test_sentences_sort_by_number(places_: list[tuple[int, int, int]]) -> None:
    ids = ["P#" + ".".join(map(str, place)) for place in places_]
    assert sorted(ids, key=sentence_order) == ["P#" + ".".join(map(str, place)) for place in sorted(places_)]


relation_claims = st.lists(st.tuples(st.sampled_from(("海港", "东岸", "松岚")), st.sampled_from(("active", "paused", "ended"))), min_size=1, max_size=7)


@given(claims=relation_claims, first=st.integers(1, 12))
@example(claims=[("海港", "active"), ("东岸", "active")], first=9)
def test_a_minute_apart_or_in_the_same_minute_comes_out_the_same(claims: list[tuple[str, str]], first: int) -> None:
    """几句挨着说的话，撞在同一分钟，和一句隔一分钟，走出来的几段一样。"""
    def walk(step: int) -> list[tuple[str, bool, int | None, list[str]]]:
        members: dict[str, list] = {}
        for number, (bank, state) in enumerate(claims):
            moment = 1_000 + step * 60 * number
            members.setdefault(bank, []).append(replace(view(f"c{number}", DAY, state), said_from_epoch=moment, said_to_epoch=moment,
                                                        anchor=f"P#1.{first + number}.1"))
        return [(one.identity, one.closed, one.superseded_by, [claim.claim_id for claim in one.members])
                for one in relation_timeline(members, one_at_a_time=True)]

    assert walk(0) == walk(1)


# ---------- 随机造 ----------

places = st.one_of(st.none(), st.tuples(st.sampled_from("PQ"), st.integers(1, 2), st.integers(8, 11)))
statements = st.builds(Statement, st.integers(0, 3), st.just("t"), places, st.booleans(), st.booleans(), st.booleans())
groups = st.lists(st.tuples(st.lists(statements, min_size=1, max_size=4), st.booleans()), min_size=1, max_size=6).map(
    lambda found: [GroupFact(f"F{number}", tuple(said), frozen and number % 2 == 0) for number, (said, frozen) in enumerate(found)])


def by_definition(members: list[GroupFact]) -> Succession:
    """照 succession 的说明一条一条比，不排序、不二分。"""
    frozen = {one.fact_id for one in members if one.frozen}
    superseded, conflicts = {}, []
    for fact in members:
        others = sorted(((one, other.fact_id) for other in members if other.fact_id != fact.fact_id for one in other.statements),
                        key=lambda item: (*said_key(item[0]), item[1]))

        def since(spoken: list[Statement]) -> list[tuple[Statement, str]]:
            return [item for item in others if all(said_after(item[0], mine) for mine in spoken)]

        def outside(item: tuple[Statement, str]) -> bool:
            return item[0].external and item[1] not in frozen

        def last(spoken: list[Statement]) -> list[Statement]:
            return [one for one in spoken if one.epoch == max(mine.epoch for mine in spoken)]

        later = since(list(fact.statements))
        own = [one for one in fact.statements if one.owner]
        guarded = bool(own) and all(outside(item) for item in since(last(own)) if item not in later)
        # 护着的：他最后说、外部自己又说回来以后，外部说的那几句等着问（Bot、同事又念一遍的不算，echo 的也不算外部改口）
        again = [*own, *(one for one in fact.statements if one.external and not one.echo)]
        waiting = {item[1] for item in since(last(again)) if item not in later} if guarded else set()
        if fact.frozen:
            conflicts += [(fact.fact_id, other) for other in sorted({other for _, other in later} | waiting) if other not in frozen]
            continue
        counted = [item for item in later if not (guarded and outside(item)) and not item[0].echo]
        if counted:
            superseded[fact.fact_id] = (counted[0][1], counted[0][0].at)
        else:
            conflicts += [(fact.fact_id, other) for other in sorted(waiting | {other for item, other in later if guarded and outside((item, other))})]
    asked: dict[str, set[str]] = {}  # 等着问的那一条，不算被它等着的那一条又念一遍替代：接着往后看
    for old, new in conflicts:
        asked.setdefault(new, set()).add(old)
    for fact in members:
        if superseded.get(fact.fact_id, ("", ""))[0] not in asked.get(fact.fact_id, ()):
            continue
        rest = sorted(((one, other.fact_id) for other in members if other.fact_id != fact.fact_id for one in other.statements
                       if other.fact_id not in asked[fact.fact_id] and not one.echo and all(said_after(one, mine) for mine in fact.statements)),
                      key=lambda item: (*said_key(item[0]), item[1]))
        if rest:
            superseded[fact.fact_id] = (rest[0][1], rest[0][0].at)
        else:
            del superseded[fact.fact_id]
    return Succession(superseded, conflicts)


@given(members=groups)
@example(members=[GroupFact("F0", (Statement(1, "t", ("P", 1, 9)),), False), GroupFact("F1", (Statement(1, "t", ("P", 1, 10)),), False)])
@example(members=[GroupFact("F0", (Statement(1, "t", ("P", 1, 9)),), False), GroupFact("F1", (Statement(1, "t", ("Q", 1, 10)),), False)])
def test_succession_is_what_the_definition_says(members: list[GroupFact]) -> None:
    assert succession(members) == by_definition(members)


@given(members=groups, order=st.randoms(use_true_random=False))
def test_the_order_facts_are_listed_in_does_not_matter(members: list[GroupFact], order) -> None:
    shuffled = [GroupFact(one.fact_id, tuple(order.sample(one.statements, len(one.statements))), one.frozen) for one in members]
    order.shuffle(shuffled)
    assert succession(shuffled) == succession(members)


@given(members=groups)
def test_replacement_always_points_later_and_never_in_a_circle(members: list[GroupFact]) -> None:
    result = succession(members)
    for start in result.superseded:
        seen, at = set(), start
        while at in result.superseded:
            assert at not in seen
            seen.add(at)
            at = result.superseded[at][0]
    assert not {one.fact_id for one in members if one.frozen} & set(result.superseded)
    assert len(result.superseded) < len(members)  # 至少有一条现行
