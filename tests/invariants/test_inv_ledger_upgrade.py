"""隐式不变量第 1 块：账本升版（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩（ledger/__init__.py 的说明、docs/development.md 讲迁移的那一段）：
- 从哪一版升上来，表、索引、触发器都和新建的一样；老数据不丢、不改，靠老数据算出来的（原文的统一写法、比引用的指纹、
  全文索引）和新写的一样；后加的列，老行要么补对、要么留空（读的地方得认空的），留空的写在 LEFT_EMPTY 里，多一样都红。
- 断在升版的哪一句，这一版整个撤销：版本号不动，表和数据跟升以前一模一样，外键的开关开回来；再照常升，和没断过一样。
  进程在半截当场死了也一样（深的那一档在子进程里真死一回）。
- 账本比代码新，代码不碰它：哪一版的代码对哪一版的账本都试，新的一律拒、一个字不动；老的升到代码那一版为止。
- 发出去的迁移文件一个字不再改（钉指纹）；新加的要钉上。

怎么证：跑真的升版程序（migrate 只给前 v 个迁移文件，就造出第 v 版的账本）。数据用 query_world 那个小世界拿真代码写出来的
最新账本，照每一版有的表、有的列投到那一版上（那一版放不下的行跳过），再升。31 个迁移一共 184 句，每句后面断一回
（加上“整个文件跑完、Python 那一步之前”，一共 215 处），平时每处都核“撤销得一字不差”，深的那一档每处再接着升完、和没断
过的比，另外在子进程里每个迁移断两处、让进程当场死。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest
from inv_scope import FULL

from javmem.infrastructure.storage.ledger import (
    LedgerError,
    Migration,
    connect,
    load_migrations,
    migrate,
    schema_version,
    transaction,
)

MIGRATIONS = load_migrations()
LATEST = len(MIGRATIONS)
BREAK = "SELECT * FROM inv_no_such_table;"  # 塞在第 k 句后面、一定会报错的一句

# 发出去的迁移文件的指纹（sha256，文件原样的字节）。改了一个就是“两本都说自己是第 N 版，表不一样”；新加的照样钉上。
PINNED = {
    "0001_ledger.sql": "662a5c8d0914e2e246d1f15aecdcd1218f928f0ed6bd79ac1f36b4d8ad1bf13e",
    "0002_intake.sql": "87f5fc89a2baa22f2e96147f4b4f7eaa3c327331189b6d870ba0557e0d426f5f",
    "0003_withdrawn_sentences.sql": "de6570caeaf87f5aafaebf649c5f50d3ef60713a922deb6f0f0a5acbf742b523",
    "0004_l5_l6_vectors.sql": "28dd2b568dd28913a2af04235662b531de84076a166fff73ec04c0a6a8153ee4",
    "0005_withdrawal.sql": "68482e6b17b4359de0f6a0e54b0e734d6cf9f2670eaebe4812b085252a04ad46",
    "0006_review.sql": "39a502b6fd9c74120a31a22a1555249fadeadb4b671df5acd12be78fb37a9f8f",
    "0007_provenance.sql": "f2c6a70bcbf1ff17eac326708bb28ae03e226b6990df75bebc305f92550ce8bc",
    "0008_withdrawal_records.sql": "8562215f38ea640cd32e3902dad339e4162265f9d18ba71fa7679071fb17f461",
    "0009_withdrawn_texts.sql": "038aeaf738fc5c525b85c4aa721b7d2f78542bab4a31ce8d2c04a0af0b903570",
    "0010_raw_norm.sql": "246734293ba0cbc34f0a986e4368acaaa9fb1988de7c9779e1112927ad9afe91",
    "0011_withdrawn_mail.sql": "4c9149ec72713986721dbf38cc57b4157096d18b5fd97f8738bbd4a982bba6ba",
    "0012_quote_copies.sql": "82ee121db0018f0d2bf8349e1f6e5f927fb2ec3a1f59057e96e844a2ceb92790",
    "0013_purged_quotes.sql": "5dbf69de312a85275b522c4df541dc300e08052bf76e88bc770b3ba463d2f37c",
    "0014_bot_entities.sql": "c285cb3de26e43e13cc6bd9ce9baaed08a205d6accbec1b425fef6fb548bf6f8",
    "0015_merge_judgments.sql": "f04ceb832c9bc627b4f146623f5526e01c9f00ccdfa106913111d8fcc49bcedc",
    "0016_entity_merges.sql": "655a8d53524f93ce49b3c46e999fd7a3c136ee4c3be0365a07075fe43bbe0cd5",
    "0017_quote_roles.sql": "654ce88afdf6d7b65b8c49c91010baf8f5fee091e8cee4896ad31df38d8e4158",
    "0018_withdrawn_indexes.sql": "1ae6277a4dc10956be38e4856e7a4e0ec05edbb3efa44e20d4ff9bfebf0dacef",
    "0019_vector_checks.sql": "48c9b7ad640e46ad889e573a5986cde76bbdd2a635d8745b3736df51058d6af4",
    "0020_relations.sql": "9161fd71313a7e4dfd451530f073c7a7ec44ca3e5116765b679ca9edc97c6759",
    "0021_write_runs.sql": "77e525d88439fdca009f095140d18f83e8b7162549241be8093531f177da212f",
    "0022_relation_identity.sql": "fffd29a1c7f50678859e92e9496ae05840a9301ef79805c5d831c2b2f2c9135b",
    "0023_relation_extras.sql": "3d9b864f9fe0f8460f600f422076a4797fcd92fb239e5418b9c233cb1ee82f66",
    "0024_extraction_note.sql": "0e274ef304f57cee7d47cd16958b80c2325e10be998110389ac5de7c30157e18",
    "0025_corrections.sql": "9c73f970b3d19ad4853cfe1e48b9484f2323b5046b694324a273cff7f447bf44",
    "0026_graph_sync.sql": "39e73b1edcb7afe3b163bb581b2d443c4f94b4a744b75c7b94aa3b1e305ed64e",
    "0027_precheck.sql": "7cdb182611cf9f4235d8549bf9298cd259e7699ed06ae8caf709bac72081eb87",
    "0028_raw_norm_tail.sql": "6c5fc8fc9b1fb1d5d721b58b40d2446cdee95237dd867d962ca10c9fd1993402",
    "0029_queued_at.sql": "4d91eed9edbd0bd635f262bd857ab7c672df0a8f88eff6666fbadb4ee6dc24b3",
    "0030_shares.sql": "c0e6328d209b90ca90c779daee9212e8cf15393c850c03354174494fb4daa0ee",
    "0031_outward.sql": "e44b31274525947bc88fdca0d2640b0b6c3d7251caf17701121485dea2dde7d0",
}

# 升上来以后，老行留空（或者照列的默认值）、新写的会有值的列：读的地方都得认空的（体检报告第六节、写账上笔记）。
# 键是“表.列”，值是这一列是第几版加的。实际不一样的列不在这里、或者这里写了实际却一样，测试都红：单子跟着代码走。
# 12-15 量的：20 列，老值一个没变。读的地方认不认空的这里没核（《隐式不变量-找到的反例》INV-1-2 记着）。
LEFT_EMPTY: dict[str, int] = {
    "aliases.alias_key": 4, "entities.name_key": 4, "evidence.window_id": 4, "quarantine.window_id": 4,
    "facts.merge_key": 4, "facts.group_key": 4, "facts.as_of": 4, "facts.as_of_epoch": 4, "facts.extracted_by": 4,
    "facts.rule_version": 4, "facts.notes": 4,  # notes 照默认的 []
    "facts.stated": 7,  # 照默认的 0
    "evidence.sentence_hash": 8,
    "rules.decided_by": 20,
    "relation_claims.identity_key": 22, "relations.identity_key": 22,
    "fact_claims.soft_sentence": 23,
    "review_queue.code": 25,
    "facts.judged_by": 27,
    "packets.queued_at": 29,
}


def statements(sql: str) -> list[str]:
    """一个迁移文件切成一句一句（照 SQLite 自己认的“一句完了没有”，触发器里的分号不切）。只有注释的不算一句。"""
    found: list[str] = []
    gathered = ""
    for piece in sql.split(";"):
        gathered += piece + ";"
        if sqlite3.complete_statement(gathered):
            if re.sub(r"--[^\n]*", "", gathered).strip(" \n\r\t;"):
                found.append(gathered)
            gathered = ""
    assert not re.sub(r"--[^\n]*", "", gathered).strip(" \n\r\t;"), "迁移文件末尾有半句"
    return found


def cut(migration: Migration, after: int) -> Migration:
    """第 after 句以后塞一句会报错的（after 等于句数：整个文件跑完、Python 那一步和改版本号之前）。"""
    return Migration(migration.version, migration.name, "".join(statements(migration.sql)[:after]) + "\n" + BREAK)


def schema(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    """表、索引、触发器、视图（含全文索引自己的表），连建它的那一句；加上版本号。"""
    rows = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")
    return [*map(tuple, rows), ("user_version", schema_version(conn))]


def tables(conn: sqlite3.Connection, *, plain: bool = False) -> list[str]:
    """库里的表。plain：不算全文索引（虚表和它的影子表）。"""
    rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    virtual = {name for name, sql in rows if sql and sql.upper().startswith("CREATE VIRTUAL TABLE")}
    if not plain:
        return [name for name, _ in rows if name not in virtual]
    return [name for name, _ in rows if name not in virtual and not any(name.startswith(f"{one}_") for one in virtual)]


def columns(conn: sqlite3.Connection, table: str, schema_name: str = "main") -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA "{schema_name}".table_info("{table}")')]


def dump(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """每张表（含全文索引的影子表）的每一行，排好。"""
    return {table: sorted((tuple(row) for row in conn.execute(f'SELECT * FROM "{table}"')), key=repr) for table in tables(conn)}


def keyed(conn: sqlite3.Connection, table: str) -> dict[object, dict[str, object]]:
    """一张表照行号（rowid）排开的每一行：列 → 值。投数据时照原样带着编号，两边的行号对得上。"""
    names = columns(conn, table)
    return {row[0]: dict(zip(names, row[1:])) for row in conn.execute(f'SELECT rowid, * FROM "{table}"')}


def open_at(path: Path, version: int) -> sqlite3.Connection:
    """用真的升版程序造（或者接着升）一本第 version 版的账本。"""
    conn = connect(path)
    migrate(conn, MIGRATIONS[:version])
    return conn


@cache
def fresh_schema() -> list[tuple[object, ...]]:
    """新建的账本照真的 connect 那样开（自己管事务、开外键），一口气升到最新。"""
    conn = sqlite3.connect(":memory:", autocommit=True)
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn, MIGRATIONS)
    return schema(conn)


# ---------- 数据：真代码写的最新账本，投到每一版上 ----------

@pytest.fixture(scope="module")
def source(query_world_ledger: Path) -> Path:
    """query_world 的小世界（真收件、假 L3、L4、写账，冻结、关系、邮件都有）写出来的最新账本（tests/invariants/conftest.py）。"""
    return query_world_ledger


@pytest.fixture(scope="module")
def versions(source: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[int, Path]:
    """第 0 到 LATEST-1 版各一本：照那一版有的表、有的列，把最新账本的行原样（带编号）投进去，放不下的（老版的 CHECK、
    外键、唯一）跳过。投完关上，文件拿来拷。"""
    root = tmp_path_factory.mktemp("versions")
    made: dict[int, Path] = {}
    for version in range(LATEST):
        path = root / f"v{version:02d}.db"
        conn = open_at(path, version)
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("ATTACH DATABASE ? AS src", (str(source),))
        with transaction(conn):
            for table in tables(conn, plain=True):
                if not conn.execute("SELECT 1 FROM src.sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                    continue
                shared = [name for name in columns(conn, table) if name in columns(conn, table, "src")]
                names = ", ".join(f'"{name}"' for name in shared)
                conn.execute(f'INSERT OR IGNORE INTO main."{table}" ({names}) SELECT {names} FROM src."{table}"')
        conn.execute("DETACH DATABASE src")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.close()
        made[version] = path
    return made


def copy_of(path: Path, folder: Path, name: str) -> Path:
    target = folder / name
    shutil.copyfile(path, target)
    return target


def foreign_key_problems(conn: sqlite3.Connection) -> set[tuple[object, ...]]:
    return {tuple(row) for row in conn.execute("PRAGMA foreign_key_check")}


def full_text_ok(conn: sqlite3.Connection) -> list[str]:
    """每个全文索引照它自己的“integrity-check”核一遍（索引和内容对得上），回不对的那几个。"""
    bad = []
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql LIKE 'CREATE VIRTUAL TABLE%fts5%'").fetchall():
        try:
            conn.execute(f"INSERT INTO \"{name}\" (\"{name}\") VALUES ('integrity-check')")
        except sqlite3.DatabaseError as error:
            bad.append(f"{name}: {error}")
    return bad


def test_source_world_has_data_in_most_tables(source: Path) -> None:
    """投的数据别是空的：最新账本里大半的表有行（不然“老数据不丢”什么都没证）。"""
    conn = sqlite3.connect(source)
    filled = [table for table in tables(conn, plain=True) if conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]]
    conn.close()
    assert len(filled) >= 15, filled


def test_every_start_version_upgrades_like_fresh(source: Path, versions: dict[int, Path], tmp_path: Path) -> None:
    """第 0 到 LATEST-1 版各升到最新：表结构和新建的一样；完整性、外键、全文索引都对；老行老列一个值不变；后加的列，
    老行和新写的一样，或者在 LEFT_EMPTY 里（那一列是那一版以后加的）。"""
    src = sqlite3.connect(source)
    want = {table: keyed(src, table) for table in tables(src, plain=True)}
    src.close()
    problems: list[str] = []
    empties: set[str] = set()
    for version, path in versions.items():
        before = sqlite3.connect(path)
        old_columns = {table: set(columns(before, table)) for table in tables(before, plain=True)}
        broken_before = foreign_key_problems(before)
        before.close()
        conn = connect(copy_of(path, tmp_path, f"up{version:02d}.db"))
        migrate(conn)
        if schema(conn) != fresh_schema():
            problems.append(f"第 {version} 版升上来，表结构和新建的不一样")
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            problems.append(f"第 {version} 版升上来，integrity_check 不对")
        if foreign_key_problems(conn) - broken_before:
            problems.append(f"第 {version} 版升上来，多出外键问题 {sorted(foreign_key_problems(conn) - broken_before)[:3]}")
        problems.extend(f"第 {version} 版升上来，全文索引 {one}" for one in full_text_ok(conn))
        for table, rows in want.items():
            got = keyed(conn, table)
            for rowid, row in got.items():
                expected = rows.get(rowid)
                if expected is None:
                    problems.append(f"第 {version} 版升上来，{table} 多出一行 {rowid}")
                    continue
                for name, value in row.items():
                    if value == expected.get(name):
                        continue
                    if name in old_columns.get(table, set()):
                        problems.append(f"第 {version} 版升上来，{table}.{name} 老值变了（行 {rowid}）")
                    elif f"{table}.{name}" in LEFT_EMPTY and version < LEFT_EMPTY[f"{table}.{name}"]:
                        empties.add(f"{table}.{name}")
                    else:
                        problems.append(f"第 {version} 版升上来，{table}.{name} 后加的列和新写的不一样（行 {rowid}：{value!r} 对 {expected.get(name)!r}）")
        conn.close()
    unused = set(LEFT_EMPTY) - empties
    assert not problems, f"{len(problems)} 处，头几处：{problems[:6]}"
    assert not unused, f"LEFT_EMPTY 里这几列其实升上来都补对了，从单子上拿掉：{sorted(unused)}"


def cut_points(every: bool = FULL) -> Iterator[tuple[int, int]]:
    """(第几个迁移, 第几句以后断)：深的那一档每个迁移从第 0 句到句数全部（215 处）；平时每个迁移断头、中间、末尾三处。"""
    for index, migration in enumerate(MIGRATIONS):
        count = len(statements(migration.sql))
        for after in range(count + 1) if every else sorted({0, count // 2, count}):
            yield index, after


def test_cut_points_are_what_the_docstring_says() -> None:
    assert sum(len(statements(one.sql)) for one in MIGRATIONS) == 184
    assert len(list(cut_points(every=True))) == 215


def test_a_cut_anywhere_undoes_the_whole_version(versions: dict[int, Path], tmp_path: Path) -> None:
    """断在哪一句（215 处全走）：报错往外抛；版本号不动；表和每一行（连全文索引的影子表）跟升以前一字不差；外键开关开回来。
    深的那一档每处再照常升到最新，和第 index 版直接升上来的一模一样。"""
    problems: list[str] = []
    finished: dict[int, tuple[object, ...]] = {}
    for index, after in cut_points():
        start = versions[index] if index < LATEST else None
        assert start is not None
        path = copy_of(start, tmp_path, "cut.db")
        conn = connect(path)
        before_schema, before_rows = schema(conn), dump(conn)
        try:
            migrate(conn, [*MIGRATIONS[:index], cut(MIGRATIONS[index], after)])
        except sqlite3.OperationalError as error:
            if "inv_no_such_table" not in str(error):
                problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后：报的不是塞进去的那一句 {error}")
        else:
            problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后：没报错")
        if schema_version(conn) != index or schema(conn) != before_schema or dump(conn) != before_rows:
            problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后：没撤干净（版本 {schema_version(conn)}）")
        if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后：外键开关没开回来")
        if FULL or after == len(statements(MIGRATIONS[index].sql)):
            migrate(conn)
            result = (schema(conn), dump(conn))
            if finished.setdefault(index, result) != result or schema(conn) != fresh_schema():
                problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后断了再升，和没断过的不一样")
        conn.close()
        path.unlink()
        for extra in ("-wal", "-shm"):
            Path(f"{path}{extra}").unlink(missing_ok=True)
    assert not problems, f"{len(problems)} 处，头几处：{problems[:6]}"


# 子进程要做的都写进文件（JSON 格式，只用 ASCII：中文转成 \uXXXX），子进程照 UTF-8 读。不经标准输入、命令行、环境变量的
# 编码：关卡那边 pytest 自己带 -X utf8、却不设 PYTHONUTF8，子进程照系统的代码页读标准输入，迁移文件里的中文注释就坏了（12-15）
DIE = r"""
import json, os, sys
from pathlib import Path
job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
sys.path[:0] = job["path"]
from javmem.infrastructure.storage.ledger import Migration, connect, load_migrations, migrate
migrations = load_migrations()
index = job["index"]
conn = connect(Path(job["ledger"]))
conn.create_function("inv_die", 0, lambda: os._exit(7))
migrate(conn, [*migrations[:index], Migration(migrations[index].version, migrations[index].name, job["sql"])])
sys.exit(0)
"""


def death_points() -> list[tuple[int, int]]:
    """子进程里当场死的地方：每个迁移两处（头一句以后、整个文件跑完以后），平时只走带 Python 那一步的和重建表的。"""
    chosen = [(index, after) for index, migration in enumerate(MIGRATIONS)
              for after in sorted({1, len(statements(migration.sql))})]
    if FULL:
        return chosen
    special = {"0010_raw_norm.sql", "0014_bot_entities.sql"}  # 带 Python 那一步的、要关外键重建表的
    return [(index, after) for index, after in chosen if MIGRATIONS[index].name in special]


def test_process_dying_mid_version_leaves_the_old_ledger(versions: dict[int, Path], tmp_path: Path) -> None:
    """升到半截进程当场死（子进程里 os._exit，没有回滚、没有关连接）：再开，版本号不动、表和数据跟以前一字不差，接着升和
    没死过的一样。"""
    problems: list[str] = []
    for index, after in death_points():
        path = copy_of(versions[index], tmp_path, "die.db")
        conn = connect(path)
        before = (schema(conn), dump(conn))
        conn.close()
        sql = "".join(statements(MIGRATIONS[index].sql)[:after]) + "\nSELECT inv_die();"
        job = tmp_path / "die.json"
        job.write_bytes(json.dumps({"path": sys.path, "ledger": str(path), "index": index, "sql": sql}).encode("ascii"))
        # -I：不看 PYTHON* 环境变量、用户的 site；-X utf8：子进程自己也是 UTF-8 模式（这一条不往下传，得自己给）
        done = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", DIE, str(job)], capture_output=True, timeout=120)
        if done.returncode != 7:
            said = done.stderr.decode("utf-8", "replace")[-300:]
            problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后：子进程没照计划死（退出码 {done.returncode}）{said}")
            continue
        conn = connect(path)
        if (schema(conn), dump(conn)) != before or schema_version(conn) != index:
            problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后进程死了：账本不是升以前的样子")
        migrate(conn)
        if schema(conn) != fresh_schema() or conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            problems.append(f"{MIGRATIONS[index].name} 第 {after} 句以后进程死了：再升和新建的不一样")
        conn.close()
        for extra in ("", "-wal", "-shm"):
            Path(f"{path}{extra}").unlink(missing_ok=True)
    assert not problems, problems[:6]


# ---------- 账本比代码新：代码不碰它 ----------

def code_pairs() -> list[tuple[int, int]]:
    """(账本是第几版, 代码认到第几版)。平时：每一版账本配上比它老一版的、最新的代码；深的那一档全排。"""
    if FULL:
        return [(ledger, code) for ledger in range(LATEST + 1) for code in range(LATEST + 1)]
    return sorted({(ledger, code) for ledger in range(LATEST + 1) for code in (ledger - 1, LATEST) if 0 <= code})


def test_newer_ledger_is_refused_untouched_older_upgrades_only_so_far(versions: dict[int, Path], tmp_path: Path) -> None:
    """账本比代码新：报 LedgerError，文件一个字节不动。不比代码新：升到代码那一版为止，不多升。"""
    problems: list[str] = []
    for ledger, code in code_pairs():
        start = versions.get(ledger)
        path = tmp_path / "pair.db"
        if start is None:  # 最新那一版没投数据：用第 LATEST-1 版升一版
            shutil.copyfile(versions[LATEST - 1], path)
            conn = connect(path)
            migrate(conn)
            conn.close()
        else:
            shutil.copyfile(start, path)
        before = path.read_bytes()
        conn = connect(path)
        try:
            migrate(conn, MIGRATIONS[:code])
        except LedgerError:
            refused = True
        else:
            refused = False
        version = schema_version(conn)
        conn.close()
        if refused != (ledger > code):
            problems.append(f"账本第 {ledger} 版、代码第 {code} 版：{'拒了' if refused else '没拒'}")
        elif refused and path.read_bytes() != before:
            problems.append(f"账本第 {ledger} 版、代码第 {code} 版：拒了却动了文件")
        elif not refused and version != max(ledger, code):
            problems.append(f"账本第 {ledger} 版、代码第 {code} 版：升到了第 {version} 版")
        for extra in ("", "-wal", "-shm"):
            Path(f"{path}{extra}").unlink(missing_ok=True)
    assert not problems, problems[:6]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-1-1：已经开着的老连接，别人把账本升了一版以后照样写得进去（transaction() 不看版本号）；"
                                       "正式库靠换代码时停任务挡着。见《隐式不变量-找到的反例》")
def test_old_connection_does_not_write_a_newer_ledger(tmp_path: Path) -> None:
    """老代码（认到第 LATEST-1 版）先开着账本，新代码另开一个连接升到最新，老代码接着写：该拒。"""
    path = tmp_path / "ledger.db"
    old = open_at(path, LATEST - 1)
    new = connect(path)
    migrate(new)
    new.close()
    try:
        with transaction(old):
            old.execute("INSERT INTO rules (rule_id, version, layer, created_at) VALUES ('inv-rule', 'v1', 'L4', '2031-03-07T10:00:00+08:00')")
        wrote = True
    except (LedgerError, sqlite3.DatabaseError):
        wrote = False
    old.close()
    assert not wrote, "老代码的连接写进了比它新的账本"


# ---------- 发出去的迁移文件不再改 ----------

def test_released_migrations_never_change() -> None:
    """每个迁移文件的字节和钉的指纹一样；新加的要钉上（发出去以后就不再改，要改表加新文件）。"""
    from importlib import resources

    folder = resources.files("javmem.infrastructure.storage.ledger") / "migrations"
    found = {migration.name: hashlib.sha256((folder / migration.name).read_bytes()).hexdigest() for migration in MIGRATIONS}
    changed = sorted(name for name, digest in PINNED.items() if found.get(name) != digest)
    unpinned = sorted(set(found) - set(PINNED))
    assert not changed, f"发出去的迁移文件改了（要改表请加新文件）：{changed}"
    assert not unpinned, f"新加的迁移文件，把指纹钉进 PINNED：{ {name: found[name] for name in unpinned} }"
