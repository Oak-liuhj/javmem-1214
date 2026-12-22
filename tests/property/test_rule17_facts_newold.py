"""规17（属性测试）：同一组里谁替代谁只看说话时间和来处，规则一致；没有圈，没有两条分得清先后却都现行的；外部内容顶不掉主人原话。

从包到账整条走：随机造几包话（一个东西、一个属性，几个值；主人、Bot、Bot 转的外部内容说；故意撞在同一分钟、同一包里排到第
9、10、11 行），收件、假模型抽、写账，看账本的 facts。

- 只有主人、Bot 说的：跟笨办法一字不差：一条事实最后一次被说以后，别的值头一回被说的那一句替代它，时刻就是那一句的；同一分钟
  只有同一个包里的两条消息分得出先后（照行号的数），两个包同一分钟说的分不出，都现行。
- 掺上外部内容：替代没有圈、只指向后说的；现行的两条分不出先后；主人说过的那条，他最后一次说以后别的值只有外部内容说过的，
  照旧现行（D204），外部说的那几个值等主人定。

钉的老毛病：A1（同一分钟里先后说两个值，两个都现行）、A2（第 10 行排在第 9 行前面）、`23267de`（替代者比被替代的先说）、
`ecb8faa`（主人换掉以后外部说回来的旧值还被护着）。管的代码：写账判新旧（pipeline/merge.py 的 succession、pipeline/write.py）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from props_world import ARRIVALS, BOT, EXTERNAL, OWNER, Line, Packet, arrival, desk, said_at, tier

VALUES = ARRIVALS
CHATTER = "今天没别的。"
said = arrival  # 主人、Bot、外部内容各有各的说法（props_world.arrival）：Bot 照抄主人的那句是复述，不算又说了一回


@dataclass(frozen=True)
class Said:
    """一句说了某个值：几分（epoch 到分钟）、哪个包、第几行、谁说的。"""

    minute: int
    packet: str
    line: int
    who: str
    value: str
    at: str

    def after(self, other: Said) -> bool:
        """照 said_after 的说明：不同分钟比分钟；同一分钟只有同一个包里的两条消息分得出，照行号的数比。"""
        if self.minute != other.minute:
            return self.minute > other.minute
        return self.packet == other.packet and self.line > other.line


def statements(packets: list[Packet]) -> list[Said]:
    found = []
    for packet in packets:
        for number, line in enumerate(packet.lines, start=1):
            for value in VALUES:
                if value in line.text:
                    at = said_at(packet, line)
                    minute = int(datetime.fromisoformat(at).timestamp()) // 60
                    found.append(Said(minute, packet.packet_id, number, line.who, value, at))
    return found


def by_definition(spoken: list[Said]) -> dict[str, tuple[str, str] | None]:
    """只有主人、Bot 说的（没有外部内容、没有冻结）：每个值 → 替代它的值和时刻，现行的是 None。"""
    result: dict[str, tuple[str, str] | None] = {}
    for value in sorted({one.value for one in spoken}):
        mine = [one for one in spoken if one.value == value]
        last = max(one.minute for one in mine)
        latest = [one for one in mine if one.minute == last]
        later = [one for one in spoken if one.value != value and all(one.after(mine_) for mine_ in latest)]
        first = min(later, key=lambda one: (one.minute, one.packet, one.line), default=None)
        result[value] = None if first is None else (first.value, first.at)
    return result


def ledger_succession(desk_) -> dict[str, tuple[str, str] | None]:  # noqa: ANN001
    rows = desk_.rows("SELECT fact_id, value, superseded_by, superseded_at, status FROM facts WHERE withdrawn_at IS NULL")
    value_of = {row["fact_id"]: row["value"] for row in rows}
    assert len(value_of) == len(set(value_of.values())), "同一个值记成了两条事实"
    return {row["value"]: None if row["superseded_by"] is None else (value_of[row["superseded_by"]], row["superseded_at"])
            for row in rows}


# ---------- 随机造包 ----------


@st.composite
def packets(draw: st.DrawFn, speakers: tuple[str, ...]) -> list[Packet]:
    """一到三天，有的天两个包（23:30、23:31 打的）；每包几条说值的话，分钟只在 45、46 两个里挑（照先后），前面可能垫 8 句闲话。"""
    days = draw(st.lists(st.sampled_from((2, 3, 4)), min_size=1, max_size=3, unique=True))
    found = []
    for day in sorted(days):
        for stamp in ("2330", "2331")[: draw(st.integers(1, 2))]:
            pad = draw(st.sampled_from((0, 0, 8)))
            minutes = sorted(draw(st.lists(st.sampled_from((45, 46)), min_size=1, max_size=4)))
            lines = [Line(30 + number, OWNER, CHATTER) for number in range(pad)]
            for minute in minutes:
                who = draw(st.sampled_from(speakers))
                lines.append(Line(minute, who, said(draw(st.sampled_from(VALUES)), who)))
            found.append(Packet(day, tuple(lines), stamp=stamp))
    return found


def written(template: Path, chosen: list[Packet]):  # noqa: ANN201
    """收进来、抽、写账，回到账本上的新旧（每个值 → 替代它的值和时刻）和现行、待确认的几个值。"""
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        succession = ledger_succession(here)
        rows = here.rows("SELECT value, status, pending_reason, superseded_by FROM facts WHERE withdrawn_at IS NULL")
        current = sorted(row["value"] for row in rows if row["superseded_by"] is None and row["status"] != "pending")
        waiting = sorted(row["value"] for row in rows if row["status"] == "pending")
        return succession, current, waiting, here.transcript()


A1 = [Packet(2, (Line(45, OWNER, said("12-03")), Line(45, OWNER, "说错了，" + said("12-09"))))]
A2 = [Packet(2, (*(Line(30 + number, OWNER, CHATTER) for number in range(8)), Line(45, OWNER, said("12-03")),
                 Line(45, OWNER, said("12-09")), Line(45, OWNER, said("12-11"))))]
TWO_BOTS = [Packet(2, (Line(45, OWNER, said("12-03")),)), Packet(2, (Line(45, BOT, said("12-09", BOT)),), stamp="2331")]
OWNER_BOT_OWNER = [Packet(2, (Line(45, OWNER, said("12-03")), Line(45, OWNER, said("12-09")), Line(45, BOT, said("12-03", BOT))))]


@tier(ci=20)
@given(chosen=packets((OWNER, BOT)))
@example(chosen=A1)
@example(chosen=A2)
@example(chosen=TWO_BOTS)
@example(chosen=OWNER_BOT_OWNER)
def test_without_outside_content_the_last_said_wins(template: Path, chosen: list[Packet]) -> None:
    succession, current, waiting, transcript = written(template, chosen)
    expected = by_definition(statements(chosen))
    assert succession == expected, transcript
    assert current == sorted(value for value, by in expected.items() if by is None) and waiting == []


# ---------- 掺上外部内容 ----------


def owner_guarded(spoken: list[Said]) -> set[str]:
    """主人说过、他最后一次说以后别的值只有外部内容说过的那几个值：照 D204，一定现行。"""
    found = set()
    for value in {one.value for one in spoken if one.who == OWNER}:
        own = [one for one in spoken if one.value == value and one.who == OWNER]
        last = max(one.minute for one in own)
        block = [one for one in own if one.minute == last]  # 他最后那一分钟说的（可能在两个包里）
        after = [one for one in spoken if one.value != value and all(one.after(mine) for mine in block)]
        if all(one.who == EXTERNAL for one in after):
            found.add(value)
    return found


OWNER_THEN_MAIL = [Packet(2, (Line(45, OWNER, said("12-03")),)), Packet(3, (Line(45, EXTERNAL, said("12-09", EXTERNAL)),))]
REPLACED_THEN_MAIL = [Packet(2, (Line(45, OWNER, said("12-03")),)), Packet(3, (Line(45, OWNER, said("12-09")),)),
                      Packet(4, (Line(45, EXTERNAL, said("12-03", EXTERNAL)),))]


@tier(ci=20)
@given(chosen=packets((OWNER, BOT, EXTERNAL)))
@example(chosen=OWNER_THEN_MAIL)
@example(chosen=REPLACED_THEN_MAIL)
def test_outside_content_never_replaces_the_owner_and_nothing_goes_in_a_circle(template: Path, chosen: list[Packet]) -> None:
    succession, current, waiting, transcript = written(template, chosen)
    spoken = statements(chosen)
    last = {value: max(one.minute for one in spoken if one.value == value) for value in succession}
    for value, by in succession.items():  # 替代只指向后说的，不成圈
        seen = {value}
        while by is not None:
            assert by[0] not in seen, f"成圈：{succession}\n{transcript}"
            assert int(datetime.fromisoformat(by[1]).timestamp()) // 60 >= last[value], f"替代的比被替代的先说：{value} {by}\n{transcript}"
            seen.add(by[0])
            by = succession[by[0]]
    finals = {value: [one for one in spoken if one.value == value and one.minute == last[value]] for value in current}
    for one in current:  # 现行的两条分不出先后
        for other in current:
            assert not all(a.after(b) for a in finals[one] for b in finals[other]), f"{one} 分得清比 {other} 后说，两个都现行\n{transcript}"
    guarded = owner_guarded(spoken)
    if not owner_tie(spoken, guarded):  # 毛病 2 那一种另有一条钉着
        assert guarded <= set(current), f"主人说的被外部内容顶掉了：现行 {current}，等定 {waiting}\n{transcript}"


def owner_tie(spoken: list[Said], guarded: set[str]) -> bool:
    """护着的值里，有两个是主人在同一分钟、不同的包里最后说的（分不出先后，两个都现行）。"""
    lasts = {value: {(one.minute, one.packet) for one in spoken if one.value == value and one.who == OWNER
                     and one.minute == max(mine.minute for mine in spoken if mine.value == value and mine.who == OWNER)}
             for value in guarded}
    return any(a != b and {minute for minute, _ in lasts[a]} & {minute for minute, _ in lasts[b]} for a in lasts for b in lasts)


OWNER_TIE_THEN_MAIL = [Packet(2, (Line(45, OWNER, said("12-03")),)), Packet(2, (Line(45, OWNER, said("12-09")),), stamp="2331"),
                       Packet(3, (Line(45, EXTERNAL, said("12-03", EXTERNAL)),))]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 2：主人同一分钟在两个包里说了 12-03、12-09（分不出先后，两个都现行），第二天外部"
                                        "内容又说 12-03：他自己说过的 12-03 反倒挂成待确认（外部内容改了主人原话的状态）")
def test_outside_content_repeating_one_of_two_tied_owner_values_leaves_both_current(template: Path) -> None:
    _, current, waiting, transcript = written(template, OWNER_TIE_THEN_MAIL)
    assert (current, waiting) == (["12-03", "12-09"], []), transcript


def test_a_bot_repeating_the_owner_word_for_word_is_no_new_statement(template: Path) -> None:
    """随机测试撞出来的（不是毛病）：主人说 12-03、又说 12-09，Bot 下一分钟一字不差念了一遍 12-03。L1 认成复述，只当上文，
    不算 Bot 又说了一回 12-03：现行照旧是 12-09（pipeline/relcheck.py 开头那段说明）。"""
    chosen = [Packet(2, (Line(45, OWNER, said("12-03")), Line(45, OWNER, said("12-09")), Line(46, BOT, said("12-03"))))]
    succession, current, waiting, transcript = written(template, chosen)
    assert (current, waiting) == (["12-09"], []), transcript
    assert succession["12-03"] == ("12-09", "2031-03-02T09:45:00+08:00")
