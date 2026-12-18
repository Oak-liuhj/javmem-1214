"""保存引用角色及证据归属。调用方负责事务，归属变化时按包重新排队。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping

from javmem.domain.extraction.normalize import L1_VERSION, ORIGINAL_KINDS, NormalizedPacket, quote_copies
from javmem.domain.intake.quotations import ROLE_COPY, ROLE_INSERTED, ROLE_ORIGINAL, ROLE_OTHER, copy_key
from javmem.shared.runtime.timeutil import local_timestamp


def record_quote_roles(conn: sqlite3.Connection, packets: Iterable[NormalizedPacket]) -> int:
    """只在引用里看到过的话（D101，第五轮第 50 条）：这几个包的每一句（有 copy_key 的）按刚做的 L1 记下是能当原话、
    可以当证据的引用、还是都不是（raw_sentences.copy_role），可以当证据的引用另记它那封信回的哪一封（reply_to）；
    每个包记下是哪一版、哪一版 L1 认的（quote_roles）。以后取包时查表，不再把这些包读进来。不自己开事务。返回记了几句。"""
    total = 0
    for packet in packets:
        copies = {copy.sentence_id: copy for copy in quote_copies(packet)}
        rows = []
        for unit in packet.units:
            for line in unit.lines:
                if copy_key(line.text) is None:
                    continue
                copy = copies.get(line.sentence_id)
                if line.inserted:  # 回信的人插在引用里的话：能当原话；撤回原话时也要标上（第五轮审阅第 1 条）
                    role = ROLE_INSERTED
                else:
                    role = (
                        ROLE_ORIGINAL if line.kind in ORIGINAL_KINDS else ROLE_COPY if copy is not None else ROLE_OTHER
                    )
                rows.append(
                    (role, copy.in_reply_to if copy is not None else None, line.sentence_id, packet.header.revision)
                )
        conn.executemany(
            "UPDATE raw_sentences SET copy_role = ?, reply_to = ? WHERE sentence_id = ? AND revision = ?", rows
        )
        conn.execute(
            "INSERT INTO quote_roles (packet_id, revision, l1_version) VALUES (?, ?, ?) ON CONFLICT (packet_id)"
            " DO UPDATE SET revision = excluded.revision, l1_version = excluded.l1_version",
            (packet.packet_id, packet.header.revision, L1_VERSION),
        )
        total += len(rows)
    return total


def record_quote_holders(
    conn: sqlite3.Connection,
    holders: Mapping[tuple[str, str], tuple[str, str, int, str | None] | None],
    requeue: Iterable[str],
) -> list[str]:
    """只在引用里看到过的话（D101）：这一批算出来的“谁当证据”（load_queued 的 Batch.quote_holders）记进 quote_holders，
    当证据的那一份换了的包（Batch.requeue，这一批以外的）改回排队：写完了的、current、没撤回的才改。
    重跑时那一行变回上文（或者变成证据），窗口的字变了，L3 重抽，写账时按重写一个窗口换掉以前的说法。
    不自己开事务。返回改回排队的包。"""
    for (key, scope), holder in holders.items():
        if holder is None:
            conn.execute("DELETE FROM quote_holders WHERE copy_key = ? AND scope = ?", (key, scope))
        else:
            conn.execute(
                "INSERT INTO quote_holders (copy_key, scope, sentence_id, packet_id, revision, in_reply_to)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (copy_key, scope) DO UPDATE SET sentence_id = excluded.sentence_id,"
                " packet_id = excluded.packet_id, revision = excluded.revision, in_reply_to = excluded.in_reply_to",
                (key, scope, *holder),
            )
    done = []
    now = local_timestamp()  # 写完了的又进排队：从现在起算（queued_at，迁移 0029）
    for packet_id in sorted(set(requeue)):
        cursor = conn.execute(
            "UPDATE packets SET extraction = 'queued', queued_at = ? WHERE packet_id = ? AND state = 'current'"
            " AND withdrawn_at IS NULL AND extraction = 'done'",
            (now, packet_id),
        )
        if cursor.rowcount:
            done.append(packet_id)
    return done
