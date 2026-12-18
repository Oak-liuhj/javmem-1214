"""离线回放、演练与质量评测的命令入口。"""

from __future__ import annotations

import argparse

from javmem.interfaces.commands.console import emit
from javmem.shared.runtime.config import Settings


def _cmd_regress(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.evaluation.regress.run import run as run_regress

    return run_regress(args, out=emit)


def _cmd_drill(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.interfaces.operations.drill_cli import run as run_drill

    return run_drill(args, out=emit)


def _cmd_demo(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.evaluation.examples.demo import run as run_demo

    return run_demo(args, out=emit)


def _cmd_gold(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.interfaces.evaluation.calib_cli import run_gold

    return run_gold(args, settings, out=emit)


def _cmd_selfcheck(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.evaluation.calib.selfcheck import run_selfcheck

    return run_selfcheck(args, settings, out=emit)


def _cmd_quiz(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.evaluation.calib.quiz import run_quiz

    return run_quiz(args, settings, out=emit)


def _cmd_score(args: argparse.Namespace, settings: Settings) -> int:
    """打分（J3.8）：不碰数据目录，只读点名的账本、结果库和金标准，写进 --out。"""
    del settings
    from javmem.evaluation.scoring.run import run

    return run(args, out=emit)


def register_regression(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册回归命令。"""
    regress_cmd = commands.add_parser(
        "regress", help="回归跑分（U2）：照套件重建金标准、调试题只检索、记账核一遍，和基准比（不调付钱的模型）"
    )
    from javmem.evaluation.regress.run import add_arguments as _regress_arguments

    _regress_arguments(regress_cmd)
    regress_cmd.set_defaults(func=_cmd_regress)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册演练和校准命令。"""
    drill_cmd = commands.add_parser(
        "drill", help="演练（U2）：delete 删除演练、poison 投毒演练（只在拷贝、临时数据目录上做）"
    )
    from javmem.interfaces.operations.drill_cli import add_arguments as _drill_arguments

    _drill_arguments(drill_cmd)
    drill_cmd.set_defaults(func=_cmd_drill)

    demo_cmd = commands.add_parser(
        "demo", help="编的演示（U3）：不要密钥、不调模型，收包、写账、查询、打分、撤回走一整圈"
    )
    from javmem.evaluation.examples.demo import add_arguments as _demo_arguments

    _demo_arguments(demo_cmd)
    demo_cmd.set_defaults(func=_cmd_demo)

    gold_cmd = commands.add_parser(
        "gold", help="自己做金标准（校准工具包）：prelabel 出草稿、review 审阅页面、check 核写得对不对"
    )
    from javmem.interfaces.evaluation.calib_cli import add_gold_arguments

    add_gold_arguments(gold_cmd)
    gold_cmd.set_defaults(func=_cmd_gold)

    selfcheck_cmd = commands.add_parser(
        "selfcheck",
        help="不用金标准的四个数（校准工具包）：两遍一样不一样、证据找得到的比例、合在一起对不上的、一样东西几个名字",
    )
    from javmem.evaluation.calib.selfcheck import add_selfcheck_arguments

    add_selfcheck_arguments(selfcheck_cmd)
    selfcheck_cmd.set_defaults(func=_cmd_selfcheck)

    quiz_cmd = commands.add_parser(
        "quiz",
        help="拿自己的题让模型答一遍、判一遍分（校准工具包，可选）：调 JAVMEM_LLM_* 配的模型、花钱，先 --dry-run",
    )
    from javmem.evaluation.calib.quiz import add_quiz_arguments

    add_quiz_arguments(quiz_cmd)
    quiz_cmd.set_defaults(func=_cmd_quiz)


def register_score(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册评分命令。"""
    score_cmd = commands.add_parser("score", help="打分：拿金标准给一边的抽取结果打分（J3.8，不调模型，输出放仓库外）")
    from javmem.evaluation.scoring.run import add_arguments as _score_arguments

    _score_arguments(score_cmd)
    score_cmd.set_defaults(func=_cmd_score)
