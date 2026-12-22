"""L2 切窗的邮件那一半（D314 ③，H3.23 减肥：从 javmem.domain.extraction.window 原样劈出来，入口去掉了打头的下划线）。

一个往来串放进同一个窗口，按 date 排，往来串可以跨包；小的往来串几个装一个窗口，一个往来串自己就超了才按封拆开，
后面的窗口带前面几封当上文（规矩写在 javmem.domain.extraction.window 开头）。正式库不装：build_windows 碰上邮件包才 import 这里，
邮件包在正式库取包时就挡下了。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from javmem.domain.extraction.normalize import NormalizedPacket, Scope, Unit
from javmem.domain.extraction.window import (
    Window,
    WindowAssembler,
    WindowConfig,
    WindowNumbering,
    pack_windows,
    window_chars,
    window_context,
    window_pieces,
)


def _thread_key(order: dict[str, int], unit: Unit) -> tuple[float, int, str, int, int, str]:
    message = unit.mail.message_id if unit.mail is not None else ""
    return (
        unit.said_at.timestamp(),
        order.get(unit.packet_id, len(order)),
        unit.packet_id,
        unit.section_no,
        unit.part,
        message,
    )


def _threads(units: Iterable[Unit], order: dict[str, int]) -> dict[str, list[Unit]]:
    threads: dict[str, list[Unit]] = defaultdict(list)
    for unit in units:
        assert unit.mail is not None
        threads[unit.mail.thread_id].append(unit)
    for thread in threads.values():
        thread.sort(key=lambda unit: _thread_key(order, unit))
    return threads


def _first_target_packet(units: Iterable[Unit]) -> str:
    return next(unit.packet_id for unit in units if any(line.target for line in unit.lines))


def mail_windows(
    packets: Sequence[NormalizedPacket],
    pool: Sequence[NormalizedPacket],
    config: WindowConfig,
    number: WindowNumbering,
) -> list[Window]:
    """依照邮件线程与引用边界切分窗口。"""
    order = {packet.packet_id: index for index, packet in enumerate(packets)}
    groups: dict[tuple[str, Scope], list[Unit]] = defaultdict(list)
    for packet in packets:
        groups[(packet.header.source, packet.scope)].extend(window_pieces(packet.units, config))
    earlier: dict[tuple[str, Scope], list[Unit]] = defaultdict(list)
    for packet in pool:
        earlier[(packet.header.source, packet.scope)].extend(window_pieces(packet.units, config))

    windows: list[Window] = []
    for key in sorted(groups):
        source, scope = key
        threads = _threads(groups[key], order)
        before = _threads(earlier.get(key, []), {})
        ordered = sorted(threads.items(), key=lambda item: (_thread_key(order, item[1][0]), item[0]))

        batch: list[tuple[str, list[Unit]]] = []
        size = count = 0

        def emit(parts: Sequence[tuple[str, list[Unit], list[Unit]]]) -> None:
            """parts 是 (往来串, 这个窗口里它的信, 它前面的信)。"""
            assembler = WindowAssembler()
            for thread_no, (_, units, prior) in enumerate(parts, 1):
                if prior:
                    assembler.add_context(window_context(prior, len(prior), (), units[0].said_at, config), thread_no)
                for unit in units:
                    assembler.add_unit(unit, thread_no=thread_no)
            if assembler.targets:
                first = _first_target_packet(unit for _, units, _ in parts for unit in units)
                window = assembler.window(number.next(first), source, "email", scope)
                if window is not None:
                    windows.append(window)

        def flush() -> None:
            nonlocal batch, size, count
            if batch:
                emit([(thread_id, units, before.get(thread_id, [])) for thread_id, units in batch])
            batch, size, count = [], 0, 0

        for thread_id, units in ordered:
            chars = sum(window_chars(unit.lines) for unit in units)
            if chars > config.max_chars or len(units) > config.max_units:
                # 一个往来串自己就超了：按封拆开，后面的带前面的当上文
                flush()
                for start, end in pack_windows(units, config):
                    prior = [*before.get(thread_id, []), *units[:start]]
                    emit([(thread_id, units[start:end], prior)])
                continue
            if batch and (size + chars > config.max_chars or count + len(units) > config.max_units):
                flush()
            batch.append((thread_id, units))
            size += chars
            count += len(units)
        flush()
    return windows
