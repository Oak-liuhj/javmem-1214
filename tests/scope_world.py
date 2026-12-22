"""可见范围那两份测试共用的小世界（D340）：一个库，对话、邮件两个来源都能带业务、研究两个区和工资标记；七个身份；包、假抽取、真的收件
写账查询。数据都是编的。

谁该看得到**照人算，不照范围算**（源码那一边是分区取都有的、标记合起来，照抄它的算法，它错测试也跟着错）：一个身份看得到一个包，是他能
看的区里有一个区，单凭那个区就看得到（query-api 3.2 照字面）。冻结的只收不放，说成人话就是：它出自的那几个包，从写出它的那一版到现在，
**一版一版每一个都看得到的人才看得到**（followed）。
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World, build_packet, mail_header_block
from test_write import l3_fact, write

from javmem.application.query.tools import memory_search
from javmem.domain.extraction.window import Window
from javmem.domain.governance.access import Identity
from javmem.shared.runtime.config import Settings

SOURCES = """\
domains: [business, research]
sources:
  all-bot:
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [business]
    may_carry: [payroll]
  mail-all:
    framework: mail-import
    env: prod
    channel: email
    mailbox: li.ming@example.com
    default_domain: [business]
    may_carry: [payroll]
"""
PEOPLE = [Identity(name, "prod", None if parts is None else frozenset(parts), None if tags is None else frozenset(tags))
          for name, parts, tags in (  # 分区、敏感标记（None 是“*”，全部）
              ("biz", ["business"], []), ("res", ["research"], []), ("both", ["business", "research"], []),
              ("biz-pay", ["business"], ["payroll"]), ("both-pay", ["business", "research"], ["payroll"]),
              ("both-private", ["business", "research"], ["private"]), ("owner", None, None))]
Parts = tuple[tuple[str, ...], tuple[str, ...]]  # 分区、敏感标记（private 也算一个标记）
WIDE: Parts = (("business", "research"), ())
NARROW: Parts = (("business",), ())
RESEARCH: Parts = (("research",), ())
PAY: Parts = (("business",), ("payroll",))
RESEARCH_PAY: Parts = (("research",), ("payroll",))
WIDE_PAY: Parts = (("business", "research"), ("payroll",))


def followed(*scopes: Parts) -> set[str]:
    """这几版、这几包每一个都看得到的身份：两个区都能看的，当成两个各看一个区的，有一个一路都看得到就行。"""
    def along(one: Identity, zone: str | None) -> bool:
        return all((zone is None or zone in zones) and (one.sensitive is None or all(tag in one.sensitive for tag in tags))
                   for zones, tags in scopes)
    return {one.name for one in PEOPLE if any(along(one, zone) for zone in (one.partitions or [None]))}


def new_world(root: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """一个新数据目录。环境变量指到它（命令行照环境变量）。"""
    data = root / "data"
    data.mkdir(parents=True)
    (root / "sources.yaml").write_text(SOURCES, encoding="utf-8")
    (root / "access.yaml").write_text(json.dumps({"identities": {one.name: {
        "env": one.env, "partitions": "*" if one.partitions is None else sorted(one.partitions),
        "sensitive": "*" if one.sensitive is None else sorted(one.sensitive)} for one in PEOPLE}}), encoding="utf-8")
    for name, value in (("JAVMEM_DATA_DIR", data), ("JAVMEM_SOURCES_FILE", root / "sources.yaml"),
                        ("JAVMEM_ACCESS_FILE", root / "access.yaml"), ("JAVMEM_TIMEZONE", "+08:00")):
        monkeypatch.setenv(name, str(value))
    return World(data.resolve(), Settings.from_env())


def copy(world: World, root: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> World:
    target = (root / name).resolve()
    shutil.copytree(world.data, target)
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(target))
    return World(target, replace(world.settings, data_dir=target))


def _scope_fields(scope: Parts) -> dict[str, object]:
    parts, tags = scope
    fields: dict[str, object] = {"domain": f"[{', '.join(parts)}]", "sensitive": f"[{', '.join(tag for tag in tags if tag != 'private')}]"}
    return {**fields, "privacy": "private"} if "private" in tags else fields


def chat(day: str, revision: int, scope: Parts, *lines: str) -> str:
    """一天的对话，一行一句，从 10:00 起；没写说话人的是主人说的。"""
    body = "## 原话 · 10:00\n" + "".join(f"- [10:{number:02d}] {line if '：' in line else f'我：{line}'}\n" for number, line in enumerate(lines))
    return build_packet(source="all-bot", stamp=f"{day}_2330", created_at=f"{day}T23:30:00+08:00", covers_from=f"{day}T00:00:00+08:00",
                        covers_to=f"{day}T23:30:00+08:00", body=body, revision=revision, **_scope_fields(scope))


def mail(stamp: str, revision: int, scope: Parts, line: str, *, reply: bool) -> str:
    """同一往来串的一封信（reply 是回信）。"""
    day = stamp[:10]
    header = mail_header_block(**({"message_id": '"<b@example.com>"', "in_reply_to": '"<a@example.org>"'} if reply else {}),
                               date=f"{day}T09:12:00+08:00", subject='"Price"')
    return build_packet("mail-all", stamp, framework="mail-import", channel="email", mailbox="li.ming@example.com",
                        created_at=f"{day}T18:00:00+08:00", covers_from=f"{day}T00:00:00+08:00", covers_to=f"{day}T18:00:00+08:00",
                        revision=revision, body=f"## 原话 · 邮件 · {day} 09:12\n\n{header}\n  {line}\n", **_scope_fields(scope))


ZHOU = {"key": "e1", "mention": "老周", "name": "周建华", "type": "人"}
JOBS = {"老周在示例物流上班。": "示例物流", "老周改去示例快递上班了。": "示例快递", "老周又去了示例航运。": "示例航运"}
GOODS, DOOR, NOTHING = "样品 3 箱今天到了。", "仓库门禁换成 8807。", "今天没有新到的货。"
PRICE = "We keep the old price"
MAIL = "[外部:邮件] "  # Bot 贴出来的外部内容


def extract(window: Window) -> Mapping[str, object]:
    """假 L3：老周在哪上班，一句一条工作单位的事实；样品、门禁那两句照抄成没有主体的事实；两封信都写着价格不变，才写一条事实，两句
    都是它的证据；别的一句都不抽。"""
    facts = [l3_fact(window, job.rstrip("。"), f"周建华在{JOBS[job]}上班", subject="e1", attribute="工作单位", value=JOBS[job],
                     entities=[{"key": "e1", "role": "subject"}]) for line in window.targets if (job := line.text.removeprefix(MAIL)) in JOBS]
    entities = [ZHOU] if facts else []
    facts += [l3_fact(window, line.text, line.text) for line in window.targets if line.text in (GOODS, DOOR)]
    letters = [line for line in window.targets if PRICE in line.text]
    if len(letters) > 1:
        facts.append(l3_fact(window, PRICE, PRICE, evidence=[{"ref": line.ref, "quote": PRICE} for line in letters]))
    return {"entities": entities, "facts": facts, "relations": []}


def take(world: World, *packets: str) -> None:
    """只收件，不写账。"""
    for one in packets:
        world.drop("inbox/mail-all" if "\nsource: mail-all\n" in one else "inbox/all-bot", one)
    report = world.intake()
    assert all(one.result in ("accepted", "replaced") for one in report.outcomes), [(one.result, one.code) for one in report.outcomes]


def save(world: World, *packets: str) -> None:
    """收件、写账。"""
    if packets:
        take(world, *packets)
    write(world, extract).close()


def found(world: World, name: str, query: str) -> list[dict[str, object]]:
    """这个身份 memory_search 查到的事实。账上没有时从原文层答的那几句不算。"""
    answer = memory_search({"query": query}, settings=world.as_caller(name).settings)
    return [item for item in answer.get("items", []) if item["kind"] == "fact"]  # type: ignore[union-attr]


def seen_by(world: World, query: str, content: str) -> set[str]:
    """查得到这条事实的身份（真的 memory_search，一个一个身份查）。"""
    return {one.name for one in PEOPLE if any(item["content"] == content for item in found(world, one.name, query))}


def facts(world: World, where: str = "1 = 1") -> list[dict[str, object]]:
    return [dict(row) for row in world.rows(f"SELECT * FROM facts WHERE {where} ORDER BY frozen DESC, content, fact_id")]


def scope_of(row: Mapping[str, object]) -> Parts:
    return tuple(json.loads(str(row["scope_partitions"]))), tuple(json.loads(str(row["scope_sensitive"])))


def claims_of(world: World, kind: str, *, decided: bool = False) -> list[dict[str, object]]:
    """待确认里这一种、没处理的（decided：定过的）那几条记着什么，照进来的先后。"""
    return [{**json.loads(row["claims"]), "decision": row["decision"], "by": row["decided_by"]} for row in world.rows(
        f"SELECT * FROM review_queue WHERE kind = ? AND decided_at IS {'NOT ' if decided else ''}NULL ORDER BY review_id", kind)]
