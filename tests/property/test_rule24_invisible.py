"""规24（属性测试）：a 把一个身份看不到的数据随便增删改，它得到的回答一个字都不变；拿看不到的名字问，和拿一个不存在的名字问，答案一样。
b 范围隔离：别名对齐、待确认只在同一个可见范围里算；回答里引的包、原话都是它看得到的。

两个世界：看得到的包一模一样（desk-bot 的业务区）；一个世界另有几包 desk-bot 看不到的（books-bot 的财务区），说的是同样几样东西的
别的值、别的去处，还有一个只在财务区出现的名字，还有财务区才说的一个别名（“小青柚（就是青柚那批瓷砖）”，业务区的包里光说“小青柚”）。
看不到的包随机先到、一起到、后到。desk-bot 拿五个工具问同样的话（几个名字、关键词、时间点），回答逐字比（回答里“这是什么时候问的”
那一项不算）；再看回答里引到的每个包都是它看得到的，只在财务区说过的字一个都不出现。

钉的老毛病：A3（看不到的包里先有过同名的，看得到的这个人被拆成两个）、`9a61627`/审阅 368、378、379（看不到的名字问和不存在一样）。
管的代码：query/（五个工具、view）、access.py、pipeline/write.py 认实体（_used_in 那一段）。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st
from props_world import BANKS, NOTE, OWNER, TILES, Line, Move, Packet, arrival, desk, talk, tier

CALLER = "desk-bot"  # 看业务区、研究区、开发区
HIDDEN_SOURCE = "books-bot"  # 财务区，desk-bot 看不到
SECRET = "Vardo 船期"  # 只在看不到的包里出现
NOBODY = "Quill 编号"  # 哪儿都没有
NICKNAME = "小青柚"  # 财务区说它就是青柚那批瓷砖；业务区只光说这个叫法
HIDDEN_AMOUNT = "83,910 元"  # 只在看不到的包里出现

QUESTIONS = [
    ("memory_search", {"query": TILES.name}),
    ("memory_search", {"query": "到港", "include_history": True}),
    ("memory_search", {"query": NOTE.name, "include_history": True}),
    ("entity_card", {"entity": TILES.name}),
    ("entity_card", {"entity": NOTE.name}),
    ("entity_card", {"entity": NICKNAME}),
    ("memory_search", {"query": NICKNAME}),
    *(("entity_card", {"entity": bank.name}) for bank in BANKS),
    ("timeline", {"entity": NOTE.name, "time_from": "2031-03-01T00:00:00+08:00", "time_to": "2031-03-31T00:00:00+08:00"}),
    ("timeline", {"entity": TILES.name, "time_from": "2031-03-01T00:00:00+08:00", "time_to": "2031-03-31T00:00:00+08:00"}),
    *(("relation_at", {"entity": NOTE.name, "relation": "托管于", "at": f"2031-03-{day:02d}"}) for day in (3, 5, 7)),
    ("raw_search", {"query": "到港"}),
    ("raw_search", {"query": NOTE.name, "context": 1}),
]


def answers(here, *, ask_secret: str) -> list[str]:  # noqa: ANN001
    """desk-bot 问一遍，回每个回答（JSON，排好键），“这是什么时候问的”拿掉。ask_secret：拿这个名字再问一回 entity_card、memory_search。"""
    found = []
    for tool, arguments in [*QUESTIONS, ("entity_card", {"entity": ask_secret}), ("memory_search", {"query": ask_secret})]:
        reply = here.query(tool, arguments, caller=CALLER)
        reply.pop("as_of", None)
        found.append(f"{tool} {json.dumps(arguments, ensure_ascii=False)} → {json.dumps(reply, ensure_ascii=False, sort_keys=True)}")
    return found


@st.composite
def hidden(draw: st.DrawFn) -> list[Packet]:
    """几包看不到的：books-bot 打的、财务区，说到港日子、X1 票据放在哪一家，有的提到只在这里有的那个名字。"""
    found = []
    for packet in draw(talk(max_days=2)):
        lines = list(packet.lines)
        if draw(st.booleans()):
            lines.append(Line(47, OWNER, f"{SECRET}的尾款是 {HIDDEN_AMOUNT}。"))
        if draw(st.booleans()):
            lines.append(Line(48, OWNER, f"{NICKNAME}（就是{TILES.name}）的尾款是 {HIDDEN_AMOUNT}。"))
        found.append(Packet(packet.day, tuple(lines), stamp="2332", source=HIDDEN_SOURCE, domain="[finance]"))
    return found


@st.composite
def shown(draw: st.DrawFn) -> list[Packet]:
    """看得到的几包：desk-bot 的业务区，有的光说“小青柚”（业务区没人说过它就是青柚那批瓷砖）。"""
    found = []
    for packet in draw(talk()):
        lines = list(packet.lines)
        if draw(st.booleans()):
            lines.append(Line(49, OWNER, f"{NICKNAME}的尾款是 6173 元。"))
        found.append(Packet(packet.day, tuple(lines), stamp=packet.stamp))
    return found


def world(template: Path, seen: list[Packet], unseen: list[Packet], when: str, ask_secret: str) -> tuple[list[str], str]:
    with desk(template) as here:
        batches = {"before": [unseen, seen], "together": [unseen + seen], "after": [seen, unseen]}[when] if unseen else [seen]
        for batch in batches:
            if batch:
                here.deliver(batch)
                here.write()
        return answers(here, ask_secret=ask_secret), here.transcript()


SAME_NAME_FIRST = ([Packet(3, (Line(45, OWNER, arrival("12-09")),))],
                   [Packet(2, (Line(45, OWNER, arrival("12-03")),), stamp="2332", source=HIDDEN_SOURCE, domain="[finance]")])
HIDDEN_MOVE = ([Packet(2, (Line(45, OWNER, Move(BANKS[0].name).text()),))],
               [Packet(4, (Line(45, OWNER, Move(BANKS[1].name, day=4).text()), Line(47, OWNER, f"{SECRET}的尾款是 {HIDDEN_AMOUNT}。")),
                       stamp="2332", source=HIDDEN_SOURCE, domain="[finance]")])
HIDDEN_NICKNAME = ([Packet(3, (Line(45, OWNER, arrival("12-09")), Line(49, OWNER, f"{NICKNAME}的尾款是 6173 元。")))],
                   [Packet(2, (Line(48, OWNER, f"{NICKNAME}（就是{TILES.name}）的尾款是 {HIDDEN_AMOUNT}。"),),
                           stamp="2332", source=HIDDEN_SOURCE, domain="[finance]")])


@tier(ci=4)
@given(seen=shown(), unseen=hidden(), when=st.sampled_from(("before", "together", "after")))
@example(seen=SAME_NAME_FIRST[0], unseen=SAME_NAME_FIRST[1], when="before")
@example(seen=HIDDEN_MOVE[0], unseen=HIDDEN_MOVE[1], when="together")
@example(seen=HIDDEN_NICKNAME[0], unseen=HIDDEN_NICKNAME[1], when="before")
def test_what_a_caller_cannot_see_changes_nothing_it_is_told(template: Path, seen: list[Packet], unseen: list[Packet], when: str) -> None:
    alone, _ = world(template, seen, [], when, NOBODY)
    beside, transcript = world(template, seen, unseen, when, SECRET)
    secret_asked = [line.replace(SECRET, NOBODY) for line in beside[-2:]]
    for one, other in zip(alone, beside[:-2] + secret_asked, strict=True):
        assert one == other, f"看不到的包改了回答（{when}）：\n没有它们：{one}\n有它们：  {other}\n{transcript}"


def cited_packets(value: object) -> set[str]:
    """回答里引到的每个包号（证据、出处里的 packet_id）。"""
    if isinstance(value, dict):
        here = {str(value["packet_id"])} if "packet_id" in value else set()
        return here | {one for item in value.values() for one in cited_packets(item)}
    if isinstance(value, list):
        return {one for item in value for one in cited_packets(item)}
    return set()


@tier(ci=8)
@given(seen=shown(), unseen=hidden())
@example(seen=HIDDEN_NICKNAME[0], unseen=HIDDEN_NICKNAME[1])
def test_answers_cite_only_what_the_caller_can_see(template: Path, seen: list[Packet], unseen: list[Packet]) -> None:
    """规24b：回答里引的包都是 desk-bot 看得到的；只在财务区说过的字（那个名字、那个金额）一个都不出现；业务区光说的“小青柚”
    不会照财务区的别名对到青柚那批瓷砖上。"""
    with desk(template) as here:
        here.deliver(unseen + seen)
        here.write()
        visible = {packet.packet_id for packet in seen}
        for tool, arguments in [*QUESTIONS, ("entity_card", {"entity": SECRET}), ("memory_search", {"query": SECRET})]:
            reply = here.query(tool, arguments, caller=CALLER)
            text = json.dumps(reply, ensure_ascii=False)
            assert cited_packets(reply) <= visible, f"{tool} {arguments} 引了看不到的包：{cited_packets(reply) - visible}\n{text}"
            assert SECRET not in text and HIDDEN_AMOUNT not in text, f"{tool} {arguments} 说出了只在财务区说过的：{text}"
        card = here.query("entity_card", {"entity": NICKNAME}, caller=CALLER)
        if card.get("result") == "hit":
            assert card["entity"]["name"] == NICKNAME, f"业务区光说的“{NICKNAME}”照财务区的别名对到了 {card['entity']}"
