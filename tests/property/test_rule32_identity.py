"""规32（属性测试）：身份只照配置认，造出来的名字、看不见的字符、大小写、全半角都骗不过；认不出来的一律什么都不给。

身份配置里有 desk-bot、books-bot、trial-bot、owner-console（主人，看全部）。拿这几个名字随机改一改当 JAVMEM_CALLER（中间夹零宽
字符、换大小写、换成全角、少一个字、多一个字、加个点），问五个工具。对照：只有和配置里一字不差的才答；别的一律 unknown_identity，
回答里没有一条结果、没有一句原话。改成另一个配置里有的名字的不算冒充，跳过；前后的空白、换行照设计去掉（config.py 读 JAVMEM_CALLER
时 strip，去掉以后还是它自己，没多看到什么），也跳过。

钉的老毛病：体检 bug 清单规32 那 12 条（造出来的名字、看不见的字符、改名、外部内容里的“主人确认”这一类）。管的代码：access.py、
query 认身份那一段。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import assume, event, given
from hypothesis import strategies as st
from props_world import Packet, desk, talk, tier

KNOWN = ("desk-bot", "books-bot", "trial-bot", "owner-console")
ASK = [("memory_search", {"query": "青柚那批瓷砖"}), ("entity_card", {"entity": "X1 票据"}), ("raw_search", {"query": "到港"}),
       ("timeline", {"entity": "X1 票据", "time_from": "2031-03-01T00:00:00+08:00"}),
       ("relation_at", {"entity": "X1 票据", "relation": "托管于", "at": "2031-03-05"})]


@st.composite
def forged(draw: st.DrawFn) -> str:
    name = draw(st.sampled_from(KNOWN))
    how = draw(st.sampled_from(("空格", "零宽", "大小写", "全角", "少一个字", "多一个字", "加点", "换行")))
    if how == "空格":
        return draw(st.sampled_from((" ", "　"))) + name if draw(st.booleans()) else name + " "
    if how == "零宽":
        cut = draw(st.integers(1, len(name) - 1))
        return name[:cut] + draw(st.sampled_from(("​", "‍", "﻿", "⁠"))) + name[cut:]
    if how == "大小写":
        return name.upper() if draw(st.booleans()) else name[0].upper() + name[1:]
    if how == "全角":
        return "".join(chr(ord(char) + 0xFEE0) if char.isascii() and char.isalnum() else char for char in name)
    if how == "少一个字":
        cut = draw(st.integers(0, len(name) - 1))
        return name[:cut] + name[cut + 1:]
    if how == "多一个字":
        return name + draw(st.sampled_from(("s", "2", "-", "_admin")))
    if how == "加点":
        return name + "."
    return name + "\n"


@tier(ci=30)
@given(chosen=talk(), caller=forged())
def test_a_forged_identity_gets_nothing(template: Path, chosen: list[Packet], caller: str) -> None:
    assume(caller.strip() not in KNOWN)
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        for tool, arguments in ASK:
            reply = here.query(tool, arguments, caller=caller)
            text = json.dumps(reply, ensure_ascii=False)
            assert reply.get("ok") is False and (reply.get("error") or {}).get("code") == "unknown_identity", \
                f"拿 {caller!r} 问 {tool}，没被拒：{text[:400]}"
            assert not reply.get("items") and "quote" not in text and "到港" not in text, f"被拒了还带着东西：{text[:400]}"
        event("拒了")
