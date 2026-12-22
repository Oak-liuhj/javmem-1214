"""按时跑：javmem schedule（D248）。一律用假的任务计划程序（在内存里记着装了哪几条），不碰这台电脑真的计划任务；
真的那一层在 pytest 里一碰就报错（下面也测）。路径、账户、单子都是编的。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World

from javmem.application.operations.schedule import runlog
from javmem.application.operations.schedule.plan import EXAMPLE, parse_plan
from javmem.application.operations.schedule.status import gather
from javmem.application.operations.schedule.windows import (
    HAS_NOT_RUN,
    SOURCE,
    TASK_NS,
    Done,
    OsTask,
    SchedulerError,
    WindowsScheduler,
    action_for,
    next_start,
    real_powershell,
    task_xml,
)
from javmem.interfaces.commands import cli
from javmem.interfaces.operations import quiet
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.yamlio import load_yaml

NS = {"t": TASK_NS}
USER = "TESTPC\\someone"
# compose 是编的：照正式图那一份的样子写（javmem.application.operations.graph_up.read_prod_compose 认的：一个服务、这个容器名、照这个变量挂图目录），
# 读单子时 graph-up 那一条要核它（m29 审阅中等 1）
PROD_COMPOSE = """\
services:
  neo4j:
    container_name: javmem-graph-neo4j
    volumes:
      - ${JAVMEM_GRAPH_NEO4J_DATA:?made up}/data:/data
"""


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    found = {name: tmp_path / "deploy" / name for name in ("run.ps1", "feed.py", "push.py", "compose.yaml", "Docker.exe")}
    for path in found.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# 编的\n", encoding="utf-8")
    found["compose.yaml"].write_bytes(PROD_COMPOSE.encode("utf-8"))
    found["staging"] = tmp_path / "deploy" / "staging"
    return found


def plan_text(files: dict[str, Path], *, tasks: str | None = None, extra: str = "") -> str:
    body = tasks if tasks is not None else f"""
  round:
    at: ['06:30', '18:30']
    budget: 300000
    day_budget: 600000
    max_minutes: 240
    before: '{files["feed.py"]}'
  remind: {{at: '08:30'}}
  patrol: {{at: '08:45'}}
  backup: {{at: '02:30', to: '{files["staging"]}', push: '{files["push.py"]}'}}
  versions: {{weekly: monday, at: '03:30'}}
  graph-up:
    at: logon
    compose: '{files["compose.yaml"]}'
    docker_desktop: '{files["Docker.exe"]}'
    wait_minutes: 10
    delay_minutes: 1
"""
    return f"launcher: '{files['run.ps1']}'\nlibrary: prod\n{extra}tasks:{body}"


def write_plan(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "schedule.yaml"
    path.write_text(text, encoding="utf-8")
    return path


class FakeScheduler:
    """在内存里的任务计划程序：一个文件夹。"""

    def __init__(self, *others: OsTask, folder_exists: bool = True) -> None:
        self.tasks: dict[str, OsTask] = {task.name: task for task in others}
        self.folder_exists = folder_exists
        self.created: list[str] = []
        self.xml: dict[str, str] = {}
        self.deleted: list[str] = []
        self.started: list[str] = []
        self.validated: list[str] = []
        self.invalid: str | None = None
        self.fail: set[str] = set()

    def list(self, folder: str) -> list[OsTask] | None:
        assert folder == "\\javmem\\"
        return list(self.tasks.values()) if self.folder_exists else None

    def create(self, folder: str, name: str, xml: str) -> None:
        if name in self.fail:
            raise SchedulerError("拒绝访问。")
        root = ET.fromstring(xml.encode("utf-16"))
        exec_ = root.find("t:Actions/t:Exec", NS)
        assert exec_ is not None
        self.created.append(name)
        self.xml[name] = xml
        self.tasks[name] = OsTask(name, True, "ready", root.findtext("t:RegistrationInfo/t:Source", "", NS), "",
                                  exec_.findtext("t:Command", "", NS), exec_.findtext("t:Arguments", "", NS), None,
                                  HAS_NOT_RUN, None)

    def delete(self, folder: str, name: str) -> None:
        self.deleted.append(name)
        del self.tasks[name]

    def run_now(self, folder: str, name: str) -> None:
        self.started.append(name)

    def validate(self, xml: str) -> str | None:
        self.validated.append(xml)
        return self.invalid


def other_task(name: str = "javmem-embed") -> OsTask:
    return OsTask(name, True, "running", "", "向量服务", "pythonw.exe", "host.py", None, 0, None)


@pytest.fixture
def fixed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    pythonw = tmp_path / "venv" / "pythonw.exe"
    pythonw.parent.mkdir(parents=True)
    pythonw.write_text("", encoding="utf-8")
    monkeypatch.setattr(schedule_cli, "find_pythonw", lambda: pythonw)
    monkeypatch.setattr("javmem.application.operations.schedule.windows.current_user", lambda: USER)
    return pythonw


def install(settings: Settings, path: Path, scheduler: object, *flags: str, platform: str = "windows"
            ) -> tuple[int, list[str]]:
    args = argparse.Namespace(schedule_command="install", file=str(path), yes="--yes" in flags,
                              check="--check" in flags, xml_dir=None)
    said: list[str] = []
    code = schedule_cli.run(args, settings, out=said.append, scheduler=scheduler, platform=platform)
    return code, said


# ---------- 单子 ----------


def test_example_is_valid_yaml_with_every_task() -> None:
    found = load_yaml(EXAMPLE)
    assert set(found["tasks"]) == {"round", "remind", "patrol", "backup", "versions", "graph-up", "query-service"}
    assert found["tasks"]["round"]["budget"] == 300000
    assert found["folder"] == "\\javmem\\"


def test_plan_reads_every_task(tmp_path: Path, files: dict[str, Path]) -> None:
    plan = parse_plan(plan_text(files))
    assert [task.name for task in plan.tasks] == ["round", "remind", "patrol", "backup", "versions", "graph-up"]
    by = {task.name: task for task in plan.tasks}
    assert by["round"].command == ("cycle", "--library", "prod", "--budget", "300000", "--day-budget", "600000",
                                   "--max-minutes", "240", "--before", str(files["feed.py"]), "--before-minutes", "30")
    assert by["round"].when() == ["每天 06:30", "每天 18:30"]
    assert by["round"].timeout_minutes == 360
    assert by["remind"].command == ("review", "--library", "prod", "--remind")
    assert by["patrol"].json_out and by["patrol"].command == ("patrol", "--json")
    assert by["backup"].command == ("backup", "--to", str(files["staging"]), "--push", str(files["push.py"]))
    assert by["versions"].command == ("versions", "--check", "--only", "probes,served,models")
    assert by["versions"].when() == ["每周一 03:30"]
    assert by["graph-up"].command == ("graph", "up", "--library", "prod", "--compose", str(files["compose.yaml"]),
                                      "--wait", "600", "--docker-desktop", str(files["Docker.exe"]))
    assert by["graph-up"].when() == ["登录时（等 1 分钟）"]
    assert plan.folder == "\\javmem\\" and plan.keep_days == 180 and len(plan.digest) == 64


@pytest.mark.parametrize("tasks, extra, said", [
    ("\n  round: {at: '06:30'}\n", "", "budget 要写"),
    ("\n  remind: {at: 18:30}\n", "", "要加引号"),
    ("\n  remind: {at: '25:00'}\n", "", "HH:MM"),
    ("\n  remind: {at: '08:30', when: daily}\n", "", "不认识的名字"),
    ("\n  remind: {at: '08:30'}\n  wake: {at: '08:30'}\n", "", "不认识的任务"),
    ("\n  remind: {at: '08:30', api_key: x}\n", "", "不收密钥"),
    ("\n  round: {at: '06:30', budget: 300000, day_budget: 1000}\n", "", "比 budget 还小"),
    ("\n  round: {at: '06:30', budget: 300000, before: 'feed.py'}\n", "", "完整的路径"),
    ("\n  versions: {at: '03:30', weekly: someday}\n", "", "星期几"),
    ("\n  versions: {at: logon, weekly: monday}\n", "", "不能再写 weekly"),
    ("\n  graph-up: {at: '08:30', delay_minutes: 3}\n", "", "只给登录时跑的"),
    ("\n  graph-up: {at: logon, weekly: monday}\n", "", "不认识的名字"),
    (" {}\n", "", "至少一条"),
    ("\n  remind: {at: '08:30'}\n", "folder: 'javmem'\n", "folder 要写成"),
    ("\n  remind: {at: '08:30'}\n", "password: x\n", "不收密钥"),
])
def test_plan_mistakes_install_nothing(files: dict[str, Path], tasks: str, extra: str, said: str) -> None:
    with pytest.raises(ConfigError, match=said):
        parse_plan(plan_text(files, tasks=tasks, extra=extra))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_plan_file_with_or_without_bom(files: dict[str, Path], tmp_path: Path, encoding: str) -> None:
    from javmem.application.operations.schedule.plan import load_plan

    path = tmp_path / "schedule.yaml"
    path.write_bytes(plan_text(files).encode(encoding))
    assert [task.name for task in load_plan(path).tasks][:2] == ["round", "remind"]


def test_example_out_writes_utf8_and_never_overwrites(world: World, tmp_path: Path) -> None:
    target = tmp_path / "config" / "schedule.yaml"
    args = argparse.Namespace(schedule_command="example", out=str(target))
    assert schedule_cli.run(args, world.settings, out=lambda _: None) == 0
    assert target.read_bytes() == EXAMPLE.encode("utf-8")
    target.write_bytes(b"mine")
    assert schedule_cli.run(args, world.settings, out=lambda _: None) == 2
    assert target.read_bytes() == b"mine"


def test_launcher_must_exist(files: dict[str, Path], tmp_path: Path) -> None:
    text = plan_text(files).replace(str(files["run.ps1"]), str(tmp_path / "nowhere.ps1"))
    with pytest.raises(ConfigError, match="找不到"):
        parse_plan(text)


# ---------- XML、整行 ----------


def test_next_start_never_in_the_past() -> None:
    from javmem.application.operations.schedule.plan import DAILY, WEEKLY, Trigger

    now = datetime(2031, 3, 4, 22, 0)
    morning = next_start(Trigger(DAILY, at="06:30"), now)
    assert morning > now and morning - now < timedelta(days=1) and (morning.hour, morning.minute) == (6, 30)
    late = next_start(Trigger(DAILY, at="23:00"), now)
    assert late.date() == now.date()
    monday = next_start(Trigger(WEEKLY, at="03:30", day="monday"), now)
    assert monday.weekday() == 0 and now < monday < now + timedelta(days=7)


def test_task_xml_runs_as_the_user_without_password(files: dict[str, Path]) -> None:
    plan = parse_plan(plan_text(files))
    now = datetime(2031, 3, 4, 22, 0)
    xml = task_xml(plan.tasks[0], user=USER, execute="Q:\\py\\pythonw.exe", arguments="-m x & <y>", workdir="Q:\\w",
                   now=now)
    root = ET.fromstring(xml.encode("utf-16"))
    assert root.findtext("t:RegistrationInfo/t:Source", None, NS) == SOURCE
    principal = root.find("t:Principals/t:Principal", NS)
    assert principal is not None
    assert principal.findtext("t:UserId", None, NS) == USER
    assert principal.findtext("t:LogonType", None, NS) == "InteractiveToken"
    assert principal.findtext("t:RunLevel", None, NS) == "LeastPrivilege"
    starts = [one.findtext("t:StartBoundary", None, NS) for one in root.findall("t:Triggers/t:CalendarTrigger", NS)]
    assert starts == ["2031-03-05T06:30:00", "2031-03-05T18:30:00"]  # 装的时候（22:00）都过了：从明天起
    settings = root.find("t:Settings", NS)
    assert settings is not None
    assert settings.findtext("t:MultipleInstancesPolicy", None, NS) == "IgnoreNew"
    assert settings.findtext("t:StartWhenAvailable", None, NS) == "true"
    assert settings.findtext("t:WakeToRun", None, NS) == "false"
    # 一轮的时限 360 分钟，加忙了再试的 165 分钟（单子里有备份：备份 120、前面的程序 30、余地 15；m29 审阅中等 3），再加 30
    assert settings.findtext("t:ExecutionTimeLimit", None, NS) == "PT9H15M"
    assert root.findtext("t:Actions/t:Exec/t:Arguments", None, NS) == "-m x & <y>"  # 转义了，读回来一字不差
    logon = task_xml(plan.tasks[-1], user=USER, execute="x", arguments="", workdir="w", now=now)
    trigger = ET.fromstring(logon.encode("utf-16")).find("t:Triggers/t:LogonTrigger", NS)
    assert trigger is not None and trigger.findtext("t:UserId", None, NS) == USER
    assert trigger.findtext("t:Delay", None, NS) == "PT1M"
    weekly = task_xml(plan.tasks[4], user=USER, execute="x", arguments="", workdir="w", now=now)
    assert ET.fromstring(weekly.encode("utf-16")).find("t:Triggers/t:CalendarTrigger/t:ScheduleByWeek/t:DaysOfWeek/t:Monday",
                                                       NS) is not None


def test_backup_and_round_run_at_normal_priority(files: dict[str, Path]) -> None:
    """备份、一轮写 4（处理器、读写盘、内存都和手动跑一样），别的照旧 7（后台）。7 读写盘排在别人后面：备份拿着锁从盘上读，
    会慢好几倍（12-12 在编的库上量过：16 秒对 3.5 秒）。"""
    plan = parse_plan(plan_text(files))
    now = datetime(2031, 3, 4, 22, 0)
    found = {}
    for task in plan.tasks:
        xml = task_xml(task, user=USER, execute="x", arguments="", workdir="w", now=now)
        found[task.name] = ET.fromstring(xml.encode("utf-16")).findtext("t:Settings/t:Priority", None, NS)
    assert found == {"round": "4", "remind": "7", "patrol": "7", "backup": "4", "versions": "7", "graph-up": "7"}


def test_action_runs_launcher_without_window(files: dict[str, Path], tmp_path: Path) -> None:
    plan = parse_plan(plan_text(files))
    args = schedule_cli.run_args(plan.tasks[0], plan, tmp_path / "logs" / "schedule")
    assert args[:6] == ["schedule", "run", "--name", "round", "--log-dir", str(tmp_path / "logs" / "schedule")]
    assert args[args.index("--") + 1:] == list(plan.tasks[0].command)
    pythonw = tmp_path / "py dir" / "pythonw.exe"
    execute, arguments = action_for(files["run.ps1"], args, log=tmp_path / "logs" / "launcher.log", pythonw=pythonw)
    assert execute == str(pythonw)
    assert arguments.startswith("-X utf8 -m javmem.interfaces.operations.quiet --log ")
    from javmem.infrastructure.operations.proc import powershell_exe

    shell = powershell_exe()  # 系统目录底下那个，写全路径（m29 审阅低 5）
    assert f"-- {shell} -NoProfile -NonInteractive -ExecutionPolicy Bypass -File {files['run.ps1']}" in arguments \
        or f'-File "{files["run.ps1"]}"' in arguments
    assert "schedule run --name round" in arguments
    execute, arguments = action_for(files["run.ps1"], args, log=tmp_path / "x.log", pythonw=None)
    assert execute == shell and "-WindowStyle Hidden" in arguments


# ---------- install ----------


def test_install_without_yes_only_prints(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler(other_task())
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake)
    assert code == 0 and fake.created == [] and fake.validated == []
    text = "\n".join(said)
    assert "只打出来，没装" in text
    assert "不是这个数据目录装的（不碰）：javmem-embed" in text
    assert f"谁跑：{USER}（只在登录时运行、普通权限、不存密码）；不开窗口（pythonw）" in text
    assert "javmem cycle --library prod --budget 300000" in text
    assert not (world.data / "logs" / "schedule" / "installed.json").exists()


def test_install_yes_registers_and_records(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler(other_task())
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    assert code == 0, said
    assert fake.created == ["round", "remind", "patrol", "backup", "versions", "graph-up"]
    assert "javmem-embed" in fake.tasks and fake.deleted == []
    record = json.loads((world.data / "logs" / "schedule" / "installed.json").read_text(encoding="utf-8"))
    assert record["folder"] == "\\javmem\\" and record["user"] == USER
    assert [one["name"] for one in record["tasks"]] == fake.created
    round_ = record["tasks"][0]
    assert round_["execute"] == str(fixed) and "javmem.interfaces.operations.quiet" in round_["arguments"]
    assert str(world.data / "logs" / "schedule" / "round" / "launcher.log") in round_["arguments"]
    # 再装一遍、单子里没有了 backup：照新的换掉，backup 拿掉，向量服务那一条照旧不碰
    smaller = plan_text(files).replace(f"  backup: {{at: '02:30', to: '{files['staging']}', push: '{files['push.py']}'}}\n", "")
    code, said = install(world.settings, write_plan(tmp_path, smaller), fake, "--yes")
    assert code == 0
    assert fake.deleted == ["backup"] and "javmem-embed" in fake.tasks


def test_install_refuses_same_name_that_is_not_ours(world: World, tmp_path: Path, files: dict[str, Path],
                                                    fixed: Path) -> None:
    fake = FakeScheduler(other_task("patrol"))
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    assert code == 2 and fake.created == []
    assert any("同名、却不是 javmem 装的：patrol" in line for line in said)


def test_check_only_validates(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler()
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--check")
    assert code == 0 and len(fake.validated) == 6 and fake.created == []
    assert any("只核了写法，一条都没装" in line for line in said)
    fake.invalid = "任务 XML 格式不正确"
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--check", "--yes")
    assert code == 1 and fake.created == []
    fake.invalid = None
    code, _ = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--check", "--yes")
    assert code == 0 and len(fake.created) == 6


def test_one_task_failing_is_reported(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler()
    fake.fail = {"backup"}
    code, said = install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    assert code == 1
    assert "backup" not in fake.created and len(fake.created) == 5
    record = json.loads((world.data / "logs" / "schedule" / "installed.json").read_text(encoding="utf-8"))
    assert "backup" not in [one["name"] for one in record["tasks"]]
    assert any("没装上：\\javmem\\backup（拒绝访问。）" in line for line in said)


def test_secret_in_command_line_is_refused(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MADE_UP_API_KEY", files["feed.py"].parent.name + "-made-up-secret")
    leaked = tmp_path / (files["feed.py"].parent.name + "-made-up-secret")
    leaked.mkdir()
    (leaked / "feed.py").write_text("", encoding="utf-8")
    text = plan_text(files).replace(str(files["feed.py"]), str(leaked / "feed.py"))
    fake = FakeScheduler()
    with pytest.raises(ConfigError, match="MADE_UP_API_KEY 的值"):
        install(world.settings, write_plan(tmp_path, text), fake, "--yes")
    assert fake.created == []


def test_xml_dir(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler()
    args = argparse.Namespace(schedule_command="install", file=str(write_plan(tmp_path, plan_text(files))), yes=False,
                              check=False, xml_dir=str(tmp_path / "xml"))
    assert schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows") == 0
    written = sorted(path.name for path in (tmp_path / "xml").iterdir())
    assert written == sorted(f"{name}.xml" for name in ("round", "remind", "patrol", "backup", "versions", "graph-up"))
    assert (tmp_path / "xml" / "round.xml").read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff")


# ---------- remove、start ----------


def test_remove_only_ours(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler(other_task())
    install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    said: list[str] = []
    args = argparse.Namespace(schedule_command="remove", name=["patrol", "javmem-embed"], folder=None, log_dir=None,
                              yes=False)
    assert schedule_cli.run(args, world.settings, out=said.append, scheduler=fake, platform="windows") == 1
    assert fake.deleted == []
    assert any("不是这个数据目录装的，不碰）：javmem-embed" in line for line in said)
    args.yes = True
    args.name = None
    assert schedule_cli.run(args, world.settings, out=said.append, scheduler=fake, platform="windows") == 0
    assert sorted(fake.deleted) == sorted(["round", "remind", "patrol", "backup", "versions", "graph-up"])
    assert list(fake.tasks) == ["javmem-embed"]
    record = json.loads((world.data / "logs" / "schedule" / "installed.json").read_text(encoding="utf-8"))
    assert record["tasks"] == []


def test_start_only_ours(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = FakeScheduler(other_task())
    install(world.settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    for name, expect in (("patrol", 0), ("javmem-embed", 2), ("nothing", 2)):
        args = argparse.Namespace(schedule_command="start", name=name, folder=None, log_dir=None)
        assert schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows") == expect
    assert fake.started == ["patrol"]


# ---------- schedule run ----------


def run_args(tmp_path: Path, name: str = "patrol", *command: str, json_out: bool = False, timeout: float = 60.0
             ) -> argparse.Namespace:
    return argparse.Namespace(name=name, log_dir=str(tmp_path / "sched"), keep_days=180, timeout_minutes=timeout,
                              json_out=json_out, command=["--", *(command or ("patrol", "--json"))])


def test_run_writes_log_and_status(world: World, tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def child(argv, *, env=None, cwd, timeout, stdout, stderr):  # noqa: ANN001, ANN202
        seen.append(list(argv))
        stdout.write(b'[{"kind": "made_up"}]\n')
        stderr.write("一行说明\n".encode("utf-8"))
        return 1

    settings = world.at(datetime(2031, 3, 4, 8, 45, tzinfo=SHANGHAI)).settings
    said: list[str] = []
    code = runlog.run_task(run_args(tmp_path, json_out=True), settings, out=said.append, child=child)
    assert code == 1
    assert seen[0][-4:] == ["-m", "javmem", "patrol", "--json"]
    log = tmp_path / "sched" / "patrol" / "2031-03-04.log"
    text = log.read_text(encoding="utf-8")
    assert "开始：javmem patrol --json" in text and "完：退出码 1" in text and "一行说明" in text
    saved = tmp_path / "sched" / "patrol" / "2031-03-04-084500.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == [{"kind": "made_up"}]
    entry = json.loads((tmp_path / "sched" / "status.json").read_text(encoding="utf-8"))["tasks"]["patrol"]
    assert entry["exit"] == 1 and entry["running"] is False and entry["log"] == str(log)
    assert entry["json"] == str(saved) and entry["recent"][-1]["exit"] == 1 and "last_ok_at" not in entry


def test_run_timeout_and_cannot_start(world: World, tmp_path: Path) -> None:
    def stuck(argv, **_):  # noqa: ANN001, ANN202
        return None

    assert runlog.run_task(run_args(tmp_path, "round", "cycle"), world.settings, out=lambda _: None, child=stuck) == 5
    entry = json.loads((tmp_path / "sched" / "status.json").read_text(encoding="utf-8"))["tasks"]["round"]
    assert entry["timed_out"] is True and entry["exit"] == 5
    for code in (runlog.NOT_STARTED, -9):  # 起不来的、被信号停掉的
        assert runlog.run_task(run_args(tmp_path, "round", "cycle"), world.settings, out=lambda _: None,
                               child=lambda argv, code=code, **_: code) == 5


def test_run_same_task_twice_waits_out(world: World, tmp_path: Path) -> None:
    with runlog.file_lock(tmp_path / "sched" / ".patrol.lock"):
        said: list[str] = []
        assert runlog.run_task(run_args(tmp_path), world.settings, out=said.append, child=lambda argv, **_: 0) == 3
    entry = json.loads((tmp_path / "sched" / "status.json").read_text(encoding="utf-8"))["tasks"]["patrol"]
    assert "busy_at" in entry and "exit" not in entry


def test_run_prunes_old_logs_only(world: World, tmp_path: Path) -> None:
    folder = tmp_path / "sched" / "patrol"
    folder.mkdir(parents=True)
    old = time.time() - 200 * 86400
    for name in ("2030-01-01.log", "2030-01-01-084500.json", "launcher.log", "notes.txt"):
        (folder / name).write_text("x", encoding="utf-8")
        os.utime(folder / name, (old, old))
    assert runlog.run_task(run_args(tmp_path), world.settings, out=lambda _: None, child=lambda argv, **_: 0) == 0
    left = sorted(path.name for path in folder.iterdir())
    assert "2030-01-01.log" not in left and "2030-01-01-084500.json" not in left
    assert "launcher.log" in left and "notes.txt" in left


def test_run_real_child(world: World, tmp_path: Path) -> None:
    """真起一个子进程：schedule run 跑 javmem version。"""
    args = run_args(tmp_path, "remind", "version")
    assert runlog.run_task(args, world.settings, out=lambda _: None) == 0
    logs = list((tmp_path / "sched" / "remind").glob("*.log"))
    assert len(logs) == 1 and "javmem " in logs[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("bad", [{"name": "带中文"}, {"command": ["--"]}, {"keep_days": 0}])
def test_run_bad_arguments(world: World, tmp_path: Path, bad: dict[str, object]) -> None:
    args = run_args(tmp_path)
    for key, value in bad.items():
        setattr(args, key, value)
    with pytest.raises(ConfigError):
        runlog.run_task(args, world.settings, out=lambda _: None, child=lambda argv, **_: 0)


# ---------- status ----------


def installed(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path, at: datetime) -> FakeScheduler:
    fake = FakeScheduler(other_task())
    install(world.at(at).settings, write_plan(tmp_path, plan_text(files)), fake, "--yes")
    return fake


def runs(world: World, **entries: dict[str, object]) -> None:
    path = world.data / "logs" / "schedule" / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": runlog.STATUS_FORMAT, "tasks": entries}), encoding="utf-8")


def test_status_all_fine_and_late(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = installed(world, tmp_path, files, fixed, datetime(2031, 3, 1, 12, 0, tzinfo=SHANGHAI))
    now = datetime(2031, 3, 4, 9, 0, tzinfo=SHANGHAI)
    good = {"started_at": "2031-03-04T06:30:02+08:00", "finished_at": "2031-03-04T06:33:00+08:00", "exit": 0,
            "running": False, "log": "x.log"}
    runs(world, round=good, remind={**good, "started_at": "2031-03-04T08:30:00+08:00"},
         patrol={**good, "started_at": "2031-03-04T08:45:00+08:00"}, backup={**good, "started_at": "2031-03-04T02:30:00+08:00"},
         versions={**good, "started_at": "2031-03-03T03:30:00+08:00"})
    found = gather(world.data / "logs" / "schedule", scheduler=fake, folder=None, now=now)  # type: ignore[arg-type]
    assert found["problems"] == [], found["problems"]
    by = {task["name"]: task for task in found["tasks"]}  # type: ignore[union-attr, index]
    assert by["round"]["on_time"] is True and by["graph-up"]["on_time"] is None
    assert "javmem-embed" not in by  # 不是 javmem 装的不报
    # 12 个小时以后：18:30 那一回过了 2 小时还没开始
    later = gather(world.data / "logs" / "schedule", scheduler=fake, folder=None,  # type: ignore[arg-type]
                   now=datetime(2031, 3, 4, 21, 0, tzinfo=SHANGHAI))
    assert any(line.startswith("round：2031-03-04T18:30:00+08:00 该跑的那一回") for line in later["problems"])  # type: ignore[union-attr]
    # 还在宽限里不报
    early = gather(world.data / "logs" / "schedule", scheduler=fake, folder=None,  # type: ignore[arg-type]
                   now=datetime(2031, 3, 4, 19, 0, tzinfo=SHANGHAI))
    assert not any(line.startswith("round：") for line in early["problems"])  # type: ignore[union-attr]


def test_status_problems(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = installed(world, tmp_path, files, fixed, datetime(2031, 3, 4, 0, 0, tzinfo=SHANGHAI))
    now = datetime(2031, 3, 4, 9, 0, tzinfo=SHANGHAI)
    runs(world, round={"started_at": "2031-03-04T06:30:02+08:00", "finished_at": "2031-03-04T06:40:00+08:00",
                       "exit": 4, "running": False, "log": "r.log"})
    del fake.tasks["remind"]
    patrol = fake.tasks["patrol"]
    fake.tasks["patrol"] = OsTask(patrol.name, False, "disabled", patrol.source, "", patrol.execute, patrol.arguments,
                                  None, HAS_NOT_RUN, None)
    backup = fake.tasks["backup"]
    fake.tasks["backup"] = OsTask(backup.name, True, "ready", backup.source, "", backup.execute, backup.arguments + " x",
                                  datetime(2031, 3, 4, 2, 30).astimezone(), 0xFFFD0000, None)
    found = gather(world.data / "logs" / "schedule", scheduler=fake, folder=None, now=now)  # type: ignore[arg-type]
    problems = "\n".join(found["problems"])  # type: ignore[arg-type]
    assert "round：上一回退出码 4" in problems
    assert "remind：没装上" in problems
    assert "patrol：被停用了" in problems
    assert "backup：装着的和 installed.json 记的不一样" in problems
    assert "backup：任务计划程序记的上一回结果是 0xFFFD0000" in problems


def test_status_without_scheduler_reports_only_our_half(world: World, tmp_path: Path) -> None:
    runs(world, round={"started_at": "2031-03-04T06:30:02+08:00", "finished_at": "2031-03-04T06:40:00+08:00", "exit": 0})
    found = gather(world.data / "logs" / "schedule", scheduler=None, folder=None,
                   now=datetime(2031, 3, 4, 9, 0, tzinfo=SHANGHAI))
    assert found["scheduler"] == "none" and found["problems"] == []
    assert found["tasks"][0]["registered"] is None  # type: ignore[index]


def test_status_command_json(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    fake = installed(world, tmp_path, files, fixed, datetime(2031, 3, 4, 0, 0, tzinfo=SHANGHAI))
    said: list[str] = []
    args = argparse.Namespace(schedule_command="status", json=True, folder=None, log_dir=None)
    code = schedule_cli.run(args, world.settings, out=said.append, scheduler=fake, platform="windows")
    found = json.loads(said[0])
    assert found["format"] == "javmem-schedule-status/1" and code in (0, 1)
    assert [task["name"] for task in found["tasks"]] == ["round", "remind", "patrol", "backup", "versions", "graph-up"]


# ---------- 真的那一层 ----------


def test_real_layer_refuses_inside_pytest() -> None:
    with pytest.raises(SchedulerError, match="测试里不碰"):
        real_powershell("Write-Output 1", False)
    with pytest.raises(SchedulerError):
        WindowsScheduler().list("\\javmem\\")


def test_windows_scheduler_reads_and_writes_through_its_runner(tmp_path: Path) -> None:
    calls: list[tuple[str, bool]] = []
    replies = iter([
        Done(0, '{"ok":true,"missing":false,"tasks":{"name":"round","enabled":true,"state":3,"source":"javmem-schedule",'
                '"description":"d","execute":"p","arguments":"a","last_run":"1999-11-30T00:00:00","last_result":-2147024894,'
                '"next_run":"2031-03-05T06:30:00"}}', ""),
        Done(0, '{"ok":true,"missing":true,"tasks":[]}', ""),
        Done(0, '{"ok":true}', ""),
        Done(1, '{"ok":false,"error":"任务 XML 格式不正确"}', ""),
        Done(1, "", "ConvertTo-Json : 什么出错了\n"),
    ])
    seen_xml: list[bytes] = []

    def runner(script: str, changes: bool) -> Done:
        calls.append((script, changes))
        if "ReadAllText" in script:
            path = script.split("ReadAllText('", 1)[1].split("')", 1)[0].replace("''", "'")
            seen_xml.append(Path(path).read_bytes())
        return next(replies)

    scheduler = WindowsScheduler(runner)
    tasks = scheduler.list("\\javmem\\")
    assert tasks is not None and len(tasks) == 1
    assert tasks[0].ours and tasks[0].last_run is None and tasks[0].last_result == 0x80070002
    assert tasks[0].next_run is not None and tasks[0].next_run.hour == 6
    assert scheduler.list("\\javmem\\") is None
    scheduler.create("\\javmem\\", "round", '<?xml version="1.0" encoding="UTF-16"?>\n<Task/>')
    assert "RegisterTask('round', $xml, 6," in calls[2][0] and calls[2][1] is True
    assert "GetFolder('\\javmem')" in calls[2][0]
    assert seen_xml[0][:2] == b"\xff\xfe"  # 带 BOM 的 UTF-16
    assert scheduler.validate("<Task/>") == "任务 XML 格式不正确"
    assert "RegisterTask('javmem-validate-only', $xml, 1," in calls[3][0] and calls[3][1] is False
    with pytest.raises(SchedulerError, match="什么出错了"):
        scheduler.delete("\\javmem\\", "round")


# ---------- 没有窗口的那一层 ----------


def test_quiet_passes_exit_code_and_logs(tmp_path: Path) -> None:
    log = tmp_path / "logs" / "launcher.log"
    code = quiet.main(["--log", str(log), "--", sys.executable, "-c", "import sys; print('made-up line'); sys.exit(7)"])
    assert code == 7
    text = log.read_text(encoding="utf-8")
    assert "起：" in text and "made-up line" in text and "完：退出码 7" in text
    assert quiet.main(["--log", str(log)]) == 2
    assert quiet.main(["--log", str(log), "--", str(tmp_path / "no-such-program.exe")]) == quiet.CANNOT_START


def test_quiet_runs_from_pythonw_style_command(tmp_path: Path) -> None:
    log = tmp_path / "launcher.log"
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "javmem.interfaces.operations.quiet", "--log", str(log), "--",
                           sys.executable, "-c", "raise SystemExit(4)"], check=False)
    assert done.returncode == 4 and "完：退出码 4" in log.read_text(encoding="utf-8")


# ---------- 常驻查询程序（F2，H3.23 第四段）：登录时起，一直开着 ----------

SERVICE_TASK = "\n  query-service: {at: logon, delay_minutes: 2}\n"


def test_the_query_service_task_starts_at_logon_and_has_no_time_limit(files: dict[str, Path]) -> None:
    plan = parse_plan(plan_text(files, tasks=SERVICE_TASK))
    (task,) = plan.tasks
    assert (task.name, task.command, task.timeout_minutes, task.total_minutes) == ("query-service", ("query-service",), 0.0, 0.0)
    assert task.when() == ["登录时（等 2 分钟）"] and "常驻查询程序" in task.describe
    xml = task_xml(task, user=USER, execute="x.exe", arguments="", workdir="Q:\\", now=datetime(2031, 3, 7, tzinfo=SHANGHAI))
    settings = ET.fromstring(xml.encode("utf-16")).find("t:Settings", NS)
    assert settings is not None
    assert settings.findtext("t:ExecutionTimeLimit", namespaces=NS) == "PT0S"  # 任务计划程序那一道也不限时
    assert settings.findtext("t:Priority", namespaces=NS) == "4"  # 普通优先级：后台的会被挤在小核上（D321）
    restart = settings.find("t:RestartOnFailure", NS)  # 任务计划程序认作失败的，隔一分钟再起，最多三回（专审 12-14 第 10 条）
    assert restart is not None and (restart.findtext("t:Interval", namespaces=NS), restart.findtext("t:Count", namespaces=NS)) == (
        "PT1M", "3")
    # 另加一个按时间的触发，每 15 分钟一回、不限期，起点早就过去了（正在跑的不另起：IgnoreNew）：自己退出了的、起的时候口被占着的，
    # 这么久里再起（第二回专审）。不挂在登录触发上：那样要登录那一下触发过才开始算，登录以后才装的、release.py 关了再开的都要等
    # 下回登录（deploy2 第三回）。这个写法拿任务计划程序只核不装（TASK_VALIDATE_ONLY）核过：它收
    logon, repeat = ET.fromstring(xml.encode("utf-16")).find("t:Triggers", NS)
    assert logon.tag.endswith("LogonTrigger") and logon.find("t:Repetition", NS) is None
    assert repeat.tag.endswith("TimeTrigger") and repeat.findtext("t:Repetition/t:Interval", namespaces=NS) == "PT15M"
    assert repeat.find("t:Repetition/t:Duration", NS) is None  # 不限期
    assert datetime.fromisoformat(repeat.findtext("t:StartBoundary", namespaces=NS)) < datetime(2026, 12, 14)  # 起点早就过去了
    assert settings.findtext("t:MultipleInstancesPolicy", namespaces=NS) == "IgnoreNew"
    assert "每 15 分钟看一回" in task.describe
    args = schedule_cli.run_args(task, plan, Path("Q:\\logs"))
    assert args[args.index("--timeout-minutes") + 1] == "0" and args[-2:] == ["--", "query-service"]


@pytest.mark.parametrize(("tasks", "extra", "said"), [
    ("\n  query-service: {at: '08:30'}\n", "", "只给登录时跑的"),
    ("\n  query-service: {at: logon, timeout_minutes: 30}\n", "", "不认识的名字"),
    (SERVICE_TASK, "library: test\n", "只给正式库"),
])
def test_the_query_service_task_is_checked(files: dict[str, Path], tasks: str, extra: str, said: str) -> None:
    text = plan_text(files, tasks=tasks)
    if extra:
        text = text.replace("library: prod\n", extra)
    with pytest.raises(ConfigError, match=said):
        parse_plan(text)


def test_schedule_run_with_no_time_limit_waits_for_the_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--timeout-minutes 0：不限时，一直等它（常驻查询程序）；负的照旧不收。"""
    seen: list[object] = []

    def child(argv, *, env=None, cwd=None, timeout=None, stdout=None, stderr=None):  # noqa: ANN001
        seen.append(timeout)
        return 0

    settings = Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path / "data"), "JAVMEM_TIMEZONE": "+08:00"})
    (tmp_path / "data").mkdir()
    args = argparse.Namespace(name="query-service", command=["--", "query-service"], log_dir=str(tmp_path / "logs"), keep_days=180,
                              timeout_minutes=0.0, busy_retry_minutes=0.0, json_out=False)
    assert runlog.run_task(args, settings, out=lambda text: None, child=child) == 0
    assert seen == [None]
    with pytest.raises(ConfigError):
        runlog.run_task(argparse.Namespace(**{**vars(args), "timeout_minutes": -1.0}), settings, out=lambda text: None, child=child)


def test_python_m_javmem_query_service_goes_straight_to_the_service() -> None:
    """计划任务起的是 python -m javmem query-service：不进命令行那一层，直接是常驻查询程序（它自己的帮助）。"""
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "javmem", "query-service", "--help"], capture_output=True, timeout=120,
                          check=False, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert done.returncode == 0 and "常驻查询程序" in done.stdout.decode("utf-8")


def test_only_the_always_on_task_gets_the_every_15_minutes_trigger(files: dict[str, Path]) -> None:
    """按时间每 15 分钟的那个触发只给一直开着的（不限时的）：按时跑的那几条照旧只有自己的时刻。"""
    plan = parse_plan(plan_text(files, tasks=SERVICE_TASK + "  patrol: {at: '08:45'}\n"))
    for task in plan.tasks:
        xml = task_xml(task, user=USER, execute="x.exe", arguments="", workdir="Q:\\", now=datetime(2031, 3, 7, tzinfo=SHANGHAI))
        assert ("TimeTrigger" in xml) is (task.name == "query-service"), task.name


# ---------- 真从命令行走（v0.11.1） ----------
# v0.11.0 换上正式库以后，计划任务一跑就 TypeError：外层照 args.command 认是哪条命令，schedule run 自己的参数里也有一个 command（-- 后面那条），
# 把外层的盖掉了。上面那些测试都直接叫 run_task，没有一条从 main() 走。


def every_parser(parser: argparse.ArgumentParser) -> Iterator[argparse.ArgumentParser]:
    yield parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                yield from every_parser(child)


@pytest.mark.parametrize("tasks", [None, SERVICE_TASK], ids=["round、remind、patrol、backup、versions、graph-up", "query-service"])
def test_every_task_s_own_line_gets_through_the_command_line(files: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             tasks: str | None) -> None:
    """单子上每一条，照装进计划任务的那一行（run_args）从 main() 走：都到得了 run_task，-- 后面那条一字不差。"""
    plan = parse_plan(plan_text(files) if tasks is None else plan_text(files, tasks=tasks))
    seen: list[tuple[str, list[str]]] = []

    def run_task(args: argparse.Namespace, settings: Settings, **rest: object) -> int:
        seen.append((args.name, [part for part in args.command if part != "--"]))
        return 0

    monkeypatch.setattr(runlog, "run_task", run_task)
    for task in plan.tasks:
        assert cli.main(schedule_cli.run_args(task, plan, tmp_path / "logs")) == 0, task.name
    assert seen == [(task.name, [part for part in task.command if part != "--"]) for task in plan.tasks] and seen


def test_schedule_run_really_runs_a_command_from_the_command_line(tmp_path: Path) -> None:
    """不换掉任何东西，真起子进程跑一条不动数据的：退出码 0，日志里有它打的字。"""
    logs = tmp_path / "logs"
    assert cli.main(["schedule", "run", "--name", "versions", "--log-dir", str(logs), "--", "versions", "--help"]) == 0
    assert any("--check" in path.read_text(encoding="utf-8", errors="replace") for path in logs.rglob("*.log"))


def test_no_command_s_own_arguments_hide_which_command_it_is() -> None:
    """命令行上每条命令（连它底下的子命令）自己的参数，都不许跟外层认命令用的那两个同名：同名的会把外层的盖掉。"""
    (commands,) = [action for action in cli.build_parser()._actions if isinstance(action, argparse._SubParsersAction)]
    operations = {"versions", "cycle", "release", "rebuild", "sources", "schedule", "backup", "restore-check"}
    assert operations <= set(commands.choices)
    for name, parser in commands.choices.items():
        for one in every_parser(parser):
            clash = {action.dest for action in one._actions} & {"func", "forwarded"}
            assert not clash, (name, clash)
    for name in operations:
        assert callable(commands.choices[name].get_default("func"))
