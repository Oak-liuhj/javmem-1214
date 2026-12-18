"""规6a（属性测试）：邮件转出来的字不吞正文、数字不粘连、不多切一封；附件和正文各归各位；结构坏了也有正文（邮件导入在额外那一份里，
正式库不用）。

随机几封信（.eml，Python 自带的 email 拼的，话都是编的）：正文是纯文字、只有 HTML（带一张数字表）、两种都有（multipart/alternative），
随机带一个文字附件；字符集、传输编码随机（UTF-8、GB18030；base64、quoted-printable、8bit）；有的把 multipart 最后那一行收尾的分界线
去掉。跑 javmem mail-import（测试库），读写出来的邮件包。

对照：一封信正好一个“原话 · 邮件”小节（照主题认）；纯文字的每一行原样在它那一节的正文里；HTML 表里的每个数都单独成一个词（不和
旁边的粘在一起）；附件的正文在“附件”小节里、指着它那一封，不在正文里。

钉的老毛病：体检 bug 清单规6 的 a（20 表格数字粘连、32 缺 boundary 正文空、43 .eml 切成多封）。管的代码：extra 那一份的 mailimport.py、
HTML 转文字那一段。
"""

from __future__ import annotations

import re
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import desk, tier

SHAPES = ("纯文字", "只有HTML", "两种都有")
CHARSETS = ("utf-8", "gb18030")
ENCODINGS = ("base64", "quoted-printable", "8bit")


@st.composite
def letters(draw: st.DrawFn) -> list[dict]:
    found = []
    for number in range(draw(st.integers(1, 4))):
        cells = [f"{draw(st.integers(1, 99))}.{draw(st.integers(1, 9))}", str(draw(st.integers(100, 999))), f"PO-{draw(st.integers(1000, 9999))}"]
        lines = [f"第 {number + 1} 封：单价 {cells[0]} 元，数量 {cells[1]} 件，单号 {cells[2]}。", f"请确认第 {number + 1} 批，周五前回复。"]
        shape = draw(st.sampled_from(SHAPES))
        attachment = f"附件第 {number + 1} 份：单价 {draw(st.integers(1, 9))}.25 元" if draw(st.booleans()) else None
        multipart = shape == "两种都有" or attachment is not None
        found.append({"subject": f"第 {number + 1} 封报价", "lines": lines, "cells": cells, "shape": shape,
                      "charset": draw(st.sampled_from(CHARSETS)), "cte": draw(st.sampled_from(ENCODINGS)), "attachment": attachment,
                      "torn": multipart and draw(st.booleans())})
    return found


def eml(letter: dict, number: int) -> bytes:
    message = EmailMessage(policy=SMTP)
    message["Subject"] = letter["subject"]
    message["From"] = "Kite Ops <kite.ops@example.org>"
    message["To"] = "Li Ming <li.ming@example.com>"
    message["Date"] = f"Mon, 02 Nov 2026 {9 + number:02d}:00:00 +0800"
    message["Message-ID"] = f"<letter-{number}@example.org>"
    text = "\n".join(letter["lines"]) + "\n"
    html = ("<html><body>" + "".join(f"<p>{line}</p>" for line in letter["lines"]) + "<table><tr>"
            + "".join(f"<td>{cell}</td>" for cell in letter["cells"]) + "</tr></table></body></html>")
    if letter["shape"] == "只有HTML":
        message.set_content(html, subtype="html", charset=letter["charset"], cte=letter["cte"])
    else:
        message.set_content(text, charset=letter["charset"], cte=letter["cte"])
        if letter["shape"] == "两种都有":
            message.add_alternative(html, subtype="html", charset=letter["charset"], cte=letter["cte"])
    if letter["attachment"]:
        message.add_attachment(letter["attachment"].encode("utf-8"), maintype="text", subtype="plain", filename=f"附件 {number + 1}.txt")
    data = bytes(message)
    boundary = message.get_boundary()
    if letter["torn"] and boundary:  # 最后那一行收尾的分界线去掉
        data = data.replace(f"--{boundary}--".encode("ascii"), b"")
    return data


SECTION = re.compile(r"^## 原话 · 邮件 · .*$", re.MULTILINE)


def sections_of(packet: str) -> tuple[dict[str, str], str]:
    """（主题 → 那一节的正文，附件那一大节）。"""
    head, _, attachments = packet.partition("\n## 附件\n")
    parts = SECTION.split(head)[1:]
    found = {}
    for part in parts:
        subject = re.search(r'^subject: "(.*)"$', part, re.MULTILINE)
        body = part.split("```\n", 2)[-1] if part.count("```") >= 2 else part
        found[subject.group(1) if subject else "?"] = body
    return found, attachments


@tier(ci=6, cap=800)
@given(mail=letters())
@example(mail=[{"subject": "第 1 封报价", "lines": ["第 1 封：单价 12.5 元，数量 125 件，单号 PO-7193。", "请确认第 1 批，周五前回复。"],
                "cells": ["12.5", "125", "PO-7193"], "shape": "只有HTML", "charset": "utf-8", "cte": "quoted-printable",
                "attachment": "附件第 1 份：单价 7.25 元", "torn": True}])  # 20、32
def test_mail_text_comes_out_whole_and_attachments_stay_apart(template: Path, mail: list[dict]) -> None:
    with desk(template) as here:
        folder = here.root / "mails"
        folder.mkdir()
        for number, letter in enumerate(mail):
            (folder / f"{number + 1:02d}.eml").write_bytes(eml(letter, number))
        out = here.root / "out"
        code = here.run("mail-import", str(folder), "--source", "mail-sales-a", "--work-dir", str(here.root / "work"), "--out", str(out),
                        "--env", "test")
        assert code == 0, here.transcript()
        packet = "\n".join(path.read_text(encoding="utf-8") for path in sorted(out.rglob("*.md")))
    found, attachments = sections_of(packet)
    event("、".join(f"{letter['shape']}{'+附件' if letter['attachment'] else ''}{'（尾巴坏了）' if letter['torn'] else ''}" for letter in mail))
    assert sorted(found) == sorted(letter["subject"] for letter in mail), f"该是 {len(mail)} 封，包里是 {sorted(found)}\n{packet[-2000:]}"
    for letter in mail:
        body = found[letter["subject"]]
        lines = [line.strip() for line in body.splitlines()]
        for line in letter["lines"]:
            assert line in lines, f"“{letter['subject']}”（{letter['shape']}）的“{line}”不在正文里：\n{body}"
        if letter["shape"] == "只有HTML":
            words = body.split()
            assert all(cell in words for cell in letter["cells"]), f"表里的 {letter['cells']} 没有各自成词：\n{body}"
        if letter["attachment"]:
            assert letter["attachment"] not in body, f"附件的正文进了“{letter['subject']}”的正文"
            assert letter["attachment"] in attachments, f"附件的正文没在附件小节里：\n{attachments[-1500:]}"
