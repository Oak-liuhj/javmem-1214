"""抽取、复核与处理预算。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

from javmem.application.extraction import precheck, prer, reljudge
from javmem.application.extraction.batch import load_queued
from javmem.application.extraction.extract import (
    PRE_R_PROMPTS,
    ExtractOptions,
    forget_private_revisions,
    prepare,
    prompt_for,
    run_extraction,
    summarize,
    uses_pre_a,
)
from javmem.application.extraction.prea import PRE_A_VERSION
from javmem.application.extraction.preb import LocalModel, PreB, PreBSettings
from javmem.application.extraction.recheck import plan_recheck, run_recheck, summarize_recheck
from javmem.application.extraction.verify import verify_windows
from javmem.application.extraction.write import writer_options
from javmem.application.governance.withdraw import requeue_packets
from javmem.domain.extraction.window import Window, build_windows
from javmem.domain.governance.redaction import load_patterns
from javmem.domain.language.lexicon import load_lexicon
from javmem.infrastructure.models.embedding import EmbeddingSettings, OpenAIEmbeddings
from javmem.infrastructure.models.llm import FATAL_KINDS, FakeModel, LLMSettings, ModelName, OpenAIChat
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.infrastructure.storage.store import ResultStore, StoreBusy
from javmem.interfaces.commands.console import (
    EXIT_ATTENTION,
    EXIT_BUSY,
    EXIT_OK,
    EXIT_RUNTIME,
    EXIT_STOPPED,
    count_text,
    emit,
    print_error,
)
from javmem.interfaces.extraction.options import build_fact_spec, build_prechecks, one_packet
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.usage import TokenLedger, token_ledger_path


def _select_windows(windows: list[Window], wanted: Sequence[str] | None) -> list[Window]:
    """--window 点名的几个窗口。点了这一批里没有的，报配置错误，一个都不调。"""
    if not wanted:
        return windows
    known = {window.window_id for window in windows}
    unknown = [window_id for window_id in dict.fromkeys(wanted) if window_id not in known]
    if unknown:
        raise ConfigError(f"这一批切出来的窗口里没有：{'、'.join(unknown)}")
    chosen = set(wanted)
    return [window for window in windows if window.window_id in chosen]


def _cmd_extract(args: argparse.Namespace, settings: Settings) -> int:
    """L3 抽取。存过的不再调；--max-minutes 到了不再开始新的调用，重跑接着来。

    --recheck：L3 之后，过了规则的事实再让模型看一遍原文支不支持（L4 的模型复核），同一个标签、预算、截止时间。

    配了 JAVMEM_PRE_B_URL（本机模型）的，L3 之前先做预处理 B（认人认事），要配好 JAVMEM_EMBEDDING_*（挑候选）。
    L3 用哪个提示词照 JAVMEM_L3_PROMPT。设置不对的报配置错误，什么都不动。正式库不认包外面的提示词（prompt_for）。

    配了 JAVMEM_JUDGE_MODE 的，L3（和复核）之后再做判断 C（javmem.application.extraction.reljudge）：过了 R1 到 R6 的关系问本机模型
    （JAVMEM_JUDGE_URL），local+llm 模式把没把握的交给抽取模型，同一个标签、预算、截止时间；判定存进结果库。

    提示词带“放进账本里的现有关系”的（PRE_R_PROMPTS）：一次只抽一个包，这一批里导出最早的那个（--packet 点了几个也只抽
    其中最早的）。抽完先 javmem write 写这个包，再接着抽下一个：后面的包才看得到前面的包写进账本的关系。
    """
    patterns = load_patterns(settings.redaction_file)
    store_dir = Path(args.store) if args.store else settings.require_data_dir() / "l3"
    prompt = prompt_for(args.library)
    relations_in = prompt in PRE_R_PROMPTS
    judge = reljudge.JudgeSettings.from_env()  # 判断 C 的设置写错了：报配置错误，什么都不动
    prechecks = build_prechecks(
        args.recheck
    )  # 进图前检查（J5.3）：写错了、开了却没配判断 C、又加了 --recheck 的报配置错误
    judge_url = judge.require_url() if judge is not None and not args.fake and not args.dry_run else None
    judge_names = writer_options(settings) if judge is not None else None  # 关系要照写账时一样核（别名表、主人的名字）
    ledger: TokenLedger | None = None
    model: FakeModel | OpenAIChat | ModelName
    checker: FakeModel | OpenAIChat | ModelName | None = None
    pre_b_settings: PreBSettings | None = None
    pre_b_embedder: OpenAIEmbeddings | None = None
    if args.fake:
        model = FakeModel()
        checker = FakeModel() if args.recheck else None
    elif args.dry_run:
        model = ModelName(LLMSettings.from_env())  # 只算键，不要密钥
        checker = ModelName(LLMSettings.recheck_from_env()) if args.recheck else None
    else:
        llm = LLMSettings.from_env()
        model = OpenAIChat(llm)
        checker = OpenAIChat(LLMSettings.recheck_from_env()) if args.recheck else None
        ledger = TokenLedger(token_ledger_path(settings))
        pre_b_settings = PreBSettings.from_env()
        if pre_b_settings is not None:  # 挑候选要本机的向量服务：没配好报配置错误，不悄悄退回不挑候选的做法
            pre_b_embedder = OpenAIEmbeddings(EmbeddingSettings.from_env())
    pre_b_lexicon = load_lexicon(settings.lexicon_file) if pre_b_settings is not None else None
    judge_spec = None
    if judge is not None:  # 第二档就是抽取模型；--fake 用假的本机模型；版本跟着 L3 的提示词（讲了隶属于的用 c2，D210）
        judge_spec = judge.spec(
            model.cache_name if judge.mode == reljudge.CASCADE else None,
            local=reljudge.FAKE_LOCAL_NAME if args.fake else None,
            version=reljudge.judge_version_for(prompt),
        )
    fact_spec = build_fact_spec(prechecks, args, model.cache_name)  # 事实的判断：模式、本机模型、第二档照判断 C
    deadline = time.monotonic() + args.max_minutes * 60 if args.max_minutes is not None else None
    options = ExtractOptions(
        tag=args.tag, budget=args.budget, deadline=deadline, limit=args.limit, retry_failed=args.retry_failed
    )
    try:
        store = ResultStore(store_dir, exclusive=not args.dry_run)
    except StoreBusy as busy:
        print_error(busy)
        return EXIT_BUSY
    with store:
        # 拿到结果库的锁以后才取包、切窗：撤回要拿这把锁，切好窗口以后才撤回的内容就不会再发给模型
        batch = load_queued(settings, args.library, packet_ids=args.packet)
        if not args.dry_run:  # 重发成 private 的包，旧版本留在结果库里的窗口、结果、判定清掉
            dropped = forget_private_revisions(  # 预处理 B 用过旧版本里学来的名字的别的包，改回排队重抽
                settings.library(args.library).db_path,
                store,
                requeue=lambda packets: requeue_packets(settings, args.library, packets),
            )
            if dropped:
                emit(f"清掉了 {dropped} 个窗口：包重发成了 private，旧版本的窗口文字、结果、复核判定都删了")
        pre_r: prer.PreR | None = None
        if relations_in:  # 一次只抽一个包：抽完写账，后面的包才看得到它写的关系
            batch, notes = one_packet(settings, args.library, batch)
            pre_r = prer.PreR(settings.library(args.library).db_path, log=emit)
        windows = _select_windows(build_windows(batch.packets, context_pool=batch.context), args.window)
        for packet_id, reason in batch.problems:
            emit(f"没用上 {packet_id}：{reason}")
        if uses_pre_a(prompt):  # 提示词带 A 的才做（不另加开关；文件的提示词照它的声明）
            emit(f"预处理 A：{PRE_A_VERSION}（提示词 {prompt}；相对的日子照规则换成具体的日子，不调模型）")
        if relations_in:
            emit(
                f"现有关系：{prer.PRE_R_VERSION}（提示词 {prompt}；抽之前放进账本里两头都在这个窗口里的现行关系，不调模型）"
            )
            for line in notes:
                emit(line)
        if args.dry_run:
            # 标过的照存下的算；B 没标过的照原样；A（提示词带 A 的）、现有关系没存过的当场算、不存，和真跑一样
            prepared = prepare(windows, model, patterns, store=store, prompt=prompt, fresh_a=True, fresh_r=pre_r)
            private = sum(1 for w, _, _ in prepared if w.scope.private)
            unsent = [
                w
                for w, r, _ in prepared
                if not w.scope.private and (r.leftover or len(r.text) > options.max_input_chars)
            ]
            todo = [
                (w, r)
                for w, r, key in prepared
                if not w.scope.private
                and not r.leftover
                and len(r.text) <= options.max_input_chars
                and store.result(key) is None
            ]
            if args.limit is not None:
                todo = todo[: args.limit]
            chars = sum(len(r.text) for _, r in todo)
            emit(
                f"{len(prepared)} 个窗口：存过的 {len(prepared) - len(todo) - private - len(unsent)}，"
                f"不发的 private {private}，打码没打干净或者太长不发的 {len(unsent)}，"
                f"要调的 {len(todo)}，一共 {chars} 字（不算提示词）"
            )
            if checker is not None:
                plan = plan_recheck(
                    verify_windows(windows, store, model, patterns, prompt=prompt),
                    store,
                    checker.cache_name,
                    patterns,
                    max_input_chars=options.max_input_chars,
                    retry_failed=args.retry_failed_recheck,
                    limit=args.limit,
                )
                emit(
                    f"复核：有过了规则的事实的窗口 {plan['windows']} 个，存过的 {plan['cached']}，"
                    f"以前失败过的 {plan['failed_before']}，发不出去的 {plan['unsent']}，要调的 {plan['to_call']}"
                    f"（事实 {plan['facts']} 条，一共 {plan['chars']} 字，不算提示词）；"
                    f"L3 还没结果、核不了的窗口 {plan['skipped']} 个，抽完才知道"
                )
            if judge_spec is not None and judge_names is not None:
                plan_items = verify_windows(
                    windows,
                    store,
                    model,
                    patterns,
                    prompt=prompt,
                    lexicon=judge_names["lexicon"],
                    owner_names=judge_names["owner_names"],  # type: ignore[arg-type]
                )
                judged = reljudge.plan_judge(
                    plan_items,
                    store,
                    judge_spec,
                    patterns,
                    retry_failed=args.retry_failed_judge,
                    limit=args.limit,
                )
                emit(
                    f"判断 C（{judge_spec.token()}）：过了规则要判的关系 {judged['relations']} 条；本机那一档存过的 "
                    f"{judged['local_cached']}，以前说过太长不再问的 {judged['local_too_long_before']}，要问的 {judged['local_to_call']}"
                    + (
                        f"；第二档存过的 {judged['llm_cached']}，以前重调也没用的 {judged['llm_failed_before']}，"
                        f"打码没打干净不发的 {judged['llm_unsent']}，要调的 {judged['llm_to_call']}（一共 {judged['llm_chars']} 字，"
                        f"不算提示词），超了 --limit 这次不调的 {judged['llm_over_limit']}，本机还没判、判了才知道的 {judged['llm_unknown']}"
                        if judge_spec.mode == reljudge.CASCADE
                        else ""
                    )
                    + "；L3 还没结果的窗口抽完才知道"
                )
                if fact_spec is not None:  # 进图前检查（J5.3）：过了规则的事实，和判断 C 一样数
                    facts = precheck.plan_fact_judge(
                        plan_items,
                        store,
                        fact_spec,
                        patterns,
                        retry_failed=args.retry_failed_judge,
                        limit=args.limit,
                    )
                    emit(
                        f"事实的判断（{fact_spec.token()}）：过了规则要判的事实 {facts['facts']} 条；本机那一档存过的 "
                        f"{facts['local_cached']}，以前说过太长不再问的 {facts['local_too_long_before']}，要问的 {facts['local_to_call']}"
                        + (
                            f"；第二档存过的 {facts['llm_cached']}，以前重调也没用的 {facts['llm_failed_before']}，"
                            f"打码没打干净不发的 {facts['llm_unsent']}，要调的 {facts['llm_to_call']}（一共 {facts['llm_chars']} 字，"
                            f"不算提示词），超了 --limit 这次不调的 {facts['llm_over_limit']}，本机还没判、判了才知道的 {facts['llm_unknown']}"
                            if fact_spec.mode == reljudge.CASCADE
                            else ""
                        )
                        + "；L3 还没结果的窗口抽完才知道"
                    )
            return EXIT_OK
        if ledger is not None:
            emit(f"模型设置：{json.dumps(model.settings.describe(), ensure_ascii=False)}")  # type: ignore[union-attr]
            if checker is not None:
                emit(f"复核的模型设置：{json.dumps(checker.settings.describe(), ensure_ascii=False)}")  # type: ignore[union-attr]
            emit(f"记账 {ledger.path}，标签 {args.tag} 已经用了 {ledger.used(args.tag)} token")
            emit(f"L3 提示词：{prompt}")
        if judge_spec is not None:
            emit(f"判断 C：{json.dumps(judge_spec.describe(), ensure_ascii=False)}")
        if fact_spec is not None:
            emit(f"事实的判断（进图前检查）：{json.dumps(fact_spec.describe(), ensure_ascii=False)}")
        pre_b: PreB | None = None
        if pre_b_settings is not None and pre_b_lexicon is not None:
            pre_b = PreB(
                LocalModel(pre_b_settings.url, pre_b_settings.model, prompt_cache=pre_b_settings.prompt_cache),
                pre_b_lexicon,
                ledger=ledger,
                tag=args.tag,
                log=emit,
                embedder=pre_b_embedder,
                # 按收包的先后：导出的时间（包头的 covers_to）；只用现行版本的包里学来的名字
                order={packet.packet_id: packet.header.covers_to.timestamp() for packet in batch.packets},
                current=_current_revisions(settings.library(args.library).db_path),
            )
            emit(f"预处理 B：{json.dumps(pre_b.describe(), ensure_ascii=False)}")
        recheck_result = None
        judge_result: reljudge.JudgeRunResult | None = None
        fact_result: reljudge.JudgeRunResult | None = None
        try:
            result = run_extraction(
                windows,
                model,
                store,
                patterns=patterns,
                ledger=ledger,
                options=options,
                log=emit,
                prompt=prompt,
                pre_b=pre_b,
                pre_r=pre_r,
            )
            summary = summarize(windows, store, model, patterns, prompt=prompt)
            if pre_b is not None:
                summary["pre_b"] = {**pre_b.describe(), "stats": dict(sorted(pre_b.stats.items()))}
                emit(f"预处理 B 这一遍：{json.dumps(dict(sorted(pre_b.stats.items())), ensure_ascii=False)}")
            if pre_r is not None:
                summary["pre_r"] = {**pre_r.describe(), "stats": dict(sorted(pre_r.stats.items()))}
            if checker is not None and result.stopped is None:
                checked = verify_windows(windows, store, model, patterns, prompt=prompt)
                recheck_result = run_recheck(
                    checked,
                    checker,
                    store,
                    patterns=patterns,
                    ledger=ledger,
                    # 同一个标签、预算、截止时间、--limit；重调失败过的另有一个开关，不连着 L3 截断、拒答过的一起重发
                    options=replace(options, retry_failed=args.retry_failed_recheck),
                    log=emit,
                )
                summary["recheck"] = summarize_recheck(checked, store, checker.cache_name, patterns)
            if (
                judge is not None
                and judge_spec is not None
                and judge_names is not None
                and result.stopped is None
                and (recheck_result is None or recheck_result.stopped is None)
            ):
                judged_items = verify_windows(  # 关系照写账时一样核：过了 R1 到 R6 的才判
                    windows,
                    store,
                    model,
                    patterns,
                    prompt=prompt,
                    lexicon=judge_names["lexicon"],
                    owner_names=judge_names["owner_names"],  # type: ignore[arg-type]
                )
                local_judge = reljudge.FakeLocal() if args.fake else LocalModel(str(judge_url), judge.model)
                judge_result = reljudge.run_judge(
                    judged_items,
                    judge_spec,
                    store,
                    local_model=local_judge,
                    llm_model=model if judge_spec.mode == reljudge.CASCADE else None,
                    patterns=patterns,
                    ledger=ledger,
                    # 同一个标签、预算、截止时间、--limit（第二档的调用数）；重调失败过的另有一个开关
                    options=replace(options, retry_failed=args.retry_failed_judge),
                    log=emit,
                )
                judged_now = reljudge.apply_judgments(judged_items, store, judge_spec, patterns)
                summary["judge"] = {
                    **judge_spec.describe(),
                    **reljudge.summarize_judgments(judged_now),
                    "this_run": judge_result.describe(),
                }
                if prechecks is not None and fact_spec is not None and judge_result.stopped is None:
                    # 进图前检查（J5.3）：过了规则的事实也照判断 C 的两档判，同一个标签、预算、截止时间
                    fact_result = precheck.run_fact_judge(
                        judged_items,
                        fact_spec,
                        store,
                        local_model=local_judge,
                        llm_model=model if fact_spec.mode == reljudge.CASCADE else None,
                        patterns=patterns,
                        ledger=ledger,
                        options=replace(options, retry_failed=args.retry_failed_judge),
                        log=emit,
                    )
                    facts_now = precheck.summarize(
                        precheck.apply(judged_now, store, fact_spec, patterns, strict=prechecks.strict)
                    )
                    # 还没判完的窗口只算事实的：判断 C 还没判完的另算（和 verify 一样，审阅第 11 条）
                    facts_now["windows_waiting"] = int(cast(int, facts_now["windows_waiting"])) - int(
                        cast(Mapping[str, int], summary["judge"])["windows_waiting"]
                    )
                    summary["precheck"] = {**fact_spec.describe(), **facts_now, "this_run": fact_result.describe()}
        except (sqlite3.Error, OSError) as error:  # 跑到一半库或目录出错，不是配置错
            print_error(error)
            return EXIT_RUNTIME
    stopped = result.stopped or (recheck_result.stopped if recheck_result is not None else None)
    if stopped is None and judge_result is not None:
        stopped = judge_result.stopped
    if stopped is None and fact_result is not None:
        stopped = fact_result.stopped
    summary["problems"] = [{"packet_id": packet_id, "reason": reason} for packet_id, reason in batch.problems]
    summary["stopped"] = stopped
    # 这一回的 L3（D248：按时跑的一轮靠它分清封顶、到点停下的和没抽成的）：新抽、存过的、没抽成、没开始、不发的 private，
    # 没抽成的每一种各几个（冒号前面那一段：budget、deadline、failed_before、transport、refusal……）
    this_run: dict[str, object] = {
        name: result.count(name) for name in ("done", "cached", "failed", "not_started", "private")
    }
    failed_by: dict[str, int] = {}
    for outcome in result.outcomes:
        if outcome.status == "failed":
            reason = outcome.detail.split(":", 1)[0].strip() or "unknown"
            failed_by[reason] = failed_by.get(reason, 0) + 1
    this_run["failed_by"] = dict(sorted(failed_by.items()))
    summary["this_run"] = this_run
    if args.summary is not None:
        Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tokens = summary["tokens"]
    assert isinstance(tokens, dict)
    emit(
        f"这次：新抽 {result.count('done')}，存过的 {result.count('cached')}，失败 {result.count('failed')}，"
        f"没开始 {result.count('not_started')}，不发的 private {result.count('private')}"
    )
    emit(
        f"这批一整遍：{summary['windows']} 个窗口，有结果的 {summary['done']}，还没有的 {summary['missing']}；"
        f"调用 {summary['calls']} 次，格式错误率 {summary['format_error_rate']}，"
        f"输入 {tokens['input_tokens']}，输出 {tokens['output_tokens']} token"
    )
    recheck_missing = 0
    if checker is not None and recheck_result is None:
        emit("复核没跑：L3 那一段停下了")
    if recheck_result is not None:
        recheck = summary["recheck"]
        assert isinstance(recheck, dict)
        verdicts, recheck_tokens = recheck["verdicts"], recheck["tokens"]
        recheck_missing = int(recheck["windows_without_recheck"]) + int(recheck["windows_not_sent_unredacted"])
        emit(
            f"复核这次：新核 {recheck_result.count('done')}，存过的 {recheck_result.count('cached')}，"
            f"失败 {recheck_result.count('failed')}，没开始 {recheck_result.count('not_started')}，"
            f"没有过了规则的事实 {recheck_result.count('nothing')}，L4 核不了 {recheck_result.count('skipped')}"
        )
        emit(
            f"复核一整遍：有判定的窗口 {recheck['windows_rechecked']}，还没有的 {recheck_missing}；"
            f"要核的事实 {recheck['facts_to_check']} 条，核过的 {recheck['facts_checked']} 条，判定 {count_text(verdicts)}；"  # type: ignore[arg-type]
            f"调用 {recheck['calls']} 次，格式错误率 {recheck['format_error_rate']}，"
            f"输入 {recheck_tokens['input_tokens']}，输出 {recheck_tokens['output_tokens']} token"  # type: ignore[index]
        )
    judge_waiting = 0
    if judge is not None and judge_result is None:
        emit("判断 C 没跑：前面那一段停下了")
    if judge_result is not None:
        judged_summary = summary["judge"]
        assert isinstance(judged_summary, dict)
        local_run = judge_result.local
        judge_waiting = int(judged_summary["windows_waiting"])
        llm_text = ""
        if judge_result.llm is not None:
            llm_text = (
                f"；第二档新判 {judge_result.llm.count('done')}，失败 {judge_result.llm.count('failed')}，"
                f"没开始 {judge_result.llm.count('not_started')}"
            )
        emit(
            f"判断 C 这次：要判的关系 {judge_result.relations} 条；本机那一档新问 {local_run.asked}，存过的 {local_run.cached}，"
            f"连不上的 {local_run.failed}，回的不是“是 / 否”的 {local_run.no_answer}，说太长、不收的 {local_run.rejected}"
            f"（以前说过太长、这次没再问的 {local_run.too_long_before}；输入 {local_run.input_tokens}，"
            f"输出 {local_run.output_tokens} token）{llm_text}；第二档存过的 {judge_result.llm_cached}，"
            f"以前重调也没用的 {judge_result.llm_failed_before}，打码没打干净不发的 {judge_result.llm_unsent}"
        )
        emit(
            f"判断 C 一整遍：判过的 {judged_summary['judged']} 条，留下 {judged_summary['kept']}，挡下 {judged_summary['blocked']}"
            f"（{count_text(judged_summary['blocked_by_code'])}），还没判完的窗口 {judge_waiting}"  # type: ignore[arg-type]
        )
    fact_waiting = 0
    if fact_spec is not None and fact_result is None:
        emit("事实的判断没跑：前面那一段停下了")
    if fact_result is not None:
        facts_summary = summary["precheck"]
        assert isinstance(facts_summary, dict)
        fact_local = fact_result.local
        fact_waiting = int(facts_summary["windows_waiting"])
        fact_llm = ""
        if fact_result.llm is not None:
            fact_llm = (
                f"；第二档新判 {fact_result.llm.count('done')}，失败 {fact_result.llm.count('failed')}，"
                f"没开始 {fact_result.llm.count('not_started')}"
            )
        emit(
            f"事实的判断这次：要判的事实 {fact_result.relations} 条；本机那一档新问 {fact_local.asked}，存过的 {fact_local.cached}，"
            f"连不上的 {fact_local.failed}，回的不是“是 / 否”的 {fact_local.no_answer}，说太长、不收的 {fact_local.rejected}"
            f"（以前说过太长、这次没再问的 {fact_local.too_long_before}；输入 {fact_local.input_tokens}，"
            f"输出 {fact_local.output_tokens} token）{fact_llm}；第二档存过的 {fact_result.llm_cached}，"
            f"以前重调也没用的 {fact_result.llm_failed_before}，打码没打干净不发的 {fact_result.llm_unsent}"
        )
        emit(
            f"事实的判断一整遍：判过的 {facts_summary['judged']} 条，留下 {facts_summary['kept']}，挡下 {facts_summary['blocked']}"
            f"（{count_text(facts_summary['blocked_by_code'])}），转人工 {facts_summary['held']}（{count_text(facts_summary['held_by_code'])}），"  # type: ignore[arg-type]
            f"财务投资转人工的关系 {facts_summary['relations_held']} 条，还没判完的窗口 {fact_waiting}"
        )
    if stopped is not None:
        emit(f"停下了：{stopped}")
    if judge_result is not None and judge_result.local.stopped is not None and judge_result.local.stopped != stopped:
        emit(f"判断 C 本机那一档停下了：{judge_result.local.stopped}")
    if fact_result is not None and fact_result.local.stopped is not None and fact_result.local.stopped != stopped:
        emit(f"事实的判断本机那一档停下了：{fact_result.local.stopped}")
    if stopped is not None:
        if stopped.split(":")[0] in FATAL_KINDS:
            return EXIT_STOPPED
        if stopped.split(":")[0] in ("ledger", "store"):
            return EXIT_RUNTIME
    if (checker is not None and recheck_result is None) or (judge is not None and judge_result is None):
        return EXIT_ATTENTION
    if fact_spec is not None and fact_result is None:
        return EXIT_ATTENTION
    # 本机模型说太长、没判上的：当没把握照规矩办了，可还是让人看一眼（退出码 1）
    rejected = judge_result.local.rejected if judge_result is not None else 0
    rejected += fact_result.local.rejected if fact_result is not None else 0
    ok = (
        summary["missing"] == 0
        and not batch.problems
        and recheck_missing == 0
        and judge_waiting == 0
        and rejected == 0
        and fact_waiting == 0
    )
    return EXIT_OK if ok else EXIT_ATTENTION


def _current_revisions(ledger_path: Path) -> set[tuple[str, int]]:
    """账本里现行、没撤回的（包号, 版本）：预处理 B 只用这些包里学来的名字（旧版本、撤回了的不用）。"""
    if not ledger_path.exists():
        return set()
    conn = connect_readonly(ledger_path)
    try:
        rows = conn.execute(
            "SELECT packet_id, revision FROM packets WHERE state = 'current' AND withdrawn_at IS NULL"
        ).fetchall()
    finally:
        conn.close()
    return {(str(row[0]), int(row[1])) for row in rows}


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册模型抽取命令。"""
    extract = commands.add_parser("extract", help="L3 抽取：一个窗口调一次模型，结果存进结果库")
    extract.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    extract.add_argument("--packet", action="append", help="只抽这个包，可以写几次")
    extract.add_argument("--store", help="结果库的目录，默认数据目录下的 l3")
    extract.add_argument("--tag", default="javmem", help="记账的标签，预算按它算")
    extract.add_argument("--budget", type=int, help="这个标签一共最多用多少 token，记账里已经有的也算")
    extract.add_argument("--max-minutes", type=float, help="过了这么多分钟不再开始新的调用")
    extract.add_argument("--limit", type=int, help="这次最多新调几个窗口")
    extract.add_argument("--summary", help="把这批一整遍的数写成 JSON")
    extract.add_argument("--dry-run", action="store_true", help="只看要调几个窗口、多少字，不调模型")
    extract.add_argument("--fake", action="store_true", help="用假模型，不连网，试流程用")
    extract.add_argument(
        "--retry-failed",
        action="store_true",
        help="以前截断、拒答、太长、内容被挡、格式错过的窗口也重调，默认不调（只管 L3）",
    )
    extract.add_argument(
        "--recheck",
        action="store_true",
        help="L3 之后，过了规则的事实再让模型看一遍原文支不支持（L4 的模型复核），判定存进结果库；同一个标签和预算",
    )
    extract.add_argument(
        "--retry-failed-recheck",
        action="store_true",
        help="复核以前截断、拒答、格式错过的窗口也重调（--retry-failed 只管 L3，两个各管各的）",
    )
    extract.add_argument(
        "--retry-failed-judge",
        action="store_true",
        help="判断 C 第二档以前截断、拒答、格式错过的关系也重调（配了 JAVMEM_JUDGE_MODE=local+llm 才有第二档）",
    )
    extract.add_argument("--window", action="append", help="只处理这个窗口，可以写几次；这一批里没有的报错，一个都不调")
    extract.set_defaults(func=_cmd_extract)
