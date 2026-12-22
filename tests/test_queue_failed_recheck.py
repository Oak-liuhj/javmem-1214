"""模型复核要发的那一段太长（too_big）：包标成 failed。从 tests/test_queue_failed.py 原样挪出来（D314 ③ 减肥块 3），
monkeypatch 的路径跟着改成 javmem.application.extraction.recheck_run。"""

from __future__ import annotations

import pytest
from helpers import World
from test_queue_failed import NUMBERS, WRITE, failed_items, state
from test_write import day_packet, deliver

from javmem.interfaces.commands.cli import main

# ---------- 审阅（7c8ae0a）查出来的 ----------


def test_a_recheck_too_big_to_send_marks_the_packet_failed(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """审阅第 1 条：复核要发的那一段太大，再跑 extract --recheck 也发不出去，是重调也没用的，不是“还没复核”。
    真实里是快到 6 万字的窗口加上事实那一段；这里把上限压低，走的是同一条路。"""
    deliver(world, day_packet("2026-11-01", NUMBERS))
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    monkeypatch.setattr("javmem.application.extraction.recheck_run.MAX_RECHECK_CHARS", 10)
    assert main([*WRITE, "--recheck"]) == 1
    assert state(world) == ("failed", "recheck_too_big=1")
    message = failed_items(world)[0].message
    assert "复核：窗口太大 1 段" in message and "--retry-failed-recheck" not in message
