"""初始化本地库、接收记忆包及转换外部来源。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from javmem.application.intake.convert12 import ConvertReport, convert_directory, load_convert_config
from javmem.application.intake.intake import (
    ACCEPTED,
    ERROR,
    FAILED,
    RECOVERED,
    REPLACED,
    SKIPPED,
    UNKNOWN_DIR,
    IntakeBusy,
    IntakeReport,
    run_intake,
)
from javmem.application.intake.intake import ERROR as INTAKE_ERROR
from javmem.application.intake.mailimport import KINDS as MAIL_KINDS
from javmem.application.intake.mailimport import ImportBusy, ImportReport, import_mail, load_mail_config
from javmem.domain.governance.redaction import load_patterns
from javmem.domain.intake.packet.render import MAX_RAW_CHARS, TMP_DIR
from javmem.domain.intake.sources import load_registry
from javmem.infrastructure.storage.ledger import LEDGER_TABLES, LedgerError, open_ledger, schema_version, table_names
from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_BUSY, EXIT_OK, count_text, emit, print_error
from javmem.shared.runtime.config import TEST, ConfigError, Settings

_RESULT_TEXT = {
    ACCEPTED: "收下",
    REPLACED: "替换",
    SKIPPED: "跳过",
    FAILED: "拒收",
    RECOVERED: "接着做完",
    INTAKE_ERROR: "出错",
}


def _make_source_dirs(settings: Settings) -> int:
    """按登记表建来源目录（packet-spec 第 11 节）。test 的来源只有测试目录。系统权限是部署的事。"""
    registry = load_registry(settings.sources_file)
    (settings.failed_dir / UNKNOWN_DIR).mkdir(parents=True, exist_ok=True)
    for source in registry.sources.values():
        (settings.failed_dir / source.id).mkdir(parents=True, exist_ok=True)
        for library in settings.libraries():
            if library.name == TEST or source.env != TEST:
                (library.inbox / source.id / TMP_DIR).mkdir(parents=True, exist_ok=True)
    return len(registry.sources)


def _cmd_init(args: argparse.Namespace, settings: Settings) -> int:
    """建数据目录和两个账本，配了登记表再建来源目录。重复跑没事，旧账本会升到最新。"""
    data = settings.require_data_dir()
    settings.failed_dir.mkdir(parents=True, exist_ok=True)
    for library in settings.libraries():
        library.inbox.mkdir(parents=True, exist_ok=True)
        library.archive.mkdir(parents=True, exist_ok=True)
        conn = open_ledger(library)
        try:
            version = schema_version(conn)
            tables = table_names(conn)
        finally:
            conn.close()
        relative = library.db_path.relative_to(data).as_posix()
        ledger_tables = len(set(tables) & set(LEDGER_TABLES))
        emit(
            f"{library.name}: {relative}，账本版本 {version}，"
            f"账本表 {ledger_tables} 张，辅助表 {len(tables) - ledger_tables} 张"
        )
    if settings.sources_file is not None:
        emit(f"来源目录：按登记表建好了 {_make_source_dirs(settings)} 个来源")
    return EXIT_OK


def _print_intake(report: IntakeReport) -> None:
    for outcome in report.outcomes:
        note = f"（{outcome.code}）" if outcome.code else ""
        emit(f"{_RESULT_TEXT[outcome.result]} [{outcome.library}] {outcome.file}{note}")
    emit("，".join(f"{text} {report.count(result)}" for result, text in _RESULT_TEXT.items()))


def _cmd_intake(args: argparse.Namespace, settings: Settings) -> int:
    """跑一遍收件。--watch 时一直跑，每隔几秒一遍，Ctrl+C 停。"""
    if args.watch is None:
        try:
            report = run_intake(settings, outward_rebuild=args.outward_rebuild)
        except IntakeBusy as busy:
            emit(str(busy))
            return EXIT_BUSY
        _print_intake(report)
        return EXIT_ATTENTION if report.count(ERROR) else EXIT_OK

    if args.watch <= 0:
        raise ConfigError("--watch 要大于 0")
    if args.outward_rebuild:
        raise ConfigError("--outward-rebuild 只给整本重建跑一遍收件用，不能跟 --watch 一起")
    try:
        while True:
            try:
                report = run_intake(settings)
            except IntakeBusy:
                report = IntakeReport()
            except (ConfigError, LedgerError, sqlite3.Error, OSError) as error:
                # 一直跑的时候，配置写错或者账本一时锁住都不算完，改好了接着收
                print_error(error)
                report = IntakeReport()
            if report.outcomes:
                _print_intake(report)
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return EXIT_OK


def _sum_counts(items: Iterable[dict[str, int]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for group_counts in items:
        for name, count in group_counts.items():
            total[name] = total.get(name, 0) + count
    return total


def _print_convert(report: ConvertReport) -> None:
    for package in report.packages:
        if package.error is not None:
            emit(f"没转 {package.file}（{package.error}）")
        else:
            emit(f"转 {package.file}：{package.records} 条，写进 {package.written} 条，{len(package.packets)} 个新包")
    for rejected in report.rejected:
        emit(f"没过校验 {rejected['packet_id']}（{rejected['code']}）：{rejected['detail']}")
    emit(
        f"1.2 包 {len(report.packages)} 个，记录 {sum(p.records for p in report.packages)} 条，"
        f"写进 {sum(p.written for p in report.packages)} 条，新包 {len(report.packets)} 个"
    )
    emit(f"没进原话的：{count_text(_sum_counts(p.skipped for p in report.packages))}")
    emit(f"要留意的：{count_text(_sum_counts(p.notes for p in report.packages))}")
    emit(f"附件：{count_text(_sum_counts(p.attachments for p in report.packages))}")
    emit(f"打码：{count_text(_sum_counts(p.redactions for p in report.packages))}")
    emit(f"警告：{count_text(_sum_counts(p.warnings for p in report.packets))}")
    if report.retractions or report.unresolved:  # 给了 --refs 的（D482）：隔批的撤回、改正
        reasons = Counter(str(one["reason"]) for one in report.unresolved)
        emit(
            f"隔批的撤回、改正：写成撤回单 {len(report.retractions)} 项，没写的 {len(report.unresolved)} 项"
            + (f"（{count_text(dict(reasons))}）" if reasons else "")
        )


def _cmd_convert(args: argparse.Namespace, settings: Settings) -> int:
    """把 1.2 包转成新格式。配置写错了什么都不转。没过校验的包不写。"""
    registry = load_registry(settings.sources_file)
    config = load_convert_config(Path(args.config), registry)
    if args.revision < 1:
        raise ConfigError("--revision 要从 1 起")
    if args.max_chars < 0:
        raise ConfigError("--max-chars 不能是负数")
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)  # 先建好，不然包都写了才发现报告写不了
    report = convert_directory(
        Path(args.input),
        Path(args.out),
        config=config,
        registry=registry,
        patterns=load_patterns(settings.redaction_file),
        env=args.env,
        revision=args.revision,
        max_chars=args.max_chars,
        attachments_dir=Path(args.attachments) if args.attachments else None,
        refs_dir=Path(args.refs) if args.refs else None,
    )
    if args.report:
        Path(args.report).write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    _print_convert(report)
    return EXIT_OK if report.ok else EXIT_ATTENTION


def _print_mail_import(report: ImportReport) -> None:
    for bad in report.bad:
        emit(f"没导 {bad['location']}（{bad['reason']}）")
    for rejected in report.rejected:
        emit(f"没过校验 {rejected['packet_id']}（{rejected['code']}）：{rejected['detail']}")
    for item in report.resent:
        if "kept_packet" in item:  # 以前的批次已经导过（D93）
            emit(
                f"同一个编号改了以后重发，没导 {item['location']}（{item['date']}）：以前导过，在包 {item['kept_packet']} 里"
            )
        else:
            emit(
                f"同一个编号改了以后重发，没导 {item['location']}（{item['date']}），导的是 {item['kept']}（{item['kept_date']}）"
            )
    for packet in report.packets:
        emit(f"写了 {packet['path']}：{packet['mails']} 封，{packet['threads']} 个往来串")
    emit(
        f"读到 {report.seen} 封，导入 {report.imported} 封，以前导过 {report.already_imported} 封，"
        f"这一批里重复 {report.duplicates} 封，坏的 {len(report.bad)} 封，新包 {len(report.packets)} 个"
    )
    emit(f"要留意的：{count_text(report.notes)}")
    emit(f"附件：{count_text(report.attachments)}")
    emit(f"打码：{count_text(report.redactions)}")
    emit(f"报告：{report.report_path}")


def _cmd_mail_import(args: argparse.Namespace, settings: Settings) -> int:
    """把 .eml、.mbox 转成邮件包。配置错了什么都不导。坏邮件不进包，写进报告。"""
    registry = load_registry(settings.sources_file)
    config = load_mail_config(Path(args.rules) if args.rules else None, registry, args.source)
    if args.max_chars < 0:
        raise ConfigError("--max-chars 不能是负数")
    try:
        report = import_mail(
            [Path(item) for item in args.inputs],
            source=args.source,
            registry=registry,
            config=config,
            patterns=load_patterns(settings.redaction_file),
            out_dir=Path(args.out),
            work_dir=Path(args.work_dir),
            zone=settings.timezone,
            now=settings.now(),
            env=args.env,
            kind=args.kind,
            max_chars=args.max_chars,
        )
    except ImportBusy as busy:
        emit(str(busy))
        return EXIT_BUSY
    _print_mail_import(report)
    return EXIT_OK if report.ok else EXIT_ATTENTION


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册建库与收件。"""
    init = commands.add_parser("init", help="建数据目录、账本和来源目录")
    init.set_defaults(func=_cmd_init)

    intake = commands.add_parser("intake", help="收件：校验、去重、登记、归档")
    intake.add_argument("--watch", type=float, metavar="秒", help="一直跑，每隔这么多秒收一遍")
    intake.add_argument(
        "--outward-rebuild",
        action="store_true",
        help="整本重建用（javmem rebuild 给）：明说才放的放出来源的包照归档收；平常别用",
    )
    intake.set_defaults(func=_cmd_intake)


def register_imports(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册旧格式转换和邮件导入。"""
    convert = commands.add_parser("convert-1.2", help="把 1.2 包转成新格式")
    convert.add_argument("input", help="放 1.2 包的目录，只读")
    convert.add_argument("--config", required=True, help="转换配置：哪个包算哪个来源、什么分区")
    convert.add_argument("--out", required=True, help="写到这个目录下的 <来源>/，可以直接是数据目录下的 inbox-test")
    convert.add_argument("--env", choices=("prod", "test"), default="test", help="包头的 env，默认 test")
    convert.add_argument("--revision", type=int, default=1, help="内容改了要重发时加一")
    convert.add_argument("--max-chars", type=int, default=MAX_RAW_CHARS, help="原话超过这么多字就拆，0 是不拆")
    convert.add_argument(
        "--attachments",
        metavar="目录",
        help="附件的文件在 目录/<1.2 包号>/ 下，按 relative_path 找。不写就在 1.2 包所在的目录找。只读",
    )
    convert.add_argument("--report", help="把逐包、逐条的结果写成 JSON。不要放在收件目录里")
    convert.add_argument(
        "--refs",
        metavar="目录",
        help="投过的 1.2 包（上一包、撤回改正指着的），只当参照、不写出来：隔批的撤回、改正写进报告的 retractions（D482，feed12 给）",
    )
    convert.set_defaults(func=_cmd_convert)

    mail = commands.add_parser("mail-import", help="把 .eml、.mbox 转成邮件包")
    mail.add_argument("inputs", nargs="+", help=".eml、.mbox 文件，或者放它们的目录")
    mail.add_argument("--source", required=True, help="来源编号，要是登记过的邮件来源。一个邮箱一个来源")
    mail.add_argument("--work-dir", required=True, help="导入工具自己的目录，放状态和报告，不能放在收件目录里")
    mail.add_argument("--out", required=True, help="包写到这个目录下的 <来源>/，可以直接是数据目录下的 inbox-test")
    mail.add_argument("--rules", help="分包规则：按发件人、主题分到不同的分区和敏感标记")
    mail.add_argument("--env", choices=("prod", "test"), default="test", help="包头的 env，默认 test")
    mail.add_argument(
        "--kind", choices=MAIL_KINDS, default="backfill", help="backfill 按天分包，daily 从上一包接到现在"
    )
    mail.add_argument(
        "--max-chars", type=int, default=MAX_RAW_CHARS, help="一个包的正文超过这么多字就在两封邮件之间切，0 是不切"
    )
    mail.set_defaults(func=_cmd_mail_import)
