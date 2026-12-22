"""INV-S-4 重建（第五轮复审另起的一条）：外部内容和主人的关系（冻结的、主人原话没冻结的 A9）对不上，主人定过；只换了信那一包以后整本
重建，结果要和增量写账一样。以前新账本不问（两条不在一个范围里），导回时认不到问的哪一对、照旧编号写，又只重算了冻结那一组，信那几行
照“什么都没定”写着。还有一条护栏：冻结的关系合并了实体（换了写法），定过的照旧指着它。例子都是编的。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import World
from scope_world import NARROW, PAY, chat, new_world
from spotter import extract_into_store
from test_frozen_relation_ruling import FIRST, HIS_LINE, SECOND
from test_frozen_relation_ruling_r4 import BOTH_WAYS, frozen_world, items, open_names, put, where
from test_merging import proposal_of
from test_owner_words_relations import PoolSpot, open_pairs, open_review, state
from test_write import day_packet

from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, freeze, open_items
from javmem.application.governance.withdraw import export_records, withdraw
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main

V1 = [chat(FIRST, 1, NARROW, HIS_LINE), chat(SECOND, 1, NARROW, BOTH_WAYS)]
MOVES = {"none": [chat(SECOND, 2, NARROW, BOTH_WAYS)], "both": [chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, BOTH_WAYS)],
         "letter": [chat(SECOND, 2, PAY, BOTH_WAYS)], "his": [chat(FIRST, 2, PAY, HIS_LINE)]}


def every_row(world: World) -> list[tuple[object, ...]]:
    name = {row["entity_id"]: row["canonical_name"] for row in world.rows("SELECT entity_id, canonical_name FROM entities")}
    rows = world.rows("SELECT * FROM relations WHERE withdrawn_at IS NULL AND relation_type = '托管于'")
    where = {row["relation_id"]: name[row["object_entity_id"]] for row in rows}
    return sorted(((name[row["object_entity_id"]], row["status"], row["state"], where.get(row["superseded_by"]), row["frozen"],
                    row["scope_partitions"], row["scope_sensitive"]) for row in rows), key=repr)


def kinds(world: World) -> list[str]:
    conn = open_ledger(world.settings.library("prod"))
    try:
        return sorted(one.kind for one in open_items(conn, world.settings))
    finally:
        conn.close()


def snap(world: World) -> tuple[object, ...]:
    return every_row(world), open_names(world), kinds(world)


def rebuild(world: World, root: Path, monkeypatch: pytest.MonkeyPatch, *packets: str) -> World:
    data, records = json.loads(json.dumps(export_decisions(world.settings, "prod"))), export_records(world.settings, "prod")
    fresh = new_world(root, monkeypatch)
    withdraw(fresh.settings, "prod", records=records)
    put(fresh, *packets)
    import_decisions(fresh.settings, "prod", data)
    return fresh


@pytest.mark.parametrize("old_record", [False, True])
@pytest.mark.parametrize("target", [("东岸证券", "active"), ("海港银行", "ended")])
@pytest.mark.parametrize("move", ["letter", "his", "both"])
def test_frozen_rebuild_matches_writing_as_it_came(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str, target: tuple[str, str],
                                                   old_record: bool) -> None:
    """冻结的关系：一句说两处，主人定了一处（留原来的），然后一包或者两包换了范围；整本重建以后和增量写账一样。"""
    world = frozen_world(tmp_path / "w", monkeypatch, (SECOND, BOTH_WAYS))
    (item,) = [one for one in items(world) if where(world, one.review_id) == target]
    decide(world.settings, "prod", item.review_id, "frozen")
    if old_record:  # 12-20 以前定的没记 new_things
        world.execute("UPDATE review_queue SET claims = json_remove(claims, '$.new_things') WHERE review_id = ?", item.review_id)
    put(world, *MOVES[move])
    assert snap(rebuild(world, tmp_path / "w2", monkeypatch, *V1, *MOVES[move])) == snap(world)


@pytest.mark.parametrize("choice", ["frozen", "both", "new"])
@pytest.mark.parametrize("move", list(MOVES))
def test_owner_words_rebuild_matches_writing_as_it_came(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str, choice: str) -> None:
    """主人原话、没冻结的（A9）：同一句说两处，定一次就都算；换不换范围、只换一包，整本重建以后都和增量写账一样。"""
    world = new_world(tmp_path / "w", monkeypatch)
    put(world, *V1)
    (item, *_) = items(world)
    decide(world.settings, "prod", item.review_id, choice)
    put(world, *MOVES[move])
    if move == "none":
        assert open_names(world) == []
    assert snap(rebuild(world, tmp_path / "w2", monkeypatch, *V1, *MOVES[move])) == snap(world)


def test_merging_keeps_the_frozen_ruling_on_the_frozen_one(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """第五轮复审第 2 条（护栏）：冻结的关系合并了实体（两个写法并成一个），定过的那一回照旧指着它，它照旧冻结着：冻结关系定的只管
    外部那一边自己那一处（OuterRuling.own）看的是这个编号现在还冻不冻，不会退回主人原话那种。"""
    table = [("柏廷舟", [("柏廷舟", "人", "柏廷舟")]), ("柏庭舟", [("柏庭舟", "人", "柏庭舟")])]
    world.drop("inbox/desk-bot", day_packet("2026-09-01", "我：柏廷舟负责资金池。"))
    world.drop("inbox/desk-bot", day_packet("2026-09-06", "我：柏庭舟周五请假。"))
    world.intake()
    extract_into_store(world, PoolSpot(table))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
    freeze(world.settings, "prod", [mine[0]])
    world.drop("inbox/desk-bot", day_packet("2026-09-03", "desk-bot：[外部:邮件] 来信，柏廷舟不再负责资金池。"))
    world.intake()
    extract_into_store(world, PoolSpot(table))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    before = state(world), open_pairs(world)
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\naliases:\n  - type: 人\n    names: [柏庭舟, 柏廷舟]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "柏庭舟"), "--note", "测试"]) == 0
    assert (state(world), open_pairs(world)) == before
    (ruling,) = world.rows("SELECT claims FROM review_queue WHERE kind = 'frozen_conflict' AND decided_at IS NOT NULL")
    (row,) = world.rows("SELECT frozen FROM relations WHERE relation_id = ?", json.loads(ruling[0])["frozen"])
    assert row[0] == 1


@pytest.mark.parametrize("choice", ["new", "both"])
@pytest.mark.parametrize("target", [("东岸证券", "active"), ("海港银行", "ended")])
@pytest.mark.parametrize("move", list(MOVES))
def test_frozen_other_choices_rebuild_matches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str, target: tuple[str, str],
                                             choice: str) -> None:
    """复审（12-20 下午）：冻结的关系，一句说两处，主人在其中一处点了“用新的”（解除冻结）或“两边都留”；换不换范围，整本重建都和增量
    写账一样。以前点了“用新的”的，重建时那条已经不冻结，导回当主人原话那种（A9）认，安到了另一处上。"""
    world = frozen_world(tmp_path / "w", monkeypatch, (SECOND, BOTH_WAYS))
    (item,) = [one for one in items(world) if where(world, one.review_id) == target]
    decide(world.settings, "prod", item.review_id, choice)
    put(world, *MOVES[move])
    assert snap(rebuild(world, tmp_path / "w2", monkeypatch, *V1, *MOVES[move])) == snap(world)
