"""接入软变化判定、对照评测和图数据库扩展。"""

from __future__ import annotations

import argparse

from javmem.interfaces.commands.console import emit
from javmem.shared.runtime.config import Settings


def _cmd_soft(args: argparse.Namespace, settings: Settings) -> int:
    """软变化判定（J4.5）：find 找候选、judge 调 Claude 判、score 对答案，见 javmem.interfaces.extraction.soft_cli。"""
    from javmem.interfaces.extraction.soft_cli import run

    return run(args, settings, out=emit)


def _cmd_side(args: argparse.Namespace, settings: Settings) -> int:
    """Graphiti 支线（第 6 步）：init、run、sweep、status、export，见 javmem.interfaces.comparison.side_cli。"""
    from javmem.interfaces.comparison.side_cli import run

    return run(args, settings, out=emit)


def _cmd_graph(args: argparse.Namespace, settings: Settings) -> int:
    """主图（第 5 步 J5.1、J5.2）：init、sync、rebuild、status、export、check，见 javmem.interfaces.graph.graph_cli。"""
    from javmem.interfaces.graph.graph_cli import run

    return run(args, settings, out=emit)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册扩展命令。"""
    soft_cmd = commands.add_parser("soft", help="软变化判定（J4.5）：find 找候选、judge 调 Claude 判、score 对答案")
    from javmem.interfaces.extraction.soft_cli import add_arguments as _soft_arguments

    _soft_arguments(soft_cmd)
    soft_cmd.set_defaults(func=_cmd_soft)

    side_cmd = commands.add_parser(
        "side", help="Graphiti 支线（第 6 步）：本机 Qwen 抽、结果只进体检库，导出打分、扫一遍"
    )
    from javmem.interfaces.comparison.side_cli import add_arguments as _side_arguments

    _side_arguments(side_cmd)
    side_cmd.set_defaults(func=_cmd_side)

    graph_cmd = commands.add_parser("graph", help="主图（第 5 步）：接上图、同步、整张重建、导出、比对")
    from javmem.interfaces.graph.graph_cli import add_arguments as _graph_arguments

    _graph_arguments(graph_cmd)
    graph_cmd.set_defaults(func=_cmd_graph)
