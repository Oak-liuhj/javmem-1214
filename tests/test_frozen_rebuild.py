"""整本重建导回冻结的关系，连它原来是哪几句话一起认回来（H3.23 B2）：冻结着、还在等主人定的那一条，重建以后照旧现行、照旧在问。

冻结标记只记在那一行上。新账本写账时还没冻结，别人后来说“转走了”的那一处和它并成了一行、已经结束；以前导回时只把标记搬过去，这一行就冻成
了“已结束”，那条待确认也没了。话都是编的；后一半随机编几天的话、随机冻结一条，重建以后和原来一列一列比。"""

from __future__ import annotations

import json
import random
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from helpers import World
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from test_owner_words_relations import bank_moves
from test_relations_write import bank_extract
from test_relcheck import BANK, NOTE, relation
from test_withdraw_review import rebuilt_world
from test_write import checked_items, day_packet, deliver, write

from javmem.application.extraction.verify import Checked
from javmem.application.extraction.write import LedgerWriter
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, freeze

FIRST = day_packet("2026-11-01", "我：X1 票据在海港银行。")
LEFT = day_packet("2026-11-05", "desk-bot：X1 票据从海港银行转走了。")


def ledger(world: World, *, asked: bool = True) -> dict[str, list[tuple[object, ...]]]:
    """账上的关系、证据、说法、待确认，不带写的时刻。asked：待确认带上开始问的那天、那时引的是哪几句（后来又有人说了一遍的，一步步写的
    那一本里照旧是头一回那几句）。"""
    wanted = {
        "relations": "relation_id, relation_type, subject_entity_id, object_entity_id, state, valid_from, valid_to, valid_to_basis, status,"
                     " pending_reason, frozen, superseded_by, superseded_at, speaker, owner_said, secondhand, as_of, judged_by",
        "relation_evidence": "relation_id, sentence_id, quote",
        "relation_claims": "relation_id, window_id, state, proofs",
        "review_queue": f"kind, claims, decision, decided_by, code{', created_at, quotes' if asked else ''}",
    }
    found = {table: [tuple(row) for row in world.rows(f"SELECT {columns} FROM {table}")] for table, columns in wanted.items()}
    found["review_queue"] = [(kind, json.dumps(json.loads(claims), sort_keys=True), *rest) for kind, claims, *rest in found["review_queue"]]
    return {table: sorted(rows, key=repr) for table, rows in found.items()}


def rebuilt(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, packets: list[str], extract) -> World:  # noqa: ANN001
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    fresh = rebuilt_world(tmp_path, monkeypatch)
    deliver(fresh, *packets)
    write(fresh, extract).close()
    import_decisions(fresh.settings, "prod", data)
    return fresh


def current(world: World) -> str:
    (row,) = world.rows("SELECT relation_id FROM relations WHERE state != 'ended' AND status != 'pending'")
    return str(row["relation_id"])


@pytest.mark.parametrize("later", [
    (LEFT,),
    (LEFT, day_packet("2026-11-07", "desk-bot：X1 票据又在海港银行了。")),  # 说它结束了以后又说它在：冻结着的一直是那一行
    (day_packet("2026-11-05", "desk-bot：X1 票据在东岸证券。"),),  # 说在别家
    (day_packet("2026-11-05", "desk-bot：X1 票据从海港银行转到东岸证券了。"),),
], ids=["ended", "ended-and-back", "elsewhere", "both"])
@pytest.mark.parametrize("choice", [None, "frozen", "both"])
def test_a_rebuild_keeps_a_frozen_relation_and_its_question(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: tuple[str, ...], choice: str | None
) -> None:
    """冻结以后别人说了别的：重建以后那一行照旧现行、冻结着，没定的照旧在问（开始问的那天不变），定过的照定的。"""
    deliver(world, FIRST)
    write(world, bank_moves).close()
    freeze(world.settings, "prod", [current(world)])
    deliver(world, *later)
    write(world, bank_moves).close()
    world.execute("UPDATE review_queue SET created_at = '2026-11-05T12:00:00+08:00'")
    if choice is not None:
        for row in world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL"):
            decide(world.settings, "prod", int(row["review_id"]), choice)
    (kept,) = world.rows("SELECT state, status FROM relations WHERE frozen = 1")
    assert tuple(kept) == ("active", "verified")
    before = ledger(world)
    assert before["review_queue"]
    assert ledger(rebuilt(world, tmp_path, monkeypatch, [FIRST, *later], bank_moves)) == before


def test_a_rebuild_keeps_a_frozen_ended_stint(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """冻结的是已经结束了的那一段，后来又放回去了：两段各是各的。"""
    packets = [FIRST, LEFT, day_packet("2026-11-10", "我：X1 票据又放回海港银行了。")]
    deliver(world, *packets)
    write(world, bank_extract).close()
    (ended,) = world.rows("SELECT relation_id FROM relations WHERE state = 'ended'")
    freeze(world.settings, "prod", [ended["relation_id"]])
    before = ledger(world)
    assert ledger(rebuilt(world, tmp_path, monkeypatch, packets, bank_extract)) == before


@pytest.mark.parametrize("day", ["2026-11-05", "2026-11-06", "2026-11-07", "2026-11-08"])  # 两行的编号谁排在前面都有
def test_a_rebuild_keeps_both_frozen_rows_of_one_relation(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, day: str
) -> None:
    """同一条关系冻结着两行（主人说的还在、别人说结束了的那一处主人也冻结了）：重建以后还是两行，各是各的样子。"""
    left = day_packet(day, "desk-bot：X1 票据从海港银行转走了。")
    deliver(world, FIRST)
    write(world, bank_moves).close()
    freeze(world.settings, "prod", [current(world)])
    deliver(world, left)
    write(world, bank_moves).close()
    (ended,) = world.rows("SELECT relation_id FROM relations WHERE state = 'ended'")
    freeze(world.settings, "prod", [ended["relation_id"]])
    before = ledger(world, asked=False)
    assert [row["state"] for row in world.rows("SELECT state FROM relations WHERE frozen = 1 ORDER BY state")] == ["active", "ended"]
    assert ledger(rebuilt(world, tmp_path, monkeypatch, [FIRST, left], bank_moves), asked=False) == before


@pytest.mark.parametrize("third", ["我：X1 票据从海港银行转走了。", "desk-bot：X1 票据在海港银行。"], ids=["gone", "back"])
def test_a_rebuild_finds_a_frozen_row_that_had_run_into_another_stint(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, third: str
) -> None:
    """主人冻结了“可能要放到东岸证券”（担保了），海港银行那一段当时就结束了；后来又说起海港银行的是另一行，也冻结了。新账本写账时东岸
    证券那一处还挡着，后来那一句和海港银行第一段并成了一行：导回以后各回各的行，编号、那一对冲突也和原来一样。"""
    packets = [FIRST, day_packet("2026-11-03", "我：X1 票据可能要放到东岸证券。"), day_packet("2026-11-05", third)]
    deliver(world, *packets[:2])
    write(world, bank_moves).close()
    freeze(world.settings, "prod", [row["relation_id"] for row in world.rows("SELECT relation_id FROM relations WHERE status = 'pending'")])
    deliver(world, packets[2])
    write(world, bank_moves).close()
    (last,) = world.rows("SELECT relation_id FROM relations WHERE frozen = 0 AND superseded_by IS NULL")
    freeze(world.settings, "prod", [last["relation_id"]])
    before = ledger(world, asked=False)
    assert len(before["relations"]) == 3
    assert ledger(rebuilt(world, tmp_path, monkeypatch, packets, bank_moves), asked=False) == before


def test_a_rebuild_that_reads_the_words_differently_keeps_the_frozen_one_as_it_was(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重建时重抽了，把冻结的那一句和后一句合成一处“已结束”：冻结的那一行照导出时的样子留着，证据还是它自己那一句，合出来的那一处等
    主人定。"""
    packet = day_packet("2026-11-01", "我：X1 票据在海港银行。", "desk-bot：X1 票据从海港银行转走了。")
    deliver(world, packet)
    write(world, lambda window: {**bank_moves(window), "relations": bank_moves(window)["relations"][:1]}).close()  # type: ignore[index]
    freeze(world.settings, "prod", [current(world)])
    (mine,) = [row["sentence_id"] for row in world.rows("SELECT sentence_id FROM relation_evidence")]
    fresh = rebuilt(world, tmp_path, monkeypatch, [packet], lambda window: {"entities": [NOTE, BANK], "facts": [], "relations": [
        relation(NOTE, "托管于", BANK, *((line.ref, line.text.rstrip("。")) for line in window.targets), state="已结束")]})
    (kept,) = fresh.rows("SELECT * FROM relations WHERE frozen = 1")
    assert (kept["state"], kept["status"]) == ("active", "verified")
    assert [row["sentence_id"] for row in fresh.rows("SELECT sentence_id FROM relation_evidence WHERE relation_id = ?", kept["relation_id"])] == [mine]
    assert {(row["state"], row["pending_reason"]) for row in fresh.rows("SELECT * FROM relations WHERE frozen = 0")} == {("ended", "frozen_conflict")}


# ---------- 随机造 ----------

WORDS = ("X1 票据在海港银行。", "X1 票据在海港银行。", "X1 票据从海港银行转走了。", "X1 票据从海港银行转走了。", "X1 票据在东岸证券。",
         "X1 票据从海港银行转到东岸证券了。", "小李负责越南那批。", "老周负责越南那批。")
WHO = ("我：", "我：", "desk-bot：", "desk-bot：[外部:邮件] ")
Stock = tuple[World, World, Path, list[Checked]]


@pytest.fixture
def stock(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stock:
    """编四十天的话，收好包、切好窗、抽好、核好，账还没写：(原来那一本, 重建的那一本, 刚收完包的账本, 窗口)。每个例子从里面挑几天写，
    两本都从刚收完包的那一本拷起，不用每回从收包做起。"""
    rng = random.Random(23)
    for number in range(40):
        day = (date(2026, 10, 1) + timedelta(days=number)).isoformat()
        world.drop("inbox/desk-bot", day_packet(day, *(rng.choice(WHO) + rng.choice(WORDS) for _ in range(rng.randint(1, 2)))))
    world.intake()
    items = checked_items(world, bank_moves)
    with closing(world.ledger()) as conn:
        LedgerWriter(conn, extracted_by="l3-v1 fake", embedding_model="fake-embedding")  # 登记规则
        with closing(sqlite3.connect(tmp_path / "base.db")) as base:
            conn.backup(base)
    fresh = rebuilt_world(tmp_path, monkeypatch)
    return world, fresh, tmp_path / "base.db", items


def start_over(world: World, base: Path) -> None:
    with closing(world.ledger()) as conn, closing(sqlite3.connect(base)) as source:
        source.backup(conn)


def put(world: World, items: list[Checked]) -> None:
    with closing(world.ledger()) as conn:
        writer = LedgerWriter(conn, extracted_by="l3-v1 fake", embedding_model="fake-embedding", register=False)
        for item in items:
            assert writer.write_window(item, {})


@settings(max_examples=settings().max_examples // 4, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(days=st.lists(st.integers(0, 39), min_size=2, max_size=5, unique=True).map(sorted), cut=st.integers(1, 4), which=st.integers(0, 9),
       choice=st.sampled_from((None, None, "frozen", "both")))
def test_rebuilding_any_story_gives_the_same_ledger(stock: Stock, days: list[int], cut: int, which: int, choice: str | None) -> None:
    """挑几天写账，写到一半冻结一条关系，写完（有的再定一条冲突）：导出、照时间整本重建、导回，和原来一列一列一样。"""
    old, new, base, items = stock
    chosen = [items[number] for number in days]
    start_over(old, base)
    put(old, chosen[:cut])
    ids = [row["relation_id"] for row in old.rows("SELECT relation_id FROM relations ORDER BY relation_id")]
    assume(ids)
    freeze(old.settings, "prod", [ids[which % len(ids)]])
    put(old, chosen[cut:])
    waiting = old.rows("SELECT review_id FROM review_queue WHERE kind = 'frozen_conflict' AND decided_at IS NULL ORDER BY review_id")
    if choice is not None and waiting:
        decide(old.settings, "prod", int(waiting[0]["review_id"]), choice)
    data = json.loads(json.dumps(export_decisions(old.settings, "prod")))
    start_over(new, base)
    put(new, chosen)
    import_decisions(new.settings, "prod", data)
    assert ledger(new, asked=False) == ledger(old, asked=False)
