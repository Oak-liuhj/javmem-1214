"""邮件导入时读 PDF 的子进程（D79 第 11、12 条）：从 tests/test_pdf_child.py 原样挪出来（D314 ③ 减肥块 2，邮件导入在
额外那一份里）。样例都是编的。

- 起不来（找不到 pdfminer）单独报出来，什么包都不投，也不记成导过。
- 一封信里有一个 PDF 读到点还没读完，这封信后面的 PDF 不再读，也记 timeout。
"""

from __future__ import annotations

import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pdfgen import make_fanout_pdf
from test_attachments import MAIL_FIXTURES, PATTERNS
from test_pdf_child import PLAIN, fake_pdfminer, mail

from javmem.application.intake.mailimport import NOTE_PDF_SKIPPED, import_mail, load_mail_config
from javmem.domain.intake.packet import parse_packet
from javmem.domain.intake.sources import load_registry
from javmem.infrastructure.intake import attachments as reader
from javmem.interfaces.commands.cli import main

ZONE = timezone(timedelta(hours=8))


# ---------- D79 第 11 条：子进程拿父进程的 sys.path，起不来单独报 ----------


def imported(tmp_path: Path, *paths: Path):
    registry = load_registry(MAIL_FIXTURES / "sources.yaml")
    return import_mail(
        list(paths),
        source="mail-sales-a",
        registry=registry,
        config=load_mail_config(None, registry, "mail-sales-a"),
        patterns=PATTERNS,
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        zone=ZONE,
        now=datetime(2026, 11, 10, 9, 0, tzinfo=ZONE),
    )


def test_mail_import_stops_and_says_so_when_the_reader_cannot_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = mail(tmp_path / "in" / "docs.eml", "docs-0001", [("quote.pdf", PLAIN)])
    monkeypatch.syspath_prepend(fake_pdfminer(tmp_path / "site", broken=True))
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(MAIL_FIXTURES / "sources.yaml"))
    args = ["mail-import", str(source), "--source", "mail-sales-a", "--work-dir", str(tmp_path / "work"), "--out", str(tmp_path / "out")]
    assert main(args) == 2
    output = capsys.readouterr()
    assert "读 PDF" in output.out + output.err
    assert not list((tmp_path / "out").rglob("*.md"))  # 一个包都没投
    assert not (tmp_path / "work" / "state" / "mail-sales-a.test.json").exists()  # 也没记成导过，装好再导一次就行
    monkeypatch.undo()
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(MAIL_FIXTURES / "sources.yaml"))
    assert main(args) == 0
    [packet] = (tmp_path / "out" / "mail-sales-a").glob("*.md")
    [body] = parse_packet(packet.read_bytes(), filename=packet.name).attachments
    assert body.text == "full"


# ---------- D79 第 12 条：一封信里有一个 PDF 超时，后面的不再读 ----------


def test_after_one_pdf_of_a_mail_times_out_its_other_pdfs_are_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "PDF_SECONDS", 1)
    launched: list[int] = []
    real = reader.run_child  # 起读附件的子进程都走它（U3：Windows 上起来以后放进作业对象限内存）

    def counting(*args: object, **kwargs: object) -> subprocess.CompletedProcess:
        launched.append(1)
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(reader, "run_child", counting)
    slow = make_fanout_pdf(30)
    first = mail(tmp_path / "in" / "a.eml", "slow-0001", [("a.pdf", slow), ("b.pdf", slow), ("c.pdf", slow), ("note.txt", "备注".encode())])
    second = mail(tmp_path / "in" / "b.eml", "fine-0001", [("quote.pdf", PLAIN)], minute=20)
    started = time.monotonic()
    report = imported(tmp_path, first, second)
    assert len(launched) == 2  # 第 1 封只读了第一个 PDF，第 2 封照读
    assert time.monotonic() - started < 20
    assert report.attachments == {"none:timeout": 3, "full": 2}
    assert report.notes.get(NOTE_PDF_SKIPPED) == 1
    [packet] = (tmp_path / "out" / "mail-sales-a").glob("*.md")
    found = {body.name: (body.text, body.reason) for body in parse_packet(packet.read_bytes(), filename=packet.name).attachments}
    assert found == {
        "a.pdf": ("none", "timeout"),
        "b.pdf": ("none", "timeout"),
        "c.pdf": ("none", "timeout"),
        "note.txt": ("full", None),
        "quote.pdf": ("full", None),
    }
