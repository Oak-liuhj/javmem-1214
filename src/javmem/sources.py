"""来源登记表（packet-spec 第 11 节）。写在配置里，代码不写死任何 Bot 的名字。

登记表写错了整个收件都停下，不搬任何文件。不然一个错字就会把所有包都当成来路不明的扔进 failed。

点名共享（H3.4，D256 第 4 节 C）用的来源写 `share: true`：包由 javmem 自己写（`javmem share`），收进来只进原文层、
不送模型抽（和 private 的一样记成 skipped），说法由 `javmem share` 照主人点头的那一份直接写账。登记表里最多一条；
对话来源、区只能是 `general`（第一版只往通用区共享）、不带敏感标记（共享出去的不带标记）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from javmem.config import ENV_SOURCES_FILE, ConfigError
from javmem.yamlio import load_yaml

DEFAULT_DOMAINS = ("business", "finance", "investment", "research", "dev", "personal")
RESERVED_TAG = "private"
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


@dataclass(frozen=True)
class Registry:
    sources: Mapping[str, Source]
    domains: frozenset[str]

    def share_source(self) -> Source | None:
        """点名共享用的那一条来源（share: true），没有是 None。登记表读的时候核过最多一条。"""
        return next((source for source in self.sources.values() if source.share), None)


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

    share = fields.get("share", False)
    if not isinstance(share, bool):
        raise ConfigError(f"{where} 的 share 要写 true 或 false")
    if share:
        # 点名共享用的来源（H3.4）：包是 javmem 自己写的一句话，只进原文层。写成别的样子，共享出去的就不是主人点头的那样
        if channel != "chat":
            raise ConfigError(f"{where} 是点名共享用的来源，channel 要写 chat")
        if default_domain != (SHARE_ZONE,):
            raise ConfigError(f"{where} 是点名共享用的来源，default_domain 只能写 [{SHARE_ZONE}]（第一版只往通用区共享）")
        if may_carry:
            raise ConfigError(f"{where} 是点名共享用的来源，may_carry 要是空的（共享出去的不带敏感标记）")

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
    return Registry(sources=sources, domains=domains)
