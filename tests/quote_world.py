"""邮件引的旧信（D101）那几组测试共用的：编的邮件包、收件、当这一批写完了（从 tests/extra/test_quote_only.py 原样挪出来，
D314 ③ 减肥块 2）。tests/test_queued_at.py、tests/extra/test_prer.py 也借。样例都是编的。"""

from __future__ import annotations

from helpers import World, build_mail_packet, file_name, mail_header_block

from javmem.application.extraction.write import record_quote_holders, record_quote_roles
from javmem.infrastructure.storage.ledger import transaction

LENA = "On Tue, Nov 3, 2026 at 9:12 AM Lena Ortiz <lena.ortiz@example.net> wrote:"
CRATES = "The crates for order 7 leave the yard on Friday."


def mail(message: str, date: str, lines: list[str], *, subject: str = "Re: Crates", reply_to: str | None = "<orig@example.net>",
         sender: str = '{name: "Tom Reed", addr: "tom.reed@example.org"}') -> str:
    header = mail_header_block(
        message_id=f'"{message}"', thread_id='"<orig@example.net>"', in_reply_to=f'"{reply_to}"' if reply_to else "null",
        date=date, subject=f'"{subject}"', **{"from": sender},
    )
    body = "".join(f"  {line}\n" if line else "\n" for line in lines)
    return f"## 原话 · 邮件 · {date[:10]} {date[11:16]}\n\n{header}\n{body}\n"


REPLY = ["Thanks, noted.", "", LENA, f"> {CRATES}", ">", "> Best regards,", "> Lena Ortiz"]


def mail_packet(day: int, sections: str, **fields: object) -> str:
    return build_mail_packet(
        sections=sections, packet_id=f"2026-11-{day:02d}_1800_mail-sales-a", covers_from="2026-11-01T00:00:00+08:00",
        covers_to=f"2026-11-{day:02d}T18:00:00+08:00", **fields,
    )


def deliver(world: World, *packets: str) -> list[str]:
    for packet in packets:
        world.drop("inbox/mail-sales-a", packet)
    world.intake()
    return [file_name(packet)[:-3] for packet in packets]


def written(world: World, batch) -> list[str]:  # noqa: ANN001
    """当这一批写完了：和 javmem write 一样，记下每一句是原话还是引用、谁当证据，包改成 done。返回改回排队的包。"""
    conn = world.ledger()
    try:
        with transaction(conn):
            record_quote_roles(conn, [*batch.packets, *batch.context])
            requeued = record_quote_holders(conn, batch.quote_holders, batch.requeue)
            for packet in batch.packets:
                conn.execute("UPDATE packets SET extraction = 'done' WHERE packet_id = ?", (packet.packet_id,))
        return requeued
    finally:
        conn.close()
