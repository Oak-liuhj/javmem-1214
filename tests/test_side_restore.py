"""支线（javmem.application.comparison，额外那一份）碰到备份、恢复核对、主图的那几条（减肥块 6 从 test_backup.py、test_graph.py 搬过来，
一字不改；“恢复拷到一半停了也忘了图”主图那一半留在 test_backup.py）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from helpers import World
from test_backup import backup, export_latest, readonly_ledger, restore, stocked  # noqa: F401  stocked 是 fixture
from test_graph import connect_graph, rich_extract, run_sync
from test_write import write

from javmem.application.graph.sync import enable, export_lines
from javmem.infrastructure.graph import neo
from javmem.infrastructure.graph.config import GraphSettings
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError


def test_the_side_store_is_swept_and_forgets_the_checkup_db_after_restore(world: World, tmp_path: Path) -> None:
    """支线的库（side.db）：备份以后彻底删除的原文，恢复时照清单在本机删掉；恢复出来的支线库忘了正在用的体检库的标记，
    不然在它上面扫一遍会连上正在用的体检库，把备份以后跑出来的组当没主的删掉。"""
    from test_side import PACKET_ID as SIDE_PACKET
    from test_side import FakeGraph, _packet, _ran

    from javmem.application.comparison.store import SideStore

    _packet(world)
    with SideStore.open(world.data, "prod") as store:
        _ran(world, store, FakeGraph())
        store.set_meta("marker_id", "made-up-checkup-marker")
        assert store.groups()
    staging = tmp_path / "staging"
    assert backup(staging) == 0
    assert main(["withdraw", "--library", "prod", "--packet", SIDE_PACKET]) == 0
    assert main(["purge", "--library", "prod", "--packet", SIDE_PACKET, "--yes"]) == 0
    latest = export_latest(tmp_path)
    target = tmp_path / "restored"
    assert restore(staging, target, "--withdrawals", str(latest)) == 0
    side_db = target / "data" / "side" / "prod" / "side.db"
    conn = sqlite3.connect(f"{side_db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT count(*) FROM lines").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM meta WHERE key = 'marker_id'").fetchone()[0] == 0
    finally:
        conn.close()
    report = json.loads((target / "restore-check.json").read_text(encoding="utf-8"))
    assert report["detached"] and "side:prod" in report["detached"]


def test_a_restore_that_stops_while_copying_still_forgets_the_graphs(
    stocked: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_side import FakeGraph, _packet, _ran

    import javmem.application.operations.backup as backup_module
    from javmem.application.comparison.store import SideStore

    _packet(stocked)
    with SideStore.open(stocked.data, "prod") as store:
        _ran(stocked, store, FakeGraph())
        store.set_meta("marker_id", "made-up-checkup-marker")
    conn = open_ledger(stocked.settings.library("prod"))
    try:
        enable(conn, "made-up-marker")
    finally:
        conn.close()
    staging = tmp_path / "staging"
    assert backup(staging) == 0
    real = backup_module.shutil.copyfile

    def full(source: object, target: object, *args: object, **kwargs: object) -> object:
        if "vectors" in str(source):  # 账本、支线的库拷完了，拷向量缓存时盘满了
            raise OSError(28, "made-up: no space left on device")
        return real(source, target, *args, **kwargs)

    monkeypatch.setattr(backup_module.shutil, "copyfile", full)
    target = tmp_path / "restored"
    assert restore(staging, target) == 1
    monkeypatch.undo()
    conn = readonly_ledger(target / "data" / "ledger" / "prod.db")
    try:
        assert conn.execute("SELECT enabled, marker_id FROM graph_state WHERE id = 1").fetchone() == (0, None)
    finally:
        conn.close()
    side = sqlite3.connect(f"{(target / 'data' / 'side' / 'prod' / 'side.db').resolve().as_uri()}?mode=ro", uri=True)
    try:
        assert side.execute("SELECT count(*) FROM meta WHERE key = 'marker_id'").fetchone()[0] == 0
    finally:
        side.close()


def test_the_side_line_never_reaches_the_main_graph(world: World) -> None:
    from test_side import PACKET_ID, FakeGraph, _packet, _ran

    from javmem.application.comparison.store import SideStore

    _packet(world)
    side_graph = FakeGraph()
    with SideStore.open(world.data, "prod") as store:
        _ran(world, store, side_graph)
    assert side_graph.groups  # 支线跑完了这一包，体检库里有它那一组
    graph = connect_graph(world)
    write(world, rich_extract).close()
    run_sync(world, graph)
    text = "\n".join(export_lines(graph))
    labels, types = graph.labels_and_types()
    assert set(labels) <= neo.OUR_LABELS and set(types) <= neo.OUR_TYPES
    for group_id, episodes in side_graph.groups.items():
        assert group_id not in text and PACKET_ID not in text
        assert all(str(one["uuid"]) not in text for one in episodes)
    with pytest.raises(ConfigError, match="体检库"):
        GraphSettings.from_env({"JAVMEM_GRAPH_NEO4J_URI": "bolt://127.0.0.1:7690"})
