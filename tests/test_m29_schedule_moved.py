"""m29 只读审阅中等 2（D248 按时跑）：数据目录换了地方（恢复、搬过去、拷一份）以后，install、remove、start、status 说的话和做的事：
照提示做，最后只有一套。认搬过来的、拷来的在额外那一份（javmem.interfaces.operations.moved，D314 ③），这几条跟着它从
tests/test_m29_schedule.py 搬过来（同一个目录换个写法装的那几条留在那边：只装 src 也认得出）。一律用假的任务计划程序；路径、
账户、单子、来源的指纹都是编的。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

from helpers import World
from test_m29_schedule import ANOTHER, THREE, TWO, _foreign, _remove, _sources
from test_schedule import FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401

from javmem.application.operations.schedule.windows import source_for
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import Settings

# ---------- 中等 2：数据目录换了地方 ----------


def test_m2_copied_data_dir_leaves_the_original_tasks_and_says_remove_there_first(world: World, tmp_path: Path,
                                                                               files: dict[str, Path],
                                                                               fixed: Path) -> None:
    """复现 9：拷了一份（原来那个还在）。照提示先到原来那里拿掉，再在这里装：最后只有一套。"""
    fake = FakeScheduler(other_task(), _foreign("versions"))
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO))
    assert install(world.settings, plan, fake, "--yes")[0] == 0
    old_data = world.settings.data_dir
    old_log = old_data / "logs" / "schedule"
    old_source = source_for(old_data)
    new_data = tmp_path / "restored" / "data"
    shutil.copytree(old_data, new_data)
    copied = new_data / "logs" / "schedule" / "installed.json"
    record = json.loads(copied.read_text(encoding="utf-8"))
    record.pop("data_dir", None)  # 以前装的记录没有这一项：照日志目录推
    copied.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    new = replace(world.settings, data_dir=new_data)
    command = f"javmem schedule remove --log-dir {subprocess.list2cmdline([str(old_log)])} --yes"

    code, said = install(new, plan, fake, "--yes")
    assert code == 2
    assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER, "round": old_source, "patrol": old_source}
    text = "\n".join(said)
    assert str(old_data) in text and command in text, text
    assert "单子里写 folder" not in text

    code, said = _remove(new, fake)
    assert code == 2 and fake.deleted == []  # 拒绝动手的报 2（m30 主代理定的；原来是 1）
    assert any(command in line for line in said), said
    assert not any("清掉了" in line for line in said)
    left = json.loads(copied.read_text(encoding="utf-8"))
    assert [one["name"] for one in left["tasks"]] == ["round", "patrol"]

    code, said = _remove(new, fake, log_dir=old_log)  # 照提示：先拿掉原来那里的
    assert code == 0 and sorted(fake.deleted) == ["patrol", "round"]
    code, said = install(new, plan, fake, "--yes")  # 再在这里装
    assert code == 0, said
    mine = source_for(new_data)
    assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER, "round": mine, "patrol": mine}


def _moved(world: World, tmp_path: Path) -> tuple[Settings, Path, Path]:
    """搬过去：原来那个目录没了；原来那几条照旧按时跑，把原来的日志目录又建了出来（没有 installed.json）。"""
    old_data = world.settings.data_dir
    assert old_data is not None
    new_data = tmp_path / "moved" / "data"
    new_data.parent.mkdir()
    shutil.move(str(old_data), str(new_data))
    old_log = old_data / "logs" / "schedule"
    (old_log / "round").mkdir(parents=True)
    (old_log / "round" / "2031-03-04.log").write_text("x", encoding="utf-8")
    (old_log / "status.json").write_text("{}", encoding="utf-8")
    return replace(world.settings, data_dir=new_data), old_data, new_data


def test_m2_moved_data_dir_takes_over_its_own_tasks(world: World, tmp_path: Path, files: dict[str, Path],
                                                    fixed: Path) -> None:
    fake = FakeScheduler(other_task(), _foreign("versions"))
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=THREE)), fake, "--yes")[0] == 0
    new, old_data, new_data = _moved(world, tmp_path)
    code, said = install(new, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
    assert code == 0, said
    mine = source_for(new_data)
    assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER, "round": mine, "patrol": mine}
    assert fake.deleted == ["remind"]  # 原来那一份装的、单子里没有了的
    assert any(str(old_data) in line for line in said)


def test_m2_moved_data_dir_remove_takes_off_its_old_tasks(world: World, tmp_path: Path, files: dict[str, Path],
                                                          fixed: Path) -> None:
    fake = FakeScheduler(other_task(), _foreign("versions"))
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    new, _, new_data = _moved(world, tmp_path)
    code, said = _remove(new, fake)
    assert code == 0, said
    assert sorted(fake.deleted) == ["patrol", "round"] and set(fake.tasks) == {"javmem-embed", "versions"}
    record = json.loads((new_data / "logs" / "schedule" / "installed.json").read_text(encoding="utf-8"))
    assert record["tasks"] == []


def test_m2_moved_data_dir_start_says_install_first(world: World, tmp_path: Path, files: dict[str, Path],
                                                    fixed: Path) -> None:
    fake = FakeScheduler()
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    new, old_data, _ = _moved(world, tmp_path)
    said: list[str] = []
    args = argparse.Namespace(schedule_command="start", name="patrol", folder=None, log_dir=None)
    assert schedule_cli.run(args, new, out=said.append, scheduler=fake, platform="windows") == 2
    assert fake.started == [] and any(str(old_data) in line and "install" in line for line in said)


def test_m2_status_says_the_record_came_from_elsewhere(world: World, tmp_path: Path, files: dict[str, Path],
                                                       fixed: Path) -> None:
    fake = FakeScheduler()
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    old_data = world.settings.data_dir
    copied = replace(world.settings, data_dir=tmp_path / "copy" / "data")
    shutil.copytree(old_data, copied.data_dir)
    args = argparse.Namespace(schedule_command="status", json=True, folder=None, log_dir=None)
    said: list[str] = []
    assert schedule_cli.run(args, copied, out=said.append, scheduler=fake, platform="windows") == 1
    problems = json.loads(said[0])["problems"]
    assert any(str(old_data) in line and "remove --log-dir" in line for line in problems), problems
    new, _, _ = _moved(world, tmp_path)
    said = []
    assert schedule_cli.run(args, new, out=said.append, scheduler=fake, platform="windows") == 1
    problems = json.loads(said[0])["problems"]
    assert any(str(old_data) in line and "install" in line for line in problems), problems
