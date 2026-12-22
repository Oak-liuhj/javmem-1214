"""邮件导入读 Excel 附件的正文（D91 第 6 项）：从 tests/test_office.py 原样挪出来（D314 ③ 减肥块 2，邮件导入在额外那一份里）。
样例都是编的，文件现拼（tests/officegen.py）。"""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from officegen import make_xlsx
from test_attachments import MAIL_FIXTURES
from test_pdf_child_mail import imported

from javmem.domain.intake.packet import parse_packet


def test_mail_import_writes_the_office_text(tmp_path: Path) -> None:
    message = EmailMessage()
    message["From"] = "Tran Mai <tran.mai@example.org>"
    message["To"] = "李明 <li.ming@example.com>"
    message["Subject"] = "PI"
    message["Date"] = "Tue, 03 Nov 2026 09:12:00 +0700"
    message["Message-ID"] = "<office-0001@example.org>"
    message.set_content("Hi Ming,\n\nPI attached.\n")
    message.add_attachment(make_xlsx({"PI": [["Item", "Qty"], ["Table", 2000]]}), maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="PI.xlsx")
    path = tmp_path / "in" / "pi.eml"
    path.parent.mkdir(parents=True)
    path.write_bytes(bytes(message))
    report = imported(tmp_path, path)
    assert report.attachments == {"full": 1}
    [packet] = (tmp_path / "out" / "mail-sales-a").glob("*.md")
    [body] = parse_packet(packet.read_bytes(), filename=packet.name).attachments
    assert (body.name, body.text) == ("PI.xlsx", "full")
    assert [line.text for line in body.lines] == ["[工作表 PI]", "Item\tQty", "Table\t2000"]
    assert MAIL_FIXTURES.is_dir()
