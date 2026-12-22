"""主人点了、答了的，账要真改，而且留得住（D322 的第四轮）。

- 问着的时候，Bot、同事照旧账又念一遍原来的，不算他答过；他自己说了、外部自己改了口，才不用问。Bot 说的跟来信一样的，照旧照 Bot 说的算。
- 点的算在他点的那一刻（对话里答的是他说那句话的时候）：那以前谁又说了一遍输的那一边，那一包晚到也一样，压不过他。
- 点完以后，输的那一边 Bot、同事再说，不能自己换回去：点过用新的，先问他；点过留原来的，不问了。他自己又说了、有人说了第三个，就照旧。

关系、事实两边都一样；例子都是编的（X1 票据放在哪家、青柚那批瓷砖哪天到港）。
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from hypothesis import given
from hypothesis import strategies as st
from test_asked_first_facts import THIRD, asking, said, values
from test_asked_first_facts import run as run_soft
from test_asking_lines import talk
from test_chat_answers import code_of_open
from test_owner_words import TILES, open_pairs
from test_owner_words_decided import rebuilt
from test_owner_words_relations import DAY, shape
from test_owner_words_relations import told as one
from test_relcheck import BANK, BROKER, NOTE, relation
from test_write import deliver, l3_fact, write

from javmem.application.governance.review import decide, freeze
from javmem.domain.extraction.merge import (
    Decided,
    GroupFact,
    RelationClaimView,
    Statement,
    TimelineSegment,
    as_decided,
    asked_letter,
    relation_timeline,
)
from javmem.interfaces.commands.cli import main

MAIL = "desk-bot：[外部:邮件] 来信，"
SONGLAN = {"key": "e33", "mention": "松岚证券", "name": "松岚证券", "type": "公司或机构"}
IN, OUT, HOLD = "X1 票据在海港银行。", "X1 票据从海港银行转走了。", "X1 票据在海港银行，先停一下。"
# 哪一种：(他说的, 来信说的, 照他说的现在是什么, 照来信说的是什么)
KINDS: dict[str, tuple[str, str, set[str], set[str]]] = {
    "a-date": ("青柚那批瓷砖 12-03 到港。", "青柚那批瓷砖 12-09 到港。", {"12-03"}, {"12-09"}),
    "a-place": (IN, "X1 票据在东岸证券。", {"海港银行"}, {"东岸证券"}),
    "gone": (IN, OUT, {"海港银行"}, set()),
    "back": (OUT, IN, set(), {"海港银行"}),
    "on-hold": (IN, HOLD, {"海港银行"}, {"海港银行（停着）"}),
    "since": ("X1 票据 11 月 01 日起在海港银行。", "X1 票据 06 月 01 日起在海港银行。", {"海港银行（2026-11-01 起）"}, {"海港银行（2026-06-01 起）"}),
}
TURNS = [kind for kind in KINDS if kind != "since"]  # 哪天开始的照最早的算：点了更早的那天以后，再说晚的那天不用管


def literal(window) -> dict[str, object]:  # noqa: ANN001
    """照字面抽：“从某家”是转走了，“先停”是暂停，“某月某日起”是哪天开始的；瓷砖写着哪天就是哪天到港。"""
    facts, relations = [], []
    for line in window.targets:
        text = line.text.rstrip("。")
        if "待确认" in text:
            continue
        for day in re.findall(r"12-\d\d", text) if "瓷砖" in text else ():
            facts.append(l3_fact(window, text, f"青柚那批瓷砖到港日期是 {day}", subject="e1", attribute="到港日期", value=day,
                                 certainty="vague" if "可能" in text else "stated", evidence=[{"ref": line.ref, "quote": text}]))
        for bank in (BANK, BROKER, SONGLAN) if "X1" in text else ():
            name = str(bank["name"])
            if name not in text:
                continue
            since = re.search(r"(\d\d) 月 (\d\d) 日起", text)
            fields: dict[str, object] = {"valid_from": f"2026-{since[1]}-{since[2]}", "time_precision": "day"} if since else {}
            if f"从{name}" in text or "先停" in text:
                fields["state"] = "已结束" if f"从{name}" in text else "暂停"
            relations.append(relation(NOTE, "托管于", bank, (line.ref, text), **fields))
    return {"entities": [TILES, NOTE, BANK, BROKER, SONGLAN], "facts": facts, "relations": relations}


def run(world: World, *packets: str) -> None:
    """一包写一回账；说先停的照真的那样先过软变化那一道，都判成“暂停”。"""
    run_soft(world, *packets, model="B", extract=literal)


def live(world: World) -> set[str]:
    """现在算数的是什么。"""
    found = {str(row["value"]) for row in world.rows("SELECT value FROM facts WHERE superseded_by IS NULL AND status != 'pending'")}
    for row in world.rows("SELECT r.*, e.canonical_name AS name FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
                          " WHERE r.state != 'ended' AND r.status != 'pending'"):
        found.add(row["name"] + ("（停着）" if row["state"] == "paused" else f"（{row['valid_from']} 起）" if row["valid_from"] else ""))
    return found


def answer(world: World, day: int, choice: str) -> None:
    """那天早上九点点那一条。"""
    (row,) = world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL")
    decide(world.at(datetime(2026, 11, day, 9, 0, tzinfo=SHANGHAI)).settings, "prod", row["review_id"], choice)


def replaced_while_asking(world: World) -> list[str]:
    """还在问他的几条里，记成已经被换掉了的：Bot 又念一遍，不该有。"""
    return [row["id"] for row in world.rows("SELECT fact_id AS id, pending_reason, superseded_by FROM facts UNION ALL"
                                            " SELECT relation_id, pending_reason, superseded_by FROM relations")
            if row["pending_reason"] == "frozen_conflict" and row["superseded_by"] is not None]


def both_ways(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, packets: list[str], after: set[str], questions: int) -> None:
    """现在算数的、还在问几条；整本重建（照日子先后写）也一样，还在问的照旧是原来那天问的。"""
    opened = []
    for here in (world, rebuilt(world, tmp_path, monkeypatch, *sorted(packets, key=lambda one: one.split("packet_id: ")[1][:10]), fill=run)):
        assert live(here) == after and len(asking(here)) == questions and not replaced_while_asking(here)
        opened.append([row["created_at"] for row in here.rows("SELECT created_at FROM review_queue WHERE decided_at IS NULL")])
    assert opened[0] == opened[1]


# ---------- 问着的时候，又说了一遍 ----------


@pytest.mark.parametrize(("who", "open_"), [("desk-bot：", 1), ("苗小禾：", 1), ("我：", 0), (MAIL, 0)], ids=["the-bot", "a-colleague", "he", "a-mail"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_only_he_or_the_outside_taking_it_back_settles_the_question(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, who: str, open_: int
) -> None:
    """原来的又说了一遍：Bot、同事说的照旧问（照他说的算着）；他自己说的、外部自己改了口的才收。"""
    his, mail, mine, _ = KINDS[kind]
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"), said(7, f"{who}{his}")]
    run(world, *packets)
    both_ways(world, tmp_path, monkeypatch, packets, mine, open_)


@pytest.mark.parametrize("who", ["desk-bot：", "苗小禾："])
@pytest.mark.parametrize("kind", list(KINDS))
def test_someone_saying_what_the_mail_says_still_changes_it(world: World, kind: str, who: str) -> None:
    """Bot、同事说的跟来信一样：照他们说的算，不用问（中间念过一遍原来的也一样）。"""
    his, mail, _, theirs = KINDS[kind]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"), said(6, f"desk-bot：{his}"), said(7, f"{who}{mail}"))
    assert live(world) == theirs and asking(world) == []


def test_a_day_the_bot_names_in_between_does_not_answer_either(world: World) -> None:
    """问的是哪天开始的（他说 11 月，来信说 6 月），Bot 说 8 月：照 Bot 说的是 8 月起，来信的 6 月还得问。"""
    his, mail, *_ = KINDS["since"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"), said(7, "desk-bot：X1 票据 08 月 01 日起在海港银行。"))
    assert live(world) == {"海港银行（2026-08-01 起）"} and len(asking(world)) == 1


@pytest.mark.parametrize(("kind", "who", "open_"), [("a-date", "desk-bot：", 1), ("on-hold", "desk-bot：", 1), ("on-hold", "我：", 0)])
def test_what_he_froze_waits_for_him_too(world: World, kind: str, who: str, open_: int) -> None:
    """他说过、又冻结着的：Bot 又说一遍照旧问。（冻结着的事实，没定过的那一条一向不自己收，他自己又说了也留着等他点：_drop_settled。）"""
    his, mail, mine, _ = KINDS[kind]
    run(world, said(1, f"我：{his}"))
    freeze(world.settings, "prod", [row["id"] for row in world.rows("SELECT fact_id AS id FROM facts UNION ALL SELECT relation_id FROM relations")])
    run(world, said(5, f"{MAIL}{mail}"), said(7, f"{who}{his}"))
    assert live(world) == mine and len(asking(world)) == open_


# ---------- 点的算在他点的那一刻 ----------


@pytest.mark.parametrize("who", ["desk-bot：", "苗小禾：", "我："])
@pytest.mark.parametrize("choice", ["new", "frozen"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_his_click_outlasts_whatever_was_said_before_it(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, choice: str, who: str
) -> None:
    """来信 5 日到，他 8 日点的；谁 6 日说过输的那一边，那一包 9 日才到：还是照他点的。"""
    his, mail, mine, theirs = KINDS[kind]
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{mail}")]
    run(world, *packets)
    answer(world, 8, choice)
    packets.append(said(6, f"{who}{his if choice == 'new' else mail}"))
    run(world, packets[-1])
    both_ways(world, tmp_path, monkeypatch, packets, theirs if choice == "new" else mine, 0)


def test_the_change_dates_from_the_letter_he_was_asked_about(world: World) -> None:
    """两封一样的信中间 Bot 念了一遍原来的：他点了用新的，原来的是从头一封信起换掉的，不是从后一封。"""
    run(world, said(1, "我：青柚那批瓷砖 12-03 到港。"), said(5, f"{MAIL}青柚那批瓷砖 12-09 到港。"), said(6, "desk-bot：青柚那批瓷砖 12-03 到港。"),
        said(7, f"{MAIL}青柚那批瓷砖 12-09 到港。"))
    answer(world, 8, "new")
    (row,) = world.rows("SELECT superseded_at FROM facts WHERE value = '12-03'")
    assert str(row["superseded_at"]).startswith("2026-11-05") and live(world) == {"12-09"}


# ---------- 点完以后 ----------


@pytest.mark.parametrize("who", ["desk-bot：", "苗小禾："])
@pytest.mark.parametrize("choice", ["new", "frozen"])
@pytest.mark.parametrize("kind", TURNS)
def test_the_side_that_lost_cannot_come_back_by_itself(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, choice: str, who: str
) -> None:
    """他 8 日点的，12 日谁又照旧账、照那封信念了一遍输的那一边：不换回去。点过用新的先问他，点过留原来的不再问；他自己说了才换，换了以后 Bot
    再说一样的也不用问。"""
    his, mail, mine, theirs = KINDS[kind]
    lost, won, after = (his, theirs, mine) if choice == "new" else (mail, mine, theirs)
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{mail}")]
    run(world, *packets)
    answer(world, 8, choice)
    for day in (12, 13):
        packets.append(said(day, f"{who}{lost}"))
        run(world, packets[-1])
        assert live(world) == won and len(asking(world)) == (1 if choice == "new" else 0)
    both_ways(world, tmp_path, monkeypatch, packets, won, 1 if choice == "new" else 0)
    run(world, said(15, f"我：{lost}"), said(16, f"{who}{lost}"))
    assert live(world) == after and asking(world) == []


@pytest.mark.parametrize("who", ["desk-bot：", MAIL], ids=["the-bot", "a-mail"])
@pytest.mark.parametrize(("choice", "kinds"), [("frozen", []), ("new", ["soft_change"])])
@pytest.mark.parametrize("kind", ["a-date", "a-place"])
def test_saying_the_losing_side_less_firmly(world: World, kind: str, choice: str, kinds: list[str], who: str) -> None:
    """点完以后，输的那一边换成说得不干脆的（“可能……”）：他否过的不再问，点过用新的问一回“是不是要改”。账都不动。模型判那一步没开（正式库现在
    这样）。"""
    his, mail, mine, theirs = KINDS[kind]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, choice)
    for day in (12, 13):
        run_soft(world, said(day, who + (mail if choice == "frozen" else his).replace("在", "可能在").replace("瓷砖 ", "瓷砖可能 ")), extract=literal)
        assert live(world) == (mine if choice == "frozen" else theirs)
        assert sorted(set(asking(world))) == kinds


PAUSE = "青柚那批瓷砖先停一下。"
TILE = {day: f"青柚那批瓷砖 {day} 到港。" for day in ("12-03", "12-09")}


@pytest.mark.parametrize(("before", "pair", "choice", "later", "after", "questions"), [
    # 他点了先停，来信改日子还在问：Bot 又说原来的日子，照旧停着、照旧在问
    ([(1, "我：" + TILE["12-03"]), (5, MAIL + PAUSE)], ("12-03", "先停"), "new",
     [(10, MAIL + TILE["12-09"]), (12, "desk-bot：" + TILE["12-03"])], {"12-03": "现行", "先停": "现行", "12-09": "等着"}, [("12-03", "12-09")]),
    # 他说不用改日子，Bot 说过先停：Bot 又说他否过的日子，照旧停着
    ([(1, "我：" + TILE["12-03"]), (5, MAIL + TILE["12-09"]), (6, "desk-bot：" + PAUSE)], ("12-03", "12-09"), "frozen",
     [(12, "desk-bot：" + TILE["12-09"])], {"12-03": "现行", "先停": "现行", "12-09": "过去"}, []),
    # 他点了改日子，来信说先停的还在问：Bot 又说原来的日子，两样都问
    ([(1, "我：" + TILE["12-03"]), (5, MAIL + TILE["12-09"]), (6, MAIL + PAUSE)], ("12-03", "12-09"), "new",
     [(12, "desk-bot：" + TILE["12-03"])], {"12-09": "现行", "先停": "等着", "12-03": "等着"}, [("12-09", "12-03"), ("12-09", "先停")]),
    # 来信说先停以后，Bot 说的日子来回变过：他点了先停，日子照 Bot 最后说的，先后不动
    ([(1, "我：" + TILE["12-03"]), (2, "我：" + TILE["12-09"]), (3, "苗小禾：" + TILE["12-03"]), (5, MAIL + PAUSE),
      (6, "desk-bot：" + TILE["12-03"]), (7, "desk-bot：" + TILE["12-09"])], ("12-09", "先停"), "new", [],
     {"12-09": "现行", "先停": "现行", "12-03": "过去"}, []),
    # 他一直说先停，来信说了日子，他不认：他又说先停以前，同事说过那个日子的一包晚到，也不算
    ([(1, "我：" + PAUSE), (5, MAIL + TILE["12-03"]), (7, "我：" + PAUSE)], ("先停", "12-03"), "frozen",
     [(6, "苗小禾：" + TILE["12-03"])], {"先停": "现行", "12-03": "过去"}, []),
], ids=["paused", "paused-by-the-bot", "pause-still-asked", "days-moved-while-asking", "said-before-his-last-word"])
def test_repeating_the_side_he_turned_down_touches_nothing_else(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: list[tuple[int, str]], pair: tuple[str, str], choice: str,
    later: list[tuple[int, str]], after: dict[str, str], questions: list[tuple[str, str]]
) -> None:
    """输的那一边 Bot 又说了，只是照外部内容算，不是外部自己改了口：别的还在问的照旧问，先停的照旧停着。整本重建也一样。"""
    def fill(one: World, *packets: str) -> None:
        run_soft(one, *packets, model="B")

    fill(world, *(said(*one) for one in before))
    value = {row["fact_id"]: row["value"] for row in world.rows("SELECT fact_id, value FROM facts")}
    (review,) = [row["review_id"] for row in world.rows("SELECT review_id, claims FROM review_queue WHERE decided_at IS NULL")
                 if (value[json.loads(row["claims"])["frozen"]], value[json.loads(row["claims"])["new"]]) == pair]
    decide(world.at(datetime(2026, 11, 8, 9, 0, tzinfo=SHANGHAI)).settings, "prod", review, choice)
    fill(world, *(said(*one) for one in later))
    packets = [said(*one) for one in sorted([*before, *later])]
    for here in (world, rebuilt(world, tmp_path, monkeypatch, *packets, fill=fill)):
        assert values(here) == after and sorted(open_pairs(here)) == questions


@pytest.mark.parametrize(("kind", "news", "pushed"), [
    ("a-date", "青柚那批瓷砖 12-12 到港。", 2), ("a-place", "X1 票据在松岚证券。", 1), ("back", HOLD, 1), ("on-hold", "X1 票据在松岚证券。", 2)])
@pytest.mark.parametrize("who", ["desk-bot：", "苗小禾：", MAIL], ids=["the-bot", "a-colleague", "a-mail"])
def test_repeating_the_old_does_not_push_out_what_a_letter_says(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, news: str, pushed: int, who: str
) -> None:
    """点过用新的，后来一封信又说了别的，在问：Bot、同事又念原来的，两样都问。外部自己又说回原来的，照老规矩只问最后说的那一家、那一样（pushed）。"""
    his, mail, _, theirs = KINDS[kind]
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{mail}")]
    run(world, *packets)
    answer(world, 8, "new")
    packets.append(said(10, f"{MAIL}{news}"))
    run(world, packets[-1])
    assert live(world) == theirs and len(asking(world)) == 1
    run(world, said(12, f"{who}{his}"))
    if who == MAIL:
        assert live(world) == theirs and len(asking(world)) == pushed
    else:
        both_ways(world, tmp_path, monkeypatch, [*packets, said(12, f"{who}{his}")], theirs, 2)


def test_the_bot_saying_one_then_the_other_replaces_nothing(world: World) -> None:
    """点过用 12-09，来信又说 12-12、在问。Bot 先说 12-09、又念 12-03：两样都在问，哪一条都没记成被换掉了。"""
    his, mail, _, theirs = KINDS["a-date"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, "new")
    run(world, said(10, f"{MAIL}青柚那批瓷砖 12-12 到港。"), said(11, f"desk-bot：{mail}"), said(12, f"desk-bot：{his}"))
    assert live(world) == theirs and sorted(open_pairs(world)) == [("12-09", "12-03"), ("12-09", "12-12")] and not replaced_while_asking(world)


def test_the_list_says_who_brought_it_back(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """列出来要看得出是 Bot 又说回来的，不是又来了一封信：哪天、谁、哪句话。"""
    his, mail, *_ = KINDS["a-place"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, "new")
    run(world, said(12, f"desk-bot：{his}"))
    capsys.readouterr()
    assert main(["review", "--library", "prod"]) == 0
    out = capsys.readouterr().out
    assert "Bot、同事又说回来的" in out and "主人点过照它改的：" in out and "又说回来的：" in out and "外部说的" not in out
    assert f"2026-11-12 10:30 desk-bot：{his}" in out


@pytest.mark.parametrize("choice", ["new", "frozen"])
def test_naming_the_day_he_did_not_choose_changes_nothing(world: World, choice: str) -> None:
    """哪天开始的：他说过留原来的（11 月起），Bot 又说 6 月起，不换、不问；点过用 6 月的，Bot 再说 11 月，照旧是 6 月。"""
    his, mail, mine, theirs = KINDS["since"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, choice)
    run(world, said(12, f"desk-bot：{mail if choice == 'frozen' else his}"))
    assert live(world) == (mine if choice == "frozen" else theirs) and asking(world) == []


@pytest.mark.parametrize("who", ["desk-bot：", "我："])
@pytest.mark.parametrize(("kind", "third", "named"), [("a-date", "青柚那批瓷砖 12-20 到港。", "12-20"), ("a-place", "X1 票据在松岚证券。", "松岚证券")])
def test_his_choice_is_only_about_those_two(world: World, kind: str, third: str, named: str, who: str) -> None:
    """点过用新的，后来有人说了第三个：照换；换了以后 Bot 再说头一个，也照换（Bot 说的能换他说的，照旧）。"""
    his, mail, mine, _ = KINDS[kind]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, "new")
    run(world, said(10, f"{who}{third}"))
    assert live(world) == {named} and asking(world) == []
    run(world, said(12, f"desk-bot：{his}"))
    assert live(world) == mine and asking(world) == []


@pytest.mark.parametrize("went_back", [False, True], ids=["still-his-choice", "went-back-once"])
@pytest.mark.parametrize("kind", ["a-date", "a-place"])
def test_going_back_himself_ends_that_choice(world: World, kind: str, went_back: bool) -> None:
    """他点过用新的，后来自己也这么说：Bot 再说原来的，先问。中间他自己说回过原来的，那一回点的就不再管了：Bot 再说原来的，照平常的换。"""
    his, mail, mine, theirs = KINDS[kind]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, "new")
    run(world, *([said(10, f"我：{his}")] if went_back else []), said(11, f"我：{mail}"), said(12, f"desk-bot：{his}"))
    assert live(world) == (mine if went_back else theirs) and len(asking(world)) == (0 if went_back else 1)


@pytest.mark.parametrize("choice", ["new", "frozen", "both"])
@pytest.mark.parametrize("kind", ["a-date", "a-place"])
def test_answering_what_the_bot_brought_back(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, choice: str
) -> None:
    """点过用新的，Bot 又说回原来的，又问了他一遍：答哪样算哪样，Bot 再说输的那一边也不动。整本重建也一样。"""
    his, mail, mine, theirs = KINDS[kind]
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{mail}")]
    run(world, *packets)
    answer(world, 8, "new")
    packets.append(said(12, f"desk-bot：{his}"))
    run(world, packets[-1])
    answer(world, 14, choice)
    after = {"new": mine, "frozen": theirs, "both": mine | theirs}[choice]
    assert live(world) == after and asking(world) == []
    packets.append(said(16, f"desk-bot：{mail if choice == 'new' else his}"))
    run(world, packets[-1])
    both_ways(world, tmp_path, monkeypatch, packets, after, 1 if choice == "new" else 0)


@pytest.mark.parametrize("who", ["desk-bot：", MAIL], ids=["the-bot", "a-mail"])
@pytest.mark.parametrize("choice", ["new", "frozen"])
def test_moving_there_and_back_in_one_sentence_is_one_matter(world: World, choice: str, who: str) -> None:
    """后来是一句话说了两头的（“从甲转到乙”）：他否过“在乙”，说甲转走了的那一半也不算、不问；他点过用乙，说从乙转回甲的只问一回。"""
    his, mail, mine, theirs = KINDS["a-place"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, choice)
    run(world, said(12, f"{who}X1 票据从{'东岸证券转回海港银行' if choice == 'new' else '海港银行转到东岸证券'}了。"))
    assert live(world) == (theirs if choice == "new" else mine) and len(asking(world)) == (1 if choice == "new" else 0)


MOVE = "X1 票据从海港银行转到东岸证券了。"


@pytest.mark.parametrize(("his", "choice", "lost", "after", "questions"), [
    (IN, "frozen", OUT, {"海港银行"}, 0),  # 留海港：来信的后一半“转到东岸”、前一半“从海港转走了”都是他否过的
    (IN, "frozen", "X1 票据在东岸证券。", {"海港银行"}, 0),
    (IN, "new", IN, {"东岸证券"}, 1),
    ("X1 票据从东岸证券转走了。", "new", "X1 票据从东岸证券转走了。", {"东岸证券"}, 1),  # 只问了东岸还在不在，跟海港那一半没关系
    ("X1 票据从东岸证券转走了。", "frozen", "X1 票据在东岸证券。", set(), 0),
])
@pytest.mark.parametrize("who", ["desk-bot：", MAIL], ids=["the-bot", "a-mail"])
def test_a_letter_that_says_both_halves(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, his: str, choice: str, lost: str, after: set[str], questions: int, who: str
) -> None:
    """来信一句话说了两头（“从海港转到东岸”）：他定了以后，Bot、同事只念输的那一半，也换不回去。点以前晚到的也一样。"""
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{MOVE}")]
    run(world, *packets)
    answer(world, 8, choice)
    packets.append(said(6, f"我：{lost}"))
    run(world, packets[-1])
    assert live(world) == after and asking(world) == []
    packets.append(said(12, f"{who}{lost}"))
    run(world, packets[-1])
    both_ways(world, tmp_path, monkeypatch, packets, after, questions)


def test_the_half_he_was_asked_about_by_itself(world: World) -> None:
    """来信说从海港转到东岸，后一封说在松岚：前一封只剩“从海港转走了没有”在问。他点了留着，同事再说从海港转走了，海港照旧，只剩松岚还在问。"""
    run(world, said(1, f"我：{IN}"), said(5, f"{MAIL}{MOVE}"), said(6, f"{MAIL}X1 票据在松岚证券。"))
    named = {row["relation_id"]: (row["name"], row["state"]) for row in world.rows(
        "SELECT r.*, e.canonical_name AS name FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id")}
    (review,) = [row["review_id"] for row in world.rows("SELECT review_id, claims FROM review_queue WHERE decided_at IS NULL")
                 if named[json.loads(row["claims"])["new"]] == ("海港银行", "ended")]
    decide(world.at(datetime(2026, 11, 8, 9, 0, tzinfo=SHANGHAI)).settings, "prod", review, "frozen")
    assert live(world) == {"海港银行"} and len(asking(world)) == 1
    run(world, said(12, f"苗小禾：{OUT}"))
    assert live(world) == {"海港银行"} and len(asking(world)) == 1


@pytest.mark.parametrize("kind", ["a-date", "a-place"])
def test_what_he_took_over_a_frozen_one_holds_too(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """冻结着的是 Bot 说的，新的是他自己说的：他点了用新的。点以前 Bot 说过原来的（晚到），账不动；点完以后 Bot 再说原来的，先问。"""
    his, mail, _, theirs = KINDS[kind]
    run(world, said(1, f"desk-bot：{his}"))
    freeze(world.settings, "prod", [row["id"] for row in world.rows("SELECT fact_id AS id FROM facts UNION ALL SELECT relation_id FROM relations")])
    run(world, said(5, f"我：{mail}"))
    answer(world, 8, "new")
    run(world, said(6, f"desk-bot：{his}"))
    assert live(world) == theirs and asking(world) == []
    run(world, said(12, f"desk-bot：{his}"))
    assert live(world) == theirs and len(asking(world)) == 1


# ---------- 在对话里答的 ----------


@pytest.mark.parametrize("kind", ["a-date", "a-place"])
def test_an_answer_in_chat_counts_from_the_moment_he_said_it(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """同一天里：Bot 九点说过原来的，他十点半答了改，Bot 下午又说原来的。一晚上一起写账：照他答的改，下午那一句是答完以后的，先问。"""
    monkeypatch.setenv("JAVMEM_CHAT_ANSWERS", "on")
    his, mail, _, theirs = KINDS[kind]
    packets = [said(1, f"我：{his}"), said(5, f"{MAIL}{mail}")]
    run(world, *packets)
    packets.append(talk("2026-11-08", ("09:00", f"desk-bot：{his}"), ("10:30", f"desk-bot：要照来信改吗？（待确认 {code_of_open(world)}）"),
                        ("10:31", "我：对，改吧。"), ("15:00", f"desk-bot：{his}")))
    run(world, packets[-1])
    both_ways(world, tmp_path, monkeypatch, packets, theirs, 1)


def test_the_moment_of_an_answer_in_chat_is_kept(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """答“留原来的”：新说的那一条是他说那句话的时候不算的，不是写账的时候。"""
    monkeypatch.setenv("JAVMEM_CHAT_ANSWERS", "on")
    his, mail, *_ = KINDS["a-date"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    run(world, talk("2026-11-08", ("10:30", f"desk-bot：要照来信改吗？（待确认 {code_of_open(world)}）"), ("10:31", "我：不用改。")))
    (row,) = world.rows("SELECT superseded_at FROM facts WHERE value = '12-09'")
    (review,) = world.rows("SELECT answer, decided_at FROM review_queue")
    assert row["superseded_at"] == json.loads(review["answer"])["said_at"] == "2026-11-08T10:31:00+08:00" != review["decided_at"]


# ---------- 纯函数 ----------


def walked(*claims: tuple[str, object], at: int, takes_new: bool, was: str = "active", quoted: int = 1, rivals: tuple[str, ...] = ("海港",)
           ) -> list[TimelineSegment]:
    """照说的先后走一遍；第 at 天中午他定了第 quoted 处（从 0 数）说的那一句：用它（takes_new），或者留原来的。"""
    views: dict[str, list[RelationClaimView]] = {}
    for bank, claim in claims:
        views.setdefault(bank, []).append(claim)  # type: ignore[arg-type]
    asked: RelationClaimView = claims[quoted][1]  # type: ignore[assignment]
    if takes_new:
        for told in views.values():
            told[:] = [replace(claim, owner=True, external=False) if claim is asked else claim for claim in told]
    noon = claims[0][1].said_from_epoch + 86400 * at + 7200  # type: ignore[attr-defined]
    as_decided(views, [Decided(noon, takes_new, was, frozenset({asked.claim_id}), frozenset(rivals))])
    rejected = {} if takes_new else {asked.claim_id: (DAY + timedelta(days=at, hours=12)).astimezone().isoformat()}
    return relation_timeline(views, one_at_a_time=True, rejected=rejected)


STAY, MOVED = one(0, "海港", "active", "owner"), one(1, "东岸", "active", "outer")


def test_his_own_words_end_the_old_ruling() -> None:
    """点过用东岸，他后来自己说回海港：从他说的那天起，Bot 说海港就是平常的话。"""
    back = [one(5, "海港", "active", "owner"), one(6, "东岸", "active", "bot"), one(7, "海港", "active", "bot")]
    assert shape(walked(STAY, MOVED, *back, at=3, takes_new=True))[-1] == ("海港", 1, False, None, None, None)
    assert shape(walked(STAY, MOVED, *back[1:], at=3, takes_new=True))[-1] == ("海港", 1, False, None, "frozen_conflict", "东岸")


def test_the_winner_ending_ends_the_old_ruling_too() -> None:
    """点过用东岸，Bot 说从东岸转走了（没说去哪）：哪家都没有了；Bot 再说在海港，照算。"""
    segments = walked(STAY, MOVED, one(5, "东岸", "ended", "bot"), one(6, "海港", "active", "bot"), at=3, takes_new=True)
    assert shape(segments)[-1] == ("海港", 1, False, None, None, None)


def test_choosing_an_earlier_day_leaves_later_words_alone() -> None:
    """差在哪天开始的：点过更早的那天以后，Bot 再提它（写没写哪天都一样），照旧是 Bot 说的，不当外部内容。"""
    claims = [claim for _, claim in (one(0, "海港", "active", "owner", start="2031-01-20"), one(1, "海港", "active", "outer", start="2031-01-05"),
                                     one(5, "海港", "active", "bot"), one(6, "海港", "active", "bot", start="2031-01-20"))]
    views: dict[str, list[RelationClaimView]] = {"海港": list(claims)}  # type: ignore[arg-type]
    asked = claims[1]
    as_decided(views, [Decided(asked.said_from_epoch + 86400 * 2, True, "active", frozenset({asked.claim_id}), frozenset())])  # type: ignore[attr-defined]
    assert views == {"海港": claims}


def test_a_shared_sentence_goes_with_the_half_that_lost() -> None:
    """点以前 Bot 说过“从东岸转回海港了”（晚到）：两半一起排到那封信前面，东岸照旧是他点的。"""
    late = (one(2, "东岸", "ended", "bot", line="S2"), one(2, "海港", "active", "bot", line="S2"))
    segments = walked(STAY, MOVED, *late, at=3, takes_new=True)
    assert [segment.identity for segment in segments if not segment.closed] == ["东岸"]


def moments(*said_at: tuple[int, str]) -> tuple[Statement, ...]:
    return tuple(Statement(at * 60, f"t{at}", owner=who == "owner", external=who == "outer") for at, who in said_at)


def test_which_letter_he_was_asked_about() -> None:
    """他自己、外部最后说过原来的以后的头一封；Bot 中间念过的不算。原来那条的话都撤回了的，从头一封算。"""
    letters = moments((2, "outer"), (5, "outer"))
    for old, first in (((1, "owner"),), 2), (((1, "owner"), (3, "bot")), 2), (((1, "owner"), (3, "owner")), 5), (((1, "owner"), (3, "outer")), 5), ((), 2):
        letter = asked_letter(moments(*old), letters)  # type: ignore[arg-type]
        assert letter is not None and letter.epoch == first * 60
    assert asked_letter(moments((1, "owner")), ()) is None


spoken = st.lists(st.tuples(st.sampled_from(("海港", "东岸", "松岚")), st.sampled_from(("active", "active", "paused", "ended")),
                            st.sampled_from(("bot", "bot", "outer"))), max_size=6)


@given(before=st.lists(st.sampled_from(("owner", "bot", "outer")), max_size=4), later=spoken, state=st.sampled_from(("active", "paused")))
def test_nothing_said_before_the_click_changes_what_he_chose(before: list[str], later: list[tuple[str, str, str]], state: str) -> None:
    """点用东岸以前，谁、几回说过还在海港都一样；点以后的话照旧一句句算：跟点以前没人说过的那本账，现在现行的一模一样。"""
    def standing(*middle: tuple[str, object]) -> list[tuple[str, str, str | None]]:
        after = [one(20 + number, *claim) for number, claim in enumerate(later)]
        segments = walked(STAY, MOVED, *middle, *after, at=19, takes_new=True)
        return sorted((segment.identity, segment.state, segment.pending) for segment in segments if not segment.closed)

    assert standing(*(one(2 + number, "海港", state, who) for number, who in enumerate(before))) == standing()


def test_facts_group_is_untouched_without_rulings() -> None:
    """没定过的组，写账那一步照原样传过去（组一大，省下的就是这一步）。"""
    from javmem.application.extraction.write import LedgerWriter

    writer = LedgerWriter.__new__(LedgerWriter)
    writer._fact_rulings = {}
    facts = [GroupFact("FA", moments((1, "owner")), False), GroupFact("FB", moments((2, "outer")), False)]
    assert writer._vouched(facts, {}) == (facts, {})


def test_everything_arriving_at_once_is_the_same(world: World) -> None:
    """他点完以后，晚到的几包一起写：和一包一包写一样。"""
    his, mail, _, theirs = KINDS["a-date"]
    run(world, said(1, f"我：{his}"), said(5, f"{MAIL}{mail}"))
    answer(world, 8, "new")
    deliver(world, said(6, f"desk-bot：{his}"), said(7, f"苗小禾：{his}"), said(9, f"desk-bot：{his}"))
    write(world, literal).close()
    assert live(world) == theirs and len(asking(world)) == 1
    run(world, THIRD)
    assert live(world) == theirs and len(asking(world)) == 2
