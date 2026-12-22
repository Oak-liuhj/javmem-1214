"""核对已存的模型结果并展示证据检查统计。"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from javmem.application.extraction import precheck, reljudge
from javmem.application.extraction.batch import load_queued
from javmem.application.extraction.extract import (
    PRE_R_PROMPTS,
    prompt_for,
)
from javmem.application.extraction.recheck import VERDICTS, recheck_half
from javmem.application.extraction.verify import (
    ERROR,
    NO_RECHECK,
    NO_RESULT,
    NOT_SENT,
    summarize_checks,
    verify_windows,
)
from javmem.application.extraction.write import WriterOptions, writer_options
from javmem.domain.extraction.window import Window, build_windows
from javmem.domain.governance.redaction import RedactionPattern, load_patterns
from javmem.infrastructure.storage.store import ResultStore, require_store
from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_OK, EXIT_RUNTIME, count_text, emit
from javmem.interfaces.extraction.options import (
    build_fact_spec,
    build_judge_spec,
    build_prechecks,
    build_recheck_name,
    results_model,
)
from javmem.shared.runtime.config import Settings


def _recheck_counts(checked: Sequence[object]) -> dict[str, int]:
    """有判定的事实各判成了什么。"""
    found = {verdict: 0 for verdict in VERDICTS}
    for item in checked:
        check = getattr(item, "check", None)
        for fact in check.facts if check is not None else []:
            if fact.recheck is not None:
                found[str(fact.recheck["verdict"])] += 1
    return found


def _cmd_verify(args: argparse.Namespace, settings: Settings) -> int:
    """L4 核对：拿结果库里 L3 的结果，事实按 G1 到 G7、关系按 R1 到 R6 核一遍，只出数。不调模型，不写账本。

    --recheck：再用结果库里模型复核的判定（extract --recheck 存的），部分支持、不支持的算 G7 没过。
    配了 JAVMEM_JUDGE_MODE 的，再用结果库里判断 C 的判定（extract 存的），挡下的关系算 C 没过。
    关系的核对要用主人的名字、别名表（和 javmem write 一样），写错了报配置错误。
    """
    patterns = load_patterns(settings.redaction_file)
    options = writer_options(settings)  # 主人的名字、别名表：关系的 R2、R3、R6 用，和写账用的一样
    prompt = prompt_for(args.library)  # 抽的时候用的 L3 提示词：键里有它
    recheck_name = build_recheck_name(args)
    model = results_model(args)
    judge_spec = build_judge_spec(args, model.cache_name, prompt)
    prechecks = build_prechecks(recheck_name is not None)  # 进图前检查（J5.3）：设置写错了也是这里报
    fact_spec = build_fact_spec(prechecks, args, model.cache_name)
    batch = load_queued(settings, args.library, packet_ids=args.packet)
    if prompt in PRE_R_PROMPTS and args.packet is None:  # 一次一个包：和 extract 切出来的窗口一样
        from javmem.application.extraction.batch import one_packet

        batch, notes = one_packet(settings, args.library, batch, verb="核")
        for line in notes:
            emit(line)
    windows = build_windows(batch.packets, context_pool=batch.context)
    store_dir = Path(args.store) if args.store else settings.require_data_dir() / "l3"
    require_store(store_dir)
    with ResultStore(store_dir) as store:
        checked, judged_c = _checked(
            windows, store, model, patterns, prompt, options, recheck_name, judge_spec, prechecks, fact_spec
        )
    summary = summarize_checks([item.check for item in checked if item.check is not None])
    summary["windows_without_result"] = sum(1 for item in checked if item.skipped == NO_RESULT)
    summary["windows_not_sent"] = sum(1 for item in checked if item.skipped == NOT_SENT)
    without_recheck = 0
    if recheck_name is not None:
        without_recheck = sum(1 for item in checked if item.skipped == NO_RECHECK)
        summary["windows_without_recheck"] = without_recheck
        summary["recheck_verdicts"] = _recheck_counts(checked)
    without_judgment = 0
    if judge_spec is not None and judged_c is not None:
        without_judgment = int(judged_c["windows_waiting"])  # type: ignore[call-overload]
        summary["judge"] = {**judge_spec.describe(), **judged_c}
    without_fact_judgment = 0
    if fact_spec is not None:
        facts = precheck.precheck_half().summarize(checked)
        without_fact_judgment = int(facts["windows_waiting"]) - without_judgment  # type: ignore[call-overload]
        summary["precheck"] = {**fact_spec.describe(), **facts, "windows_waiting": without_fact_judgment}
    if recheck_name is not None or judge_spec is not None:
        summary["checked_by"] = precheck.checked_by(recheck_name, judge_spec, fact_spec)
    errors: dict[str, int] = {}
    for item in checked:
        if item.skipped == ERROR:
            errors[str(item.error)] = errors.get(str(item.error), 0) + 1
    summary["windows_with_errors"] = errors  # 只有异常的类型，不带内容
    summary["problems"] = [{"packet_id": packet_id, "reason": reason} for packet_id, reason in batch.problems]
    if args.report is not None:
        Path(args.report).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        emit(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for packet_id, reason in batch.problems:
            emit(f"没用上 {packet_id}：{reason}")
        emit(
            f"{len(checked)} 个窗口，有结果的 {summary['windows']}，没结果的 {summary['windows_without_result']}，"
            f"不发的 {summary['windows_not_sent']}"
        )
        if recheck_name is not None:
            emit(
                f"模型复核：还没有判定的窗口 {without_recheck}（这些不算在下面的数里），"
                f"判定 {count_text(summary['recheck_verdicts'])}"  # type: ignore[arg-type]
            )
        if judge_spec is not None:
            judged = summary["judge"]
            assert isinstance(judged, dict)
            emit(
                f"判断 C（{judge_spec.token()}）：还没判完的窗口 {without_judgment}（这些不算在下面的数里），"
                f"判过的关系 {judged['judged']} 条，留下 {judged['kept']}，挡下 {judged['blocked']}"
                f"（{count_text(judged['blocked_by_code'])}）"  # type: ignore[arg-type]
            )
        if fact_spec is not None:
            facts = summary["precheck"]
            assert isinstance(facts, dict)
            emit(
                f"事实的判断（{fact_spec.token()}）：还没判完的窗口 {without_fact_judgment}（这些不算在下面的数里），"
                f"判过的事实 {facts['judged']} 条，留下 {facts['kept']}，挡下 {facts['blocked']}"
                f"（{count_text(facts['blocked_by_code'])}），转人工 {facts['held']}（{count_text(facts['held_by_code'])}），"  # type: ignore[arg-type]
                f"财务投资转人工的关系 {facts['relations_held']} 条"
            )
        emit(f"事实 {summary['facts']} 条：过了 {summary['passed']}，隔离 {summary['quarantined']}")
        emit(f"每条规则拦下：{count_text(summary['by_rule'])}")  # type: ignore[arg-type]
        emit(f"原因：{count_text(summary['by_code'])}")  # type: ignore[arg-type]
        emit(f"过了的事实上的记号：{count_text(summary['notes_on_passed_facts'])}")  # type: ignore[arg-type]
        relations = summary["relations"]
        assert isinstance(relations, dict)
        emit(f"关系 {relations['relations']} 条：过了 {relations['passed']}，隔离 {relations['quarantined']}")
        emit(f"关系每条规则拦下：{count_text(relations['by_rule'])}")
        emit(f"关系的原因：{count_text(relations['by_code'])}")
        emit(f"过了的关系上的记号：{count_text(relations['notes_on_passed'])}")
    missing = summary["windows_without_result"]
    if errors:
        emit(f"核对时出错的窗口：{count_text(errors)}")
        return EXIT_RUNTIME
    return (
        EXIT_ATTENTION
        if batch.problems or missing or without_recheck or without_judgment or without_fact_judgment
        else EXIT_OK
    )


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册离线核对命令。"""
    verify = commands.add_parser("verify", help="L4 核对：结果库里 L3 的结果按 G1 到 G7 核一遍，只出数")
    verify.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    verify.add_argument("--packet", action="append", help="只看这个包，可以写几次")
    verify.add_argument("--store", help="L3 结果库的目录，默认数据目录下的 l3")
    verify.add_argument("--fake", action="store_true", help="读 javmem extract --fake 抽的结果")
    verify.add_argument("--json", action="store_true", help="输出 JSON")
    verify.add_argument("--report", help="把 JSON 写到这个文件")
    verify.add_argument(
        "--recheck",
        action="store_true",
        help="用模型复核的判定（extract --recheck 存的）：部分支持、不支持的算 G7 没过",
    )
    verify.set_defaults(func=_cmd_verify)


def _checked(
    windows: Sequence[Window],
    store: ResultStore,
    model: Any,
    patterns: Sequence[RedactionPattern],
    prompt: str,
    options: WriterOptions,
    recheck_name: str | None,
    judge_spec: Any,
    prechecks: Any,
    fact_spec: Any,
) -> tuple[list[Any], dict[str, object] | None]:
    """verify、write 一样的那一串，照存下的结果、判定：L4 的规则（verify_windows）→ 模型复核（--recheck）→ 判断 C
    → 进图前检查（J5.3，过了规则的事实）。回核过的窗口，和判断 C 的小结（在进图前检查以前数：还没判完的窗口只算判断 C 的；
    没开是 None）。"""
    checked = verify_windows(
        windows,
        store,
        model,
        patterns,
        prompt=prompt,
        lexicon=options["lexicon"],
        owner_names=options["owner_names"],
    )
    if recheck_name is not None:
        checked = recheck_half().apply_rechecks(checked, store, recheck_name, patterns)
    judged_c: dict[str, object] | None = None
    if judge_spec is not None:
        checked = reljudge.apply_judgments(checked, store, judge_spec, patterns)
        judged_c = reljudge.summarize_judgments(checked)
    if prechecks is not None and fact_spec is not None:
        checked = precheck.precheck_half().apply(checked, store, fact_spec, patterns, strict=prechecks.strict)
    return checked, judged_c
