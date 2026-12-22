"""点名共享第 5 步（H3.4）：关系也能共享；进图前检查开着时共享的也算主人认过的。

关系：主体、关系、客体、状态、日子照原条，共享出去的那句话默认“主体 关系 客体”，两头的名字都要写在话里；证据是小包那一句；
收回、原条撤回藏起来、放回来、原条结束了问一声，和事实一样。名字、句子都是编的。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest
from helpers import World, build_packet
from share_world import SHARE_PACKET_ID, build, extract
from test_relcheck import relation
from test_share_fact import ask, draft, ids, share
from test_write import write

from javmem.application.extraction import precheck
from javmem.application.governance import share as sharing
from javmem.application.governance.review import decide, open_items, remind
from javmem.application.governance.withdraw import withdraw
from javmem.application.query.tools import entity_card, memory_search
from javmem.domain.extraction.window import Window
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main

JOB_LINE = "小李在示例贸易上班。"
JOB_ID = "2026-12-07_2330_desk-bot"
JOB = build_packet(
    stamp="2026-12-07_2330",
    created_at="2026-12-07T23:30:00+08:00",
    covers_from="2026-12-07T00:00:00+08:00",
    covers_to="2026-12-07T23:30:00+08:00",
    body=f"## 原话 · 09:00\n- [09:00] 我：{JOB_LINE}\n",
)
LIMING = {"key": "e8", "mention": "小李", "name": "李明", "type": "人"}
TRADE = {"key": "e9", "mention": "示例贸易", "name": "示例贸易", "type": "公司或机构"}


def job_extract(window: Window) -> Mapping[str, object] | None:
    """业务区多一包：小李（李明）任职于示例贸易。"""
    found = dict(extract(window) or {"entities": [], "facts": [], "relations": []})
    for line in window.targets:
        if line.text == JOB_LINE:
            found["entities"] = [*found["entities"], LIMING, TRADE]  # type: ignore[list-item]
            found["relations"] = [*found["relations"], relation(LIMING, "任职于", TRADE, (line.ref, JOB_LINE.rstrip("。")))]  # type: ignore[list-item]
    return found


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = build(tmp_path, monkeypatch)
    world.drop("inbox/desk-bot", JOB)
    world.intake()
    write(world, job_extract).close()
    return world


def job_relation(world: World) -> str:
    (row,) = world.rows("SELECT relation_id FROM relations WHERE relation_type = '任职于'"
                        " AND EXISTS (SELECT 1 FROM json_each(scope_partitions) WHERE value = 'business')")
    return str(row[0])


def general_relations(world: World, caller: str = "general-bot") -> list[str]:
    answer = ask(world, caller, memory_search, {"query": "示例贸易"})
    return [str(item["id"]) for item in answer.get("items", []) if item["kind"] == "relation"]  # type: ignore[union-attr]


def test_draft_for_a_relation(world: World) -> None:
    origin = job_relation(world)
    picked = draft(world, origin)
    assert picked.kind == "relation" and picked.text == "李明 任职于 示例贸易"
    assert [use.name for use in picked.names] == ["李明", "示例贸易"]
    assert picked.relation is not None and picked.relation["relation_type"] == "任职于"
    lines = sharing.card_lines(picked)
    assert any(line.startswith("  关系：李明 任职于 示例贸易") for line in lines)
    assert lines[0].startswith("点名共享（还没写）：prod 库的关系")
    with pytest.raises(sharing.ShareError, match="两头都要写"):
        draft(world, origin, text="他在示例贸易上班")
    with pytest.raises(sharing.ShareError, match="关系没有值"):
        draft(world, origin, value="示例贸易")


def test_a_longer_word_does_not_count_as_writing_the_name(world: World) -> None:
    """两头的名字都要写在话里：李明也叫 Zob，话里只有 ZobTalk、Zob2026 的，不算写了他（H3.23 A4：放过去就把没写的叫法带到通用区了）。"""
    origin = job_relation(world)
    world.execute("INSERT INTO aliases (alias_id, entity_id, alias, status, created_at, alias_key) SELECT 'Atest', subject_entity_id, 'Zob',"
                  " 'verified', '2026-12-01T00:00:00+08:00', 'zob' FROM relations WHERE relation_id = ?", origin)
    for text in ("拿 ZobTalk 在示例贸易上班", "Zob2026年起在示例贸易上班"):
        with pytest.raises(sharing.ShareError, match="两头都要写"):
            draft(world, origin, text=text)
    assert [use.name for use in draft(world, origin, text="Zob 2026年起在示例贸易上班").names] == ["Zob", "示例贸易"]


def test_share_a_relation_and_who_sees_it(world: World) -> None:
    origin = job_relation(world)
    report = share(world, origin, text="小李在示例贸易上班")
    new = str(report.item_id)
    assert new.startswith("R") and new != origin
    row = world.rows("SELECT * FROM relations WHERE relation_id = ?", new)[0]
    assert (row["relation_type"], row["state"], row["status"]) == ("任职于", "active", "verified")
    assert json.loads(row["scope_partitions"]) == ["general"]
    assert json.loads(row["sources"]) == ["owner-share"]
    (evidence,) = world.rows("SELECT packet_id, quote FROM relation_evidence WHERE relation_id = ?", new)
    assert tuple(evidence) == (SHARE_PACKET_ID, "小李在示例贸易上班")

    answer = ask(world, "general-bot", memory_search, {"query": "示例贸易"})
    (item,) = [one for one in answer["items"] if one["kind"] == "relation"]  # type: ignore[union-attr]
    assert item["id"] == new
    assert item["relation"]["subject"]["name"] == "小李" and item["relation"]["object"]["name"] == "示例贸易"
    assert [one["source"] for one in item["evidence"]] == ["owner-share"]
    assert origin not in json.dumps(answer, ensure_ascii=False)
    card = ask(world, "general-bot", entity_card, {"entity": "小李"})
    assert [one["id"] for one in card["relations"]] == [new]  # type: ignore[index]
    assert ask(world, "general-bot", entity_card, {"entity": "李明"})["result"] == "none"  # 全名没带出去

    assert general_relations(world, "group-bot") == [origin]
    assert ask(world, "colleague", memory_search, {"query": "示例贸易"})["result"] == "none"


def test_undo_withdraw_and_put_back_a_relation(world: World) -> None:
    origin = job_relation(world)
    report = share(world, origin)
    sharing.undo_share(world.settings, "prod", 1)
    assert general_relations(world) == []
    again = share(world, origin)
    assert general_relations(world) == [again.item_id]
    withdraw(world.settings, "prod", packets=[JOB_ID])
    assert general_relations(world) == []
    conn = open_ledger(world.settings.library("prod"))
    try:
        (item,) = [one for one in open_items(conn, world.settings) if one.kind == "share_origin_withdrawn"]
    finally:
        conn.close()
    decide(world.settings, "prod", item.review_id, "frozen")
    # 原条撤回以后只被它用着的人被清掉了：放回来照共享那句话里的名字重建（不把原条那边的标准名带回来），编号跟着名字算，
    # 共享清单记着新的那条
    (row,) = world.rows("SELECT item_id, content FROM shares WHERE share_id = 2")
    assert general_relations(world) == [row["item_id"]]
    # 收回共享不动原条那边的名字（审阅第 3 条）：第一次收回以后标准名照旧是全名，第二次共享照旧带它
    assert row["content"] == "李明 任职于 示例贸易"
    assert report.item_id and again.item_id


def test_ended_origin_asks(world: World) -> None:
    origin = job_relation(world)
    share(world, origin)
    world.execute("UPDATE relations SET state = 'ended' WHERE relation_id = ?", origin)
    remind(world.settings, "prod", force=True)
    conn = open_ledger(world.settings.library("prod"))
    try:
        kinds = [one.kind for one in open_items(conn, world.settings)]
    finally:
        conn.close()
    assert "share_origin_changed" in kinds
    sharing.undo_share(world.settings, "prod", 1)
    with pytest.raises(sharing.ShareError, match="已经结束了"):
        draft(world, origin)  # 结束了的关系不让共享


def test_cli_relation(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    origin = job_relation(world)
    assert main(["share", "--library", "prod", "--relation", origin]) == 0
    out = capsys.readouterr().out
    picked = draft(world, origin)
    assert "李明 任职于 示例贸易" in out and picked.fingerprint in out
    assert main(["share", "--library", "prod", "--relation", origin, "--yes", "--confirm", picked.fingerprint]) == 0
    assert general_relations(world) != []


def test_precheck_on_counts_the_share_as_owner_judged(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """进图前检查开着：视图只放谁认过的。共享写的说法是主人点了头的，事实、关系都算主人认的（说法那一栏只收 local、llm）。"""
    monkeypatch.setattr(precheck, "enabled", lambda *_, **__: True)
    monkeypatch.setattr("javmem.application.query.view.precheck_enabled", lambda *_, **__: True)
    fact = share(world, world.rows("SELECT fact_id FROM facts WHERE attribute = '工作单位'")[0][0])
    rel = share(world, job_relation(world))
    assert world.rows("SELECT judged_by FROM facts WHERE fact_id = ?", fact.item_id)[0][0] == "owner"
    assert world.rows("SELECT judged_by FROM relations WHERE relation_id = ?", rel.item_id)[0][0] == "owner"
    assert ids(ask(world, "general-bot", memory_search, {"query": "示例物流"})) == [fact.item_id]
    assert general_relations(world) == [rel.item_id]
