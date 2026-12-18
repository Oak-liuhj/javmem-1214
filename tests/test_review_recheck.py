"""按时跑（D248）审阅修完、复查又提的几条：同一个窗口每回都网络出错、以前就 failed 的包每回又算一遍、换文件夹时原来的
任务已经没了、模型那边的错误种类叫 server_error、给了 --log-dir 看状态不要数据目录、本机模型说太长没判上的。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_cycle import NOW, Stages, ok_extract, ok_write, run
from test_cycle_review import summary, waiting_write
from test_schedule import USER, FakeScheduler, files, fixed, install, plan_text, write_plan  # noqa: F401

from javmem.application.operations import cycle
from javmem.application.operations.schedule.windows import OsTask
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import Settings

# ---------- 一轮 ----------


def test_window_failing_transiently_round_after_round_is_attention(world: World) -> None:
    codes = []
    for hour in (6, 18):
        moment = datetime(2031, 3, 4, hour, 30, tzinfo=SHANGHAI)
        stages = Stages(extract=(1, summary(None, missing=1, transport=1)), write=waiting_write(1))
        code, said = run(world.at(moment).settings, stages)
        codes.append(code)
    assert codes == [0, 1]  # 偶尔一回下一回接着调；连着两回都这样：同一个窗口每回白花一次钱
    assert any("连着 2 回" in line and "网络" in line for line in said)


def test_server_error_once_is_retried_like_transport(world: World) -> None:
    stages = Stages(extract=(1, summary(None, missing=1, server_error=1)), write=waiting_write(1))
    assert run(world.at(NOW).settings, stages)[0] == 0
    stages = Stages(extract=(1, summary("server_error: 连着 3 个窗口出错", missing=3, server_error=3)), write=waiting_write(3))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 4 and not any("没抽成" in line for line in said)


def test_packets_failed_before_the_round_are_not_reported_again(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    counts = iter([(2, 1), (2, 1)])  # 收件以后、收尾时：两回都是 1 个标着 failed（以前就标了的）
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(counts))
    write = {**ok_write(), "this_run": {"windows_without_result": 1, "packets_failed": 1}}  # 写账每回都把它再标一遍
    code, said = run(world.at(NOW).settings, Stages(extract=(1, summary(None, missing=1, failed_before=1)), write=(1, write)))
    assert code == 0, said
    counts = iter([(2, 0), (2, 1)])  # 这一回新标的
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(counts))
    code, said = run(world.at(NOW).settings, Stages(extract=(1, summary(None, missing=1, refusal=1)), write=(1, write)))
    assert code == 1 and any("1 个包新标成了 failed" in line for line in said)


def test_local_model_too_long_rejections_are_attention(world: World) -> None:
    found = {**ok_extract(), "judge": {"this_run": {"local": {"rejected": 2}}}}
    code, said = run(world.at(NOW).settings, Stages(extract=(1, found), write=(0, ok_write())))
    assert code == 1 and any("本机那一档有 2 条说太长、没判上" in line for line in said)


# ---------- 计划任务 ----------


class AnyFolder(FakeScheduler):
    """哪个文件夹都收的假任务计划程序（每个文件夹各一份）。"""

    def __init__(self) -> None:
        super().__init__()
        self.folders: dict[str, dict[str, OsTask]] = {}

    def list(self, folder: str) -> list[OsTask] | None:
        self.tasks = self.folders.setdefault(folder, {})
        return list(self.tasks.values())

    def create(self, folder: str, name: str, xml: str) -> None:
        self.tasks = self.folders.setdefault(folder, {})
        super().create(folder, name, xml)

    def delete(self, folder: str, name: str) -> None:
        self.tasks = self.folders.setdefault(folder, {})
        super().delete(folder, name)


def test_moving_folders_is_not_stuck_when_the_old_tasks_are_gone(world: World, tmp_path: Path, files: dict[str, Path],
                                                                 fixed: Path) -> None:
    fake = AnyFolder()
    assert install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")[0] == 0
    fake.folders["\\javmem\\"].clear()  # 原来的被人手删了
    moved = plan_text(files).replace("library: prod\n", "library: prod\nfolder: '\\javmem2\\'\n")
    assert install(world.settings, write_plan(tmp_path, moved), fake, "--yes")[0] == 2
    said: list[str] = []
    args = argparse.Namespace(schedule_command="remove", name=None, folder=None, log_dir=None, yes=True)
    assert schedule_cli.run(args, world.settings, out=said.append, scheduler=fake, platform="windows") == 0
    assert any("清掉了" in line for line in said)
    assert install(world.settings, write_plan(tmp_path, moved), fake, "--yes")[0] == 0
    assert sorted(fake.folders["\\javmem2\\"]) == ["backup", "graph-up", "patrol", "remind", "round", "versions"]


def test_status_with_log_dir_needs_no_data_dir(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeScheduler()
    install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    log_dir = world.data / "logs" / "schedule"
    monkeypatch.delenv("JAVMEM_DATA_DIR")
    bare = Settings.from_env()
    said: list[str] = []
    args = argparse.Namespace(schedule_command="status", json=True, folder=None, log_dir=str(log_dir))
    code = schedule_cli.run(args, bare, out=said.append, scheduler=fake, platform="windows")
    found = json.loads(said[0])
    assert code in (0, 1) and all(task["registered"] is True for task in found["tasks"])
    assert not any("没装上" in line for line in found["problems"])
