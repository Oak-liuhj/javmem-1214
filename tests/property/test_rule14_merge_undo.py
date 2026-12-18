"""规14（属性测试）：合并、撤销以后，账本和没做过一样；合并以后和带着合并记录从头写的一样。

随机几包“某某的尾款是多少”，名字在“青柚瓷砖”“青柚磁砖”（同一样东西，后一个是笔误，账上是两个实体）和一个不相干的“K9 货柜”
里挑，照随机的先后分批写账。然后配上一份没写组的别名表，照账本里找的合并提议（中文名只差一个字）合并（`entities --merge`，标准名
用前一个写法），再撤销（`--undo`）。人写的别名表里要是有这一组，撤销以后照样对到一起（表说了是同一个），所以这里不写组。

- 撤销以后的账，和合并以前逐表一样（合并记录、跳转表这几张记账的表不算）；
- 合并以后的账，和一个新数据目录从一开始就配着同一份别名表、带着同一份合并记录、照同样的先后写出来的一样。

钉的老毛病：`9bee377`/`40caea1`/`73ee989`（合并、撤销以后和整本重建不一样）、`cc524e2`（合并后整本重建丢了合并）、B10（连合两次、
撤后一次，跳转表没回到原样，修好了）。管的代码：merging.py、pipeline/write.py 认实体那一段、zh/lexicon.py 的合并记录。
"""

from __future__ import annotations

import random
from pathlib import Path

from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, desk, tier

STANDARD, TYPO, OTHER = "青柚瓷砖", "青柚磁砖", "K9 货柜"
LEXICON = """format: javmem-lexicon/2
default_where: [business]
aliases: []
"""
BOOKKEEPING = ("entity_merges", "entity_redirects", "rules")  # rules 里记着写账时用的别名表的指纹（L5-lexicon），别名表一换就多一行
AMOUNTS = ("61,730 元", "6173 元", "83,910 元")


@st.composite
def talk(draw: st.DrawFn) -> list[Packet]:
    said = draw(st.lists(st.tuples(st.sampled_from((STANDARD, TYPO, OTHER)), st.sampled_from(AMOUNTS)), min_size=2, max_size=6))
    return [Packet(2 + number, (Line(45, OWNER, f"{name}的尾款是 {amount}。"),)) for number, (name, amount) in enumerate(said)]


def lexicon(here: Desk) -> Path:
    """配上别名表（这一个数据目录的 config 底下），环境变量指过去。"""
    path = here.root / "config" / "lexicon.yaml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(LEXICON, encoding="utf-8")
    here.setenv("JAVMEM_LEXICON_FILE", str(path))
    return path


def content(here: Desk) -> dict:
    found = here.content(skip=("decided_at",))
    return {table: rows for table, rows in found.items() if table not in BOOKKEEPING}


def write_in_batches(here: Desk, chosen: list[Packet], cuts: int) -> None:
    size = -(-len(chosen) // cuts)
    for start in range(0, len(chosen), size):
        here.deliver(chosen[start:start + size])
        here.write()


BOTH_NAMES = [Packet(2, (Line(45, OWNER, f"{STANDARD}的尾款是 61,730 元。"),)), Packet(3, (Line(45, OWNER, f"{TYPO}的尾款是 6173 元。"),))]


@tier(ci=10)
@given(chosen=talk(), cuts=st.integers(1, 3), seed=st.integers(0, 10**6))
@example(chosen=BOTH_NAMES, cuts=1, seed=0)
def test_merging_then_undoing_leaves_the_ledger_as_it_was(template: Path, chosen: list[Packet], cuts: int, seed: int) -> None:
    order = list(chosen)
    random.Random(seed).shuffle(order)
    with desk(template) as here:
        write_in_batches(here, order, cuts)
        before = content(here)
        path = lexicon(here)
        typo = {row[0] for row in here.rows("SELECT entity_id FROM entities WHERE canonical_name IN (?, ?)", STANDARD, TYPO)}
        proposals = [one for one in here.json("entities", "--library", "prod", "--proposals", "--source", "ledger", "--json")
                     if set(one["entities"]) == typo]
        event("合并了" if len(typo) == 2 else "只说到一个写法，没什么可合")
        if len(typo) < 2:
            return
        assert proposals, f"两个写法各一个实体，账本里找的提议没有它们：{here.transcript()}"
        here.must("entities", "--library", "prod", "--merge", proposals[0]["proposal_id"], "--name", STANDARD, "--note", "属性测试")
        merged = content(here)
        kept = {one.name: one.read_bytes() for one in path.parent.iterdir()}  # 别名表和旁边的合并记录，合并以后、撤销以前的
        here.must("entities", "--library", "prod", "--undo", "M0001", "--note", "属性测试")
        undone = content(here)
        where = f"\n先后：{[packet.packet_id for packet in order]}，分 {cuts} 批\n{here.transcript()}"
        assert undone == before, f"合并再撤销，和没合过不一样：{differences(before, undone)}{where}"
    with desk(template) as fresh:
        (fresh.root / "config").mkdir()
        for name, data in kept.items():
            (fresh.root / "config" / name).write_bytes(data)
        fresh.setenv("JAVMEM_LEXICON_FILE", str(fresh.root / "config" / "lexicon.yaml"))
        write_in_batches(fresh, order, cuts)
        fresh.must("entities", "--library", "prod", "--sync")
        again = content(fresh)
        assert again == merged, f"带着合并记录从头写，和当场合并不一样：{differences(merged, again)}{where}"


def differences(one: dict, other: dict) -> str:
    lines = []
    for table in sorted(set(one) | set(other)):
        if one.get(table) != other.get(table):
            lines.append(f"\n  {table}：只在前一本 {[row for row in one.get(table, []) if row not in other.get(table, [])][:3]}；"
                         f"只在后一本 {[row for row in other.get(table, []) if row not in one.get(table, [])][:3]}")
    return "".join(lines)
