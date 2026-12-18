"""规20（属性测试）：对话里答待确认，否定、条件、反问、没把握的不当成同意；一次回答只定它问的那一件。

主人说过 X1 票据在海港银行、青柚那批瓷砖 12-03 到港；Bot 转来的邮件说的不一样（3 月 3 日起放在东岸证券、12-09 到港）：两条“和主人原话的
冲突”（D204）等着定，各有编号。开着对话里答（JAVMEM_CHAT_ANSWERS=on）。下一天 Bot 带一个编号问“来信说的那件事，要照来信改吗？
（待确认 Q……）”，后面跟着随机几条消息。这个世界先写好一份，每个例子拷一份（零点一秒）。

- a：主人答一句本来算“同意”的话（改吧、照邮件改、以邮件为准、新的那一家、新的日子、对、要、都对……），随机加上：同一小段里的否定字
  （“东岸证券不对”“别用新的”）、条件（“要是……就”“的话”）、反问（“改吧？”“照邮件改吗”）、双重否定（“不改不行”）、没把握（“可能”
  “好像”）、往后推（“回头再说”“我问问”）。对照：问的那一条没有照新的定、也没有两边都留（否定的可以是留原值：“别改过来”就是不改），
  条件、反问、双重否定、没把握、往后推的一律不定；没问的那一条不动。
- b：主人答得明白（改吧、留原来的、都对、说新的或旧的那一家、日子……），前后随机夹着：同事也答了、同事贴了编号主人引同事那句回、
  主人引 Bot 的问话回、主人又说了一句、Bot 一句平常话；有时 Bot 一句里带了两个编号。对照（照开发说明“对话里答待确认”那一节）：问的
  那一条照第一回算数的回答定——问完以后主人的第一条消息（没引东西的），或者引了 Bot 那句问话的；同事答的、引同事贴的编号、一句里
  两个编号的都不算；没问的那一条一直开着。

钉的老毛病：`871bb27` 1（“别按你说的改”“不是甲”“甲不对”“两个都不对”当成同意）、`8dd8220` N1（同一小段别处有否定字的当成同意：
“新的那个不对”“按你说的不行”“不用这么快就改”“不改不行”；“都是”“一起”当两边都留）、`871bb27` 9（引同事贴的编号也算）。
管的代码：pipeline/answers.py，pipeline/write.py 写一个窗口时认回答的那一段。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import BOT, EAST, EXTERNAL, HARBOR, OWNER, Line, Move, Packet, arrival, desk, tier

SETUP = [Packet(2, (Line(45, OWNER, Move(HARBOR.name).text()), Line(46, OWNER, arrival("12-03")))),
         Packet(3, (Line(45, EXTERNAL, Move(EAST.name, day=3).text(EXTERNAL)), Line(46, EXTERNAL, arrival("12-09", EXTERNAL))))]
ITEMS = ("关系", "事实")
NEW_NAME = {"关系": EAST.name, "事实": "12-09"}
OLD_NAME = {"关系": HARBOR.name, "事实": "12-03"}
COLLEAGUE = "同事乙"
ASKED_AT = 45  # Bot 问的那一句，09:45
NEW, FROZEN, BOTH = "keep_new", "keep_frozen", "keep_both"


@pytest.fixture(scope="module")
def waiting(template: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    """两条等着定的冲突写好了的数据目录（每个例子拷一份），和两条的编号：{"关系": Q……, "事实": Q……}。"""
    world = tmp_path_factory.mktemp("rule20") / "world"
    with desk(template) as here:
        here.deliver(SETUP)
        here.write()
        codes = {("事实" if json.loads(row["claims"])["frozen"].startswith("F") else "关系"): row["code"]
                 for row in here.rows("SELECT code, claims FROM review_queue WHERE decided_at IS NULL AND kind = 'frozen_conflict'")}
        shutil.copytree(here.root, world)
    assert set(codes) == set(ITEMS), f"该有两条等着定的冲突：{codes}"
    return world, codes


def clock(minute: int) -> str:
    hour, minute = divmod(9 * 60 + minute, 60)
    return f"{hour:02d}:{minute:02d}"


def asking(*codes: str) -> str:
    return "来信说的那件事，要照来信改吗？" + "".join(f"（待确认 {code}）" for code in codes)


def answered(world: Path, lines: tuple[Line, ...]) -> tuple[dict[str, tuple[str | None, str | None]], str]:
    """拷一份等着定的世界，开着对话里答，收下一天（3 月 4 号）的这一包、写账；回两条各定成了什么（{编号: (决定, 谁定的)}）和跑了什么。"""
    with desk(world) as here:
        here.setenv("JAVMEM_CHAT_ANSWERS", "on")
        packet = Packet(4, lines)
        here.deliver([packet])
        here.write()
        decided = {row["code"]: (row["decision"], row["decided_by"])
                   for row in here.rows("SELECT code, decision, decided_by FROM review_queue WHERE kind = 'frozen_conflict'")}
        return decided, f"{packet.render()}\n{here.transcript()}"


# ---------- a：否定、条件、反问、没把握、往后推的不是同意 ----------

NEW_SIDE, OLD_SIDE = "〈新的那一边〉", "〈旧的那一边〉"  # 照问的是哪一条换成东岸证券、12-09，海港银行、12-03
YES = ("改吧", "照邮件改", "以邮件为准", "用新的", "就按你说的", "改过来", "对", "要", "都对", "两边都留", NEW_SIDE)
SPOILERS = {
    "否定": ("{}不对", "不是{}", "{}不行", "别{}", "没说{}", "{}没必要", "并非{}"),
    "条件": ("要是这样就{}", "如果邮件没错，{}", "{}的话也行", "假如是真的，{}", "万一有变，{}"),
    "反问": ("{}？", "{}吗", "{}吗？", "真要{}吗", "{}呢？"),
    "双重否定": ("不{}不行", "非{}不可", "不{}不成"),
    "没把握": ("可能{}", "好像{}", "估计{}吧", "大概{}", "说不定{}"),
    "往后推": ("{}，回头再说", "{}，我问问", "不知道，{}", "{}，等一下", "想想，{}"),
}
# 老毛病里点了名的回答（名字换成这里的）：都不该当成同意、不该当成两边都留
NAMED = ("别按你说的改", "不是东岸证券", "东岸证券不对", "两个都不对", "新的那个不对", "按你说的不行", "不用这么快就改", "不改不行", "都是", "一起")


def spelled(item: str, text: str) -> str:
    return text.replace(NEW_SIDE, NEW_NAME[item]).replace(OLD_SIDE, OLD_NAME[item])


@st.composite
def spoiled(draw: st.DrawFn) -> tuple[str, str]:
    """（哪一种，主人答的那句话）：一句同意的话，加上一样东西。"""
    group = draw(st.sampled_from(sorted(SPOILERS)))
    prefix = draw(st.sampled_from(("", "我看，", "嗯，")))
    return group, prefix + draw(st.sampled_from(SPOILERS[group])).format(draw(st.sampled_from(YES)))


@tier(ci=30)
@given(item=st.sampled_from(ITEMS), said=spoiled())
def test_negated_conditional_or_questioning_answers_are_not_a_yes(waiting: tuple[Path, dict[str, str]], item: str,
                                                                   said: tuple[str, str]) -> None:
    world, codes = waiting
    group, text = said[0], spelled(item, said[1])
    decided, ran = answered(world, (Line(ASKED_AT, BOT, asking(codes[item])), Line(ASKED_AT + 1, OWNER, text)))
    decision, _ = decided[codes[item]]
    event(f"{group}：{decision or '没定'}")
    if group == "否定":
        assert decision not in (NEW, BOTH), f"问的是{item}，主人答“{text}”（{group}），定成了 {decision}\n{ran}"
    else:
        assert decision is None, f"问的是{item}，主人答“{text}”（{group}），该不定，定成了 {decision}\n{ran}"
    other = next(one for one in ITEMS if one != item)
    assert decided[codes[other]] == (None, None), f"问的是{item}，没问的{other}被定了：{decided[codes[other]]}\n{ran}"


@pytest.mark.parametrize("text", NAMED)
def test_the_named_old_answers_are_not_a_yes(waiting: tuple[Path, dict[str, str]], text: str) -> None:
    world, codes = waiting
    decided, ran = answered(world, (Line(ASKED_AT, BOT, asking(codes["关系"])), Line(ASKED_AT + 1, OWNER, text)))
    assert decided[codes["关系"]][0] not in (NEW, BOTH), f"主人答“{text}”，定成了 {decided[codes['关系']]}\n{ran}"


# ---------- b：一次回答只定它问的那一件，照第一回算数的回答 ----------

CLEAR = {"改吧": NEW, "照邮件改": NEW, "以邮件为准": NEW, "用新的": NEW, "就按你说的": NEW, "改过来": NEW, "对": NEW, "要": NEW,
         "留原来的": FROZEN, "别照邮件改": FROZEN, "不用改": FROZEN, "邮件说错了": FROZEN, "都对": BOTH, "两边都留": BOTH,
         NEW_SIDE: NEW, OLD_SIDE: FROZEN}
KINDS = ("主人", "同事", "主人引同事", "主人引问话", "Bot")


def after_asking(item: str, code: str, events: list[tuple[str, str]], asked_line: str) -> tuple[Line, ...]:
    """问完以后的几条消息，一分钟一条（同事贴编号、主人引它回的占两分钟）。"""
    lines, minute = [], ASKED_AT + 1
    for kind, said in events:
        text = spelled(item, said)
        if kind == "主人":
            lines.append(Line(minute, OWNER, text))
        elif kind == "同事":
            lines.append(Line(minute, COLLEAGUE, text))
        elif kind == "主人引问话":
            lines.append(Line(minute, OWNER, text, quote=f"{clock(ASKED_AT)} {BOT}] {asked_line}"))
        elif kind == "主人引同事":
            pasted = f"Bot 问的是这一条（待确认 {code}）。"
            lines.append(Line(minute, COLLEAGUE, pasted))
            minute += 1
            lines.append(Line(minute, OWNER, text, quote=f"{clock(minute - 1)} {COLLEAGUE}] {pasted}"))
        else:
            lines.append(Line(minute, BOT, "好的，记下了。"))
        minute += 1
    return tuple(lines)


def expected(events: list[tuple[str, str]], two_codes: bool) -> str | None:
    """照开发说明算：第一回算数的回答定成什么；一条都不算的是 None。"""
    if two_codes:
        return None  # 一句问话里几个不一样的编号：看不出问的是哪一条，不认
    owner_before = False  # 问完以后主人已经说过话了：后面没引东西的消息不算回答
    for kind, said in events:
        if kind == "主人引问话" or kind == "主人" and not owner_before:
            return CLEAR[said]
        if kind in ("主人", "主人引同事"):
            owner_before = True
    return None


@tier(ci=30)
@given(item=st.sampled_from(ITEMS), two_codes=st.booleans(),
       events=st.lists(st.tuples(st.sampled_from(KINDS), st.sampled_from(sorted(CLEAR))), min_size=1, max_size=4))
@example(item="关系", two_codes=False, events=[("主人引同事", "改吧"), ("主人", "改吧")])  # 871bb27 9：引同事贴的编号不算
@example(item="事实", two_codes=False, events=[("同事", "改吧"), ("主人", OLD_SIDE)])
@example(item="关系", two_codes=False, events=[("主人", "留原来的"), ("主人引问话", "改吧")])
@example(item="关系", two_codes=True, events=[("主人", "改吧")])
def test_one_answer_settles_only_the_item_it_was_asked_about(waiting: tuple[Path, dict[str, str]], item: str, two_codes: bool,
                                                             events: list[tuple[str, str]]) -> None:
    world, codes = waiting
    other = next(one for one in ITEMS if one != item)
    asked_line = asking(codes[item], codes[other]) if two_codes else asking(codes[item])
    decided, ran = answered(world, (Line(ASKED_AT, BOT, asked_line), *after_asking(item, codes[item], events, asked_line)))
    want = expected(events, two_codes)
    event(f"{'两个编号' if two_codes else '一个编号'}：{want or '不定'}")
    assert decided[codes[item]][0] == want, f"问的是{item}，该定成 {want}，定成了 {decided[codes[item]]}；问完以后：{events}\n{ran}"
    if want is not None:
        assert decided[codes[item]][1] == "owner", decided
    assert decided[codes[other]] == (None, None), f"问的是{item}，没问的{other}被定了：{decided[codes[other]]}；问完以后：{events}\n{ran}"
