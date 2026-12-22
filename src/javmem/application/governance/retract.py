"""隔轮撤回（D482，主人 12-20 点的卡「隔轮撤回现在做」；意思照 D456 甲）：1.2 包里的撤回、改正，目标是以前投过的包的，照撤回单撤。

主人在 Obsidian 页底写的批注收进来以后又删了、改了，收件程序出 retract、correct，指着以前那条（1.2 包号 + record_id）。一批里的
convert12 当场就删（目标不进包）；隔了几轮的，convert12 给了 --refs 时认出目标当初写成了哪一句（_resolve_elsewhere），feed12 补上每一版
那个 1.2 包当初投成的新包号，写成撤回单，放进数据目录的 retract\\<来源>\\（测试库是 retract-test\\）。一条撤回、改正指着的一条一张
单子（单子名照撤回那条和它指着的那条算：一条指着几条的，一条一张，D482 复审第 2 条）。单子里 versions 是目标那条连同它一路改过来的
每一版（改了再删、改了又改，复审第 1 条），每一版：投成的新包号、说话人、说话时刻（到分钟）、那一句每一小句的指纹、要撤的小句指纹。
只有编号、时刻、指纹，没有原话。

javmem retract（一轮里收件以后、抽取以前跑；手动也能跑）照单撤：

- **只撤同一来源的：** 单子放在哪个来源底下，单子写的来源、每一版的新包号（包号带来源：时刻_来源[_n]）、账本里那个包登记的来源都
  得是它；没登记的来源整张不认。
- **只撤那一句（复审第 3 条）：** 一个 1.2 包可能拆成了几个新包。每一版先在它那几个新包的现行版本里认那一句：同一个说话人、同一个
  说话时刻、连着的那几小句一字不差（指纹带说话人，javmem.infrastructure.storage.raw_index.sentence_hash）。认出来的都在一个新包里才算（同一包里一样的话
  withdraw 本来就一起标，挑哪一处都一样），在不止一个新包里认出来的挪进 _failed（ambiguous），不猜；一处都没有的挪进 _failed
  （unmatched）。认准了那一句，再撤它里面要撤的那几小句（改正：convert12 已经减掉了这一批里同一个来源、同一个人还说着的；删了的整条
  在单子上，这一批还说着的在 moved 里，D500）。别的新包里
  一样的话不跟着撤：跟手动 javmem withdraw --sentence 点那几句一样。没撤成的要撤就手动撤。
- **跟手动点名撤回不一样的一处（D496）：** 要撤的小句，同一个新包里同一个人另有一处没撤的一字不差的同一句（另一条还在的批注里也写着
  “待跟进。”），这一句先不撤：撤回记录是照“这个包、这个人、这句话”记的，撤一处两处都没了，主人删的是这一条，还在的那条里的话不该
  跟着没。记个数（spared），打一行，不算要看的；单子挪进 _kept，等同一包里那一条也删了（那一回的单子、这一回别的单子要撤它），两处
  一起撤，_kept 里那张挪进 _done。
- **能认准的先撤（复审二第 2 条）：** 每一版各认各的。认准了的这一回就撤；还在等包的那几版留在队里，单子改成只剩它们（办完的那几版
  连撤了哪几句记进单子的 done）；对不上、认不准在哪一包的那几版另成一张挪进 _failed（都对不上的整张挪进去），不叫一版拖住整张。
- **挪了格、删了重写的（D496、D500）：** 批注跨来源挪了格（旧格撤回、新格新写），旧格那一份整条撤，谁看得见照新格走（D470）；删了的
  那条同一回又写了同样的话（同一个来源也算，D500），旧包里那一份也整条撤。这一批别处还说着的那几句（单子那一版的 moved）交给
  withdraw(moved=…)，撤回记录的 cause 记 MOVED_CAUSE：不算点名撤回，不记 Bot 比对的指纹，Bot 以后原样
  复述不挡，别的包里引用它的行不跟着标。
- **撤法：** 别的交给 withdraw(sentences=…)，跟主人手动点名撤回一句一模一样（D456 甲、D482 第 1 件）：同一包里同一个人一字不差的话、
  复述、引用跟着标，记指纹以后 Bot 原样又说的挡住，派生的说法删掉，冻结的证据没了进待确认（第 3 件，照旧问他），共享跟着原条，
  清结果库、向量、问答日志。早就点名撤回了的不再点（再点也不多撤），也不算进 50 句。撤完的单子挪进 _done（连撤了哪几句的编号）。
- **目标包还没收进来：** 单子留在队里，每回再看；收进来那一轮（收件以后、抽取以前）就撤。等了 3 天巡检报（第 5 件，retract_waiting）。
- **整包撤回过：** 照点名撤回把这几句也记上（withdraw 的“早就撤回了、主人又点名”那条路），挪走撤的那几句照 MOVED_CAUSE 记上：以后
  解除整包撤回，它们都不回来。
  **彻底删除过：** 没东西可撤，算办完（purged）。**整包撤回着、一直没收进来的（整本重建以后常见，D508）：** 收进来的新包里都没有这一句、
  有新包整包撤回着没收进来的，单子留在队里等它解除撤回、重投回来（parked），回来那一轮收件以后、抽取以前照常认、照常撤，D496 ②、moved
  都照常。这会儿什么都不记：包不在账本里，看不到同一包里另一条还在的批注，当场记点名撤回会把它里面一样的小句一起撤掉，单句撤回又退不回来
  （以前这样记，复审二第 5 条）。包一直不回来的，单子就一直等着：不报错、不进 _failed、不报巡检；javmem retract --list 数得出几张、各等了
  多久。
- **要撤的不同的话 50 句以上的先压着**（第 6 件；同一句话在几个老包里各有一份的只算一句，复审二第 1 条）：挪进 _held，巡检报；看过了
  javmem retract --approve 单子名 放行。压着的那几处不算“也是删掉的”：同一回别的单子要撤同一包里同一句的照 D496 先不撤（第十五节第 4 条）。
- **看过了不撤（复审第 7 条）：** javmem retract --dismiss 单子名，队里、_failed、_held 里的都行，挪进 _done 留痕（dismissed）。
- **别的在跑（拿不到收件、写账、结果库的锁）：** 单子都留着，下一回再撤，退出码 3。留在队里的单子记上这一回怎么了（last），巡检照它
  分开报：最近一回被占着的报 retract_busy，等包的报 retract_waiting（复审第 7 条）。
- **单子挪不动（被别的程序开着、盘满）：** 留在原地，报出来，下一回再看（复审第 8 条）；撤过的那几句早就点名撤回了，不会再撤一遍；
  挪走撤的那几句下一回照旧是挪走撤的，不当点名撤回再点一遍（0.13.0 发版前复审第 4 条；撤完以后进程没了、单子留在队里的也一样）。

巡检照队列的样子报（javmem.application.operations.patrol 调 patrol_items）：等了 3 天以上的、_failed 里的、_held 里的；等包解除撤回的不报（D508：不加新的
巡检种类，--list 看）。都是现在的样子，处理掉（放行、--dismiss）就不报了，不能标。撤回记录在账本里，整本重建照旧导出、导进；
队里还没办的单子在数据目录里，重建以后接着办。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TypeGuard, cast

from javmem.application.extraction.write import WriteBusy
from javmem.application.intake.intake import IntakeBusy
from javmem.domain.intake.sources import SOURCE_ID, Registry, load_registry
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.infrastructure.storage.raw_index import sentence_hash
from javmem.infrastructure.storage.store import StoreBusy
from javmem.shared.runtime.config import PROD, ConfigError, Library, Settings
from javmem.shared.runtime.timeutil import epoch, iso, parse_aware

SLIP_SCHEMA = "javmem-retract/1"
MAX_SENTENCES = 50  # 一张单子要撤这么多句以上的先压着（D482 第 6 件）
WAIT_DAYS = 3  # 目标包等这么多天还没来，巡检报（D482 第 5 件）
DONE_DIR, FAILED_DIR, HELD_DIR = "_done", "_failed", "_held"  # 来源编号只有小写字母、数字、连字符：下划线开头的撞不上
# 撤完了、有几句先不撤（同一包里另一条还在的批注也写着，D496）的单子：等那一条也删了一起撤，撤了挪进 _done。不算要看的，巡检不报
KEPT_DIR = "_kept"

# 一张单子这一回怎么了
WITHDRAWN = "withdrawn"  # 撤了（连同早就撤回了、主人又点名的；要撤的早就点名撤回了的，什么都不用再撤，也算）
PURGED = "purged"  # 目标包彻底删除过：没东西可撤，算办完
WAITING = "waiting"  # 目标包还没收进来：留在队里
# 一版的样子：新包整包撤回着、一直没收进来，等它解除撤回、重投回来（D508）。留在队里的单子等的都是这种的，last.status 记它：巡检不报，
# --list 数得出几张、从什么时候起等的（last.since）
PARKED = "parked"
FAILED = "failed"  # 挪进 _failed（原因见 reason）
HELD = "held"  # 要撤的太多，挪进 _held 等人看
BUSY = "busy"  # 别的拿着锁：留在队里，下一回再撤
DISMISSED = "dismissed"  # 看过了不撤（--dismiss）：挪进 _done 留痕；reason 写原来在哪（_failed、_held，队里的不写）
# 挪进 _failed 的原因
UNMATCHED = "unmatched"  # 包在，那一句对不上
AMBIGUOUS = "ambiguous"  # 那一句在不止一个新包里一字不差（同一个人、同一分钟）：不猜
OTHER_SOURCE = "other_source"  # 目标包不是这个来源的，或者来源没登记
BAD_SLIP = "bad_slip"  # 单子读不了、写法不对

PATROL_WAITING, PATROL_BUSY = "retract_waiting", "retract_busy"
PATROL_FAILED, PATROL_HELD = "retract_failed", "retract_held"
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_ITEM_KEYS = ("source", "operation", "package_id", "record_id", "target_package", "target_record")
_VERSION_KEYS = ("target_package", "target_record", "packets", "speaker", "said_at", "line", "digests", "kept")


def queue_dir(library: Library) -> Path:
    """撤回单的队列：数据目录下 retract\\（正式库）、retract-test\\（测试库），跟收件目录挨着。"""
    return library.inbox.parent / ("retract" if library.name == PROD else "retract-test")


def slip_name(package_id: str, record_id: str, target_package: str, target_record: str) -> str:
    """一条撤回、改正指着的一条一张单子：名字照（1.2 包号、record_id、目标包号、目标 record_id）算。同一条再写一遍是覆盖，不会多出
    一张；一条指着几条的，一条一张，不互相盖掉（D482 复审第 2 条）。"""
    readable = re.sub(r"[^A-Za-z0-9._-]", "_", package_id)[:60]
    digest = hashlib.sha256("\n".join((package_id, record_id, target_package, target_record)).encode()).hexdigest()[:12]
    return f"{readable}-{digest}.json"


def deliver_slip(queue: Path, item: Mapping[str, object], *, made_by: str, now: datetime) -> Path:
    """写一张撤回单（feed12 用）：item 是 convert12 报告里 retractions 的一项，每一版都补上了 packets（那个 1.2 包当初投成的新包号）。
    先写 .tmp 再改名（跟投包一样），返回写成的文件。"""
    source = str(item["source"])
    if not SOURCE_ID.fullmatch(source):
        raise ValueError(f"来源编号不对：{source}")
    folder = queue / source
    temporary = folder / ".tmp"
    temporary.mkdir(parents=True, exist_ok=True)
    versions = item["versions"]
    assert isinstance(versions, list)
    slip = {
        "schema": SLIP_SCHEMA,
        **{key: item[key] for key in _ITEM_KEYS},
        "versions": [
            {**{key: version[key] for key in _VERSION_KEYS}, "moved": list(version.get("moved") or [])}
            for version in versions
        ],
        "made_by": made_by,
        "created_at": iso(now),
    }
    name = slip_name(*(str(item[key]) for key in ("package_id", "record_id", "target_package", "target_record")))
    path = temporary / name
    path.write_text(json.dumps(slip, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(path, folder / name)
    return folder / name


@dataclass
class SlipResult:
    """一张单子这一回怎么了。只有编号、数，不抄原文。"""

    source: str
    name: str
    status: str
    reason: str | None = None
    sentences: list[str] = field(default_factory=list)  # 撤了的（交给 withdraw 的）句子编号
    words: int | None = None  # 这些句子里不同的话（说话人加原话）有几句：50 句照它数（D482 复审二第 1 条）
    left: int | None = None  # 还有几版等包，单子改成只剩它们，留在队里（复审二第 2 条）
    parked: int | None = None  # 其中几版的新包整包撤回着、一直没收进来：等它解除撤回、重投回来（D508）
    moved: int | None = (
        None  # 撤了的里面有几句是这一批别处还说着的（挪了格、删了重写；照 MOVED_CAUSE 撤，不挡 Bot 复述，D496、D500）
    )
    spared: list[str] = field(default_factory=list)  # 同一包里另一条还在的批注也写着、先不撤的句子编号（D496）

    def to_dict(self) -> dict[str, object]:
        """输出可序列化的撤回结果。"""
        return {key: value for key, value in vars(self).items() if value not in (None, [])}


@dataclass
class RetractReport:
    """按撤回单记录核对与执行结果。"""

    library: str
    slips: list[SlipResult] = field(default_factory=list)
    busy: bool = False  # 别的拿着锁，这一回没撤
    problems: list[str] = field(default_factory=list)
    # 撤了的原话里有明说放出去的（读回、确认里的那几句）：外面那份照旧在群里（独立的一份，D387），每条一行带撤的命令（withdraw 报告的
    # outward，0.13.0 发版前复审第 3 条：原来整个扔了，谁都不知道）
    outward: list[str] = field(default_factory=list)

    @property
    def attention(self) -> bool:
        """有要看的：这一回挪进 _failed、_held 的，别的在跑没撤成的，挪不动的，撤了的原话放在群里的那份还在的。"""
        return (
            self.busy
            or bool(self.problems)
            or bool(self.outward)
            or any(one.status in (FAILED, HELD) for one in self.slips)
        )

    def to_dict(self) -> dict[str, object]:
        """输出可序列化的撤回结果。"""
        return {
            "library": self.library,
            "busy": self.busy,
            "problems": self.problems,
            "outward": self.outward,
            "slips": [one.to_dict() for one in self.slips],
        }


@dataclass
class _Slip:
    source: str
    path: Path
    data: dict[str, object]
    result: SlipResult
    waiting: list[dict[str, object]] = field(default_factory=list)  # 留在队里等包（连同等包解除撤回）的那几版
    done: list[dict[str, object]] = field(default_factory=list)  # 这一回办完的那几版（撤了、没东西可撤）
    found: list[_Found] = field(default_factory=list)  # 每一版照账本认出来的样子（跟 data["versions"] 一一对应）
    spared_versions: list[dict[str, object]] = field(default_factory=list)  # 办完的里面有几句先不撤的那几版
    named: list[str] = field(default_factory=list)  # 这一回点名撤回的句子编号
    moved: list[str] = field(default_factory=list)  # 这一回照 MOVED_CAUSE 撤的句子编号

    @property
    def versions(self) -> list[dict[str, object]]:
        """_read 已逐版校验；保留对象标识，供拆分失败项时区分不同版本。"""
        return cast(list[dict[str, object]], self.data["versions"])


def _digests(value: object) -> TypeGuard[list[str]]:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(one, str) and _DIGEST.fullmatch(one) for one in value)
    )


def _good_version(version: object) -> bool:
    if not isinstance(version, dict):
        return False
    packets, speaker, line, digests = (
        version.get("packets"),
        version.get("speaker"),
        version.get("line"),
        version.get("digests"),
    )
    moved = version.get("moved") or []
    return (
        isinstance(packets, list)
        and bool(packets)
        and all(isinstance(one, str) and one for one in packets)
        and isinstance(speaker, str)
        and bool(speaker)
        and parse_aware(version.get("said_at")) is not None
        and _digests(line)
        and _digests(digests)
        and set(digests) <= set(line)  # type: ignore[arg-type]
        and (not moved or (_digests(moved) and set(moved) <= set(digests)))
    )  # type: ignore[arg-type]


def _read(path: Path, source: str) -> tuple[dict[str, object] | None, str | None]:
    """读一张单子，核写法。返回 (内容, 不对的原因)。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None, BAD_SLIP
    if not isinstance(data, dict) or data.get("schema") != SLIP_SCHEMA:
        return None, BAD_SLIP
    versions = data.get("versions")
    if (
        not all(isinstance(data.get(key), str) and data.get(key) for key in _ITEM_KEYS)
        or not isinstance(versions, list)
        or not versions
        or not all(_good_version(one) for one in versions)
    ):
        return None, BAD_SLIP
    if data.get("source") != source:
        return data, OTHER_SOURCE
    return data, None


def _own_packet(packet_id: str, source: str) -> bool:
    """包号是这个来源的：时刻_来源，重名的后面加 _2、_3（javmem.domain.intake.packet.render.next_packet_id）。"""
    return re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{4}_" + re.escape(source) + r"(?:_\d+)?", packet_id) is not None


def _named(conn: sqlite3.Connection, sentence_ids: Sequence[str]) -> list[str]:
    """去掉早就点名撤回了的（原文标着撤回、撤回记录是点名的）：再点一遍什么都不多撤，也不该算进 50 句。整包撤回着的、跟着别的包
    标上的照样点（withdraw 把记录改成点名的：以后解除那个包，它们也不回来）。"""
    left = []
    for sentence_id in sentence_ids:
        row = conn.execute(
            "SELECT packet_id, speaker, text, message_id, withdrawn_at FROM raw_sentences WHERE sentence_id = ?",
            (sentence_id,),
        ).fetchone()
        if (
            row is not None
            and row["withdrawn_at"] is not None
            and conn.execute(
                "SELECT 1 FROM withdrawn_sentences WHERE packet_id = ? AND message_id = ? AND sentence_hash = ? AND cause IS NULL",
                (row["packet_id"], row["message_id"] or "", sentence_hash(row["speaker"], row["text"])),
            ).fetchone()
            is not None
        ):
            continue
        left.append(sentence_id)
    return left


@dataclass
class _Found:
    """一版照现在的账本认出来的样子。"""

    status: str  # WITHDRAWN（认准了）、PURGED（没东西可撤）、PARKED（等新包解除撤回回来）、WAITING、FAILED
    reason: str | None = None
    sentences: list[str] = field(default_factory=list)  # 要点名撤回的句子编号（早就点名撤回了的去掉了）
    moved: list[str] = field(
        default_factory=list
    )  # 这一批别处还说着的（挪了格、删了重写），照 MOVED_CAUSE 撤的句子编号（D496、D500）
    spared: list[str] = field(default_factory=list)  # 同一包里另一条还在的话也说着，先不撤的句子编号（D496）
    digests: set[str] = field(default_factory=set)  # 要撤的那几句的指纹（说话人加原话）：50 句照不同的话数
    targets: set[str] = field(default_factory=set)  # 认准的那一句（几小句）的句子编号
    picked: list[sqlite3.Row] = field(default_factory=list)  # 那一句里要撤的小句（还没挑先不撤的）


def _resolve_version(conn: sqlite3.Connection, source: str, version: Mapping[str, object]) -> _Found:
    """照现在的账本认一版。只读。先在它收进来的新包里认准那一句（同一个说话人、同一分钟、连着的小句一字不差，只在一个新包里），
    再从那一句里挑要撤的小句。认不着的：有新包还没收进来的等着（WAITING）；有新包整包撤回着、一直没收进来的（整本重建以后常见）等它
    解除撤回、重投回来（PARKED，D508），回来那一轮照常认；都彻底删除过的没东西可撤；剩下的对不上，挪进 _failed。"""
    packets = cast(list[str], version["packets"])
    if not all(_own_packet(one, source) for one in packets):
        return _Found(FAILED, OTHER_SOURCE)
    marks = ", ".join("?" for _ in packets)
    rows = conn.execute(
        f"SELECT packet_id, source, state, purged_at FROM packets WHERE packet_id IN ({marks})", packets
    ).fetchall()
    if any(row["source"] != source for row in rows):
        return _Found(FAILED, OTHER_SOURCE)
    current = {row["packet_id"] for row in rows if row["state"] == "current"}
    purged = {row["packet_id"] for row in rows if row["state"] == "current" and row["purged_at"] is not None}
    held_back: set[str] = set()  # 整包撤回着、一直没收进来的
    for packet_id, purged_at in conn.execute(
        f"SELECT packet_id, purged_at FROM withdrawn_packets WHERE packet_id IN ({marks})", packets
    ):
        if purged_at is not None:
            purged.add(packet_id)
        elif packet_id not in current:
            held_back.add(packet_id)
    said = parse_aware(version["said_at"])
    assert said is not None  # _read 核过
    line = cast(list[str], version["line"])
    wanted = cast(list[str], version["digests"])
    utterances: dict[tuple[str, int, int], list[sqlite3.Row]] = {}
    for row in conn.execute(
        "SELECT s.sentence_id, s.packet_id, s.section_no, s.line_no, s.speaker, s.text, s.message_id, s.withdrawn_at"
        " FROM raw_sentences AS s"
        " JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        f" WHERE p.state = 'current' AND s.packet_id IN ({marks}) AND s.section_kind = 'raw' AND s.field IS NULL"
        " AND s.said_at_epoch = ? ORDER BY s.packet_id, s.section_no, s.line_no, s.sentence_no",
        (*packets, epoch(said)),
    ):
        utterances.setdefault((row["packet_id"], row["section_no"], row["line_no"]), []).append(row)
    matches = [
        found
        for found in utterances.values()
        if found[0]["speaker"] == version["speaker"]
        and [sentence_hash(one["speaker"], one["text"]) for one in found] == line
    ]
    if len({found[0]["packet_id"] for found in matches}) > 1:
        return _Found(FAILED, AMBIGUOUS)
    if matches:
        return _Found(
            WITHDRAWN,
            targets={one["sentence_id"] for found in matches for one in found},
            picked=[one for found in matches for one in found if sentence_hash(one["speaker"], one["text"]) in wanted],
        )
    if any(one not in current and one not in purged and one not in held_back for one in packets):
        return _Found(WAITING)  # 有新包还没收进来：等它
    if held_back:
        # 收进来的里都没有，有新包整包撤回着、一直没收进来：等它解除撤回、重投回来，回来那一轮照常认、照常撤（D508）。这会儿什么都不记：
        # 包不在账本里，看不到同一包里另一条还在的批注，照“包号加指纹”记点名撤回会把它里面一样的小句一起撤掉（D496 ②），退不回来
        return _Found(PARKED)
    live = [one for one in packets if one in current and one not in purged]
    return _Found(PURGED) if not live else _Found(FAILED, UNMATCHED)


def _settle(conn: sqlite3.Connection, found: _Found, version: Mapping[str, object], protected: set[str]) -> None:
    """认准了那一句以后，挑这一回怎么撤（D496）：
    - 同一包里同一个人还有一处没撤的一字不差的同一句（另一条还在的批注里也写着），这一句先不撤（spared）：撤回记录是照“这个包、这个人、
      这句话”记的，撤一处就两处都没了，主人删的是这一条，还在的那条里的话不该跟着没。那一处要是也是删掉的（这一回别的单子撤的、以前
      先不撤留下的，protected），照撤，两处一起撤。
    - 这一批别处还说着的（这一版的 moved：挪了格的新格、删了重写的新写的里还说着，D496、D500）照 MOVED_CAUSE 撤，不算点名撤回；
      别的照点名撤回撤，早就点名撤回了的去掉。
    每回从头算（先照全部算一遍定压不压，再照定了以后的 protected 算一遍，_holds）。"""
    found.sentences, found.moved, found.spared, found.digests = [], [], [], set()
    moved = set(cast(list[str], version.get("moved") or []))
    named: list[str] = []
    for row in found.picked:
        digest = sentence_hash(row["speaker"], row["text"])
        if row["withdrawn_at"] is None:
            others = [
                other[0]
                for other in conn.execute(
                    "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND coalesce(message_id, '') = ? AND speaker = ? AND text = ?"
                    " AND withdrawn_at IS NULL AND sentence_id != ?",
                    (row["packet_id"], row["message_id"] or "", row["speaker"], row["text"], row["sentence_id"]),
                )
            ]
            if any(other not in found.targets and other not in protected for other in others):
                found.spared.append(row["sentence_id"])
                continue
            if digest in moved:
                found.moved.append(row["sentence_id"])
                found.digests.add(digest)
                continue
        elif digest in moved:
            # 早就撤了、这一版又是挪走撤的那几句：上一回照挪走撤过了（单子挪不动留在原地、撤完以后进程没了，这一回再办），记录照旧，
            # 不再当点名撤回点一遍（点名的盖过 moved，退不回来），也不算进 50 句（0.13.0 发版前复审第 4 条）
            continue
        named.append(row["sentence_id"])
    found.sentences = _named(conn, named)
    found.digests |= {
        sentence_hash(row["speaker"], row["text"]) for row in found.picked if row["sentence_id"] in found.sentences
    }


def _key(version: Mapping[str, object]) -> str:
    return f"{version.get('target_package')}#{version.get('target_record')}"


def _write_json(target: Path, data: Mapping[str, object]) -> None:
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def _queue_of(path: Path) -> Path:
    """单子所在的队列目录：队里的是 <队列>\\<来源>\\单子，_failed、_held 里的再深一层。"""
    parent = path.parent.parent
    return parent.parent if parent.name in (FAILED_DIR, HELD_DIR, DONE_DIR, KEPT_DIR) else parent


def _move(slip: _Slip, folder: str, now: str, report: RetractReport) -> bool:
    """单子挪到 _done、_failed、_held 底下同一个来源里，连这一回怎么了（只有编号、数）。挪不动的（被别的程序开着、盘满）留在原地，
    报出来，下一回再看（D482 复审第 8 条）。"""
    target = _queue_of(slip.path) / folder / slip.source / slip.path.name
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not slip.data:  # 读不了的：原样挪过去，不改它
            os.replace(slip.path, target)
            return True
        data = {key: value for key, value in slip.data.items() if key != "last"}
        data["result"] = {**slip.result.to_dict(), "at": now}
        _write_json(target, data)
        slip.path.unlink()
    except OSError as error:
        report.problems.append(
            f"{slip.source}/{slip.path.name}：挪不进 {folder}（{type(error).__name__}），留在原地，下一回再看"
        )
        return False
    return True


def _note(slip: _Slip, status: str, now: str) -> None:
    """留在队里的单子记上这一回怎么了（last：等包的 waiting、等包解除撤回的 parked、被占着的 busy），巡检照它分开报（parked 的不报）。
    parked 的另记从什么时候起等的（since，接着上一回的；--list 照它算等了多久）。记不上不要紧，下一回再记。"""
    if not slip.data or not slip.path.exists():
        return
    before = slip.data.get("last")
    last = {"status": status, "at": now}
    if status == PARKED:
        same = (
            isinstance(before, dict) and before.get("status") == PARKED and parse_aware(before.get("since")) is not None
        )
        last["since"] = str(before["since"]) if same else now  # type: ignore[index]
    try:
        _write_json(slip.path, {**slip.data, "last": last})
    except OSError:
        pass


def _slips(queue: Path) -> list[tuple[str, Path]]:
    """队里的单子：每个来源目录（下划线开头的不是）底下的 *.json，照名字排。"""
    if not queue.is_dir():
        return []
    found = []
    for folder in sorted(queue.iterdir(), key=lambda one: one.name):
        if not folder.is_dir() or folder.name.startswith(("_", ".")):
            continue
        for path in sorted(folder.glob("*.json"), key=lambda one: one.name):
            if path.is_file() and not path.name.startswith("."):
                found.append((folder.name, path))
    return found


def pending(settings: Settings, library_name: str) -> bool:
    """队里有没有单子（一轮照它决定跑不跑这一段）。"""
    return bool(_slips(queue_dir(settings.library(library_name))))


def _plain(name: str) -> bool:
    """单子名得是一个普通的文件名：不带目录，不是 . 和 ..。"""
    return bool(name) and Path(name).name == name and name not in (".", "..") and "/" not in name and "\\" not in name


def _find(queue: Path, name: str, places: Sequence[str]) -> list[tuple[str, str, Path]]:
    """在队里（places 里写 ""）、_failed、_held 这几处找这张单子：(在哪一处, 来源, 文件)。"""
    found = []
    for place in places:
        base = queue / place if place else queue
        if not _plain(name) or not base.is_dir():
            continue
        for folder in sorted(base.iterdir(), key=lambda one: one.name):
            if folder.is_dir() and not folder.name.startswith((".", "_")) and (folder / name).is_file():
                found.append((place, folder.name, folder / name))
    return found


def _approve(queue: Path, names: Sequence[str], report: RetractReport) -> list[str]:
    """--approve：_held 底下这几张挪回队里，记上看过了（不再照 50 句压着）。返回找不到的。"""
    missing = []
    for name in names:
        held = _find(queue, name, (HELD_DIR,))
        if not held:
            missing.append(name)
            continue
        for _, source, path in held:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                data.pop("result", None)
                data["approved"] = True
                target = queue / source / path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                _write_json(target, data)
                path.unlink()
            except (OSError, ValueError, AttributeError) as error:
                report.problems.append(f"{source}/{name}：放行没成（{type(error).__name__}），还在 {HELD_DIR}")
    return missing


def _dismiss(queue: Path, names: Sequence[str], now: str, report: RetractReport) -> list[str]:
    """--dismiss：队里、_failed、_held 里的这几张看过了不撤，挪进 _done 留痕（dismissed）。返回找不到的。"""
    missing = []
    for name in names:
        found = _find(queue, name, ("", FAILED_DIR, HELD_DIR))
        if not found:
            missing.append(name)
            continue
        for place, source, path in found:
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, ValueError, RecursionError):
                data = None
            slip = _Slip(
                source, path, data if isinstance(data, dict) else {}, SlipResult(source, name, DISMISSED, place or None)
            )
            if _move(slip, DONE_DIR, now, report):
                report.slips.append(slip.result)
    return missing


def _split(slip: _Slip, failed: list[dict[str, object]], reason: str | None, now: str, report: RetractReport) -> None:
    """单子里认不准的那几版（对不上、认出不止一处、别的来源）另成一张挪进 _failed（名字照原名加上这几版算），队里这张只留别的那几版：
    能认准的先撤，不叫一版拖住整张（D482 复审二第 2 条）。写不了的报出来，队里这张照旧，下一回再分。"""
    keys = "\n".join(_key(version) for version in failed)
    name = f"{slip.path.stem}-{hashlib.sha256(keys.encode()).hexdigest()[:8]}.json"
    result = SlipResult(slip.source, name, FAILED, reason)
    rest = [version for version in slip.versions if all(version is not one for one in failed)]
    base = {key: value for key, value in slip.data.items() if key not in ("versions", "last")}
    try:
        target = _queue_of(slip.path) / FAILED_DIR / slip.source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_json(target, {**base, "versions": failed, "result": {**result.to_dict(), "at": now}})
        _write_json(slip.path, {**slip.data, "versions": rest})
    except OSError as error:
        report.problems.append(
            f"{slip.source}/{slip.path.name}：对不上的那几版挪不进 {FAILED_DIR}（{type(error).__name__}），下一回再看"
        )
    else:
        report.slips.append(result)
    slip.data = {**slip.data, "versions": rest}


def _match(conn: sqlite3.Connection | None, slip: _Slip) -> None:
    """照现在的账本认这张单子的每一版（slip.found）。只读。"""
    versions = list(slip.versions)
    slip.found = [
        _resolve_version(conn, slip.source, version) if conn is not None else _Found(WAITING) for version in versions
    ]


def _holds(conn: sqlite3.Connection | None, slip: _Slip, protected: set[str]) -> bool:
    """这张单子照 protected 算，要撤的不同的话超过 50 句、没放行过：要压进 _held（跟 _plan 的算法一样）。账本只读。"""
    if slip.data.get("approved"):
        return False
    words: set[str] = set()
    for version, one in zip(slip.versions, slip.found):
        if one.status == WITHDRAWN and conn is not None:
            _settle(conn, one, version, protected)
            words |= one.digests
    return len(words) > MAX_SENTENCES


def _plan(conn: sqlite3.Connection | None, slip: _Slip, protected: set[str], now: str, report: RetractReport) -> None:
    """定这张单子这一回怎么办（slip.result.status）。认不准的几版另成一张进 _failed（全都认不准的整张进）；认准了的这一回撤（记），等包的
    留着；要撤的不同的话超过 50 句、没放行过的整张压着。protected：这一回别的单子要撤的、以前先不撤留下的句子（_settle）。账本只读
    （分出去的那一张这里就写了）。"""
    versions = list(slip.versions)
    found = slip.found
    for version, one in zip(versions, found):
        if one.status == WITHDRAWN and conn is not None:
            _settle(conn, one, version, protected)
    failed = [(version, one) for version, one in zip(versions, found) if one.status == FAILED]
    rest = [(version, one) for version, one in zip(versions, found) if one.status != FAILED]
    if failed and not rest:
        slip.result.status, slip.result.reason = FAILED, failed[0][1].reason
        return
    if failed:
        _split(slip, [version for version, _ in failed], failed[0][1].reason, now, report)
    slip.waiting = [version for version, one in rest if one.status in (WAITING, PARKED)]  # 等包、等包解除撤回的留在队里
    done = [(version, one) for version, one in rest if one.status not in (WAITING, PARKED)]
    slip.done = [version for version, _ in done]
    slip.named = list(dict.fromkeys(sentence for _, one in done for sentence in one.sentences))
    slip.moved = list(dict.fromkeys(sentence for _, one in done for sentence in one.moved))
    sentences = [*slip.named, *slip.moved]
    words = set().union(*(one.digests for _, one in done)) if done else set()
    if any(one.status == WITHDRAWN for _, one in done):
        status = WITHDRAWN
    else:
        status = WAITING if slip.waiting else PURGED
    slip.result.status, slip.result.sentences = status, sentences
    slip.result.words = len(words) or None
    slip.result.left = len(slip.waiting) or None
    slip.result.parked = sum(1 for _, one in rest if one.status == PARKED) or None
    slip.result.moved = len(slip.moved) or None
    slip.result.spared = list(dict.fromkeys(sentence for _, one in done for sentence in one.spared))
    slip.spared_versions = [version for version, one in done if one.spared]
    if len(words) > MAX_SENTENCES and not slip.data.get("approved"):
        slip.result.status = HELD


def _finish(slip: _Slip, now: str, report: RetractReport) -> None:
    """这一回办完的记下来：还有几版等包的，单子改成只剩它们、留在队里（办完的那几版连撤了哪几句记进 done）；都办完的挪进 _done，
    有几句先不撤的挪进 _kept（等同一包里那一条也删了一起撤，D496；还有几版等包的，先不撤的那几版另成一张挪进 _kept）。"""
    if not slip.waiting:
        _move(slip, KEPT_DIR if slip.result.spared else DONE_DIR, now, report)
        return
    if not slip.done:
        return
    if slip.spared_versions:
        keys = "\n".join(_key(version) for version in slip.spared_versions)
        name = f"{slip.path.stem}-{hashlib.sha256(keys.encode()).hexdigest()[:8]}.json"
        base = {key: value for key, value in slip.data.items() if key not in ("versions", "last", "done")}
        try:
            target = _queue_of(slip.path) / KEPT_DIR / slip.source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_json(
                target,
                {
                    **base,
                    "versions": slip.spared_versions,
                    "result": {**slip.result.to_dict(), "name": name, "left": None, "parked": None, "at": now},
                },
            )
        except OSError as error:
            report.problems.append(
                f"{slip.source}/{slip.path.name}：先不撤的那几句记不上（{type(error).__name__}），下一回照账本再认"
            )
    history = [
        *(slip.data.get("done") or []),  # type: ignore[misc]
        {
            "at": now,
            "versions": [_key(version) for version in slip.done],
            "sentences": slip.result.sentences,
            "spared": slip.result.spared,
        },
    ]
    data = {**slip.data, "versions": slip.waiting, "done": history}
    try:
        _write_json(slip.path, data)
    except OSError as error:
        report.problems.append(
            f"{slip.source}/{slip.path.name}：办完的那几版记不上（{type(error).__name__}），下一回照账本再认"
        )
        return
    slip.data = data


def run(
    settings: Settings,
    library_name: str,
    *,
    approve: Sequence[str] = (),
    dismiss: Sequence[str] = (),
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> RetractReport:
    """照队里的撤回单撤（见模块说明）。approve：_held 里看过了、放行的单子名；dismiss：看过了不撤的单子名。"""
    from javmem.application.governance.withdraw import WithdrawError, withdraw

    library = settings.library(library_name)
    queue = queue_dir(library)
    report = RetractReport(library_name)
    now = iso(settings.now())
    missing = _dismiss(queue, dismiss, now, report)
    if missing:
        raise ConfigError(f"队里、{FAILED_DIR}、{HELD_DIR} 里都没有这几张：{'、'.join(missing)}")
    missing = _approve(queue, approve, report)
    if missing:
        raise ConfigError(f"{HELD_DIR} 里没有这几张：{'、'.join(missing)}")
    found = _slips(queue)
    if not found:
        return report
    registry: Registry = load_registry(settings.sources_file)
    slips: list[_Slip] = []
    for source, path in found:
        data, problem = _read(path, source)
        slip = _Slip(source, path, data or {}, SlipResult(source, path.name, FAILED))
        if source not in registry.sources:
            problem = OTHER_SOURCE
        if problem is not None:
            slip.result.reason = problem
            _move(slip, FAILED_DIR, now, report)
            report.slips.append(slip.result)
            continue
        slips.append(slip)
    kept = _kept(queue)
    if slips:
        conn = connect_readonly(library.db_path) if library.db_path.exists() else None
        try:
            for slip in [*slips, *kept]:
                _match(conn, slip)
            # 这一回各张单子要撤的、以前先不撤留下的：同一包里一样的那一句也是删掉的，不叫它挡着（_settle）。只算单子要撤的那几小句：
            # 改正留着没改的（新的里还说着的）照旧算还在（复审第三眼第 2 条）
            everything = _wanted_alive([*slips, *kept])
            # 要压进 _held 的那几张（照全部算，跟原来定得一样）这一回不撤、等人看：它们那几处不算“也是删掉的”，别的单子要撤同一句的照
            # D496 ② 先不撤，不把压着的那一处一起撤掉（D482 第十五节第 4 条；原来 protected 在定压不压以前算）。少算了这几处，别的单子
            # 只会多先不撤几句、要撤的只少不多，压不压不会跟着变
            held = {id(slip) for slip in slips if _holds(conn, slip, everything)}
            protected = (
                _wanted_alive([*(slip for slip in slips if id(slip) not in held), *kept]) if held else everything
            )
            for slip in slips:
                _plan(conn, slip, everything if id(slip) in held else protected, now, report)
        finally:
            if conn is not None:
                conn.close()
    ready = [slip for slip in slips if slip.result.status == WITHDRAWN]
    for slip in slips:
        if slip.result.status == FAILED:
            _move(slip, FAILED_DIR, now, report)
        elif slip.result.status == HELD:
            _move(slip, HELD_DIR, now, report)
        elif slip.result.status == PURGED:
            _finish(slip, now, report)  # 没东西可撤：彻底删除过的
    work = [slip for slip in ready if slip.named or slip.moved]
    groups = [work] if work else []
    while groups:
        group = groups.pop(0)
        try:
            done = withdraw(
                settings,
                library_name,
                sentences=[one for slip in group for one in slip.named],
                moved=[one for slip in group for one in slip.moved],
                store_dir=store_dir,
                vectors_dir=vectors_dir,
            )
        except (IntakeBusy, WriteBusy, StoreBusy):
            report.busy = True
            for slip in [*group, *(one for rest in groups for one in rest)]:
                slip.result.status, slip.result.sentences = BUSY, []
            break
        except WithdrawError as error:
            if len(group) > 1:  # 一起撤不成（中间有一包换了版本、句子编号没了）：一张一张再试，撤不成的下一回照账本重认
                groups = [[one] for one in group] + groups
                continue
            group[0].result.status, group[0].result.sentences = WAITING, []
            report.problems.append(f"{group[0].source}/{group[0].path.name}：这一回没撤成（{error}），下一回照账本重认")
            continue
        report.outward += [line for line in done.outward if line not in report.outward]
    for slip in ready:
        if slip.result.status == WITHDRAWN:
            _finish(slip, now, report)
    for slip in slips:
        if slip.result.status in (WAITING, BUSY) or (slip.result.status == WITHDRAWN and slip.waiting):
            parked = bool(slip.waiting) and slip.result.parked == len(slip.waiting)  # 留下的都在等包解除撤回（D508）
            _note(slip, BUSY if slip.result.status == BUSY else PARKED if parked else WAITING, now)
    if kept and not report.busy:
        _release_kept(library, kept, now, report)
    report.slips.extend(slip.result for slip in slips)
    return report


def _kept(queue: Path) -> list[_Slip]:
    """_kept 里的单子（撤完了、有几句先不撤，D496）。读不了的不管：它们只用来认哪几句是删掉了、先不撤的。"""
    base = queue / KEPT_DIR
    found: list[_Slip] = []
    for path in sorted(base.glob("*/*.json")) if base.is_dir() else ():
        data, problem = _read(path, path.parent.name)
        if data is not None and problem is None:
            found.append(_Slip(path.parent.name, path, data, SlipResult(path.parent.name, path.name, WITHDRAWN)))
    return found


def _wanted_alive(slips: Sequence[_Slip]) -> set[str]:
    """这几张单子要撤、还没撤的句子编号（认准的那一句里、要撤的那几小句）：_kept 里的就是先不撤留下的那几句。改正留着没改的不在里面。"""
    return {
        row["sentence_id"]
        for slip in slips
        for one in slip.found
        if one.status == WITHDRAWN
        for row in one.picked
        if row["withdrawn_at"] is None
    }


def _release_kept(library: Library, kept: list[_Slip], now: str, report: RetractReport) -> None:
    """_kept 里先不撤的那几句都撤了（同一包里那一条也删了、一起撤了，或者那一句不在了）的单子挪进 _done，记上到什么时候。只看先不撤的
    那几句：改正留着没改的那几句本来就留着，不算（复审第三眼第 2 条）。
    目标包这会儿不在账本里（等包、整包撤回着没收进来）的接着留着。有一版认不出来了（老包来了新一版，那一句对不上、在几个新包里都有、
    来源不对）的不当成撤完了：先不撤的那一句不再受保护，同一包里那一条以后删了也照 D496 先不撤，两处都留着；挪进 _failed 报出来，
    要撤就手动撤（D482 第十五节第 4 条，原来悄悄挪进 _done）。"""
    conn = connect_readonly(library.db_path)
    try:
        for slip in kept:
            _match(conn, slip)
            if _wanted_alive([slip]) or any(one.status in (WAITING, PARKED) for one in slip.found):
                continue
            failed = next((one for one in slip.found if one.status == FAILED), None)
            if failed is not None:
                before = slip.data.get("result")
                slip.result.status, slip.result.reason = FAILED, failed.reason
                slip.result.spared = (
                    [str(one) for one in before.get("spared") or []] if isinstance(before, dict) else []
                )
                if _move(slip, FAILED_DIR, now, report):
                    report.slips.append(slip.result)
                continue
            target = _queue_of(slip.path) / DONE_DIR / slip.source / slip.path.name
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                _write_json(target, {**slip.data, "kept_until": now})
                slip.path.unlink()
            except OSError as error:
                report.problems.append(
                    f"{slip.source}/{slip.path.name}：挪不进 {DONE_DIR}（{type(error).__name__}），下一回再看"
                )
    finally:
        conn.close()


def _created(path: Path) -> tuple[datetime | None, str | None]:
    """单子写成的时刻、最近一回怎么了（last.status）。读不了的是 (None, None)。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    last = data.get("last")
    return parse_aware(data.get("created_at")), (str(last.get("status")) if isinstance(last, dict) else None)


@dataclass
class Listed:
    """javmem retract --list 的一行：只读文件，不读账本，不抄原文。"""

    place: str  # 队里的是 ""，别的是 _failed、_held、_kept
    source: str
    name: str
    status: (
        str | None
    )  # 队里的：最近一回怎么了（last.status：parked、waiting、busy；还没跑过的是 None）；别处的：挪过去时怎么了
    since: datetime | None  # 从什么时候起：等包解除撤回的照 last.since，别的照单子写成的时刻
    days: float | None  # 到这会儿几天

    def to_dict(self) -> dict[str, object]:
        """输出可序列化的撤回结果。"""
        return {
            "place": self.place,
            "source": self.source,
            "name": self.name,
            "status": self.status,
            "since": iso(self.since) if self.since is not None else None,
            "days": round(self.days, 1) if self.days is not None else None,
        }


def _load(path: Path) -> dict[str, object]:
    """读一张单子（只读）；读不了的是空的。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def listing(library: Library, now: datetime) -> list[Listed]:
    """javmem retract --list：队里每一张（最近一回怎么了、从什么时候起、到这会儿几天），_failed、_held、_kept 里每一张。只读文件，不碰
    账本，不挪单子。等包解除撤回的（parked，D508）不进巡检，在这里数得出几张、各等了多久。"""
    queue = queue_dir(library)
    found: list[Listed] = []

    def add(place: str, source: str, path: Path, status: str | None, since: datetime | None) -> None:
        days = (now - since) / timedelta(days=1) if since is not None else None
        found.append(Listed(place, source, path.name, status, since, days))

    for source, path in _slips(queue):
        data = _load(path)
        last = data.get("last")
        status = str(last["status"]) if isinstance(last, dict) and last.get("status") else None
        since = parse_aware(last.get("since")) if isinstance(last, dict) and status == PARKED else None
        add("", source, path, status, since or parse_aware(data.get("created_at")))
    for folder in (FAILED_DIR, HELD_DIR, KEPT_DIR):
        base = queue / folder
        for path in sorted(base.glob("*/*.json")) if base.is_dir() else ():
            data = _load(path)
            result = data.get("result")
            status = str(result["status"]) if isinstance(result, dict) and result.get("status") else None
            add(folder, path.parent.name, path, status, parse_aware(data.get("created_at")))
    return found


def patrol_items(library: Library, now: datetime) -> list[tuple[str, str, str, str]]:
    """巡检要报的：(种类, 来源, 单子名, 说明)。队里等了 WAIT_DAYS 天以上的（最近一回被占着的、等包的分开报）、_failed 里的、_held
    里的；等包解除撤回的不报（D508：不加新的巡检种类，javmem retract --list 看）。只读文件，不读账本，不抄原文。"""
    queue = queue_dir(library)
    items: list[tuple[str, str, str, str]] = []
    dismiss = f"javmem retract --library {library.name} --dismiss"
    for source, path in _slips(queue):
        made, last = _created(path)
        if last == PARKED:
            continue  # 等包解除撤回：包永远不回来，单子就一直等着，不报（D508）
        if made is None:
            try:
                made = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
            except OSError:
                continue  # 刚挪走了（别的在撤）：下一回照那时的样子报
        days = (now - made) / timedelta(days=1)
        if days < WAIT_DAYS:
            continue
        where = f"撤回单 {queue.name}/{source}/{path.name}"
        if last == BUSY:
            items.append(
                (
                    PATROL_BUSY,
                    source,
                    path.name,
                    f"{where} 已经 {int(days)} 天，最近一回撤的时候收件、写账或者结果库被占着、"
                    "没撤成：看是不是有程序卡住了；锁放开以后下一轮自己会撤",
                )
            )
        else:
            items.append(
                (
                    PATROL_WAITING,
                    source,
                    path.name,
                    f"{where} 等目标包收进来已经 {int(days)} 天：目标包没投成（看 failed "
                    f"目录）、投错了地方，或者这张单子写错了；用不着了就 {dismiss} {path.name}",
                )
            )
    for folder, kind, text in (
        (FAILED_DIR, PATROL_FAILED, "没撤成，挪到了这里"),
        (HELD_DIR, PATROL_HELD, f"要撤的不同的话超过 {MAX_SENTENCES} 句，先压着"),
    ):
        base = queue / folder
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*/*.json")):
            reason = ""
            try:
                result = json.loads(path.read_text(encoding="utf-8")).get("result") or {}
                words = result.get("words") or len(result.get("sentences") or [])
                reason = str(result.get("reason") or (f"{words} 句不同的话" if kind == PATROL_HELD else ""))
            except (OSError, UnicodeDecodeError, ValueError, AttributeError, RecursionError):
                reason = "读不了"
            how = (
                f"看过了没问题：javmem retract --library {library.name} --approve {path.name}；不撤：{dismiss} {path.name}"
                if kind == PATROL_HELD
                else f"要撤就手动 javmem withdraw --sentence；看过了 {dismiss} {path.name}"
            )
            items.append(
                (
                    kind,
                    path.parent.name,
                    path.name,
                    f"撤回单 {queue.name}/{folder}/{path.parent.name}/{path.name} {text}"
                    + (f"（{reason}）" if reason else "")
                    + f"：{how}",
                )
            )
    return items
