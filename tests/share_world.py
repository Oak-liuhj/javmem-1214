"""点名共享（H3.4）测试用的小世界：业务区一包、财务区一包（带工资的敏感标记），一条共享用的来源，几种身份：

- desk-bot 看业务区和通用区，books-bot 看财务区和通用区（带 payroll），general-bot 只看通用区，
- group-bot 只看业务区（像群里用的身份：不看通用区），colleague 只看自己的区（像同事入口），owner-console 看全部。

走真的收件、假 L3、L4、写账。名字、句子、数都是编的。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from helpers import SHANGHAI, World, build_packet
from test_write import l3_fact, write

from javmem.domain.extraction.window import Window
from javmem.shared.runtime.config import Settings

SOURCES = """\
domains: [business, finance, general, colleague]
sources:
  desk-bot:
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [business]
    may_carry: []
  books-bot:
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [finance]
    may_carry: [payroll]
  owner-share:
    note: 点名共享
    framework: javmem
    env: prod
    channel: chat
    default_domain: [general]
    may_carry: []
    share: true
"""

ACCESS = """\
identities:
  desk-bot:
    env: prod
    partitions: [business, general]
    sensitive: []
  books-bot:
    env: prod
    partitions: [finance, general]
    sensitive: [payroll]
  general-bot:
    env: prod
    partitions: [general]
    sensitive: []
  group-bot:
    env: prod
    partitions: [business]
    sensitive: []
  colleague:
    env: prod
    partitions: [colleague]
    sensitive: []
  owner-console:
    env: prod
    partitions: "*"
    sensitive: "*"
"""

SHARE_AT = datetime(2026, 12, 10, 15, 30, 5, tzinfo=SHANGHAI)
SHARE_PACKET_ID = "2026-12-10_1530_owner-share"

DESK_LINE = "老周十二月起在示例物流上班。"
DESK_TEXT = "周建华十二月起在示例物流上班"
BOOKS_LINE = "老周十一月的工资是 3 万。"
BOOKS_TEXT = "周建华十一月的工资是 3 万"

DESK = build_packet(
    stamp="2026-12-08_2330",
    created_at="2026-12-08T23:30:00+08:00",
    covers_from="2026-12-08T00:00:00+08:00",
    covers_to="2026-12-08T23:30:00+08:00",
    body=f"## 原话 · 10:00\n- [10:00] 我：{DESK_LINE}\n",
)
BOOKS = build_packet(
    source="books-bot",
    stamp="2026-12-08_2330",
    created_at="2026-12-08T23:30:00+08:00",
    covers_from="2026-12-08T00:00:00+08:00",
    covers_to="2026-12-08T23:30:00+08:00",
    domain="[finance]",
    sensitive="[payroll]",
    body=f"## 原话 · 11:00\n- [11:00] 我：{BOOKS_LINE}\n",
)

ZHOU = {"key": "e1", "mention": "老周", "name": "周建华", "type": "人"}
LOGISTICS = {"key": "e2", "mention": "示例物流", "name": "示例物流", "type": "公司或机构"}


def extract(window: Window) -> Mapping[str, object] | None:
    """假 L3：业务区那一句是一条工作单位的事实（主体老周、客体示例物流），财务区那一句是一条工资的事实。"""
    facts: list[dict[str, object]] = []
    entities: dict[str, dict[str, object]] = {}
    for line in window.targets:
        if line.text == DESK_LINE:
            entities.update({"e1": ZHOU, "e2": LOGISTICS})
            facts.append(l3_fact(window, DESK_LINE.rstrip("。"), DESK_TEXT, subject="e1", attribute="工作单位", value="示例物流",
                                 occurred_at="2026-12", time_precision="month",
                                 entities=[{"key": "e1", "role": "subject"}, {"key": "e2", "role": "object"}]))
        elif line.text == BOOKS_LINE:
            entities["e1"] = ZHOU
            facts.append(l3_fact(window, BOOKS_LINE.rstrip("。"), BOOKS_TEXT, subject="e1", attribute="工资", value="3 万",
                                 occurred_at="2026-11", time_precision="month"))
    return {"entities": list(entities.values()), "facts": facts, "relations": []}


def build(tmp_path: Path, monkeypatch: object) -> World:
    """搭好的世界：两包收进来、写好账，时钟停在共享那一刻。"""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    (tmp_path / "sources-share.yaml").write_text(SOURCES, encoding="utf-8")
    (tmp_path / "access-share.yaml").write_text(ACCESS, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))  # type: ignore[attr-defined]
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(tmp_path / "sources-share.yaml"))  # type: ignore[attr-defined]
    monkeypatch.setenv("JAVMEM_ACCESS_FILE", str(tmp_path / "access-share.yaml"))  # type: ignore[attr-defined]
    world = World(data.resolve(), Settings.from_env())
    world.drop("inbox/desk-bot", DESK)
    world.drop("inbox/books-bot", BOOKS)
    world.intake()
    write(world, extract).close()
    return world.at(SHARE_AT)


def fact_of(world: World, attribute: str, partition: str) -> str:
    """业务区（或者财务区）那一条事实的编号。"""
    rows = world.rows(
        "SELECT fact_id FROM facts WHERE attribute = ? AND EXISTS (SELECT 1 FROM json_each(scope_partitions) WHERE value = ?)",
        attribute, partition,
    )
    assert len(rows) == 1, rows
    return str(rows[0]["fact_id"])
