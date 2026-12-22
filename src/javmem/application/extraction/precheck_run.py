"""进图前检查（J5.3，JAVMEM_PRECHECK）调模型的那一半（D314 ③，H3.23 减肥：从 javmem.application.extraction.precheck 原样劈出来）：
问什么（fact_line、build_request、fact_requests）、一批调用（run_fact_judge、plan_fact_judge）、按键取存下的判定
（apply）、出数（summarize）。规矩写在 javmem.application.extraction.precheck 开头。

正式库没开过（JAVMEM_PRECHECK 没设），不装这一半：主包的 precheck 留着设置、版本、指纹、checked_by、转人工那几样
（fact_hold、judged_tier、strongest）、留痕、进图的口子（gate）、查询的条件（view_condition）。没装时开了
JAVMEM_PRECHECK 的 extract、verify、write 说没装、退出码 2，什么都不动；同步、查询、撤回照旧。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace

from javmem.application.extraction import reljudge
from javmem.application.extraction.extract import ExtractOptions, Model
from javmem.application.extraction.precheck import FACT_PROMPT_VERSION, FACTS, HOLD_CODES, LOCAL_NO_ANSWER, judged_tier
from javmem.application.extraction.relcheck import RelationCheck
from javmem.application.extraction.reljudge import (
    HOLD,
    LOCAL,
    NO_JUDGE,
    NOT_JUDGED,
    RULE,
    TIER_LOCAL,
    UNSURE,
    JudgeRequest,
    JudgeRunResult,
    JudgeSpec,
    LocalChat,
    cannot_send,
    decide_judgment,
    judgment_context,
    parse_rendered_window,
    plan_requests,
    run_requests,
)
from javmem.application.extraction.render import escape_raw
from javmem.application.extraction.verify import NOT_SENT, Checked, FactCheck, Finding
from javmem.domain.governance.redaction import REDACTION_TYPES, RedactionPattern, redact, scan_types
from javmem.infrastructure.storage.store import ResultStore
from javmem.shared.runtime.usage import TokenLedger

CERTAINTY_TEXT = {"stated": "说定了", "inferred": "推断", "vague": "含糊"}  # L3 标的确定程度，写进事实那一行


# ---------- 问什么 ----------


def fact_line(fact: FactCheck, patterns: Sequence[RedactionPattern]) -> str:
    """一条事实写成一行：事实文字，有属性、值的接〔属性〕…〔值〕…（查询时它们也交给 Bot），最后括号里写确定程度。
    〔〕、换行先换掉（伪造不了别的行和这两个标注），再打一遍码（照判断 C）。"""
    raw = fact.raw

    def clean(value: object) -> str:
        text, _ = redact(escape_raw(str(value or "")).strip(), patterns)
        return text

    line = clean(raw.get("text"))
    for label, name in (("属性", "attribute"), ("值", "value")):
        part = clean(raw.get(name))
        if part:
            line += f" 〔{label}〕{part}"
    certainty = CERTAINTY_TEXT.get(str(raw.get("certainty") or ""))
    if certainty:
        line += f"（{certainty}）"
    return line


def build_request(
    item: Checked,
    fact: FactCheck,
    patterns: Sequence[RedactionPattern],
    parsed: tuple[str, list[tuple[str, str, str, str]]] | None = None,
) -> JudgeRequest | None:
    """一条过了规则的事实要问的话（照判断 C：开头那句说明、证据那几句前后各两句，带抬头）。没过规则的、L4 没核的窗口、L3 不发的
    窗口、证据不在正文里拼不出原话的，返回 None。

    第一个抬头和换了日子的抬头写全日期（D184）：事实里常写着“2026 年某月某日”，窗口文字跟上一段同一天的抬头只写“时:分”，
    写日期的那个抬头多半不在前后两句里，判的模型就看不出是哪天。关系那一行不带日子，判断 C 照旧。"""
    if item.check is None or cannot_send(item) or not fact.passed or not fact.proofs:
        return None
    line = fact_line(fact, patterns)
    preamble, entries = parsed if parsed is not None else parse_rendered_window(item.rendered.text)
    refs = list(dict.fromkeys(proof.ref for proof in fact.proofs))
    context, shown = judgment_context(entries, refs, dated=True)
    if not context:
        return None
    found = set(scan_types(line, patterns))
    sentence_of = {window_line.ref: window_line.sentence_id for window_line in item.window.lines}
    return JudgeRequest(
        window_id=item.window.window_id,
        l3_key=item.cache_key,
        index=fact.index,
        text=f"【事实】{line}\n【原话】\n{preamble}\n{context}\n",
        basis=tuple(dict.fromkeys((proof.sentence_id, proof.packet_id, proof.revision) for proof in fact.proofs)),
        leftover=tuple(kind for kind in REDACTION_TYPES if kind in found),
        context=tuple(dict.fromkeys(sentence_of[ref] for ref in shown if ref in sentence_of)),
        prompt_version=FACT_PROMPT_VERSION,
        kind="fact",
    )


def fact_requests(
    items: Sequence[Checked], patterns: Sequence[RedactionPattern]
) -> list[tuple[Checked, FactCheck, JudgeRequest]]:
    """这一批要判的：每个 L4 核过的窗口里过了 G1 到 G7 的事实。"""
    found = []
    for item in items:
        if item.check is None or cannot_send(item):
            continue
        parsed = parse_rendered_window(item.rendered.text)
        for fact in item.check.facts:
            request = build_request(item, fact, patterns, parsed)
            if request is not None:
                found.append((item, fact, request))
    return found


def run_fact_judge(
    items: Sequence[Checked],
    spec: JudgeSpec,
    store: ResultStore,
    *,
    local_model: LocalChat,
    llm_model: Model | None = None,
    patterns: Sequence[RedactionPattern],
    ledger: TokenLedger | None = None,
    options: ExtractOptions = ExtractOptions(),
    log: Callable[[str], None] | None = None,
) -> JudgeRunResult:
    """判这一批过了规则的事实（javmem extract 调）：和 reljudge.run_judge 一样，只换提示词、问话、记账的用途（FACTS）。"""
    return run_requests(
        fact_requests(items, patterns),
        spec,
        store,
        local_model=local_model,
        llm_model=llm_model,
        ledger=ledger,
        options=options,
        log=log,
        profile=FACTS,
    )


def plan_fact_judge(
    items: Sequence[Checked],
    store: ResultStore,
    spec: JudgeSpec,
    patterns: Sequence[RedactionPattern],
    *,
    retry_failed: bool = False,
    limit: int | None = None,
) -> dict[str, object]:
    """--dry-run 用：要判几条事实（facts）、本机那一档、第二档存过的、要问的（和 reljudge.plan_judge 一样）。不调模型。"""
    plan = plan_requests(
        fact_requests(items, patterns), store, spec, retry_failed=retry_failed, limit=limit, profile=FACTS
    )
    return {"facts": plan.pop("relations"), **plan}


# ---------- 用存下的判定 ----------


def _no_local_answer(info: Mapping[str, object]) -> bool:
    """判的经过里本机那一档没答上来：说太长了，或者回的不是“是 / 否”（P 是空的）。"""
    if info.get("local") == reljudge.TOO_LONG:
        return True
    steps = info.get("steps")
    if not isinstance(steps, list) or not steps or not isinstance(steps[0], Mapping):
        return True
    return steps[0].get("tier") == TIER_LOCAL and steps[0].get("p") is None


def is_strict(item: Checked, strict: Collection[str]) -> bool:
    """这个窗口是不是财务投资的：可见范围的分区里有严格分区。"""
    return bool(set(item.window.scope.partitions) & set(strict))


def apply(
    items: Sequence[Checked],
    store: ResultStore,
    spec: JudgeSpec,
    patterns: Sequence[RedactionPattern],
    *,
    strict: Collection[str],
    unjudged: str = HOLD,
) -> list[Checked]:
    """进图前检查，照存下的判定（不调模型、不改传进来的对象）：
    - 过了 G1 到 G7 的事实：挡下的加上 C 的原因（进隔离表）；第二档拿不准、答不上的加上 llm_unsure、llm_failed（写成待确认）；
      luna 线财务投资的本机没答上来加上 local_no_answer（转人工）。判的经过记在 FactCheck.judge。
    - 关系（判断 C 已经判过，reljudge.apply_judgments 要先用过）：luna 线财务投资的、本机没答上来、C 照 luna 线留下的，加上
      local_no_answer（转人工）。别的不动。
    过了规则的事实还有没判完的：unjudged 是 HOLD（verify、write）时整个窗口 check 换成 None、skipped 是 NO_JUDGE，包留着排队；
    是 BLOCK（合并工具）时记 C:not_judged 挡下（D125：没把握的不进）。"""
    out: list[Checked] = []
    for item in items:
        check = item.check
        if check is None:
            out.append(item)
            continue
        if cannot_send(item):  # L3 不发的窗口带着规则的结果：不写，和 NOT_SENT 一样
            out.append(replace(item, check=None, skipped=NOT_SENT))
            continue
        strict_window = is_strict(item, strict)
        parsed = parse_rendered_window(item.rendered.text)
        facts: list[FactCheck] = []
        waiting = False
        for fact in check.facts:
            request = build_request(item, fact, patterns, parsed)
            if request is None:
                facts.append(fact)
                continue
            code, info = decide_judgment(request, store, spec)
            if info is None:
                if unjudged == HOLD:
                    waiting = True
                    break
                code, info = (
                    NOT_JUDGED,
                    {
                        "version": FACT_PROMPT_VERSION,
                        "mode": spec.mode,
                        "steps": [],
                        "context": list(request.context),
                        "by": None,
                        "verdict": UNSURE,
                    },
                )
            if code is None and strict_window and spec.mode == LOCAL and _no_local_answer(info):
                code = LOCAL_NO_ANSWER
            failures = list(fact.failures)
            if code is not None:
                failures.append(Finding(RULE, code))
            facts.append(replace(fact, failures=failures, judge=info))
        if waiting:
            out.append(replace(item, check=None, skipped=NO_JUDGE))
            continue
        relations: list[RelationCheck] = []
        for relation in check.relations:
            relation_judgment = relation.judge
            if (
                strict_window
                and relation.passed
                and isinstance(relation_judgment, Mapping)
                and relation_judgment.get("mode") == LOCAL
                and _no_local_answer(relation_judgment)
            ):
                relation = replace(relation, failures=[*relation.failures, Finding(RULE, LOCAL_NO_ANSWER)])
            relations.append(relation)
        out.append(replace(item, check=replace(check, facts=facts, relations=relations)))
    return out


# ---------- 数 ----------


def summarize(items: Sequence[Checked]) -> dict[str, object]:
    """apply 以后的数：判了几条事实、留下几条、挡下几条（按原因）、转人工几条（按原因）、本机那一档判成什么、第二档答了什么、
    第二档没判成的、还在等判的窗口；关系转人工（local_no_answer）几条。不抄原文。"""
    judged = kept = 0
    blocked: Counter[str] = Counter()
    held: Counter[str] = Counter()
    local: Counter[str] = Counter()
    llm: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    by: Counter[str] = Counter()
    relations_held = 0
    for item in items:
        if item.check is None:
            continue
        for fact in item.check.facts:
            info = fact.judge
            if not isinstance(info, Mapping):
                continue
            judged += 1
            codes = [finding.code for finding in fact.failures if finding.rule == RULE]
            if codes and codes[0] in HOLD_CODES:
                held[codes[0]] += 1
            elif codes:
                blocked[codes[0]] += 1
            else:
                kept += 1
                by[str(judged_tier(info))] += 1
            steps = info.get("steps")
            for step in steps if isinstance(steps, list) else ():
                if not isinstance(step, Mapping):
                    continue
                if step.get("tier") == TIER_LOCAL:
                    local[str(step.get("verdict"))] += 1
                else:
                    llm[str(step.get("answer") or "")] += 1
            if info.get("llm"):
                missing[str(info["llm"])] += 1
        relations_held += sum(
            1
            for relation in item.check.relations
            if any(finding.rule == RULE and finding.code == LOCAL_NO_ANSWER for finding in relation.failures)
        )
    return {
        "judged": judged,
        "kept": kept,
        "kept_by": dict(sorted(by.items())),
        "blocked": sum(blocked.values()),
        "blocked_by_code": dict(sorted(blocked.items())),
        "held": sum(held.values()),
        "held_by_code": dict(sorted(held.items())),
        "local": dict(sorted(local.items())),
        "llm": dict(sorted(llm.items())),
        "llm_not_answered": dict(sorted(missing.items())),
        "relations_held": relations_held,
        "windows_waiting": sum(1 for item in items if item.skipped == NO_JUDGE),
    }
