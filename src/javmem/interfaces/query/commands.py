"""按部署身份通过命令行或本机标准输入输出查询。"""

from __future__ import annotations

import argparse
import json
import sys

from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_OK, emit
from javmem.shared.runtime.config import ConfigError, Settings

QUERY_COMMANDS = frozenset({"raw-search", "query", "serve"})


def _cmd_raw_search(args: argparse.Namespace, settings: Settings) -> int:
    """命令行查原文。身份只认环境变量 JAVMEM_CALLER，没有选身份、选库的参数。"""
    arguments: dict[str, object] = {"query": args.query}
    for name in ("limit", "time_from", "time_to", "source", "packet_id", "thread_id", "speaker", "context", "cursor"):
        value = getattr(args, name)
        if value is not None:
            arguments[name] = value
    if args.partition is not None:
        arguments["partitions"] = args.partition
    from javmem.application.query.tools import RAW_SEARCH, call_tool  # 和五个工具同一处过：配了问答日志的也记（D243 ③）

    result = call_tool(RAW_SEARCH, arguments, settings=settings)
    emit(json.dumps(result, ensure_ascii=False, indent=2))
    return EXIT_OK if result["ok"] else EXIT_ATTENTION


def _cmd_serve(args: argparse.Namespace, settings: Settings) -> int:
    """查询服务（J5.5）：stdio 上的 MCP 服务。身份只认环境变量 JAVMEM_CALLER，标准输入关了就退出。"""
    from javmem.interfaces.query.mcp import serve_stdio  # 用到才导入

    return serve_stdio(settings)


def _cmd_query(args: argparse.Namespace, settings: Settings) -> int:
    """命令行问一次五个工具里的一个（J5.5），输出和工具一样的 JSON。身份只认 JAVMEM_CALLER。"""
    from javmem.application.query.tools import call_tool

    text = args.arguments if args.arguments is not None else sys.stdin.read()
    try:
        arguments = json.loads(text) if text.strip() else {}
    except ValueError:
        raise ConfigError('参数要写成 JSON，比如 {"query": "报价单"}') from None
    if not isinstance(arguments, dict):
        raise ConfigError("参数只认大括号括起来的 JSON")
    result = call_tool(args.tool, arguments, settings=settings)
    emit(json.dumps(result, ensure_ascii=False, indent=2))
    return EXIT_OK if result["ok"] else EXIT_ATTENTION


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册本机查询和 MCP 服务。"""
    raw = commands.add_parser("raw-search", help="查原文，身份看环境变量 JAVMEM_CALLER")
    raw.add_argument("query", help="关键词。空格分开的几个词要命中同一句，每个词至少两个字")
    raw.add_argument("--limit", type=int, help="这一页最多几条，1 到 100，默认 20")
    raw.add_argument("--partition", action="append", help="只留这个分区的，可以写几次")
    raw.add_argument("--from", dest="time_from", metavar="时间", help="YYYY-MM-DD 或者带时区的完整时间")
    raw.add_argument("--to", dest="time_to", metavar="时间", help="同上，只写日期时那一天整天都算")
    raw.add_argument("--source", help="只查这个来源的包")
    raw.add_argument("--packet-id", help="只查这个包")
    raw.add_argument("--thread-id", help="只查这个邮件往来串")
    raw.add_argument("--speaker", help="只查这个说话人说的")
    raw.add_argument("--context", type=int, help="前后各带几句，0 到 5")
    raw.add_argument("--cursor", help="翻页，填上一页的 next_cursor")
    raw.set_defaults(func=_cmd_raw_search)

    serve = commands.add_parser("serve", help="查询服务（MCP，stdio），身份看环境变量 JAVMEM_CALLER")
    serve.set_defaults(func=_cmd_serve)

    query = commands.add_parser("query", help="问一次查询工具，输出和工具一样的 JSON，身份看环境变量 JAVMEM_CALLER")
    query.add_argument(
        "tool", choices=["memory_search", "entity_card", "timeline", "relation_at", "raw_search"], help="工具名"
    )
    query.add_argument("arguments", nargs="?", help='参数 JSON，比如 {"query": "报价单"}；不写就从标准输入读')
    query.set_defaults(func=_cmd_query)
