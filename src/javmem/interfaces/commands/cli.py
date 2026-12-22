"""组装各业务命令，统一处理本机配置和持久化错误。"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence

from javmem.infrastructure.storage.ledger import LedgerError
from javmem.interfaces.commands.console import EXIT_CONFIG, print_error
from javmem.interfaces.query import commands as query
from javmem.shared.runtime.config import ConfigError, Settings


def build_parser(*, query_only: bool = False) -> argparse.ArgumentParser:
    """按既有帮助顺序注册所有命令与子命令。"""
    parser = argparse.ArgumentParser(prog="javmem", description="独立的记忆模块")
    commands = parser.add_subparsers(dest="command", required=True)
    # MCP 客户端各自拉起进程。查询启动时只组装只读命令，避开写账、抽取和评测的依赖。
    if query_only:
        query.register(commands)
        return parser

    from javmem.interfaces.commands import extensions
    from javmem.interfaces.evaluation import commands as evaluation
    from javmem.interfaces.extraction import extract, verify, windows, write
    from javmem.interfaces.governance import entities, export, review, sharing, withdrawal
    from javmem.interfaces.intake import commands as intake
    from javmem.interfaces.operations import commands as operations

    operations.register_versions(commands)
    evaluation.register_regression(commands)
    operations.register(commands)
    evaluation.register(commands)
    intake.register(commands)
    operations.register_patrol(commands)
    query.register(commands)
    intake.register_imports(commands)
    windows.register(commands)
    extract.register(commands)
    verify.register(commands)
    write.register(commands)
    withdrawal.register(commands)
    sharing.register(commands)
    review.register(commands)
    entities.register(commands)
    export.register(commands)
    evaluation.register_score(commands)
    extensions.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """从命令行启动 JavMem，返回约定的进程退出码。"""
    # Windows 控制台默认不是 UTF-8，打印中文前先改
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    arguments = sys.argv[1:] if argv is None else argv
    if arguments and arguments[0] == "query-service":
        from javmem.application.query.service import main as service_main

        return service_main(list(arguments[1:]))
    query_only = bool(arguments) and arguments[0] in query.QUERY_COMMANDS
    args = build_parser(query_only=query_only).parse_args(arguments)
    try:
        return args.func(args, Settings.from_env())
    except (ConfigError, LedgerError, sqlite3.Error, OSError) as error:  # OSError：数据目录用不了
        print_error(error)
        return EXIT_CONFIG


if __name__ == "__main__":
    sys.exit(main())
