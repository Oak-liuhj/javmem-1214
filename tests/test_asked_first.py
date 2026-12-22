"""外部内容说的，和主人说过、点过的对不上，一律先问他（D322，主人 12-12 选择卡；关系这边）。

同一条关系，主人说了在哪家、邮件说在别家的，以前就先问（A9）。这里是说的就是那一条、差在别处的三种：邮件说先停了、主人说先停邮件又当它还
在做、邮件把开始的日子说早了。主人说的照旧算，邮件说的先放着问；点了“照邮件改”才改，点了“留原来的”，同一个说法以后不再问。例子都是编的
（X1 票据放在哪家）。
"""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import World, as_json
from test_owner_words import mail_packet
from test_owner_words_dates import MAIL, dated
from test_owner_words_decided import rebuilt, walked, where
from test_owner_words_relations import gathered, open_pairs, open_review, rows, shape
from test_owner_words_relations import run as run_mail
from test_owner_words_relations import told as one
from test_relations_soft import apply, judged
from test_write import day_packet, write

from javmem.application.extraction.soft.find import find_cases
from javmem.application.extraction.write import EXPIRY_ACTIONS, KEEP_BOTH, KEEP_FROZEN, OWNER_WORDS
from javmem.application.governance.review import EXPIRE_DAYS, decide, freeze, remind
from javmem.application.query.pending import OWNER_WORDS_ASK
from javmem.application.query.tools import entity_card
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.interfaces.commands.cli import main

IN, PAUSED = "X1 票据在海港银行。", "X1 票据在海港银行，先停一下。"
FROM_NOV, FROM_JUNE = "X1 票据 11 月 1 日起在海港银行。", "X1 票据 6 月 1 日起在海港银行。"
# 哪一种：(主人说的, 邮件说的, 主人说的算什么样, 邮件说的是什么样)，样子是 (状态, 哪天起)
KINDS = {
    "pause": (IN, PAUSED, ("active", None), ("paused", None)),
    "resume": (PAUSED, IN, ("paused", None), ("active", None)),
    "earlier": (FROM_NOV, FROM_JUNE, ("active", "2026-11-01"), ("active", "2026-06-01")),
}


def filled(world: World, *packets: str) -> None:
    """一包写一回账。说先停的都先过软变化那一道（J4.5，L3 标了暂停的都算说得不干脆）：模型判成“暂停”，才放出来。"""
    for packet in packets:
        world.drop("inbox/desk-bot", packet)
        world.intake()
        write(world, dated).close()
        if world.rows("SELECT 1 FROM review_queue WHERE kind = 'soft_change' AND decided_at IS NULL"):
            with closing(connect_readonly(world.settings.library("prod").db_path)) as conn:
                case = max(find_cases(conn).cases, key=lambda one: one.said_at)  # 刚来的这一包里的
            judged(world, case, "B")
            apply(world)


def told(world: World, *said: tuple[str, str]) -> None:
    """按天说几句，一天一包。"""
    filled(world, *(day_packet(day, line) for day, line in said))


def lines(kind: str) -> tuple[tuple[str, str], tuple[str, str]]:
    return ("2026-11-02", f"我：{KINDS[kind][0]}"), ("2026-11-05", f"{MAIL}{KINDS[kind][1]}")


def now(world: World) -> dict[str, list[tuple[str, str | None]]]:
    """现行的、等着主人定的、不算的，各是什么样：(状态, 哪天起)。"""
    found: dict[str, list[tuple[str, str | None]]] = {}
    for row in rows(world):
        live = "等着" if row["status"] == "pending" else "不算" if row["state"] == "ended" else "现行"
        found.setdefault(live, []).append((row["state"], row["valid_from"]))
    return found


def asked(world: World) -> list[tuple[tuple[str, str | None], tuple[str, str | None]]]:
    """没处理的冲突，两边各是什么样。"""
    looks = {row["relation_id"]: (row["state"], row["valid_from"]) for row in rows(world)}
    claims = [json.loads(row["claims"]) for row in world.rows("SELECT claims FROM review_queue WHERE decided_at IS NULL ORDER BY review_id")]
    return [(looks[one["frozen"]], looks[one["new"]]) for one in claims]


def after(kind: str, choice: str) -> dict[str, list[tuple[str, str | None]]]:
    """主人点了以后：照邮件改的，只有一条、照邮件说的；不然照主人说的，邮件那一处留着、不算。"""
    mine, mail = KINDS[kind][2:]
    return {"现行": [mail]} if choice == "new" else {"现行": [mine], "不算": [("ended", mail[1])]}


def answer(world: World, choice: str) -> None:
    decide(world.next_morning().settings, "prod", open_review(world), choice)


@pytest.mark.parametrize("kind", list(KINDS))
def test_the_owners_words_hold_until_he_answers(world: World, kind: str) -> None:
    told(world, *lines(kind))
    mine, mail = KINDS[kind][2:]
    assert now(world) == {"现行": [mine], "等着": [mail]} and asked(world) == [(mine, mail)]


@pytest.mark.parametrize("choice", ["new", "frozen", "both"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_his_answer_counts_from_then_on(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, choice: str) -> None:
    """照邮件改、留原来的、两边都留（停没停、哪天开始的，没法两样都算，照主人说的）；又来一封一样的不再问；整本重建也一样。"""
    told(world, *lines(kind))
    answer(world, choice)
    assert now(world) == after(kind, choice) and asked(world) == []
    again = ("2026-11-07", lines(kind)[1][1])
    told(world, again)
    assert now(world) == after(kind, choice) and asked(world) == []
    assert len(world.rows("SELECT 1 FROM review_queue WHERE kind = 'frozen_conflict'")) == 1
    fresh = rebuilt(world, tmp_path, monkeypatch, *(day_packet(day, line) for day, line in (*lines(kind), again)), fill=filled)
    assert now(fresh) == after(kind, choice) and asked(fresh) == []


@pytest.mark.parametrize("expires", [KEEP_BOTH, KEEP_FROZEN], ids=["both-as-now", "his-words"])
@pytest.mark.parametrize("what", ["a-place", "a-date", "gone"])
def test_what_nobody_answers_for_30_days_is_one_switch(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str, expires: str
) -> None:
    """30 天没人点，怎么算是一个开关（write.EXPIRY_ACTIONS 的 OWNER_WORDS）：现在是两边都留，换成照主人说的算，在哪家、哪一天、他说结束了的都跟着
    变，不用改别处；以后再来一封一样的不另问，整本重建也一样。"""
    from test_asked_first_facts import places, run, said, values

    monkeypatch.setitem(EXPIRY_ACTIONS, OWNER_WORDS, expires)
    mine, mail, look, stands, other = {
        "a-place": (IN, "X1 票据在东岸证券。", places, {"海港银行": ["现行"], "东岸证券": ["现行"]}, {"海港银行": ["现行"], "东岸证券": ["结束"]}),
        "a-date": ("青柚那批瓷砖 12-03 到港。", "青柚那批瓷砖 12-09 到港。", values, {"12-03": "现行", "12-09": "现行"}, {"12-03": "现行", "12-09": "过去"}),
        "gone": (None, IN, places, {"海港银行": ["结束", "结束"]}, {"海港银行": ["结束", "结束"]})}[what]
    packets = [said(1, f"我：{mine}") if mine else said(1, "我：X1 票据 11 月 1 日从海港银行转走了。"), said(5, f"{MAIL}{mail}")]

    def fill(target: World, *lines: str) -> None:
        if mine is not None:
            return run(target, *lines)
        return filled(target, *lines)

    fill(world, *packets)
    (row,) = world.rows("SELECT created_at AS at FROM review_queue WHERE decided_at IS NULL")
    late = world.at(datetime.fromisoformat(str(row["at"])) + timedelta(days=EXPIRE_DAYS, minutes=1))
    assert len(remind(late.settings, "prod", force=True).expired) == 1
    after = stands if expires == KEEP_BOTH else other
    packets.append(day_packet("2026-12-20", f"{MAIL}{mail}"))
    for step in (lambda: None, lambda: fill(world, packets[-1])):
        step()
        assert look(world) == after and asked(world) == []
    fresh = rebuilt(world, tmp_path, monkeypatch, *packets, fill=fill)
    assert look(fresh) == after and asked(fresh) == []


@pytest.mark.parametrize("kind", list(KINDS))
def test_nobody_answering_leaves_the_owners_words(world: World, kind: str) -> None:
    """30 天没人管：停没停、哪天开始的没法两样都算，照主人说的，邮件那一处不算，以后再来一封一样的也不再问。"""
    told(world, *lines(kind))
    (row,) = world.rows("SELECT created_at AS at FROM review_queue WHERE decided_at IS NULL")
    late = world.at(datetime.fromisoformat(str(row["at"])) + timedelta(days=EXPIRE_DAYS, minutes=1))
    assert len(remind(late.settings, "prod", force=True).expired) == 1
    told(world, ("2026-12-20", lines(kind)[1][1]))
    assert now(world) == after(kind, "both") and asked(world) == []


@pytest.mark.parametrize("choice", [None, "new", "frozen", "both"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_what_he_froze_is_asked_about_too(world: World, kind: str, choice: str | None) -> None:
    """主人冻结着的那一条也一样；以前邮件说先停，冻结着的当场变成暂停。"""
    told(world, lines(kind)[0])
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    told(world, lines(kind)[1])
    mine, mail = KINDS[kind][2:]
    assert now(world) == {"现行": [mine], "等着": [mail]} and asked(world) == [(mine, mail)]
    if choice is not None:
        answer(world, choice)
        told(world, ("2026-11-07", lines(kind)[1][1]))
        assert now(world) == after(kind, choice) and asked(world) == []


def test_what_he_froze_counts_whoever_said_it(world: World) -> None:
    """冻结着的是 Bot 说的：邮件说先停，一样先问；Bot 又说还在海港，不算他答过，照旧问；他自己说了才不用问，冻结着的照旧。"""
    told(world, ("2026-11-02", f"desk-bot：{IN}"))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    told(world, ("2026-11-05", f"{MAIL}{PAUSED}"))
    assert now(world) == {"现行": [("active", None)], "等着": [("paused", None)]} and len(asked(world)) == 1
    told(world, ("2026-11-06", f"desk-bot：{IN}"))
    assert now(world) == {"现行": [("active", None)], "等着": [("paused", None)]} and len(asked(world)) == 1
    told(world, ("2026-11-07", f"我：{IN}"))
    assert now(world)["现行"] == [("active", None)] and asked(world) == []


@pytest.mark.parametrize("said", ["X1 票据 11 月 20 日起在海港银行。", IN], ids=["later", "undated"])
def test_only_an_earlier_day_is_asked_about(world: World, said: str) -> None:
    """邮件写的日子更晚的、没写的，碰不着主人说的，不问。"""
    told(world, ("2026-11-02", f"我：{FROM_NOV}"), ("2026-11-25", f"{MAIL}{said}"))
    assert now(world) == {"现行": [("active", "2026-11-01")]} and asked(world) == []


def test_after_the_bot_paused_it_a_mail_can_bring_it_back(world: World) -> None:
    """主人说在海港，Bot 后来说先停了：现在停着是 Bot 说的，邮件又说在，照旧算（和事实一样，D204）。"""
    told(world, ("2026-11-02", f"我：{IN}"), ("2026-11-03", f"desk-bot：{PAUSED}"), ("2026-11-05", f"{MAIL}{IN}"))
    assert now(world) == {"现行": [("active", None)]} and asked(world) == []


def test_only_the_last_thing_mails_said_is_asked(world: World) -> None:
    """一封说先停了，一封说转走了：只问后说的；又一封说还在海港的，跟主人说的一样了，不用问。"""
    told(world, ("2026-11-02", f"我：{IN}"), ("2026-11-05", f"{MAIL}{PAUSED}"), ("2026-11-06", f"{MAIL}X1 票据从海港银行转走了。"))
    assert asked(world) == [(("active", None), ("ended", None))] and now(world)["现行"] == [("active", None)]
    told(world, ("2026-11-07", f"{MAIL}{IN}"))
    assert asked(world) == [] and now(world)["现行"] == [("active", None)]


def test_a_question_about_the_day_waits_for_someone_to_name_a_day(world: World) -> None:
    """问哪天开始的：别的邮件提了一句在海港、没写日子，还得问；主人自己又说了哪天起，就不用问了。"""
    told(world, *lines("earlier"), ("2026-11-06", f"{MAIL}{IN}"))
    assert asked(world) == [(("active", "2026-11-01"), ("active", "2026-06-01"))]
    told(world, ("2026-11-08", f"我：{FROM_NOV}"))
    assert asked(world) == [] and now(world)["现行"] == [("active", "2026-11-01")]


def test_another_day_is_another_question(world: World) -> None:
    """否过“6 月 1 日起”，后来一封说 7 月 1 日起：说的是另一天，照问。"""
    told(world, *lines("earlier"))
    answer(world, "frozen")
    told(world, ("2026-11-07", f"{MAIL}X1 票据 7 月 1 日起在海港银行。"))
    assert asked(world) == [(("active", "2026-11-01"), ("active", "2026-07-01"))]


@pytest.mark.parametrize("first", ["earlier", "pause"])
def test_the_day_and_the_pause_are_answered_apart(world: World, first: str) -> None:
    """一封把日子说早了、一封说先停，哪封先来都一样：问两条，答一条不把另一条也答了。"""
    mails = [f"{MAIL}{FROM_JUNE}", f"{MAIL}{PAUSED}"]
    told(world, lines("earlier")[0], *zip(("2026-11-05", "2026-11-06"), mails if first == "earlier" else reversed(mails)))
    day, pause = (("active", "2026-11-01"), ("active", "2026-06-01")), (("active", "2026-11-01"), ("paused", None))
    assert sorted(asked(world), key=str) == sorted([day, pause], key=str)
    state = {row["relation_id"]: row["state"] for row in rows(world)}
    (number,) = [int(row["review_id"]) for row in world.rows("SELECT review_id, claims FROM review_queue WHERE decided_at IS NULL")
                 if state[json.loads(row["claims"])["new"]] == "active"]
    decide(world.next_morning().settings, "prod", number, "frozen")  # 先答哪天开始的
    assert asked(world) == [pause]


# ---------- 他点过的就当他自己说的 ----------


def test_taking_a_mails_word_over_a_frozen_one_counts_too(world: World) -> None:
    """冻结着的是 Bot 说的，没有主人亲口说的；主人点了用邮件说的那一家：从此是他定的，又一封说回原来那家，先问。"""
    run_mail(world, day_packet("2026-11-01", "desk-bot：X1 票据在海港银行。"))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    run_mail(world, mail_packet("2026-11-05", "X1 票据转到东岸证券了。"))
    answer(world, "new")
    assert where(world, "X1 票据") == {"海港银行": "结束", "东岸证券": "现行"}
    run_mail(world, mail_packet("2026-11-20", "X1 票据在海港银行。"))
    assert where(world, "X1 票据") == {"海港银行": "等着", "东岸证券": "现行"} and open_pairs(world) == [("东岸证券", "海港银行")]


def test_taking_the_bots_word_over_a_frozen_one_counts_too(world: World) -> None:
    """冻结着的海港，Bot 说东岸，主人点了用新的：东岸是他定的，邮件说回海港，先问。"""
    run_mail(world, day_packet("2026-11-01", "desk-bot：X1 票据在海港银行。"))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    run_mail(world, day_packet("2026-11-05", "desk-bot：X1 票据转到东岸证券了。"))
    answer(world, "new")
    run_mail(world, mail_packet("2026-11-20", "X1 票据在海港银行。"))
    assert where(world, "X1 票据") == {"海港银行": "等着", "东岸证券": "现行"}


def test_answering_a_not_so_firm_line_counts_too(world: World) -> None:
    """Bot 说在海港，邮件说可能要放到东岸，主人自己答了“改成新的”：从此是他定的，又一封说回海港，先问。"""
    run_mail(world, day_packet("2026-11-01", "desk-bot：X1 票据在海港银行。"),
             day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据可能要放到东岸证券。"))
    decide(world.next_morning().settings, "prod", open_review(world), "D")
    assert where(world, "X1 票据") == {"海港银行": "结束", "东岸证券": "现行"}
    run_mail(world, mail_packet("2026-11-20", "X1 票据在海港银行。"))
    assert where(world, "X1 票据") == {"海港银行": "等着", "东岸证券": "现行"}


def test_what_mails_said_before_he_froze_it_is_his_now(world: World) -> None:
    """一条全是邮件说的（先停过、又在做了），主人冻结了它：它自己那几句不算跟它对不上，又重算一遍也不变。"""
    told(world, ("2026-11-02", f"{MAIL}{PAUSED}"), ("2026-11-04", f"{MAIL}{IN}"))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    told(world, ("2026-11-06", f"{MAIL}{IN}"))
    assert now(world) == {"现行": [("active", None)]} and asked(world) == []


# ---------- 怎么问 ----------


@pytest.mark.parametrize("kind", list(KINDS))
def test_the_list_says_which_mail_and_which_sentence(world: World, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    """两边是同一条关系，差在停没停、哪天起：列出来要看得出差在哪，还要写是哪天、哪句话；Bot 看到的也一样（new 那一边的出处）。"""
    told(world, *lines(kind))
    capsys.readouterr()
    assert main(["review", "--library", "prod"]) == 0
    out = capsys.readouterr().out.splitlines()
    mine, mail = (next(line for line in out if label in line) for label in ("主人原话：", "外部说的："))
    assert mine.split("）", 1)[1] != mail.split("）", 1)[1]
    said = out[out.index(mail) + 1]
    assert "2026-11-05 10:30 desk-bot" in said and KINDS[kind][1].rstrip("。") in said
    (entry,) = as_json(entity_card({"entity": "X1 票据"}, settings=replace(world.settings, caller="desk-bot")))["pending"]
    assert entry["ask"] == OWNER_WORDS_ASK and "哪封邮件、哪句话" in entry["ask"]
    assert [KINDS[kind][1].rstrip("。") in one["quote"] for one in entry["items"][1]["evidence"]] == [True]


def test_a_letter_is_named_by_its_subject(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """整封邮件说的：写发件人、主题、那一句；主人点过照邮件改的那一边，写的是“点过照它改的”，不是“原话”。"""
    run_mail(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), mail_packet("2026-11-05", "X1 票据转到东岸证券了。"))
    capsys.readouterr()
    assert main(["review", "--library", "prod"]) == 0
    out = capsys.readouterr().out
    assert "主人原话：" in out and "《到港通知》：X1 票据转到东岸证券了" in out
    decide(world.next_morning().settings, "prod", open_review(world), "new")
    run_mail(world, mail_packet("2026-11-20", "X1 票据在海港银行。"))
    capsys.readouterr()
    assert main(["review", "--library", "prod"]) == 0
    assert "主人点过照它改的：" in capsys.readouterr().out


# ---------- 走一遍（纯函数） ----------


def test_the_owner_moving_on_closes_the_questions() -> None:
    """邮件说先停了、日子更早，都在问；主人自己说搬到东岸了：都不用问了，也不算在东岸以前还停过一段。"""
    segments = gathered(one(10, "海港", "active", "owner", start="2031-02-05"), one(11, "海港", "paused", "outer"),
                        one(12, "海港", "active", "outer", start="2031-01-05"), one(13, "东岸", "active", "owner"))
    assert [(segment.identity, segment.closed, segment.pending) for segment in segments] == [
        ("海港", True, None), ("海港", True, None), ("海港", True, None), ("东岸", False, None)]
    assert [segments[segment.superseded_by].identity for segment in segments[:3]] == ["东岸", "海港", "海港"]


def test_a_bot_agreeing_with_the_mail_settles_it() -> None:
    """邮件说先停了在问，Bot 自己也说先停了：照 Bot 说的停，不用再问。"""
    segments = gathered(one(0, "海港", "active", "owner"), one(1, "海港", "paused", "outer"), one(2, "海港", "paused", "bot"))
    assert shape(segments) == [("海港", 2, False, None, None, None), ("海港", 1, True, "海港", None, None)] and segments[0].state == "paused"


def test_a_disputed_pause_says_nothing_about_when_the_present_stint_began() -> None:
    """邮件说“2 月 5 日起先停”，在问、或者又一封说还在、不用问了；再来一封说 2 月 1 日到 3 日就结束了：不能拿先停那一处推出“现在这一段是 2 月
    5 日以后的”，当成旧事不问。"""
    claims = [one(0, "海港", "active", "owner"), one(10, "海港", "paused", "outer", start="2031-02-05"),
              one(11, "海港", "active", "outer"), one(12, "海港", "ended", "outer", start="2031-02-01", end="2031-02-03")]
    for told in (claims, [*claims[:2], claims[3]]):
        assert [(segment.closed, segment.pending) for segment in gathered(*told)] == [(False, None), (True, None), (True, "frozen_conflict")]


def test_mails_repeating_an_end_the_owner_came_after_are_one_question() -> None:
    """邮件说 2 月 5 日转走了，主人后来说 2 月 1 日起一直在（问他）；又一封邮件再说一遍转走了：还是那一条，不另问。"""
    segments = gathered(one(5, "海港", "ended", "outer", end="2031-02-05"), one(7, "海港", "active", "owner", start="2031-02-01"),
                        one(9, "海港", "ended", "outer"))
    assert shape(segments) == [("海港", 2, True, None, "frozen_conflict", "海港"), ("海港", 1, False, None, None, None)]


def test_a_month_that_contains_the_owners_day_is_not_earlier() -> None:
    """主人说 2 月 5 日起，邮件只写“2 月起”：对得上，不问；写“1 月起”才是说早了。"""
    mine = one(10, "海港", "active", "owner", start="2031-02-05")
    for month, count in (("2031-02", 1), ("2031-01", 2)):
        assert len(gathered(mine, one(11, "海港", "active", "outer", start=month))) == count


def test_an_end_on_a_later_day_is_a_new_end() -> None:
    """否过“转走了”（2 月 20 日定的）：没写哪天的、写着 2 月 18 日的再说一遍不问；写着 2 月 25 日转走的是新的事，照问。判的时候拿说话那一刻顶上的
    日子也算没写。"""
    stay, gone = one(0, "海港", "active", "owner"), one(1, "海港", "ended", "outer")
    for more, pending in ((one(26, "海港", "ended", "outer"), None), (one(26, "海港", "ended", "outer", end="2031-02-18"), None),
                          (one(26, "海港", "ended", "outer", end="2031-02-25"), "frozen_conflict")):
        assert [segment.pending for segment in walked(stay, gone, more, no=(1,))] == ([None, None] if pending is None else [None, None, pending])
    bank, again = one(26, "海港", "ended", "outer")
    filled_in = (bank, replace(again, valid_to=again.said_from, valid_to_precision="minute"))  # type: ignore[attr-defined,type-var]
    assert [segment.pending for segment in walked(stay, gone, filled_in, no=(1,))] == [None, None]


def test_a_place_judged_from_a_maybe_is_the_same_saying() -> None:
    """“可能要放到东岸”，判成换了一家、日子拿说话那一刻顶上：他否过以后再来一封，还是那个说法，不问；真写了哪天起的照日子看。"""
    stay, (bank, maybe) = one(0, "海港", "active", "owner"), one(1, "东岸", "active", "outer")
    later = one(26, "东岸", "active", "outer")[1]
    for day, precision, count in ((later.said_from, "minute", 2), ("2031-02-25", "day", 3), ("2031-02-19", "day", 2)):  # type: ignore[attr-defined]
        found = walked(stay, (bank, maybe), (bank, replace(later, valid_from=day, valid_from_precision=precision)), no=(1,))  # type: ignore[type-var]
        assert len(found) == count


def test_a_pause_on_a_later_day_is_a_new_pause() -> None:
    """否过“先停”（2 月 20 日定的）：没写哪天的再说一遍不问，写着 3 月 1 日起停的是新的事，照问。"""
    stay, (bank, pause) = one(0, "海港", "active", "owner"), one(1, "海港", "paused", "outer")
    again = one(25, "海港", "paused", "outer")
    assert [segment.pending for segment in walked(stay, (bank, pause), again, no=(1,))] == [None, None]
    dated_again = (bank, replace(again[1], paused_at="2031-03-01", paused_at_precision="day"))  # type: ignore[type-var]
    assert [segment.pending for segment in walked(stay, (bank, pause), dated_again, no=(1,))] == [None, None, "frozen_conflict"]
