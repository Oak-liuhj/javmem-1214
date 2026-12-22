"""提速的网（H3.23 第四段，报告“提速-做法”第一处小改）：主图向量那一路的两条查询（javmem.application.graph.search 的 _FACT_VECTOR、
_RELATION_VECTOR）改写以前，先把现在的写法原样抄一份当标准（REFERENCE_*）。往后不管怎么改写，在真图上跟它比：

- 每一回取到几条（fetched）一样；
- 留下哪几条、连余弦、时间、字（kept）一字不差；
- “取到的里面最低的低没低过门槛 θ”一样（停不停照它）。取到上限的那一回（vector_max）本来就停，不比。

要真的 Neo4j（JAVMEM_TEST_NEO4J_URI、_PASSWORD，跟 test_graph_neo4j 一样），没有就跳过；只清空的、或者测试自己放过标记的图。
向量、名字、字都是编的：照几句“问话”的向量造事实和关系，余弦有意落在门槛前后（索引给的近似分和准的余弦差千分之几，最容易
走样的就是这一圈）；可见范围、被替代、时间段、结束了的、暂停的都随机摆。
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterator

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_graph_neo4j import PASSWORD, URI, _target, neo_ready  # noqa: F401 - 夹具

from javmem.application.graph import search as gs
from javmem.infrastructure.graph import neo
from javmem.infrastructure.models.embedding import EMBEDDING_DIM

pytestmark = pytest.mark.skipif(not (URI and PASSWORD), reason="没给测试用的 Neo4j（JAVMEM_TEST_NEO4J_URI、_PASSWORD）")

# ---------- 现在的写法，原样抄一份 ----------

REFERENCE_FACT_VECTOR = f"""
CALL db.index.vector.queryNodes('jm_fact_vector', $k, $vector) YIELD node AS f
WITH f, 2 * vector.similarity.cosine(f.vector, $vector) - 1 AS cos
WITH f, cos, cos >= $theta AND {gs.fact_filter('f')} AS keep
RETURN count(*) AS fetched, min(cos) AS lowest,
       collect(CASE WHEN keep THEN [f.id, cos, f.as_of_epoch, f.content] END) AS kept
"""

REFERENCE_RELATION_VECTOR = f"""
CALL db.index.vector.queryRelationships('jm_relation_vector', $k, $vector) YIELD relationship AS r
WITH r, 2 * vector.similarity.cosine(r.vector, $vector) - 1 AS cos
WITH r, cos, cos >= $theta AND {gs.relation_filter('r')} AS keep
RETURN count(*) AS fetched, min(cos) AS lowest,
       collect(CASE WHEN keep THEN [r.id, cos, r.as_of_epoch, {gs._RELATION_TEXT_OF}] END) AS kept
"""

# ---------- 编的图 ----------

TOPICS = 4
FACTS = 900
ENTITIES = 40
RELATIONS = 500
SCOPES = ("S1", "S2", "S3", "S4", "S5")
EPOCH = 1_950_000_000  # 2031 年前后，跟真数据的日子都不挨着
DAY = 86_400
THETA = gs.GS2.theta


def unit(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


def toward(rng: random.Random, direction: list[float], cosine: float) -> list[float]:
    """跟 direction 的余弦正好是 cosine 的一个单位向量（另一半是跟它垂直的随机方向）。"""
    noise = [rng.gauss(0.0, 1.0) for _ in direction]
    along = sum(a * b for a, b in zip(noise, direction, strict=True))
    side = unit([n - along * d for n, d in zip(noise, direction, strict=True)])
    rest = math.sqrt(max(0.0, 1.0 - cosine * cosine))
    return [cosine * d + rest * s for d, s in zip(direction, side, strict=True)]


def target_cosine(rng: random.Random) -> float:
    """跟自己那个话题的余弦：一成半在高处，一半挤在门槛上面一点（θ + 0.001 ± 0.002，比近似分常见的误差还窄），三成半在
    低处。照话题问、取几十条时，取到的里面最低的正好落在这一圈：近似分在门槛上面、准的在下面的那几条，停不停就看它们。"""
    draw = rng.random()
    if draw < 0.15:
        return rng.uniform(0.4, 0.95)
    if draw < 0.65:
        return THETA + 0.001 + rng.uniform(-0.002, 0.002)
    return rng.uniform(-0.3, 0.2)


def maybe_span(rng: random.Random) -> tuple[int | None, int | None]:
    if rng.random() < 0.3:
        return None, None
    low = EPOCH + rng.randrange(0, 400) * DAY
    return low, low + rng.choice((0, DAY, 30 * DAY))


def build_graph(graph: neo.NeoGraph, rng: random.Random) -> list[list[float]]:
    """编的事实、实体、关系写进图，回造它们用的几个“话题”方向（问话的向量照它们造）。"""
    topics = [unit([rng.gauss(0.0, 1.0) for _ in range(EMBEDDING_DIM)]) for _ in range(TOPICS)]
    facts = []
    for n in range(FACTS):
        low, high = maybe_span(rng)
        facts.append({
            "id": f"F{n:05d}", "scope_id": rng.choice(SCOPES), "content": f"编的事 {n}",
            "superseded_by": f"F{rng.randrange(FACTS):05d}" if rng.random() < 0.15 else None,
            "from_lo": low, "from_hi": high, "first_said_epoch": EPOCH + rng.randrange(0, 400) * DAY,
            "as_of_epoch": EPOCH + rng.randrange(0, 400) * DAY,
            "vector": toward(rng, topics[rng.randrange(TOPICS)], target_cosine(rng)),
        })
    for start in range(0, FACTS, 100):
        graph.query(f"UNWIND $rows AS row CREATE (f:{neo.FACT}) SET f = row {{.*, vector: null}}"
                    " WITH f, row CALL db.create.setNodeVectorProperty(f, 'vector', row.vector)", rows=facts[start:start + 100])
    graph.query(f"UNWIND range(0, $n - 1) AS i CREATE (:{neo.ENTITY} {{id: 'E' + toString(i)}})", n=ENTITIES)
    relations = []
    for n in range(RELATIONS):
        low, high = maybe_span(rng)
        end_low, end_high = maybe_span(rng) if rng.random() < 0.3 else (None, None)
        relations.append({
            "a": f"E{rng.randrange(ENTITIES)}", "b": f"E{rng.randrange(ENTITIES)}",
            "props": {"id": f"R{n:05d}", "scope_id": rng.choice(SCOPES), "content": f"编的关系 {n}",
                      "details": f"另带 {n}" if rng.random() < 0.3 else None,
                      "state": rng.choice(("active", "active", "paused", "ended")),
                      "superseded_by": f"R{rng.randrange(RELATIONS):05d}" if rng.random() < 0.15 else None,
                      "from_lo": low, "from_hi": high, "to_lo": end_low, "to_hi": end_high,
                      "first_said_epoch": EPOCH + rng.randrange(0, 400) * DAY, "as_of_epoch": EPOCH + rng.randrange(0, 400) * DAY},
            "vector": toward(rng, topics[rng.randrange(TOPICS)], target_cosine(rng)),
        })
    for start in range(0, RELATIONS, 100):
        graph.query(f"UNWIND $rows AS row MATCH (a:{neo.ENTITY} {{id: row.a}}), (b:{neo.ENTITY} {{id: row.b}})"
                    f" CREATE (a)-[r:{neo.RELATION}]->(b) SET r = row.props"
                    " WITH r, row CALL db.create.setRelationshipVectorProperty(r, 'vector', row.vector)",
                    rows=relations[start:start + 100])
    graph.query("CALL db.awaitIndexes(300)")
    return topics


@pytest.fixture(scope="module")
def made_up_graph(neo_ready: None) -> Iterator[tuple[neo.NeoGraph, list[list[float]]]]:
    """一个模块搭一次（编的图要写一会儿）。跟 test_graph_neo4j 的 real 一样，只清空的或测试放过标记的图。"""
    graph = neo.NeoGraph(_target(), timeout=60)
    graph.connect()
    markers = [row["props"] for row in graph.markers()]
    if (markers and not all(marker.get("pytest") for marker in markers)) or (not markers and graph.has_other_content()):
        graph.close()
        pytest.skip("这个图接着别的数据（标记不是测试放的）：不清")
    graph.wipe()
    graph.query(f"MATCH (m:{neo.MARKER}) DELETE m")
    graph.ensure_schema()
    try:
        yield graph, build_graph(graph, random.Random(20310307))
    finally:
        graph.wipe()
        graph.query(f"CREATE (:{neo.MARKER} {{marker_id: 'pytest', kind: $kind, library: 'pytest', pytest: true}})", kind=neo.KIND)
        graph.close()


# ---------- 比 ----------

KS = (5, 30, 40, 50, 60, 80, 100, 200, 800, 3200, gs.GS2.vector_max)  # 30 到 100：最低的落在门槛那一圈


def run(graph: neo.NeoGraph, query: str, params: dict) -> tuple[int, float | None, list[tuple]]:
    (row,) = graph.query(query, **params)
    kept = sorted(tuple(item) for item in (row["kept"] or []) if item is not None)
    return int(row["fetched"] or 0), row["lowest"], kept


def question(topics: list[list[float]], topic: int, wobble: float, seed: int) -> list[float]:
    rng = random.Random(seed)
    return toward(rng, topics[topic], 1.0 - wobble)


filters = st.fixed_dictionaries({
    "scopes": st.lists(st.sampled_from(SCOPES), min_size=0, max_size=len(SCOPES), unique=True),
    "history": st.booleans(),
    "t_from": st.none() | st.integers(EPOCH - DAY, EPOCH + 400 * DAY),
    "t_to": st.none() | st.integers(EPOCH - DAY, EPOCH + 400 * DAY),
    "as_of": st.integers(EPOCH, EPOCH + 400 * DAY),
})


@settings(max_examples=max(60, settings.default.max_examples))
@given(kind=st.sampled_from(("fact", "relation")), k=st.sampled_from(KS), topic=st.integers(0, TOPICS - 1),
       wobble=st.sampled_from((0.0, 0.0, 0.0, 0.002, 0.02, 0.2)), seed=st.integers(0, 10_000), chosen=filters)
def test_the_vector_queries_keep_what_the_reference_keeps_and_stop_where_it_stops(
    made_up_graph: tuple[neo.NeoGraph, list[list[float]]], kind: str, k: int, topic: int, wobble: float, seed: int, chosen: dict
) -> None:
    graph, topics = made_up_graph
    # 改写以后的查询多要两个参数（取到上限的那一回、门槛附近那一圈多宽），老写法用不着：Neo4j 不管多给的参数
    params = {**chosen, "scopes": list(chosen["scopes"]), "vector": question(topics, topic, wobble, seed), "theta": THETA, "k": k,
              "vector_max": gs.GS2.vector_max, "delta": getattr(gs, "VECTOR_DELTA", 0.05)}
    now, reference = ((gs._FACT_VECTOR, REFERENCE_FACT_VECTOR) if kind == "fact" else (gs._RELATION_VECTOR, REFERENCE_RELATION_VECTOR))
    fetched, lowest, kept = run(graph, now, params)
    ref_fetched, ref_lowest, ref_kept = run(graph, reference, params)
    assert fetched == ref_fetched
    assert kept == ref_kept
    if k < gs.GS2.vector_max and ref_fetched:
        assert (lowest is not None and lowest < THETA) == (ref_lowest is not None and ref_lowest < THETA)


def test_the_made_up_graph_puts_many_candidates_right_at_the_threshold(made_up_graph: tuple[neo.NeoGraph, list[list[float]]]) -> None:
    """上面那条比得有用的前提：取到的里面，准的余弦离门槛不到 0.006 的（近似分最容易在这里跟准的站到两边）不少。"""
    graph, topics = made_up_graph
    rows = graph.query("CALL db.index.vector.queryNodes('jm_fact_vector', 800, $v) YIELD node AS f"
                       " RETURN 2 * vector.similarity.cosine(f.vector, $v) - 1 AS cos", v=question(topics, 0, 0.0, 1))
    near = [row["cos"] for row in rows if abs(row["cos"] - THETA) < 0.006]
    assert len(near) >= 20


def test_every_round_checks_the_index_against_one_exact_score(made_up_graph: tuple[neo.NeoGraph, list[list[float]]]) -> None:
    """审阅 12-14 第 4 条：一轮里一条都看不到、近似分又都离门槛 0.05 以上时，原来一条都不现算，近似分走样也看不出来（drift 是空的）。
    现在每轮至少现算近似分最低的那一条：drift 总有数。"""
    graph, topics = made_up_graph
    vector = question(topics, 0, 0.0, 1)
    for index, query in (("queryNodes('jm_fact_vector'", gs._FACT_VECTOR), ("queryRelationships('jm_relation_vector'", gs._RELATION_VECTOR)):
        (top,) = graph.query(f"CALL db.index.vector.{index}, 1, $v) YIELD score RETURN 2 * score - 1 AS approx", v=vector)
        assert top["approx"] >= THETA + gs.VECTOR_DELTA  # 这一轮的近似分离门槛 0.05 以上：原来不现算
        params = {"scopes": [], "history": False, "t_from": None, "t_to": None, "as_of": EPOCH, "vector": vector, "theta": THETA,
                  "k": 1, "vector_max": gs.GS2.vector_max, "delta": gs.VECTOR_DELTA}
        (row,) = graph.query(query, **params)
        assert row["fetched"] == 1 and row["kept"] == []  # 一条都看不到
        assert row["drift"] is not None and row["drift"] < gs.VECTOR_DRIFT
