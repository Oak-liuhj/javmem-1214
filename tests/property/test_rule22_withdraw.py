"""规22（属性测试）：a 撤回了的包，靠它算出来的跟着重算，和从没收过一样；解除撤回、重抽重写以后，和没撤过一样；b 撤回断在半路，
再撤一回，和一回撤完一样；c 晚到的引用、重发的新一版里加的复述，一字不差的，不成为证据；d 只连带真依赖它的（别的包撑着的照旧在）；
e 撤回以后 Bot 在别的包里又原样说一遍，和 Bot 没说过一样，主人、同事又说的照样算数（D343）；f 点名撤回的那句，这个包再发几版、
说话人换了，照样是撤回的。

随机几包话（到港日子、X1 票据放在哪一家，主人、Bot、Bot 转的外部内容说），其中一包多一句只有它说过的话（“Vardo 船期的尾款是……”），
随机撤回一个包（走命令行 withdraw）。比的是写出来的东西：事实、关系、说法、证据、实体、别名、向量、待确认、隔离表（收件记录、原文层、
撤回记录这些记账的表不比）；主人身份拿几个工具问，撤回的那句一个字都查不到。

钉的老毛病：`d0e36e2`、`23267de`（撤回以后替代标记、待确认没清）、A18（解除撤回漏了后一个包的上文）、`3a61a57`（删掉一条关系以后同组没重算）。
管的代码：withdraw.py、pipeline/write.py 的 remove_revision、hide_withdrawn、query/。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import unicodedata
from pathlib import Path

import pytest
from hypothesis import assume, event, example, given
from hypothesis import strategies as st
from props_world import (
    BOT,
    EXTERNAL,
    HARBOR,
    OWNER,
    Desk,
    Line,
    Move,
    Packet,
    arrival,
    desk,
    interrupted_after,
    talk,
    tier,
)

import javmem.application.operations.rebuild
from javmem.interfaces.commands.cli import main

MARKER = "Vardo 船期的尾款是 83,910 元。"
BOOKKEEPING = ("packets", "raw_sentences", "withdrawn_packets", "withdrawn_sentences", "withdrawn_texts", "quote_holders",
               "quote_roles", "masked_mails", "purged_copies", "purged_mails", "rules")


def derived(here: Desk) -> dict:
    """写出来的东西，逐表（记账的表不算；待确认当时引的那几句不算，跟着先后变，见规15）。"""
    return {table: rows for table, rows in here.content(skip=("review_queue.quotes", "decided_at", "withdrawn_at")).items()
            if table not in BOOKKEEPING}


def withdrawn_text_found(here: Desk) -> list[str]:
    """主人身份拿几个工具问撤回的那句，回答里出现了它的字的。"""
    found = []
    for tool, arguments in (("raw_search", {"query": "Vardo"}), ("memory_search", {"query": "Vardo 船期"}),
                            ("entity_card", {"entity": "Vardo 船期"})):
        text = json.dumps(here.query(tool, arguments), ensure_ascii=False)
        if "83,910" in text or "Vardo" in text.replace(json.dumps(arguments, ensure_ascii=False), ""):
            found.append(f"{tool}: {text[:300]}")
    return found


@st.composite
def with_marker(draw: st.DrawFn) -> tuple[list[Packet], int]:
    """几包话，随机一包末尾多一句只有它说的；回包和要撤回的是第几包。"""
    chosen = draw(talk((OWNER, BOT, EXTERNAL)))
    carrier = draw(st.integers(0, len(chosen) - 1))
    packet = chosen[carrier]
    chosen[carrier] = Packet(packet.day, (*packet.lines, Line(47, OWNER, MARKER)), stamp=packet.stamp)
    return chosen, draw(st.integers(0, len(chosen) - 1))


def differences(one: dict, other: dict) -> str:
    return "".join(f"\n  {table}：只在前一本 {[row for row in one.get(table, []) if row not in other.get(table, [])][:3]}；"
                   f"只在后一本 {[row for row in other.get(table, []) if row not in one.get(table, [])][:3]}"
                   for table in sorted(set(one) | set(other)) if one.get(table) != other.get(table))


TWO_SAY_IT = ([Packet(2, (Line(45, OWNER, arrival("12-03")), Line(47, OWNER, MARKER))),
               Packet(3, (Line(45, BOT, arrival("12-03", BOT)),))], 0)
MOVED_THEN_GONE = ([Packet(2, (Line(45, OWNER, Move(HARBOR.name).text()), Line(47, OWNER, MARKER))),
                    Packet(4, (Line(45, OWNER, Move(HARBOR.name, out=True).text()),))], 1)


@tier(ci=8)
@given(case=with_marker())
@example(case=TWO_SAY_IT)
@example(case=MOVED_THEN_GONE)
def test_a_withdrawn_packet_is_as_if_never_received_and_undo_is_as_if_never_withdrawn(template: Path, case: tuple) -> None:
    chosen, gone = case
    packet_id = chosen[gone].packet_id
    with desk(template) as never:
        never.deliver([packet for number, packet in enumerate(chosen) if number != gone])
        never.write()
        without = derived(never)
    with desk(template) as kept:
        kept.deliver(chosen)
        kept.write()
        everything = derived(kept)
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        here.must("withdraw", "--library", "prod", "--packet", packet_id)
        after = derived(here)
        assert after == without, f"撤回 {packet_id} 以后和从没收过不一样：{differences(without, after)}\n{here.transcript()}"
        if MARKER in "".join(line.text for line in chosen[gone].lines):
            event("撤回的包里有只它说过的那句")
            assert not withdrawn_text_found(here), f"撤回的那句还查得到：{withdrawn_text_found(here)}"
        here.must("withdraw", "--library", "prod", "--undo", "--packet", packet_id)
        here.write()
        back = derived(here)
        assert back == everything, f"解除撤回、重抽重写以后和没撤过不一样：{differences(everything, back)}\n{here.transcript()}"


@tier(ci=8)
@given(chosen=talk((OWNER, BOT)), late_day=st.integers(3, 8), purge=st.booleans())
@example(chosen=[], late_day=3, purge=True)
def test_a_late_quote_of_withdrawn_words_does_not_bring_them_back(template: Path, chosen: list[Packet], late_day: int,
                                                                 purge: bool) -> None:
    """规22c（引用）：一包里主人说了只有它说过的那句，撤回这一包（随机再彻底删除：原文没了，后来的引用看着就像头一回出现的话，
    只能靠撤回时记下的指纹认，`1269a43`）；后来别的包里 Bot 回话时一字不差引了它（引用行）：不成为证据，查不到。
    Bot 隔了两个钟头以上、在别的包里光又说一遍（不是引用）不算复述（L1 的复述只看同一包、两个钟头以内），这里不测。"""
    first = Packet(2, (Line(44, OWNER, MARKER),), stamp="2329")
    late = Packet(late_day, (Line(51, BOT, "上回说的这个你再看看。", quote=f"09:44 我] {MARKER}"),), stamp="2333")
    with desk(template) as here:
        here.deliver([first, *chosen])
        here.write()
        here.must("withdraw", "--library", "prod", "--packet", first.packet_id)
        if purge:
            here.must("purge", "--library", "prod", "--packet", first.packet_id, "--yes")
        before = len(here.prompts)
        here.deliver([late])
        here.write()
        facts = [tuple(row) for row in here.rows("SELECT value, withdrawn_at FROM facts WHERE value LIKE '%83,910%'")]
        assert facts == [], f"晚到的引用把撤回的那句又写成了事实：{facts}\n{here.transcript()}"
        assert not withdrawn_text_found(here), f"撤回的那句又查得到了：{withdrawn_text_found(here)}"
        # 对话里的引用行本来只当上文；没撤回过的照样发给模型当上文（〔引用〕），撤回了的连上文都不发
        sent = "\n".join(here.prompts[before:])
        assert "Vardo" not in sent and "83,910" not in sent, f"撤回的那句当上文发给了模型：{sent[-400:]}"


@tier(ci=8)
@given(chosen=talk((OWNER, BOT)), gap=st.integers(1, 100))
def test_a_restatement_added_in_a_resent_version_stays_withdrawn(template: Path, chosen: list[Packet], gap: int) -> None:
    """规22c（复述）：主人说的那一句单条撤回了；这个包又发一版，新加了一句 Bot 一字不差的复述（两个钟头以内）：照样挡住，不成为证据。"""
    first = Packet(2, (Line(44, OWNER, MARKER), Line(46, OWNER, "我们再对一下。")), stamp="2329")
    again = Packet(2, (*first.lines, Line(46 + gap, BOT, MARKER)), stamp="2329", revision=2)
    with desk(template) as here:
        here.deliver([first, *chosen])
        here.write()
        (sentence,) = here.rows("SELECT sentence_id FROM raw_sentences WHERE text LIKE '%83,910%'")
        here.must("withdraw", "--library", "prod", "--sentence", sentence[0])
        before = len(here.prompts)
        here.deliver([again])
        here.write()
        facts = [tuple(row) for row in here.rows("SELECT value, withdrawn_at FROM facts WHERE value LIKE '%83,910%'")]
        assert facts == [], f"新一版里加的复述把撤回的那句又写成了事实：{facts}\n{here.transcript()}"
        assert not withdrawn_text_found(here), f"撤回的那句又查得到了：{withdrawn_text_found(here)}"
        sent = "\n".join(here.prompts[before:])
        assert "Vardo" not in sent and "83,910" not in sent, f"撤回的那句（或它的复述）发给了模型：{sent[-400:]}"


@tier(ci=8)
@given(case=with_marker(), calls=st.integers(1, 400))
def test_a_withdrawal_stopped_halfway_and_run_again_ends_the_same(template: Path, case: tuple, calls: int) -> None:
    """规22b：撤回的时候账本、结果库、向量缓存那几个 SQLite 一起算，第 calls 回进度回调时打断一句（只打断一回），再撤一回。"""
    chosen, gone = case
    packet_id = chosen[gone].packet_id
    with desk(template) as clean:
        clean.deliver(chosen)
        clean.write()
        clean.must("withdraw", "--library", "prod", "--packet", packet_id)
        once = derived(clean)
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        with interrupted_after(calls) as fired:
            code = here.run("withdraw", "--library", "prod", "--packet", packet_id)
        event(f"头一回撤回{'打断了' if fired[0] else '没碰上打断'}，退出码 {code}")
        assert here.run("withdraw", "--library", "prod", "--packet", packet_id) == 0, here.transcript()
        again = derived(here)
        assert again == once, f"撤回断在半路（退出码 {code}）、再撤一回，和一回撤完不一样：{differences(once, again)}\n{here.transcript()}"
        if MARKER in "".join(line.text for line in chosen[gone].lines):
            assert not withdrawn_text_found(here), f"撤回的那句还查得到：{withdrawn_text_found(here)}"


PEOPLE, BOTS = (OWNER, "老周"), (BOT, "别的 Bot", "别的 Bot（投资）")
SAME_WORDS = (MARKER, MARKER.replace(" ", ""), f"**{MARKER.rstrip('。')}**！", "Ｖardo 船期的尾款是 ８３,910 元。")
OTHER_WORDS = ("Vardo 船期的尾款是 83,901 元。", "Vardo 船期的尾款是 83.910 元。", "Vardo 船期的尾款是 83,910 元？", "Vardo 船期的尾款是 83,910 元了。")


def besides_traces(here: Desk) -> dict:
    """写出来的东西，不算挡住 Bot 又说的那几行留痕（本来就要留）。"""
    return {table: [row for row in rows if table != "audit_log" or row[0] != "withdrawn_repeat"] for table, rows in derived(here).items()}


def one_spelling(written: dict) -> dict:
    """空白、全角半角、加粗的星号不分：同一个东西几种写法，账上显示先写进账的那种（毛病 3），解除撤回以后原来那句是后写的。"""
    return {table: sorted(unicodedata.normalize("NFKC", str(row)).translate({32: None, 42: None}) for row in rows) for table, rows in written.items()}


def still_blocked(again: list[tuple[int, str, str]], named: bool, gone: int) -> set[int]:
    """照规矩该挡的是哪几天说的（每天 09:51 说、23:33 打包，gone 那天中午撤回）。点名撤回的：撤回以后打的包里 Bot 说的，撤回以后主人、同事又
    说过的不算（D354）。整包撤回的：撤回以后 Bot 说的，而且更早没有人、没有别的包说过、还算数的。"""
    blocked: set[int] = set()
    counted: list[tuple[int, str]] = []  # 还算数的：哪天、谁
    for day, who, text in sorted(again):
        if text not in SAME_WORDS:
            continue
        told = any(then > gone and person in PEOPLE for then, person in counted)
        if who in BOTS and (day >= gone and not told if named else day > gone and not counted):
            blocked.add(day)
        else:
            counted.append((day, who))
    return blocked


@st.composite
def said_again(draw: st.DrawFn) -> list[tuple[int, str, str]]:
    """后来又说了几回：(哪天, 谁, 怎么写的)，照收到的先后（不一定照日子）。"""
    days = draw(st.lists(st.integers(3, 9), min_size=1, max_size=3, unique=True))
    return [(day, draw(st.sampled_from((*PEOPLE, *BOTS))), draw(st.sampled_from((*SAME_WORDS, *OTHER_WORDS)))) for day in days]


@tier(ci=8)
@given(chosen=talk((OWNER, BOT)), first=st.sampled_from((*PEOPLE, *BOTS)), how=st.sampled_from(("packet", "purge", "sentence")), again=said_again(),
       gone=st.integers(3, 8))
@example(chosen=[], first=OWNER, how="packet", again=[(4, BOT, MARKER)], gone=3)
@example(chosen=[], first=BOT, how="sentence", again=[(4, "别的 Bot（投资）", SAME_WORDS[1])], gone=4)
@example(chosen=[], first=OWNER, how="purge", again=[(4, BOT, MARKER)], gone=4)
@example(chosen=[], first=BOT, how="sentence", again=[(4, OWNER, MARKER), (5, BOT, MARKER)], gone=3)
@example(chosen=[], first=OWNER, how="packet", again=[(6, BOT, MARKER), (3, BOT, MARKER), (5, "别的 Bot", MARKER)], gone=4)  # 先挡下、后放回来
@example(chosen=[], first=OWNER, how="packet", again=[(7, BOT, MARKER), (5, BOT, MARKER), (6, OWNER, MARKER)], gone=4)
def test_withdrawn_words_said_again_count_only_when_people_say_them(template: Path, chosen: list[Packet], first: str, how: str,
                                                                    again: list[tuple[int, str, str]], gone: int) -> None:
    """规22e：3 月 2 日说过的那一句，gone 那天中午撤回（整包、整包再彻底删除，或者点名那一句），别的几天里又有人说了几回（标点、空白、全角不论），
    不照日子先后收到。该挡的（still_blocked）和没说过一样，查不到；别的照样算数。撤回记录导进新账本、包重新收一遍，写出来的一样；解除
    撤回，和没撤过一样。"""
    named = how == "sentence"
    blocked = still_blocked(again, named, gone)
    event(f"{how}，说了 {len(again)} 回，挡 {len(blocked)} 回")
    opening, closing = Line(44, OWNER, "我们对一下尾款。"), Line(40, OWNER, "今天先这样。")
    said = Packet(2, (opening, Line(46, first, MARKER)), stamp="2329")

    def play(here: Desk, start: list[Packet], leave_out: set[int]) -> None:
        here.deliver([*start, *chosen])
        here.write()
        repeat(here, leave_out)

    def repeat(here: Desk, leave_out: set[int]) -> None:
        for day, who, text in again:
            here.deliver([Packet(day, (closing, *(() if day in leave_out else (Line(51, who, text),))), stamp="2333")])
            here.write()

    with desk(template, follow=True) as never:
        play(never, [Packet(2, (opening,), stamp="2329")] if named else [], blocked)
        want = besides_traces(never)
    with desk(template, follow=True) as here:
        here.deliver([said, *chosen])
        here.write()
        here.at(gone)
        (sentence,) = here.rows("SELECT sentence_id FROM raw_sentences WHERE text = ?", MARKER)
        here.must("withdraw", "--library", "prod", *(("--sentence", sentence[0]) if named else ("--packet", said.packet_id)))
        if how == "purge":
            here.must("purge", "--library", "prod", "--packet", said.packet_id, "--yes")
        repeat(here, set())
        here.write()
        got = besides_traces(here)
        assert got == want, f"撤回以后又说了几回，和该有的不一样（该挡 {blocked}）：{differences(want, got)}\n{here.transcript()}"
        if len(blocked) == len(again):
            assert not withdrawn_text_found(here), f"撤回的那句又查得到了：{withdrawn_text_found(here)}"
        here.must("withdraw", "--library", "prod", "--export", str(here.root / "withdrawals.json"))
        records = (here.root / "withdrawals.json").read_bytes()
        if how == "packet":
            here.must("withdraw", "--library", "prod", "--undo", "--packet", said.packet_id)
            here.write()
            undone = besides_traces(here)
    with desk(template, follow=True) as fresh:
        (fresh.root / "withdrawals.json").write_bytes(records)
        fresh.must("withdraw", "--library", "prod", "--import", str(fresh.root / "withdrawals.json"))
        play(fresh, [said] if named else [], set())
        fresh.write()
        got = besides_traces(fresh)
        assert got == want, f"撤回记录导进新账本、重新收一遍，不一样：{differences(want, got)}\n{fresh.transcript()}"
    if how == "packet":
        with desk(template, follow=True) as kept:
            play(kept, [said], set())
            everything = besides_traces(kept)
        assert one_spelling(undone) == one_spelling(everything), f"解除撤回以后，和没撤过不一样：{differences(everything, undone)}"


@tier(ci=8)
@given(chosen=talk((OWNER, BOT)), speakers=st.lists(st.sampled_from((*PEOPLE, *BOTS, None)), min_size=2, max_size=4), by_fact=st.booleans())
@example(chosen=[], speakers=[OWNER, "别的 Bot（投资）"], by_fact=True)
@example(chosen=[], speakers=[OWNER, None, "老周"], by_fact=False)
def test_a_line_withdrawn_by_name_stays_withdrawn_whoever_says_it_in_the_next_versions(template: Path, chosen: list[Packet],
                                                                                    speakers: list[str | None], by_fact: bool) -> None:
    """规22f：点名撤回的那句（或者靠它的那条事实），同一个包再发几版，说话人换来换去（None：那一版里没有这一句）：照包号加原话认，和最后那一版
    里没有这一句一样。"""
    assume(speakers[0] is not None)
    opening = Line(44, OWNER, "我们对一下尾款。")

    def version(number: int, who: str | None) -> Packet:
        return Packet(2, (opening, *([Line(46, who, MARKER)] if who else [])), stamp="2329", revision=number)

    with desk(template) as never:
        never.deliver([version(1, None), *chosen])
        never.write()
        want = derived(never)
    with desk(template) as here:
        here.deliver([version(1, speakers[0]), *chosen])
        here.write()
        (sentence,) = here.rows("SELECT sentence_id FROM raw_sentences WHERE text = ?", MARKER)
        facts = [row[0] for row in here.rows("SELECT DISTINCT fact_id FROM evidence WHERE fact_id IS NOT NULL AND sentence_id = ?", sentence[0])]
        assert facts, here.transcript()
        here.must("withdraw", "--library", "prod", *(("--fact", facts[0]) if by_fact else ("--sentence", sentence[0])))
        for number, who in enumerate(speakers[1:], 2):
            here.deliver([version(number, who)])
            here.write()
        assert not withdrawn_text_found(here), f"点名撤回的那句又查得到了：{withdrawn_text_found(here)}\n{here.transcript()}"
        strip = str.maketrans("", "", "0123456789")
        got = derived(here)
        assert [str(row).translate(strip) for row in got["facts"]] == [str(row).translate(strip) for row in want["facts"]], (
            f"说话人换了几回以后，事实和没有那一句不一样：{differences(want, got)}\n{here.transcript()}")


# ---------- 规22g：撤回、换版本、Bot 又说掺在一起，整本重建以后挡的还是那几句 ----------

WORDS = (MARKER, "松岚的合同周五以前要寄给客户签字。")
WRITTEN = (lambda text: text, lambda text: text.replace(" ", ""), lambda text: f"{text[:3]}**{text[3:6]}**{text[6:]}", lambda text: f"📦 {text}")


@st.composite
def busy_days(draw: st.DrawFn) -> list[tuple]:
    """五天里的事，照先后：收一包；前面的一包再发一版（原来的句子有的没了，有的多一句）；中午撤回一整包、点名撤回一句、解除一包。同一句话换版本
    时不换说话人：那是打包标错了改对，以前信了错的放行过的，重建照改对了的认，本来就不一样。"""
    said: dict[int, list[tuple[int, str, int]]] = {}  # 哪天的包 → (第几句话, 谁说的, 怎么写的)
    steps: list[tuple] = []
    number: dict[int, int] = {}
    line = st.tuples(st.sampled_from((0, 0, 1)), st.sampled_from((*PEOPLE, *BOTS, *BOTS)), st.integers(0, len(WRITTEN) - 1))
    for day in range(2, 7):
        said[day] = draw(st.lists(line, max_size=2))
        number[day] = 1
        steps.append(("packet", day, 1, tuple(said[day])))
        if draw(st.booleans()):
            again = draw(st.sampled_from(sorted(said)))
            kept = [one for one in said[again] if draw(st.booleans())]
            more = [one for one in draw(st.lists(line, max_size=1)) if one[0] not in {old[0] for old in said[again]}]
            said[again], number[again] = [*kept, *more], number[again] + 1
            steps.append(("packet", again, number[again], tuple(said[again])))
        steps.append((draw(st.sampled_from(("nothing", "whole", "whole", "line", "line", "undo"))), day + 1, draw(st.integers(0, 9))))
    return steps


def blocked_now(here: Desk) -> tuple[list[tuple], list[str]]:
    """没撤回的包里，那两句话每一处撤回了没有；最后一行留痕写着挡住了的是哪几句。"""
    lines = [tuple(row) for row in here.rows(
        "SELECT s.sentence_id, s.speaker, s.text, s.withdrawn_at IS NOT NULL FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id"
        " AND p.revision = s.revision WHERE p.withdrawn_at IS NULL AND s.text NOT LIKE '%今天先这样%' ORDER BY s.sentence_id")]
    there = {line[0] for line in lines}
    return lines, sorted(row[0] for row in here.rows(
        "SELECT item_id FROM audit_log AS a WHERE check_kind = 'withdrawn_repeat' AND trusted = 'blocked' AND NOT EXISTS (SELECT 1 FROM audit_log"
        " AS b WHERE b.item_id = a.item_id AND b.check_kind = a.check_kind AND b.audit_id > a.audit_id)") if row[0] in there)


def same_process(env: dict[str, str], log: Path, *args: str, stdout_file: Path | None = None) -> tuple[int, str]:
    """重建的一步在这个进程里跑（平常起子进程，一步大半秒）：环境换成它给的那一份，跑完换回来。"""
    assert stdout_file is None
    out = io.StringIO()
    with pytest.MonkeyPatch.context() as patch, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        for name in os.environ.keys() - env.keys():
            patch.delenv(name)
        for name, value in env.items():
            patch.setenv(name, value)
        return main(list(args)), out.getvalue()


@tier(ci=10)
@given(steps=busy_days())
@example(steps=[("packet", 2, 1, ((0, OWNER, 0),)), ("whole", 3, 0), ("packet", 3, 1, ((0, "老周", 2),)), ("packet", 4, 1, ((0, BOT, 0),)),
                ("packet", 3, 2, ()), ("packet", 5, 1, ((1, BOT, 0),))])  # 4 日 Bot 说的时候，3 日那一包的第 1 版里还有
@example(steps=[("packet", 2, 1, ((0, BOT, 0),)), ("line", 3, 0), ("packet", 3, 1, ((0, OWNER, 1),)), ("packet", 4, 1, ((0, "别的 Bot", 3),)),
                ("whole", 5, 1), ("packet", 5, 1, ((0, BOT, 0),))])  # 主人又说过的那一包后来也撤回了：4 日那会儿还算数
@example(steps=[("packet", 2, 1, ((0, OWNER, 0),)), ("whole", 3, 0), ("packet", 4, 1, ((0, "老周", 0),)), ("packet", 4, 2, ()),
                ("packet", 5, 1, ((0, BOT, 0),)), ("packet", 6, 1, ((0, "别的 Bot", 0),)), ("packet", 5, 2, ())])  # 5 日那句挡下过，第 2 版里没了
def test_a_rebuild_blocks_the_same_lines(template: Path, steps: list[tuple]) -> None:
    """规22g：撤回（整包、点名一句）、解除、包换版本、主人和同事又说、Bot 又说掺在一起，拍快照整本重建（收完就停，不抽）：每一句撤着没有、
    留痕挡着哪几句，都和原来的一样，也不停在半路。"""
    with desk(template, follow=True) as here:
        gone: list[str] = []
        for step in steps:
            if step[0] == "packet":
                _, day, revision, lines = step
                here.deliver([Packet(day, (*(Line(40 + at, who, WRITTEN[form](WORDS[which])) for at, (which, who, form) in enumerate(lines)),
                                           Line(50, OWNER, f"今天先这样，{day} 日的账对过了。")), stamp="2333", revision=revision)])
                continue
            what, day, pick = step
            here.at(day)
            packets = [row[0] for row in here.rows("SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL ORDER BY packet_id")]
            open_lines = [line[0] for line in blocked_now(here)[0] if not line[3]]
            if what == "whole" and packets:
                gone.append(packets[pick % len(packets)])
                here.must("withdraw", "--library", "prod", "--packet", gone[-1])
            elif what == "line" and open_lines:
                here.must("withdraw", "--library", "prod", "--sentence", open_lines[pick % len(open_lines)])
            elif what == "undo" and gone:
                here.must("withdraw", "--library", "prod", "--undo", "--packet", gone.pop(pick % len(gone)))
        want = blocked_now(here)
        event(f"挡着 {len(want[1])} 句")
        here.patch.setattr(javmem.application.operations.rebuild, "javmem", same_process)
        snap, target = here.root / "snap", here.root / "again" / "data"
        here.must("backup", "--to", str(snap))
        assert here.run("rebuild", "--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings", "--dry-run") in (0, 1), here.transcript()
        got = blocked_now(Desk(here.root / "again"))
        assert got == want, f"重建以后挡的不一样：{differences({'句': want[0], '留痕': want[1]}, {'句': got[0], '留痕': got[1]})}\n{here.transcript()}"
