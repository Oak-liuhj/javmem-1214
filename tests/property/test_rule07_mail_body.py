"""规7（属性测试）：邮件里新写的不被吞，引的旧信不当新写的（邮件那一半在额外那一份里，正式库不用）。

随机拼一封信的正文：开头随机一句问候，几句新写的（带订单号、金额、日子、电话、邮箱、动作词、英文、短话、结尾的“谢谢”），
随机夹一段引的旧信（On … wrote: / 在 … 写道：，下面几行 > 开头的），引文下面随机再写一句（回在引文下面），末尾随机带签名
（-- 一行、电话）。收件、抽（假模型），看发给模型的那一回：

- a：新写的每一句都是要抽的那几行（T 开头），不带〔引用〕〔签名〕〔转发…〕这些标记：不被当成签名、免责声明、信头、引用吞掉；
- b：> 开头的引文一句都不是“发件人新写的”：要么只当上文（C 开头），要么照它原来的作者转述（〔转发，原作者 …〕）。

钉的老毛病：体检 bug 清单规7 的 a（49 结尾“谢谢”、144–146 正文被当签名、免责、信头吞掉、160/177 问候下一句带电话、174 含动作词
整句被当职位）、b（138、161、162/178 各种引用抬头、195 转发块作者）。管的代码：extra 那一份的 pipeline/normalize_mail.py。
"""

from __future__ import annotations

import re
from pathlib import Path

from helpers import build_mail_packet, mail_header_block
from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import desk, tier

GREETINGS = ("", "Hi Ming,", "李明你好，", "Dear team,")
ACTIONS = ("确认", "安排", "寄出", "取消", "补开")
ATTRIBUTIONS = ("On Mon, Nov 2, 2026 at 9:00 AM Kite Ops <kite.ops@example.org> wrote:", "在 2026年11月2日 09:00，Kite Ops <kite.ops@example.org> 写道：")
SIGNATURE = ("--", "+86 000 0000 0000")


@st.composite
def new_sentence(draw: st.DrawFn, number: int) -> str:
    kind = draw(st.integers(0, 5))
    n = draw(st.integers(1000, 9999))
    if kind == 0:
        return f"订单 PO-{n} 改到 3 月 {draw(st.integers(1, 28))} 日交货，金额 {n * 3:,} 元（第 {number} 件）。"
    if kind == 1:
        return f"有问题打 +86 000 {n} {n + 1111} 或写信到 kite{number}@example.org。"
    if kind == 2:
        return f"请{draw(st.sampled_from(ACTIONS))}第 {number} 批的报价单，单号 Q-{n}。"
    if kind == 3:
        return f"Please ship {n % 90 + 10} cartons of batch {number} by Nov {draw(st.integers(1, 28))}."
    if kind == 4:
        return f"第 {number} 件就这么办。"
    return f"谢谢，第 {number} 件周五前回复我。"


@st.composite
def mails(draw: st.DrawFn) -> tuple[list[str], list[str], list[str]]:
    """（正文的行，新写的句子，> 开头的引文）。"""
    lines: list[str] = []
    greeting = draw(st.sampled_from(GREETINGS))
    if greeting:
        lines += [greeting, ""]
    count = draw(st.integers(1, 4))
    written = [draw(new_sentence(number + 1)) for number in range(count)]
    lines += written
    quoted: list[str] = []
    if draw(st.booleans()):
        quoted = [f"> 旧信第 {number + 1} 句：原来定的是 3 月 {number + 10} 日。" for number in range(draw(st.integers(1, 3)))]
        lines += ["", draw(st.sampled_from(ATTRIBUTIONS)), *quoted]
        if draw(st.booleans()):  # 回在引文下面
            below = draw(new_sentence(count + 1))
            written.append(below)
            lines += ["", below]
    if draw(st.booleans()):
        lines += ["", *SIGNATURE]
    return lines, written, quoted


TARGET = re.compile(r"^T\d+ (.*)$")
CONTEXT = re.compile(r"^C\d+ (.*)$")


@tier(ci=8, cap=600)
@given(mail=mails())
@example(mail=(["Hi Ming,", "", "有问题打 +86 000 1234 2345 或写信到 kite1@example.org。", "谢谢，第 2 件周五前回复我。", "", *SIGNATURE],
               ["有问题打 +86 000 1234 2345 或写信到 kite1@example.org。", "谢谢，第 2 件周五前回复我。"], []))  # 49、160/177
def test_newly_written_lines_are_never_swallowed_and_quotes_never_pass_as_new(template: Path, mail: tuple) -> None:
    lines, written, quoted = mail
    body = "".join(("  " + line if line else "") + "\n" for line in lines)
    sections = f"## 原话 · 邮件 · 2026-11-03 09:12\n\n{mail_header_block()}\n{body}"
    with desk(template) as here:
        folder = here.data / "inbox" / "mail-sales-a"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "2026-11-03_1800_mail-sales-a.md").write_text(build_mail_packet(sections=sections), encoding="utf-8")
        here.must("intake")
        here.must("extract", "--library", "prod", "--fake")
        sent = "\n".join(here.questions)
    targets = [found.group(1) for line in sent.splitlines() if (found := TARGET.match(line))]
    plain = {text for text in targets if not text.startswith("〔")}
    event(f"新写 {len(written)} 句，引文 {len(quoted)} 句")
    for sentence in written:
        assert sentence in plain, f"新写的“{sentence}”没当新写的发给模型：\n{sent[-2500:]}"
    for line in quoted:
        assert line not in plain, f"引文“{line}”当成发件人新写的了：\n{sent[-2500:]}"
