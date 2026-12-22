"""提速的网（H3.23 第四段，报告“提速-做法”）：查一句改快以前，先钉住现在答什么。名字、句子都是编的（tests/query_world.py
那个小世界，另加几包编的）。

查询会在程序里留东西（分词器现在就留着；往后还要留别名表、切词词典、向量客户端），常开的查询程序里留得更久。留着的东西
不能让答的走样。拿来比的“标准答案”一律是另起的程序（javmem query，Grok 的 Bot 每问一次就是这样）答的：留法写错了，
这个程序里清不清得掉都不要紧，另起的程序里没有它。

1. 同一句话、同一个身份：程序里先问过别的（别的身份、别的话、别的工具，走工具函数也走 MCP 那一层）再问，答的跟另起的
   程序一字不差。
2. 别名表改了，下一句照新的答：大小一样、改动时刻也摆回原样的改法也算；别名表旁边的合并记录也一样。
3. 账本里多了一个别名（写过账），同一个程序里下一句就认得。
4. 切词词典一个身份一份：别的身份先问过，这个身份的词典、切出来的词照样跟另起的程序一样。
5. 看不到的区：只多了某个身份看不到的包（新的事、新的叫法），它问什么答的都跟没有那几包时另起的程序一样；答出来的每一条
   它都看得到。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
import query_world
from helpers import REPO_ROOT, World, as_json
from hypothesis import example, given, settings
from hypothesis import strategies as st
from query_world import build_world, chat, day_body, write_all
from test_query_mcp import META

from javmem.application.graph import search as gsearch
from javmem.application.query import execution, tools
from javmem.application.query import search as local_search
from javmem.application.query.common import can_be_searched
from javmem.domain.extraction.window import Window
from javmem.domain.governance.access import load_identity, sees
from javmem.domain.language import segment
from javmem.domain.language.lexicon import merges_path
from javmem.interfaces.query.mcp import Server

# ---------- 编的问话 ----------

NAMES = ("李明", "小李", "老周", "周建华", "周总", "周海", "越南那批订单", "越南订单", "越南那批", "示例贸易", "示例物流",
         "十一月工资单", "工资单", "报价单")
WORDS = ("定金", "尾款", "舱位", "出货", "开会", "到账", "上班", "客户", "放放", "物流")
GLUE = ("现在", "谁", "多少", "什么时候", "跟", "在哪", "了吗", "的", "和", "？", " ")
CALLERS = ("desk-bot", "books-bot", "owner-console", "trial-bot")
PARTITIONS = ("business", "finance", "research", "dev", "investment")


def made_up(pieces: tuple[str, ...]) -> st.SearchStrategy[str]:
    return (st.lists(st.sampled_from(pieces), min_size=1, max_size=5).map("".join)
            .filter(lambda text: bool(text.strip()) and can_be_searched(text)))


questions = made_up(NAMES + WORDS + GLUE)
partitions = st.none() | st.lists(st.sampled_from(PARTITIONS), min_size=1, max_size=2, unique=True)

Call = tuple[str, str, dict]


def with_partitions(arguments: dict, chosen: list[str] | None) -> dict:
    return arguments if chosen is None else {**arguments, "partitions": chosen}


def calls(callers: tuple[str, ...] = CALLERS, names: tuple[str, ...] = NAMES, asked: st.SearchStrategy[str] = questions
          ) -> st.SearchStrategy[Call]:
    """(身份, 工具, 参数)：memory_search 最多，原文层、实体卡片、时间线也有。"""
    who = st.sampled_from(callers)
    search = st.tuples(who, st.just("memory_search"), st.builds(lambda q, p: with_partitions({"query": q}, p), asked, partitions))
    raw = st.tuples(who, st.just("raw_search"), st.builds(lambda q: {"query": q}, asked))
    card = st.tuples(who, st.just("entity_card"),
                     st.builds(lambda name, p: with_partitions({"entity": name}, p), st.sampled_from(names), partitions))
    line = st.tuples(who, st.just("timeline"),
                     st.builds(lambda name, since, p: with_partitions({"entity": name, "time_from": since, "time_to": "2026-12-01"}, p),
                               st.sampled_from(names), st.sampled_from(("2026-09-01", "2026-11-01")), partitions))
    return st.one_of(search, search, search, raw, card, line)


# ---------- 这个程序里问、另起的程序里问 ----------


def fresh() -> None:
    """这个程序里已知的留法清掉（分词器、主图检索器）。只是让下一句多走一遍冷的路；标准答案不靠它。"""
    with segment._lock:
        segment._slots.clear()
    gsearch.close_searchers()


def now_world(world: World) -> World:
    """时钟不钉：另起的程序只能照真的现在答，两边都照现在，as_of 不比；时间线都写明到哪天为止（不写的话回答里带着现在）。"""
    return World(world.data, replace(world.settings, clock=None))


def ask(world: World, call: Call) -> dict:
    caller, tool, arguments = call
    answer = as_json(tools.call_tool(tool, arguments, settings=replace(world.settings, caller=caller)))
    answer.pop("as_of", None)  # type: ignore[union-attr]
    return answer  # type: ignore[return-value]


def ask_mcp(target: Server, call: Call) -> dict:
    """走 MCP 那一层（Wake 的连接器就是这样问的），回工具给的那一份。"""
    _, tool, arguments = call
    reply = target.handle_line(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                           "params": {"name": tool, "arguments": arguments, "_meta": META}}, ensure_ascii=False))
    assert reply is not None and "result" in reply, reply
    answer = json.loads(json.dumps(reply["result"]["structuredContent"]))
    answer.pop("as_of", None)
    return answer


def child_env(world: World, caller: str | None) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("JAVMEM_")}
    s = world.settings
    env.update({"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file),
                "JAVMEM_ACCESS_FILE": str(s.access_file), "JAVMEM_LEXICON_FILE": str(s.lexicon_file),
                "JAVMEM_TIMEZONE": "+08:00", "PYTHONIOENCODING": "utf-8",
                "PYTHONPATH": os.pathsep.join([str(REPO_ROOT / "src"), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)})
    if caller is not None:
        env["JAVMEM_CALLER"] = caller
    return env


def world_mark(world: World) -> str:
    """世界现在的样子：账本（连 -wal）、几份配置、合并记录。另起的程序答过的照它记着，世界变了就另问。"""
    digest = hashlib.sha256()
    s = world.settings
    files = sorted(world.data.glob("ledger/*.db*")) + [p for p in (s.access_file, s.sources_file, s.lexicon_file) if p]
    if s.lexicon_file is not None:
        files.append(merges_path(s.lexicon_file))
    for path in files:
        digest.update(str(path).encode("utf-8"))
        digest.update(path.read_bytes() if path.exists() else b"-")
    return digest.hexdigest()


_PROGRAM: dict[str, dict] = {}


def fresh_program(world: World, call: Call) -> dict:
    """另起一个程序（javmem query）问这一句的答案。世界没变、问的一样，就用记着的（另起程序一回一秒多）。"""
    key = json.dumps([str(world.data), world_mark(world), *call], ensure_ascii=False, sort_keys=True)
    if key not in _PROGRAM:
        caller, tool, arguments = call
        done = subprocess.run([sys.executable, "-X", "utf8", "-m", "javmem", "query", tool, json.dumps(arguments, ensure_ascii=False)],
                              env=child_env(world, caller), capture_output=True, timeout=180, check=False)
        answer = json.loads(done.stdout.decode("utf-8"))
        assert done.returncode == (0 if answer["ok"] else 1)
        answer.pop("as_of", None)
        _PROGRAM[key] = answer
    return copy.deepcopy(_PROGRAM[key])


@pytest.fixture(scope="module")
def qworld(tmp_path_factory: pytest.TempPathFactory) -> World:
    return now_world(build_world(tmp_path_factory.mktemp("speed-net")))


@pytest.fixture(scope="module", autouse=True)
def kept_like_a_resident_program() -> object:
    """这个程序里像常驻查询程序那样：所有身份共用一份切词的底词典（segment.share_base）；另起的程序（标准答案）照旧各建各的。
    代码里还没有这一样的时候照原样跑。"""
    share = getattr(segment, "share_base", None)
    if share is not None:
        share(True)
    yield
    if share is not None:
        share(False)


# ---------- 1. 先问过别的，答的也一样 ----------


@settings(max_examples=max(10, settings.default.max_examples // 10))
@given(st.lists(st.tuples(calls(), st.booleans()), min_size=1, max_size=5))
def test_an_answer_does_not_depend_on_what_the_program_was_asked_before(qworld: World, sequence: list[tuple[Call, bool]]) -> None:
    """一个程序里接着问（几个身份轮着来，有的走 MCP 那一层：一个身份一个连着的服务，像 Wake 的连接器），每一句都跟另起的
    程序问的一字不差。"""
    fresh()
    servers: dict[str, Server] = {}
    warm = []
    for call, through_mcp in sequence:
        if through_mcp:
            target = servers.setdefault(call[0], Server(replace(qworld.settings, caller=call[0])))
            warm.append(ask_mcp(target, call))
        else:
            warm.append(ask(qworld, call))
    for (call, _), got in zip(sequence, warm, strict=True):
        assert got == fresh_program(qworld, call), call


# ---------- 2. 别名表改了，下一句照新的 ----------

LEXICON = query_world.LEXICON
LEXICONS = (
    LEXICON,
    LEXICON.replace("words: [越南那批订单, 报价单]", "words: [越南那批订单, 报价单, 定金到账, 舱位]"),
    LEXICON.replace("words: [越南那批订单, 报价单]", "words: [越南那批订单]"),
    LEXICON.replace("  - {type: 人, names: [李明, 小李]}\n", "  - {type: 人, names: [李明, 小李]}\n  - {type: 人, names: [周建华, 老周, 周总]}\n"),
    LEXICON.replace("  - {type: 人, names: [李明, 小李]}\n", ""),
)
# 大小一样（UTF-8 字节数一样）、只换了几个字的：只看改动时刻和大小留着别名表的，认不出这一种
SAME_SIZE = (
    (LEXICON, LEXICON.replace("names: [李明, 小李]", "names: [小李, 李明]")),  # 标准名换成小李：答里写的名字跟着变
    (LEXICON, LEXICON.replace("报价单", "定金单")),
    (LEXICON, LEXICON.replace("names: [李明, 小李]", "names: [李明, 老周]")),
)
NAME_ASKED = [("desk-bot", "entity_card", {"entity": "小李"}), ("desk-bot", "memory_search", {"query": "小李跟的越南那批订单"})]
# 词典改了切出来就不一样的几句（默认的分词：“定金到账”切成定金、到、账，“定金单”切成定金、单发）
CUT_LEX = ["定金到账了吗", "定金单发了没有", "小李跟的越南那批订单", "报价单发了没有"]


def copy_world(world: World, root: Path) -> World:
    """整个世界（数据目录、三份配置）拷一份：改它不碰别的测试共用的那一份。"""
    shutil.copytree(world.data.parent, root)
    copied = query_world.settings_for(root)
    return World((root / "data").resolve(), replace(copied, clock=world.settings.clock, caller=world.settings.caller))


@pytest.fixture(scope="module")
def lexicon_world(qworld: World, tmp_path_factory: pytest.TempPathFactory) -> World:
    return copy_world(qworld, tmp_path_factory.mktemp("speed-net-lexicon") / "w")


def write_lexicon(world: World, text: str, mtime_ns: int | None = None) -> None:
    path = world.settings.lexicon_file
    assert path is not None
    path.write_text(text, encoding="utf-8")
    if mtime_ns is not None:
        os.utime(path, ns=(mtime_ns, mtime_ns))


def test_the_same_size_change_really_changes_an_answer(lexicon_world: World) -> None:
    """下面那条随机测试有用的前提：大小一样的那种改法，另起的程序答的确实不一样。"""
    old, new = SAME_SIZE[0]
    assert len(old.encode("utf-8")) == len(new.encode("utf-8"))
    write_lexicon(lexicon_world, old)
    before = [fresh_program(lexicon_world, call) for call in NAME_ASKED]
    write_lexicon(lexicon_world, new)
    after = [fresh_program(lexicon_world, call) for call in NAME_ASKED]
    write_lexicon(lexicon_world, LEXICON)
    assert before != after


@settings(max_examples=max(8, settings.default.max_examples // 12))
@example(pair=SAME_SIZE[0], asked=NAME_ASKED, keep_mtime=True)
@example(pair=(LEXICON, LEXICONS[4]), asked=NAME_ASKED, keep_mtime=False)
@given(pair=st.one_of(st.tuples(st.sampled_from(LEXICONS), st.sampled_from(LEXICONS)), st.sampled_from(SAME_SIZE)),
       asked=st.lists(calls(), min_size=1, max_size=2), keep_mtime=st.booleans())
def test_after_the_lexicon_changes_the_next_answer_uses_the_new_one(
    lexicon_world: World, pair: tuple[str, str], asked: list[Call], keep_mtime: bool
) -> None:
    """先照旧的别名表问几句（程序里留下了），别名表改了（有的连改动时刻也摆回原样），接着问：跟另起的程序照新的别名表问的
    一字不差。"""
    old, new = pair
    path = lexicon_world.settings.lexicon_file
    assert path is not None
    write_lexicon(lexicon_world, old)
    moment = path.stat().st_mtime_ns
    for call in asked:
        ask(lexicon_world, call)
    for caller in ("desk-bot", "books-bot"):
        segment.query_words(CUT_LEX[0], dictionary_here(lexicon_world, caller), slot=caller)  # 分词器照旧的词典留下了
    write_lexicon(lexicon_world, new, moment if keep_mtime else None)
    try:
        for call in asked:
            assert ask(lexicon_world, call) == fresh_program(lexicon_world, call), call
        for caller in ("desk-bot", "books-bot"):
            here = dictionary_here(lexicon_world, caller)
            assert [segment.query_words(q, here, slot=caller) for q in CUT_LEX] == peek(lexicon_world, caller, CUT_LEX)["cut"], caller
    finally:
        write_lexicon(lexicon_world, LEXICON)


# 合并记录把“李明、小李”那一组的标准名改成小李：李明没有看得到的出处，答里写的名字跟着变
MERGE = {"id": "M0001", "kind": "merge", "at": "2031-03-07T09:00:00+08:00", "by": "test", "note": "编的", "type": "人",
         "standard": "小李", "names": ["李明", "小李"], "old_ids": [], "new_id": ""}
UNDO = {"id": "M0002", "kind": "undo", "at": "2031-03-07T10:00:00+08:00", "by": "test", "note": "编的", "undoes": "M0001"}


def test_a_new_merge_record_beside_the_lexicon_is_used_by_the_next_answer(lexicon_world: World) -> None:
    """别名表旁边的合并记录（lexicon.merges.jsonl）多了一条、又撤掉：每一回下一句都跟另起的程序一样，合并确实改了答的。"""
    write_lexicon(lexicon_world, LEXICON)
    path = lexicon_world.settings.lexicon_file
    assert path is not None
    merges = merges_path(path)
    merges.unlink(missing_ok=True)
    asked = [*NAME_ASKED, ("desk-bot", "timeline", {"entity": "小李", "time_from": "2026-09-01", "time_to": "2026-12-01"}),
             ("owner-console", "memory_search", {"query": "李明在示例贸易"})]
    try:
        plain = [ask(lexicon_world, call) for call in asked]
        assert plain == [fresh_program(lexicon_world, call) for call in asked]
        merges.write_text(json.dumps(MERGE, ensure_ascii=False) + "\n", encoding="utf-8")
        merged = [ask(lexicon_world, call) for call in asked]
        assert merged == [fresh_program(lexicon_world, call) for call in asked]
        assert merged != plain
        with merges.open("a", encoding="utf-8") as f:
            f.write(json.dumps(UNDO, ensure_ascii=False) + "\n")
        undone = [ask(lexicon_world, call) for call in asked]
        assert undone == [fresh_program(lexicon_world, call) for call in asked]
    finally:
        merges.unlink(missing_ok=True)


# ---------- 3. 账本里多了一个别名，同一个程序里下一句就认得 ----------

NEW_ALIAS = chat("2026-11-09", day_body(("22:00", [("22:00", "我", "沅总就是李明，越南那批订单还是他跟。")])), stamp="2201",
                 kind="adhoc")


def extract_with_alias(window: Window) -> dict[str, object]:
    from test_relcheck import relation

    found = query_world.extract(window)
    for line in window.targets:
        text = line.text.rstrip("。")
        if text == "沅总就是李明，越南那批订单还是他跟":
            entities = {str(one["key"]): one for one in found["entities"]}  # type: ignore[union-attr]
            entities["e1"] = {**query_world.LIMING, "mention": "沅总"}
            entities["e2"] = query_world.ORDER
            found = {"entities": list(entities.values()), "facts": found["facts"],
                     "relations": [*found["relations"], relation(entities["e1"], "负责", query_world.ORDER, (line.ref, text))]}  # type: ignore[misc]
    return found


def test_a_new_alias_in_the_ledger_is_known_to_the_next_answer_in_the_same_program(qworld: World, tmp_path: Path) -> None:
    """写账以后账本里多了一个叫法（沅总 = 李明）：同一个程序里，下一句的切词词典就有它，切词、答的都跟另起的程序一样。"""
    world = copy_world(qworld, tmp_path / "w")
    asked = [("desk-bot", "memory_search", {"query": "沅总跟的订单"}), ("desk-bot", "raw_search", {"query": "沅总"}),
             ("desk-bot", "entity_card", {"entity": "沅总"}), ("books-bot", "memory_search", {"query": "沅总"})]
    before = [ask(world, call) for call in asked]
    assert "沅总" not in dictionary_here(world, "desk-bot")
    world.drop("inbox/desk-bot", NEW_ALIAS)
    world.intake()
    write_all(world, extract_with_alias, "prod")
    here = dictionary_here(world, "desk-bot")
    assert "沅总" in here and here == dictionary_in_a_fresh_program(world, "desk-bot")
    # 默认的分词把“沅总”切开：分词器要照新的词典重建，切出来跟另起的程序一样
    assert segment.query_words("沅总跟的订单", here, slot="desk-bot") == peek(world, "desk-bot", ["沅总跟的订单"])["cut"][0]
    warm = [ask(world, call) for call in asked]
    assert warm == [fresh_program(world, call) for call in asked]
    assert warm != before


# ---------- 4. 切词词典一个身份一份 ----------

PEEK = """
import json, sys
from javmem.shared.runtime.config import Settings
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.domain.governance.access import load_identity
from javmem.application.query import tools, execution, search as local_search
from javmem.application.query.view import LedgerView
from javmem.domain.language.segment import query_words
s = Settings.from_env()
identity = load_identity(s)
conn = connect_readonly(s.library(identity.env).db_path)
words = local_search.search_dictionary(LedgerView(conn, identity, s, as_of=s.now()))
conn.close()
sys.stdout.write(json.dumps({"words": words, "cut": [query_words(q, words, slot=identity.name) for q in json.loads(sys.argv[1])]},
                            ensure_ascii=False))
"""


def peek(world: World, caller: str, asked: list[str]) -> dict:
    """另起的程序给这个身份算的切词词典、切出来的词（世界没变就用记着的）。"""
    key = json.dumps(["peek", str(world.data), world_mark(world), caller, asked], ensure_ascii=False)
    if key not in _PROGRAM:
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", PEEK, json.dumps(asked, ensure_ascii=False)],
                              env=child_env(world, caller), capture_output=True, timeout=180, check=True)
        _PROGRAM[key] = json.loads(done.stdout.decode("utf-8"))
    return copy.deepcopy(_PROGRAM[key])


def dictionary_here(world: World, caller: str) -> list[str]:
    from javmem.application.query.view import LedgerView
    from javmem.infrastructure.storage.ledger import connect_readonly

    s = replace(world.settings, caller=caller)
    identity = load_identity(s)
    conn = connect_readonly(s.library(identity.env).db_path)
    try:
        return list(local_search.search_dictionary(LedgerView(conn, identity, s, as_of=s.now())))
    finally:
        conn.close()


def dictionary_in_a_fresh_program(world: World, caller: str) -> list[str]:
    return peek(world, caller, [])["words"]


CUT = ["工资单什么时候发", "小李跟的越南那批订单", "老周在示例贸易", "十一月工资单和报价单", "定金到账了吗"]


@settings(max_examples=max(6, settings.default.max_examples // 16))
@given(st.permutations(CALLERS))
def test_each_identity_keeps_its_own_dictionary_and_cuts_like_a_fresh_program(qworld: World, order: list[str]) -> None:
    """几个身份轮着先问过，每个身份的切词词典、切出来的词，都跟另起的程序只给这个身份算的一样（词典照身份分，J5.5：一个
    身份看不到的名字不能进它的词典）。"""
    fresh()
    for caller in order:
        ask(qworld, (caller, "memory_search", {"query": "工资单和报价单"}))
    for caller in order:
        here = dictionary_here(qworld, caller)
        there = peek(qworld, caller, CUT)
        assert here == there["words"], caller
        assert [segment.query_words(q, here, slot=caller) for q in CUT] == there["cut"], caller


# ---------- 5. 看不到的区 ----------

HIDDEN = [
    chat("2026-11-06", day_body(("09:00–09:01", [("09:00", "我", "明哥就是李明，奖金月底发。"),
                                                 ("09:01", "我", "越南那批订单的佣金给明哥。")])),
         source="books-bot", domain="[finance]", sensitive="[payroll]"),
    chat("2026-11-07", day_body(("09:00", [("09:00", "我", "示例贸易的回款压在财务那边。")])), source="books-bot",
         domain="[finance]"),
]
MINGGE = {"key": "e10", "mention": "明哥", "name": "李明", "type": "人"}


def extract_hidden(window: Window) -> dict[str, object]:
    from test_write import l3_fact

    found = query_world.extract(window)
    extra_entities: dict[str, dict[str, object]] = {}
    facts = list(found["facts"])  # type: ignore[arg-type]
    for line in window.targets:
        text = line.text.rstrip("。")
        if text == "明哥就是李明，奖金月底发":
            extra_entities["e10"] = MINGGE
            facts.append(l3_fact(window, text, "李明的奖金月底发", subject="e10", attribute="奖金", value="月底发"))
        elif text == "越南那批订单的佣金给明哥":
            extra_entities["e10"] = MINGGE
            extra_entities["e2"] = query_world.ORDER
            facts.append(l3_fact(window, text, "越南那批订单的佣金给李明", subject="e2", attribute="佣金", value="给李明"))
        elif text == "示例贸易的回款压在财务那边":
            extra_entities["e4"] = query_world.TRADE
            facts.append(l3_fact(window, text, "示例贸易的回款压在财务那边", subject="e4", attribute="回款", value="压着"))
    entities = {str(one["key"]): one for one in found["entities"]}  # type: ignore[union-attr]
    entities.update(extra_entities)
    return {"entities": list(entities.values()), "facts": facts, "relations": found["relations"]}


@pytest.fixture(scope="module")
def two_worlds(qworld: World, tmp_path_factory: pytest.TempPathFactory) -> tuple[World, World]:
    """一样的世界两份，第二份多了两包 finance 区（一包还带 payroll）的：新的事、李明的新叫法“明哥”。"""
    plain = copy_world(qworld, tmp_path_factory.mktemp("speed-net-a") / "w")
    more = copy_world(qworld, tmp_path_factory.mktemp("speed-net-b") / "w")
    for packet in HIDDEN:
        more.drop("inbox/books-bot", packet)
    more.intake()
    # 世界里还有一包排着队没抽（query_world 的 NEW_PACKET）：两边都照样写掉，只差那两包看不到的
    write_all(plain, query_world.extract, "prod")
    write_all(more, extract_hidden, "prod")
    assert more.rows("SELECT count(*) AS n FROM facts WHERE attribute = '奖金'")[0]["n"] == 1
    return plain, more


BLIND = ("desk-bot", "trial-bot")  # 看不到 finance 区（trial-bot 只看测试库）
NAMES_AND_HIDDEN = (*NAMES, "明哥")
hidden_questions = made_up((*NAMES_AND_HIDDEN, *WORDS, "奖金", "佣金", "回款", *GLUE))


@settings(max_examples=max(10, settings.default.max_examples // 10))
@given(st.lists(st.tuples(st.sampled_from(("books-bot", "owner-console")), questions), max_size=2),
       st.lists(calls(BLIND, NAMES_AND_HIDDEN, hidden_questions), min_size=1, max_size=3))
def test_packets_an_identity_cannot_see_change_nothing_it_is_told(
    two_worlds: tuple[World, World], seeing: list[tuple[str, str]], asked: list[Call]
) -> None:
    """只多了 desk-bot、trial-bot 看不到的包：先让看得到的身份在那个世界问过（程序里留下了），它们再问什么（连看不到的叫法
    “明哥”也问），答的都跟没有那几包时另起的程序一字不差。"""
    plain, more = two_worlds
    for caller, question in seeing:
        ask(more, (caller, "memory_search", {"query": question}))
    for call in asked:
        assert ask(more, call) == fresh_program(plain, call), call


def visible_items(world: World, caller: str, answer: Mapping[str, object]) -> bool:
    identity = load_identity(replace(world.settings, caller=caller))
    for item in answer.get("items") or []:  # type: ignore[union-attr]
        scope = item.get("scope") if isinstance(item, Mapping) else None
        if isinstance(scope, Mapping) and not sees(identity, scope.get("partitions") or [], scope.get("sensitive") or []):
            return False
    return True


@given(st.lists(calls(), min_size=1, max_size=4))
def test_every_item_in_an_answer_is_one_the_identity_can_see(two_worlds: tuple[World, World], asked: list[Call]) -> None:
    """答出来的每一条（事、关系、原文里的句子），这个身份照 query-api 3.2 都看得到。"""
    _, more = two_worlds
    for call in asked:
        assert visible_items(more, call[0], ask(more, call)), call


# ---------- 6. 一问中间写账、改别名表（审阅 12-14 第 1 条）----------
# 一问先拿账本的快照（读事务），再算切词的词典。快照拿了以后有人写账、改别名表：这一问照它自己的快照答就行；同一个程序里的下一问
# 要照写过的样子答，跟另起的程序一字不差。曾经照“账本第几代”留词典，钥匙读得比快照晚，旧词典就记在新钥匙底下，撤回的叫法一直留着。

ASKED_YUAN = [("desk-bot", "memory_search", {"query": "沅总跟的订单"}), ("desk-bot", "raw_search", {"query": "沅总"}),
              ("desk-bot", "memory_search", {"query": "沅总在哪"})]


def right_after_the_snapshot(monkeypatch: pytest.MonkeyPatch, change: object) -> None:
    """下一问拿了账本的快照（建好账本视图）、还没算词典的时候做一回 change（只一回）。"""
    real = execution.LedgerView
    done: list[bool] = []

    class View(real):  # type: ignore[misc, valid-type]
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            if not done:
                done.append(True)
                change()  # type: ignore[operator]

    monkeypatch.setattr(execution, "LedgerView", View)


def withdraw_alias(world: World, alias: str) -> None:
    conn = sqlite3.connect(world.settings.library("prod").db_path)
    try:
        changed = conn.execute("UPDATE aliases SET withdrawn_at = '2031-03-07T09:00:00+08:00' WHERE alias = ?", (alias,)).rowcount
        conn.commit()
    finally:
        conn.close()
    assert changed  # 真撤了


def world_with_yuan(qworld: World, root: Path) -> World:
    """账本里多了“沅总”这个叫法（只在账本里，别名表里没有：撤回了就真没有了）。"""
    world = copy_world(qworld, root)
    world.drop("inbox/desk-bot", NEW_ALIAS)
    world.intake()
    write_all(world, extract_with_alias, "prod")
    assert "沅总" in dictionary_here(world, "desk-bot")
    return world


def test_a_ledger_write_during_a_question_is_used_by_the_next_question(qworld: World, tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    world = world_with_yuan(qworld, tmp_path / "w")
    for call in ASKED_YUAN:  # 程序先问过（暖着），切词认得“沅总”
        ask(world, call)
    right_after_the_snapshot(monkeypatch, lambda: withdraw_alias(world, "沅总"))
    ask(world, ASKED_YUAN[0])  # 这一问中间，有人撤回了“沅总”这个叫法
    monkeypatch.undo()
    warm = [ask(world, call) for call in ASKED_YUAN]
    assert warm == [fresh_program(world, call) for call in ASKED_YUAN]
    assert "沅总" not in dictionary_here(world, "desk-bot")


def test_a_lexicon_change_during_a_question_is_used_by_the_next_question(qworld: World, tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    world = copy_world(qworld, tmp_path / "w")
    asked = [("desk-bot", "memory_search", {"query": question}) for question in CUT_LEX]
    for call in asked:
        ask(world, call)
    right_after_the_snapshot(monkeypatch, lambda: write_lexicon(world, LEXICONS[1]))  # 这一问中间别名表多了“定金到账”“舱位”
    ask(world, asked[0])
    monkeypatch.undo()
    warm = [ask(world, call) for call in asked]
    assert warm == [fresh_program(world, call) for call in asked]
    assert "定金到账" in dictionary_here(world, "desk-bot")
