"""点名撤回过的事实、关系，Bot 照查询给它看的那句说、换个说法说，都挡住；主人自己、同事再说一遍才重新算数（D354，javmem.repeats，
LedgerWriter._hold_back）。

假模型写的事实和原话不一样：原话“青柚那批瓷砖 12-09 到港”，账上写的是“青柚那批瓷砖到港日期是 12-09”。例子都是编的。"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import NamedTuple

import pytest
from helpers import World, build_packet
from spotter import SpotModel, extract_into_store
from test_his_ruling_holds import literal
from test_merging import TABLE, VALUES, merged_world, proposal_of  # noqa: F401
from test_relations_soft_edges import rebuilt_world
from test_repeats import clock, trail  # noqa: F401
from test_soft_answer_holds import live
from test_write import ZHOU, day_packet, deliver, l3_fact, write

from javmem.cli import main
from javmem.config import Settings
from javmem.patrol import patrol_report
from javmem.query.tools import call_tool
from javmem.repeats import FACT_REPEATED, REPEATED
from javmem.review import freeze
from javmem.withdraw import unwithdraw, withdraw


class Kind(NamedTuple):
    said: str  # 主人的原话
    shown: str  # 账上、查询里的样子
    reworded: str  # Bot 换个说法，抽出来还是那一条
    now: set[str]  # 算数的时候是什么


KINDS = {
    "a-fact": Kind("青柚那批瓷砖 12-09 到港。", "青柚那批瓷砖到港日期是 12-09。", "提醒一下，12-09 到的是青柚那批瓷砖。", {"12-09"}),
    "a-relation": Kind("X1 票据在海港银行。", "X1 票据 托管于 海港银行", "海港银行那边放着 X1 票据呢。", {"海港银行 active"}),
}
both = pytest.mark.parametrize("kind", list(KINDS))


def packet(day: int) -> str:
    return f"2026-11-{day:02d}_2330_desk-bot"


def run(world: World, *lines: tuple[int, str]) -> None:
    """一包一包收、写账：哪天、谁说了什么。"""
    for day, line in lines:
        deliver(world, day_packet(f"2026-11-{day:02d}", line))
        write(world, literal).close()
    write(world, literal).close()  # 改回排队的


def named(world: World, clock, kind: str) -> str:  # noqa: ANN001
    """11 月 1 日说了，2 日早上点名撤回那条事实、关系。返回它的编号。"""
    run(world, (1, f"我：{KINDS[kind].said}"))
    assert live(world) == KINDS[kind].now
    item = str(world.rows("SELECT fact_id FROM facts UNION ALL SELECT relation_id FROM relations")[0][0])
    clock("11-02T08:00")
    withdraw(world.settings, "prod", facts=[item])
    assert live(world) == set()
    clock("11-08T08:00")
    return item


def marked(world: World, day: int) -> list[bool]:
    return [row[0] is not None for row in world.rows("SELECT withdrawn_at FROM raw_sentences WHERE packet_id = ? ORDER BY seq", packet(day))]


def proofs(world: World) -> set[str]:
    """现在算数的那一条，证据在哪几天的包里。"""
    return {row[0][8:10] for row in world.rows(
        "SELECT packet_id FROM evidence WHERE fact_id IS NOT NULL UNION SELECT packet_id FROM relation_evidence")}


def held(world: World) -> list[str]:
    """挡在隔离表里的在哪几天的包里。"""
    return [row[0][8:10] for row in world.rows("SELECT packet_id FROM quarantine WHERE reason = 'L5:withdrawn_item' ORDER BY packet_id")]


def warned(world: World, kind: str) -> list[str]:
    return [item.packet_id[8:10] for item in patrol_report(world.settings).items if item.kind == kind]


@both
def test_the_words_it_was_shown_are_blocked_on_arrival(world: World, clock, kind: str) -> None:  # noqa: ANN001
    """Bot 照查询给它看的那句事实说：跟点名撤回过的原话一样挡在收件那一步，查不到、写不成事实，留痕，巡检报一条。"""
    item = named(world, clock, kind)
    run(world, (3, f"desk-bot：{KINDS[kind].shown}"))
    assert live(world) == set() and marked(world, 3) == [True] and held(world) == []
    (line,) = trail(world, packet(3))
    assert "挡住了" in line and (item if kind == "a-fact" else "一条关系") in line and "12-09" not in line and "海港" not in line
    assert warned(world, REPEATED) == ["03"] and warned(world, FACT_REPEATED) == []


def test_every_way_of_naming_him_is_recognised(world: World, clock, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    """原话“老周管……”，账上写“周建国负责……”，查询里给 Bot 看的是“老周负责……”：三种说法都挡。"""
    def extract(window) -> dict[str, object]:  # noqa: ANN001
        return {"entities": [ZHOU], "facts": [l3_fact(window, line.text.rstrip("。"), "周建国负责越南那批订单", subject="e1", attribute="负责的订单",
                                                      value="越南那批订单") for line in window.targets if "越南" in line.text]}

    deliver(world, day_packet("2026-11-01", "我：老周管越南那批订单。"))
    write(world, extract).close()
    (fact,) = world.rows("SELECT fact_id, content FROM facts")
    monkeypatch.setenv("JAVMEM_CALLER", "owner-console")
    (shown,) = [item["content"] for item in call_tool("memory_search", {"query": "越南 订单"}, settings=Settings.from_env())["items"]]
    assert (fact["content"], shown) == ("周建国负责越南那批订单", "老周负责越南那批订单")
    clock("11-02T08:00")
    withdraw(world.settings, "prod", facts=[fact["fact_id"]])
    clock("11-03T23:40")
    deliver(world, day_packet("2026-11-03", f"desk-bot：{shown}。", f"别的 Bot（投资）：{fact['content']}。", "desk-bot：老周管越南那批订单。",
                              "老周：样品下周寄出。"))
    write(world, extract).close()
    assert marked(world, 3) == [True, True, True, False] and world.rows("SELECT 1 FROM facts") == []


@both
@pytest.mark.parametrize("bot", ["desk-bot", "别的 Bot（投资）", "books-bot"])
def test_in_other_words_it_is_held_back(world: World, clock, capsys: pytest.CaptureFixture[str], kind: str, bot: str) -> None:  # noqa: ANN001
    """Bot（这个包自己的、别的 Bot、来源登记表里的）换个说法、抽出来还是那一条的：写账时挡住，进隔离表，留痕，巡检报一条要看的；原文里那一句还
    查得到（话不一样）。再写几遍账不多留、不多报。"""
    item = named(world, clock, kind)
    for _ in range(2):
        run(world, (3, f"{bot}：{KINDS[kind].reworded}"))
        assert live(world) == set() and marked(world, 3) == [False] and held(world) == ["03"]
        assert warned(world, FACT_REPEATED) == ["03"] and warned(world, REPEATED) == []
        (line,) = trail(world, packet(3))
        assert "点名撤回过的" in line and "挡住了" in line
        world.execute("UPDATE packets SET extraction = 'queued' WHERE extraction = 'done'")  # 再写一遍
        write(world, literal).close()
        withdraw(world.settings, "prod")  # 没点名的再跑一回，也一样
    if kind == "a-fact":  # 事实已经不在账里，照它的编号还看得到留痕
        capsys.readouterr()
        assert main(["audit", "--library", "prod", "--item", item]) == 0
        assert "Bot 又说了，挡住了" in capsys.readouterr().out


@both
@pytest.mark.parametrize("who", ["我", "老周"])
@pytest.mark.parametrize("order", list(itertools.permutations((3, 4, 5))), ids=lambda order: "".join(map(str, order)))
def test_it_counts_again_from_the_day_a_person_says_it(world: World, clock, kind: str, who: str, order: tuple[int, ...]) -> None:  # noqa: ANN001
    """主人自己、同事 4 日又说了：那条重新算数，Bot 5 日照着说也算；3 日 Bot 说的那一回不算。三个包怎么个先后收都一样。"""
    item = named(world, clock, kind)
    lines = {3: f"desk-bot：{KINDS[kind].reworded}", 4: f"{who}：{KINDS[kind].said}", 5: f"别的 Bot（投资）：{KINDS[kind].shown}"}
    run(world, *((day, lines[day]) for day in order))
    assert live(world) == KINDS[kind].now and proofs(world) == {"04", "05"} and held(world) == ["03"]
    assert [marked(world, day) for day in (3, 4, 5)] == [[False]] * 3
    assert "重新算数" in "".join(trail(world, packet(4)))
    assert kind != "a-fact" or world.rows("SELECT fact_id FROM facts")[0][0] == item
    withdraw(world.settings, "prod", packets=[packet(4)])  # 他把又说的那句也撤回了：只剩 Bot 说的，又不算了
    write(world, literal).close()
    assert live(world) == set() and held(world) == ["03", "05"]
    unwithdraw(world.settings, "prod", [packet(4)])
    write(world, literal).close()
    write(world, literal).close()
    assert live(world) == KINDS[kind].now and proofs(world) == {"04", "05"} and held(world) == ["03"]


@both
def test_withdrawn_by_name_once_more(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:  # noqa: ANN001
    """点名撤回、主人又说了（重新算数）、他又点名撤回一回：从这一回起重新挡，以前又说过的那一句不作数；再有人说才又算数。两回的撤回清单先后
    导进一本新账，不管哪份先导，照后一回算。"""
    named(world, clock, kind)
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    assert main(["withdraw", "--library", "prod", "--export", str(old)]) == 0
    again = [(3, f"我：看了，{KINDS[kind].said}"), (4, f"desk-bot：{KINDS[kind].reworded}")]
    run(world, *again)
    assert live(world) == KINDS[kind].now and proofs(world) == {"03", "04"}
    clock("11-05T08:00")
    withdraw(world.settings, "prod", facts=[world.rows("SELECT fact_id FROM facts UNION ALL SELECT relation_id FROM relations")[0][0]])
    assert live(world) == set()
    clock("11-08T08:00")
    assert main(["withdraw", "--library", "prod", "--export", str(new)]) == 0
    later = (6, f"desk-bot：刚看过，{KINDS[kind].said}")
    run(world, later)
    assert live(world) == set() and held(world) == ["06"]
    for name, order in (("old-first", (old, new)), ("new-first", (new, old))):
        there = rebuilt_world(tmp_path, monkeypatch, name)
        assert main(["init"]) == 0
        for records in order:
            assert main(["withdraw", "--library", "prod", "--import", str(records)]) == 0
        run(there, (1, f"我：{KINDS[kind].said}"), *again, later)
        assert live(there) == set() and held(there) == ["06"]
        deliver(there, day_packet("2026-11-04", f"老周：{KINDS[kind].said}").replace("_2330_desk-bot", "_2331_desk-bot"))  # 两回中间说的，晚到
        write(there, literal).close()
        assert live(there) == set() and held(there) == ["04", "06"]
        run(there, (7, f"老周：{KINDS[kind].said}"))
        assert live(there) == KINDS[kind].now and proofs(there) == {"07"}


def told_earlier(kind: str) -> str:
    """老周 4 日又说过那件事，7 日才打的包。"""
    return build_packet(stamp="2026-11-07_2330", created_at="2026-11-07T23:30:00+08:00", covers_from="2026-11-04T00:00:00+08:00",
                        covers_to="2026-11-07T23:30:00+08:00", body=f"## 原话 · 2026-11-04 10:30\n- [2026-11-04 10:30] 老周：{KINDS[kind].said}\n")


def queued(world: World) -> list[str]:
    return [row[0][8:10] for row in world.rows("SELECT packet_id FROM packets WHERE extraction = 'queued' ORDER BY packet_id")]


@both
def test_a_line_given_back_is_extracted_again(world: World, clock, kind: str) -> None:  # noqa: ANN001
    """Bot 一包里照着念的那句收件时就挡下了，换个说法的那句写账时挪走了；老周早先又说过，两句都放回来。窗口的字变了，那一包要重抽，不拿手里的
    旧结果当场写完了事。"""
    named(world, clock, kind)
    deliver(world, day_packet("2026-11-05", f"desk-bot：{KINDS[kind].shown}", f"desk-bot：{KINDS[kind].reworded}"), told_earlier(kind))
    assert marked(world, 5) == [True, False]
    write(world, literal).close()
    assert marked(world, 5) == [False, False] and queued(world) == ["05"]
    write(world, literal).close()
    assert queued(world) == [] and held(world) == [] and live(world) == KINDS[kind].now
    assert len(world.rows("SELECT 1 FROM evidence WHERE fact_id IS NOT NULL AND packet_id = ?1 UNION ALL SELECT 1 FROM relation_evidence"
                          " WHERE packet_id = ?1", packet(5))) == 2


@both
@pytest.mark.parametrize("runs", ["one-run", "a-run-each"])
def test_the_rest_of_the_window_does_not_hide_it(world: World, clock, kind: str, runs: str) -> None:  # noqa: ANN001
    """同一个上午两处在聊：一处十点开始、Bot 十点五十换个说法讲了那件事，还说了件别的；另一处老周十点半也说了那件事。先写前一处：挡住的只是那一条，
    别的照写；写到老周那一处，那条重新算数，前一处挪走的放回来（那个窗口写过了，还有别的说法在，也要再写）。一批里一起写、一包写一回，都一样。"""
    named(world, clock, kind)
    other, value = {"a-fact": ("青柚那批瓷砖 12-20 付尾款。", "12-20"), "a-relation": ("X1 票据在东岸证券也放过。", "东岸证券 active")}[kind]
    packets = [build_packet(stamp=f"2026-11-05_{stamp}", created_at=f"2026-11-05T{stamp[:2]}:{stamp[2:]}:00+08:00",
                            covers_from="2026-11-05T00:00:00+08:00", covers_to=f"2026-11-05T{stamp[:2]}:{stamp[2:]}:00+08:00",
                            body=f"## 原话 · {lines[0][0]}\n" + "".join(f"- [{when}] {line}\n" for when, line in lines)) for stamp, lines in (
        ("2330", [("10:00", "我：早。"), ("10:50", f"desk-bot：{KINDS[kind].reworded}"), ("10:51", f"desk-bot：{other}")]),
        ("2331", [("10:30", f"老周：{KINDS[kind].said}")]))]
    for batch in ([packets] if runs == "one-run" else [[packets[0]], [packets[1]]]):
        deliver(world, *batch)
        write(world, literal).close()
        if len(batch) == 1 and batch[0] is packets[0]:
            assert live(world) == {value} and held(world) == ["05"]
    assert queued(world) == ([] if runs == "one-run" else ["05"])
    if runs == "a-run-each":
        write(world, literal).close()
    assert queued(world) == [] and held(world) == [] and value in live(world)
    assert {row[0][11:15] for row in world.rows(
        "SELECT packet_id FROM evidence WHERE fact_id = (SELECT fact_id FROM facts WHERE value = '12-09') UNION SELECT packet_id FROM"
        " relation_evidence WHERE quote LIKE '%海港%'")} == {"2330", "2331"}


@both
def test_what_a_bot_said_before_the_withdrawal_does_not_bring_it_back(world: World, clock, kind: str) -> None:  # noqa: ANN001
    """撤回以前就打好、以后才收到的包里，Bot 换个说法讲的：也不算数（没有人再说过）；可它不是“又说”，巡检不报。"""
    named(world, clock, kind)
    late = day_packet("2026-11-01", f"别的 Bot（投资）：{KINDS[kind].reworded}").replace("_2330_desk-bot", "_2331_desk-bot")
    deliver(world, late)
    write(world, literal).close()
    assert live(world) == set() and held(world) == ["01"] and warned(world, FACT_REPEATED) == []


def test_withdrawing_that_it_left_does_not_block_that_it_is_there(world: World, clock) -> None:  # noqa: ANN001
    """点名撤回的是“转走了”：Bot 换个说法又说转走了的挡住，说它在的照收。"""
    run(world, (1, "我：X1 票据从海港银行转走了。"))
    clock("11-02T08:00")
    withdraw(world.settings, "prod", facts=[world.rows("SELECT relation_id FROM relations WHERE state = 'ended'")[0][0]])
    clock("11-08T08:00")
    run(world, (3, "desk-bot：X1 票据在海港银行。"), (4, "desk-bot：昨天 X1 票据从海港银行转走了。"))
    assert live(world) == {"海港银行 active"} and proofs(world) == {"03"} and held(world) == ["04"]


@both
def test_a_frozen_one_is_left_to_him(world: World, clock, kind: str) -> None:  # noqa: ANN001
    """主人又说了、还冻结了：那是他担保的，撑着它的只剩 Bot 的话也不挪。"""
    named(world, clock, kind)
    run(world, (4, f"我：{KINDS[kind].said}"), (5, f"desk-bot：{KINDS[kind].reworded}"))
    item = world.rows("SELECT fact_id FROM facts UNION ALL SELECT relation_id FROM relations")[0][0]
    freeze(world.settings, "prod", [item])
    withdraw(world.settings, "prod", packets=[packet(4)])
    write(world, literal).close()
    assert live(world) == KINDS[kind].now and held(world) == []


def test_it_is_recognised_after_the_person_was_merged(merged_world, clock, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: ANN001, F811
    """点名撤回以后，事实里那个人认出和另一个写法是同一个人、合并了，编号跟着变：Bot 用标准名又说，还认得出。"""
    world, path = merged_world
    (item,) = world.rows("SELECT fact_id FROM facts WHERE content LIKE '%对账%'")
    clock("11-02T08:00")
    withdraw(world.settings, "prod", facts=[item[0]])
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "柏庭舟"), "--note", "测试"]) == 0
    clock("11-04T08:00")
    deliver(world, day_packet("2026-11-03", "desk-bot：这个月对账还是柏庭舟在负责。", domain="[investment]"))
    extract_into_store(world, SpotModel(TABLE, VALUES))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    assert world.rows("SELECT 1 FROM facts WHERE content LIKE '%对账%'") == [] and held(world) == ["03"]
    assert item[0] in trail(world, packet(3))[0]


@both
def test_importing_into_a_ledger_that_only_has_the_bots_words(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                                              kind: str) -> None:
    """撤回清单导进一本只收了 Bot 那一包的账：清单里的句子这本账一句都没有，撑着那条的只有 Bot 换个说法讲的，也要挪走。"""
    named(world, clock, kind)
    records = tmp_path / "withdrawals.json"
    assert main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    there = rebuilt_world(tmp_path, monkeypatch)
    assert main(["init"]) == 0
    run(there, (3, f"desk-bot：{KINDS[kind].reworded}"))
    assert live(there) == KINDS[kind].now
    assert main(["withdraw", "--library", "prod", "--import", str(records)]) == 0
    assert live(there) == set() and held(there) == ["03"] and marked(there, 3) == [False]


@both
@pytest.mark.parametrize("first", ["the-records", "the-packets"])
def test_another_ledger_agrees(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, first: str) -> None:  # noqa: ANN001
    """撤回记录导进新账本（整本重建）、导进早就收了这些包的账本（老备份恢复以后）：挡的、重新算数的都一样。"""
    item = named(world, clock, kind)
    days = [(3, f"desk-bot：{KINDS[kind].reworded}"), (4, f"别的 Bot（投资）：{KINDS[kind].shown}")]
    records = tmp_path / "withdrawals.json"
    run(world, *days)
    assert main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    assert not any(words in records.read_text(encoding="utf-8") for words in ("12-09", "海港", "瓷砖", "票据"))
    there = rebuilt_world(tmp_path, monkeypatch)
    assert main(["init"]) == 0
    if first == "the-packets":
        run(there, (1, f"我：{KINDS[kind].said}"), *days)
        assert live(there) == KINDS[kind].now
    assert main(["withdraw", "--library", "prod", "--import", str(records)]) == 0
    if first == "the-records":
        run(there, (1, f"我：{KINDS[kind].said}"), *days)
    write(there, literal).close()
    assert live(there) == live(world) == set() and held(there) == held(world) == ["03"]
    assert [marked(there, day) for day in (1, 3, 4)] == [marked(world, day) for day in (1, 3, 4)] == [[True], [False], [True]]
    for one in (world, there):
        monkeypatch.setenv("JAVMEM_DATA_DIR", str(one.data))
        run(one, (6, f"老周：{KINDS[kind].said}"), (7, f"desk-bot：{KINDS[kind].reworded}"))
        assert live(one) == KINDS[kind].now and proofs(one) == {"06", "07"} and held(one) == ["03"]
    assert kind != "a-fact" or there.rows("SELECT fact_id FROM facts")[0][0] == item


# ---------- 同一条事实，模型给了两种属性 ----------


LOOSE = "提醒一下，12-09 到的是青柚那批瓷砖。"  # 模型把这一句的属性写成“到货日期”，别的照旧


def looser(window) -> dict[str, object]:  # noqa: ANN001
    """和 literal 一样，只是带“提醒”的那几句，属性写成“到货日期”（平常是“到港日期”）：账上的字一样，编号不一样。"""
    out = literal(window)
    for fact in out["facts"]:  # type: ignore[attr-defined]
        if "提醒" in fact["evidence"][0]["quote"]:
            fact["attribute"] = "到货日期"
    return out


def play(world: World, *lines: tuple[int, str], domain: str = "[business]", extract=looser) -> None:  # noqa: ANN001
    for day, line in lines:
        deliver(world, day_packet(f"2026-11-{day:02d}", line, domain=domain))
        write(world, extract).close()
    write(world, extract).close()


def contents(world: World) -> list[tuple[str, str]]:
    return [(row["content"], row["attribute"]) for row in world.rows("SELECT content, attribute FROM facts ORDER BY attribute")]


SHOWN = KINDS["a-fact"].shown.rstrip("。")


def test_the_same_words_under_another_attribute_are_held_back(world: World, clock, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: ANN001
    """没撤回的时候，两种属性是两条、字一样。点名撤回一条，另一条当场跟着挪走（不是“又说”，巡检不报）；Bot 以后再讲出来的另一条也挡住，留痕、巡检
    照报撤回的那一条。"""
    play(world, (1, f"我：{KINDS['a-fact'].said}"), (2, f"desk-bot：{LOOSE}"))
    assert contents(world) == [(SHOWN, "到港日期"), (SHOWN, "到货日期")]
    item = world.rows("SELECT fact_id FROM facts WHERE attribute = '到港日期'")[0][0]
    clock("11-02T23:50")
    withdraw(world.settings, "prod", facts=[item])
    assert contents(world) == [] and held(world) == ["02"] and warned(world, FACT_REPEATED) == []
    clock("11-08T08:00")
    play(world, (3, f"desk-bot：再{LOOSE}"))
    assert contents(world) == [] and held(world) == ["02", "03"] and warned(world, FACT_REPEATED) == ["03"]
    (line,) = trail(world, packet(3))
    assert item in line and "挡住了" in line
    capsys.readouterr()
    assert main(["audit", "--library", "prod", "--item", item]) == 0 and "挡住了" in capsys.readouterr().out


@pytest.mark.parametrize("his", [KINDS["a-fact"].said, LOOSE], ids=["as-before", "the-other-way"])
@pytest.mark.parametrize("who", ["我", "老周"])
@pytest.mark.parametrize("order", list(itertools.permutations((3, 4, 5, 6))), ids=lambda order: "".join(map(str, order)))
def test_both_ways_count_again_together(world: World, clock, his: str, who: str, order: tuple[int, ...]) -> None:  # noqa: ANN001
    """主人自己、同事 4 日又说了（模型写成哪种属性都行），从那一句起，两种写法 Bot 再说都算；3 日 Bot 说的不算。四包怎么个先后收都一样。他把又说
    的那句也撤回了，两种都跟着不算。"""
    named(world, clock, "a-fact")
    lines = {3: f"desk-bot：{LOOSE}", 4: f"{who}：刚问过，{his}", 5: f"desk-bot：再{LOOSE}", 6: f"别的 Bot（投资）：看了一眼，{KINDS['a-fact'].said}"}
    play(world, *((day, lines[day]) for day in order))
    assert live(world) == {"12-09"} and proofs(world) == {"04", "05", "06"} and held(world) == ["03"]
    withdraw(world.settings, "prod", packets=[packet(4)])
    write(world, looser).close()
    assert contents(world) == [] and held(world) == ["03", "05", "06"]


@pytest.mark.parametrize("his_way", ["as-before", "the-other-way"])
def test_he_and_the_bot_in_one_packet(world: World, clock, his_way: str) -> None:  # noqa: ANN001
    """一个包里主人先说、Bot 跟着说，模型给两句写成了两种属性：一个窗口一起写进来，他说了就都算数，一处都不挪。"""
    named(world, clock, "a-fact")
    lines = [f"刚问过，{KINDS['a-fact'].said}", f"再{LOOSE}"]
    his, bots = lines if his_way == "as-before" else lines[::-1]
    deliver(world, day_packet("2026-11-03", f"我：{his}", f"desk-bot：{bots}"))
    write(world, looser).close()
    assert contents(world) == [(SHOWN, "到港日期"), (SHOWN, "到货日期")] and held(world) == []


def test_the_other_one_goes_when_he_takes_his_words_back(world: World, clock) -> None:  # noqa: ANN001
    """撤回以后主人又说了（原来那种属性），Bot 照着讲（另一种属性）也算；他把又说的那句撤回，账上原来那一条一处说法都没有了，Bot 讲的那一条也要跟着
    不算。"""
    named(world, clock, "a-fact")
    play(world, (4, f"我：刚问过，{KINDS['a-fact'].said}"), (5, f"desk-bot：{LOOSE}"))
    assert contents(world) == [(SHOWN, "到港日期"), (SHOWN, "到货日期")]
    withdraw(world.settings, "prod", packets=[packet(4)])
    assert contents(world) == [] and held(world) == ["05"]


def test_only_the_same_thing_in_the_same_scope_is_held_back(world: World, clock) -> None:  # noqa: ANN001
    """字一样，可说的是另一个东西（主体不一样），或者在另一个分区里：是另一条，不挡；字不一样的也不挡。"""
    def another_subject(window) -> dict[str, object]:  # noqa: ANN001
        out = looser(window)
        for fact in out["facts"]:  # type: ignore[attr-defined]
            fact["subject"], fact["entities"] = "e2", [{"key": "e2", "role": "subject"}]  # X1 票据
        return out

    named(world, clock, "a-fact")
    both_named = LOOSE.replace("青柚那批瓷砖", "青柚那批瓷砖（X1 票据那一单）")
    play(world, (3, f"desk-bot：{both_named}"), extract=another_subject)
    assert contents(world) == [(SHOWN, "到货日期")] and held(world) == []
    withdraw(world.settings, "prod", packets=[packet(3)])
    play(world, (4, f"desk-bot：{LOOSE}"), domain="[investment]")
    assert contents(world) == [(SHOWN, "到货日期")] and held(world) == []
    withdraw(world.settings, "prod", packets=[packet(4)])
    play(world, (5, f"desk-bot：{LOOSE.replace('12-09', '12-19')}"))
    assert contents(world) == [(SHOWN.replace("12-09", "12-19"), "到货日期")] and held(world) == []


def test_what_was_worded_differently_stays(world: World, clock) -> None:  # noqa: ANN001
    """另一条事实里，老周早先用别的字讲过（账上写的字不一样）：点名撤回一条，他那处不动；Bot 又讲出一字不差的，只挪 Bot 那一处，账上还是老周的写法。"""
    def extract(window) -> dict[str, object]:  # noqa: ANN001
        out = looser(window)
        for fact in out["facts"]:  # type: ignore[attr-defined]
            if "老周那边" in fact["evidence"][0]["quote"]:
                fact["attribute"], fact["text"] = "到货日期", "青柚那批瓷砖 12-09 送到仓库"
        return out

    play(world, (1, f"我：{KINDS['a-fact'].said}"), (2, "老周：老周那边说青柚那批瓷砖 12-09 送到。"), extract=extract)
    item = world.rows("SELECT fact_id FROM facts WHERE attribute = '到港日期'")[0][0]
    clock("11-02T23:50")
    withdraw(world.settings, "prod", facts=[item])
    clock("11-08T08:00")
    theirs = [("青柚那批瓷砖 12-09 送到仓库", "到货日期")]
    assert contents(world) == theirs and held(world) == []
    play(world, (3, f"desk-bot：{LOOSE}"), extract=extract)
    assert contents(world) == theirs and held(world) == ["03"] and proofs(world) == {"02"}


@pytest.mark.parametrize("first", ["the-records", "the-packets"])
def test_another_ledger_agrees_about_the_other_attribute(world: World, clock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                                         first: str) -> None:
    """撤回清单导进新账本（整本重建）、导进早就收了 Bot 那一包的账本：都挡；清单里没有事实的文字。"""
    named(world, clock, "a-fact")
    play(world, (3, f"desk-bot：{LOOSE}"))
    records = tmp_path / "withdrawals.json"
    assert main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    assert "瓷砖" not in records.read_text(encoding="utf-8")
    there = rebuilt_world(tmp_path, monkeypatch)
    assert main(["init"]) == 0
    if first == "the-packets":
        play(there, (3, f"desk-bot：{LOOSE}"))
        assert contents(there) == [(SHOWN, "到货日期")]
    assert main(["withdraw", "--library", "prod", "--import", str(records)]) == 0
    if first == "the-records":
        play(there, (3, f"desk-bot：{LOOSE}"))
    assert contents(there) == contents(world) == [] and held(there) == held(world) == ["03"]


def test_a_short_one_is_recognised_too(world: World, clock) -> None:  # noqa: ANN001
    """事实的文字不到 8 个字的：原话太短不拿去和别的包比，事实有主体、有范围对着，照样认得出。人的名字换成别的叫法写的也认。"""
    def extract(window) -> dict[str, object]:  # noqa: ANN001
        facts = []
        for line in window.targets:
            if "对账" in line.text:
                usual = line.sentence_id.startswith("2026-11-01")
                facts.append(l3_fact(window, line.text.rstrip("。"), "周建国管对账" if usual else "老周管对账", subject="e1",
                                     attribute="负责" if usual else "在管的事", value="对账"))
        return {"entities": [ZHOU], "facts": facts}

    play(world, (1, "我：老周管对账。"), extract=extract)
    clock("11-02T08:00")
    withdraw(world.settings, "prod", facts=[world.rows("SELECT fact_id FROM facts")[0][0]])
    clock("11-08T08:00")
    play(world, (3, "desk-bot：这个月的对账还是老周来管。"), extract=extract)
    assert contents(world) == [] and held(world) == ["03"]


def test_after_a_merge_the_other_attribute_is_recognised_too(merged_world, clock) -> None:  # noqa: ANN001, F811
    """撤回以后那个人合并过，Bot 再讲时用的是标准名，属性又写得不一样：编号、文字都对不上，照他以前的编号、以前的叫法认得出。"""
    def extract(window) -> dict[str, object]:  # noqa: ANN001
        return {"entities": [{"key": "e1", "mention": "柏庭舟", "name": "柏庭舟", "type": "人"}], "facts": [
            l3_fact(window, line.text.rstrip("。"), "柏庭舟改成负责对账", subject="e1", attribute="在管的事", value="对账")
            for line in window.targets if "对账" in line.text]}

    world, path = merged_world
    (item,) = world.rows("SELECT fact_id, content FROM facts WHERE content LIKE '%对账%'")
    assert item["content"] == "柏廷舟改成负责对账"
    clock("11-02T08:00")
    withdraw(world.settings, "prod", facts=[item["fact_id"]])
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "柏庭舟"), "--note", "测试"]) == 0
    clock("11-04T08:00")
    deliver(world, day_packet("2026-11-03", "desk-bot：对账那摊事如今归柏庭舟管。", domain="[investment]"))
    write(world, extract).close()
    assert world.rows("SELECT 1 FROM facts WHERE content LIKE '%对账%'") == [] and held(world) == ["03"]
