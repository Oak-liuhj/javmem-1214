"""事实这边，外部内容说的和主人说过、点过的对不上，一律先问他（D322 的复核，中4、中5）。

- 他点过“两边都留”的，外部又说第三个：两个都照旧，只问一回；点过“用新的”的，原来那一包撤回了也还算他定的。
- “先停、又在做”来回几次：每一回外部说先停，跟他最后说的对不上，都先问；他否过了就不再问。
- 说得不干脆的（先停一下、可能改到哪天），他答过“照旧”，同一个说法再来不问；模型判没判、判成什么都一样。

例子都是编的（青柚那批瓷砖哪天到港）；答的日子放在两封邮件中间，和真的一样。
"""

from __future__ import annotations

import re
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_owner_words import TILES, decided, open_pairs
from test_owner_words_decided import rebuilt
from test_relations_soft import apply, judged
from test_relcheck import BANK, BROKER, NOTE, relation
from test_write import day_packet, deliver, l3_fact, write

from javmem.application.extraction.soft.find import find_cases
from javmem.application.governance.review import EXPIRE_DAYS, decide, freeze, remind
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.interfaces.commands.cli import main

MAIL = "desk-bot：[外部:邮件] 货代来信，"


def said(day: int, line: str) -> str:
    return day_packet(f"2026-11-{day:02d}", line)


def literal(window) -> dict[str, object]:  # noqa: ANN001
    """青柚那批瓷砖：写着哪个日子就是哪天到港，写着“先停”的值是先停，“可能”的说得不干脆。X1 票据：写着哪一家就在那一家。"""
    facts, relations = [], []
    for line in window.targets:
        text = line.text.rstrip("。")
        fields = {"certainty": "vague"} if "可能" in text else {}
        for value in (["先停"] if "先停" in text else re.findall(r"12-\d\d", text)) if "瓷砖" in text else ():
            facts.append(l3_fact(window, text, f"青柚那批瓷砖到港日期是 {value}", subject="e1", attribute="到港日期", value=value, **fields))
        for bank in (BANK, BROKER):
            if "X1" in text and str(bank["name"]) in text:
                state = {"state": "暂停"} if "先停" in text else {}
                since = re.search(r"(\d\d) 月 (\d\d) 日起", text)
                dated = {"valid_from": f"2026-{since[1]}-{since[2]}", "time_precision": "day"} if since else {}
                relations.append(relation(NOTE, "托管于", bank, (line.ref, text), **state, **dated))
    return {"entities": [TILES, NOTE, BANK, BROKER], "facts": facts, "relations": relations}


def run(world: World, *packets: str, model: str | None = None, extract=literal) -> None:  # noqa: ANN001
    """一包写一回账。model：模型判那一步开着时，说得不干脆的都判成哪一种（A 到 E）；没开的是 None（正式库现在这样）。"""
    for packet in packets:
        deliver(world, packet)
        write(world, extract).close()
        while model is not None and world.rows("SELECT 1 FROM review_queue WHERE kind = 'soft_change' AND decided_at IS NULL"
                                               " AND json_extract(claims, '$.judge') IS NULL"):
            with closing(connect_readonly(world.settings.library("prod").db_path)) as conn:
                case = max(find_cases(conn).cases, key=lambda one: one.said_at)
            judged(world, case, model)
            apply(world)


def values(world: World) -> dict[str, str]:
    return {row["value"]: "等着" if row["status"] == "pending" else "过去" if row["superseded_by"] else "现行"
            for row in world.rows("SELECT * FROM facts WHERE withdrawn_at IS NULL")}


def places(world: World) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for row in world.rows("SELECT r.*, e.canonical_name AS name FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
                          " ORDER BY r.as_of_epoch"):
        live = "等着" if row["status"] == "pending" else "结束" if row["state"] == "ended" else {"active": "现行", "paused": "停着"}[row["state"]]
        found.setdefault(row["name"], []).append(live)
    return found


def answer(world: World, day: int, choice: str) -> None:
    """那天早上答开着的那一条。说得不干脆的答六选一里的字母，别的答 frozen、new、both。"""
    (row,) = world.rows("SELECT review_id, kind FROM review_queue WHERE decided_at IS NULL")
    words = {"frozen": "A"} if row["kind"] == "soft_change" else {}
    decide(world.at(datetime(2026, 11, day, 9, 0, tzinfo=SHANGHAI)).settings, "prod", row["review_id"], words.get(choice, choice))


def asking(world: World) -> list[str]:
    return [row["kind"] for row in world.rows("SELECT kind FROM review_queue WHERE decided_at IS NULL")]


# ---------- 点过“两边都留”“用新的” ----------

BOTH = (said(1, "我：青柚那批瓷砖 12-03 到港。"), said(5, f"{MAIL}青柚那批瓷砖 12-09 到港。"))
THIRD = said(20, f"{MAIL}青柚那批瓷砖 12-12 到港。")


@pytest.mark.parametrize(("choice", "after"), [
    ("frozen", {"12-03": "现行", "12-09": "现行", "12-12": "过去"}), ("new", {"12-03": "过去", "12-09": "过去", "12-12": "现行"}),
    ("both", {"12-03": "现行", "12-09": "现行", "12-12": "现行"})])
def test_a_mail_does_not_push_out_one_of_the_two_he_kept(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str, after: dict[str, str]
) -> None:
    """两批都对（12-03、12-09），邮件又说 12-12：两个照旧现行，只问一回；答了，另外两个照他答的，又来一封也不变。整本重建一样。"""
    run(world, *BOTH)
    answer(world, 6, "both")
    run(world, THIRD)
    assert values(world) == {"12-03": "现行", "12-09": "现行", "12-12": "等着"} and open_pairs(world) == [("12-03", "12-12")]
    answer(world, 21, choice)
    assert values(world) == after and asking(world) == []
    again = said(25, f"{MAIL}青柚那批瓷砖 12-12 到港。")
    run(world, again)
    assert values(world) == after and asking(world) == []
    fresh = rebuilt(world, tmp_path, monkeypatch, *BOTH, THIRD, again, fill=run)
    assert values(fresh) == after and asking(fresh) == []


@pytest.mark.parametrize("who", ["我：", "desk-bot：", MAIL])
@pytest.mark.parametrize("day", ["12-03", "12-09"])
def test_mentioning_one_of_the_two_does_not_drop_the_other(world: World, who: str, day: str) -> None:
    run(world, *BOTH)
    answer(world, 6, "both")
    run(world, said(9, f"{who}青柚那批瓷砖 {day} 到港。"), said(12, f"{who}青柚那批瓷砖 {day} 到港。"))
    assert values(world) == {"12-03": "现行", "12-09": "现行"} and asking(world) == []


def test_both_hold_even_when_one_was_mentioned_in_between(world: World) -> None:
    """两边都留以后，Bot 提了 12-03、邮件又提了 12-09，再来一封说 12-12：两个照旧都在，只问一回。"""
    run(world, *BOTH)
    answer(world, 6, "both")
    run(world, said(9, "desk-bot：青柚那批瓷砖 12-03 到港。"), said(12, f"{MAIL}青柚那批瓷砖 12-09 到港。"), THIRD)
    assert values(world) == {"12-03": "现行", "12-09": "现行", "12-12": "等着"} and open_pairs(world) == [("12-03", "12-12")]


def test_what_closed_by_itself_is_not_his_choice(world: World) -> None:
    """30 天没人点、自动按两边都留关掉的，不算他点过：后来的邮件照旧能把邮件自己说的那一个换掉（他说的那一个先问）。"""
    run(world, *BOTH)
    (row,) = world.rows("SELECT created_at AS at FROM review_queue WHERE decided_at IS NULL")
    late = world.at(datetime.fromisoformat(str(row["at"])) + timedelta(days=EXPIRE_DAYS, minutes=1))
    assert len(remind(late.settings, "prod", force=True).expired) == 1 and values(world) == {"12-03": "现行", "12-09": "现行"}
    run(world, THIRD)
    assert values(world) == {"12-03": "现行", "12-09": "过去", "12-12": "等着"}


def test_he_can_still_replace_both(world: World) -> None:
    """他自己（Bot 也一样）说了第三个日子：两个都换掉，照旧。"""
    run(world, *BOTH)
    answer(world, 6, "both")
    run(world, said(9, "desk-bot：青柚那批瓷砖 12-12 到港。"))
    assert values(world) == {"12-03": "过去", "12-09": "过去", "12-12": "现行"} and asking(world) == []


@pytest.mark.parametrize("choice", ["new", "both"])
def test_what_he_chose_is_still_his_after_the_old_packet_is_withdrawn(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """他点过用 12-09（或者两个都留），后来说 12-03 的那一包撤回了：12-09 还算他定的，邮件再说 12-12，先问。整本重建也一样。"""
    run(world, *BOTH)
    answer(world, 6, choice)
    (packet,) = world.rows("SELECT packet_id FROM raw_sentences WHERE text LIKE '%12-03%'")
    assert main(["withdraw", "--library", "prod", "--packet", str(packet["packet_id"])]) == 0
    run(world, THIRD)
    assert values(world) == {"12-09": "现行", "12-12": "等着"} and open_pairs(world) == [("12-09", "12-12")]
    fresh = rebuilt(world, tmp_path, monkeypatch, BOTH[1], THIRD, fill=run)  # 撤回了的那一包，重建时收不进来
    assert values(fresh) == values(world) and open_pairs(fresh) == [("12-09", "12-12")]


# ---------- 先停、又在做，来回几次（模型判那一步开着，都判“暂停”） ----------

PLAN, HOLD = "青柚那批瓷砖 12-03 到港。", "青柚那批瓷砖先停一下。"


@pytest.mark.parametrize("between", [(f"我：{PLAN}",), (f"desk-bot：{HOLD}", f"我：{PLAN}"), (f"我：{HOLD}", f"我：{PLAN}")],
                         ids=["he-says-it-again", "the-bot-held-it", "he-held-it"])
@pytest.mark.parametrize("first", [True, False], ids=["a-mail-held-it-before", "never-before"])
def test_the_second_hold_on_is_asked_like_the_first(world: World, first: bool, between: tuple[str, ...]) -> None:
    """以前第二回邮件说先停，直接算停、不问：他中间又说了日子，或者他、Bot 自己停过又接着做了。"""
    run(world, said(1, f"我：{PLAN}"), *([said(3, f"{MAIL}{HOLD}")] if first else []), *(said(day, line) for day, line in enumerate(between, 5)),
        model="B")
    assert values(world) == {"12-03": "现行", **({"先停": "过去"} if first or len(between) > 1 else {})} and asking(world) == []
    run(world, said(12, f"{MAIL}{HOLD}"), model="B")
    assert values(world) == {"12-03": "现行", "先停": "等着"} and asking(world) == ["frozen_conflict"]


def test_the_bot_repeating_the_plan_does_not_answer_for_him(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """来信说先停在问，Bot 又提了一句原来的日子：不算他答过，照旧问，还是那一条；他点了先停，两个并排，Bot 再提日子也不把先停弄没。"""
    packets = [said(1, f"我：{PLAN}"), said(3, f"{MAIL}{HOLD}"), said(5, f"desk-bot：{PLAN}"), said(7, f"{MAIL}{HOLD}")]
    run(world, *packets, model="B")
    assert values(world) == {"12-03": "现行", "先停": "等着"} and asking(world) == ["frozen_conflict"]
    answer(world, 8, "new")
    packets += [said(6, f"desk-bot：{PLAN}"), said(9, f"desk-bot：{PLAN}")]
    run(world, *packets[4:], model="B")
    in_order = (packets[0], packets[1], packets[2], packets[4], packets[3], packets[5])
    for here in (world, rebuilt(world, tmp_path, monkeypatch, *in_order, fill=lambda target, *all_of: run(target, *all_of, model="B"))):
        assert values(here) == {"12-03": "现行", "先停": "现行"} and asking(here) == []


@pytest.mark.parametrize("between", [None, f"我：{PLAN}", f"desk-bot：{PLAN}", f"{MAIL}{PLAN}"])
def test_once_refused_hold_on_is_not_asked_again(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, between: str | None) -> None:
    """他否过“先停”：中间不管谁又提了一句原来的日子，邮件再说先停都不问，日子照旧。整本重建也一样。"""
    packets = [said(1, f"我：{PLAN}"), said(3, f"{MAIL}{HOLD}")]
    run(world, *packets, model="B")
    answer(world, 4, "frozen")
    later = [*([said(6, between)] if between else []), *(said(day, f"{MAIL}{HOLD}") for day in (9, 12, 16))]
    for packet in later:
        run(world, packet, model="B")
        assert values(world) == {"12-03": "现行", "先停": "过去"} and asking(world) == []
    fresh = rebuilt(world, tmp_path, monkeypatch, *packets, *later, fill=run)
    assert values(fresh) == values(world) and asking(fresh) == []


@pytest.mark.parametrize("first", [f"{MAIL}{HOLD}", f"desk-bot：{HOLD}", f"我：{HOLD}"], ids=["a-mail", "the-bot", "he"])
@pytest.mark.parametrize(("last", "after", "open_kinds"), [
    (f"我：{HOLD}", {"12-03": "现行", "先停": "现行"}, []), (f"desk-bot：{HOLD}", {"12-03": "现行", "先停": "现行"}, []),
    (f"{MAIL}{HOLD}", {"12-03": "现行", "先停": "等着"}, ["frozen_conflict"])], ids=["he", "the-bot", "a-mail"])
def test_hold_on_counts_even_when_it_was_the_first_thing_ever_said(
    world: World, first: str, last: str, after: dict[str, str], open_kinds: list[str]
) -> None:
    """头一句提到它就是“先停”，后来他定了日子，又说先停：这一回照样算，外部说的照样先问。以前记成被日子换掉了，他答了也没用。"""
    run(world, said(1, first), said(5, f"我：{PLAN}"))
    assert values(world) == {"12-03": "现行", "先停": "过去"} and asking(world) == []
    run(world, said(8, last), model="B")
    assert values(world) == after and asking(world) == open_kinds


def test_his_first_hold_on_is_not_pushed_out_by_a_mail(world: World) -> None:
    """头一句就是他说的先停：邮件提了日子、又说先停、再提日子，他说的先停都还在，日子那边先问。"""
    run(world, said(1, f"我：{HOLD}"), said(5, f"{MAIL}{PLAN}"), said(8, f"{MAIL}{HOLD}"), said(12, f"{MAIL}{PLAN}"), model="B")
    assert values(world) == {"先停": "现行", "12-03": "等着"} and asking(world) == ["frozen_conflict"]


def test_his_own_answer_hold_on_counts_after_a_first_hold_on(world: World) -> None:
    """同上，模型判那一步没开（正式库现在这样）：问他是不是要改，他答“先停”，就算。"""
    run(world, said(1, f"desk-bot：{HOLD}"), said(5, f"我：{PLAN}"), said(8, f"我：{HOLD}"))
    answer(world, 9, "B")
    assert values(world) == {"12-03": "现行", "先停": "现行"} and asking(world) == []


@pytest.mark.parametrize("who", ["desk-bot：", "我：", MAIL])
@pytest.mark.parametrize("again", [False, True], ids=["the-hold-on-alone", "the-plan-again-too"])
def test_the_hold_on_he_took_is_not_lost_to_a_late_packet(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, who: str, again: bool
) -> None:
    """他点了照邮件说的先停；更早说过先停的一包后来才到：他点过的照旧算，原来的日子也照旧在（先停和日子并排，不互相顶）。"""
    packets = [said(1, f"我：{PLAN}"), said(5, f"{MAIL}{HOLD}")]
    run(world, *packets, model="B")
    answer(world, 6, "new")
    late = [said(3, f"{who}{HOLD}"), *([said(4, f"我：{PLAN}")] if again else [])]
    run(world, *late, model="B")
    assert values(world) == {"12-03": "现行", "先停": "现行"} and asking(world) == []
    fresh = rebuilt(world, tmp_path, monkeypatch, packets[0], *late, packets[1], fill=lambda target, *all_of: run(target, *all_of, model="B"))
    assert values(fresh) == values(world) and asking(fresh) == []


def test_a_hold_on_not_judged_yet_is_only_asked_one_way(world: World) -> None:
    """头一封说先停，模型判过、他又说了日子，不用问了；后一封还没判，只问“是不是要改”，不同时再问“要不要照来信改”。"""
    run(world, said(1, f"我：{PLAN}"), said(3, f"{MAIL}{HOLD}"), said(5, f"我：{PLAN}"), model="B")
    run(world, said(8, f"{MAIL}{HOLD}"))
    assert values(world) == {"12-03": "现行", "先停": "过去"} and asking(world) == ["soft_change"]


def test_his_own_hold_on_after_the_mails_counts(world: World) -> None:
    """邮件说先停在问，他自己也说先停了：照他说的，并排，不用问；邮件再提日子也不把它弄没。"""
    run(world, said(1, f"我：{PLAN}"), said(3, f"{MAIL}{HOLD}"), said(5, f"我：{HOLD}"), said(7, f"{MAIL}{PLAN}"), model="B")
    assert values(world) == {"12-03": "现行", "先停": "现行"} and asking(world) == []


# ---------- 说得不干脆的，否过一回就不再问 ----------

# (主人说的, 邮件说的, 模型会判成哪一种, 看哪边, 主人说的那样)
SOFT = {"a-place-on-hold": ("X1 票据在海港银行。", "X1 票据在海港银行，先停一下。", "B", places, "海港银行"),
        "maybe-another-place": ("X1 票据在海港银行。", "X1 票据可能要放到东岸证券。", "D", places, "海港银行"),
        "a-date-on-hold": (PLAN, HOLD, "B", values, "12-03"), "maybe-another-date": (PLAN, "青柚那批瓷砖可能 12-09 到港。", "D", values, "12-03")}


@pytest.mark.parametrize("model", [False, True], ids=["nobody-judges", "the-model-judges"])
@pytest.mark.parametrize("name", list(SOFT))
def test_a_not_so_firm_line_he_refused_is_asked_once(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, model: bool
) -> None:
    """四封一样的信，他第二天就答“照旧”：一共问一回，他说的一直现行。整本重建也一样。"""
    mine, mail, verdict, look, his = SOFT[name]
    packets, asked = [said(1, f"我：{mine}")], []
    run(world, *packets)
    for day in (5, 9, 13, 17):
        packets.append(said(day, f"{MAIL}{mail}"))
        run(world, packets[-1], model=verdict if model else None)
        asked.append(len(asking(world)))
        if asked[-1]:
            answer(world, day + 1, "frozen")
        assert look(world)[his][0 if look is places else slice(None)] == "现行"
    assert asked == [1, 0, 0, 0]
    fresh = rebuilt(world, tmp_path, monkeypatch, *packets, fill=run)
    assert look(fresh) == look(world) and asking(fresh) == []


@pytest.mark.parametrize("name", list(SOFT))
def test_refusing_it_before_the_model_was_on_still_counts(world: World, name: str) -> None:
    """没有模型判的时候他答过“照旧”；后来模型那一步开了，同一个说法判成了要改：照旧不改、不问。"""
    mine, mail, verdict, look, his = SOFT[name]
    run(world, said(1, f"我：{mine}"), said(5, f"{MAIL}{mail}"))
    answer(world, 6, "frozen")
    run(world, said(9, f"{MAIL}{mail}"), model=verdict)
    assert look(world)[his][0 if look is places else slice(None)] == "现行" and asking(world) == []


@pytest.mark.parametrize("name", list(SOFT))
def test_refusing_one_takes_back_what_the_model_made_of_the_other(world: World, name: str) -> None:
    """两封一样的：前一封还没判、在问“是不是要改”，后一封模型判成了要改、在问“要不要照来信改”。他答了前一封“照旧”：后一封也不算，两条都不用问了。"""
    mine, mail, verdict, look, his = SOFT[name]
    run(world, said(1, f"我：{mine}"), said(5, f"{MAIL}{mail}"), said(9, f"{MAIL}{mail}"))
    with closing(connect_readonly(world.settings.library("prod").db_path)) as conn:
        case = max(find_cases(conn).cases, key=lambda one: one.said_at)
    judged(world, case, verdict)
    apply(world)
    assert sorted(asking(world)) == ["frozen_conflict", "soft_change"]
    (soft,) = world.rows("SELECT review_id FROM review_queue WHERE kind = 'soft_change' AND decided_at IS NULL")
    decide(world.next_morning().settings, "prod", int(soft["review_id"]), "A")
    assert look(world)[his][0 if look is places else slice(None)] == "现行" and asking(world) == []


@pytest.mark.parametrize("name", list(SOFT))
def test_two_open_ones_are_settled_by_one_answer(world: World, name: str) -> None:
    """两封一样的都在问，他答了后一封：前一封也不用再问。"""
    mine, mail, _, _, _ = SOFT[name]
    run(world, said(1, f"我：{mine}"), said(5, f"{MAIL}{mail}"), said(9, f"{MAIL}{mail}"))
    assert len(asking(world)) == 2
    last = max(int(row["review_id"]) for row in world.rows("SELECT review_id FROM review_queue"))
    decide(world.at(datetime(2026, 11, 10, 9, 0, tzinfo=SHANGHAI)).settings, "prod", last, "A")
    assert asking(world) == []


@pytest.mark.parametrize(("name", "moved"), [("a-place-on-hold", "X1 票据在东岸证券。"), ("maybe-another-date", "青柚那批瓷砖 12-05 到港。"),
                                             ("a-date-on-hold", "青柚那批瓷砖 12-05 到港。")])
def test_after_he_changed_it_the_same_line_is_asked_again(world: World, name: str, moved: str) -> None:
    """他否过以后自己又改了（换了日子、换了一家）：原来那句再来，跟他新说的是另一回事，照问。"""
    mine, mail, _, _, _ = SOFT[name]
    run(world, said(1, f"我：{mine}"), said(5, f"{MAIL}{mail}"))
    answer(world, 6, "frozen")
    run(world, said(8, f"我：{moved}"), said(12, f"{MAIL}{mail}"))
    assert len(asking(world)) == 1


def test_a_hold_from_a_later_day_is_a_new_matter(world: World) -> None:
    """否过“先停”（11 月 6 日答的）：后来一封写着 11 月 20 日起先停，是新的事，照问。"""
    run(world, said(1, "我：X1 票据在海港银行。"), said(5, f"{MAIL}X1 票据在海港银行，先停一下。"))
    answer(world, 6, "frozen")
    run(world, said(12, f"{MAIL}X1 票据 11 月 03 日起在海港银行，先停一下。"))
    assert asking(world) == []
    run(world, said(15, f"{MAIL}X1 票据 11 月 20 日起在海港银行，先停一下。"))
    assert asking(world) == ["soft_change"]


@pytest.mark.parametrize("name", list(SOFT))
def test_the_bot_saying_it_itself_is_asked(world: World, name: str) -> None:
    """他否过邮件说的；Bot 自己也这么说（不是转述）：照旧问。"""
    mine, mail, _, _, _ = SOFT[name]
    run(world, said(1, f"我：{mine}"), said(5, f"{MAIL}{mail}"))
    answer(world, 6, "frozen")
    run(world, said(9, f"desk-bot：{mail}"))
    assert asking(world) == ["soft_change"]


@pytest.mark.parametrize("between", [None, f"我：{PLAN}", f"desk-bot：{PLAN}"])
def test_refusing_the_firm_one_covers_the_not_so_firm_one(world: World, between: str | None) -> None:
    """他否过“12-09 到港”：后来一封说“可能 12-09 到港”，还是那个说法，不问（中间谁又提了一句原来的日子也一样）。"""
    run(world, *BOTH)
    answer(world, 6, "frozen")
    run(world, *([said(8, between)] if between else []), said(9, f"{MAIL}青柚那批瓷砖可能 12-09 到港。"))
    assert values(world)["12-03"] == "现行" and asking(world) == []


def test_refusing_a_maybe_does_not_cover_the_firm_one(world: World) -> None:
    """反过来，否过“可能”的，后来干脆说 12-09 了，要问。"""
    run(world, said(1, f"我：{PLAN}"), said(5, f"{MAIL}青柚那批瓷砖可能 12-09 到港。"))
    answer(world, 6, "frozen")
    run(world, said(9, f"{MAIL}青柚那批瓷砖 12-09 到港。"))
    assert asking(world) == ["frozen_conflict"]


def test_freezing_what_he_said_changes_nothing_here(world: World) -> None:
    """他冻结着那个日子：邮件第二回说先停一样先问。"""
    run(world, said(1, f"我：{PLAN}"))
    freeze(world.settings, "prod", [row["fact_id"] for row in world.rows("SELECT fact_id FROM facts")])
    run(world, said(3, f"{MAIL}{HOLD}"), said(5, f"我：{PLAN}"), said(8, f"{MAIL}{HOLD}"), model="B")
    assert values(world) == {"12-03": "现行", "先停": "等着"} and asking(world) == ["frozen_conflict"] and decided(world) is not None
