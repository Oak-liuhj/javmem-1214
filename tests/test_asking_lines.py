"""Bot 照规矩问主人一条待确认（说清哪天、谁的哪封邮件、哪句话，带着编号），问的那几句自己不能当证据；主人照平常的说法答，答的要记得下。

D322 的复核：以前问话里“货代来信说 12-09 到港”这一句抽出来就是“Bot 说 12-09”，主人还没答，账就照邮件改了，他再答“不用改”也没有东西可认
（严1）；他答“不用改，还在海港银行”，这一句自己也抽得出“在海港银行”，先算的话待确认当“又有人说了一遍”收掉了，下一封又问（中1）。
例子都是编的，抽取照每一句的字面，问句不抽。
"""

from __future__ import annotations

import json
import re
from contextlib import closing
from pathlib import Path

import pytest
from helpers import World, build_packet
from test_chat_answers import code_of_open
from test_relations_soft import apply, judged
from test_relcheck import BANK, BROKER, NOTE, relation
from test_withdraw_review import rebuilt_world
from test_write import checked_items, day_packet, deliver, l3_fact, write

from javmem.application.extraction.soft.find import find_cases
from javmem.application.extraction.write import LedgerWriter
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import freeze, open_items
from javmem.application.governance.withdraw import requeue_packets
from javmem.infrastructure.storage.ledger import connect_readonly

pytestmark = pytest.mark.usefixtures("chat_answers")  # 他照平常话答、要记得下的那几条要它开着；问话怎么算跟它无关
TILES = {"key": "e41", "mention": "青柚那批瓷砖", "name": "青柚那批瓷砖", "type": "订单或合同"}
MAIL = "desk-bot：[外部:邮件] 来信，"


def literal(window, *, twins: bool = False) -> dict[str, object]:
    """票据在哪家是一条关系（twins：同一句又抽成一条事实）；瓷砖哪天到港、发票哪天开各是一条事实。问句不抽。"""
    relations, facts = [], []
    for line in window.targets:
        text = line.text.rstrip("。")
        if "吗" in text or "待确认" in text:
            continue
        for bank in (BANK, BROKER):
            if "X1" in text and str(bank["name"]) in text:
                relations.append(relation(NOTE, "托管于", bank, (line.ref, text)))
                if twins:
                    facts.append(l3_fact(window, text, f"X1 票据放在{bank['name']}", subject=str(NOTE["key"]), attribute="放在哪家", value=bank["name"],
                                         entities=[{"key": NOTE["key"], "role": "subject"}, {"key": bank["key"], "role": "object"}]))
        for what, attribute in (("到港", "到港日期"), ("发票", "开票日期")):
            for day in re.findall(r"\d\d-\d\d", text) if what in text else ():
                facts.append(l3_fact(window, text, f"青柚那批瓷砖{attribute}是 {day}", subject="e41", attribute=attribute, value=day))
    return {"entities": [NOTE, BANK, BROKER, TILES], "facts": facts, "relations": relations}


def with_twins(window) -> dict[str, object]:
    return literal(window, twins=True)


HOLD, OVER = "X1 票据在海港银行，先停一下。", "X1 票据从海港银行转走了。"


def stated(window) -> dict[str, object]:
    """写着“先停”的是暂停，写着“从某家”的是已结束；回答里没写 X1 的不抽。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        for bank in (BANK, BROKER) if "X1" in text and "待确认" not in text else ():
            name = str(bank["name"])
            if name in text:
                state = "已结束" if f"从{name}" in text else "暂停" if "先停" in text else "生效"
                found.append(relation(NOTE, "托管于", bank, (line.ref, text), state=state))
    return {"entities": [NOTE, BANK, BROKER], "facts": [], "relations": found}


def run(world: World, *packets: str, extract=literal) -> None:  # noqa: ANN001
    for packet in packets:
        deliver(world, packet)
        write(world, extract).close()


def places(world: World) -> dict[str, str]:
    """X1 票据在哪家：现行、等着、结束。"""
    return {row["name"]: "等着" if row["status"] == "pending" else "结束" if row["state"] == "ended" else "现行" for row in world.rows(
        "SELECT r.*, e.canonical_name AS name FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id ORDER BY r.as_of_epoch")}


def values(world: World, attribute: str = "到港日期") -> dict[str, str]:
    return {row["value"]: "等着" if row["status"] == "pending" else "过去" if row["superseded_by"] else "现行" for row in world.rows(
        "SELECT * FROM facts WHERE attribute = ?", attribute)}


def settled(world: World) -> list[str]:
    return [row["decision"] for row in world.rows("SELECT decision FROM review_queue WHERE decided_at IS NOT NULL ORDER BY review_id")]


def still_open(world: World) -> int:
    return len(world.rows("SELECT 1 FROM review_queue WHERE decided_at IS NULL"))


KINDS = {  # 主人说的、邮件说的、问话里复述主人的、复述邮件的、看账的、原来的值、新说的值
    "relation": ("X1 票据在海港银行。", "X1 票据转到东岸证券了。", "你 11 月 1 日说 X1 票据在海港银行。", "行里 11 月 5 日来信说“X1 票据转到东岸证券了”。",
                 places, "海港银行", "东岸证券"),
    "fact": ("青柚那批瓷砖 12-03 到港。", "青柚那批瓷砖 12-09 到港。", "你 11 月 1 日说青柚那批瓷砖 12-03 到港。", "货代 11 月 5 日来信说“青柚那批瓷砖 12-09 到港”。",
             values, "12-03", "12-09"),
}
RETELL = {"both": (2, 3), "mail-first": (3, 2), "mail": (3,), "mine": (2,)}
ENDED = {"relation": "结束", "fact": "过去"}


@pytest.mark.parametrize("retell", list(RETELL))
@pytest.mark.parametrize("kind", list(KINDS))
def test_what_the_bot_retells_while_asking_settles_nothing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, retell: str
) -> None:
    """问话前面先说一遍原来的、邮件说的：主人没答以前，原来的照旧现行，待确认照旧开着；他答了照答的定。整本重建也一样。"""
    words, look, old, new = KINDS[kind], KINDS[kind][4], KINDS[kind][5], KINDS[kind][6]
    first = [day_packet("2026-11-01", f"我：{words[0]}"), day_packet("2026-11-05", f"{MAIL}{words[1]}")]
    run(world, *first)
    asking = "".join(str(words[number]) for number in RETELL[retell]) + f"要照来信改吗？（待确认 {code_of_open(world)}）"
    for day, reply, after in (("2026-11-06", None, {old: "现行", new: "等着"}), ("2026-11-07", "不用改。", {old: "现行", new: ENDED[kind]})):
        packet = day_packet(day, f"desk-bot：{asking}", *([f"我：{reply}"] if reply else []))
        run(world, packet)
        first.append(packet)
        assert look(world) == after and still_open(world) == (reply is None)
    assert settled(world) == ["keep_frozen"]
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    fresh = rebuilt_world(tmp_path, monkeypatch)
    run(fresh, *first)
    import_decisions(fresh.settings, "prod", data)
    assert look(fresh) == look(world) and still_open(fresh) == 0


@pytest.mark.parametrize("kind", list(KINDS))
def test_saying_yes_after_a_long_question_changes_it(world: World, kind: str) -> None:
    words, look, old, new = KINDS[kind], KINDS[kind][4], KINDS[kind][5], KINDS[kind][6]
    run(world, day_packet("2026-11-01", f"我：{words[0]}"), day_packet("2026-11-05", f"{MAIL}{words[1]}"))
    run(world, day_packet("2026-11-06", f"desk-bot：{words[2]}{words[3]}要照来信改吗？（待确认 {code_of_open(world)}）", "我：对，改吧。"))
    assert look(world) == {old: ENDED[kind], new: "现行"} and settled(world) == ["keep_new"]


def talk(day: str, *lines: tuple[str, str]) -> str:
    """一包对话，每一行写明几点说的。"""
    body = f"## 原话 · {day} 09:00–10:59\n" + "".join(f"- [{clock}] {line}\n" for clock, line in lines)
    return build_packet(source="desk-bot", stamp=f"{day}_2330", body=body, created_at=f"{day}T23:30:00+08:00",
                        covers_from=f"{day}T00:00:00+08:00", covers_to=f"{day}T23:30:00+08:00", domain="[business]")


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("split", [
    (("10:30", "{mail}"), ("10:30", "{ask}")), (("10:30", "{old}"), ("10:31", "{mail}"), ("10:33", "{ask}")), (("10:30", "{ask}"), ("10:31", "{mail}")),
    (("10:30", "{mail}"), ("10:30", "[外部:邮件] 原信附在这里。"), ("10:31", "{ask}")),
], ids=["same-minute", "three-bubbles", "after-asking", "with-the-letter"])
def test_a_reply_sent_in_several_bubbles_is_still_one_question(world: World, kind: str, split: tuple[tuple[str, str], ...]) -> None:
    """Bot 一次回复常常拆成几条发（正式库里三分之一的 Bot 消息前面一分钟内就是它自己的上一条）：复述的那一条和带编号的那一条分开了，也算在问。"""
    words, look, old, new = KINDS[kind], KINDS[kind][4], KINDS[kind][5], KINDS[kind][6]
    run(world, day_packet("2026-11-01", f"我：{words[0]}"), day_packet("2026-11-05", f"{MAIL}{words[1]}"))
    fill = {"mail": words[3], "old": words[2], "ask": f"要照来信改吗？（待确认 {code_of_open(world)}）"}
    run(world, talk("2026-11-06", *((clock, "desk-bot：" + text.format(**fill)) for clock, text in split)))
    assert look(world) == {old: "现行", new: "等着"} and still_open(world) == 1


@pytest.mark.parametrize("lines", [
    (("09:00", "desk-bot：X1 票据在东岸证券。"), ("10:30", "desk-bot：{ask}")),  # 一个多钟头以前说的
    (("10:29", "desk-bot：X1 票据在东岸证券。"), ("10:30", "我：嗯，知道了。"), ("10:30", "desk-bot：{ask}")),  # 中间主人说过话
], ids=["long-before", "someone-in-between"])
def test_what_the_bot_said_by_itself_before_asking_still_counts(world: World, lines: tuple[tuple[str, str], ...]) -> None:
    """不是那一次回复里的，Bot 自己说的照旧算。"""
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"))
    ask = f"要照来信改吗？（待确认 {code_of_open(world)}）"
    run(world, talk("2026-11-06", *((clock, line.format(ask=ask)) for clock, line in lines)))
    assert places(world) == {"海港银行": "结束", "东岸证券": "现行"}


def test_other_news_in_the_same_message_is_kept(world: World) -> None:
    """问话那条消息里顺口说的别的事照收：同一批瓷砖的发票哪天开、别的票据在哪家。"""
    run(world, day_packet("2026-11-01", "我：青柚那批瓷砖 12-03 到港。"), day_packet("2026-11-05", f"{MAIL}青柚那批瓷砖 12-09 到港。"))
    run(world, day_packet("2026-11-06", "desk-bot：青柚那批瓷砖的发票 11-20 开。X1 票据在海港银行。货代来信说青柚那批瓷砖 12-09 到港。"
                                        f"要照来信改吗？（待确认 {code_of_open(world)}）"))
    assert values(world) == {"12-03": "现行", "12-09": "等着"} and still_open(world) == 1
    assert values(world, "开票日期") == {"11-20": "现行"} and places(world) == {"海港银行": "现行"}


def test_a_question_about_a_relation_does_not_settle_the_same_thing_kept_as_a_fact(world: World) -> None:
    """“X1 票据转到东岸证券了”抽成一条关系，又抽成一条事实，两边各问各的：照关系的编号问，事实那一条也不能让问话自己定了；反过来也一样。"""
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"), extract=with_twins)
    assert still_open(world) == 2
    with closing(connect_readonly(world.settings.library("prod").db_path)) as conn:
        codes = [item.code for item in open_items(conn, world.settings)]
    for day, code in enumerate(codes, 6):
        run(world, day_packet(f"2026-11-{day:02d}", f"desk-bot：行里来信说 X1 票据转到东岸证券了。要照来信改吗？（待确认 {code}）"), extract=with_twins)
        assert places(world) == {"海港银行": "现行", "东岸证券": "等着"} and values(world, "放在哪家") == {"海港银行": "现行", "东岸证券": "等着"}
        assert still_open(world) == 2


def test_a_third_value_said_while_asking_waits_too(world: World) -> None:
    """问着海港还是东岸，Bot 同一回里又说了第三家：跟这一条同一组，也不能让它先定了；别的票据在哪家照收。"""
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"))
    third = {**BROKER, "key": "e71", "mention": "松岚证券", "name": "松岚证券"}

    def extract(window) -> dict[str, object]:
        found = literal(window)
        found["entities"] = [*found["entities"], third]  # type: ignore[misc]
        found["relations"] += [relation(NOTE, "托管于", third, (line.ref, line.text.rstrip("。"))) for line in window.targets if "松岚" in line.text]  # type: ignore[operator]
        return found

    run(world, day_packet("2026-11-06", "desk-bot：X1 票据我看好像在松岚证券。行里来信说 X1 票据转到东岸证券了。"
                                        f"要照来信改吗？（待确认 {code_of_open(world)}）"), extract=extract)
    assert places(world) == {"海港银行": "现行", "东岸证券": "等着"} and still_open(world) == 1


def test_a_question_that_came_up_after_the_model_judged_is_known_too(world: World) -> None:
    """模型判那一步新进的待确认，编号是第一次给出去时现算的、表里还没记下：照样认得出问的是哪一条，顺口说的别的事（他说过日子的发票）照收。"""
    def extract(window) -> dict[str, object]:
        return {**stated(window), "entities": [NOTE, BANK, BROKER, TILES], "facts": literal(window)["facts"]}

    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。", "我：青柚那批瓷砖的发票 11-18 开。"), day_packet("2026-11-05", f"{MAIL}{HOLD}"),
        extract=extract)
    with closing(connect_readonly(world.settings.library("prod").db_path)) as conn:
        (case,) = find_cases(conn).cases
    judged(world, case, "B")
    apply(world)
    run(world, day_packet("2026-11-06", f"desk-bot：青柚那批瓷砖的发票 11-20 开。来信说 {HOLD}要照来信改吗？（待确认 {code_of_open(world)}）"),
        extract=extract)
    assert values(world, "开票日期") == {"11-18": "过去", "11-20": "现行"} and still_open(world) == 1
    assert [row["state"] for row in world.rows("SELECT state FROM relations WHERE status <> 'pending'")] == ["active"]


@pytest.mark.parametrize("split", [False, True], ids=["one-message", "two-bubbles"])
def test_a_number_nobody_knows_still_settles_nothing_he_said(world: World, split: bool) -> None:
    """编号认不出是哪一条（早不用问了的、重建以后变了的）：账上已经有的（问的那两边一定在），问话里的不算；顺口说的新情况照收，他说过话的东西
    也一样。"""
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。", "我：青柚那批瓷砖 12-03 到港。", "desk-bot：青柚那批瓷砖的发票 11-18 开。"),
        day_packet("2026-11-03", f"{MAIL}X1 票据在东岸证券。"))
    asking = {"海港银行": "现行", "东岸证券": "等着"}
    lines = ["X1 票据在东岸证券。", "青柚那批瓷砖的发票 11-18 开。", "要改吗？（待确认 Q0F0F0F）"]
    run(world, day_packet("2026-11-05", *(f"desk-bot：{line}" for line in (lines if split else ["".join(lines)]))))
    assert places(world) == asking and values(world) == {"12-03": "现行"}
    assert [row["n"] for row in world.rows("SELECT count(*) AS n FROM fact_claims WHERE value = '11-18'")] == [1]
    lines = ["X1 票据在东岸证券。", "青柚那批瓷砖的发票 11-20 开。", "青柚那批瓷砖改到 12-20 到港。", "要改吗？（待确认 Q0F0F0F）"]
    run(world, day_packet("2026-11-06", *(f"desk-bot：{line}" for line in (lines if split else ["".join(lines)]))))
    after = ({"11-18": "过去", "11-20": "现行"}, {"12-03": "过去", "12-20": "现行"})
    assert places(world) == asking and (values(world, "开票日期"), values(world)) == after
    assert requeue_packets(world.settings, "prod", ["2026-11-06_2330_desk-bot"])
    (item,) = checked_items(world, literal)
    for _ in range(2):  # 同一个窗口重写一遍：它自己上回写的不算“账上已经有的”
        with closing(world.ledger()) as conn:
            assert LedgerWriter(conn, extracted_by="l3-v1 fake", embedding_model="fake-embedding").write_window(item, {})
        assert places(world) == asking and (values(world, "开票日期"), values(world)) == after
    run(world, day_packet("2026-11-07", "desk-bot：X1 票据在东岸证券。"))  # 不是在问：照旧算 Bot 说的
    assert places(world) == {"海港银行": "结束", "东岸证券": "现行"}


NEWS = (("到期日", "12 月 20 日"), ("名义本金", "100 万"), ("年费", "300"), ("联系人", "海港银行张经理"))
RETOLD = (("放在哪家", "海港银行"), ("放在哪家", "东岸证券"), ("去向", "从海港银行转到东岸证券"), ("现状", ""))


@pytest.mark.parametrize("numbered", [True, False], ids=["known-number", "unknown-number"])
def test_news_told_while_asking_is_kept_and_the_retelling_is_counted(world: World, numbered: bool) -> None:
    """问的是“在哪家”，同一条里顺口说的到期日、金额、费率、联系人照收；只丢没写值的、值就是那两家的，丢了几条记在数里。编号认不出的，只丢账上
    已经有的那两条关系。"""
    def extract(window) -> dict[str, object]:  # noqa: ANN001
        found = literal(window)
        for line in window.targets:
            if "到期" in line.text:
                found["facts"] += [l3_fact(window, line.text, line.text, subject=str(NOTE["key"]), attribute=name, value=value,  # type: ignore[operator]
                                           entities=[{"key": one["key"], "role": "other"} for one in (NOTE, BANK, BROKER)]) for name, value in NEWS + RETOLD]
        return found

    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"))
    code = code_of_open(world) if numbered else "Q0F0F0F"
    deliver(world, day_packet("2026-11-06", "desk-bot：来信说 X1 票据从海港银行转到东岸证券了，12 月 20 日到期，名义本金 100 万，年费 300，"
                                            f"联系人海港银行张经理。要照来信改吗？（待确认 {code}）"))
    (item,) = checked_items(world, extract)
    with closing(world.ledger()) as conn:
        writer = LedgerWriter(conn, extracted_by="l3-v1 fake", embedding_model="fake-embedding")
        assert writer.write_window(item, {})
        kept = {(row["attribute"], row["value"]) for row in conn.execute("SELECT attribute, value FROM facts")}
    assert kept == {*NEWS, *(() if numbered else ((name, value or None) for name, value in RETOLD))}
    assert writer.stats.asking_dropped == (2 + len(RETOLD) if numbered else 2)
    assert places(world) == {"海港银行": "现行", "东岸证券": "等着"} and still_open(world) == 1


@pytest.mark.parametrize("kind", list(KINDS))
def test_a_packet_that_came_late_does_not_bring_the_retelling_back(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """问过以后，又来了一包更早的（邮件早就说过一回）：整本重建时那一条的编号跟问话里写的不一样了，问话里复述的照旧不算，还在问。"""
    words, look, old, new = KINDS[kind], KINDS[kind][4], KINDS[kind][5], KINDS[kind][6]
    first = [day_packet("2026-11-01", f"我：{words[0]}"), day_packet("2026-11-05", f"{MAIL}{words[1]}")]
    run(world, *first)
    asking = day_packet("2026-11-06", f"desk-bot：{words[2]}", f"desk-bot：{words[3]}", f"desk-bot：要照来信改吗？（待确认 {code_of_open(world)}）")
    late = day_packet("2026-11-03", f"{MAIL}{words[1]}")
    run(world, asking, late)
    fresh = rebuilt_world(tmp_path, monkeypatch)
    run(fresh, first[0], late, first[1], asking)
    for one in (world, fresh):
        assert look(one) == {old: "现行", new: "等着"} and still_open(one) == 1


def test_someone_else_writing_the_number_is_not_the_bot_asking(world: World) -> None:
    """主人自己的话里带着编号，说的照算。"""
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"))
    run(world, day_packet("2026-11-06", f"我：X1 票据在东岸证券（待确认 {code_of_open(world)}）。X1 票据在东岸证券。"))
    assert places(world) == {"海港银行": "结束", "东岸证券": "现行"}


# (他说的, 邮件说的, 他答的, 后来海港那一条是什么样)。先停的走“是不是要改”那一种问法（正式库没开模型判），别的是“要不要照来信改”
@pytest.mark.parametrize(("his", "mail", "reply", "after"), [
    ("X1 票据在海港银行。", HOLD, "没停，还在做。", "active"), ("X1 票据在海港银行。", HOLD, "停了。", "paused"),
    ("X1 票据在海港银行。", HOLD, "不用改。", "active"), ("X1 票据在海港银行。", HOLD, "照邮件改。", "paused"),
    (HOLD, "X1 票据在海港银行。", "没停。", "active"), (HOLD, "X1 票据在海港银行。", "还停着。", "paused"),
    ("X1 票据在海港银行。", OVER, "还在。", "active"), ("X1 票据在海港银行。", OVER, "对，早就转走了。", "ended"),
    ("X1 票据在海港银行。", OVER, "来信说错了。", "active"), ("X1 票据在海港银行。", OVER, "以来信为准。", "ended"),
    (OVER, "X1 票据在海港银行。", "还在。", "active"), (OVER, "X1 票据在海港银行。", "早就转走了。", "ended"),
])
def test_the_same_words_answer_either_way_round(world: World, his: str, mail: str, reply: str, after: str) -> None:
    """“没停”“还在”答的是哪一边，看问的是哪一种；答完就定了，一样的信再来也不问。"""
    run(world, day_packet("2026-11-01", f"我：{his}"), day_packet("2026-11-05", f"{MAIL}{mail}"), extract=stated)
    run(world, day_packet("2026-11-06", f"desk-bot：行里来信说的和你说的对不上，要照来信改吗？（待确认 {code_of_open(world)}）", f"我：{reply}"),
        day_packet("2026-11-12", f"{MAIL}{mail}"), extract=stated)
    live = {row["state"] for row in world.rows("SELECT state FROM relations WHERE status <> 'pending' AND superseded_by IS NULL")}
    assert len(settled(world)) == 1 and still_open(world) == 0 and (live - {"ended"} or live) == {after}


@pytest.mark.parametrize(("reply", "day"), [("照来信改。", "12-09"), ("不用改。", "12-03"), ("来信说错了", "12-03")])
def test_answering_a_maybe_date_without_naming_it(world: World, reply: str, day: str) -> None:
    """“可能 12-09 到港”：答“照来信改”就是改成 12-09，不用他再念一遍日子。"""
    def maybe(window) -> dict[str, object]:
        found = literal(window)
        for fact in found["facts"]:  # type: ignore[attr-defined]
            fact["certainty"] = "vague" if "可能" in str(fact["evidence"]) else "stated"
        return found

    run(world, day_packet("2026-11-01", "我：青柚那批瓷砖 12-03 到港。"), day_packet("2026-11-05", f"{MAIL}青柚那批瓷砖可能 12-09 到港。"), extract=maybe)
    run(world, day_packet("2026-11-06", f"desk-bot：来信说可能改日子，是不是要改？（待确认 {code_of_open(world)}）", f"我：{reply}"), extract=maybe)
    assert [one for one, live in values(world).items() if live == "现行"] == [day] and still_open(world) == 0


def test_as_i_said_is_not_taken_when_the_new_words_are_his_own(world: World) -> None:
    """冻结着 12-03，他自己后来说了 12-09，Bot 问要不要改：答“按我说的来”，说的多半是新的，不能认成留原来的；不定，还问。"""
    run(world, day_packet("2026-11-01", "我：青柚那批瓷砖 12-03 到港。"))
    freeze(world.settings, "prod", [row["fact_id"] for row in world.rows("SELECT fact_id FROM facts")])
    run(world, day_packet("2026-11-05", "我：青柚那批瓷砖 12-09 到港。"))
    run(world, day_packet("2026-11-06", f"desk-bot：冻结着的和新说的对不上，要不要照新说的改？（待确认 {code_of_open(world)}）", "我：按我说的来。"))
    assert settled(world) == [] and still_open(world) == 1


def joined(window) -> dict[str, object]:
    """真调时见过的样子：问话那一行和主人的回答合起来当一处证据。"""
    found = []
    for number, line in enumerate(window.targets):
        text = line.text.rstrip("。")
        if "要照来信改吗" in text:
            reply = next(one for one in window.targets[number + 1:] if "待确认" not in one.text)
            bank = BANK if "不用" in reply.text else BROKER
            found.append(relation(NOTE, "托管于", bank, (line.ref, text), (reply.ref, reply.text.rstrip("。"))))
        elif "待确认" not in text and "改" not in text:
            found += [relation(NOTE, "托管于", bank, (line.ref, text)) for bank in (BANK, BROKER) if str(bank["name"]) in text]
    return {"entities": [NOTE, BANK, BROKER], "facts": [], "relations": found}


@pytest.mark.parametrize(("reply", "after", "decision"), [("对，改吧。", {"海港银行": "结束", "东岸证券": "现行"}, "keep_new"),
                                                          ("不用改。", {"海港银行": "现行", "东岸证券": "结束"}, "keep_frozen")])
def test_a_question_and_its_answer_taken_as_one_piece_of_evidence(world: World, reply: str, after: dict[str, str], decision: str) -> None:
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"), extract=joined)
    ask = f"desk-bot：X1 票据记着在海港银行，行里来信说转到东岸证券了，要照来信改吗？（待确认 {code_of_open(world)}）"
    run(world, day_packet("2026-11-06", ask, f"我：{reply}"), day_packet("2026-11-09", f"{MAIL}X1 票据转到东岸证券了。"), extract=joined)
    assert places(world) == after and settled(world) == [decision] and still_open(world) == 0
    quoted = {row["sentence_id"] for row in world.rows("SELECT sentence_id FROM relation_evidence")}
    assert not any("要照来信改吗" in row["text"] for row in world.rows("SELECT sentence_id, text FROM raw_sentences") if row["sentence_id"] in quoted)


@pytest.mark.parametrize(("kind", "reply"), [
    ("relation", "不用改，X1 票据还在海港银行。"), ("relation", "X1 票据还在海港银行，不改。"), ("relation", "X1 票据还在海港银行。"),
    ("relation", "不用改，留原来的。"), ("fact", "不用改，青柚那批瓷砖还是 12-03 到港。"), ("fact", "青柚那批瓷砖还是 12-03 到港，不改。"),
    ("fact", "青柚那批瓷砖还是 12-03 到港。"), ("fact", "不用改。"),
])
def test_the_most_natural_no_is_remembered(world: World, kind: str, reply: str) -> None:
    """回答里又说了一遍原来的：照样记成他否过，一样的信再来几封都不问。"""
    words, look, old, new = KINDS[kind], KINDS[kind][4], KINDS[kind][5], KINDS[kind][6]
    run(world, day_packet("2026-11-01", f"我：{words[0]}"), day_packet("2026-11-05", f"{MAIL}{words[1]}"))
    run(world, day_packet("2026-11-06", f"desk-bot：要照来信改吗？（待确认 {code_of_open(world)}）", f"我：{reply}"))
    assert settled(world) == ["keep_frozen"]
    for day in (8, 12, 16):
        run(world, day_packet(f"2026-11-{day:02d}", f"{MAIL}{words[1]}"))
        assert look(world)[old] == "现行" and look(world)[new] == ENDED[kind] and still_open(world) == 0


@pytest.mark.parametrize("reply", ["对，X1 票据改成东岸证券。", "改吧，X1 票据是在东岸证券了。", "X1 票据在东岸证券。"])
def test_a_yes_that_names_the_new_one_is_remembered_too(world: World, reply: str) -> None:
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"), day_packet("2026-11-05", f"{MAIL}X1 票据转到东岸证券了。"))
    run(world, day_packet("2026-11-06", f"desk-bot：要照来信改吗？（待确认 {code_of_open(world)}）", f"我：{reply}"))
    assert places(world) == {"海港银行": "结束", "东岸证券": "现行"} and settled(world) == ["keep_new"] and still_open(world) == 0


def test_everything_written_in_one_go_comes_out_the_same(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """整本重建是几包一起写的：写到问话那一包时，待确认是刚进的、编号还没记下，照样认得出问的是哪一条，顺口说的别的事照收。"""
    first = [day_packet("2026-11-01", "我：青柚那批瓷砖 12-03 到港。"), day_packet("2026-11-05", f"{MAIL}青柚那批瓷砖 12-09 到港。")]
    run(world, *first)
    asking = day_packet("2026-11-06", "desk-bot：青柚那批瓷砖的发票 11-20 开。货代来信说青柚那批瓷砖 12-09 到港。"
                                      f"要照来信改吗？（待确认 {code_of_open(world)}）", "我：不用改。")
    run(world, asking)
    fresh = rebuilt_world(tmp_path, monkeypatch)
    deliver(fresh, *first, asking)
    write(fresh, literal).close()
    for one in (world, fresh):
        assert values(one) == {"12-03": "现行", "12-09": "过去"} and values(one, "开票日期") == {"11-20": "现行"}
        assert settled(one) == ["keep_frozen"] and still_open(one) == 0
