"""软变化（“可能改到”“先停一下”，列出来问“是不是要改”）他自己答了要改的，也留得住：算在他答的那一刻，Bot、同事照旧账又念一遍，换不回去。

和点“用新的”一个道理（test_his_ruling_holds.py）：来信以后、他答以前谁又说过原来的，晚到也压不过他；答完以后再说原来的，先问他。模型自己判的不算他
点过，照旧谁后说听谁的。例子都是编的。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_asked_first_facts import run as write_days
from test_his_ruling_holds import MAIL, asking, literal, rebuilt, said

from javmem.application.governance.review import decide

IN = "X1 票据在海港银行。"
# 哪一种：(原来说的, 说得不干脆的, 答哪个字母, 答了以后现在算数的)
KINDS: dict[str, tuple[str, str, str, set[str]]] = {
    "a-new-date": ("青柚那批瓷砖 12-03 到港。", "青柚那批瓷砖可能 12-09 到港。", "D", {"12-09"}),
    "on-hold": (IN, "X1 票据在海港银行，先停一下。", "B", {"海港银行 paused"}),
    "over": (IN, "X1 票据可能从海港银行转走了。", "C", set()),
    "another-place": (IN, "X1 票据可能在东岸证券。", "D", {"东岸证券 active"}),
    "over-and-elsewhere": (IN, "X1 票据在东岸证券，先停一下。", "C", {"东岸证券 paused"}),
}


def run(world: World, *packets: str, model: str | None = None) -> None:
    write_days(world, *packets, model=model, extract=literal)


def live(world: World) -> set[str]:
    """现在算数的是什么。"""
    return {str(row["value"]) for row in world.rows("SELECT value FROM facts WHERE superseded_by IS NULL AND status != 'pending'")} | {
        f"{row['name']} {row['state']}" for row in world.rows(
            "SELECT r.state, e.canonical_name AS name FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
            " WHERE r.state != 'ended' AND r.status != 'pending'")}


@pytest.mark.parametrize("who", ["desk-bot：", "苗小禾："])
@pytest.mark.parametrize("first", ["我：", "desk-bot："], ids=["his", "the-bots"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_what_he_answered_holds(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, first: str, who: str
) -> None:
    """来信 5 日到，他 8 日答的。谁 6 日说过原来的、那一包 9 日才到：还是照他答的；12 日又说原来的：不换回去，先问他。原来的是他说的、Bot 说的都一样；
    整本重建也一样。他自己又说了原来的，照他说的。"""
    old, maybe, letter, after = KINDS[kind]
    packets = [said(1, f"{first}{old}"), said(5, f"{MAIL}{maybe}")]
    run(world, *packets)
    (row,) = world.rows("SELECT review_id, kind FROM review_queue WHERE decided_at IS NULL")
    assert row["kind"] == "soft_change"
    decide(world.at(datetime(2026, 11, 8, 9, 0, tzinfo=SHANGHAI)).settings, "prod", row["review_id"], letter)
    assert live(world) == after and asking(world) == []
    packets.append(said(6, f"{who}{old}"))
    run(world, packets[-1])
    assert live(world) == after and asking(world) == []
    packets.append(said(12, f"{who}{old}"))
    run(world, packets[-1])
    fresh = rebuilt(world, tmp_path, monkeypatch, *sorted(packets, key=lambda one: one.split("packet_id: ")[1][:10]), fill=run)
    for here in (world, fresh):
        assert live(here) == after and asking(here) == ["frozen_conflict"]
    run(world, said(15, f"我：{old}"))
    assert live(world) == {"12-03" if kind == "a-new-date" else "海港银行 active"} and asking(world) == []


@pytest.mark.parametrize("kind", list(KINDS))
def test_what_he_said_himself_before_answering_still_counts(world: World, kind: str) -> None:
    """问的是一句以前的话。他答以前自己又说过原来的（问还开着，答的那一刻在后面）：照他答的改那一句，他后来自己说的照旧算，最后是原来的。"""
    old, maybe, letter, _ = KINDS[kind]
    run(world, said(1, f"我：{old}"), said(5, f"{MAIL}{maybe}"), said(9, f"我：{old}"))
    (row,) = world.rows("SELECT review_id, kind FROM review_queue WHERE decided_at IS NULL")
    assert row["kind"] == "soft_change"
    decide(world.at(datetime(2026, 11, 12, 9, 0, tzinfo=SHANGHAI)).settings, "prod", row["review_id"], letter)
    assert live(world) == {"12-03" if kind == "a-new-date" else "海港银行 active"} and asking(world) == []


@pytest.mark.parametrize("kind", ["a-new-date", "on-hold"])
def test_what_the_model_judged_is_not_his_answer(world: World, kind: str) -> None:
    """模型判了要改的，Bot 又说原来的：照旧换回去，不问。"""
    old, maybe, letter, after = KINDS[kind]
    run(world, said(1, f"desk-bot：{old}"), said(5, f"{MAIL}{maybe}"), model=letter)
    assert live(world) == after and asking(world) == []
    run(world, said(12, f"desk-bot：{old}"))
    assert live(world) != after and asking(world) == []
