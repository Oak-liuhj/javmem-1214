"""隐式不变量第 9 块：撤回的清单（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩：账本、结果库、向量缓存、soft.db、side.db 里的每一张表，都想过“撤回了的话在它里面怎么办”。以前没有这张单子（体检
时 69 张是手数的），新加的表悄悄留着撤回的话、没人知道，已经漏过两回。

这里把单子写下来（WITHDRAWAL），一张表一行、归一类：
- RAW：原文层。撤回只打标记、原样留着（查询都跳过），彻底删除才删。
- DROP：撤回时跟着删（按包、按句、按窗口），或者照剩下的说法重算、没有说法了就删。
- IDS：只有编号、指纹、种类、数，不带原话，不用清。
- RECORD：撤回、删除自己留的记录（编号、指纹），就是要留着的。

怎么证：表是有限的。① 照真代码新建一套空库，列出所有表，和单子比：多一张、少一张都红（以后加表先在这里归类）。
② 走一遍真的收件、抽取（假模型）、写账（假向量），往一句话里埋一个唯一的记号，再撤回那一包，逐库逐表逐列搜记号
（照原样、也照 JSON 转义的样子搜）：只许出现在 RAW 的表里。IDS、RECORD 的表，撤回以前也一处都不许有。

单子里写着“体检记的漏处”的几行，是体检报告第六节、管理操作笔记附二记过的：这些情形（冻结的事实、定过的待确认、只撤了
一半证据的共享）这里的小世界不去碰，归属性测试那边的随机撤回去找。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from helpers import World
from test_write import day_packet, deliver

from javmem.application.extraction.soft.verdicts import SoftStore
from javmem.infrastructure.storage.ledger import migrate
from javmem.infrastructure.storage.store import ResultStore
from javmem.infrastructure.storage.vectors import VectorCache, vector_key
from javmem.interfaces.commands.cli import main

RAW, DROP, IDS, RECORD = "RAW", "DROP", "IDS", "RECORD"

WITHDRAWAL: dict[str, dict[str, tuple[str, str]]] = {
    "账本": {
        "packets": (RAW, "包登记：标 withdrawn_at；包头的名字彻底删除时清空"),
        "raw_sentences": (RAW, "原文句：标 withdrawn_at；复述、引用跟着标"),
        "raw_fts": (RAW, "原文的全文索引（虚表），跟着原文句"),
        "raw_norm_fts": (RAW, "原文统一写法的全文索引（虚表），跟着原文句"),
        "evidence": (DROP, "事实、别名的证据：按包、按句删"),
        "relation_evidence": (DROP, "关系的证据：按包、按句删"),
        "fact_claims": (DROP, "事实的说法：按窗口删，再照剩下的重算"),
        "relation_claims": (DROP, "关系的说法：按窗口删，再照剩下的重算"),
        "facts": (DROP, "照说法重算，没有说法了就删；冻结的先藏起来进待确认（文字留着，体检记的漏处）"),
        "relations": (DROP, "照说法重算，没有说法了就删；冻结的同上"),
        "fact_entities": (DROP, "跟着事实"),
        "fact_vectors": (DROP, "跟着事实（向量、文字的指纹，不带字）"),
        "entities": (DROP, "没有事实、关系、别名撑着的删"),
        "aliases": (DROP, "出处没了的删"),
        "quarantine": (DROP, "隔离的 L3 条目：按包、按窗口删"),
        "review_queue": (DROP, "没处理的跟着删；定过的留着（体检记的漏处）"),
        "merge_judgments": (DROP, "合并卡片的看法：牵涉的句子撤了就删（正等模型的会写回来，体检记的漏处）"),
        "shares": (DROP, "共享出去的那一条跟着原条走（只撤了一半证据的不管，体检记的漏处）"),
        "outward_releases": (RAW, "明说才放放出去的那几句：跟着放出去的小包，撤了记 undone、字留着，彻底删除时抹掉；里面的原话撤了"
                                  "不跟（放出去的是独立的一份），彻底删除了，还没放出去的取消、抹掉"),
        "outward_events": (IDS, "明说才放每一句确认：句子编号、指纹、种类、拒的原因"),
        "quote_holders": (IDS, "引用、复述的指纹和句子编号"),
        "quote_roles": (IDS, "哪个包按哪一版认过引用"),
        "audit_log": (IDS, "留痕：编号、种类、可信度"),
        "entity_merges": (IDS, "合并记录：实体编号"),
        "entity_redirects": (IDS, "合并的跳转：实体编号"),
        "graph_dirty": (IDS, "主图欠着的：编号"),
        "graph_entity_scopes": (IDS, "主图：实体编号和范围编号"),
        "graph_items": (IDS, "主图：编号、指纹"),
        "graph_scopes": (IDS, "主图：范围（分区、标记名）"),
        "graph_state": (IDS, "主图的状态"),
        "patrol_acks": (IDS, "巡检标看过了：种类和键"),
        "patrol_warnings": (IDS, "巡检、收件的提醒：种类、包号（密钥只记类型）"),
        "rules": (IDS, "规则表"),
        "soft_apply": (IDS, "软变化照判的改过哪几处：指纹"),
        "task_runs": (IDS, "计划任务跑了几回"),
        "write_runs": (IDS, "写账跑了几回、几秒"),
        "withdrawn_packets": (RECORD, "撤回过的包号"),
        "withdrawn_sentences": (RECORD, "撤回过的句子：指纹"),
        "withdrawn_texts": (RECORD, "撤回过的文字：指纹"),
        "purged_copies": (RECORD, "彻底删除过的引用：指纹"),
        "purged_mails": (RECORD, "彻底删除过的信：message_id"),
        "masked_mails": (RECORD, "主题、发件人撤了的信：编号"),
    },
    "结果库": {
        "windows": (DROP, "窗口原文（带上文）：撤回的包在里面的窗口都删，下回重抽"),
        "results": (DROP, "模型的回复：跟着窗口删"),
        "calls": (DROP, "调模型的账：跟着窗口删（detail 只记出错的种类）"),
        "judgments": (DROP, "判断 C 的回复：跟着窗口删"),
        "judgment_windows": (DROP, "判断 C 和窗口的对应：跟着窗口删"),
        "judgment_calls": (DROP, "判断 C 调模型的账：跟着窗口删"),
        "fact_judgment_windows": (DROP, "事实的判断和窗口的对应：跟着窗口删"),
        "rechecks": (DROP, "复核的回复：跟着窗口删"),
        "recheck_windows": (DROP, "复核和窗口的对应：跟着窗口删"),
        "recheck_calls": (DROP, "复核调模型的账：跟着窗口删"),
        "prea_notes": (DROP, "预处理 A 的标注：跟着窗口删"),
        "preb_notes": (DROP, "预处理 B 的标注：跟着窗口删"),
        "preb_note_items": (DROP, "预处理 B 标注的条目：跟着窗口删"),
        "preb_items": (DROP, "预处理 B 认出的人和事：按包、按窗口删"),
        "preb_aliases": (DROP, "预处理 B 认出的叫法：按包、按窗口删"),
        "preb_blocked": (DROP, "预处理 B 挡住的：跟着窗口删"),
        "preb_learned": (DROP, "预处理 B 学到的：跟着窗口删"),
        "prer_notes": (DROP, "关系预处理的标注：跟着窗口删"),
        "runs": (IDS, "抽取跑了几回、选项、小结（数）"),
    },
    "向量缓存": {
        "vectors": (DROP, "文字的向量：撤回的文字照指纹删（不带字）"),
    },
    "soft.db": {
        "verdicts": (DROP, "软变化判定的请求和回复：牵涉撤回的句子就删"),
        "calls": (DROP, "软变化调模型的账：跟着判定删"),
        "runs": (IDS, "软变化跑了几回"),
    },
    "side.db": {
        "lines": (DROP, "支线窗口的原文：命令行那一层撤回时清"),
        "windows": (DROP, "支线的窗口：跟着组清"),
        "groups": (DROP, "支线一个包一组：跟着清"),
        "calls": (DROP, "支线调模型的账：跟着组清"),
        "pending_clears": (RECORD, "要清还没清的组"),
        "cleared": (RECORD, "清过的组：编号和数"),
        "blocked": (IDS, "支线挡住的外联：地址和口"),
        "meta": (IDS, "支线库的版本"),
    },
}


def plain_tables(conn: sqlite3.Connection) -> set[str]:
    """库里的表：全文索引的虚表算一张，它的影子表不另算。"""
    rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
    virtual = {name for name, sql in rows if sql and sql.upper().startswith("CREATE VIRTUAL TABLE")}
    return {name for name, _ in rows if not any(name.startswith(f"{one}_") for one in virtual)}


def made_by_code(root: Path) -> dict[str, set[str]]:
    """照真代码新建一套空库，每个库有哪些表。"""
    from javmem.application.comparison.store import SideStore  # 支线在额外那一份里（减肥块 6）：用到才 import

    ledger = sqlite3.connect(":memory:", autocommit=True)
    migrate(ledger)
    found = {"账本": plain_tables(ledger)}
    with ResultStore(root / "l3") as store:
        found["结果库"] = plain_tables(sqlite3.connect(store.path))
    with VectorCache(root / "vectors") as cache:
        found["向量缓存"] = plain_tables(cache._conn)
    with SoftStore(root / "soft") as soft:
        found["soft.db"] = plain_tables(soft._conn)
    side = SideStore(root / "side" / "side.db", "prod")
    found["side.db"] = plain_tables(side.conn)
    side.conn.close()
    return found


def test_every_table_has_a_line_in_the_list(tmp_path: Path) -> None:
    """单子和真代码建出来的表一张不差：新加的表要先在 WITHDRAWAL 里归类（撤回时它怎么办），删了的表从单子上拿掉。"""
    found = made_by_code(tmp_path)
    assert set(found) == set(WITHDRAWAL)
    problems = []
    for library, tables in found.items():
        listed = set(WITHDRAWAL[library])
        if tables - listed:
            problems.append(f"{library} 有表没归类（撤回时它怎么办？）：{sorted(tables - listed)}")
        if listed - tables:
            problems.append(f"{library} 单子上有、库里没有：{sorted(listed - tables)}")
    assert not problems, problems
    assert sum(len(one) for one in WITHDRAWAL.values()) == 73  # 71 张表，加账本的两个全文索引
    assert {kind for one in WITHDRAWAL.values() for kind, _ in one.values()} <= {RAW, DROP, IDS, RECORD}


# ---------- 埋一个记号，撤回，逐库逐表逐列搜 ----------

MARK = "紫藤码头九号柜"  # 编的，只在这一句里
P1 = "2031-03-07_2330_desk-bot"
P2 = "2031-03-08_2330_desk-bot"


def databases(world: World) -> dict[str, Path]:
    data = world.data
    return {"账本": world.settings.library("prod").db_path, "结果库": data / "l3" / "l3.db",
            "向量缓存": data / "vectors" / "vectors.db", "soft.db": data / "soft" / "soft.db"}


def where_is(path: Path, needles: list[str]) -> dict[str, set[str]]:
    """这个库里哪张表的哪几列含着记号（原样或者 JSON 转义的样子）。全文索引的影子表算在虚表名下。"""
    if not path.exists():
        return {}
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    found: dict[str, set[str]] = {}
    try:
        names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        virtual = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE sql LIKE 'CREATE VIRTUAL TABLE%'")}
        for table in names:
            if table in virtual:
                continue  # 虚表的字在影子表里，那边搜
            owner = next((one for one in virtual if table.startswith(f"{one}_")), table)
            for (column,) in [(row[1],) for row in conn.execute(f'PRAGMA table_info("{table}")')]:
                for needle in needles:
                    hit = conn.execute(
                        f'SELECT 1 FROM "{table}" WHERE instr(CAST("{column}" AS BLOB), CAST(? AS BLOB)) > 0 LIMIT 1',
                        (needle,)).fetchone()
                    if hit:
                        found.setdefault(owner, set()).add(column)
    finally:
        conn.close()
    return found


def needles() -> list[str]:
    """记号的几种存法：原样；JSON 里转义成 \\uXXXX 的（json.dumps 默认这样写）。"""
    return [MARK, json.dumps(MARK)[1:-1]]


def kind_of(library: str, table: str) -> str:
    return WITHDRAWAL[library][table][0]


def vector_keys(world: World) -> set[str]:
    with VectorCache(world.data / "vectors") as cache:
        return {row[0] for row in cache._conn.execute("SELECT vector_key FROM vectors")}


def test_withdrawn_words_stay_only_in_the_raw_layer(world: World) -> None:
    """两包话（后一包拿前一包当上文），真收件、假抽取（带数字的句子各抽一条事实）、假向量写账；记号只在第一包的一句里。
    撤回第一包以后，记号只许在 RAW 的表里；撤回以前，IDS、RECORD 的表里也一处都不许有。向量缓存里不带字，照文字的指纹核：
    只出自第一包的事实，向量也跟着没了。"""
    deliver(world,
            day_packet("2031-03-07", f"我：{MARK}今天到了 3 箱样品。", "我：样品 5 号送去检测。"),
            day_packet("2031-03-08", "我：检测排在 12 号。", "我：报告出来再定价。"))
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    first = {row["content"] for row in world.rows(
        "SELECT DISTINCT f.content FROM facts f JOIN evidence e ON e.fact_id = f.fact_id WHERE e.packet_id = ?", P1)}
    first_keys = {vector_key("fake-embedding", text) for text in first}
    assert first and first_keys <= vector_keys(world), "第一包的事实没有向量，这一回向量那张表什么都没证"

    before = {library: where_is(path, needles()) for library, path in databases(world).items()}
    assert "raw_sentences" in before["账本"], "记号没进原文层，这一回什么都没证"
    assert before["结果库"] and any(table != "raw_sentences" for table in before["账本"]), "记号没进派生的表，这一回什么都没证"
    leaked = {f"{library}.{table}": sorted(columns) for library, tables in before.items() for table, columns in tables.items()
              if kind_of(library, table) in (IDS, RECORD)}
    assert not leaked, f"单子说只有编号的表里有原话：{leaked}"

    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    after = {library: where_is(path, needles()) for library, path in databases(world).items()}
    left = {f"{library}.{table}": sorted(columns) for library, tables in after.items() for table, columns in tables.items()
            if kind_of(library, table) != RAW}
    assert not left, f"撤回以后记号还在这几张表里：{left}"
    assert "raw_sentences" in after["账本"], "原文层该留着（撤回只打标记）"
    assert not first_keys & vector_keys(world), "只出自撤回那一包的事实，向量还留在缓存里"


@pytest.mark.parametrize("library", sorted(WITHDRAWAL))
def test_each_line_says_why(library: str) -> None:
    """每一行都写了一句为什么（给以后加表的人看）。"""
    assert all(reason.strip() for _, reason in WITHDRAWAL[library].values())
