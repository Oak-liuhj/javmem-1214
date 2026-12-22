"""冻结的关系和外部内容对不上、主人定了留原来的：包换了范围，定过的照旧算数，不再问（INV-S-4R，照 D340 冻结的事实那样）。例子都是编的。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from helpers import World
from scope_world import NARROW, PAY, WIDE, chat, new_world, take
from test_owner_words_relations import bank_moves
from test_write import write

from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, freeze, open_items
from javmem.application.governance.withdraw import export_records, withdraw
from javmem.domain.language import segment
from javmem.infrastructure.storage.ledger import open_ledger

FIRST, SECOND = "2031-03-07", "2031-03-08"
HIS_LINE, LETTER_LINE = "X1 票据在海港银行。", "all-bot：[外部:邮件] 行里来信，X1 票据转到东岸证券了。"


@pytest.fixture(scope="module", autouse=True)
def one_dictionary() -> Iterator[None]:
    segment.share_base(True)
    yield
    segment.share_base(False)


def put(world: World, *packets: str) -> None:
    take(world, *packets)
    write(world, bank_moves).close()


def state(world: World) -> dict[str, tuple[object, ...]]:
    """托管于的每一行：哪一家 → (核没核对过, 生效还是结束, 被哪一家替代)。"""
    name = {row["entity_id"]: row["canonical_name"] for row in world.rows("SELECT entity_id, canonical_name FROM entities")}
    rows = world.rows("SELECT * FROM relations WHERE withdrawn_at IS NULL AND relation_type = '托管于' ORDER BY as_of_epoch")
    where = {row["relation_id"]: name[row["object_entity_id"]] for row in rows}
    return {name[row["object_entity_id"]]: (row["status"], row["state"], where.get(row["superseded_by"])) for row in rows}


def every_row(world: World) -> list[tuple[object, ...]]:
    """托管于的每一行（同一家两段的也各算一行）：(哪一家, 核没核对过, 生效还是结束, 被哪一家替代, 冻没冻结)。"""
    name = {row["entity_id"]: row["canonical_name"] for row in world.rows("SELECT entity_id, canonical_name FROM entities")}
    rows = world.rows("SELECT * FROM relations WHERE withdrawn_at IS NULL AND relation_type = '托管于'")
    where = {row["relation_id"]: name[row["object_entity_id"]] for row in rows}
    return sorted((name[row["object_entity_id"]], row["status"], row["state"], where.get(row["superseded_by"]), row["frozen"]) for row in rows)


def open_conflicts(world: World) -> int:
    conn = open_ledger(world.settings.library("prod"))
    try:
        return len([one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"])
    finally:
        conn.close()


AFTER = {"frozen": {"海港银行": ("verified", "active", None), "东岸证券": ("inferred", "ended", "海港银行")},
         "both": {"海港银行": ("verified", "active", None), "东岸证券": ("inferred", "active", None)}}


def settled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str = "frozen") -> World:
    """主人说 X1 票据在海港银行，冻结了；后来 Bot 贴的邮件说转到东岸证券了，他定了（留原来的，或者两边都留）。"""
    world = new_world(tmp_path / "one", monkeypatch)
    put(world, chat(FIRST, 1, NARROW, HIS_LINE), chat(SECOND, 1, NARROW, LETTER_LINE))
    (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
    freeze(world.settings, "prod", [mine[0]])
    conn = open_ledger(world.settings.library("prod"))
    (item,) = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    decide(world.settings, "prod", item.review_id, choice)
    assert state(world) == AFTER[choice]
    return world


@pytest.mark.parametrize(("his", "letter"), [(None, PAY), (PAY, None), (PAY, PAY), (WIDE, WIDE), (PAY, WIDE), (WIDE, PAY)])
def test_a_settled_frozen_relation_stays_settled_when_packets_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
                                                                   his, letter) -> None:
    """INV-S-4R：一包或者两包换了范围（两包一起换到同一个新范围也一样）：定过的照旧算数，外部那条照旧是结束了的，不再问。"""
    world = settled(tmp_path, monkeypatch)
    again = ([chat(FIRST, 2, his, HIS_LINE)] if his else []) + ([chat(SECOND, 2, letter, LETTER_LINE)] if letter else [])
    put(world, *again)
    found = state(world)
    assert open_conflicts(world) == 0, found
    assert found["海港银行"][:2] == ("verified", "active") and found["东岸证券"][1] == "ended", found


def test_both_kept_stays_both_kept_when_both_packets_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """定的是两边都留：两包一起换到同一个新范围，照旧两边都现行，不再问。"""
    world = settled(tmp_path, monkeypatch, "both")
    put(world, chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, LETTER_LINE))
    assert state(world) == AFTER["both"] and open_conflicts(world) == 0


def test_new_words_in_the_moved_letter_are_asked_about(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """换了范围的那封信说的话变了（不是他定过的那一句）：照常问。"""
    world = settled(tmp_path, monkeypatch)
    put(world, chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, "all-bot：[外部:邮件] 行里又来信，X1 票据已经转到东岸证券了。"))
    assert open_conflicts(world) == 1


def test_a_rebuild_keeps_the_ruling_after_both_moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """两包一起换了范围以后整本重建（只有最后一版，决定导回）：照旧算数，不再问。"""
    world = settled(tmp_path, monkeypatch)
    again = [chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, LETTER_LINE)]
    put(world, *again)
    before = state(world)
    data, records = json.loads(json.dumps(export_decisions(world.settings, "prod"))), export_records(world.settings, "prod")
    fresh = new_world(tmp_path / "two", monkeypatch)
    withdraw(fresh.settings, "prod", records=records)
    put(fresh, chat(FIRST, 1, NARROW, HIS_LINE), chat(SECOND, 1, NARROW, LETTER_LINE), *again)
    import_decisions(fresh.settings, "prod", data)
    assert state(fresh) == before and open_conflicts(fresh) == 0


def test_one_sentence_two_places_keep_their_own_rulings_when_moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """“从海港银行转到东岸证券了”一句说了两处（在东岸、海港结束了），主人对两处定得不一样：两包一起换到同一个新范围，各照各的，不再问。"""
    world = new_world(tmp_path / "one", monkeypatch)
    both_ways = "all-bot：[外部:邮件] 行里来信，X1 票据从海港银行转到东岸证券了。"
    put(world, chat(FIRST, 1, NARROW, HIS_LINE))
    (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
    freeze(world.settings, "prod", [mine[0]])
    put(world, chat(SECOND, 1, NARROW, both_ways))
    conn = open_ledger(world.settings.library("prod"))
    items = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    assert len(items) == 2
    for item, choice in zip(items, ("frozen", "both")):
        decide(world.settings, "prod", item.review_id, choice)
    before = every_row(world)
    assert len(before) == 3
    put(world, chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, both_ways))
    assert open_conflicts(world) == 0 and every_row(world) == before


BOTH_WAYS = "all-bot：[外部:邮件] 行里来信，X1 票据从海港银行转到东岸证券了。"


def frozen_then_both_ways(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extractor) -> World:  # type: ignore[no-untyped-def]
    """主人冻结了“X1 票据在海港银行”，后来信说“从海港银行转到东岸证券了”。"""
    world = new_world(tmp_path / "one", monkeypatch)
    take(world, chat(FIRST, 1, NARROW, HIS_LINE))
    write(world, extractor).close()
    (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
    freeze(world.settings, "prod", [mine[0]])
    take(world, chat(SECOND, 1, NARROW, BOTH_WAYS))
    write(world, extractor).close()
    return world


def where_it_went(world: World, review_id: int) -> tuple[str, str]:
    claims = json.loads(world.rows("SELECT claims FROM review_queue WHERE review_id = ?", review_id)[0][0])
    (row,) = world.rows("SELECT e.canonical_name, r.state FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
                        " WHERE r.relation_id = ?", claims["new"])
    return str(row[0]), str(row[1])


@pytest.mark.parametrize(("move", "old_record"), [(False, False), (True, False), (True, True)])
def test_one_of_two_decided_leaves_the_other_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: bool, old_record: bool) -> None:
    """第三轮复审：一句说了两处、两处都问了，主人只定了“在东岸证券”那一处；两包一起换到同一个新范围：“海港银行结束了”那一处还在问，
    不被定过的那一对吞掉（定的时候 about 里也有冻结那条自己的那样东西，以前拿它比，跟哪一对都对得上）。"""
    world = frozen_then_both_ways(tmp_path, monkeypatch, bank_moves)
    conn = open_ledger(world.settings.library("prod"))
    items = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    assert sorted(where_it_went(world, one.review_id) for one in items) == [("东岸证券", "active"), ("海港银行", "ended")]
    (other,) = [one for one in items if where_it_went(world, one.review_id)[0] == "东岸证券"]
    decide(world.settings, "prod", other.review_id, "frozen")
    if old_record:  # 12-20 以前定的没记 new_things：照 about 去掉冻结那条的那样东西认
        world.execute("UPDATE review_queue SET claims = json_remove(claims, '$.new_things') WHERE review_id = ?", other.review_id)
    scope = PAY if move else NARROW
    put(world, chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, BOTH_WAYS))
    assert open_conflicts(world) == 1
    assert ("东岸证券", "inferred", "ended", "海港银行", 0) in every_row(world)  # 定过的那一处照旧照他定的


@pytest.mark.parametrize("move", [False, True])
def test_the_half_not_written_the_first_time_is_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: bool) -> None:
    """第三轮复审：第一回只抽出“在东岸证券”，主人定了；信重发（同一句话）、这回也抽出“海港银行结束了”，两包一起换范围：那一处他没定过，照常问。"""
    full = {"on": False}

    def extractor(window):  # type: ignore[no-untyped-def]
        found = bank_moves(window)
        if not full["on"]:
            found["relations"] = [one for one in found["relations"] if one.get("state") != "已结束"]  # type: ignore[union-attr]
        return found

    world = frozen_then_both_ways(tmp_path, monkeypatch, extractor)
    conn = open_ledger(world.settings.library("prod"))
    (item,) = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    decide(world.settings, "prod", item.review_id, "frozen")
    full["on"] = True
    scope = PAY if move else NARROW
    take(world, chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, BOTH_WAYS))
    write(world, extractor).close()
    assert open_conflicts(world) == 1


def test_deciding_after_the_letter_row_is_gone_does_not_swallow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """第四轮复审的小的：定的时候外部那一行已经不在了：new_things 不记成空的；那时外部那几句的指纹（said）也是空的，这一条认不到别的上头，
    两包一起换了范围以后，“海港银行结束了”那一处照常问，没被吞。"""
    world = frozen_then_both_ways(tmp_path, monkeypatch, bank_moves)
    conn = open_ledger(world.settings.library("prod"))
    items = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    (other,) = [one for one in items if where_it_went(world, one.review_id)[0] == "东岸证券"]
    world.execute("UPDATE review_queue SET claims = json_set(claims, '$.new', 'Rnot-there-any-more') WHERE review_id = ?", other.review_id)
    decide(world.settings, "prod", other.review_id, "frozen")
    (after,) = world.rows("SELECT claims FROM review_queue WHERE review_id = ?", other.review_id)
    claims = json.loads(after[0])
    assert "new_things" not in claims and not claims["said"]
    put(world, chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, BOTH_WAYS))
    assert open_conflicts(world) >= 1  # 没定过的（“海港银行结束了”、换了编号的“在东岸”）照问
