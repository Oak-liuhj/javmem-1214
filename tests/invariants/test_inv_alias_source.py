"""隐式不变量（第六节随机那张归这边的）：别名的出处，今天还有窗口这么说。

规矩（写账笔记）：每个别名（某个人、某样东西的一个叫法）都至少有一条出处：现行的那一版包里、没撤回的一句原话，里面就写着
这个叫法。没有出处了还留着，这个已经没人这么叫的名字接着拿来认人（体检 A17：只在上文里出现的叫法，包重发以后清不掉）。

怎么证（情形有限，全走）：两包话，后一包接着前一包（continues），后一包的窗口带着前一包末尾那句当上文；“老周”这个叫法
只在前一包（上文）里，后一包只说“他把 3 箱样品带走了”，假 L3 照上文认出是老周。写完以后，下一步各走一种（都从同一个起点）：
前一包重发成不带老周的一版、前一包原样重发一版、后一包重发一版、撤回前一包、撤回后一包，再写账。每种走完核：每个别名都有
一条出处，那句话在现行的那一版包里、没撤回、里面写着这个叫法；也核一遍起点本身。
"""

from __future__ import annotations

import pytest
from helpers import World, build_packet
from test_write import deliver, l3_fact, write

from javmem.application.governance.withdraw import withdraw
from javmem.domain.extraction.window import Window

ZHOU = {"key": "e1", "mention": "老周", "name": "周建华", "type": "人"}
FIRST, SECOND = "2031-03-07_2330_desk-bot", "2031-03-08_2330_desk-bot"


def packet(day: str, revision: int, lines: list[str], continues: str | None = None) -> str:
    body = f"## 原话 · {day} 10:30–10:59\n" + "".join(f"- [10:{30 + n:02d}] {line}\n" for n, line in enumerate(lines))
    fields: dict[str, object] = {"revision": revision}
    if continues:
        fields["continues"] = continues
    return build_packet(source="desk-bot", stamp=f"{day}_2330", body=body, created_at=f"{day}T23:30:00+08:00",
                        covers_from=f"{day}T00:00:00+08:00", covers_to=f"{day}T23:30:00+08:00", **fields)


def extract(window: Window) -> dict[str, object]:
    """假 L3：“带走”那一句是一条事实，主体照上文认成老周（叫法只在上文里）。"""
    facts, entities = [], []
    for line in window.targets:
        if "带走" in line.text:
            entities = [ZHOU]
            facts.append(l3_fact(window, line.text.rstrip("。"), "周建华把 3 箱样品带走了", subject="e1", attribute=None,
                                 entities=[{"key": "e1", "role": "subject"}]))
    return {"entities": entities, "facts": facts, "relations": []}


def start(world: World) -> None:
    deliver(world, packet("2031-03-07", 1, ["我：老周今天来过。"]),
            packet("2031-03-08", 1, ["我：他把 3 箱样品带走了。"], continues=FIRST))
    write(world, extract).close()
    assert world.rows("SELECT 1 FROM aliases WHERE alias = '老周'"), "起点没认出“老周”这个叫法，什么都没证"


def orphans(world: World) -> list[str]:
    """没有活着的出处的别名：出处那句在现行那一版的包里、包和句子都没撤回、句子里写着这个叫法。"""
    found = []
    for alias in world.rows("SELECT alias_id, alias FROM aliases WHERE withdrawn_at IS NULL"):
        alive = world.rows(
            "SELECT 1 FROM evidence e JOIN raw_sentences s ON s.sentence_id = e.sentence_id AND s.revision = e.revision"
            " JOIN packets p ON p.packet_id = s.packet_id AND p.revision = s.revision"
            " WHERE e.alias_id = ? AND p.state = 'current' AND p.withdrawn_at IS NULL AND s.withdrawn_at IS NULL"
            " AND instr(s.text, ?) > 0", alias["alias_id"], alias["alias"])
        if not alive:
            found.append(f"“{alias['alias']}”没有活着的出处")
    return found


NEXT = {
    "前一包重发成不带老周的一版": lambda world: deliver(world, packet("2031-03-07", 2, ["我：今天没人来。"])),
    "前一包原样重发一版": lambda world: deliver(world, packet("2031-03-07", 2, ["我：老周今天来过。"])),
    "后一包重发一版": lambda world: deliver(world, packet("2031-03-08", 2, ["我：他把 3 箱样品带走了。"], continues=FIRST)),
    "撤回前一包": lambda world: withdraw(world.settings, "prod", packets=[FIRST]),
    "撤回后一包": lambda world: withdraw(world.settings, "prod", packets=[SECOND]),
}


def test_start_has_a_living_source_for_every_alias(world: World) -> None:
    start(world)
    assert not orphans(world)


@pytest.mark.parametrize("step", sorted(NEXT))
def test_every_alias_keeps_a_living_source(world: World, step: str) -> None:
    start(world)
    NEXT[step](world)
    write(world, extract).close()
    assert not orphans(world)
