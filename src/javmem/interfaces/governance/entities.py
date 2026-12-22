"""实体卡片、合并、拆分及历史追踪。"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import asdict, replace
from pathlib import Path

from javmem.application.extraction.samecheck import NOT_INSTALLED as JUDGE_NOT_INSTALLED
from javmem.application.extraction.samecheck import NOT_SENT as JUDGE_NOT_SENT
from javmem.application.extraction.samecheck import OFF as JUDGE_OFF
from javmem.application.extraction.samecheck import Judgment, samecheck_half
from javmem.application.governance.entities import (
    MERGE,
    SOURCES,
    Proposal,
    card_lines,
    describe,
    find_proposals,
    new_entity_id,
    proposal_by_id,
    proposal_line,
    quotes_of,
)
from javmem.application.governance.entities import SOURCE_TEXT as ENTITY_SOURCE_TEXT
from javmem.application.governance.merging import MergeError, apart_record, detach_record, merge_record, undo_record
from javmem.application.governance.merging import history as merge_history
from javmem.application.governance.merging import run as run_merges
from javmem.application.intake.intake import (
    IntakeBusy,
)
from javmem.domain.extraction.merge import load_owner_names
from javmem.domain.governance.redaction import load_patterns, redact
from javmem.domain.language.lexicon import ENTITY_TYPES as ENTITY_TYPES_L3
from javmem.domain.language.lexicon import load_lexicon, merges_path, read_records
from javmem.infrastructure.models.llm import FakeModel, LLMSettings, OpenAIChat
from javmem.infrastructure.storage.ledger import (
    open_ledger,
)
from javmem.infrastructure.storage.write_lock import WriteBusy
from javmem.interfaces.commands.console import EXIT_ATTENTION, EXIT_BUSY, EXIT_OK, emit, print_error
from javmem.interfaces.governance.projection import graph_after_admin, ledger_to_look, say_graph
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.timeutil import iso
from javmem.shared.runtime.usage import TokenLedger, token_ledger_path


def _entities_ledger(settings: Settings, library: str) -> sqlite3.Connection:
    """合并工具要改账本的那几样、确认卡片（要预演一遍合并）用的账本：旧的升到最新；库要已经有账本，不然 open_ledger 会建一本空的。"""
    if not settings.library(library).db_path.is_file():
        raise ConfigError(f"{library} 库还没有账本")
    return open_ledger(settings.library(library))


def _cmd_entities(args: argparse.Namespace, settings: Settings) -> int:
    """认人认事（J3.6）：合并的提议、确认卡片、合并、不是同一个、撤销、拆开、历史。管理命令，只给主人和 CC；
    名字、原话是给主人在会话里看的，不进日志。"""
    actions = [name for name in ("show", "merge", "apart", "undo", "detach") if getattr(args, name)]
    actions += [name for name in ("sync", "history") if getattr(args, name)]
    if len(actions) > 1:
        raise ConfigError(f"--{'、--'.join(actions)} 一次只能写一个")
    if args.show is not None:
        return _entities_show(args, settings)
    if args.history:
        return _entities_history(args, settings)
    if actions:
        return _entities_change(args, settings)
    lexicon = load_lexicon(settings.lexicon_file)
    conn = ledger_to_look(settings, args.library)
    try:
        proposals = find_proposals(conn, lexicon, args.source or SOURCES)
        infos = {proposal.proposal_id: describe(conn, proposal) for proposal in proposals}
    finally:
        conn.close()
    if args.json:
        rows = [
            {**proposal.to_dict(), "infos": [asdict(info) for info in infos[proposal.proposal_id].values()]}
            for proposal in proposals
        ]
        emit(json.dumps(rows, ensure_ascii=False, indent=2))
        return EXIT_OK
    for proposal in proposals:
        emit(proposal_line(proposal, infos[proposal.proposal_id]))
    by_source = "，".join(
        f"{ENTITY_SOURCE_TEXT[source]} {count}"
        for source in SOURCES
        if (count := sum(1 for proposal in proposals if proposal.source == source))
    )
    emit(f"提议 {len(proposals)} 条" + (f"：{by_source}" if proposals else ""))
    if proposals:
        emit("看一条：javmem entities --library 库 --show 编号")
    return EXIT_OK


def _judge_model(args: argparse.Namespace, settings: Settings) -> tuple[object | None, TokenLedger | None]:
    """卡片上模型的看法用哪个模型、记在哪本 token 账里。--no-model 不调；送什么、调模型的那一半（javmem.samecheck_run，额外
    那一份）没装也不调（正式库，卡片上写“没调模型（这里没装）”）；--fake 用假模型、不记账；不然用抽取在用的那个
    （JAVMEM_LLM_*，没配好报配置错误，什么都不动）。"""
    if args.no_model or samecheck_half() is None:  # 送什么、调模型的那一半没装（正式库）：不调，卡片上写这里没装
        return None, None
    if args.fake:
        return FakeModel(), None
    return OpenAIChat(LLMSettings.from_env()), TokenLedger(token_ledger_path(settings))


def _after_lines(args: argparse.Namespace, settings: Settings, proposal: Proposal) -> list[str]:
    """卡片上“合并以后”那几行：照默认勾上的在一个事务里先合一遍，数完撤回来，账本和合并记录都不动。"""
    if proposal.kind != MERGE:
        return []
    try:
        path = settings.lexicon_file
        records = read_records(merges_path(path)) if path is not None else []
        conn = _entities_ledger(settings, args.library)
        try:
            record = merge_record(conn, proposal, records, note="预演", at=iso(settings.now()))
        finally:
            conn.close()
        report = run_merges(
            settings,
            args.library,
            record,
            store_dir=_opt_path(args.store),
            vectors_dir=_opt_path(args.vectors),
            dry_run=True,
        )
    except MergeError as error:
        return [f"算不了：{error}"]
    except (IntakeBusy, WriteBusy):
        return ["算不了：收件或者写账正在跑，等它跑完再看"]
    return report.lines()


def _opt_path(value: str | None) -> Path | None:
    return Path(value) if value else None


def _entities_change(args: argparse.Namespace, settings: Settings) -> int:
    """合并、记成不是同一个、撤销、拆开、把还没生效的补上：写一条合并记录，在这本账上当场生效（javmem.application.governance.merging）。"""
    record: dict[str, object] | None = None
    if not args.sync:
        if not (args.note or "").strip():
            raise ConfigError("要写 --note（决策号，比如“D97 第 2 条”）")
        path = settings.lexicon_file
        if path is None:
            raise ConfigError("没配别名表（JAVMEM_LEXICON_FILE）：合并记录写在别名表旁边")
        records = read_records(merges_path(path))
        now = iso(settings.now())
        conn = _entities_ledger(settings, args.library)
        try:
            if args.undo:
                record = undo_record(records, args.undo, note=args.note, at=now)
            elif args.detach:
                if not args.alias:
                    raise ConfigError("--detach 要配 --alias 叫法")
                record = detach_record(conn, args.detach, args.alias, records, note=args.note, at=now)
            else:
                proposal = proposal_by_id(conn, load_lexicon(path), args.merge or args.apart)
                if proposal is None:
                    raise MergeError(
                        f"没有这条提议：{args.merge or args.apart}（实体变了编号也会变，先 --proposals 看一遍）"
                    )
                if args.merge:
                    record = merge_record(
                        conn,
                        proposal,
                        records,
                        note=args.note,
                        at=now,
                        name=args.name,
                        entity_type=args.type,
                        only=args.only or (),
                    )
                else:
                    record = apart_record(conn, proposal, records, note=args.note, at=now)
        except MergeError as error:
            print_error(error)
            return EXIT_ATTENTION
        finally:
            conn.close()
    try:
        report = run_merges(
            settings, args.library, record, store_dir=_opt_path(args.store), vectors_dir=_opt_path(args.vectors)
        )
    except (IntakeBusy, WriteBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except MergeError as error:
        print_error(error)
        return EXIT_ATTENTION
    if args.json:
        emit(json.dumps({"record": record, **report.to_dict()}, ensure_ascii=False, indent=2))
    else:
        if record is not None:
            emit(f"记下了 {record['id']}（{record['kind']}），写在别名表旁边的合并记录里")
        if not report.records:
            emit("这本账上没有要生效的合并记录")
        else:
            emit(f"在 {args.library} 库上生效：{'、'.join(report.records)}")
            for line in report.lines():
                emit(f"  {line}")
    say_graph(args, graph_after_admin(settings, args.library, vectors=_opt_path(args.vectors)))  # 主图（J5.6）
    return EXIT_ATTENTION if report.unmatched or report.others_changed else EXIT_OK


def _entities_history(args: argparse.Namespace, settings: Settings) -> int:
    try:
        rows = merge_history(settings, args.library)
    except MergeError as error:
        print_error(error)
        return EXIT_ATTENTION
    if args.json:
        emit(json.dumps(rows, ensure_ascii=False, indent=2))
        return EXIT_OK
    kinds = {"merge": "合并", "apart": "不是同一个", "undo": "撤销", "copied": "誊进人写的那份"}
    for row in rows:
        detail = ""
        if row["kind"] == "merge":
            detail = f"「{row['standard']}」（{row['type']}）← {'、'.join(row['names']) or '只改编号'}"  # type: ignore[arg-type]
        elif row["kind"] == "apart":
            detail = "、".join(row["names"])  # type: ignore[arg-type]
        elif row["kind"] == "undo":
            detail = str(row["undoes"])
        emit(f"{row['id']} {kinds[str(row['kind'])]} {str(row['at'])[:16]} {detail}（{row['note']}）{row['state']}")
    emit(f"合并记录 {len(rows)} 条")
    return EXIT_OK


def _entities_show(args: argparse.Namespace, settings: Settings) -> int:
    """一条提议的确认卡片：有原话，在会话里看，不进日志。模型的看法只当参考（D100 第 8 条），存过的不重调。"""
    lexicon = load_lexicon(settings.lexicon_file)
    owner_keys = load_owner_names(settings.owner_file)
    patterns = load_patterns(settings.redaction_file)
    model, ledger = _judge_model(args, settings)
    conn = _entities_ledger(settings, args.library)
    try:
        proposal = proposal_by_id(conn, lexicon, args.show)
        if proposal is None:
            print_error(ConfigError(f"没有这条提议：{args.show}（实体变了编号也会变，先 --proposals 看一遍）"))
            return EXIT_ATTENTION
        infos = describe(conn, proposal)
        # 卡片在会话里看：原话也按打码模式表打一遍，漏打的密码、密钥不进会话
        quotes = {
            entity_id: [replace(quote, text=redact(quote.text, patterns)[0]) for quote in quotes_of(conn, entity_id)]
            for entity_id in proposal.entities
        }
        run = samecheck_half()
        if args.no_model:
            judgment = Judgment(JUDGE_OFF)
        elif model is None or run is None:  # 送什么、调模型的那一半没装（_judge_model 也就没给模型）
            judgment = Judgment(JUDGE_NOT_SENT, detail=JUDGE_NOT_INSTALLED)
        else:
            request = run.build_request(
                proposal.proposal_id,
                {entity_id: run.sendable_of(conn, infos[entity_id]) for entity_id in proposal.entities},
                patterns,
                owner_keys,
            )
            judgment = (
                run.judge(conn, request, model, ledger=ledger, budget=args.budget, tag=args.tag)
                if isinstance(request, run.JudgeRequest)
                else Judgment(JUDGE_NOT_SENT, detail=request)
            )
    finally:
        conn.close()
    lines = card_lines(proposal, infos, quotes, judgment.line(), _after_lines(args, settings, proposal))
    if args.json:
        payload = {
            **proposal.to_dict(),
            "new_id": new_entity_id(proposal),
            "infos": [asdict(info) for info in infos.values()],
            "quotes": {entity_id: [asdict(quote) for quote in items] for entity_id, items in quotes.items()},
            "judgment": {
                "status": judgment.status,
                "same": judgment.same,
                "reason": judgment.reason,
                "detail": judgment.detail,
            },
            "card": lines,
        }
        emit(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in lines:
            emit(line)
    return EXIT_OK


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册实体管理命令。"""
    entities = commands.add_parser(
        "entities", help="认人认事：合并的提议、确认卡片、合并、不是同一个、撤销、拆开、历史"
    )
    entities.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    entities.add_argument("--proposals", action="store_true", help="列出合并的提议，一条一行（默认就是这个）")
    entities.add_argument("--source", action="append", choices=SOURCES, help="只要这一处来的提议，可以写几次")
    entities.add_argument("--show", metavar="提议", help="出这一条提议的确认卡片（有原话，在会话里看）")
    entities.add_argument("--fake", action="store_true", help="卡片上模型的看法用假模型，不连网，试流程用")
    entities.add_argument("--no-model", action="store_true", help="卡片上不要模型的看法，不调模型")
    entities.add_argument(
        "--budget",
        type=int,
        default=10_000_000,
        help="token 账里一共（各个标签加起来）最多用到多少，超了不调模型，默认 1000 万",
    )
    entities.add_argument("--tag", default="javmem-merge", help="调模型记账的标签")
    entities.add_argument("--merge", metavar="提议", help="照这一条提议合并：写一条合并记录，当场生效")
    entities.add_argument("--name", help="合并以后的标准名，不写用提议建议的")
    entities.add_argument("--type", choices=ENTITY_TYPES_L3, help="合并以后的类型，不写用提议建议的")
    entities.add_argument(
        "--only", action="append", metavar="实体", help="只并这几个（默认是提议里勾上的），可以写几次"
    )
    entities.add_argument("--apart", metavar="提议", help="记成不是同一个：以后不再提，L5 也不按别名把它们连起来")
    entities.add_argument("--undo", metavar="记录", help="撤销一条合并记录（M 开头），当场生效")
    entities.add_argument("--detach", metavar="实体", help="拆开：这个实体的一个叫法不是它（配 --alias），当场生效")
    entities.add_argument("--alias", help="--detach 的那个叫法，要一字不差")
    entities.add_argument("--note", help="为什么（决策号，比如“D97 第 2 条”），合并、不是同一个、撤销、拆开都要写")
    entities.add_argument(
        "--sync", action="store_true", help="把合并记录里还没在这本账上生效的补上（整本重建以后、中途断了）"
    )
    entities.add_argument("--history", action="store_true", help="合并记录，按先后，带上在这本账上生效了没有")
    entities.add_argument("--store", help="L3 结果库的目录，默认数据目录下的 l3（合并从这里重写窗口）")
    entities.add_argument("--vectors", help="向量缓存的目录，默认数据目录下的 vectors（没有就只用账本里原来的向量）")
    entities.add_argument("--json", action="store_true", help="输出 JSON")
    entities.set_defaults(func=_cmd_entities)
