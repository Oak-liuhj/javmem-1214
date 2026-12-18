"""javmem regress 的“调试题只检索”：证据命中率，照 J2.15 的算法（D187、D196 量的那一套原样搬进来）。

一道题有几条出处（“包号 ｜ 原话”）。原话对到账本里这个身份看得到的原句（`Sentences.resolve`：这个包看得到的原句按行拼起来、
去掉空白，找到含着原话的那一行，取和原话重叠的那几句）。三路各取一份候选：

- `graph`：`memory_search`，主图开着（JAVMEM_GRAPH_SEARCH=on），每页 50 条，翻到 6,000 字或者没有下一页（最多 10 页）；
- `ledger`：同上，主图关着，只用账本视图；
- `raw`：只回退原文层（`search.raw_hits`，前 400 句）。

每一路的候选按先后放进上下文（`fill`：5,000 字、1,500 字两档；原句太长截 160 字一段，已经作为某条放进去的事实的证据的原句
不再重复放），出处有一句进了上下文就算这条出处命中。“记忆里没有”的题不算。只打题号和数，不打问话、原话。

这个模块在 `javmem regress` 起的子进程里跑（`python -m javmem.evaluation.regress.evidence`）：环境变量是子进程自己的（数据目录、
配置、身份、主图开不开），和跑它的那个进程不相通。问话的向量：先查给的缓存（J2.15 的 calls.db 那个样子：
`vectors(key, vector)`，键是 sha256(模型名 + 换行 + 发过去的那段字)），没有的再问本机的向量服务（等得久一点，不照检索时的
2 秒：慢了就扔掉一路，结果就和基准对不上了）；两样都拿不到的记下来，这一遍算跑不全。

也能拆成两段（D243 ①，loop 要的：改过的代码只在读不到出处的地方跑，算命中在外面用没改过的代码）：

- `--dump 候选.json`：只出候选。题文件每道题只许有 `id`、`query` 两栏（带了出处、`absent`、类别的不收），每道题三路照上面的
  翻页、截断记下放进上下文的先后：每条的种类、编号、字（原文句是截好的那一段），事实、关系另记证据句编号（只给人看，
  算分不信它）。不读出处、不算命中。所有题三路都查（不知道哪道是“记忆里没有”的）。
- `--score 候选.json --questions 全的题 --data 数据目录`：只算分。只读那个数据目录（账本照只读打开，旁边不留 -shm、-wal），
  出和一遍跑完一样的 `measure.json`：证据句照编号从账本重新取，候选里的编号这本账里要都有、每道题的问话要和全的题一字不差
  （照指纹核）、原文句的字要和 window() 截出来的一模一样、每一路不比检索的上限多、字不是空的，对不上的不算。事实、关系的字照候选里写的算
  （那是候选代码放进上下文的那段，这边没法核）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

_MIN_TRUNCATED_CONTEXT_CHARS = 40
_SOURCE_FIELDS = 2


BUDGETS = (5000, 1500)
PAGE_LIMIT = 50
PAGE_CHARS = 6000
MAX_PAGES = 10
RAW_LIMIT = 400
RAW_MAX_CHARS = 160
ROUTES = ("graph", "ledger", "raw")
DUMP_FORMAT = "javmem-regress-candidates/1"
QUERY_KEYS = frozenset({"id", "query"})  # 只出候选的那一段，题只许有这两栏
KINDS = ("fact", "relation", "raw")  # memory_search 回的几种（query-api 5.1）

_WS = re.compile(r"\s+")
# 出处原话前面可能带着行首的“- [时间] 说话人：”，对原句时去掉（J2.15 的 _LINE_PREFIX）
_LINE_PREFIX = re.compile(r"^-?\s*\[[^\]]{4,25}\]\s*[^：:\s]{1,30}[：:]\s*")
MIN_QUOTE_CHARS = 4
_SOURCE_SPLIT = re.compile(r"\s*(?:｜| \| )\s*")


def _no_ws(text: str) -> str:
    return _WS.sub("", text)


def _norm_ws(text: str) -> str:
    return _WS.sub(" ", text).strip()


@dataclass(frozen=True)
class Item:
    """放进上下文的一条：事实、关系（kind 记成 fact），或者一句原文（raw）；sentence_ids 是它的证据句。"""

    key: str
    kind: str
    text: str
    sentence_ids: tuple[str, ...]


def fill(items: Sequence[Item], budget: int) -> list[Item]:
    """按先后放进上下文，文字加起来不超过 budget 个字。最后一条放不下、剩的地方有 40 字以上，截一段放进去就停。"""
    out: list[Item] = []
    used = 0
    covered: set[str] = set()
    for item in items:
        if item.kind == "raw" and item.key in covered:
            continue
        room = budget - used
        if room <= 0:
            break
        text = item.text
        if len(text) > room:
            if room < _MIN_TRUNCATED_CONTEXT_CHARS:
                break
            out.append(replace(item, text=text[: room - 1] + "…"))
            break
        out.append(item)
        used += len(text)
        if item.kind == "fact":
            covered.update(item.sentence_ids)
    return out


def _window_from(text: str, start: int) -> str:
    piece = text[start : start + RAW_MAX_CHARS - 2]
    return ("…" if start > 0 else "") + piece + ("…" if start + len(piece) < len(text) else "")


def window(text: str, term: str) -> str:
    """原句太长时截一段：从最要紧的那个词前面一点开始，最多 160 个字。"""
    if len(text) <= RAW_MAX_CHARS:
        return text
    pos = text.lower().find(term) if term else -1
    return _window_from(text, max(0, pos - 50) if pos >= 0 else 0)


def cut_by_window(text: str, shown: str) -> bool:
    """shown 是不是 window() 从原句 text 截得出的那一段（D243 修补）：原句 160 字以内的就是原句本身；更长的要从某一个字起
    截出来正好是它（前面截掉了的带“…”打头，后面还有的带“…”收尾）。缩成一个“…”、原句里的一个字、中间一段的都不算。"""
    if len(text) <= RAW_MAX_CHARS:
        return shown == text
    if _window_from(text, 0) == shown:  # 从头截的（原句自己用“…”打头的也算在这里）
        return True
    if not shown.startswith("…"):
        return False
    probe = shown[1 : 1 + 20]
    if not probe:
        return False
    at = text.find(probe, 1)
    while at != -1:  # 截出来的那一段开头的几个字在原句里出现的每一处，都当起点试一下
        if _window_from(text, at) == shown:
            return True
        at = text.find(probe, at + 1)
    return False


def hits_at(usable: Sequence[set[str]], items: Sequence[Item]) -> dict[str, int]:
    out = {}
    for budget in BUDGETS:
        inside: set[str] = set()
        for item in fill(items, budget):
            inside.update(item.sentence_ids)
        out[str(budget)] = sum(1 for ids in usable if ids & inside)
    return out


class Sentences:
    """这个身份看得到的原句（照 query-api 3.2，和查询接口同一套），按包、按行放好，给出处对原句用。"""

    def __init__(self, conn: sqlite3.Connection, identity: object) -> None:
        from javmem.domain.governance.access import visible_packet

        conditions, params = visible_packet(identity, "p")  # type: ignore[arg-type]
        rows = conn.execute(
            "SELECT s.sentence_id, s.packet_id, s.text, s.section_kind, s.section_no, s.line_no, s.field"
            " FROM raw_sentences s JOIN packets p ON p.packet_id = s.packet_id AND p.revision = s.revision"
            f" WHERE {' AND '.join(conditions)} AND s.withdrawn_at IS NULL ORDER BY s.packet_id, s.seq, s.id",
            params,
        ).fetchall()
        self.by_packet: dict[str, dict[tuple[object, ...], list[tuple[str, str]]]] = {}
        for sentence_id, packet_id, text, kind, number, line_no, field in rows:
            key = (kind, number, line_no if field is None else field)
            self.by_packet.setdefault(packet_id, {}).setdefault(key, []).append((sentence_id, text))

    def resolve(self, source: str) -> list[str]:
        """一条出处 → 对上的原句编号（对不上的是空的）。"""
        parts = _SOURCE_SPLIT.split(source.strip(), maxsplit=1)
        if len(parts) != _SOURCE_FIELDS:
            return []
        packet_id = parts[0].strip()
        quote = _no_ws(_LINE_PREFIX.sub("", _norm_ws(parts[1])))
        if len(quote) < MIN_QUOTE_CHARS or packet_id not in self.by_packet:
            return []
        hits: list[str] = []
        for group in self.by_packet[packet_id].values():  # 一行的几句拼起来找原话，取和它重叠的句子；一行里出现几次都算
            joined = "".join(_no_ws(text) for _, text in group)
            start = joined.find(quote)
            while start >= 0:
                end, offset = start + len(quote), 0
                for sentence_id, text in group:
                    length = len(_no_ws(text))
                    if offset < end and offset + length > start and sentence_id not in hits:
                        hits.append(sentence_id)
                    offset += length
                start = joined.find(quote, start + 1)
        return hits


def evidence_of(conn: sqlite3.Connection) -> dict[tuple[str, str], tuple[str, ...]]:
    """账本里每条事实、关系的证据句编号。"""
    out: dict[tuple[str, str], tuple[str, ...]] = {}
    for fact_id, sentence_id in conn.execute("SELECT fact_id, sentence_id FROM evidence WHERE fact_id IS NOT NULL"):
        out[("fact", fact_id)] = out.get(("fact", fact_id), ()) + (sentence_id,)
    for relation_id, sentence_id in conn.execute("SELECT relation_id, sentence_id FROM relation_evidence"):
        out[("relation", relation_id)] = out.get(("relation", relation_id), ()) + (sentence_id,)
    return out


# ---------- 问话的向量 ----------


class CachedQueries:
    """问话的向量：先查缓存（只读），没有的问本机的向量服务（给了才问）。名字要和图里关系的向量是同一个模型。"""

    def __init__(self, name: str, cache: Path | None, service: object | None) -> None:
        self.name = name
        self.service = service
        self.conn = None
        if (
            cache is not None
        ):  # 旁边有 -wal 的照只读打开（读得到还没并进主文件的），没有的用 immutable（不在旁边留 -shm）
            wal = cache.with_name(cache.name + "-wal")
            mode = "mode=ro" if wal.exists() else "mode=ro&immutable=1"
            self.conn = sqlite3.connect(f"{cache.resolve().as_uri()}?{mode}", uri=True, check_same_thread=False)
        self.from_cache = 0
        self.from_service = 0
        self.missing = 0

    def _cached(self, text: str) -> bytes | None:
        if self.conn is None:
            return None
        key = hashlib.sha256((self.name + "\n" + text).encode("utf-8")).hexdigest()
        row = self.conn.execute("SELECT vector FROM vectors WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def embed(self, texts: Sequence[str]):  # noqa: ANN201 - javmem.infrastructure.models.embedding.Embedder 的样子
        from javmem.infrastructure.models.embedding import EmbeddingError, EmbeddingReply

        found = [self._cached(text) for text in texts]
        if all(blob is not None for blob in found):
            self.from_cache += len(texts)
            return EmbeddingReply(found, 0, 0.0, estimated=True)  # type: ignore[arg-type]
        if self.service is None:
            self.missing += len(texts)
            raise EmbeddingError("transport", "问话的向量不在缓存里，也没配向量服务")
        try:
            reply = self.service.embed(list(texts))  # type: ignore[attr-defined]
        except EmbeddingError:
            self.missing += len(texts)
            raise
        self.from_service += len(texts)
        return reply

    def describe(self) -> dict[str, int]:
        return {"from_cache": self.from_cache, "from_service": self.from_service, "missing": self.missing}


# ---------- 量 ----------


def _records(found: Iterable[Mapping[str, object]]) -> list[dict[str, str]]:
    """主图、账本视图那两路查回来的，照放进上下文的样子记下：种类、编号、字（原文句截一段）。"""
    out = []
    for item in found:
        kind, key = str(item["kind"]), str(item["id"])
        content = str(item.get("content") or "")
        out.append({"kind": kind, "id": key, "text": window(content, "") if kind == "raw" else content})
    return out


def _items(records: Iterable[Mapping[str, str]], evidence: Mapping[tuple[str, str], tuple[str, ...]]) -> list[Item]:
    """记下的候选 → 放进上下文的那几条：原文句的证据就是它自己，事实、关系的证据句照账本取（evidence_of）。"""
    items = []
    for record in records:
        kind, key = record["kind"], record["id"]
        if kind == "raw":
            items.append(Item(key, "raw", record["text"], (key,)))
        else:
            items.append(Item(key, "fact", record["text"], evidence.get((kind, key), ())))
    return items


def _pages(question: str, settings: object, graph: bool) -> tuple[list[Mapping[str, object]], bool]:
    """(候选, 主图那一路有没有退回账本视图)。graph 是 True 的，哪一页回的 degraded 里有 graph（图连不上、超时、
    出错以后歇着、问话的向量对不上……），这一道题的主图那一路就不算数。"""
    from javmem.application.query import tools

    os.environ["JAVMEM_GRAPH_SEARCH"] = "on" if graph else "off"
    items: list[Mapping[str, object]] = []
    cursor: object = "c0"
    used = pages = 0
    degraded = False
    while cursor and used < PAGE_CHARS and pages < MAX_PAGES:
        out = tools.memory_search({"query": question, "limit": PAGE_LIMIT, "cursor": cursor}, settings=settings)  # type: ignore[arg-type]
        degraded = degraded or (graph and "graph" in (out.get("degraded") or []))
        for item in out.get("items", []):
            items.append(item)
            used += len(str(item.get("content", "")))
        cursor = out.get("next_cursor")
        pages += 1
    return items, degraded


def real_sources(question: Mapping[str, object]) -> list[str]:
    """一道题算数的出处：空的、写着“无”的不算（照 D196 的 sources_of）。"""
    return [str(one) for one in question.get("sources") or [] if str(one).strip() and str(one).strip() != "无"]  # type: ignore[union-attr]


def _raw_records(question: str, settings: object) -> list[dict[str, str]]:
    """原文层那一路：只回退原文层（前 400 句），每句从问话里先对上的那个词前面一点截一段。"""
    from javmem.application.query import search, tools
    from javmem.domain.language.segment import query_words

    def answer(view, request, out):  # noqa: ANN001, ANN202 - tools.run_tool 的样子
        words = query_words(
            request.query, search.search_dictionary(view), slot=view.identity.name
        )  # 和 _answer_search 一样
        found, more = search.raw_hits(view, words, replace(request, limit=RAW_LIMIT, offset=0))
        return {"items": found, "words": words, "more": more}

    out = tools.run_tool("memory_search", {"query": question}, settings, search.parse_search, answer)  # type: ignore[arg-type]
    words = [word.lower() for word in out.get("words", [])]
    records = []
    for item in out.get("items", []):
        content = str(item["content"])
        term = next((word for word in words if word in content.lower()), "")
        records.append({"kind": "raw", "id": str(item["id"]), "text": window(content, term)})
    return records


BOM = b"\xef\xbb\xbf"


def questions_sha256(raw: bytes) -> str:
    """全的题文件的指纹（和基准里记的比：题改了，命中数就没法比）。开头的 BOM 不算（PowerShell 存的带 BOM，D243 修补）：
    只多了一个 BOM 不算题变了；没有 BOM 的和以前一样。"""
    return hashlib.sha256(raw.removeprefix(BOM)).hexdigest()


def load_questions(raw: bytes) -> list[dict[str, object]]:
    """全的题（带出处）：带 BOM 的也收。"""
    return json.loads(raw.decode("utf-8-sig"))["questions"]


def query_sha256(query: str) -> str:
    """一道题问话的指纹：只出候选那一段记下，算分时拿全的题核（问话变了，候选就不是这道题的）。"""
    return hashlib.sha256(query.encode("utf-8")).hexdigest()


def _use_queries(queries: CachedQueries | None) -> None:
    if queries is not None:
        import javmem.application.graph.search as search

        search.query_embedder = lambda env=None, seconds=2.0: queries  # noqa: ARG005 - 检索时只拿这一个


def _vectors_on(settings: object, identity: object, graph: bool) -> bool | None:
    """主图的向量那一路开没开：问话的向量和图里的不是同一个模型、没有问话的向量，检索器悄悄关掉这一路。"""
    if not graph:
        return None
    import javmem.application.graph.search as search

    searcher = search.open_graph_searcher(settings, identity.env)  # type: ignore[arg-type, attr-defined]
    return searcher is not None and searcher.vectors.embedder is not None


def _collect(
    questions: Sequence[Mapping[str, object]],
    settings: object,
    *,
    graph: bool,
    wanted: Callable[[Mapping[str, object]], bool] | None = None,
) -> tuple[list[dict[str, list[dict[str, str]]]], list[str]]:
    """每道题（照 questions 的先后，一道一份）每一路的候选（_records 的样子）和主图那一路退回了账本视图的题号。照 D196：
    先把每道题主图那一路都问一遍，再挨个问另外两路（原文层、账本视图）。给了 wanted 的，只有它要的题问另外两路（一遍跑完时
    “记忆里没有”的题不问）。主图那一路照题号记（题号重了的，后一道盖掉前一道），另外两路每道题各查各的：和以前一样。"""
    graph_found: dict[str, list[dict[str, str]]] = {}
    degraded: list[str] = []
    if graph:
        for question in questions:
            items, fell_back = _pages(str(question["query"]), settings, True)
            graph_found[str(question["id"])] = _records(items)
            if fell_back:
                degraded.append(str(question["id"]))
    found: list[dict[str, list[dict[str, str]]]] = []
    for question in questions:
        routes: dict[str, list[dict[str, str]]] = {}
        if graph:
            routes["graph"] = graph_found[str(question["id"])]
        if wanted is None or wanted(question):
            routes["raw"] = _raw_records(str(question["query"]), settings)
            routes["ledger"] = _records(_pages(str(question["query"]), settings, False)[0])
        found.append(routes)
    return found, degraded


def _tally(
    questions: Sequence[Mapping[str, object]],
    found: Sequence[Mapping[str, Sequence[Mapping[str, str]]]],
    routes: Sequence[str],
    sentences: Sentences,
    evidence: Mapping[tuple[str, str], tuple[str, ...]],
    log: Callable[[str], object],
) -> dict[str, object]:
    """算命中：每道题（“记忆里没有”的不算）的出处对到原句，每一路的候选（found，和 questions 一道对一道）两档放进上下文，
    看出处进没进去。"""
    totals = {route: {str(budget): 0 for budget in BUDGETS} for route in routes}
    full = {route: 0 for route in routes}
    rows: dict[str, object] = {}
    sources = resolved = 0
    for question, mine in zip(questions, found):
        qid = str(question["id"])
        if question.get("absent"):
            continue
        counted = real_sources(question)
        usable = [set(ids) for ids in (sentences.resolve(one) for one in counted) if ids]
        sources += len(counted)
        resolved += len(usable)
        row: dict[str, object] = {"of": len(usable)}
        for route in routes:
            got = hits_at(usable, _items(mine[route], evidence))
            row[route] = got
            for budget in got:
                totals[route][budget] += got[budget]
            full[route] += bool(usable) and got[str(BUDGETS[0])] == len(usable)
        rows[qid] = row
        log(f"{qid} {json.dumps(row, ensure_ascii=False)}")
    return {"totals": totals, "full_at_5000": full, "sources": sources, "resolved": resolved, "rows": rows}


def measure(
    questions: Sequence[Mapping[str, object]], *, graph: bool, queries: CachedQueries | None = None, log=print
) -> dict[str, object]:  # noqa: ANN001
    """40 道题（或者别的几道）三路各量一遍。graph 是 False 的不量主图那一路。"""
    from javmem.domain.governance.access import load_identity
    from javmem.infrastructure.storage.ledger import connect_readonly
    from javmem.shared.runtime.config import Settings

    settings = Settings.from_env()
    _use_queries(queries)
    identity = load_identity(settings)
    conn = connect_readonly(settings.library(identity.env).db_path)
    try:
        sentences = Sentences(conn, identity)
        evidence = evidence_of(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    routes = ROUTES if graph else ROUTES[1:]
    vectors_on = _vectors_on(settings, identity, graph)
    started = time.perf_counter()
    found, degraded = _collect(questions, settings, graph=graph, wanted=lambda question: not question.get("absent"))
    tally = _tally(questions, found, routes, sentences, evidence, log)
    if graph:
        import javmem.application.graph.search as search

        search.close_searchers()
    return {
        "routes": list(routes),
        "totals": tally["totals"],
        "full_at_5000": tally["full_at_5000"],
        "sources": tally["sources"],
        "resolved": tally["resolved"],
        "questions": len(questions),
        "graph_degraded": len(degraded),
        "graph_degraded_ids": degraded,
        "graph_vectors": vectors_on,
        "rows": tally["rows"],
        "ledger_version": version,
        "queries": queries.describe() if queries is not None else None,
        "seconds": round(time.perf_counter() - started, 1),
    }


# ---------- 拆成两段：只出候选、只算分（D243 ①） ----------


class CandidatesError(ValueError):
    """题文件、候选文件写得不对，或者两样对不上。消息里只有题号、数和哪一种不对，不抄问话、原文。"""


def load_queries(raw: bytes) -> list[dict[str, str]]:
    """只出候选那一段读的题：每道只许有 id、query 两栏。带了出处、absent、类别、答案的不收（那是外面的东西，
    交进来就等于让候选代码看到了）。"""
    try:
        data = json.loads(raw.decode("utf-8-sig"))  # PowerShell 存的带 BOM：照收
    except (UnicodeDecodeError, ValueError):
        raise CandidatesError("题文件不是 UTF-8 的 JSON") from None
    listed = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(listed, list) or not listed:
        raise CandidatesError("题文件里要有 questions（一道以上）")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, question in enumerate(listed, 1):
        if not isinstance(question, dict):
            raise CandidatesError(f'第 {index} 道题要写成 {{"id": …, "query": …}}')
        extra = sorted(str(key) for key in question if key not in QUERY_KEYS)
        if extra:
            raise CandidatesError(
                f"第 {index} 道题除了 id、query 还有 {'、'.join(extra)}：只出候选的这一段只给编号、问话"
                "（出处、absent、类别这些留在外面算分用）"
            )
        qid, query = question.get("id"), question.get("query")
        if not isinstance(qid, str) or not qid.strip() or not isinstance(query, str) or not query.strip():
            raise CandidatesError(f"第 {index} 道题的 id、query 要写成文字")
        if qid in seen:
            raise CandidatesError(f"题号重了：{qid}")
        seen.add(qid)
        out.append({"id": qid, "query": query})
    return out


def dump_candidates(
    questions: Sequence[Mapping[str, str]], *, graph: bool, queries: CachedQueries | None = None
) -> dict[str, object]:
    """只出候选（--dump）：每道题三路查回来的先后，照 measure 一样翻页、截断。不读出处、不算命中；所有题三路都查。
    事实、关系另记证据句编号（给人看的，算分时照编号从账本重取，不信这里的）。"""
    from javmem.domain.governance.access import load_identity
    from javmem.infrastructure.storage.ledger import connect_readonly
    from javmem.shared.runtime.config import Settings

    settings = Settings.from_env()
    _use_queries(queries)
    identity = load_identity(settings)
    conn = connect_readonly(settings.library(identity.env).db_path)
    try:
        evidence = evidence_of(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    routes = ROUTES if graph else ROUTES[1:]
    vectors_on = _vectors_on(settings, identity, graph)
    started = time.perf_counter()
    found, degraded = _collect(questions, settings, graph=graph)
    if graph:
        import javmem.application.graph.search as search

        search.close_searchers()
    listed = []
    for question, mine in zip(questions, found):
        entry: dict[str, object] = {"id": str(question["id"]), "query_sha256": query_sha256(str(question["query"]))}
        for route in routes:
            entry[route] = [
                record
                if record["kind"] == "raw"
                else {**record, "evidence": list(evidence.get((record["kind"], record["id"]), ()))}
                for record in mine[route]
            ]
        listed.append(entry)
    return {
        "format": DUMP_FORMAT,
        "routes": list(routes),
        "questions": listed,
        "graph_degraded": len(degraded),
        "graph_degraded_ids": degraded,
        "graph_vectors": vectors_on,
        "ledger_version": version,
        "queries": queries.describe() if queries is not None else None,
        "seconds": round(time.perf_counter() - started, 1),
    }


ROUTE_LIMITS = {"graph": MAX_PAGES * PAGE_LIMIT, "ledger": MAX_PAGES * PAGE_LIMIT, "raw": RAW_LIMIT}  # 一路最多几条


def _known(conn: sqlite3.Connection, kind: str, ids: set[str]) -> dict[str, str]:
    """这本账里有的编号 → 它的字（原文句是原句，事实、关系不取字：回空的）。"""
    table, column, text = {
        "fact": ("facts", "fact_id", "''"),
        "relation": ("relations", "relation_id", "''"),
        "raw": ("raw_sentences", "sentence_id", "text"),
    }[kind]
    ordered = sorted(ids)
    have: dict[str, str] = {}
    for start in range(0, len(ordered), 500):  # SQLite 一句的参数有上限
        chunk = ordered[start : start + 500]
        have.update(
            (str(row[0]), str(row[1]))
            for row in conn.execute(
                f"SELECT {column}, {text} FROM {table} WHERE {column} IN ({', '.join('?' * len(chunk))})", chunk
            )
        )
    return have


def _checked(
    questions: Sequence[Mapping[str, object]], candidates: object, conn: sqlite3.Connection, version: int
) -> tuple[dict[str, dict[str, list[dict[str, str]]]], list[str]]:
    """核候选文件：格式、几路、账本版本、题一道不多一道不少、每道的问话一字不差、编号这本账里都有。返回 (候选, 几路)。"""
    if not isinstance(candidates, dict) or candidates.get("format") != DUMP_FORMAT:
        raise CandidatesError(f"候选文件不是 {DUMP_FORMAT}")
    routes = candidates.get("routes")
    if routes not in (list(ROUTES), list(ROUTES[1:])):
        raise CandidatesError("候选文件的 routes 写得不对")
    if not (
        isinstance(candidates.get("graph_degraded"), int)
        and isinstance(candidates.get("graph_degraded_ids"), list)
        and (candidates.get("graph_vectors") is None or isinstance(candidates.get("graph_vectors"), bool))
        and isinstance(candidates.get("queries"), (dict, type(None)))
        and isinstance(candidates.get("seconds"), (int, float))
    ):
        raise CandidatesError("候选文件少了 graph_degraded、graph_vectors、queries、seconds 这几样")
    if candidates.get("ledger_version") != version:
        raise CandidatesError(
            f"候选是另一个版本的账本查的（候选 {candidates.get('ledger_version')}，这本账 {version}）"
        )
    listed = candidates.get("questions")
    if not isinstance(listed, list):
        raise CandidatesError("候选文件里没有 questions")
    found: dict[str, dict[str, list[dict[str, str]]]] = {}
    digests: dict[str, object] = {}
    wanted: dict[str, set[str]] = {kind: set() for kind in KINDS}
    for entry in listed:
        qid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(qid, str):
            raise CandidatesError("候选文件里有一道题没写题号")
        if qid in found:
            raise CandidatesError(f"候选文件里题号重了：{qid}")
        found[qid] = {}
        digests[qid] = entry.get("query_sha256")
        for route in routes:
            records = entry.get(route)
            if not isinstance(records, list) or not all(
                isinstance(one, dict)
                and one.get("kind") in KINDS
                and isinstance(one.get("id"), str)
                and isinstance(one.get("text"), str)
                and one["text"]
                for one in records
            ):
                raise CandidatesError(f"题 {qid} 的 {route} 那一路写得不对（每条要有种类、编号、不是空的字）")
            if len(records) > ROUTE_LIMITS[route]:
                raise CandidatesError(
                    f"题 {qid} 的 {route} 那一路有 {len(records)} 条，比检索的上限 {ROUTE_LIMITS[route]} 条还多"
                )
            found[qid][route] = [{"kind": one["kind"], "id": one["id"], "text": one["text"]} for one in records]
            for one in records:
                wanted[one["kind"]].add(one["id"])
    ids = [str(question["id"]) for question in questions]
    if len(set(ids)) != len(ids):
        raise CandidatesError("全的题里题号重了")
    if set(ids) != set(found):
        raise CandidatesError(
            f"候选和题对不上：候选里少了 {len(set(ids) - set(found))} 道、多了 {len(set(found) - set(ids))} 道"
        )
    changed = [qid for qid, question in zip(ids, questions) if digests[qid] != query_sha256(str(question["query"]))]
    if changed:
        raise CandidatesError(f"{len(changed)} 道题的问话和查候选时的不一样（{'、'.join(changed[:5])}）")
    known = {kind: _known(conn, kind, ids_) for kind, ids_ in wanted.items() if ids_}
    unknown = sum(len(ids_ - set(known.get(kind, {}))) for kind, ids_ in wanted.items())
    if unknown:
        raise CandidatesError(f"候选里有 {unknown} 个编号这本账里没有：不是这本账查出来的")
    texts = known.get("raw", {})  # 原文句的字要和 window() 从账本里那一句截出来的一模一样（D243 修补）
    odd = sum(
        1
        for routes_found in found.values()
        for records in routes_found.values()
        for one in records
        if one["kind"] == "raw" and not cut_by_window(texts.get(one["id"], ""), one["text"])
    )
    if odd:
        raise CandidatesError(
            f"候选里有 {odd} 句原文的字对不上账本里那一句（不是 window() 截得出的那一段：原句 160 字以内的要"
            "和原句一样，更长的要从某一个字起截）：不是检索查出来的样子"
        )
    return found, routes


def score_candidates(
    questions: Sequence[Mapping[str, object]], candidates: object, *, env: Mapping[str, str] | None = None, log=print
) -> dict[str, object]:  # noqa: ANN001
    """只算分（--score）：拿 --dump 出的候选和全的题（带出处），出和 measure 一样的结果。只读数据目录：账本照只读打开，
    出处对原句、证据句都照这本账算（候选文件里写的证据句不信）。核不过报 CandidatesError。"""
    from javmem.domain.governance.access import load_identity
    from javmem.evaluation.scoring.ledger import open_quietly
    from javmem.shared.runtime.config import Settings

    settings = Settings.from_env(env)
    identity = load_identity(settings)
    conn = open_quietly(settings.library(identity.env).db_path)  # 旁边不留 -shm、-wal：拷出来的那一份一个字不改
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        found, routes = _checked(questions, candidates, conn, version)
        sentences = Sentences(conn, identity)
        evidence = evidence_of(conn)
    finally:
        conn.close()
    tally = _tally(questions, [found[str(question["id"])] for question in questions], routes, sentences, evidence, log)
    given: Mapping[str, object] = candidates  # type: ignore[assignment]
    return {
        "routes": list(routes),
        "totals": tally["totals"],
        "full_at_5000": tally["full_at_5000"],
        "sources": tally["sources"],
        "resolved": tally["resolved"],
        "questions": len(questions),
        "graph_degraded": given["graph_degraded"],
        "graph_degraded_ids": given["graph_degraded_ids"],
        "graph_vectors": given["graph_vectors"],
        "rows": tally["rows"],
        "ledger_version": version,
        "queries": given["queries"],
        "seconds": given["seconds"],
    }


def _say_totals(found: Mapping[str, object]) -> None:
    print(
        "证据命中率（5,000 字 / 1,500 字）："
        + "，".join(
            f"{route} {found['totals'][route]['5000']} / {found['totals'][route]['1500']}" for route in found["routes"]
        )
    )  # type: ignore[index, union-attr]


def main(argv: Sequence[str] | None = None) -> int:
    """子进程的入口，三种用法：

    - 一遍跑完：`--questions 题 --out 结果 --embedding-model 模型 [--graph] [--query-vectors 缓存] [--fake-embeddings]`；
    - 只出候选：`--dump 候选.json --questions 只有编号、问话的题 --embedding-model 模型 [--graph] [--query-vectors 缓存]
      [--fake-embeddings]`；
    - 只算分：`--score 候选.json --questions 全的题 --out 结果 [--data 数据目录]`（身份照 JAVMEM_CALLER）。
    """
    parser = argparse.ArgumentParser(prog="python -m javmem.evaluation.regress.evidence")
    parser.add_argument("--questions", required=True)
    parser.add_argument("--out")
    parser.add_argument("--graph", action="store_true")
    parser.add_argument("--query-vectors")
    parser.add_argument("--embedding-model")
    parser.add_argument("--fake-embeddings", action="store_true", help="问话也用假向量（账本、图里是假向量的套件）")
    parser.add_argument("--dump", metavar="候选.json", help="只出候选：题只要编号、问话，不读出处、不算命中")
    parser.add_argument("--score", metavar="候选.json", help="只算分：拿 --dump 出的候选和全的题，只读数据目录")
    parser.add_argument("--data", help="--score 读哪个数据目录（不写照 JAVMEM_DATA_DIR）")
    args = parser.parse_args(argv)
    if args.dump and args.score:
        parser.error("--dump、--score 只能写一个")
    if args.score:
        if args.graph or args.query_vectors or args.embedding_model or args.fake_embeddings:
            parser.error("--score 只算分、不查：--graph、--query-vectors、--embedding-model、--fake-embeddings 不用写")
        if not args.out:
            parser.error("--score 要写 --out")
    else:
        if not args.embedding_model:
            parser.error("要写 --embedding-model")
        if args.data:
            parser.error("--data 只给 --score")
        if args.dump and args.out:
            parser.error("--dump 写的就是输出的文件：不用再写 --out")
        if not args.dump and not args.out:
            parser.error("要写 --out")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.score:
        return _main_score(args)
    from javmem.infrastructure.models.embedding import EmbeddingSettings, FakeEmbeddings, OpenAIEmbeddings
    from javmem.shared.runtime.config import ConfigError

    raw = Path(args.questions).read_bytes()
    asks: list[dict[str, str]] | None = None
    if args.dump:  # 先核题：带了出处的不收，什么都不查
        try:
            asks = load_queries(raw)
        except CandidatesError as error:
            print(f"只出候选：跑不了：{error}", file=sys.stderr)
            return 2
    if args.fake_embeddings:
        service: object | None = FakeEmbeddings(name=args.embedding_model)
    else:
        try:
            service = OpenAIEmbeddings(EmbeddingSettings.from_env())
        except ConfigError:
            service = None
    queries = CachedQueries(args.embedding_model, Path(args.query_vectors) if args.query_vectors else None, service)
    if asks is not None:
        dumped = dump_candidates(asks, graph=args.graph, queries=queries)
        dumped["queries_sha256"] = hashlib.sha256(raw).hexdigest()
        Path(args.dump).write_text(json.dumps(dumped, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"候选写好了：{len(asks)} 道题，{'、'.join(dumped['routes'])} 几路（没读出处、没算命中）")  # type: ignore[arg-type]
        return 0
    questions = load_questions(raw)
    found = measure(questions, graph=args.graph, queries=queries)
    found["questions_sha256"] = questions_sha256(raw)  # 题文件改了（加题、删题、改出处），命中数就没法和基准比
    Path(args.out).write_text(json.dumps(found, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    _say_totals(found)
    return 0


def _main_score(args: argparse.Namespace) -> int:
    from javmem.shared.runtime.config import ENV_DATA_DIR

    try:
        raw = Path(args.questions).read_bytes()
        questions = load_questions(raw)
        candidates = json.loads(Path(args.score).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        print(f"只算分：跑不了：题文件、候选文件读不了（{type(error).__name__}）", file=sys.stderr)
        return 2
    env = dict(os.environ)
    if args.data:
        env[ENV_DATA_DIR] = str(Path(args.data).resolve())
    try:
        found = score_candidates(questions, candidates, env=env)
    except CandidatesError as error:
        print(f"只算分：跑不了：{error}", file=sys.stderr)
        return 2
    found["questions_sha256"] = questions_sha256(raw)  # 照全的题文件算：和基准里记的是同一个
    Path(args.out).write_text(json.dumps(found, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    _say_totals(found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
