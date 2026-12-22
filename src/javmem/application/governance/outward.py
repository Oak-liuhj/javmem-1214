"""明说才放（D387 ①；主人 12-18 定的九件见 D415）：话题里格的话，主人或这个话题的管理人明说了，才抄一份到这个话题的外格
（群里用的那一格），对外的机器人才查得到。不明说就永远不出去。

**明说是什么样：** 不给机器人加写的工具（D415 ②）。对内的机器人照说明把要放的原话和目标群读一遍，带一个四位记号：

    【待放出 4821】放到：Lark 群｜原话：……｜要放就回：确认放出 4821

本人紧跟着单独回一句「确认放出 4821」（30 分钟以内）。撤一样：「【待撤回 5531】放出 #12｜原话：……｜要撤就回：确认撤回 5531」，
回「确认撤回 5531」。

**确认要配得上对着他的那一条读回**（D415 以后的第二回审阅，主会话定“甲”）：Wake 一个目录里几个人的私聊按时间交错打进同一个
包，包里不记一句话是哪一间的。所以一条读回要三样都对上才配得上这一句确认，配不上的记一笔（readback_not_theirs），要重新
读回、确认：
- 同一个来源、30 分钟以内、记号一样（还没对上的是 no_readback）；
- 读回和确认在同一个包、同一个小节里，读回在前，中间没有任何人说的话（跨包的不算）；
- 读回前面最近的那一句人话（同一小节里）是说确认的这个人说的：他刚叫机器人放。
这样同事刷出来的读回（前面那句是同事自己的）配不到主人、管理人的确认上，也拦不住他们（不挨着就不会撞成 readback_ambiguous）。
还剩的缝：他刚说“放……”、他自己那条读回又没进包、别人的读回正好落在他那句和确认中间、四位记号还撞上，四样都碰上才会配错，
几率极小。根治要包里一间私聊一个小节（“乙”：Wake 打包在 1.2 包里加标记，转换器照会话分小节）。

javmem 不信机器人说什么，只信打包程序从 Wake、Grok 自己的记录里认出的“这句是谁说的”。Wake 打包按员工编号认主人；
**管理人现在打包只写钉钉显示名**，按员工编号认管理人（认不上的同名加后缀）要等打包程序那一版装上：装上以前放出名单里不写
managers、manager_sources，不然同名的人就能冒充管理人。每一轮收件以后（javmem cycle 里收件之后、抽取之前；也可以单跑 `javmem outward --scan`）从收进来的
原话里找“确认”那一句，核：

1. 是不是本人：主人（打包写成“我”）；或者放出名单上这个话题的管理人，名字一字不差、说话的地方在他能说的来源里。帮手、
   别的同事、群里说的都不算；
2. 在哪说的：主人在哪个话题的机器人那儿说，只能放那个话题的群；在 anywhere_sources（总管）那儿可以点名任何一个话题的群
   （D415 ③）；管理人只能放自己话题的群；
3. 管理人只能放自己说过的：读回里每一句，都要在这个话题的里格、他本人在他能说的来源里说过、没撤回的原话里一字不差找得到
   （NFKC 折好、去掉空白、句末标点再比；粗筛也照折好的字比，复审第 1 条），差一句整单不放。主人不核出处（他说了算），放出去的
   就是他确认过的那几句；里面是别人的话的，写成主人转述「我：[转发 自 某某] ……」，不算主人原话（D488 ①）。认 private、敏感
   标记和认原来是谁说的用宽的比法（raw.said：行首记号、引用、大小写、零宽字、标点不算差别），原话、附件都查（v0.12.1 复审）；
   宽的带上去掉句首重点记号的写法，读回连着的几段还跟原文“一整句话”（续行接起来）比，带标记的那一边另比包含（0.13.0 发版前复审
   第 1 条：跨了行、去了句首记号的以前认不出 private 和同事的话）；
4. 敏感（D415 ⑥；12-19 主人定了照卡上的做，D423）：放的话在哪个区一字不差出现在带敏感标记的包里（private 也算）、确认和
   读回所在的包带标记、放的话里扫到手机号身份证银行卡这类（打码模式表），谁说的确认都不拒，记成 held，等主人再确认一回
   （「确认放出敏感 #编号」或者 `javmem outward --approve`）才放。管理人自己永远放不了（再确认只认主人）。private（不上云）
   也只走这一条路：主人亲自再确认了才放，放出去的那份带 from-private（D424），要送云上的模型抽、对外的机器人也跑在云上，等再
   确认的通知里写明。H3.4 点名共享那边照旧不放 private，跟这里不连带；
5. 认主人不靠员工编号的地方（weak_sources，Grok；D415 ④）放出的，巡检每一条都报；那边上面配读回的规矩照样。

核过了，写一个小包投进这个话题的放出来源（来源登记 outward: true，区就是外格），说话人照实写（主人写“我”，管理人写名单
上的名字），时间写放出那一刻，当场收进来，照常排队抽（D415 ⑤）。跟里面那条没有连线：里面改了、撤了，外面不跟。来处只记
在放出清单里，对外那一份上不写。

每放出一条、等主人再确认的、撤了的，往 notify_dir 写一个通知文件（发件箱只发主人一人，D415 ⑧），巡检也照数。带敏感、private
的那几行，通知不写原话，只写编号、原因和在本机终端自己看的命令（--list --show 编号；复审第 2 条：通知经发件箱塞进机器人的
提示词，等于先上了云；也不叫 Claude 跑）。--list 默认不显示带敏感那几行的原话。

读回的原话里有读的人看不见的东西（链接地址、注释、HTML、零宽字符这类）的整单不放（复审 5-1）。清单里记的句子编号带第几版
（复审 5-4）。撤回、彻底删除里面原话所在的包以后，报告里说一声还放在群里的那几条（复审第 4 条）。

放出来源的收件箱只收 javmem 自己投的那一个包（intake 拒 outward_unlisted；整本重建明给 intake --outward-rebuild 才照归档收）；每一轮再照指纹核一遍收着的，不对的撤回。放的
时候核去处跟记下时一样；还没放出去、里面原话或者那两句撤回了的不放。

命令行的 --approve、--undo 不认人：跟 H3.5 一样，跑得了命令的（同一个 Windows 账号上会跑命令的机器人也算）就能做，靠的是
那几个机器人不给它们跑这条命令。机器人改了说法（不是一字不差）的认不出出处，主人的照样放，只靠号码扫描和通知。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from typing import TypedDict

import yaml

from javmem.application.extraction.write import admin_ledger
from javmem.application.intake.intake import ingest_one, reconcile_library
from javmem.domain.governance.redaction import load_patterns, scan_types
from javmem.domain.intake.packet import Rejected, content_hash, validate_packet
from javmem.domain.intake.packet.model import (
    ORIGIN_RELAYED,
    ORIGIN_SAID,
    OWNER_SPEAKER,
    ROLE_BOT,
    ROLE_OTHER,
    ROLE_OWNER,
)
from javmem.domain.intake.packet.render import continuation, deliver, front_matter, next_packet_id
from javmem.domain.intake.said import MIN_CHARS as SAID_MIN_CHARS
from javmem.domain.intake.said import forms as said_forms
from javmem.domain.intake.said import said as said_form
from javmem.domain.intake.sentences import SECTION_ATTACHMENT, SECTION_RAW, iter_sentences, split_sentences
from javmem.domain.intake.sources import FROM_PRIVATE_TAG, RESERVED_TAG, SOURCE_ID, Registry, Source, load_registry
from javmem.infrastructure.storage.ledger import transaction
from javmem.shared.runtime.config import ConfigError, Library, Settings
from javmem.shared.runtime.timeutil import iso, parse_aware
from javmem.shared.runtime.yamlio import load_yaml

MAX_CONFIRMATION_DAYS = 60
QUOTE_PAIR_WIDTH = 2
SURROGATE_END = 0xDFFF
SURROGATE_START = 0xD800

WINDOW = timedelta(minutes=30)  # 读回到确认最多隔这么久
DEFAULT_MAX_AGE_DAYS = 3  # 确认那一句说了这么多天还没处理的不再处理（机器关着好几天以后不翻老账）
DEFAULT_HELD_DAYS = 7  # 等主人再确认最多等这么多天
MAX_PIECES = 10  # 一回最多放这么多句
MAX_CHARS = 500  # 一回最多放这么多字
NOTICE_CHARS = 200  # 通知里原话最多带这么多字
OWNER_LABEL = "主人"
PENDING, HELD, ACTIVE, UNDONE, EXPIRED = "pending", "held", "active", "undone", "expired"
RELEASE, UNDO, APPROVE = "release", "undo", "approve"
DONE, REFUSED = "done", "refused"
CLI_PREFIX = "cli:"

# 拒的原因（记在 outward_events.reason，巡检照它数；不抄原话）
REASONS = {
    "confirm_not_exact": "确认那一句不是单独一句「确认放出 记号」「确认撤回 记号」「确认放出敏感 #编号」",
    "not_allowed_person": "说确认的不是主人，也不是放出名单上能在这儿说的管理人",
    "no_readback": "30 分钟里没找到带这个记号的读回",
    "readback_ambiguous": "带这个记号的读回不止一条",
    "readback_unreadable": "读回的样子不对，认不出放到哪、放什么",
    "readback_not_theirs": "带这个记号的读回不是对着他的：不在同一个包、同一小节，读回前面最近那句人话不是他说的，或者中间有人说话。重新读回、确认",
    "unknown_group": "读回里写的群不在放出名单里",
    "not_this_topic": "在这儿说的放不到那个群（管理人只能放自己话题的群；主人在哪个话题说就放哪个话题的群）",
    "empty": "读回里没有原话",
    "too_long": f"一回最多放 {MAX_PIECES} 句、{MAX_CHARS} 字",
    "not_own_words": "管理人读回的话里有一句不是他自己在这个话题里说过的",
    "already_out": "同样的话已经放在这个群里了",
    "unrenderable": "这几句打成包以后不是原话的样子（开头写了 [转发 …] 这类标记，或者说话人认不出）",
    "not_owner": "只有主人能再确认带敏感的",
    "target_changed": "放的时候去处跟当时记下的不一样了（放出名单、来源登记表中间改过）：没放，要放重新明说",
    "origin_withdrawn": "还没放出去，里面那几句原话、或者读回和确认那两句撤回了：没放",
    "outward_stray": "放出来源里收着一个清单里没有、或者跟放出去时不一样的包：撤回了",
    "weak_approve": "带敏感的再确认不收 Grok 上说的（那边认主人不靠员工编号）：在钉钉私聊里说，或者命令行 --approve",
    "nothing_held": "没有等主人再确认的这一条",
    "no_such_release": "没有这一条放出，或者早就撤了",
    "hidden_text": "读回的原话里有读的人看不见、放出去却照样在的东西（链接地址、注释、HTML、零宽字符这类）：不放，要放就照原话读回、不带格式",
}

_SPACE = re.compile(r"\s+")
_ENDS = "。.!！?？"
CONFIRM_RE = re.compile(r"确认放出(\d{4})[。.!]?")
UNDO_RE = re.compile(r"确认撤回(\d{4})[。.!]?")
APPROVE_RE = re.compile(r"确认放出敏感#?(\d{1,9})[。.!]?")
_MARK = re.compile(r"【待放出\s*(\d{4})】")
_UNDO_MARK = re.compile(r"【待撤回\s*(\d{4})】")
_READBACK = re.compile(
    r"【待放出\s*(?P<code>\d{4})】\s*放到\s*[:：]\s*(?P<group>[^｜|\n]+?)\s*[｜|]\s*原话\s*[:：](?P<text>.*)[｜|]\s*要放就回\s*[:：]"
    r"\s*确认放出\s*(?P<again>\d{4})",
    re.S,
)
_UNDO_READBACK = re.compile(
    r"【待撤回\s*(?P<code>\d{4})】\s*放出\s*[#＃]\s*(?P<id>\d{1,9}).*要撤就回\s*[:：]\s*确认撤回\s*(?P<again>\d{4})",
    re.S,
)
_QUOTES = (("「", "」"), ("“", "”"), ("『", "』"), ('"', '"'))
# 主人放别人的话，外面那份写成主人转述（D488 ①，复审第 3 条）：javmem 自己加在那一句前面的标记，跟收件认转发的写法一样
RELAY_NAMED, RELAY_PLAIN = "[转发 自 {name}] ", "[转发] "
_RELAY = re.compile(r"\[转发(?: 自 [^\]\n]+)?\] ")
UNNAMED_PERSON = "未认出的人"  # 打包程序认不出是谁时写的说话人
_BAD_NAME = re.compile(r"[\[\]【】:：。.!！?？\n]")  # 名字里有这些的不写进标记（写进去就认不准了），只写 [转发]
# 读回里读的人看不见、放出去却照样在的东西（复审 5-1）：markdown 链接、图的地址，注释，HTML 标签，链接定义（整行不显示）
_HIDDEN = (
    re.compile(r"\]\s*\("),
    re.compile(r"<!--|-->"),
    re.compile(r"<\s*/?\s*[A-Za-z][^<>]*>"),
    re.compile(r"^\s*\[[^\]]+\]\s*:\s*\S"),
)
_SAME_KEY_SQL = "javmem_outward_same_key"  # 找出处时给账本连接注册的比字函数：窄的（复审第 1 条）
_WIDE_KEY_SQL = "javmem_outward_wide_key"  # 宽的（照 raw.said，v0.12.1 复审第 1 条）
_WIDE_LEAD_SQL = "javmem_outward_wide_lead_key"  # 宽的、去掉句首重点记号的那种写法（0.13.0 发版前复审第 1 条）
_COMMON_HAN = frozenset(
    "的一是了我你他她它们在有和就都也这那个吗呢吧啊不人要说会对"
)  # 粗筛不挑这些字（太常见，筛不掉什么）


def said_fingerprint(said: "Said") -> str:
    """确认那一句照内容的指纹（来源、说话的时刻、说话人、折好的字）：包换了一版、行号挪了，句子编号跟着变，照它认出是同一句。"""
    import hashlib

    key = "\x1f".join((said.source, said.said_at, said.speaker, said.speaker_role, _fold(said.text)))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


# 放出去以前另扫一遍的个人号码（D415 ⑥：手机号、身份证、银行卡这类）：打码模式表只管密钥、密码、验证码、令牌。数字中间的空格、
# 短横先去掉再扫（138 0013 8000、138-0013-8000）
_DIGIT_GAP = re.compile(r"(?<=\d)[\s-]+(?=\d)")
PERSONAL_PATTERNS = (
    ("手机号", re.compile(r"(?<!\d)(?:\+?86|0086)?1[3-9]\d{9}(?!\d)")),
    ("身份证", re.compile(r"(?<![\dXx])\d{17}[\dXx](?![\dXx])")),
    ("银行卡", re.compile(r"(?<![\dXx])\d{16,19}(?![\dXx])")),
    ("邮箱", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
)
LONG_NUMBER = (
    "长号码",
    re.compile(r"\d{11,}"),
)  # 上面几样都没扫到、却有 11 位以上连着的数字（跟别的数字粘在一起的号码）


class OutwardError(Exception):
    """命令行点名的这一条现在做不了（没有、早就撤了、没在等再确认）：什么都没动。"""


# ---------- 放出名单 ----------


@dataclass(frozen=True)
class Topic:
    """同一话题的内外分区及授权来源。"""

    key: str
    names: tuple[str, ...]  # 读回里“放到：X 群”认的名字；第一个是通知里写的
    inner: frozenset[str]  # 里格
    zone: str  # 外格（放出来源的区）
    source: str  # 放出来源
    owner_sources: frozenset[str]  # 主人在这些来源里说的，能放到这个话题的群
    managers: frozenset[str]  # 管理人的名字（打包程序按员工编号认上了才写这个名字）
    manager_sources: frozenset[str]  # 管理人能说的来源（他跟这个话题的机器人的私聊打进的那个目录）

    @property
    def label(self) -> str:
        """返回供操作者识别的话题名称。"""
        return self.names[0]


@dataclass(frozen=True)
class Plan:
    """外发时使用的话题和授权规则。"""

    topics: Mapping[str, Topic]
    anywhere: frozenset[str]  # 主人在这儿说的，能点名任何一个话题的群（总管）
    weak: frozenset[str]  # 认主人不靠员工编号的来源（Grok）：放出的巡检每条都报
    notify_dir: Path | None
    max_age: timedelta
    held_for: timedelta

    def speaking_sources(self) -> frozenset[str]:
        """返回允许在该话题中发言的来源。"""
        found = set(self.anywhere)
        for topic in self.topics.values():
            found |= topic.owner_sources | topic.manager_sources
        return frozenset(found)

    def owner_sources(self) -> frozenset[str]:
        """返回可以确认外发的主人来源。"""
        found = set(self.anywhere)
        for topic in self.topics.values():
            found |= topic.owner_sources
        return frozenset(found)

    def by_zone(self, zone: str) -> Topic | None:
        """按分区查找对应的话题规则。"""
        return next((topic for topic in self.topics.values() if topic.zone == zone), None)

    def by_group(self, written: str) -> Topic | None:
        """按群组查找对应的话题规则。"""
        wanted = _group_key(written)
        for topic in self.topics.values():
            if wanted in {_group_key(name) for name in (*topic.names, topic.key, topic.zone)}:
                return topic
        return None


_TOP_KEYS = {"topics", "anywhere_sources", "weak_sources", "notify_dir", "max_age_days", "held_days"}
_TOPIC_KEYS = {"names", "inner", "source", "owner_sources", "managers", "manager_sources"}


def _texts(value: object, where: str, *, allow_empty: bool = True) -> tuple[str, ...]:
    if value is None and allow_empty:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise ConfigError(f"放出名单里 {where} 要写成文本列表")
    if not value and not allow_empty:
        raise ConfigError(f"放出名单里 {where} 不能是空的")
    return tuple(item.strip() for item in value)


def _speaking(registry: Registry, ids: Sequence[str], where: str) -> frozenset[str]:
    for source_id in ids:
        source = registry.sources.get(source_id)
        if source is None:
            raise ConfigError(f"放出名单里 {where} 写的 {source_id} 不在来源登记表里")
        if source.channel != "chat" or source.share or source.outward:
            raise ConfigError(f"放出名单里 {where} 写的 {source_id} 要是对话来源（不是点名共享、放出用的）")
    return frozenset(ids)


def _days(value: object, default: int, where: str) -> timedelta:
    if value is None:
        return timedelta(days=default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_CONFIRMATION_DAYS:
        raise ConfigError(f"放出名单里 {where} 要写 1 到 60 的整数（天）")
    return timedelta(days=value)


def load_plan(settings: Settings, registry: Registry) -> Plan | None:
    """放出名单（JAVMEM_OUTWARD_FILE）。没设是 None（没开明说才放）；写错了报配置错误，什么都不做。"""
    path = settings.outward_file
    if path is None:
        return None
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        raise ConfigError("放出名单读不了") from None
    except (yaml.YAMLError, RecursionError):
        raise ConfigError("放出名单不是合法的 YAML") from None
    if not isinstance(data, Mapping):
        raise ConfigError("放出名单的写法不对")
    unknown = sorted(str(key) for key in data if key not in _TOP_KEYS)
    if unknown:
        raise ConfigError(f"放出名单里有认不出的栏：{'、'.join(unknown)}")
    entries = data.get("topics")
    if not isinstance(entries, Mapping) or not entries:
        raise ConfigError("放出名单里一个话题都没有")
    topics: dict[str, Topic] = {}
    seen_names: dict[str, str] = {}
    seen_sources: set[str] = set()
    for key, fields in entries.items():
        if not isinstance(key, str) or SOURCE_ID.fullmatch(key) is None:
            raise ConfigError("放出名单里话题的键只能有小写英文、数字和连字符")
        where = f"话题 {key}"
        if not isinstance(fields, Mapping):
            raise ConfigError(f"放出名单里 {where} 的写法不对")
        extra = sorted(str(name) for name in fields if name not in _TOPIC_KEYS)
        if extra:
            raise ConfigError(f"放出名单里 {where} 有认不出的栏：{'、'.join(extra)}")
        source_id = fields.get("source")
        source = registry.outward_source(source_id) if isinstance(source_id, str) else None
        if source is None:
            raise ConfigError(f"放出名单里 {where} 的 source 要是来源登记表里 outward: true 的那条")
        if source_id in seen_sources:
            raise ConfigError(f"放出名单里两个话题用了同一条放出来源 {source_id}")
        seen_sources.add(str(source_id))
        zone = source.default_domain[0]
        inner = _texts(fields.get("inner"), f"{where} 的 inner", allow_empty=False)
        if zone in inner:
            raise ConfigError(f"放出名单里 {where} 的外格 {zone} 不能也写在 inner 里")
        missing = sorted({zone, *inner} - registry.domains)
        if missing:
            raise ConfigError(f"放出名单里 {where} 的区不在来源登记表的 domains 里：{'、'.join(missing)}")
        names = _texts(fields.get("names"), f"{where} 的 names", allow_empty=False)
        for name in (*names, key, zone):
            folded = _group_key(name)
            if seen_names.get(folded, key) != key:
                raise ConfigError(f"放出名单里 {seen_names[folded]}、{key} 两个话题都叫 {name}")
            seen_names[folded] = key
        managers = _texts(fields.get("managers"), f"{where} 的 managers")
        if any(_fold(name) in {_fold(OWNER_SPEAKER), _fold(OWNER_LABEL)} for name in managers):
            raise ConfigError(f"放出名单里 {where} 的管理人不能写“我”“主人”")
        manager_sources = _speaking(
            registry,
            _texts(fields.get("manager_sources"), f"{where} 的 manager_sources"),
            f"{where} 的 manager_sources",
        )
        if managers and not manager_sources:
            raise ConfigError(f"放出名单里 {where} 写了管理人，要写他能说的来源（manager_sources）")
        topics[key] = Topic(
            key=key,
            names=names,
            inner=frozenset(inner),
            zone=zone,
            source=str(source_id),
            owner_sources=_speaking(
                registry, _texts(fields.get("owner_sources"), f"{where} 的 owner_sources"), f"{where} 的 owner_sources"
            ),
            managers=frozenset(managers),
            manager_sources=manager_sources,
        )
    notify = data.get("notify_dir")
    if notify is not None and (not isinstance(notify, str) or not notify.strip()):
        raise ConfigError("放出名单的 notify_dir 要写成路径")
    return Plan(
        topics=topics,
        anywhere=_speaking(registry, _texts(data.get("anywhere_sources"), "anywhere_sources"), "anywhere_sources"),
        weak=_speaking(registry, _texts(data.get("weak_sources"), "weak_sources"), "weak_sources"),
        notify_dir=Path(notify.strip()) if isinstance(notify, str) else None,
        max_age=_days(data.get("max_age_days"), DEFAULT_MAX_AGE_DAYS, "max_age_days"),
        held_for=_days(data.get("held_days"), DEFAULT_HELD_DAYS, "held_days"),
    )


def _library_topics(plan: Plan, registry: Registry, library: str) -> Plan:
    """只留放出来源是这个库的话题（测试库、正式库各放各的）。"""
    kept = {key: topic for key, topic in plan.topics.items() if registry.sources[topic.source].env == library}
    return Plan(
        topics=kept,
        anywhere=plan.anywhere,
        weak=plan.weak,
        notify_dir=plan.notify_dir,
        max_age=plan.max_age,
        held_for=plan.held_for,
    )


# ---------- 比字 ----------


def _fold(text: str) -> str:
    """比字用：兼容字符折成一样的（全角数字、冒号这些），去掉所有空白。"""
    return _SPACE.sub("", unicodedata.normalize("NFKC", text))


def _same(one: str, other: str) -> bool:
    """两句是不是一字不差：去掉空白、句末标点再比（读回里少写、多写一个句号不算不一样）。"""
    return _fold(one).rstrip(_ENDS) == _fold(other).rstrip(_ENDS) != ""


def _same_key(text: object) -> str | None:
    """比字用的样子，跟 _same 一模一样（NFKC、去掉空白、去掉句末标点）：两句的样子相等就是一字不差。空的回 None，什么都不配。
    找出处时注册给账本连接，粗筛也照它比（复审第 1 条：以前粗筛拿读回里的原字 instr，全角半角、空格差一点就筛掉了）。"""
    if not isinstance(text, str):
        return None
    key = _fold(text).rstrip(_ENDS)
    return key or None


def _plain(piece: str) -> str:
    """放出清单里的一句去掉 javmem 自己加的转述标记（D488 ①），剩下读回里的原话。"""
    found = _RELAY.match(piece)
    return piece[found.end() :] if found is not None else piece


def _hidden(piece: str) -> bool:
    """这一句里有没有读的人看不见、放出去却照样在的东西（复审 5-1）：零宽、方向控制这类字符（Unicode 的 Cf）、控制字符、私用区和
    没分配的字，markdown 链接、图的地址，注释，HTML 标签，链接定义。"""
    if any(unicodedata.category(char) in ("Cf", "Cc", "Co", "Cn") and char != "\t" for char in piece):
        return True
    return any(pattern.search(piece) for pattern in _HIDDEN)


def _group_key(text: str) -> str:
    folded = _fold(text).casefold()
    return folded[:-1] if folded.endswith("群") and len(folded) > 1 else folded


def _unquote(text: str) -> str:
    stripped = text.strip()
    for left, right in _QUOTES:
        if len(stripped) > QUOTE_PAIR_WIDTH and stripped.startswith(left) and stripped.endswith(right):
            inner = stripped[len(left) : -len(right)]
            if left not in inner and right not in inner:
                return inner.strip()
    return stripped


def personal_numbers(pieces: Sequence[str]) -> list[str]:
    """放的话里扫到的个人号码种类（手机号、身份证、银行卡、邮箱）。"""
    plain = unicodedata.normalize("NFKC", "\n".join(pieces))
    texts = (plain, _DIGIT_GAP.sub("", plain))  # 原样扫一遍、数字中间的空格短横去掉再扫一遍
    found = [kind for kind, pattern in PERSONAL_PATTERNS if any(pattern.search(text) for text in texts)]
    if not found and any(LONG_NUMBER[1].search(text) for text in texts):
        found.append(LONG_NUMBER[0])
    return found


def pieces_of(text: str) -> list[str]:
    """读回里的原话切成一句一句（和原文索引切句一样切）。"""
    found: list[str] = []
    for line in _unquote(text).splitlines():
        found += split_sentences(line)
    return found


# ---------- 原话：一句话（连同续行）是原文索引里同一个包、同一小节、同一行的那几句 ----------


@dataclass(frozen=True)
class Said:
    """携带来源和位置的原文发言。"""

    packet_id: str
    revision: int
    section_no: int
    line_no: int
    seq: int  # 这句话头一句在包里的先后
    last_seq: int
    ref: str  # 头一句的句子编号
    text: str  # 几句用换行连起来
    sentences: int
    speaker: str
    speaker_role: str
    origin: str
    quoted: bool
    said_at: str
    epoch: int
    source: str
    partitions: tuple[str, ...]
    sensitive: tuple[str, ...]

    @property
    def at(self) -> str:
        """放出清单里记的编号：句子编号带上第几版（复审 5-4：句子编号不带版本，包换了一版，同一个编号上可能已经是别的话了）。"""
        return f"{self.ref}@{self.revision}"


_SAID_SQL = (
    "SELECT s.packet_id, s.revision, s.section_no, s.line_no, s.seq, s.sentence_id, s.text, s.speaker, s.speaker_role,"
    " s.origin, s.quoted, s.said_at, s.said_at_epoch, s.withdrawn_at, p.source, p.partitions, p.sensitive"
    " FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
)
_LIVE = "p.state = 'current' AND p.withdrawn_at IS NULL AND p.env = ? AND s.section_kind = 'raw'"


def _utterance(conn: sqlite3.Connection, packet_id: str, revision: int, section_no: int, line_no: int) -> Said | None:
    """这一句话（连同续行切出来的几句）。有一句撤回了的当没有。"""
    rows = conn.execute(
        f"{_SAID_SQL} WHERE s.packet_id = ? AND s.revision = ? AND s.section_kind = 'raw' AND s.section_no = ?"
        " AND s.line_no = ? ORDER BY s.sentence_no",
        (packet_id, revision, section_no, line_no),
    ).fetchall()
    if not rows or any(row["withdrawn_at"] is not None for row in rows):
        return None
    first = rows[0]
    return Said(
        packet_id=packet_id,
        revision=revision,
        section_no=section_no,
        line_no=line_no,
        seq=int(first["seq"]),
        last_seq=int(rows[-1]["seq"]),
        ref=str(first["sentence_id"]),
        text="\n".join(str(row["text"]) for row in rows),
        sentences=len(rows),
        speaker=str(first["speaker"]),
        speaker_role=str(first["speaker_role"]),
        origin=str(first["origin"]),
        quoted=any(bool(row["quoted"]) for row in rows),
        said_at=str(first["said_at"]),
        epoch=int(first["said_at_epoch"]),
        source=str(first["source"]),
        partitions=tuple(json.loads(first["partitions"] or "[]")),
        sensitive=tuple(json.loads(first["sensitive"] or "[]")),
    )


def _candidates(conn: sqlite3.Connection, library: str, sources: Iterable[str], since: int) -> list[Said]:
    """能说的来源里、since 以后、人说的、像确认的那几句话（照先后）。"""
    wanted = sorted(sources)
    if not wanted:
        return []
    rows = conn.execute(
        f"SELECT DISTINCT s.packet_id, s.revision, s.section_no, s.line_no, s.said_at_epoch, s.seq"
        f" FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        f" WHERE {_LIVE} AND p.source IN ({', '.join('?' for _ in wanted)}) AND s.said_at_epoch >= ?"
        " AND s.speaker_role IN ('owner', 'other') AND s.withdrawn_at IS NULL"
        " AND (s.text LIKE '%确认放出%' OR s.text LIKE '%确认撤回%')"
        " ORDER BY s.said_at_epoch, s.packet_id, s.seq",
        (library, *wanted, since),
    ).fetchall()
    found: dict[tuple[str, int, int, int], Said] = {}
    for row in rows:
        key = (str(row["packet_id"]), int(row["revision"]), int(row["section_no"]), int(row["line_no"]))
        if key not in found:
            said = _utterance(conn, *key)
            if said is not None:
                found[key] = said
    return sorted(found.values(), key=lambda one: (one.epoch, one.packet_id, one.seq))


def _readbacks(
    conn: sqlite3.Connection, library: str, confirm: Said, marker: str, mark: re.Pattern[str], code: str
) -> list[Said]:
    """同一个来源里、确认以前 30 分钟以内、机器人说的、带这个记号的读回。"""
    rows = conn.execute(
        f"SELECT DISTINCT s.packet_id, s.revision, s.section_no, s.line_no"
        f" FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        f" WHERE {_LIVE} AND p.source = ? AND s.speaker_role = ? AND s.withdrawn_at IS NULL"
        " AND s.said_at_epoch BETWEEN ? AND ? AND s.text LIKE ?",
        (library, confirm.source, ROLE_BOT, confirm.epoch - int(WINDOW.total_seconds()), confirm.epoch, f"%{marker}%"),
    ).fetchall()
    found = []
    for row in rows:
        said = _utterance(
            conn, str(row["packet_id"]), int(row["revision"]), int(row["section_no"]), int(row["line_no"])
        )
        if said is None or said.origin != ORIGIN_SAID:
            continue
        if said.packet_id == confirm.packet_id and said.seq >= confirm.seq:
            continue  # 在确认后面
        codes = [unicodedata.normalize("NFKC", one) for one in mark.findall(said.text)]
        if code in codes:
            found.append(said)
    return found


def _asked_by(conn: sqlite3.Connection, readback: Said, confirm: Said) -> bool:
    """读回是对着说确认的这个人的：同一小节里，读回前面最近的那一句人话是他说的（他刚叫机器人放）。前面没有人话的不算。"""
    row = conn.execute(
        "SELECT speaker, speaker_role FROM raw_sentences WHERE packet_id = ? AND revision = ? AND section_kind = 'raw'"
        " AND section_no = ? AND seq < ? AND speaker_role IN ('owner', 'other') ORDER BY seq DESC LIMIT 1",
        (readback.packet_id, readback.revision, readback.section_no, readback.seq),
    ).fetchone()
    return row is not None and (row["speaker"], row["speaker_role"]) == (confirm.speaker, confirm.speaker_role)


def _quiet_between(conn: sqlite3.Connection, readback: Said, confirm: Said) -> bool:
    """读回和确认在同一个包、同一小节，读回在前，中间没有人说过话。"""
    if (readback.packet_id, readback.revision, readback.section_no) != (
        confirm.packet_id,
        confirm.revision,
        confirm.section_no,
    ):
        return False
    between = conn.execute(
        "SELECT 1 FROM raw_sentences WHERE packet_id = ? AND revision = ? AND section_kind = 'raw' AND section_no = ?"
        " AND seq > ? AND seq < ? AND speaker_role IN ('owner', 'other') LIMIT 1",
        (confirm.packet_id, confirm.revision, confirm.section_no, readback.last_seq, confirm.seq),
    ).fetchone()
    return between is None


@dataclass(frozen=True)
class _Match:
    """原文索引里跟读回某一句一样的一句（原话、附件都找，所有区都找，撤回了、还没彻底删的也在里面）。"""

    ref: str
    packet_id: str
    revision: int
    section_kind: str
    section_no: int
    seq: int
    epoch: int
    speaker: str
    speaker_role: str
    origin: str
    quoted: bool
    source: str
    partitions: tuple[str, ...]
    sensitive: tuple[str, ...]
    live: bool  # 这一句、它的包都没撤回

    @property
    def at(self) -> str:
        return f"{self.ref}@{self.revision}"


def _wide_key(text: object) -> str | None:
    """宽的比法（v0.12.1 复审第 1 条）：照 raw.said 的 said()，去行首的 [转发 …]、[外部:…]、[语音] 和引用的 “> ”，全角半角、大小写、
    零宽字、空白、标点、引号都不算差别。认 private 和敏感标记、认原来是谁说的用它；管理人核“自己说过的”照旧用窄的（_same_key）。"""
    if not isinstance(text, str):
        return None
    return said_form(text).key or None


def _wide_keys(text: object) -> tuple[str, ...]:
    """宽的比法的几种写法：said 的；句首有重点记号（🔴🟠🟡🔄📈📉 加空格）的，再加上去掉了的（raw.said.forms，跟 javmem.application.governance.repeats 认撤回过的
    话一样；0.13.0 发版前复审第 1 条：读回把 private 那一句句首的 🔴 去了，以前认不出）。一边有记号、两边都有都对得上。"""
    if not isinstance(text, str):
        return ()
    return tuple(dict.fromkeys(form.key for form in said_forms(text) if form.key))


def _wide_lead_key(text: object) -> str | None:
    """宽的、去掉句首重点记号的那种写法；句首没有记号的是 None（找出处时注册给账本连接）。"""
    keys = _wide_keys(text)
    return keys[1] if len(keys) > 1 else None


def _is_han(char: str) -> bool:
    return "\u3400" <= char <= "\u4dbf" or "\u4e00" <= char <= "\u9fff" or "\U00020000" <= char <= "\U0003134f"


@lru_cache(maxsize=1)
def _nfkc_sources() -> dict[str, frozenset[str]]:
    """NFKC 以后折成这个字的别的字（兼容汉字、部首、带圈带括号的这些）。"""
    found: dict[str, set[str]] = {}
    for code in range(0x110000):
        if SURROGATE_START <= code <= SURROGATE_END:
            continue
        char = chr(code)
        folded = unicodedata.normalize("NFKC", char)
        if folded != char:
            for target in set(folded):
                found.setdefault(target, set()).add(char)
    return {target: frozenset(chars) for target, chars in found.items()}


def _sieve_chars(piece: str) -> list[str]:
    """粗筛用的字：这一句宽的样子（said 的 key：去掉了行首记号、网页标签这些）里的汉字，挑不常见、出现得少的两个。原文要是窄的、
    宽的比法下跟它一样，一定有这两个字、或者 NFKC 折成它们的字（汉字不受大小写、标点、零宽字这些影响；窄的一样的原文有这一句全部
    的汉字，宽的一样的原文有宽的样子里全部的汉字）。不从读回原样挑：读回写「[语音] ……」、原话没有这个记号的，会挑中“语”“音”、
    把原话筛掉（a0738fb 复审第 2 条）。一个汉字都没有的回空的：这一句只能整本比。"""
    chars = [char for char in unicodedata.normalize("NFKC", said_form(piece).key) if _is_han(char)]
    rare = [char for char in dict.fromkeys(chars) if char not in _COMMON_HAN] or list(dict.fromkeys(chars))
    rare.sort(key=chars.count)
    return rare[:2]


_MATCH_SQL = (
    "SELECT s.sentence_id, s.packet_id, s.revision, s.section_kind, s.section_no, s.line_no, s.seq, s.said_at_epoch, s.text, s.speaker,"
    " s.speaker_role, s.origin, s.quoted, s.withdrawn_at AS one, p.withdrawn_at AS whole, p.source, p.partitions, p.sensitive"
    " FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
)
_MATCH_WHERE = f"p.state = 'current' AND p.env = ? AND s.section_kind IN ('{SECTION_RAW}', '{SECTION_ATTACHMENT}')"


def _match_row(row: sqlite3.Row) -> _Match:
    return _Match(
        ref=str(row["sentence_id"]),
        packet_id=str(row["packet_id"]),
        revision=int(row["revision"]),
        section_kind=str(row["section_kind"]),
        section_no=int(row["section_no"] or 0),
        seq=int(row["seq"] or 0),
        epoch=int(row["said_at_epoch"] or 0),
        speaker=str(row["speaker"] or ""),
        speaker_role=str(row["speaker_role"] or ""),
        origin=str(row["origin"] or ""),
        quoted=bool(row["quoted"]),
        source=str(row["source"]),
        partitions=tuple(json.loads(row["partitions"] or "[]")),
        sensitive=tuple(json.loads(row["sensitive"] or "[]")),
        live=row["one"] is None and row["whole"] is None,
    )


def _sieve(chars: Sequence[str]) -> tuple[str, list[object]]:
    """粗筛：一句里有这几个字之一（连 NFKC 折成它们的字一起找）。"""
    forms = sorted({one for char in chars for one in (char, *_nfkc_sources().get(char, ()))})
    return "(" + " OR ".join("instr(s.text, ?) > 0" for _ in forms) + ")", list(forms)


def _matches(
    conn: sqlite3.Connection, library: str, pieces: Sequence[str]
) -> tuple[list[list[_Match]], list[list[_Match]], list[_Match]]:
    """读回的每一句，在这个库原文索引里一样的那些句子（照先后），回（窄的比法一样的, 宽的比法一样的, 敏感那一边包含着的）。一句对一句
    一次扫完：给连接注册比字函数，先照每一句挑的两个汉字粗筛（汉字连 NFKC 折成它的那些一起找，不会漏），筛剩的再照两种比法比。原话、
    附件都找（v0.12.1 复审第 1 条：附件里的一句、带行首记号的一句、大小写不一样的一句，以前都认不出）。宽的带上去掉句首重点记号的写法；
    再拿读回连着的几段跟原文“一整句话”比，敏感、private 的那几句另比包含（_whole_lines，0.13.0 发版前复审第 1 条）。"""
    narrow = [_same_key(piece) for piece in pieces]
    wide = [set(_wide_keys(piece)) for piece in pieces]
    narrow_found: list[list[_Match]] = [[] for _ in pieces]
    wide_found: list[list[_Match]] = [[] for _ in pieces]
    narrow_keys = sorted({key for key in narrow if key is not None})
    wide_keys = sorted({key for keys in wide for key in keys})
    if not narrow_keys and not wide_keys:
        return narrow_found, wide_found, []
    conn.create_function(_SAME_KEY_SQL, 1, _same_key, deterministic=True)
    conn.create_function(_WIDE_KEY_SQL, 1, _wide_key, deterministic=True)
    conn.create_function(_WIDE_LEAD_SQL, 1, _wide_lead_key, deterministic=True)
    sieves: list[str] | None = []
    params: list[object] = [library]
    for piece in pieces:
        chars = _sieve_chars(piece)
        if not chars:
            sieves = None  # 有一句没有汉字：整本比
            break
        parts = []
        for char in chars:
            forms = sorted({char, *_nfkc_sources().get(char, ())})
            parts.append("(" + " OR ".join("instr(s.text, ?) > 0" for _ in forms) + ")")
            params += forms
        assert sieves is not None
        sieves.append("(" + " AND ".join(parts) + ")")
    if sieves is None:
        params = [library]
    sieve = "(" + " OR ".join(sieves) + ")" if sieves else "1"
    marks = ", ".join("?" for _ in wide_keys)
    compare = " OR ".join(
        filter(
            None,
            (
                f"{_WIDE_KEY_SQL}(s.text) IN ({marks}) OR {_WIDE_LEAD_SQL}(s.text) IN ({marks})" if wide_keys else "",
                f"{_SAME_KEY_SQL}(s.text) IN ({', '.join('?' for _ in narrow_keys)})" if narrow_keys else "",
            ),
        )
    )
    rows = conn.execute(
        f"{_MATCH_SQL} WHERE {_MATCH_WHERE} AND CASE WHEN {sieve} THEN ({compare}) ELSE 0 END"
        " ORDER BY s.said_at_epoch, s.packet_id, s.seq",
        (*params, *wide_keys, *wide_keys, *narrow_keys),
    ).fetchall()
    for row in rows:
        match = _match_row(row)
        narrow_key, wide_key = _same_key(row["text"]), set(_wide_keys(row["text"]))
        for index in range(len(pieces)):
            if narrow[index] is not None and narrow[index] == narrow_key:
                narrow_found[index].append(match)
            if wide[index] & wide_key:
                wide_found[index].append(match)
    contained = _whole_lines(conn, library, pieces, narrow_found, wide_found)
    return narrow_found, wide_found, contained


def _whole_lines(
    conn: sqlite3.Connection,
    library: str,
    pieces: Sequence[str],
    narrow_found: list[list[_Match]],
    wide_found: list[list[_Match]],
) -> list[_Match]:
    """读回连着的几段，跟原文“一整句话”（同一个包、同一版、同一小节、同一行，续行切出来的几句接起来）比（0.13.0 发版前复审第 1 条）：原话
    一句话中间换了行、读回接成一行的，原话一行、读回在中间换了行的，一句对一句都对不上，接起来就对上了。对上了的，那几段每一段都算对上了
    那一整句话里的每一句（窄的、宽的各比各的，宽的带去掉句首重点记号的写法；加进 narrow_found、wide_found）。

    敏感、private 那一边宁严：带标记的包里的一句话（整句、里面每一句），跟读回整段（连着的几段）一个包着另一个、短的那边有 MIN_CHARS 个字
    以上，就算碰着了，回这几句（只拿来认标记、记出处；认谁说的、管理人核自己说过的不看它）。候选照读回每一句挑的那两个汉字粗筛：只要有
    一个字对得上的那一句话就拿来比（读回里一大段、原话只是其中一截的，挑的字不一定在那一截里，这一种照粗筛能找到的算）。"""
    runs = [(start, end) for start in range(len(pieces)) for end in range(start + 1, len(pieces) + 1)]
    run_narrow = {run: _same_key("".join(pieces[run[0] : run[1]])) for run in runs}
    run_wide = {run: set(_wide_keys("".join(pieces[run[0] : run[1]]))) for run in runs}
    readback = run_wide[(0, len(pieces))]
    order = " ORDER BY s.packet_id, s.revision, s.section_kind, s.section_no, s.line_no, s.sentence_no"
    chars = sorted({char for piece in pieces for char in _sieve_chars(piece)})
    if chars:  # 粗筛出有那几个字的句子所在的那几句话，再一包一包取全（一句话里别的几句不一定有那几个字）
        sieve, params = _sieve(chars)
        keys = {
            tuple(row)
            for row in conn.execute(
                "SELECT DISTINCT s.packet_id, s.revision, s.section_kind, s.section_no, s.line_no FROM raw_sentences AS s"
                f" JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision WHERE {_MATCH_WHERE} AND {sieve}",
                (library, *params),
            )
        }
        rows = [
            row
            for packet_id, revision in sorted({key[:2] for key in keys})
            for row in conn.execute(
                f"{_MATCH_SQL} WHERE s.packet_id = ? AND s.revision = ? AND {_MATCH_WHERE}{order}",
                (packet_id, revision, library),
            )
            if (row["packet_id"], row["revision"], row["section_kind"], row["section_no"], row["line_no"]) in keys
        ]
    else:  # 读回里一个汉字都没有：整本一回扫完（跟一句对一句那一遍一样）
        rows = conn.execute(f"{_MATCH_SQL} WHERE {_MATCH_WHERE}{order}", (library,)).fetchall()
    contained: list[_Match] = []
    for _, group in groupby(
        rows,
        key=lambda row: (row["packet_id"], row["revision"], row["section_kind"], row["section_no"], row["line_no"]),
    ):
        line = list(group)  # 一整句话：续行切出来的几句，照先后
        found = [_match_row(row) for row in line]
        joined = "".join(str(row["text"]) for row in line)
        narrow_key, wide_key = _same_key(joined), set(_wide_keys(joined))
        for run in runs:
            if len(line) == 1 and run[1] - run[0] == 1:
                continue  # 一句对一句：上面比过了
            if narrow_key is not None and run_narrow[run] == narrow_key:
                for index in range(*run):
                    narrow_found[index] += found
            if wide_key & run_wide[run]:
                for index in range(*run):
                    wide_found[index] += found
        if any(one.sensitive for one in found):
            theirs = wide_key | {key for row in line for key in _wide_keys(row["text"])}
            if any(len(key) >= SAID_MIN_CHARS and any(key in whole for whole in readback) for key in theirs) or any(
                len(key) >= SAID_MIN_CHARS and any(key in big for big in theirs)
                for run in runs
                for key in run_wide[run]
            ):
                contained += found
    return contained


def _nameable(name: str, piece: str, patterns: Sequence[object]) -> bool:
    """javmem 自己加进转述标记的名字能不能写（v0.12.1 复审第 3 条）：认得出是谁、没有读的人看不见的字、扫不到号码和密钥、写进去
    以后那一句照样切成一句。不能写的只写 [转发]。"""
    if not name or name == UNNAMED_PERSON or _BAD_NAME.search(name) or _hidden(name):
        return False
    if personal_numbers([name]) or scan_types(name, patterns):  # type: ignore[arg-type]
        return False
    return len(split_sentences(RELAY_NAMED.format(name=name) + piece)) == 1


def _relay_marker(
    matches: Sequence[_Match],
    wide: Sequence[_Match],
    readback: Said,
    topic: Topic,
    piece: str,
    patterns: Sequence[object],
) -> str:
    """主人放的这一句原来是谁说的（D488 ①），回加在前面的标记（matches 是窄的、宽的比法一样的那些合起来，同一句可能出现两回，
    下面只看有没有、最早的、有哪几个名字，重了不碍事；wide 是宽的那一份；javmem 自己放出去的那几份都不在里面）。判“主人自己先说
    过”只认宽的（窄的把句末问号去掉，主人问的「……？」跟同事说的「……。」算成一样；5264fe8 复审），判“有别人说过”照旧两份合起来：
    - 主人自己先说过（没撤回、比别人都早，不是这一回叫机器人放的时候贴给它的）、哪儿都找不到人说过（主人口述的，机器人说的、改写过
      的）：""，照旧写“我”；
    - 别人说过：只有一个人、名字是这个话题里格没撤回的句子里的、名字写得进去的（_nameable），「[转发 自 他] 」；别的「[转发] 」；
    - 人说过、却是转发、外部、引用、附件里来的（原话不是他的）：「[转发] 」。
    v0.12.1 复审第 2 条：主人把同事的话原样贴给机器人再叫它放、在别处不带引用重打一遍的，以前算成主人原话。"""
    asked = (readback.packet_id, readback.revision, readback.section_no)

    def pasted(one: _Match) -> bool:  # 这一回叫机器人放的时候主人贴给它的：同一段会话、读回前面
        return (
            one.speaker_role == ROLE_OWNER
            and (one.packet_id, one.revision, one.section_no) == asked
            and one.seq < readback.seq
        )

    # 主人自己撤回了的那几句不算证据（他现在又说了一遍：照“我”）；别人的撤回了也算（话照样不是主人的）
    people = [
        one
        for one in matches
        if one.speaker_role in (ROLE_OWNER, ROLE_OTHER)
        and not pasted(one)
        and (one.live or one.speaker_role != ROLE_OWNER)
    ]
    said = [one for one in people if one.origin == ORIGIN_SAID and not one.quoted and one.section_kind == SECTION_RAW]
    others = [one for one in said if one.speaker_role == ROLE_OTHER]
    first = min((one.epoch for one in others), default=None)
    exact = set(wide)
    if any(
        one.speaker_role == ROLE_OWNER and one.live and one in exact and (first is None or one.epoch < first)
        for one in said
    ):
        return ""
    if not people:
        return ""
    names = {one.speaker.strip() for one in others}
    local = {one.speaker.strip() for one in others if one.live and topic.inner & set(one.partitions)}
    if len(names) == 1:
        (name,) = names
        if name in local and _nameable(name, piece, patterns):
            return RELAY_NAMED.format(name=name)
    return RELAY_PLAIN


# ---------- 报告 ----------


@dataclass
class ScanReport:
    """记录本轮外发扫描、确认和撤回的处理结果。"""

    library: str
    enabled: bool = True
    released: list[int] = field(default_factory=list)
    held: list[int] = field(default_factory=list)
    undone: list[int] = field(default_factory=list)
    expired: list[int] = field(default_factory=list)
    refused: list[dict[str, str]] = field(default_factory=list)  # 哪一句（句子编号）、为什么；不抄原话
    notices: int = 0
    problems: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        """转为可写入操作报告的结构化数据。"""
        return asdict(self)


@dataclass
class _Who:
    role: str  # owner、manager
    name: str
    weak: bool


@dataclass
class _Scan:
    settings: Settings
    library: Library
    registry: Registry
    plan: Plan
    conn: sqlite3.Connection
    now: datetime
    report: ScanReport
    withdraw: list[str] = field(default_factory=list)

    @property
    def stamp(self) -> str:
        return iso(self.now)

    # ----- 记一笔 -----

    def event(
        self,
        ref: str,
        kind: str,
        result: str,
        *,
        reason: str | None = None,
        outward_id: int | None = None,
        who: _Who | None = None,
        said: Said | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO outward_events (ref, fingerprint, kind, result, reason, outward_id, by_role, by_name, source,"
            " weak, said_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ref,
                said_fingerprint(said) if said else None,
                kind,
                result,
                reason,
                outward_id,
                who.role if who else None,
                who.name if who else None,
                said.source if said else None,
                int(bool(who and who.weak)),
                said.said_at if said else None,
                self.stamp,
            ),
        )
        if result == REFUSED:
            self.report.refused.append({"ref": ref, "kind": kind, "reason": str(reason)})

    def refuse(self, said: Said, kind: str, reason: str, who: _Who | None = None) -> None:
        self.event(said.ref, kind, REFUSED, reason=reason, who=who, said=said)

    # ----- 认人 -----

    def who(self, said: Said) -> _Who | None:
        weak = said.source in self.plan.weak
        if said.speaker_role == ROLE_OWNER and said.source in self.plan.owner_sources():
            return _Who("owner", OWNER_LABEL, weak)
        if said.speaker_role == ROLE_OTHER and any(
            said.speaker in topic.managers and said.source in topic.manager_sources
            for topic in self.plan.topics.values()
        ):
            return _Who("manager", said.speaker, weak)
        return None

    def may_use(self, who: _Who, said: Said, topic: Topic) -> bool:
        if who.role == "owner":
            return said.source in self.plan.anywhere or said.source in topic.owner_sources
        return who.name in topic.managers and said.source in topic.manager_sources

    # ----- 一句确认 -----

    def handle(self, said: Said) -> None:
        if (
            self.conn.execute(
                "SELECT 1 FROM outward_events WHERE ref = ? OR fingerprint = ?", (said.ref, said_fingerprint(said))
            ).fetchone()
            is not None
        ):
            return  # 处理过了（包换了一版、行号挪了的，照内容认）
        if said.origin != ORIGIN_SAID or said.quoted:
            return  # 转发的、引用的：不是他自己这时候说的
        text = _fold(said.text)
        if not text.startswith(("确认放出", "确认撤回")):
            return  # 话里顺带提到“确认放出”的，不是确认
        release, undo, approve = CONFIRM_RE.fullmatch(text), UNDO_RE.fullmatch(text), APPROVE_RE.fullmatch(text)
        kind = UNDO if text.startswith("确认撤回") else (APPROVE if text.startswith("确认放出敏感") else RELEASE)
        who = self.who(said)
        if who is None:
            self.refuse(said, kind, "not_allowed_person")
            return
        if said.sentences != 1 or not (release or undo or approve):
            self.refuse(said, kind, "confirm_not_exact", who)
            return
        if approve:
            self.approve(said, who, int(approve.group(1)))
        elif undo:
            self.undo(said, who, unicodedata.normalize("NFKC", undo.group(1)))
        elif release:
            self.release(said, who, unicodedata.normalize("NFKC", release.group(1)))

    def find_readback(
        self, said: Said, who: _Who, kind: str, marker: str, mark: re.Pattern[str], code: str
    ) -> Said | None:
        found = _readbacks(self.conn, self.library.name, said, marker, mark, code)
        if not found:
            self.refuse(said, kind, "no_readback", who)
            return None
        theirs = [one for one in found if _quiet_between(self.conn, one, said) and _asked_by(self.conn, one, said)]
        if not theirs:
            self.refuse(said, kind, "readback_not_theirs", who)
            return None
        if len({(one.packet_id, one.section_no, one.line_no) for one in theirs}) > 1:
            self.refuse(said, kind, "readback_ambiguous", who)
            return None
        return theirs[0]

    def release(self, said: Said, who: _Who, code: str) -> None:
        readback = self.find_readback(said, who, RELEASE, "【待放出", _MARK, code)
        if readback is None:
            return
        if len(_MARK.findall(readback.text)) != 1:
            self.refuse(said, RELEASE, "readback_unreadable", who)
            return
        parsed = _READBACK.search(readback.text)
        if parsed is None or unicodedata.normalize("NFKC", parsed["again"]) != code:
            self.refuse(said, RELEASE, "readback_unreadable", who)
            return
        topic = self.plan.by_group(parsed["group"])
        if topic is None:
            self.refuse(said, RELEASE, "unknown_group", who)
            return
        if not self.may_use(who, said, topic):
            self.refuse(said, RELEASE, "not_this_topic", who)
            return
        pieces = pieces_of(parsed["text"])
        if not pieces:
            self.refuse(said, RELEASE, "empty", who)
            return
        if any(_hidden(piece) for piece in pieces):  # 读的人看不见的东西不放出去（复审 5-1）
            self.refuse(said, RELEASE, "hidden_text", who)
            return
        if len(pieces) > MAX_PIECES or sum(len(piece) for piece in pieces) > MAX_CHARS:
            self.refuse(said, RELEASE, "too_long", who)
            return
        copies = {key for key, source in self.registry.sources.items() if source.outward}  # javmem 自己放出去的那几份
        patterns = load_patterns(self.settings.redaction_file)
        origin_refs: set[str] = set()
        tags: set[str] = set(said.sensitive) | set(readback.sensitive)
        content: list[str] = []
        relays: list[bool] = []
        narrow_all, wide_all, contained = _matches(self.conn, self.library.name, pieces)
        # 带标记的话跟读回一个包着另一个的（0.13.0 发版前复审第 1 条，宁严）：标记、出处照样算
        tags |= {tag for one in contained for tag in one.sensitive}
        origin_refs |= {one.at for one in contained if one.source not in copies}
        for piece, narrow, wide in zip(pieces, narrow_all, wide_all, strict=True):
            # 敏感标记、private：窄的、宽的两份对上的合起来（宽的不是窄的外面宽一圈：宽的留着“？”、数字中间的空格也算数，两边各对得上
            # 一些；a0738fb 复审第 1 条）。宽的让行首记号、引用、大小写、零宽字、标点不算差别，附件也算。哪个区里的都算（总管那儿能把
            # 别的话题的话放出去；同一句在哪儿带着标记都不松），撤回了、还没彻底删的也算，以前放出去、带 from-private 的那一份也算
            tags |= {tag for one in (*narrow, *wide) for tag in one.sensitive}
            originals = [one for one in narrow if one.source not in copies]
            # 出处一处不落都记、带第几版（彻底删除、撤回哪一包都找得到这一条）；宽的比法认出来、带着标记的那几句也记
            origin_refs |= {one.at for one in originals}
            origin_refs |= {one.at for one in (*narrow, *wide) if one.sensitive and one.source not in copies}
            if who.role == "manager":  # 管理人核“自己说过的”：照旧窄的比法，只认原话
                mine = [
                    one
                    for one in originals
                    if one.live
                    and one.section_kind == SECTION_RAW
                    and topic.inner & set(one.partitions)
                    and one.speaker == who.name
                    and one.speaker_role == ROLE_OTHER
                    and one.origin == ORIGIN_SAID
                    and not one.quoted
                    and one.source in topic.manager_sources
                ]
                if not mine:
                    self.refuse(said, RELEASE, "not_own_words", who)
                    return
                marker = ""
            else:  # 主人放别人的话：写成转述，不算主人原话（D488 ①）；认谁说的也取窄的、宽的两份合起来（跟标记一样）
                marker = _relay_marker(
                    [one for one in (*narrow, *wide) if one.source not in copies],
                    [one for one in wide if one.source not in copies],
                    readback,
                    topic,
                    piece,
                    patterns,
                )
            content.append(marker + piece)
            relays.append(bool(marker))
        hits = scan_types("\n".join(pieces), patterns) + personal_numbers(pieces)
        # 带标记（private 也算）、扫到号码的：主人放的、管理人放的都不拒，记成 held 等主人再确认（D415 ⑥，D423）；
        # 管理人自己放不出去，再确认只认主人（approve 里核）
        reasons = sorted(tags) + [f"扫到:{kind}" for kind in sorted(set(hits))]
        speaker = OWNER_SPEAKER if who.role == "owner" else who.name
        if not self.renders(topic, speaker, who, content, relays, from_private=_from_private(tags)):
            self.refuse(said, RELEASE, "unrenderable", who)
            return
        joined = _fold("".join(pieces))
        for row in self.conn.execute(
            "SELECT outward_id, content FROM outward_releases WHERE zone = ? AND state IN (?, ?, ?)",
            (topic.zone, PENDING, HELD, ACTIVE),
        ):
            if _fold("".join(_plain(one) for one in json.loads(row["content"]))) == joined:
                self.event(
                    said.ref,
                    RELEASE,
                    REFUSED,
                    reason="already_out",
                    outward_id=int(row["outward_id"]),
                    who=who,
                    said=said,
                )
                return
        state = HELD if reasons else PENDING
        cursor = self.conn.execute(
            "INSERT INTO outward_releases (topic, zone, source, state, by_role, by_name, confirm_ref, readback_ref, weak,"
            " content, origin_refs, sensitive, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                topic.key,
                topic.zone,
                topic.source,
                state,
                who.role,
                who.name,
                said.at,
                readback.at,
                int(who.weak),
                json.dumps(content, ensure_ascii=False),
                json.dumps(sorted(origin_refs), ensure_ascii=False),
                json.dumps(reasons, ensure_ascii=False),
                self.stamp,
                self.stamp,
            ),
        )
        outward_id = int(cursor.lastrowid or 0)
        self.event(said.ref, RELEASE, HELD if reasons else DONE, outward_id=outward_id, who=who, said=said)
        if reasons:
            self.report.held.append(outward_id)

    def renders(
        self,
        topic: Topic,
        speaker: str,
        who: _Who,
        content: Sequence[str],
        relays: Sequence[bool],
        *,
        from_private: bool = False,
    ) -> bool:
        """打成包照收件的读法读一遍：每一句都是这个人说的（主人转述别人的那几句是转发，别的是他自己的原话；不是外部、引用），
        切出来的句子和要放的一句对一句。"""
        source = self.registry.sources[topic.source]
        packet_id = next_packet_id(self.now.replace(second=0, microsecond=0), source.id, set())
        rendered = _render(source, self.library, packet_id, self.now, speaker, content, from_private=from_private)
        try:
            packet = validate_packet(
                rendered.encode("utf-8"),
                filename=f"{packet_id}.md",
                directory=source.id,
                library=self.library.name,
                registry=self.registry,
            )
        except Rejected:
            return False
        role = ROLE_OWNER if who.role == "owner" else ROLE_OTHER
        sentences = list(iter_sentences(packet))
        if len(sentences) != len(content):
            return False
        return all(
            one.origin == (ORIGIN_RELAYED if relayed else ORIGIN_SAID)
            and one.speaker_role == role
            and not one.quoted
            and one.section_kind == SECTION_RAW
            and one.speaker == speaker
            and _fold(one.text) == _fold(piece)
            for one, piece, relayed in zip(sentences, content, relays, strict=True)
        )

    def approve(self, said: Said, who: _Who, outward_id: int) -> None:
        if who.role != "owner":
            self.refuse(said, APPROVE, "not_owner", who)
            return
        if who.weak:
            self.refuse(said, APPROVE, "weak_approve", who)
            return
        row = self.conn.execute("SELECT * FROM outward_releases WHERE outward_id = ?", (outward_id,)).fetchone()
        if row is None or row["state"] != HELD:
            self.event(said.ref, APPROVE, REFUSED, reason="nothing_held", outward_id=outward_id, who=who, said=said)
            return
        if (
            _target_problem(self.plan, self.registry, row) is not None
        ):  # 去处变了：不放，这一条作废（往严的方向，谁说都一样）
            self.event(said.ref, APPROVE, REFUSED, reason="target_changed", outward_id=outward_id, who=who, said=said)
            self.cancel(row, "target_changed", "去处变了")
            return
        topic = self.plan.by_zone(str(row["zone"]))
        assert topic is not None
        if not self.may_use(who, said, topic):
            self.event(said.ref, APPROVE, REFUSED, reason="not_this_topic", outward_id=outward_id, who=who, said=said)
            return
        self.conn.execute(
            "UPDATE outward_releases SET state = ?, approve_ref = ?, updated_at = ? WHERE outward_id = ?",
            (PENDING, said.at, self.stamp, outward_id),
        )
        self.event(said.ref, APPROVE, DONE, outward_id=outward_id, who=who, said=said)

    def undo(self, said: Said, who: _Who, code: str) -> None:
        readback = self.find_readback(said, who, UNDO, "【待撤回", _UNDO_MARK, code)
        if readback is None:
            return
        parsed = _UNDO_READBACK.search(readback.text)
        if (
            parsed is None
            or len(_UNDO_MARK.findall(readback.text)) != 1
            or unicodedata.normalize("NFKC", parsed["again"]) != code
        ):
            self.refuse(said, UNDO, "readback_unreadable", who)
            return
        outward_id = int(unicodedata.normalize("NFKC", parsed["id"]))
        row = self.conn.execute("SELECT * FROM outward_releases WHERE outward_id = ?", (outward_id,)).fetchone()
        topic = self.plan.by_zone(str(row["zone"])) if row is not None else None
        if row is None or topic is None or row["state"] not in (PENDING, HELD, ACTIVE) or row["undo_ref"] is not None:
            self.event(said.ref, UNDO, REFUSED, reason="no_such_release", outward_id=outward_id, who=who, said=said)
            return
        if not self.may_use(who, said, topic):
            self.refuse(said, UNDO, "not_this_topic", who)
            return
        self.mark_undo(row, said.ref, who.name)
        self.event(said.ref, UNDO, DONE, outward_id=outward_id, who=who, said=said)

    def mark_undo(self, row: sqlite3.Row, ref: str, by: str) -> None:
        """记下要撤：小包收进来了的，撤回在放锁以后做（javmem.application.governance.withdraw 自己拿锁），做完才记成撤了；没收进来的当场记成撤了。"""
        outward_id = int(row["outward_id"])
        self.conn.execute(
            "UPDATE outward_releases SET undo_ref = ?, undone_by = ?, updated_at = ? WHERE outward_id = ?",
            (ref, by, self.stamp, outward_id),
        )
        packet = row["packet_id"]
        if packet is not None and _live_packet(self.conn, str(packet)):
            self.withdraw.append(str(packet))
            return
        if packet is not None:
            stray = self.library.inbox / str(row["source"]) / f"{packet}.md"
            if stray.is_file():
                stray.unlink()
        self.conn.execute(
            "UPDATE outward_releases SET state = ?, undone_at = ?, updated_at = ? WHERE outward_id = ?",
            (UNDONE, self.stamp, self.stamp, outward_id),
        )
        self.report.undone.append(outward_id)

    # ----- 放、到期、撤完 -----

    def deliver_pending(self) -> None:
        """记成 pending 的（刚核过的、主人刚再确认的、上一回断在中间的）：投包、收进来、记成放着。"""
        for row in self.conn.execute(
            "SELECT * FROM outward_releases WHERE state = ? AND undo_ref IS NULL ORDER BY outward_id", (PENDING,)
        ).fetchall():
            problem = _target_problem(self.plan, self.registry, row)
            anchor = _anchor(self.conn, row)
            if problem is None and any(  # 还没放出去的、卡住的、整本重建导回又记成没放完的，都核（第三回审阅 B）
                _gone_sentence(self.conn, str(ref), since=anchor)
                for ref in [
                    *json.loads(row["origin_refs"] or "[]"),
                    row["confirm_ref"],
                    row["readback_ref"],
                    row["approve_ref"] or "",
                ]
                if ref
            ):
                with transaction(self.conn):
                    self.cancel(row, "origin_withdrawn", "原话撤回了")
                continue
            if problem is not None:
                with transaction(self.conn):
                    self.cancel(row, "target_changed", "去处变了")
                self.report.problems.append(f"放出 #{row['outward_id']} {problem}：没放")
                continue
            source = self.registry.outward_source(str(row["source"]))
            assert source is not None
            speaker = OWNER_SPEAKER if row["by_role"] == "owner" else str(row["by_name"])
            from_private = _from_private(
                json.loads(row["sensitive"] or "[]")
            )  # 主人再确认过的 private：外格那份带 from-private（D424）
            packet_id, expected = row["packet_id"], row["packet_hash"]
            if packet_id is None:
                # 分号的时候就照自己出的那一份记下指纹：收件只收它，收进来以后也照它核，不拿收进来的那份改写（第三回审阅 A）
                packet_id = next_packet_id(
                    self.now.replace(second=0, microsecond=0),
                    source.id,
                    _used_ids(self.conn, self.library.inbox / source.id),
                )
                rendered = _render(
                    source,
                    self.library,
                    str(packet_id),
                    parse_aware(self.stamp) or self.now,
                    speaker,
                    json.loads(row["content"]),
                    zone=str(row["zone"]),
                    from_private=from_private,
                )
                expected = content_hash(rendered.encode("utf-8"))
                with transaction(self.conn):
                    self.conn.execute(
                        "UPDATE outward_releases SET packet_id = ?, released_at = ?, packet_hash = ?, updated_at = ?"
                        " WHERE outward_id = ?",
                        (packet_id, self.stamp, expected, self.stamp, row["outward_id"]),
                    )
            else:
                moment = parse_aware(str(row["released_at"] or self.stamp)) or self.now
                rendered = _render(
                    source,
                    self.library,
                    str(packet_id),
                    moment,
                    speaker,
                    json.loads(row["content"]),
                    zone=str(row["zone"]),
                    from_private=from_private,
                )
                if expected is None:  # 老的行（分号时还没记指纹）：照重出的这一份记下
                    expected = content_hash(rendered.encode("utf-8"))
                    with transaction(self.conn):
                        self.conn.execute(
                            "UPDATE outward_releases SET packet_hash = ? WHERE outward_id = ?",
                            (expected, row["outward_id"]),
                        )
            if _withdrawn_before(self.conn, str(packet_id)):
                with transaction(self.conn):
                    self.conn.execute(
                        "UPDATE outward_releases SET state = ?, undone_by = coalesce(undone_by, ?),"
                        " undone_at = coalesce(undone_at, ?), updated_at = ? WHERE outward_id = ?",
                        (UNDONE, "直接撤回", self.stamp, self.stamp, row["outward_id"]),
                    )
                self.report.undone.append(int(row["outward_id"]))
                continue
            if not _current(self.conn, str(packet_id)):
                # 每回自己重出一份、盖掉收件箱里那个号的文件（不拿别人放进去的）
                path = deliver(self.library.inbox / source.id, f"{packet_id}.md", rendered)
                ingest_one(self.settings, self.library, self.conn, path)
            got = self.conn.execute(
                "SELECT content_hash FROM packets WHERE packet_id = ? AND state = 'current'", (packet_id,)
            ).fetchone()
            if got is None:
                self.report.problems.append(
                    f"放出 #{row['outward_id']} 的小包 {packet_id} 没收进来：看 failed/ 底下它的 .error.txt"
                )
                continue
            if got["content_hash"] != expected:
                # 这个号上收着的不是自己出的那一份（有人抢先丢了一个同号的）：撤回它，这一条作废，要放重新明说
                if str(packet_id) not in self.withdraw:
                    self.withdraw.append(str(packet_id))
                # 包号是这一回才分的：手上这一行是分号以前读的（packet_id 还空着），重读一遍再交给 cancel（第五回审阅）
                fresh = self.conn.execute(
                    "SELECT * FROM outward_releases WHERE outward_id = ?", (row["outward_id"],)
                ).fetchone()
                assert fresh is not None
                with transaction(self.conn):
                    self.cancel(fresh, "outward_stray", "被换过")
                self.report.problems.append(
                    f"放出 #{row['outward_id']} 的包号 {packet_id} 上收着的不是 javmem 出的那一份：撤回了，这一条没放"
                )
                continue
            with transaction(self.conn):
                self.conn.execute(
                    "UPDATE outward_releases SET state = ?, updated_at = ? WHERE outward_id = ?",
                    (ACTIVE, self.stamp, row["outward_id"]),
                )
            self.report.released.append(int(row["outward_id"]))

    def cancel(self, row: sqlite3.Row, reason: str, by: str) -> None:
        """还没放出去的这一条不放了（去处变了、原话撤回了、收着的被换过）：记一笔，记成撤了，通知主人照撤了的发。
        小包已经收进来了的（卡在中间的）这一回就撤回：跟撤一样先记下要撤，放锁以后撤，撤完才记成撤了；撤不成的下一回
        leftover_undo 接着撤（话题从放出名单里删了、guard_strays 不再扫那个来源的也不漏，第四回审阅）。投了没收进来的，
        收件箱里那个文件删掉。"""
        stamp = self.stamp  # 不自己开事务：调用的地方开（再确认那一句在一轮的事务里）
        outward_id = int(row["outward_id"])
        self.event(f"auto:{stamp}:{reason}:{outward_id}", RELEASE, REFUSED, reason=reason, outward_id=outward_id)
        packet = row["packet_id"]
        if packet is not None and _live_packet(self.conn, str(packet)):
            self.conn.execute(
                "UPDATE outward_releases SET undo_ref = ?, undone_by = ?, updated_at = ? WHERE outward_id = ?",
                (f"auto:{stamp}:{reason}", by, stamp, outward_id),
            )
            if str(packet) not in self.withdraw:
                self.withdraw.append(str(packet))
            return
        if packet is not None:
            stray = self.library.inbox / str(row["source"]) / f"{packet}.md"
            if stray.is_file():
                stray.unlink()
        self.conn.execute(
            "UPDATE outward_releases SET state = ?, undone_by = ?, undone_at = ?, updated_at = ? WHERE outward_id = ?",
            (UNDONE, by, stamp, stamp, outward_id),
        )
        self.report.undone.append(outward_id)

    def guard_strays(self) -> None:
        """放出来源里收着的包，每一个都要是清单里放着、指纹跟放出去时一样的那一个；不是的（有人往收件箱丢的、换了一版的）
        撤回、记一笔。整本重建以后照导回的清单核。"""
        sources = sorted(topic.source for topic in self.plan.topics.values())
        if not sources:
            return
        for packet in self.conn.execute(
            f"SELECT packet_id, revision, content_hash FROM packets WHERE state = 'current' AND withdrawn_at IS NULL"
            f" AND env = ? AND source IN ({', '.join('?' for _ in sources)}) ORDER BY packet_id",
            (self.library.name, *sources),
        ).fetchall():
            row = self.conn.execute(
                "SELECT * FROM outward_releases WHERE packet_id = ?", (packet["packet_id"],)
            ).fetchone()
            fine = (
                row is not None
                and packet["revision"] == 1
                and row["state"] in (ACTIVE, PENDING)
                and row["packet_hash"] is not None
                and row["packet_hash"] == packet["content_hash"]
            )
            if fine:
                continue
            if str(packet["packet_id"]) not in self.withdraw:
                self.withdraw.append(str(packet["packet_id"]))
            self.event(
                f"auto:stray:{packet['packet_id']}:{packet['revision']}:{packet['content_hash'][:16]}",
                RELEASE,
                REFUSED,
                reason="outward_stray",
                outward_id=int(row["outward_id"]) if row is not None else None,
            )
            self.report.problems.append(
                f"放出来源里的包 {packet['packet_id']} 不是 javmem 放出去的那一个（清单里没有，或者换过）：撤回了"
            )
            if row is not None and row["state"] == ACTIVE and row["undo_ref"] is None:
                self.conn.execute(
                    "UPDATE outward_releases SET undo_ref = ?, undone_by = ?, updated_at = ? WHERE outward_id = ?",
                    (f"auto:stray:{self.stamp}", "被换过", self.stamp, row["outward_id"]),
                )

    def expire_held(self) -> None:
        limit = self.now - self.plan.held_for
        for row in self.conn.execute(
            "SELECT outward_id, created_at FROM outward_releases WHERE state = ? AND undo_ref IS NULL", (HELD,)
        ).fetchall():
            created = parse_aware(str(row["created_at"]))
            if created is not None and created < limit:
                self.conn.execute(
                    "UPDATE outward_releases SET state = ?, updated_at = ? WHERE outward_id = ?",
                    (EXPIRED, self.stamp, row["outward_id"]),
                )
                self.report.expired.append(int(row["outward_id"]))

    def leftover_undo(self) -> None:
        """记了要撤、还没撤完的（撤回断在中间）：小包撤回了的记成撤了，没撤回的这一回再撤。放着的、小包却被人直接撤回了的
        （javmem withdraw、恢复备份时照撤回清单又撤了一遍）：记成撤了。"""
        for row in self.conn.execute(
            "SELECT outward_id, packet_id FROM outward_releases WHERE state = ? AND undo_ref IS NULL AND packet_id IS NOT NULL",
            (ACTIVE,),
        ).fetchall():
            if not _live_packet(self.conn, str(row["packet_id"])):
                self.conn.execute(
                    "UPDATE outward_releases SET state = ?, undone_by = ?, undone_at = ?, updated_at = ?"
                    " WHERE outward_id = ?",
                    (UNDONE, "直接撤回", self.stamp, self.stamp, row["outward_id"]),
                )
                self.report.undone.append(int(row["outward_id"]))
        for row in self.conn.execute(
            "SELECT * FROM outward_releases WHERE undo_ref IS NOT NULL AND state NOT IN (?, ?)", (UNDONE, EXPIRED)
        ).fetchall():
            packet = row["packet_id"]
            if packet is not None and _live_packet(self.conn, str(packet)):
                if str(packet) not in self.withdraw:
                    self.withdraw.append(str(packet))
            else:
                self.conn.execute(
                    "UPDATE outward_releases SET state = ?, undone_at = coalesce(undone_at, ?), updated_at = ?"
                    " WHERE outward_id = ?",
                    (UNDONE, self.stamp, self.stamp, row["outward_id"]),
                )
                self.report.undone.append(int(row["outward_id"]))


def _from_private(reasons: Iterable[object]) -> bool:
    """外格那份要不要带 from-private：放的话出自 private，或者出自以前从 private 放出去、带着 from-private 的那一份（private 原包
    彻底删除了、换了一版这句不在了，就只找得到那一份；第五回审阅）。"""
    return bool({RESERVED_TAG, FROM_PRIVATE_TAG} & {str(one) for one in reasons})


def _render(
    source: Source,
    library: Library,
    packet_id: str,
    moment: datetime,
    speaker: str,
    pieces: Sequence[str],
    *,
    zone: str | None = None,
    from_private: bool = False,
) -> str:
    """一个只有一句话的对话包：说话人照实写，时间是放出那一刻（到分钟），区是这个话题的外格。几句一行一句（续行），切句和
    读回的一样；有主人转述别人的话的（前面带 javmem 加的 [转发 …]，D488 ①），一句一行、各是一句话，转发的标记只管它那一句。
    全是主人、管理人自己的话的，跟 v0.12.0 出的一字不差（还没放完的老行指纹照样对得上）。
    不带标记；主人亲自再确认、从 private 放出去的带一个 from-private（D424：抽出来的事实跟着带，点名共享拦）。"""
    minute = moment.replace(second=0, microsecond=0)
    clock = f"{minute.hour:02d}:{minute.minute:02d}"
    header = front_matter(
        packet_id=packet_id,
        created_at=moment,
        source=source.id,
        framework=source.framework or "javmem",
        channel="chat",
        env=library.name,
        kind="adhoc",
        covers_from=minute,
        covers_to=minute,
        domain=[zone or source.default_domain[0]],
        sensitive=[FROM_PRIVATE_TAG] if from_private else (),
    )
    if any(_RELAY.match(piece) for piece in pieces):
        lines = [f"- [{clock}] {speaker}：{piece}" for piece in pieces]
    else:
        first, *rest = pieces
        lines = [f"- [{clock}] {speaker}：{first}", *(continuation(piece) for piece in rest)]
    return f"{header}\n## 原话 · {clock}\n" + "\n".join(lines) + "\n"


def _target_problem(plan: Plan, registry: Registry, row: Mapping[str, object]) -> str | None:
    """放的时候核去处：话题、外格、放出来源都要跟记下时一样（放出名单、来源登记表中间改过的不放）。一样回 None。"""
    topic = plan.by_zone(str(row["zone"]))
    source = registry.outward_source(str(row["source"]))
    if topic is None or source is None:
        return "话题、放出来源不在放出名单、来源登记表里了"
    if topic.key != row["topic"] or topic.source != row["source"] or source.default_domain[0] != row["zone"]:
        return f"去处变了（记下的是 {row['topic']} → {row['zone']}，现在不一样）"
    return None


def _gone_sentence(conn: sqlite3.Connection, ref: str, *, since: str | None = None) -> bool:
    """这一句没了：撤回了（给了 since 的只算 since 那一刻和以后撤的：记下这一条以前就撤回了的那几处出处不算，比如撤回过、还没
    彻底删的 private），包撤回了，彻底删除了；记着第几版的（“@版”，复审 5-4），包换了别的一版也算没了（同一个编号上可能已经是别的话了，
    往严）。命令行记的（cli:）不算。"""
    if ref.startswith(CLI_PREFIX):
        return False
    sentence_id, _, revision = ref.partition("@")
    row = conn.execute(
        "SELECT s.withdrawn_at AS one, p.withdrawn_at AS whole, p.revision FROM raw_sentences AS s JOIN packets AS p"
        " ON p.packet_id = s.packet_id AND p.revision = s.revision WHERE s.sentence_id = ? AND p.state = 'current'",
        (sentence_id,),
    ).fetchone()
    if row is None:
        return True
    if revision.isdigit() and int(revision) != int(row["revision"]):
        return True
    start = parse_aware(since) if since else None
    for moment in (row["one"], row["whole"]):
        if moment is None:
            continue
        when = parse_aware(str(moment))
        if start is None or when is None or when >= start:  # 同一刻的算撤在后面（往严）
            return True
    return False


def _anchor(conn: sqlite3.Connection, row: Mapping[str, object]) -> str:
    """“原话撤回了不放”从哪一刻算起（v0.12.1 复审第 7 条）：确认那一句说出来的时刻。记下这一条要等下一轮收件，确认以后、记下以前
    撤回的也算撤回了；确认那一句找不着的（它自己没了，照样算撤回）用记下的时刻。"""
    sentence_id = str(row["confirm_ref"] or "").partition("@")[0]
    found = conn.execute(
        "SELECT s.said_at FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
        " WHERE s.sentence_id = ? AND p.state = 'current'",
        (sentence_id,),
    ).fetchone()
    return str(found["said_at"]) if found is not None and found["said_at"] else str(row["created_at"])


def _ref_parts(ref: str) -> tuple[str, str, int | None]:
    """放出清单里的编号拆开：（句子编号, 包号, 第几版；老的不带版本是 None）。"""
    sentence_id, _, revision = ref.partition("@")
    return sentence_id, sentence_id.partition("#")[0], int(revision) if revision.isdigit() else None


def _refs_of(row: Mapping[str, object]) -> list[str]:
    """一条放出记着的出处、读回、确认、再确认（命令行的不算）。"""
    refs = [*json.loads(str(row["origin_refs"] or "[]")), row["confirm_ref"], row["readback_ref"], row["approve_ref"]]
    return [str(ref) for ref in refs if ref and not str(ref).startswith(CLI_PREFIX)]


def _current(conn: sqlite3.Connection, packet_id: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM packets WHERE packet_id = ? AND state = 'current'", (packet_id,)).fetchone()
        is not None
    )


def _withdrawn_before(conn: sqlite3.Connection, packet_id: str) -> bool:
    """这个包号撤回过（撤回清单里有、或者账本里那一版标着撤回了）：再投收件也不收。"""
    return (
        conn.execute(
            "SELECT 1 FROM withdrawn_packets WHERE packet_id = ?"
            " UNION ALL SELECT 1 FROM packets WHERE packet_id = ? AND withdrawn_at IS NOT NULL LIMIT 1",
            (packet_id, packet_id),
        ).fetchone()
        is not None
    )


def _live_packet(conn: sqlite3.Connection, packet_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM packets WHERE packet_id = ? AND state = 'current' AND withdrawn_at IS NULL", (packet_id,)
        ).fetchone()
        is not None
    )


def _used_ids(conn: sqlite3.Connection, folder: Path) -> set[str]:
    used = {
        str(row[0])
        for row in conn.execute("SELECT packet_id FROM packets UNION SELECT packet_id FROM withdrawn_packets")
    }
    used |= {str(row[0]) for row in conn.execute("SELECT packet_id FROM outward_releases WHERE packet_id IS NOT NULL")}
    if folder.is_dir():
        used |= {path.stem for path in folder.glob("*.md")}
    return used


# ---------- 通知主人（D415 ⑧） ----------


_NOTE_TAGS = {
    RESERVED_TAG: "private（标了不上云的；放了以后外面那份要送云上的模型抽，对外的机器人也跑在云上；外面那份带 from-private，"
    "只留在这个群，点名共享不放）",
    FROM_PRIVATE_TAG: "from-private（以前从 private 放到群里的那几句）",
}


def _relayed_names(pieces: Sequence[str]) -> str:
    """放的话里主人转述的是谁的话（D488 ①）：「王同事」「王同事、别人」；没有转述的是空的。"""
    names: list[str] = []
    for piece in pieces:
        found = _RELAY.match(piece)
        if found is None:
            continue
        name = found.group(0)[len("[转发 自 ") : -2] if found.group(0).startswith("[转发 自 ") else "别人"
        if name not in names:
            names.append(name)
    return "、".join(names)


def notice_text(row: Mapping[str, object], topic: Topic | None, held_days: int, library: str = "prod") -> str:
    """通知里的一句话：放了什么、到哪个群、谁确认的，里面有谁的话（D488 ①）。带敏感、private 的那几行（等再确认、过期、撤了、
    再确认以后放出去）不写原话，只写编号、原因和在本机终端自己看的命令（复审第 2 条：通知经发件箱塞进机器人的提示词，等于先上了云；
    v0.12.1 复审第 4 条：也不叫 Claude 跑，跑了原话照样上云）。"""
    group = f"{topic.label} 群" if topic is not None else f"{row['zone']}"
    who = "你" if row["by_role"] == "owner" else str(row["by_name"])
    where = "，在 Grok 上确认的" if row["weak"] else ""
    pieces = [str(one) for one in json.loads(str(row["content"]))]
    reasons = [str(one) for one in json.loads(str(row["sensitive"] or "[]"))]
    why = "、".join(_NOTE_TAGS.get(one, one) for one in reasons)
    others = _relayed_names(pieces)
    if reasons:
        said = (
            f"原话不写在通知里（带敏感{'，里面有' + others + '的话' if others else ''}），要看就在本机终端自己跑 javmem outward"
            f" --library {library} --list --show {row['outward_id']}（别叫机器人、Claude 跑：原话会上云）"
        )
    else:
        said = "".join(pieces)
        if len(said) > NOTICE_CHARS:
            said = said[:NOTICE_CHARS] + "……"
    number = f"#{row['outward_id']}"
    state = row["state"]
    if state == ACTIVE:
        marks = f"，带敏感（{why}），再确认过" if reasons else ""
        return f"javmem 放出 {number} 到 {group}（{who}确认的{where}{marks}）：{said}"
    if state == HELD:
        return (
            f"javmem 放出 {number} 要你再确认一回才放（{why}）：到 {group}，{who}确认的{where}：{said}"
            f"——要放就在能放这个群的对内机器人那儿（钉钉私聊，Grok 上说的不算）说「确认放出敏感 #{row['outward_id']}」，"
            f"或者 javmem outward --approve {row['outward_id']}；{held_days} 天内不说就不放"
        )
    if state == UNDONE:
        return f"javmem 放出 {number}（{group}）撤了，{row['undone_by'] or '?'}撤的；放的是：{said}"
    return f"javmem 放出 {number}（{group}）等你再确认等过了 {held_days} 天，没放：{said}"


def _notify(conn: sqlite3.Connection, plan: Plan, now: datetime, report: ScanReport) -> None:
    """状态变了、还没告诉主人的，往 notify_dir 写一个通知文件（先写临时名再改名）。没配 notify_dir 的不发；
    太久以前变的（max_age 以前）不补发。"""
    if plan.notify_dir is None:
        return
    since = now - plan.max_age
    rows = conn.execute(
        "SELECT * FROM outward_releases WHERE state IN (?, ?, ?, ?) AND (notified_state IS NULL OR notified_state != state)"
        " ORDER BY outward_id",
        (HELD, ACTIVE, UNDONE, EXPIRED),
    ).fetchall()
    for row in rows:
        changed = parse_aware(str(row["updated_at"]))
        if changed is not None and changed < since:
            continue
        topic = plan.by_zone(str(row["zone"]))
        text = notice_text(row, topic, plan.held_for.days, report.library)
        name = f"javmem-outward-{row['outward_id']}-{row['state']}.json"
        # 话题（D425）：哪个群的事由哪个群的对内机器人私聊发给主人。topic 是放出名单 outward.yaml 的键（发件箱照它分，不变），
        # group 是那个话题 names 的第一个（群名），zone 是外格。话题从放出名单里删了的，group 是 null
        body = {
            "kind": "javmem-outward",
            "outward": row["outward_id"],
            "state": row["state"],
            "topic": row["topic"],
            "group": topic.label if topic is not None else None,
            "zone": row["zone"],
            "text": text,
            "created_at": iso(now),
        }
        try:
            plan.notify_dir.mkdir(parents=True, exist_ok=True)
            temporary = plan.notify_dir / f".{name}.tmp"
            temporary.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            os.replace(temporary, plan.notify_dir / name)
        except OSError as error:
            report.problems.append(
                f"放出 #{row['outward_id']} 的通知写不进发件箱（{type(error).__name__}）：下一回再写"
            )
            continue
        with transaction(conn):
            conn.execute(
                "UPDATE outward_releases SET notified_state = ? WHERE outward_id = ?", (row["state"], row["outward_id"])
            )
        report.notices += 1


# ---------- 对外的几样 ----------


def _setup(settings: Settings, library_name: str) -> tuple[Registry, Plan | None, Library]:
    registry = load_registry(settings.sources_file)
    plan = load_plan(settings, registry)
    if plan is not None:
        plan = _library_topics(plan, registry, library_name)
    return registry, plan, settings.library(library_name)


def _withdraw_and_mark(
    settings: Settings,
    library: Library,
    packets: Sequence[str],
    report: ScanReport,
    *,
    store_dir: Path | None,
    vectors_dir: Path | None,
) -> None:
    """撤回小包（javmem.application.governance.withdraw 自己拿锁：账本、结果库、向量、问答日志、主图跟着清，撤回清单里记着），再记成撤了。"""
    from javmem.application.governance.withdraw import withdraw

    if not packets:
        return
    done = withdraw(settings, library.name, packets=packets, store_dir=store_dir, vectors_dir=vectors_dir)
    report.problems += done.problems + done.query_log_problems
    with admin_ledger(settings.require_data_dir(), library) as conn, transaction(conn):
        now = iso(settings.now())
        for packet in packets:
            if _live_packet(conn, packet):
                continue
            for row in conn.execute(
                "SELECT outward_id FROM outward_releases WHERE packet_id = ? AND state != ?", (packet, UNDONE)
            ).fetchall():
                conn.execute(
                    "UPDATE outward_releases SET state = ?, undone_at = coalesce(undone_at, ?), updated_at = ?"
                    " WHERE outward_id = ?",
                    (UNDONE, now, now, row["outward_id"]),
                )
                report.undone.append(int(row["outward_id"]))


def scan(
    settings: Settings, library_name: str, *, store_dir: Path | None = None, vectors_dir: Path | None = None
) -> ScanReport:
    """一轮：把上一回没做完的做完，找新来的确认、核、记，投包收包，到期的等待记成过期，要撤的撤回，通知主人。
    没开（没设 JAVMEM_OUTWARD_FILE）的什么都不做。拿不到锁抛 IntakeBusy、WriteBusy（撤回时结果库被占着抛 StoreBusy）。"""
    registry, plan, library = _setup(settings, library_name)
    report = ScanReport(library_name)
    if plan is None:
        report.enabled = False
        return report
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        now = settings.now()
        state = _Scan(settings, library, registry, plan, conn, now, report)
        with transaction(conn):
            state.guard_strays()
            state.leftover_undo()
        since = int((now - plan.max_age).timestamp())
        for said in _candidates(conn, library_name, plan.speaking_sources(), since):
            with transaction(conn):
                state.handle(said)
        with transaction(conn):
            state.expire_held()
        state.deliver_pending()
        packets = list(state.withdraw)
    _withdraw_and_mark(settings, library, packets, report, store_dir=store_dir, vectors_dir=vectors_dir)
    with admin_ledger(data_dir, library) as conn:
        _notify(conn, plan, settings.now(), report)
    return report


def _need_plan(settings: Settings, library_name: str) -> tuple[Registry, Plan, Library]:
    registry, plan, library = _setup(settings, library_name)
    if plan is None:
        raise ConfigError("没开明说才放：没设 JAVMEM_OUTWARD_FILE（放出名单）")
    return registry, plan, library


def approve(
    settings: Settings,
    library_name: str,
    outward_id: int,
    *,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> ScanReport:
    """主人在命令行再确认一条带敏感的（`javmem outward --approve`）：放出去，通知主人。别的没放完的跟着一起放，碰上要撤回的
    （收着的是同号假包、卡在中间又不放了的）跟一轮扫的时候一样当场撤回（第四回审阅）。"""
    registry, plan, library = _need_plan(settings, library_name)
    report = ScanReport(library_name)
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        now = settings.now()
        row = conn.execute("SELECT * FROM outward_releases WHERE outward_id = ?", (outward_id,)).fetchone()
        if row is None or row["state"] != HELD:
            raise OutwardError(
                f"放出 #{outward_id} 没在等主人再确认（javmem outward --library {library_name} --list 看）"
            )
        problem = _target_problem(plan, registry, row)
        if problem is not None:
            raise OutwardError(f"放出 #{outward_id} {problem}：不放，要放重新明说")
        ref = f"{CLI_PREFIX}{iso(now)}:approve:{outward_id}"
        state = _Scan(settings, library, registry, plan, conn, now, report)
        with transaction(conn):
            conn.execute(
                "UPDATE outward_releases SET state = ?, approve_ref = ?, updated_at = ? WHERE outward_id = ?",
                (PENDING, ref, iso(now), outward_id),
            )
            state.event(ref, APPROVE, DONE, outward_id=outward_id, who=_Who("owner", OWNER_LABEL, False))
        state.deliver_pending()
        packets = list(state.withdraw)
    _withdraw_and_mark(settings, library, packets, report, store_dir=store_dir, vectors_dir=vectors_dir)
    with admin_ledger(data_dir, library) as conn:
        _notify(conn, plan, settings.now(), report)
    return report


def undo(
    settings: Settings,
    library_name: str,
    outward_id: int,
    *,
    store_dir: Path | None = None,
    vectors_dir: Path | None = None,
) -> ScanReport:
    """命令行撤一条（`javmem outward --undo`，主人用）：小包撤回，里面的原话不动，通知主人。"""
    registry, plan, library = _need_plan(settings, library_name)
    report = ScanReport(library_name)
    data_dir = settings.require_data_dir()
    with admin_ledger(data_dir, library) as conn:
        reconcile_library(settings, library, conn)
        now = settings.now()
        row = conn.execute("SELECT * FROM outward_releases WHERE outward_id = ?", (outward_id,)).fetchone()
        if row is None or row["state"] not in (PENDING, HELD, ACTIVE) or row["undo_ref"] is not None:
            raise OutwardError(f"没有放出 #{outward_id}，或者早就撤了")
        ref = f"{CLI_PREFIX}{iso(now)}:undo:{outward_id}"
        state = _Scan(settings, library, registry, plan, conn, now, report)
        with transaction(conn):
            state.mark_undo(row, ref, OWNER_LABEL)
            state.event(ref, UNDO, DONE, outward_id=outward_id, who=_Who("owner", OWNER_LABEL, False))
        packets = list(state.withdraw)
    _withdraw_and_mark(settings, library, packets, report, store_dir=store_dir, vectors_dir=vectors_dir)
    with admin_ledger(data_dir, library) as conn:
        _notify(conn, plan, settings.now(), report)
    return report


def list_releases(settings: Settings, library_name: str) -> list[dict[str, object]]:
    """放出清单（新的在后）。只读。"""
    from javmem.infrastructure.storage.ledger import open_ledger

    conn = open_ledger(settings.library(library_name))
    try:
        rows = conn.execute("SELECT * FROM outward_releases ORDER BY outward_id").fetchall()
        return [
            {
                **dict(row),
                "content": json.loads(row["content"]),
                "sensitive": json.loads(row["sensitive"]),
                "origin_refs": json.loads(row["origin_refs"]),
            }
            for row in rows
        ]
    finally:
        conn.close()


def masked(item: Mapping[str, object]) -> dict[str, object]:
    """--list 默认这样给（v0.12.1 复审第 4 条）：带敏感、private 的那几行不显示原话，content 是空的、masked 是 true；要看原话加
    --show 编号，在本机终端自己跑（别叫机器人、Claude 跑：原话会上云）。"""
    if not item["sensitive"]:
        return dict(item)
    return {**item, "content": [], "masked": True}


def summarize(item: Mapping[str, object]) -> str:
    """为管理命令汇总处理状态与待办事项。"""
    said = "".join(item["content"])  # type: ignore[arg-type]
    if item.get("masked"):
        said = f"（带敏感，原话不显示：本机终端自己跑 --list --show {item['outward_id']} 看）"
    who = OWNER_LABEL if item["by_role"] == "owner" else str(item["by_name"])
    extra = f"，等主人再确认（{'、'.join(item['sensitive'])}）" if item["state"] == HELD else ""  # type: ignore[arg-type]
    weak = "，在 Grok 上确认的" if item["weak"] else ""
    packet = f"，小包 {item['packet_id']}" if item["packet_id"] else ""
    return f"#{item['outward_id']} {item['state']} → {item['zone']}（{who}确认的{weak}{extra}{packet}）：{said}"


# ---------- 彻底删除以后 ----------


def _group_labels(settings: Settings) -> dict[str, str]:
    """外格 → 群名（names 的第一个）。放出名单没开、读不了的，回空的（照外格写）。"""
    try:
        plan = load_plan(settings, load_registry(settings.sources_file))
    except ConfigError:
        return {}
    return {topic.zone: topic.label for topic in plan.topics.values()} if plan is not None else {}


def _still_out_line(row: sqlite3.Row | Mapping[str, object], labels: Mapping[str, str], library_name: str) -> str:
    zone = str(row["zone"])
    group = f"{labels[zone]} 群" if zone in labels else zone
    return (
        f"放出 #{row['outward_id']} 还在 {group}（外面那份是独立的）：要撤就 javmem outward --library {library_name}"
        f" --undo {row['outward_id']}"
    )


def _hits(ref: str, packets: Iterable[str], sentences: Iterable[str], revision: int | None = None) -> bool:
    """这个编号是不是指着这几个包（给了 revision 的，只算那一版；老的不带版本的照算）、这几句。"""
    sentence_id, packet, at = _ref_parts(ref)
    if sentence_id in set(sentences):
        return True
    return packet in set(packets) and (revision is None or at is None or at == revision)


def still_out(
    settings: Settings, library_name: str, *, packets: Sequence[str] = (), sentences: Sequence[str] = ()
) -> list[str]:
    """撤回了里面原话、读回、确认所在的包、句子以后（javmem.application.governance.withdraw.withdraw 调）：还放在群里的那几条，每条一行、带撤的命令（外面
    那份是独立的，不跟着撤，D387；复审第 4 条：说一声）。撤的就是放出去的那个小包的不算（下一轮记成撤了）。只读。"""
    if not packets and not sentences:
        return []
    from javmem.infrastructure.storage.ledger import open_ledger

    conn = open_ledger(settings.library(library_name))
    try:
        rows = conn.execute(
            "SELECT * FROM outward_releases WHERE state = ? AND undo_ref IS NULL ORDER BY outward_id", (ACTIVE,)
        ).fetchall()
    finally:
        conn.close()
    found = [
        row
        for row in rows
        if row["packet_id"] not in set(packets) and any(_hits(ref, packets, sentences) for ref in _refs_of(row))
    ]
    if not found:
        return []
    labels = _group_labels(settings)
    return [_still_out_line(row, labels, library_name) for row in found]


def after_purge(settings: Settings, library_name: str, packet_id: str, *, revision: int | None = None) -> list[str]:
    """彻底删除一个包（给了 revision 的，只删那一版）以后（javmem.application.governance.withdraw.purge 调）：

    - 删的是放出去的小包：放出清单那一行的字抹掉（放出去的原话、里面对上的原句编号），记成撤了；
    - 删的是装着这一条的原话、读回、确认、再确认那几句的包（记着第几版的只算那一版，复审 5-4）：现在不在外面的（还没放出去的
      取消；撤了的、过期的）抹掉字；正放着的照旧（放出去的是独立的一份，D387），只把清单里指着这个包的原句编号去掉。
    抹了字的，发件箱目录里还没取走的通知也删掉（正放着、只去掉编号的不删：那张“已放出”可能已经发出去了）；再整理一遍账本，不留
    在空页、日志里。回给彻底删除报告的几行（复审第 4 条）：还放在群里的、要撤的命令；还没放出去、跟着取消了的。
    没开明说才放的照样做（清单里有就做）。"""
    from javmem.application.governance.withdraw import vacuum

    library = settings.library(library_name)
    wiped: list[int] = []  # 抹了字的：通知一起删
    trimmed: list[sqlite3.Row] = []  # 正放着、只去掉原句编号的：还在群里
    dropped: list[int] = []  # 还没放出去、这一回跟着取消的
    with admin_ledger(settings.require_data_dir(), library) as conn:
        now = iso(settings.now())
        with transaction(conn):
            for row in conn.execute("SELECT * FROM outward_releases ORDER BY outward_id").fetchall():
                refs = [str(ref) for ref in json.loads(row["origin_refs"] or "[]")]
                mine = [ref for ref in refs if _hits(ref, (packet_id,), (), revision)]
                said = [
                    ref
                    for ref in (row["confirm_ref"], row["readback_ref"], row["approve_ref"])
                    if ref and not str(ref).startswith(CLI_PREFIX) and _hits(str(ref), (packet_id,), (), revision)
                ]
                own = row["packet_id"] == packet_id and revision in (None, 1)  # 放出去的小包只有第 1 版
                if own or ((mine or said) and row["state"] != ACTIVE):
                    if json.loads(row["content"] or "[]") or refs:
                        conn.execute(
                            "UPDATE outward_releases SET content = '[]', origin_refs = '[]', state = CASE WHEN state IN (?, ?, ?)"
                            " THEN ? ELSE state END, undone_by = coalesce(undone_by, ?), undone_at = coalesce(undone_at, ?),"
                            " updated_at = ? WHERE outward_id = ?",
                            (PENDING, HELD, ACTIVE, UNDONE, "彻底删除", now, now, row["outward_id"]),
                        )
                        wiped.append(int(row["outward_id"]))
                        if not own and row["state"] in (PENDING, HELD):
                            dropped.append(int(row["outward_id"]))
                elif mine or said:
                    if mine:
                        conn.execute(
                            "UPDATE outward_releases SET origin_refs = ?, updated_at = ? WHERE outward_id = ?",
                            (
                                json.dumps([ref for ref in refs if ref not in mine], ensure_ascii=False),
                                now,
                                row["outward_id"],
                            ),
                        )
                    if row["undo_ref"] is None:
                        trimmed.append(row)
        if wiped or trimmed:
            vacuum(conn)
    if wiped:
        _drop_notices(settings, wiped)
    labels = _group_labels(settings) if trimmed else {}
    return [
        *(_still_out_line(row, labels, library_name) for row in trimmed),
        *(f"放出 #{one} 还没放出去，跟着取消了" for one in dropped),
    ]


def _drop_notices(settings: Settings, outward_ids: Sequence[int]) -> None:
    """彻底删除以后，发件箱目录里这几条还没被取走的通知文件删掉（里面有原话）。已经发出去的钉钉消息收不回来。"""
    try:
        plan = load_plan(settings, load_registry(settings.sources_file))
    except ConfigError:
        return
    if plan is None or plan.notify_dir is None or not plan.notify_dir.is_dir():
        return
    for outward_id in outward_ids:
        for path in plan.notify_dir.glob(f"javmem-outward-{outward_id}-*.json"):
            try:
                path.unlink()
            except OSError:
                pass


# ---------- 巡检（D415 ⑧ 照数；④ Grok 上确认的每条都报） ----------


class OutwardCounts(TypedDict):
    """巡检使用的放出统计，只携带数量、状态和指向待办的编号。"""

    released: int
    released_ids: list[int]
    undone: int
    refused: int
    active: dict[str, int]
    held: list[int]
    weak: list[dict[str, int | str]]
    strangers: list[dict[str, str]]
    refused_by: dict[str, int]
    stuck: list[int]
    stuck_undo: list[int]
    strays: list[str]


def patrol_counts(conn: sqlite3.Connection, start: datetime, end: datetime) -> OutwardCounts | None:
    """最近这段时间放出、撤了、拒了几回，现在每个群放着几条；等主人再确认的、Grok 上确认的、不是本人说确认的、卡在中间的。
    一笔都没有的回 None。只数编号，不抄原话。"""
    if (
        conn.execute("SELECT 1 FROM outward_events LIMIT 1").fetchone() is None
        and conn.execute("SELECT 1 FROM outward_releases LIMIT 1").fetchone() is None
    ):
        return None
    low, high = iso(start), iso(end)
    events = conn.execute(
        "SELECT * FROM outward_events WHERE created_at >= ? AND created_at <= ?", (low, high)
    ).fetchall()
    released = [
        row
        for row in conn.execute(  # 这段时间放出去过的（后来撤了的也算）
            "SELECT * FROM outward_releases WHERE state IN (?, ?) AND packet_id IS NOT NULL AND released_at >= ? AND released_at <= ?"
            " ORDER BY outward_id",
            (ACTIVE, UNDONE, low, high),
        )
    ]
    undone = conn.execute(
        "SELECT count(*) FROM outward_releases WHERE state = ? AND undone_at >= ? AND undone_at <= ?",
        (UNDONE, low, high),
    ).fetchone()[0]
    refused = [row for row in events if row["result"] == REFUSED]
    active = {
        str(row["zone"]): int(row["n"])
        for row in conn.execute(
            "SELECT zone, count(*) AS n FROM outward_releases WHERE state = ? GROUP BY zone ORDER BY zone", (ACTIVE,)
        )
    }
    held = [
        int(row[0])
        for row in conn.execute("SELECT outward_id FROM outward_releases WHERE state = ? ORDER BY outward_id", (HELD,))
    ]
    stuck_before = iso(end - timedelta(hours=1))
    stuck_rows = conn.execute(
        "SELECT outward_id, undo_ref FROM outward_releases WHERE ((state = ? AND undo_ref IS NULL) OR (undo_ref IS NOT NULL AND state IN (?, ?)))"
        " AND updated_at < ? ORDER BY outward_id",
        (PENDING, PENDING, ACTIVE, stuck_before),
    ).fetchall()
    stuck = [int(row[0]) for row in stuck_rows]
    stuck_undo = [
        int(row[0]) for row in stuck_rows if row[1] is not None
    ]  # 卡在撤的那一步（--undo 会拒：早就记了要撤）
    return {
        "released": len(released),
        "released_ids": [int(row["outward_id"]) for row in released],
        "undone": int(undone),
        "refused": len(refused),
        "active": active,
        "held": held,
        "weak": [{"outward": int(row["outward_id"]), "state": str(row["state"])} for row in released if row["weak"]],
        "strangers": [
            {"source": row["source"], "said_at": row["said_at"]}
            for row in refused
            if row["reason"] == "not_allowed_person"
        ],
        "refused_by": dict(
            sorted(
                {
                    str(row["reason"]): sum(1 for one in refused if one["reason"] == row["reason"]) for row in refused
                }.items()
            )
        ),
        "stuck": stuck,
        "stuck_undo": stuck_undo,
        "strays": [str(row["ref"]) for row in refused if row["reason"] == "outward_stray"],
    }
