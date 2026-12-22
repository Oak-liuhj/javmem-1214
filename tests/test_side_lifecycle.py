"""支线空库识别、未落盘记录、撤回与清除的联动回归。"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from helpers import World
from test_write import day_packet

SIDE_PACKET = "2031-04-02_2330_desk-bot"
# 支线的库怎么来的 → 算不算用过支线（审阅块 6 上一份中 1）：没有；敲过一句只看的 side status（空壳，只有 meta）；0 字节的；
# 只接过体检库（meta 里有 marker_id）；跑过、有一组；坏得读不了的、是个文件夹的（照停）
SIDE_FILES = {
    "none": False,
    "status": False,
    "zero": False,
    "marker": True,
    "group": True,
    "broken": True,
    "folder": True,
}


def side_db(world: World, kind: str) -> Path:
    """照 kind 造支线的库（side/prod/side.db）；none 不造。"""
    from javmem.application.comparison.store import SideStore
    from javmem.interfaces.commands.cli import main

    path = world.data / "side" / "prod" / "side.db"
    if kind == "status":
        assert main(["side", "status", "--library", "prod"]) == 0
        assert path.is_file()
    elif kind == "zero":
        path.parent.mkdir(parents=True)
        path.write_bytes(b"")
    elif kind == "broken":
        path.parent.mkdir(parents=True)
        path.write_bytes(b"made-up bytes 2031, not a database\n" * 40)
    elif kind == "folder":
        path.mkdir(parents=True)
    elif kind in ("marker", "group"):
        with SideStore.open(world.data, "prod") as store:
            if kind == "marker":
                store.set_meta("marker_id", "made-up-2031")
            else:
                store.conn.execute(
                    "INSERT INTO groups (group_id, packet_id, revision, partitions, sensitive, state, started_at)"
                    " VALUES ('made-up-group', '2031-04-01_2330_desk-bot', 1, '[]', '[]', 'done',"
                    " '2031-04-01T23:40:00+08:00')"
                )
                store.conn.commit()
    return path


def side_world(world: World, kind: str, witness: bool) -> None:
    """一个只有对话包的库，写过账；再造“用过支线”的两样：支线的库（照 kind）、第二证人的待确认一条。"""
    from test_write import deliver, ship_extract, write

    deliver(world, day_packet("2031-04-02", "我：越南那批订单 11-15 出货。", "desk-bot：记下了。"))
    write(world, ship_extract).close()
    side_db(world, kind)
    if witness:
        claims = {
            "key": "k-2031",
            "witness": "graphiti",
            "kind": "missing",
            "packet": SIDE_PACKET,
            "revision": 1,
            "relation": "说过",
            "main": {},
            "side": {},
        }
        conn = sqlite3.connect(world.settings.library("prod").db_path)
        with conn:
            conn.execute(
                "INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES (?, ?, ?, ?)",
                ("witness_mismatch", json.dumps(claims, ensure_ascii=False), "[]", "2031-04-03T09:00:00+08:00"),
            )
        conn.close()


def test_the_side_kind_and_folder_are_the_ones_the_side_line_uses() -> None:
    """主包不 import 支线，认“用过支线”的那两样自己写了一份（javmem.application.governance.withdraw.side_used）：和支线的要一模一样。"""
    from javmem.application.comparison.store import side_dir
    from javmem.application.comparison.witness import KIND
    from javmem.application.governance.withdraw import SIDE_KIND, side_half

    assert SIDE_KIND == KIND
    assert side_dir(Path("数据"), "prod") / "side.db" == Path("数据") / "side" / "prod" / "side.db"
    assert side_half() is not None


@pytest.mark.parametrize("kind", [kind for kind in SIDE_FILES if kind != "none"])
def test_an_empty_side_db_is_a_shell(world: World, kind: str) -> None:
    """支线的库算不算用过（javmem.application.governance.withdraw.side_empty）：刚建好、什么都没跑过的，0 字节的是空壳。"""
    from javmem.application.governance.withdraw import side_empty

    assert side_empty(side_db(world, kind)) is not SIDE_FILES[kind]


def test_a_fresh_side_db_holds_just_the_two_meta_rows_the_main_package_knows(world: World) -> None:
    """空壳照 meta 里正好这两行认（SIDE_SHELL_META）：支线刚建库时写的哪天变了，这里红，主包跟着改。"""
    from javmem.application.comparison.store import SideStore
    from javmem.application.governance.withdraw import SIDE_SHELL_META

    with SideStore.open(world.data, "prod") as store:
        assert {row[0] for row in store.conn.execute("SELECT key FROM meta")} == SIDE_SHELL_META


def test_a_side_db_that_only_looks_empty_is_not_a_shell(world: World, tmp_path: Path) -> None:
    """样子像空壳、其实用过（或者说不清）的，都当用过，撤回、彻底删除照停（审阅打分那一份低 2）：东西在没拷来的 -wal 里，主文件只剩第一页；
    主文件 0 字节、-wal 里还有东西（一打开 SQLite 会删掉它，所以不许动它）；旁边有没收尾的 -journal；meta 里多一行、少一行、
    换了名字；软链接过来的，-wal 在真文件旁边。旁边只有空的 -wal 的 0 字节文件，还是空壳。"""
    from javmem.application.comparison.store import SideStore
    from javmem.application.governance.withdraw import side_empty

    def copy(name: str) -> Path:
        path = tmp_path / name / "side.db"
        path.parent.mkdir()
        return path

    with SideStore.open(world.data, "prod") as store:
        store.conn.execute(
            "INSERT INTO blocked (at, host, layer) VALUES ('2031-04-01T23:40:00+08:00', '192.0.2.1', '主图')"
        )
        store.conn.commit()
        path = world.data / "side" / "prod" / "side.db"
        first_page = copy("first-page")
        shutil.copyfile(path, first_page)
        assert path.with_name("side.db-wal").stat().st_size > 0
        zero = copy("zero")
        zero.write_bytes(b"")
        shutil.copyfile(path.with_name("side.db-wal"), zero.with_name("side.db-wal"))
        try:
            link = copy("link")
            link.symlink_to(path)
        except OSError:  # 这台建不了软链接（Windows 没开发者模式）
            link = None
        else:
            assert not side_empty(link)
    assert not side_empty(first_page)
    wal = zero.with_name("side.db-wal")
    size = wal.stat().st_size
    assert not side_empty(zero) and wal.stat().st_size == size
    wal.write_bytes(b"")
    assert side_empty(zero)

    for name, keys in (
        ("more", ["schema", "library", "marker"]),
        ("less", ["schema"]),
        ("renamed", ["schema", "name"]),
        ("journal", ["schema", "library"]),
        ("shell", ["schema", "library"]),
    ):
        made = copy(name)
        conn = sqlite3.connect(made)
        with conn:
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("CREATE TABLE groups (group_id TEXT PRIMARY KEY)")
            conn.executemany("INSERT INTO meta VALUES (?, '1')", [(key,) for key in keys])
        conn.close()
        if name == "journal":
            made.with_name("side.db-journal").write_bytes(b"made-up journal 2031")
        assert side_empty(made) is (name == "shell"), name


def test_a_side_db_with_rows_only_in_its_wal_is_not_a_shell(world: World, tmp_path: Path) -> None:
    """支线正在跑、东西还在 -wal 里没收尾的，照样看得见；side.db 是个文件夹的，当用过。"""
    from javmem.application.comparison.store import SideStore
    from javmem.application.governance.withdraw import side_empty

    with SideStore.open(world.data, "prod") as store:
        store.conn.execute(
            "INSERT INTO blocked (at, host, layer) VALUES ('2031-04-01T23:40:00+08:00', '192.0.2.1', '主图')"
        )
        store.conn.commit()
        path = world.data / "side" / "prod" / "side.db"
        assert path.with_name("side.db-wal").stat().st_size > 0
        assert not side_empty(path)
    (tmp_path / "side.db").mkdir()
    assert not side_empty(tmp_path / "side.db")


@pytest.mark.parametrize(
    ("kind", "witness"),
    [
        ("none", False),
        ("status", False),
        ("zero", False),
        ("marker", False),
        ("broken", False),
        ("none", True),
        ("status", True),
    ],
)
def test_withdraw_and_purge_sweep_the_side_line_as_before_with_layered_install(
    world: World, kind: str, witness: bool
) -> None:
    """单包安装：用没用过支线都照常撤回、彻底删除，做完以后照旧扫一遍支线（第二证人的待确认按账本的现状删；有组的在 test_side_hook）。"""
    from javmem.interfaces.commands.cli import main

    side_world(world, kind, witness)
    assert main(["withdraw", "--library", "prod", "--packet", SIDE_PACKET]) == 0
    assert main(["purge", "--library", "prod", "--packet", SIDE_PACKET, "--yes"]) == 0
    assert world.rows("SELECT count(*) AS n FROM review_queue WHERE kind = 'witness_mismatch'")[0]["n"] == 0
