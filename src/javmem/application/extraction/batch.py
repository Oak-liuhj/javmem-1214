"""从账本和归档里取要处理的包，做完 L1。

按 docs/development.md “写处理线”：只认 current、没撤回、extraction 是 queued 的包（failed 的也取：重调也没用的
窗口照旧不调，--retry-failed 重调、写账照结果改回来）；
同一个包号还有一行 registered 的（替换做到一半）先跳过。内容从归档读，和包登记的指纹对得上才用。
账本只读，这里什么都不写。

拆开的包（continues 指着上一包）的上一包不在这一批里、已经处理过的，也读进来放在 Batch.context，
L2 拿它当上文：按包一批一批处理和整本一起处理，切出来的窗口一样，L3 存下的结果对得上。

只在引用里看到过的话（D101）：邮件引的旧信里新写的话，整本账本里找不到原话、回的那封信也不在的，
同一个可见范围里最早的那一份引用当证据（L1 标 quoted_only）。这一步跨包，在这里按账本算，算完传给 L1；
算出来的“谁当证据”放在 Batch.quote_holders，写账时（write）记进账本，换了的包放在 Batch.requeue。引用归属由 quotes 模块判定。
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from javmem import extra_missing
from javmem.domain.extraction.normalize import MailNotInstalled, NormalizedPacket, Scope, normalize
from javmem.domain.intake.packet import Rejected, parse_packet
from javmem.domain.intake.sentences import iter_sentences
from javmem.infrastructure.storage.ledger import LedgerError, connect_readonly, latest_version, schema_version
from javmem.infrastructure.storage.raw_index import withdrawn_lines
from javmem.shared.runtime.config import Settings

_USABLE = (
    "state = 'current' AND withdrawn_at IS NULL"
    " AND NOT EXISTS (SELECT 1 FROM packets AS r WHERE r.packet_id = p.packet_id AND r.state = 'registered')"
)
_QUEUED = (
    "SELECT packet_id, revision, archive_path, content_hash, continues FROM packets AS p"
    f" WHERE {_USABLE} AND extraction IN ('queued', 'failed') ORDER BY covers_from_epoch, packet_id"
)
_ANY_STATE = (  # 合并工具重写窗口用（J3.6）：点名的包，写完了的也取
    "SELECT packet_id, revision, archive_path, content_hash, continues FROM packets AS p"
    f" WHERE {_USABLE} ORDER BY covers_from_epoch, packet_id"
)
_PREVIOUS = "SELECT packet_id, revision, archive_path, content_hash, continues FROM packets AS p WHERE {} AND packet_id = ?".format(
    _USABLE
)

Holder = tuple[str, str, int, str | None]  # 当证据的那一份：句子编号、包号、版本、它那封信回的哪一封（In-Reply-To）


@dataclass
class Batch:
    packets: list[NormalizedPacket] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)  # (包号, 为什么没用上)，不抄原文
    context: list[NormalizedPacket] = field(default_factory=list)  # 拆开的包的上一包，已经处理过的，只当上文
    # D101：这一批碰到的只在引用里看到过的话，现在谁当证据。(copy_key, 可见范围) → 那一份，None 是没有了。写账时记进 quote_holders
    quote_holders: dict[tuple[str, str], Holder | None] = field(default_factory=dict)
    requeue: list[str] = field(default_factory=list)  # 当证据的那一份换了、在这一批以外的包（写完了的写账时改回排队）


def visible_to_scope(source: Scope, window: Scope) -> bool:
    """兼容旧入口；可见性规则的实现位于 ``quotes`` 模块。"""
    from javmem.application.extraction.quotes import visible_to_scope as quote_visible

    return quote_visible(source, window)


def load_other_packet(conn: sqlite3.Connection, data_dir: Path, packet_id: str) -> NormalizedPacket | None:
    """兼容旧入口；跨包邮件加载实现位于 ``quotes`` 模块。"""
    from javmem.application.extraction.quotes import load_other_packet as load_other

    return load_other(conn, data_dir, packet_id)


def load_queued(
    settings: Settings, library: str, *, packet_ids: Collection[str] | None = None, any_state: bool = False
) -> Batch:
    """取这个库里排着队要抽的包。packet_ids 给了就只取这些。any_state 的话不管排没排队（写完了的也取），要和 packet_ids
    一起用：合并工具从结果库重写几个窗口时（javmem.application.governance.merging），切出来的窗口和当初写的时候一样。"""
    if any_state and packet_ids is None:
        raise ValueError("any_state 要点名包")
    data_dir = settings.require_data_dir()
    conn = connect_readonly(settings.library(library).db_path)
    try:
        if schema_version(conn) != latest_version():  # 少了 D101 的列和表，算不了引用
            raise LedgerError("账本不是最新的版本：先跑一次 javmem init（或者收件）把账本升上去")
        conn.execute("BEGIN")  # 一次读完，读到一半收件换了版本也不会前后对不上
        try:
            rows = conn.execute(_ANY_STATE if any_state else _QUEUED).fetchall()
            wanted = set(packet_ids) if packet_ids is not None else None
            rows = [row for row in rows if wanted is None or row["packet_id"] in wanted]
            in_batch = {row["packet_id"] for row in rows}
            previous = []
            for packet_id in sorted({row["continues"] for row in rows if row["continues"]} - in_batch):
                found = conn.execute(_PREVIOUS, (packet_id,)).fetchone()
                if found is not None:
                    previous.append(found)
            withdrawn: dict[str, dict[str, str | None]] = {}  # 包号 → 单条撤回了的句子 → 因为什么
            indexed: dict[str, str] = {}  # 包号 → 原文索引里 (句子编号, 原文) 的指纹
            for row in [*rows, *previous]:
                indexed[row["packet_id"]], withdrawn[row["packet_id"]] = indexed_sentences(conn, row["packet_id"])
        finally:
            conn.execute("ROLLBACK")

        batch = Batch()
        for row in rows:
            loaded = load_indexed_packet(data_dir, row, indexed[row["packet_id"]], withdrawn.get(row["packet_id"], {}))
            if isinstance(loaded, str):
                batch.problems.append((row["packet_id"], loaded))
            else:
                batch.packets.append(loaded)
        for row in previous:  # 上一包有问题就不当上文，窗口少几句上文，不算这一批的问题
            loaded = load_indexed_packet(data_dir, row, indexed[row["packet_id"]], withdrawn.get(row["packet_id"], {}))
            if not isinstance(loaded, str):
                batch.context.append(loaded)
        if wanted is not None:
            found = {packet.packet_id for packet in batch.packets} | {packet_id for packet_id, _ in batch.problems}
            missing = "不在账本里，或者撤回了、换了版本" if any_state else "不在排队的包里"
            batch.problems.extend((packet_id, missing) for packet_id in sorted(wanted - found))
        _quote_steps(conn, data_dir, batch)
    finally:
        conn.close()
    return batch


def queued_packets(settings: Settings, library: str) -> list[tuple[str, float, str]]:
    """排着队要抽的包（和 load_queued 取的一样，failed 的也在里面）：(包号, 导出的时间（包头的 covers_to）, extraction)，
    按导出的先后、一样的按包号。只读账本，不读归档（放现有关系时一次只抽一个包，命令行拿它挑、数还有几个排着）。"""
    conn = connect_readonly(settings.library(library).db_path)
    try:
        queued = {str(row["packet_id"]) for row in conn.execute(_QUEUED)}
        rows = conn.execute(
            "SELECT packet_id, covers_to_epoch, extraction FROM packets AS p WHERE " + _USABLE
        ).fetchall()
    finally:
        conn.close()
    found = {
        str(row["packet_id"]): (float(row["covers_to_epoch"] or 0), str(row["extraction"]))
        for row in rows
        if str(row["packet_id"]) in queued
    }
    return sorted(
        ((packet_id, when, state) for packet_id, (when, state) in found.items()), key=lambda one: (one[1], one[0])
    )


def indexed_sentences(conn: sqlite3.Connection, packet_id: str) -> tuple[str, dict[str, str | None]]:
    """原文索引里这个包 (句子编号, 原文) 的指纹，和单条撤回了的句子（连同因为什么）。"""
    digest = hashlib.sha256()
    for sentence in conn.execute(
        "SELECT sentence_id, text FROM raw_sentences WHERE packet_id = ? ORDER BY seq", (packet_id,)
    ):
        digest.update(f"{sentence['sentence_id']}\t{sentence['text']}\n".encode("utf-8"))
    return digest.hexdigest(), withdrawn_lines(conn, packet_id)


def load_indexed_packet(
    data_dir: Path, row: sqlite3.Row, indexed: str, withdrawn: Mapping[str, str | None]
) -> NormalizedPacket | str:
    """读归档、核对、做 L1。用不上的返回原因。"""
    packet_id = row["packet_id"]
    try:
        raw = (data_dir / row["archive_path"]).read_bytes()
    except OSError:
        return "归档读不了"
    try:
        packet = parse_packet(raw, filename=f"{packet_id}.md")
    except Rejected as rejected:
        return f"归档解析不了：{rejected.code}"
    if packet.content_hash != row["content_hash"] or packet.header.revision != row["revision"]:
        return "归档和包登记对不上"
    # 句子编号和原文要和原文索引一样：分句的规矩改了却没重建索引，证据就对不上原文了
    digest = hashlib.sha256()
    for sentence in iter_sentences(packet):
        digest.update(f"{sentence.sentence_id}\t{sentence.text}\n".encode("utf-8"))
    if digest.hexdigest() != indexed:
        return "原文索引和归档对不上"
    try:
        return normalize(packet, withdrawn=withdrawn)
    except MailNotInstalled as missing:  # 邮件包，这台没装邮件那一半（正式库）：这一包用不上，别的包照做
        return str(missing)


# ---------- 只在引用里看到过的话（D101） ----------


# 原文索引的 copy_role（写账时 L1 认的，第五轮第 50 条）：能当原话、可以当证据的引用、都不是；
# 回信的人插在引用里的话（能当原话，撤回原话时也要标上，第五轮审阅第 1 条）
ROLE_OTHER, ROLE_ORIGINAL, ROLE_COPY, ROLE_INSERTED = 0, 1, 2, 3


def _quote_steps(conn: sqlite3.Connection, data_dir: Path, batch: Batch) -> None:
    """插在引用里的话撤回了的改回引用，只在引用里看到过的话谁当证据（javmem.application.extraction.quotes）。没装那一半（正式库）跳过：
    邮件包取包时就挡下了，对话包没有引用，账本里也没有记着的引用（quote_holders 只有写邮件包时才写），没有要算的。"""
    try:
        from javmem.application.extraction.quotes import choose_quote_evidence, withdrawn_insertions
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.application.extraction.quotes"):
            return
        raise
    withdrawn_insertions(conn, batch)
    choose_quote_evidence(conn, data_dir, batch)


def one_packet(settings: Settings, library: str, batch: Batch, *, verb: str = "抽") -> tuple[Batch, list[str]]:
    """提示词带现有关系时一次只处理一个包：这一批里导出最早的那个（包头的 covers_to，一样的按包号，和预处理 B 的先后一样）。
    选定以后照“只点名这一个包”重新取一遍（上文、邮件往来串里以前的信都只照这个包算），切出来的窗口和 javmem write --packet
    这个包时一样，键才对得上。返回只剩它的一批，和要打出来的话：还有几个排着；点了名、导出更早的还没写账的，提醒一句。"""
    if not batch.packets:
        return batch, []
    queued = queued_packets(settings, library)
    state = {packet_id: extraction for packet_id, _, extraction in queued}

    def order(packet: NormalizedPacket) -> tuple[float, str]:
        return (packet.header.covers_to.timestamp(), packet.packet_id)

    # 写账标成 failed 的（有重调也没用的窗口，排队修）先跳过：不然它排在最前面，一次一个包就一直挑它；只剩它们的时候才挑
    waiting = [packet for packet in batch.packets if state.get(packet.packet_id) != "failed"]
    first = min(waiting or batch.packets, key=order)
    when = order(first)
    passed = [
        packet.packet_id for packet in batch.packets if state.get(packet.packet_id) == "failed" and order(packet) < when
    ]
    left = [packet_id for packet_id, _, extraction in queued if packet_id != first.packet_id and extraction != "failed"]
    earlier = [
        packet_id
        for packet_id, epoch, extraction in queued
        if packet_id != first.packet_id and extraction != "failed" and (epoch, packet_id) < when
    ]
    if verb == "抽":
        lines = [
            f"这次只抽 {first.packet_id}（一次一个包，这一批里导出最早的那个）；"
            + (
                f"还有 {len(left)} 个包排着：先 javmem write --packet {first.packet_id} 写完这个包，再接着抽"
                if left
                else "没有别的包排着"
            )
        ]
    else:
        lines = [f"这次只{verb} {first.packet_id}（提示词带现有关系：一次一个包，这一批里导出最早的那个）"]
    if passed:
        lines.append(
            f"导出更早的 {len(passed)} 个包标成了 failed（有重调也没用的窗口），先跳过；修好以后 javmem extract --retry-failed --packet 包号"
        )
    if earlier and verb == "抽":
        lines.append(f"注意：导出更早的 {len(earlier)} 个包还没写账，这个包看不到它们写进账本的关系")
    alone = load_queued(settings, library, packet_ids=[first.packet_id])
    problems = [*batch.problems, *(one for one in alone.problems if one not in batch.problems)]
    return replace(alone, problems=problems), lines


def left_after_write(settings: Settings, library: str) -> list[str]:
    """放现有关系是一次抽一个包：写完提醒还有几个排着（标成 failed 的另说）。没有排着的回空的。"""
    found = queued_packets(settings, library)
    left = [packet_id for packet_id, _, extraction in found if extraction != "failed"]
    failed = len(found) - len(left)
    if not left:
        return []
    return [
        f"还有 {len(left)} 个包排着：提示词带现有关系，一次抽一个包，接着 javmem extract"
        + (f"（另有 {failed} 个标成了 failed）" if failed else "")
    ]
