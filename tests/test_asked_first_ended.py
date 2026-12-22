"""主人说过结束了的（东西转走了、人离开了、不归谁管了），外部内容又当它还在：先问他，不能一封邮件、一句签名就又变成现行（D322 的复核，中2）。

以前只比现在开着的那一段：他说结束了的没有开着的，谁再提起就另起一段，直接现行。例子都是编的（X1 票据放在哪家、李知远在哪家做事）。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World, as_json
from test_asked_first import told
from test_owner_words_decided import DECIDED, MAIL, holds, rebuilt, run, where
from test_owner_words_relations import gathered, open_pairs, open_review, rows
from test_owner_words_relations import told as one
from test_write import day_packet

from javmem.application.governance.review import decide, freeze
from javmem.application.query.pending import OWNER_WORDS_ASK
from javmem.application.query.tools import entity_card
from javmem.domain.extraction.merge import relation_timeline

IN, OUT = "X1 票据在海港银行。", "X1 票据从海港银行转走了。"
BOT_MAIL = "desk-bot：[外部:邮件] 行里来信，"
ASKED = ("海港银行（已结束）", "海港银行")


def said(day: int, line: str) -> str:
    return day_packet(f"2026-11-{day:02d}", line)


def on(world: World, day: int) -> World:
    return world.at(datetime(2026, 11, day, 9, 0, tzinfo=SHANGHAI))


@pytest.mark.parametrize("before", [(f"我：{IN}", f"我：{OUT}"), (f"我：{OUT}",), (f"{MAIL}{IN}", f"我：{OUT}"), (f"desk-bot：{IN}", f"我：{OUT}")],
                         ids=["his", "only-out", "a-mail", "the-bot"])
def test_a_mail_cannot_bring_back_what_he_said_was_gone(world: World, before: tuple[str, ...]) -> None:
    run(world, *(said(day, line) for day, line in enumerate(before, 1)), said(9, f"{MAIL}{IN}"))
    assert where(world, "X1 票据") == {"海港银行": "等着"} and open_pairs(world) == [ASKED]


def test_a_signature_does_not_put_a_person_back(world: World) -> None:
    """“李知远离开海港银行了”，过几天一封邮件的签名里还写着海港：Bot 查他，没有现行的任职于，只有一条待确认。"""
    run(world, said(1, "我：李知远在海港银行。"), said(3, "我：李知远离开海港银行了。"), said(9, f"{MAIL}李知远在海港银行。"))
    card = as_json(entity_card({"entity": "李知远"}, settings=replace(world.settings, caller="desk-bot")))
    assert [one for one in card["relations"] if one["status"] != "pending" and one["state"] != "ended"] == []
    (entry,) = card["pending"]
    assert entry["ask"] == OWNER_WORDS_ASK


@pytest.mark.parametrize("choice", ["frozen", "both", "new"])
@pytest.mark.parametrize("his", [(IN, OUT), (OUT,)], ids=["in-out", "only-out"])
def test_his_answer_holds_when_the_same_letter_comes_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, his: tuple[str, ...], choice: str
) -> None:
    """隔天就答，后来又来两封一样的：答“照旧”（两边都留也是照他说的，没法又在又不在）的不再问，答“照邮件改”的就在。整本重建也一样。"""
    packets = [*(said(day, f"我：{line}") for day, line in enumerate(his, 1)), said(9, f"{MAIL}{IN}")]
    run(world, *packets)
    decide(on(world, 10).settings, "prod", open_review(world), choice)
    stands = {"海港银行": "现行" if choice == "new" else "结束"}
    for day in (14, 20):
        assert where(world, "X1 票据") == stands and open_pairs(world) == []
        packets.append(said(day, f"{MAIL}{IN}"))
        run(world, packets[-1])
    assert where(world, "X1 票据") == stands and open_pairs(world) == [] and len(world.rows("SELECT 1 FROM review_queue")) == 1
    assert where(rebuilt(world, tmp_path, monkeypatch, *packets), "X1 票据") == stands


@pytest.mark.parametrize("choice", [None, "frozen", "new"])
def test_the_ended_one_he_froze_is_asked_about_too(world: World, choice: str | None) -> None:
    """他把“已结束”那一条冻结了，邮件一样不能直接弄回来。"""
    run(world, said(1, f"desk-bot：{IN}"), said(3, f"desk-bot：{OUT}"))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    run(world, said(9, f"{MAIL}{IN}"))
    assert where(world, "X1 票据") == {"海港银行": "等着"} and open_pairs(world) == [ASKED]
    if choice is not None:
        decide(on(world, 10).settings, "prod", open_review(world), choice)
        run(world, said(14, f"{MAIL}{IN}"))
        assert where(world, "X1 票据") == {"海港银行": "现行" if choice == "new" else "结束"} and open_pairs(world) == []


@pytest.mark.parametrize(("line", "live"), [(f"我：{IN}", "现行"), (f"desk-bot：{IN}", "现行"), (f"我：{OUT}", "结束"), (f"{MAIL}{OUT}", "结束")])
def test_someone_saying_it_again_settles_the_question(world: World, line: str, live: str) -> None:
    """问着的时候，主人、Bot 说它又在了：照常现行；主人又说了一遍转走了、来信自己也说转走了：照旧结束。都不用再问。"""
    run(world, said(1, f"我：{IN}"), said(3, f"我：{OUT}"), said(9, f"{MAIL}{IN}"), said(12, line))
    assert where(world, "X1 票据") == {"海港银行": live} and open_pairs(world) == []


def test_the_bot_repeating_that_it_is_gone_is_not_his_answer(world: World) -> None:
    run(world, said(1, f"我：{IN}"), said(3, f"我：{OUT}"), said(9, f"{MAIL}{IN}"), said(12, f"desk-bot：{OUT}"))
    assert open_pairs(world) == [ASKED]


def test_after_he_puts_it_back_mails_agree_with_him(world: World) -> None:
    """他说转走了、后来又说在：邮件也说在，没有什么要问的；他再说转走了，邮件再说在，又要问。"""
    run(world, said(1, f"我：{OUT}"), said(3, f"我：{IN}"), said(5, f"{MAIL}{IN}"))
    assert where(world, "X1 票据") == {"海港银行": "现行"} and open_pairs(world) == []
    run(world, said(7, f"我：{OUT}"), said(9, f"{MAIL}{IN}"))
    assert where(world, "X1 票据") == {"海港银行": "等着"} and open_pairs(world) == [ASKED]


@pytest.mark.parametrize("his", [(IN,), (OUT, IN)], ids=["said-in", "out-then-in"])
def test_what_only_the_bot_said_was_gone_can_come_back(world: World, his: tuple[str, ...]) -> None:
    """最后说转走了的是 Bot，不是主人（主人以前说过转走了、后来又说在的也一样）：邮件又说在，照旧算（和先停、事实一样，D204）。"""
    run(world, *(said(day, f"我：{line}") for day, line in enumerate(his, 1)), said(4, f"desk-bot：{OUT}"), said(9, f"{MAIL}{IN}"))
    assert where(world, "X1 票据") == {"海港银行": "现行"} and open_pairs(world) == []


def test_a_place_he_named_is_the_one_asked_about(world: World) -> None:
    """他说从海港转走了、现在在东岸，邮件说在海港：拿他说的东岸问一条，不另拿“转走了”再问一条。"""
    run(world, said(1, f"我：{IN}"), said(3, "我：X1 票据从海港银行转走了，X1 票据在东岸证券。"), said(9, f"{MAIL}{IN}"))
    assert where(world, "X1 票据") == {"海港银行": "等着", "东岸证券": "现行"} and open_pairs(world) == [("东岸证券", "海港银行")]


def test_a_new_place_is_not_a_contradiction(world: World) -> None:
    """他只说从海港转走了：邮件说在东岸，不跟他说的打架，照常算。"""
    run(world, said(1, f"我：{IN}"), said(3, f"我：{OUT}"), said(9, f"{MAIL}X1 票据在东岸证券。"))
    assert where(world, "X1 票据") == {"海港银行": "结束", "东岸证券": "现行"} and open_pairs(world) == []


def test_a_mail_about_the_time_before_he_said_so_is_not_asked(world: World) -> None:
    """他说 11 月 3 日止转走了：邮件说“6 月 1 日起在海港”，讲的就是那一段，不另起一段，也不问；说“11 月 8 日起在海港”的才问。"""
    told(world, ("2026-11-04", "我：X1 票据 11 月 3 日止从海港银行转走了。"), ("2026-11-06", f"{BOT_MAIL}X1 票据 6 月 1 日起在海港银行。"))
    assert [(row["state"], row["status"] == "pending") for row in rows(world)] == [("ended", False)] and open_pairs(world) == []
    told(world, ("2026-11-09", f"{BOT_MAIL}X1 票据 11 月 8 日起在海港银行。"))
    assert open_pairs(world) == [ASKED]


def test_a_later_day_is_a_new_matter(world: World) -> None:
    """否过“又在海港”（11 月 10 日答的）：后来一封写着 11 月 20 日起在海港，是新的事，照问。"""
    told(world, ("2026-11-03", f"我：{OUT}"), ("2026-11-09", f"{BOT_MAIL}{IN}"))
    decide(on(world, 10).settings, "prod", open_review(world), "frozen")
    told(world, ("2026-11-21", f"{BOT_MAIL}X1 票据 11 月 20 日起在海港银行。"))
    assert open_pairs(world) == [ASKED]


def test_someone_no_longer_in_charge(world: World) -> None:
    """谁负责也一样：王岳川不负责了，邮件里还当他负责，先问。"""
    from test_owner_words_decided import ORDER, PEOPLE
    from test_relcheck import relation
    from test_write import deliver, write

    def charge(window) -> dict[str, object]:  # noqa: ANN001
        return {"entities": [*PEOPLE, ORDER], "facts": [], "relations": [
            relation(PEOPLE[0], "负责", ORDER, (line.ref, line.text.rstrip("。")), **({"state": "已结束"} if "不负责" in line.text else {}))
            for line in window.targets if str(PEOPLE[0]["name"]) in line.text]}

    who, what = str(PEOPLE[0]["name"]), str(ORDER["name"])
    for day, line in ((1, f"我：{who}负责越南那批。"), (3, f"我：{who}不负责越南那批了。"), (9, f"{MAIL}{who}负责越南那批。")):
        deliver(world, said(day, line))
        write(world, charge).close()
    assert holds(world, what) == {who: "等着"} and len(open_pairs(world)) == 1


# ---------- 走一遍（纯函数） ----------


def test_the_second_mail_waits_with_the_first() -> None:
    """两封都说还在，中间他又说了一遍转走了：前一封不用问了，后一封接着问的还是他头一回说结束的那一段。"""
    segments = gathered(one(0, "海港", "active", "owner"), one(2, "海港", "ended", "owner"), one(4, "海港", "active", "outer"),
                        one(5, "海港", "active", "outer"))
    assert [(len(segment.members), segment.closed, segment.pending, segment.conflict_with) for segment in segments] == [
        (2, True, None, None), (2, True, "frozen_conflict", 0)]
    again = gathered(one(0, "海港", "active", "owner"), one(2, "海港", "ended", "owner"), one(4, "海港", "active", "outer"),
                     one(6, "海港", "ended", "owner"), one(8, "海港", "active", "outer"))
    assert [segment.pending for segment in again] == [None, None, None, "frozen_conflict"] and again[3].conflict_with == 0


def test_a_kinship_he_corrected_does_not_come_back_by_itself() -> None:
    """“不是哥哥，是表哥”：纠正掉的那一种，邮件再这么说，先问；别的几种亲属照旧可以都有。"""
    brother, cousin = one(0, "哥哥", "active", "bot"), one(2, "表哥", "active", "owner")
    fixed = replace(cousin[1], correction="S2")  # type: ignore[type-var]
    mail = one(5, "哥哥", "active", "outer")
    segments = relation_timeline({"哥哥": [brother[1], mail[1]], "表哥": [fixed]}, one_at_a_time=True, cut_only={fixed.claim_id})  # type: ignore[list-item]
    assert [(segment.identity, segment.closed, segment.pending) for segment in segments] == [
        ("哥哥", True, None), ("表哥", False, None), ("哥哥", True, "frozen_conflict")]
    assert segments[2].conflict_with == 0
    kept = relation_timeline({"哥哥": [brother[1], mail[1]], "表哥": [fixed]}, one_at_a_time=True, cut_only={fixed.claim_id},  # type: ignore[list-item]
                             rejected={mail[1].claim_id: DECIDED})  # type: ignore[attr-defined]
    assert [(segment.closed, segment.pending) for segment in kept] == [(True, None), (False, None), (True, None)]
