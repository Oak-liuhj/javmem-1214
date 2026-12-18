"""抽取命令的运行摘要、消息与退出码。定时任务依赖现有 JSON 字段和失败分类。"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from javmem.application.extraction.extract import CACHED, DONE, FAILED, NOT_STARTED, PRIVATE, RunResult
from javmem.application.extraction.recheck import NOTHING, SKIPPED
from javmem.application.extraction.reljudge import JudgeRunResult
from javmem.infrastructure.models.llm import FATAL_KINDS
from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_OK, EXIT_RUNTIME, EXIT_STOPPED, count_text, emit


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtractionStages:
    """记录请求过的阶段与实际执行结果，区分未启用和前序中断。"""

    extraction: RunResult
    recheck: RunResult | None
    relations: JudgeRunResult | None
    facts: JudgeRunResult | None
    recheck_requested: bool
    relations_requested: bool
    facts_requested: bool

    @property
    def stopped(self) -> str | None:
        """按执行顺序保留首个停止原因。判断阶段内部优先报告第二档模型的错误。"""
        if self.extraction.stopped:
            return self.extraction.stopped
        for result in (self.recheck, self.relations, self.facts):
            if result is not None and result.stopped is not None:
                return result.stopped
        return None

    def exit_code(self, *, incomplete: bool) -> int:
        """模型致命错误和存储错误优先于待处理窗口。"""
        reason = (self.stopped or "").partition(":")[0]
        if reason in FATAL_KINDS:
            return EXIT_STOPPED
        if reason in ("ledger", "store"):
            return EXIT_RUNTIME
        if incomplete:
            return EXIT_ATTENTION
        return EXIT_OK


def _run_counts(result: RunResult) -> dict[str, object]:
    counts = Counter(outcome.status for outcome in result.outcomes)
    # 调度只读取分类名，不记录模型回复或带有原文的详细错误。
    failed_by = Counter(
        outcome.detail.partition(":")[0].strip() or "unknown" for outcome in result.outcomes if outcome.status == FAILED
    )
    return {
        **{status: counts[status] for status in (DONE, CACHED, FAILED, NOT_STARTED, PRIVATE)},
        "failed_by": dict(sorted(failed_by.items())),
    }


def _emit_extraction(summary: dict[str, object], counts: dict[str, object]) -> None:
    tokens = summary["tokens"]
    assert isinstance(tokens, dict)
    emit(
        f"这次：新抽 {counts[DONE]}，存过的 {counts[CACHED]}，失败 {counts[FAILED]}，"
        f"没开始 {counts[NOT_STARTED]}，不发的 private {counts[PRIVATE]}"
    )
    emit(
        f"这批一整遍：{summary['windows']} 个窗口，有结果的 {summary['done']}，还没有的 {summary['missing']}；"
        f"调用 {summary['calls']} 次，格式错误率 {summary['format_error_rate']}，"
        f"输入 {tokens['input_tokens']}，输出 {tokens['output_tokens']} token"
    )


def _emit_recheck(summary: dict[str, object], stages: ExtractionStages) -> None:
    recheck_result = stages.recheck
    if recheck_result is None:
        if stages.recheck_requested:
            emit("复核没跑：L3 那一段停下了")
        return
    recheck = summary["recheck"]
    assert isinstance(recheck, dict)
    verdicts, recheck_tokens = recheck["verdicts"], recheck["tokens"]
    recheck_missing = _recheck_missing(summary)
    emit(
        f"复核这次：新核 {recheck_result.count(DONE)}，存过的 {recheck_result.count(CACHED)}，"
        f"失败 {recheck_result.count(FAILED)}，没开始 {recheck_result.count(NOT_STARTED)}，"
        f"没有过了规则的事实 {recheck_result.count(NOTHING)}，L4 核不了 {recheck_result.count(SKIPPED)}"
    )
    emit(
        f"复核一整遍：有判定的窗口 {recheck['windows_rechecked']}，还没有的 {recheck_missing}；"
        f"要核的事实 {recheck['facts_to_check']} 条，核过的 {recheck['facts_checked']} 条，判定 {count_text(verdicts)}；"
        f"调用 {recheck['calls']} 次，格式错误率 {recheck['format_error_rate']}，"
        f"输入 {recheck_tokens['input_tokens']}，输出 {recheck_tokens['output_tokens']} token"
    )


def _emit_judgment(summary: dict[str, object], result: JudgeRunResult | None, requested: bool, *, facts: bool) -> None:
    label, subject, key = ("事实的判断", "事实", "precheck") if facts else ("判断 C ", "关系", "judge")
    if result is None:
        if requested:
            emit(f"{label}没跑：前面那一段停下了")
        return
    stats = summary[key]
    assert isinstance(stats, dict)
    local = result.local
    llm_text = ""
    if result.llm is not None:
        llm_text = (
            f"；第二档新判 {result.llm.count(DONE)}，失败 {result.llm.count(FAILED)}，"
            f"没开始 {result.llm.count(NOT_STARTED)}"
        )
    emit(
        f"{label}这次：要判的{subject} {result.relations} 条；本机那一档新问 {local.asked}，存过的 {local.cached}，"
        f"连不上的 {local.failed}，回的不是“是 / 否”的 {local.no_answer}，说太长、不收的 {local.rejected}"
        f"（以前说过太长、这次没再问的 {local.too_long_before}；输入 {local.input_tokens}，"
        f"输出 {local.output_tokens} token）{llm_text}；第二档存过的 {result.llm_cached}，"
        f"以前重调也没用的 {result.llm_failed_before}，打码没打干净不发的 {result.llm_unsent}"
    )
    held = ""
    if facts:
        held = (
            f"转人工 {stats['held']}（{count_text(stats['held_by_code'])}），"
            f"财务投资转人工的关系 {stats['relations_held']} 条，"
        )
    emit(
        f"{label}一整遍：判过的 {stats['judged']} 条，留下 {stats['kept']}，挡下 {stats['blocked']}"
        f"（{count_text(stats['blocked_by_code'])}），{held}还没判完的窗口 {int(stats['windows_waiting'])}"
    )


def _emit_stops(stages: ExtractionStages) -> None:
    stopped = stages.stopped
    if stopped is not None:
        emit(f"停下了：{stopped}")
    for label, stage in (("判断 C ", stages.relations), ("事实的判断", stages.facts)):
        if stage is not None and stage.local.stopped is not None and stage.local.stopped != stopped:
            emit(f"{label}本机那一档停下了：{stage.local.stopped}")


def _recheck_missing(summary: dict[str, object]) -> int:
    recheck = summary["recheck"]
    assert isinstance(recheck, dict)
    return int(recheck["windows_without_recheck"]) + int(recheck["windows_not_sent_unredacted"])


def _incomplete(summary: dict[str, object], stages: ExtractionStages) -> bool:
    if summary["missing"] != 0 or summary["problems"]:
        return True
    if stages.recheck_requested and stages.recheck is None:
        return True
    if stages.recheck is not None and _recheck_missing(summary):
        return True
    for key, result, requested in (
        ("judge", stages.relations, stages.relations_requested),
        ("precheck", stages.facts, stages.facts_requested),
    ):
        if result is None:
            if requested:
                return True
            continue
        stats = summary[key]
        assert isinstance(stats, dict)
        # 太长而未判定的输入已经走过兜底规则，仍需提醒人工查看。
        if int(stats["windows_waiting"]) or result.local.rejected:
            return True
    return False


def report_extraction(
    summary: dict[str, object],
    *,
    stages: ExtractionStages,
    problems: Sequence[tuple[str, str]],
    summary_path: Path | None,
) -> int:
    """补全批次摘要，按需写入 JSON，打印本次结果并返回命令退出码。"""
    counts = _run_counts(stages.extraction)
    summary["problems"] = [{"packet_id": packet_id, "reason": reason} for packet_id, reason in problems]
    summary["stopped"] = stages.stopped
    summary["this_run"] = counts
    if summary_path is not None:
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _emit_extraction(summary, counts)
    _emit_recheck(summary, stages)
    _emit_judgment(summary, stages.relations, stages.relations_requested, facts=False)
    _emit_judgment(summary, stages.facts, stages.facts_requested, facts=True)
    _emit_stops(stages)
    return stages.exit_code(incomplete=_incomplete(summary, stages))
