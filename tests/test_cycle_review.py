"""一轮（javmem cycle）只读审阅以后补的（D248）：停下的原因分清楚、拒收的包、崩了的段、每天的封顶照记账的时刻算、
标签带上库、状态文件被人读着时照样换得上。编的包、假的“跑命令的”。"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_cycle import NOW, Stages, make_args, ok_extract, ok_write, run, status
from test_write import day_packet

from javmem.application.operations.cycle import day_used, new_tag
from javmem.application.operations.schedule.runlog import write_json_beside
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.usage import TokenLedger


def summary(stopped: object = None, missing: int = 0, **failed_by: int) -> dict[str, object]:
    found = ok_extract()
    this = dict(found["this_run"])  # type: ignore[arg-type]
    this["failed"] = sum(failed_by.values())
    this["failed_by"] = failed_by
    return {**found, "missing": missing, "stopped": stopped, "this_run": this}


def waiting_write(without: int = 0) -> tuple[int, dict[str, object]]:
    found = ok_write()
    return (1 if without else 0), {**found, "this_run": {"windows_without_result": without, "packets_failed": 0}}


def row(tag: str, tokens: int, at: str) -> dict[str, object]:
    return {"at": at, "tag": tag, "purpose": "extract", "model": "m", "status": "ok", "input_tokens": tokens,
            "output_tokens": 0}


# ---------- 停下的原因 ----------


def test_service_stop_is_4_not_a_window_problem(world: World) -> None:
    stages = Stages(extract=(1, summary("transport: 连着 3 个窗口出错", missing=4, transport=4)), write=waiting_write(4))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 4
    assert any(line.startswith("！抽取停下了（transport: 连着 3 个窗口出错）") for line in said)
    assert not any("没抽成" in line for line in said)  # 不说成截断、拒答这一类


def test_unavailable_streak_is_4_too(world: World) -> None:
    stages = Stages(extract=(1, summary("unavailable: 连着 3 个窗口等不到 Flex 的资源", missing=3, unavailable=3)),
                    write=waiting_write(3))
    assert run(world.at(NOW).settings, stages)[0] == 4


def test_windows_cut_by_the_cap_are_backlog(world: World) -> None:
    stages = Stages(extract=(1, summary("budget", missing=3, budget=1)), write=waiting_write(3))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 0, said


def test_old_failures_are_left_to_the_patrol(world: World) -> None:
    stages = Stages(extract=(1, summary(None, missing=2, failed_before=1, unredacted=1)), write=waiting_write(2))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 0, said
    assert any("以前就没抽成" in line for line in said)


def test_one_transient_failure_is_retried_next_round(world: World) -> None:
    stages = Stages(extract=(1, summary(None, missing=1, transport=1)), write=waiting_write(1))
    assert run(world.at(NOW).settings, stages)[0] == 0


def test_real_window_failures_are_attention(world: World) -> None:
    stages = Stages(extract=(1, summary(None, missing=2, refusal=1, format_error=1)), write=waiting_write(2))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 1
    assert any("2 个窗口没抽成" in line and "refusal 1" in line for line in said)


def test_deadline_in_a_later_stage_is_normal(world: World) -> None:
    def slow(args: Sequence[str]) -> tuple[int, dict[str, object]]:
        time.sleep(0.2)  # 复核、判断 C 那几段到点了：L3 没有没开始的，抽取还是说有要看的
        return 1, summary(None)

    stages = Stages(extract=slow, write=waiting_write(1))
    code, said = run(world.at(NOW).settings, stages, max_minutes=0.002)
    assert code == 0, said
    assert status(world)["last"]["stopped"] == "deadline"  # type: ignore[index]


def test_stage_that_crashed_without_a_summary_is_5(world: World) -> None:
    stages = Stages(extract=1, write=waiting_write())
    assert run(world.at(NOW).settings, stages)[0] == 5
    assert stages.names() == ["intake", "extract"]
    stages = Stages(extract=(0, ok_extract()), write=1)
    assert run(world.at(NOW).settings, stages)[0] == 5


def test_full_sync_needed_is_a_reminder(world: World) -> None:
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write(status="full_needed")))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 1 and stages.names() == ["intake", "extract", "write"]  # 整张同步可能要几个小时：不在一轮里跑
    assert any("javmem graph sync" in line for line in said)


# ---------- 收件拒收 ----------


def test_rejected_packets_are_attention(world: World) -> None:
    world.drop("inbox/desk-bot", "这不是一个包\n", name="2031-03-03_2330_desk-bot.md")
    stages = Stages(intake=lambda args: main(list(args)), extract=(0, ok_extract()), write=(0, ok_write()))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 1
    assert any("收件拒收了 1 个" in line for line in said)


# ---------- 标签、每天的封顶 ----------


def test_tags_carry_the_library_and_every_round_shares_the_day_cap(world: World) -> None:
    assert new_tag("prod", NOW, set()) == "cycle-prod-20310304-063002"
    assert new_tag("prod", NOW, {"cycle-prod-20310304-063002"}) == "cycle-prod-20310304-063002-2"
    ledger = TokenLedger(world.data / "logs" / "token-ledger.csv")
    ledger.append(row("cycle-prod-20310303-235000", 400000, "2031-03-04T00:10:00+08:00"))  # 昨天开始的一轮，今天花的
    ledger.append(row("cycle-test-20310304-010000", 200000, "2031-03-04T01:20:00+08:00"))  # 测试库手动跑的一回
    ledger.append(row("cycle-prod-20310303-183000", 300000, "2031-03-03T18:40:00+08:00"))  # 昨天的
    ledger.append(row("cycle-prod-20310304-010000-c2", 90000, "2031-03-04T01:30:00+08:00"))  # 本机 Qwen 的
    used, _ = day_used(ledger, NOW)
    assert used == 600000
    stages = Stages(write=(0, ok_write()))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 0 and stages.names() == ["intake", "write"]
    assert any("今天的封顶到了" in line for line in said)


def test_backlog_streak_counts_per_library(world: World) -> None:
    behind = (1, summary("budget", missing=3, budget=1))
    world.drop("inbox/desk-bot", day_packet("2031-03-01", "我：编号三的木箱贴好标签了。"))
    world.intake()
    codes = []
    for index, library in enumerate(["prod", "test", "prod", "test", "prod", "test"]):
        moment = datetime(2031, 3, 4 + index // 2, 6 if index % 2 == 0 else 18, 30, tzinfo=SHANGHAI)
        codes.append(run(world.at(moment).settings, Stages(extract=behind, write=waiting_write(3)), library=library)[0])
    assert codes == [0, 0, 0, 0, 0, 0]  # 一个库连着 3 回，没到 4 回


# ---------- 状态文件被人读着 ----------


def test_status_file_is_replaced_even_while_someone_reads_it(tmp_path: Path) -> None:
    path = tmp_path / "status.json"
    write_json_beside(path, {"v": 1})
    handle = open(path, "rb")  # noqa: SIM115 - 另一个程序正读着（Windows 上这时候换不上去）
    timer = threading.Timer(0.6, handle.close)
    timer.start()
    try:
        write_json_beside(path, {"v": 2})
    finally:
        timer.cancel()
        handle.close()
    assert json.loads(path.read_text(encoding="utf-8")) == {"v": 2}
    assert not path.with_name(path.name + ".part").exists()


def test_status_lists_the_library(world: World) -> None:
    run(world.at(NOW).settings, Stages(extract=(0, ok_extract()), write=(0, ok_write())), library="test")
    recent = status(world)["recent"]
    assert recent[-1]["library"] == "test"  # type: ignore[index]
    assert os.path.basename(str(status(world)["last"]["tag"])).startswith("cycle-test-")  # type: ignore[index]
