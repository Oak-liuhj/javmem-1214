"""版本、备份恢复、任务计划和巡检。"""

from __future__ import annotations

import argparse
import json

from javmem import __version__
from javmem.application.operations.patrol import AckError, acknowledge, patrol_report
from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_OK, emit, print_error
from javmem.shared.runtime.config import Settings


def _cmd_version(args: argparse.Namespace, settings: Settings) -> int:
    emit(f"javmem {__version__}")
    return EXIT_OK


def _cmd_versions(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.versions import run as run_versions

    return run_versions(args, out=emit)


def _cmd_backup(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.backup import run_backup

    return run_backup(args, settings, out=emit)


def _cmd_cycle(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.cycle import run_cycle

    return run_cycle(args, settings, out=emit)


def _cmd_schedule(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.interfaces.operations.schedule_cli import run as run_schedule

    return run_schedule(args, settings, out=emit)


def _cmd_sources(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.newbot import run as run_sources

    return run_sources(args, settings, out=emit)


def _cmd_restore_check(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.backup import run_restore_check

    return run_restore_check(args, settings, out=emit)


def _cmd_patrol(args: argparse.Namespace, settings: Settings) -> int:
    """巡检。有要看的事退出码是 1，方便部署方接提醒。--ack 把看过了的标上，以后不再报。"""
    if args.ack or args.ack_kind:
        try:
            marked = acknowledge(settings, args.ack, args.ack_kind)
        except AckError as error:
            print_error(error)
            return EXIT_ATTENTION
        emit(f"标了看过了 {len(marked)} 条：{'、'.join(marked) or '没有'}")
        return EXIT_OK
    report = patrol_report(settings)
    items = report.items
    if args.json:  # 这一回没看的几种（checks_skipped）跟在后面
        emit(json.dumps([item.to_dict() for item in report.everything()], ensure_ascii=False, indent=2))
    else:
        for item in items:
            prefix = f"[{item.library}] " if item.library else ""
            repeated = f"（来了 {item.count} 次）" if item.count and not item.kind.startswith("failed_") else ""
            ref = f"  〔{item.ref}〕" if item.ref else ""
            emit(f"{prefix}{item.kind}：{item.message}{repeated}{ref}")
        for item in report.skipped:  # 不算要看的
            emit(f"{item.kind}：{item.message}")
        for note in report.notes:  # 不用管，说一声
            emit(note)
        emit(f"巡检：{len(items)} 件要看" if items else "巡检：没有要看的")
        if any(item.ref for item in items):
            emit("看过了不用再报的：javmem patrol --ack 〔〕里的编号，或者 --ack-kind 种类")
    return EXIT_ATTENTION if items else EXIT_OK


def register_versions(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册版本查询。"""
    from javmem.application.operations import rebuild, release

    for name, module, handler in (("rebuild", rebuild, _cmd_rebuild), ("release", release, _cmd_release)):
        command = commands.add_parser(name, help=(module.__doc__ or name).splitlines()[0])
        module.add_arguments(command)
        command.set_defaults(func=handler)
    version = commands.add_parser("version", help="看版本")
    version.set_defaults(func=_cmd_version)

    versions_cmd = commands.add_parser(
        "versions",
        help="这一套现在用的全部版本（U2）：代码、账本、规则、提示词、模型、探针；--save 存基准（仓库外），--check 和基准比",
    )
    from javmem.application.operations.versions import add_arguments as _versions_arguments

    _versions_arguments(versions_cmd)
    versions_cmd.set_defaults(func=_cmd_versions)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册备份恢复、周期任务和来源管理。"""
    from javmem.application.operations.backup import add_backup_arguments, add_restore_arguments

    backup_cmd = commands.add_parser(
        "backup", help="备份（U2）：拿锁、在线备份 SQLite、拷归档和配置、记清单，--push 再推到异地"
    )
    add_backup_arguments(backup_cmd)
    backup_cmd.set_defaults(func=_cmd_backup)
    restore_cmd = commands.add_parser(
        "restore-check", help="恢复核对（U2）：核清单、恢复到新目录、照撤回清单再删一遍、比巡检"
    )
    add_restore_arguments(restore_cmd)
    restore_cmd.set_defaults(func=_cmd_restore_check)

    cycle_cmd = commands.add_parser(
        "cycle", help="按时跑的一轮（D248）：前面的程序、收件、抽取（每回封顶）、写账、同步主图，剩下的下一回接着"
    )
    from javmem.application.operations.cycle import add_arguments as _cycle_arguments

    _cycle_arguments(cycle_cmd)
    cycle_cmd.set_defaults(func=_cmd_cycle)

    schedule_cmd = commands.add_parser(
        "schedule", help="按时跑（D248）：把一轮和提醒、巡检、备份、查版本、登录时起主图注册成计划任务，看状态"
    )
    from javmem.interfaces.operations.schedule_cli import add_arguments as _schedule_arguments

    _schedule_arguments(schedule_cmd)
    schedule_cmd.set_defaults(func=_cmd_schedule)

    sources_cmd = commands.add_parser(
        "sources",
        help="新 Bot（D256）：add 照规矩拟好区、来源登记、转换规则、身份、Bot 名单，加 --yes 才写；pending 看没登记的流",
    )
    from javmem.application.operations.newbot import add_arguments as _sources_arguments

    _sources_arguments(sources_cmd)
    sources_cmd.set_defaults(func=_cmd_sources)


def register_patrol(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册巡检。"""
    patrol = commands.add_parser("patrol", help="巡检")
    patrol.add_argument("--json", action="store_true", help="输出 JSON")
    patrol.add_argument(
        "--ack",
        action="append",
        default=[],
        metavar="编号",
        help="这条看过了，以后不再报（巡检〔〕里的编号），可以写几次",
    )
    patrol.add_argument(
        "--ack-kind", action="append", default=[], metavar="种类", help="这一种现在的提醒都标看过了，可以写几次"
    )
    patrol.set_defaults(func=_cmd_patrol)


def _cmd_rebuild(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.rebuild import run_rebuild

    return run_rebuild(args, settings)


def _cmd_release(args: argparse.Namespace, settings: Settings) -> int:
    from javmem.application.operations.release import run

    return run(args, settings)
