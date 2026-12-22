"""规34（属性测试）：问答日志一行一条写得全；上一回写到一半断了（最后一行只写了半截），不坏下一条；撤回的时候跟着清，半行、怪行都不让撤回崩。

问答日志打开（JAVMEM_QUERY_LOG=logs/query-log.jsonl）。随机几包话，其中一包多一句只有它说过的（“Vardo 船期的尾款是 83,910 元。”）；
主人身份问几回（有的问到那一句），然后随机：把日志最后一行截掉一截（像写到一半被杀了）、往日志里插几行怪的（不是 JSON、半截 JSON、
控制字符）；再问几回。对照：
- 截过、插过以后再问的每一回，都是完整的一行 JSON，没跟前面的半截粘在一起；
- 撤回那一包（退出码 0，不崩），日志里没有一行（不管完整不完整）查回来的那一截还指着这个包、带着那一句的字。
照设计不算的两样（qalog.py）：问话里提到的字不删（D244 ②），还没写到查回来那一截的半行不删；头一行就截断了、后面又跟着怪行的文件，
看着像别的程序的文件，不往里写（真被杀的话截断的后面什么都没有，照样接着写），所以插怪行时头一行留完整的。

钉的老毛病：体检 bug 清单规34 那 18 条（被杀在半行、撤回清不掉半行、怪行让撤回崩这一类）。管的代码：query/qalog.py（record、clean_logs）。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, desk, talk, tier

LOG = "logs/query-log.jsonl"
MARKER = "Vardo 船期的尾款是 83,910 元。"
QUESTIONS = [("raw_search", {"query": "Vardo"}), ("memory_search", {"query": "Vardo 船期"}), ("raw_search", {"query": "到港"}),
             ("entity_card", {"entity": "Vardo 船期"}), ("raw_search", {"query": "83,910"})]
ODD = [b"not json at all\n", b'{"broken": \n', b"\x00\x01\x02\n", "半截的一行 Vardo 船期\n".encode("utf-8"), b"\n"]


def complete(line: bytes) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def ask(here: Desk, picks: list[int]) -> None:
    for pick in picks:
        tool, arguments = QUESTIONS[pick % len(QUESTIONS)]
        here.query(tool, arguments)


@tier(ci=10)
@given(chosen=talk(), first=st.lists(st.integers(0, 4), min_size=1, max_size=4), then=st.lists(st.integers(0, 4), min_size=1, max_size=3),
       cut=st.integers(1, 200), odd=st.lists(st.sampled_from(ODD), max_size=3))
def test_the_log_stays_one_whole_line_per_question_and_withdrawing_cleans_it(template: Path, chosen: list[Packet], first: list[int],
                                                                                then: list[int], cut: int, odd: list[bytes]) -> None:
    carrier = Packet(chosen[0].day, (*chosen[0].lines, Line(47, OWNER, MARKER)), stamp=chosen[0].stamp)
    with desk(template) as here:
        here.setenv("JAVMEM_QUERY_LOG", LOG)
        here.deliver([carrier, *chosen[1:]])
        here.write()
        ask(here, first)
        log = here.data / LOG
        if odd:
            ask(here, [0])  # 要截断的是这一行，头一行留完整的
        data = log.read_bytes()
        last = data.rstrip(b"\n").rfind(b"\n") + 1  # 最后一行从这里起
        data = data[: last + min(cut, len(data) - last - 1)] if len(data) - last > 1 else data
        log.write_bytes(data + b"".join(odd))
        broken = len(data.splitlines()) + len(odd)
        ask(here, then)
        lines = log.read_bytes().splitlines()
        fresh = lines[-len(then):]
        assert all(complete(line) for line in fresh), f"截过、插过以后再问的那几回不是完整的一行：{fresh}"
        event(f"日志 {len(lines)} 行，怪的、半截的 {broken - len(first) + 1} 行上下")
        code = here.run("withdraw", "--library", "prod", "--packet", carrier.packet_id)
        assert code == 0, f"日志里有半行、怪行，撤回崩了（退出码 {code}）\n{here.transcript()}"
        found = [line.split(b'"items"', 1)[1] for line in log.read_bytes().splitlines() if b'"items"' in line]
        left = [part for part in found if carrier.packet_id.encode() in part or b"Vardo" in part or "83,910".encode() in part]
        assert not left, f"撤回以后日志里查回来的那一截还指着撤回的包、带着那一句：{left[:3]}"
