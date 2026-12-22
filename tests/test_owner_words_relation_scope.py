"""主人亲口说的关系（没冻结），和外部内容对不上、他定过以后，包换了范围：定过的照旧算数吗（审阅 S-4 关系那一半）。例子都是编的。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from helpers import World
from scope_world import NARROW, PAY, chat, new_world, take
from test_owner_words_relations import bank_moves
from test_write import write

from javmem.application.governance.review import decide, freeze, open_items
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
    name = {row["entity_id"]: row["canonical_name"] for row in world.rows("SELECT entity_id, canonical_name FROM entities")}
    rows = world.rows("SELECT * FROM relations WHERE withdrawn_at IS NULL AND relation_type = '托管于' ORDER BY as_of_epoch")
    where = {row["relation_id"]: name[row["object_entity_id"]] for row in rows}
    return {name[row["object_entity_id"]]: (row["status"], row["state"], where.get(row["superseded_by"]), row["scope_sensitive"]) for row in rows}


def open_conflicts(world: World) -> int:
    conn = open_ledger(world.settings.library("prod"))
    try:
        return len([one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"])
    finally:
        conn.close()


def settled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen: bool) -> World:
    """主人说 X1 票据在海港银行，后来 Bot 贴的邮件说转到东岸证券了（D204、A9）；他定了留原来的。frozen：定以前先冻结了他那条。"""
    world = new_world(tmp_path / "one", monkeypatch)
    put(world, chat(FIRST, 1, NARROW, HIS_LINE), chat(SECOND, 1, NARROW, LETTER_LINE))
    if frozen:
        (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
        freeze(world.settings, "prod", [mine[0]])
    conn = open_ledger(world.settings.library("prod"))
    (item,) = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    decide(world.settings, "prod", item.review_id, "frozen")
    assert {name: one[:3] for name, one in state(world).items()} == {
        "海港银行": ("verified", "active", None), "东岸证券": ("inferred", "ended", "海港银行")}
    return world


MOVES = [(None, PAY), (PAY, None), (PAY, PAY)]


@pytest.mark.parametrize(("his", "letter", "frozen"), [*((his, letter, False) for his, letter in MOVES), (None, PAY, True), (PAY, None, True)])
def test_a_settled_relation_stays_settled_when_packets_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, his, letter,  # type: ignore[no-untyped-def]
                                                            frozen) -> None:
    """审阅 S-4 关系那一半：主人原话（没冻结）的关系和外部说的对不上、他定了留原来的；一包或者两包换了范围：定过的照旧算数，外部那条照旧是
    结束了的，不再问。冻结的只换一包也一样；两包一起换的那一种是 INV-S-4R，测试在 claude/inv-s-4r 的 tests/test_frozen_relation_ruling.py。"""
    world = settled(tmp_path, monkeypatch, frozen)
    again = ([chat(FIRST, 2, his, HIS_LINE)] if his else []) + ([chat(SECOND, 2, letter, LETTER_LINE)] if letter else [])
    put(world, *again)
    found = state(world)
    assert open_conflicts(world) == 0
    assert found["海港银行"][:2] == ("verified", "active") and found["东岸证券"][1] == "ended"
