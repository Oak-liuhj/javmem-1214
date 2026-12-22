"""m29 只读审阅以后修（D248 按时跑），丁修的几条。一律用假的任务计划程序、假的子进程、假 docker，测试里一回都不真起
PowerShell、taskkill、docker；路径、账户、单子、来源的指纹都是编的，日子都在 2031 年。

- 低 3：PowerShell 单引号字符串里，U+2018 到 U+201B 这四个也写两遍；remove、status、start 三条命令，--folder 也照单子里那样
  核写法；
- 低 4：计划任务的程序、参数、起始位置里带 % 的拒装（任务计划程序跑的时候会把 %名字% 换掉）；
- 低 5：起 PowerShell、taskkill 写系统目录底下那个全路径；docker 只在 PATH 列着、写全了的目录里找；
- 低 7：读文件夹只把“找不到”当没有，别的错照报，remove 碰上了不清 installed.json；
- 中等 1 剩下的一半：读单子时 tasks.graph-up.compose 也要是正式图那一份；
- 一轮让开（退出码 3）的那几回：不进“连着几回”的数，连着让开的只记一笔（乙交回时提的）。
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_cycle import Stages, ok_extract, ok_write, run, status
from test_cycle_review import summary, waiting_write
from test_graph_up import COMPOSE, TEST_COMPOSE
from test_m29_graph_up import OTHER_COMPOSE, SIDE_COMPOSE
from test_schedule import FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401

from javmem.application.operations import cycle
from javmem.application.operations import graph_up as graph_up
from javmem.application.operations.release import RECORD_FORMAT, WATCH_BEFORE_DAYS, watch_items
from javmem.application.operations.schedule import windows
from javmem.application.operations.schedule.plan import parse_plan
from javmem.application.operations.schedule.status import gather
from javmem.application.operations.schedule.windows import Done, WindowsScheduler
from javmem.infrastructure.operations import proc
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import ConfigError

TWO = "\n  round: {at: '06:30', budget: 300000}\n  patrol: {at: '08:45'}\n"
QUOTES = "'\u2018\u2019\u201a\u201b"  # PowerShell 都当单引号读：ASCII 那一个，加 U+2018 到 U+201B
FAKE_SYSTEM = "Q:\\made-up-system\\System32"  # 编的系统目录
FAKE_POWERSHELL = FAKE_SYSTEM + "\\WindowsPowerShell\\v1.0\\powershell.exe"
FAKE_TASKKILL = FAKE_SYSTEM + "\\taskkill.exe"


# ---------- 低 3：PowerShell 单引号 ----------


def _single_quoted(text: str) -> tuple[str, str]:
    """照 PowerShell 读单引号字符串那样读（它的分词器 ScanStringLiteral）：开头一个单引号；再碰上单引号，紧跟着又是一个
    单引号的，两个算一个字（留后面那一个），不然字符串到这里就收了。返回（读出来的值，后面剩下的）。"""
    assert text[:1] and text[0] in QUOTES, text
    value: list[str] = []
    index = 1
    while index < len(text):
        char = text[index]
        if char in QUOTES:
            if index + 1 < len(text) and text[index + 1] in QUOTES:
                value.append(text[index + 1])
                index += 2
                continue
            return "".join(value), text[index + 1:]
        value.append(char)
        index += 1
    raise AssertionError(f"字符串没收尾：{text!r}")


@pytest.mark.parametrize("value", [
    "x\u2019; Write-Output INJECTED; \u2019",  # 复现 5 甲：能提前收掉字符串、后面接一条命令
    "Q:\\Users\\made\u2019up\\AppData\\Local\\Temp\\javmem-task-412345.xml",  # 复现 5 乙：账户名里带 U+2019
    "a'b\u2018c\u201ad\u201be", "''", "\u2019\u2019\u2019", "\u201b", "没有引号",
])
def test_low3_quote_keeps_every_single_quote_inside(value: str) -> None:
    read, rest = _single_quoted(windows._quote(value))
    assert read == value and rest == ""


def test_low3_register_script_reads_an_xml_under_a_quote_in_the_user_name() -> None:
    """复现 5 乙：账户名字里带 U+2019 这个字，临时目录在它底下，装任务那段脚本，ReadAllText 那一行不能断。"""
    path = Path("Q:\\Users\\made\u2019up\\AppData\\Local\\Temp\\javmem-task-412345.xml")
    script = windows._register_script("\\javmem\\", "round", path, windows.TASK_CREATE_OR_UPDATE)
    line = next(one for one in script.splitlines() if "ReadAllText(" in one)
    read, rest = _single_quoted(line.split("ReadAllText(", 1)[1])
    assert read == str(path) and rest.startswith(")")


class AnyFolder(FakeScheduler):
    """哪个文件夹都回话的假任务计划程序：\\javmem\\ 里是装着的那几条，别的文件夹是空的；记着问过哪几个文件夹。"""

    def __init__(self, *others: windows.OsTask) -> None:
        super().__init__(*others)
        self.asked: list[str] = []

    def list(self, folder: str) -> list[windows.OsTask] | None:
        self.asked.append(folder)
        return list(self.tasks.values()) if folder == "\\javmem\\" else []


def _commands(folder: str | None, log_dir: Path | None = None) -> list[argparse.Namespace]:
    where = None if log_dir is None else str(log_dir)
    return [
        argparse.Namespace(schedule_command="remove", name=None, folder=folder, log_dir=where, yes=True),
        argparse.Namespace(schedule_command="start", name="round", folder=folder, log_dir=where),
        argparse.Namespace(schedule_command="status", json=True, folder=folder, log_dir=where),
    ]


@pytest.mark.parametrize("folder", ["javmem", "\\javmem", "javmem\\", "\\a\\b\\", "\\java\u2019mem\\",
                                    "\\javmem\\'; Write-Output x; '", "\\\\", "\\ \\"])
def test_low3_folder_option_is_checked_like_the_plan(world: World, tmp_path: Path, files: dict[str, Path],
                                                     fixed: Path, folder: str) -> None:
    fake = AnyFolder(other_task())
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    fake.asked.clear()
    for args in _commands(folder):
        with pytest.raises(ConfigError, match="--folder"):
            schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows")
    assert fake.asked == [] and fake.deleted == [] and fake.started == []  # 写法不对的一回都没去问


def test_low3_folder_option_written_right_still_works(world: World, tmp_path: Path, files: dict[str, Path],
                                                      fixed: Path) -> None:
    fake = AnyFolder(other_task())
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    remove, start, status_ = _commands("\\javmem\\")
    said: list[str] = []
    assert schedule_cli.run(status_, world.settings, out=said.append, scheduler=fake, platform="windows") in (0, 1)
    assert schedule_cli.run(start, world.settings, out=said.append, scheduler=fake, platform="windows") == 0
    assert schedule_cli.run(remove, world.settings, out=said.append, scheduler=fake, platform="windows") == 0
    assert fake.started == ["round"] and sorted(fake.deleted) == ["patrol", "round"]


@pytest.mark.parametrize("bad", ["javmem", "\\javmem", "\\a\\b\\", "\\java\u2019mem\\", "\\javmem\\'; Write-Output x; '",
                                 412345])
def test_low3_folder_recorded_in_installed_json_is_checked_too(world: World, tmp_path: Path, files: dict[str, Path],
                                                               fixed: Path, bad: object) -> None:
    """installed.json 记着的文件夹被手改过、拷错了：remove、start、status，给没给 --folder、--log-dir 都报 2，一回都不去问任务
    计划程序、一条不动；install（单子里的文件夹换了的那道挡也照它比）也报 2、一条不装；installed.json 一个字节不变。"""
    fake = AnyFolder(other_task())
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO))
    assert install(world.settings, plan, fake, "--yes")[0] == 0
    log_dir = world.settings.data_dir / "logs" / "schedule"
    path = log_dir / "installed.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["folder"] = bad
    path.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    before = path.read_bytes()
    fake.asked.clear()
    for folder in (None, "\\javmem\\"):
        for where in (None, log_dir):
            for args in _commands(folder, where):
                with pytest.raises(ConfigError, match="记着的文件夹"):
                    schedule_cli.run(args, world.settings, out=lambda _: None, scheduler=fake, platform="windows")
    with pytest.raises(ConfigError, match="记着的文件夹"):
        install(world.settings, plan, fake, "--yes")
    for folder in (None, "\\javmem\\"):  # 外面的巡检直接调 gather，也一样
        with pytest.raises(ConfigError, match="记着的文件夹"):
            gather(log_dir, scheduler=fake, folder=folder)  # type: ignore[arg-type]
    assert fake.asked == [] and fake.deleted == [] and fake.started == [] and fake.created == ["round", "patrol"]
    assert path.read_bytes() == before


def test_low3_folder_recorded_right_still_works(world: World, tmp_path: Path, files: dict[str, Path],
                                                fixed: Path) -> None:
    """钉着：installed.json 记着的文件夹写对了（install 写的就是这样），remove、start、status 照旧照它找；没记的照默认的。"""
    fake = AnyFolder(other_task())
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    path = world.settings.data_dir / "logs" / "schedule" / "installed.json"
    remove, start, status_ = _commands(None)
    assert schedule_cli.run(status_, world.settings, out=lambda _: None, scheduler=fake, platform="windows") in (0, 1)
    assert schedule_cli.run(start, world.settings, out=lambda _: None, scheduler=fake, platform="windows") == 0
    record = json.loads(path.read_text(encoding="utf-8"))
    del record["folder"]  # 没记文件夹的：照默认的 \javmem\
    path.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    assert schedule_cli.run(remove, world.settings, out=lambda _: None, scheduler=fake, platform="windows") == 0
    assert fake.started == ["round"] and sorted(fake.deleted) == ["patrol", "round"]
    assert set(fake.asked) == {"\\javmem\\"}


# ---------- 低 4：程序、参数、起始位置里带 % 的拒装 ----------


def _percent_dir(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.mkdir(parents=True)
    return path


@pytest.mark.parametrize("flags", [("--yes",), (), ("--check",)])
def test_low4_launcher_path_with_percent_is_refused(world: World, tmp_path: Path, files: dict[str, Path],
                                                    fixed: Path, flags: tuple[str, ...]) -> None:
    launcher = _percent_dir(tmp_path, "bin%TEMP%") / "run.ps1"
    launcher.write_bytes(b"# made up\n")
    text = plan_text(files, tasks=TWO).replace(str(files["run.ps1"]), str(launcher))
    fake = FakeScheduler()
    with pytest.raises(ConfigError, match="%") as caught:
        install(world.settings, write_plan(tmp_path, text), fake, *flags)
    message = str(caught.value)
    assert "启动脚本" in message and str(launcher) in message
    assert "环境变量" in message  # 说清为什么
    assert fake.created == [] and fake.validated == []


def test_low4_task_path_with_percent_is_refused(world: World, tmp_path: Path, files: dict[str, Path],
                                                fixed: Path) -> None:
    feed = _percent_dir(tmp_path, "feed%USERNAME%") / "feed.py"
    feed.write_bytes(b"# made up\n")
    text = plan_text(files, tasks=f"\n  round: {{at: '06:30', budget: 300000, before: '{feed}'}}\n")
    fake = FakeScheduler()
    with pytest.raises(ConfigError, match="%") as caught:
        install(world.settings, write_plan(tmp_path, text), fake, "--yes")
    assert "tasks.round" in str(caught.value) and str(feed) in str(caught.value)
    assert fake.created == []


def test_low4_data_dir_with_percent_is_refused(world: World, tmp_path: Path, files: dict[str, Path],
                                               fixed: Path) -> None:
    """日志目录（数据目录底下）写进每一条的命令行：数据目录的路径带 % 的也拒装。"""
    data = _percent_dir(tmp_path, "data%APPDATA%x")
    fake = FakeScheduler()
    with pytest.raises(ConfigError, match="%") as caught:
        install(replace(world.settings, data_dir=data), write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
    assert "日志目录" in str(caught.value) and str(data) in str(caught.value)
    assert fake.created == [] and not (data / "logs").exists()


def test_low4_pythonw_path_with_percent_is_refused(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    pythonw = _percent_dir(tmp_path, "py%PATH%") / "pythonw.exe"
    pythonw.write_bytes(b"")
    monkeypatch.setattr(schedule_cli, "find_pythonw", lambda: pythonw)
    fake = FakeScheduler()
    with pytest.raises(ConfigError, match="%") as caught:
        install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
    assert "pythonw" in str(caught.value) and str(pythonw) in str(caught.value)
    assert fake.created == []


# ---------- 低 5：起程序写全路径 ----------


@pytest.fixture
def fake_system(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(proc, "system_dir", lambda: FAKE_SYSTEM, raising=False)
    return FAKE_SYSTEM


def test_low5_powershell_is_run_by_its_full_path(fake_system: str, tmp_path: Path) -> None:
    launcher = Path("Q:\\made-up\\bin\\run.ps1")
    assert windows.launcher_argv(launcher, ["schedule", "run"])[0] == FAKE_POWERSHELL
    execute, arguments = windows.action_for(launcher, ["schedule"], log=tmp_path / "x.log", pythonw=None)
    assert execute == FAKE_POWERSHELL
    _, arguments = windows.action_for(launcher, ["schedule"], log=tmp_path / "x.log", pythonw=tmp_path / "pythonw.exe")
    assert f" -- {FAKE_POWERSHELL} -NoProfile " in arguments  # quiet 起启动脚本的那一行
    make_argv = getattr(windows, "powershell_argv", None)  # real_powershell 跑的那一行（测试里不真跑）
    assert make_argv is not None and make_argv("Write-Output 1")[0] == FAKE_POWERSHELL
    assert cycle.before_argv(Path("Q:\\made-up\\feed.ps1"), tmp_path)[0] == FAKE_POWERSHELL  # 一轮前面的程序


@pytest.mark.skipif(os.name != "nt", reason="taskkill 只有 Windows 上用")
def test_low5_taskkill_is_run_by_its_full_path(fake_system: str, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(argv, **_):  # noqa: ANN001, ANN202
        seen.append(list(argv))

    class Running:  # 还在跑的假子进程
        pid = 412345

        def poll(self) -> None:
            return None

        def kill(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return 1

    monkeypatch.setattr(proc.subprocess, "run", fake_run)
    proc.kill_tree(Running())  # type: ignore[arg-type]
    assert seen == [[FAKE_TASKKILL, "/PID", "412345", "/T", "/F"]]


@pytest.mark.skipif(os.name != "nt", reason="系统目录只有 Windows 上有")
def test_low5_system_dir_is_asked_from_windows_not_the_environment(monkeypatch: pytest.MonkeyPatch,
                                                                   tmp_path: Path) -> None:
    system_dir = getattr(proc, "system_dir", None)
    assert system_dir is not None
    first = system_dir()
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setenv("windir", str(tmp_path))
    assert system_dir() == first and Path(first).is_absolute()
    assert os.path.isfile(proc.system_program("taskkill.exe"))  # 只看在不在，不起它
    assert os.path.isfile(proc.powershell_exe())


def _program(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("docker.exe" if os.name == "nt" else "docker")
    path.write_bytes(b"")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def test_low5_docker_is_looked_up_only_in_absolute_path_entries(tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    here = tmp_path / "here"
    _program(here)  # 当前目录里放了一个同名的
    _program(here / "rel")  # 相对的那一项（rel）指到的
    real = _program(tmp_path / "Docker" / "bin")
    monkeypatch.chdir(here)
    make_argv = getattr(graph_up, "docker_argv", None)
    assert make_argv is not None
    env = {"PATH": os.pathsep.join(["", ".", "rel", str(real.parent)])}
    assert make_argv(["info"], env) == [str(real), "info"]
    assert make_argv(["info"], {"PATH": os.pathsep.join(["", ".", "rel"])}) is None  # 找不到：照原来起不来那样报
    assert make_argv(["info"], {}) is None


# ---------- 低 7：读文件夹只把“找不到”当没有 ----------


def test_low7_listing_treats_only_not_found_as_no_folder() -> None:
    script = windows._list_script("\\javmem\\")
    line = next(one for one in script.splitlines() if "GetFolder(" in one)
    catch = line.split("catch", 1)[1]
    assert "Test-NotFound $_.Exception" in catch and "missing = $true" in catch and "throw" in catch
    assert "-2147024894" in script and "-2147024893" in script  # 0x80070002 找不到文件、0x80070003 找不到路径
    assert "InnerException" in script  # 包了几层的也认得出


def test_low7_installing_creates_the_folder_only_when_not_found() -> None:
    script = windows._register_script("\\javmem\\", "round", Path("Q:\\made-up\\task.xml"), windows.TASK_CREATE_OR_UPDATE)
    line = next(one for one in script.splitlines() if "CreateFolder(" in one)
    catch = line.split("catch", 1)[1]
    assert "Test-NotFound $_.Exception" in catch and "throw" in catch


def test_low7_remove_keeps_installed_json_when_the_folder_cannot_be_read(world: World, tmp_path: Path,
                                                                         files: dict[str, Path], fixed: Path) -> None:
    """拒绝访问这类（不是“找不到”）：任务计划程序那一层照错报，remove 报 2，一条不动，installed.json 不清。"""
    fake = FakeScheduler(other_task())
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    path = world.settings.data_dir / "logs" / "schedule" / "installed.json"
    before = path.read_bytes()
    scripts: list[str] = []

    def denied(script: str, changes: bool) -> Done:
        scripts.append(script)
        assert not changes  # 只读了文件夹，没去改
        return Done(1, '{"ok":false,"error":"拒绝访问。"}', "")

    said: list[str] = []
    args = argparse.Namespace(schedule_command="remove", name=None, folder=None, log_dir=None, yes=True)
    code = schedule_cli.run(args, world.settings, out=said.append, scheduler=WindowsScheduler(denied), platform="windows")
    assert code == 2 and len(scripts) == 1
    assert path.read_bytes() == before
    assert any("拒绝访问" in line for line in said) and not any("清掉了" in line for line in said)


# ---------- 中等 1 剩下的一半：读单子时也核 compose ----------


def _with_compose(files: dict[str, Path], compose: Path) -> str:
    return plan_text(files).replace(str(files["compose.yaml"]), str(compose))


@pytest.mark.parametrize("which", ["test-graph", "side-graph", "other-project"])
def test_m1_plan_takes_only_the_main_graph_compose(files: dict[str, Path], tmp_path: Path, which: str) -> None:
    if which == "other-project":
        compose = tmp_path / "other" / "compose.yaml"
        compose.parent.mkdir()
        compose.write_bytes(OTHER_COMPOSE.encode("utf-8"))
    else:
        compose = TEST_COMPOSE if which == "test-graph" else SIDE_COMPOSE
    with pytest.raises(ConfigError, match="tasks.graph-up.compose") as caught:
        parse_plan(_with_compose(files, compose))
    assert "不是正式图那一份" in str(caught.value)


def test_m1_install_with_a_wrong_compose_installs_nothing(world: World, tmp_path: Path, files: dict[str, Path],
                                                          fixed: Path) -> None:
    fake = FakeScheduler()
    with pytest.raises(ConfigError, match="不是正式图那一份"):
        install(world.settings, write_plan(tmp_path, _with_compose(files, TEST_COMPOSE)), fake, "--yes")
    assert fake.created == [] and fake.validated == []


def test_m1_plan_takes_the_main_graph_compose(files: dict[str, Path]) -> None:
    plan = parse_plan(_with_compose(files, COMPOSE))
    task = plan.task("graph-up")
    assert task is not None and str(COMPOSE) in task.command
    assert parse_plan(plan_text(files)).task("graph-up") is not None  # 测试的那一份照正式图的样子写


# ---------- 一轮让开（退出码 3）的那几回 ----------


def _at(day: int, hour: int, minute: int) -> datetime:
    return datetime(2031, 3, day, hour, minute, tzinfo=SHANGHAI)


def _behind() -> Stages:
    return Stages(extract=(1, summary("budget", missing=3, budget=1)), write=waiting_write(3))


def _normal() -> Stages:
    return Stages(extract=(0, ok_extract()), write=(0, ok_write()))


def _yielded() -> Stages:
    return Stages(intake=3)  # 收件那一段有别的在跑（备份、手动跑的收件）：一轮让开


def test_yields_neither_count_nor_break_the_backlog_streak(world: World) -> None:
    rounds = [(_at(4, 6, 30), _behind()), (_at(4, 18, 30), _behind()), (_at(5, 6, 30), _yielded()),
              (_at(5, 6, 33), _yielded()), (_at(5, 6, 40), _behind()), (_at(5, 18, 30), _behind())]
    codes, said = [], []
    for moment, stages in rounds:
        code, said = run(world.at(moment).settings, stages)
        codes.append(code)
    assert codes == [0, 0, 3, 3, 0, 1]  # 让开的两回不算，也不打断：真跑了的连着 4 回都欠着
    assert any("连着 4 回" in line for line in said)
    assert status(world)["last"]["backlog"]["rounds_in_a_row"] == 4  # type: ignore[index]


def test_yields_neither_count_nor_break_the_transient_streak(world: World) -> None:
    transient = (1, summary(None, missing=1, transport=1))
    codes = []
    for moment, stages in ((_at(4, 6, 30), Stages(extract=transient, write=waiting_write(1))),
                           (_at(4, 18, 30), _yielded()),
                           (_at(5, 6, 30), Stages(extract=transient, write=waiting_write(1)))):
        codes.append(run(world.at(moment).settings, stages)[0])
    assert codes == [0, 3, 1]


def test_yields_in_a_row_are_kept_as_one_entry(world: World) -> None:
    assert run(world.at(_at(4, 6, 30)).settings, _normal())[0] == 0
    for minute in (30, 32, 36, 44):
        assert run(world.at(_at(4, 18, minute)).settings, _yielded())[0] == 3
    assert run(world.at(_at(4, 18, 50)).settings, _normal())[0] == 0
    recent = status(world)["recent"]
    assert [one["exit"] for one in recent] == [0, 3, 0]  # type: ignore[union-attr, index]
    merged = recent[1]  # type: ignore[index]
    assert merged["yields"] == 4 and merged["first_yield_at"] == "2031-03-04T18:30:00+08:00"
    assert merged["at"] == "2031-03-04T18:44:00+08:00"  # 留的是最近的那一回


def test_yields_before_spending_are_merged_and_other_libraries_kept_apart(world: World) -> None:
    """还没花钱就让开的（抽取一开头拿不到结果库的锁、收件那一段有别的在跑）：同一个库连着让开的几回并成一笔，用了多少是 0；
    别的库的那几回不并进来。"""
    for minute in (30, 40):  # 抽取一开头拿不到结果库的锁：退出 3，一次都没调
        assert run(world.at(_at(4, 6, minute)).settings, Stages(extract=3))[0] == 3
    assert run(world.at(_at(4, 6, 45)).settings, _normal(), library="test")[0] == 0
    assert run(world.at(_at(4, 6, 50)).settings, _yielded())[0] == 3
    assert run(world.at(_at(4, 6, 55)).settings, _yielded(), library="test")[0] == 3
    recent = status(world)["recent"]
    shown = [(one["library"], one["exit"], one.get("yields"), one["used"]) for one in recent]  # type: ignore[union-attr, index]
    assert shown == [("test", 0, None, 0), ("prod", 3, 3, 0), ("test", 3, 1, 0)]
    assert recent[1]["first_yield_at"] == "2031-03-04T06:30:00+08:00"  # type: ignore[index]


def test_yields_do_not_push_out_the_rounds_that_ran(world: World) -> None:
    start = _at(4, 6, 0)
    for index in range(cycle.RECENT):
        assert run(world.at(start + timedelta(minutes=index)).settings, _normal())[0] == 0
    for index in range(5):
        assert run(world.at(start + timedelta(hours=1, minutes=index)).settings, _yielded())[0] == 3
    recent = status(world)["recent"]
    assert len(recent) == cycle.RECENT  # type: ignore[arg-type]
    assert sum(one["exit"] == 0 for one in recent) == cycle.RECENT - 1  # type: ignore[union-attr, index]
    assert recent[-1]["exit"] == 3 and recent[-1]["yields"] == 5  # type: ignore[index]


def test_the_rounds_before_a_switch_are_kept_as_long_as_it_is_watched(world: World) -> None:
    """换版本以后盯 7 天，一轮的退出码拿换上以前 7 天的比（release.watch_items），前后一共 14 天。原来只留 20 回，一天两轮是 10 天：从第 4 天起，换上以前的
    一天天挤掉，以前就出过的退出码 5 说成“换上以前 7 天没有”，白报一条“建议看要不要退回去”。隔两天让开过一回的，也都留得住。"""
    first = _at(4, 6, 30)
    switched, rounds = first + timedelta(days=WATCH_BEFORE_DAYS), 4 * WATCH_BEFORE_DAYS  # 一天两轮；头一轮正好在“换上以前 7 天”里
    for index in range(rounds):
        at = first + timedelta(hours=12 * index)
        if index % 4 == 1:
            assert run(world.at(at - timedelta(minutes=9)).settings, _yielded())[0] == 3
        code = run(world.at(at).settings, Stages(extract=5) if index in (0, rounds - 1) else _normal())[0]
        assert code == {0: 5, 1: 1, rounds - 1: 5}.get(index, 0)  # 第二轮的 1：说一句上一轮没收尾
    (world.data / "logs" / "release.json").write_text(json.dumps({
        "format": RECORD_FORMAT, "id": "r1", "commit": "a" * 40, "switched_at": switched.isoformat(),
        "watch_until": (switched + timedelta(days=7)).isoformat()}), encoding="utf-8")
    found, skipped = watch_items(world.at(at + timedelta(hours=1)).settings)
    assert [(item.kind, item.stats["day"]) for item in found] == [("release_watch", 7)] and skipped == []
