"""整本重建碰上点名共享（H3.1 和 H3.4 交叉，合 dev 79f7558 以后补的）：javmem rebuild 串的那几步，重建出来的共享对不对，
藏起来的还藏着、收回了的还收回着。共享的小包（来源 owner-share）在归档里，重建照现行的包收（只进原文层），共享清单跟着
冻结和决定的导出走，导回时照清单重写。

包、句子都是编的（和整本重建、备份的测试同一批话）；模型、向量都用假的，子进程照真的跑。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
import yaml
from helpers import ACCESS_YAML, SOURCES_YAML, World
from test_share_fact import share
from test_write import day_packet, deliver

from javmem.application.governance import share as sharing
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

P1 = "2026-11-01_2330_desk-bot"
PACKETS = [
    day_packet("2026-11-01", "我：越南那批订单 11-15 出货。", "我：老周 9 点到仓库。"),
    day_packet("2026-11-02", "我：老周 9 点到仓库。", "我：报价 12.5 美元。"),
]


@pytest.fixture
def world(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """标准的登记表加一个通用区、一条共享用的来源；身份加一个只看通用区的。"""
    sources = yaml.safe_load(SOURCES_YAML)
    sources["domains"] = [*sources["domains"], "general"]
    sources["sources"]["owner-share"] = {"note": "点名共享", "framework": "javmem", "env": "prod", "channel": "chat",
                                         "default_domain": ["general"], "may_carry": [], "share": True}
    access = yaml.safe_load(ACCESS_YAML)
    access["identities"]["general-bot"] = {"env": "prod", "partitions": ["general"], "sensitive": []}
    (tmp_path / "sources.yaml").write_text(yaml.safe_dump(sources, allow_unicode=True), encoding="utf-8")
    (tmp_path / "access.yaml").write_text(yaml.safe_dump(access, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(tmp_path / "sources.yaml"))
    monkeypatch.setenv("JAVMEM_ACCESS_FILE", str(tmp_path / "access.yaml"))
    found = World(data_dir.resolve(), Settings.from_env())
    deliver(found, *PACKETS)
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    return found


def rows(path: Path, sql: str, *params: object) -> list[tuple]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def p1_fact(world: World) -> str:
    """一条只靠 P1 撑着的事实（撤回 P1 它就没了，共享的那条跟着藏起来）。"""
    return world.rows(
        "SELECT f.fact_id FROM facts f WHERE f.withdrawn_at IS NULL AND EXISTS (SELECT 1 FROM evidence e"
        " WHERE e.fact_id = f.fact_id) AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.fact_id = f.fact_id"
        " AND e.packet_id <> ?) ORDER BY f.fact_id", P1)[0][0]


def rebuilt(world: World, tmp_path: Path) -> tuple[Path, dict]:
    snapshot = tmp_path / "snapshot"
    assert main(["backup", "--to", str(snapshot)]) == 0
    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    code = main(["rebuild", "--from", str(snapshot), "--to", str(target), "--fake", "--fake-embeddings",
                 "--json", str(report)])
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True, (code, found["problems"])
    return target / "ledger" / "prod.db", found


SHARE_COLUMNS = "share_id, kind, state, packet_id, item_id, origin_id, content"


def test_rebuild_carries_an_active_share(world: World, tmp_path: Path) -> None:
    report = share(world, p1_fact(world))
    before = world.rows(f"SELECT {SHARE_COLUMNS} FROM shares")
    assert [tuple(row) for row in before][0][2] == "active"
    ledger, found = rebuilt(world, tmp_path)
    assert rows(ledger, f"SELECT {SHARE_COLUMNS} FROM shares") == [tuple(row) for row in before]
    # 小包照样只进原文层，没送去抽
    assert rows(ledger, "SELECT extraction FROM packets WHERE packet_id = ?", report.packet_id) == [("skipped",)]
    assert rows(ledger, "SELECT count(*) FROM facts WHERE fact_id = ? AND withdrawn_at IS NULL", report.item_id) == [(1,)]
    assert found["libraries"]["prod"]["packets"] == 3  # 两个对话包加一个共享的小包


def test_rebuild_keeps_a_hidden_share_hidden(world: World, tmp_path: Path) -> None:
    share(world, p1_fact(world))
    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0  # 原条所在的包撤回：共享的那条先藏起来、问主人
    before = world.rows(f"SELECT {SHARE_COLUMNS} FROM shares")
    assert before[0]["state"] == "hidden"
    ledger, _ = rebuilt(world, tmp_path)
    assert rows(ledger, f"SELECT {SHARE_COLUMNS} FROM shares") == [tuple(row) for row in before]
    (review,) = rows(ledger, "SELECT claims, decided_at FROM review_queue WHERE kind = 'other'")
    assert json.loads(review[0])["reason"] == "share_origin_withdrawn" and review[1] is None


def test_rebuild_keeps_an_undone_share_undone(world: World, tmp_path: Path) -> None:
    report = share(world, p1_fact(world))
    sharing.undo_share(world.settings, "prod", 1)  # 收回就是撤回那个小包
    ledger, found = rebuilt(world, tmp_path)
    assert rows(ledger, "SELECT state FROM shares") == [("undone",)]
    assert rows(ledger, "SELECT count(*) FROM packets WHERE packet_id = ?", report.packet_id) == [(0,)]  # 撤回的不拷
    assert found["libraries"]["prod"]["withdrawn_skipped"] == 1
