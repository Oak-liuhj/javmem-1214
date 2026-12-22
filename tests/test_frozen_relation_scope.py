"""冻结的关系，可见范围也只收不放（INV-S-2，照 D340 冻结的事实那样）：出自的包少了分区、加了敏感标记，它跟着收窄；包放宽了不跟着宽。
谁该看得到照人算（scope_world.followed）。例子都是编的。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from helpers import World
from scope_world import NARROW, NOTHING, PAY, PEOPLE, WIDE, chat, followed, new_world, scope_of, take
from test_relations_write import bank_extract
from test_relcheck import BANK, ZHOU, relation
from test_write import write

from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, freeze, open_items
from javmem.application.governance.withdraw import export_records, withdraw
from javmem.application.query.tools import memory_search
from javmem.domain.extraction.window import Window
from javmem.domain.language import segment
from javmem.infrastructure.storage.ledger import open_ledger

DAY, OTHER_DAY = "2031-03-07", "2031-03-08"
BANK_LINE, NAMES_LINE = "X1 票据在海港银行。", "小周在海港银行上班。"


@pytest.fixture(scope="module", autouse=True)
def one_dictionary() -> Iterator[None]:
    segment.share_base(True)
    yield
    segment.share_base(False)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return new_world(tmp_path / "one", monkeypatch)


def extract(window: Window) -> dict[str, object]:
    """写着“X1 票据”的：X1 票据托管于海港银行（bank_extract）；“小周在海港银行上班”：小周任职于海港银行（别的包按名字查得到海港银行）。"""
    found = bank_extract(window)
    for line in window.targets:
        if NAMES_LINE.rstrip("。") in line.text:
            found = {"entities": [*found["entities"], BANK, ZHOU], "facts": [],  # type: ignore[misc]
                     "relations": [*found["relations"], relation(ZHOU, "任职于", BANK, (line.ref, NAMES_LINE.rstrip("。")))]}  # type: ignore[misc]
    return found


def put(world: World, *packets: str) -> None:
    if packets:
        take(world, *packets)
    write(world, extract).close()


def frozen_one(world: World) -> dict[str, object]:
    rows = [dict(row) for row in world.rows("SELECT * FROM relations WHERE frozen = 1")]
    assert len(rows) == 1, rows
    return rows[0]


def seen_by(world: World) -> set[str]:
    """查“海港银行”查得到冻结的那条关系的身份（真的 memory_search，一个一个身份查）。"""
    relation_id = frozen_one(world)["relation_id"]
    found = set()
    for one in PEOPLE:
        answer = memory_search({"query": "海港银行"}, settings=world.as_caller(one.name).settings)
        if any(item.get("id") == relation_id or item.get("relation_id") == relation_id for item in answer.get("items", [])):  # type: ignore[union-attr]
            found.add(one.name)
    return found


def frozen_bank(world: World) -> str:
    """业务、研究两个区里说 X1 票据在海港银行，主人冻结了；另一包（也是两个区）提过这两个名字，按名字查得到。"""
    put(world, chat(DAY, 1, WIDE, BANK_LINE), chat(OTHER_DAY, 1, WIDE, NAMES_LINE))
    (row,) = [dict(one) for one in world.rows("SELECT * FROM relations WHERE relation_type = '托管于'")]
    assert freeze(world.settings, "prod", [str(row["relation_id"])]) == [row["relation_id"]]
    return str(row["relation_id"])


@pytest.mark.parametrize("line", [BANK_LINE, NOTHING])
def test_a_frozen_relation_narrows_with_its_packet(world: World, line: str) -> None:
    """INV-S-2：包重发成只剩业务区、加了工资标记的一版（那句话还在、或者没了），冻结的那条关系跟着收窄：没有工资权限的查不到。"""
    frozen_bank(world)
    assert seen_by(world) == followed(WIDE)
    put(world, chat(DAY, 2, PAY, line))
    row = frozen_one(world)
    assert scope_of(row) == PAY
    assert seen_by(world) == followed(WIDE, PAY)
    assert len(world.rows("SELECT 1 FROM relations WHERE relation_type = '托管于'")) == 1  # 那句话还在的，挂回冻结的那一行，不另起一条


def test_a_frozen_relation_does_not_widen_again(world: World) -> None:
    """只收不放：收窄以后包又放宽了，冻结的那条不跟着宽（那句话也许正是放宽的那一版里删掉的）。"""
    frozen_bank(world)
    put(world, chat(DAY, 2, NARROW, NOTHING))
    put(world, chat(DAY, 3, WIDE, NOTHING))
    assert scope_of(frozen_one(world)) == NARROW
    assert seen_by(world) == followed(WIDE, NARROW, WIDE)


def test_a_rebuild_keeps_it_narrow(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """整本重建、导回决定：导出的还是宽的那一版的范围，导回来照新账本里的包收窄（那句话还在的挂回冻结的那一行）。"""
    frozen_bank(world)
    data, records = json.loads(json.dumps(export_decisions(world.settings, "prod"))), export_records(world.settings, "prod")
    again = new_world(tmp_path / "two", monkeypatch)
    withdraw(again.settings, "prod", records=records)
    put(again, chat(DAY, 2, PAY, BANK_LINE), chat(OTHER_DAY, 1, WIDE, NAMES_LINE))
    import_decisions(again.settings, "prod", data)
    assert scope_of(frozen_one(again)) == PAY
    assert seen_by(again) == followed(WIDE, PAY)
    assert len(again.rows("SELECT 1 FROM relations WHERE relation_type = '托管于'")) == 1


def test_a_hidden_one_narrows_and_comes_back_narrow(world: World) -> None:
    """那句话单条撤回了、冻结的关系藏着等主人定：包这时重发成窄的一版，它也跟着收；主人放回来，还是窄的。"""
    frozen_bank(world)
    withdraw(world.settings, "prod", sentences=[row[0] for row in world.rows(
        "SELECT e.sentence_id FROM relation_evidence AS e JOIN relations AS r USING (relation_id) WHERE r.relation_type = '托管于'")])
    assert frozen_one(world)["withdrawn_at"] is not None
    put(world, chat(DAY, 2, NARROW, NOTHING))
    assert scope_of(frozen_one(world)) == NARROW
    conn = open_ledger(world.settings.library("prod"))
    (item,) = [one for one in open_items(conn, world.settings) if one.kind == "evidence_withdrawn"]
    conn.close()
    decide(world.settings, "prod", item.review_id, "frozen")
    row = frozen_one(world)
    assert (scope_of(row), row["withdrawn_at"]) == (NARROW, None)
    assert seen_by(world) == followed(WIDE, NARROW)
