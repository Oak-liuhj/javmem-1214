"""m29 只读审阅以后修（D248 按时跑）：schedule 这一半的五条。一律用假的任务计划程序、假的子进程、假的钟；路径、账户、
单子、来源的指纹都是编的。

- 中等 2：数据目录换了地方（恢复、搬过去、拷一份）以后，install、remove 说的话和做的事：照提示做，最后只有一套；
- 中等 3：跑的命令退出 3（忙）以后隔一会儿再跑一回，一轮、备份撞上的两边都顾到；
- 中等 4：status 把让开了的那一回照实报（跑了、让开了、等了多久、试了几回）；
- 低 1：清旧日志只删自己写的两种名字，这一条的目录是链接、联接的一个都不删；
- 低 2：installed.json 记着的来源照格式核，不对的报设置错误。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_schedule import USER, FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401
from test_schedule import run_args as task_args

from javmem.application.operations.schedule import runlog
from javmem.application.operations.schedule.plan import EXAMPLE, parse_plan
from javmem.application.operations.schedule.status import describe, gather
from javmem.application.operations.schedule.windows import HAS_NOT_RUN, RUNNING, TASK_NS, OsTask, _duration, source_for
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import ConfigError, Settings

NS = {"t": TASK_NS}
OLD = time.time() - 200 * 86400
NOW = datetime(2031, 3, 4, 8, 45, tzinfo=SHANGHAI)
TWO = "\n  round: {at: '06:30', budget: 300000}\n  patrol: {at: '08:45'}\n"
THREE = "\n  round: {at: '06:30', budget: 300000}\n  remind: {at: '08:30'}\n  patrol: {at: '08:45'}\n"
ANOTHER = "javmem-schedule 0123456789ab"  # 另一个数据目录装的（编的指纹）


def _aged(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("x", encoding="utf-8")
        os.utime(folder / name, (OLD, OLD))


def _record(where: Path, /, **fields: object) -> Path:
    where.mkdir(parents=True, exist_ok=True)
    path = where / "installed.json"
    record = {"format": "javmem-schedule-installed/1", "folder": "\\javmem\\", **fields}
    path.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    return path


def _remove(settings: Settings, fake: object, *, yes: bool = True, log_dir: Path | None = None) -> tuple[int, list[str]]:
    args = argparse.Namespace(schedule_command="remove", name=None, folder=None,
                              log_dir=None if log_dir is None else str(log_dir), yes=yes)
    said: list[str] = []
    code = schedule_cli.run(args, settings, out=said.append, scheduler=fake, platform="windows")
    return code, said


def _foreign(name: str, arguments: str = "x") -> OsTask:
    return OsTask(name, True, "ready", ANOTHER, "", "pythonw.exe", arguments, None, HAS_NOT_RUN, None)


def _sources(fake: FakeScheduler) -> dict[str, str]:
    return {name: task.source for name, task in fake.tasks.items()}


# ---------- 低 1：清旧日志只删自己写的那两种名字 ----------


def test_low1_prune_deletes_only_the_two_names_it_writes(world: World, tmp_path: Path) -> None:
    folder = tmp_path / "sched" / "patrol"
    ours = ("2031-01-01.log", "2031-01-01-084500.json")
    others = ("versions-baseline.json", "notes.log", "made-up.json", "2031-13-45.log", "2031-1-1.log", "2031-01-01.json",
              "2031-01-01-0845.json", "2031-01-01-256199.json", "2031-01-01.log.bak", "a2031-01-01.log", "launcher.log")
    _aged(folder, *ours, *others)
    assert runlog.run_task(task_args(tmp_path), world.at(NOW).settings, out=lambda _: None, child=lambda argv, **_: 0) == 0
    left = {path.name for path in folder.iterdir()}
    assert not left & set(ours)
    assert set(others) <= left


def test_low1_wrong_log_dir_keeps_the_versions_baseline(world: World) -> None:
    """复现 2 甲：手动跑写错一个参数，--log-dir 写成数据目录、--name 写成 logs。"""
    logs = world.data / "logs"
    kept = ("versions-baseline.json", "cycle-status.json", "backup-status.json")
    _aged(logs, *kept)
    args = argparse.Namespace(name="logs", log_dir=str(world.data), keep_days=180, timeout_minutes=1.0, json_out=False,
                              command=["--", "version"])
    assert runlog.run_task(args, world.at(NOW).settings, out=lambda _: None, child=lambda argv, **_: 0) == 0
    assert set(kept) <= {path.name for path in logs.iterdir()}


@pytest.mark.parametrize("how", ["junction", "symlink"])
def test_low1_linked_task_dir_is_never_pruned(world: World, tmp_path: Path, how: str) -> None:
    """复现 2 乙：这一条的目录被做成联接（或者符号链接），指到别的程序也在用的日志目录。"""
    other = tmp_path / "other-app-logs"
    old_ones = {"2031-01-01.log", "2031-01-01-084500.json", "service.log", "settings.json"}
    _aged(other, *old_ones)
    sched = tmp_path / "sched"
    sched.mkdir()
    if how == "junction":
        if os.name != "nt":
            pytest.skip("联接只有 Windows 上有")
        import _winapi

        _winapi.CreateJunction(str(other), str(sched / "patrol"))
    else:
        try:
            os.symlink(other, sched / "patrol", target_is_directory=True)
        except OSError:
            pytest.skip("这个账户建不了符号链接")
    said: list[str] = []
    assert runlog.run_task(task_args(tmp_path), world.at(NOW).settings, out=said.append, child=lambda argv, **_: 0) == 0
    assert old_ones <= {path.name for path in other.iterdir()}
    assert any("链接" in line and "不清旧日志" in line for line in said)


# ---------- 低 2：installed.json 记着的来源照格式核 ----------

BAD_SOURCES = ["made-up vendor source", "javmem-schedule", "javmem-schedule 0123456789AB", "javmem-schedule 0123456789a",
               "javmem-schedule 0123456789abc", "javmem-schedule 0123456789ab x", " javmem-schedule 0123456789ab"]


def _embed(source: str) -> OsTask:
    return OsTask("javmem-embed", True, "running", source, "向量服务", "pythonw.exe", "host.py", None, 0, None)


def _three_commands(log_dir: Path | None) -> list[argparse.Namespace]:
    text = None if log_dir is None else str(log_dir)
    return [
        argparse.Namespace(schedule_command="remove", name=None, folder=None, log_dir=text, yes=True),
        argparse.Namespace(schedule_command="start", name="javmem-embed", folder=None, log_dir=text),
        argparse.Namespace(schedule_command="status", json=True, folder=None, log_dir=text),
    ]


@pytest.mark.parametrize("bad", BAD_SOURCES)
def test_low2_log_dir_with_a_bad_source_is_refused(world: World, tmp_path: Path, fixed: Path, bad: str) -> None:
    """复现 3：给了 --log-dir，那个目录下 installed.json 被手改过、拷错了，来源正好是向量服务那一条写的那一句。"""
    fake = FakeScheduler(_embed(bad))
    log_dir = tmp_path / "copied-logs"
    _record(log_dir, source=bad, tasks=[])
    for args in _three_commands(log_dir):
        with pytest.raises(ConfigError, match="来源"):
            schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows")
    assert fake.deleted == [] and fake.started == [] and "javmem-embed" in fake.tasks


def test_low2_log_dir_without_a_record_is_refused(world: World, tmp_path: Path, files: dict[str, Path],
                                                  fixed: Path) -> None:
    """--log-dir 指到的地方没有 installed.json，或者它没记来源：认不出是哪一份装的，一条不动（不退回这个数据目录的指纹）。"""
    fake = FakeScheduler(other_task())
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    nowhere = tmp_path / "somewhere-else"
    nowhere.mkdir()
    for args in _three_commands(nowhere)[:2]:  # remove、start
        args.name = None if args.schedule_command == "remove" else "round"
        with pytest.raises(ConfigError, match="认不出"):
            schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows")
    assert fake.deleted == [] and fake.started == [] and set(fake.tasks) == {"javmem-embed", "round", "patrol"}


def test_low2_bad_source_in_the_data_dirs_own_record_is_refused_too(world: World, tmp_path: Path, files: dict[str, Path],
                                                                   fixed: Path) -> None:
    fake = FakeScheduler(_embed("made-up vendor source"))
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO))
    assert install(world.settings, plan, fake, "--yes")[0] == 0
    path = world.settings.data_dir / "logs" / "schedule" / "installed.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["source"] = "made-up vendor source"
    path.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    for args in _three_commands(None):
        with pytest.raises(ConfigError, match="来源"):
            schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows")
    with pytest.raises(ConfigError, match="来源"):
        install(world.settings, plan, fake, "--yes")
    assert fake.deleted == [] and fake.started == [] and "javmem-embed" in fake.tasks


# ---------- 中等 4：status 把让开了的那一回照实报 ----------

MINE = "javmem-schedule 0a1b2c3d4e5f"  # 编的指纹


def _status_world(tmp_path: Path, run: dict[str, object], *, last_run: datetime, result: int,
                  retry: float = 0.0) -> tuple[Path, object]:
    log_dir = tmp_path / "sched"
    _record(log_dir, installed_at="2031-03-01T12:00:00+08:00", user=USER, source=MINE, tasks=[{
        "name": "round", "when": ["每天 06:30"], "triggers": [{"kind": "daily", "at": "06:30", "day": None, "delay_minutes": 0}],
        "command": ["cycle"], "timeout_minutes": 360, "busy_retry_minutes": retry, "execute": "pythonw.exe", "arguments": "a"}])
    (log_dir / "status.json").write_bytes(json.dumps({"format": runlog.STATUS_FORMAT, "tasks": {"round": run}}).encode("utf-8"))

    class Fake:
        def list(self, folder: str) -> list[OsTask]:
            return [OsTask("round", True, "ready", MINE, "", "pythonw.exe", "a", last_run, result, None)]

    return log_dir, Fake()


def test_m4_yield_to_the_same_task_is_on_time_and_not_a_launcher_failure(tmp_path: Path, fixed: Path) -> None:
    """复现 4：06:20 有人手动跑同一条（拿着这一条的锁），06:30 按时的那一回起来、让开（退出码 3）。"""
    run = {"started_at": "2031-03-05T06:20:00+08:00", "finished_at": "2031-03-05T07:10:00+08:00", "running": False,
           "exit": 0, "busy_at": "2031-03-05T06:30:01+08:00"}
    log_dir, fake = _status_world(tmp_path, run, last_run=datetime(2031, 3, 5, 6, 30, 1, tzinfo=SHANGHAI), result=3)
    found = gather(log_dir, scheduler=fake, folder=None, now=datetime(2031, 3, 5, 9, 0, tzinfo=SHANGHAI))  # type: ignore[arg-type]
    assert found["problems"] == []
    entry = found["tasks"][0]  # type: ignore[index]
    assert entry["on_time"] is True and entry["busy_at"] == "2031-03-05T06:30:01+08:00"
    text = "\n".join(describe(found))
    assert "让开了" in text and "同一条另有一个在跑" in text


def test_m4_gave_up_busy_says_how_many_tries_and_how_long(tmp_path: Path, fixed: Path) -> None:
    """一直忙、能再试的时间用完了还是 3：报“让开了，试了几回、等了多久”，不说启动脚本没起来。"""
    run = {"started_at": "2031-03-05T06:30:00+08:00", "finished_at": "2031-03-05T08:47:00+08:00", "running": False,
           "exit": 3, "tries": 9, "busy_tries": 9, "waited_seconds": 4000.0, "log": "r.log"}
    log_dir, fake = _status_world(tmp_path, run, last_run=datetime(2031, 3, 5, 6, 30, 0, tzinfo=SHANGHAI), result=3,
                                  retry=165)
    found = gather(log_dir, scheduler=fake, folder=None, now=datetime(2031, 3, 5, 9, 0, tzinfo=SHANGHAI))  # type: ignore[arg-type]
    problems = found["problems"]
    assert len(problems) == 1, problems  # type: ignore[arg-type]
    assert "让开了" in problems[0] and "试了 9 回" in problems[0] and "等了 67 分钟" in problems[0]  # type: ignore[index]
    assert "启动脚本没起来" not in problems[0]  # type: ignore[index]
    assert "试了 9 回" in "\n".join(describe(found))


def test_m4_tried_again_and_done_is_fine(tmp_path: Path, fixed: Path) -> None:
    run = {"started_at": "2031-03-05T06:30:00+08:00", "finished_at": "2031-03-05T08:00:00+08:00", "running": False,
           "exit": 0, "tries": 3, "busy_tries": 2, "waited_seconds": 180.0, "log": "r.log"}
    log_dir, fake = _status_world(tmp_path, run, last_run=datetime(2031, 3, 5, 6, 30, 0, tzinfo=SHANGHAI), result=0,
                                  retry=165)
    found = gather(log_dir, scheduler=fake, folder=None, now=datetime(2031, 3, 5, 9, 0, tzinfo=SHANGHAI))  # type: ignore[arg-type]
    assert found["problems"] == []
    assert found["tasks"][0]["tries"] == 3  # type: ignore[index]
    assert "试了 3 回" in "\n".join(describe(found))


# ---------- 中等 3：跑的命令退出 3（忙）以后隔一会儿再跑一回 ----------


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def busy_args(tmp_path: Path, retry: float, *command: str, name: str = "backup", timeout: float = 120.0
              ) -> argparse.Namespace:
    args = task_args(tmp_path, name, *(command or ("backup", "--to", "Q:\\staging")), timeout=timeout)
    args.busy_retry_minutes = retry
    return args


def _entry(tmp_path: Path, name: str = "backup") -> dict[str, object]:
    return json.loads((tmp_path / "sched" / "status.json").read_text(encoding="utf-8"))["tasks"][name]


def test_m3_busy_command_runs_again_after_a_while(world: World, tmp_path: Path) -> None:
    """真的钟、很短的再试时间（1.2 秒）：头一回忙，过一会儿再跑一回就成了。"""
    calls: list[float] = []

    def child(argv, *, env=None, cwd, timeout, stdout, stderr):  # noqa: ANN001, ANN202
        calls.append(timeout)
        return 3 if len(calls) == 1 else 0

    code = runlog.run_task(busy_args(tmp_path, 0.02), world.at(NOW).settings, out=lambda _: None, child=child)
    assert code == 0 and len(calls) == 2
    entry = _entry(tmp_path)
    assert entry["exit"] == 0 and entry["tries"] == 2 and entry["busy_tries"] == 1
    assert entry["recent"][-1]["tries"] == 2  # type: ignore[index]


def test_m3_tries_until_the_window_is_used_up(world: World, tmp_path: Path) -> None:
    clock = FakeClock()
    timeouts: list[float] = []

    def child(argv, *, env=None, cwd, timeout, stdout, stderr):  # noqa: ANN001, ANN202
        timeouts.append(timeout)
        clock.now += 300  # 备份自己先等 300 秒锁，拿不到才退出 3
        return 3

    said: list[str] = []
    code = runlog.run_task(busy_args(tmp_path, 30), world.at(NOW).settings, out=said.append, child=child,
                           sleep=clock.sleep, clock=clock)
    assert code == 3
    assert clock.slept == [60, 120, 240, 180]  # 一回比一回等得久；最后一回正好在开始以后 30 分钟起
    assert timeouts == [7200.0] * 5  # 每一回都有整个时限
    entry = _entry(tmp_path)
    assert entry["exit"] == 3 and entry["tries"] == 5 and entry["busy_tries"] == 5 and entry["waited_seconds"] == 600
    log = (tmp_path / "sched" / "backup" / "2031-03-04.log").read_text(encoding="utf-8")
    assert log.count("退出码 3") >= 5 and "第 5 回" in log and "等 60 秒再试" in log
    assert any("试了 5 回" in line for line in said)


@pytest.mark.parametrize("code", [0, 1, 2, 4, 5, None, runlog.NOT_STARTED])
def test_m3_only_busy_is_tried_again(world: World, tmp_path: Path, code: int | None) -> None:
    clock = FakeClock()
    calls: list[int] = []

    def child(argv, **_):  # noqa: ANN001, ANN202
        calls.append(1)
        return code

    runlog.run_task(busy_args(tmp_path, 30), world.at(NOW).settings, out=lambda _: None, child=child, sleep=clock.sleep,
                    clock=clock)
    assert len(calls) == 1 and clock.slept == []


def test_m3_without_a_window_busy_is_not_tried_again(world: World, tmp_path: Path) -> None:
    """命令行里没有 --busy-retry-minutes（以前装的、手动跑的）：和原来一样，忙就退出 3。"""
    calls: list[int] = []
    args = task_args(tmp_path, "round", "cycle")
    code = runlog.run_task(args, world.at(NOW).settings, out=lambda _: None, child=lambda argv, **_: calls.append(1) or 3)
    assert code == 3 and len(calls) == 1


def test_m3_plan_lets_round_wait_out_a_backup_and_backup_wait_out_a_round(files: dict[str, Path]) -> None:
    by = {task.name: task for task in parse_plan(plan_text(files)).tasks}
    round_, backup = by["round"], by["backup"]
    assert round_.busy_retry_minutes >= backup.timeout_minutes + 30  # 备份整个跑完，再加一回前面的程序（30 分钟）
    assert backup.busy_retry_minutes >= round_.timeout_minutes + round_.busy_retry_minutes  # 一整轮，连它自己再试的
    for name in ("remind", "patrol", "versions", "graph-up"):
        assert by[name].busy_retry_minutes == 0  # 这几条的命令不拿锁、不会退出 3
    shorter = plan_text(files).replace(f"push: '{files['push.py']}'}}", f"push: '{files['push.py']}', timeout_minutes: 30}}")
    by = {task.name: task for task in parse_plan(shorter).tasks}
    assert by["backup"].timeout_minutes == 30
    assert by["backup"].busy_retry_minutes >= by["round"].timeout_minutes + by["round"].busy_retry_minutes


def test_m3_backup_wait_default_is_the_same_as_backups_own() -> None:
    from javmem.application.operations.backup import DEFAULT_WAIT
    from javmem.application.operations.schedule import plan

    assert getattr(plan, "DEFAULT_BACKUP_WAIT_SECONDS", None) == DEFAULT_WAIT  # 单子照它算备份要等过一整轮的时间


def test_m3_example_defaults_let_backup_wait_out_a_round(files: dict[str, Path], tmp_path: Path) -> None:
    # 样子单子里没注释掉的那几个路径都换成临时的，两种系统上都是完整的路径（Linux 上 Q 盘那种不算完整）
    text = (EXAMPLE.replace("Q:\\javmem\\bin\\javmem-run.ps1", str(files["run.ps1"]))
            .replace("Q:\\javmem\\bin\\push.py", str(files["push.py"]))
            .replace("Q:\\javmem\\app\\deploy\\graph-neo4j\\compose.yaml", str(files["compose.yaml"]))
            .replace("Q:\\javmem\\backup-staging", str(tmp_path / "backup-staging")))
    live = [line.split("#", 1)[0] for line in text.splitlines()]
    assert not any("Q:\\" in line for line in live), "样子单子里还有没换掉的 Q 盘路径"
    by = {task.name: task for task in parse_plan(text).tasks}
    assert by["backup"].busy_retry_minutes >= by["round"].timeout_minutes + by["round"].busy_retry_minutes
    assert by["round"].busy_retry_minutes >= by["backup"].timeout_minutes


def test_m3_both_ways_with_the_plan_numbers(world: World, tmp_path: Path, files: dict[str, Path]) -> None:
    by = {task.name: task for task in parse_plan(plan_text(files)).tasks}
    round_, backup = by["round"], by["backup"]
    settings = world.at(NOW).settings
    # 备份先拿到锁（登录时一起补跑）：最坏是它整个时限都拿着；一轮每一回先跑 30 分钟前面的程序才去收件
    clock = FakeClock()
    held_until = backup.timeout_minutes * 60
    starts: list[float] = []

    def round_child(argv, **_):  # noqa: ANN001, ANN202
        starts.append(clock.now)
        clock.now += 30 * 60
        if clock.now < held_until:
            return 3
        clock.now += 60
        return 0

    args = busy_args(tmp_path, round_.busy_retry_minutes, "cycle", name="round", timeout=round_.timeout_minutes)
    assert runlog.run_task(args, settings, out=lambda _: None, child=round_child, sleep=clock.sleep, clock=clock) == 0
    assert len(starts) > 1 and starts[-1] <= round_.busy_retry_minutes * 60
    # 一轮先拿到锁：最坏是它连自己再试的一起跑满；备份每一回自己先等 300 秒锁
    clock = FakeClock()
    busy_until = (round_.timeout_minutes + round_.busy_retry_minutes) * 60

    def backup_child(argv, **_):  # noqa: ANN001, ANN202
        if clock.now + 300 < busy_until:
            clock.now += 300
            return 3
        clock.now = max(clock.now, busy_until) + 60
        return 0

    args = busy_args(tmp_path, backup.busy_retry_minutes, "backup", name="backup", timeout=backup.timeout_minutes)
    assert runlog.run_task(args, settings, out=lambda _: None, child=backup_child, sleep=clock.sleep, clock=clock) == 0


def test_m3_install_writes_the_longer_time_limits(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler()
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    assert code == 0, said
    by = {task.name: task for task in parse_plan(plan_text(files)).tasks}
    record = json.loads((world.settings.data_dir / "logs" / "schedule" / "installed.json").read_text(encoding="utf-8"))
    for one in record["tasks"]:
        task = by[one["name"]]
        assert one["busy_retry_minutes"] == task.busy_retry_minutes
        root = ET.fromstring(fake.xml[one["name"]].encode("utf-16"))
        limit = _duration(task.timeout_minutes + task.busy_retry_minutes + 30)
        assert root.findtext("t:Settings/t:ExecutionTimeLimit", None, NS) == limit
        if task.busy_retry_minutes:
            assert f"--busy-retry-minutes {task.busy_retry_minutes:g}" in one["arguments"]
        else:
            assert "--busy-retry-minutes" not in one["arguments"]
    assert any(line.startswith("- round") and "隔一会儿再试" in line for line in said)


def test_m3_still_retrying_is_not_called_stuck(tmp_path: Path, fixed: Path) -> None:
    """一直忙、还在隔一会儿再试的：过了这一条的时限加能再试的时间才算多半被强停了。"""
    run = {"started_at": "2031-03-05T06:30:00+08:00", "finished_at": None, "running": True, "tries": 6, "busy_tries": 5,
           "waited_seconds": 1500.0}
    log_dir, fake = _status_world(tmp_path, run, last_run=datetime(2031, 3, 5, 6, 30, 0, tzinfo=SHANGHAI), result=RUNNING,
                                  retry=165)
    start = datetime(2031, 3, 5, 6, 30, tzinfo=SHANGHAI)
    found = gather(log_dir, scheduler=fake, folder=None, now=start + timedelta(minutes=360 + 100))  # type: ignore[arg-type]
    assert not any("过了时限" in line for line in found["problems"])  # type: ignore[union-attr]
    later = gather(log_dir, scheduler=fake, folder=None, now=start + timedelta(minutes=360 + 165 + 61))  # type: ignore[arg-type]
    assert any("过了时限" in line for line in later["problems"])  # type: ignore[union-attr]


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


def test_m2_same_name_from_an_unknown_javmem_says_where_its_logs_are(world: World, tmp_path: Path,
                                                                    files: dict[str, Path], fixed: Path) -> None:
    arguments = ('-X utf8 -m javmem.interfaces.operations.quiet --log x -- powershell.exe -File Q:\\run.ps1 schedule run --name round '
                 '--log-dir "Q:\\old place\\data\\logs\\schedule" --keep-days 180 -- cycle')
    fake = FakeScheduler(_foreign("round", arguments))
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
    assert code == 2 and fake.created == [] and fake.deleted == []
    text = "\n".join(said)
    assert "另一个数据目录装的" in text and "Q:\\old place\\data\\logs\\schedule" in text
    assert "remove --log-dir" in text  # 那一份要是这个数据目录换地方以前装的：先到原来那里拿掉


def test_m2_same_place_under_another_fingerprint_is_still_ours(world: World, tmp_path: Path, files: dict[str, Path],
                                                               fixed: Path) -> None:
    """同一个目录换个写法（映射的盘符这类）算出来的指纹不一样：installed.json 记着的日志目录就是这里，照旧认。"""
    alias = "javmem-schedule 00000000abcd"
    log_dir = world.settings.data_dir / "logs" / "schedule"
    _record(log_dir, source=alias, log_dir=str(log_dir), tasks=[{"name": "round"}])
    fake = FakeScheduler(OsTask("round", True, "ready", alias, "", "pythonw.exe", "x", None, HAS_NOT_RUN, None))
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
    assert code == 0, said
    mine = source_for(world.settings.data_dir)
    assert _sources(fake) == {"round": mine, "patrol": mine}


def test_m2_same_place_status_and_start_still_see_the_tasks(world: World, tmp_path: Path, fixed: Path) -> None:
    alias = "javmem-schedule 00000000abcd"
    log_dir = world.settings.data_dir / "logs" / "schedule"
    _record(log_dir, source=alias, log_dir=str(log_dir), user=USER, tasks=[{"name": "round"}])
    fake = FakeScheduler(OsTask("round", True, "ready", alias, "", "pythonw.exe", "x", None, HAS_NOT_RUN, None))
    said: list[str] = []
    args = argparse.Namespace(schedule_command="status", json=True, folder=None, log_dir=None)
    schedule_cli.run(args, world.settings, out=said.append, scheduler=fake, platform="windows")
    found = json.loads(said[0])
    assert [task["registered"] for task in found["tasks"]] == [True], found
    args = argparse.Namespace(schedule_command="start", name="round", folder=None, log_dir=None)
    assert schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows") == 0
    assert fake.started == ["round"]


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
