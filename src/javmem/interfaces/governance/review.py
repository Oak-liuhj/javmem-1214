"""冻结、人工裁决及审计记录。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from javmem.application.extraction import precheck
from javmem.application.extraction.write import (
    SHARE_ORIGIN_WITHDRAWN,
    SHARE_REASONS,
)
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import (
    KIND_TEXT,
    OWNER_WORDS_TEXT,
    PRIVATE_SHARE_TEXT,
    RETOLD_TEXT,
    ReviewError,
    ReviewItem,
    counts,
    decide,
    freeze,
    lapsed_line,
    open_items,
    owner_words,
    remind,
    retold,
    said_lines,
)
from javmem.application.intake.intake import (
    IntakeBusy,
)
from javmem.domain.extraction.soft import rules as soft_rules
from javmem.infrastructure.storage.ledger import (
    LedgerError,
    connect_readonly,
    latest_version,
    schema_version,
)
from javmem.infrastructure.storage.store import StoreBusy
from javmem.infrastructure.storage.write_lock import WriteBusy
from javmem.interfaces.commands.console import (
    EXIT_ATTENTION,
    EXIT_BUSY,
    EXIT_OK,
    count_text,
    emit,
    print_error,
)
from javmem.interfaces.governance.projection import graph_after_admin, ledger_to_look, say_graph
from javmem.shared.runtime.config import ConfigError, Settings


def _cmd_freeze(args: argparse.Namespace, settings: Settings) -> int:
    """冻结（D12：主人手动标）。冻结的事实、关系（J4.4）L5 不自动替代，和它冲突的进待确认。--undo 解除冻结。"""
    if not args.fact and not args.relation:
        raise ConfigError("要写 --fact 事实编号或者 --relation 关系编号")
    try:
        changed = freeze(settings, args.library, [*args.fact, *args.relation], frozen=not args.undo)
    except (IntakeBusy, WriteBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except ReviewError as error:
        print_error(error)
        return EXIT_ATTENTION
    what = "解除冻结" if args.undo else "冻结"
    emit(f"{what} {len(changed)} 条：{'、'.join(changed) or '没有（本来就是这样）'}")
    say_graph(args, graph_after_admin(settings, args.library))  # 主图（J5.6）
    return EXIT_OK


def _print_review_item(item: ReviewItem) -> None:
    detail = item.detail
    owner = owner_words(item)  # 和主人原话的冲突（D204）：种类照旧，换个写法
    again = retold(item)
    label = (RETOLD_TEXT if again else OWNER_WORDS_TEXT) if owner else KIND_TEXT.get(item.kind, item.kind)
    if detail.get("private"):  # INV-S-3：种类照旧是“原条撤回了”，说法换成照的话成了 private
        label = PRIVATE_SHARE_TEXT
    emit(
        f"#{item.review_id}（{item.code}）{label}，{item.age_days} 天前（{item.created_at}），"
        f"可以定成：{'、'.join(item.choices)}"
    )
    if item.answered is not None:  # D83：在对话里答了、没认出来
        emit(f"    你在对话里答过（{item.answered.get('answer')}），没认出来是哪种，照答的意思用 --decide 定")

    def fact_line(label: str, fact: object) -> None:
        if not isinstance(fact, dict):
            emit(f"    {label}：（这条事实已经不在了）")
            return
        flags = "冻结，" if fact.get("frozen") else ""
        flags += "藏着，" if fact.get("hidden") else ""
        live = {
            "ended": f"（已结束{'，到 ' + str(fact['valid_to']) if fact.get('valid_to') else ''}）",
            "paused": "（暂停着）",
        }
        tail = live.get(str(fact.get("state")), "")  # 关系：两边可能是同一条，差在结束了、停了没有，哪天开始的
        if fact.get("valid_from") and all(
            isinstance(one, dict) and one.get("content") == fact["content"]
            for one in (detail.get("frozen"), detail.get("new"))
        ):
            tail = f"（从 {fact['valid_from']} 起）{tail}"
        emit(
            f"    {label}：{fact['id']}（{flags}{fact['status']}，{fact.get('as_of') or '时间不知道'}）{fact['content']}{tail}"
        )

    if item.kind == "frozen_conflict":
        original = detail.get("frozen")
        fact_line(
            ("主人原话" if isinstance(original, dict) and original.get("owner_said") else "主人点过照它改的")
            if owner
            else "冻结的",
            original,
        )  # type: ignore[union-attr]
        fact_line("又说回来的" if again else "外部说的" if owner else "新说法", detail.get("new"))
        for line in said_lines(item):
            emit(f"      {line}")
    elif item.kind == "manual_review" and "relation" in detail:  # 判断 C 拿不准的关系（J4.4）
        fact_line("拿不准的", detail.get("relation"))
        emit(f"    判断 C：{detail.get('reason')}；--keep new 留下，--drop 不要，--keep hidden 接着搁着")
    elif item.kind == "manual_review" and "fact" in detail:  # 进图前检查转人工的事实（J5.3）
        fact_line("这条事实", detail.get("fact"))
        claim = detail.get("claim")
        if isinstance(claim, dict):
            extra = "".join(
                f" 〔{label}〕{claim[name]}"
                for label, name in (("属性", "attribute"), ("值", "value"))
                if claim.get(name)
            )
            emit(f"    转人工的那一处：{claim.get('content')}{extra}")
        emit(
            f"    为什么：{precheck.HOLD_TEXT.get(str(detail.get('reason') or '').removeprefix('C:'), detail.get('reason'))}"
            f"（证据那一句 {detail.get('sentence')}）；--keep new 留下，--drop 不要，--keep hidden 接着搁着"
        )
    elif item.kind == "correction" and "relation" in detail:  # 财务投资的关系被纠正，先挡着（J4.6）
        fact_line("挡着的", detail.get("relation"))
        emit(f"    你纠正的那一句 {detail.get('sentence')}；--keep new 照纠正改，--keep hidden 不改（旧的照旧）")
    elif item.kind == "correction_unmatched" and "relation" in detail:  # 抽取没抽出来的纠正（J4.6）
        fact_line("是不是说这一条", detail.get("relation"))
        emit(f"    你纠正的那一句 {detail.get('sentence')}；--keep new 是，这一条结束；--keep hidden 不是，不改")
    elif item.kind == "correction_other" and "relation" in detail:  # 只说了新的那一条（J4.6，复核 K12）
        fact_line("这一条还算不算", detail.get("relation"))
        emit(
            f"    你只说了新的那一条（{detail.get('sentence')}）；--keep new 这一条不算了、结束；--keep hidden 还算，不改"
        )
    elif item.kind == "soft_change":  # J4.4 第 4 段
        fact_line("挡住的", detail.get(str(detail.get("item"))))
        if detail.get("old"):
            fact_line("旧的", detail.get("old"))
        reasons = detail.get("reasons")
        reasons = reasons if isinstance(reasons, list) else []
        hint = (
            f"；模型的建议 {detail['suggestion']}（{'、'.join(soft_rules.REASON_TEXT.get(str(one), str(one)) for one in reasons)}）"
            if detail.get("suggestion")
            else ""
        )  # type: ignore[union-attr]
        emit(
            f"    候选句 {detail.get('sentence')}{hint}；答 --verdict A 到 E（A 仍然有效、B 暂停、C 结束、D 改成新的、E 只是犹豫），"
            "B、C、D 可以加 --at 哪天"
        )
    elif item.kind == "ambiguous_entity":
        choices = detail.get("candidates")
        candidates = "、".join(f"{c['id']}（{c['name']}）" for c in (choices if isinstance(choices, list) else []))
        emit(
            f"    {detail.get('type')}「{detail.get('name')}」{detail.get('entity_id')}，像这几个：{candidates}；待确认的事实 {detail.get('pending_facts')} 条"
        )
    elif item.kind == "evidence_withdrawn":
        fact_line("冻结的", detail.get("fact") or detail.get("relation"))
        emit(f"    证据所在的包撤回了：{'、'.join(detail.get('withdrawn') or detail.get('packets') or [])}")  # type: ignore[arg-type]
        if isinstance(evidence := detail.get("said"), list) and evidence:
            said = "、".join(f"{one['sentence']}（第 {one['revision']} 版）" for one in evidence)
            emit(
                f"    你冻结的那一句出自 {said}，那一包没撤回，后来重发的那一版里没有这一句了；"
                "--keep frozen 放回来，--drop 连这一句一起删掉，--keep hidden 接着藏着"
            )
    elif item.kind in SHARE_REASONS and "share" in detail:  # 点名共享（H3.4）
        zone = "、".join(detail.get("origin_zone") or [])  # type: ignore[arg-type]
        emit(f"    共享 #{detail.get('share')}（{detail.get('state')}）共享出去的那句话：{detail.get('text')}")
        if detail.get("origin"):
            fact_line(f"原条（{zone}）", detail.get("origin"))
        else:
            emit(f"    原条 {detail.get('origin_id')}（{zone}）已经不在了")
        if detail.get("changed"):
            fact_line("替代它的", detail.get("changed"))
        if detail.get("partly"):
            emit(
                "    原条靠别的包还在；撤回了的是共享出去的那句话照着写的那几句。要照原条现在的说法共享，删掉这一条，再点名一次"
            )
        if detail.get("private"):
            emit(
                "    共享出去的那句话照的那几句，所在的包后来标成了 private（不上云），又没有别的包这么说：private 的一律不能共享，"
                "先藏起来了。--drop 删掉，--keep hidden 接着藏着（放不回来）"
            )
        elif item.kind == SHARE_ORIGIN_WITHDRAWN:
            emit("    --keep frozen 放回来（你担保，照旧共享），--drop 删掉，--keep hidden 接着藏着")
        else:
            emit("    --keep frozen 照旧留着，--drop 收回（新说法要共享就再点名一次新的那条）")
    else:
        emit(f"    {json.dumps(detail, ensure_ascii=False)}")


def _cmd_audit(args: argparse.Namespace, settings: Settings) -> int:
    """javmem audit（J5.3，01 p4 的留痕表）：只读地查一条从抽出来到进图每一级谁判的、判成什么、P 多少、依据哪几句（--item），
    一个包的（--packet），整本账的数（--summary，什么都不写也是它）。--text 才打依据那几句的原文（在本机看）。不改账本。"""
    from javmem.application.governance import audit

    if sum(bool(one) for one in (args.item, args.packet, args.summary)) > 1:
        raise ConfigError("--item、--packet、--summary 只能写一个")
    conn = connect_readonly(settings.library(args.library).db_path)
    try:
        if schema_version(conn) != latest_version():
            raise LedgerError("账本不是最新的版本：先跑一次 javmem init（或者收件）把账本升上去")
        conn.execute("BEGIN")  # 一次读完：读到一半写账改了也前后对得上
        if args.item:
            data = audit.item_trail(conn, args.item, with_text=args.text)
        elif args.packet:
            data = audit.packet_trail(conn, args.packet)
        else:
            data = audit.summary(conn)
    except audit.AuditError as error:
        print_error(error)
        return EXIT_ATTENTION
    finally:
        conn.close()
    if args.json:
        emit(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.item:
        for line in audit.lines(data):
            emit(line)
    elif args.packet:
        emit(f"{args.packet}：留痕 {len(data['audit'])} 行（{count_text(data['audit_counts'])}）")
        for row in data["quarantine"]:
            emit(f"  隔离表 {row['item_kind']} {row['rule_id']}（{row['reason']}）{row['count']} 行")
        for row in data["audit"]:
            emit(f"  {row['item_id']}：{audit.describe(row)}")
    else:
        for name, title in (
            ("audit", "留痕（种类、判的是什么、哪一级、判成什么）"),
            ("quarantine", "隔离表（种类、规则）"),
            ("facts", "事实（状态、待确认的原因、谁认的）"),
            ("relations", "关系（状态、待确认的原因、谁认的）"),
        ):
            emit(f"{title}：")
            for row in data[name]:
                emit("  " + " / ".join(str(one) if one != "" else "-" for one in row[:-1]) + f"：{row[-1]}")
    return EXIT_OK


def _cmd_review(args: argparse.Namespace, settings: Settings) -> int:
    """待确认队列（D6）：看、处理一条、每天一条数量提醒（30 天没人处理就两边都留）。"""
    if args.remind and (args.export is not None or args.import_file is not None or args.decide is not None):
        raise ConfigError("--remind 单独用，不和 --export、--import、--decide 一起写")
    if args.remind:
        libraries = [args.library] if args.library else [library.name for library in settings.libraries()]
        lines = []
        for name in libraries:
            if not settings.library(name).db_path.exists():
                continue
            reminder = remind(settings, name, force=args.force)
            if reminder.shown and (reminder.open or reminder.expired or args.force):
                lines.append(reminder.line())
            if reminder.expired:  # 照 30 天的规矩关掉了几条：主图跟着同步，不打那一行（这是每天给主人看的提醒，J5.6）
                graph_after_admin(settings, name)
        for line in lines:
            emit(line)
        return EXIT_OK
    if args.library is None:
        raise ConfigError("要写 --library")
    if args.export is not None or args.import_file is not None:
        return _review_carry(args, settings)
    if args.decide is not None:
        choice = "drop" if args.drop else args.verdict or args.keep
        if choice is None:
            raise ConfigError("--decide 要配 --keep frozen|new|both|hidden，或者 --drop；软变化的配 --verdict A 到 E")
        try:
            number = decide(settings, args.library, args.decide, choice, at=args.at, condition=args.condition)
        except (IntakeBusy, WriteBusy, StoreBusy) as busy:  # 点名共享的收回、删掉要撤回小包，结果库被占着也说忙
            print_error(busy)
            return EXIT_BUSY
        except ReviewError as error:
            print_error(error)
            return EXIT_ATTENTION
        emit(f"#{number} 定了：{choice}")
        say_graph(args, graph_after_admin(settings, args.library))  # 主图（J5.6）
        return EXIT_OK
    conn = ledger_to_look(settings, args.library)
    try:
        items = open_items(conn, settings)
        lapsed = lapsed_line(conn)
    finally:
        conn.close()
    if args.json:
        emit(json.dumps([item.to_dict() for item in items], ensure_ascii=False, indent=2))
        return EXIT_OK
    for item in items:
        _print_review_item(item)
    by_kind = "，".join(f"{KIND_TEXT.get(kind, kind)} {count}" for kind, count in counts(items).items())
    emit(f"待确认 {len(items)} 条" + (f"：{by_kind}" if items else ""))
    if items:
        emit(
            "处理一条：javmem review --library 库 --decide 编号 --keep frozen|new|both|hidden，或者 --drop；"
            "软变化的答 --verdict A 到 E（可以加 --at 哪天、--condition 等什么）"
        )
    if lapsed:
        emit(lapsed)
    return EXIT_OK


def _review_carry(args: argparse.Namespace, settings: Settings) -> int:
    """冻结标记和主人的决定搬到整本重建的新账本（D73 第 7 条）：旧账本 --export，新账本写完账以后 --import。"""
    if args.export is not None and args.import_file is not None or args.decide is not None or args.remind:
        raise ConfigError("--export、--import 都单独用")
    if args.export is not None:
        data = export_decisions(settings, args.library)
        Path(args.export).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        reviews = data["reviews"]
        assert isinstance(reviews, list)
        facts = data["facts"]
        assert isinstance(facts, dict)
        frozen = sum(1 for fact in facts.values() if fact["frozen"])
        decided = sum(1 for review in reviews if review["decided_at"] is not None)
        emit(
            f"冻结标记和决定：冻结的事实 {frozen} 条，待确认 {len(reviews)} 条（定过的 {decided} 条），写到 {args.export}（有原文，放在仓库外）"
        )
        return EXIT_OK
    try:
        data = json.loads(Path(args.import_file).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ConfigError(f"读不了导出文件：{type(error).__name__}") from None
    if not isinstance(data, dict):
        raise ConfigError("导出文件的格式不对")
    try:
        report = import_decisions(settings, args.library, data)
    except (IntakeBusy, WriteBusy) as busy:
        print_error(busy)
        return EXIT_BUSY
    except ReviewError as error:
        print_error(error)
        return EXIT_ATTENTION
    if args.json:
        emit(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        emit(
            f"导回：冻结标记 {report.frozen} 条（编号一样认出来的 {report.same_id} 条，按证据认出来的 {len(report.by_evidence)} 条，"
            f"认不出来照旧补回来的 {len(report.recreated)} 条），照搬定过的决定 {report.decisions} 条，"
            f"没处理的照旧 {report.open_kept} 条，重算了 {report.groups} 个组"
        )
        if report.recreated:
            emit(
                f"补回来的冻结事实、关系（新账本里认不出来，没有说法，证据对不上的 {report.evidence_dropped} 条没要）：{'、'.join(report.recreated)}"
            )
        if report.hidden:
            emit(f"补回来时证据在新账本里都撤回了、藏起来进了待确认的：{'、'.join(report.hidden)}")
        if report.resupported:
            emit(f"旧账本里藏着、新账本里又有说法撑着、放出来的：{'、'.join(report.resupported)}")
        if report.unmatched:
            emit(f"决定里提到、新账本里认不出来的事实（不冻结，没补）：{'、'.join(report.unmatched)}")
        for skipped in report.skipped:
            emit(f"没搬：#{skipped['review_id']} {skipped['kind']}，{skipped['why']}")
        for gone in report.open_gone:
            emit(f"没处理的、新账本里没再出现：#{gone['review_id']} {gone['kind']}，{gone['why']}")
    say_graph(args, graph_after_admin(settings, args.library))  # 主图（J5.6）
    attention = report.recreated or report.unmatched or report.skipped or report.open_gone or report.hidden
    return EXIT_ATTENTION if attention else EXIT_OK


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """注册审核与审计命令。"""
    freeze_cmd = commands.add_parser("freeze", help="冻结事实、关系：L5 不自动替代，和它冲突的进待确认")
    freeze_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    freeze_cmd.add_argument("--fact", action="append", default=[], help="事实编号（F 开头），可以写几次")
    freeze_cmd.add_argument("--relation", action="append", default=[], help="关系编号（R 开头，J4.4），可以写几次")
    freeze_cmd.add_argument("--undo", action="store_true", help="解除冻结，照常按新旧")
    freeze_cmd.set_defaults(func=_cmd_freeze)

    review = commands.add_parser("review", help="待确认队列：看、处理一条、每天一条数量提醒")
    review.add_argument("--library", choices=("prod", "test"), help="哪个库（--remind 不写是两个库）")
    review.add_argument("--json", action="store_true", help="输出 JSON")
    review.add_argument("--decide", metavar="编号", help="处理这一条：# 后面的数字，或者 Q 开头的编号（D83）")
    review.add_argument(
        "--keep", choices=("frozen", "new", "both", "hidden"), help="留原值、用新值、两边都留、接着藏着"
    )
    review.add_argument("--drop", action="store_true", help="删掉（证据都撤回了的冻结事实、冻结关系）")
    review.add_argument(
        "--verdict",
        choices=("A", "B", "C", "D", "E"),
        help="软变化的六选一（J4.4）：A 仍然有效、B 暂停、C 结束或取消、D 改成新的、E 只是犹豫或条件",
    )
    review.add_argument("--at", metavar="日子", help="软变化判的从哪天起（B、C、D），没写的取说那句话的时候")
    review.add_argument("--condition", metavar="文字", help="软变化判暂停的，等什么")
    review.add_argument("--remind", action="store_true", help="数量提醒，每天一条；先把 30 天没人处理的按两边都留关掉")
    review.add_argument("--force", action="store_true", help="今天提醒过了也再打印一次")
    review.add_argument(
        "--export",
        metavar="文件",
        help="把冻结标记和待确认（定过的、没处理的）连同提到的事实写成 JSON，整本重建前用（有原文，写到仓库外）",
    )
    review.add_argument(
        "--import", dest="import_file", metavar="文件", help="导进 --export 写的冻结标记和决定：整本重建、写完账以后导"
    )
    review.set_defaults(func=_cmd_review)

    audit_cmd = commands.add_parser(
        "audit", help="留痕（J5.3）：一条从抽出来到进图每一级谁判的、P 多少、依据哪几句；只读"
    )
    audit_cmd.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    audit_cmd.add_argument(
        "--item", metavar="编号", help="事实（F 开头）、关系（R 开头）或者说法的编号（窗口编号#键#第几条）"
    )
    audit_cmd.add_argument("--packet", metavar="包号", help="这个包的留痕和隔离表里拦下的")
    audit_cmd.add_argument(
        "--summary", action="store_true", help="整本账按种类、哪一级、判成什么出数（什么都不写也是它）"
    )
    audit_cmd.add_argument("--text", action="store_true", help="--item 的依据那几句也打原文（有原文，在本机看）")
    audit_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    audit_cmd.set_defaults(func=_cmd_audit)
