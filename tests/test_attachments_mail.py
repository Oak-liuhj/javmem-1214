"""邮件导入读附件的正文（D72）：从 tests/test_attachments.py 原样挪出来（D314 ③ 减肥块 2，邮件导入在额外那一份里）。
样例都是编的。"""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from pdfgen import make_pdf
from test_attachments import MAIL_FIXTURES, PATTERNS

from javmem.application.intake.mailimport import import_mail, load_mail_config
from javmem.domain.intake.packet import parse_packet
from javmem.domain.intake.sentences import iter_sentences
from javmem.domain.intake.sources import load_registry

# ---------- 邮件导入 ----------


def mail_with_attachments(tmp_path: Path) -> Path:
    message = EmailMessage()
    message["From"] = "Tran Mai <tran.mai@example.org>"
    message["To"] = "李明 <li.ming@example.com>"
    message["Subject"] = "Order documents"
    message["Date"] = "Tue, 03 Nov 2026 09:12:00 +0700"
    message["Message-ID"] = "<docs-0001@example.org>"
    message.set_content("Hi Ming,\n\nDocuments attached.\n")
    message.add_attachment("交货 2000 件。\n验证码是482913".encode("gb18030"), maintype="text", subtype="plain", filename="清单.txt")
    message.add_attachment("<p>付款条件：30 天</p>".encode("utf-8"), maintype="text", subtype="html", filename="条件.html")
    message.add_attachment(make_pdf(["Unit price 9.8 USD."]), maintype="application", subtype="pdf", filename="quote.pdf")
    message.add_attachment(b"\x89PNG", maintype="image", subtype="png", filename="logo.png")
    path = tmp_path / "docs.eml"
    path.write_bytes(bytes(message))
    return path


def test_mail_import_reads_attachment_text(tmp_path: Path) -> None:
    registry = load_registry(MAIL_FIXTURES / "sources.yaml")
    from datetime import datetime, timedelta, timezone

    zone = timezone(timedelta(hours=8))
    report = import_mail(
        [mail_with_attachments(tmp_path)],
        source="mail-sales-a",
        registry=registry,
        config=load_mail_config(None, registry, "mail-sales-a"),
        patterns=PATTERNS,
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        zone=zone,
        now=datetime(2026, 11, 10, 9, 0, tzinfo=zone),
    )
    assert report.ok and report.rejected == []
    assert report.attachments == {"full": 3, "none:image": 1}
    assert report.redactions == {"验证码": 1}
    [path] = (tmp_path / "out" / "mail-sales-a").glob("*.md")
    packet = parse_packet(path.read_bytes(), filename=path.name)
    assert packet.warnings == []
    found = {body.name: body for body in packet.attachments}
    assert {name: (body.of_section, body.of_line) for name, body in found.items()} == dict.fromkeys(
        ("清单.txt", "条件.html", "quote.pdf", "logo.png"), (1, None)
    )
    assert [line.text for line in found["清单.txt"].lines] == ["交货 2000 件。", "验证码是[已隐去:验证码]"]
    assert [line.text for line in found["条件.html"].lines] == ["付款条件：30 天"]
    assert [line.text for line in found["quote.pdf"].lines] == ["Unit price 9.8 USD."]
    assert (found["logo.png"].text, found["logo.png"].reason) == ("none", "image")
    assert "482913" not in path.read_text(encoding="utf-8")
    sentences = [s for s in iter_sentences(packet) if s.section_kind == "attachment"]
    assert {s.speaker for s in sentences} == {"Tran Mai <tran.mai@example.org>"}
    assert {s.message_id for s in sentences} == {"<docs-0001@example.org>"}
