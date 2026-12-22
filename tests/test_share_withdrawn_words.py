"""点名共享：原条靠别的包还在，共享出去的那句话照的却是撤回了的那一包（H3.23 B3）：先藏起来、问主人。

同一件事两包都说过，共享出去的那句照第一包写的。以前撤回、彻底删除第一包，原条还有第二包撑着就当没事：通用区照样查得到第一包里的话，
小包里、归档里也有，没人提醒。名字、句子都是编的。"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from helpers import World, build_packet
from share_world import DESK_LINE, DESK_TEXT, LOGISTICS, SHARE_PACKET_ID, ZHOU, build, extract, fact_of
from test_relcheck import relation
from test_share_fact import share
from test_share_follow import DESK_ID, PRIVATE_DESK, general_sees, open_share_reviews, shared, state
from test_write import l3_fact, write

from javmem.application.governance import withdraw as withdraw_module
from javmem.application.governance.review import ReviewError, decide
from javmem.application.governance.withdraw import purge, unwithdraw, withdraw
from javmem.domain.extraction.window import Window
from javmem.interfaces.commands.cli import main

AGAIN = "老周十二月起是示例物流的人。"
AGAIN_ID = "2026-12-09_2330_desk-bot"


def said_again(line: str, day: str = "2026-12-09", domain: str = "[business]") -> str:
    return build_packet(stamp=f"{day}_2330", domain=domain, created_at=f"{day}T23:30:00+08:00", covers_from=f"{day}T00:00:00+08:00",
                        covers_to=f"{day}T23:30:00+08:00", body=f"## 原话 · 10:00\n- [10:00] 我：{line}\n")


def both(text: str, month: str) -> Callable[[Window], Mapping[str, object] | None]:
    """第二包那一句也抽成“工作单位：示例物流”，事实的文字、月份照给的写。"""
    def run(window: Window) -> Mapping[str, object] | None:
        found = dict(extract(window) or {"entities": [], "facts": [], "relations": []})
        for line in window.targets:
            if line.packet_id == AGAIN_ID:
                found["entities"] = [*found["entities"], ZHOU, LOGISTICS]  # type: ignore[list-item]
                found["facts"] = [*found["facts"], l3_fact(  # type: ignore[list-item]
                    window, line.text.rstrip("。"), text, subject="e1", attribute="工作单位", value="示例物流", occurred_at=month,
                    time_precision="month",
                    entities=[{"key": "e1", "role": "subject"}, {"key": "e2", "role": "object"}])]
        return found
    return run


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return build(tmp_path, monkeypatch)


def two_packets(world: World, line: str = AGAIN, text: str = "周建华是示例物流的人", month: str = "2026-12") -> None:
    world.drop("inbox/desk-bot", said_again(line))
    world.intake()
    write(world, both(text, month)).close()
    (fact,) = world.rows("SELECT fact_id FROM facts WHERE attribute = '工作单位' AND value = '示例物流'")
    assert {row["packet_id"] for row in world.rows("SELECT packet_id FROM evidence WHERE fact_id = ?", fact["fact_id"])} == {DESK_ID, AGAIN_ID}


def test_the_general_area_forgets_words_that_were_withdrawn(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """撤回第一包（两包说的日子一样，话不一样）：共享的那条当场藏起来、问主人；再彻底删除第一包，共享的小包跟着删，通用区、共享清单里
    都没有那句话了。"""
    two_packets(world)
    _, report = shared(world)
    assert general_sees(world) == [report.item_id]
    done = withdraw(world.settings, "prod", packets=[DESK_ID])
    assert done.shares == [SHARE_PACKET_ID] and state(world) == "hidden" and general_sees(world) == []
    assert [kind for _, kind in open_share_reviews(world)] == ["share_origin_withdrawn"]
    assert fact_of(world, "工作单位", "business")  # 原条靠第二包还在
    capsys.readouterr()
    assert main(["review", "--library", "prod"]) == 0
    assert "原条靠别的包还在" in capsys.readouterr().out
    purge(world.settings, "prod", DESK_ID)
    assert state(world) == "purged" and general_sees(world) == [] and open_share_reviews(world) == []
    assert not world.rows("SELECT 1 FROM raw_sentences WHERE text LIKE ?", f"%{DESK_TEXT}%")
    assert not [path for path in world.data.rglob("*.md") if DESK_TEXT in path.read_text(encoding="utf-8", errors="replace")]


def test_words_the_other_packet_still_says_stay_shared(world: World) -> None:
    """撤回的是第二包（共享出去的那句照第一包写的）：照旧共享着，不问。"""
    two_packets(world)
    _, report = shared(world)
    withdraw(world.settings, "prod", packets=[AGAIN_ID])
    assert state(world) == "active" and general_sees(world) == [report.item_id] and open_share_reviews(world) == []


def test_the_same_words_from_another_packet_are_enough(world: World) -> None:
    """两包说的是一模一样的话，撤回了一包：别处照样查得到，照旧共享着，不问。"""
    two_packets(world, line=DESK_LINE, text=DESK_TEXT)
    _, report = shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    assert state(world) == "active" and general_sees(world) == [report.item_id] and open_share_reviews(world) == []


def test_a_detail_only_the_withdrawn_packet_had_counts(world: World) -> None:
    """两包抽出来的文字一样、月份不一样，共享出去的那条带着头一包的月份：撤回头一包，原条还在、换了月份，一样藏。"""
    months = {"2026-12-10": ("十二月", "2026-12"), "2026-12-11": ("一月", "2027-01")}

    def store(window: Window) -> Mapping[str, object]:
        return {"entities": [ZHOU], "relations": [], "facts": [
            l3_fact(window, line.text.rstrip("。"), "周建华管仓库", subject="e1", attribute="分管", value="仓库",
                    occurred_at=months[line.packet_id[:10]][1], time_precision="month")
            for line in window.targets if line.packet_id[:10] in months]}

    for day, (month, _) in months.items():
        world.drop("inbox/desk-bot", said_again(f"老周{month}起管仓库。", day))
    world.intake()
    write(world, store).close()
    origin = fact_of(world, "分管", "business")
    share(world, origin)
    shared_month = world.rows("SELECT occurred_from FROM facts WHERE fact_id = ?", origin)[0]["occurred_from"]
    first = next(day for day, (_, month) in months.items() if month == shared_month)
    withdraw(world.settings, "prod", packets=[f"{first}_2330_desk-bot"])
    (left,) = world.rows("SELECT content, occurred_from FROM facts WHERE fact_id = ?", origin)
    assert left["content"] == "周建华管仓库" and left["occurred_from"] != shared_month
    assert state(world) == "hidden"


def test_words_the_owner_rewrote_are_asked_about(world: World) -> None:
    """主人改写过的那句看不出照的是哪几句：有一句证据撤回了就先藏起来、问主人；放回来就是主人担保，以后不再跟。"""
    two_packets(world, line=DESK_LINE, text=DESK_TEXT)
    share(world, fact_of(world, "工作单位", "business"), text="老周（周建华）在示例物流。")
    withdraw(world.settings, "prod", packets=[DESK_ID])
    assert state(world) == "hidden"
    ((review, _),) = open_share_reviews(world)
    decide(world.settings, "prod", review, "frozen")
    assert state(world) == "active"
    withdraw(world.settings, "prod", packets=[AGAIN_ID])
    assert state(world) == "active"  # 担保过了


@pytest.mark.parametrize("rewritten", [False, True])
def test_a_shared_relation_follows_the_same_rule(world: World, rewritten: bool) -> None:
    """关系：状态、日子还一样的照旧共享着（主人改写过那一句的，看不出照的是哪几句，有撤回了的就藏）；开始那天只有一包说过、撤回了
    那一包的，藏起来。"""
    li = {"key": "e8", "mention": "李明", "name": "李明", "type": "人"}
    lines = {"2026-12-10": "李明 12 月 1 日起在示例物流上班。", "2026-12-11": "李明在示例物流上班。", "2026-12-12": "李明还在示例物流上班。"}

    def jobs(window: Window) -> Mapping[str, object] | None:
        found = dict(extract(window) or {"entities": [], "facts": [], "relations": []})
        for line in window.targets:
            if "李明" in line.text:
                dates = {"valid_from": "2026-12-01", "time_precision": "day"} if "12 月 1 日" in line.text else {}
                found["entities"] = [*found["entities"], li, LOGISTICS]  # type: ignore[list-item]
                found["relations"] = [*found["relations"], relation(  # type: ignore[list-item]
                    li, "任职于", LOGISTICS, (line.ref, line.text.rstrip("。")), **dates)]
        return found

    for day, line in lines.items():
        world.drop("inbox/desk-bot", said_again(line, day))
    world.intake()
    write(world, jobs).close()
    (origin,) = world.rows("SELECT relation_id, valid_from FROM relations")
    assert origin["valid_from"] == "2026-12-01"
    share(world, str(origin["relation_id"]), **({"text": "李明现在是示例物流的人"} if rewritten else {}))
    withdraw(world.settings, "prod", packets=["2026-12-11_2330_desk-bot"])
    assert state(world) == ("hidden" if rewritten else "active") and len(open_share_reviews(world)) == int(rewritten)
    if rewritten:
        return
    withdraw(world.settings, "prod", packets=["2026-12-10_2330_desk-bot"])
    assert state(world) == "hidden" and [kind for _, kind in open_share_reviews(world)] == ["share_origin_withdrawn"]


@pytest.mark.parametrize(
    ("second", "elsewhere"), [("小李还在示例物流上班。", False), ("小李还在示例物流上班。", True), ("李望舒还在示例物流上班。", False)],
    ids=["short-name", "full-name-in-another-area", "full-name"])
def test_a_name_only_the_withdrawn_packet_wrote_goes_too(world: World, second: str, elsewhere: bool) -> None:
    """共享的是关系，出去的是“李望舒 任职于 示例物流”。全名只有第一包写过的，撤回第一包就先藏起来、问主人，彻底删除以后通用区、归档里都没有
    这个名字了（H3.23 复核：以前关系只比状态、日子，全名照样查得到）；全名只有别的分区另写过的也一样藏。第二包也写着全名的，照旧共享着。"""
    lines = {"2026-12-10": "小李大名李望舒，在示例物流上班。", "2026-12-11": second, "2026-12-12": "李望舒在示例物流上班。"}

    def jobs(window: Window) -> Mapping[str, object] | None:
        found = dict(extract(window) or {"entities": [], "facts": [], "relations": []})
        for line in window.targets:
            if line.packet_id[:10] in lines:
                who = {"key": "e8", "mention": "小李" if "小李" in line.text else "李望舒", "name": "李望舒" if "李望舒" in line.text else "小李",
                       "type": "人"}
                found["entities"] = [*found["entities"], who, LOGISTICS]  # type: ignore[list-item]
                found["relations"] = [*found["relations"], relation(who, "任职于", LOGISTICS, (line.ref, line.text.rstrip("。")))]  # type: ignore[list-item]
        return found

    for day in list(lines)[: 3 if elsewhere else 2]:
        world.drop("inbox/desk-bot", said_again(lines[day], day, "[finance]" if day == "2026-12-12" else "[business]"))
    world.intake()
    write(world, jobs).close()
    (origin,) = world.rows("SELECT relation_id FROM relations WHERE scope_partitions LIKE '%business%'")
    report = share(world, str(origin["relation_id"]))
    assert general_sees(world) == [report.item_id]
    withdraw(world.settings, "prod", packets=["2026-12-10_2330_desk-bot"])
    if second.startswith("李望舒"):
        assert state(world) == "active" and general_sees(world) == [report.item_id] and open_share_reviews(world) == []
        return
    assert state(world) == "hidden" and general_sees(world) == []
    assert [kind for _, kind in open_share_reviews(world)] == ["share_origin_withdrawn"]
    purge(world.settings, "prod", "2026-12-10_2330_desk-bot")
    assert general_sees(world) == []
    left = [path.name for path in world.data.rglob("*.md") if "李望舒" in path.read_text(encoding="utf-8", errors="replace")]
    assert left == (["2026-12-12_2330_desk-bot.md"] if elsewhere else [])


# ---------- 照的那一包后来标成了 private（INV-S-3，主人 12-20 D455：跟撤回一样，别的包撑着就照旧共享） ----------


def resent_private(world: World, packet: str, extractor: Callable[[Window], Mapping[str, object] | None] = extract) -> None:
    """那一包重发成 private（不上云）：只进原文层、不抽取。"""
    world.drop("inbox/desk-bot", packet)
    world.intake()
    write(world, extractor).close()


def private_again(line: str = AGAIN) -> str:
    return build_packet(stamp="2026-12-09_2330", created_at="2026-12-09T23:30:00+08:00", covers_from="2026-12-09T00:00:00+08:00",
                        covers_to="2026-12-09T23:30:00+08:00", body=f"## 原话 · 10:00\n- [10:00] 我：{line}\n", revision=2,
                        privacy="private")


def test_the_same_words_from_another_packet_keep_the_share_when_one_turns_private(world: World) -> None:
    """两包说的是一模一样的话，只把第一包改成 private：别的包撑着，照旧共享，不问（和撤回一包一样，D455）。"""
    two_packets(world, line=DESK_LINE, text=DESK_TEXT)
    _, report = shared(world)
    resent_private(world, PRIVATE_DESK, both(DESK_TEXT, "2026-12"))
    assert fact_of(world, "工作单位", "business")  # 原条靠第二包还在
    assert state(world) == "active" and general_sees(world) == [report.item_id] and open_share_reviews(world) == []


def test_the_other_packet_turning_private_leaves_the_share(world: World) -> None:
    """改成 private 的是第二包（共享出去的那句照第一包写的）：照旧共享着，不问。"""
    two_packets(world)
    _, report = shared(world)
    resent_private(world, private_again(), both("周建华是示例物流的人", "2026-12"))
    assert state(world) == "active" and general_sees(world) == [report.item_id] and open_share_reviews(world) == []


def test_words_only_the_private_packet_had_are_hidden(world: World) -> None:
    """改成 private 的是第一包、第二包说的话不一样：原条还在，可共享出去的那句只有 private 那一包撑着，一样藏、放不回来。"""
    two_packets(world)
    shared(world)
    resent_private(world, PRIVATE_DESK, both("周建华是示例物流的人", "2026-12"))
    assert fact_of(world, "工作单位", "business")
    assert state(world) == "hidden" and general_sees(world) == []
    ((review_id, kind),) = open_share_reviews(world)
    assert kind == "share_origin_withdrawn"
    with pytest.raises(ReviewError, match="private"):
        decide(world.settings, "prod", review_id, "frozen")


def test_put_back_checks_the_ledger_as_it_is_now(world: World) -> None:
    """审阅 S-3 第 1 条：藏起来那时问的是“原条撤回了”（不带 private）；后来解除撤回、那一包又重发成 private，主人再说放回来：照现在的
    账本再判一次，不放。以前要等下一次写账才又藏起来，中间通用区查得到。"""
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, _),) = open_share_reviews(world)
    unwithdraw(world.settings, "prod", [DESK_ID])
    resent_private(world, PRIVATE_DESK)
    assert state(world) == "hidden"
    with pytest.raises(ReviewError, match="private"):
        decide(world.settings, "prod", review_id, "frozen")
    assert state(world) == "hidden" and general_sees(world) == []
    decide(world.settings, "prod", review_id, "drop")
    assert state(world) == "undone" and general_sees(world) == []


def test_an_old_share_without_prints_still_hides(world: World) -> None:
    """审阅 S-3 第 3 条：老账本的证据没有指纹（共享清单里记的指纹是空的）：照句子编号认；句子编号也认不出、包又成了 private 的，
    宁可当它还在 private 那一版里，藏起来。"""
    _, report = shared(world)
    prints = json.loads(world.rows("SELECT origin_prints FROM shares WHERE share_id = 1")[0][0])
    world.execute("UPDATE shares SET origin_prints = ? WHERE share_id = 1", json.dumps([[*one[:3], "", one[4]] for one in prints]))
    assert general_sees(world) == [report.item_id]
    resent_private(world, PRIVATE_DESK)
    assert state(world) == "hidden" and general_sees(world) == []
    assert [kind for _, kind in open_share_reviews(world)] == ["share_origin_withdrawn"]


def test_put_back_checks_again_after_taking_the_lock(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """复审：放回来先判过一次（那时还不是 private），解除小包的撤回以前正好跑了一轮写账，那一包重发成了 private：拿到锁以后再判一次，
    不放，小包撤回去。以前照样放回来，要等下一次跟着原条才又藏起来。"""
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, _),) = open_share_reviews(world)
    unwithdraw(world.settings, "prod", [DESK_ID])
    write(world, extract).close()
    real = withdraw_module.unwithdraw

    def racing(*args: object, **kwargs: object) -> object:
        resent_private(world, PRIVATE_DESK)  # 判完、解除撤回以前，正好一轮收件写账
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(withdraw_module, "unwithdraw", racing)
    with pytest.raises(ReviewError, match="private"):
        decide(world.settings, "prod", review_id, "frozen")
    assert state(world) == "hidden" and general_sees(world) == []
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]
    assert [one for one, _ in open_share_reviews(world)] == [review_id]  # 还开着，可以删掉、接着藏着
