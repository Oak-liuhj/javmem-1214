"""规13（属性测试）：同一个名字处处算同一个：比对写法是等价关系（空格、大小写、全半角、两头的标点），账本、查询用同一套；认人认事和
写入先后无关；数值不同的值不合成一条。

从包到账整条走：随机造几包“某某的尾款是多少”，东西的名字随机换写法（字母大小写、全角半角、空格加在哪、两头加书名号这类），值也
随机换写法（千分位的逗号、全角数字），照随机的先后收、写账。对照用照定义写的笨办法：名字 NFKC、不分大小写、去掉空白、去掉两头的
标点以后一样的算一个东西；值去掉千分位、全角换半角以后一样的算一个值。

- 一个东西的各种写法在账上是同一个实体，几个不同的东西是几个实体；每个东西几个不同的值就几条事实；
- 查询（entity_card）拿哪种写法问，对上的都是同一个实体；
- 换个先后写，实体的标准名、别名、事实一样。

钉的老毛病：`23267de`（只差一个小数点的两个数合成了一条）、`6d8009d`（写的先后影响对到哪个标准名）、`9a61627`（金额写法不同没合并）。
管的代码：pipeline/merge.py 的 name_key、key_text，pipeline/write.py 认实体那一段，query 认名字那一段。
"""

from __future__ import annotations

import random
import unicodedata
from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from props_world import OWNER, Line, Packet, desk, tier

BASES = ("K9 货柜", "青柚那批瓷砖", "Ostra 订单")
AMOUNTS = (61730, 6173, 617300)
EDGES = ("", "「」", "《》")


def name_key(text: str) -> str:
    """笨办法：NFKC、不分大小写、去掉空白、去掉两头的标点。"""
    folded = "".join(unicodedata.normalize("NFKC", text).casefold().split())
    return folded.strip("「」《》。，")


@st.composite
def spellings(draw: st.DrawFn, base: str) -> str:
    """一个名字的一种写法：字母大小写、全角半角随机，字和字之间随机加不加空格，两头随机加书名号。"""
    chars = []
    for char in base.replace(" ", ""):
        if char.isascii() and char.isalpha() and draw(st.booleans()):
            char = char.swapcase()
        if char.isascii() and char.isalnum() and draw(st.booleans()):
            char = chr(ord(char) + 0xFEE0)  # 全角
        chars.append(char)
    spaced = chars[0] + "".join((" " if draw(st.booleans()) else "") + char for char in chars[1:])
    edge = draw(st.sampled_from(EDGES))
    return f"{edge[:1]}{spaced}{edge[1:]}"


@st.composite
def amounts(draw: st.DrawFn) -> tuple[int, str]:
    """一个金额（真值）和它的一种写法：千分位加不加逗号、数字全角半角。"""
    amount = draw(st.sampled_from(AMOUNTS))
    text = f"{amount:,}" if draw(st.booleans()) else str(amount)
    if draw(st.booleans()):
        text = "".join(chr(ord(char) + 0xFEE0) if char.isdigit() else char for char in text)
    return amount, f"{text} 元"


@st.composite
def talk(draw: st.DrawFn) -> list[tuple[str, str, int, str]]:
    """几句话：(哪个东西, 这回怎么写它的名字, 金额真值, 金额写法)。"""
    found = []
    for _ in range(draw(st.integers(1, 6))):
        base = draw(st.sampled_from(BASES))
        amount, written = draw(amounts())
        found.append((base, draw(spellings(base)), amount, written))
    return found


def packets(said: list[tuple[str, str, int, str]]) -> list[Packet]:
    """一句一个包，一天一包（2 号起）。"""
    return [Packet(2 + number, (Line(45, OWNER, f"{spelling}的尾款是 {written}。"),)) for number, (_, spelling, _, written) in enumerate(said)]


def ledger(here, *, names: bool = False) -> tuple[list, list, list]:  # noqa: ANN001
    """实体、别名、事实。names 是 False 时实体、别名只比编号和比对写法，不比显示的那种写法（毛病 3）。"""
    shown = ", canonical_name" if names else ""
    entities = sorted(tuple(row) for row in here.rows(f"SELECT entity_id, name_key{shown} FROM entities"))
    aliases = sorted(tuple(row) for row in here.rows(
        f"SELECT entity_id, alias_key{', alias' if names else ''} FROM aliases WHERE withdrawn_at IS NULL"))
    facts = sorted(tuple(row) for row in here.rows("SELECT subject_entity_id, value, status FROM facts WHERE withdrawn_at IS NULL"))
    return entities, aliases, facts


SPLIT_NUMBER = [("K9 货柜", "K9 货柜", 61730, "61,730 元"), ("K9 货柜", "k9货柜", 6173, "6173 元")]
WIDE = [("Ostra 订单", "ＯＳＴＲＡ 订单", 617300, "６１７,３００ 元"), ("Ostra 订单", "《ostra订单》", 617300, "617300 元")]


@tier(ci=10)
@given(said=talk(), seed=st.integers(0, 10**6))
@example(said=SPLIT_NUMBER, seed=1)
@example(said=WIDE, seed=1)
def test_every_spelling_is_the_same_thing_and_order_does_not_matter(template: Path, said: list, seed: int) -> None:
    chosen = packets(said)
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        entities, aliases, facts = ledger(here)
        where = f"\n说的：{said}\n实体：{entities}\n事实：{facts}\n{here.transcript()}"
        by_key = {}
        for base, spelling, _, _ in said:
            card = here.query("entity_card", {"entity": spelling})
            assert card.get("result") == "hit", f"拿“{spelling}”问 entity_card 没对上：{card}{where}"
            by_key.setdefault(name_key(base), set()).add(card["entity"]["id"])
        assert all(len(ids) == 1 for ids in by_key.values()), f"同一个东西的几种写法对到了几个实体：{by_key}{where}"
        assert len({one for ids in by_key.values() for one in ids}) == len(by_key), f"不同的东西对到了一个实体：{by_key}{where}"
        expected = {(name_key(base), amount) for base, _, amount, _ in said}
        assert len(facts) == len(expected), f"该有 {len(expected)} 条事实（每个东西几个不同的金额）{where}"
    shuffled = list(chosen)
    random.Random(seed).shuffle(shuffled)
    with desk(template) as there:
        for packet in shuffled:
            there.deliver([packet])
            there.write()
        assert ledger(there) == (entities, aliases, facts), f"换个先后写，实体、别名、事实不一样：{ledger(there)}{where}"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 3：同一个东西几种写法（只差大小写、空格），账上显示的标准名取先写进来的那种，"
                                        "不是先说的那种：旧包晚到时，一步步写的和整本重建的标准名不一样（实体编号一样）")
def test_the_name_shown_is_the_one_said_first_whatever_the_order_written(template: Path) -> None:
    chosen = packets(SPLIT_NUMBER)
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        once = ledger(here, names=True)
    with desk(template) as there:
        for packet in reversed(chosen):
            there.deliver([packet])
            there.write()
        assert ledger(there, names=True) == once
