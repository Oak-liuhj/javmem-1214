"""组织写账所需的锁、向量服务、进度与输出。"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from javmem.application.extraction import precheck, precheck_run, reljudge
from javmem.application.extraction.batch import left_after_write, load_queued
from javmem.application.extraction.extract import PRE_R_PROMPTS, prompt_for
from javmem.application.extraction.recheck import apply_rechecks
from javmem.application.extraction.verify import ERROR, verify_windows
from javmem.application.extraction.write import (
    LedgerWriter,
    WriteRun,
    run_write,
    writer_options,
)
from javmem.application.extraction.writing.quotations import record_quote_holders, record_quote_roles
from javmem.application.extraction.writing.summary import ledger_summary
from javmem.application.graph.hook import after_write
from javmem.application.operations.patrol import WriteTimer
from javmem.domain.extraction.window import build_windows
from javmem.domain.governance.redaction import load_patterns
from javmem.infrastructure.models.embedding import EmbeddingSettings, FakeEmbeddings, OpenAIEmbeddings
from javmem.infrastructure.storage.ledger import open_ledger, transaction
from javmem.infrastructure.storage.store import ResultStore, require_store
from javmem.infrastructure.storage.vectors import VectorCache
from javmem.infrastructure.storage.write_lock import WriteBusy, WriteLock
from javmem.interfaces.commands.console import (
    EXIT_ATTENTION,
    EXIT_BUSY,
    EXIT_CONFIG,
    EXIT_OK,
    EXIT_RUNTIME,
    EXIT_STOPPED,
    count_text,
    emit,
    print_error,
)
from javmem.interfaces.extraction.options import (
    build_fact_spec,
    build_judge_spec,
    build_prechecks,
    build_recheck_name,
    one_packet,
    results_model,
)
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.timeutil import iso
from javmem.shared.runtime.usage import TokenLedger, token_ledger_path


def _report_blocked_windows(run: WriteRun, write_errors: dict[str, int]) -> None:
    """按抽取、复核、写账阶段给出续跑方法，避免写账失败时重复调用模型。"""
    if run.permanent:
        emit(
            f"重调也没用、按规矩不发的窗口 {len(run.permanent)} 个（打码没打干净、太大、截断、拒答、private 这类），"
            "挡住的包标成 failed（巡检会报，原因记在包登记里）：截断、拒答、格式错这类修好以后（提示词、模型设置）"
            "跑 javmem extract --retry-failed；打码没打干净、太大的每次都重看，改好打码模式表、拆小以后照常跑 javmem extract"
        )
    if run.recheck_missing:
        emit(
            f"过了规则、还没有模型复核判定的窗口 {len(run.recheck_missing)} 个，包留着排队：先跑 javmem extract --recheck"
        )
    if run.recheck_permanent:
        emit(
            f"模型复核重调也没用的窗口 {len(run.recheck_permanent)} 个（截断、拒答、格式错这类，或者事实那一段打码没打干净、太大），"
            "挡住的包标成 failed（巡检会报）：截断、拒答这类修好以后跑 javmem extract --recheck --retry-failed-recheck；"
            "打码没打干净、太大的改好以后照常跑 javmem extract --recheck"
        )
    if write_errors:
        emit(
            f"写账出错、没写的窗口 {len(run.write_failed)} 个（{count_text(write_errors)}）："
            f"{'、'.join(sorted(run.write_failed))}。对应的包已标成 failed，其他包照常写入。"
            "下次运行 javmem write 会重试，不用重新抽取。"
        )


def _cmd_write(args: argparse.Namespace, settings: Settings) -> int:
    """L4 核对、L5 合并和对齐、L6 写账、事实的向量。读结果库里 L3 的结果，不调抽取模型。"""
    patterns = load_patterns(settings.redaction_file)
    prompt = prompt_for(args.library)  # 抽的时候用的 L3 提示词：键里有它，账本的 extracted_by 也写它
    options = writer_options(settings)  # 主人的名字、别名表：写错了报配置错误，什么都不动
    recheck_name = build_recheck_name(args)  # 加了 --recheck：用模型复核的判定；复核的设置写错了也是这里报
    data_dir = settings.require_data_dir()
    library = settings.library(args.library)
    token_ledger: TokenLedger | None = None
    embedder: FakeEmbeddings | OpenAIEmbeddings
    if args.fake_embeddings:
        embedder = FakeEmbeddings()
    else:
        embedder = OpenAIEmbeddings(EmbeddingSettings.from_env())  # 没配好就报配置错误，什么都不动
        token_ledger = TokenLedger(token_ledger_path(settings))
    store_dir = Path(args.store) if args.store else data_dir / "l3"
    vectors_dir = Path(args.vectors) if args.vectors else data_dir / "vectors"
    require_store(store_dir)
    model = results_model(args)
    judge_spec = build_judge_spec(args, model.cache_name, prompt)  # 配了判断 C：用存下的判定；设置写错了也是这里报
    prechecks = build_prechecks(recheck_name is not None)  # 进图前检查（J5.3）：用存下的判定；设置写错了也是这里报
    fact_spec = build_fact_spec(prechecks, args, model.cache_name)
    checked_by = precheck.checked_by(recheck_name, judge_spec, fact_spec)
    try:
        lock = WriteLock(data_dir)
    except WriteBusy as busy:
        print_error(busy)
        return EXIT_BUSY
    timer = WriteTimer(iso(settings.now()))  # 巡检看写账变慢：从拿到锁起用了多久，其中等向量服务多久
    # 拿到写账的锁以后才取包、切窗：撤回要拿这把锁
    try:
        batch = load_queued(settings, args.library, packet_ids=args.packet)
        if prompt in PRE_R_PROMPTS and args.packet is None:  # 一次一个包：和 extract 切出来的窗口一样，键才对得上
            batch, notes = one_packet(settings, args.library, batch, verb="写")
            for line in notes:
                emit(line)
        windows = build_windows(batch.packets, context_pool=batch.context)
    except BaseException:
        lock.close()
        raise
    for packet_id, reason in batch.problems:
        emit(f"没用上 {packet_id}：{reason}")

    def record(digest: str, attempt: int, status: str, tokens: int, seconds: float, estimated: bool) -> None:
        assert token_ledger is not None
        token_ledger.append(
            {
                "at": iso(datetime.now(timezone.utc).astimezone()),
                "tag": args.tag,
                "purpose": "embedding",
                "model": embedder.name,
                "window_id": "",
                "cache_key": digest,
                "attempt": attempt,
                "status": status,
                "input_tokens": tokens,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cached_tokens": 0,
                "seconds": round(seconds, 3),
            }
        )

    with lock, ResultStore(store_dir) as store, VectorCache(vectors_dir) as cache:
        checked = verify_windows(
            windows,
            store,
            model,
            patterns,
            prompt=prompt,
            lexicon=options["lexicon"],
            owner_names=options["owner_names"],  # type: ignore[arg-type]
        )
        if recheck_name is not None:
            checked = apply_rechecks(checked, store, recheck_name, patterns)
        judged_c: dict[str, object] | None = None
        if judge_spec is not None:  # 过了规则的关系还没判完的窗口不写，包留着排队
            checked = reljudge.apply_judgments(checked, store, judge_spec, patterns)
            judged_c = reljudge.summarize_judgments(checked)
        if prechecks is not None and fact_spec is not None:  # 进图前检查（J5.3）：过了规则的事实还没判完的窗口也不写
            checked = precheck_run.apply(checked, store, fact_spec, patterns, strict=prechecks.strict)
        conn = open_ledger(library)
        try:
            if args.fake_embeddings:
                real = conn.execute("SELECT count(*) FROM fact_vectors WHERE model != ?", (embedder.name,)).fetchone()[
                    0
                ]
                if real:  # 不然这本账的真向量全被换成假的
                    print_error(
                        ConfigError(
                            f"这本账里已经有 {real} 条真向量，不能用 --fake-embeddings 写；试流程换一个数据目录"
                        )
                    )
                    return EXIT_CONFIG
            writer = LedgerWriter(
                conn,
                extracted_by=f"{prompt} {model.cache_name}",
                embedding_model=embedder.name,
                owner_names=options["owner_names"],  # type: ignore[arg-type]
                lexicon=options["lexicon"],  # type: ignore[arg-type]
                checked_by=checked_by,
                precheck_on=fact_spec is not None,
            )
            # 只在引用里看到过的话，谁当证据（D101）：写窗口以前记下来，换了的包改回排队（第五轮第 51 条）。
            # 断在写窗口当中、写完以后都没事：记的是按账本算出来的，再跑一遍算出来一样，不会再改一遍
            with transaction(conn):
                # 每一句是原话还是引用也记下来，以后取包时查表、不再读这些包（第五轮第 50 条）
                record_quote_roles(conn, [*batch.packets, *batch.context])
                quote_requeued = record_quote_holders(conn, batch.quote_holders, batch.requeue)
            run = run_write(
                checked,
                writer,
                packets=[(packet.packet_id, packet.header.revision) for packet in batch.packets],
                store=store,
                cache=cache,
                embedder=timer.timed(embedder),  # 等向量服务的时间另记，比快慢时扣掉
                sleep=timer.sleep,
                record=record if token_ledger is not None else None,
                log=emit if args.verbose else None,
                partial=args.packet is not None,  # --packet：标了 failed 的不往回改（排队修）
            )
            with transaction(conn):  # 最后一步：照软变化的结论执行（J4.4 第 4 段；soft.db 没有、还没判的不动）
                writer.apply_soft_verdicts(settings.require_data_dir() / "soft", iso(settings.now()))
            summary = ledger_summary(conn)
            timer.finish(conn, run, facts=int(summary["facts"]), warn=emit)  # type: ignore[call-overload]  # 记一行 write_runs
        except (sqlite3.Error, OSError) as error:  # 跑到一半账本、向量缓存、token 账写不进去
            print_error(error)
            return EXIT_RUNTIME
        finally:
            conn.close()
        # 主图（J5.2）：写完账接着同步进图。图没开、连不上只记欠着，写账照常成功、退出码不变
        graph_report = after_write(
            settings, args.library, embedder=embedder, cache=cache, tag=args.tag, gate=precheck.gate()
        )  # 开了进图前检查（J5.3）只放谁认过的
    stats = run.stats
    # 与巡检、重建共用写账失败的口径。只汇总错误类型和位置，避免输出异常中的原文。
    write_errors = dict(sorted(Counter(run.write_failed.values()).items()))
    summary["this_run"] = {
        "windows": len(checked),
        "windows_written": stats.windows,
        "windows_skipped": stats.windows_skipped,
        "windows_stale": stats.windows_stale,
        "windows_without_result": len(run.without_result),
        "claims": stats.claims,
        "quarantined_facts": stats.quarantined_facts,
        "quarantined_by_rule": dict(sorted(stats.by_rule.items())),
        "quarantined_evidence": stats.quarantined_evidence,
        "quarantined_entities": stats.quarantined_entities,
        "quarantined_relations": stats.quarantined_relations,  # J4.3：没过 L4 的关系，J4.4 起加上 L5 写不进去的
        "quarantined_relations_by_rule": dict(sorted(stats.relation_by_rule.items())),
        "quarantined_relation_evidence": stats.quarantined_relation_evidence,
        "relation_claims": stats.relation_claims,  # J4.4：写进账本的关系的说法
        "soft_held": stats.soft_held,  # J4.4 第 4 段：软变化的候选先挡住、新进了待确认的
        "soft_applied": stats.soft_applied,  # 照软变化的结论执行了的
        "corrections": stats.corrections,  # J4.6：主人在纠正的关系的说法
        "corrections_held": stats.corrections_held,  # 财务投资的纠正先挡住、新进了待确认的
        "corrected_on_spot": stats.corrected_on_spot,  # Bot 当场说错、主人紧接着纠正的，Bot 那句不记（R05，在隔离表里）
        "corrections_unmatched": stats.corrections_unmatched,  # 抽取没抽出来、对上了唯一一条的纠正，新进了待确认的
        "corrections_other": stats.corrections_other,  # 只说了新的那一条，问旧的那一条还算不算、新进了待确认的
        "chat_answers": stats.chat_answers,  # D83：主人在对话里答了 Bot 问的待确认、认出来照答的定了的
        "chat_answers_unclear": stats.chat_answers_unclear,  # 答了、编号对得上，答的话认不出来的（待确认照旧）
        "entities_created": stats.entities_created,
        "entities_dropped": stats.entities_dropped,
        "aliases_created": stats.aliases_created,
        "ambiguous_entities": stats.ambiguous_entities,
        "frozen_conflicts": stats.frozen_conflicts,
        "packets_done": stats.packets_done,
        "packets_waiting": len(run.waiting),
        "packets_failed": len(run.failed),  # 其中标成 failed 的（排队修）
        "windows_needing_retry_failed": len(run.permanent),
        "windows_write_failed": write_errors,
        "checked_by": checked_by,
        "windows_without_recheck": len(run.recheck_missing) + len(run.recheck_permanent),
        "windows_needing_recheck_retry_failed": len(run.recheck_permanent),
        "windows_without_judgment": sum(
            1 for item in checked if item.skipped == reljudge.NO_JUDGE
        ),  # 判断 C、事实的判断还没判完的
        "vectors_filled": stats.vectors_filled,
        "stale_claims": stats.stale_claims,
        "embedding_calls": run.embedding.calls,
        "embedding_texts": run.embedding.texts,
        "embedding_tokens": run.embedding.tokens,
        "embedding_retries": run.embedding.retries,
        "embedding_skipped": run.embedding.skipped,
        "quote_requeued": len(quote_requeued),
        "stopped": run.stopped,
    }
    summary["embedding_model"] = embedder.name
    if judge_spec is not None and judged_c is not None:
        summary["judge"] = {**judge_spec.describe(), **judged_c}
    if fact_spec is not None:  # 进图前检查（J5.3）：这一批判过的事实、挡下的、转人工的
        summary["precheck"] = {**fact_spec.describe(), **precheck_run.summarize(checked)}
    errors: dict[str, int] = {}
    for item in checked:
        if item.skipped == ERROR:
            errors[str(item.error)] = errors.get(str(item.error), 0) + 1
    summary["this_run"]["windows_with_errors"] = errors  # type: ignore[index]
    summary["problems"] = [{"packet_id": packet_id, "reason": reason} for packet_id, reason in batch.problems]
    summary["graph"] = graph_report.as_dict()  # 主图（J5.2）
    if args.summary is not None:
        Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    this = summary["this_run"]
    assert isinstance(this, dict)
    failed_part = (
        f"（其中标成 failed {this['packets_failed']} 个）" if this["packets_failed"] else ""
    )  # 真标了的（排队修）
    emit(
        f"这次：窗口 {this['windows']} 个，写了 {this['windows_written']}，没结果的 {this['windows_without_result']}；"
        f"说法 {this['claims']}，关系的说法 {this['relation_claims']}，隔离事实 {this['quarantined_facts']}、关系 {this['quarantined_relations']}，"
        f"包 done {this['packets_done']}、"
        f"留着排队 {this['packets_waiting']}{failed_part}；"
        f"向量调用 {this['embedding_calls']} 次、{this['embedding_texts']} 条，"
        f"补上 {this['vectors_filled']} 条"
    )
    if quote_requeued:
        emit(f"只在引用里看到过的话换了一份当证据，改回排队的包 {len(quote_requeued)} 个，下次 extract、write 重抽")
    _report_blocked_windows(run, write_errors)
    if this["windows_without_judgment"]:
        emit(
            f"过了规则的关系还没判完（判断 C）的窗口 {this['windows_without_judgment']} 个，包留着排队："
            "先跑 javmem extract（要配好 JAVMEM_JUDGE_URL）"
            if fact_spec is None
            else f"过了规则的关系、事实还没判完（判断 C、进图前检查）的窗口 {this['windows_without_judgment']} 个，包留着排队："
            "先跑 javmem extract（要配好 JAVMEM_JUDGE_URL）"
        )
    emit(
        f"账本：事实 {summary['facts']}（现行 {summary['facts_current']}，被替代 {summary['facts_superseded']}），"
        f"说法 {summary['claims']}（合到已有事实上的 {summary['claims_merged']}），实体 {summary['entities']}，"
        f"关系 {summary['relations']}（被替代 {summary['relations_superseded']}），"
        f"别名 {summary['aliases']}，向量 {summary['vectors']}，隔离 {count_text(summary['quarantine'])}"  # type: ignore[arg-type]
    )
    emit(graph_report.text())  # 主图（J5.2）
    if prompt in PRE_R_PROMPTS:  # 放现有关系是一次抽一个包：写完提醒还有几个排着（标成 failed 的另说）
        for note in left_after_write(settings, args.library):
            emit(note)
    if run.stopped is not None:
        emit(f"停下了：{run.stopped}")
        return EXIT_STOPPED
    if errors:  # 核对时出错的窗口没写，它们的包留着排队，修好以后重跑
        emit(f"核对时出错的窗口：{count_text(errors)}")
        return EXIT_RUNTIME
    if summary["facts_without_vector"]:
        emit(f"还有 {summary['facts_without_vector']} 条事实没有向量（向量服务拒了这几段文字），下次 javmem write 再补")
        return EXIT_ATTENTION
    return EXIT_ATTENTION if batch.problems or run.without_result or write_errors else EXIT_OK


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册账本写入命令。"""
    write = commands.add_parser("write", help="L4 核对、L5 合并、L6 写账、事实的向量：结果库里 L3 的结果写进账本")
    write.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    write.add_argument("--packet", action="append", help="只写这个包，可以写几次")
    write.add_argument("--store", help="L3 结果库的目录，默认数据目录下的 l3")
    write.add_argument("--vectors", help="向量缓存的目录，默认数据目录下的 vectors")
    write.add_argument("--fake", action="store_true", help="读 javmem extract --fake 抽的结果")
    write.add_argument("--fake-embeddings", action="store_true", help="用假的向量，不连向量服务，试流程用")
    write.add_argument("--tag", default="javmem", help="向量服务调用记账的标签")
    write.add_argument("--summary", help="把这一次和账本的数写成 JSON")
    write.add_argument("--verbose", action="store_true", help="每写完一个窗口打印一行")
    write.add_argument(
        "--recheck",
        action="store_true",
        help="用模型复核的判定：部分支持、不支持的进隔离表；过了规则却还没有判定的窗口不写，包留着排队",
    )
    write.set_defaults(func=_cmd_write)
