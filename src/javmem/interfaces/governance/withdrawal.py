"""撤回、恢复与彻底清理原文和派生数据。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType

from javmem.application.governance.withdraw import (
    WithdrawError,
    export_records,
    purge,
    require_side,
    unwithdraw,
    withdraw,
)
from javmem.application.graph import hook as graph_hook
from javmem.application.intake.intake import (
    IntakeBusy,
)
from javmem.infrastructure.storage.store import StoreBusy, require_store
from javmem.infrastructure.storage.write_lock import WriteBusy
from javmem.interfaces.commands.console import (
    EXIT_ATTENTION,
    EXIT_BUSY,
    EXIT_OK,
    count_text,
    emit,
    print_error,
    say,
)
from javmem.interfaces.governance.projection import graph_after_admin, say_graph
from javmem.shared.runtime.config import ConfigError, Settings


def _admin_dirs(args: argparse.Namespace, settings: Settings) -> tuple[Path | None, Path | None]:
    """管理命令的 L3 结果库和向量缓存：写了就要在，不写用数据目录下的（没有就不清）。"""
    store = Path(args.store) if args.store else None
    if store is not None:
        require_store(store)
    vectors = Path(args.vectors) if args.vectors else None
    if vectors is not None and not (vectors / "vectors.db").is_file():
        raise ConfigError(f"没有这个向量缓存：{vectors}")
    return store, vectors


def _write_report(args: argparse.Namespace, report: dict[str, object]) -> None:
    if args.report is not None:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        emit(json.dumps(report, ensure_ascii=False, indent=2))


def _cmd_withdraw(args: argparse.Namespace, settings: Settings) -> int:
    """撤回（J2.11）：按包或单条（事实、原文句）。默认只标记原文，派生的删掉。--undo 解除撤回，只按包。"""
    if args.undo:
        if args.fact or args.sentence or not args.packet:
            raise ConfigError("解除撤回只能按包：--undo --packet 包号")
        try:
            undone = unwithdraw(settings, args.library, args.packet)
        except (IntakeBusy, WriteBusy) as busy:
            print_error(busy)
            return EXIT_BUSY
        except WithdrawError as error:
            print_error(error)
            return EXIT_ATTENTION
        queued = [packet_id for packet_id in undone.packets if packet_id not in undone.resend]
        emit(f"解除撤回 {len(undone.packets)} 个包，重新排队：{'、'.join(queued) or '没有'}")
        if undone.resend:
            emit(
                f"这本账里没有这些包的登记（撤回记录是整本重建时导进来的），要再投一次原包：{'、'.join(undone.resend)}"
            )
        say_graph(args, graph_after_admin(settings, args.library))  # 主图（J5.6）
        return EXIT_OK
    if args.export is not None:
        if args.packet or args.fact or args.sentence or args.import_file:
            raise ConfigError("--export 不和别的一起写")
        exported = export_records(settings, args.library)
        Path(args.export).write_text(json.dumps(exported, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        emit(f"撤回的记录：包 {len(exported['packets'])} 个，单条 {len(exported['sentences'])} 句，写到 {args.export}")
        return EXIT_OK
    records = None
    if args.import_file is not None:
        if args.packet or args.fact or args.sentence:
            raise ConfigError("--import 不和 --packet、--fact、--sentence 一起写")
        try:
            records = json.loads(Path(args.import_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ConfigError(f"撤回记录读不了：{type(error).__name__}") from None
        if not isinstance(records, dict):
            raise ConfigError("撤回记录的格式不对")
    side = require_side(settings, args.library)  # 用过支线、这里又没装那一半：先停，什么都没动
    store, vectors = _admin_dirs(args, settings)
    try:
        report = withdraw(
            settings,
            args.library,
            packets=args.packet,
            facts=args.fact,
            sentences=args.sentence,
            store_dir=store,
            vectors_dir=vectors,
            records=records,
            refuse_mail_records=True,  # --import：只装 src 时记录里有邮件包的单句先拒（恢复核对照旧导）
        )
    except (IntakeBusy, WriteBusy, StoreBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except WithdrawError as error:
        print_error(error)
        return EXIT_ATTENTION
    graph = graph_after_admin(settings, args.library, vectors=vectors)  # 主图（J5.6）：撤回做完、锁都放了以后
    _write_report(args, {**report.to_dict(), "graph": graph.as_dict()})
    if not args.json:
        if not (args.packet or args.fact or args.sentence or records is not None):
            emit("没有点名的：只把结果库、向量缓存、跟着标的引用清了一遍")
        emit(
            f"撤回：包 {len(report.packets)} 个，事实 {len(report.facts)} 条，原文句 {len(report.sentences)} 句"
            f"（早就撤回了的 {len(report.already)} 个）"
        )
        if report.mails:
            emit(f"点到了邮件的主题、发件人，这几封信整封撤回了：{'、'.join(report.mails)}")
        if report.masked:
            emit(
                f"按事实撤回了这几封信的主题、发件人，信里别的句子还在，主题、说话人写成“[已撤回]”：{'、'.join(report.masked)}"
            )
        emit(
            f"账本：事实 {report.facts_before} → {report.facts_after}，说法 {report.claims_before} → {report.claims_after}；"
            f"改回排队的包 {len(report.requeued)} 个，要重抽"
        )
        if report.hidden:
            emit(f"证据都撤回了的冻结事实、关系 {len(report.hidden)} 条：先藏起来，进了待确认，等主人定")
        if report.lapsed:
            emit(
                f"跟着撤回的话定过的软变化 {len(report.lapsed)} 条，现在不算了：{'、'.join(f'#{one}' for one in report.lapsed)}（解除撤回又照算）"
            )
        store_text = f"窗口 {report.store_windows} 个、结果 {report.store_results} 个"
        emit(
            f"L3 结果库：{store_text}；向量缓存删了 {report.vectors_deleted} 条；软变化判定（soft.db）删了 {report.soft_deleted} 条"
        )
        if report.query_log_deleted is not None:  # 有问答日志的数据目录（D243 ③）
            emit(f"问答日志：查回来的东西指着撤回内容的问答删了 {report.query_log_deleted} 行")
        if report.cleared_claims or report.cleared_quarantine:  # J5.6
            emit(
                f"要重抽的窗口：别的包在里面写的说法先删了 {report.cleared_claims} 处（下一次 extract、write 照剩下的原文"
                f"重抽回来），隔离行删了 {report.cleared_quarantine} 行"
            )
        if report.copies_elsewhere:
            emit(
                f"别的地方还有一字不差、或者带着它的句子 {len(report.copies_elsewhere)} 句（转发、又说了一遍、回信的主题），没动，要看一下"
            )
        for line in (
            report.outward
        ):  # 明说才放出去的那份还在群里（复审第 4 条；0.13.1 起平常也打出来，原来只在 --json、--report 里）
            emit(line)
        for problem in report.problems:
            emit(f"没做成：{problem}")
    for problem in report.query_log_problems:  # 问答日志没清成的：--json 的也说（打到 stderr），退出码 1
        say(args, f"没做成：{problem}")
    say_graph(args, graph, withdrawn=True)
    _side_after_withdraw(args, settings, side)
    if report.query_log_problems:
        return EXIT_ATTENTION
    return EXIT_OK if graph.status in graph_hook.FINE else EXIT_ATTENTION


def _side_after_withdraw(
    args: argparse.Namespace,
    settings: Settings,
    side: ModuleType | None,
    purged: Mapping[str, Sequence[int]] | None = None,
) -> None:
    """撤回、彻底删除做完以后，支线的体检库也扫一遍（J6.4，javmem.side.hook）。没用过支线的库什么都不做。
    side：一开头 require_side 回的那一半；没接上（正式库，这个库也没用过支线，一开头核过）是 None，什么都不做。
    purged：彻底删除的包号 → 这一次删了哪几版（提示“体检库里可能还留着”只对进过体检库的那几版说）。
    要 JSON 输出的，支线的几句打到 stderr。"""
    if side is None:
        return

    def say(text: str) -> None:
        if args.json:
            print(text, file=sys.stderr)
        else:
            emit(text)

    side.after_withdraw(settings, args.library, purged=purged or {}, out=say)


def _cmd_purge(args: argparse.Namespace, settings: Settings) -> int:
    """彻底删除：撤回了的包（全部版本），或者替换下来的旧版本。删了就回不来，要加 --yes。"""
    if not args.yes:
        what = f"{args.packet} 第 {args.revision} 版" if args.revision is not None else f"{args.packet} 的全部版本"
        emit(f"会删掉 {what} 的归档文件和原文，回不来。确定的话加 --yes")
        return EXIT_ATTENTION
    side = require_side(settings, args.library)  # 用过支线、这里又没装那一半：先停，什么都没动
    store, vectors = _admin_dirs(args, settings)
    try:
        report = purge(
            settings, args.library, args.packet, revision=args.revision, store_dir=store, vectors_dir=vectors
        )
    except (IntakeBusy, WriteBusy, StoreBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except WithdrawError as error:
        print_error(error)
        return EXIT_ATTENTION
    graph = graph_after_admin(settings, args.library, vectors=vectors)  # 主图（J5.6）
    _write_report(args, {**report.to_dict(), "graph": graph.as_dict()})
    if not args.json:
        if report.already:
            emit(f"{args.packet} 早就彻底删除过了，又整理了一遍库文件")
        else:
            emit(
                f"彻底删除 {args.packet} 第 {'、'.join(map(str, report.revisions))} 版：归档文件 {len(report.files)} 个，"
                f"原文句 {report.sentences} 句；L3 结果库窗口 {report.store_windows} 个、结果 {report.store_results} 个；"
                f"向量缓存 {report.vectors_deleted} 条；软变化判定（soft.db）{report.soft_deleted} 条"
                + ("" if report.query_log_deleted is None else f"；问答日志 {report.query_log_deleted} 行")
            )
        if report.hidden:
            emit(f"证据都删掉了的冻结事实、关系 {len(report.hidden)} 条：先藏起来，进了待确认")
        for line in report.outward:  # 明说才放出去的那份还在群里、跟着取消了的（复审第 4 条；0.13.1 起平常也打出来）
            emit(line)
    say_graph(args, graph, withdrawn=True)
    if graph.status != "not_set_up" and report.revisions:  # 这本账接着主图、这一次真删了：社区版磁盘上可能还留着
        say(args, graph_hook.purge_note(args.library, synced=graph.status in graph_hook.FINE))
    _side_after_withdraw(args, settings, side, purged={args.packet: report.revisions})
    for problem in report.query_log_problems:  # 问答日志没清成的（D243 修补）：再跑一次 purge 也接着清
        say(args, f"没做成：{problem}")
    if report.incomplete:
        say(
            args,
            f"{'、'.join(report.incomplete)}有查询正读着，整理没做完，删掉的内容可能还在空页、日志里：等查询结束再跑一次 purge",
        )
        return EXIT_ATTENTION
    if report.query_log_problems:
        return EXIT_ATTENTION
    return EXIT_OK if graph.status in graph_hook.FINE else EXIT_ATTENTION


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册撤回和清理命令。"""
    retract_cmd = commands.add_parser(
        "retract", help="隔轮撤回（D482）：照数据目录 retract\\ 里的撤回单撤（1.2 包里隔批的撤回、改正）"
    )
    retract_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    retract_cmd.add_argument(
        "--approve",
        action="append",
        metavar="单子名",
        help="_held 里压着（要撤的超过 50 句）的这一张看过了，放行；可以写几次",
    )
    retract_cmd.add_argument(
        "--dismiss",
        action="append",
        metavar="单子名",
        help="队里、_failed、_held 里的这一张看过了不撤，挪进 _done 留痕；可以写几次",
    )
    retract_cmd.add_argument(
        "--list",
        action="store_true",
        help="只看：队里各几张（等包解除撤回的、等包的、被占着的）、每一张等了几天，_failed、_held、_kept 里各几张；不撤、不挪（D508）",
    )
    retract_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    retract_cmd.set_defaults(func=_cmd_retract)
    withdraw_cmd = commands.add_parser("withdraw", help="撤回：按包或单条（事实、原文句）。默认只标记原文，派生的删掉")
    withdraw_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    withdraw_cmd.add_argument("--packet", action="append", default=[], help="撤回这个包，可以写几次")
    withdraw_cmd.add_argument(
        "--fact", action="append", default=[], help="撤回这条事实：它的证据原句都标撤回，可以写几次"
    )
    withdraw_cmd.add_argument("--sentence", action="append", default=[], help="撤回这一句原文（句子编号），可以写几次")
    withdraw_cmd.add_argument("--undo", action="store_true", help="解除撤回，只能按包；包重新排队，要重抽")
    withdraw_cmd.add_argument(
        "--export", metavar="文件", help="把撤回的记录（包号、单条的指纹，不带原文）写成 JSON，整本重建时用"
    )
    withdraw_cmd.add_argument(
        "--import", dest="import_file", metavar="文件", help="导进 --export 写的撤回记录：收包以前导，撤回过的照样不收"
    )
    withdraw_cmd.add_argument("--store", help="L3 结果库的目录，默认数据目录下的 l3（没有就不清）")
    withdraw_cmd.add_argument("--vectors", help="向量缓存的目录，默认数据目录下的 vectors（没有就不清）")
    withdraw_cmd.add_argument("--report", help="把结果写成 JSON（只有编号和数）")
    withdraw_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    withdraw_cmd.set_defaults(func=_cmd_withdraw)

    purge_cmd = commands.add_parser("purge", help="彻底删除：撤回了的包，或者替换下来的旧版本。删归档文件和原文")
    purge_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    purge_cmd.add_argument("--packet", required=True, help="包号")
    purge_cmd.add_argument("--revision", type=int, help="只删这一版（替换下来的旧版本），不写是撤回了的包的全部版本")
    purge_cmd.add_argument("--store", help="L3 结果库的目录，默认数据目录下的 l3（没有就不清）")
    purge_cmd.add_argument("--vectors", help="向量缓存的目录，默认数据目录下的 vectors（没有就不清）")
    purge_cmd.add_argument("--yes", action="store_true", help="确定要删：删了就回不来")
    purge_cmd.add_argument("--report", help="把结果写成 JSON（只有编号和数）")
    purge_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    purge_cmd.set_defaults(func=_cmd_purge)


def _cmd_retract(args: argparse.Namespace, settings: Settings) -> int:
    """隔轮撤回（D482）：照撤回单撤（javmem.application.governance.retract）。一轮里收件以后跑；手动也能跑。"""
    from javmem.application.governance import retract

    if args.list:
        if args.approve or args.dismiss:
            raise ConfigError("--list 只看，不跟 --approve、--dismiss 一起用")
        return _retract_list(retract, settings, args)
    report = retract.run(settings, args.library, approve=args.approve or (), dismiss=args.dismiss or ())
    if args.json:
        emit(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        for slip in report.slips:
            parked = (
                f"（其中 {slip.parked} 版的新包整包撤回着、没收进来，等它解除撤回、重投回来再撤，不报巡检）"
                if slip.parked
                else ""
            )
            how = {
                retract.WITHDRAWN: f"撤了 {len(slip.sentences)} 句"
                + (
                    f"（其中 {slip.moved} 句这一批别处还说着（挪了格、删了重写），照挪走撤，不挡 Bot 复述）"
                    if slip.moved
                    else ""
                )
                + (f"，{len(slip.spared)} 句同一包里另一条还在的话也说着，先不撤" if slip.spared else "")
                + (f"，还有 {slip.left} 版等包{parked}，留着" if slip.left else ""),
                retract.PURGED: "目标包彻底删除过，没东西可撤，算办完",
                retract.WAITING: (
                    "新包整包撤回着、没收进来，等它解除撤回、重投回来再撤，留着（不报巡检，--list 看得到）"
                    if slip.parked and slip.parked == slip.left
                    else f"目标包还没收进来，留着{parked}"
                ),
                retract.FAILED: (
                    f"先不撤的 {len(slip.spared)} 句认不出来了（{slip.reason}，老包多半来了新一版），从 _kept 挪进 _failed："
                    "要撤就手动 javmem withdraw --sentence"
                    if slip.spared
                    else f"没撤（{slip.reason}），挪进 _failed"
                ),
                retract.HELD: f"要撤 {slip.words} 句不同的话（{len(slip.sentences)} 处），超过 {retract.MAX_SENTENCES} 句，挪进 _held 等人看",
                retract.BUSY: "别的在跑，留着下一回撤",
                retract.DISMISSED: "看过了不撤，挪进 _done",
            }[slip.status]
            emit(f"{slip.source}/{slip.name}：{how}")
        for problem in report.problems:
            emit(f"要看：{problem}")
        for line in report.outward:  # 撤了的原话放在群里的那份还在（0.13.0 发版前复审第 3 条）
            emit(f"要看：{line}")
        counts = Counter(slip.status for slip in report.slips)
        emit(f"撤回单 {len(report.slips)} 张" + (f"：{count_text(dict(counts))}" if counts else ""))
    if report.busy:
        return EXIT_BUSY
    return EXIT_ATTENTION if report.attention else EXIT_OK


def _retract_list(retract: ModuleType, settings: Settings, args: argparse.Namespace) -> int:
    """javmem retract --list：只看（读单子文件，不碰账本、不挪单子）。队里各几张、每一张最近一回怎么了、等了几天；等包解除撤回的不进巡检
    （D508），在这里数。"""
    listed = retract.listing(settings.library(args.library), settings.now())
    if args.json:
        emit(
            json.dumps(
                {"library": args.library, "slips": [one.to_dict() for one in listed]}, ensure_ascii=False, indent=2
            )
        )
        return EXIT_OK
    names = {retract.PARKED: "等包解除撤回", retract.WAITING: "等包", retract.BUSY: "上一回被占着", None: "还没跑过"}
    queued = [one for one in listed if not one.place]
    counts = Counter(names.get(one.status, str(one.status)) for one in queued)
    emit(
        f"队里 {len(queued)} 张"
        + ("：" + "，".join(f"{name} {count} 张" for name, count in counts.items()) if queued else "")
    )
    for one in queued:
        waited = (
            f"，等了 {int(one.days)} 天（从 {one.since:%Y-%m-%d %H:%M} 起）"
            if one.days is not None and one.since is not None
            else ""
        )
        emit(f"  {one.source}/{one.name}：{names.get(one.status, str(one.status))}{waited}")
    elsewhere = Counter(one.place for one in listed if one.place)
    emit(
        "，".join(
            f"{place} {elsewhere.get(place, 0)} 张"
            for place in (retract.FAILED_DIR, retract.HELD_DIR, retract.KEPT_DIR)
        )
    )
    return EXIT_OK
