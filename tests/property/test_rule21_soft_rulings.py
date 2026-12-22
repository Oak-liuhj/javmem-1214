"""规21（属性测试）：软变化的判定只对着当时那一句、那一条有效：那一句撤回了、要改的旧的那条撤回了，判定跟着作废；包重发，那一句
挪了位置照旧算，换了话不算。

主人先说 X1 票据在海港银行（3 月 2 号）；3 月 3 号主人或者 Bot 说了一句不干脆的（“X1 票据可能从海港银行转走了”“……大概 3 月 4 日起
放在东岸证券”“……也许在东岸证券”）：会改到以前说的，先挡住，进待确认（soft_change）。主人用命令行定（`review --decide --verdict`
A 到 E，随机带 --at、--condition），有时不定。比的是写出来的东西（事实、关系、说法、证据、实体、别名、向量、隔离表）；待确认、留痕
记着问过、定过什么，撤回以后照旧留着，不比。

- a：撤回那一句所在的包：和从没说过那一句一样；没处理的软变化一条不剩。
- b：撤回主人先说的那一句（要改的旧的那条）：和从没说过它一样（只剩那一句不干脆的，没东西可改，照常写），定过的也不算了（D344，
  毛病 9）；解除撤回，和没撤过一样，定过的又算数，不重新问。
- c：定过以后包重发（新的一版）：那一句前面多了一句（挪了位置），和直接收新的一版、再照样定一样；那一句换了个犹豫词（换了话），
  和一样重发过、从没定过一样：又挡住、又问。

钉的老毛病：`6ff9b43`（挡住的那一处撤回了，待确认没删；定过的按位置认：挪了位置不认，同一个位置换了话的又套上）。
管的代码：pipeline/write.py 软变化那几段（_soft_decided、_hold_review、重算关系时照结论放出来）、review.py。
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import BOT, EAST, HARBOR, NOTE, OWNER, Desk, Line, Move, Packet, arrival, desk, extract, tier
from test_rule22_withdraw import derived, differences

import javmem.infrastructure.models.llm

OLD = Packet(2, (Line(45, OWNER, Move(HARBOR.name).text()),))
SHAPES = {  # 一句不干脆的话；{} 换成犹豫词
    "转走": f"{NOTE.name}{{}}从{HARBOR.name}转走了。",
    "换一家有日子": f"{NOTE.name}{{}} 3 月 4 日起放在{EAST.name}。",
    "换一家没日子": f"{NOTE.name}{{}}在{EAST.name}。",
}
HEDGES = ("可能", "大概", "也许")
RULINGS = (None, ("A",), ("B",), ("B", "--condition", "等仓库点头"), ("C",), ("C", "--at", "2031-03-03"), ("D",), ("D", "--at", "2031-03-05"),
           ("E",))
NOT_WRITTEN = ("review_queue", "audit_log")


def said(shape: str, hedge: str, who: str) -> Line:
    return Line(45, who, SHAPES[shape].format(hedge))


def rule(here: Desk, ruling: tuple[str, ...] | None) -> None:
    """主人定那一条软变化（没处理的该正好一条）；ruling 是 None 的不定。"""
    if ruling is None:
        return
    rows = here.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL AND kind = 'soft_change'")
    assert len(rows) == 1, f"该正好挡住一处，没处理的软变化有 {len(rows)} 条\n{here.transcript()}"
    verdict, *extra = ruling
    here.must("review", "--library", "prod", "--decide", str(rows[0]["review_id"]), "--verdict", verdict, *extra)


def written(here: Desk) -> dict:
    return {table: rows for table, rows in derived(here).items() if table not in NOT_WRITTEN}


def open_soft(here: Desk) -> int:
    return len(here.rows("SELECT 1 FROM review_queue WHERE decided_at IS NULL AND kind = 'soft_change'"))


def named(ruling: tuple[str, ...] | None) -> str:
    return "不定" if ruling is None else " ".join(ruling)


shapes, hedges, speakers, rulings = (st.sampled_from(sorted(SHAPES)), st.sampled_from(HEDGES), st.sampled_from((OWNER, BOT)),
                                     st.sampled_from(RULINGS))


# ---------- a：那一句撤回了 ----------


@tier(ci=10)
@given(shape=shapes, hedge=hedges, who=speakers, ruling=rulings)
@example(shape="转走", hedge="可能", who=BOT, ruling=None)  # 6ff9b43：挡住的那一处撤回了，待确认没删
@example(shape="转走", hedge="可能", who=BOT, ruling=("C", "--at", "2031-03-03"))
def test_a_withdrawing_the_hedged_sentence_takes_its_ruling_away(template: Path, shape: str, hedge: str, who: str,
                                                                 ruling: tuple[str, ...] | None) -> None:
    hedged = Packet(3, (said(shape, hedge, who),))
    with desk(template) as never:
        never.deliver([OLD])
        never.write()
        want = written(never)
    with desk(template) as here:
        here.deliver([OLD, hedged])
        here.write()
        rule(here, ruling)
        here.must("withdraw", "--library", "prod", "--packet", hedged.packet_id)
        here.write()
        event(f"{shape}，{named(ruling)}")
        got = written(here)
        assert got == want, f"“{hedged.lines[0].text}”定成 {named(ruling)} 以后撤回，和没说过不一样：{differences(got, want)}\n{here.transcript()}"
        assert open_soft(here) == 0, f"那一句撤回了，没处理的软变化还在\n{here.transcript()}"


# ---------- b：要改的旧的那条撤回了 ----------


@tier(ci=10)
@given(shape=shapes, hedge=hedges, who=speakers, ruling=rulings)
@example(shape="换一家有日子", hedge="可能", who=OWNER, ruling=("D", "--at", "2031-03-05"))
@example(shape="转走", hedge="可能", who=BOT, ruling=("B", "--condition", "等仓库点头"))  # 毛病 9：定的样子留在挡住的那一处上
@example(shape="转走", hedge="可能", who=BOT, ruling=("C", "--at", "2031-03-03"))
@example(shape="转走", hedge="可能", who=BOT, ruling=("D",))
@example(shape="换一家没日子", hedge="可能", who=BOT, ruling=("D", "--at", "2031-03-05"))
def test_b_withdrawing_the_old_item_takes_the_ruling_away(template: Path, shape: str, hedge: str, who: str,
                                                         ruling: tuple[str, ...] | None) -> None:
    event(f"{shape}，{named(ruling)}")
    hedged = Packet(3, (said(shape, hedge, who),))
    with desk(template) as never:
        never.deliver([hedged])
        never.write()
        want = written(never)
    with desk(template) as here:
        here.deliver([OLD, hedged])
        here.write()
        rule(here, ruling)
        ruled, asked = written(here), open_soft(here)
        here.must("withdraw", "--library", "prod", "--packet", OLD.packet_id)
        here.write()
        got = written(here)
        assert got == want, (f"“{hedged.lines[0].text}”定成 {named(ruling)} 以后撤回主人先说的那句，和没说过那句不一样："
                              f"{differences(got, want)}\n{here.transcript()}")
        assert open_soft(here) == 0, f"要改的旧的那条撤回了，没处理的软变化还在\n{here.transcript()}"
        here.must("withdraw", "--library", "prod", "--undo", "--packet", OLD.packet_id)
        here.write()
        back = written(here)
        assert back == ruled, f"定成 {named(ruling)} 以后撤回又解除，和没撤过不一样：{differences(back, ruled)}\n{here.transcript()}"
        assert open_soft(here) == asked, f"撤回又解除以后，没处理的软变化 {open_soft(here)} 条，本来 {asked} 条\n{here.transcript()}"


def test_b_a_merged_bank_is_still_the_old_one(template: Path) -> None:
    """旧的那家后来认出和另一个写法是一家、合并了，编号跟着变（合并不改定过的软变化记着的键）：那句话还在，定过的照旧算，不重新问。"""
    from javmem.application.governance.entities import find_proposals
    from javmem.domain.language.lexicon import load_lexicon

    def extracted(user: str) -> dict[str, object]:
        found = extract(user)
        if (line := re.search(r"^(T\d+) .*?海湾银行周五不办业务。", user, re.MULTILINE)) is not None:
            found["entities"].append({"key": "e9", "mention": "海湾银行", "name": "海湾银行", "type": "公司或机构"})  # type: ignore[attr-defined]
            found["facts"].append({  # type: ignore[attr-defined]
                "text": "海湾银行周五不办业务", "subject": "e9", "attribute": "营业安排", "value": "周五不办业务", "occurred_at": None,
                "time_precision": "unknown", "certainty": "stated", "speaker": "", "entities": [{"key": "e9", "role": "subject"}],
                "evidence": [{"ref": line[1], "quote": "海湾银行周五不办业务"}]})
        return found

    with desk(template) as here:
        names = here.root / "aliases.yaml"
        names.write_text("format: javmem-lexicon/2\nbots:\n" + "".join(f"  - names: [{name}]\n" for name in ("desk-bot", "books-bot", "trial-bot")),
                         encoding="utf-8")
        here.setenv("JAVMEM_LEXICON_FILE", str(names))
        here.patch.setattr(javmem.infrastructure.models.llm, "fake_extract", extracted)  # 用 desk 自己的那一份换：它出来时还原，别的测试不受影响
        here.deliver([OLD, Packet(3, (said("换一家没日子", "可能", BOT),))])
        here.write()
        rule(here, ("D", "--at", "2031-03-05"))
        here.deliver([Packet(6, (Line(45, OWNER, "海湾银行周五不办业务。"),))])
        here.write()
        before = [tuple(row) for row in here.rows("SELECT state, valid_from, valid_to, status FROM relations ORDER BY as_of_epoch")]
        conn = sqlite3.connect(here.ledger_path)
        conn.row_factory = sqlite3.Row
        (proposal,) = [one.proposal_id for one in find_proposals(conn, load_lexicon(names)) if "海湾银行" in (one.name, *getattr(one, "names", ()))]
        conn.close()
        here.must("entities", "--library", "prod", "--merge", proposal, "--name", "海湾银行", "--note", "测试")
        assert here.rows("SELECT 1 FROM entity_redirects"), here.transcript()
        assert [tuple(row) for row in here.rows("SELECT state, valid_from, valid_to, status FROM relations ORDER BY as_of_epoch")] == before
        assert here.rows("SELECT 1 FROM review_queue WHERE kind = 'soft_change' AND json_extract(claims, '$.lapsed') IS NULL")
        assert not here.rows("SELECT 1 FROM audit_log WHERE trusted IN ('lapsed', 'restored')")  # 中间那一下不留痕
        assert open_soft(here) == 0, here.transcript()


# ---------- c：包重发 ----------


@tier(ci=10)
@given(shape=shapes, hedges=st.permutations(HEDGES), who=speakers, ruling=st.sampled_from(RULINGS[1:]), moved=st.booleans())
def test_c_a_resent_packet_keeps_the_ruling_only_for_the_same_words(template: Path, shape: str, hedges: list[str], who: str,
                                                                   ruling: tuple[str, ...], moved: bool) -> None:
    first = Packet(3, (said(shape, hedges[0], who),))
    if moved:  # 那一句前面多了一句：挪了位置，话没变
        second = Packet(3, (Line(44, who, arrival("12-03", who)), said(shape, hedges[0], who)), revision=2)
    else:  # 换了个犹豫词：同一个位置，换了话
        second = Packet(3, (said(shape, hedges[1], who),), revision=2)
    with desk(template) as here:
        here.deliver([OLD, first])
        here.write()
        rule(here, ruling)
        here.deliver([second])
        here.write()
        got, still_open, ran = written(here), open_soft(here), here.transcript()
    with desk(template) as again:
        if moved:  # 直接收新的一版，再照样定
            again.deliver([OLD, second])
            again.write()
            rule(again, ruling)
        else:  # 一样重发过，从没定过
            again.deliver([OLD, first])
            again.write()
            again.deliver([second])
            again.write()
        want = written(again)
    event(f"{'挪了位置' if moved else '换了话'}，{named(ruling)}")
    how = "挪了位置" if moved else f"“{hedges[0]}”换成“{hedges[1]}”"
    assert got == want, f"“{first.lines[0].text}”定成 {named(ruling)} 以后重发（{how}），不对：{differences(got, want)}\n{ran}"
    assert still_open == (0 if moved else 1), f"重发（{how}）以后没处理的软变化 {still_open} 条\n{ran}"
