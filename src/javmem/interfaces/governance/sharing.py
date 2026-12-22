"""管理点名共享与分区外发的预览、确认和撤回。"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from javmem.application.graph import hook as graph_hook
from javmem.application.intake.intake import (
    IntakeBusy,
)
from javmem.domain.intake.sources import load_registry
from javmem.infrastructure.storage.ledger import (
    open_ledger,
)
from javmem.infrastructure.storage.store import StoreBusy
from javmem.infrastructure.storage.write_lock import WriteBusy
from javmem.interfaces.commands.console import (
    EXIT_ATTENTION,
    EXIT_BUSY,
    EXIT_OK,
    emit,
    print_error,
)
from javmem.interfaces.governance.projection import graph_after_admin, say_graph
from javmem.shared.runtime.config import ConfigError, Settings


def _share_names(values: Sequence[str]) -> dict[str, list[str]]:
    """--name 实体编号=叫法（可以写几次，同一个实体写几个叫法）。"""
    names: dict[str, list[str]] = {}
    for value in values:
        entity_id, sep, name = value.partition("=")
        if not sep or not entity_id.strip() or not name.strip():
            raise ConfigError(f"--name 要写成 实体编号=叫法（{value} 不是）")
        names.setdefault(entity_id.strip(), []).append(name.strip())
    return names


def _cmd_share(args: argparse.Namespace, settings: Settings) -> int:
    """点名共享（H3.4，javmem.share）：主人点名一条事实，在通用区写一条新的，原条不动。不加 --yes 只打出卡上那一份和指纹。"""
    from javmem.application.governance import share as sharing  # 只有这一条命令用

    if args.fact and args.relation:
        raise ConfigError("--fact、--relation 只写一个")
    if args.relation:
        args.fact = args.relation  # 关系（第 5 步）走同一条路，编号 R 开头
    if args.undo is not None:
        if args.fact or args.yes or args.list or args.resume:
            raise ConfigError("--undo 不和别的一起写")
        try:
            undone = sharing.undo_share(settings, args.library, args.undo)
        except (IntakeBusy, WriteBusy, StoreBusy) as busy:
            print_error(busy)
            return EXIT_BUSY
        except sharing.ShareError as error:
            print_error(error)
            return EXIT_ATTENTION
        graph = graph_after_admin(settings, args.library)  # 主图（J5.6）：撤回做完、锁都放了以后
        if args.json:
            emit(json.dumps({**undone.as_dict(), "graph": graph.as_dict()}, ensure_ascii=False, indent=2))
        else:
            withdrawn = undone.withdrawn
            emit(
                f"收回共享 #{undone.share_id}：小包 {undone.packet_id} 撤回了，通用区里的 {undone.item_id or '那条（还没写成）'}"
                "删了，原条不动"
            )
            if withdrawn is not None and withdrawn.query_log_deleted is not None:
                emit(f"问答日志：查回过它的问答删了 {withdrawn.query_log_deleted} 行")
            for problem in [
                *(withdrawn.problems if withdrawn else []),
                *(withdrawn.query_log_problems if withdrawn else []),
            ]:
                emit(f"没做成：{problem}")
        say_graph(args, graph, withdrawn=True)
        problems = undone.withdrawn is not None and bool(undone.withdrawn.query_log_problems)
        return EXIT_OK if graph.status in graph_hook.FINE and not problems else EXIT_ATTENTION
    if args.resume:
        if args.fact or args.yes or args.list:
            raise ConfigError("--resume 不和别的一起写")
        try:
            done = sharing.resume(settings, args.library)
        except (IntakeBusy, WriteBusy, StoreBusy) as busy:  # 接着撤回断在中间的收回，结果库被占着也说忙
            print_error(busy)
            return EXIT_BUSY
        except sharing.ShareError as error:
            print_error(error)
            return EXIT_ATTENTION
        emit(f"上一次没做完的共享接着做完了：{'、'.join(f'#{one}' for one in done)}" if done else "没有没做完的共享")
        graph = graph_after_admin(settings, args.library)
        say_graph(args, graph)
        return EXIT_OK if graph.status in graph_hook.FINE else EXIT_ATTENTION
    if args.list:
        if args.fact or args.yes:
            raise ConfigError("--list 不和别的一起写")
        items = sharing.list_shares(settings, args.library)
        if args.json:
            emit(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            for item in items:
                emit(sharing.summarize(item))
            emit(f"共享过 {len(items)} 条" if items else "还没共享过")
        return EXIT_OK
    if not args.fact:
        raise ConfigError("要写 --fact 事实编号或者 --relation 关系编号（看共享过的用 --list）")
    names = _share_names(args.name)
    sharing.share_source(load_registry(settings.sources_file), args.library)  # 登记表里没有共享用的来源：先说
    if not args.yes:
        if args.confirm is not None:
            raise ConfigError("--confirm 要和 --yes 一起写")
        conn = open_ledger(settings.library(args.library))
        try:
            draft = sharing.make_draft(
                conn,
                settings,
                args.library,
                args.fact,
                text=args.text,
                value=args.value,
                names=names,
                allow_sensitive=args.allow_sensitive,
            )
        except sharing.ShareError as error:
            print_error(error)
            return EXIT_ATTENTION
        finally:
            conn.close()
        if args.json:
            emit(json.dumps(draft.as_dict(), ensure_ascii=False, indent=2))
        else:
            for line in sharing.card_lines(draft):
                emit(line)
            emit(f"主人点了头再跑：同一条命令加 --yes --confirm {draft.fingerprint}")
        return EXIT_OK
    if not args.confirm:
        raise ConfigError("--yes 要带 --confirm 指纹（不加 --yes 跑一遍，卡上有指纹）")
    try:
        report = sharing.share_fact(
            settings,
            args.library,
            args.fact,
            confirm=args.confirm,
            text=args.text,
            value=args.value,
            names=names,
            allow_sensitive=args.allow_sensitive,
            embedder=sharing.default_embedder(),
        )
    except (IntakeBusy, WriteBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except sharing.ShareError as error:
        print_error(error)
        return EXIT_ATTENTION
    graph = graph_after_admin(settings, args.library)  # 主图（J5.6）：锁都放了以后
    if args.json:
        emit(json.dumps({**report.as_dict(), "graph": graph.as_dict()}, ensure_ascii=False, indent=2))
    else:
        if report.resumed:
            emit(f"上一次没做完的共享接着做完了：{'、'.join(f'#{one}' for one in report.resumed)}")
        emit(f"共享 #{report.share_id}：{args.fact} → 通用区的 {report.item_id}（小包 {report.packet_id}）")
        for problem in report.problems:
            emit(f"没做成：{problem}")
    say_graph(args, graph)
    return EXIT_OK if graph.status in graph_hook.FINE else EXIT_ATTENTION


def _cmd_outward(args: argparse.Namespace, settings: Settings) -> int:
    """明说才放（D387 ①，javmem.application.governance.outward）：--scan 找新来的确认、核、放、撤、通知主人（javmem cycle 收件以后跑这个）；
    --list 看放出清单；--undo、--approve 是主人在命令行撤一条、再确认一条带敏感的。"""
    from javmem.application.governance import outward  # 只有这一条命令用

    chosen = [name for name in ("scan", "list") if getattr(args, name)] + [
        name for name in ("undo", "approve") if getattr(args, name) is not None
    ]
    if len(chosen) != 1:
        raise ConfigError("--scan、--list、--undo、--approve 写一个")
    if args.show is not None and not args.list:
        raise ConfigError("--show 只跟 --list 一起用")
    if args.list:
        items = outward.list_releases(settings, args.library)
        if args.show is not None:  # 这一条照原样给（带敏感的原话也给）：在本机终端自己跑，别叫机器人、Claude 跑
            items = [item for item in items if item["outward_id"] == args.show]
            if not items:
                print_error(outward.OutwardError(f"没有放出 #{args.show}"))
                return EXIT_ATTENTION
        else:  # 带敏感、private 的不显示原话（v0.12.1 复审第 4 条）
            items = [outward.masked(item) for item in items]
        if args.json:
            emit(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            for item in items:
                emit(outward.summarize(item))
            emit(f"放出过 {len(items)} 条" if items else "还没放出过")
        return EXIT_OK
    try:
        if args.scan:
            report = outward.scan(settings, args.library)
        elif args.undo is not None:
            report = outward.undo(settings, args.library, args.undo)
        else:
            report = outward.approve(settings, args.library, args.approve)
    except (IntakeBusy, WriteBusy, StoreBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except outward.OutwardError as error:
        print_error(error)
        return EXIT_ATTENTION
    graph = graph_after_admin(settings, args.library) if report.undone else None  # 撤回了小包：主图跟着清
    if args.json:
        emit(
            json.dumps({**report.as_dict(), "graph": graph.as_dict() if graph else None}, ensure_ascii=False, indent=2)
        )
    elif not report.enabled:
        emit("没开明说才放（没设 JAVMEM_OUTWARD_FILE），跳过")
    else:
        parts = [
            f"{label} {'、'.join(f'#{one}' for one in ids)}"
            for label, ids in (
                ("放出", report.released),
                ("等主人再确认", report.held),
                ("撤了", report.undone),
                ("过期没放", report.expired),
            )
            if ids
        ]
        if report.refused:
            parts.append(
                f"拒了 {len(report.refused)} 句（" + "、".join(sorted({one["reason"] for one in report.refused})) + "）"
            )
        emit("；".join(parts) if parts else "没有新的确认")
        if report.notices:
            emit(f"通知主人 {report.notices} 条")
        for problem in report.problems:
            emit(f"没做成：{problem}")
    if graph is not None:
        say_graph(args, graph, withdrawn=True)
    fine = graph is None or graph.status in graph_hook.FINE
    return EXIT_OK if fine and not report.problems else EXIT_ATTENTION


def register(commands: argparse._SubParsersAction) -> None:
    """注册需要显式确认或授权的共享命令。"""
    share_cmd = commands.add_parser("share", help="点名共享（H3.4）：主人点名一条事实，在通用区写一条新的，原条不动")
    share_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    share_cmd.add_argument("--fact", metavar="编号", help="要共享的事实（F 开头）")
    share_cmd.add_argument(
        "--relation", metavar="编号", help="要共享的关系（R 开头）：两头的名字都要写在共享出去的那句话里"
    )
    share_cmd.add_argument("--text", metavar="文字", help="共享出去的那句话改写成这样（不写照原条的话）")
    share_cmd.add_argument("--value", metavar="值", help="共享出去的值改成这个（要写在那句话里）")
    share_cmd.add_argument(
        "--name",
        action="append",
        default=[],
        metavar="实体编号=叫法",
        help="带出去的名字指定成这个（要写在那句话里），可以写几次",
    )
    share_cmd.add_argument(
        "--allow-sensitive", action="store_true", help="原条带敏感标记：主人另起一张卡确认过了，共享出去的不带标记"
    )
    share_cmd.add_argument("--yes", action="store_true", help="写进去（要带 --confirm 卡上的指纹）")
    share_cmd.add_argument("--confirm", metavar="指纹", help="主人看过、点了头的那一份的指纹")
    share_cmd.add_argument("--list", action="store_true", help="列出共享过的")
    share_cmd.add_argument("--resume", action="store_true", help="只把上一次没做完的共享（连同收回）接着做完")
    share_cmd.add_argument(
        "--undo", type=int, metavar="编号", help="收回这一次共享（--list 里的 # 后面的数字）：撤回小包，原条不动"
    )
    share_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    share_cmd.set_defaults(func=_cmd_share)
    outward_cmd = commands.add_parser(
        "outward", help="明说才放（D387 ①）：主人、管理人明说了，把里格的话抄一份到这个话题的外格"
    )
    outward_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    outward_cmd.add_argument(
        "--scan", action="store_true", help="找新来的确认、核、放、撤、通知主人（javmem cycle 收件以后跑）"
    )
    outward_cmd.add_argument("--list", action="store_true", help="列出放出过的（带敏感的不显示原话）")
    outward_cmd.add_argument(
        "--show",
        type=int,
        metavar="编号",
        help="跟 --list 一起：只给这一条、原话照给（带敏感的也给）；在本机终端自己跑，别叫机器人跑",
    )
    outward_cmd.add_argument(
        "--undo", type=int, metavar="编号", help="撤这一条（--list 里 # 后面的数字）：撤回小包，里面的原话不动"
    )
    outward_cmd.add_argument("--approve", type=int, metavar="编号", help="主人再确认这一条带敏感的，放出去")
    outward_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    outward_cmd.set_defaults(func=_cmd_outward)
