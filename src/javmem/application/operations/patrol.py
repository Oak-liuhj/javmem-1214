"""巡检（packet-spec 第 12 节）：有情况就提醒，多久跑一次由部署方定。

只报包号、行号和类型，不抄原文。巡检只读不写；标“看过了”（acknowledge，J2.12）是管理命令，
只写账本里巡检那两张辅助表：收件记下的警告标了就不再报，同样的警告又来一次重新报；daily 包的缺口按指纹记，
缺口变了重新报；盯着的文件标了记进底数 logs/watch-baseline.json（H3.5 丁）。别的几种（失败包、收件目录里多出来的东西、
太久没跑……）是现在的样子，处理掉就不报了，不能标。

还盯着越攒越多、攒多了写账会慢的几样（巡检加快慢检查，11-16）：待确认、最大的一组、实体和别名、账本所在的磁盘、
写账的快慢。到了 config.PatrolLimits 的数就提醒，也是现在的样子、不能标，只报数、编号、大小。写账的快慢读
write_runs，那一行是 javmem write 写完时记的（WriteTimer、record_write_run，在这里是因为只有巡检读它）。

这一回没看的几种说一声（巡检要 javmem 改的第 7 样）：拿不到收件锁（收件、撤回、合并这类正在跑）时对账那几样不看；
来源登记表读不了时收件目录那几样不看；别名表读不了时别名表改没改不看。每个原因一条 checks_skipped（reason、skipped），
跟在要看的后面进 --json：外面的巡检拿这一回跟上一回比，没看的那几种不能当“好了”。它不算要看的，退出码不因为它变。

备份太久没成功（backup_stale，U2 丙）：读 `logs/backup-status.json`（javmem backup 每一次记一笔），备份过的数据目录才报。

推异地的第二份太久没推成（offsite_stale，12-08）：读 `logs/offsite-status.json`（仓库外推异地的程序推第二份，比如云盘时，
每一回记一笔）。第二份慢了、断了不拖住第一份：第一份照样算推成了，第二份只在这里报。没有这个文件不报。

常驻查询程序连不上（query_service_down，F2，H3.23 第四段）：装了登录时起它的计划任务（`logs/schedule/installed.json` 里有
query-service）、它却 15 分钟没记过还活着（`logs/query-service.json`，开着时每分钟写一回）就报，说上次活着是什么时候；开着、
可最近 24 小时 Bot 没问上它、走了老路的有 3 回以上（`logs/query-service-fallback.jsonl`，ask.py、javmem-serve.py 记的）也报。
走老路的照样答得出来，所以只是要看。没装的（没有 installed.json）不报；installed.json 在、却读不了、样子不对的，看不出
装没装，记 checks_skipped（schedule_unreadable），不悄悄当没装（第五任 12-14）。query-service.json 读不了、写坏了（连套得
太深的）当没记过还活着；走老路的日志里写坏了的一行跳过，reason 写成别的样子的（不是一个字）照走了老路算。这一样出了想不到的错，
记 checks_skipped（query_service_error），别的照查：不让一处带倒整个巡检（提速七审阅 低 4）。

身份防冒充留下的痕（H3.5 丁，12-09）：最近 stale_hours 里看全部的身份（cc、supervisor，加身份配置里 partitions 或 sensitive 写 "*" 的；javmem.domain.governance.access.see_all_names）在哪一本问答日志
里查过（see_all_used，身份配置读不了记 checks_skipped access_unreadable）；查询被拒（query_refused：logs/query-denied.log
加上仓库外的小程序记的 logs/*-refused.jsonl，只数谁、为什么、几次）；JAVMEM_WATCH_FILES 盯着的文件（身份表、启动器这些
“门”）跟 logs/watch-baseline.json 记的底数对不上（watched_file_changed，能标；编号带着报的那一版），JAVMEM_WATCH_FILES 里
写错、没盯的段（watch_files_unreadable）。不抄问话、不抄文件内容；解析不了的行（连嵌套太深的）跳过。

发现了没登记的流（source_pending，新 Bot，D256 第 8 件）：读 `logs/sources-pending.json`（仓库外转包的小帮手记的，
javmem.application.operations.newbot），来源登记表里没有的每条报一条，说怎么拟配置（javmem sources add）。没有这个文件不报；来源登记表读不了时
这一样跟着收件目录那几样一起记 checks_skipped。

模型、版本变了（D205 ⑪）：数据目录那一份基准（`logs/versions-baseline.json`，javmem versions --save 不写文件名存的）在，
就拿它比结果库每张表最后几行里服务商实际给的模型名（served_model_changed）；探针不跑，读 javmem versions --check 记的一笔
（`logs/versions-status.json`），上一回查出不一样报 probe_changed，8 天没查报 probe_stale，上一回本机 Qwen 一直有别人在用、
这回没量到的记 checks_skipped（probe_busy，不当成变了，D229 ⑫）；基准读不了报 versions_unreadable。
模型地址不是官方的（照这个进程的环境变量）报 endpoint_unofficial，一本账里几版规则混着写报 rules_mixed：这两样不和基准比。
没存过基准、基准读不了的，和基准比的那几样各记一条 checks_skipped（no_versions_baseline、versions_unreadable），跟在最后；
基准里有模型、结果库一个都读不了的记 stores_unreadable，模型设置写错了的记 model_settings_unreadable。都只读，不连网、不调模型。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import statistics
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from javmem.application.extraction.write import LEXICON_RULE, WriteRun, ledger_lexicon
from javmem.application.governance import repeats
from javmem.application.governance.review import lapsed_line
from javmem.application.intake.intake import (
    TASK_INTAKE,
    UNKNOWN_DIR,
    IntakeBusy,
    error_file_name,
    intake_lock,
)
from javmem.application.operations.newbot import (
    PENDING_FILE,
    PendingUnreadable,
    pending_message,
    pending_path,
    read_pending,
)
from javmem.application.operations.versions import (
    BASELINE_FILE,
    OFFICIAL_LLM,
    OFFICIAL_SOFT,
    STATUS_FILE,
    STATUS_FORMAT,
    baseline_digest,
    data_stores,
    is_official,
    open_readonly,
)
from javmem.application.operations.versions import FORMAT as VERSIONS_FORMAT
from javmem.application.query.common import DENIED_LOG
from javmem.application.query.qalog import found_in_logs
from javmem.domain.intake.packet.render import TMP_DIR
from javmem.domain.intake.sources import Registry, load_registry
from javmem.domain.language.lexicon import load_lexicon
from javmem.infrastructure.graph.dirty import WITHDRAWN_CONDITION
from javmem.infrastructure.models.embedding import Embedder, EmbeddingReply
from javmem.infrastructure.storage.ledger import open_ledger, transaction
from javmem.shared.runtime.config import ConfigError, Library, PatrolLimits, Settings
from javmem.shared.runtime.timeutil import epoch, iso, parse_aware

BYTES_PER_KIB = 1024
PAIR_SIZE = 2

_WARNING_TEXT = {
    "unknown_heading": "认不出的标题",
    "bad_attachment": "写错的附件块，这一块没进原文索引",
    "bad_line": "解析不了的行",
    "unrecognized_line": "认不出的行",
    "time_backwards": "时间倒退",
    "unknown_field": "认不出的包头字段，可能打错了字",
    "id_time_mismatch": "packet_id 的日期和时分和 covers_to 对不上",
    "suspect_continuation": "缩进的续行长得像另一个人在说话，现在算在上一句里",
    "odd_speaker": "说话人不像人名，可能漏写了说话人",
    "redaction_hit": "打码模式表命中",
    "same_revision_different": "revision 相同、内容却不一样",
    "withdrawn_resent": "撤回过的包号又来了",
    "withdrawn_repeat": "Bot 又原样说了点名撤回过的话，挡住了，没进记忆",
    "withdrawn_fact": "Bot 换个说法又说了点名撤回过的事实，挡住了，没进记忆；你自己、同事再说一遍才重新算数",
    "withdrawn_recounted": "点名撤回过的话，撤回以后又有人说了一遍，从那句起重新算数了，Bot 再说也不挡；说的要不是人"
    "（新 Bot 还没进名单、Bot 标错成“我”），再撤回一次",
    "registration_lost": "登记了但文件不见了，这次没收下",
    "archive_conflict": "归档里有包登记不认识的同名文件，已挪开",
    "index_failed": "这个包收到一半出错了，还没收完",
    "followers_unmarked": "这一版里复述、引用撤回内容的句子没标上：是邮件包，这台没装邮件那一半（额外那一份）；"
    "在两半都装的地方跑一次 javmem withdraw（不写目标也行）就补上、这条就关了，或者整包撤回",
}


@dataclass(frozen=True)
class PatrolItem:
    kind: str
    message: str
    library: str | None = None
    source: str | None = None
    packet_id: str | None = None
    revision: int | None = None
    line: int | None = None
    count: int | None = None
    ref: str | None = None  # 能标“看过了”的才有：库/W 警告编号，库/G 缺口的指纹（javmem patrol --ack）
    stats: dict[str, object] | None = None  # 盯着快慢的那几样：数、编号、大小（--json 里也有），不抄原文
    reason: str | None = (
        None  # 只有 checks_skipped 有：这回为什么没看（intake_busy、sources_unreadable、lexicon_unreadable）
    )
    skipped: tuple[str, ...] | None = None  # 只有 checks_skipped 有：这回没看的种类，就是别的提醒的 kind

    def to_dict(self) -> dict:
        return {
            key: list(value) if isinstance(value, tuple) else value
            for key, value in asdict(self).items()
            if value is not None
        }


CHECKS_SKIPPED = "checks_skipped"
# 这一回没看的几种（巡检要 javmem 改的第 7 样）：拿不到收件锁时 settled_items 那几样，来源登记表读不了时收件目录那几样
# （_inbox_items 两种，settled_items 里的 inbox_stuck），别名表读不了时 _lexicon_items 那一种
SETTLED_KINDS = ("failed_without_note", "archive_missing", "archive_orphan", "registration_stuck", "inbox_stuck")
INBOX_KINDS = ("inbox_stray", "inbox_unknown_dir", "inbox_stuck")
LEXICON_KINDS = ("lexicon_changed",)


def skipped_packets(reason: str, kinds: Sequence[str], why: str) -> PatrolItem:
    """一条 checks_skipped：没有 library 就是每个库都没看（failed_without_note 本来就不分库）。"""
    return PatrolItem(CHECKS_SKIPPED, f"{why}：{'、'.join(kinds)}", reason=reason, skipped=tuple(kinds))


@dataclass(frozen=True)
class PatrolReport:
    """一回巡检：要看的（items），和这一回没看的那几种（skipped，每个原因一条 checks_skipped）。notes 是说一声的话：不用管，
    不算要看的，也不在 --json 里。"""

    items: list[PatrolItem]
    skipped: list[PatrolItem]
    notes: list[str] = field(default_factory=list)

    def everything(self) -> list[PatrolItem]:
        """--json 打的：要看的在前，没看的跟在后面。"""
        return [*self.items, *self.skipped]


def _failed_packets(directory: str) -> list[str]:
    """一个失败目录里的失败包。说明文件不算，除非它本身就是被拒收的文件。"""
    names = {child.name for child in os.scandir(directory) if child.is_file()}
    return sorted(name for name in names if not name.endswith(".error.txt") or f"{name}.error.txt" in names)


def _failed_items(settings: Settings) -> list[PatrolItem]:
    """失败包按来源目录报。"""
    root = settings.failed_dir
    if not root.is_dir():
        return []
    items = []
    for entry in sorted(os.scandir(root), key=lambda item: item.name):
        if not entry.is_dir():
            continue
        count = len(_failed_packets(entry.path))
        if count == 0:
            continue
        if entry.name == UNKNOWN_DIR:
            message = f"failed/{UNKNOWN_DIR} 里有 {count} 个文件，有程序没按来源目录投"
            items.append(PatrolItem("failed_unknown", message, count=count))
        else:
            message = f"failed/{entry.name} 里有 {count} 个失败包"
            items.append(PatrolItem("failed_packets", message, source=entry.name, count=count))
    return items


def _failed_without_note(settings: Settings) -> list[PatrolItem]:
    """收件断在挪文件和写说明之间，失败包就没有说明。重投一次就知道原因了。"""
    root = settings.failed_dir
    if not root.is_dir():
        return []
    items = []
    for entry in sorted(os.scandir(root), key=lambda item: item.name):
        if not entry.is_dir():
            continue
        for name in _failed_packets(entry.path):
            if not os.path.exists(os.path.join(entry.path, error_file_name(name))):
                message = f"failed/{entry.name}/{name} 没有说明，收件上次中断了，重投一次就知道原因"
                source = None if entry.name == UNKNOWN_DIR else entry.name
                items.append(PatrolItem("failed_without_note", message, source=source))
    return items


def _inbox_items(library: Library, registry: Registry) -> list[PatrolItem]:
    """来源目录里不会被收的东西，以及没登记的目录。"""
    root = library.inbox
    if not root.is_dir():
        return []
    items = []
    for entry in sorted(os.scandir(root), key=lambda item: item.name):
        if entry.is_file(follow_symlinks=False):
            continue  # 根目录的文件下次收件就拒收了
        where = f"{root.name}/{entry.name}"
        if entry.is_symlink() or entry.is_junction():
            items.append(PatrolItem("inbox_stray", f"{where} 是链接，不会被收", library=library.name))
        elif entry.name not in registry.sources:
            items.append(PatrolItem("inbox_unknown_dir", f"{where} 不在登记表里", library=library.name))
        else:
            for child in sorted(os.scandir(entry.path), key=lambda item: item.name):
                if child.is_dir(follow_symlinks=False):
                    if child.name == TMP_DIR:
                        continue
                elif child.is_file(follow_symlinks=False) and child.name.lower().endswith(".md"):
                    continue  # 下次收件就收了
                items.append(
                    PatrolItem(
                        "inbox_stray",
                        f"{where}/ 里有不会被收的东西：{child.name}",
                        library=library.name,
                        source=entry.name,
                    )
                )
    return items


def _retract_items(settings: Settings, library: Library) -> list[PatrolItem]:
    """隔轮撤回（D482）：撤回单在队里 3 天以上的（等目标包的 retract_waiting，最近一回收件、写账被占着没撤成的 retract_busy，分开报）、
    没撤成挪进 _failed 的（retract_failed）、要撤的太多压在 _held 的（retract_held）。照队列的样子报，处理掉（放行、javmem retract
    --dismiss）就不报了，不能标。只报来源、单子名、原因，不抄原文。"""
    from javmem.application.governance import retract

    try:
        found = retract.patrol_items(library, settings.now())
    except OSError as error:
        return [
            PatrolItem(retract.PATROL_FAILED, f"撤回单的目录读不了（{type(error).__name__}）", library=library.name)
        ]
    return [
        PatrolItem(kind, message, library=library.name, source=source, ref=None) for kind, source, _, message in found
    ]


PENDING_KIND = "source_pending"


def _pending_items(settings: Settings, registry: Registry) -> list[PatrolItem]:
    """发现了没登记的流（新 Bot，D256 第 8 件）：小帮手记在 logs/sources-pending.json（转换配置里还没有规则的流）。来源登记表里
    没有的每条报一条，说怎么拟配置；登记了、小帮手却还在记的（转换规则还没有）也报（javmem.application.operations.newbot.pending_message）。
    是现在的样子：登记好了、小帮手不再记它就不报，不能标。只报编号、名字、数，不抄原文。"""
    try:
        entries = read_pending(settings.logs_dir)
    except PendingUnreadable as error:
        return [
            PatrolItem(PENDING_KIND, f"logs/{PENDING_FILE} 读不了（{error}），看不出有没有新 Bot：小帮手下一回会重记")
        ]
    items: list[PatrolItem] = []
    for entry in entries:
        stats = {key: value for key, value in entry.to_dict().items() if key != "stream"}
        items.append(
            PatrolItem(PENDING_KIND, pending_message(entry, registry), source=entry.stream, stats=stats or None)
        )
    return items


def _stuck_items(
    settings: Settings, library: Library, registry: Registry, conn: sqlite3.Connection
) -> list[PatrolItem]:
    """上一轮收件开始之前就在的文件，现在还在，说明它一直收不走（比如读不了、写库出错）。"""
    row = conn.execute("SELECT started_at FROM task_runs WHERE task = ?", (TASK_INTAKE,)).fetchone()
    started = parse_aware(row["started_at"]) if row is not None else None
    root = library.inbox
    if started is None or not root.is_dir():
        return []

    candidates: list[os.DirEntry] = []
    for entry in os.scandir(root):
        if entry.is_symlink() or entry.is_junction():
            continue
        if entry.is_file():
            candidates.append(entry)
        elif entry.is_dir() and not entry.name.startswith("."):
            registered = entry.name in registry.sources
            candidates.extend(
                child
                for child in os.scandir(entry.path)
                if child.is_file(follow_symlinks=False) and (not registered or child.name.lower().endswith(".md"))
            )

    data_dir = settings.require_data_dir()
    items = []
    for candidate in sorted(candidates, key=lambda item: item.path):
        if candidate.stat(follow_symlinks=False).st_mtime < epoch(started):
            relative = os.path.relpath(candidate.path, data_dir).replace(os.sep, "/")
            message = f"{relative} 上一轮收件之前就在了，还没收走，看收件的输出"
            items.append(PatrolItem("inbox_stuck", message, library=library.name))
    return items


def _stale_items(settings: Settings, library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    row = conn.execute("SELECT finished_at FROM task_runs WHERE task = ?", (TASK_INTAKE,)).fetchone()
    finished = parse_aware(row["finished_at"]) if row is not None else None
    if finished is None:
        return [PatrolItem("task_stale", "收件还没跑完过一次", library=library.name)]
    if settings.now() - finished > timedelta(hours=settings.stale_hours):
        message = f"收件太久没跑了，上一次是 {iso(finished)}"
        return [PatrolItem("task_stale", message, library=library.name)]
    return []


_FAILURE_TEXT = {  # 写账记在 extraction_note 里的种类（pipeline.write._not_redone），巡检说给人听的
    "length": "截断",
    "refusal": "拒答",
    "too_long": "太长（超过模型能收的）",
    "content_rejected": "内容被挡",
    "format_error": "格式错",
    "unredacted": "打码没打干净",
    "too_big": "窗口太大",
    "private": "按规矩不发（private）",
    "write_error": "写账出错",
}
_REDONE = {"unredacted", "too_big"}  # 每次都重看的：改好了照常抽就发，--retry-failed 管不着
_WRITE_ERROR = "write_error"  # 抽出来了、写账的时候出错（H3.23 A6）：重调模型没用，每次写账都再试
_RETRY = (
    "重投会被去重跳过：截断、拒答、格式错这类修好以后（提示词、模型设置）跑 javmem extract --retry-failed"
    "（它管这一整批，别的重调也没用的窗口也会重调一遍）"
)


def _failure_label(kind: str) -> str:
    if kind.startswith("recheck_"):
        inner = kind.removeprefix("recheck_")
        return "复核：" + (
            "事实那一段打码没打干净" if inner == "unredacted" else _FAILURE_TEXT.get(inner, "原因没记下")
        )
    return _FAILURE_TEXT.get(kind, "原因没记下的")


def extraction_message(packet_id: str, note: str | None) -> str:
    """抽取失败的包（写账标的 failed，排队修）：照 extraction_note 说是哪几种、各几段、怎么办。只有种类和段数。
    只在用得上的时候叫人加 --retry-failed（审阅第 4 条）。"""
    parts = []
    for piece in (note or "").split(";"):
        kind, _, count = piece.partition("=")
        if kind:
            parts.append((kind, int(count) if count.isdigit() else 1))
    if not parts:
        return f"{packet_id} 抽取失败，{_RETRY}"
    kinds = {kind for kind, _ in parts}
    rechecks = {kind.removeprefix("recheck_") for kind in kinds if kind.startswith("recheck_")}
    plain = {kind for kind in kinds if not kind.startswith("recheck_")}
    hints = []
    if plain - _REDONE - {"private", _WRITE_ERROR}:  # 截断、拒答这类，连同原因没记下的
        hints.append(_RETRY)
    if plain & _REDONE:
        hints.append(
            "打码没打干净、太大的每次都重看：改好打码模式表、拆小以后照常跑 javmem extract，不用 --retry-failed"
        )
    if rechecks - _REDONE:
        hints.append("复核截断、拒答这类修好以后跑 javmem extract --recheck --retry-failed-recheck")
    if rechecks & _REDONE:
        hints.append("复核那一段打码没打干净、太大的，改好以后照常跑 javmem extract --recheck")
    if _WRITE_ERROR in plain:
        hints.append(
            "写账出错的那几段抽出来的都在，不用重抽：别的窗口、别的包照写了，每次写账都再试；一直这样是程序的毛病，"
            "哪种错、在哪一行看那一轮的“要看”（logs/cycle-status.json）"
        )
    if "private" in plain:
        hints.append("按规矩不发的那几段不是出错：private 的内容不发给云上的模型，等有了本地模型再抽")
    said = "、".join(f"{_failure_label(kind)} {count} 段" for kind, count in parts)
    head = "没抽" if kinds == {"private"} else "没写完" if kinds == {_WRITE_ERROR} else "抽取失败"
    return f"{packet_id} {head}：{said}。{'；'.join(hints)}"


def _extraction_items(library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    rows = conn.execute(
        "SELECT packet_id, revision, extraction_note FROM packets WHERE state = 'current' AND extraction = 'failed'"
        " AND withdrawn_at IS NULL ORDER BY packet_id"
    )
    return [
        PatrolItem(
            "extraction_failed",
            extraction_message(row["packet_id"], row["extraction_note"]),
            library=library.name,
            packet_id=row["packet_id"],
            revision=row["revision"],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class Gap:
    """同一个来源的 daily 包时间段合起来的一个缺口：从 start（前面的包盖到这儿）到 end（下一个包从这儿起）。"""

    source: str
    start: str
    end: str
    start_epoch: int
    end_epoch: int

    @property
    def key(self) -> str:
        return gap_key(self.source, self.start, self.end)

    def touches(self, other: Gap) -> bool:
        """同一个来源、两段有重叠（只挨着一个点的不算）。"""
        return self.source == other.source and self.start_epoch < other.end_epoch and other.start_epoch < self.end_epoch


def daily_gaps(conn: sqlite3.Connection) -> list[Gap]:
    """同一个来源的 daily 包，时间段合起来的缺口，标没标过“看过了”的都在里面。

    按权限拆开的包时间段相同不算问题。撤回了的也算覆盖过，那段内容是收到过的。
    """
    rows = conn.execute(
        "SELECT source, covers_from, covers_to, covers_from_epoch, covers_to_epoch FROM packets"
        " WHERE kind = 'daily' AND state = 'current' ORDER BY source, covers_from_epoch, covers_to_epoch"
    ).fetchall()
    gaps = []
    source = None
    reached = reached_text = None
    for row_source, covers_from, covers_to, from_epoch, to_epoch in rows:
        if row_source != source:
            source = row_source
            reached, reached_text = to_epoch, covers_to
            continue
        if from_epoch > reached:
            gaps.append(Gap(source, reached_text, covers_from, reached, from_epoch))
        if to_epoch >= reached:
            reached, reached_text = to_epoch, covers_to
    return gaps


def _acked_gaps(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT key FROM patrol_acks WHERE kind = 'daily_gap'")}


def _gap_items(library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    """同一个来源的 daily 包，时间段合起来有缺口（标了“看过了”的不报）。"""
    acked = _acked_gaps(conn)
    items = []
    for gap in daily_gaps(conn):
        if gap.key in acked:
            continue
        message = f"{gap.source} 的 daily 包有缺口：{gap.start} 到 {gap.end}"
        ref = f"{library.name}/G{hashlib.sha256(gap.key.encode('utf-8')).hexdigest()[:10]}"
        items.append(PatrolItem("daily_gap", message, library=library.name, source=gap.source, ref=ref))
    return items


def gap_key(source: str, start: str, end: str) -> str:
    """一个缺口的指纹：来源和起止。缺口变了（补进来一部分）就是另一条，重新报。"""
    return f"{source}|{start}|{end}"


@dataclass
class AckCarry:
    """带过去的“看过了”，数都照新账本带完以后的样子算（这一步再跑一回也一样）：照搬的缺口键、补记的缺口（撤回包盖着的那一段）、
    照搬的警告几条。换上以后缺口的变化：more 新账本报、旧账本里没报过这个键的；reshaped 旧的没看过的缺口并进了新账本里还在报的
    一段（边界变了，照报）；silenced 旧的没看过的缺口，新账本里没有跟它重叠的缺口（换上以后巡检真不报了）。警告报的多了、少了几条；
    warnings_gone 是换上以后不再报的是哪几条（种类、包号、第几版、第几行，不带细节；复核 m56b 低E：只记数的话换以前没人知道是哪几条）；
    这四样在新账本里还在报、只是细节的写法变了的不算不报了（m57 低8），所以可能比 warnings_less 少。"""

    gaps: int = 0
    covered: int = 0
    warnings: int = 0
    more: list[Gap] = field(default_factory=list)
    reshaped: list[Gap] = field(default_factory=list)
    silenced: list[Gap] = field(default_factory=list)
    warnings_more: int = 0
    warnings_less: int = 0
    warnings_gone: list[tuple[str, str, int, int]] = field(default_factory=list)


WARNING_IDENTITY = ("kind", "packet_id", "revision", "line", "detail")  # patrol_warnings 的 UNIQUE：同一条警告


def _known_spans(conn: sqlite3.Connection, acked: set[str]) -> dict[str, list[tuple[int, int]]]:
    """一本账每个来源“收到过或者看过了”的时间段，合并成不重叠的几段：现行的 daily 包盖着的（撤回了的也算，和 daily_gaps 一样），
    加上标过看过了的缺口。端点相接的连成一段。"""
    spans: dict[str, list[tuple[int, int]]] = {}
    for source, start, end in conn.execute(
        "SELECT source, covers_from_epoch, covers_to_epoch FROM packets WHERE kind = 'daily' AND state = 'current'"
    ):
        spans.setdefault(source, []).append((start, end))
    for gap in daily_gaps(conn):
        if gap.key in acked:
            spans.setdefault(gap.source, []).append((gap.start_epoch, gap.end_epoch))
    merged: dict[str, list[tuple[int, int]]] = {}
    for source, items in spans.items():
        joined: list[tuple[int, int]] = []
        for start, end in sorted(items):
            if joined and start <= joined[-1][1]:
                joined[-1] = (joined[-1][0], max(joined[-1][1], end))
            else:
                joined.append((start, end))
        merged[source] = joined
    return merged


def _explained(gap: Gap, known: Mapping[str, list[tuple[int, int]]]) -> bool:
    """新账本的这段缺口，旧账本里整段都是收到过（有包盖着，撤回了的也算）或者看过了的。"""
    return any(start <= gap.start_epoch and gap.end_epoch <= end for start, end in known.get(gap.source, ()))


def hidden_kinds(settings: Settings) -> frozenset[str]:
    """账上记着、巡检先不报的警告种类：新种类，心跳（javmem-check.js）、谷歌表那个程序、loop 都认得了以后再开（4b，D464）。"""
    return frozenset() if settings.patrol.recounted else frozenset({repeats.RECOUNTED})


def _shown_warnings(
    conn: sqlite3.Connection, hidden: Collection[str] = ()
) -> set[tuple[str, str | None, int | None, int | None, str]]:
    """巡检会报的警告（没处理、没标看过了的，先不报的种类除外），照那五样认是哪一条。"""
    columns = ", ".join(WARNING_IDENTITY)
    return {
        (row[0], row[1], row[2], row[3], row[4])
        for row in conn.execute(
            f"SELECT {columns} FROM patrol_warnings WHERE resolved_at IS NULL AND acknowledged_at IS NULL"
        )
        if row[0] not in hidden
    }


def carry_acks(old: sqlite3.Connection, new: sqlite3.Connection, now: str, hidden: Collection[str] = ()) -> AckCarry:
    """整本重建（javmem rebuild）另起一本账：把旧账本（快照里那一本，只读）标过的“看过了”带进新账本，换上以后巡检报的和换以前
    一样（12-10，第五任主会话转主人的卡；复核 m56 的中1、低5、低6、低7 又改过）。new 是整本重建刚建的那一本（带以前一条“看过了”
    都没有），要在调用方开的事务里；再来一回不多记，回的数也一样。

    - 补记、照搬缺口的键，都先正面核（低5）：新账本的这段缺口，旧账本里整段不是有包盖着（撤回了的也算：旧账本里撤回过的 daily
      包还登记着、算覆盖过，整本重建不收它，那一段在新账本里就成了缺口）、就是标过看过了，才算看过了。所以归档里的孤儿（旧账本
      没登记）收进新账本以后旁边的缺口照报；照键对得上、里面却夹着没看过的缺口的也照报（旧键整段标过，后来晚到一包把它切成两段
      没标的，这一包又撤回了：中1 的第三种）。
    - 巡检现算的提醒（patrol_acks，现在只有 daily 缺口）：照键原样搬，连当初标的时刻；新账本里有这个键的缺口、却核不过的不搬。
    - 标过的警告：种类、包号、第几版、第几行、细节都对上的照标（同一个包同一种警告有好几条的，不会多标），连当初标的时刻。
    - 换上以后缺口的变化分开回（中1）：旧的没看过的缺口并进了新账本里还在报的一段（边界变了）的照报，回在 reshaped；新账本里没有
      跟它重叠的缺口、换上以后巡检真不报了的（这个来源第一个或最后一个 daily 包撤回过，挨着它），回在 silenced，带来源和起止。
    """
    old_acked = _acked_gaps(old)
    known = _known_spans(old, old_acked)
    new_gaps = daily_gaps(new)
    by_key = {gap.key: gap for gap in new_gaps}
    for kind, key, at in old.execute(
        "SELECT kind, key, acknowledged_at FROM patrol_acks ORDER BY kind, key"
    ).fetchall():
        if kind == "daily_gap" and key in by_key and not _explained(by_key[key], known):
            continue
        new.execute("INSERT OR IGNORE INTO patrol_acks (kind, key, acknowledged_at) VALUES (?, ?, ?)", (kind, key, at))
    new_acked = _acked_gaps(new)
    for gap in new_gaps:
        if gap.key not in new_acked and _explained(gap, known):
            new.execute(
                "INSERT OR IGNORE INTO patrol_acks (kind, key, acknowledged_at) VALUES ('daily_gap', ?, ?)",
                (gap.key, now),
            )
    columns = ", ".join(WARNING_IDENTITY)
    match = " AND ".join(f"{column} = ?" for column in WARNING_IDENTITY)
    for *identity, at in old.execute(
        f"SELECT {columns}, acknowledged_at FROM patrol_warnings WHERE acknowledged_at IS NOT NULL"
    ).fetchall():
        new.execute(
            f"UPDATE patrol_warnings SET acknowledged_at = ? WHERE {match} AND acknowledged_at IS NULL", (at, *identity)
        )
    carried = AckCarry()
    old_keys = {(kind, key) for kind, key in old.execute("SELECT kind, key FROM patrol_acks WHERE kind = 'daily_gap'")}
    new_keys = {(kind, key) for kind, key in new.execute("SELECT kind, key FROM patrol_acks WHERE kind = 'daily_gap'")}
    carried.gaps = len(new_keys & old_keys)
    carried.covered = len([key for kind, key in new_keys - old_keys if kind == "daily_gap"])
    carried.warnings = new.execute("SELECT count(*) FROM patrol_warnings WHERE acknowledged_at IS NOT NULL").fetchone()[
        0
    ]
    unseen = [gap for gap in daily_gaps(old) if gap.key not in old_acked]
    new_acked = _acked_gaps(new)
    shown = [gap for gap in new_gaps if gap.key not in new_acked]
    shown_keys, unseen_keys = {gap.key for gap in shown}, {gap.key for gap in unseen}
    carried.more = [gap for gap in shown if gap.key not in unseen_keys]
    for gap in unseen:
        if gap.key not in shown_keys:
            (carried.reshaped if any(gap.touches(other) for other in shown) else carried.silenced).append(gap)
    old_warnings, new_warnings = _shown_warnings(old, hidden), _shown_warnings(new, hidden)
    carried.warnings_more, carried.warnings_less = len(new_warnings - old_warnings), len(old_warnings - new_warnings)
    still = {warning[:4] for warning in new_warnings}  # 换了代码，细节的写法变了、照样报的：不列成不再报
    carried.warnings_gone = sorted(
        (str(kind), str(packet_id or ""), int(revision or 0), int(line or 0))
        for kind, packet_id, revision, line, _ in old_warnings - new_warnings
        if (kind, packet_id, revision, line) not in still
    )
    return carried


def _warning_items(library: Library, conn: sqlite3.Connection, hidden: Collection[str] = ()) -> list[PatrolItem]:
    rows = conn.execute(
        "SELECT warning_id, kind, packet_id, revision, line, detail, seen_count FROM patrol_warnings"
        " WHERE resolved_at IS NULL AND acknowledged_at IS NULL ORDER BY packet_id, revision, line, kind"
    )
    items = []
    for row in rows:
        if row["kind"] in hidden:
            continue
        text = _WARNING_TEXT.get(row["kind"], row["kind"])
        where = row["packet_id"] or "（没有包号）"
        message = f"{where}：{text}"
        if row["line"]:
            message += f"，第 {row['line']} 行"
        if row["detail"]:
            message += f"，{row['detail']}"
        items.append(
            PatrolItem(
                row["kind"],
                message,
                library=library.name,
                packet_id=row["packet_id"] or None,
                revision=row["revision"] or None,
                line=row["line"] or None,
                count=row["seen_count"] if row["seen_count"] > 1 else None,
                ref=f"{library.name}/W{row['warning_id']}",
            )
        )
    return items


def _repeat_notes(settings: Settings, library: Library, conn: sqlite3.Connection) -> list[str]:
    """最近 stale_hours 收件时挡下的：撤回过的话，Bot 又原样说了一遍（D343）。只说一声；主人点名撤回过的另有一条要看的
    （withdrawn_repeat，_WARNING_TEXT）。"""
    start, end = _window(settings)
    blocked = [
        row[1]
        for row in conn.execute(
            "SELECT a.created_at, a.packet_id FROM audit_log AS a JOIN withdrawn_packets AS w ON w.packet_id = json_extract(a.basis, '$[0]')"
            " WHERE a.check_kind = ? AND a.trusted = ? AND a.item_kind = 'sentence'",
            (repeats.REPEATED, repeats.BLOCKED),
        )
        if (moment := parse_aware(row[0])) is not None and start <= moment <= end
    ]
    if not blocked:
        return []
    return [
        f"[{library.name}] 最近 {settings.stale_hours:g} 小时挡住了 Bot 又原样说的撤回过的话 {len(blocked)} 句（{len(set(blocked))} 个包），"
        "没进记忆，不用管；是哪几句看 javmem audit --packet 包号"
    ]


def _archive_items(settings: Settings, library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    """对账归档和包登记：账上有的文件要在，归档里的文件账上要有。"""
    data_dir = settings.require_data_dir()
    items = []
    known = set()
    for row in conn.execute("SELECT packet_id, revision, archive_path, state, purged_at FROM packets"):
        known.add(row["archive_path"])
        if row["purged_at"] is not None:
            continue  # 彻底删除了的，归档本来就没了
        if row["state"] != "registered" and not (data_dir / row["archive_path"]).exists():
            items.append(
                PatrolItem(
                    "archive_missing",
                    f"{row['packet_id']} 第 {row['revision']} 版在账上，归档里没有",
                    library=library.name,
                    packet_id=row["packet_id"],
                    revision=row["revision"],
                )
            )
    stuck = conn.execute("SELECT packet_id, revision FROM packets WHERE state = 'registered' ORDER BY packet_id")
    for row in stuck:
        items.append(
            PatrolItem(
                "registration_stuck",
                f"{row['packet_id']} 登记了还没做完，下次收件会接着做",
                library=library.name,
                packet_id=row["packet_id"],
                revision=row["revision"],
            )
        )
    if library.archive.is_dir():
        skipped = library.archive / "skipped"
        for directory, subdirs, files in os.walk(library.archive):
            if directory == str(skipped):
                subdirs[:] = []
                continue
            for name in sorted(files):
                relative = os.path.relpath(os.path.join(directory, name), data_dir).replace(os.sep, "/")
                if name.lower().endswith(".md") and relative not in known and ".conflict" not in name:
                    items.append(PatrolItem("archive_orphan", f"{relative} 在归档里，账上没有", library=library.name))
    return items


def settled_items(settings: Settings, registry: Registry | None) -> list[PatrolItem]:
    """这些只在没有收件在跑时才算数：收到一半时，账上和目录本来就对不上。"""
    items = _failed_without_note(settings)
    for library in settings.libraries():
        if not library.db_path.exists():
            continue
        conn = open_ledger(library)
        try:
            items.extend(_archive_items(settings, library, conn))
            if registry is not None:
                items.extend(_stuck_items(settings, library, registry, conn))
        finally:
            conn.close()
    return items


class AckError(Exception):
    """要标的提醒不在了，或者不能标。什么都没动。"""


def acknowledge(settings: Settings, refs: Sequence[str] = (), kinds: Sequence[str] = ()) -> list[str]:
    """标“看过了”：refs 是巡检给的编号（库/W…、库/G…、watch/…），kinds 是把这一种现在的都标上。返回标了的编号。
    盯着的文件（watch/…）照巡检报的那一刻的样子记进 logs/watch-baseline.json（H3.5 丁）。

    编号对不上现在的提醒（已经没了、写错了），一个都不标，抛 AckError。
    """
    current = [item for item in run_patrol(settings) if item.ref is not None]
    by_ref = {item.ref: item for item in current}
    unknown = [ref for ref in refs if ref not in by_ref]
    if unknown:
        raise AckError(f"巡检里没有这些能标的提醒：{'、'.join(unknown)}")
    chosen = {ref: by_ref[ref] for ref in refs}
    for item in current:
        if item.kind in kinds:
            chosen[str(item.ref)] = item
    now = iso(settings.now())
    for library in settings.libraries():
        mine = [item for item in chosen.values() if item.library == library.name]
        if not mine:
            continue
        conn = open_ledger(library)
        try:
            with transaction(conn):
                for item in mine:
                    _, _, tail = str(item.ref).partition("/")
                    if (
                        tail[:1] == "O" and tail[1:2] in OUTWARD_ACKS and tail[2:].isdigit()
                    ):  # 明说才放（复审 5-3、第 9 条）
                        kind, key = OUTWARD_ACKS[tail[1:2]]
                        conn.execute(
                            "INSERT OR IGNORE INTO patrol_acks (kind, key, acknowledged_at) VALUES (?, ?, ?)",
                            (kind, key.format(tail[2:]), now),
                        )
                    elif tail.startswith("W"):
                        conn.execute(
                            "UPDATE patrol_warnings SET acknowledged_at = ? WHERE warning_id = ? AND acknowledged_at IS NULL",
                            (now, int(tail[1:])),
                        )
                    else:  # daily 包的缺口：指纹从这一条现算
                        start, _, end = item.message.partition("：")[2].partition(" 到 ")
                        conn.execute(
                            "INSERT OR IGNORE INTO patrol_acks (kind, key, acknowledged_at) VALUES ('daily_gap', ?, ?)",
                            (gap_key(str(item.source), start, end), now),
                        )
        finally:
            conn.close()
    watched = [item for item in chosen.values() if item.kind == WATCH_KIND]
    if watched:
        _record_watch_baseline(settings, watched)
    return sorted(chosen)


def _lexicon_items(library: Library, conn: sqlite3.Connection, fingerprint: str | None) -> list[PatrolItem]:
    """别名表改了（人写的那份，或者合并记录多了一条没当场生效的），这本账还是按旧的写的：要整本重建才全都生效（J3.6）。"""
    used = ledger_lexicon(conn)
    if fingerprint is None or used is None or used == fingerprint[:16]:
        return []
    return [
        PatrolItem(
            "lexicon_changed",
            "别名表改了，这本账还是按旧的写的：新写的照新的对，以前写的要整本重建才改（合并工具当场合的不算）",
            library=library.name,
        )
    ]


# ---------- 越攒越多、攒多了写账会慢的（巡检加快慢检查，11-16）----------
# 现在都不慢，可会越攒越多（收件变慢报告第 4 节）：到了数就提醒，再修。数在 config.PatrolLimits。

# 事实最多的几组：只读 facts_by_group（只有组的编号），不回表——事实表每一行带着事实文字，回表就是把它整张读一遍。
# 写死 INDEXED BY：跑过 ANALYZE 也不会换成整张扫。撤回了的也算在里面（判新旧不看它们，可要分清得回表）
LARGE_GROUPS_SQL = (
    "SELECT group_key, count(*) AS facts FROM facts INDEXED BY facts_by_group WHERE group_key IS NOT NULL"
    " GROUP BY group_key HAVING count(*) > ?"
)


def _review_items(library: Library, conn: sqlite3.Connection, limits: PatrolLimits) -> list[PatrolItem]:
    """待确认太多：写账时每个实体、每条事实都要把待确认看一遍（有没有没处理的歧义、处理过没有），处理过的也在表里、也要看。"""
    total = conn.execute("SELECT count(*) FROM review_queue").fetchone()[0]
    if total <= limits.review_items:
        return []
    waiting = conn.execute("SELECT count(*) FROM review_queue WHERE decided_at IS NULL").fetchone()[0]
    message = (
        f"待确认一共 {total:,} 条（没处理的 {waiting:,}，处理过的 {total - waiting:,}），超过 {limits.review_items:,} 条："
        "写账时每个实体、每条事实都要把待确认看一遍，多了写账会慢"
    )
    stats = {"total": total, "open": waiting, "decided": total - waiting, "limit": limits.review_items}
    return [PatrolItem("review_queue_large", message, library=library.name, stats=stats)]


def _group_items(library: Library, conn: sqlite3.Connection, limits: PatrolLimits) -> list[PatrolItem]:
    """一组太长：每往一组写进一条都要把整组重算一遍。只报组的主体（实体编号）和条数：属性可能就是原文里的字，不报。"""
    over = conn.execute(LARGE_GROUPS_SQL, (limits.group_facts,)).fetchall()
    if not over:
        return []
    largest = min(over, key=lambda row: (-row["facts"], row["group_key"]))
    row = conn.execute(
        "SELECT subject_entity_id FROM facts INDEXED BY facts_by_group WHERE group_key = ? LIMIT 1",
        (largest["group_key"],),
    ).fetchone()
    subject = row["subject_entity_id"] if row is not None else None
    message = (
        f"最大的一组有 {largest['facts']:,} 条事实（{f'主体 {subject}' if subject else '没有主体'}），"
        f"超过 {limits.group_facts:,} 条的有 {len(over)} 组："
        "每往一组写进一条都要把整组重算一遍，组越大写账越慢"
    )
    stats = {
        "facts": largest["facts"],
        "subject_entity_id": subject,
        "groups_over": len(over),
        "limit": limits.group_facts,
    }
    return [PatrolItem("group_large", message, library=library.name, stats=stats)]


def _entity_items(library: Library, conn: sqlite3.Connection, limits: PatrolLimits) -> list[PatrolItem]:
    """人和事太多：几万个实体、别名时写账的快慢还没量过（收件变慢报告第 4 节第 6 条）。"""
    entities = conn.execute("SELECT count(*) FROM entities").fetchone()[0]
    aliases = conn.execute("SELECT count(*) FROM aliases").fetchone()[0]
    which = [name for name, count in (("实体", entities), ("别名", aliases)) if count > limits.entities]
    if not which:
        return []
    message = (
        f"实体 {entities:,} 个、别名 {aliases:,} 个，{'和'.join(which)}超过 {limits.entities:,} 个："
        "这么多的时候写账的快慢还没量过，量一下"
    )
    stats = {"entities": entities, "aliases": aliases, "limit": limits.entities}
    return [PatrolItem("entities_many", message, library=library.name, stats=stats)]


def _ledger_bytes(db_path: Path) -> int:
    """账本连同 -wal 一共多大：写到一半、还没并回账本的都在 -wal 里。"""
    total = 0
    for path in (db_path, db_path.with_name(db_path.name + "-wal")):
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            pass
    return total


def size_text(size: float) -> str:
    """格式化巡检报告中的文件大小。"""
    for unit in ("B", "KB", "MB", "GB"):
        if size < BYTES_PER_KIB:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _disk_items(library: Library, limits: PatrolLimits) -> list[PatrolItem]:
    """账本太大、磁盘快满：备份、升级、整本重建都要再放一份账本。"""
    size = _ledger_bytes(library.db_path)
    free = shutil.disk_usage(library.db_path.parent).free
    if free >= limits.disk_ratio * size:
        return []
    message = (
        f"账本 {size_text(size)}（连同 -wal），所在的磁盘只剩 {size_text(free)}，不到账本的 {limits.disk_ratio:g} 倍："
        "备份、升级、整本重建都要再放一份"
    )
    stats: dict[str, object] = {"ledger_bytes": size, "free_bytes": free, "limit": limits.disk_ratio}
    return [PatrolItem("disk_low", message, library=library.name, stats=stats)]


def _per_window(row: sqlite3.Row) -> float:
    """一次写账按窗口算的秒数，扣掉等向量服务的。"""
    return max(row["seconds"] - row["embedding_seconds"], 0.0) / row["windows"]


def _about_as_many(windows: int, other: int) -> bool:
    """窗口数差不多：other 不少于 windows 乘 2/3，也不多于 windows 乘 1.5（反过来也一样）。"""
    return 3 * other >= 2 * windows and 2 * other <= 3 * windows


def _write_speed_items(library: Library, conn: sqlite3.Connection, limits: PatrolLimits) -> list[PatrolItem]:
    """写账变慢（比法是 11-16 定的）：最近一次按窗口算，和前面窗口数差不多（2/3 到 1.5 倍）的那几次比，次数最多是
    limits.write_runs；是它们中间数的 limits.write_ratio 倍或更多就报，连同最近一次凑不够 limits.write_min_runs 次不报。

    - 按窗口算：一个包几个窗口不一样；留着排队的包，写了的窗口照样算；整包没窗口的包不写窗口，不算。
    - 只和窗口数差不多的比：每次写账都有一块和窗口数无关的固定活（补向量两遍、出汇总，跟着账本涨），窗口数差得多的
      两次，固定那块摊到每个窗口上不一样多。
    - 只看写了窗口、没停下的：向量服务调不通、停下了的，最后那一遍补向量没做，用的时间偏少。
    """
    cursor = conn.execute(
        "SELECT started_at, seconds, embedding_seconds, windows FROM write_runs WHERE stopped = 0 AND windows > 0"
        " ORDER BY run_id DESC"
    )
    try:
        latest = cursor.fetchone()
        if latest is None:
            return []
        before: list[float] = []
        for row in cursor:  # 从最近往前一行一行找，凑够了就停，不读整张表
            if len(before) >= limits.write_runs:
                break
            if _about_as_many(latest["windows"], row["windows"]):
                before.append(_per_window(row))
    finally:
        cursor.close()
    if 1 + len(before) < limits.write_min_runs or not before:  # not before：代码里直接造的怪数（比前 0 次）
        return []
    now, middle = _per_window(latest), statistics.median(before)
    if middle <= 0 or now < limits.write_ratio * middle:
        return []
    message = (
        f"写账变慢了：最近一次（{latest['started_at']}，{latest['windows']} 个窗口）每个窗口 {now:.2f} 秒，"
        f"是前 {len(before)} 次窗口数差不多的写账中间数 {middle:.2f} 秒的 {now / middle:.1f} 倍（等向量服务的时间不算）"
    )
    stats = {
        "started_at": latest["started_at"],
        "windows": latest["windows"],
        "seconds_per_window": round(now, 3),
        "median_seconds_per_window": round(middle, 3),
        "runs_compared": len(before),
        "ratio": round(now / middle, 2),
        "limit": limits.write_ratio,
    }
    return [PatrolItem("write_slower", message, library=library.name, stats=stats)]


GRAPH_WITHDRAWN_HOURS = 1.0  # 撤回、换版本以后欠着的（主图里还留着撤回了的东西）过多久就报


def _graph_items(settings: Settings, library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    """主图欠着太久（J5.4，J5.1 第〇节第 2 题）：这本账接上了图（javmem graph init），欠着没同步的分两种报。只读账本
    （graph_state、graph_dirty、graph_items 和账本里的几张表），不连图；没接上图的账本不提醒。是现在的样子，同步了就不报了，
    不能标。
    - graph_withdrawn：撤回、换版本以后欠着的（主图里还留着撤回了的东西，javmem.infrastructure.graph.dirty.WITHDRAWN_CONDITION），最早
      那一条过了 1 小时就报，叫人跑 javmem graph sync（主会话 11-18 照 J5.6 的建议定的）。这一阵 memory_search 也不查主图。
    - graph_behind：别的欠着的，最早那一条超过 stale_hours（和“太久没收包”同一个数）才报：图落后了，从主图答的会是旧的。"""
    try:
        state = conn.execute("SELECT enabled FROM graph_state WHERE id = 1").fetchone()
        if state is None or not state[0]:
            return []
        groups = conn.execute(
            f"SELECT CASE WHEN {WITHDRAWN_CONDITION} THEN 1 ELSE 0 END AS withdrawn, count(*), min(d.since)"
            " FROM graph_dirty AS d GROUP BY withdrawn"
        ).fetchall()
    except sqlite3.OperationalError:
        return []  # 账本还没有这几张表（还没升到第 26 版）
    items: list[PatrolItem] = []
    for withdrawn, count, oldest in sorted(groups, key=lambda row: -row[0]):
        since = parse_aware(oldest) if count else None
        if since is None:
            continue
        hours = (settings.now() - since).total_seconds() / 3600
        if withdrawn:
            if hours <= GRAPH_WITHDRAWN_HOURS:
                continue
            message = (
                f"撤回了的还在主图里：撤回、换版本以后有 {count} 条没同步，最早的是 {int(hours)} 小时前，"
                f"跑 javmem graph sync --library {library.name}"
            )
            items.append(PatrolItem("graph_withdrawn", message, library=library.name, count=int(count)))
        elif hours > settings.stale_hours:
            message = (
                f"主图欠着 {count} 条没同步，最早的是 {int(hours)} 小时前，看 javmem graph status --library {library.name}"
                "（图落后了，从主图答的会是旧的）"
            )
            items.append(PatrolItem("graph_behind", message, library=library.name, count=int(count)))
    return items


BACKUP_STATUS_FILE = "backup-status.json"  # 数据目录 logs/ 下，javmem backup 每一次记一笔（U2 丙）
_BACKUP_ERRORS = {
    "busy": "拿不到锁（收件、写账、抽取有一个一直在跑，或者另一个备份在用这个暂存目录）",
    "integrity": "有库完整性检查没过",
    "link": "数据目录里有链接、联接（没跟进去，没备）",
    "config": "有配置文件找不到",
    "export": "撤回清单、主人的决定导不出来",
    "push_failed": "推异地没成功",
    "error": "跑到一半出错",
}


def _backup_items(settings: Settings) -> list[PatrolItem]:
    """备份太久没成功（U2 丙，做法第 4 节第 7 条）：javmem backup 每一次在 logs/backup-status.json 记一笔。备份过的数据目录，
    上一次成功超过 stale_hours（和“太久没收包”同一个数，默认 26 小时）就报，说上一次没成功是为什么（只有种类）；推过异地的，
    上一次推成超过 stale_hours 也报（后来的备份都只暂存、没推：多半是按时跑的那一行漏了 --push）。没备份过的（没有这个文件）
    不报：测试、开发用的数据目录不用备。是现在的样子，备好了就不报，不能标。"""
    path = settings.logs_dir / BACKUP_STATUS_FILE
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError):  # 套得太深的也算读不了（提速七审阅 低 4）
        status = None
    if not isinstance(status, dict):
        return [
            PatrolItem("backup_stale", f"logs/{BACKUP_STATUS_FILE} 读不了，看不出备份成没成：再跑一次 javmem backup")
        ]
    ok = parse_aware(status.get("last_ok_at"))
    limit = timedelta(hours=settings.stale_hours)
    if ok is not None and settings.now() - ok <= limit:
        pushed = parse_aware(status.get("last_pushed_at"))
        if pushed is None or settings.now() - pushed <= limit:
            return []
        hours = int((settings.now() - pushed).total_seconds() // 3600)
        message = (
            f"推异地 {hours} 小时没成功了，上一次推成是 {iso(pushed)}；后来的备份只暂存了，"
            "看按时跑的那一行带没带 --push"
        )
        stats = {"last_ok_at": status.get("last_ok_at"), "last_pushed_at": status.get("last_pushed_at")}
        return [PatrolItem("backup_stale", message, stats=stats)]
    if ok is None:
        message = "备份还没成功过一次"
    else:
        message = f"备份 {int((settings.now() - ok).total_seconds() // 3600)} 小时没成功了，上一次成功是 {iso(ok)}"
    attempt, error = parse_aware(status.get("last_attempt_at")), status.get("last_error")
    if attempt is not None and error:
        message += f"；最近一次（{iso(attempt)}）没成功：{_BACKUP_ERRORS.get(str(error), '原因没记下')}"
    stats = {
        "last_ok_at": status.get("last_ok_at"),
        "last_attempt_at": status.get("last_attempt_at"),
        "last_error": error,
    }
    return [PatrolItem("backup_stale", message + "，看 javmem backup 的输出", stats=stats)]


OFFSITE_STATUS_FILE = "offsite-status.json"  # 数据目录 logs/ 下，仓库外推异地的程序推第二份时每一回记一笔（12-08）
_OFFSITE_ERRORS = {
    "not_created": "那边的仓库还没建（第一次要白天手动建）",
    "copy_failed": "拷快照没成功（多半是连不上）",
    "timeout": "到了时限没拷完（网慢或者断了），下一回接着拷",
    "forget_failed": "删旧的没成功",
    "check_failed": "核对没过",
}


def _offsite_items(settings: Settings) -> list[PatrolItem]:
    """推异地的第二份太久没推成（12-08）：仓库外推异地的程序推第二份（比如云盘）时，每一回在 logs/offsite-status.json 记一笔
    （什么时候、推没推成、没成的种类）。上一次推成超过 stale_hours（和 backup_stale 同一个数）就报，说最近一次没成是为什么；
    从没推成过的也报。第一份照样算推成了（backup_stale 不因为第二份报）。没有这个文件不报：没推第二份。是现在的样子，不能标。"""
    path = settings.logs_dir / OFFSITE_STATUS_FILE
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError):  # 套得太深的也算读不了（提速七审阅 低 4）
        status = None
    if not isinstance(status, dict):
        return [PatrolItem("offsite_stale", f"logs/{OFFSITE_STATUS_FILE} 读不了，看不出第二份推没推成：看备份的输出")]
    name = str(status.get("name") or "第二份")
    ok = parse_aware(status.get("last_ok_at"))
    if ok is not None and settings.now() - ok <= timedelta(hours=settings.stale_hours):
        return []
    if ok is None:
        message = f"推异地的第二份（{name}）还没推成过一次"
    else:
        hours = int((settings.now() - ok).total_seconds() // 3600)
        message = f"推异地的第二份（{name}）{hours} 小时没推成了，上一次推成是 {iso(ok)}"
    attempt, error = parse_aware(status.get("last_attempt_at")), status.get("last_error")
    if attempt is not None and error:
        message += f"；最近一次（{iso(attempt)}）没成功：{_OFFSITE_ERRORS.get(str(error), '原因没记下')}"
    stats = {
        "last_ok_at": status.get("last_ok_at"),
        "last_attempt_at": status.get("last_attempt_at"),
        "last_error": error,
    }
    return [PatrolItem("offsite_stale", message + "，看备份的输出", stats=stats)]


QUERY_SERVICE_FILE = (
    "query-service.json"  # 数据目录 logs/ 下：常驻查询程序开着时每分钟记一笔还活着（javmem.application.query.service）
)
QUERY_SERVICE_FALLBACK_FILE = (
    "query-service-fallback.jsonl"  # 同上：ask.py、javmem-serve.py 没问上它、走了老路的，一回一行
)
# 走老路里“故意不问它”的：ask.py 看到 Grok 的标记还在、进程链断了（常驻程序只看进程链，问了会拒），这一问就不问它。一个 Bot 一直
# 这样就天天报、还不能标，所以不算进“走了几回老路”
QUERY_SERVICE_ON_PURPOSE = frozenset({"marker_only"})
QUERY_SERVICE_STALE_MINUTES = 15  # 这么久没记过还活着，就当连不上（它每分钟记一回）
SCHEDULE_UNREADABLE = "schedule_unreadable"  # 计划任务的记录在、却读不了、样子不对：query_service_down 这回没看
QUERY_SERVICE_ERROR = (
    "query_service_error"  # 看常驻查询程序的那一段出了想不到的错：query_service_down 这回没看，别的照查
)
QUERY_SERVICE_FALLBACKS = 3  # 开着的时候，最近 24 小时走老路的到这么多回才报（重起它那一下会有一两回）


def _query_service_items(settings: Settings) -> tuple[list[PatrolItem], list[PatrolItem]]:
    """常驻查询程序连不上（query_service_down，见模块开头）：回 (要看的, 这回没看的)。是现在的样子，不能标。"""
    logs = settings.logs_dir
    try:
        installed = json.loads((logs / "schedule" / "installed.json").read_text(encoding="utf-8"))
    except FileNotFoundError:  # 没装计划任务
        return [], []
    except (OSError, ValueError, RecursionError) as error:
        return [], [
            skipped_packets(
                SCHEDULE_UNREADABLE,
                ("query_service_down",),
                f"计划任务的记录 logs/schedule/installed.json 读不了（{type(error).__name__}），看不出装没装常驻查询程序",
            )
        ]
    tasks = installed.get("tasks") if isinstance(installed, dict) else None
    if not isinstance(tasks, list):
        return [], [
            skipped_packets(
                SCHEDULE_UNREADABLE,
                ("query_service_down",),
                "计划任务的记录 logs/schedule/installed.json 样子不对（没有 tasks 那一串），看不出装没装常驻查询程序",
            )
        ]
    if not any(isinstance(task, dict) and task.get("name") == "query-service" for task in tasks):
        return [], []
    now = settings.now()
    try:
        status = json.loads((logs / QUERY_SERVICE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # 读不了、写坏了、套得太深的（提速七审阅 低 4）：当没记过还活着
        status = None
    alive = parse_aware(status.get("alive_at")) if isinstance(status, dict) else None
    down = alive is None or now - alive > timedelta(minutes=QUERY_SERVICE_STALE_MINUTES)
    fallbacks: list[datetime] = []
    try:
        lines = (
            (logs / QUERY_SERVICE_FALLBACK_FILE).read_bytes().decode("utf-8", "replace").splitlines()
        )  # 写坏了的不让巡检整个抛错
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
            moment = parse_aware(row.get("time"))
        except (ValueError, AttributeError, RecursionError):  # 写坏了的、套得太深的一行（第二回专审零碎）跳过
            continue
        reason = row.get(
            "reason"
        )  # 写成列表、对象的拿去 frozenset 里找会抛 TypeError（提速七审阅 低 4）：不是故意的那一种，照算
        if (
            isinstance(reason, str) and reason in QUERY_SERVICE_ON_PURPOSE
        ):  # 故意不问它的（第二回专审零碎）：不是它的毛病，不算
            continue
        if moment is not None and timedelta(0) <= now - moment <= timedelta(hours=24):
            fallbacks.append(moment)
    if not down and len(fallbacks) < QUERY_SERVICE_FALLBACKS:
        return [], []
    if down:
        message = (
            "常驻查询程序没记过还活着"
            if alive is None
            else f"常驻查询程序 {int((now - alive).total_seconds() // 60)} 分钟没记过还活着（上次 {iso(alive)}）"
        )
        message += "：多半没开着。Bot 照旧走老路答得出来，只是慢；看 logs/query-service.log、计划任务 query-service"
    else:
        message = f"常驻查询程序开着，可最近 24 小时 Bot 有 {len(fallbacks)} 回没问上它、走了老路（最近一回 {iso(max(fallbacks))}）"
        message += "：看 logs/query-service.log"
    if down and fallbacks:
        message += f"；最近 24 小时走老路 {len(fallbacks)} 回"
    stats = {"alive_at": status.get("alive_at") if isinstance(status, dict) else None, "fallbacks_24h": len(fallbacks)}
    return [PatrolItem("query_service_down", message, stats=stats)], []


# ---------- 身份防冒充留下的痕（H3.5 丁，12-09）----------
# 都只读：logs/ 底下的问答日志（qalog.found_in_logs，加上这个进程配的那一本）、javmem 自己的被拒日志
# （logs/query-denied.log）和仓库外的小程序记的 logs/*-refused.jsonl、JAVMEM_WATCH_FILES 盯着的文件和它们的底数
# （logs/watch-baseline.json，只在 --ack 时写）。只报身份、错误码、次数、时刻、文件名和指纹，不抄问话、不抄文件内容。
# 前两种看最近 stale_hours（和“太久没收包”同一个数，默认 26 小时）：按时的巡检一天一回，哪一次都漏不掉。

SEE_ALL_KIND = "see_all_used"
REFUSED_KIND = "query_refused"
WATCH_KIND = "watched_file_changed"
WATCH_SETTING_KIND = "watch_files_unreadable"  # JAVMEM_WATCH_FILES 里有写错、没盯的段
REFUSED_SUFFIX = "-refused.jsonl"  # 仓库外的小程序拒了谁，记在 logs/ 底下这样的文件里：一行一条 JSON，带 time
WATCH_BASELINE_FILE = "watch-baseline.json"  # 数据目录 logs/ 下：盯着的文件记下的底数（--ack 写）
WATCH_FORMAT = "javmem-watch-baseline/1"
WATCH_REF = "watch/"  # 盯着的文件那几条的编号：watch/ 路径指纹头 10 位 - 报的那一版指纹头 8 位（不见了是 none）
_NAME_LIKE = re.compile(r"[A-Za-z0-9_.\-]{1,64}")  # 身份名、错误码的样子（只认 ASCII）；不像的记成“?”，混进来的字不抄
_SHA256 = re.compile(r"[0-9a-f]{64}")
_REFUSED_SHOWN = 6  # 被拒的提醒里最多列几组，全的在 --json 的 stats 里
_NOT_RECORDED = object()  # 底数里没有这个文件


def _window(settings: Settings) -> tuple[datetime, datetime]:
    """最近 stale_hours：巡检这一刻往前数。比这一刻晚的不算（恢复核对时钟拨回备份那一刻）。"""
    now = settings.now()
    return now - timedelta(hours=settings.stale_hours), now


def _json_rows(path: Path) -> Iterator[dict]:
    """一行一条 JSON 的日志，一行一行给：解析不了的、不是 {…} 的行跳过；不见了、读不了的当没有。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    row = json.loads(text)
                except (ValueError, RecursionError):  # 嵌套得很深的一行解析会抛 RecursionError：跳过，巡检照跑
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def _in_window(row: Mapping[str, object], start: datetime, end: datetime) -> datetime | None:
    moment = parse_aware(row.get("time"))
    return moment if moment is not None and start <= moment <= end else None


def _query_logs(settings: Settings) -> list[Path]:
    """这个数据目录里的问答日志：这个进程配的那一本，加上 logs/ 底下开头是问答日志样子的（Bot 的那本、管理查询的那本……）。"""
    data_dir = settings.require_data_dir()
    names = [settings.query_log] if settings.query_log is not None else []
    return [data_dir / name for name in dict.fromkeys([*names, *found_in_logs(data_dir)])]


def _see_all_names(settings: Settings) -> frozenset[str] | None:
    """看全部的身份（javmem.domain.governance.access.see_all_names：cc、supervisor，加身份配置里 partitions 或 sensitive 写 "*" 的；常驻查询程序、
    老路用的是同一个判断，第二回专审第 7 条）。读不了、样子不对的回 None。"""
    from javmem.domain.governance.access import see_all_names

    return see_all_names(settings)


def _see_all_items(settings: Settings) -> tuple[list[PatrolItem], list[PatrolItem]]:
    """看全部的身份最近被用了（see_all_used）：最近 stale_hours 里，问答日志里有看全部的身份查过（查到没查到、过没过都算），
    每个身份报一条：几次、最近一次。只数身份和时刻，问话不看。回 (要看的, 这回没看的)：身份配置读不了，认不出谁看全部，
    记一条 checks_skipped（access_unreadable）；窗口里谁都没查过的不读身份配置、也不提。是现在的样子，过了窗口就不报，
    不能标。直接起 javmem、没配问答日志查的，这里看不到。"""
    start, end = _window(settings)
    seen: dict[str, tuple[int, datetime]] = {}
    for path in _query_logs(settings):
        for row in _json_rows(path):
            caller, moment = row.get("caller"), _in_window(row, start, end)
            if not isinstance(caller, str) or moment is None:
                continue
            count, last = seen.get(caller, (0, moment))
            seen[caller] = (count + 1, max(last, moment))
    if not seen:
        return [], []
    names = _see_all_names(settings)
    if names is None:
        return [], [
            skipped_packets(
                "access_unreadable", (SEE_ALL_KIND,), "身份配置读不了，认不出哪个身份看全部，看全部的身份用没用这回没看"
            )
        ]
    items = []
    for caller in sorted(set(seen) & names):
        count, last = seen[caller]
        message = (
            f"看全部的身份 {caller} 最近 {settings.stale_hours:g} 小时查了 {count} 次，最近一次 {iso(last)}："
            "是你自己查的（或者你让查的）就不用管，不是就要查是谁在用"
        )
        stats = {"caller": caller, "count": count, "last_at": iso(last), "hours": settings.stale_hours}
        items.append(PatrolItem(SEE_ALL_KIND, message, stats=stats))
    return items, []


def _refusal_logs(settings: Settings) -> list[Path]:
    """javmem 自己的被拒日志，加上 logs/ 底下仓库外的小程序记的 *-refused.jsonl（不跟链接）。"""
    logs = settings.logs_dir
    found = [logs / DENIED_LOG]
    try:
        found += sorted(
            path
            for path in logs.iterdir()
            if path.name.endswith(REFUSED_SUFFIX) and not path.is_symlink() and path.is_file()
        )
    except OSError:
        pass
    return found


def _name_like(value: object) -> str:
    return value if isinstance(value, str) and _NAME_LIKE.fullmatch(value) else "?"


def _refused_items(settings: Settings) -> list[PatrolItem]:
    """查询被拒（query_refused）：最近 stale_hours 里，javmem 自己的被拒日志（logs/query-denied.log：身份不认得、没权限）
    和仓库外的小程序记在 logs/*-refused.jsonl 里的（比如给云上 Bot 用的小程序认出身份对不上），合起来报一条：一共几次，
    谁（caller，没有就 identity）、为什么（code，没有就 reason）、记在哪一本，各几次。不像身份名、错误码的记成“?”，
    别的栏不看。故意试的（冒烟）也会进来：是你们在试就不用管。是现在的样子，过了窗口就不报，不能标。"""
    start, end = _window(settings)
    groups: Counter[tuple[str, str, str]] = Counter()
    for path in _refusal_logs(settings):
        for row in _json_rows(path):
            if _in_window(row, start, end) is None:
                continue
            who = _name_like(row.get("caller") or row.get("identity"))
            why = _name_like(row.get("code") or row.get("reason"))
            groups[(who, why, path.name)] += 1
    if not groups:
        return []
    total = sum(groups.values())
    ranked = sorted(groups.items(), key=lambda pair: (-pair[1], pair[0]))
    shown = "；".join(f"{who}（{why}）{count} 次" for (who, why, _), count in ranked[:_REFUSED_SHOWN])
    more = f"；还有 {len(ranked) - _REFUSED_SHOWN} 组见 --json" if len(ranked) > _REFUSED_SHOWN else ""
    message = (
        f"最近 {settings.stale_hours:g} 小时有 {total} 次查询被拒：{shown}{more}。"
        "是你们在试就不用管，不是就说明有 Bot 在用不该用的身份"
    )
    stats = {
        "total": total,
        "hours": settings.stale_hours,
        "by": [{"who": who, "why": why, "log": log, "count": count} for (who, why, log), count in ranked],
    }
    return [PatrolItem(REFUSED_KIND, message, stats=stats)]


OUTWARD_WEAK = "outward_weak"  # 明说才放（D387 ①）：在 Grok 上确认放出的（认主人不靠员工编号，D415 ④ 每条都报）
OUTWARD_HELD = "outward_held"  # 带敏感、等主人再确认的
OUTWARD_STRANGER = "outward_stranger"  # 不是主人、也不是放出名单上的管理人，说了「确认放出」「确认撤回」
OUTWARD_STUCK = "outward_stuck"  # 放、撤卡在中间一个小时以上（下一回 javmem outward --scan 接着做）
OUTWARD_CONFIG = "outward_config"  # 设了放出名单（JAVMEM_OUTWARD_FILE），却读不了、写坏了：明说才放整段停着（复审 5-3）
# 能标看过了的：编号的字母 → (种类, 记在 patrol_acks 的键)。库/OH编号 等再确认；库/OS编号 卡在放的那一步、库/OU编号 卡在撤的那一步
# （键带上卡在哪一步：标过卡在放的，后来卡在撤还照报；v0.12.1 复审第 9 条）
OUTWARD_ACKS = {"H": (OUTWARD_HELD, "{0}"), "S": (OUTWARD_STUCK, "{0}:release"), "U": (OUTWARD_STUCK, "{0}:undo")}
_PLAN_FIELDS = (
    "topics",
    "names",
    "inner",
    "source",
    "owner_sources",
    "managers",
    "manager_sources",
    "anywhere_sources",
    "weak_sources",
    "notify_dir",
    "max_age_days",
    "held_days",
)


def _outward_acked(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """明说才放的提醒标过看过了的：种类 → 键（等再确认的是编号，卡住的是“编号:卡在哪一步”）。"""
    found: dict[str, set[str]] = {OUTWARD_HELD: set(), OUTWARD_STUCK: set()}
    for kind, key in conn.execute(
        "SELECT kind, key FROM patrol_acks WHERE kind IN (?, ?)", (OUTWARD_HELD, OUTWARD_STUCK)
    ):
        found[str(kind)].add(str(key))
    return found


def _outward_config_items(settings: Settings, registry: Registry) -> list[PatrolItem]:
    """设了放出名单却读不了、写坏了：明说才放这一段每一轮都不跑（不放、不撤、不核收件箱），不能悄悄停着（复审 5-3）。"""
    from javmem.application.governance.outward import load_plan

    if settings.outward_file is None:
        return []
    try:
        load_plan(settings, registry)
    except ConfigError as error:
        # 只写栏名，不抄报错里名单的字（键名、群名、来源编号；巡检这一行会进心跳和谷歌表，D428，v0.12.1 复审第 6 条）
        fields = [name for name in _PLAN_FIELDS if re.search(rf"(?<![A-Za-z_]){name}(?![A-Za-z_])", str(error))]
        where = f"（跟 {'、'.join(fields)} 有关）" if fields else ""
        return [
            PatrolItem(
                OUTWARD_CONFIG,
                f"明说才放的放出名单（JAVMEM_OUTWARD_FILE）读不了或者写错了{where}：这一段每一轮都停着"
                "（不放、不撤、不核放出来源），改好以后下一轮接着做；哪一处不对，在本机终端跑"
                " javmem outward --library prod --scan 看",
            )
        ]
    return []


def _outward_items(
    settings: Settings, library: Library, conn: sqlite3.Connection
) -> tuple[list[PatrolItem], list[str]]:
    """明说才放（D387 ①，javmem.application.governance.outward）：说一声的那一行照数（最近 stale_hours 放出、撤了、拒了几回，放出的列编号，现在每个群
    放着几条，D415 ⑧）；要看的：Grok 上确认放出的每条一条（D415 ④）、等主人再确认的、卡在中间的一条一个编号（库/OH编号、库/OS编号，
    能标看过了，复审 5-3）、不是本人说确认的。一笔都没有的什么都不说。只数编号，不抄原话。"""
    from javmem.application.governance.outward import patrol_counts

    start, end = _window(settings)
    counts = patrol_counts(conn, start, end)
    if counts is None:
        return [], []
    hours = f"{settings.stale_hours:g}"
    why = counts["refused_by"]
    refused = (
        f"、拒了 {counts['refused']} 回（{'、'.join(f'{k} {v}' for k, v in why.items())}）" if why else "、拒了 0 回"
    )
    active = counts["active"]
    out = "；".join(f"{zone} {n} 条" for zone, n in active.items()) if active else "没有"
    ids = counts["released_ids"]
    numbers = f"（{'、'.join(f'#{one}' for one in ids)}）" if ids else ""
    note = f"[{library.name}] 明说才放：最近 {hours} 小时放出 {counts['released']} 条{numbers}、撤了 {counts['undone']} 条{refused}；现在放着：{out}"
    acked = _outward_acked(conn)
    items = []
    for one in counts["weak"]:
        outward_id, state = one["outward"], one["state"]
        tail = (
            "，现在已经撤了"
            if state == "undone"
            else f"，不是就 javmem outward --library {library.name} --undo {outward_id}"
        )
        items.append(
            PatrolItem(
                OUTWARD_WEAK,
                f"放出 #{outward_id} 是在 Grok 上确认的（那边认主人不靠员工编号）：看一眼是不是你自己说的{tail}",
                library=library.name,
                stats={"outward": outward_id, "state": state},
            )
        )
    for outward_id in counts["held"]:
        if str(outward_id) in acked[OUTWARD_HELD]:
            continue
        items.append(
            PatrolItem(
                OUTWARD_HELD,
                f"放出 #{outward_id} 带敏感、等你再确认：跟对内机器人说「确认放出敏感 #{outward_id}」，或者 javmem outward --library "
                f"{library.name} --approve {outward_id}；不放就不用管，到时候自己过期。原话在本机终端自己跑 javmem outward --library "
                f"{library.name} --list --show {outward_id} 看（别叫机器人、Claude 跑：原话会上云）",
                library=library.name,
                ref=f"{library.name}/OH{outward_id}",
                stats={"held": [outward_id]},
            )
        )
    if counts["strangers"]:
        strangers = counts["strangers"]
        sources = sorted({str(one["source"]) for one in strangers})
        items.append(
            PatrolItem(
                OUTWARD_STRANGER,
                f"最近 {hours} 小时有 {len(strangers)} 回不是你、也不是放出名单上的管理人说了确认放出、撤回（{'、'.join(sources)}），"
                "都没放：是你们在试就不用管，不是就是有人在试着冒充",
                library=library.name,
                count=len(strangers),
                stats={"sources": sources},
            )
        )
    if counts["strays"]:
        strays = counts["strays"]
        items.append(
            PatrolItem(
                OUTWARD_STRANGER,
                f"放出来源里收着 {len(strays)} 个不是 javmem 放出去的包（清单里没有，或者换过），已经撤回："
                "有人往放出来源的收件箱里丢了东西，要查是谁",
                library=library.name,
                count=len(strays),
                stats={"strays": strays},
            )
        )
    for outward_id in counts["stuck"]:
        undoing = outward_id in counts["stuck_undo"]
        if f"{outward_id}:{'undo' if undoing else 'release'}" in acked[OUTWARD_STUCK]:
            continue
        if undoing:  # 卡在撤的那一步：--undo 会拒（早就记了要撤），只叫接着跑（v0.12.1 复审第 9 条）
            message = (
                f"放出 #{outward_id} 撤了没撤完、卡了一个小时以上：跑 javmem outward --library {library.name} --scan 接着撤，"
                "还不行看撤回为什么没成（结果库、收件被占着这类）"
            )
            ref = f"{library.name}/OU{outward_id}"
        else:
            message = (
                f"放出 #{outward_id} 放了没收进来、卡了一个小时以上：跑 javmem outward --library {library.name} --scan 接着做，"
                f"还不行看 failed/；不放了就 javmem outward --library {library.name} --undo {outward_id}"
            )
            ref = f"{library.name}/OS{outward_id}"
        items.append(PatrolItem(OUTWARD_STUCK, message, library=library.name, ref=ref, stats={"stuck": [outward_id]}))
    return items, [note]


def _file_digest(path: Path) -> str | None:
    """文件的 sha256；不见了、不是文件、读不了的回 None。"""
    try:
        if not path.is_file():
            return None
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _watch_ref(path: Path, now: str | None) -> str:
    """编号带着报的那一版：报了以后文件又变了，拿旧编号标就对不上（AckError），不会把没看过的那一版悄悄记成底数。"""
    return f"{WATCH_REF}{hashlib.sha256(str(path).encode('utf-8')).hexdigest()[:10]}-{(now or 'none')[:8]}"


def _read_watch_baseline(settings: Settings) -> tuple[dict[str, str | None], bool]:
    """盯着的文件记下的底数：({路径: sha256，记的时候不见了的是 None}, 读不读得了)。没记过的是 ({}, True)。"""
    try:
        data = json.loads((settings.logs_dir / WATCH_BASELINE_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, True
    except (OSError, ValueError, RecursionError):
        return {}, False
    files = data.get("files") if isinstance(data, dict) and data.get("format") == WATCH_FORMAT else None
    if not isinstance(files, dict) or not all(_digest_ok(digest) for digest in files.values()):
        return {}, False
    return {str(path): digest for path, digest in files.items()}, True


def _digest_ok(value: object) -> bool:
    """底数里一个文件记的：sha256（64 位小写十六进制），或者 None（记的时候不见了）。"""
    return value is None or (isinstance(value, str) and _SHA256.fullmatch(value) is not None)


def _watch_items(settings: Settings) -> list[PatrolItem]:
    """盯着的文件变了（watched_file_changed）：JAVMEM_WATCH_FILES 里的每个文件，跟 logs/watch-baseline.json 记的底数比
    sha256：没记过底数的、变了的、不见了的、不见了又有了的，每个报一条（文件名、路径、前后指纹的头 8 位）。能标：
    javmem patrol --ack 〔watch/…〕照报的那一刻的样子记下，--ack-kind watched_file_changed 全记。底数读不了（被改坏了）的，
    每个都照“还没记过底数”报。巡检只读，底数只在 --ack 时写。装新版、改配置的卡装完标一下；不是卡改的，就要查是谁改的。
    JAVMEM_WATCH_FILES 里写错、没盯的段另报一条 watch_files_unreadable（是现在的样子，改好了就不报，不能标）。"""
    items = []
    if settings.watch_problems:
        message = f"JAVMEM_WATCH_FILES 有写错的：{'；'.join(settings.watch_problems)}。这几段没盯，别的照盯"
        items.append(PatrolItem(WATCH_SETTING_KIND, message, stats={"problems": list(settings.watch_problems)}))
    if not settings.watch_files:
        return items
    saved, readable = _read_watch_baseline(settings)
    for path in settings.watch_files:
        key, now = str(path), _file_digest(path)
        before = saved.get(key, _NOT_RECORDED)
        if before == now:
            continue
        if before is _NOT_RECORDED:
            if now is None:
                what = f"{path.name} 找不到（{key}），也没记过底数"
                hint = "：路径写错了就改 JAVMEM_WATCH_FILES，本来就该没有的就标看过了"
            else:
                what = f"{path.name} 还没记过底数（{key}）"
                hint = "：确认现在这样没问题就标看过了，巡检照现在的样子记下"
            if not readable:
                what = f"底数读不了（logs/{WATCH_BASELINE_FILE} 被改坏了？），{what}"
        else:
            if now is None:
                what = f"{path.name} 不见了（{key}）"
            elif before is None:
                what = f"{path.name} 又有了（{key}，{now[:8]}）"
            else:
                what = f"{path.name} 变了（{key}，{str(before)[:8]} → {now[:8]}）"
            hint = "：是装新版、改配置的卡改的就标看过了，不是就要查是谁改的"
        stats = {"path": key, "before": None if before is _NOT_RECORDED else before, "now": now}
        items.append(PatrolItem(WATCH_KIND, what + hint, ref=_watch_ref(path, now), stats=stats))
    return items


def _record_watch_baseline(settings: Settings, items: Sequence[PatrolItem]) -> None:
    """--ack 盯着的文件：照巡检报的那一刻的样子（stats 里的 now）记进底数，别的照旧；底数读不了的从空的记起。
    先写旁边的 .tmp 再换上去：写到一半断了，底数还是原来那一份。"""
    saved, _ = _read_watch_baseline(settings)
    for item in items:
        stats = item.stats or {}
        now = stats.get("now")
        saved[str(stats.get("path"))] = now if isinstance(now, str) else None
    logs = settings.logs_dir
    logs.mkdir(parents=True, exist_ok=True)
    data = {"format": WATCH_FORMAT, "saved_at": iso(settings.now()), "files": dict(sorted(saved.items()))}
    temporary = logs / (WATCH_BASELINE_FILE + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, logs / WATCH_BASELINE_FILE)


# ---------- 模型、版本变了（巡检报模型、版本变了，D205 ⑪）----------
# 都只读：数据目录那一份基准（logs/versions-baseline.json，javmem versions --save 不写文件名存的）、--check 记的那一笔
# （logs/versions-status.json）、结果库每张表的最后几行、这个进程的两个地址变量、账本的规则表。不连网、不调模型。

VERSIONS_KINDS = (
    "served_model_changed",
    "probe_changed",
    "probe_stale",
)  # 和基准比的那几种：没基准、基准读不了时这回没看
SERVED_TABLES = (
    "results",
    "rechecks",
    "judgments",
)  # L3 结果库里记着服务商给的名字的三张表；软变化的在 soft.db 的 verdicts
SERVED_ROWS = 200  # 每张表照写进去的先后倒着取最后几行：不扫表，大结果库上也是一下子
_OLDEST = datetime(1, 1, 1, tzinfo=timezone.utc)


def _versions_baseline(settings: Settings) -> tuple[dict[str, object] | None, str, str | None]:
    """数据目录那一份基准：(基准, 文件的指纹, 读不了的原因)。没存过的是 (None, "", None)。指纹照文件的字节算
    （versions.baseline_digest）：--check 记下比的是哪一份，巡检照它认，重新存了一份不一样的就不算。"""
    path = settings.logs_dir / BASELINE_FILE
    try:
        raw = path.read_bytes()
        saved = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return None, "", None
    except (OSError, ValueError, RecursionError) as error:  # 套得太深的也算读不了（提速七审阅 低 4）
        return None, "", type(error).__name__
    if not isinstance(saved, dict) or saved.get("format") != VERSIONS_FORMAT:
        return None, "", "不是 javmem versions --save 存的这一版格式"
    if parse_aware(saved.get("at")) is None:
        return None, "", "没写存的时刻"
    return saved, baseline_digest(raw), None


def _baseline_served(saved: dict[str, object]) -> dict[str, tuple[str, datetime]]:
    """基准里每个要的模型：存的时候服务商最近一次给的名字，和那一次的时刻（读不了的算最早）。"""
    from javmem.shared.runtime.usage import clean_model

    served = saved.get("served")
    models = served.get("models") if isinstance(served, dict) else None
    if not isinstance(models, dict):
        return {}
    out = {}
    for model, one in models.items():
        name = clean_model(one.get("name")) if isinstance(one, dict) else ""
        if name:
            out[str(model)] = (name, parse_aware(one.get("at")) or _OLDEST)
    return out


@dataclass(frozen=True)
class _Served:
    """结果库里的一行：服务商给的名字、写进去的时刻（原样的、解析了的）、哪个库哪张表。"""

    name: str
    at: str
    moment: datetime
    where: str


def _recent_served(settings: Settings) -> tuple[dict[str, list[_Served]], bool, list[str]]:
    """数据目录的结果库（l3.db 那三张表）、soft.db（verdicts），每张表倒着取最后 SERVED_ROWS 行，每个要的模型照读到的先后
    （从最后写进去的往前）列出来。(每个模型的, 有没有一张表读到了, 在却一张表都读不了的库)。只读打开。"""
    from javmem.shared.runtime.usage import clean_model

    found: dict[str, list[_Served]] = {}
    read = False
    unreadable: list[str] = []
    l3_store, soft_store = data_stores(settings.require_data_dir())
    for path, tables in ((l3_store, SERVED_TABLES), (soft_store, ("verdicts",))):
        if not path.exists():
            continue
        ok = False
        try:
            conn = open_readonly(path)
        except sqlite3.Error:
            unreadable.append(path.name)
            continue
        try:
            for table in tables:
                try:
                    rows = conn.execute(
                        f"SELECT model, response_model, created_at FROM {table} ORDER BY rowid DESC LIMIT ?",  # noqa: S608 - 表名是写死的
                        (SERVED_ROWS,),
                    ).fetchall()
                except sqlite3.Error:
                    continue
                ok = True
                for row in rows:
                    name = clean_model(row["response_model"])
                    if row["model"] and name:
                        found.setdefault(str(row["model"]), []).append(
                            _Served(
                                name,
                                str(row["created_at"]),
                                parse_aware(row["created_at"]) or _OLDEST,
                                f"{path.name}:{table}",
                            )
                        )
        finally:
            conn.close()
        if ok:
            read = True
        else:
            unreadable.append(path.name)
    return found, read, unreadable


def _served_items(saved: dict[str, object], recent: dict[str, list[_Served]]) -> list[PatrolItem]:
    """一个要的模型，存基准以后写进去的（时刻比基准里那一次晚的）里最近一次服务商给的名字，和基准里的不一样：一个模型一条。
    存基准那时就有的不比：基准里最近的名字可能来自 token 账（别处的调用也记在这本账上），同一秒里也可能回过两个名字，
    拿那时候的比会白报，重新存基准也消不掉。"""
    items = []
    for model, (before, since) in sorted(_baseline_served(saved).items()):
        newer = [one for one in recent.get(model, []) if one.moment > since]
        if not newer:
            continue
        now = max(newer, key=lambda one: one.moment)  # 时刻一样的，先读到的（后写进去的）算最近
        if now.name == before:
            continue
        message = (
            f"要 {model}，基准里服务商给的是 {before}，最近一次（{now.at}，{now.where}）给的是 {now.name}："
            "照“一次只改一项”跑一遍回归，认了以后重新 javmem versions --save"
        )
        stats: dict[str, object] = {
            "model": model,
            "baseline": before,
            "latest": now.name,
            "at": now.at,
            "from": now.where,
        }
        items.append(PatrolItem("served_model_changed", message, stats=stats))
    return items


PROBE_STALE_DAYS = 8  # 探针每周查一次（D205 ⑪），宽一天
_PROBE_LABEL = {"embedding": "向量", "qwen": "本机 Qwen"}
_CHECK_COMMAND = "javmem versions --check --only probes,served,models"


def _probe_check(settings: Settings, digest: str) -> tuple[dict[str, object] | None, bool]:
    """javmem versions --check 记的那一笔里，最近一回和这一份基准（照文件的指纹认）比探针的那一条：(那一条, 记的那一笔读不了)。
    没记过、后来重新存过一份不一样的基准（比的是旧的那一份）的是 (None, False)。"""
    try:
        status = json.loads((settings.logs_dir / STATUS_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError, RecursionError):  # 套得太深的也算读不了（提速七审阅 低 4）
        return None, True
    if not isinstance(status, dict) or status.get("format") != STATUS_FORMAT:
        return None, True
    sections = status.get("sections")
    entry = sections.get("probes") if isinstance(sections, dict) else None
    if not isinstance(entry, dict) or entry.get("baseline_sha256") != digest or parse_aware(entry.get("at")) is None:
        return None, False
    return entry, False


def _probe_keys(value: object) -> list[str]:
    """记的那一笔里探针的名单：只认写成一串名字的、认得的那几个，写得不对的当没有。"""
    return [key for key in value if isinstance(key, str) and key in _PROBE_LABEL] if isinstance(value, list) else []


def _probe_differences(detail: object) -> tuple[dict[str, object], dict[str, int]]:
    """只统计探针实际报告的正整数差异数，忽略旧版本中缺失或无效的明细。"""
    if not isinstance(detail, dict):
        return {}, {}
    return detail, {str(key): value for key, value in detail.items() if type(value) is int and value > 0}


def _probe_items(
    settings: Settings, saved: dict[str, object], digest: str
) -> tuple[list[PatrolItem], list[PatrolItem]]:
    """探针（D205 ⑪ 定的是每周一次）：巡检不跑，只读上一回 --check 记的。(要看的, 这回没看的)。查出不一样（没量到的也算）、
    基准里没量到比不了、两边都没量到而这次是出错的、基准是旧版探针存的（要重存，不说成变了，D229 ⑫），报 probe_changed；
    探针超过 PROBE_STALE_DAYS 天没量（从存基准、上一回 --check 比探针里晚的那个算）报 probe_stale。上一回本机 Qwen 一直有
    别人在用、这回没量到的（D229 ⑫：别当成变了），记一条 checks_skipped（probe_busy）。"""
    entry, broken = _probe_check(settings, digest)
    if broken:
        return [
            PatrolItem(
                "probe_stale", f"logs/{STATUS_FILE} 读不了，看不出探针上一回查得怎么样：再跑一次 {_CHECK_COMMAND}"
            )
        ], []
    items = []
    skipped = []
    if entry is not None:
        busy = _probe_keys(entry.get("busy"))
        if busy:
            skipped.append(
                skipped_packets(
                    "probe_busy",
                    ("probe_changed",),
                    f"上一次 javmem versions --check（{entry['at']}）{'、'.join(_PROBE_LABEL[key] for key in busy)} "
                    f"一直有别人在用，探针这回没量到（不算变了；空的时候再跑 {_CHECK_COMMAND}），这回没看",
                )
            )
        detail, counts = _probe_differences(entry.get("probes"))
        different = entry["different"] if type(entry.get("different")) is int else sum(counts.values())
        missing, unmeasured = _probe_keys(entry.get("no_baseline")), _probe_keys(entry.get("unmeasured"))
        old = _probe_keys(entry.get("old_version"))
        parts = []
        if different:
            each = "、".join(f"{_PROBE_LABEL.get(key, key)} {value}" for key, value in counts.items())
            parts.append(f"有 {different} 处不一样（{each + '；' if each else ''}没量到的也算：说不清变没变）")
        if missing:
            parts.append(f"基准里{'、'.join(_PROBE_LABEL[key] for key in missing)} 没量到，比不了")
        if unmeasured:
            parts.append(f"{'、'.join(_PROBE_LABEL[key] for key in unmeasured)} 两边都没量到（这次出错），说不清变没变")
        if old:  # 换了探针（pq1 → pq2 这样）：比不了，要重存，不说成变了
            parts.append(f"基准里{'、'.join(_PROBE_LABEL[key] for key in old)} 是旧版探针存的，要重存")
        if parts:
            if different:
                advice = "看 --check 的输出，照“一次只改一项”查，认了以后重新 javmem versions --save"
            elif missing or unmeasured:
                advice = "本机服务开着的时候再 --check；基准里没有的，开着的时候重新 javmem versions --save"
            else:
                advice = "本机服务开着、Qwen 空着的时候重新 javmem versions --save"
            message = f"上一次 javmem versions --check（{entry['at']}）探针{'；'.join(parts)}：{advice}"
            stats: dict[str, object] = {
                "checked_at": entry["at"],
                "baseline_at": saved["at"],
                "different": different,
                "probes": detail,
                "no_baseline": missing,
                "unmeasured": unmeasured,
                "old_version": old,
            }
            items.append(PatrolItem("probe_changed", message, stats=stats))
    saved_at = parse_aware(saved["at"])
    checked_at = parse_aware(entry["at"]) if entry is not None else None
    last = max(saved_at, checked_at) if checked_at is not None else saved_at  # type: ignore[type-var]
    days = (settings.now() - last).total_seconds() / 86400  # type: ignore[operator]
    if days > PROBE_STALE_DAYS:
        if entry is not None:
            message = f"版本和探针 {int(days)} 天没查了（上一次 --check 比探针是 {entry['at']}）：跑 {_CHECK_COMMAND}"
        else:
            message = f"存了基准（{saved['at']}）以后 {int(days)} 天没 --check 过探针：跑 {_CHECK_COMMAND}"
        stats = {
            "last_check_at": entry["at"] if entry is not None else None,
            "baseline_at": saved["at"],
            "days": int(days),
        }
        items.append(PatrolItem("probe_stale", message, stats=stats))
    return items, skipped


def _endpoint_items(env: Mapping[str, str]) -> tuple[list[PatrolItem], list[PatrolItem]]:
    """模型地址不是官方的（11-17 中转站那次以后的规矩：跑真的以前要是官方的）。结果库每一回抽取记下的选项里没有地址，只能照
    这个进程的环境变量看：只读地址那一个变量（JAVMEM_LLM_BASE_URL、JAVMEM_SOFT_BASE_URL，没写的是官方的默认地址，和抽取
    读的同一个），别的设置写错了不影响它，也不会让巡检崩。巡检和抽取要在同一套环境里跑。只写主机名。地址写得看不出主机名的，
    记一条 checks_skipped（model_settings_unreadable）。"""
    from javmem.infrastructure.models import claude, llm

    items: list[PatrolItem] = []
    broken: list[str] = []
    for name, label, variable, default, official in (
        ("l3", "L3", llm.ENV_BASE_URL, llm.DEFAULT_BASE_URL, OFFICIAL_LLM),
        ("soft", "软变化", claude.ENV_BASE_URL, claude.DEFAULT_BASE_URL, OFFICIAL_SOFT),
    ):
        url = str(env.get(variable) or "").strip() or default
        try:
            host = urlsplit(url).hostname
        except ValueError:
            host = None
        if not host:
            broken.append(label)
        elif not is_official(url, official):
            message = f"{label} 的模型地址不是官方的（{host}）：跑真的以前改回官方的（11-17 中转站那次以后的规矩）"
            items.append(PatrolItem("endpoint_unofficial", message, stats={"which": name, "host": host}))
    skipped = (
        [
            skipped_packets(
                "model_settings_unreadable",
                ("endpoint_unofficial",),
                f"{'、'.join(broken)} 的模型地址写错了（看不出主机名），这回没看它是不是官方的",
            )
        ]
        if broken
        else []
    )
    return items, skipped


def _rule_layer(layer: str, version: str) -> str:
    """规则表里一行算哪一层：照层和版本号去掉末尾数字的前缀分。关系的规则（R1 到 R6、判断 C）跟着 L4 的版本号登记，
    进图前检查另登记一行 C、版本是它的提示词（f1）：同一个规则号两版是本来就有的，各算各的。"""
    family = version.rstrip("0123456789")
    if family == f"{layer.lower()}-v":
        return layer
    if layer == "L4" and family == "f":
        return "进图前检查"
    return f"{layer} {family}…"


def _rules_mixed_items(library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    """几版规则混着写（D205 ⑪）：一本账里同一层规则登记了两版以上（javmem write 每一回都登记现在的版本），或者现行的包是
    两版以上的 L1 认的（quote_roles）。旧的照旧规矩，整本重建才都照新的：规则升了版当晚重建（重建不花钱），这一条就是提醒。
    别名表的指纹不算（那是 lexicon_changed）。一本账一条；是现在的样子，整本重建了就不报，不能标。只读规则表、一个包一行的
    quote_roles，不碰事实表。"""
    layers: dict[str, dict[str, str]] = {}
    for row in conn.execute(
        "SELECT layer, version, min(created_at) AS since FROM rules WHERE rule_id != ? GROUP BY layer, version",
        (LEXICON_RULE,),
    ):
        layers.setdefault(_rule_layer(str(row["layer"]), str(row["version"])), {})[str(row["version"])] = str(
            row["since"]
        )
    rules = {layer: dict(sorted(found.items())) for layer, found in sorted(layers.items()) if len(found) > 1}
    l1 = {
        str(row["version"]): int(row["packets"])
        for row in conn.execute(
            "SELECT r.l1_version AS version, count(*) AS packets FROM quote_roles AS r"
            " JOIN packets AS p ON p.packet_id = r.packet_id AND p.revision = r.revision"
            " WHERE p.state = 'current' AND p.withdrawn_at IS NULL GROUP BY r.l1_version ORDER BY r.l1_version"
        )
    }
    parts = [
        f"{layer} 是 " + "、".join(f"{version}（从 {since} 起）" for version, since in found.items())
        for layer, found in rules.items()
    ]
    if len(l1) > 1:
        how_many = "两" if len(l1) == PAIR_SIZE else f" {len(l1)} "
        parts.append(
            f"包是{how_many}版 L1 认的（" + "、".join(f"{version} {count} 个" for version, count in l1.items()) + "）"
        )
    if not parts:
        return []
    stats: dict[str, object] = {}
    if rules:
        stats["rules"] = {layer: list(found) for layer, found in rules.items()}
    if len(l1) > 1:
        stats["l1"] = l1
    message = f"这本账里几版规则混着写：{'；'.join(parts)}：旧的照旧规矩，整本重建才都照新的（重建不花钱）"
    return [PatrolItem("rules_mixed", message, library=library.name, stats=stats)]


def _versions_items(settings: Settings, env: Mapping[str, str]) -> tuple[list[PatrolItem], list[PatrolItem]]:
    """模型、版本变了的那几种（rules_mixed 分库，在每本账那里）：(要看的, 这回没看的)。数据目录一级的，不分库；是现在的样子，
    处理掉就不报，不能标。"""
    items: list[PatrolItem] = []
    skipped: list[PatrolItem] = []
    saved, digest, broken = _versions_baseline(settings)
    if broken is not None:
        items.append(
            PatrolItem("versions_unreadable", f"logs/{BASELINE_FILE} 读不了（{broken}）：重新 javmem versions --save")
        )
        skipped.append(
            skipped_packets("versions_unreadable", VERSIONS_KINDS, "版本的基准读不了，和基准比的这几样这回没看")
        )
    elif saved is None:  # 测试、开发用的数据目录不用存基准
        skipped.append(
            skipped_packets(
                "no_versions_baseline",
                VERSIONS_KINDS,
                f"没存过版本的基准（logs/{BASELINE_FILE}；要盯的数据目录跑一次 javmem versions --save），"
                "和基准比的这几样这回没看",
            )
        )
    else:
        recent, read, unreadable = _recent_served(settings)
        if _baseline_served(saved) and (unreadable or not read):  # 不能当“模型名没变”
            if unreadable and read:
                why = f"{'、'.join(unreadable)} 读不了，这回服务商实际给的模型名没看全（读得了的照看）"
            else:
                why = f"{'、'.join(unreadable) or '结果库'} 读不了（或者还没有），这回没看服务商实际给的模型名"
            skipped.append(skipped_packets("stores_unreadable", ("served_model_changed",), why))
        items.extend(_served_items(saved, recent))
        probe_items, probe_skipped = _probe_items(settings, saved, digest)
        items.extend(probe_items)
        skipped.extend(probe_skipped)
    endpoint_items, endpoint_skipped = _endpoint_items(env)  # 地址不和基准比：没存基准也照查
    return [*items, *endpoint_items], [*skipped, *endpoint_skipped]


def _growth_items(settings: Settings, library: Library, conn: sqlite3.Connection) -> list[PatrolItem]:
    limits = settings.patrol
    return [
        *_review_items(library, conn, limits),
        *_group_items(library, conn, limits),
        *_entity_items(library, conn, limits),
        *_disk_items(library, limits),
        *_write_speed_items(library, conn, limits),
    ]


class _TimedEmbedder(Embedder):
    """交给 run_write 的向量服务：每次调用（连同出错的）用了多久，记到 WriteTimer 的 waiting 上。"""

    def __init__(self, inner: Embedder, timer: WriteTimer) -> None:
        self.name = inner.name
        self._inner = inner
        self._timer = timer

    def embed(self, texts: Sequence[str]) -> EmbeddingReply:
        started = self._timer.clock()
        try:
            return self._inner.embed(texts)
        finally:
            self._timer.waiting += self._timer.clock() - started


class WriteTimer:
    """javmem write 记一笔给巡检：从拿到写账锁起用了多久，其中等向量服务多久。

    交给 run_write 的向量服务用 timed() 包一层、退避用 sleep：调用（连同出错的）、重试前等的都算等向量服务，比快慢时
    扣掉——真实写账大半时间在等向量服务，它快慢和账本多大无关。clock、sleep 是测试用的。"""

    def __init__(
        self,
        started_at: str,
        *,
        clock: Callable[[], float] = time.perf_counter,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.started_at = started_at
        self.clock = clock
        self.waiting = 0.0
        self._sleep = sleep
        self._started = clock()

    def elapsed(self) -> float:
        return self.clock() - self._started

    def timed(self, embedder: Embedder) -> Embedder:
        return _TimedEmbedder(embedder, self)

    def sleep(self, seconds: float) -> None:
        """等待指定时间，便于巡检计时与重试。"""
        started = self.clock()
        try:
            self._sleep(seconds)
        finally:
            self.waiting += self.clock() - started

    def finish(
        self, conn: sqlite3.Connection, run: WriteRun, *, facts: int, warn: Callable[[str], None] | None = None
    ) -> bool:
        """写完、出完汇总以后记一行（record_write_run）。返回记了没有。

        记下的窗口数是这一次过了一遍的：写了的，加上同样的结果写过、这次跳过的（跳过的也要取包、切窗、核对一遍，
        时间都算在里面；不算进去的话，补抽以后那一次、有包卡着时的定时写账按窗口算会显得慢）。记不记还是看写了窗口、
        写完了包没有：只跳过了写过的不记。

        记不上（账本一时锁住、磁盘满）不算写账出错：账已经写完了，退出码、汇总照旧，只交给 warn 说一句。"""
        stats = run.stats
        if stats.windows <= 0 and stats.packets_done <= 0:
            return False
        seconds = self.elapsed()
        try:
            return record_write_run(
                conn,
                started_at=self.started_at,
                seconds=seconds,
                embedding_seconds=min(self.waiting, seconds),
                packets=stats.packets_done,
                windows=stats.windows + stats.windows_skipped,
                facts=facts,
                stopped=run.stopped is not None,
            )
        except sqlite3.Error as error:
            if warn is not None:
                warn(f"写账的快慢没记上（{type(error).__name__}：{error}），账照写了；巡检比写账快慢时少这一次")
            return False


def record_write_run(
    conn: sqlite3.Connection,
    *,
    started_at: str,
    seconds: float,
    embedding_seconds: float,
    packets: int,
    windows: int,
    facts: int,
    stopped: bool,
) -> bool:
    """写账写完记一行（write_runs，迁移 0021）。一个包、一个窗口都没写的（只跳过了写过的、包都留着排队的也算）不记：
    没什么可量的。自己开一个事务。返回记了没有。"""
    if packets <= 0 and windows <= 0:
        return False
    with transaction(conn):
        conn.execute(
            "INSERT INTO write_runs (started_at, seconds, embedding_seconds, packets, windows, facts, stopped)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (started_at, seconds, embedding_seconds, packets, windows, facts, int(stopped)),
        )
    return True


def run_patrol(settings: Settings) -> list[PatrolItem]:
    """要看的那几条（--ack 和别处用这个）。这一回没看的那几种在 patrol_report 的 skipped 里。"""
    return patrol_report(settings).items


def patrol_report(settings: Settings, env: Mapping[str, str] | None = None) -> PatrolReport:
    """查一回：要看的，连同这一回没看的那几种（每个原因一条 checks_skipped）。env 是看模型地址用的环境变量，不给就是
    这个进程的（和抽取读的同一套）。"""
    data_dir = settings.require_data_dir()
    items = _failed_items(settings)
    items.extend(_backup_items(settings))
    items.extend(_offsite_items(settings))
    try:
        query_service_items, query_service_skipped = _query_service_items(settings)
    except Exception as error:  # noqa: BLE001 跟下面换版本那一段一样：记一条这回没看，别的照查（提速七审阅 低 4）
        query_service_items, query_service_skipped = (
            [],
            [
                skipped_packets(
                    QUERY_SERVICE_ERROR,
                    ("query_service_down",),
                    f"常驻查询程序那一样这回没看成（{type(error).__name__}）",
                )
            ],
        )
    items.extend(query_service_items)
    from javmem.application.operations.release import (  # 换版本以后盯着的那一套（H3.1）：release 那边引巡检的 PatrolItem
        WATCH_KINDS,
        watch_items,
    )

    try:
        release_items, release_skipped = watch_items(settings)
    except Exception as error:  # noqa: BLE001 盯着的那几样出了错，记一条这回没看，别的照查（巡检本身就是盯的手段）
        release_items, release_skipped = (
            [],
            [
                skipped_packets(
                    "release_watch_error", WATCH_KINDS, f"换版本盯着的那几样这回没看成（{type(error).__name__}）"
                )
            ],
        )
    items.extend(release_items)  # type: ignore[arg-type]
    see_all_items, see_all_skipped = _see_all_items(settings)  # 身份防冒充留下的痕（H3.5 丁）
    items.extend(see_all_items)
    items.extend(_refused_items(settings))
    items.extend(_watch_items(settings))
    version_items, version_skipped = _versions_items(settings, os.environ if env is None else env)
    items.extend(version_items)
    skipped: list[PatrolItem] = [*query_service_skipped, *see_all_skipped, *release_skipped]  # type: ignore[list-item]
    notes: list[str] = []
    try:
        registry: Registry | None = load_registry(settings.sources_file)
    except ConfigError as error:
        registry = None
        items.append(PatrolItem("sources_unreadable", f"来源登记表有问题：{error}"))
        if pending_path(settings.logs_dir).exists():  # 有单子才有“没登记的流”要看
            skipped.append(
                skipped_packets(
                    "sources_unreadable",
                    (*INBOX_KINDS, PENDING_KIND),
                    "来源登记表读不了，收件目录那几样、没登记的流这回没看",
                )
            )
        else:
            skipped.append(
                skipped_packets("sources_unreadable", INBOX_KINDS, "来源登记表读不了，收件目录那几样这回没看")
            )
    if registry is not None:
        items.extend(_pending_items(settings, registry))
        items.extend(_outward_config_items(settings, registry))  # 明说才放的放出名单写坏了（复审 5-3）
    fingerprint: str | None = None
    try:
        fingerprint = load_lexicon(settings.lexicon_file).fingerprint if settings.lexicon_file is not None else None
    except ConfigError as error:
        items.append(PatrolItem("lexicon_unreadable", f"别名表有问题：{error}"))
        skipped.append(skipped_packets("lexicon_unreadable", LEXICON_KINDS, "别名表读不了，这回没看别名表改没改"))

    for library in settings.libraries():
        if registry is not None:
            items.extend(_inbox_items(library, registry))
        items.extend(_retract_items(settings, library))
        if not library.db_path.exists():
            items.append(PatrolItem("task_stale", "收件还没跑完过一次", library=library.name))
            continue
        conn = open_ledger(library)
        try:
            items.extend(_stale_items(settings, library, conn))
            items.extend(_extraction_items(library, conn))
            items.extend(_gap_items(library, conn))
            items.extend(_warning_items(library, conn, hidden_kinds(settings)))
            notes.extend(_repeat_notes(settings, library, conn))
            notes.extend(f"[{library.name}] {line}" for line in (lapsed_line(conn),) if line)
            items.extend(_lexicon_items(library, conn, fingerprint))
            items.extend(_rules_mixed_items(library, conn))
            items.extend(_graph_items(settings, library, conn))
            items.extend(_growth_items(settings, library, conn))
            outward_items, outward_notes = _outward_items(settings, library, conn)  # 明说才放（D387 ①）
            items.extend(outward_items)
            notes.extend(outward_notes)
        finally:
            conn.close()

    if data_dir.is_dir():
        try:
            with intake_lock(data_dir):
                items.extend(settled_items(settings, registry))
        except IntakeBusy:  # 收件正在跑：收到一半时账上和目录本来就对不上，这几项下次再看，不误报；说一声这回没看
            # 撤回、合并、处理待确认这类也拿收件锁，不光是收件
            skipped.append(
                skipped_packets(
                    "intake_busy", SETTLED_KINDS, "收件锁被占着（收件、撤回、合并这类正在跑），这几样这回没看，下次再看"
                )
            )
    skipped.extend(version_skipped)  # 模型、版本那几样没看的跟在最后
    return PatrolReport(items, skipped, notes)
