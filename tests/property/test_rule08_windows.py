"""规8（属性测试）：每句正文恰好进一个窗口当正文（模型那里是 T 开头的一行），先后不乱；重发按内容认：内容没变的不重抽，改了的只重抽
改了的那几个窗口，最后和只收最后那一版一样。

随机一两包长短不一的话（说到港日子、X1 票据放在哪一家，夹着一两百字的长闲话，凑够了一个包就切成几个窗口，一个窗口装六千字），
收件、抽、写账。假模型收到的每一回都记下来：

- 所有回里 T 开头的那几行（要抽的正文）合起来，正好是每个包的每一句，一句不多、一句不少；每一回里照原来的先后；
- 同一个包原样再发一版：一回都不再调；改了一句再发一版：调的回数不超过窗口数，写完的账和一个新数据目录只收这最后一版的一样。

钉的老毛病：体检报告附录一规8 那 9 条（一句话进了两个窗口、重发全部重抽这一类）、`e004908`（拆开的包后一包少了上文）。
管的代码：pipeline/window.py、pipeline/extract.py 认结果键、intake 收新版本。
"""

from __future__ import annotations

import re
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import BOT, OWNER, Line, Packet, arrival, desk, talk, tier

TARGET = re.compile(r"^T\d+ (?:〔[^〕]*〕)?(.*)$", re.MULTILINE)
FILLER = "仓库那边说今天的单子都对过了，没有别的事，明天再看一遍。"  # 闲话，凑长度用


@st.composite
def long_packets(draw: st.DrawFn) -> list[Packet]:
    """一两包：照 talk 的话，每句后面随机跟几句长闲话（每句是闲话重复几遍），一包能到一两万字。"""
    found = []
    for packet in draw(talk((OWNER, BOT), max_days=2)):
        lines = []
        for line in packet.lines:
            lines.append(line)
            for extra in range(draw(st.integers(0, 6))):
                lines.append(Line(line.minute, OWNER, f"第{extra + 1}件，" + FILLER * draw(st.integers(1, 12))))
        found.append(Packet(packet.day, tuple(lines), stamp=packet.stamp))
    return found


def targets(prompts: list[str]) -> list[str]:
    return [text.strip() for prompt in prompts for text in TARGET.findall(prompt)]


def sentences(packet: Packet) -> list[str]:
    """包里照先后的每一句（一条消息几句的，照句号分开：模型那里一句一行）。"""
    return [piece + "。" for line in packet.lines for piece in line.text.split("。") if piece]


def inside(part: list[str], whole: list[str]) -> bool:
    """part 是不是 whole 里连着的一段。"""
    return any(whole[start:start + len(part)] == part for start in range(len(whole) - len(part) + 1))


@tier(ci=10)
@given(chosen=long_packets())
def test_every_sentence_is_in_exactly_one_window_in_order(template: Path, chosen: list[Packet]) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        sent = targets(here.questions)
        said = [one for packet in chosen for one in sentences(packet)]
        event(f"{len(here.questions)} 个窗口" if len(here.questions) < 4 else "4 个窗口以上")
        assert sorted(sent) == sorted(said), (f"要抽的正文和包里的话对不上：多了 {[one for one in sent if one not in said][:3]}，"
                                              f"少了 {[one for one in said if one not in sent][:3]}\n{here.transcript()}")
        for prompt in here.questions:  # 每一回要抽的，是某一个包里照先后连着的一段
            mine = targets([prompt])
            assert any(inside(mine, sentences(packet)) for packet in chosen), f"一个窗口里的先后乱了，或者跨了包：{mine[:5]}"


@tier(ci=10)
@given(chosen=long_packets(), pick=st.integers(0, 10**6))
def test_a_packet_sent_again_is_extracted_only_where_it_changed(template: Path, chosen: list[Packet], pick: int) -> None:
    first = chosen[0]
    changed_at = pick % len(first.lines)
    lines = list(first.lines)
    old = lines[changed_at]
    value = next(one for one in ("12-11", "12-09") if (old.who, old.text) != (OWNER, arrival(one)))  # 换成的话要和原来的不一样
    lines[changed_at] = Line(old.minute, OWNER, arrival(value))
    final = Packet(first.day, tuple(lines), stamp=first.stamp, revision=3)
    with desk(template) as here:
        here.deliver([first])
        here.write()
        windows = len(here.prompts)
        here.deliver([Packet(first.day, first.lines, stamp=first.stamp, revision=2)])
        here.write()
        assert len(here.prompts) == windows, f"原样再发一版，又调了 {len(here.prompts) - windows} 回\n{here.transcript()}"
        here.deliver([final])
        here.write()
        again = len(here.prompts) - windows
        assert 1 <= again <= windows + 1, f"改了一句（第 {changed_at + 1} 句）再发，调了 {again} 回，窗口一共 {windows} 个\n{here.transcript()}"
        event("改了一句只重抽一个窗口" if again == 1 else f"改了一句重抽了 {again} 个窗口")
        ledger = here.content(skip=("review_queue.quotes",), tables=["facts", "relations", "entities", "fact_claims", "relation_claims"])
    with desk(template) as fresh:
        fresh.deliver([final])
        fresh.write()
        only = fresh.content(skip=("review_queue.quotes",), tables=["facts", "relations", "entities", "fact_claims", "relation_claims"])
    assert ledger == only, "改了一句再发，写完的账和只收最后那一版的不一样"
