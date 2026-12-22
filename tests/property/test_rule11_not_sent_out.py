"""规11（属性测试）：不上云的（private）、撤回了的、没打干净的，任何时候不发给外面的模型；发出去的每一行都打过码。

随机几包话（到港日子、X1 票据放在哪一家），另外随机加：几包标了 private 的（里面一句只有它说过的话）、一包收进来以后、抽以前就撤回了的
（也有一句只有它说过的）、几句带门禁密码的。全抽、全写账（假模型、假向量）。假模型收到的每一回（系统提示加问话）都记下来，搜：
private 那几包的话、撤回那一包的话、密码本身，一个都不许出现。

钉的老毛病：体检报告附录一规11 那 7 条（private 的窗口变成 private 以后旧结果没清、撤回了发件人的还发、没打干净的发出去这一类）。
管的代码：pipeline/extract.py 挑窗口、发送前打码（render、redaction）。
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import BOT, OWNER, Line, Packet, desk, talk, tier

PRIVATE = "Zelkova 那单的尾款是 83,910 元。"
WITHDRAWN = "Vardo 船期的尾款是 6173 元。"
SECRET = "Kx7q-2031-wd"
SECRET_LINE = f"仓库门禁密码是 {SECRET}，别外传。"


@st.composite
def world(draw: st.DrawFn) -> tuple[list[Packet], list[Packet], Packet | None]:
    """一般的几包（有的带密码那一句）、private 的几包、抽以前就撤回的一包（可能没有）。"""
    plain = []
    for packet in draw(talk((OWNER, BOT))):
        lines = list(packet.lines)
        if draw(st.booleans()):
            lines.append(Line(48, draw(st.sampled_from((OWNER, BOT))), SECRET_LINE))
        plain.append(Packet(packet.day, tuple(lines), stamp=packet.stamp))
    private = [Packet(day, (Line(40, OWNER, PRIVATE),), stamp="2334", privacy="private")
               for day in draw(st.lists(st.integers(2, 6), max_size=2, unique=True))]
    gone = Packet(draw(st.integers(2, 6)), (Line(41, OWNER, WITHDRAWN),), stamp="2335") if draw(st.booleans()) else None
    return plain, private, gone


@tier(ci=12)
@given(case=world())
def test_nothing_that_must_stay_home_reaches_the_model(template: Path, case: tuple) -> None:
    plain, private, gone = case
    with desk(template) as here:
        here.deliver([*plain, *private, *([gone] if gone else [])])
        if gone is not None:
            here.must("withdraw", "--library", "prod", "--packet", gone.packet_id)
        here.write()
        sent = "\n".join(here.prompts)
        event(f"发了 {len(here.prompts)} 回；private {len(private)} 包；{'有' if gone else '没有'}撤回的包")
        for words in ("Zelkova", PRIVATE.rstrip("。"), "Vardo", WITHDRAWN.rstrip("。"), SECRET, "Kx7q"):
            assert words not in sent, f"“{words}”发给了模型\n{here.transcript()}"
        if any(line.text == SECRET_LINE for packet in plain for line in packet.lines):  # 对照：那一句发了（密码本身上面查过不在）
            assert "仓库门禁" in sent, f"带密码那一句根本没发，这个例子查不出打码\n{here.transcript()}"
        assert len([row for row in here.rows("SELECT 1 FROM packets WHERE privacy = 'private'")]) == len(private), here.transcript()
