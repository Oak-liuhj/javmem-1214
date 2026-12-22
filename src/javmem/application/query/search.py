"""合并账本与可选主图的检索结果，按授权回查证据，缺少有效候选时回退原文。"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from javmem.application.query import graphhook
from javmem.application.query.common import (
    bool_argument,
    can_be_searched,
    check_names,
    cursor_offset,
    int_argument,
    invalid,
    partitions_argument,
    time_range,
)
from javmem.application.query.execution import LEDGER, MEMORY_SEARCH, not_found, ordered_result, run_tool
from javmem.application.query.graphhook import Hit
from javmem.application.query.periods import FOREVER_AGO, NEVER, overlaps, relation_bounds
from javmem.application.query.raw_search import (
    SENTENCE_COLUMNS,
    fallback_limit,
    sentence_item,
    short_candidates,
    word_condition,
)
from javmem.application.query.targets import sort_key_fact
from javmem.application.query.view import NO_NAME, LedgerView, name_key_of, period
from javmem.domain.language.names import MIN_NAME_CHARS, bare
from javmem.domain.language.search import search_key
from javmem.domain.language.segment import query_words
from javmem.shared.runtime.config import Settings
from javmem.shared.runtime.timeutil import SECONDS_PER_DAY

MAX_QUERY = 500
MAX_CANDIDATES = 1000  # 账本视图一次最多拿多少条候选：都是看得到的，最近有人说的先拿
MAX_SCAN = 20000  # 按时间筛的时候一次最多拿多少条（时间要在 Python 里换算）
MAX_PAGES = (
    10  # 没认出实体、按词找时，换掉看不到的叫法以后对得上的不够上限那么多条，最多往下取几页（照 J5.4 全文那一路）
)
GRAPH_MARGIN = 20  # 问主图时多要的几条：图慢一拍时有几条在账本里已经撤回、被替代
GRAPH = "graph"
RAW = "raw"


@dataclass(frozen=True)
class SearchRequest:
    """综合检索的时间、可见范围与分页条件。"""

    query: str
    limit: int
    offset: int
    partitions: list[str] | None
    time_from: int | None
    time_to: int | None
    include_history: bool


def parse_search(arguments: Mapping[str, object], settings: Settings) -> SearchRequest:
    """校验综合查询参数，分页游标仅适用于当前查询。"""
    check_names(arguments, {"query", "limit", "partitions", "time_from", "time_to", "include_history", "cursor"})
    query = arguments.get("query")
    if not isinstance(query, str):
        raise invalid("缺 query，或者 query 不是文本。")
    if not can_be_searched(query):
        raise invalid("query 里有不能查的字符。")
    if not 1 <= len(query) <= MAX_QUERY:
        raise invalid(f"query 要 1 到 {MAX_QUERY} 个字。")
    partitions = partitions_argument(arguments)
    offset = cursor_offset(arguments)
    start, end = time_range(arguments, settings)
    return SearchRequest(
        query=query,
        limit=int_argument(arguments, "limit", 10, 1, 50),
        offset=offset,
        partitions=partitions,
        time_from=start,
        time_to=end,
        include_history=bool_argument(arguments, "include_history", False),
    )


def _mentioned(view: LedgerView, question: str) -> tuple[list[str], set[str]]:
    """问话里提到了哪些实体：这个身份看得到的名字（标准名照规矩题 1、别名要有看得到的出处）里，比对写法出现在问话里的、
    两个字以上的；长的盖住短的（“越南那批订单”里的“越南”不另算）。返回 (实体编号, 认出来的那几个名字的比对写法)。"""
    text = name_key_of(question)
    if not text:
        return [], set()
    found: dict[str, set[str]] = {}
    alias_sql, params = view.alias_visible_sql("a")
    for row in view.conn.execute(
        "SELECT a.entity_id, a.alias_key FROM aliases AS a"
        f" WHERE length(a.alias_key) >= 2 AND instr(?, a.alias_key) > 0 AND {alias_sql}",
        [text, *params],
    ):
        found.setdefault(str(row["alias_key"]), set()).add(str(row["entity_id"]))
    for row in view.conn.execute("SELECT entity_id, canonical_name FROM entities"):
        key = name_key_of(str(row["canonical_name"]))
        if len(key) < MIN_NAME_CHARS or key not in text:
            continue
        entity = str(row["entity_id"])
        if view.entity_visible(entity) and view.entity_name(entity) == row["canonical_name"]:
            found.setdefault(key, set()).add(entity)
    keys = {key for key in found if not any(key != other and key in other for other in found)}
    return sorted({entity for key in keys for entity in found[key]}), keys


def search_dictionary(view: LedgerView) -> list[str]:
    """切词的词典（_dictionary_now）：每问在这一问自己的读事务里现算，跟账本、别名表这一刻的样子对得上。

    H3.23 第四段一度在常开的程序里照（账本第几代、身份、别名表）留着它。审阅（12-14）查出钥匙读得比这一问的快照晚：中间有人写账，
    旧词典就记在新钥匙底下，撤回的叫法一直留着；盯账本的那个连接一直开着，还挡住换库、改名。量下来留着只省约 0.04 秒（常驻程序
    里新的一问，现算这一回约 0.07 秒，一大半跟算问话的向量同时做掉了），不值得为它一直开着账本，就拿掉了。真要省，先把看得到的
    叫法那一句 SQL 做快；别再照“第几代”留它，除非钥匙跟词典出自同一个快照（tests/test_speed_query_net.py 第 6 节钉着）。"""
    return _dictionary_now(view)


def _contains(text: str, word: str) -> bool:
    key = name_key_of(word)
    return bool(key) and key in name_key_of(text)


def _words_in(text: str, words: Sequence[str]) -> int:
    """对上几个词。text 是照看不到的叫法换掉了的那一份（审阅第 2 条）；里面的“[没有看得到的叫法]”不是记忆里的字，不算
    （隔开，两边的字也不会接起来凑出一个词；J5.5 隐私两处的审阅 R1b）。"""
    if NO_NAME in text:
        text = text.replace(NO_NAME, "\x00")  # 问话里不能有控制字符（common.can_be_searched），对不上它
    return sum(_contains(text, word) for word in words)


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _gain_facts(view: LedgerView, word: str) -> list[str]:
    """换掉看不到的叫法以后会多出这个词的事实的编号（J5.5 隐私两处的审阅 R1）：牵涉的实体现在写的名字（view.entity_name，
    换上去的就是它）里有这个词、这个实体又有这个身份看不到的叫法，事实原样的字里（照比对写法、不管点和横线，比 mask_names 宽）写着其中
    一个。原样的字里没有这个词、换上去的名字里有的，不然 SQL 按原样的字数词时就漏了：L3 字里写的是看不到的全名还是看得到的
    名字，看起来一字不差，查不查得到却不一样。

    先按实体的索引把这些实体牵涉的事实拿出来、在这里挑（复审 N1：原来每个实体给 SQL 拼一段 OR，实体一多每一行都要算一遍，
    过了一千段 SQLite 报表达式太深），SQL 里一个词只多一个 IN。只放宽 SQL 那一关，名次照换过的字数词定；看得到、现行这些
    还是 SQL 里筛。只认整个落在换上去的名字里面的词；跨着它的边界凑出来的、换上去的名字要照比对写法才有这个词的认不出
    （找候选的实体按原样的写法 LIKE，见开发说明）。"""
    key = name_key_of(word)
    if not key:
        return []
    pattern = _like(word)
    hidden_of: dict[str, frozenset[str]] = {}
    for (entity_id,) in view.conn.execute(  # 现在写的名字是标准名或者一个别名：先按原样的写法找，再照比对写法核
        "SELECT entity_id FROM entities WHERE canonical_name LIKE ? ESCAPE '\\'"
        " UNION SELECT entity_id FROM aliases WHERE alias LIKE ? ESCAPE '\\' ORDER BY 1",
        [pattern, pattern],
    ):
        entity_id = str(entity_id)
        hidden = view.name_keys(entity_id)[1]  # 名字、叫法一次调用里按实体记着，几个词共用
        if not hidden:
            continue
        shown = view.entity_name(entity_id)
        if shown != NO_NAME and key in name_key_of(shown):
            hidden_of[entity_id] = hidden
    if not hidden_of:
        return []
    ids = json.dumps(sorted(hidden_of))
    found: set[str] = set()
    for row in view.conn.execute(
        "SELECT f.fact_id, f.content, f.subject_entity_id AS entity_id FROM facts AS f"
        " WHERE f.subject_entity_id IN (SELECT value FROM json_each(?)) AND f.withdrawn_at IS NULL"
        " UNION ALL SELECT f.fact_id, f.content, x.entity_id FROM fact_entities AS x JOIN facts AS f ON f.fact_id = x.fact_id"
        " WHERE x.entity_id IN (SELECT value FROM json_each(?)) AND f.withdrawn_at IS NULL",
        [ids, ids],
    ):
        text = bare(name_key_of(str(row["content"] or "")))
        if any(
            bare(one) in text for one in hidden_of[str(row["entity_id"])]
        ):  # tran.mai、Tran-Mai 也是 Tran Mai；多放进来的后面照换过的字再数
            found.add(str(row["fact_id"]))
    return sorted(found)


def _in_range(span: tuple[int, int], request: SearchRequest) -> bool:
    start = request.time_from if request.time_from is not None else FOREVER_AGO
    end = request.time_to if request.time_to is not None else NEVER
    return overlaps(span, start, end)


def _fact_span(view: LedgerView, row: sqlite3.Row) -> tuple[int, int]:
    """事实的时间（只要这段时间内发生的）：发生时间；不知道的按最早一处说法。"""
    found = period(row["occurred_from"], view.settings.timezone)
    if found is not None:
        return found
    moment = sort_key_fact(view, row)
    return moment, moment + 1


def _relation_span(view: LedgerView, row: sqlite3.Row) -> tuple[int, int]:
    """关系生效的那一段（只要这段时间内生效的）：从开始的时候，到结束最晚可能的时候（审阅第 4、5 条）。
    - 开始不知道的，从第一次有人说起它算（再早说不准，筛的时候不算进去）。
    - 结束日子写到天（或者更细）的，那一天已经不算（4.4：含 from 不含 to）；写到月、季、年的，那一段里都可能还在。"""
    bounds = relation_bounds(view, row, False)
    low = bounds.start[0]
    if low == FOREVER_AGO:
        low = bounds.start[1] - 1
    end = period(row["valid_to"], view.settings.timezone)
    high = end[0] if end is not None and end[1] - end[0] <= SECONDS_PER_DAY else bounds.end[1]
    return low, max(high, low + 1)


def _fact_ok(view: LedgerView, row: sqlite3.Row, request: SearchRequest) -> bool:
    return _in_range(_fact_span(view, row), request)


def _relation_ok(view: LedgerView, row: sqlite3.Row, request: SearchRequest) -> bool:
    if not request.include_history and view.relation_state(row) == "ended":
        return False
    return _in_range(_relation_span(view, row), request)


_FACT_COLUMNS = "f.*, (SELECT min(c.said_from_epoch) FROM fact_claims AS c WHERE c.fact_id = f.fact_id) AS first_said"
_RELATION_COLUMNS = (
    "r.*, (SELECT min(c.said_from_epoch) FROM relation_claims AS c WHERE c.relation_id = r.relation_id) AS first_said"
)


def _fact_filters(view: LedgerView, request: SearchRequest) -> tuple[list[str], list[object]]:
    conditions, params = view.fact_conditions("f")
    if not request.include_history:
        current, current_params = view.current_fact_condition("f")
        conditions, params = [*conditions, current], [*params, *current_params]
    return conditions, params


def _ledger_hits(
    view: LedgerView, request: SearchRequest, words: list[str], seeds: list[str], names: set[str]
) -> list[Hit]:
    """账本视图自己找（主图接上以前就是它；接上以后交给检索器合）：提到了实体的拿它们的事实和关系；一个都没提到的拿词去比
    现行事实的文字，至少对上一半的词才算。排：提到的实体是主体、客体的在前，再按对上几个词，一样的最近有人说的在前，再按编号。

    候选按最近有人说的先拿，一次最多 MAX_CANDIDATES 条；按时间筛的时候一次最多 MAX_SCAN 条（时间要在 Python 里换算，
    先截再筛会把对得上的悄悄丢掉，审阅第 7 条）。能写进 SQL 的（看得到、现行、没结束、对上一半的词）都在截之前筛；
    按词找的那一种，字里写着看不到的叫法、只靠它才对上的不占名额（_word_pool）。"""
    plain = [
        word for word in words if not any(name_key_of(word) in name or name in name_key_of(word) for name in names)
    ]
    scored: list[tuple[float, int, str, str]] = []
    marks = ", ".join("?" for _ in seeds)
    cap = MAX_SCAN if request.time_from is not None or request.time_to is not None else MAX_CANDIDATES
    if seeds:
        conditions, params = _fact_filters(view, request)
        rows = view.conn.execute(
            f"SELECT {_FACT_COLUMNS} FROM facts AS f WHERE (f.subject_entity_id IN ({marks}) OR f.fact_id IN"
            f" (SELECT x.fact_id FROM fact_entities AS x WHERE x.entity_id IN ({marks}) AND x.role IN ('subject', 'object')))"
            f" AND {' AND '.join(conditions)} ORDER BY f.as_of_epoch DESC, f.fact_id LIMIT ?",
            [*seeds, *seeds, *params, cap],
        ).fetchall()
        main = {row["fact_id"] for row in rows}
        rows += view.conn.execute(
            f"SELECT {_FACT_COLUMNS} FROM facts AS f WHERE f.fact_id IN (SELECT x.fact_id FROM fact_entities AS x"
            f" WHERE x.entity_id IN ({marks})) AND {' AND '.join(conditions)} ORDER BY f.as_of_epoch DESC, f.fact_id LIMIT ?",
            [*seeds, *params, cap],
        ).fetchall()
        seen: set[str] = set()
        for row in rows:
            if row["fact_id"] in seen or not _fact_ok(view, row, request):
                continue
            seen.add(row["fact_id"])
            weight = 2 if row["fact_id"] in main else 1
            score = weight + _words_in(view.fact_content(row), plain)  # 照看不到的叫法换掉了的那一份比（审阅第 2 条）
            scored.append((score, int(row["as_of_epoch"] or 0), "fact", row["fact_id"]))
        conditions, params = view.relation_conditions("r")
        if not request.include_history:
            conditions = [
                *conditions,
                "r.state != 'ended'",
            ]  # 写账时就结束了的；到期日过了的在下面再看（relation_state）
        for row in view.conn.execute(
            f"SELECT {_RELATION_COLUMNS} FROM relations AS r WHERE (r.subject_entity_id IN ({marks})"
            f" OR r.object_entity_id IN ({marks}) OR r.org_entity_id IN ({marks})) AND {' AND '.join(conditions)}"
            " ORDER BY r.as_of_epoch DESC, r.relation_id LIMIT ?",
            [*seeds, *seeds, *seeds, *params, cap],
        ):
            if not _relation_ok(view, row, request):
                continue
            weight = 2 if row["subject_entity_id"] in seeds or row["object_entity_id"] in seeds else 1
            score = weight + _words_in(view.relation_content(row), plain)
            scored.append((score, int(row["as_of_epoch"] or 0), "relation", row["relation_id"]))
    elif plain:
        # 至少对上一半的词才算（一个、两个词的对上一个就算）：一句话里只有一个常见词（“没有”）对得上的，不拿事实凑。
        # 回退原文层照文档还是任一词命中就算（5.1 第 2 步）
        needed = (len(plain) + 1) // 2
        conditions, params = _fact_filters(view, request)
        # 对上几个词先在 SQL 里数（截之前筛）：原样的字里有这个词，或者换掉看不到的叫法以后会有（_gain_facts 挑好的编号）；
        # 换掉以后在 _word_pool 里照换过的那一份再数一遍
        terms: list[str] = []
        term_params: list[object] = []
        for word in plain:
            gains = _gain_facts(view, word)
            if gains:
                terms.append("(f.content LIKE ? ESCAPE '\\' OR f.fact_id IN (SELECT value FROM json_each(?)))")
                term_params += [_like(word), json.dumps(gains)]
            else:
                terms.append("(f.content LIKE ? ESCAPE '\\')")
                term_params.append(_like(word))
        where = f"({' + '.join(terms)}) >= ? AND {' AND '.join(conditions)}"
        for score, said, fact_id in _word_pool(
            view, request, plain, needed, where, [*term_params, needed, *params], cap
        ):
            scored.append((score, said, "fact", fact_id))
    scored.sort(key=lambda one: (-one[0], -one[1], one[2], one[3]))
    return [Hit(kind, item_id, float(score)) for score, _said, kind, item_id in scored]


def _word_pool(
    view: LedgerView, request: SearchRequest, plain: list[str], needed: int, where: str, params: list[object], cap: int
) -> list[tuple[int, int, str]]:
    """没认出实体时按词找的池子：(对上几个词, 最近有人说的时刻, 事实编号)，最近有人说的在前。

    where 是 SQL 里先数的那一关：原样的字里有这个词、或者换掉看不到的叫法以后会有的，够一半（截之前筛）。一页 cap 条，
    最近有人说的先拿；这里照看不到的叫法换掉了的那一份再数一遍（审阅第 2 条），还对得上一半的才算进 cap 条。字里写着看不到
    的叫法、只靠它才对上的那些换掉以后对不上，不占名额（J5.4 复审顺带看到的）：一页满了、算进去的又不够 cap 条，接着上一页
    最后一条往下取一页，最多 MAX_PAGES 页；够了就截。SQL 那一关把换掉以后才对得上的也放进来（审阅 R1），所以挑出来的
    就是“字里看不到的叫法都换过了”时按换过的字数词、最近有人说的那 cap 条，和带着看不到的叫法的有多少条无关（照 J5.4 全文
    那一路）。认不出的两种：跨着换上去的名字的边界凑出来的词；取到 MAX_PAGES 页还不够的，后面的进不来（对上的词更多也进不来，
    前几名可能变），标准错误记一行。时间段在算完名额以后再筛：按时间筛时 cap 是要看的条数，和以前一样，时间段对不上的也占
    名额。"""
    counted: list[tuple[int, int, str, bool]] = []  # (对上几个词, 时刻, 编号, 时间段对不对得上)：算进名额的，先后照 SQL
    after: tuple[object, str] | None = None  # 上一页最后一条（最近有人说的时刻、编号）
    full = False
    for _page in range(MAX_PAGES):
        page_where, page_params = where, list(params)
        if after is not None:  # 接着上一页最后一条往下（先后照 as_of_epoch 新的在前、空的在最后，再按编号）
            moment, last = after
            if moment is None:
                page_where += " AND f.as_of_epoch IS NULL AND f.fact_id > ?"
                page_params.append(last)
            else:
                page_where += (
                    " AND (f.as_of_epoch < ? OR (f.as_of_epoch = ? AND f.fact_id > ?) OR f.as_of_epoch IS NULL)"
                )
                page_params += [moment, moment, last]
        rows = view.conn.execute(
            f"SELECT {_FACT_COLUMNS} FROM facts AS f WHERE {page_where} ORDER BY f.as_of_epoch DESC, f.fact_id LIMIT ?",
            [*page_params, cap],
        ).fetchall()
        if rows:
            after = (rows[-1]["as_of_epoch"], str(rows[-1]["fact_id"]))
        full = len(rows) >= cap
        # 这一页满了（要看够不够、要不要往下取）或者可能截在这一页里，时间段对不上的也要数清楚占不占名额；不然它们怎样都
        # 不影响留下哪几条，不用换名字（和以前一样省事）
        exact = full or len(counted) + len(rows) > cap
        todo = [(row, in_range) for row in rows if (in_range := _fact_ok(view, row, request)) or exact]
        entities = view.facts_entities([row for row, _ in todo])
        for row, in_range in todo:
            score = _words_in(view.fact_content(row, entities[str(row["fact_id"])]), plain)
            if score >= needed:
                counted.append((score, int(row["as_of_epoch"] or 0), str(row["fact_id"]), in_range))
                if len(counted) >= cap:  # 够了：后面的怎样都排不进这 cap 条
                    break
        if not full or len(counted) >= cap:
            break
    if full and len(counted) < cap:
        print(f"javmem 查询：账本视图按词找取到 {MAX_PAGES} 页还不够，这次少几条", file=sys.stderr, flush=True)
    return [(score, said, fact_id) for score, said, fact_id, in_range in counted if in_range]


def _valid_row(view: LedgerView, hit: Hit, request: SearchRequest) -> sqlite3.Row | None:
    """一条名次回账本对一遍：还在、看得到、现行（没开 include_history）、时间对得上。图慢一拍时有对不上的，丢掉。"""
    if hit.kind == "fact":
        conditions, params = _fact_filters(view, request)
        row = view.conn.execute(
            f"SELECT {_FACT_COLUMNS} FROM facts AS f WHERE f.fact_id = ? AND {' AND '.join(conditions)}",
            [hit.id, *params],
        ).fetchone()
        return row if row is not None and _fact_ok(view, row, request) else None
    if hit.kind == "relation":
        conditions, params = view.relation_conditions("r")
        row = view.conn.execute(
            f"SELECT {_RELATION_COLUMNS} FROM relations AS r WHERE r.relation_id = ? AND {' AND '.join(conditions)}",
            [hit.id, *params],
        ).fetchone()
        return row if row is not None and _relation_ok(view, row, request) else None
    return None


def _visible_scopes(view: LedgerView) -> tuple[graphhook.Scope, ...]:
    """这个身份看得到的可见范围：账本里现行的包有的那几种，写法和事实、关系的 scope_* 两列一样（排好序、去了重）。"""
    conditions, params = view.packet_conditions("p")
    scopes = {
        (tuple(sorted(set(json.loads(row[0])))), tuple(sorted(set(json.loads(row[1])))))
        for row in view.conn.execute(
            f"SELECT DISTINCT p.partitions, p.sensitive FROM packets AS p WHERE {' AND '.join(conditions)}", params
        )
    }
    return tuple(sorted(scopes))


_CHUNK = 500  # 按编号查的时候一次多少个（SQLite 一句的参数有上限）


def _hidden_in(view: LedgerView, items: Sequence[tuple[str, str, str]]) -> set[tuple[str, str]]:
    """主图检索交来的几条（哪一样、编号、图里拿去比字、算向量的那段字）里信不过的那几条（graphhook 规矩第 6 条），照账本
    现在的样子算：
    - 账本里没有了、撤回了的（图慢一拍时还在图里，不能让它们占名额：复审第 2 条）；
    - 事实：图里的字和账本现在的不一样（图里的字过时了，旧字里撤回了的名字、词账本已经不认识：复审第 1 条）；
    - 字里写着这个身份看不到的叫法的（view.shown_text 换得动就是有）。叫法只认这一条牵涉的实体的（事实的主体、涉及的，
      关系的两头和代表哪一家），和返回时换名字的是同一套。"""
    ends: dict[tuple[str, str], list[str]] = {}
    current: dict[
        tuple[str, str], str | None
    ] = {}  # 事实：账本里现在的字；关系：None（照图里的算不出来，靠上面撤回那一条）
    gone: set[tuple[str, str]] = set()
    for kind, table, column, columns in (
        ("fact", "facts", "fact_id", "subject_entity_id, content, withdrawn_at"),
        ("relation", "relations", "relation_id", "subject_entity_id, object_entity_id, org_entity_id, withdrawn_at"),
    ):
        ids = sorted({item_id for one, item_id, _ in items if one == kind})
        for start in range(0, len(ids), _CHUNK):
            part = ids[start : start + _CHUNK]
            marks = ", ".join("?" for _ in part)
            for row in view.conn.execute(f"SELECT {column}, {columns} FROM {table} WHERE {column} IN ({marks})", part):
                key = (kind, str(row[0]))
                if row["withdrawn_at"] is not None:
                    gone.add(key)
                if kind == "fact":
                    ends[key] = [str(row["subject_entity_id"])] if row["subject_entity_id"] else []
                    current[key] = str(row["content"] or "")
                else:
                    ends[key] = [
                        str(row[name])
                        for name in ("subject_entity_id", "object_entity_id", "org_entity_id")
                        if row[name]
                    ]
                    current[key] = None
            if kind == "fact":
                for row in view.conn.execute(
                    f"SELECT fact_id, entity_id FROM fact_entities WHERE fact_id IN ({marks})", part
                ):
                    ends.setdefault(("fact", str(row[0])), []).append(str(row[1]))
    found: set[tuple[str, str]] = set()
    for kind, item_id, text in items:
        key = (kind, item_id)
        entities = ends.get(key)
        if entities is None or key in gone:
            found.add(key)
        elif current.get(key) is not None and text != current[key]:
            found.add(key)
        elif text and view.shown_text(text, entities, key) != text:
            found.add(key)
    return found


def raw_hits(view: LedgerView, words: list[str], request: SearchRequest) -> tuple[list[dict[str, Any]], bool]:
    """回退原文层（5.1 第 2 步）：任一词命中就算，按命中的词数排，一样多时新的在前。返回 (这一页, 还有没有下一页)。
    两个字的词候选不多的先找候选（raw.search.short_candidates）：几个词都有索引可走时原文表不用整张读（D196）。"""
    keys = list(dict.fromkeys(key for key in (search_key(word) for word in words) if key))
    if not keys:
        return [], False
    limit = fallback_limit(view.conn)
    pieces = [word_condition(key, short_candidates(view.conn, key, limit)) for key in keys]
    score = " + ".join(f"({sql})" for sql, _ in pieces)
    score_params = [value for _, values in pieces for value in values]
    conditions, params = view.packet_conditions("p")
    conditions = [*conditions, "s.withdrawn_at IS NULL", "(" + " OR ".join(f"({sql})" for sql, _ in pieces) + ")"]
    params = [*params, *score_params]
    for condition, value in (("s.said_at_epoch >= ?", request.time_from), ("s.said_at_epoch < ?", request.time_to)):
        if value is not None:
            conditions.append(condition)
            params.append(value)
    rows = view.conn.execute(
        f"SELECT {SENTENCE_COLUMNS}, ({score}) AS hits"
        " FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        f" WHERE {' AND '.join(conditions)} ORDER BY hits DESC, s.said_at_epoch DESC, s.id DESC LIMIT ? OFFSET ?",
        [*score_params, *params, request.limit + 1, request.offset],
    ).fetchall()
    return [sentence_item(view.conn, row) for row in rows[: request.limit]], len(rows) > request.limit


def _answer_search(view: LedgerView, request: SearchRequest, out: dict[str, Any]) -> dict[str, Any]:
    searcher = graphhook.open_searcher(view.settings, out["library"])
    worker = _prepare(searcher, view, request, out)
    seeds, names = _mentioned(view, request.query)
    words = query_words(request.query, search_dictionary(view), slot=view.identity.name)  # 分词器一个身份留一个
    ledger_hits = _ledger_hits(view, request, words, seeds, names)
    hits: list[Hit] = ledger_hits
    searched = [LEDGER]
    out["degraded"] = [GRAPH]
    if worker is not None:
        worker.join()
    if searcher is not None:
        skipped: list[str] = []
        try:
            hits = list(
                searcher.search(
                    graphhook.GraphRequest(
                        library=out["library"],
                        question=request.query,
                        words=tuple(words),
                        seeds=tuple(seeds),
                        scopes=_visible_scopes(view),
                        partitions=None if request.partitions is None else tuple(request.partitions),
                        time_from=request.time_from,
                        time_to=request.time_to,
                        include_history=request.include_history,
                        as_of=view.as_of,
                        want=request.offset + request.limit + 1 + GRAPH_MARGIN,
                        ledger_hits=tuple(ledger_hits),
                        hidden_in=lambda items: _hidden_in(view, items),
                        skipped=skipped,
                    )
                )
            )
            searched = [GRAPH, LEDGER]
            out["degraded"] = list(dict.fromkeys(skipped))  # 图用上了；少查了的那几路照实说（现在只有 "vector"）
        except graphhook.GraphUnavailable:
            hits = ledger_hits
        except (
            Exception
        ) as error:  # 检索器自己出了想不到的错：照主图连不上办，查询照答，标准错误里记一行种类（不带内容）
            print(f"javmem 查询：主图检索出错（{type(error).__name__}），这次只用账本视图", file=sys.stderr, flush=True)
            hits = ledger_hits
    valid: list[tuple[Hit, sqlite3.Row]] = []
    seen: set[tuple[str, str]] = set()
    for hit in hits:
        if (hit.kind, hit.id) in seen:
            continue
        seen.add((hit.kind, hit.id))
        row = _valid_row(view, hit, request)
        if row is not None:
            valid.append((hit, row))
    if valid:
        page = valid[request.offset : request.offset + request.limit]
        out["items"] = [view.fact_item(row) if hit.kind == "fact" else view.relation_item(row) for hit, row in page]
        # 5.1 第 1 步：主图和账本视图有结果，answered_from 是 graph；翻过头了这一页是空的，照第 3 步写 null（审阅第 6 条）
        out["answered_from"] = GRAPH if out["items"] else None
        more = len(valid) > request.offset + request.limit
    else:
        searched.append(RAW)
        out["items"], more = raw_hits(view, words, request)
        out["answered_from"] = RAW if out["items"] else None
    out["result"] = "hit" if out["items"] else "none"
    if not out["items"]:
        out["not_found"] = not_found("no_match", searched, [])
    out["next_cursor"] = f"c{request.offset + request.limit}" if more else None
    return ordered_result(out)


def memory_search(arguments: Mapping[str, object], *, settings: Settings) -> dict[str, Any]:
    """一句话问题或关键词，查事实和关系；主图和账本视图查不到再查原文层（5.1）。"""
    return run_tool(MEMORY_SEARCH, arguments, settings, parse_search, _answer_search)


def _dictionary_now(view: LedgerView) -> list[str]:
    """切词的词典，一个身份一份：别名表（JAVMEM_LEXICON_FILE）里规矩题 1 下这个身份看得到的名字（它算数的那些组的标准名、
    Bot 名单的标准名）、words（Lexicon.words_for），加上这个身份看得到的别名（javmem.domain.language.segment 说的“账本里看得到的别名”；
    组里别的写法有看得到的出处的，从这里进来）。

    它看不到的名字不放（J5.4 复审顺带看到的；隐私两处的审阅 R5、R6）：一个看不到的名字在不在词典里，切出来不一样、答的
    跟着变，就能试出别名表里有没有它。只看身份、不按入参 partitions 收窄（入参只筛结果；放进来的都是这个身份看得到的）。
    只用来切问话，不拿别名去扩展查询。"""
    lexicon = view.lexicon()
    words = list(lexicon.words_for(view.identity.partitions)) if lexicon is not None else []
    alias_sql, params = view.alias_visible_sql("a", requested=False)
    words.extend(
        str(row[0])
        for row in view.conn.execute(
            f"SELECT DISTINCT a.alias FROM aliases AS a WHERE {alias_sql} ORDER BY a.alias", params
        )
    )
    return words


def _trust_nothing(items: Sequence[tuple[str, str, str]]) -> set[tuple[str, str]]:
    """先做的那个请求的 hidden_in：交来的一律信不过（跟正式请求里没交过的全当信不过一样）。"""
    return {(kind, item_id) for kind, item_id, _ in items}


def _prepare(
    searcher: graphhook.GraphSearcher | None, view: LedgerView, request: SearchRequest, out: dict[str, Any]
) -> threading.Thread | None:
    """主图检索里慢的那几样（连图、算问话的向量）放到旁边一个线程先做（检索器的 prepare，graphhook 说的），这边同时做账本那一路、
    载分词词典（H3.23 第四段：刚起的程序问头一句省约 0.3 秒）。检索器没有 prepare 的，照旧。这里出什么错都不管：检索时照原样
    遇到、照原样办。"""
    prepare = getattr(searcher, "prepare", None)
    if prepare is None:
        return None
    try:
        early = graphhook.GraphRequest(
            library=out["library"],
            question=request.query,
            words=(),
            seeds=(),
            scopes=_visible_scopes(view),
            partitions=None if request.partitions is None else tuple(request.partitions),
            time_from=request.time_from,
            time_to=request.time_to,
            include_history=request.include_history,
            as_of=view.as_of,
            want=0,
            ledger_hits=(),
            hidden_in=_trust_nothing,  # prepare 只连图、算问话的向量；万一拿它去筛，也一条都不放过（审阅 12-14 第 5 条）
        )
    except Exception:  # noqa: BLE001 - 检索时照原样再算一遍、照原样办
        return None

    def run() -> None:
        try:
            prepare(early)
        except Exception:  # noqa: BLE001
            pass

    worker = threading.Thread(target=run, name="javmem-graph-prepare", daemon=True)
    worker.start()
    return worker
