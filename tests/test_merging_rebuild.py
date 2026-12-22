"""合并记录先写好、再整本重建（H3.23）：账从头就是照这几条写的，补生效那一步只记下来、补上跳转，不重写窗口。以前照样重写：重写时看得见后来
才学会的叫法，把不相干的也带到别的名下，整本重建还停在那一步。只有一半是照这几条写的，照旧重写。名字和句子都是编的，从头写的。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from helpers import World
from spotter import SpotModel, extract_into_store
from test_merging import STANDARD, TYPO, ledger_view
from test_write import day_packet

from javmem.domain.extraction.merge import entity_id_of, name_key
from javmem.domain.language import lexicon as lex
from javmem.interfaces.commands.cli import main

TABLE = [
    ("柏廷舟", [("柏廷舟", "人", "柏廷舟")]),
    ("柏庭舟", [("柏庭舟", "人", "柏庭舟")]),
    ("松灯 7 号", [("松灯 7 号", "资产", "这盏灯")]),
    ("这盏灯", [("这盏灯", "资产", "这盏灯")]),
]
# 头一天说的“这盏灯”是另一盏；第二天“松灯 7 号”才有了“这盏灯”这个叫法：头一天那个窗口再写一遍，就会对到松灯 7 号上
DAYS = [
    ("2026-09-01", "我：柏廷舟把灯送修了。", "我：这盏灯报价 300。"),
    ("2026-09-02", "我：松灯 7 号就是这盏灯。"),
    ("2026-09-03", "我：柏庭舟下周回来。"),
]
LAMP, PINE = entity_id_of("资产", name_key("这盏灯")), entity_id_of("资产", name_key("松灯 7 号"))
RECORD = {"id": "M0001", "kind": "merge", "at": "2026-12-01T09:00:00+08:00", "by": "owner", "note": "先点好的", "type": "人", "standard": "柏庭舟",
          "names": ["柏廷舟"], "where": ["investment"], "from_types": [], "old_ids": [TYPO], "new_id": STANDARD, "proposal": "P00000001"}


@pytest.fixture
def lexicon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text("format: javmem-lexicon/2\ndefault_where: [investment]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    return path


def deliver(world: World, *days: tuple[str, ...]) -> None:
    for day, *lines in days:
        world.drop("inbox/desk-bot", day_packet(day, *lines, domain="[investment]"))
    world.intake()
    extract_into_store(world, SpotModel(TABLE))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0


def subjects(path: Path) -> dict[str, str]:
    """每条事实记在谁名下。"""
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return dict(conn.execute("SELECT content, subject_entity_id FROM facts ORDER BY content").fetchall())
    finally:
        conn.close()


MERGED = {"柏廷舟把灯送修了": STANDARD, "这盏灯报价 300": LAMP, "松灯 7 号就是这盏灯": PINE, "柏庭舟下周回来": STANDARD}


def test_sync_only_records_what_the_ledger_was_written_with_from_the_start(
    world: World, lexicon: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lex.append_record(lexicon, RECORD)
    deliver(world, *DAYS)
    before = ledger_view(world)
    assert subjects(world.settings.library("prod").db_path) == MERGED and before["entity_redirects"] == []
    capsys.readouterr()
    assert main(["entities", "--library", "prod", "--sync"]) == 0
    out = capsys.readouterr().out
    assert "从头就是照这几条写的" in out and "事实 2 条挂到新编号上" in out
    after = ledger_view(world)
    assert [tuple(row) for row in world.rows("SELECT old_id, new_id, merge_id FROM entity_redirects")] == [(TYPO, STANDARD, "M0001")]
    assert {**after, "entity_redirects": []} == before  # 这盏灯还是那一盏，别的一个字没动
    assert [tuple(row) for row in world.rows("SELECT merge_id, undone_at FROM entity_merges")] == [("M0001", None)]
    assert main(["entities", "--library", "prod", "--sync"]) == 0  # 再跑一次什么都不做
    assert "没有要生效的合并记录" in capsys.readouterr().out


def test_a_rebuild_with_the_records_ready_finishes_in_one_go(world: World, lexicon: Path, tmp_path: Path) -> None:
    """老账没合并；记录写在另一份别名表旁边，拿它整本重建：一趟建完，合好了，不相干的没动。"""
    deliver(world, *DAYS)
    ledger = world.settings.library("prod").db_path
    assert subjects(ledger) == {**MERGED, "柏廷舟把灯送修了": TYPO}
    staging, target, report = tmp_path / "snapshot", tmp_path / "rebuilt", tmp_path / "report.json"
    assert main(["backup", "--to", str(staging)]) == 0
    lex.append_record(lexicon, RECORD)
    assert main(["rebuild", "--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)]) == 0
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True and found["problems"] == []
    built = target / "ledger" / "prod.db"
    assert subjects(built) == MERGED
    conn = sqlite3.connect(f"{built.resolve().as_uri()}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT old_id, new_id, merge_id FROM entity_redirects").fetchall() == [(TYPO, STANDARD, "M0001")]
    finally:
        conn.close()


def test_sync_still_rewrites_when_part_of_the_ledger_was_written_without_the_record(world: World, lexicon: Path) -> None:
    """记录是后来才写的，又照新的写过一回：最后一次写账用的就是现在这份，可头一天的还在旧名下，照旧要重写。"""
    deliver(world, DAYS[0])
    lex.append_record(lexicon, RECORD)
    deliver(world, DAYS[2])
    assert subjects(world.settings.library("prod").db_path)["柏廷舟把灯送修了"] == TYPO
    assert main(["entities", "--library", "prod", "--sync"]) == 0
    assert subjects(world.settings.library("prod").db_path) == {
        "柏廷舟把灯送修了": STANDARD, "这盏灯报价 300": LAMP, "柏庭舟下周回来": STANDARD}
    assert [tuple(row) for row in world.rows("SELECT old_id, new_id FROM entity_redirects")] == [(TYPO, STANDARD)]


def test_windows_written_before_the_alias_table_was_put_on_record_are_still_rewritten(world: World, lexicon: Path) -> None:
    """头一天是 J3.6 以前的代码写的：那时候写账不登记用的是哪一份别名表，只登记 l5-v7。后来照现在这份接着写，登记过的别名表只有它，可头一天的还
    在旧名下，照旧要重写。"""
    deliver(world, DAYS[0])
    with closing(world.ledger()) as conn:
        conn.execute("DELETE FROM rules WHERE rule_id = 'L5-lexicon'")
        conn.execute("UPDATE rules SET version = 'l5-v7' WHERE layer = 'L5'")
    lex.append_record(lexicon, RECORD)
    deliver(world, DAYS[2])
    assert main(["entities", "--library", "prod", "--sync"]) == 0
    assert subjects(world.settings.library("prod").db_path) == {
        "柏廷舟把灯送修了": STANDARD, "这盏灯报价 300": LAMP, "柏庭舟下周回来": STANDARD}
