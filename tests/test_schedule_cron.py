"""Linux、macOS 打 crontab 那几行（javmem.application.operations.schedule.cron，在额外那一份里，D314 ③）：从 test_schedule、test_schedule_review、
test_m29_rest 搬过来的几条（只装 src 时 install 报 2，test_main_only 钉着）。一律用假的任务计划程序。"""

from __future__ import annotations

from pathlib import Path

from helpers import World
from test_m29_rest import TWO, _percent_dir
from test_schedule import files, fixed, install, plan_text, write_plan  # noqa: F401  files、fixed 是 fixture
from test_schedule_review import ROUND_ONLY

from javmem.application.operations.schedule.cron import BEGIN, END, crontab_lines, plan_commands
from javmem.application.operations.schedule.plan import parse_plan


def test_crontab_lines_quote_paths(files: dict[str, Path], tmp_path: Path) -> None:
    plan = parse_plan(plan_text(files))
    lines = crontab_lines(plan, plan_commands(plan, tmp_path / "log dir"), tmp_path / "log dir")
    patrol = next(line for line in lines if line.startswith("45 8 * * * "))
    assert "schedule run --name patrol" in patrol and "--json-out -- patrol --json" in patrol
    assert "'" in patrol.split(">>")[1]  # 带空格的日志目录加了引号


def test_posix_print(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), None, platform="posix")
    assert code == 0 and BEGIN in said and END in said
    assert any(line.startswith("30 6 * * * ") for line in said)
    assert any(line.startswith("30 3 * * 1 ") for line in said)
    assert any(line.startswith("@reboot sleep 60 && ") for line in said)
    assert install(world.settings, write_plan(tmp_path, plan_text(files)), None, "--yes", platform="posix")[0] == 2


def test_crontab_escapes_percent(tmp_path: Path, files: dict[str, Path]) -> None:
    odd = tmp_path / "50%" / "run.sh"
    odd.parent.mkdir()
    odd.write_text("#!/bin/sh\n", encoding="utf-8")
    plan = parse_plan(plan_text(files, tasks=ROUND_ONLY).replace(str(files["run.ps1"]), str(odd)))
    lines = crontab_lines(plan, plan_commands(plan, tmp_path / "logs"), tmp_path / "logs")
    line = next(one for one in lines if one.startswith("30 6 "))
    assert "50\\%" in line and "50%" not in line.replace("50\\%", "")


def test_a_posix_launcher_need_not_be_ps1_or_exe(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    """Windows 上启动脚本要 .ps1 或 .exe（test_schedule_review 那一条）；Linux、macOS 上 .sh 照打。"""
    script = tmp_path / "deploy" / "run.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    text = plan_text(files, tasks=ROUND_ONLY).replace(str(files["run.ps1"]), str(script))
    assert install(world.settings, write_plan(tmp_path, text), None, platform="posix")[0] == 0


def test_low4_crontab_keeps_escaping_percent_instead(world: World, tmp_path: Path, files: dict[str, Path]) -> None:
    """Linux、macOS 那边照旧转义 %（crontab 认得），不拒。"""
    launcher = _percent_dir(tmp_path, "bin%x") / "run.sh"
    launcher.write_bytes(b"#!/bin/sh\n")
    text = plan_text(files, tasks=TWO).replace(str(files["run.ps1"]), str(launcher))
    code, said = install(world.settings, write_plan(tmp_path, text), None, platform="posix")
    assert code == 0 and any("bin\\%x" in line for line in said)
