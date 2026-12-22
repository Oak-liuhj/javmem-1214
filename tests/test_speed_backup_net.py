"""提速的网（H3.23 第四段，报告“提速-做法”）：备份锁着库的那一段，往后要是改快了（报告说先不改），备份出来的也得跟数据目录
一模一样。随机改数据目录：加文件、删文件、改内容（连大小、改动时刻都摆回原样的那种）、设只读、往账本里写几行（还在 -wal
里、没并回库里的）；每改几下备份一回，一个例子里暂存一直用同一个（跟每晚一样是“再来一回”）。每回都核：

- 暂存里不多不少：数据目录里的库、别的文件都在，锁、SQLite 自己的辅助文件不在，数据目录里没了的暂存里也没了；
- 每个库每张表一行一行一样，账本版本一样；别的文件一个字节都不差；
- 清单里记的指纹、只读跟暂存里实际的对得上。

名字、字都是编的。
"""

from __future__ import annotations

import hashlib
import itertools
import os
import shutil
import sqlite3
import stat
from dataclasses import replace
from pathlib import Path

from helpers import World
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from test_backup import PACKETS, extract_and_write, manifest_of
from test_write import deliver

from javmem.application.operations.backup import STATUS_FILE, _is_lock, _sidecar_of, backup, is_sqlite, walk

FOLDERS = ("archive/zz-net", "logs/zz-net", "archive/zz-net/深一层")
NAMES = ("a.txt", "b.log", "c 有空格.md", "d", "e.json")

ops = st.lists(
    st.one_of(
        st.tuples(st.just("add"), st.sampled_from(FOLDERS), st.sampled_from(NAMES), st.binary(min_size=0, max_size=3000)),
        st.tuples(st.just("same_size"), st.integers(0, 10_000), st.integers(0, 255)),
        st.tuples(st.just("delete"), st.integers(0, 10_000)),
        st.tuples(st.just("readonly"), st.integers(0, 10_000)),
        st.tuples(st.just("ledger"), st.integers(1, 20)),
        st.tuples(st.just("backup")),
    ),
    min_size=1,
    max_size=8,
)


OPEN: list[sqlite3.Connection] = []


def ours(world: World) -> list[Path]:
    """测试自己放的文件（只动它们，世界本来的包、账本不碰）。"""
    return sorted(path for folder in ("archive/zz-net", "logs/zz-net") for path in (world.data / folder).rglob("*") if path.is_file())


def apply(world: World, op: tuple) -> None:
    kind = op[0]
    mine = ours(world)
    if kind == "add":
        path = world.data / op[1] / op[2]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        path.write_bytes(op[3])
    elif kind == "same_size" and mine:
        path = mine[op[1] % len(mine)]
        data = path.read_bytes()
        if data:
            info = path.stat()
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            index = op[2] % len(data)
            path.write_bytes(data[:index] + bytes([data[index] ^ 0xFF]) + data[index + 1:])
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))  # 大小、改动时刻都跟原来一样，只有内容变了
            os.chmod(path, info.st_mode)
    elif kind == "delete" and mine:
        path = mine[op[1] % len(mine)]
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        path.unlink()
    elif kind == "readonly" and mine:
        path = mine[op[1] % len(mine)]
        os.chmod(path, stat.S_IREAD)
    elif kind == "ledger":
        # 连接一直开着到这个例子完（OPEN）：最后一个连接关上时 SQLite 会把 -wal 并回库里，开着它，写的几行就一直只在 -wal 里
        conn = sqlite3.connect(world.data / "ledger" / "prod.db")
        OPEN.append(conn)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("CREATE TABLE IF NOT EXISTS zz_net (n INTEGER PRIMARY KEY, t TEXT, b BLOB)")
        conn.executemany("INSERT INTO zz_net (t, b) VALUES (?, ?)", [(f"编的第 {i} 行", os.urandom(i % 7)) for i in range(op[1])])
        conn.commit()


def rows_of(path: Path) -> tuple[int, dict[str, list[tuple]]]:
    """库的样子：账本版本、每张表（虚表不算，它底下的几张照算）按 rowid 排的每一行。只读打开，-wal 里提交了的也读得到。"""
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                                                " AND coalesce(sql, '') NOT LIKE 'CREATE VIRTUAL TABLE%' ORDER BY name")]
        tables = {}
        for name in names:
            try:
                tables[name] = conn.execute(f'SELECT * FROM "{name}" ORDER BY rowid').fetchall()
            except sqlite3.OperationalError:  # WITHOUT ROWID 的表
                tables[name] = sorted(conn.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr)
        return conn.execute("PRAGMA user_version").fetchone()[0], tables
    finally:
        conn.close()


AFTER = f"logs/{STATUS_FILE}"  # 备份自己最后才记的那一笔（这一回成没成）：下一回才进暂存


def check(world: World, staging: Path) -> None:
    data, staged = world.data, staging / "data"
    _, files = walk(data)
    files = [relative for relative in files if relative != AFTER]
    sqlite_files = {relative for relative in files if is_sqlite(data / relative)}
    plain = {relative for relative in files if relative not in sqlite_files and not _is_lock(relative.rsplit("/", 1)[-1])
             and not _sidecar_of(relative, sqlite_files)}
    _, staged_files = walk(staged)
    assert set(staged_files) - {AFTER} == sqlite_files | plain
    for relative in plain:
        assert (staged / relative).read_bytes() == (data / relative).read_bytes(), relative
    for relative in sqlite_files:
        assert rows_of(staged / relative) == rows_of(data / relative), relative
    listed = manifest_of(staging)["files"]
    entries = {name: entry for name, entry in listed.items() if name.startswith("data/") and name != f"data/{AFTER}"}
    assert set(entries) == {f"data/{relative}" for relative in sqlite_files | plain}
    s = world.settings
    for name, source in (("JAVMEM_ACCESS_FILE", s.access_file), ("JAVMEM_SOURCES_FILE", s.sources_file)):
        copied = staging / "config" / name / source.name  # type: ignore[union-attr]
        assert copied.read_bytes() == source.read_bytes()  # type: ignore[union-attr]
        assert listed[f"config/{name}/{source.name}"]["sha256"] == hashlib.sha256(copied.read_bytes()).hexdigest()  # type: ignore[union-attr]
    for relative in plain | sqlite_files:
        entry = entries[f"data/{relative}"]
        assert entry["sha256"] == hashlib.sha256((staged / relative).read_bytes()).hexdigest(), relative
        if relative in plain:
            assert bool(entry.get("readonly")) == (not (data / relative).stat().st_mode & stat.S_IWRITE), relative


_EXAMPLE = itertools.count()


# 一定要走到的几种：备过一回以后再改（大小、改动时刻都摆回原样）；写的几行还在 -wal 里就备
@settings(max_examples=max(20, settings.default.max_examples // 5), suppress_health_check=[HealthCheck.function_scoped_fixture])
@example(steps=[("add", FOLDERS[0], NAMES[0], b"abcdef"), ("backup",), ("same_size", 0, 2), ("backup",), ("same_size", 0, 2)])
@example(steps=[("add", FOLDERS[1], NAMES[1], b"x" * 300), ("readonly", 0), ("backup",), ("same_size", 0, 7)])
@example(steps=[("ledger", 5), ("backup",), ("ledger", 3)])
@example(steps=[("add", FOLDERS[2], NAMES[2], b"123"), ("backup",), ("delete", 0)])
@given(steps=ops)
def test_after_any_changes_the_backup_is_the_data_dir(world: World, tmp_path: Path, steps: list[tuple]) -> None:
    """每个例子从同一份备好的数据目录拷一份起（两包、抽过、写过账），改几下备几回，暂存接着用；最后再备一回再核。"""
    template = tmp_path / "template"
    if not template.exists():
        deliver(world, *PACKETS)
        extract_and_write()
        shutil.copytree(world.data, template)
    root = tmp_path / f"e{next(_EXAMPLE)}"
    shutil.copytree(template, root / "data")
    here = World((root / "data").resolve(), replace(world.settings, data_dir=(root / "data").resolve()))
    staging = root / "staging"
    staging.mkdir()
    try:
        for step in [*steps, ("backup",)]:
            if step[0] == "backup":
                report = backup(here.settings, staging, wait=5)
                assert report.ok, report.problems
                check(here, staging)
            else:
                apply(here, step)
    finally:
        while OPEN:
            OPEN.pop().close()
