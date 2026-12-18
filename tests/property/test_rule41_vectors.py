"""规41（属性测试）：坏向量不写进账，缺向量不卡写账，下回补上；文字没变的重发以后向量照旧。

写账走真的向量客户端，接一个本机起的假向量服务（tests/fake_embedding_server.py 的 FakeEmbeddingServer），它照随机排好的样子一回一回地答：好的，或者坏的
（不是 JSON、少一条、少一维、超出 float32、布尔、全是 0）。对照：
- 写账照常写完（每个包都 done；向量服务回坏的那几回，退出码照实是 4“停下了”），账本里存着的每个向量都是 2560 个有限的数、不全是 0；
- 向量服务好了再写一回，每条事实都有向量了；
- 第一包原样再发一版（内容一字不变），写账，所有向量一个字节都不变。

钉的老毛病：体检 bug 清单规41 那 3 条（坏向量写进账、缺向量卡住写账、文字没变也重算向量这一类）。管的代码：embedding.py（客户端认回复）、
pipeline/vectors.py、pipeline/write.py 补向量那一段。
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

from fake_embedding_server import FakeEmbeddingServer
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, talk, tier

DIM = 2560
KEY = "property-test-key"
REPLIES = ("ok", "ok", "bad_json", "short", "wrong_dim", "huge", "bool", "zero")


def healthy(blob: bytes) -> bool:
    if len(blob) != 4 * DIM:
        return False
    values = struct.unpack(f"<{DIM}f", blob)
    return all(math.isfinite(value) for value in values) and any(value != 0 for value in values)


def vectors(here: Desk) -> dict[str, bytes]:
    return {row["fact_id"]: row["vector"] for row in here.rows("SELECT fact_id, vector FROM fact_vectors")}


def write_through(here: Desk, server: FakeEmbeddingServer) -> int:
    here.setenv("JAVMEM_EMBEDDING_BASE_URL", server.base_url)
    here.setenv("JAVMEM_EMBEDDING_API_KEY", KEY)
    return here.run("write", "--library", "prod", "--fake")


@tier(ci=10)
@given(chosen=talk(relations=False), replies=st.lists(st.sampled_from(REPLIES), min_size=1, max_size=6))
def test_bad_vectors_are_not_kept_missing_ones_are_filled_and_unchanged_text_keeps_them(template: Path, chosen: list[Packet],
                                                                                          replies: list[str]) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.must("extract", "--library", "prod", "--fake")
        with FakeEmbeddingServer(api_key=KEY, replies=replies) as server:
            code = write_through(here, server)
        event(f"向量服务回 {sorted(set(replies))}，写账退出码 {code}")
        assert code in (0, 1, 4), here.transcript()  # 4：向量服务回坏的，照实说“停下了”（事实照样写进去了，下面查）
        left = [tuple(row) for row in here.rows("SELECT packet_id, extraction FROM packets WHERE extraction != 'done'")]
        assert not left, f"坏向量卡住了写账：{left}\n{here.transcript()}"
        bad = sorted(fact for fact, blob in vectors(here).items() if not healthy(blob))
        assert not bad, f"坏向量写进了账本（向量服务回的 {replies}）：{bad}"
        with FakeEmbeddingServer(api_key=KEY) as server:
            assert write_through(here, server) == 0, here.transcript()
            facts = {row[0] for row in here.rows("SELECT fact_id FROM facts")}
            assert set(vectors(here)) == facts, f"向量服务好了再写一回，还有事实没向量：{sorted(facts - set(vectors(here)))}"
            before = vectors(here)
            first = chosen[0]
            here.deliver([Packet(first.day, first.lines, stamp=first.stamp, revision=2)])
            here.must("extract", "--library", "prod", "--fake")
            assert write_through(here, server) == 0, here.transcript()
        assert vectors(here) == before, "文字没变的包重发一版，向量变了"
