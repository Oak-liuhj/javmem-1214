"""规18（属性测试）：同一条关系的时间段不重叠、不倒着；同一时间只有一个的关系不会有两个现行；纠正、结束、重复说法只改该改的段，
证据只往上加。

从包到账整条走：随机造几包话，说“X1 票据”放在哪一家（托管于：同一时间只放一家），有的写了哪天起、哪天转走，主人、Bot、Bot 转的
外部内容说，故意撞在同一分钟；收件、假模型抽、写账，看账本的 relations、relation_claims、relation_evidence。每个例子都看：

- 不倒着：开始、结束都写着的，结束不早于开始；
- 同一时间只有一家：没结束、不是待确认、没冻结的最多一行；同一家没结束的最多一段；
- 被替代的一定已经结束；
- 证据和说法对得上：一行关系的证据正好是它那几处说法引的句子；说法都挂在有的那一行上；
- 说法不丢：说了哪一家的每一句，不是在某一处说法里，就是在隔离表里；
- 外部内容结束不了主人说的（D204，A9）：主人最后说“在某一家”以后只有外部内容说过别的，那一家照旧现行。

钉的老毛病：A9（外部一句话把主人亲口说的关系顶掉）、A13（说好以后才开始、没到那天又换了，结束早于开始）、`aa64902` 1（纠正的
那天比旧的开始还早，结束早于开始）、`33b8ba0`（又说一遍已结束的那一段，另起一段）、`9795bd0` 7（又说一遍删了重插证据）。
管的代码：pipeline/merge.py 的 relation_timeline、pipeline/write.py 写关系那一半。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st
from props_world import BANKS, BOT, EAST, EXTERNAL, HARBOR, NOTE, OWNER, PINE, Line, Move, Packet, desk, tier


moves = st.builds(Move, st.sampled_from([bank.name for bank in BANKS]), st.booleans(), st.one_of(st.none(), st.integers(1, 12)))


@st.composite
def packets(draw: st.DrawFn, speakers: tuple[str, ...]) -> list[Packet]:
    """二号到六号里挑几天，有的天两个包；每包一到三句，分钟在 45、46 里挑（照先后）。"""
    days = draw(st.lists(st.integers(2, 6), min_size=1, max_size=3, unique=True))
    found = []
    for day in sorted(days):
        for stamp in ("2330", "2331")[: draw(st.integers(1, 2))]:
            minutes = sorted(draw(st.lists(st.sampled_from((45, 46)), min_size=1, max_size=3)))
            lines = []
            for minute in minutes:
                who = draw(st.sampled_from(speakers))
                lines.append(Line(minute, who, draw(moves).text(who)))
            found.append(Packet(day, tuple(lines), stamp=stamp))
    return found


def check(template: Path, chosen: list[Packet]) -> tuple[list[dict], str]:
    """写账，查每个例子都要守的几条，回关系的每一行（带上那一家的名字）。"""
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        transcript = here.transcript()
        rows = [dict(row) for row in here.rows(
            "SELECT r.*, e.canonical_name AS bank FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
            " WHERE r.withdrawn_at IS NULL")]
        shown = "\n".join(f"  {row['bank']} {row['state']} {row['status']}/{row['pending_reason']} {row['valid_from']}..{row['valid_to']}"
                          f" 替代={row['superseded_by']}" for row in rows)
        where = f"\n账上：\n{shown}\n{transcript}"
        for row in rows:
            assert not (row["valid_from"] and row["valid_to"] and row["valid_to"] < row["valid_from"]), f"倒着：{row['bank']}{where}"
            assert row["superseded_by"] is None or row["state"] == "ended", f"被替代了还没结束：{row['bank']}{where}"
        live = [row for row in rows if row["state"] != "ended" and row["status"] != "pending" and not row["frozen"]]
        assert len(live) <= 1, f"同一时间放在了 {len(live)} 家{where}"
        for bank in {row["bank"] for row in rows}:  # 等主人定的（外部内容说的别的日子这类）不算一段
            open_ = [row for row in rows if row["bank"] == bank and row["state"] != "ended" and row["status"] != "pending"]
            assert len(open_) <= 1, f"{bank} 没结束的有 {len(open_)} 段{where}"
        ids = {row["relation_id"] for row in rows}
        claims = here.rows("SELECT relation_id, proofs FROM relation_claims")
        assert {claim["relation_id"] for claim in claims} <= ids | {
            row["relation_id"] for row in here.rows("SELECT relation_id FROM relations WHERE withdrawn_at IS NOT NULL")}, where
        for relation_id in ids:
            cited = {proof["sentence_id"] for claim in claims if claim["relation_id"] == relation_id for proof in json.loads(claim["proofs"])}
            kept = {row["sentence_id"] for row in here.rows("SELECT sentence_id FROM relation_evidence WHERE relation_id = ?", relation_id)}
            assert kept == cited, f"证据和说法对不上：{relation_id}{where}"
        said = {row["sentence_id"] for row in here.rows("SELECT sentence_id FROM raw_sentences WHERE text LIKE ?", f"%{NOTE.name}%")}
        cited_anywhere = {proof["sentence_id"] for claim in claims for proof in json.loads(claim["proofs"])}
        held = "".join(row["payload"] for row in here.rows("SELECT payload FROM quarantine WHERE item_kind = 'relation'"))
        lost = sorted(sentence for sentence in said - cited_anywhere if sentence not in held)
        assert not lost, f"这几句说了放在哪一家，账上、隔离表里都没有：{lost}{where}"
        return rows, where


A13 = [Packet(2, (Line(45, OWNER, Move(EAST.name, day=9).text(OWNER)),)), Packet(4, (Line(45, OWNER, Move(HARBOR.name).text(OWNER)),))]
A13_SAME_MINUTE = [Packet(2, (Line(46, OWNER, Move(EAST.name, day=3).text(OWNER)),)),
                   Packet(2, (Line(46, OWNER, Move(HARBOR.name).text(OWNER)),), stamp="2331")]
EARLIER_FIX = [Packet(2, (Line(45, OWNER, Move(HARBOR.name, day=5).text(OWNER)),)),
               Packet(6, (Line(45, OWNER, Move(EAST.name, day=3).text(OWNER)),))]
ENDED_AGAIN = [Packet(2, (Line(45, OWNER, Move(HARBOR.name).text(OWNER)),)),
               Packet(3, (Line(45, OWNER, Move(HARBOR.name, out=True, day=3).text(OWNER)),)),
               Packet(5, (Line(45, OWNER, Move(HARBOR.name, out=True, day=3).text(OWNER)),))]
SAID_AGAIN = [Packet(2, (Line(45, OWNER, Move(PINE.name).text(OWNER)),)), Packet(3, (Line(45, BOT, Move(PINE.name).text(BOT)),)),
              Packet(4, (Line(45, OWNER, Move(PINE.name).text(OWNER)),))]


@tier(ci=20)
@given(chosen=packets((OWNER, BOT)))
@example(chosen=EARLIER_FIX)
@example(chosen=ENDED_AGAIN)
@example(chosen=SAID_AGAIN)
@example(chosen=A13)
@example(chosen=A13_SAME_MINUTE)
def test_spans_never_run_backwards_and_one_holder_at_a_time(template: Path, chosen: list[Packet]) -> None:
    check(template, chosen)


def test_a13_a_planned_start_changed_before_the_day_has_no_end(template: Path) -> None:
    """说好 3 月 9 日起放在东岸证券，4 号又说在海港银行：东岸证券那一段没开始过，开始照写、哪天结束的空着（以前写成 3 月 9 日开始、3 月 4 日
    结束）。两包同一分钟说的一样。"""
    for chosen in (A13, A13_SAME_MINUTE):
        rows, where = check(template, chosen)
        (east,) = [row for row in rows if row["bank"] == EAST.name]
        assert (east["state"], east["valid_to"]) == ("ended", None) and east["superseded_by"], where


def test_saying_an_ended_span_again_does_not_open_another(template: Path) -> None:
    """`33b8ba0`：又说一遍已结束的那一段（结束日写法一样），归同一段，不另起一段。"""
    rows, where = check(template, ENDED_AGAIN)
    assert [row["state"] for row in rows if row["bank"] == HARBOR.name] == ["ended"], where


def test_saying_it_again_only_adds_evidence(template: Path) -> None:
    """`9795bd0` 7：同一条关系又说一遍，证据只往上加，原来的不删了重插（证据的编号不变）。"""
    with desk(template) as here:
        here.deliver(SAID_AGAIN[:1])
        here.write()
        before = {tuple(row) for row in here.rows("SELECT evidence_id, sentence_id FROM relation_evidence")}
        here.deliver(SAID_AGAIN[1:])
        here.write()
        after = {tuple(row) for row in here.rows("SELECT evidence_id, sentence_id FROM relation_evidence")}
        assert before < after and len(after) == 3, here.transcript()


# ---------- 掺上外部内容 ----------


def owner_holder(chosen: list[Packet]) -> str | None:
    """主人最后说的是“在某一家”（没说转走），而且那以后只有外部内容说过 X1 票据：那一家（D204 下一定现行）；不然 None。"""
    told = [(packet.date, line.minute, packet.stamp, number, line) for packet in chosen for number, line in enumerate(packet.lines)]
    told.sort(key=lambda item: item[:4])
    owners = [index for index, item in enumerate(told) if item[4].who == OWNER]
    if not owners:
        return None
    last = told[owners[-1]]
    if "转走" in last[4].text or "起" in last[4].text or any(item[:2] == last[:2] and item[2] != last[2] for item in told):
        return None  # 他最后说的写了哪天起（照日子排，不一定是最后一段）、同一分钟别的包里还有人说：分不出先后，不算
    if any(item[4].who != EXTERNAL for item in told[owners[-1] + 1:]):
        return None
    return next(bank.name for bank in BANKS if bank.name in last[4].text)


MAIL_ENDS_IT = [Packet(2, (Line(45, OWNER, Move(HARBOR.name).text(OWNER)),)),
                Packet(3, (Line(45, EXTERNAL, Move(HARBOR.name, out=True).text(EXTERNAL)),))]
MAIL_MOVES_IT = [Packet(2, (Line(45, OWNER, Move(HARBOR.name).text(OWNER)),)),
                 Packet(3, (Line(45, EXTERNAL, Move(EAST.name, day=3).text(EXTERNAL)),))]
MAIL_OTHER_START = [Packet(3, (Line(45, OWNER, Move(HARBOR.name).text(OWNER)),)),
                    Packet(4, (Line(45, OWNER, Move(PINE.name, day=2).text(OWNER)),)),
                    Packet(4, (Line(45, EXTERNAL, Move(PINE.name, day=1).text(EXTERNAL)),), stamp="2331")]


@tier(ci=20)
@given(chosen=packets((OWNER, BOT, EXTERNAL)))
@example(chosen=MAIL_ENDS_IT)
@example(chosen=MAIL_MOVES_IT)
@example(chosen=MAIL_OTHER_START)
def test_outside_content_does_not_end_what_the_owner_said(template: Path, chosen: list[Packet]) -> None:
    rows, where = check(template, chosen)
    holder = owner_holder(chosen)
    if holder is not None:
        live = [row["bank"] for row in rows if row["state"] != "ended" and row["status"] != "pending"]
        assert live == [holder], f"主人最后说在{holder}，之后只有外部内容：现行的是 {live}{where}"
