"""撤回（J2.11）：按包或单条撤回，彻底删除，解除撤回，把撤回的记录导出、导进新账本。都是管理命令，只给主人和 CC，
不是查询工具。

撤回默认只标记原文：包登记的 withdrawn_at、原文索引的 withdrawn_at，归档不动。查询（raw_search，以后的五个工具）
都跳过撤回了的包和句子。派生的东西删掉：

- 账本：证据来自它的说法删掉，事实按剩下的说法重算，没有说法了的删掉（向量跟着删）；别名的出处、隔离、
  没用了的实体、只因为它挂着的“实体有歧义”。其他来源也支持的事实留着，证据只剩别的；窗口里少了内容的包改回 queued，
  用剩下的原文重抽、重写（packet-spec 第 10 节：其他来源也支持的用剩余原文重建）。标准名只在撤回的内容里出现过的实体，
  用到它的说法记成没写过，下次写账重新对齐（不调模型）。
- 冻结的事实（说法没了也留着）上指着撤回内容的证据删掉，一条证据都不剩的先藏起来、进待确认，等主人定；
  后来又有别的包说了，自动放回来。
- L3 结果库：窗口里有撤回内容的那些窗口，以及只被它们用到的结果（原文和模型的回复都在里面）。
- 向量缓存：账本里没有事实、说法再用的文字。

单条撤回点一条事实（query-api 3.2：这条事实的证据原句都标已撤回；别的事实也靠这些原句的，去掉这条证据，没有证据了
就一起撤回），也可以直接点一句原文。点到的句子之外，这些也一起标：同一个包里同一个人一字不差的话（原文层原来的规矩；
邮件包只算同一封信里的，D73 第 17 条）、同一个包里 Bot 对它的复述和引用它的行（L1 的规矩），以及别的包里引用它的行
（引用行只是旧话重说；别的包里的只认引的就是这一句、或者是截短了的这一句，8 个字以上）。撤回以后才到的包、重发的新版本，
收件时也这样标（mark_on_arrival）。邮件的主题、发件人那一句跟着这封信的每一句走（查询结果、发给模型的抬头里都有）：
点名它们就连同整封信一起撤回；按事实撤回时只撤证据那几句（D73 第 16 条），这封信别的句子留着，查询结果、窗口、
账本里的主题、说话人写成“[已撤回]”（报告的 masked）。
别的包里一字不差、却不是引用的（转发、自己又说了一遍、回信主题里的“Re: 原主题”），不动，列在报告的 copies_elsewhere 里；
同一个包里同一个人别的信里一字不差的也是。

彻底删除（purge）是单独的命令：删归档文件（各个版本、跳过的副本）和原文索引里的句子，整理库文件，不留空页。
解除撤回（undo）只按包：包重新排队，要重抽；撤回它时别的包里跟着标上的引用行也解除。彻底删除过的回不来。

撤回的记录（撤回过的包号、单条撤回的指纹、撤回了的话的指纹）只在账本里。撤回了的话的指纹（withdrawn_texts）是给
别的包里的引用行比的：原文彻底删除了、搬到新账本了，一字不差引用它的行照样认得出。整本重建时先从旧账本导出
（--export），新账本收包之前导进去（--import），不然撤回过的东西会跟着原包回来，下次抽取又发上云。导进来以后
中途断了，不写目标再跑一次 javmem withdraw 就接着撤回。

做之前都先拿收件锁、写账的锁和 L3 结果库的锁（结果库还没有也先建出来拿它的锁），再对账一遍：不然停在 registered 的
新版本会在撤回以后转正，正在跑的写账、抽取会把撤回的内容又写回来。中途断了（账本改完了、结果库没清完），不写目标
再跑一次就接着清。
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TypedDict

from javmem import extra_missing
from javmem.application.extraction.samecheck import forget_judgments
from javmem.application.extraction.write import LedgerWriter, WriteBusy, WriteLock, admin_ledger
from javmem.application.governance import repeats
from javmem.application.intake.intake import RECOVERED, add_warning, intake_lock, reconcile_library
from javmem.application.operations.versions import open_readonly
from javmem.domain.extraction.normalize import (
    WITHDRAWN,
    MailNotInstalled,
    mail_half_installed,
    normal_text,
    normalize,
    quote_body,
    withdrawn_quote,
)
from javmem.domain.governance import correct
from javmem.domain.intake.packet import Packet, Rejected, parse_packet
from javmem.domain.intake.sentences import MAIL_WIDE_FIELDS
from javmem.infrastructure.storage.ledger import connect_readonly, open_ledger, transaction
from javmem.infrastructure.storage.raw_index import MOVED_CAUSE, covered, mark_withdrawn, sentence_hash, withdrawn_lines
from javmem.infrastructure.storage.store import ResultStore
from javmem.infrastructure.storage.vectors import VECTOR_FILE, VectorCache
from javmem.shared.runtime.config import ConfigError, Library, Settings
from javmem.shared.runtime.timeutil import iso

MIN_COPY_CHARS = 8  # 别的包里的引用、一字不差的句子，这么长以上的才认、才报：太短的话（“好的，收到。”）谁都说过
RECORDS_SCHEMA = "javmem-withdrawals/1"
ON_SPOT_REASON = f"L5:{correct.ON_SPOT}"  # 隔离表里 R05 从关系证据里去掉的 Bot 那句（J4.6，见 _left_out）
_TRAILING = " \u3000。．.!！?？;；"  # 比引用时去掉的结尾标点


SIDE_KIND = "witness_mismatch"  # 第二证人的待确认：只有支线写（javmem.side.witness.KIND，测试钉着一样）


def side_half() -> ModuleType | None:
    """支线撤回、彻底删除以后扫一遍的实现。优先使用当前分层路径，兼容旧的额外包路径。"""
    try:
        from javmem.application.comparison import hook
    except ModuleNotFoundError as error:
        if not extra_missing(error, "javmem.application.comparison"):
            raise
        try:
            import javmem.side.hook as legacy_hook

            return legacy_hook
        except ModuleNotFoundError as legacy_error:
            if extra_missing(legacy_error, "javmem.side", "javmem.side.hook"):
                return None
            raise
    return hook


SIDE_SHELL_META = frozenset(
    {"schema", "library"}
)  # 支线的库刚建好时 meta 里就有的两行（javmem.side.store，测试钉着一样）


def side_empty(path: Path) -> bool:
    """支线的库（side.db）是不是空壳，不算用过支线。空壳要正面认出来，认不出来的一律当用过、照停（撤回、彻底删除宁可多停）：
    - 刚建好、什么都没跑过的：meta 里正好是刚建好的那两行，别的表一行没有。敲一句只看的 `javmem side status` 就会留下这样一个；
    - 0 字节、旁边的 -wal、-journal 也没东西的。有东西的不打开（一打开 SQLite 会把 -wal 删掉），当用过；旁边有没收尾的
      -journal 的也是。
    只读，旁边不留东西。"""
    try:
        path = path.resolve()  # 软链接的：-wal、-journal 在真文件旁边
        if not path.is_file():
            return False
        logs = {
            suffix: log.stat().st_size if (log := path.with_name(path.name + suffix)).exists() else 0
            for suffix in ("-wal", "-journal")
        }
        if path.stat().st_size == 0:
            return not any(logs.values())
        if logs["-journal"]:
            return False
        conn = open_readonly(path)
    except (OSError, RuntimeError, sqlite3.Error):
        return False
    try:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'"
            )
        }
        if "meta" not in tables or {str(row[0]) for row in conn.execute("SELECT key FROM meta")} != SIDE_SHELL_META:
            return False
        for table in tables - {"meta"}:
            name = table.replace('"', '""')
            if conn.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone() is not None:
                return False
        return True
    except (OSError, sqlite3.Error):
        return False
    finally:
        conn.close()


def side_used(data_dir: Path, library: str, ledger: Path) -> str | None:
    """这个库用过支线没有（只读，不 import 支线）：数据目录里有支线的库（side/<库>/side.db，javmem.side.store.side_dir；
    空壳不算，见 side_empty），或者账本里有第二证人的待确认。用过说是哪一样，没用过是 None（正式库两样都没有）。"""
    side_db = data_dir / "side" / library / "side.db"
    if side_db.exists() and not side_empty(side_db):
        return "数据目录里有支线的库"
    if not ledger.exists():
        return None
    try:
        conn = connect_readonly(ledger)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute("SELECT 1 FROM review_queue WHERE kind = ? LIMIT 1", (SIDE_KIND,)).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        conn.close()
    return None if row is None else "账本里有第二证人的待确认"


def require_side(settings: Settings, library: str) -> ModuleType | None:
    """撤回、彻底删除一开头叫。接上了支线那一半：回它（做完以后照旧扫一遍，没用过支线的库它什么都不做）。没接上、这个库又
    用过支线：报配置错误，什么都没动（做完以后支线那边清不了，撤回了的原文会留在支线的库里）。没接上、也没用过：回 None。"""
    hook = side_half()
    if hook is not None:
        return hook
    why = side_used(settings.require_data_dir(), library, settings.library(library).db_path)
    if why is not None:
        raise ConfigError(
            f"{library} 库用过支线（{why}）；支线在额外那一份里，这里没装：撤回、彻底删除以后支线那边清不了，"
            "什么都没动；到装了它的环境里跑"
        )
    return None


class WithdrawError(Exception):
    """点名的包、事实、句子不在库里，或者不能这样做。什么都没动。"""


@dataclass
class WithdrawReport:
    """只有编号和数，不抄原文。"""

    library: str
    packets: list[str] = field(default_factory=list)  # 这次撤回的包
    facts: list[str] = field(default_factory=list)  # 点名撤回、删掉的事实
    sentences: list[str] = field(default_factory=list)  # 这次标上撤回的原文句（连同一起标的）
    mails: list[str] = field(default_factory=list)  # 点到主题、发件人，连同整封信一起撤回的：包号#第几封
    # 按事实撤回了主题、发件人那一句、信里别的句子还在的：包号#第几封。主题、说话人写成“[已撤回]”（D73 第 16 条）
    masked: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)  # 点名的里面早就撤回了的
    recovered: int = 0  # 对账时接着做完的包
    facts_before: int = 0
    facts_after: int = 0
    claims_before: int = 0
    claims_after: int = 0
    hidden: list[str] = field(default_factory=list)  # 证据都撤回了的冻结事实：先藏起来，进了待确认
    requeued: list[str] = field(default_factory=list)  # 窗口少了内容、要重新对齐，改回 queued 的包
    store_windows: int = 0  # L3 结果库删了几个窗口、几个结果
    store_results: int = 0
    store: bool = False  # 有没有清 L3 结果库
    # 要重抽的窗口（J5.6）：整包撤回带出来的窗口里别的包写的说法先删了几处（下一次 extract、write 照剩下的原文重抽回来），
    # 这些窗口和单条撤回带出来的窗口的隔离行删了几行
    cleared_claims: int = 0
    cleared_quarantine: int = 0
    vectors_deleted: int = 0
    soft_deleted: int = 0  # 软变化判定的 soft.db 里带着撤回句子的判定删了几条（U3）
    copies_elsewhere: list[str] = field(default_factory=list)  # 别的包里一字不差、或者带着它的句子，没动
    problems: list[str] = field(default_factory=list)  # 没做成的小事：比如归档读不了，没找复述
    # 问答日志里删了几行（D243 ③）；这个数据目录没有问答日志（没配、也没记过一笔）的是 None，报告里也不写这一栏
    query_log_deleted: int | None = None
    query_log_problems: list[str] = field(default_factory=list)  # 没清成的问答日志（哪一本、为什么）；没有的不写这一栏
    # 点名共享（H3.4）：原条撤回了、跟着撤回的共享小包（也在 packets 里）；没有的不写这一栏
    shares: list[str] = field(default_factory=list)
    lapsed: list[int] = field(default_factory=list)  # 要改的那句撤回了、现在不算的软变化判定（D344）：待确认的编号
    # 明说才放（D387 ①，复审第 4 条）：撤回的是放出去的那几句里面原话（读回、确认）所在的包、句子，外面那份照旧在群里（独立的
    # 一份）：每条一行，带撤的命令；没有的不写这一栏
    outward: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return _without_unset(asdict(self))


@dataclass
class PurgeReport:
    library: str
    packet_id: str
    revisions: list[int] = field(default_factory=list)
    files: list[str] = field(default_factory=list)  # 删掉的归档文件，相对数据目录
    sentences: int = 0  # 原文索引里删掉的句子
    hidden: list[str] = field(default_factory=list)
    store_windows: int = 0
    store_results: int = 0
    vectors_deleted: int = 0
    soft_deleted: int = 0  # 软变化判定的 soft.db 里带着这个包的句子的判定删了几条（U3）
    already: bool = False  # 早就彻底删除过了
    requeued: list[str] = field(
        default_factory=list
    )  # 标注里用了删掉的版本里学来的名字的别的包，改回 queued（预处理 B）
    incomplete: list[str] = field(default_factory=list)  # 没整理完的库（有查询正读着），删掉的内容可能还在空页、日志里
    query_log_deleted: int | None = None  # 同 WithdrawReport
    query_log_problems: list[str] = field(default_factory=list)
    shares: list[str] = field(default_factory=list)  # 点名共享（H3.4）：跟着彻底删除的共享小包；没有的不写这一栏
    # 明说才放（D387 ①，复审第 4 条）：还放在群里的（带撤的命令）、还没放出去跟着取消了的，每条一行；没有的不写这一栏
    outward: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return _without_unset(asdict(self))


def _without_unset(found: dict[str, object]) -> dict[str, object]:
    """没有问答日志的数据目录，报告里不写 query_log_deleted、query_log_problems：和以前一字不差。"""
    if found.get("query_log_deleted") is None:
        found.pop("query_log_deleted", None)
    if not found.get("query_log_problems"):
        found.pop("query_log_problems", None)
    for name in ("shares", "lapsed", "outward"):  # 没有跟着撤回的共享小包、不算了的判定、还放着的放出：和以前一字不差
        if not found.get(name):
            found.pop(name, None)
    return found


@dataclass
class UndoReport:
    packets: list[str] = field(default_factory=list)  # 解除了的包
    resend: list[str] = field(default_factory=list)  # 其中这本账里没有包登记的（整本重建时导进来的）：要再投一次原包


FOLLOWERS_UNMARKED = "followers_unmarked"  # 巡检警告：新来的那一版里复述、引用撤回内容的句子没标上（邮件那一半没装）


@dataclass
class _Plan:
    packets: list[tuple[str, int]] = field(default_factory=list)  # (包号, 现行版本)
    sentences: list[str] = field(default_factory=list)  # 点名的原文句
    facts: list[str] = field(default_factory=list)
    fact_sentences: list[str] = field(default_factory=list)  # 点名的事实在现行版本里的证据句
    reassert: list[str] = field(default_factory=list)  # 点名的、早就撤回了的句子：记录改成“点名撤回的”
    moved: list[str] = field(default_factory=list)  # 挪了格撤下来的句子（cause 记 MOVED_CAUSE，不算点名撤回）
    recorded: list[str] = field(default_factory=list)  # 撤回记录里早就有、原文还没标的句子（导进来的）：只标原文
    everything: bool = False  # 带着导进来的撤回记录（--import），或者一个都没点名（接着清）：Bot 又说了的整个认一遍


# ---------- 锁和目录 ----------


def default_dirs(settings: Settings, store_dir: Path | None, vectors_dir: Path | None) -> tuple[Path, Path]:
    data_dir = settings.require_data_dir()
    return (store_dir or data_dir / "l3", vectors_dir or data_dir / "vectors")


@contextmanager
def _locked(settings: Settings, store_dir: Path) -> Iterator[ResultStore]:
    """收件锁、写账的锁、L3 结果库的锁都拿到才动，拿不到抛 IntakeBusy、WriteBusy、StoreBusy。结果库还没有也先建出来、
    拿它的锁：不然撤回的同时开始的抽取会建库，用撤回以前切好的窗口调模型。"""
    data_dir = settings.require_data_dir()
    with intake_lock(data_dir), WriteLock(data_dir), ResultStore(store_dir, exclusive=True) as store:
        yield store


# ---------- 撤回 ----------


def withdraw(
    settings: Settings,
    library_name: str,
    *,
    packets: Sequence[str] = (),
    facts: Sequence[str] = (),
    sentences: Sequence[str] = (),
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
    records: Mapping[str, object] | None = None,
    refuse_mail_records: bool = False,
    moved: Sequence[str] = (),
) -> WithdrawReport:
    """撤回点名的包、事实、原文句。点名的有一个不在库里，抛 WithdrawError，什么都不动。

    moved（隔轮撤回给，D496、D500）：删了、挪了格的那条在旧包里、主人这一批别处还说着的那几句（批注跨来源挪了格，新格还说着；删了
    重写，新写的还说着）。照原文句撤，撤回记录的 cause 记 MOVED_CAUSE：不算点名
    撤回（不挡 Bot 以后原样复述），别的包里引用它的行不跟着标。早就单条撤回了的不动；包整包撤回着的也记上，以后解除整包撤回它不回来。

    一个都没点名（都是空的）：只清一遍（结果库、向量缓存、跟着标的引用），撤回中途断了这样接着清。
    records 是 export_records 导出的撤回记录：先记进账本，再撤回这个库里已经有的那些包和句子。refuse_mail_records（命令行的
    --import 给）：只装 src、记录里有这本账里邮件包的单句时先拒，什么都不动（和点名按句撤回一样，审阅减肥块 3 低 3）；恢复核对
    照旧导（演练不能拒）。
    """
    library = settings.library(library_name)
    store_dir, vectors_dir = default_dirs(settings, store_dir, vectors_dir)
    report = WithdrawReport(library_name)
    with _locked(settings, store_dir) as store:
        conn = open_ledger(library)
        try:
            report.recovered = reconcile_library(settings, library, conn).count(RECOVERED)
            now = iso(settings.now())
            if records is not None and refuse_mail_records and not mail_half_installed():
                mails = _mail_packets_in_records(conn, records)
                if mails:
                    raise WithdrawError(
                        f"撤回记录里有邮件包里的单句（{'、'.join(mails)}），这台没装邮件那一半（额外那一份），找不了复述和引用，"
                        "什么都没动：到两半都装的地方导"
                    )
            if records is not None:
                _import_records(conn, records, now, library_name)
            # 撤回记录里有、这本账里还没撤回的（刚导进来的，或者导进来以后中途断了的）：接着撤回
            pending, recorded = _pending_records(conn)
            plan = _resolve(conn, [*packets, *pending], facts, sentences, report, moved)
            plan.recorded = [sentence_id for sentence_id in recorded if sentence_id not in plan.sentences]
            plan.everything = records is not None or not (packets or facts or sentences or moved)
            report.facts_before, report.claims_before = _count(conn, "facts"), _count(conn, "fact_claims")
            with transaction(conn):
                _apply(conn, settings, plan, now, report)
            _forget_in_store(conn, store, report, now)
            _clean_soft(conn, settings, report)
            log_targets = _log_targets(conn)
            report.facts_after, report.claims_after = _count(conn, "facts"), _count(conn, "fact_claims")
        finally:
            conn.close()
        report.vectors_deleted = clean_vectors(settings, vectors_dir)
        # 问答日志最后清（D243 修补）：清不成只记下来，前面账本、结果库、向量这几步不受它连累
        report.query_log_deleted, report.query_log_problems = _clean_query_log(settings, library_name, *log_targets)
    # 明说才放（D387 ①，复审第 4 条）：里面原话撤回了，外面那份照旧在群里（独立的一份）：说一声，带上撤的命令。锁放了以后只读
    from javmem.application.governance.outward import still_out

    report.outward = still_out(settings, library_name, packets=report.packets, sentences=report.sentences)
    return report


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def _resolve(
    conn: sqlite3.Connection,
    packets: Sequence[str],
    facts: Sequence[str],
    sentences: Sequence[str],
    report: WithdrawReport,
    moved: Sequence[str] = (),
) -> _Plan:
    plan = _Plan()
    unknown: list[str] = []
    for sentence_id in dict.fromkeys(moved):  # 挪了格撤下来的：早就单条撤回了的不动，记录照旧
        row = _raw_row(conn, sentence_id)
        if row is None:
            unknown.append(sentence_id)
        elif row["withdrawn_at"] is None and sentence_id not in sentences:
            # 包整包撤回着的也记上（跟点名撤回的那条 reassert 一样）：不然以后解除整包撤回，挪走了的那句又回到旧格（D482 第十五节第 4 条）
            plan.moved.append(sentence_id)
    for packet_id in dict.fromkeys(packets):
        row = conn.execute(
            "SELECT revision, withdrawn_at FROM packets WHERE packet_id = ? AND state = 'current'", (packet_id,)
        ).fetchone()
        if row is None:
            withdrawn = conn.execute(
                "SELECT 1 FROM packets WHERE packet_id = ? AND withdrawn_at IS NOT NULL"
                " UNION ALL SELECT 1 FROM withdrawn_packets WHERE packet_id = ? LIMIT 1",
                (packet_id, packet_id),
            ).fetchone()
            (report.already if withdrawn else unknown).append(packet_id)
        elif row["withdrawn_at"] is not None:
            report.already.append(packet_id)
        else:
            plan.packets.append((packet_id, int(row["revision"])))
    for sentence_id in dict.fromkeys(sentences):
        row = _raw_row(conn, sentence_id)
        if row is None:
            unknown.append(sentence_id)
        elif row["withdrawn_at"] is not None or row["packet_withdrawn"] is not None:
            report.already.append(sentence_id)
            # 以前因为撤回别的包才跟着标上的，或者它的包撤回了：主人点名了，解除那个包时不跟着放回来
            plan.reassert.append(sentence_id)
        else:
            plan.sentences.append(sentence_id)
    for fact_id in dict.fromkeys(facts):
        # 点名的也可以是一条关系（R 开头，J4.4）：照事实一样撤回它的证据句，再删掉它
        relation = conn.execute("SELECT 1 FROM relations WHERE relation_id = ?", (fact_id,)).fetchone() is not None
        if not relation and conn.execute("SELECT 1 FROM facts WHERE fact_id = ?", (fact_id,)).fetchone() is None:
            unknown.append(fact_id)
            continue
        plan.facts.append(fact_id)
        found = [
            dict(row)
            for row in conn.execute(
                "SELECT sentence_id, packet_id, revision FROM relation_evidence WHERE relation_id = ? ORDER BY evidence_id"
                if relation
                else "SELECT sentence_id, packet_id, revision FROM evidence WHERE fact_id = ? ORDER BY evidence_id",
                (fact_id,),
            )
        ]
        if relation:
            found += _left_out(conn, fact_id)
        for evidence in found:
            row = _raw_row(conn, evidence["sentence_id"])
            if (
                row is not None
                and (row["packet_id"], row["revision"]) == (evidence["packet_id"], evidence["revision"])
                and row["withdrawn_at"] is None
                and row["packet_withdrawn"] is None
            ):
                plan.fact_sentences.append(evidence["sentence_id"])
    if unknown:
        raise WithdrawError(
            f"库里没有这些：{'、'.join(unknown)}（撤回中途断了的话，不写目标再跑一次 javmem withdraw 就接着清）"
        )
    mails = (
        _mail_packets(conn, [*plan.sentences, *plan.reassert, *plan.fact_sentences, *plan.moved])
        if not mail_half_installed()
        else []
    )
    if mails:  # 只装正式库那份（审阅减肥块 2 中 2）：按句、按事实撤回要照邮件那一半找复述、引用，做一半不如不做
        raise WithdrawError(
            f"点名的句子在邮件包里（{'、'.join(mails)}），这台没装邮件那一半（额外那一份），按句、按事实撤回找不了复述和引用，"
            "什么都没动：整包撤回（--packet），或者到两半都装的地方撤"
        )
    return plan


def _mail_packets_in_records(conn: sqlite3.Connection, records: Mapping[str, object]) -> list[str]:
    """撤回记录里的单句落在这本账里哪几个现行的邮件包里。照包号认，不看 message_id（审阅减肥块 4 低 4）：迁移 0011 以前在两半
    都装的地方撤的邮件单句，导出来 message_id 是空的；更老的导出没有这一栏。"""
    sentences = records.get("sentences")
    items = sentences if isinstance(sentences, list) else []
    wanted = {str(item.get("packet_id")) for item in items if isinstance(item, Mapping) and item.get("packet_id")}
    found = []
    for packet_id in sorted(wanted):
        row = conn.execute(
            "SELECT 1 FROM packets WHERE packet_id = ? AND state = 'current' AND channel = 'email'", (packet_id,)
        ).fetchone()
        if row is not None:
            found.append(packet_id)
    return found


def _mail_packets(conn: sqlite3.Connection, sentence_ids: Sequence[str]) -> list[str]:
    """这几句里在邮件包（channel 是 email）里的，它们的包号。"""
    found: set[str] = set()
    for sentence_id in dict.fromkeys(sentence_ids):
        row = conn.execute(
            "SELECT p.packet_id FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
            " WHERE s.sentence_id = ? AND p.channel = 'email'",
            (sentence_id,),
        ).fetchone()
        if row is not None:
            found.add(str(row[0]))
    return sorted(found)


def _left_out(conn: sqlite3.Connection, relation_id: str) -> list[dict[str, object]]:
    """这条关系的说法里 R05 从证据里去掉的 Bot 那几句（J4.6：L3 把 Bot 当场说错的那句和主人的纠正给成同一处，Bot 那句
    记在隔离表、payload 里有 claim_id）。按关系撤回时它们也算它的证据句：不然纠正那句撤了、Bot 那句留着，重抽时照 Bot
    那句又记回来。"""
    out: list[dict[str, object]] = []
    for (claim_id,) in conn.execute(
        "SELECT claim_id FROM relation_claims WHERE relation_id = ? ORDER BY claim_id", (relation_id,)
    ):
        for (payload,) in conn.execute(
            "SELECT payload FROM quarantine WHERE item_kind = 'relation_evidence' AND reason = ? AND instr(payload, ?) > 0"
            " ORDER BY quarantine_id",
            (ON_SPOT_REASON, json.dumps(claim_id, ensure_ascii=False)),
        ):
            data = json.loads(payload)
            evidence = data.get("evidence")
            if data.get("claim_id") == claim_id and isinstance(evidence, dict):
                out.append({name: evidence.get(name) for name in ("sentence_id", "packet_id", "revision")})
    return out


def _raw_row(conn: sqlite3.Connection, sentence_id: str) -> sqlite3.Row | None:
    """原文索引里的一句，连同它的包撤回了没有。原文索引里只有现行版本的句子。"""
    return conn.execute(
        "SELECT s.sentence_id, s.packet_id, s.revision, s.section_no, s.field, s.text, s.message_id, s.withdrawn_at,"
        " p.withdrawn_at AS packet_withdrawn"
        " FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        " WHERE s.sentence_id = ?",
        (sentence_id,),
    ).fetchone()


def _apply(conn: sqlite3.Connection, settings: Settings, plan: _Plan, now: str, report: WithdrawReport) -> None:
    """一个事务：标记、清账本里派生的东西、改回排队。"""
    writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
    requeue: set[str] = set()
    changed: set[str] = set()  # 内容少了的包：拿它当上文的后一包也要重抽
    because = repeats.withdraw_items(conn, plan.facts, now)  # 趁事实还在，记下点名撤回的是哪几条（D354）

    # 和撤回的包在同一个窗口里写过说法的包（邮件往来串一起写过）：窗口少了内容，要重抽。没有 L3 结果库也认得出
    requeue |= _window_mates(conn, packets={packet_id for packet_id, _ in plan.packets})
    # 接着它的后一包的第一个窗口照账本也认一遍（J5.6 复审 N1）：结果库里已经没有的（先单条撤回删过了、结果库删过），
    # _forget_in_store 认不出来
    mates = _ledger_windows(conn, {packet_id for packet_id, _ in plan.packets})
    for packet_id, revision in plan.packets:
        conn.execute(
            "UPDATE packets SET withdrawn_at = ? WHERE packet_id = ? AND withdrawn_at IS NULL", (now, packet_id)
        )
        conn.execute(
            "INSERT OR IGNORE INTO withdrawn_packets (packet_id, withdrawn_at) VALUES (?, ?)", (packet_id, now)
        )
        # 这个包的警告不用再提醒了；撤回以后又来的（withdrawn_resent）是以后的事
        conn.execute(
            "UPDATE patrol_warnings SET resolved_at = ? WHERE packet_id = ? AND resolved_at IS NULL", (now, packet_id)
        )
        writer.remove_revision(packet_id, revision)
        report.packets.append(packet_id)
        changed.add(packet_id)
    if mates:
        cleared, quarantined = writer.forget_windows(mates, claims=set(mates))
        report.cleared_claims += cleared
        report.cleared_quarantine += quarantined
    # 挂在别的包下面、payload 里写着这些包的句子编号的隔离行也删（判断 C 的判的经过记着发过去的每一行，L3 原样里有
    # 证据的编号）：结果库里没有那个窗口时的兜底，有窗口的 _forget_in_store 按窗口删（J5.6，判断 C 报告第 4 节第 8 条）。
    # 一批包合成一条，隔离表只扫一遍（--import 几十个包时不扫几十遍）
    for start in range(0, len(plan.packets), 50):
        part = [f'"{packet_id}#' for packet_id, _ in plan.packets[start : start + 50]]
        cursor = conn.execute(
            "DELETE FROM quarantine WHERE " + " OR ".join("instr(payload, ?) > 0" for _ in part), part
        )
        report.cleared_quarantine += max(cursor.rowcount, 0)

    # 点名的主题、发件人那一句：整封信一起撤回（D73 第 11 条）。早就撤回了的、主人又点名的也走一遍：记录的 cause 改成空
    # （点名撤回的）；是主题、发件人的，整封信照样一起撤回（以前的版本里同一个发件人别的信的邮件头会跟着标上，
    # 点它就是要撤那封信）。按事实撤回只撤证据那几句，不整封撤（D73 第 16 条）：证据里有主题、发件人那一句的，
    # 这封信别的句子留着，查询结果、窗口、账本里写成“[已撤回]”（raw_search、L1、mask_senders）
    base, report.mails = _whole_mails(conn, list(dict.fromkeys([*plan.sentences, *plan.reassert])))
    base = list(dict.fromkeys([*base, *plan.fact_sentences]))
    marked: list[str] = []
    for sentence_id in base:
        marked += mark_withdrawn(conn, sentence_id, now)
    for sentence_id in plan.moved:  # 挪了格撤下来的：cause 记 MOVED_CAUSE，不算点名撤回（D496）
        marked += mark_withdrawn(conn, sentence_id, now, cause=MOVED_CAUSE)
    for sentence_id in plan.recorded:  # 记录（连同它的 cause）早就有了：只标原文
        cursor = conn.execute(
            "UPDATE raw_sentences SET withdrawn_at = ? WHERE sentence_id = ? AND withdrawn_at IS NULL",
            (now, sentence_id),
        )
        if cursor.rowcount:
            marked.append(sentence_id)
    if marked:
        marked += _mark_followers(conn, settings, {sentence_id.split("#", 1)[0] for sentence_id in marked}, now, report)
    marked += _followers_left_over(conn, settings, now, report)
    marked += mark_quotes(conn, now)
    repeats.remember(
        conn, repeats.bot_names(settings), because
    )  # 趁原文句还在，记下指纹：以后到的包里 Bot 又说的认得出
    if (
        plan.everything
    ):  # 记录是导进来的，或者上一回断在半路：这本账里早就有的包，Bot 后来又说的那些也补上挡住（平常收件时挡，D343）
        more, again = settle_all(conn, settings, now, report)
        marked += more
        requeue |= again
        writer.check_withdrawn_items(now)  # 点名撤回过的事实，这本账里还有说法撑着的（D354）
    report.sentences = sorted(set(marked))
    rows = [_raw_row(conn, sentence_id) for sentence_id in report.sentences]
    proofs = [(row["sentence_id"], row["packet_id"], int(row["revision"])) for row in rows if row is not None]
    requeue |= _window_mates(conn, sentences=set(report.sentences))
    requeue |= writer.remove_sentences(proofs)
    masked = _masked_mails([row for row in rows if row is not None], report.mails)
    report.masked = sorted({f"{packet_id}#{section_no}" for packet_id, _, _, section_no, _ in masked})
    senders = {(packet_id, revision, mail) for packet_id, revision, mail, _, field in masked if field == "from"}
    requeue |= writer.mask_senders(senders)
    # 结果库里这封信的窗口（抬头写着发件人）要删：记下来，_forget_in_store 删完了才勾掉，中途断了再跑接着删
    conn.executemany(
        "INSERT OR IGNORE INTO masked_mails (packet_id, revision, message_id, masked_at) VALUES (?, ?, ?, ?)",
        [(packet_id, revision, mail, now) for packet_id, revision, mail in sorted(senders)],
    )
    changed |= {packet_id for _, packet_id, _ in proofs}
    requeue |= changed

    for fact_id in plan.facts:  # 点名的那条：证据句都撤回了，说法没了已经删了；冻结的也删，是主人点名的
        writer.delete_fact(fact_id)
    if plan.facts:  # 账上还有一字不差的另一条（模型换了个属性写，编号不一样）：也是它，一起挪走
        writer.check_withdrawn_items(now, plan.facts)
    report.facts = [
        fact_id
        for fact_id in plan.facts
        if conn.execute(
            "SELECT 1 FROM facts WHERE fact_id = ?1 UNION ALL SELECT 1 FROM relations WHERE relation_id = ?1",
            (fact_id,),
        ).fetchone()
        is None
    ]
    report.hidden = writer.hide_withdrawn(now)
    # 点名共享（H3.4）：原条的证据都撤回了，共享出去的那条的小包跟着撤回（藏起来、进待确认）。照撤回的包算，后面清结果库、
    # 向量、问答日志、同步主图都带着它
    report.shares = writer.follow_shares(now)
    report.packets += report.shares
    writer.drop_dead_ambiguities()
    requeue |= writer.realign_after_withdrawal()
    report.lapsed = sorted(set(writer.lapsed))
    if changed:
        requeue |= {
            row[0]
            for row in conn.execute(
                f"SELECT packet_id FROM packets WHERE state = 'current' AND continues IN ({_marks(changed)})",
                sorted(changed),
            )
        }
    report.requeued = _requeue(conn, requeue, now)
    report.copies_elsewhere = _copies_elsewhere(conn, base)
    forget_judgments(conn)  # 合并卡片上模型的看法，送过撤回了的句子的删掉（J3.6）


def _marks(items: Collection[object]) -> str:
    return ", ".join("?" for _ in items)


def _ledger_windows(conn: sqlite3.Connection, packets: Collection[str]) -> dict[str, set[str]]:
    """整包撤回这些包时，不靠结果库也认得出的要重抽的窗口（J5.6 复审 N1）：接着它们的后一包的第一个窗口（L2 拿上一包的
    末尾当上文的就是第一个），窗口编号 → 正文的包（就是后一包自己）。结果库里有这个窗口的，_forget_in_store 照结果库
    也会清一遍，清两遍不要紧。往来串一起写的、标注用了学来名字的、引用它原话的窗口，只认得出结果库里还有的。"""
    if not packets:
        return {}
    return {
        f"{packet_id}#w1": {packet_id}
        for (packet_id,) in conn.execute(
            f"SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL AND continues IN ({_marks(packets)})",
            sorted(packets),
        )
    }


def _window_mates(
    conn: sqlite3.Connection, *, packets: Collection[str] = (), sentences: Collection[str] = ()
) -> set[str]:
    """证据里有这些包、这些句子的说法是在哪几个窗口写的，这几个窗口里别的说法的证据都在哪些包。
    要在删说法之前算。"""
    if not packets and not sentences:
        return set()
    claims = [
        (row["window_id"], json.loads(row["proofs"]))
        for row in conn.execute("SELECT window_id, proofs FROM fact_claims")
    ]
    windows = {
        window_id
        for window_id, proofs in claims
        if any(proof["packet_id"] in packets or proof["sentence_id"] in sentences for proof in proofs)
    }
    return {str(proof["packet_id"]) for window_id, proofs in claims if window_id in windows for proof in proofs}


def _masked_mails(rows: Iterable[sqlite3.Row], whole: Collection[str]) -> set[tuple[str, int, str, int, str]]:
    """这次撤回了主题、发件人那一句、又没有整封撤回的信：(包号, 版本, message_id, 第几封, 哪个字段)。
    查询结果、窗口里这封信的主题、说话人写成“[已撤回]”，账本里的说话人跟着换（D73 第 16 条）。"""
    return {
        (row["packet_id"], int(row["revision"]), row["message_id"], int(row["section_no"]), row["field"])
        for row in rows
        if row["field"] in MAIL_WIDE_FIELDS
        and row["message_id"] is not None
        and f"{row['packet_id']}#{row['section_no']}" not in whole
    }


def _whole_mails(conn: sqlite3.Connection, sentence_ids: list[str]) -> tuple[list[str], list[str]]:
    """邮件的主题、发件人那一句跟着整封信走（查询结果的 email.subject、speaker，发给模型的“发件人”抬头），
    点到它们就连同这封信的每一句一起撤回。返回 (要标的句子, 整封撤回的信：包号#第几封)。"""
    expanded: list[str] = []
    mails: list[str] = []
    for sentence_id in sentence_ids:
        expanded.append(sentence_id)
        row = _raw_row(conn, sentence_id)
        if row is None or row["field"] not in MAIL_WIDE_FIELDS:
            continue
        mail = f"{row['packet_id']}#{row['section_no']}"
        if mail in mails:
            continue
        mails.append(mail)
        expanded += [
            found["sentence_id"]
            for found in conn.execute(
                "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND revision = ? AND section_kind = 'raw'"
                " AND section_no = ? ORDER BY seq",
                (row["packet_id"], row["revision"], row["section_no"]),
            )
        ]
    return list(dict.fromkeys(expanded)), mails


def _followers_in(conn: sqlite3.Connection, packet: Packet, now: str) -> list[str]:
    """一个包里，撤回了的句子的复述、引用它的行（L1 认的那些）也标上撤回，一直标到没有新的。原因照它跟的那一句写：跟着主人点名的是点名的，
    跟着别的（Bot 又说了一遍挡下的，D343）写同一个原因，那一句放回来时一起放回来；后一种不带走附件，附件是新的。"""
    packet_id = packet.header.packet_id
    marked: list[str] = []
    for _ in range(5):  # 复述的复述、引用复述的行；几轮就到头了
        withdrawn = withdrawn_lines(conn, packet_id)
        if not withdrawn:
            break
        more: dict[str, str | None] = {}
        named = {one for one, cause in withdrawn.items() if cause is None}
        for cause in (
            None,
            *sorted({cause for cause in withdrawn.values() if cause is not None}),
        ):  # 两样都跟着的算点名的
            mine = {one: why for one, why in withdrawn.items() if one in named or why == cause}
            if not mine:
                continue
            for line in (line for unit in normalize(packet, withdrawn=mine).units for line in unit.lines):
                if line.kind == WITHDRAWN and line.sentence_id not in withdrawn:
                    more.setdefault(line.sentence_id, cause)
        if not more:
            break
        for sentence_id, cause in more.items():
            marked += mark_withdrawn(conn, sentence_id, now, cause=cause)
    return marked


def _mark_followers(
    conn: sqlite3.Connection,
    settings: Settings,
    packet_ids: Iterable[str],
    now: str,
    report: WithdrawReport,
    failed: list[str] | None = None,
) -> list[str]:
    """这几包里复述、引用撤回内容的句子标上撤回，回标了的。归档读不了、没装邮件那一半的包跳过，记一条问题；给了 failed 的，
    这几包的包号也记进去（_followers_left_over 照它认哪几包没找成，审阅减肥块 5 低 3）。"""
    data_dir = settings.require_data_dir()
    marked: list[str] = []
    for packet_id in sorted(packet_ids):
        row = conn.execute(
            "SELECT archive_path FROM packets WHERE packet_id = ? AND state = 'current'", (packet_id,)
        ).fetchone()
        if row is None:
            continue
        try:
            packet = parse_packet((data_dir / row["archive_path"]).read_bytes(), filename=f"{packet_id}.md")
        except (OSError, Rejected):
            report.problems.append(f"{packet_id}：归档读不了，没找复述和引用")
            if failed is not None:
                failed.append(packet_id)
            continue
        try:
            marked += _followers_in(conn, packet, now)
        except MailNotInstalled as missing:  # 正式库不装邮件那一半，也没有邮件包；真碰上了照上面一样记一条
            report.problems.append(f"{packet_id}：{missing}，没找复述和引用")
            if failed is not None:
                failed.append(packet_id)
    return marked


def _followers_left_over(conn: sqlite3.Connection, settings: Settings, now: str, report: WithdrawReport) -> list[str]:
    """只装 src 收件时没找成复述、引用的那几版（巡检警告 followers_unmarked 还开着的，审阅减肥块 3 低 2）：接上了邮件那一半的
    地方，随便哪一回撤回（不写目标也行）补上，标完把警告关掉。还是没装就不动，警告照旧开着；这一包没找成的（归档读不了），
    警告也留着。"""
    if not mail_half_installed():
        return []
    rows = conn.execute(
        "SELECT DISTINCT w.packet_id FROM patrol_warnings AS w JOIN packets AS p ON p.packet_id = w.packet_id"
        " AND p.revision = w.revision AND p.state = 'current' WHERE w.kind = ? AND w.resolved_at IS NULL ORDER BY w.packet_id",
        (FOLLOWERS_UNMARKED,),
    ).fetchall()
    marked: list[str] = []
    for row in rows:
        failed: list[str] = []
        marked += _mark_followers(conn, settings, [row["packet_id"]], now, report, failed)
        if failed:  # 归档读不了这类，这一包没找成：警告留着，下回再补（审阅减肥块 4 低 1、块 5 低 3）
            continue
        conn.execute(
            "UPDATE patrol_warnings SET resolved_at = ? WHERE kind = ? AND packet_id = ? AND resolved_at IS NULL",
            (now, FOLLOWERS_UNMARKED, row["packet_id"]),
        )
    return marked


def quote_key(text: str) -> str:
    """比引用用的写法：压空白，去掉结尾的句末标点（“…ship on Nov 15.”和引用里的“…ship on Nov 15”是一句）。"""
    return normal_text(text).rstrip(_TRAILING)


def key_hash(key: str) -> str:
    """用稳定摘要关联撤回记录与原文。"""
    return hashlib.sha256(f"javmem-withdrawn-text\n{key}".encode("utf-8")).hexdigest()


def withdrawn_text_hash(key: str) -> str:
    """撤回了的话的指纹（withdrawn_texts.key_hash），key 是比引用用的写法。取包时拿它挡住撤回了的话：只在引用里
    看到过的话不能是撤回了的（D101）。"""
    return key_hash(key)


def _remember_texts(conn: sqlite3.Connection, texts: Mapping[str, str | None], now: str) -> None:
    """撤回了的话记下指纹（withdrawn_texts），原文彻底删除了、搬到新账本了也认得出引用它的行。点名撤回的盖过跟着标的。"""
    conn.executemany(
        "INSERT INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, ?, ?)"
        " ON CONFLICT (key_hash) DO UPDATE SET cause = CASE WHEN excluded.cause IS NULL THEN NULL ELSE cause END",
        [(key_hash(key), cause, now) for key, cause in texts.items()],
    )


# 撤回了的句子从两处找：单条撤回了的、撤回了的包里的（都不算引用行）。分两段，各走迁移 0018 的小索引：收件每收一个包
# 都要找一遍（mark_on_arrival），原来一条 OR 用不上索引，整张原文索引从头扫，库越大越慢（邮件导入报告第 22 条）。
# 第二段写 CROSS JOIN，先找撤回了的包、再按包号取句子，不然 SQLite 又会整张扫原文索引。第二段只要没单条撤回的，两段不重。
_WITHDRAWN_ROWS = (
    "SELECT s.id, s.packet_id, s.text, s.withdrawn_at, p.withdrawn_at AS packet_withdrawn, s.speaker, s.message_id FROM raw_sentences AS s"
    " JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
    " WHERE s.withdrawn_at IS NOT NULL AND s.quoted = 0"
    " UNION ALL"
    " SELECT s.id, s.packet_id, s.text, s.withdrawn_at, p.withdrawn_at, s.speaker, s.message_id FROM packets AS p"
    " CROSS JOIN raw_sentences AS s ON s.packet_id = p.packet_id AND s.revision = p.revision"
    " WHERE p.withdrawn_at IS NOT NULL AND s.withdrawn_at IS NULL AND s.quoted = 0"
)


def _withdrawn_texts(conn: sqlite3.Connection) -> tuple[dict[str, str | None], dict[str, str | None]]:
    """撤回了的话（不算引用行），按比引用用的写法：写法 → 是因为撤回哪个包才算撤回的（单条撤回的是 None，
    两样都有的算单条）。按原文索引的先后（id）排，和以前整张扫的时候一样（以前的先后是 SQLite 没有统计表时给的，
    javmem 不建统计表；现在自己排，有了统计表也不变）：同一句话记哪个包、截短了的引用对上哪一句，都看先后。

    因为别的包里撤回了才跟着标上的（Bot 又说了一遍挡下的、跟着它的复述，D343）照记录算到那个包头上，解除撤回那个包时一起放开。返回
    (全部, 不算这一种的)：记下来的指纹只记真撤回过的话，它们不是。"""
    texts: dict[str, str | None] = {}
    own: dict[str, str | None] = {}

    def add(found: dict[str, str | None], text: str, cause: str | None) -> None:
        found[text] = None if (text in found and found[text] is None) or cause is None else cause

    caused: dict[str, dict[tuple[str, str], str]] = {}
    for packet, mail, digest, why in conn.execute(
        "SELECT packet_id, message_id, sentence_hash, cause FROM withdrawn_sentences WHERE cause IS NOT NULL"
    ):
        caused.setdefault(packet, {})[mail, digest] = why
    for row in sorted(conn.execute(_WITHDRAWN_ROWS), key=lambda found: found["id"]):
        text = quote_key(row["text"])
        if len(text) < MIN_COPY_CHARS:
            continue
        why = None
        if row["withdrawn_at"] is not None and row["packet_id"] in caused:
            why = caused[row["packet_id"]].get((row["message_id"] or "", sentence_hash(row["speaker"], row["text"])))
        if why == MOVED_CAUSE and row["packet_withdrawn"] is None:
            continue  # 挪走撤的：主人这一批别处还说着（挪了格、删了重写），不算撤回了的话，别的包里引用它的行不跟着标（D496、D500）
        if row["withdrawn_at"] is None or why is not None and row["packet_withdrawn"] is not None:
            why = row["packet_id"]  # 整包撤回的
        elif why is not None:
            add(texts, text, why)
            continue
        add(texts, text, why)
        add(own, text, why)
    return texts, own


def _quoted_cause(
    text: str, withdrawn: Mapping[str, str | None], hashes: Mapping[str, str | None]
) -> tuple[bool, str | None]:
    """别的包里的一行引用，引的是不是撤回了的话：引的就是那一句（结尾的句末标点不算），或者是截短了的那一句
    （末尾 … 或者 ...），8 个字以上。比 L1 在同一个包里认得严：不然撤回一个大包，别的包里碰巧是它某一句一部分的
    引用都被标上。原文已经彻底删除了的、从别的账本导进来的，只有指纹（hashes），只认一字不差的。"""
    body = quote_body(text)
    truncated = False
    if body.endswith("…"):
        body, truncated = body[:-1], True
    elif body.endswith("..."):
        body, truncated = body[:-3], True
    key = quote_key(body)
    if len(key) < MIN_COPY_CHARS:
        return False, None
    if key in withdrawn:
        return True, withdrawn[key]
    digest = key_hash(key)
    if digest in hashes:
        return True, hashes[digest]
    if truncated:
        for whole, cause in withdrawn.items():
            if whole.startswith(key):
                return True, cause
    return False, None


def mark_quotes(
    conn: sqlite3.Connection, now: str, *, packet_id: str | None = None, revision: int | None = None
) -> list[str]:
    """别的包里引用撤回内容的行也标上撤回：引用行只是旧话重说。packet_id 给了就只看这个包这一版（收件时）。
    因为撤回一个包才标上的，记下是哪个包，解除撤回那个包时一起解除。"""
    withdrawn, own = _withdrawn_texts(conn)
    _remember_texts(conn, own, now)
    hashes = {row[0]: row[1] for row in conn.execute("SELECT key_hash, cause FROM withdrawn_texts")}
    if not withdrawn and not hashes:
        return []
    holders: set[str] = set()
    if packet_id is None:
        candidates = conn.execute(
            "SELECT s.sentence_id, s.text FROM raw_sentences AS s JOIN packets AS p"
            " ON p.packet_id = s.packet_id AND p.revision = s.revision"
            " WHERE s.quoted = 1 AND s.withdrawn_at IS NULL AND p.withdrawn_at IS NULL AND p.state = 'current' ORDER BY s.id"
        ).fetchall()
        # 正在当证据的引用行（只在引用里看到过的话，D101）：Outlook、网易那种不带 > 的、“>>”连写的，原文索引里 quoted
        # 是 0，也按原话标上撤回，不然从它抽出来的事实留着（第四轮审阅第 1 条）；引用时折了行、和原话一字不差对不上的，
        # 是撤回了的话的一部分也算（第 2 条）。别的不带 > 的引用行照旧不看（当不了证据：撤回了的话取包时挡着）
        holder_rows = conn.execute(
            "SELECT s.sentence_id, s.text FROM quote_holders AS h JOIN raw_sentences AS s"
            " ON s.sentence_id = h.sentence_id AND s.revision = h.revision JOIN packets AS p"
            " ON p.packet_id = s.packet_id AND p.revision = s.revision"
            " WHERE s.withdrawn_at IS NULL AND p.withdrawn_at IS NULL AND p.state = 'current' ORDER BY s.id"
        ).fetchall()
        # 写账时记下的回信的人插在引用里的话（第五轮第 53 条，copy_role 是 3）：是从引用里认出来的，撤回原话时一样标上
        # （第五轮审阅第 1 条）。和正在当证据的那一份一样，原话的一部分也算
        holder_rows += conn.execute(
            "SELECT s.sentence_id, s.text FROM raw_sentences AS s JOIN packets AS p"
            " ON p.packet_id = s.packet_id AND p.revision = s.revision"
            " WHERE s.copy_role = 3 AND s.withdrawn_at IS NULL AND p.withdrawn_at IS NULL AND p.state = 'current' ORDER BY s.id"
        ).fetchall()
        holders = {row["sentence_id"] for row in holder_rows}
        listed = {row["sentence_id"] for row in candidates}
        candidates += [row for row in holder_rows if row["sentence_id"] not in listed]
    else:
        candidates = conn.execute(
            "SELECT sentence_id, text FROM raw_sentences WHERE packet_id = ? AND revision = ? AND quoted = 1"
            " AND withdrawn_at IS NULL ORDER BY seq",
            (packet_id, revision),
        ).fetchall()
    blob = "\n".join(withdrawn) if holders else ""
    marked: list[str] = []
    for row in candidates:
        quoted, cause = _quoted_cause(row["text"], withdrawn, hashes)
        if not quoted and row["sentence_id"] in holders:
            quoted, cause = _inside_withdrawn(row["text"], withdrawn, blob)
        if quoted:
            marked += mark_withdrawn(conn, row["sentence_id"], now, cause=cause)
    return marked


def stale_quotes(conn: sqlite3.Connection) -> list[tuple[sqlite3.Row, str]]:
    """跟着别的标上撤回的引用行（引用、正在当证据的引用行、回信的人插在引用里的话；现行的、没撤回的包里的），引的话现在哪儿都不撤回了的：
    (那一行, cause)。放不放由调用方（repeats.quotes_back）。cause 是整包撤回着的那个包的不算：解除撤回那个包时照 cause 放（_release_followers）；
    别的都算：点名撤回过的事实编号、关系的键（3c 跟着标上的原话、Bot 照事实的文字又说的那句），没整包撤回的包号（Bot 又说了主人点名撤回过的那句，
    原因记的是原句所在的包，复审 review13 第 2 条）。引的话放回来的时候不一定在同一刻（那个包整包撤回着、别的包里同一句还撤着），所以放回来的、
    解除撤回的、不带目标的撤回都来全量查一遍（复审 review11）。

    判法和 mark_quotes 全量那一遍一样（复审 review13 第 1 条）：正在当证据的（quote_holders 里的、回信的人插在引用里的），不管是不是带 > 的
    引用行，引的是撤回了的那句中间一段也算引着；不然这边标、那边放，每一回都来回改排队。

    跟着同一包里撤着的那句标上的（L1 标它的规矩：那句里任何 4 个字以上的一截，normalize.withdrawn_quote），照 L1 的规矩再认一遍，那句还撤着
    就不放（_quotes_own_withdrawn；0.13.0 发版前复审第 2 条：原来只照 _quoted_cause 的严规矩认，只引了一截的认不出，一触发就整本放回来）。"""
    rows = conn.execute(
        "SELECT s.sentence_id, s.packet_id, s.revision, s.speaker, s.text, coalesce(s.message_id, '') AS mail, s.quoted,"
        " s.copy_role = 3 OR EXISTS (SELECT 1 FROM quote_holders AS h WHERE h.sentence_id = s.sentence_id AND h.revision = s.revision) AS holder"
        " FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        " WHERE s.withdrawn_at IS NOT NULL AND p.state = 'current' AND p.withdrawn_at IS NULL"
        " AND (s.quoted = 1 OR s.copy_role = 3 OR s.sentence_id IN (SELECT sentence_id FROM quote_holders))"
        " ORDER BY s.id"
    ).fetchall()
    found: list[tuple[sqlite3.Row, str]] = []
    for row in rows:
        record = conn.execute(
            "SELECT cause FROM withdrawn_sentences WHERE packet_id = ? AND message_id = ? AND sentence_hash = ?",
            (row["packet_id"], row["mail"], sentence_hash(row["speaker"], row["text"])),
        ).fetchone()
        if (
            record is not None
            and record[0] is not None
            and record[0] != MOVED_CAUSE
            and conn.execute(
                "SELECT 1 FROM withdrawn_packets WHERE packet_id = ?1 UNION ALL SELECT 1 FROM packets WHERE packet_id = ?1 AND withdrawn_at IS NOT NULL",
                (record[0],),
            ).fetchone()
            is None
        ):
            found.append((row, str(record[0])))
    if not found:
        return []
    withdrawn, _ = _withdrawn_texts(conn)
    hashes = {row[0]: row[1] for row in conn.execute("SELECT key_hash, cause FROM withdrawn_texts")}
    blob = "\n".join(withdrawn)
    return [
        (row, cause)
        for row, cause in found
        if not _quoted_cause(row["text"], withdrawn, hashes)[0]
        and not (row["holder"] and _inside_withdrawn(row["text"], withdrawn, blob)[0])
        and not _quotes_own_withdrawn(conn, row)
    ]


def _quotes_own_withdrawn(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """这一行引的，是不是它自己包里（同一版）还撤着的一句（L1 标它时的规矩：normalize.withdrawn_quote，那句里任何 4 个字以上的一截，一样的、
    截短了带 … 的都算）。只拿不是引用的那几句比：引用行之间不互相撑着，不然原话放回来以后，引了同一截的两行一直互相挡着。"""
    texts = {
        normal_text(str(text))
        for (text,) in conn.execute(
            "SELECT text FROM raw_sentences WHERE packet_id = ? AND revision = ? AND withdrawn_at IS NOT NULL AND quoted = 0"
            " AND coalesce(copy_role, 0) != 3 AND sentence_id NOT IN (SELECT sentence_id FROM quote_holders)",
            (row["packet_id"], row["revision"]),
        )
    }
    return bool(texts) and withdrawn_quote(row["text"], texts)


def _inside_withdrawn(text: str, withdrawn: Mapping[str, str | None], blob: str) -> tuple[bool, str | None]:
    """正在当证据的引用行（D101）是一句撤回了的话的一部分（引用时折了行），8 个字以上。原文彻底删除了的只有指纹，
    比不了（取包时按记下的 Message-ID、指纹挡）。blob 是撤回了的话用换行连起来的，先整个比一遍。"""
    key = quote_key(quote_body(text))
    if len(key) < MIN_COPY_CHARS or key not in blob:
        return False, None
    for whole, cause in withdrawn.items():
        if key in whole:
            return True, cause
    return False, None


def mark_on_arrival(conn: sqlite3.Connection, packet: Packet, now: str, names: Collection[str] = ()) -> list[str]:
    """收件收尾的那个事务里（intake._finish 调）：新来的这一版里，复述、引用撤回内容的句子标上撤回；Bot 又说了撤回过的话的
    也挡住（javmem.application.governance.repeats，D343；names 是别的 Bot 的名字）；以前挡下的，那会儿这句话在这一包里还算数的，放回来。

    换版本时单条撤回的句子按指纹标上了，可新版本里新加的复述、引用指纹对不上；撤回以后才到的包里引用撤回的话也是。
    不标的话原文层查得到，抽取时也会当上文发给模型。
    """
    packet_id = packet.header.packet_id
    settled = repeats.arrive(conn, now, names, packet_id)
    try:
        marked = _followers_in(conn, packet, now)
    except (
        MailNotInstalled
    ):  # 只装正式库那份、来了带撤回句的邮件包新版（审阅减肥块 2 中 1）：照收，和别的没用上的包一样等着；标复述
        marked = []  # 这一步做不了，记一条巡检警告，不让收件失败（不然归档换了、账本退回去，每一轮都卡在这里）
        add_warning(conn, kind=FOLLOWERS_UNMARKED, now=now, packet_id=packet_id, revision=packet.header.revision)
    marked += mark_quotes(conn, now, packet_id=packet_id, revision=packet.header.revision)
    _requeue(conn, _given_back(conn, settled, now), now)
    return settled.marked + marked


def settle_all(
    conn: sqlite3.Connection, settings: Settings, now: str, report: WithdrawReport
) -> tuple[list[str], set[str]]:
    """现行的包整个认一遍：Bot 又说了撤回过的话的挡住，不该挡了的放回来（javmem.application.governance.repeats）。返回 (标上的句子，连同跟着标的；要重抽的包)。"""
    settled = repeats.settle(conn, now, repeats.bot_names(settings))
    marked = settled.marked
    if marked:
        marked += _mark_followers(conn, settings, {sentence_id.split("#", 1)[0] for sentence_id in marked}, now, report)
    return marked, _given_back(conn, settled, now) | repeats.quotes_back(
        conn, now
    )  # 不带目标的撤回：引用行全量查一遍（复审 review11）


def _given_back(conn: sqlite3.Connection, settled: repeats.Settled, now: str) -> set[str]:
    """放回了句子的包：引着别的撤回了的话的那几行再标上；别的包里引着放回来的那几句的引用行，引的话哪儿都不撤回了的，放回来（复审 review11）。
    返回要改回排队的包。"""
    for packet_id in sorted(settled.requeue):
        row = conn.execute(
            "SELECT revision FROM packets WHERE packet_id = ? AND state = 'current'", (packet_id,)
        ).fetchone()
        if row is not None:
            mark_quotes(conn, now, packet_id=packet_id, revision=row[0])
    return settled.requeue | (repeats.quotes_back(conn, now) if settled.requeue else set())


def _copies_elsewhere(conn: sqlite3.Connection, sentence_ids: Sequence[str]) -> list[str]:
    """点名的句子在别的地方一字不差的、或者整句带着它的（不是引用）：转发、又说了一遍、回信主题里的“Re: 原主题”。
    8 个字以上的才报。不动，报出来让人看，要撤再点它们。"""
    found: set[str] = set()
    for sentence_id in dict.fromkeys(sentence_ids):
        row = conn.execute("SELECT text FROM raw_sentences WHERE sentence_id = ?", (sentence_id,)).fetchone()
        if row is None or len(row["text"]) < MIN_COPY_CHARS:
            continue
        found |= {
            copy["sentence_id"]
            for copy in conn.execute(
                "SELECT s.sentence_id FROM raw_sentences AS s JOIN packets AS p"
                " ON p.packet_id = s.packet_id AND p.revision = s.revision"
                " WHERE instr(s.text, ?) > 0 AND s.sentence_id != ? AND s.withdrawn_at IS NULL AND p.withdrawn_at IS NULL"
                " AND p.state = 'current'",
                (row["text"], sentence_id),
            )
        }
    return sorted(found)


def requeue_packets(settings: Settings, library: str, packet_ids: Collection[str]) -> bool:
    """别的命令要把几个写完了的包改回排队重抽（javmem extract 清包重发成 private 的旧版本时，预处理 B 用过旧版本里学来的
    名字的包）：拿写账的锁，拿不到（写账正在跑）返回 False，什么都不动；拿到了在一个事务里改，返回 True。"""
    try:
        lock = WriteLock(settings.require_data_dir())
    except WriteBusy:
        return False
    with lock:
        conn = open_ledger(settings.library(library))
        try:
            with transaction(conn):
                _requeue(conn, packet_ids, iso(settings.now()))
        finally:
            conn.close()
    return True


def _requeue(conn: sqlite3.Connection, packet_ids: Iterable[str], now: str) -> list[str]:
    """写完了的、标成 failed 的包改回排队（窗口少了内容，要用剩下的原文重抽、重写；failed 的原因跟着清掉，排队修）。
    撤回了的、private 不抽的不动。开始排队的时刻（queued_at，迁移 0029）：写完了的从 now 起算；failed 的取包时照样取，
    一直在排队，接着算。"""
    done = []
    for packet_id in sorted(set(packet_ids)):
        cursor = conn.execute(
            "UPDATE packets SET extraction = 'queued', extraction_note = NULL,"
            " queued_at = CASE WHEN extraction = 'failed' THEN queued_at ELSE ? END"
            " WHERE packet_id = ? AND state = 'current' AND withdrawn_at IS NULL AND extraction IN ('done', 'failed')",
            (now, packet_id),
        )
        if cursor.rowcount:
            done.append(packet_id)
    return done


def _caused_by_packets(conn: sqlite3.Connection) -> set[str]:
    """跟着撤回一个包才标上撤回的句子（别的包里引用它原话的行：withdrawn_sentences.cause 是那个包；主人点名撤回的
    cause 是空的）。这些句子所在的窗口算整包撤回带出来的（J5.6 审阅第 3 条）：写那几个窗口的时候，模型看得到撤回
    那包的原话。"""
    wanted: dict[str, set[tuple[str, str]]] = {}
    for row in conn.execute(
        "SELECT packet_id, message_id, sentence_hash FROM withdrawn_sentences WHERE cause IS NOT NULL"
    ):
        wanted.setdefault(row[0], set()).add((row[1], row[2]))
    found: set[str] = set()
    for packet_id in sorted(wanted):
        for row in conn.execute(
            "SELECT sentence_id, speaker, text, message_id FROM raw_sentences WHERE packet_id = ? AND withdrawn_at IS NOT NULL",
            (packet_id,),
        ):
            if covered(wanted[packet_id], row["message_id"], sentence_hash(row["speaker"], row["text"])):
                found.add(row["sentence_id"])
    # 同一条命令里主人又点名了这一行（记录的 cause 被点名改成了空）：照它引的话认，引的是撤回了的包里的话也算（复审第 3 条）
    quoted_rows = conn.execute(
        "SELECT sentence_id, text FROM raw_sentences WHERE withdrawn_at IS NOT NULL AND quoted = 1"
    ).fetchall()
    if quoted_rows:
        withdrawn, _own = _withdrawn_texts(conn)
        hashes = {row[0]: row[1] for row in conn.execute("SELECT key_hash, cause FROM withdrawn_texts")}
        for row in quoted_rows:
            quoted, cause = _quoted_cause(row["text"], withdrawn, hashes)
            if quoted and cause is not None:
                found.add(row["sentence_id"])
    return found


def withdrawn_in(conn: sqlite3.Connection) -> tuple[set[str], set[str], list[tuple[str, int, str]]]:
    """这个库里撤回了的包号、撤回了的句子。L3 结果库按这些清，所以上一次没清完的，这一次也清掉。

    第三样：发件人那一句撤回了、结果库还没清过的信（masked_mails，D73 第 16 条）。这封信的每一句也算：撤回以前存的
    窗口，抬头里写着发件人（长信后面几段的窗口清单里没有发件人那一句）。清过一次就勾掉，重抽以后的窗口写的是
    “[已撤回]”，以后不再删。"""
    packets = {row[0] for row in conn.execute("SELECT DISTINCT packet_id FROM packets WHERE withdrawn_at IS NOT NULL")}
    packets |= {row[0] for row in conn.execute("SELECT packet_id FROM withdrawn_packets")}
    sentences = {row[0] for row in conn.execute("SELECT sentence_id FROM raw_sentences WHERE withdrawn_at IS NOT NULL")}
    mails = [
        (row[0], int(row[1]), row[2])
        for row in conn.execute(
            "SELECT packet_id, revision, message_id FROM masked_mails WHERE store_cleaned_at IS NULL ORDER BY packet_id, message_id"
        )
    ]
    for packet_id, _revision, message_id in mails:  # 按信认，不按那一版：再跑以前包又重发了一版也找得到
        sentences |= {
            row[0]
            for row in conn.execute(
                "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND message_id = ?", (packet_id, message_id)
            )
        }
    return packets, sentences, mails


def _forget_in_store(conn: sqlite3.Connection, store: ResultStore, report: WithdrawReport, now: str) -> None:
    """先把要删的窗口的正文所在的包改回排队，再删结果库里的窗口：反过来的话，中间断了，再跑时结果库里已经没有这些窗口，
    只靠结果库才认得出的包就再也不会改回排队。发件人撤回了的信删完了才勾掉（masked_mails.store_cleaned_at）。

    改回排队的同一个事务里，账本里这些窗口写进来的也先清（J5.6）：隔离行都删；整包撤回带出来的窗口（拿撤回的包当上文的、
    往来串一起写的、标注用了从它学来的名字的、有跟着它标上撤回的引用行的）连别的包写的说法也删，下一次 extract、write
    照剩下的原文重抽回来。单条撤回带出来的窗口，别的说法留着等重抽（证据是别的句子）。"""
    report.store = True
    packets, sentences, mails = withdrawn_in(conn)
    # 放进去的现有关系：账本已经按剩下的内容改了名、删了别名，写着的名字、认出一头的别名对不上了的，用过它的窗口也算
    stale = stale_keys(conn, store)
    found = store.doomed_windows(
        packets=packets,
        sentences=sentences,
        extra={(key[0], key[1]) for key in stale},
        whole_sentences=_caused_by_packets(conn),
    )
    doomed = [(one.window_id, one.cache_key) for one in found]
    targets = {packet_id for one in found for packet_id in one.bodies}
    bodies: dict[str, set[str]] = {}
    for one in found:
        bodies.setdefault(one.window_id, set()).update(one.bodies)
    with transaction(conn):
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
        cleared, quarantined = writer.forget_windows(bodies, claims={one.window_id for one in found if one.whole})
        report.cleared_claims += cleared
        report.cleared_quarantine += quarantined
        more = _requeue(conn, targets, now)
    report.requeued = sorted(set(report.requeued) | set(more))
    report.store_windows = len(doomed)
    # 预处理 B（撤回的内容里学来的名字、“也叫”）、A、放进去的现有关系：出自撤回内容的、没有窗口的也删
    report.store_results = store.forget(doomed, packets=packets, sentences=sentences)
    store.forget_prer_keys(stale)  # 对不上账本的那几行（没有窗口的也算）
    if mails:
        with transaction(conn):
            conn.executemany(
                "UPDATE masked_mails SET store_cleaned_at = ? WHERE packet_id = ? AND revision = ? AND message_id = ?"
                " AND store_cleaned_at IS NULL",
                [(now, *mail) for mail in mails],
            )


# ---------- 抽之前放进去的现有关系：撤回以后照账本核一遍（从 javmem.application.extraction.prer 挪过来，D314 ③：放的那一半在额外那一份里，
# 删干净不靠它；_scope_key 和 prer 里那一份一样，这里不 import 它） ----------

_ScopeKey = tuple[tuple[str, ...], tuple[str, ...]]  # (分区, 敏感标记)，都排好序


def _scope_key(partitions: object, sensitive: object) -> _ScopeKey:
    return tuple(sorted(set(json.loads(str(partitions))))), tuple(sorted(set(json.loads(str(sensitive or "[]")))))


def stale_keys(conn: sqlite3.Connection, store: ResultStore) -> list[tuple[str, str, str, str, str]]:
    """撤回、彻底删除把账本改完以后调（账本已经按剩下的内容改了名、删了别名）：结果库里放过的那一段，写着的名字已经不是
    这个实体现在的名字、这个写法在账本里也没有看得到的出处了（实体没了也算），或者认出一头用的别名在那个可见范围里已经没有
    出处了的，这些行的键（窗口编号, 没加标注的指纹, 版本, context, notes_sha）。用过它们的窗口要删、要重抽：名字可能就出自
    撤回的内容。出处的快照会因为包重发、窗口重写而对不上，这里按账本现在的样子核，不靠快照。名字换了、旧的写法还有看得到的
    出处的（后来对上别名表的标准名、合并）不算：那个写法不是撤回的内容。没记下这些的旧行一律算。只读账本。"""
    from javmem.domain.extraction.merge import name_key  # 用到时才导入：merge 导入 extract

    names = {str(row[0]): str(row[1]) for row in conn.execute("SELECT entity_id, canonical_name FROM entities")}
    alive: set[tuple[str, str, _ScopeKey]] = set()
    for entity_id, key, partitions, sensitive in conn.execute(
        "SELECT DISTINCT a.entity_id, a.alias_key, p.partitions, p.sensitive FROM aliases AS a"
        " JOIN evidence AS v ON v.alias_id = a.alias_id"
        " JOIN packets AS p ON p.packet_id = v.packet_id AND p.revision = v.revision"
        " WHERE a.withdrawn_at IS NULL AND p.state = 'current' AND p.withdrawn_at IS NULL"
    ):
        alive.add((str(entity_id), str(key), _scope_key(partitions, sensitive)))
    alive_anywhere = {(entity_id, key) for entity_id, key, _ in alive}
    stale = []
    for row in store.prer_rows():
        key = (
            str(row["window_id"]),
            str(row["window_sha"]),
            str(row["version"]),
            str(row["context"]),
            str(row["notes_sha"]),
        )
        if not row["block"]:
            continue  # 一条都没放：没有名字
        try:
            entities = json.loads(row["entities"]) if row["entities"] else None
        except ValueError:
            entities = None
        if not isinstance(entities, dict):
            stale.append(key)  # 旧行（没记写着的名字）：照撤回连带算
            continue
        partitions, sensitive = entities.get("scope") or [[], []]
        scope: _ScopeKey = (tuple(sorted(partitions)), tuple(sorted(sensitive)))
        if any(
            str(entity_id) not in names
            or (names[str(entity_id)] != str(name) and (str(entity_id), name_key(str(name))) not in alive_anywhere)
            for entity_id, name in entities.get("shown") or []
        ):
            stale.append(key)
            continue
        if any(
            (str(entity_id), str(alias_key), scope) not in alive for entity_id, alias_key in entities.get("alias") or []
        ):
            stale.append(key)
    return stale


# ---------- 软变化判定的 soft.db（U3；以后要修.md“加关系隶属于”第 6 条） ----------
#
# verdicts 存着发给模型的题（前后几行原话打过码拼起来，还带着旧事实最后一次被说到的那一句）和原样的回复（引着原话）。
# 撤回以后，带着撤回句子的判定整条删：拿撤回的句子照发题时的写法（javmem.application.extraction.soft.verdicts.shown_text）写出来，在题和回复里
# 找。宁可多删：删了的判定，写账最后一步找不到就留在待确认里，下次 javmem soft judge 重判（花钱）。只认数据目录的
# soft/soft.db：写账最后一步只照它执行；javmem soft judge --store 指到别处的不清，用完自己删。

SOFT_MIN_CHARS = 6  # 撤回的句子去掉空白不到这么多字的不拿来比：“好的。”这类，比了会把别处一字不差的那几道题都带走


def _soft_dir(settings: Settings) -> Path:
    return settings.require_data_dir() / "soft"


def soft_texts(conn: sqlite3.Connection, settings: Settings) -> set[str]:
    """这个库里撤回了的句子（单条撤回的，加上撤回了的包的全部句子），照发题时的写法写出来的样子。按库里所有撤回了的
    东西算：上一次没清成的（判定正在跑），这一次接着清。"""
    from javmem.application.extraction.soft.verdicts import shown_text
    from javmem.domain.governance.redaction import load_patterns

    rows = conn.execute(
        "SELECT text FROM raw_sentences WHERE withdrawn_at IS NOT NULL"
        " UNION SELECT r.text FROM raw_sentences r JOIN packets p ON p.packet_id = r.packet_id AND p.revision = r.revision"
        " WHERE p.withdrawn_at IS NOT NULL"
    ).fetchall()
    patterns = load_patterns(settings.redaction_file)
    return {shown_text(str(row[0]), patterns) for row in rows if len("".join(str(row[0]).split())) >= SOFT_MIN_CHARS}


def soft_doomed(store: object, texts: Collection[str]) -> list[str]:
    """带着撤回句子的判定的键（题里有，或者回复里引着）。"""
    if not texts:
        return []
    return [
        key
        for key, request, output in store.verdict_texts()  # type: ignore[attr-defined]
        if any(text in request or text in output for text in texts)
    ]


def _clean_soft(conn: sqlite3.Connection, settings: Settings, report: WithdrawReport) -> None:
    """撤回：删 soft.db 里带着撤回句子的判定。软变化判定正在跑（拿着 soft.db 的锁）的不去抢，说一句，下一次接着清。"""
    from javmem.application.extraction.soft.verdicts import STORE_FILE, SoftStore, StoreBusy

    soft_dir = _soft_dir(settings)
    if not (soft_dir / STORE_FILE).is_file():
        return
    texts = soft_texts(conn, settings)
    if not texts:
        return
    try:
        soft = SoftStore(soft_dir, exclusive=True)
    except StoreBusy:
        report.problems.append(
            "软变化判定正在跑（它拿着 soft.db 的锁）：这一次没清 soft.db，等它跑完再撤回一次（不写目标也行）接着清"
        )
        return
    with soft:
        doomed = soft_doomed(soft, texts)
        if doomed:
            report.soft_deleted += soft.delete_verdicts(doomed)


def _log_targets(
    conn: sqlite3.Connection,
) -> tuple[set[str], set[str], set[tuple[str, int]], set[str]]:
    """问答日志照这些清：这个库里撤回了的包（包登记标了撤回的、彻底删除过的）、单条撤回了的句子，全部的（上一次没清成的
    这一次接着清）。和 qalog._withdrawn_now（拿到日志的锁以后照账本再核的那一步）认的是同一套。发件人撤回了、结果库还没清的
    信只给结果库用（_withdrawn_in）：信里别的句子不是撤回的内容。历史版本另按 `(packet_id, revision)` 返回，避免误删当前版本的查询日志。"""
    packets = {row[0] for row in conn.execute("SELECT DISTINCT packet_id FROM packets WHERE withdrawn_at IS NOT NULL")}
    packets |= {row[0] for row in conn.execute("SELECT packet_id FROM withdrawn_packets")}
    sentences = {row[0] for row in conn.execute("SELECT sentence_id FROM raw_sentences WHERE withdrawn_at IS NOT NULL")}
    revisions = {
        (str(row[0]), int(row[1]))
        for row in conn.execute("SELECT packet_id, revision FROM packets WHERE purged_at IS NOT NULL")
    }
    # 旧日志没有版本字段，只能按包号兜底清理。新日志由 qalog 按 packet_revisions 精确匹配。
    return packets, sentences, revisions, {packet_id for packet_id, _ in revisions}


def _clean_query_log(
    settings: Settings,
    library_name: str,
    packets: Collection[str],
    sentences: Collection[str],
    revisions: Collection[tuple[str, int]] = (),
    legacy_packets: Collection[str] = (),
) -> tuple[int | None, list[str]]:
    """撤回、彻底删除：这个数据目录里有过的每一本问答日志（D243 ③；不管这个进程配没配 JAVMEM_QUERY_LOG，照
    logs/query-log-files.json 记着的）里，这个库的、查回来的东西指着撤回内容的问答整行删掉（javmem.application.query.qalog.clean_logs）。
    packets、sentences 是这个库里全部撤回了的包和句子（上一次没清成的这一次接着清）。回 (删了几行, 没清成的)：没有问答日志的
    数据目录回 (None, [])。出了想不到的错也只记一句，不往外抛：账本那一半已经提交了，别的几步要照常做完。"""
    from javmem.application.query import qalog

    try:
        cleaned = qalog.clean_logs(
            settings,
            library_name,
            packets,
            sentences,
            revisions=revisions,
            legacy_packets=legacy_packets,
        )
    except Exception as error:  # noqa: BLE001 - 清日志出错不能让撤回停在半路（审阅 ②③ 第 2 条）
        return 0, [f"问答日志没清成（{type(error).__name__}）：再撤回一次（不写目标也行）接着清"]
    return cleaned.deleted, cleaned.problems


def _open_soft(settings: Settings) -> object | None:
    """彻底删除：先拿住 soft.db 的锁（没有 soft.db 的回 None）。判定正在跑的，什么都不删，抛 WithdrawError：
    原文删掉以后就比不出来哪几道题带着它了。"""
    from javmem.application.extraction.soft.verdicts import STORE_FILE, SoftStore, StoreBusy

    soft_dir = _soft_dir(settings)
    if not (soft_dir / STORE_FILE).is_file():
        return None
    try:
        return SoftStore(soft_dir, exclusive=True)
    except StoreBusy:
        raise WithdrawError("软变化判定正在跑（它拿着 soft.db 的锁）：等它跑完再彻底删除（这一次什么都没删）") from None


def _fact_texts(settings: Settings) -> set[str]:
    """这个数据目录两个账本里所有事实和说法的文字：向量缓存两个库共用，只删两边都不再用的。
    说法的文字也留着：整本重建时每处说法的文字都要向量，留着就不用再调向量服务。"""
    texts: set[str] = set()
    for library in settings.libraries():
        if not library.db_path.exists():
            continue
        conn = connect_readonly(library.db_path)
        try:
            texts |= {row[0] for row in conn.execute("SELECT content FROM facts UNION SELECT content FROM fact_claims")}
        finally:
            conn.close()
    return texts


def _relation_texts(settings: Settings) -> set[str]:
    """接着主图的库里，现在每条关系拿来算向量的那一句（javmem.application.graph.project 的 vector_text）：主图同步要用，清向量缓存时
    留着（J5.6；以前连关系的向量一起删了，以后整张重建、关系又变了都要重算）。撤回了的、名字变了的关系，旧的那一句
    不在里面，照样删。没接主图的库没算过关系的向量，不看。"""
    from javmem.application.graph.project import Projector

    texts: set[str] = set()
    for library in settings.libraries():
        if not library.db_path.exists():
            continue
        conn = connect_readonly(library.db_path)
        try:
            try:
                state = conn.execute("SELECT enabled FROM graph_state WHERE id = 1").fetchone()
            except sqlite3.OperationalError as error:
                if "no such table" in str(error):  # 旧账本（迁移 0026 以前）：没接过主图
                    continue
                raise  # 别的（锁着、坏了）照实往外报，和读事实的文字那一步一样，不当成没有关系把向量删了
            if state is None or not state[0]:
                continue
            projector = Projector(conn, settings.timezone)
            texts |= {
                item.vector_text
                for item in projector.relations(projector.all_ids("relation")).values()
                if item.vector_text
            }
        finally:
            conn.close()
    return texts


def clean_vectors(settings: Settings, vectors_dir: Path, *, vacuum: bool = False) -> int:
    """返回删了几条。vacuum 时整理没做完（有人正读着）抛 _IncompleteError。"""
    if not (vectors_dir / VECTOR_FILE).is_file():
        return 0
    keep = _fact_texts(settings) | _relation_texts(settings)
    deleted = 0
    with VectorCache(vectors_dir) as cache:
        for model in cache.models():
            deleted += cache.delete_unused(model, keep)
        if vacuum and not cache.vacuum():
            raise _IncompleteError("向量缓存")
    return deleted


# ---------- 撤回的记录：整本重建时搬到新账本 ----------


class WithdrawalRecords(TypedDict):
    """重建和备份恢复时保留的撤回指纹，不包含原句。"""

    schema: str
    library: str
    packets: list[dict[str, object]]
    sentences: list[dict[str, object]]
    texts: list[dict[str, str | None]]
    revisions: list[dict[str, object]]


def export_records(settings: Settings, library_name: str) -> WithdrawalRecords:
    """撤回的记录：撤回过的包号，单条撤回的句子的指纹（说话人加原句的 sha256，不带原文；邮件带着是哪一封信的
    message_id，对话包是空的），彻底删除过的每一版（revisions：包号、第几版、什么时候删的；单删替换下来的旧版本也在里面）。
    整本重建时导进新账本（revisions 导的时候不用：新账本收不到删掉了的归档）；恢复备份以后照它再删一遍
    （javmem restore-check，U2 丙）。旧账本先升到最新（不然没有 message_id 这一列）；这个库还没有账本的报配置错误，
    不建一本空的。"""
    library = settings.library(library_name)
    if not library.db_path.is_file():
        raise ConfigError(f"{library_name} 库还没有账本")
    open_ledger(library).close()
    conn = connect_readonly(library.db_path)
    try:
        packets = [
            {"packet_id": row["packet_id"], "withdrawn_at": row["withdrawn_at"], "purged_at": row["purged_at"]}
            for row in conn.execute(
                "SELECT packet_id, withdrawn_at, purged_at FROM withdrawn_packets ORDER BY packet_id"
            )
        ]
        stored = {}
        when = {}  # 什么时候撤回的：Bot 又说的只挡撤回以后的（D343）
        for row in [
            *conn.execute("SELECT key_hash, cause, withdrawn_at FROM withdrawn_texts"),
            *repeats.fingerprints(conn, repeats.bot_names(settings)),
        ]:
            stored[row[0]], when[row[0]] = row[1], row[2]
        for key, cause in _withdrawn_texts(conn)[1].items():  # 还没记下指纹的（以前的账本）现算
            digest = key_hash(key)
            stored[digest] = None if cause is None or stored.get(digest, cause) is None else cause
        texts = [
            {"key_hash": digest, "cause": cause, "withdrawn_at": when.get(digest)}
            for digest, cause in sorted(stored.items())
        ]
        sentences = [
            {
                "packet_id": row["packet_id"],
                "message_id": row["message_id"],
                "sentence_hash": row["sentence_hash"],
                "withdrawn_at": row["withdrawn_at"],
                "cause": row["cause"],
            }
            for row in conn.execute(
                "SELECT packet_id, message_id, sentence_hash, withdrawn_at, cause FROM withdrawn_sentences"
                " ORDER BY packet_id, message_id, sentence_hash"
            )
        ]
        revisions = [
            {"packet_id": row["packet_id"], "revision": int(row["revision"]), "purged_at": row["purged_at"]}
            for row in conn.execute(
                "SELECT packet_id, revision, purged_at FROM packets WHERE purged_at IS NOT NULL ORDER BY packet_id, revision"
            )
        ]
    finally:
        conn.close()
    return {
        "schema": RECORDS_SCHEMA,
        "library": library_name,
        "packets": packets,
        "sentences": sentences,
        "texts": texts,
        "revisions": revisions,
    }


def _import_records(conn: sqlite3.Connection, records: Mapping[str, object], now: str, library_name: str) -> None:
    """撤回的记录记进这本账（一个事务）。这本账里已经有、还没撤回的包和句子，_pending_records 找出来接着撤回。"""
    if records.get("schema") != RECORDS_SCHEMA:
        raise ConfigError(f"撤回记录的格式不对，要 {RECORDS_SCHEMA}")
    if records.get("library") not in (None, library_name):
        raise ConfigError(f"这份撤回记录是 {records.get('library')} 库的，不能导进 {library_name} 库")
    packets = records.get("packets")
    sentences = records.get("sentences")
    if not isinstance(packets, list) or not isinstance(sentences, list):
        raise ConfigError("撤回记录要有 packets、sentences 两个列表")
    texts = records.get("texts", [])
    if not isinstance(texts, list):
        raise ConfigError("撤回记录的 texts 要是列表")
    try:
        packet_rows = [(str(item["packet_id"]), str(item["withdrawn_at"]), item.get("purged_at")) for item in packets]
        text_rows = [
            (str(item["key_hash"]), item.get("cause"), str(item.get("withdrawn_at") or now)) for item in texts
        ]  # 老代码导的没写时刻
        # 这一版以前导出的没有 message_id：照旧挡整个包（宁可多挡）
        sentence_rows = [
            (
                str(item["packet_id"]),
                str(item.get("message_id") or ""),
                str(item["sentence_hash"]),
                str(item["withdrawn_at"]),
                item.get("cause"),
            )
            for item in sentences
        ]
    except (KeyError, TypeError):
        raise ConfigError("撤回记录里有一项缺字段") from None
    with transaction(conn):
        conn.executemany(
            "INSERT OR IGNORE INTO withdrawn_packets (packet_id, withdrawn_at, purged_at) VALUES (?, ?, ?)", packet_rows
        )
        conn.executemany(
            "INSERT INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, ?, ?)"
            " ON CONFLICT (key_hash) DO UPDATE SET cause = CASE WHEN excluded.cause IS NULL THEN NULL ELSE cause END,"
            " withdrawn_at = CASE WHEN key_hash LIKE 'item:%' THEN max(withdrawn_at, excluded.withdrawn_at) ELSE withdrawn_at END",
            text_rows,
        )
        conn.executemany(
            "INSERT OR IGNORE INTO withdrawn_sentences (packet_id, message_id, sentence_hash, withdrawn_at, cause)"
            " VALUES (?, ?, ?, ?, ?)",
            sentence_rows,
        )


def _pending_records(conn: sqlite3.Connection) -> tuple[list[str], list[str]]:
    """撤回记录里有、这本账里还没撤回的：撤回过的包号还是现行的包，指纹对得上、还没标的原文句。只有导进记录
    （中途断了的也算）才会这样：平常撤回、收件、解除撤回都是记录和标记一起改。返回 (包, 原文句)。"""
    packets = [
        row[0]
        for row in conn.execute(
            "SELECT w.packet_id FROM withdrawn_packets AS w JOIN packets AS p ON p.packet_id = w.packet_id"
            " WHERE p.state = 'current' AND p.withdrawn_at IS NULL ORDER BY w.packet_id"
        )
    ]
    wanted: dict[str, set[tuple[str, str]]] = {}
    for row in conn.execute("SELECT packet_id, message_id, sentence_hash FROM withdrawn_sentences"):
        wanted.setdefault(row[0], set()).add((row[1], row[2]))
    sentences: list[str] = []
    for packet_id in sorted(wanted):
        for row in conn.execute(
            "SELECT s.sentence_id, s.speaker, s.text, s.message_id FROM raw_sentences AS s JOIN packets AS p"
            " ON p.packet_id = s.packet_id AND p.revision = s.revision"
            " WHERE s.packet_id = ? AND s.withdrawn_at IS NULL AND p.withdrawn_at IS NULL AND p.state = 'current'"
            " ORDER BY s.id",
            (packet_id,),
        ):
            if covered(wanted[packet_id], row["message_id"], sentence_hash(row["speaker"], row["text"])):
                sentences.append(row["sentence_id"])
    return packets, sentences


# ---------- 解除撤回 ----------


def unwithdraw(settings: Settings, library_name: str, packets: Sequence[str], *, shared: bool = False) -> UndoReport:
    """解除撤回（packet-spec 第 10 节）：只按包。包重新排队，派生的东西要重抽、重写。撤回它时别的包里跟着标上的
    引用行（单条撤回的记录记着是因为它）一起解除，那些包也改回排队。彻底删除过的回不来。

    单条撤回的句子不解除：点名撤回的是主人定的。整本重建时导进来的撤回（新账本里没有包登记）也能解除，
    解除以后要再投一次原包才收得进来（resend）。

    点名共享的小包（H3.4，共享清单里记着的）不在这里解除：收回了的要重新共享，原条撤回、藏起来的由处理那条待确认放回来
    （javmem.share 用 shared=True 调这里，接着照共享清单重写说法）。不然小包回来了、说法没有，共享清单也对不上。
    """
    library = settings.library(library_name)
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        if not shared:
            found = [
                f"{packet_id}（共享 #{row[0]}）"
                for packet_id in dict.fromkeys(packets)
                for row in conn.execute("SELECT share_id FROM shares WHERE packet_id = ?", (packet_id,))
            ]
            if found:
                raise WithdrawError(
                    f"这些是点名共享的小包：{'、'.join(found)}。收回了的要重新共享（javmem share），原条撤回、藏起来的"
                    "处理那条待确认放回来（javmem review --decide）"
                )
        todo, unknown, purged, resend = [], [], [], []
        for packet_id in dict.fromkeys(packets):
            rows = conn.execute(
                "SELECT withdrawn_at, purged_at FROM packets WHERE packet_id = ?", (packet_id,)
            ).fetchall()
            record = conn.execute(
                "SELECT purged_at FROM withdrawn_packets WHERE packet_id = ?", (packet_id,)
            ).fetchone()
            if not rows and record is None:
                unknown.append(packet_id)
            elif any(row["purged_at"] is not None for row in rows) or (record is not None and record[0] is not None):
                purged.append(packet_id)
            elif any(row["withdrawn_at"] is not None for row in rows) or record is not None:
                todo.append(packet_id)
                if not rows:  # 整本重建时导进来的：新账本里没有包登记，只记在 withdrawn_packets
                    resend.append(packet_id)
        if unknown:
            raise WithdrawError(f"库里没有这些包：{'、'.join(unknown)}")
        if purged:
            raise WithdrawError(f"这些包彻底删除过了，回不来：{'、'.join(purged)}")
        now = iso(settings.now())
        with transaction(conn):
            requeue: set[str] = set()
            for packet_id in todo:
                # 现行的那一版真撤回过（不是只记在 withdrawn_packets 里：导进来的记录、包还没撤回）
                current = conn.execute(
                    "SELECT withdrawn_at FROM packets WHERE packet_id = ? AND state = 'current'", (packet_id,)
                ).fetchone()
                back = current is not None and current["withdrawn_at"] is not None
                conn.execute("UPDATE packets SET withdrawn_at = NULL WHERE packet_id = ?", (packet_id,))
                conn.execute("DELETE FROM withdrawn_packets WHERE packet_id = ?", (packet_id,))
                # 开始排队的时刻（queued_at，迁移 0029）：真撤回过的从解除这一刻起算，撤回的那一阵不算，撤回时本来就在
                # 排队的也一样；没真撤回过的照改回排队的规矩（写完了的从现在起算，failed、queued 的一直在排队）
                conn.execute(
                    "UPDATE packets SET extraction = 'queued', extraction_note = NULL,"
                    " queued_at = CASE WHEN ? OR extraction = 'done' THEN ? ELSE queued_at END"
                    " WHERE packet_id = ? AND state = 'current' AND extraction IN ('done', 'failed', 'queued')",
                    (back, now, packet_id),
                )
                requeue |= _release_followers(conn, packet_id)
                conn.execute("DELETE FROM withdrawn_texts WHERE cause = ?", (packet_id,))
            # 跟着点名撤回过的事实、关系标上的引用行，引的话在这个包里也有、这下哪儿都不撤回了的，放回来（复审 review11：3c 那句先放回来了、
            # 包还撤着，那一刻没放）
            requeue |= repeats.quotes_back(conn, now)
            if restored_packets := sorted(
                {*requeue, *todo}
            ):  # 拿它们当上文的后一包，窗口里又有上文了（跟着放回来的句子所在的包也算）
                requeue |= {
                    row[0]
                    for row in conn.execute(
                        f"SELECT packet_id FROM packets WHERE state = 'current' AND continues IN ({_marks(restored_packets)})",
                        restored_packets,
                    )
                }
            # 放回来的引用行里，引的是别的还撤回着的包、句子的，再标上（两个包里有同一句话时）；Bot 又说了一遍的也一样（D343）
            requeue |= {sentence_id.split("#", 1)[0] for sentence_id in mark_quotes(conn, now)}
            names = repeats.bot_names(settings)
            for packet_id in sorted({*requeue, *todo}):
                settled = repeats.arrive(conn, now, names, packet_id)
                if settled.marked:
                    _mark_followers(conn, settings, [packet_id], now, WithdrawReport(library_name))
                requeue |= _given_back(conn, settled, now)
            for packet_id in todo:
                repeats.released(conn, packet_id, now)
            _requeue(conn, requeue, now)
    return UndoReport(todo, resend)


def _release_followers(conn: sqlite3.Connection, cause: str) -> set[str]:
    """撤回 cause 这个包时，别的包里跟着标上的引用行：记录删掉，原文索引里指纹对得上、又没有别的记录的句子解除标记。
    返回这些句子所在的包（要重抽）。"""
    rows = conn.execute(
        "SELECT packet_id, message_id, sentence_hash FROM withdrawn_sentences WHERE cause = ?", (cause,)
    ).fetchall()
    conn.execute("DELETE FROM withdrawn_sentences WHERE cause = ?", (cause,))
    released: dict[str, set[tuple[str, str]]] = {}
    for row in rows:
        released.setdefault(row["packet_id"], set()).add((row["message_id"], row["sentence_hash"]))
    packets: set[str] = set()
    for packet_id in sorted(released):
        remaining = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT message_id, sentence_hash FROM withdrawn_sentences WHERE packet_id = ?", (packet_id,)
            )
        }
        for row in conn.execute(
            "SELECT id, speaker, text, message_id FROM raw_sentences WHERE packet_id = ? AND withdrawn_at IS NOT NULL",
            (packet_id,),
        ).fetchall():
            digest = sentence_hash(row["speaker"], row["text"])
            if covered(released[packet_id], row["message_id"], digest) and not covered(
                remaining, row["message_id"], digest
            ):
                conn.execute("UPDATE raw_sentences SET withdrawn_at = NULL WHERE id = ?", (row["id"],))
                packets.add(packet_id)
    return packets


# ---------- 彻底删除 ----------


class _IncompleteError(Exception):
    """整理没做完：有查询正读着，删掉的内容可能还在空页、日志里。"""


def purge(
    settings: Settings,
    library_name: str,
    packet_id: str,
    *,
    revision: int | None = None,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> PurgeReport:
    """彻底删除（02 p2：要求彻底删除时再物理删）。两种：

    - 不写 revision：撤回了的包，所有版本的归档文件、跳过的副本、原文索引里的句子都删掉。
    - 写 revision：替换下来的旧版本（或者撤回了的包的某一版），只删这一版的归档、跳过的副本和这一版在原文索引里的
      句子（packet-spec 第 10 节：旧版里有没打码的密钥，要用管理命令物理删除旧版）。现行的版本不能单独删。

    包登记的行留着（记下 purged_at），撤回过的包号还是不再收。冻结事实上指着删掉内容的证据也删掉。
    最后整理账本、L3 结果库、向量缓存的文件，删掉的内容不留在空页和日志里；有查询正读着、整理没做完的，记在
    incomplete 里，等查询结束再跑一次。再跑一次没事：早就删过的只再找一遍副本、原文句，再整理一遍。
    """
    library = settings.library(library_name)
    store_dir, vectors_dir = default_dirs(settings, store_dir, vectors_dir)
    report = PurgeReport(library_name, packet_id)
    with _locked(settings, store_dir) as store:
        conn = open_ledger(library)
        soft = None
        try:
            reconcile_library(settings, library, conn)
            rows = conn.execute("SELECT * FROM packets WHERE packet_id = ? ORDER BY revision", (packet_id,)).fetchall()
            record = conn.execute(
                "SELECT purged_at FROM withdrawn_packets WHERE packet_id = ?", (packet_id,)
            ).fetchone()
            if not rows and record is None:
                raise WithdrawError(f"库里没有这个包：{packet_id}")
            if not rows and revision is not None:
                raise WithdrawError(f"{packet_id} 在这本账里没有包登记（整本重建时导进来的），只能整包删跳过的副本")
            if revision is None:
                # 有包登记的看包登记：撤回记录导进来了、还没真撤回的（中途断了），也先撤回，不然派生的东西没清就删了原文
                if (rows or record is None) and not any(row["withdrawn_at"] is not None for row in rows):
                    raise WithdrawError(f"{packet_id} 还没撤回，先撤回再彻底删除")
                chosen = list(rows)
            else:
                chosen = [row for row in rows if row["revision"] == revision]
                if not chosen:
                    raise WithdrawError(f"{packet_id} 没有第 {revision} 版")
                if chosen[0]["state"] == "current" and chosen[0]["withdrawn_at"] is None:
                    raise WithdrawError("现行的版本不能单独删：先撤回整个包，或者等打包方重发新版本")
            targets = [row for row in chosen if row["purged_at"] is None]
            report.revisions = [int(row["revision"]) for row in targets]
            report.already = not targets and not (record is not None and record[0] is None and not rows)
            soft = _open_soft(settings)  # 软变化判定正在跑：抛 WithdrawError，这时候还什么都没删
            # 跳过的副本每次都找：删过以后打包方又重发的，收件照样跳过、放进 skipped/，再删一次就清掉
            report.files = _delete_archives(settings, library, packet_id, targets, revision=revision)
            if soft is not None:  # 原文句删掉以前：撤回时没清成的（判定正在跑），这里接着清
                report.soft_deleted = soft.delete_verdicts(soft_doomed(soft, soft_texts(conn, settings)))
            now = iso(settings.now())
            conn.execute("PRAGMA secure_delete = ON")  # 删的时候就把内容抹成 0
            with transaction(conn):
                _remember_texts(conn, _withdrawn_texts(conn)[1], now)  # 原文句删掉以前记下指纹：以后到的引用还认得出
                repeats.remember(conn, repeats.bot_names(settings))  # Bot 以后又说的也认得出（D343）
                if revision is None:
                    conn.execute(
                        "INSERT INTO withdrawn_packets (packet_id, withdrawn_at, purged_at) VALUES (?, ?, ?)"
                        " ON CONFLICT (packet_id) DO UPDATE SET purged_at = coalesce(purged_at, excluded.purged_at)",
                        (packet_id, now, now),
                    )
                # 只在引用里看到过的话（D101，第四轮审阅第 2、3 条）：删以前记下这些信的 Message-ID 和句子的指纹，
                # 回这些信的、引同一句话的引用，以后照样不当证据
                scope, params = (
                    ("packet_id = ?", (packet_id,))
                    if revision is None
                    else ("packet_id = ? AND revision = ?", (packet_id, revision))
                )
                conn.execute(
                    "INSERT OR IGNORE INTO purged_mails (message_id, purged_at) SELECT DISTINCT message_id, ? FROM raw_sentences"
                    f" WHERE {scope} AND message_id IS NOT NULL",
                    (now, *params),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO purged_copies (copy_key, purged_at) SELECT DISTINCT copy_key, ? FROM raw_sentences"
                    f" WHERE {scope} AND copy_key IS NOT NULL",
                    (now, *params),
                )
                # 原文句每次都删：整包删的删这个包的全部，单删一版的删这一版的（现行那一版在原文索引里）
                if revision is None:
                    cursor = conn.execute("DELETE FROM raw_sentences WHERE packet_id = ?", (packet_id,))
                else:
                    cursor = conn.execute(
                        "DELETE FROM raw_sentences WHERE packet_id = ? AND revision = ?", (packet_id, revision)
                    )
                report.sentences = max(cursor.rowcount, 0)
                for row in targets:
                    conn.execute(
                        "UPDATE packets SET purged_at = ?, entities = '[]' WHERE packet_id = ? AND revision = ?",
                        (now, packet_id, row["revision"]),
                    )
                for row in chosen:
                    conn.execute(
                        "DELETE FROM quarantine WHERE packet_id = ? AND revision = ?", (packet_id, row["revision"])
                    )
                    conn.execute(
                        "DELETE FROM evidence WHERE alias_id IS NOT NULL AND packet_id = ? AND revision = ?",
                        (packet_id, row["revision"]),
                    )
                writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
                report.hidden = writer.hide_withdrawn(now)
                forget_judgments(conn)
            conn.execute("INSERT INTO raw_fts (raw_fts) VALUES ('optimize')")  # 全文索引里删掉的词条合并掉
            conn.execute("INSERT INTO raw_norm_fts (raw_norm_fts) VALUES ('optimize')")
            if not vacuum(conn):
                report.incomplete.append("账本")
            purged = {(packet_id, int(row["revision"])) for row in chosen}
            # 放进去的现有关系：账本删完了以后写着的名字、认出一头的别名对不上了的，用过它的窗口也删、也改回排队
            stale = stale_keys(conn, store)
            extra = {(key[0], key[1]) for key in stale}
            doomed, _ = (
                store.doomed(packets={packet_id}, extra=extra)
                if revision is None
                else store.doomed(revisions=purged, extra=extra)
            )
            # 预处理 B：别的包的标注里用了这几个版本里学来的名字的，先改回排队重抽，再删窗口（和撤回一样的先后）
            _, noted = (
                store.doomed_by_notes(packets={packet_id}, extra=extra)
                if revision is None
                else store.doomed_by_notes(revisions=purged, extra=extra)
            )
            if noted:
                with transaction(conn):
                    report.requeued = _requeue(conn, noted, now)
            report.store_windows = len(doomed)
            # 预处理 B（从这个包、这几个版本学来的名字、“也叫”）、A、放进去的现有关系：没有窗口的也删
            if revision is None:
                report.store_results = store.forget(doomed, packets={packet_id})
            else:
                report.store_results = store.forget(doomed, revisions=purged)
            store.forget_prer_keys(stale)
            if not store.vacuum():
                report.incomplete.append("L3 结果库")
            if soft is not None and not soft.scrub():  # 删过的判定不留在空页、日志里
                report.incomplete.append("soft.db")
            log_targets = _log_targets(conn)
        finally:
            if soft is not None:
                soft.close()
            conn.close()
        try:
            report.vectors_deleted = clean_vectors(settings, vectors_dir, vacuum=True)
        except _IncompleteError as error:
            report.incomplete.append(str(error))
        report.query_log_deleted, report.query_log_problems = _clean_query_log(settings, library_name, *log_targets)
    if revision is None:
        # 点名共享（H3.4，主人 12-09 第 2 件）：彻底删除的是共享的小包，共享清单那一行的字抹掉；是某条藏着、还没定的共享的
        # 原条证据所在的包，那条共享的小包也彻底删除。锁都放了以后做（彻底删除小包自己要拿锁）
        from javmem.application.governance.share import after_purge

        report.shares = after_purge(settings, library_name, packet_id, store_dir=store_dir, vectors_dir=vectors_dir)
    # 明说才放（D387 ①）：删的是放出去的小包，放出清单那一行的字抹掉；删的是里面原话所在的包（只删一版的只算那一版，复审 5-4），
    # 还没放出去的取消；还放在群里的、跟着取消了的写进报告（复审第 4 条）
    from javmem.application.governance.outward import after_purge as outward_after_purge

    report.outward = outward_after_purge(settings, library_name, packet_id, revision=revision)
    return report


def vacuum(conn: sqlite3.Connection) -> bool:
    """整理库文件、清日志。有查询正读着（还开着读事务）时做不完，返回 False。"""
    try:
        conn.execute("VACUUM")
    except sqlite3.OperationalError:
        return False
    busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    return busy == 0


def _delete_archives(
    settings: Settings,
    library: Library,
    packet_id: str,
    targets: Sequence[sqlite3.Row],
    *,
    revision: int | None,
) -> list[str]:
    """删归档文件：要删的每个版本的，以及 skipped/ 里这个包（整包删时每一版，单删一版时这一版）的副本。
    跳过的副本按包头认，名字可能加了 _2。"""
    data_dir = settings.require_data_dir()
    paths = [data_dir / row["archive_path"] for row in targets]
    skipped = library.archive / "skipped"
    if skipped.is_dir():
        for entry in sorted(os.scandir(skipped), key=lambda item: item.name):
            if not entry.is_file(follow_symlinks=False) or not entry.name.startswith(packet_id):
                continue
            try:
                header = parse_packet(Path(entry.path).read_bytes(), filename=f"{packet_id}.md").header
            except (OSError, Rejected, ValueError):
                continue  # 读不出包头的不认，不删
            if header.packet_id == packet_id and (revision is None or header.revision == revision):
                paths.append(Path(entry.path))
    removed = []
    for path in paths:
        if path.exists():
            _remove_file(path)
            removed.append(path.relative_to(data_dir).as_posix())
    return removed


def _remove_file(path: Path) -> None:
    """归档是只读的，Windows 上只读文件删不掉，先改回可写。"""
    try:
        os.chmod(path, 0o600)
        os.unlink(path)
    except FileNotFoundError:
        pass
