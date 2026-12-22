"""按时跑的一轮（javmem cycle，D248）。编的包、假模型、假向量；各段的退出码用假的“跑命令的”排好，不连网、不碰真的记账。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_write import day_packet

from javmem.application.operations import cycle
from javmem.application.operations.cycle import cycle_lock, day_used, new_tag, run_cycle
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.usage import TokenLedger

NOW = datetime(2031, 3, 4, 6, 30, 2, tzinfo=SHANGHAI)


def make_args(**changes: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "library": "prod", "budget": 300000, "day_budget": 600000, "max_minutes": 240.0, "before": None,
        "before_minutes": 30.0, "recheck": False, "summary": None, "fake": False,
    }
    values.update(changes)
    return argparse.Namespace(**values)


class Stages:
    """假的“跑命令的”：每一段照排好的退出码、摘要回，记下跑了什么。"""

    def __init__(self, **plan: object) -> None:
        self.plan = plan
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> int:
        args = list(args)
        self.calls.append(args)
        name = "graph" if args[0] == "graph" else args[0]
        step = self.plan.get(name, 0)
        if callable(step):
            step = step(args)
        code, summary = (step, None) if isinstance(step, int) else step  # type: ignore[misc]
        if summary is not None and "--summary" in args:
            Path(args[args.index("--summary") + 1]).write_text(json.dumps(summary), encoding="utf-8")
        return code

    def names(self) -> list[str]:
        return [call[0] if call[0] != "graph" else "graph " + call[1] for call in self.calls]

    def call(self, name: str) -> list[str]:
        return next(call for call in self.calls if call[0] == name)


def ok_extract(**this: object) -> dict[str, object]:
    return {"windows": 2, "done": 2, "missing": 0, "stopped": None, "problems": [],
            "this_run": {"done": 2, "cached": 0, "failed": 0, "not_started": 0, "private": 0, **this}}


def ok_write(**graph: object) -> dict[str, object]:
    return {"facts_without_vector": 0, "problems": [], "graph": {"status": "not_set_up", **graph},
            "this_run": {"windows_without_result": 0, "packets_failed": 0}}


@pytest.fixture
def at_now(world: World) -> Settings:
    return world.at(NOW).settings


def run(settings: Settings, stages: Stages, **changes: object) -> tuple[int, list[str]]:
    said: list[str] = []
    code = run_cycle(make_args(**changes), settings, out=said.append, runner=stages)
    return code, said


def status(world: World) -> dict[str, object]:
    return json.loads((world.data / "logs" / "cycle-status.json").read_text(encoding="utf-8"))


def ledger_row(tag: str, tokens: int) -> dict[str, object]:
    return {"at": "2031-03-04T05:00:00+08:00", "tag": tag, "purpose": "extract", "model": "m", "status": "ok",
            "input_tokens": tokens, "output_tokens": 0}


# ---------- 标签、今天用了多少 ----------


def test_day_used_counts_only_the_rounds_own_tags(tmp_path: Path) -> None:
    ledger = TokenLedger(tmp_path / "ledger.csv")
    for tag, tokens in (("cycle-prod-20310304-063002", 61), ("cycle-test-20310304-183000-2", 23),
                        ("cycle-prod-20310304-063002-b4", 7013), ("cycle-prod-20310304-063002-c2", 9021),
                        ("cycle-prod-20310304-063002-vectors", 47), ("other-20310304-063002", 89), ("cycle", 71)):
        ledger.append(ledger_row(tag, tokens))
    ledger.append({**ledger_row("cycle-prod-20310303-183000", 8137), "at": "2031-03-03T18:40:00+08:00"})
    used, tags = day_used(ledger, NOW)
    assert used == 84  # 本机 Qwen 带后缀的、向量的、昨天花的、别的标签都不算
    assert tags == {"cycle-prod-20310304-063002", "cycle-test-20310304-183000-2", "cycle-prod-20310303-183000"}
    assert new_tag("prod", NOW, tags) == "cycle-prod-20310304-063002-2"
    assert new_tag("test", NOW, tags) == "cycle-test-20310304-063002"


def test_round_budget_is_the_smaller_of_round_and_day_left(world: World, at_now: Settings) -> None:
    TokenLedger(world.data / "logs" / "token-ledger.csv").append(ledger_row("cycle-prod-20310304-010000", 412345))
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    code, _ = run(at_now, stages)
    assert code == 0
    extract = stages.call("extract")
    assert extract[extract.index("--budget") + 1] == "187655"  # 每天 60 万、今天已经用了 412345
    assert extract[extract.index("--tag") + 1] == "cycle-prod-20310304-063002"
    write = stages.call("write")
    assert write[write.index("--tag") + 1] == "cycle-prod-20310304-063002-vectors"
    assert stages.names() == ["intake", "extract", "write"]


def test_day_budget_used_up_skips_extract_but_writes(world: World, at_now: Settings) -> None:
    TokenLedger(world.data / "logs" / "token-ledger.csv").append(ledger_row("cycle-prod-20310304-010000", 600000))
    stages = Stages(write=(0, ok_write()))
    code, said = run(at_now, stages)
    assert code == 0
    assert stages.names() == ["intake", "write"]
    assert any("今天的封顶到了" in line for line in said)
    assert status(world)["last"]["stopped"] == "day_budget"  # type: ignore[index]


# ---------- 各段的退出码 ----------


@pytest.mark.parametrize("code", [2, 3, 5])
def test_intake_stop_codes_stop_the_round(at_now: Settings, code: int) -> None:
    stages = Stages(intake=code)
    assert run(at_now, stages)[0] == code
    assert stages.names() == ["intake"]


def test_intake_rejects_are_attention_but_go_on(at_now: Settings) -> None:
    stages = Stages(intake=1, extract=(0, ok_extract()), write=(0, ok_write()))
    code, said = run(at_now, stages)
    assert code == 1
    assert stages.names() == ["intake", "extract", "write"]
    assert any(line.startswith("要看：收件有出错的文件") for line in said)


@pytest.mark.parametrize("code", [2, 3, 5])
def test_extract_stop_codes_stop_before_write(at_now: Settings, code: int) -> None:
    stages = Stages(extract=code)
    assert run(at_now, stages)[0] == code
    assert stages.names() == ["intake", "extract"]


def test_unreachable_model_still_writes_and_reports_4(at_now: Settings) -> None:
    stages = Stages(extract=(4, {**ok_extract(), "stopped": "auth: 密钥不对"}), write=(1, {
        **ok_write(), "this_run": {"windows_without_result": 3, "packets_failed": 0}}))
    code, said = run(at_now, stages)
    assert code == 4
    assert stages.names() == ["intake", "extract", "write"]
    assert any(line.startswith("！抽取停下了") for line in said)


def test_budget_stop_is_normal_backlog(world: World, at_now: Settings) -> None:
    summary = {**ok_extract(), "missing": 5, "stopped": "budget", "this_run": {"done": 3, "failed": 0, "not_started": 5}}
    stages = Stages(extract=(1, summary), write=(1, {**ok_write(), "this_run": {"windows_without_result": 5}}))
    code, said = run(at_now, stages)
    assert code == 0
    last = status(world)["last"]
    assert last["stopped"] == "budget" and last["backlog"]["windows"] == 5  # type: ignore[index]
    assert any("这一回的封顶到了" in line for line in said)


def test_four_rounds_in_a_row_behind_is_attention(world: World) -> None:
    summary = {**ok_extract(), "missing": 5, "stopped": "budget", "this_run": {"done": 3, "failed": 0, "not_started": 5}}
    write = (1, {**ok_write(), "this_run": {"windows_without_result": 5}})
    world.drop("inbox/desk-bot", day_packet("2031-03-01", "我：蓝色试管第四排清点完毕。"))
    world.intake()  # 排着一个包：backlog 里有
    codes = []
    for hour in (6, 18, 6, 18):
        day = 4 if len(codes) < 2 else 5
        settings = world.at(datetime(2031, 3, day, hour, 30, tzinfo=SHANGHAI)).settings
        codes.append(run(settings, Stages(intake=0, extract=(1, summary), write=write))[0])
    assert codes == [0, 0, 0, 1]
    assert status(world)["last"]["backlog"]["rounds_in_a_row"] == 4  # type: ignore[index]
    # 有一回抽完了，就从头数
    settings = world.at(datetime(2031, 3, 6, 6, 30, tzinfo=SHANGHAI)).settings
    assert run(settings, Stages(extract=(0, ok_extract()), write=(0, ok_write())))[0] == 0


def test_failed_windows_are_attention(at_now: Settings) -> None:
    summary = {**ok_extract(), "missing": 1,
               "this_run": {"done": 1, "failed": 1, "not_started": 0, "failed_by": {"refusal": 1}}}
    stages = Stages(extract=(1, summary), write=(1, {**ok_write(), "this_run": {"windows_without_result": 1}}))
    code, said = run(at_now, stages)
    assert code == 1
    assert any("没抽成" in line for line in said)
    assert sum("要看：" in line for line in said) == 1  # 写账那一段说的是同一件事，不再另报


def test_deadline_passed_skips_extract(at_now: Settings) -> None:
    def slow_intake(args: Sequence[str]) -> int:
        threading.Event().wait(0.2)  # 收件用掉了这一轮全部的时间
        return 0

    stages = Stages(intake=slow_intake, write=(0, ok_write()))
    code, said = run(at_now, stages, max_minutes=0.001)
    assert code == 0
    assert stages.names() == ["intake", "write"]
    assert any("这一轮的时间到了" in line for line in said)


def test_graph_problems(at_now: Settings) -> None:
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write(status="unavailable", message="连不上")))
    code, said = run(at_now, stages)
    assert code == 1
    assert any("主图没同步上（unavailable" in line for line in said)
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write(status="full_needed")), graph=0)
    assert run(at_now, stages)[0] == 1  # 要整张同步：提醒，不在一轮里跑
    assert stages.names()[-1] == "write"
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write(status="busy")))
    assert run(at_now, stages)[0] == 0


def test_missing_vectors_and_failed_packets(at_now: Settings) -> None:
    write = {**ok_write(), "facts_without_vector": 2, "this_run": {"windows_without_result": 0, "packets_failed": 1}}
    code, said = run(at_now, Stages(extract=(0, ok_extract()), write=(1, write)))
    assert code == 1
    assert any("2 条事实没有向量" in line for line in said)
    # 写账每回都把以前就 failed 的包再标一遍：新标的照这一轮前后的数比（test_review_recheck 测）
    assert not any("标成了 failed" in line for line in said)


def test_stage_crash_codes_count_as_runtime(at_now: Settings) -> None:
    assert run(at_now, Stages(extract=-1))[0] == 5


# ---------- 锁、前面的程序、设置 ----------


def test_second_round_waits_out(world: World, at_now: Settings) -> None:
    with cycle_lock(world.data):
        stages = Stages()
        code, said = run(at_now, stages)
    assert code == 3 and stages.calls == []
    assert any("上一轮还没跑完" in line for line in said)


def test_backup_copes_with_a_round_holding_its_lock(world: World, tmp_path: Path) -> None:
    """一轮正跑着（拿着 .cycle.lock）的时候备份照样做得完：锁的是远处的一个字节，读这个空文件不受影响
    （Windows 上锁住第 0 个字节，别的进程、别的句柄连读这个空文件都不行）。"""
    from javmem.interfaces.commands.cli import main

    world.drop("inbox/desk-bot", day_packet("2031-03-05", "我：编号七的样品架擦干净了。"))
    world.intake()
    with cycle_lock(world.data):
        assert (world.data / ".cycle.lock").read_bytes() == b""
        assert main(["backup", "--to", str(tmp_path / "staging")]) == 0


def test_lock_works_across_processes(world: World, tmp_path: Path) -> None:
    script = tmp_path / "hold.py"
    ready = tmp_path / "ready"
    script.write_text(
        "import sys, time, pathlib\nfrom javmem.application.operations.cycle import cycle_lock\n"
        "with cycle_lock(pathlib.Path(sys.argv[1])):\n    pathlib.Path(sys.argv[2]).write_text('x')\n    time.sleep(30)\n",
        encoding="utf-8")
    holder = subprocess.Popen([sys.executable, str(script), str(world.data), str(ready)])
    try:
        for _ in range(200):
            if ready.exists():
                break
            threading.Event().wait(0.05)
        assert ready.exists()
        assert run(world.at(NOW).settings, Stages())[0] == 3
    finally:
        holder.kill()
        holder.wait()
    # 进程停了，系统放开它的锁要一小会儿（微软的说明里这样写）：等它放开
    for _ in range(100):
        code = run(world.at(NOW).settings, Stages(extract=(0, ok_extract()), write=(0, ok_write())))[0]
        if code != 3:
            break
        threading.Event().wait(0.1)
    assert code == 0


def test_before_program_gets_data_dir_and_no_javmem_env(world: World, at_now: Settings, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_LLM_API_KEY", "made-up-key-for-test")
    seen = tmp_path / "seen.json"
    helper = tmp_path / "feed.py"
    helper.write_text(
        "import json, os, sys\n"
        f"open({str(seen)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'javmem': sorted(k for k in os.environ if k.startswith('JAVMEM_')), 'cwd': os.getcwd()}}))\n",
        encoding="utf-8")
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    assert run(at_now, stages, before=str(helper))[0] == 0
    found = json.loads(seen.read_text(encoding="utf-8"))
    assert found["argv"] == [str(world.data)]
    assert found["javmem"] == []
    assert not Path(found["cwd"]).exists()  # 用完就删的临时目录
    assert stages.names() == ["intake", "extract", "write"]


def test_before_program_failure_or_timeout_is_attention(at_now: Settings, tmp_path: Path) -> None:
    failing = tmp_path / "fail.py"
    failing.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    code, said = run(at_now, stages, before=str(failing))
    assert code == 1 and stages.names() == ["intake", "extract", "write"]
    assert any("前面的程序退出码 3" in line for line in said)
    slow = tmp_path / "slow.py"
    slow.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    code, said = run(at_now, Stages(extract=(0, ok_extract()), write=(0, ok_write())), before=str(slow),
                     before_minutes=0.02)
    assert code == 1
    assert any("到点停掉了" in line for line in said)


@pytest.mark.parametrize("changes", [{"budget": 0}, {"day_budget": -1}, {"max_minutes": 0.0},
                                     {"before": "Q:/没有这个/feed.py"}])
def test_bad_arguments_change_nothing(world: World, at_now: Settings, changes: dict[str, object]) -> None:
    stages = Stages()
    with pytest.raises(ConfigError):
        run_cycle(make_args(**changes), at_now, out=lambda _: None, runner=stages)
    assert stages.calls == []
    assert not (world.data / ".cycle.lock").exists()


def one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """提示词是一次只抽一个包的那种（extract.PRE_R_PROMPTS）。真有的两版（l3-v22、v23）在额外那一份里（D314 ③）：拿 l3-v20 顶上，
    只测一轮的循环，不靠那一半。"""
    from javmem.application.extraction import extract

    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v20")
    monkeypatch.setattr(extract, "PRE_R_PROMPTS", frozenset({"l3-v20"}))


def test_one_packet_at_a_time_prompt_loops(at_now: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    one_at_a_time(monkeypatch)
    left = iter([(3, 0), (2, 0), (1, 0), (0, 0), (0, 0)])
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(left, (0, 0)))
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    assert run(at_now, stages)[0] == 0
    assert stages.names() == ["intake"] + ["extract", "write"] * 3


def test_one_packet_loop_stops_when_nothing_moves(at_now: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    one_at_a_time(monkeypatch)
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: (2, 0))
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    assert run(at_now, stages)[0] == 0
    assert stages.names() == ["intake", "extract", "write"]


# ---------- 走一整圈（子进程跑真的命令：假模型、假向量） ----------


def test_whole_round_with_fake_model(world: World, tmp_path: Path) -> None:
    world.drop("inbox/desk-bot", day_packet("2031-03-02", "我：模拟仓库的灯泡换成了绿色。", "desk-bot：记下了。"))
    world.drop("inbox/desk-bot", day_packet("2031-03-03", "我：蓝色试管第四排清点完毕。"))
    summary = tmp_path / "round.json"
    env = {**os.environ, "JAVMEM_GRAPH_SYNC": "off"}
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "javmem", "cycle", "--library", "prod", "--budget", "300000", "--fake",
         "--summary", str(summary)], env=env, capture_output=True, encoding="utf-8", errors="replace", check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(summary.read_text(encoding="utf-8"))
    assert found["received"] == 2
    assert [stage["stage"] for stage in found["stages"]] == ["intake", "extract", "write"]
    assert all(stage["exit"] == 0 for stage in found["stages"])
    assert found["backlog"]["packets"] == 0
    assert found["graph"]["status"] == "not_set_up"  # 这本账没接图：写账不去连
    assert "一轮完了：退出码 0；收进来 2 个包" in done.stdout
    # 再跑一回：没有新的，存过的不再调
    again = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "javmem", "cycle", "--library", "prod", "--budget", "300000", "--fake",
         "--summary", str(summary)], env=env, capture_output=True, encoding="utf-8", errors="replace", check=False)
    assert again.returncode == 0, again.stdout + again.stderr
    found = json.loads(summary.read_text(encoding="utf-8"))
    assert found["received"] == 0
    recent = status(world)["recent"]
    assert len(recent) == 2 and all(one["exit"] == 0 for one in recent)  # type: ignore[union-attr, index]


# ---------- 照最坏估的单列（D284，H3.2） ----------


def test_worst_case_estimates_are_listed_apart(world: World, at_now: Settings) -> None:
    """D284：发出去没拿到回复、接口没给用量的，记账照最坏估（结果是 …_estimated）。一轮的摘要、状态文件都单列这一块，
    封顶照旧连它一起算（used 里照样有）；别的标签（本机的、向量的）不算进来。"""
    ledger = TokenLedger(world.data / "logs" / "token-ledger.csv")
    tag = "cycle-prod-20310304-063002"

    def extract(args: Sequence[str]) -> tuple[int, dict[str, object]]:
        ledger.append(ledger_row(tag, 700))
        ledger.append({**ledger_row(tag, 300), "status": "transport_estimated", "output_tokens": 8000})
        ledger.append({**ledger_row(tag, 50), "status": "ok_estimated"})
        ledger.append({**ledger_row(f"{tag}-b4", 900), "status": "transport_estimated"})
        return 0, ok_extract()

    summary = world.data.parent / "round-summary.json"
    code, said = run(at_now, Stages(extract=extract, write=(0, ok_write())), summary=str(summary))
    assert code == 0
    last = status(world)["last"]
    assert last["budget"]["used"] == 9050 and last["budget"]["estimated"] == 8350  # type: ignore[index]
    assert status(world)["recent"][-1]["estimated"] == 8350  # type: ignore[index]
    assert json.loads(summary.read_text(encoding="utf-8"))["budget"]["estimated"] == 8350
    assert "这一回用了 9050 token（其中照最坏估的 8350）" in said[-1]


def test_a_round_without_estimates_says_zero_and_the_last_line_stays(world: World, at_now: Settings) -> None:
    """没有照最坏估的：单列的数写 0，最后那一行和以前一字不差。"""
    ledger = TokenLedger(world.data / "logs" / "token-ledger.csv")

    def extract(args: Sequence[str]) -> tuple[int, dict[str, object]]:
        ledger.append(ledger_row("cycle-prod-20310304-063002", 700))
        return 0, ok_extract()

    code, said = run(at_now, Stages(extract=extract, write=(0, ok_write())))
    assert code == 0
    assert status(world)["last"]["budget"]["estimated"] == 0  # type: ignore[index]
    assert status(world)["recent"][-1]["estimated"] == 0  # type: ignore[index]
    assert "这一回用了 700 token，" in said[-1] and "照最坏估的" not in said[-1]
