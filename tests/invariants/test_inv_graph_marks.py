"""隐式不变量（第六节“随机找反例的”那一张里归这边的一条）：投影读的每一列，改了都记一笔欠着。

规矩：主图是账本的投影。同步只重算“欠着的”（graph_dirty），欠着靠触发器记（graph/triggers.sql）。所以投影读到的账本里的
每一列，改了都得有触发器记一笔；漏了的那一列改了，图就一直是旧的，也不报（体检时一列一列对过，漏了 packets 的 partitions、
sensitive 两列，今天没有代码改它们）。

怎么证（不用随机，列是有限的）：
- 投影读了哪几列：拿真代码算一遍“该有的图”（graph.sync.expected_lines，javmem graph check 用的就是它），账本连接上挂
  SQLite 自己的 authorizer，读到的每一个“表.列”都记下来（不靠读代码猜）；
- 改了记不记欠着：照真代码装上触发器（graph.dirty.install_triggers），读到的每一列挑一行真改一下（一个保存点里改，改完
  撤回），看 graph_dirty 多没多一笔。改不了的（编号这类，外键、唯一挡着）列在 UNTESTABLE，说清为什么。
数据用 query_world 那个小世界拿真代码写出来的账本（事实、关系、别名、冻结、待确认都有）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from javmem.application.graph.sync import expected_lines
from javmem.infrastructure.graph.dirty import install_triggers
from javmem.infrastructure.storage.ledger import transaction

# 这里改不了的，和为什么。编号：代码不改编号（换编号是删了再加，删、加都有触发器）；改编号时触发器照样去记（记的那一行
# 找不到新编号对应的东西，graph_dirty 不许空，报错），不算没记。别的：外键、CHECK 挡着、小世界里没有能换成的值，或者没有那种行
UNTESTABLE = {
    "facts.fact_id": "编号", "relations.relation_id": "编号", "aliases.alias_id": "编号", "entities.entity_id": "编号",
    "fact_vectors.fact_id": "编号", "packets.packet_id": "编号", "packets.revision": "编号（包号加版本）",
    "evidence.revision": "跟着包的编号（外键）",
    "facts.superseded_by": "外键：小世界里没有别的能指的事实", "relations.org_entity_id": "外键：小世界里没有别的能指的实体",
    "relations.pause_condition": "CHECK：只有暂停的关系能写，小世界里没有暂停的",
    "review_queue.claims": "这个小世界没有开着的“实体有歧义”", "review_queue.decided_at": "同上一行",
    "review_queue.kind": "同上一行",
    "entity_redirects.old_id": "这个小世界没合并过", "entity_redirects.new_id": "同上一行",
}
KNOWN = {"packets.partitions", "packets.sensitive"}  # INV-G-1：体检记过，漏了的两列


@pytest.fixture(scope="module")
def ledger(query_world_ledger: Path) -> Path:
    return query_world_ledger


def open_copy(path: Path, tmp_path: Path) -> sqlite3.Connection:
    target = tmp_path / "copy.db"
    target.write_bytes(path.read_bytes())
    conn = sqlite3.connect(target, autocommit=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@pytest.fixture(scope="module")
def read_columns(ledger: Path, tmp_path_factory: pytest.TempPathFactory) -> set[str]:
    """算一遍“该有的图”，账本里读到的每一个表.列（主图自己的 graph_ 表、SQLite 内部的不算）。"""
    from datetime import timedelta, timezone

    conn = open_copy(ledger, tmp_path_factory.mktemp("read"))
    found: set[str] = set()

    def note(action: int, first: str | None, second: str | None, database: str | None, trigger: str | None) -> int:
        if action == sqlite3.SQLITE_READ and first and second and not first.startswith(("graph_", "sqlite_")):
            found.add(f"{first}.{second}")
        return sqlite3.SQLITE_OK

    conn.set_authorizer(note)
    lines = list(expected_lines(conn, tz=timezone(timedelta(hours=8))))
    conn.set_authorizer(None)
    conn.close()
    assert len(lines) > 10, "图是空的，这一回什么都没证"
    return found


def changed(value: object) -> list[object]:
    """把一格改成别的值的几种试法（照现在的值猜类型，第一种不行试下一种）。"""
    if value is None:
        return ["x", 1, "[]"]
    if isinstance(value, bool) or isinstance(value, int):
        return [value + 1, 1 - value if value in (0, 1) else 0]
    if isinstance(value, float):
        return [value + 1.0]
    if isinstance(value, bytes):
        return [value + b"\x00"]
    text = str(value)
    if text.startswith("["):
        try:
            items = json.loads(text)
        except ValueError:
            items = None
        if isinstance(items, list):
            return [json.dumps([*items, "inv-extra"]), json.dumps(items[:-1]) if items else "[\"inv\"]"]
    return [text + "~", "x", None]


# 投影只读这张表里的这几种行（读的那一句带着条件）：改别的行投影看不见，不用记欠着
ROWS_READ = {"review_queue": "kind = 'ambiguous_entity' AND decided_at IS NULL AND json_valid(claims)"}


def allowed(conn: sqlite3.Connection, table: str, column: str) -> list[str]:
    """建表那一句里这一列的 CHECK (列 IN ('a', 'b'…)) 写的几个值。"""
    import re

    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0] or ""
    found = re.search(rf"\b{re.escape(column)}\s+IN\s*\(([^)]*)\)", sql)
    return re.findall(r"'([^']*)'", found.group(1)) if found else []


def marks_after_change(conn: sqlite3.Connection, table: str, column: str) -> tuple[bool | None, str]:
    """挑一行（投影读得到的那种）把这一格改掉（保存点里，改完撤回）：graph_dirty 多了一笔回 True，没多回 False，改不了回 None。"""
    where = ROWS_READ.get(table, "1")
    rows = conn.execute(f'SELECT rowid, "{column}" FROM "{table}" WHERE {where} ORDER BY rowid LIMIT 5').fetchall()
    if not rows:
        return None, "这张表没有行"
    others = [row[0] for row in conn.execute(f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL LIMIT 20')]
    last = ""
    for rowid, value in rows:
        tries = [one for one in [*allowed(conn, table, column), *others] if one != value] + changed(value)
        for new in tries:
            conn.execute("SAVEPOINT inv")
            try:
                before = conn.execute("SELECT count(*), coalesce(sum(gen), 0) FROM graph_dirty").fetchone()
                conn.execute(f'UPDATE "{table}" SET "{column}" = ? WHERE rowid = ?', (new, rowid))
                after = conn.execute("SELECT count(*), coalesce(sum(gen), 0) FROM graph_dirty").fetchone()
                conn.execute("ROLLBACK TO inv")
                conn.execute("RELEASE inv")
                return tuple(after) != tuple(before), ""
            except sqlite3.DatabaseError as error:
                conn.execute("ROLLBACK TO inv")
                conn.execute("RELEASE inv")
                last = str(error)
    return None, last


@pytest.fixture(scope="module")
def unmarked(ledger: Path, read_columns: set[str], tmp_path_factory: pytest.TempPathFactory) -> tuple[set[str], dict[str, str]]:
    """读到的列里，改了不记欠着的；改不了的（为什么）。"""
    conn = open_copy(ledger, tmp_path_factory.mktemp("marks"))
    with transaction(conn):
        install_triggers(conn)
    conn.execute("UPDATE graph_state SET gen = 1 WHERE id = 1")
    conn.execute("DELETE FROM graph_dirty")
    missing: set[str] = set()
    untried: dict[str, str] = {}
    for name in sorted(read_columns):
        table, column = name.split(".", 1)
        marked, why = marks_after_change(conn, table, column)
        if marked is None:
            untried[name] = why
        elif not marked:
            missing.add(name)
    conn.close()
    return missing, untried


def test_projection_reads_columns_of_the_ledger(read_columns: set[str]) -> None:
    """投影读到的列里有事实、关系、别名、实体、包的（不然下面什么都没证）。"""
    tables = {name.split(".", 1)[0] for name in read_columns}
    assert {"facts", "relations", "aliases", "entities", "packets"} <= tables, sorted(tables)


def test_every_column_the_projection_reads_marks_the_graph_when_changed(unmarked: tuple[set[str], dict[str, str]]) -> None:
    """投影读到的每一列，改了都记一笔欠着（已知漏的两列在下面单钉）；改不了的只许是 UNTESTABLE 里那几列。"""
    missing, untried = unmarked
    assert not missing - KNOWN, sorted(missing - KNOWN)
    assert set(untried) <= set(UNTESTABLE), {name: why for name, why in untried.items() if name not in UNTESTABLE}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-G-1（体检记过，没修）：投影读 packets 的 partitions、sensitive 两列（照包的范围算别名的范围），"
                                       "触发器只盯包的 state、withdrawn_at、purged_at：这两列改了，图一直是旧的，也不报。今天没有代码改它们。"
                                       "见《隐式不变量-找到的反例》")
def test_packet_scope_columns_mark_the_graph(unmarked: tuple[set[str], dict[str, str]]) -> None:
    missing, _ = unmarked
    assert not missing & KNOWN, sorted(missing & KNOWN)
