"""打包程序在话前面加的标签要单独一行（D486 复审，12-20）：omb_pack 的“[定时任务：名字]”、obsidian_pack 的“【从 Obsidian 写回 · 关于〈页名〉】”。

javmem 照行分句，比撤回过的话只去行首的转发、外部、语音记号和句首的重点表情（raw/said.py）。标签跟正文在一行，标签就算进了
句子：主人点名撤回过的话被定时任务原样再说一遍、或者主人从 Obsidian 写回的一句被撤回以后 Bot 又说，都认不出来，撤回的事
又回来了（复审的反例：同一行的写法 4 条红）。标签单独一行，正文自成一句，跟撤回过的那句一样认得出。这里拿两行的写法核：
正文那一句标成撤回过的话，撤回的事不回来；标签那一句不标。
"""
from __future__ import annotations

import pytest
from helpers import World
from test_repeats import clock  # noqa: F401
from test_soft_answer_holds import live
from test_withdrawn_facts import marked, run

from javmem.application.governance.withdraw import withdraw

LINE = "青柚那批瓷砖 12-09 到港。"
ROUTINE = "[定时任务：晨报]"
OBSIDIAN = "【从 Obsidian 写回 · 关于〈青柚〉】"


def two_lines(label: str, text: str) -> str:
    """包里的写法：标签一行，正文是续行（缩进两格，跟转换器写的一样）。"""
    return f"{label}\n  {text}"


@pytest.mark.parametrize("again", [two_lines(ROUTINE, LINE), two_lines(ROUTINE, f"🔴 {LINE}")], ids=["routine", "routine+emoji"])
def test_routine_repeat_of_a_named_withdrawn_line(world: World, clock, again: str) -> None:  # noqa: ANN001
    run(world, (1, f"desk-bot：{LINE}"))
    (sid,) = [row[0] for row in world.rows("SELECT sentence_id FROM raw_sentences WHERE text = ?", LINE)]
    clock("11-02T08:00")
    withdraw(world.settings, "prod", sentences=[sid])
    clock("11-08T08:00")
    run(world, (3, f"desk-bot：{again}"))
    assert marked(world, 3) == [False, True] and live(world) == set()


def test_bot_repeats_his_named_withdrawn_obsidian_note(world: World, clock) -> None:  # noqa: ANN001
    run(world, (1, f"我：{two_lines(OBSIDIAN, LINE)}"))
    (sid,) = [row[0] for row in world.rows("SELECT sentence_id FROM raw_sentences WHERE text = ?", LINE)]
    clock("11-02T08:00")
    withdraw(world.settings, "prod", sentences=[sid])
    clock("11-08T08:00")
    run(world, (3, f"desk-bot：{LINE}"))
    assert marked(world, 3) == [True] and live(world) == set()


def test_routine_repeat_after_whole_packet_withdrawal(world: World, clock) -> None:  # noqa: ANN001
    run(world, (1, f"desk-bot：{LINE}"))
    (pid,) = [row[0] for row in world.rows("SELECT packet_id FROM packets")]
    clock("11-02T08:00")
    withdraw(world.settings, "prod", packets=[pid])
    clock("11-08T08:00")
    run(world, (3, f"desk-bot：{two_lines(ROUTINE, LINE)}"))
    assert marked(world, 3) == [False, True] and live(world) == set()
