"""规7c（属性测试）：认邮件正文（引用、引用抬头、签名、转发块、免责声明）的那几条规矩，碰上很长的一行也是直线的快慢（见规35）。

一封信（编的）正文里一行很长的字，随机拼：容易让正则来回试的片段（> 、On … wrote、写道：、-- 、数字、空格、邮箱、网址），先 N 个字、
再 2N 个字（N 是几万）。收件，跑 javmem windows（切窗口：L1 认邮件正文就在这一步），量两回的时间（各跑两遍取快的）。

对照：2N 的不超过 N 的 5 倍再多 2 秒（直线是 2 倍；平方级是 4 倍往上、还会越来越慢），2N 那一回也在 60 秒以内。
量的是钟表上的时间：机器忙的时候慢一点不要紧，边留得宽；真成了平方级，几万字就要几十秒、几分钟。

钉的老毛病：体检 bug 清单规7 的 c、规35 那几条（正则在长行上平方级）。管的代码：extra 那一份的 pipeline/normalize_mail.py。
"""

from __future__ import annotations

import time
from pathlib import Path

from helpers import build_mail_packet, mail_header_block
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import desk, tier

PIECES = ("> ", "On Mon, Nov 2, 2026 Kite wrote", " 写道", "-- ", "12.5 ", "125 ", "   ", "kite.ops@example.org ", "https://example.org/a?b=c ",
          "风筝队 ", ">>", "：", "PO-7193 ")


def seconds_for(template: Path, line: str) -> float:
    """这一行当正文收件、切窗口，切窗口那一步花几秒（跑两遍取快的）。"""
    body = f"  第 1 封的正文。\n  {line}\n  请回复。\n"
    sections = f"## 原话 · 邮件 · 2026-11-03 09:12\n\n{mail_header_block()}\n{body}"
    best = None
    with desk(template) as here:
        folder = here.data / "inbox" / "mail-sales-a"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "2026-11-03_1800_mail-sales-a.md").write_text(build_mail_packet(sections=sections), encoding="utf-8")
        here.must("intake")
        for _ in range(2):
            start = time.perf_counter()
            here.must("windows", "--library", "prod")
            took = time.perf_counter() - start
            best = took if best is None else min(best, took)
    return best


@tier(ci=1, cap=20)  # 一个例子量四回，十几秒
@given(pieces=st.lists(st.sampled_from(PIECES), min_size=1, max_size=6), size=st.sampled_from((20_000, 40_000)))
def test_long_lines_take_straight_line_time(template: Path, pieces: list[str], size: int) -> None:
    unit = "".join(pieces)
    short = (unit * (size // len(unit) + 1))[:size]
    long = (unit * (2 * size // len(unit) + 1))[: 2 * size]
    first, second = seconds_for(template, short), seconds_for(template, long)
    event(f"{size} 字 {first:.1f} 秒，{2 * size} 字 {second:.1f} 秒")
    assert second <= 5 * first + 2, f"一行 {size} 字切窗口 {first:.2f} 秒，{2 * size} 字 {second:.2f} 秒：不是直线（拼的是 {pieces}）"
    assert second < 60, f"一行 {2 * size} 字切窗口要 {second:.0f} 秒"
