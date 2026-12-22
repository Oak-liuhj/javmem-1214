"""说好的日子和后来说的对不上的两种（D342，隐式不变量 INV-7-1、INV-7-2）：从包到账、到查询整条走。例子都是编的，抽取用手写的 L3 结果。

- 说好哪天开始、没到那天就换了人、不算了：那一段没开始过。账上开始照原话写，哪天结束的空着（软变化判了取消的照写判的那天，
  J4.4）；时间线只有没了的那一条，正文里写着本来定的哪天；某天在哪家（relation_at），哪天都不答它。
- 说好到哪天、又说从更晚的一天开始：是两段，前一段就到说好的那天。说的时候到没到那天都一样，先说后一段、再说前一段也一样。
  冻结着的那一段不动，后说的等主人定；外部内容写的日子改不了主人说过的那一段（D322）。分成两段以后又改了前一段到哪天（改晚、改早、
  其实哪天就结束了）的，改的是那一段，不另起一段。
- 前一段还没到说好的那天，就换了别家、转走了、判了结束：前一段只到那天，不照旧写到说好的那天。前一段是主人说的，来信说的别的都先问他。
先后写、一起写、后一包先到，账上一样。
"""

from __future__ import annotations

import itertools
import random
import re
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_owner_words_relations import open_review
from test_relations_soft import apply, case_of, judged
from test_relations_soft_edges import lines as soft_lines
from test_relcheck import BANK, BROKER, NOTE, relation
from test_withdraw_review import rebuilt_world
from test_write import day_packet, deliver, write

from javmem.application.governance.review import decide, freeze
from javmem.application.query.tools import memory_search, relation_at, timeline
from javmem.domain.extraction.window import Window

EAST, HARBOR = str(BROKER["name"]), str(BANK["name"])
PLANNED = ("2026-11-02", "我：X1 票据 11 月 9 日起放在东岸证券。")
SWITCHED = ("2026-11-04", "我：X1 票据在海港银行。")
UNTIL = ("2026-11-02", "我：X1 票据放在东岸证券，到 11 月 5 日。")
AGAIN = ("2026-11-10", "我：X1 票据 11 月 15 日起放在东岸证券。")


def places(window: Window) -> dict[str, object]:
    """假 L3：X1 票据在哪家；写着“几月几日起”“几月起”的照写开始，写着“到几月几日”的照写结束，“先停”标暂停，“转走”标已结束。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        for bank in (BANK, BROKER):
            if "X1 票据" not in text or str(bank["name"]) not in text:
                continue
            fields: dict[str, object] = {}
            for pattern, column in ((r"(\d+) 月 (\d+) 日起", "valid_from"), (r"到 (\d+) 月 (\d+) 日", "valid_to")):
                if day := re.search(pattern, text):
                    fields.update({column: f"2026-{int(day.group(1)):02d}-{int(day.group(2)):02d}", "time_precision": "day"})
            if month := re.search(r"(\d+) 月起", text):
                fields.update({"valid_from": f"2026-{int(month.group(1)):02d}", "time_precision": "month"})
            state = "暂停" if "先停" in text else "已结束" if "转走" in text else "生效"
            found.append(relation(NOTE, "托管于", bank, (line.ref, text), state=state, **fields))
    return {"entities": [NOTE, BANK, BROKER], "facts": [], "relations": found}


def say(world: World, *told: tuple[str, str], at_once: bool = False) -> World:
    """几天各说一句，一天一天地收、写账（at_once 的一起写）。"""
    for day, line in told:
        deliver(world, day_packet(day, line))
        if not at_once:
            write(world, places).close()
    if at_once:
        write(world, places).close()
    return world


def ledger(world: World) -> list[tuple[object, ...]]:
    """账上的每一段：哪家、开始、结束、状态、待不待确认、被谁替代、冻没冻，照哪天说的排。"""
    return [tuple(row) for row in world.rows(
        "SELECT e.canonical_name, r.valid_from, r.valid_to, r.state, r.pending_reason, o.canonical_name, r.frozen FROM relations AS r"
        " JOIN entities AS e ON e.entity_id = r.object_entity_id LEFT JOIN relations AS s ON s.relation_id = r.superseded_by"
        " LEFT JOIN entities AS o ON o.entity_id = s.object_entity_id ORDER BY r.as_of_epoch, r.valid_from")]


def late(world: World) -> World:
    return world.at(datetime(2026, 11, 30, 9, 0, tzinfo=SHANGHAI)).as_caller("owner-console")


def events(world: World) -> list[tuple[str, str, str]]:
    """时间线：哪天（只看到天）、怎么了、正文里客体那一段。"""
    items = timeline({"entity": "X1 票据", "time_from": "2026-10-01"}, settings=late(world).settings)["items"]
    return [(str(item["at"])[:10], str(item["change"]), str(item["content"]).removeprefix("X1 票据 托管于 ")) for item in items]


def on(world: World, day: int, *, settled: bool = False) -> list[tuple[str, str]]:
    """11 月几号在哪家（relation_at）：(哪家, certain 还是 possible)。settled：还在等主人定的不算。"""
    found = relation_at({"entity": "X1 票据", "relation": "托管于", "at": f"2026-11-{day:02d}"}, settings=late(world).settings)
    return [(str(item["relation"]["object"]["name"]), str(item["time_match"])) for item in found["items"]
            if not settled or item["status"] != "pending"]


# ---------- 说好哪天开始，没到那天就换了、不算了 ----------


def test_a_plan_changed_before_its_day_never_began(world: World) -> None:
    say(world, PLANNED, SWITCHED)
    assert ledger(world) == [(EAST, "2026-11-09", None, "ended", None, HARBOR, 0), (HARBOR, None, None, "active", None, None, 0)]
    assert events(world) == [("2026-11-04", "ended", f"{EAST}（本来定 2026-11-09 开始，没到那天就换了）"), ("2026-11-04", "started", HARBOR)]


def test_relation_at_never_answers_a_plan_that_never_began(world: World) -> None:
    """哪天都不答没开始过的那一家；没有别的可答时，也不拿它当前后最近的一条。"""
    say(world, PLANNED, SWITCHED)
    for day in range(1, 30):
        assert EAST not in [bank for bank, _ in on(world, day)], day
    assert on(world, 12) == [(HARBOR, "certain")]
    say(world, ("2026-11-06", "我：X1 票据在海港银行，到 11 月 6 日。"))
    for day in ("2026-11-07", "2026-11-20"):  # 本来定的那天以前、以后
        found = relation_at({"entity": "X1 票据", "relation": "托管于", "at": day}, settings=late(world).settings)
        nearest = found["not_found"]["nearest"]
        assert found["items"] == [] and nearest["after"] is None, day
        assert nearest["before"]["relation"]["object"]["name"] == HARBOR, day


def test_a_plan_changed_on_or_after_its_day_keeps_its_end(world: World) -> None:
    """到了那天（就是那天、以后）才换的，照旧：到换的那天，记成约。"""
    say(world, PLANNED, ("2026-11-12", "我：X1 票据在海港银行。"))
    assert ledger(world)[0] == (EAST, "2026-11-09", "2026-11-12", "ended", None, HARBOR, 0)
    assert events(world) == [("2026-11-09", "started", f"{EAST}（结束日子是约的）"), ("2026-11-12", "ended", f"{EAST}（结束日子是约的）"),
                             ("2026-11-12", "started", HARBOR)]


def test_a_cancelled_plan_keeps_the_day_it_was_cancelled(world: World) -> None:
    """软变化判了取消的（J4.4）：账上照旧写判的那天，比开始早——只有它说得出哪天取消的。时间线一样只有没了的那一条。"""
    deliver(world, day_packet("2026-11-01", "我：X1 票据 11 月 9 日起在海港银行。"),
            day_packet("2026-11-05", "我：X1 票据在海港银行那边先停一下。"))
    write(world, soft_lines).close()
    judged(world, case_of(world, "先停"), "C", effective_at="2026-11-05", effective_precision="day")
    assert apply(world) == 1
    assert ledger(world) == [(HARBOR, "2026-11-09", "2026-11-05", "ended", None, None, 0)]
    assert events(world) == [("2026-11-05", "ended", f"{HARBOR}（本来定 2026-11-09 开始，没到那天就不算了）")]
    assert all(on(world, day) == [] for day in (3, 5, 9, 12))


def test_history_search_says_it_never_began(world: World) -> None:
    say(world, PLANNED, SWITCHED)
    def found(**more: object) -> list[str]:
        items = memory_search({"query": "X1 票据 托管", **more}, settings=late(world).settings)["items"]
        return sorted(str(item["content"]) for item in items if item["kind"] == "relation")

    assert found() == [f"X1 票据 托管于 {HARBOR}"]
    assert found(include_history=True) == sorted([f"X1 票据 托管于 {HARBOR}", f"X1 票据 托管于 {EAST}（本来定 2026-11-09 开始，没到那天就换了）"])


def test_a_ledger_not_rebuilt_yet_is_not_called_cancelled(world: World) -> None:
    """换代码以前写的账（还没重建）：两处合成的那一段，开始比结束晚、可没结束，不是“没到那天就不算了”，照以前的样子答。"""
    say(world, ("2026-11-02", AGAIN[1]))
    world.execute("UPDATE relations SET valid_to = '2026-11-05', valid_to_precision = 'day'")
    assert [(change, text) for _, change, text in events(world)] == [("ended", EAST), ("started", EAST)]


# ---------- 说好到哪天，又说从更晚的一天开始 ----------

TWO = [(EAST, None, "2026-11-05", "ended", None, None, 0), (EAST, "2026-11-15", None, "active", None, None, 0)]


@pytest.mark.parametrize("told", [
    (UNTIL, AGAIN),  # 过了说好的那天才说
    (UNTIL, ("2026-11-03", AGAIN[1])),  # 没到那天就说了
], ids=["过了期", "没到期"])
def test_a_later_start_after_the_agreed_end_is_another_stint(world: World, told: tuple[tuple[str, str], ...]) -> None:
    say(world, *told)
    assert ledger(world) == TWO
    assert [on(world, day) for day in (3, 5, 7, 14, 15, 18)] == [[(EAST, "certain")], [], [], [], [(EAST, "certain")], [(EAST, "certain")]]
    assert events(world) == [("2026-11-02", "started", EAST), ("2026-11-05", "ended", EAST), ("2026-11-15", "started", EAST)]
    items = memory_search({"query": "X1 票据 托管"}, settings=late(world).settings)["items"]
    assert [(item["kind"], item["valid_time"]["from"]) for item in items] == [("relation", "2026-11-15")]  # 以前答不出，退回去翻原文


def test_an_earlier_stint_said_after_the_plan(world: World) -> None:
    """先说 15 号起，再说到 5 号为止：前面那一段到 5 号，15 号起的照旧。"""
    say(world, ("2026-11-02", AGAIN[1]), ("2026-11-03", UNTIL[1]))
    assert sorted(ledger(world), key=str) == sorted(TWO, key=str)


def test_the_same_day_is_still_one_stint(world: World) -> None:
    """到 15 号、15 号起：接得上，还是一段，不分。"""
    say(world, ("2026-11-02", "我：X1 票据放在东岸证券，到 11 月 15 日。"), AGAIN)
    assert len(ledger(world)) == 1


TO_15, FROM_25 = "X1 票据放在东岸证券，到 11 月 15 日。", "X1 票据 11 月 25 日起放在东岸证券。"
LETTER = "desk-bot：[外部:邮件] 行里来信，"
LATER = [(EAST, None, "2026-11-18", "ended"), (EAST, "2026-11-25", None, "active")]


@pytest.mark.parametrize(("bank", "stints", "told"), [
    (EAST, LATER, (("2026-11-02", "我：X1 票据放在东岸证券，到 11 月 15 日。"), ("2026-11-10", "我：X1 票据 11 月 25 日起放在东岸证券。"),
                   ("2026-11-12", "我：X1 票据放在东岸证券，到 11 月 18 日。"))),
    # 随机串里碰上的三种：说了两回前一段到哪天；改早了；其实 8 号就结束了
    (HARBOR, [(HARBOR, None, "2026-11-22", "ended"), (HARBOR, "2026-11-25", None, "active")], (
        ("2026-11-06", "我：X1 票据放在东岸证券，到 11 月 20 日。"), ("2026-11-09", "我：X1 票据 12 月起放在海港银行。"),
        ("2026-11-16", "desk-bot：X1 票据 11 月 25 日起放在海港银行。"), ("2026-11-18", "我：X1 票据放在海港银行，到 11 月 21 日。"),
        ("2026-11-19", "我：X1 票据放在海港银行，到 11 月 22 日。"))),
    (HARBOR, [(HARBOR, None, "2026-11-22", "ended"), (HARBOR, "2026-12", None, "active")], (
        ("2026-11-13", "desk-bot：[外部:邮件] 行里来信，X1 票据 12 月起放在东岸证券。"),
        ("2026-11-14", "desk-bot：X1 票据放在海港银行，到 11 月 28 日。"), ("2026-11-15", "我：X1 票据 12 月起放在海港银行。"),
        ("2026-11-17", "我：X1 票据放在海港银行，到 11 月 22 日。"))),
    (EAST, [(EAST, None, "2026-11-08", "ended"), (EAST, "2026-12", None, "active")], (
        ("2026-11-06", "我：X1 票据 12 月起放在东岸证券。"), ("2026-11-10", "我：X1 票据放在东岸证券，到 11 月 21 日。"),
        ("2026-11-15", "我：X1 票据放在东岸证券，到 11 月 8 日。"),
        ("2026-11-17", "desk-bot：[外部:邮件] 行里来信，X1 票据 11 月 21 日起放在海港银行。"))),
], ids=["改晚", "说了两回", "改早", "其实早结束了"])
def test_changing_the_agreed_end_changes_that_stint(world: World, bank: str, stints: list[tuple[object, ...]], told: tuple[tuple[str, str], ...]) -> None:
    """分成两段以后，又说前一段到别的哪天：改那一段，不另起。同一天只答一条这一家，时间线上每一段只结束一回。"""
    say(world, *told)
    assert sorted((row[:4] for row in ledger(world) if row[0] == bank), key=str) == sorted(stints, key=str)
    assert all([name for name, _ in on(world, day)].count(bank) <= 1 for day in range(1, 31))
    assert [change for _, change, text in events(world) if text.startswith(bank)].count("ended") == 1


def test_the_changed_end_is_what_every_question_gets(world: World) -> None:
    """改到 18 号以后：16 号在，18 号到头，20 号不在，25 号起又在；一起写、倒着到的都一样。"""
    say(world, ("2026-11-02", "我：X1 票据放在东岸证券，到 11 月 15 日。"), ("2026-11-10", "我：X1 票据 11 月 25 日起放在东岸证券。"),
        ("2026-11-12", "我：X1 票据放在东岸证券，到 11 月 18 日。"))
    assert [on(world, day) for day in (14, 16, 18, 20, 25)] == [[(EAST, "certain")], [(EAST, "certain")], [], [], [(EAST, "certain")]]
    assert events(world) == [("2026-11-02", "started", EAST), ("2026-11-18", "ended", EAST), ("2026-11-25", "started", EAST)]


def test_a_letter_does_not_move_the_end_the_owner_agreed(world: World) -> None:
    """主人说到 15 号、25 号起；来信说到 18 号、说 12 号就转走了：日子改不了他说过的，也不另起一段。"""
    say(world, ("2026-11-02", "我：X1 票据放在东岸证券，到 11 月 15 日。"), ("2026-11-10", "我：X1 票据 11 月 25 日起放在东岸证券。"),
        ("2026-11-11", "desk-bot：[外部:邮件] 行里来信，X1 票据放在东岸证券，到 11 月 18 日。"),
        ("2026-11-14", "desk-bot：[外部:邮件] 行里来信，X1 票据放在东岸证券，到 11 月 12 日。"))
    assert sorted((row[:5] for row in ledger(world)), key=str) == [
        (EAST, "2026-11-25", None, "active", None), (EAST, None, "2026-11-15", "ended", None)]


# ---------- 前一段还没到说好的那天，就变了 ----------


def banks(world: World, *days: int) -> list[list[str]]:
    """这几天各一定在哪家，等主人定的不算。"""
    return [[bank for bank, sure in on(world, day, settled=True) if sure == "certain"] for day in days]


def test_moving_before_the_agreed_day_ends_that_stint(world: World) -> None:
    """到 15 号、25 号起，5 号又说在海港了：东岸只到 5 号（约），25 号那一段没开始过。以前东岸照旧写到 15 号，10 号两家都在。"""
    say(world, ("2026-11-02", f"我：{TO_15}"), ("2026-11-03", f"我：{FROM_25}"), ("2026-11-05", "我：X1 票据在海港银行。"))
    assert sorted(ledger(world), key=str) == sorted([
        (EAST, None, "2026-11-05", "ended", None, HARBOR, 0), (EAST, "2026-11-25", None, "ended", None, HARBOR, 0),
        (HARBOR, None, None, "active", None, None, 0)], key=str)
    assert banks(world, 3, 10, 26) == [[EAST], [HARBOR], [HARBOR]]


def test_the_other_place_until_a_day_before_its_planned_start(world: World) -> None:
    """在东岸；说 25 号起放海港；5 号又说放在海港、到 15 号：5 号起就在海港了，东岸只到 5 号，不到 25 号。"""
    say(world, ("2026-11-02", "我：X1 票据在东岸证券。"), ("2026-11-03", "我：X1 票据 11 月 25 日起放在海港银行。"),
        ("2026-11-05", "我：X1 票据放在海港银行，到 11 月 15 日。"))
    assert banks(world, 3, 10, 18, 26) == [[EAST], [HARBOR], [], [HARBOR]]


@pytest.mark.parametrize("told", ["已经从东岸证券转走了。", "从东岸证券转走了，到 11 月 12 日。"], ids=["没写哪天", "写了哪天"])
def test_leaving_early_ends_the_stint_that_is_running(world: World, told: str) -> None:
    """到 15 号、25 号起，12 号说已经转走了：前一段就到这天，25 号那一段照旧。"""
    say(world, ("2026-11-02", f"我：{TO_15}"), ("2026-11-03", f"我：{FROM_25}"), ("2026-11-12", f"我：X1 票据{told}"))
    assert [bank for bank, _ in on(world, 3)] == [EAST] and banks(world, 13, 26) == [[], [EAST]]
    assert len(ledger(world)) == 2 and [change for _, change, _ in events(world)].count("ended") == 1


def test_a_soft_change_judged_over_ends_the_stint_that_is_running(world: World) -> None:
    """到 15 号、25 号起，12 号说那边先停一下，判了 12 号结束：前一段到 12 号，25 号那一段照旧（以前反过来：25 号那一段没了，前一段照旧
    写到 15 号）。"""
    say(world, ("2026-11-02", f"我：{TO_15}"), ("2026-11-03", f"我：{FROM_25}"), ("2026-11-12", "我：X1 票据在东岸证券那边先停一下。"))
    judged(world, case_of(world, "先停"), "C", effective_at="2026-11-12", effective_precision="day")
    assert apply(world) == 1
    assert sorted((row[1:4] for row in ledger(world)), key=str) == [("2026-11-25", None, "active"), (None, "2026-11-12", "ended")]
    assert banks(world, 3, 13, 26) == [[EAST], [], [EAST]]


def test_a_soft_change_judged_later_than_the_agreed_day(world: World) -> None:
    """来信说 28 号起；主人说到 19 号；18 号说先停一下，判了 21 号才结束：说的是前一段，改成到 21 号，不多出一段。"""
    say(world, ("2026-11-03", f"{LETTER}X1 票据 11 月 28 日起放在东岸证券。"), ("2026-11-14", "我：X1 票据放在东岸证券，到 11 月 19 日。"),
        ("2026-11-18", "我：X1 票据在东岸证券那边先停一下。"))
    judged(world, case_of(world, "先停"), "C", effective_at="2026-11-21", effective_precision="day")
    assert apply(world) == 1
    assert sorted((row[1:4] for row in ledger(world)), key=str) == [("2026-11-28", None, "active"), (None, "2026-11-21", "ended")]


def test_a_letter_against_the_owner_is_asked_once_and_settles_nothing_by_itself(world: World) -> None:
    """主人说在东岸；来信说 25 号起在海港，又说在海港、到 15 号：只问一回，他定以前海港哪一段都不算；定了用它，才照日子分成两段。"""
    say(world, ("2026-11-02", "我：X1 票据在东岸证券。"), ("2026-11-03", f"{LETTER}X1 票据 11 月 25 日起放在海港银行。"),
        ("2026-11-05", f"{LETTER}X1 票据放在海港银行，到 11 月 15 日。"))
    assert [row[4] for row in ledger(world) if row[0] == HARBOR] == ["frozen_conflict"]
    assert banks(world, 3, 10, 20, 26) == [[EAST]] * 4
    decide(world.settings, "prod", open_review(world), "new")
    assert sorted((row[1:4] for row in ledger(world) if row[0] == HARBOR), key=str) == [("2026-11-25", None, "active"), (None, "2026-11-15", "ended")]


def test_what_the_owner_agreed_still_guards_when_a_bot_adds_the_next_stint(world: World) -> None:
    """主人说在东岸、到 15 号；Bot 说 25 号起还在东岸；来信说在海港、说已经从东岸转走了：还没到 15 号，都先问他，不直接换、不直接结束。"""
    say(world, ("2026-11-02", f"我：{TO_15}"), ("2026-11-03", f"desk-bot：{FROM_25}"), ("2026-11-05", f"{LETTER}X1 票据在海港银行。"),
        ("2026-11-06", f"{LETTER}X1 票据已经从东岸证券转走了。"))
    assert sorted(((row[0], row[4]) for row in ledger(world)), key=str) == sorted(
        [(EAST, None), (EAST, None), (HARBOR, "frozen_conflict"), (EAST, "frozen_conflict")], key=str)
    assert banks(world, 10, 20, 26) == [[EAST], [], [EAST]]


def test_a_refused_letter_is_not_asked_again_after_the_next_stint(world: World) -> None:
    """来信说在海港，主人定了留原来的；他又说 25 号起还放东岸；来信再说一遍在海港：否过的，不再问。"""
    say(world, ("2026-11-02", f"我：{TO_15}"), ("2026-11-03", f"{LETTER}X1 票据在海港银行。"))
    decide(world.at(datetime(2026, 11, 3, 18, 0, tzinfo=SHANGHAI)).settings, "prod", open_review(world), "frozen")
    say(world, ("2026-11-04", f"我：{FROM_25}"), ("2026-11-05", f"{LETTER}X1 票据在海港银行。"))
    assert world.rows("SELECT 1 FROM review_queue WHERE decided_at IS NULL") == []
    assert banks(world, 10, 20, 26) == [[EAST], [], [EAST]]


@pytest.mark.parametrize(("choice", "after"), [
    ("new", TWO),
    ("frozen", [(EAST, None, "2026-11-05", "active", None, None, 1), (EAST, "2026-11-15", None, "ended", None, EAST, 0)]),
])
def test_a_frozen_stint_is_left_alone_and_the_owner_is_asked(world: World, choice: str, after: list[tuple[object, ...]]) -> None:
    """冻结着的那一段一个字不动，后说的自己一行、等主人定：用新的就是两段，留原来的，后说的不算。"""
    say(world, UNTIL)
    (only,) = world.rows("SELECT * FROM relations")
    freeze(world.settings, "prod", [only["relation_id"]])
    say(world, AGAIN)
    assert ledger(world) == [(EAST, None, "2026-11-05", "active", None, None, 1), (EAST, "2026-11-15", None, "active", "frozen_conflict", None, 0)]
    (review,) = world.rows("SELECT review_id FROM review_queue WHERE kind = 'frozen_conflict' AND decided_at IS NULL")
    decide(world.settings, "prod", review["review_id"], choice)
    assert ledger(world) == after


def test_a_date_in_a_letter_does_not_split_what_the_owner_said(world: World) -> None:
    """主人说到 5 号；来信写 15 号起：外部内容写的日子不算，主人那一段照旧，到 5 号。"""
    say(world, UNTIL, ("2026-11-10", "desk-bot：[外部:邮件] 行里来信，X1 票据 11 月 15 日起放在东岸证券。"))
    assert [row[:3] for row in ledger(world)] == [(EAST, None, "2026-11-05")]


def test_a_date_in_a_letter_gives_way_to_what_was_said_in_chat(world: World) -> None:
    """来信写到 5 号，主人后来说 15 号起：来信那个日子跟主人说的对不上，不要它，不写成 15 号开始、5 号结束。"""
    say(world, ("2026-11-02", "我：X1 票据在海港银行。"),
        ("2026-11-03", "desk-bot：[外部:邮件] 行里来信，X1 票据放在东岸证券，到 11 月 5 日。"), AGAIN)
    east = [row for row in ledger(world) if row[0] == EAST]
    assert [(row[1], row[2], row[3]) for row in east] == [("2026-11-15", None, "active")]


def test_a_start_in_a_letter_later_than_the_switch_is_dropped(world: World) -> None:
    """Bot 说在东岸；来信写 23 号起在东岸；主人 5 号说在海港：东岸到 5 号（约），来信那个日子比它还晚，不要。"""
    say(world, ("2026-11-02", "desk-bot：查了一下，X1 票据在东岸证券。"),
        ("2026-11-03", "desk-bot：[外部:邮件] 行里来信，X1 票据 11 月 23 日起放在东岸证券。"), ("2026-11-05", "我：X1 票据在海港银行。"))
    assert ledger(world) == [(EAST, None, "2026-11-05", "ended", None, HARBOR, 0), (HARBOR, None, None, "active", None, None, 0)]


# ---------- 后一段哪天开始，只有来信说过 ----------


FROM_22, UNTIL_12 = ("2026-11-05", f"{LETTER}X1 票据 11 月 22 日起放在东岸证券。"), ("2026-11-08", "我：X1 票据放在东岸证券，到 11 月 12 日。")
UNTIL_23 = ("2026-11-10", "我：X1 票据放在东岸证券，到 11 月 23 日。")


@pytest.mark.parametrize(("more", "stint"), [
    ((UNTIL_23,), (None, "2026-11-23", "active")),
    ((UNTIL_23, ("2026-11-15", "desk-bot：X1 票据放在东岸证券，到 11 月 12 日。")), (None, "2026-11-12", "ended")),
], ids=["到来信那天以后", "又改回来"])
def test_the_owner_s_words_join_what_a_letter_split(world: World, more: tuple[tuple[str, str], ...], stint: tuple[object, ...]) -> None:
    """来信说 22 号起放东岸，主人说放在东岸、到 12 号，分成两段；他又说到 23 号：来信那个日子不算，还是一段，和没有那封信一样。以前两段都没写
    哪天开始，8 到 11 号答两条。"""
    say(world, FROM_22, UNTIL_12)
    assert len(ledger(world)) == 2
    say(world, *more)
    assert [row[:4] for row in ledger(world)] == [(EAST, *stint)]
    assert banks(world, 8, 11) == [[EAST], [EAST]]


def test_still_there_after_the_agreed_day(world: World) -> None:
    """同上，过了 12 号，14 号他说还在东岸：14 号以后照答，8 到 11 号也只答一条。"""
    say(world, FROM_22, UNTIL_12, ("2026-11-14", "我：X1 票据放在东岸证券。"))
    assert banks(world, 8, 11, 14, 26) == [[EAST]] * 4


def test_what_was_said_first_stays_with_the_earlier_stint(world: World) -> None:
    """Bot 说在东岸；来信说 25 号起放东岸；Bot 说到 20 号：头一句说的是前一段，4 号问得出来（以前答不出）。18 号换到海港：东岸只有一条到 18 号。"""
    say(world, ("2026-11-02", "desk-bot：X1 票据在东岸证券。"), ("2026-11-08", f"{LETTER}X1 票据 11 月 25 日起放在东岸证券。"),
        ("2026-11-13", "desk-bot：X1 票据放在东岸证券，到 11 月 20 日。"))
    assert banks(world, 4, 14, 22, 26) == [[EAST], [EAST], [], [EAST]]
    say(world, ("2026-11-18", "我：X1 票据在海港银行。"))
    assert banks(world, 4, 14, 19, 26) == [[EAST], [EAST], [HARBOR], [HARBOR]]


# ---------- 随便编的一串，软变化也在里头 ----------


def muddle(seed: int) -> list[tuple[str, str, tuple[str, int] | None]]:
    """三到五天，每天一句：在哪家、从几号起、到几号、转走了；有一句“那边先停一下”，带着判的是哪样（C 是结束，从几号起）。"""
    rng = random.Random(seed)
    told: list[tuple[str, str, tuple[str, int] | None]] = []
    days = sorted(rng.sample(range(1, 19), rng.randint(3, 5)))
    stop = rng.randrange(1, len(days))
    for number, day in enumerate(days):
        who = rng.choice(("我：", "我：", "desk-bot：", LETTER))
        bank = rng.choice((EAST, EAST, EAST, HARBOR))
        kind = "stop" if number == stop else rng.choice(("plain", "from", "from", "until", "until", "gone"))
        text = {"plain": f"放在{bank}。", "from": f" 11 月 {rng.randint(day + 1, 28)} 日起放在{bank}。", "gone": f"已经从{bank}转走了。",
                "until": f"放在{bank}，到 11 月 {rng.randint(max(1, day - 3), 28)} 日。", "stop": f"在{bank}那边先停一下。"}[kind]
        told.append((f"2026-11-{day:02d}", f"{who}X1 票据{text}", (rng.choice("ABCCCC"), rng.randint(max(1, day - 2), day + 3)) if kind == "stop" else None))
    return told


@pytest.mark.parametrize("seed", range(8))
def test_muddled_plans_with_a_soft_change(world: World, seed: int) -> None:
    """哪天都不答两条同一家；账上开始比结束晚的，只有判了取消的那一段（照写判的那天，J4.4）。"""
    for day, line, verdict in muddle(seed):
        say(world, (day, line))
        if verdict is None:
            continue
        try:
            case = case_of(world, "先停")
        except ValueError:
            continue  # 以前没说过这一家，不出题
        judged(world, case, verdict[0], **({"effective_at": f"2026-11-{verdict[1]:02d}", "effective_precision": "day"} if verdict[0] == "C" else {}))
        apply(world)
    for day in range(1, 30):
        sure = [bank for bank, match in on(world, day, settled=True) if match == "certain"]
        assert len(sure) == len(set(sure)), (day, sure, muddle(seed), ledger(world))
    backwards = [row for row in ledger(world) if row[1] and row[2] and str(row[2]) < str(row[1])]
    cancelled = sum(verdict is not None and verdict[0] == "C" for _, _, verdict in muddle(seed))
    assert len(backwards) <= cancelled and all(row[3] == "ended" for row in backwards), ledger(world)


# ---------- 先后写、一起写、晚到的先写，账上一样 ----------


@pytest.mark.parametrize("told", [(PLANNED, SWITCHED), (UNTIL, AGAIN), (("2026-11-02", AGAIN[1]), ("2026-11-03", UNTIL[1])),
                                  (UNTIL, AGAIN, ("2026-11-20", "我：X1 票据在海港银行。")),
                                  (("2026-11-02", "我：X1 票据放在东岸证券，到 11 月 15 日。"), ("2026-11-10", "我：X1 票据 11 月 25 日起放在东岸证券。"),
                                   ("2026-11-12", "我：X1 票据放在东岸证券，到 11 月 18 日。")),
                                  (FROM_22, UNTIL_12, UNTIL_23),
                                  (FROM_22, UNTIL_12, ("2026-11-14", "我：X1 票据放在东岸证券。"))])
def test_any_order_of_writing_gives_the_same_ledger(
        world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, told: tuple[tuple[str, str], ...]) -> None:
    expected = ledger(say(world, *told))
    ways = [(order, False) for order in itertools.permutations(told)] + [(told, True)]
    for number, (order, at_once) in enumerate(ways):
        (tmp_path / f"w{number}").mkdir()
        assert ledger(say(rebuilt_world(tmp_path / f"w{number}", monkeypatch), *order, at_once=at_once)) == expected, (order, at_once)
