"""主人亲口说的关系和外部内容说的，都写了日子的几种先后（H3.23 A9 的复核）：外部内容写的日子不拿来压主人的话。

以前：邮件说“11 月 3 日起在东岸证券”，主人后来说“11 月 1 日起就在海港银行”，主人的话当成旧事、不现行也不问；邮件随口写一个更早的日子，
主人说的开始日子就变了；邮件说过在东岸，Bot 再补一句“9 月 1 日起在东岸”，主人说的海港写成 11 月 1 日到 9 月 1 日。例子都是编的。后一半
随机造：一组说法里去掉外部内容走一遍、带着外部内容走一遍，主人亲口说的、现行的那几段要一样。
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from helpers import SHANGHAI, World, as_json
from hypothesis import example, given
from hypothesis import strategies as st
from test_owner_words_relations import asked_of_him, open_pairs, rows
from test_relations_write import view
from test_relcheck import BANK, BROKER, NOTE, relation
from test_write import day_packet, write

from javmem.application.query.tools import relation_at
from javmem.domain.extraction.merge import (
    EARLIER,
    RelationClaimView,
    TimelineSegment,
    relation_timeline,
    summarize_segment,
)

MAIL = "desk-bot：[外部:邮件] 行里来信，"
SONG = {"key": "e31", "mention": "松岚证券", "name": "松岚证券", "type": "公司或机构"}


def dated(window) -> dict[str, object]:  # noqa: ANN001
    """X1 票据在哪家；“11 月 3 日起”“11 月 4 日止”照写；写着“从海港银行”的已结束，写着“先停”的是暂停。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        for bank in (BANK, BROKER, SONG):
            name = str(bank["name"])
            if name not in text:
                continue
            fields: dict[str, object] = {"state": "已结束"} if f"从{name}" in text else {"state": "暂停"} if "先停" in text else {}
            for mark, field in (("起", "valid_from"), ("止", "valid_to")):
                if day := re.search(rf"(\d+) 月 (\d+) 日{mark}", text):
                    fields.update({field: f"2026-{int(day[1]):02d}-{int(day[2]):02d}", "time_precision": "day"})
            found.append(relation(NOTE, "托管于", bank, (line.ref, text), **fields))
    return {"entities": [NOTE, BANK, BROKER, SONG], "facts": [], "relations": found}


def told(world: World, *lines: tuple[str, str]) -> list[tuple[str, str, str, str | None, str | None]]:
    """按天说几句，一天一包、一包写一回账；看现在的样子：(哪一家, 现行 / 等着 / 结束, 状态, 哪天起, 哪天止)。"""
    for day, line in lines:
        world.drop("inbox/desk-bot", day_packet(day, line))
        world.intake()
        write(world, dated).close()
    return sorted((row["where"], "等着" if row["status"] == "pending" else "结束" if row["state"] == "ended" else "现行", row["state"],
                   row["valid_from"], row["valid_to"]) for row in rows(world))


def test_a_mail_with_a_later_date_does_not_turn_the_owners_words_into_history(world: World) -> None:
    """邮件先说“11 月 3 日起在东岸”，主人后说“11 月 1 日起就在海港”：分不清主人在说现在还是在说以前，他的话照算，邮件那一处留着问。"""
    assert told(world, ("2026-11-05", f"{MAIL}X1 票据 11 月 3 日起放在东岸证券。"), ("2026-11-07", "我：X1 票据 11 月 1 日起就在海港银行。")) == [
        ("东岸证券", "等着", "active", "2026-11-03", None), ("海港银行", "现行", "active", "2026-11-01", None)]
    assert open_pairs(world) == [("海港银行", "东岸证券")]


def test_a_mail_saying_it_ended_does_not_swallow_the_owner_saying_it_is_there(world: World) -> None:
    """邮件先说“11 月 4 日从海港转走了”，主人后说“11 月 1 日起一直在海港”：不并进邮件说的那一段，主人的话照算，邮件那一处留着问。"""
    assert told(world, ("2026-11-05", f"{MAIL}X1 票据 11 月 4 日止从海港银行转走了。"), ("2026-11-07", "我：X1 票据 11 月 1 日起一直在海港银行。")) == [
        ("海港银行", "现行", "active", "2026-11-01", None), ("海港银行", "等着", "ended", None, "2026-11-04")]
    assert open_pairs(world) == [("海港银行", "海港银行（已结束）")]


@pytest.mark.parametrize("his_first", [True, False])
@pytest.mark.parametrize(("since", "filled"), [("11 月 20 日", None), ("11 月 2 日", "2026-11-02"), ("10 月 1 日", "2026-10-01")])
def test_a_mail_cannot_say_it_began_after_he_said_it_was_there(world: World, since: str, filled: str | None, his_first: bool) -> None:
    """主人 11 月 2 日说在海港（没写哪天起），邮件补了哪天起：早的、当天的补上，比他说那天还晚的不补——不然问“11 月 10 日在哪家”，答没有。"""
    his, mail = ("2026-11-02", "我：X1 票据在海港银行。"), f"{MAIL}X1 票据 {since}起在海港银行。"
    found = told(world, his, ("2026-11-05", mail)) if his_first else told(world, ("2026-11-01", mail), his)
    assert found == [("海港银行", "现行", "active", filled, None)] and open_pairs(world) == []
    got = as_json(relation_at({"entity": "X1 票据", "relation": "托管于", "at": "2026-11-10"}, settings=replace(world.settings, caller="desk-bot")))
    assert [item["relation"]["object"]["name"] for item in got["items"]] == ["海港银行"]


def test_a_start_day_a_mail_made_up_does_not_turn_another_mail_into_history(world: World) -> None:
    """邮件说 11 月 20 日起在海港（他 2 日就说在），又一封说 11 月 10 日起在东岸：东岸不算“海港以前的事”，跟他说的对不上，先问。"""
    told(world, ("2026-11-02", "我：X1 票据在海港银行。"), ("2026-11-05", f"{MAIL}X1 票据 11 月 20 日起在海港银行。"),
         ("2026-11-06", f"{MAIL}X1 票据 11 月 10 日起在东岸证券。"))
    assert open_pairs(world) == [("海港银行", "东岸证券")]


def test_two_mails_moving_it_away_do_not_swallow_the_owner_either(world: World) -> None:
    """邮件说在海港、隔天又说在东岸，主人后来说“11 月 4 日起在海港”：不归进邮件自己换掉的那一段，照主人说的。"""
    found = told(world, ("2026-11-05", f"{MAIL}X1 票据在海港银行。"), ("2026-11-06", f"{MAIL}X1 票据在东岸证券。"),
                 ("2026-11-07", "我：X1 票据 11 月 4 日起在海港银行。"))
    assert [one for one in found if one[1] == "现行"] == [("海港银行", "现行", "active", "2026-11-04", None)] and open_pairs(world) == []


@pytest.mark.parametrize("mail", ["X1 票据 11 月 4 日止从海港银行转走了。", "X1 票据在东岸证券。"], ids=["ended", "moved"])
def test_a_stint_of_the_bots_that_only_a_mail_ended_does_not_swallow_the_owner(world: World, mail: str) -> None:
    """Bot 说在海港，邮件说转走了（到别家去了），主人后来说“11 月 1 日起一直在海港”：那一段只是邮件说它结束的，主人的话不并进去，海港
    现行。"""
    found = told(world, ("2026-11-02", "desk-bot：X1 票据在海港银行。"), ("2026-11-05", f"{MAIL}{mail}"),
                 ("2026-11-07", "我：X1 票据 11 月 1 日起一直在海港银行。"))
    assert [one for one in found if one[1] == "现行"] == [("海港银行", "现行", "active", "2026-11-01", None)]


def test_the_bot_telling_an_older_stint_does_not_end_the_owners_words(world: World) -> None:
    """主人：11 月 1 日起在海港。邮件：在东岸（在问）。Bot：9 月 1 日起在东岸。Bot 说的是更早的事，只补历史，海港照旧现行、照旧在问；以前
    海港写成 11 月 1 日到 9 月 1 日。"""
    assert told(world, ("2026-11-02", "我：X1 票据 11 月 1 日起在海港银行。"), ("2026-11-05", f"{MAIL}X1 票据在东岸证券。"),
                ("2026-11-07", "desk-bot：X1 票据 9 月 1 日起在东岸证券。")) == [
        ("东岸证券", "等着", "active", None, None), ("东岸证券", "结束", "ended", "2026-09-01", "2026-11-01"),
        ("海港银行", "现行", "active", "2026-11-01", None)]
    assert open_pairs(world) == [("海港银行", "东岸证券")]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (("我：X1 票据 11 月 1 日起在海港银行。", f"{MAIL}X1 票据 6 月 1 日起在海港银行。"), ("active", "2026-11-01", None)),
        ((f"{MAIL}X1 票据 6 月 1 日起在海港银行。", "我：X1 票据 11 月 1 日起在海港银行。"), ("active", "2026-11-01", None)),
        (("我：X1 票据在海港银行。", f"{MAIL}X1 票据 6 月 1 日起在海港银行。"), ("active", "2026-06-01", None)),  # 主人没写，邮件补上的算
        (("我：X1 票据在海港银行，先停。", f"{MAIL}X1 票据在海港银行。"), ("paused", None, None)),
        (("我：X1 票据在海港银行，先停。", "desk-bot：X1 票据在海港银行。"), ("active", None, None)),  # Bot 自己说的照旧
        (("我：X1 票据 11 月 1 日止从海港银行转走了。", f"{MAIL}X1 票据 10 月 1 日起、11 月 20 日止在海港银行，从海港银行转走了。"),
         ("ended", "2026-10-01", "2026-11-01")),
    ],
    ids=["start", "start-mail-first", "start-filled-in", "paused", "paused-bot", "end"],
)
def test_mails_do_not_change_the_dates_the_owner_gave(
    world: World, lines: tuple[str, str], expected: tuple[str, str | None, str | None]
) -> None:
    """算数的那一条照主人说的（邮件说早了的、当它还在做的另外问他，D322，见 test_asked_first）。"""
    (row,) = [one for one in told(world, ("2026-11-21", lines[0]), ("2026-11-22", lines[1])) if one[1] != "等着"]
    assert row[2:] == expected


def test_a_date_a_mail_gave_does_not_reorder_other_mails_either(world: World) -> None:
    """主人：11 月 1 日起在海港。邮件：6 月 1 日起就在海港（问主人）；又一封：9 月 1 日起在东岸。海港照主人写的 11 月 1 日算，东岸说的是
    那以前的事，只补历史，不问。"""
    assert told(world, ("2026-11-02", "我：X1 票据 11 月 1 日起在海港银行。"), ("2026-11-05", f"{MAIL}X1 票据 6 月 1 日起在海港银行。"),
                ("2026-11-07", f"{MAIL}X1 票据 9 月 1 日起在东岸证券。")) == [
        ("东岸证券", "结束", "ended", "2026-09-01", "2026-11-01"), ("海港银行", "现行", "active", "2026-11-01", None),
        ("海港银行", "等着", "active", "2026-06-01", None)]
    assert open_pairs(world) == [("海港银行", "海港银行")]


@pytest.mark.parametrize(("first", "then"), [("desk-bot", "我"), ("我", "desk-bot"), ("我", "我")])
def test_a_date_a_mail_added_does_not_hold_back_what_is_said_later(world: World, first: str, then: str) -> None:
    """先说在海港、没写日子，邮件补了“11 月 5 日起”；后来主人（Bot）说“11 月 1 日起在东岸”：照没写日子算，后说的顶掉，不当旧事。"""
    found = told(world, ("2026-11-04", f"{first}：X1 票据在海港银行。"), ("2026-11-06", f"{MAIL}X1 票据 11 月 5 日起在海港银行。"),
                 ("2026-11-07", f"{then}：X1 票据 11 月 1 日起在东岸证券。"))
    assert [(where, live) for where, live, *_ in found] == [("东岸证券", "现行"), ("海港银行", "结束")]


def test_a_place_only_a_mail_dated_is_not_ended_before_it_began(world: World) -> None:
    """邮件说 11 月 5 日起在东岸（等主人定），Bot 说 11 月 1 日起在松岚、顶掉了它：东岸哪天没的不知道，不写成 11 月 1 日。"""
    found = told(world, ("2026-11-02", "我：X1 票据在海港银行。"), ("2026-11-06", f"{MAIL}X1 票据 11 月 5 日起在东岸证券。"),
                 ("2026-11-07", "desk-bot：X1 票据 11 月 1 日起在松岚证券。"))
    assert found == [("东岸证券", "结束", "ended", "2026-11-05", None), ("松岚证券", "现行", "active", "2026-11-01", None),
                     ("海港银行", "结束", "ended", None, "2026-11-01")]


# ---------- 随机造 ----------

BANKS = ("海港", "东岸", "松岚")
DAY = date(2031, 3, 1)
days = st.none() | st.integers(-12, 12)
one_claim = st.tuples(st.sampled_from(BANKS), st.sampled_from(("active", "active", "active", "paused", "ended")),
                      st.sampled_from(("owner", "owner", "bot", "outer", "outer")), days, days)


def claims_of(told: list[tuple[str, str, str, int | None, int | None]]) -> dict[str, list[RelationClaimView]]:
    """一天说一处，早上十点：(哪一家, 状态, 谁说的, 哪天起, 哪天止)，日子是离第一天几天；止早于起的不要止。"""
    members: dict[str, list[RelationClaimView]] = {}
    for number, (bank, kind, who, start, end) in enumerate(told):
        if start is not None and end is not None and end < start:
            end = None
        day = DAY + timedelta(days=number)
        claim = view(f"c{number:02d}", day.isoformat(), kind,
                     **{name: (DAY + timedelta(days=at)).isoformat() for name, at in (("start", start), ("end", end)) if at is not None})
        members.setdefault(bank, []).append(replace(claim, owner=who == "owner", external=who == "outer", said_from_epoch=ten(day)))
    return members


def ten(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 10, tzinfo=SHANGHAI).timestamp())


def walk(members: dict[str, list[RelationClaimView]], one: bool, **decided) -> list[TimelineSegment]:  # noqa: ANN003
    return relation_timeline(members, one_at_a_time=one, **decided)


def without_outside(members: dict[str, list[RelationClaimView]]) -> dict[str, list[RelationClaimView]]:
    left = {bank: [claim for claim in claims if not claim.external] for bank, claims in members.items()}
    return {bank: claims for bank, claims in left.items() if claims}


def standing(segments: list[TimelineSegment]) -> dict[str, TimelineSegment]:
    """现在现行的：没结束、没被顶掉、不等主人定。"""
    return {one.identity: one for one in segments if not one.closed and one.superseded_by is None and one.pending is None}


@given(told=st.lists(one_claim.filter(lambda one: one[2] != "bot"), min_size=1, max_size=7), one=st.booleans())
@example(told=[("东岸", "active", "outer", 3, None), ("海港", "active", "owner", 1, None)], one=True)
@example(told=[("海港", "ended", "outer", None, 4), ("海港", "active", "owner", 1, None)], one=False)
@example(told=[("海港", "active", "owner", 1, None), ("东岸", "active", "outer", None, None), ("东岸", "active", "bot", -9, None)], one=True)
@example(told=[("海港", "active", "owner", 5, None), ("东岸", "active", "outer", None, None), ("松岚", "active", "owner", -3, None)], one=True)
@example(told=[("海港", "active", "owner", None, None), ("海港", "active", "outer", 5, None), ("松岚", "active", "owner", -3, None)], one=True)
@example(told=[("东岸", "active", "outer", None, None), ("海港", "active", "owner", None, None), ("东岸", "active", "owner", 0, None)], one=True)
@example(told=[("松岚", "active", "outer", None, None), ("东岸", "active", "owner", None, None), ("松岚", "active", "bot", 0, None),
               ("松岚", "active", "owner", 0, None)], one=True)
@example(told=[("东岸", "active", "outer", None, 0), ("东岸", "ended", "owner", 0, None), ("东岸", "active", "owner", 0, None)], one=False)
@example(told=[("海港", "active", "outer", None, None), ("海港", "ended", "owner", None, 4), ("海港", "active", "owner", 0, 3)], one=False)
@example(told=[("东岸", "active", "owner", None, None), ("东岸", "active", "outer", 1, None), ("海港", "active", "owner", 0, None),
               ("东岸", "active", "owner", 0, None)], one=True)
@example(told=[("海港", "active", "outer", None, None), ("东岸", "active", "outer", None, None), ("海港", "active", "outer", None, None),
               ("东岸", "active", "owner", 0, None),
               ("东岸", "active", "owner", 0, 0), ("海港", "active", "owner", -1, None)], one=True)
def test_the_owners_words_stand_as_if_there_were_no_mails(told, one) -> None:  # noqa: ANN001
    """带着外部内容走一遍，主人亲口说的、现行的那几段，和没有外部内容时一样：都还现行；主人写过哪天开始的，外部内容写的日子不算；最后
    是主人说的先停、生效，外部内容改不了。掺了 Bot 的不这样比：外部内容顶得掉 Bot 说的，绕一圈以后主人的话落在哪一段可能跟着变。"""
    members = claims_of(told)
    now = standing(walk(members, one))
    for bank, segment in standing(walk(without_outside(members), one)).items():
        if not segment.owned:
            continue
        assert bank in now and now[bank].owned
        assert {claim.claim_id for claim in segment.members if claim.owner} <= {claim.claim_id for claim in now[bank].members}
        after = summarize_segment(now[bank].members)
        if mine := [claim.start for claim in segment.members if claim.owner and claim.start is not None]:
            assert date.fromisoformat(str(after.valid_from)) <= min(mine)
            assert after.valid_from in {claim.valid_from for claim in now[bank].members if not claim.external}
        if segment.members[-1].owner:
            assert after.state == segment.members[-1].state


@given(told=st.lists(one_claim.filter(lambda one: one[2] != "outer"), min_size=1, max_size=5),
       later=st.lists(one_claim.map(lambda one: (*one[:2], "outer", *one[3:])), min_size=1, max_size=4), one=st.booleans())
def test_nothing_outside_says_afterwards_unseats_the_owner(told, later, one) -> None:  # noqa: ANN001
    """主人、Bot 都说完了，外部内容再说什么、写什么日子：主人亲口说的、现行的都还现行，日子不变。"""
    was = standing(walk(claims_of(told), one))
    now = standing(walk(claims_of([*told, *later]), one))
    for bank, segment in was.items():
        if segment.owned:
            assert bank in now and {claim.claim_id for claim in segment.members} <= {claim.claim_id for claim in now[bank].members}
            before, after = summarize_segment(segment.members), summarize_segment(now[bank].members)
            assert before.valid_from in (None, after.valid_from)


@given(told=st.lists(one_claim.filter(lambda one: one[2] != "outer"), min_size=1, max_size=5),
       later=st.lists(st.tuples(st.sampled_from(BANKS), st.sampled_from(("active", "paused", "ended"))), min_size=1, max_size=5), one=st.booleans())
def test_nothing_outside_says_is_dropped_without_asking(told, later, one) -> None:  # noqa: ANN001
    """主人、Bot 都说完了，外部内容再说主人那一条结束了、停了、又在做了（没写日子）：最后说的那一回跟主人说的不一样就在问，一样就没在问
    （D322）。主人说过以后 Bot 又改了说法的不看：外部再说照旧算。"""
    was = standing(walk(claims_of(told), one))
    segments = walk(claims_of([*told, *((bank, kind, "outer", None, None) for bank, kind in later)]), one)
    for bank, segment in was.items():
        said = [number for number, (name, _) in enumerate(later) if name == bank]
        if segment.owned and segment.said_so and said:
            kind, name = later[said[-1]][1], f"c{len(told) + said[-1]:02d}"
            (pending,) = [one.pending for one in segments if name in {claim.claim_id for claim in one.members}]
            assert (pending == "frozen_conflict") == (kind != segment.state)


@given(told=st.lists(one_claim, min_size=1, max_size=7), one=st.booleans())
@example(told=[("海港", "active", "outer", 1, None), ("海港", "active", "bot", None, None), ("东岸", "active", "owner", 0, None)], one=True)
@example(told=[("东岸", "active", "outer", None, 0), ("东岸", "active", "outer", None, 1), ("东岸", "active", "owner", 0, None)], one=False)
def test_the_questions_make_sense_with_dates_too(told, one) -> None:  # noqa: ANN001
    """写不写日子都一样：每处说法正好在一段里；同一时间一个的组最多一条现行；问的总是外部说的对着主人说的、那一条还算数的，真的不一样；
    在哪家、现在怎么样（结束了、停了、又在做了）、哪天开始的，一样最多问一条；结束日子不早于开始日子。"""
    members = claims_of(told)
    segments = walk(members, one)
    assert sorted(claim.claim_id for segment in segments for claim in segment.members) == [f"c{n:02d}" for n in range(len(told))]
    if one:
        assert len(standing(segments)) <= 1
    asked = []
    for segment in segments:
        if segment.cut is not None and segment.cut[0] is not None and segment.cut[2] is None:
            start = summarize_segment(segment.members, segment.cut[0]).valid_from
            assert start is None or start <= segment.cut[0]
        if segment.pending is None:
            assert segment.conflict_with is None
            continue
        against = segments[segment.conflict_with]
        assert segment.pending == "frozen_conflict" and asked_of_him(segment, against) and segment.outside
        asked.append((against.identity, "where" if segment.identity != against.identity else "since" if segment.differs == EARLIER else "state"))
        if segment.identity == against.identity:
            mine, theirs = summarize_segment(against.members), summarize_segment(segment.members)
            assert str(theirs.valid_from) < str(mine.valid_from) if segment.differs == EARLIER else theirs.state != mine.state
    assert len(asked) == len(set(asked))


@given(told=st.lists(one_claim.map(lambda one: (*one[:2], "outer" if one[2] == "outer" else "bot", *one[3:])), min_size=1, max_size=7),
       one=st.booleans())
@example(told=[("海港", "paused", "bot", None, None), ("海港", "active", "outer", None, None)], one=True)
def test_without_the_owners_words_mails_count_as_before(told, one) -> None:  # noqa: ANN001
    """没有主人亲口说的：外部内容照说的先后、日子算，和当成 Bot 说的走出来一样。"""
    def whole(segments: list[TimelineSegment]) -> list[tuple[object, ...]]:
        return [(segment.identity, sorted(claim.claim_id for claim in segment.members), segment.closed, segment.superseded_by, segment.cut,
                 segment.pending, summarize_segment(segment.members)) for segment in segments]

    members = claims_of(told)
    assert whole(walk(members, one)) == whole(walk({bank: [replace(claim, external=False) for claim in claims]
                                                    for bank, claims in members.items()}, one))


@given(told=st.lists(one_claim, min_size=2, max_size=7), pick=st.integers(0, 6), one=st.booleans())
@example(told=[("海港", "active", "owner", 1, None), ("海港", "active", "outer", 0, None), ("海港", "paused", "owner", None, None)], pick=0, one=False)
@example(told=[("海港", "active", "outer", None, 0), ("东岸", "active", "owner", None, None), ("海港", "active", "owner", 0, None)], pick=0, one=True)
def test_what_the_owner_turned_down_never_stands(told, pick, one) -> None:  # noqa: ANN001
    """挑一处在问的，当主人答了“留原来的”：它不再问、不算数，主人说的照没有外部内容时一样；外部又说一遍一样的（问的不是哪天开始的，就不写
    日子），不再问。"""
    members = claims_of(told)
    waiting = [segment for segment in walk(members, one) if segment.pending == "frozen_conflict"]
    if not waiting:
        return
    chosen = waiting[pick % len(waiting)]
    when = datetime.combine(DAY + timedelta(days=len(told) - 1), datetime.min.time(), SHANGHAI).replace(hour=20).isoformat()
    rejected = {claim.claim_id: when for claim in chosen.members}
    said = set(rejected)
    segments = walk(members, one, rejected=rejected)
    for segment in segments:
        if said & {claim.claim_id for claim in segment.members}:  # 那一段里跟主人说的正好一样的几句，接在主人那一段上
            assert segment.pending is None and (segment.closed or segment.owned)
    kept = standing(segments)
    if all(who != "bot" for _, _, who, _, _ in told):
        for bank, segment in standing(walk(without_outside(members), one)).items():
            assert not segment.owned or bank in kept
    day = DAY + timedelta(days=len(told))
    name, mine = f"c{len(told):02d}", kept.get(chosen.identity)
    again = (view(name, day.isoformat(), mine.state, start=chosen.members[-1].valid_from) if chosen.differs == EARLIER and mine is not None
             else view(name, day.isoformat(), chosen.differs or "active"))
    again = replace(again, external=True, said_from_epoch=ten(day))
    more = {**members, chosen.identity: [*members[chosen.identity], again]}
    assert [segment.identity for segment in walk(more, one, rejected=rejected) if segment.pending] == [
        segment.identity for segment in segments if segment.pending]
