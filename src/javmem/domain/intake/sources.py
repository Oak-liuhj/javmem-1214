"""来源登记表（packet-spec 第 11 节）。写在配置里，代码不写死任何 Bot 的名字。

登记表写错了整个收件都停下，不搬任何文件。不然一个错字就会把所有包都当成来路不明的扔进 failed。

点名共享（H3.4，D256 第 4 节 C）用的来源写 `share: true`：包由 javmem 自己写（`javmem share`），收进来只进原文层、
不送模型抽（和 private 的一样记成 skipped），说法由 `javmem share` 照主人点头的那一份直接写账。登记表里最多一条；
对话来源、区只能是 `general`（第一版只往通用区共享）、不带敏感标记（共享出去的不带标记）。

明说才放（D387 ①）用的来源写 `outward: true`：一个话题的外格一条，包由 javmem 自己写（`javmem outward --scan`，照主人或
管理人明说的），收进来照常抽（D415 ⑤）。对话来源，区只写一个（就是那个外格），may_carry 是空的，不能同时是 share；
两条放出来源不能放到同一格。javmem 投的包只多一个 from-private（主人亲自再确认、出自 private 的那几句，D424）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from javmem.shared.runtime.config import ENV_SOURCES_FILE, ConfigError
from javmem.shared.runtime.yamlio import load_yaml

DEFAULT_DOMAINS = ("business", "finance", "investment", "research", "dev", "personal")
RESERVED_TAG = "private"
# 主人亲自再确认、从 private 放出去的那几句（明说才放，D424）：javmem 只写在放出来源的包上，从那份抽出来的事实跟着带；
# 点名共享（H3.4）碰到跟 private 一样一律不放，放进哪个群就只在哪个群。登记表里谁的 may_carry 都不能写它
FROM_PRIVATE_TAG = "from-private"
SOURCE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
SHARE_ZONE = "general"  # 点名共享第一版只往通用区共享（H3.4）


@dataclass(frozen=True)
class Source:
    id: str
    env: str
    channel: str
    mailbox: str | None
    framework: str | None
    note: str | None
    default_domain: tuple[str, ...]
    may_carry: frozenset[str]
    share: bool = False  # 点名共享用的来源：只进原文层，不送模型抽（H3.4）
    outward: bool = False  # 明说才放用的来源（D387 ①）：一个外格一条，javmem 自己写包，照常抽


@dataclass(frozen=True)
class Registry:
    sources: Mapping[str, Source]
    domains: frozenset[str]

    def share_source(self) -> Source | None:
        """点名共享用的那一条来源（share: true），没有是 None。登记表读的时候核过最多一条。"""
        return next((source for source in self.sources.values() if source.share), None)

    def outward_source(self, source_id: str) -> Source | None:
        """明说才放用的这一条来源（outward: true），不是的、没有的是 None。"""
        source = self.sources.get(source_id)
        return source if source is not None and source.outward else None


def _string_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ConfigError(f"{where} 要写成文本列表")
    return tuple(value)


def _optional_text(value: object, where: str) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise ConfigError(f"{where} 要写成文本")


def _parse_source(source_id: object, fields: object, domains: frozenset[str]) -> Source:
    if not isinstance(source_id, str) or SOURCE_ID.fullmatch(source_id) is None:
        raise ConfigError("来源编号只能有小写英文、数字和连字符")
    where = f"来源 {source_id}"
    if not isinstance(fields, Mapping):
        raise ConfigError(f"{where} 的写法不对")

    env = fields.get("env")
    if env not in ("prod", "test"):
        raise ConfigError(f"{where} 的 env 要写 prod 或 test")
    channel = fields.get("channel")
    if channel not in ("chat", "email"):
        raise ConfigError(f"{where} 的 channel 要写 chat 或 email")

    mailbox = _optional_text(fields.get("mailbox"), f"{where} 的 mailbox")
    if channel == "email" and not mailbox:
        raise ConfigError(f"{where} 是邮件来源，要写 mailbox")
    if channel == "chat" and mailbox is not None:
        raise ConfigError(f"{where} 是对话来源，不写 mailbox")

    default_domain = _string_list(fields.get("default_domain", []), f"{where} 的 default_domain")
    unknown = set(default_domain) - domains
    if unknown:
        raise ConfigError(f"{where} 的 default_domain 不在 domains 里")

    may_carry = frozenset(_string_list(fields.get("may_carry", []), f"{where} 的 may_carry"))
    if RESERVED_TAG in may_carry:
        raise ConfigError(f"{where} 的 may_carry 不能写保留字 {RESERVED_TAG}")
    if FROM_PRIVATE_TAG in may_carry:
        raise ConfigError(
            f"{where} 的 may_carry 不能写 {FROM_PRIVATE_TAG}：只有 javmem 放出时写在放出来源（outward: true）的包上"
        )

    share = fields.get("share", False)
    if not isinstance(share, bool):
        raise ConfigError(f"{where} 的 share 要写 true 或 false")
    if share and fields.get("outward") is True:
        raise ConfigError(f"{where} 不能同时是点名共享用的（share）和明说才放用的（outward）")
    if share:
        # 点名共享用的来源（H3.4）：包是 javmem 自己写的一句话，只进原文层。写成别的样子，共享出去的就不是主人点头的那样
        if channel != "chat":
            raise ConfigError(f"{where} 是点名共享用的来源，channel 要写 chat")
        if default_domain != (SHARE_ZONE,):
            raise ConfigError(
                f"{where} 是点名共享用的来源，default_domain 只能写 [{SHARE_ZONE}]（第一版只往通用区共享）"
            )
        if may_carry:
            raise ConfigError(f"{where} 是点名共享用的来源，may_carry 要是空的（共享出去的不带敏感标记）")

    outward = fields.get("outward", False)
    if not isinstance(outward, bool):
        raise ConfigError(f"{where} 的 outward 要写 true 或 false")
    if outward:
        # 明说才放用的来源（D387 ①）：包是 javmem 照明说的写的，放到一个外格
        if share:
            raise ConfigError(f"{where} 不能同时是点名共享用的（share）和明说才放用的（outward）")
        if channel != "chat":
            raise ConfigError(f"{where} 是明说才放用的来源，channel 要写 chat")
        if len(default_domain) != 1:
            raise ConfigError(f"{where} 是明说才放用的来源，default_domain 只写一个区（那个话题的外格）")
        if may_carry:
            raise ConfigError(f"{where} 是明说才放用的来源，may_carry 要是空的（带敏感标记的不这样放）")

    return Source(
        id=source_id,
        env=env,
        channel=channel,
        mailbox=mailbox,
        framework=_optional_text(fields.get("framework"), f"{where} 的 framework"),
        note=_optional_text(fields.get("note"), f"{where} 的 note"),
        default_domain=default_domain,
        may_carry=may_carry,
        share=share,
        outward=outward,
    )


def load_registry(path: Path | None) -> Registry:
    if path is None:
        raise ConfigError(f"没有设置 {ENV_SOURCES_FILE}")
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        raise ConfigError("来源登记表读不了") from None
    except (yaml.YAMLError, RecursionError):
        raise ConfigError("来源登记表不是合法的 YAML") from None

    if not isinstance(data, Mapping):
        raise ConfigError("来源登记表的写法不对")
    domains = frozenset(_string_list(data.get("domains", list(DEFAULT_DOMAINS)), "domains"))
    if not domains:
        raise ConfigError("domains 不能是空的")
    entries = data.get("sources")
    if not isinstance(entries, Mapping) or not entries:
        raise ConfigError("来源登记表里一个来源都没有")
    sources = {source_id: _parse_source(source_id, fields, domains) for source_id, fields in entries.items()}
    shared = sorted(source_id for source_id, source in sources.items() if source.share)
    if len(shared) > 1:
        raise ConfigError(f"点名共享用的来源（share: true）只能有一条，现在有 {len(shared)} 条：{'、'.join(shared)}")
    zones: dict[str, str] = {}
    for source_id, source in sorted(sources.items()):
        if source.outward:
            zone = source.default_domain[0]
            if zone in zones:
                raise ConfigError(f"明说才放用的来源 {zones[zone]}、{source_id} 放到同一格 {zone}：一格只要一条")
            zones[zone] = source_id
    return Registry(sources=sources, domains=domains)
