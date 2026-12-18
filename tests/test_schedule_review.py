"""javmem schedule 只读审阅以后补的（D248）：别的数据目录装的不碰、名字不分大小写、换文件夹先拿掉、日志目录装的时候写死、
时限比一轮短的拒装、测试库不给登录时起主图、Windows 上启动脚本要 .ps1 或 .exe、crontab 里的 %、别的账户看状态。
一律用假的任务计划程序。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
from helpers import World
from test_schedule import USER, FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401

from javmem.application.operations.schedule.cron import crontab_lines
from javmem.application.operations.schedule.plan import parse_plan
from javmem.application.operations.schedule.status import gather
from javmem.application.operations.schedule.windows import HAS_NOT_RUN, OsTask, install_id
from javmem.infrastructure.operations import proc
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import ConfigError

ROUND_ONLY = "\n  round: {at: '06:30', budget: 300000}\n"


def foreign(name: str) -> OsTask:
    """另一个数据目录装的（也是 javmem 装的）。"""
    return OsTask(name, True, "ready", "javmem-schedule 0123456789ab", "", "pythonw.exe", "x", None, HAS_NOT_RUN, None)


def test_same_name_from_another_data_dir_is_refused(world: World, tmp_path: Path, files: dict[str, Path],
                                                    fixed: Path) -> None:
    fake = FakeScheduler(foreign("round"))
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    assert code == 2 and fake.created == []
    assert any("另一个数据目录装的" in line and "round" in line for line in said)


def test_another_data_dirs_tasks_are_never_stale(world: World, tmp_path: Path, files: dict[str, Path],
                                                 fixed: Path) -> None:
    fake = FakeScheduler(foreign("versions"))
    text = plan_text(files).replace("  versions: {weekly: monday, at: '03:30'}\n", "")
    code, said = install(world.settings, write_plan(tmp_path, text), fake, "--yes")
    assert code == 0, said
    assert "versions" not in fake.created and fake.deleted == [] and "versions" in fake.tasks
    args = argparse.Namespace(schedule_command="remove", name=None, folder=None, log_dir=None, yes=True)
    assert schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows") == 0
    assert list(fake.tasks) == ["versions"]  # 只拿掉了这个数据目录装的


def test_names_compare_without_case(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler(other_task("Patrol"))
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    assert code == 2 and fake.created == []
    assert any("Patrol" in line for line in said)


def test_moving_to_another_folder_needs_remove_first(world: World, tmp_path: Path, files: dict[str, Path],
                                                     fixed: Path) -> None:
    fake = FakeScheduler()
    assert install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")[0] == 0
    moved = plan_text(files).replace("library: prod\n", "library: prod\nfolder: '\\javmem2\\'\n")
    code, said = install(world.settings, write_plan(tmp_path, moved), fake, "--yes")
    assert code == 2 and any("javmem schedule remove --yes" in line for line in said)


def test_log_dir_is_baked_in_and_not_configurable(world: World, tmp_path: Path, files: dict[str, Path],
                                                  fixed: Path) -> None:
    with pytest.raises(ConfigError, match="不认识的名字：log_dir"):
        parse_plan(plan_text(files, extra=f"log_dir: '{tmp_path}'\n"))
    fake = FakeScheduler()
    assert install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")[0] == 0
    record = json.loads((world.data / "logs" / "schedule" / "installed.json").read_text(encoding="utf-8"))
    assert all(f"--log-dir {world.data / 'logs' / 'schedule'}" in one["arguments"]
               or f'--log-dir "{world.data / "logs" / "schedule"}"' in one["arguments"] for one in record["tasks"])
    assert record["source"] == f"javmem-schedule {install_id(world.data)}"


def test_round_time_limit_must_cover_the_round(files: dict[str, Path]) -> None:
    with pytest.raises(ConfigError, match="timeout_minutes"):
        parse_plan(plan_text(files, tasks="\n  round: {at: '06:30', budget: 300000, max_minutes: 240, timeout_minutes: 60}\n"))
    assert parse_plan(plan_text(files, tasks="\n  round: {at: '06:30', budget: 300000, timeout_minutes: 300}\n"))


def test_tag_prefix_is_gone(files: dict[str, Path]) -> None:
    with pytest.raises(ConfigError, match="不认识的名字：tag_prefix"):
        parse_plan(plan_text(files, tasks="\n  round: {at: '06:30', budget: 300000, tag_prefix: x}\n"))
    plan = parse_plan(plan_text(files, tasks=ROUND_ONLY))
    assert "--tag-prefix" not in plan.tasks[0].command


def test_graph_up_is_only_for_the_prod_graph(files: dict[str, Path]) -> None:
    text = plan_text(files).replace("library: prod\n", "library: test\n")
    with pytest.raises(ConfigError, match="graph-up"):
        parse_plan(text)


def test_windows_launcher_must_be_ps1_or_exe(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    script = tmp_path / "deploy" / "run.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    text = plan_text(files, tasks=ROUND_ONLY).replace(str(files["run.ps1"]), str(script))
    with pytest.raises(ConfigError, match=r"\.ps1"):
        install(world.settings, write_plan(tmp_path, text), FakeScheduler(), "--yes")
    assert install(world.settings, write_plan(tmp_path, text), None, platform="posix")[0] == 0


def test_crontab_escapes_percent(tmp_path: Path, files: dict[str, Path]) -> None:
    odd = tmp_path / "50%" / "run.sh"
    odd.parent.mkdir()
    odd.write_text("#!/bin/sh\n", encoding="utf-8")
    plan = parse_plan(plan_text(files, tasks=ROUND_ONLY).replace(str(files["run.ps1"]), str(odd)))
    lines = crontab_lines(plan, schedule_cli.plan_commands(plan, tmp_path / "logs"), tmp_path / "logs")
    line = next(one for one in lines if one.startswith("30 6 "))
    assert "50\\%" in line and "50%" not in line.replace("50\\%", "")


def test_status_from_another_account_reads_only_our_half(world: World, tmp_path: Path, files: dict[str, Path],
                                                         fixed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeScheduler()
    install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    monkeypatch.setattr("javmem.application.operations.schedule.windows.current_user", lambda: "TESTPC\\somebody-else")

    def refuse(folder: str) -> list[OsTask]:
        raise AssertionError("别的账户看不到这个账户的任务：不该去问")

    fake.list = refuse  # type: ignore[method-assign]
    found = gather(world.data / "logs" / "schedule", scheduler=fake, folder=None)  # type: ignore[arg-type]
    assert all(task["registered"] is None for task in found["tasks"])  # type: ignore[union-attr, index]
    assert USER in str(found["scheduler_note"])
    assert not any("没装上" in line for line in found["problems"])  # type: ignore[union-attr]


def test_not_started_is_not_a_real_exit_code() -> None:
    assert proc.NOT_STARTED < -255
