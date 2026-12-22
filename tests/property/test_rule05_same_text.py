"""规5（属性测试）：写法不同、内容一样的包（开头带不带 BOM、换行是 \\n 还是 \\r\\n），读出来的话、包的指纹都一样。

随机几包话，每包随机换一种写法投进收件目录（字节照换），收件；和照原样投的比：包（包号、版本、内容指纹、现行不现行）、原文层的每一句
（编号、说话人、说话的时刻、话）一样。

钉的老毛病：体检 bug 清单规05 那 6 条（BOM、CRLF 让指纹不同、重发当成改了内容这一类）。管的代码：packet 读包、intake 算指纹。
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, talk, tier

WAYS = {
    "原样": lambda data: data,
    "BOM": lambda data: b"\xef\xbb\xbf" + data,
    "CRLF": lambda data: data.replace(b"\n", b"\r\n"),
    "BOM+CRLF": lambda data: b"\xef\xbb\xbf" + data.replace(b"\n", b"\r\n"),
}


def read_back(here: Desk) -> tuple:
    packets = sorted(tuple(row) for row in here.rows("SELECT packet_id, revision, content_hash, state FROM packets"))
    sentences = sorted(tuple(row) for row in here.rows("SELECT sentence_id, speaker, speaker_role, said_at, text FROM raw_sentences"))
    return packets, sentences


@tier(ci=20)
@given(chosen=talk(), ways=st.lists(st.sampled_from(sorted(WAYS)), min_size=6, max_size=6))
def test_the_same_words_written_differently_read_the_same(template: Path, chosen: list[Packet], ways: list[str]) -> None:
    with desk(template) as plain:
        plain.deliver(chosen)
        expected = read_back(plain)
    with desk(template) as here:
        for packet, way in zip(chosen, ways, strict=False):
            here.drop_bytes(packet.source, f"{packet.packet_id}.md", WAYS[way](packet.render().encode("utf-8")))
        here.must("intake")
        assert read_back(here) == expected, f"换了写法（{ways[:len(chosen)]}）读出来不一样\n{here.transcript()}"
