"""额外那一份的命令（D314 ③，H3.23 减肥）。

接上了这一半，`javmem.cli` 建命令表时叫 `add_commands`，把这里登记的命令一条一条挂回搬以前的位置；没接上（正式库），
`javmem.cli` 照它自己的 `EXTRA_COMMANDS` 在同样的位置给每个名字挂一个占位，打了说“没装”、退出码 2。两边的名字要一模一样，
帮助里的先后和搬以前一样（tests/test_extra_split.py 钉着）。命令一块一块搬进来：每搬一条，这里登记一条，
`javmem.cli.EXTRA_COMMANDS` 跟着加一条、`build_parser` 在原来的位置 put_back 它。帮助的字、参数、跑法和搬以前一字不差。
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from javmem.config import Settings

if TYPE_CHECKING:
    from javmem.mailimport import ImportReport


def _print(text: str = "") -> None:
    print(text, flush=True)


# ---------- 块 1：回归、演练、演示、校准工具包 ----------


def _regress(commands: argparse._SubParsersAction) -> None:
    from javmem.regress.run import add_arguments

    command = commands.add_parser(
        "regress", help="回归跑分（U2）：照套件重建金标准、调试题只检索、记账核一遍，和基准比（不调付钱的模型）"
    )
    add_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        from javmem.regress.run import run as run_regress

        return run_regress(args, out=_print)

    command.set_defaults(func=run)


def _drill(commands: argparse._SubParsersAction) -> None:
    from javmem.drill.cli import add_arguments

    command = commands.add_parser("drill", help="演练（U2）：delete 删除演练、poison 投毒演练（只在拷贝、临时数据目录上做）")
    add_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        from javmem.drill.cli import run as run_drill

        return run_drill(args, out=_print)

    command.set_defaults(func=run)


def _demo(commands: argparse._SubParsersAction) -> None:
    from javmem.demo import add_arguments

    command = commands.add_parser("demo", help="编的演示（U3）：不要密钥、不调模型，收包、写账、查询、打分、撤回走一整圈")
    add_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        from javmem.demo import run as run_demo

        return run_demo(args, out=_print)

    command.set_defaults(func=run)


def _gold(commands: argparse._SubParsersAction) -> None:
    from javmem.calib.cli import add_gold_arguments

    command = commands.add_parser("gold", help="自己做金标准（校准工具包）：prelabel 出草稿、review 审阅页面、check 核写得对不对")
    add_gold_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        from javmem.calib.cli import run_gold

        return run_gold(args, settings, out=_print)

    command.set_defaults(func=run)


def _selfcheck(commands: argparse._SubParsersAction) -> None:
    from javmem.calib.selfcheck import add_selfcheck_arguments

    command = commands.add_parser(
        "selfcheck", help="不用金标准的四个数（校准工具包）：两遍一样不一样、证据找得到的比例、合在一起对不上的、一样东西几个名字")
    add_selfcheck_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        from javmem.calib.selfcheck import run_selfcheck

        return run_selfcheck(args, settings, out=_print)

    command.set_defaults(func=run)


def _quiz(commands: argparse._SubParsersAction) -> None:
    from javmem.calib.quiz import add_quiz_arguments

    command = commands.add_parser(
        "quiz", help="拿自己的题让模型答一遍、判一遍分（校准工具包，可选）：调 JAVMEM_LLM_* 配的模型、花钱，先 --dry-run")
    add_quiz_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        from javmem.calib.quiz import run_quiz

        return run_quiz(args, settings, out=_print)

    command.set_defaults(func=run)


# ---------- 块 2：邮件导入（邮件那一半，正式库没有邮件包） ----------


def _print_mail_import(report: ImportReport) -> None:
    from javmem.cli import _count_text

    for bad in report.bad:
        _print(f"没导 {bad['location']}（{bad['reason']}）")
    for rejected in report.rejected:
        _print(f"没过校验 {rejected['packet_id']}（{rejected['code']}）：{rejected['detail']}")
    for item in report.resent:
        if "kept_packet" in item:  # 以前的批次已经导过（D93）
            _print(f"同一个编号改了以后重发，没导 {item['location']}（{item['date']}）：以前导过，在包 {item['kept_packet']} 里")
        else:
            _print(f"同一个编号改了以后重发，没导 {item['location']}（{item['date']}），导的是 {item['kept']}（{item['kept_date']}）")
    for packet in report.packets:
        _print(f"写了 {packet['path']}：{packet['mails']} 封，{packet['threads']} 个往来串")
    _print(
        f"读到 {report.seen} 封，导入 {report.imported} 封，以前导过 {report.already_imported} 封，"
        f"这一批里重复 {report.duplicates} 封，坏的 {len(report.bad)} 封，新包 {len(report.packets)} 个"
    )
    _print(f"要留意的：{_count_text(report.notes)}")
    _print(f"附件：{_count_text(report.attachments)}")
    _print(f"打码：{_count_text(report.redactions)}")
    _print(f"报告：{report.report_path}")


def _mail_import(commands: argparse._SubParsersAction) -> None:
    from javmem.mailimport import KINDS as MAIL_KINDS
    from javmem.packet.render import MAX_RAW_CHARS

    mail = commands.add_parser("mail-import", help="把 .eml、.mbox 转成邮件包")
    mail.add_argument("inputs", nargs="+", help=".eml、.mbox 文件，或者放它们的目录")
    mail.add_argument("--source", required=True, help="来源编号，要是登记过的邮件来源。一个邮箱一个来源")
    mail.add_argument("--work-dir", required=True, help="导入工具自己的目录，放状态和报告，不能放在收件目录里")
    mail.add_argument("--out", required=True, help="包写到这个目录下的 <来源>/，可以直接是数据目录下的 inbox-test")
    mail.add_argument("--rules", help="分包规则：按发件人、主题分到不同的分区和敏感标记")
    mail.add_argument("--env", choices=("prod", "test"), default="test", help="包头的 env，默认 test")
    mail.add_argument("--kind", choices=MAIL_KINDS, default="backfill", help="backfill 按天分包，daily 从上一包接到现在")
    mail.add_argument("--max-chars", type=int, default=MAX_RAW_CHARS, help="一个包的正文超过这么多字就在两封邮件之间切，0 是不切")

    def run(args: argparse.Namespace, settings: Settings) -> int:
        """把 .eml、.mbox 转成邮件包。配置错了什么都不导。坏邮件不进包，写进报告。"""
        from javmem.cli import EXIT_ATTENTION, EXIT_BUSY, EXIT_OK
        from javmem.config import ConfigError
        from javmem.mailimport import ImportBusy, import_mail, load_mail_config
        from javmem.redaction import load_patterns
        from javmem.sources import load_registry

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
            _print(str(busy))
            return EXIT_BUSY
        _print_mail_import(report)
        return EXIT_OK if report.ok else EXIT_ATTENTION

    mail.set_defaults(func=run)


# ---------- 块 3：软变化判定问 Claude 的那一半 ----------


def _soft(commands: argparse._SubParsersAction) -> None:
    from javmem.soft.cli import add_arguments

    command = commands.add_parser("soft", help="软变化判定（J4.5）：find 找候选、judge 调 Claude 判、score 对答案")
    add_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        """软变化判定（J4.5）：find 找候选、judge 调 Claude 判、score 对答案，见 javmem.soft.cli。"""
        from javmem.soft.cli import run as run_soft

        return run_soft(args, settings, out=_print)

    command.set_defaults(func=run)


# ---------- 块 6：支线、打分 ----------


def _side(commands: argparse._SubParsersAction) -> None:
    from javmem.side.cli import add_arguments

    command = commands.add_parser("side", help="Graphiti 支线（第 6 步）：本机 Qwen 抽、结果只进体检库，导出打分、扫一遍")
    add_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        """Graphiti 支线（第 6 步）：init、run、sweep、status、export，见 javmem.side.cli。"""
        from javmem.side.cli import run as run_side

        return run_side(args, settings, out=_print)

    command.set_defaults(func=run)


def _score(commands: argparse._SubParsersAction) -> None:
    from javmem.scoring.run import add_arguments

    command = commands.add_parser("score", help="打分：拿金标准给一边的抽取结果打分（J3.8，不调模型，输出放仓库外）")
    add_arguments(command)

    def run(args: argparse.Namespace, settings: Settings) -> int:
        """打分（J3.8）：不碰数据目录，只读点名的账本、结果库和金标准，写进 --out。"""
        del settings
        from javmem.scoring.run import run as run_score

        return run_score(args, out=_print)

    command.set_defaults(func=run)


# 命令名 → 挂它的函数（拿到 javmem 的命令表、自己 add_parser）
REGISTER: dict[str, Callable[[argparse._SubParsersAction], None]] = {
    "regress": _regress,
    "drill": _drill,
    "demo": _demo,
    "gold": _gold,
    "selfcheck": _selfcheck,
    "quiz": _quiz,
    "mail-import": _mail_import,
    "soft": _soft,
    "side": _side,
    "score": _score,
}


def add_commands(commands: argparse._SubParsersAction, names: Iterable[str] | None = None) -> None:
    """把额外那一份的命令挂到 javmem 的命令表上：给了名字只挂这几条、照给的先后（javmem.cli 挂回搬以前的位置），不给全挂。"""
    for name in REGISTER if names is None else names:
        REGISTER[name](commands)
