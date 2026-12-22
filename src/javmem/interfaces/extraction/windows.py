"""预览本地记忆包如何切分为抽取窗口。"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from javmem.application.extraction.batch import Batch, load_queued
from javmem.application.extraction.render import render_window
from javmem.domain.extraction.normalize import L1_VERSION
from javmem.domain.extraction.window import L2_VERSION, Window, build_windows
from javmem.domain.governance.redaction import RedactionPattern, load_patterns
from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_OK, emit, print_error
from javmem.shared.runtime.config import ConfigError, Settings


def windows_report(
    library: str, batch: Batch, windows: Sequence[Window], patterns: Sequence[RedactionPattern]
) -> dict[str, object]:
    """每包几个窗口、每个窗口多大。只有数，不抄原文。"""
    windows_of: dict[str, list[str]] = {packet.packet_id: [] for packet in batch.packets}
    chars_of: dict[str, int] = {packet.packet_id: 0 for packet in batch.packets}
    rows = []
    context_chars = rendered_chars = 0
    for window in windows:
        stats = window.stats()
        length = len(render_window(window, patterns).text)
        stats["rendered_chars"] = length
        context_chars += sum(len(line.text) for line in window.lines if not line.target)
        rendered_chars += length
        rows.append(stats)
        for line in window.targets:
            chars_of[line.packet_id] += len(line.text)
            if window.window_id not in windows_of[line.packet_id]:
                windows_of[line.packet_id].append(window.window_id)
    packets = [
        {
            "packet_id": packet.packet_id,
            "channel": packet.header.channel,
            "scope": packet.scope.as_dict(),
            "kinds": dict(sorted(packet.kinds.items())),
            "attachment_notes": packet.attachment_notes,
            "windows": windows_of[packet.packet_id],
            "target_chars": chars_of[packet.packet_id],
        }
        for packet in batch.packets
    ]
    totals = {
        "packets": len(batch.packets),
        "windows": len(rows),
        "target_chars": sum(chars_of.values()),
        "context_chars": context_chars,
        "rendered_chars": rendered_chars,
    }
    return {
        "library": library,
        "l1": L1_VERSION,
        "l2": L2_VERSION,
        "packets": packets,
        "windows": rows,
        "problems": [{"packet_id": packet_id, "reason": reason} for packet_id, reason in batch.problems],
        "totals": totals,
    }


def _cmd_windows(args: argparse.Namespace, settings: Settings) -> int:
    """L1 规整、L2 切窗，看每包几个窗口、每个窗口多大。不调模型，不写账本。"""
    patterns = load_patterns(settings.redaction_file)
    batch = load_queued(settings, args.library, packet_ids=args.packet)
    windows = build_windows(batch.packets, context_pool=batch.context)
    if args.show is not None:
        window = next((window for window in windows if window.window_id == args.show), None)
        if window is None:
            print_error(ConfigError(f"没有这个窗口：{args.show}"))
            return EXIT_ATTENTION
        emit(render_window(window, patterns).text)
        return EXIT_OK
    report = windows_report(args.library, batch, windows, patterns)
    if args.report is not None:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        emit(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for packet in batch.packets:
            count = sum(1 for window in windows if packet.packet_id in window.target_packets)
            emit(f"{packet.packet_id}：{count} 个窗口")
        for packet_id, reason in batch.problems:
            emit(f"没用上 {packet_id}：{reason}")
        totals = report["totals"]
        assert isinstance(totals, dict)
        emit(
            f"一共 {totals['packets']} 个包，{totals['windows']} 个窗口，"
            f"正文 {totals['target_chars']} 字，上文 {totals['context_chars']} 字"
        )
    return EXIT_ATTENTION if batch.problems else EXIT_OK


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册窗口预览。"""
    windows = commands.add_parser("windows", help="L1 规整、L2 切窗，看每包几个窗口、每个窗口多大")
    windows.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    windows.add_argument("--packet", action="append", help="只看这个包，可以写几次")
    windows.add_argument("--json", action="store_true", help="输出 JSON")
    windows.add_argument("--report", help="把 JSON 写到这个文件")
    windows.add_argument("--show", metavar="窗口", help="打印这个窗口发给模型的文字（打过码），会有原文")
    windows.set_defaults(func=_cmd_windows)
