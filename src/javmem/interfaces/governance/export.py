"""面向资料所有者的全库导出，独立于按调用方权限过滤的查询接口。"""

from __future__ import annotations

import argparse
import json

from javmem.application.query.export import facts as export_facts
from javmem.application.query.export import packets as export_packets
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.console import EXIT_OK, emit
from javmem.shared.runtime.config import Settings


def _cmd_export_facts(args: argparse.Namespace, settings: Settings) -> int:
    """事实导出：一行一条 JSON，带来源和信任的标记。有原文，写到仓库外。"""
    conn = open_ledger(settings.library(args.library))
    try:
        written = 0
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            for item in export_facts(conn, hidden=args.hidden):
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
                written += 1
        packet_rows = 0
        if args.packets is not None:
            with open(args.packets, "w", encoding="utf-8", newline="\n") as handle:
                for item in export_packets(conn):
                    handle.write(json.dumps(item, ensure_ascii=False) + "\n")
                    packet_rows += 1
    finally:
        conn.close()
    emit(f"事实 {written} 条写到 {args.out}" + (f"，包 {packet_rows} 个写到 {args.packets}" if args.packets else ""))
    return EXIT_OK


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册管理用的账本导出。"""
    export = commands.add_parser(
        "export-facts", help="事实导出：一行一条 JSON，带来源和信任的标记（有原文，写到仓库外）"
    )
    export.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    export.add_argument("--out", required=True, help="写到这个文件（JSONL）")
    export.add_argument("--packets", help="每个包的来源、原文句按 origin 和说话人的数，写到这个文件（JSONL）")
    export.add_argument("--hidden", action="store_true", help="藏起来的事实（证据都撤回了）也导出")
    export.set_defaults(func=_cmd_export_facts)
