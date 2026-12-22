"""撤回过的话，Bot 又原样说了一遍，挡住（javmem.application.governance.repeats，D343）；同一个包换了版本、说话人变了，点名撤回的照样算（raw.index）。

点名撤回过的事实，Bot 换个说法又说的在 test_withdrawn_facts.py（D354）；整本重建的在 test_rebuild.py；随机的在 property/test_rule22_withdraw.py。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from helpers import World, build_packet
from test_rebuild import bytes_have, chat, fake_round, q
from test_write import deliver

from javmem.application.governance.audit import describe, packet_trail
from javmem.application.governance.repeats import RECOUNTED, REPEATED, _pieces, said_by_a_bot
from javmem.application.governance.withdraw import _import_records, export_records, purge, unwithdraw, withdraw
from javmem.application.operations.patrol import patrol_report
from javmem.domain.extraction.merge import name_key
from javmem.domain.intake.said import same as same_words
from javmem.infrastructure.storage.raw_index import sentence_hash
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

SAID = "青柚那批瓷砖 12 月 9 日到港，一共 83 箱。"
HELLO = "老周 9 点到仓库。"
P1, P3, P5 = (f"2026-11-0{day}_2330_desk-bot" for day in (1, 3, 5))
BOTS = """format: javmem-lexicon/2
bots:
  - names: [小栈, 栈栈]
  - names: [desk-bot]
  - names: [books-bot]
  - names: [trial-bot]
"""


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """编的钟：收件、撤回、巡检都照它。"""
    state = {"now": "2026-11-01T23:40:00+08:00"}
    monkeypatch.setattr(Settings, "now", lambda self: datetime.fromisoformat(state["now"]))
    return lambda moment: state.update(now=f"2026-{moment}:00+08:00")


def said(world: World, packet_id: str) -> list[tuple[str, str, bool]]:
    """一个包里说了那句的几处：(谁, 原话, 撤回了没有)。"""
    return [(row["speaker"], row["text"], row["withdrawn_at"] is not None) for row in world.rows(
        "SELECT speaker, text, withdrawn_at FROM raw_sentences WHERE packet_id = ? AND text LIKE '%83%' ORDER BY seq", packet_id)]


def facts(world: World) -> list[str]:
    return [row[0] for row in world.rows("SELECT content FROM facts WHERE content LIKE '%83%' ORDER BY fact_id")]


def gone(world: World, clock, how: str = "packet", line: str = f"我：{SAID}") -> None:  # noqa: ANN001
    """11 月 1 日说了那句，11 月 2 日早上八点撤回（整包、点名那一句、点名那条事实）。"""
    deliver(world, chat("2026-11-01", line, f"我：{HELLO}"))
    fake_round()
    clock("11-02T08:00")
    (sentence,) = world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%83%'", P1)
    (fact,) = world.rows("SELECT DISTINCT fact_id FROM evidence WHERE sentence_id = ?", sentence[0])
    withdraw(world.settings, "prod", **{"packet": {"packets": [P1]}, "sentence": {"sentences": [sentence[0]]}, "fact": {"facts": [fact[0]]}}[how])


@pytest.mark.parametrize(("one", "other", "same"), [
    (SAID, "青柚那批瓷砖12月9日到港, 一共83箱", True),
    (SAID, "“青柚那批瓷砖”　１２ 月 ９ 日到港；一共 ８３ 箱！！", True),
    (SAID, "**青柚那批瓷砖** 12 月 9 日到港，一共 `83` 箱 📦", True),
    (SAID, "[外部:邮件] 青柚那批瓷砖 12 月 9 日到港，一共 83 箱。", True),
    (SAID, "[语音][转发 自 老周] 青柚那批瓷砖 12 月 9 日到港，一共 83 箱。", True),
    ("合同号是 XQ-2031-7 的那份", "合同号是 xq-2031-7 的那份。", True),
    (SAID, "⚠️ 青柚那批瓷砖 12 月 9 日到港，一共 83 箱。", True),
    (SAID, "1️⃣ 青柚那批瓷砖 12 月 9 日到港，一共 83 箱 ✔️", True),
    (SAID, "👍🏻👨‍💻 青柚那批瓷砖 12 月 9 日到港，一共 83 箱。", True),
    (SAID, "青柚那批\u200b瓷砖 12 月 9 日到港，\ufeff一共 83 箱。", True),
    (SAID, "**[外部:网页]** 青柚那批瓷砖 12 月 9 日到港，一共 83 箱。", True),
    ("合同号是 XQ-2031-7 的那份", "合同号是 XQ–2031‑7 的那份", True),
    ("下周到 3 - 5 个柜子", "下周到 3~5 个柜子", True),
    ("这一批一共 1,200 箱货", "这一批一共 1200 箱货", True),
    ("海外网关连通检查 ✅", "海外网关连通检查", True),
    ("海外网关连通检查 ✅", "海外网关连通检查 ❌", False),
    ("⏳ 给青柚发合同，等他签回", "✅ 给青柚发合同，等他签回", False),
    ("恒生科技指数今天 ▲1.2%", "恒生科技指数今天 ▼1.2%", False),
    ("这一单先放进蓝色那一栏 🔵", "这一单先放进蓝色那一栏 🟣", False),
    ("夜里降到 –5 度要保温", "夜里降到 5 度要保温", False),
    ("这个月账上是（300）元", "这个月账上是 300 元", False),
    ("利率先按 .5 算着看看", "利率先按 5 算着看看", False),
    ("先学 C# 再做这个接口", "先学 C 再做这个接口", False),
    ("从海港银行 → 东岸证券", "从海港银行 东岸证券", False),
    (SAID, "青柚那批瓷砖 12 月 9 日到港，一共 84 箱。", False),
    (SAID, "青柚那批瓷砖 12 月 9 日到港，一共 83 箱了。", False),
    (SAID, "青柚那批瓷砖 12 月 9 日到港，一共 83 箱？", False),
    ("报价是 12.5 元一件", "报价是 125 元一件", False),
    ("1. 5 个箱子已经到仓库", "15 个箱子已经到仓库", False),
    ("夜里降到 -5 度要保温", "夜里降到 5 度要保温", False),
    ("毛利先按 30% 算着看", "毛利先按 30 算着看", False),
    ("运费 $300 已经付过了", "运费 ¥300 已经付过了", False),
    ("会议改到 14:30 开始", "会议改到 1430 开始", False),
])
def test_what_counts_as_the_same_words(one: str, other: str, same: bool) -> None:
    assert same_words(one, other) is same_words(other, one) is same


LEADS = "🔴🟠🟡🔄📈📉"  # Bot 放在句首当重点记号的（4a）


@pytest.mark.parametrize(("one", "other", "alike"), [
    *((SAID, f"{mark} {SAID}", True) for mark in LEADS),
    (SAID, f"- 🔴 {SAID}", True),
    (SAID, f"**🔴 {SAID}**", True),
    (SAID, f"[转发 自 老周] 📈 {SAID}", True),
    (SAID, f"🔴 🟡 {SAID}", True),
    (f"🔴 {SAID}", f"📈 {SAID}", True),
    (f"🔴 {SAID}", f"❌ {SAID}", True),
    *((SAID, f"{mark} {SAID}", False) for mark in "❌🚫⏳"),
    (SAID, f"🔴{SAID}", False),
    (SAID, f"{SAID[:7]} 🔴 {SAID[7:]}", False),
    (f"🔴 {SAID}", f"🔴 {SAID.replace('83', '84')}", False),
    (f"1. {SAID}", f"1. 🔴 {SAID}", False),  # 已知不去（审阅 night8，第六任 12-20 定）：前面带编号的
    (SAID, f"🔴🔴 {SAID}", False),  # 已知不去：两个记号挨着没空格的
])
def test_a_mark_at_the_start_only_for_emphasis_is_left_out_too(one: str, other: str, alike: bool) -> None:
    """4a（审阅 review-wd 剩的低，u17_keys）：Bot 常在句首放个 🔴🟠🟡🔄📈📉、后面空一格，当重点记号，不是“没通过、等着、涨”：比撤回过的话时，
    去掉了也比一回。❌🚫⏳ 有意思，不去；不在句首的、后面没跟空白的不算。same 不动：同一个包换了版本（raw.index）照旧。"""
    from javmem.domain.intake.said import alike as alike_words

    assert alike_words(one, other) is alike_words(other, one) is alike
    assert not same_words(SAID, f"🔴 {SAID}")


@pytest.mark.parametrize(("speaker", "bot"), [("别的 Bot", True), ("别的Bot（投资）", True), ("其他 bot", True), ("另一个 Bot(投资)", True), ("栈栈", True),
                                              ("小栈（投资）", True), ("对账（夜班）", True), ("对账", False), ("别的 Botany 公司", False), ("老周", False),
                                              ("老周（财务）", False), ("栈", False)])
def test_who_counts_as_a_bot(speaker: str, bot: bool) -> None:
    """别的 Bot：打包时写成“别的 Bot（名字）”的，名单里的名字，后面加了括号说明的。这个包自己的 Bot、主人照角色认。"""
    names = frozenset(name_key(name) for name in ("小栈", "栈栈", "对账（夜班）"))
    assert said_by_a_bot("other", speaker, names) is bot
    assert said_by_a_bot("bot", speaker, names) and not said_by_a_bot("owner", speaker, names)


@pytest.mark.parametrize("how", ["packet", "sentence", "fact"])
@pytest.mark.parametrize(("who", "blocked"), [("desk-bot", True), ("别的 Bot", True), ("别的 Bot（投资）", True), ("栈栈", True), ("我", False),
                                              ("老周", False)])
def test_only_a_bot_saying_it_again_is_blocked(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str, who: str,  # noqa: ANN001
                                               blocked: bool) -> None:
    """Bot（这个包自己的、别的 Bot、Bot 名单里的）隔天又说了撤回过的那句：挡住，查不到、写不成事实、也不当上文发给模型；主人自己、同事
    又说的照样算数。"""
    names = tmp_path / "aliases.yaml"  # 栈栈是名单里的 Bot
    names.write_text(BOTS, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(names))
    world = World(world.data, Settings.from_env())
    gone(world, clock, how)
    assert facts(world) == []
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"{who}：{SAID}", "我：样品下周寄出。"))
    fake_round()
    assert said(world, P3) == [(who, SAID, blocked)]
    assert bool(facts(world)) is not blocked
    assert q(world.data / "l3" / "l3.db", "SELECT count(*) FROM windows WHERE instr(input_text, '83 箱') > 0") == [(int(not blocked),)]


@pytest.mark.parametrize(("text", "blocked"), [("青柚那批瓷砖12月9日到港, 一共83箱", True), ("青柚那批瓷砖 12 月 9 日到港，一共 83 箱？", False),
                                               ("青柚那批瓷砖 12 月 9 日到港，一共 83 箱了。", False)])
def test_the_same_words_with_other_punctuation_are_blocked_and_other_words_are_not(world: World, clock, text: str, blocked: bool) -> None:  # noqa: ANN001
    gone(world, clock)
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{text}"))
    assert [line[2] for line in said(world, P3)] == [blocked]


def test_a_short_line_is_never_blocked(world: World, clock) -> None:  # noqa: ANN001
    deliver(world, chat("2026-11-01", "desk-bot：好的，83 箱。"))
    clock("11-02T08:00")
    withdraw(world.settings, "prod", packets=[P1])
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", "desk-bot：好的，83 箱。"))
    assert said(world, P3) == [("desk-bot", "好的，83 箱。", False)]


def test_the_very_moment_of_the_withdrawal_is_not_after_it(world: World, clock) -> None:  # noqa: ANN001
    """边上的两处：点名撤回的那一秒打的包不算撤回以后打的；整包撤回的那一分钟里说的不算撤回以后说的（包只写到分钟）。晚一秒、晚一分钟就算。"""
    gone(world, clock, "sentence")  # 11-02 08:00:00
    packets = {second: build_packet(stamp=f"2026-11-02_08{second:02d}", created_at=f"2026-11-02T08:00:{second:02d}+08:00",
                                    covers_from="2026-11-01T00:00:00+08:00", covers_to="2026-11-02T08:00:00+08:00",
                                    body=f"## 原话 · 2026-11-01 20:10\n- [2026-11-01 20:10] desk-bot：{SAID}\n") for second in (0, 1)}
    clock("11-06T08:00")
    deliver(world, *packets.values())
    assert [said(world, f"2026-11-02_08{second:02d}_desk-bot")[0][2] for second in (0, 1)] == [False, True]
    withdraw(world.settings, "prod", packets=[f"2026-11-02_08{second:02d}_desk-bot" for second in (0, 1)])


@pytest.mark.parametrize(("minute", "blocked"), [(0, False), (1, True)])
def test_words_said_in_the_minute_of_the_withdrawal(world: World, clock, minute: int, blocked: bool) -> None:  # noqa: ANN001
    gone(world, clock)
    clock("11-06T08:00")
    deliver(world, build_packet(stamp="2026-11-02_2330", created_at="2026-11-02T23:30:00+08:00", covers_from="2026-11-02T00:00:00+08:00",
                                covers_to="2026-11-02T23:30:00+08:00", body=f"## 原话 · 08:00\n- [08:{minute:02d}] desk-bot：{SAID}\n"))
    assert said(world, "2026-11-02_2330_desk-bot") == [("desk-bot", SAID, blocked)]


@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_two_bots_in_one_packet_are_both_blocked(world: World, clock, how: str) -> None:  # noqa: ANN001
    """一个包里两个 Bot 先后说：照说的先后认，先说的那句挡下了，不算“别处还算数”，后说的也挡。"""
    gone(world, clock, how)
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}", f"别的 Bot（投资）：{SAID}", "我：今天先这样。"))
    assert [line[2] for line in said(world, P3)] == [True, True]


def old_words_packed_late() -> str:
    """11 月 3 日打的包，里面是 11 月 1 日说的话（换包重投、晚到的）。"""
    return build_packet(stamp="2026-11-03_2330", created_at="2026-11-03T23:30:00+08:00", covers_from="2026-11-01T00:00:00+08:00",
                        covers_to="2026-11-03T23:30:00+08:00", body=f"## 原话 · 2026-11-01 10:30–10:31\n- [2026-11-01 10:30] desk-bot：{SAID}\n")


@pytest.mark.parametrize(("how", "blocked"), [("packet", False), ("sentence", True), ("fact", True)])
def test_words_from_before_the_withdrawal_in_a_later_packet(world: World, clock, how: str, blocked: bool) -> None:  # noqa: ANN001
    """整包撤回的（多半是换包重投），Bot 在撤回以前说的话又投来一遍，照收；点名撤回一句、一条事实的，主人嫌的是这句话，撤回以后才打的包
    里 Bot 说的都挡。"""
    gone(world, clock, how)
    clock("11-03T23:40")
    deliver(world, old_words_packed_late())
    assert said(world, P3) == [("desk-bot", SAID, blocked)]


def test_a_packet_made_before_a_named_withdrawal_is_not_blocked(world: World, clock) -> None:  # noqa: ANN001
    """撤回以前就打好、撤回以后才收的包：主人撤回那会儿 Bot 已经说过了，不算又说。"""
    gone(world, clock, "sentence")
    clock("11-06T08:00")
    deliver(world, chat("2026-11-01", f"desk-bot：{SAID}").replace("_2330_desk-bot", "_2331_desk-bot"))
    assert said(world, "2026-11-01_2331_desk-bot") == [("desk-bot", SAID, False)]


def repacked(stamp: str = "2026-11-02_2340") -> str:
    """11 月 1 日那一包换了个包号重新打的，话和说话的时刻都一样。"""
    return build_packet(stamp=stamp, created_at=f"{stamp[:10]}T23:40:00+08:00", covers_from="2026-11-01T00:00:00+08:00",
                        covers_to=f"{stamp[:10]}T23:40:00+08:00",
                        body=f"## 原话 · 2026-11-01 10:30–10:31\n- [2026-11-01 10:30] 我：{SAID}\n- [2026-11-01 10:31] 我：{HELLO}\n")


@pytest.mark.parametrize("first", ["the-new-packet", "the-bot"])
def test_words_that_still_count_elsewhere_are_not_blocked(world: World, clock, first: str) -> None:  # noqa: ANN001
    """整包撤回是为了换包重投：那句话在新包里还算数，Bot 又说不挡。新包晚收到的，先挡下的放回来、重新抽；先收哪个包都一样。"""
    gone(world, clock)
    clock("11-03T23:40")
    said_again = chat("2026-11-03", f"desk-bot：{SAID}")
    for packet in (repacked(), said_again) if first == "the-new-packet" else (said_again, repacked()):
        deliver(world, packet)
        fake_round()
    assert said(world, P3) == [("desk-bot", SAID, False)] and len(facts(world)) == 1
    assert q(world.data / "l3" / "l3.db", "SELECT count(*) FROM windows WHERE window_id LIKE ? AND instr(input_text, '83 箱') > 0", f"{P3}%") == [(1,)]
    assert len(trail(world, P3)) == (0 if first == "the-new-packet" else 2)
    assert world.rows("SELECT count(*) FROM withdrawn_sentences")[0][0] == 0


@pytest.mark.parametrize("new", [f"**{SAID[:4]}**{SAID[4:]}", SAID.replace(" ", ""), f"📦 {SAID}", f"- {SAID[:2]}**{SAID[2:4]}**{SAID[4:]}",
                                 f"🔴 {SAID}"])
@pytest.mark.parametrize("which", ["the-bots", "the-new-packets"])
def test_words_that_still_count_elsewhere_count_however_they_are_written(world: World, clock, new: str, which: str) -> None:  # noqa: ANN001
    """换包重投过、还算数的话，Bot 再说时加个粗、少个空格、前面多个表情、横线（或者新包里是那样写的）：一样算数，不误挡。"""
    gone(world, clock)
    clock("11-03T23:40")
    deliver(world, repacked() if which == "the-bots" else repacked().replace(SAID, new),
            chat("2026-11-03", f"desk-bot：{new if which == 'the-bots' else SAID}"))
    assert [line[2] for line in said(world, P3)] == [False]


def test_the_search_for_the_same_words_survives_marks_put_anywhere() -> None:
    """找“别处一样的话”靠几小段查全文索引：一段被记号断开，别的段还在。"""
    from javmem.domain.language.search import searchable

    for text in (SAID, "8/13 先发 5 箱，OK 的话 12:30 装车", "Kovalt earnings next week at 14:30"):
        pieces = _pieces(text)
        assert 2 <= len(pieces) <= 12
        for at in range(1, len(text)):
            assert any(piece in searchable(f"{text[:at]}**{text[at:]}") for piece in pieces), (text, at)


@pytest.mark.parametrize("how", ["packet", "sentence"])
@pytest.mark.parametrize("who", ["我", "老周"])
def test_once_a_person_has_said_it_again_the_bot_may_repeat_it(world: World, clock, how: str, who: str) -> None:  # noqa: ANN001
    """撤回以后主人自己、同事又说了一遍，那句话算数了：Bot 再说不挡；那以前 Bot 说的那一回照样挡着。点名撤回的也一样（D354）。"""
    gone(world, clock, how)
    clock("11-05T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"), chat("2026-11-04", f"{who}：{SAID}"), chat("2026-11-05", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P3)] == [True] and [line[2] for line in said(world, P5)] == [False]


@pytest.mark.parametrize("how", ["packet", "sentence", "fact"])
@pytest.mark.parametrize(("withdrawn", "again"), [(SAID, f"🔴 {SAID}"), (SAID, f"📈 {SAID}"), (f"🔴 {SAID}", SAID), (f"🟡 {SAID}", f"📉 {SAID}")])
def test_a_mark_at_the_start_does_not_bring_the_words_back(world: World, clock, how: str, withdrawn: str, again: str) -> None:  # noqa: ANN001
    """4a：撤回过的话，Bot 在句首加个、去掉、换一个重点记号又说一遍，照样挡（审阅 review-wd 剩的低，u17_keys）。"""
    gone(world, clock, how, line=f"我：{withdrawn}")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{again}"))
    assert said(world, P3) == [("desk-bot", again, True)]


@pytest.mark.parametrize("how", ["packet", "sentence"])
@pytest.mark.parametrize(("person", "bot"), [(f"🔴 {SAID}", SAID), (SAID, f"🔴 {SAID}")])
def test_a_person_saying_it_again_with_or_without_a_mark_lets_the_bot_repeat_it(world: World, clock, how: str, person: str,  # noqa: ANN001
                                                                                bot: str) -> None:
    """撤回以后同事又说了一遍，句首多个、少个重点记号也是这句话：算数了，Bot 再说不挡；那以前 Bot 说的照样挡。"""
    gone(world, clock, how)
    clock("11-05T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{bot}"), chat("2026-11-04", f"老周：{person}"), chat("2026-11-05", f"desk-bot：{bot}"))
    assert [line[2] for line in said(world, P3)] == [True] and [line[2] for line in said(world, P5)] == [False]


@pytest.mark.parametrize(("bot", "again"), [(f"🔴 {SAID}", SAID), (SAID, f"🔴 {SAID}")])
def test_a_blocked_line_comes_back_when_a_late_repack_says_it_with_or_without_a_mark(world: World, clock, bot: str, again: str) -> None:  # noqa: ANN001
    """整包撤回以后 Bot 先说了、挡下了；换包重投的那一包晚到，句首多个、少个重点记号：那句话还算数，挡下的放回来。"""
    gone(world, clock)
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{bot}"))
    assert [line[2] for line in said(world, P3)] == [True]
    deliver(world, repacked().replace(f"我：{SAID}", f"我：{again}"))
    assert [line[2] for line in said(world, P3)] == [False]


def test_a_named_line_is_blocked_even_if_it_still_counts_elsewhere(world: World, clock) -> None:  # noqa: ANN001
    """点名撤回的严一点：别的包里那一句没动（列在报告的 copies_elsewhere 里），Bot 以后又说的照样挡。"""
    deliver(world, chat("2026-11-01", f"老周：{SAID}").replace("_2330_desk-bot", "_2331_desk-bot"))
    gone(world, clock, "sentence")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P3)] == [True]


def test_undoing_the_packet_where_it_counted_gives_the_bots_line_back(world: World, clock) -> None:  # noqa: ANN001
    """两个包里都有那句，都撤回了，Bot 又说被挡下；解除其中一个，那句话又算数了，挡下的放回来。"""
    deliver(world, chat("2026-11-01", f"老周：{SAID}").replace("_2330_desk-bot", "_2331_desk-bot"))
    gone(world, clock)
    withdraw(world.settings, "prod", packets=["2026-11-01_2331_desk-bot"])
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"))
    assert said(world, P3) == [("desk-bot", SAID, True)]
    clock("11-04T08:00")
    unwithdraw(world.settings, "prod", ["2026-11-01_2331_desk-bot"])
    assert said(world, P3) == [("desk-bot", SAID, False)] and "放回来了" in trail(world, P3)[-1]
    assert world.rows("SELECT extraction FROM packets WHERE packet_id = ?", P3)[0][0] == "queued"


@pytest.mark.parametrize("purged", [False, True])
@pytest.mark.parametrize(("day", "blocked"), [(3, False), (5, True)])
def test_words_said_while_another_packet_still_counted(world: World, clock, day: int, blocked: bool, purged: bool) -> None:  # noqa: ANN001
    """两个包里都有那句，2 日撤回一个，4 日撤回另一个（再彻底删除）：中间 Bot 说的、晚到的，那会儿别处还算数，不挡；两个都撤回以后说的才挡。"""
    other = "2026-11-01_2331_desk-bot"
    deliver(world, chat("2026-11-01", f"老周：{SAID}").replace("_2330_desk-bot", "_2331_desk-bot"))
    gone(world, clock)
    clock("11-04T08:00")
    withdraw(world.settings, "prod", packets=[other])
    if purged:
        purge(world.settings, "prod", other)
    clock("11-06T08:00")
    deliver(world, chat(f"2026-11-0{day}", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P3 if day == 3 else P5)] == [blocked]


def causes(world: World, packet_id: str) -> list[str | None]:
    """一个包里撤回了的几句，记录里写着因为什么（主人点名的是空的）。"""
    records = {row["sentence_hash"]: row["cause"] for row in world.rows("SELECT sentence_hash, cause FROM withdrawn_sentences WHERE packet_id = ?",
                                                                       packet_id)}
    return [records[sentence_hash(row["speaker"], row["text"])] for row in world.rows(
        "SELECT speaker, text FROM raw_sentences WHERE packet_id = ? AND withdrawn_at IS NOT NULL ORDER BY seq", packet_id)]


@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_what_follows_a_blocked_line_goes_and_comes_back_with_it(world: World, clock, how: str) -> None:  # noqa: ANN001
    """挡下的那一句，同一个包里 Bot 的复述、主人引着它的那一行也标上，原因写的和那一句一样，不是“主人点名撤回”：Bot 以后再说那句复述不挡、不
    报；解除撤回，一起回来。"""
    gone(world, clock, how)
    echo = f"收到，{SAID[:-1]}，我盯着。"
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"别的 Bot（投资）：{SAID}", f"desk-bot：{echo}", f"我：行，就这样办吧。\n  > [引用 10:30 别的 Bot（投资）] {SAID[:-1]}"))
    assert [line[2] for line in said(world, P3)] == [True, True, True] and causes(world, P3) == [P1] * 3
    assert len(trail(world, P3)) == 1  # 留痕只记挡下的那一句
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", "我：今天先这样。"))  # 又收了别的包、不点名再跑一回撤回，记的还是那样
    withdraw(world.settings, "prod")
    assert [line[2] for line in said(world, P3)] == [True, True, True] and causes(world, P3) == [P1] * 3
    clock("11-05T23:40")
    deliver(world, chat("2026-11-05", f"desk-bot：{echo}"))
    assert said(world, P5) == [("desk-bot", echo, False)]
    assert [item.packet_id for item in patrol_report(world.settings).items if item.kind == REPEATED] == ([P3] if how == "sentence" else [])
    if how == "packet":
        unwithdraw(world.settings, "prod", [P1])
        assert [line[2] for line in said(world, P3)] == [False, False, False] and causes(world, P3) == []
        clock("11-07T23:40")
        deliver(world, chat("2026-11-07", f"desk-bot：{SAID}"))
        assert said(world, "2026-11-07_2330_desk-bot") == [("desk-bot", SAID, False)]


def weekly(day: str, caption: str, *rows: str) -> str:
    """Bot 发周报的一天：说一句，带一份附件。"""
    return chat(day, f"desk-bot：{caption}", "我：好，我晚上再仔细看一遍。") + (
        '\n## 附件\n\n### 附件 · 经营周报.txt\n```yaml\nname: "经营周报.txt"\ntype: "text/plain"\nsize: 120\nof: {section: 1, line: 1}\ntext: full\n```\n'
        + "".join(f"  {row}\n" for row in rows))


@pytest.mark.parametrize("how", ["packet", "sentence"])
@pytest.mark.parametrize(("caption", "blocked"), [("今天的经营周报整理好了，在附件里。", True), ("[文件:经营周报.txt]", False)])
def test_the_new_file_under_a_repeated_caption_is_kept(world: World, clock, how: str, caption: str, blocked: bool) -> None:  # noqa: ANN001
    """Bot 每天同一句话带一份新附件，前一份连话一起撤回过：新的一天那句话挡下（整行只有附件记号的不比），新附件是新的，一句都不跟着没。"""
    deliver(world, weekly("2026-11-01", caption, "松岚那批货上周已经结清了。"))
    clock("11-02T08:00")
    withdraw(world.settings, "prod", **({"packets": [P1]} if how == "packet" else {"sentences": [f"{P1}#1.1.1"]}))
    clock("11-03T23:40")
    new = ["东岸这周新签了三份合同。", "越南工厂下周二恢复开工。"]
    deliver(world, weekly("2026-11-03", caption, *new))
    fake_round()
    rows = {row["text"]: row["withdrawn_at"] is not None for row in world.rows("SELECT text, withdrawn_at FROM raw_sentences WHERE packet_id = ?", P3)}
    assert rows[caption] is blocked and [rows[line] for line in new] == [False, False]
    sent = "\n".join(row[0] for row in q(world.data / "l3" / "l3.db", "SELECT input_text FROM windows WHERE window_id LIKE ?", f"{P3}%"))
    assert all(line in sent for line in new) and (caption in sent) is not blocked


def trail(world: World, packet_id: str) -> list[str]:
    conn = world.ledger()
    try:
        return [describe(row) for row in packet_trail(conn, packet_id)["audit"]]
    finally:
        conn.close()


def test_a_blocked_line_leaves_a_trace_and_undo_lets_it_back(world: World, clock) -> None:  # noqa: ANN001
    """整包撤回的：留痕说得出是因为哪个包，巡检说一声、不算要看的；解除撤回那个包，挡下的放回来、重新抽，也留一行。"""
    gone(world, clock)
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"))
    (line,) = trail(world, P3)
    assert "挡住了" in line and P1 in line and "83" not in line
    report = patrol_report(world.settings)
    assert [note for note in report.notes if "1 句（1 个包）" in note] and not [item for item in report.items if item.kind == REPEATED]
    clock("11-05T08:00")
    assert patrol_report(world.settings).notes == []  # 只说最近的
    unwithdraw(world.settings, "prod", [P1])
    fake_round()
    assert said(world, P3) == [("desk-bot", SAID, False)] and facts(world)
    assert len(trail(world, P3)) == 2 and "放回来了" in trail(world, P3)[-1]
    clock("11-05T23:40")  # 解除以后不再挡
    deliver(world, chat("2026-11-05", f"desk-bot：{SAID}"))
    assert said(world, P5) == [("desk-bot", SAID, False)]


def test_a_named_line_said_again_is_reported_once_per_packet(world: World, clock) -> None:  # noqa: ANN001
    """主人点名撤回过的那句，Bot 又说了：巡检报一条要看的，说几句、不抄原话，能标看过了；解除撤回那个包也不放回来。"""
    gone(world, clock, "sentence")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}", f"别的 Bot（投资）：{SAID}"))
    report = patrol_report(world.settings)
    assert not [note for note in report.notes if "句（" in note]  # 那一句只说整包撤回的
    (item,) = [item for item in report.items if item.kind == REPEATED]
    assert item.packet_id == P3 and "2 句" in item.message and "83" not in item.message and item.ref
    assert main(["patrol", "--ack", item.ref]) == 0
    assert not [one for one in patrol_report(world.settings).items if one.kind == REPEATED]
    withdraw(world.settings, "prod", packets=[P1])
    unwithdraw(world.settings, "prod", [P1])
    assert [line[2] for line in said(world, P3)] == [True, True] and [line[2] for line in said(world, P1)] == [True]


def recounted_on(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """开了“重新算数了说一声”的开关（JAVMEM_PATROL_RECOUNTED）。"""
    monkeypatch.setenv("JAVMEM_PATROL_RECOUNTED", "1")
    return World(world.data, Settings.from_env())


def recounted(world: World) -> list:  # type: ignore[type-arg]
    return [item for item in patrol_report(world.settings).items if item.kind == RECOUNTED]


@pytest.mark.parametrize("who", ["老周", "我", "新来的bot"])
def test_a_named_line_counting_again_is_reported(world: World, clock, monkeypatch: pytest.MonkeyPatch, who: str) -> None:  # noqa: ANN001
    """4b（主人 12-20 点的“提醒我”，D464）：点名撤回过的那句，撤回以后只要有一个不在 Bot 名单上的名字说了一遍（同事、主人自己，也可能是
    还没进名单的新 Bot、标错成“我”的 Bot），就重新算数，以后所有 Bot 再说都放行，原来巡检一声不吭。现在报一条要看的：哪个包、谁说的，
    不抄原话；能标看过了，标了以后再认一遍（撤回别的、整本认）不又冒出来。"""
    world = recounted_on(world, monkeypatch)
    gone(world, clock, "sentence")
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", f"{who}：{SAID}"))
    (item,) = recounted(world)
    assert item.packet_id == "2026-11-04_2330_desk-bot" and f"是“{who}”说的" in item.message and "重新算数" in item.message
    assert "83" not in item.message and item.ref
    assert main(["patrol", "--ack", item.ref]) == 0
    withdraw(world.settings, "prod", packets=[P1])  # 撤回别的：整本再认一遍
    clock("11-05T23:40")
    deliver(world, chat("2026-11-05", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P5)] == [False]  # Bot 再说照旧放行：只是说一声
    assert recounted(world) == []


def test_withdrawing_it_again_keeps_the_note_until_it_is_acked(world: World, clock, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """说的不是人（新 Bot 还没进名单）：主人再点名撤回一次，Bot 以后再说又挡；这条提醒不自己关，标看过了才不报。那个包整包撤回的关掉。"""
    world = recounted_on(world, monkeypatch)
    gone(world, clock, "sentence")
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", f"新来的bot：{SAID}"))
    (sentence,) = world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%83%'", "2026-11-04_2330_desk-bot")
    withdraw(world.settings, "prod", sentences=[sentence[0]])
    clock("11-05T23:40")
    deliver(world, chat("2026-11-05", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P5)] == [True]
    (item,) = recounted(world)
    withdraw(world.settings, "prod", packets=["2026-11-04_2330_desk-bot"])
    assert recounted(world) == []


def test_a_new_revision_of_his_packet_is_reported_once_more(world: World, clock, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """审阅 night8（反例 ce7）：标了看过了以后，说话人那个包来了新一版，那句还在：照别的按版本记的提醒一样，新一版再报一条（说明里写清）；
    再认一遍不多报。"""
    world = recounted_on(world, monkeypatch)
    gone(world, clock, "sentence")
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", f"老周：{SAID}"))
    (item,) = recounted(world)
    assert main(["patrol", "--ack", item.ref]) == 0 and recounted(world) == []
    clock("11-05T09:00")
    deliver(world, chat("2026-11-04", f"老周：{SAID}", "老周：补一句，下午再说。", revision=2))
    (again,) = recounted(world)
    assert again.revision == 2 and "是“老周”说的" in again.message
    withdraw(world.settings, "prod")
    assert len(recounted(world)) == 1


def test_a_whole_packet_counting_again_is_not_reported(world: World, clock, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """整包撤回的，人又说了一遍：本来就是别处算数就放行，不报。"""
    world = recounted_on(world, monkeypatch)
    gone(world, clock, "packet")
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", f"老周：{SAID}"))
    assert recounted(world) == []


def test_counting_again_waits_in_the_ledger_until_the_switch_is_on(world: World, clock, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """开关没开（默认）：账上照记，巡检不报（--json 里也没有）。心跳、谷歌表那个程序、loop 都认得这一种了再开；开了以后
    开以前记的也报。"""
    gone(world, clock, "sentence")
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", f"老周：{SAID}"))
    assert world.rows("SELECT count(*) FROM patrol_warnings WHERE kind = ?", RECOUNTED)[0][0] == 1
    assert recounted(world) == []
    capsys.readouterr()
    main(["patrol", "--json"])
    assert RECOUNTED not in capsys.readouterr().out
    assert len(recounted(recounted_on(world, monkeypatch))) == 1



@pytest.mark.xfail(strict=True, raises=AssertionError, reason="审阅 review-wd 剩的低（u5_new），12-19 复现了、没修：收新一版时只认这一包的话和别处挡着的，"
                   "别处放行了的不再认。光把那几句标上不够：那几个包早就写过账，从它们抽的事实要跟撤回一样撤掉、重抽（writer.remove_sentences、"
                   "_window_mates），收件那边现在没有这一套，改动不小，记下来等定")
@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_a_line_relabelled_from_a_person_to_a_bot_takes_back_what_it_let_through(world: World, clock, how: str) -> None:  # noqa: ANN001
    """审阅 review-wd 剩的低（u5_new）：撤回以后 11-03 那句标成了“我”（其实是 Bot），重新算数，11-05 Bot 再说放行了；11-06 那一包出了改对的
    新一版（说话人改成别的 Bot）。原来只有改对的那一句挡上，11-05 放行了的那句还在，整本重建却会挡上，两边对不上。现在收新一版时，跟它
    同样的话、别的包里 Bot 说的也照现在的记录再认一遍：11-05 那句也挡上，跟重建一样；以后 Bot 再说也挡。"""
    gone(world, clock, how)
    P3, P5, P7 = (f"2026-11-0{day}_2330_desk-bot" for day in (3, 5, 7))
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"我：{SAID}"))
    clock("11-05T23:40")
    deliver(world, chat("2026-11-05", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P3)] == [False] and [line[2] for line in said(world, P5)] == [False]  # 那会儿当是人说的
    clock("11-06T23:40")
    body = f"## 原话 · 2026-11-03 10:30–10:59\n- [10:30] 别的 Bot（投资）：{SAID}\n"
    deliver(world, build_packet(source="desk-bot", stamp="2026-11-03_2330", body=body, revision=2, created_at="2026-11-06T23:30:00+08:00",
                                covers_from="2026-11-03T00:00:00+08:00", covers_to="2026-11-03T23:30:00+08:00", domain="[business]"))
    assert [line[2] for line in said(world, P3)] == [True] and [line[2] for line in said(world, P5)] == [True]
    clock("11-07T23:40")
    deliver(world, chat("2026-11-07", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P7)] == [True]

@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_purged_words_are_still_recognised(world: World, clock, how: str) -> None:  # noqa: ANN001
    """原文彻底删除了：指纹还在，照样挡；库里只有指纹，没有那句话。"""
    gone(world, clock, how)
    if how == "sentence":
        withdraw(world.settings, "prod", packets=[P1])
    purge(world.settings, "prod", P1)
    assert not bytes_have(world.data / "ledger" / "prod.db", "83 箱")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"))
    assert [line[2] for line in said(world, P3)] == [True]


@pytest.mark.parametrize("how", ["packet", "sentence"])
@pytest.mark.parametrize(("who", "blocked"), [("我", False), ("老周", False), ("别的 Bot（投资）", True)])
def test_said_in_the_same_minute_in_another_packet(world: World, clock, how: str, who: str, blocked: bool) -> None:  # noqa: ANN001
    """包里只写到分钟。撤回以后，同一分钟里主人、同事在别的包里也说了：算他说了、Bot 跟着说，不挡；别的 Bot 说的不算数，两句都挡。先收哪个包
    都一样。"""
    gone(world, clock, how)
    clock("11-05T23:40")
    other = chat("2026-11-03", f"{who}：{SAID}").replace("_2330_desk-bot", "_2331_desk-bot")
    bots = [chat("2026-11-03", f"desk-bot：{SAID}"), chat("2026-11-03", f"desk-bot：{SAID}").replace("_2330_desk-bot", "_2332_desk-bot")]
    deliver(world, bots[0])
    deliver(world, other)
    deliver(world, bots[1])
    assert [said(world, f"2026-11-03_{stamp}_desk-bot")[0][2] for stamp in (2330, 2331, 2332)] == [blocked] * 3


def test_what_followed_it_comes_back_when_the_words_turn_out_to_count(world: World, clock) -> None:  # noqa: ANN001
    """先挡下、后来收到的包里那句话还算数，放回来：跟着它标上的复述也一起放回来。"""
    gone(world, clock)
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"别的 Bot（投资）：{SAID}", f"desk-bot：收到，{SAID[:-1]}，我盯着。"))
    assert [line[2] for line in said(world, P3)] == [True, True]
    deliver(world, repacked())
    assert [line[2] for line in said(world, P3)] == [False, False] and causes(world, P3) == []


LOOSE = "青柚那批瓷砖12月9日到港, 一共83箱"


@pytest.mark.parametrize("first", ["purge", "the-next-version", "the-bot"])
def test_a_ledger_from_before_the_fingerprints(world: World, clock, first: str) -> None:  # noqa: ANN001
    """老代码建的账本，撤回过、只有给引用行比的那种指纹。换上新代码，头一件事不管是彻底删除、收那个包的新一版，还是收 Bot 的包，都先趁原文还
    在把指纹记下：Bot 换了标点说的也挡得住。"""
    gone(world, clock, "sentence" if first == "the-next-version" else "packet")
    world.execute("DELETE FROM withdrawn_texts WHERE instr(key_hash, ':') > 0")
    clock("11-03T23:40")
    if first == "purge":
        purge(world.settings, "prod", P1)
    elif first == "the-next-version":
        deliver(world, chat("2026-11-01", f"我：{HELLO}", revision=2))
    deliver(world, chat("2026-11-03", f"desk-bot：{LOOSE}"))
    assert said(world, P3) == [("desk-bot", LOOSE, True)]


def taken_out(world: World, how: str) -> None:
    """11 月 1 日那一包，整包撤回，或者点名撤回说了那句的一句。"""
    withdraw(world.settings, "prod", **({"packets": [P1]} if how == "packet" else {"sentences": [f"{P1}#1.1.1"]}))


@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_a_restored_backup_still_blocks_what_arrives_later(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                                           how: str) -> None:
    """早先的备份（那时还没撤回）配最新的撤回清单恢复出来，撤回以后 Bot 说的包再补投：照当初撤回的那一刻算，照样挡。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", f"我：{HELLO}"))
    fake_round()
    snap, records, restored = tmp_path / "snap", tmp_path / "latest.json", tmp_path / "restored"
    assert main(["backup", "--to", str(snap)]) == 0
    clock("11-02T08:00")
    taken_out(world, how)
    assert main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    clock("11-10T08:00")
    assert main(["restore-check", "--from", str(snap), "--to", str(restored), "--withdrawals", str(records)]) in (0, 1)
    (data,) = {path.parent.parent for path in restored.rglob("ledger/prod.db")}
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    there = World(data.resolve(), Settings.from_env())
    deliver(there, chat("2026-11-03", f"desk-bot：{SAID}"))
    fake_round()
    assert said(there, P3) == [("desk-bot", SAID, True)] and facts(there) == []


@pytest.mark.parametrize("there_already", [False, True])
@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_an_import_cut_short_is_finished_by_running_again(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                                          how: str, there_already: bool) -> None:
    """撤回记录导进来、刚记完就断了，照说明不点名再跑一回：这本账里早就有的、Bot 后来又说的那句也补上挡住。"""
    opening = chat("2026-11-01", f"我：{SAID}", f"我：{HELLO}")
    deliver(world, opening)
    clock("11-02T08:00")
    taken_out(world, how)
    records = export_records(world.settings, "prod")
    data = tmp_path / "there"
    data.mkdir()
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    assert main(["init"]) == 0
    there = World(data.resolve(), Settings.from_env())
    clock("11-04T08:00")
    deliver(there, *([opening] if there_already else []), chat("2026-11-03", f"desk-bot：{SAID}"))
    fake_round()
    conn = there.ledger()
    try:
        _import_records(conn, records, "2026-11-04T08:00:00+08:00", "prod")
    finally:
        conn.close()
    assert main(["withdraw", "--library", "prod"]) == 0
    fake_round()
    assert said(there, P3) == [("desk-bot", SAID, True)] and facts(there) == []


def test_a_broken_list_of_names_does_not_hide_the_registry(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """别名表写坏了：它里面的 Bot 名字认不出，来源登记表里的照样认。"""
    names = tmp_path / "aliases.yaml"
    names.write_text("bots: [", encoding="utf-8")
    gone(world, clock)
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(names))
    world = World(world.data, Settings.from_env())
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"books-bot：{SAID}", f"栈栈：{SAID}"))
    assert [line[2] for line in said(world, P3)] == [True, False]


def test_undo_extracts_the_next_packet_again_too(world: World, clock) -> None:  # noqa: ANN001
    """挡下的放回来，拿它当上文的后一包也重抽：窗口里又有那句了（整本重建抽出来的就是这样）。"""
    gone(world, clock)
    clock("11-04T23:40")
    evening = build_packet(stamp="2026-11-03_2330", created_at="2026-11-03T23:30:00+08:00", covers_from="2026-11-03T00:00:00+08:00",
                           covers_to="2026-11-03T23:30:00+08:00", body=f"## 原话 · 23:20\n- [23:20] desk-bot：{SAID}\n")
    after = build_packet(stamp="2026-11-04_2330", created_at="2026-11-04T23:30:00+08:00", covers_from="2026-11-04T00:00:00+08:00",
                         covers_to="2026-11-04T23:30:00+08:00", continues=P3, body="## 原话 · 00:10\n- [00:10] 我：那就照这个安排仓库接货吧。\n")
    deliver(world, evening, after)
    fake_round()

    def seen() -> int:
        return q(world.data / "l3" / "l3.db", "SELECT count(*) FROM windows WHERE window_id LIKE '2026-11-04%' AND instr(input_text, '83 箱') > 0")[0][0]

    assert seen() == 0
    unwithdraw(world.settings, "prod", [P1])
    fake_round()
    assert seen() == 1


@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_the_exported_records_keep_the_moment_of_the_withdrawal(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                                                how: str) -> None:
    """撤回记录导进新账本（整本重建）：照当初撤回的那一刻算，不照导进来的那一刻。先导后收、先收后导，挡的一样；已经写成的事实也撤。"""
    gone(world, clock, how)
    records = tmp_path / "withdrawals.json"
    assert main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    assert "83 箱" not in records.read_text(encoding="utf-8")
    clock("11-06T08:00")
    for first in ("records", "packets"):
        fresh = tmp_path / first
        fresh.mkdir()
        monkeypatch.setenv("JAVMEM_DATA_DIR", str(fresh))
        assert main(["init"]) == 0
        there = World(fresh.resolve(), Settings.from_env())
        again = chat("2026-11-03", f"desk-bot：{SAID}")
        if first == "packets":
            deliver(there, again)
            fake_round()
            assert facts(there)
        assert main(["withdraw", "--library", "prod", "--import", str(records)]) == 0
        if first == "records":
            deliver(there, again)
        fake_round()
        assert [line[2] for line in said(there, P3)] == [True] and facts(there) == []
        deliver(there, old_words_packed_late().replace("11-03_2330", "11-05_2330"))  # 撤回以前说的话，换个包又投来：整包撤回的照收，它算数了
        assert [line[2] for line in said(there, P5)] == [line[2] for line in said(there, P3)] == [how == "sentence"]


# ---------- 同一个包换了版本，说话人变了 ----------


@pytest.mark.parametrize("how", ["sentence", "fact"])
@pytest.mark.parametrize("who", ["老周", "别的 Bot（投资）", "desk-bot"])
def test_a_named_line_stays_withdrawn_when_its_speaker_changes(world: World, clock, how: str, who: str) -> None:  # noqa: ANN001
    gone(world, clock, how)
    clock("11-06T08:00")
    deliver(world, chat("2026-11-01", f"{who}：{SAID}", f"我：{HELLO}", revision=2))
    fake_round()
    assert said(world, P1) == [(who, SAID, True)] and facts(world) == []
    deliver(world, chat("2026-11-01", f"小李：{SAID}", f"我：{HELLO}", revision=3))  # 再变一回也认得出
    assert said(world, P1) == [("小李", SAID, True)]


@pytest.mark.parametrize("who", ["老周", "别的 Bot（投资）"])
def test_a_moved_line_stays_withdrawn_as_moved_when_its_speaker_changes(world: World, clock, who: str) -> None:  # noqa: ANN001
    """挪走撤的那句（MOVED_CAUSE：批注挪了格、删了重写，D496、D500），包的新一版里换了说话人：照包号加原话认，还是撤回的，原因照旧记
    moved（不挡 Bot 以后复述）；再变一回也认得出。原来只跟点名撤回的走，挪走撤的换了说话人就回来了（D500 复审 B）。"""
    from javmem.infrastructure.storage.raw_index import MOVED_CAUSE

    deliver(world, chat("2026-11-01", f"我：{SAID}", f"我：{HELLO}"))
    clock("11-02T08:00")
    (sentence,) = world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%83%'", P1)
    withdraw(world.settings, "prod", moved=[sentence[0]])
    deliver(world, chat("2026-11-01", f"{who}：{SAID}", f"我：{HELLO}", revision=2))
    assert said(world, P1) == [(who, SAID, True)]
    assert {row["cause"] for row in world.rows("SELECT cause FROM withdrawn_sentences WHERE packet_id = ?", P1)} == {MOVED_CAUSE}
    deliver(world, chat("2026-11-01", f"小李：{SAID}", f"我：{HELLO}", revision=3))
    assert said(world, P1) == [("小李", SAID, True)]


@pytest.mark.parametrize("how", ["sentence", "packet"])
def test_a_moved_line_relabelled_to_a_bot_is_not_given_back_by_the_repeat_check(world: World, clock, how: str) -> None:  # noqa: ANN001
    """挪走撤的那句（MOVED_CAUSE），包的新一版里改成了 Bot 说的；同一句别处点名撤回过、整包撤回过：它不是 Bot 又说了一遍挡下的，
    Bot 又说的那一套（settle）不管它，不当成挡错了放回来，记录还是 moved（D482 第十五节第 4 条 repeats.settle）。"""
    from javmem.infrastructure.storage.raw_index import MOVED_CAUSE

    other = "2026-11-01_2331_desk-bot"
    deliver(world, chat("2026-11-01", f"我：{SAID}", f"我：{HELLO}"), chat("2026-11-01", f"老周：{SAID}").replace("_2330_desk-bot", "_2331_desk-bot"))
    clock("11-02T08:00")
    (sentence,) = world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%83%'", P1)
    withdraw(world.settings, "prod", moved=[sentence[0]])
    (elsewhere,) = world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%83%'", other)
    withdraw(world.settings, "prod", **({"sentences": [elsewhere[0]]} if how == "sentence" else {"packets": [other]}))
    clock("11-06T08:00")
    deliver(world, chat("2026-11-01", f"desk-bot：{SAID}", f"我：{HELLO}", revision=2))
    assert said(world, P1) == [("desk-bot", SAID, True)]
    assert {row["cause"] for row in world.rows("SELECT cause FROM withdrawn_sentences WHERE packet_id = ?", P1)} == {MOVED_CAUSE}


def test_someone_else_s_same_words_are_left_alone(world: World, clock) -> None:  # noqa: ANN001
    """同一个包里老周也说过一样的、没撤回：主人那句还在，或者换了说话人，老周那句都不动；新一版里别人也说了一遍的，是他自己说的。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", f"老周：{SAID}"))
    clock("11-02T08:00")
    withdraw(world.settings, "prod", sentences=[f"{P1}#1.1.1"])
    deliver(world, chat("2026-11-01", f"别的 Bot（投资）：{SAID}", f"老周：{SAID}", revision=2))
    assert said(world, P1) == [("别的 Bot（投资）", SAID, True), ("老周", SAID, False)]
    deliver(world, chat("2026-11-01", f"别的 Bot（投资）：{SAID}", f"老周：{SAID}", f"小李：{SAID}", revision=3))
    assert said(world, P1) == [("别的 Bot（投资）", SAID, True), ("老周", SAID, False), ("小李", SAID, False)]


def test_dropping_his_line_does_not_touch_what_someone_else_said(world: World, clock) -> None:  # noqa: ANN001
    """主人和老周说过一样的，点名撤回了主人那句；新一版里只剩老周的，再下一版小李也说了一遍：都是他们自己说的，不动。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", f"老周：{SAID}"))
    clock("11-02T08:00")
    taken_out(world, "sentence")
    deliver(world, chat("2026-11-01", f"老周：{SAID}", revision=2))
    deliver(world, chat("2026-11-01", f"老周：{SAID}", f"小李：{SAID}", revision=3))
    assert said(world, P1) == [("老周", SAID, False), ("小李", SAID, False)]


@pytest.mark.parametrize("new", [SAID.rstrip("。"), SAID.replace(" ", ""), f"[语音] {SAID}", f"**{SAID[:-1]}**"])
def test_a_named_line_touched_up_in_the_next_version_stays_withdrawn(world: World, clock, new: str) -> None:  # noqa: ANN001
    """点名撤回过的那句，包的新一版里顺手少个句号、少个空格、加个 [语音]、加粗：还是那一句。"""
    gone(world, clock, "sentence")
    clock("11-06T08:00")
    deliver(world, chat("2026-11-01", f"我：{new}", f"我：{HELLO}", revision=2))
    fake_round()
    assert said(world, P1) == [("我", new, True)] and facts(world) == []


@pytest.mark.parametrize(("when", "withdrawn"), [("10:30", True), ("10:31", False)])
def test_a_named_line_packed_again_under_another_number_stays_withdrawn(world: World, clock, when: str, withdrawn: bool) -> None:  # noqa: ANN001
    """点名撤回过主人自己那句，那个包换了包号重投：同一刻说的同一句话，还是撤回的；另一刻说的是另一回说的，照收。"""
    gone(world, clock, "sentence")
    clock("11-03T23:40")
    deliver(world, repacked().replace(f"10:30] 我：{SAID}", f"{when}] 我：{SAID}"))
    assert said(world, "2026-11-02_2340_desk-bot") == [("我", SAID, withdrawn)]


def test_packed_again_is_also_recognised_when_the_records_come_later(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """原来那一包、换了包号重投的那一包都早就收了，撤回清单才导进来（清单是只收过原来那一包的账导的）：重投的那一句也认得出。"""
    opening = chat("2026-11-01", f"我：{SAID}", f"我：{HELLO}")
    deliver(world, opening)
    clock("11-02T08:00")
    taken_out(world, "sentence")
    records = export_records(world.settings, "prod")
    data = tmp_path / "there"
    data.mkdir()
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    assert main(["init"]) == 0
    there = World(data.resolve(), Settings.from_env())
    clock("11-04T08:00")
    deliver(there, opening, repacked())
    withdraw(there.settings, "prod", records=records)
    assert [said(there, one)[0] for one in (P1, "2026-11-02_2340_desk-bot")] == [("我", SAID, True)] * 2


def test_a_line_dropped_in_one_version_and_back_in_the_next_stays_withdrawn(world: World, clock) -> None:  # noqa: ANN001
    """第 1 版里点名撤回的，第 2 版里整句没了，第 3 版又带回来、说话人还换了：照包号加原话认。"""
    gone(world, clock, "sentence")
    deliver(world, chat("2026-11-01", f"我：{HELLO}", revision=2))
    deliver(world, chat("2026-11-01", f"我：{HELLO}", f"老周：{SAID}", revision=3))
    assert said(world, P1) == [("老周", SAID, True)]


@pytest.mark.parametrize("how", ["sentence", "packet"])
def test_a_blocked_line_corrected_to_the_owner_counts_again(world: World, clock, how: str) -> None:  # noqa: ANN001
    """挡住的那一句，包的新一版改成主人说的（打包时标错了说话人）：主人自己说的照样算数；改成别的 Bot 说的照样挡。"""
    gone(world, clock, how)
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"))
    assert said(world, P3) == [("desk-bot", SAID, True)]
    deliver(world, chat("2026-11-03", f"别的 Bot（投资）：{SAID}", revision=2))
    assert said(world, P3) == [("别的 Bot（投资）", SAID, True)]
    deliver(world, chat("2026-11-03", f"我：{SAID}", revision=3))
    assert said(world, P3) == [("我", SAID, False)]


def test_records_from_before_the_moment_was_kept_still_work(world: World, clock, tmp_path: Path) -> None:  # noqa: ANN001
    """老代码导出来的：没写撤回的时刻，也只有给引用行比的那种指纹。整包撤回的照包的记录认时刻，一字不差的照挡。"""
    gone(world, clock)
    records = tmp_path / "withdrawals.json"
    assert main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    data = json.loads(records.read_text(encoding="utf-8"))
    data["texts"] = [{"key_hash": one["key_hash"], "cause": one["cause"]} for one in data["texts"] if ":" not in one["key_hash"]]
    records.write_text(json.dumps(data), encoding="utf-8")
    clock("11-06T08:00")
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("JAVMEM_DATA_DIR", str(fresh))
        assert main(["init"]) == 0 and main(["withdraw", "--library", "prod", "--import", str(records)]) == 0
        there = World(fresh.resolve(), Settings.from_env())
        deliver(there, chat("2026-11-03", f"desk-bot：{SAID}"))
        assert said(there, P3) == [("desk-bot", SAID, True)]
        deliver(there, old_words_packed_late().replace("11-03_2330", "11-05_2330"))
        assert [line[2] for line in (*said(there, P3), *said(there, P5))] == [False, False]


# ---------- 0.13.0 发版前复审第 2 条：被挡下的 Bot 话，同一包里有人只引了一截，引用行不被整本放回来 ----------

P4 = "2026-11-04_2330_desk-bot"
CUT = "老周：知道了，我去安排。\n  > [引用 10:30 desk-bot] "  # 老周回话，引了 desk-bot 那句的一截


def quotes_in(world: World, packet_id: str) -> list[bool]:
    """一个包里的引用行撤回了没有。"""
    return [row[0] is not None for row in world.rows(
        "SELECT withdrawn_at FROM raw_sentences WHERE packet_id = ? AND quoted = 1 ORDER BY seq", packet_id)]


def bot_in(world: World, packet_id: str) -> list[bool]:
    return [row[0] is not None for row in world.rows(
        "SELECT withdrawn_at FROM raw_sentences WHERE packet_id = ? AND speaker = 'desk-bot' ORDER BY seq", packet_id)]


@pytest.mark.parametrize("fragment", ["一共 83 箱", "12 月 9 日到港，一共 83 箱", "青柚那批瓷砖 12 月 9 日到港"],
                         ids=["short", "middle", "start-without-ellipsis"])
def test_a_quote_of_part_of_a_still_blocked_bot_line_stays_withdrawn(world: World, clock, fragment: str) -> None:  # noqa: ANN001
    """主人 11-02 点名撤回那一句；11-03 desk-bot 原样又说（挡下），同一包里老周回话引了它一截：引用行跟着标上（L1 的规矩：同一包里撤着的话
    任何 4 个字以上的一截）。11-04 解除一个不相干的包的撤回：desk-bot 那句还撤着，引它一截的那行也该撤着。原来放回的时候只认整句、带“……”
    的开头、8 个字以上（_quoted_cause），一截的认不出，整本账这类引用行都放回来（0.13.0 发版前复审第 2 条）。"""
    gone(world, clock, "sentence")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}", f"{CUT}{fragment}"))
    assert bot_in(world, P3) == [True] and quotes_in(world, P3) == [True]
    clock("11-04T23:40")
    deliver(world, chat("2026-11-04", "我：样品下周寄出。"))
    withdraw(world.settings, "prod", packets=[P4])
    unwithdraw(world.settings, "prod", [P4])
    assert bot_in(world, P3) == [True] and quotes_in(world, P3) == [True]


def test_an_untargeted_withdraw_keeps_a_quote_of_part_of_a_blocked_line(world: World, clock) -> None:  # noqa: ANN001
    """同上，触发的是不带目标的 javmem withdraw（settle_all 里查一遍引用行）。"""
    gone(world, clock, "sentence")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}", f"{CUT}一共 83 箱"))
    clock("11-04T23:40")
    withdraw(world.settings, "prod")
    assert bot_in(world, P3) == [True] and quotes_in(world, P3) == [True]


def test_a_round_where_a_colleague_says_the_withdrawn_fact_again_keeps_the_quote(world: World, clock) -> None:  # noqa: ANN001
    """平常一轮里触发：主人点名撤回那条事实；desk-bot 原样又说（挡下），老周回话引了它一截（跟着标上）；11-05 老周自己又说了一遍那句（从那句起
    重新算数），写账认出来就查一遍引用行。desk-bot 那句是老周又说以前说的，照旧挡着，引它一截的那行也照旧撤着。"""
    gone(world, clock, "fact")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}", f"{CUT}一共 83 箱"))
    fake_round()
    assert bot_in(world, P3) == [True] and quotes_in(world, P3) == [True]
    clock("11-05T23:40")
    deliver(world, chat("2026-11-05", f"老周：{SAID}"))
    fake_round()
    fake_round()
    assert bot_in(world, P3) == [True] and quotes_in(world, P3) == [True]


def test_a_quote_of_part_of_a_blocked_line_still_comes_back_with_it(world: World, clock) -> None:  # noqa: ANN001
    """对照：挡下的 Bot 那句放回来了（老周 2 日撤回以后就又说过，晚到），引它一截的那行也跟着放回来，不一直撤着。"""
    gone(world, clock, "sentence")
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{SAID}", f"{CUT}一共 83 箱"))
    assert bot_in(world, P3) == [True] and quotes_in(world, P3) == [True]
    clock("11-05T23:40")
    deliver(world, build_packet(stamp="2026-11-05_2331", created_at="2026-11-05T23:31:00+08:00", covers_from="2026-11-02T00:00:00+08:00",
                                covers_to="2026-11-05T23:31:00+08:00", body=f"## 原话 · 2026-11-02 22:00\n- [2026-11-02 22:00] 老周：{SAID}\n"))
    assert bot_in(world, P3) == [False] and quotes_in(world, P3) == [False]


def test_a_quote_of_a_blocked_bot_line_comes_back_with_it(world: World, clock) -> None:  # noqa: ANN001
    """复审 review13 第 2 条：Bot 3 日又说了主人点名撤回的那句（加了粗，挡下了；原因记的是原句所在的包，那个包没整包撤回）；4 日主人回话照 Bot 的
    写法引了它，引用行跟着标上。老周 2 日撤回以后就又说过（晚到）：Bot 那句放回来，引用行引的就是它，也放回来。"""
    gone(world, clock, "sentence")
    bold = f"**{SAID[:6]}**{SAID[6:]}"
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"desk-bot：{bold}"))
    deliver(world, chat("2026-11-04", f"我：好的。\n  > [引用 10:30 desk-bot] {bold}"))
    withdraw(world.settings, "prod")

    def quotes() -> list[bool]:
        return [row[0] is not None for row in world.rows(
            "SELECT withdrawn_at FROM raw_sentences WHERE packet_id = '2026-11-04_2330_desk-bot' AND quoted = 1")]

    assert said(world, P3) == [("desk-bot", bold, True)] and quotes() == [True]
    clock("11-05T23:40")
    deliver(world, build_packet(stamp="2026-11-05_2331", created_at="2026-11-05T23:31:00+08:00", covers_from="2026-11-02T00:00:00+08:00",
                                covers_to="2026-11-05T23:31:00+08:00", body=f"## 原话 · 2026-11-02 22:00\n- [2026-11-02 22:00] 老周：{SAID}\n"))
    assert said(world, P3) == [("desk-bot", bold, False)] and quotes() == [False]
