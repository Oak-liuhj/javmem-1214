"""m29 复审以后修（D248 按时跑），schedule 这一半的两条（壬）。任务计划程序一律用假的，测试里一回都不碰这台电脑真的计划任务；
路径、账户、来源的指纹都是编的。

- 复审低 4：installed.json 记着的那一份，原来所在的盘一时不在（U 盘拔了、网络盘断了）、上一层目录不在、问不了的，不当“搬过来的”：
  install、remove、start 一条不碰、报 2，status 多报一条，都说原来那份所在的地方现在找不到、接上再来；盘在、上一层在、只是那个
  数据目录不在了的，照旧当搬过来的。
- 复审第三节第 7 条：读文件夹那段脚本（`_list_script`）在 Windows 上真跑一遍：起的是系统目录底下那个 powershell.exe，只是开头连
  任务计划程序的那两行换成一个编的对象，送去跑之前先核脚本里没有 Schedule.Service 这几个字；“找不到”（0x80070002、0x80070003）
  回“没有”，拒绝访问和别的错照错报，remove 碰上读不了的不清 installed.json。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import string
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from test_schedule import USER, FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401

from javmem.application.operations.schedule import windows
from javmem.application.operations.schedule.windows import (
    HAS_NOT_RUN,
    Done,
    OsTask,
    SchedulerError,
    WindowsScheduler,
    source_for,
)
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import Settings

OLD = "javmem-schedule 0123456789ab"  # 原来那一份的指纹（编的）
TWO = "\n  round: {at: '06:30', budget: 300000}\n  patrol: {at: '08:45'}\n"
# 原来那份所在的地方找不到时，那一句话里都要有的
GONE_WORDS = ("现在找不到", "接上再来", "确定是搬走了的", "remove --log-dir", "手动删掉")


# ---------- 复审低 4：原来那份所在的地方一时找不到，不算搬走 ----------


def _record_from(world: World, tmp_path: Path, old_data: str) -> tuple[Settings, Path]:
    """这边的数据目录（拷来的、搬来的都有可能）：installed.json 记着是 old_data 那一份装的。"""
    new_data = tmp_path / "here" / "data"
    log_dir = new_data / "logs" / "schedule"
    log_dir.mkdir(parents=True)
    path = log_dir / "installed.json"
    record = {"format": "javmem-schedule-installed/1", "folder": "\\javmem\\", "source": OLD, "user": USER,
              "data_dir": old_data, "log_dir": os.path.join(old_data, "logs", "schedule"),
              "tasks": [{"name": "round"}, {"name": "patrol"}]}
    path.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    return replace(world.settings, data_dir=new_data), path


def _theirs() -> FakeScheduler:
    """原来那一份装了 round、patrol（照旧在任务计划程序里），另有一条不是 javmem 装的（向量服务那一条）。"""
    return FakeScheduler(other_task(), *(OsTask(name, True, "ready", OLD, "", "pythonw.exe", "x", None, HAS_NOT_RUN, None)
                                         for name in ("round", "patrol")))


def _missing_drive() -> str:
    """这台电脑上没有的一个盘符（从 Z 往前找；任务计划程序、网络盘都不碰，只问盘在不在）。"""
    import ctypes

    for letter in reversed(string.ascii_uppercase):
        root = f"{letter}:\\"
        if not os.path.exists(root) and ctypes.windll.kernel32.GetDriveTypeW(root) == 1:  # type: ignore[attr-defined]
            return letter  # 1：DRIVE_NO_ROOT_DIR，这个盘符底下什么都没有
    pytest.skip("找不到一个没用的盘符")


def _refuse_stat(monkeypatch: pytest.MonkeyPatch, root: Path, error: OSError) -> None:
    """问 root（和它底下的）在不在时一律出 error（拒绝访问、盘没准备好）；别的路径照常问。"""
    real = os.stat
    prefix = os.path.normcase(str(root)).rstrip("\\/")  # 盘的根（Q:\）去掉后面那个分隔符再比

    def stat(path, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if isinstance(path, (str, os.PathLike)):
            text = os.path.normcase(os.fspath(path))
            if text == prefix or text.startswith(prefix + os.sep):
                raise error
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)


@pytest.fixture(params=["drive", "drive-not-ready", "parent", "denied", "not-ready", "dangling-link"])
def old_place(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """原来那份记着的数据目录（这边看来找不到的那几种），和那一句话里该说的为什么。"""
    how = request.param
    if how in ("drive", "drive-not-ready"):  # 盘不在：U 盘拔了、网络盘断了；盘在却没准备好：读卡器里没卡
        if os.name != "nt":
            pytest.skip("盘符只有 Windows 上有")
        letter = _missing_drive()
        if how == "drive":
            return f"{letter}:\\javmem\\data", f"{letter}:\\ 这个盘不在"
        root = Path(f"{letter}:\\")
        _refuse_stat(monkeypatch, root, OSError(0, "made up: device not ready", str(root), 21))
        return f"{letter}:\\javmem\\data", f"{letter}:\\ 这个盘问不了"
    if how == "parent":  # 盘在，上一层不在（挂在文件夹上的盘没接上、上一层改了名）
        upper = tmp_path / "unplugged-412345"
        return str(upper / "data"), f"上一层 {upper} 不在"
    if how == "dangling-link":  # 数据目录是个联接（符号链接），指到一块外接的盘上，那块盘拔了
        upper = tmp_path / "fixed-place"
        upper.mkdir()
        target = tmp_path / "external" / "data"
        (target / "logs" / "schedule").mkdir(parents=True)
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(upper / "data"))
        else:
            os.symlink(target, upper / "data", target_is_directory=True)
        shutil.rmtree(tmp_path / "external")
        return str(upper / "data"), f"{upper / 'data'} 问不了"
    old = tmp_path / "locked" / "data"
    (old / "logs" / "schedule").mkdir(parents=True)
    if how == "denied":  # 原来那个日志目录在，问 installed.json 时拒绝访问
        installed = old / "logs" / "schedule" / "installed.json"
        _refuse_stat(monkeypatch, installed, PermissionError(13, "made up: access denied", str(installed)))
        return str(old), f"{installed} 问不了"
    if os.name != "nt":
        pytest.skip("盘没准备好（ERROR_NOT_READY）只有 Windows 上有")
    upper = tmp_path / "locked"  # 上一层是一块挂在文件夹上的盘，没准备好（读卡器里没卡、加密盘没解锁）
    _refuse_stat(monkeypatch, upper, OSError(0, "made up: device not ready", str(upper), 21))
    return str(old), f"上一层 {upper} 问不了"


def _command(settings: Settings, fake: object, command: str, **fields: object) -> tuple[int, list[str]]:
    defaults: dict[str, dict[str, object]] = {
        "remove": {"name": None, "folder": None, "log_dir": None, "yes": True},
        "start": {"name": "round", "folder": None, "log_dir": None},
        "status": {"json": True, "folder": None, "log_dir": None},
    }
    args = argparse.Namespace(schedule_command=command, **{**defaults[command], **fields})
    said: list[str] = []
    code = schedule_cli.run(args, settings, out=said.append, scheduler=fake, platform="windows")
    return code, said


def _says_cannot_be_found(said: list[str], why: str) -> None:
    text = "\n".join(said)
    assert all(word in text for word in GONE_WORDS), text
    assert why in text, text
    assert "拿掉了" not in text and "照这边的换掉" not in text, text  # 没当成搬过来的


def _untouched(fake: FakeScheduler) -> None:
    assert fake.created == [] and fake.deleted == [] and fake.started == []
    assert {name: task.source for name, task in fake.tasks.items()} == {"javmem-embed": "", "round": OLD, "patrol": OLD}


def test_low4_remove_leaves_the_old_tasks_when_their_place_cannot_be_found(world: World, tmp_path: Path,
                                                                          old_place: tuple[str, str]) -> None:
    """复审复现 test_l4：原来那一份的盘不在（或者上一层不在、问不了），remove 不拿掉那边的，报 2、说清楚；installed.json 不动。"""
    old_data, why = old_place
    here, path = _record_from(world, tmp_path, old_data)
    before = path.read_bytes()
    fake = _theirs()
    for yes in (True, False):
        code, said = _command(here, fake, "remove", yes=yes)
        assert code == 2, said
        _says_cannot_be_found(said, why)
    _untouched(fake)
    assert path.read_bytes() == before


def test_low4_install_refuses_when_the_old_place_cannot_be_found(world: World, tmp_path: Path, files: dict[str, Path],
                                                                fixed: Path, old_place: tuple[str, str]) -> None:
    """install 不把那边的换成这边的（只打出来的、真装的都拒，报 2）。"""
    old_data, why = old_place
    here, path = _record_from(world, tmp_path, old_data)
    before = path.read_bytes()
    fake = _theirs()
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO))
    for flags in (("--yes",), ("--check",), ()):
        code, said = install(here, plan, fake, *flags)
        assert code == 2, said
        _says_cannot_be_found(said, why)
        assert "拒装" in said[-1], said
    _untouched(fake)
    assert fake.validated == [] and path.read_bytes() == before


def test_low4_start_and_status_say_the_old_place_cannot_be_found(world: World, tmp_path: Path, fixed: Path,
                                                                 old_place: tuple[str, str]) -> None:
    """start 不替那边跑（报 2），status 多报一条（要看的）。"""
    old_data, why = old_place
    here, _ = _record_from(world, tmp_path, old_data)
    fake = _theirs()
    code, said = _command(here, fake, "start")
    assert code == 2, said
    _says_cannot_be_found(said, why)
    code, said = _command(here, fake, "status")
    assert code == 1, said
    problems = json.loads(said[0])["problems"]
    assert any(all(word in line for word in GONE_WORDS) and why in line for line in problems), problems
    _untouched(fake)


def test_low4_once_the_old_tasks_are_taken_off_install_goes_on(world: World, tmp_path: Path, files: dict[str, Path],
                                                               fixed: Path, old_place: tuple[str, str]) -> None:
    """钉着：照那一句做了（原来那几条在任务计划程序里手动删掉了），原来那边照旧找不到，这边照新装上；向量服务那一条不碰。"""
    old_data, _ = old_place
    here, _ = _record_from(world, tmp_path, old_data)
    fake = FakeScheduler(other_task())
    code, said = install(here, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
    assert code == 0, said
    mine = source_for(here.data_dir)  # type: ignore[arg-type]
    assert {name: task.source for name, task in fake.tasks.items()} == {"javmem-embed": "", "round": mine, "patrol": mine}


@pytest.mark.parametrize("command", ["remove", "install"])
def test_low4_data_dir_gone_with_its_drive_and_parent_there_is_still_moved(world: World, tmp_path: Path,
                                                                           files: dict[str, Path], fixed: Path,
                                                                           command: str) -> None:
    """钉着：盘在、上一层在，只是原来那个数据目录不在了：照旧当搬过来的（remove 拿掉，install 照这边的换掉）。"""
    (tmp_path / "old-place").mkdir()
    here, _ = _record_from(world, tmp_path, str(tmp_path / "old-place" / "data"))
    fake = _theirs()
    if command == "remove":
        code, said = _command(here, fake, "remove")
        assert code == 0, said
        assert sorted(fake.deleted) == ["patrol", "round"] and set(fake.tasks) == {"javmem-embed"}
    else:
        code, said = install(here, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")
        assert code == 0, said
        mine = source_for(here.data_dir)  # type: ignore[arg-type]
        assert {name: task.source for name, task in fake.tasks.items()} == {"javmem-embed": "", "round": mine,
                                                                          "patrol": mine}
    assert any("搬过来、恢复过来的" in line for line in said), said


# ---------- 复审第三节第 7 条：读文件夹那段脚本真起 powershell.exe 跑 ----------

CONNECT = "  $svc = New-Object -ComObject Schedule.Service\n  $svc.Connect()\n"  # 脚本开头连任务计划程序的那两行
NO_SCHEDULER = ("schedule.service", "schtasks", "scheduledtask")  # 送去跑的脚本里一个都不许有（不分大小写）
NET = "[System.Runtime.InteropServices.Marshal]::ThrowExceptionForHR({})"  # .NET 那层：照 HRESULT 抛对应的异常
COM = "throw [System.Runtime.InteropServices.COMException]::new('made up {}', {})"  # COM 那层：COM 调用报错的样子
NOT_FOUND = {  # “找不到”：都要回“没有这个文件夹”
    "net-file": NET.format(-2147024894),  # 0x80070002 找不到文件
    "net-path": NET.format(-2147024893),  # 0x80070003 找不到路径
    "com-file": COM.format("file", -2147024894),
    "com-path": COM.format("path", -2147024893),
    # 真经过 COM：WScript.Shell 读 HKCU 底下没有的键（只读），给的就是 0x80070002
    "com-object-file": "(New-Object -ComObject WScript.Shell).RegRead('HKCU\\Software\\javmem-test-no-such-key-412345\\x')",
}
FAILS = {  # 别的错：照错报（报出来的那一句里认得出是哪一个）
    "net-denied": (NET.format(-2147024891), "0x80070005"),  # 拒绝访问
    "com-denied": (COM.format("denied", -2147024891), "made up denied"),
    "com-rpc": (COM.format("rpc", -2147023174), "made up rpc"),  # 0x800706BA：RPC 服务器不可用（一时出错）
    "com-other": (COM.format("other", -2147467259), "made up other"),  # 0x80004005
}
WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="要真起 powershell.exe：只有 Windows 上有")


class FakeServicePowerShell:
    """跑命令的那一层：真起 powershell.exe（系统目录底下那个，和装的时候是同一个），只是脚本开头连任务计划程序的两行换成一个
    编的 $svc：问 GetFolder 时照给的那一句出错。送去跑之前核：只换了那两行、脚本里没有 Schedule.Service 这几个字、只读不改。"""

    def __init__(self, fail: str) -> None:
        self.fail = fail
        self.ran: list[Done] = []

    def __call__(self, script: str, changes: bool) -> Done:
        assert not changes, "只许读文件夹"
        assert script.count(CONNECT) == 1, "脚本开头连任务计划程序的那两行变了：先照着改这里"
        fake = ("  $svc = New-Object PSObject\n"
                "  $svc | Add-Member -MemberType ScriptMethod -Name GetFolder -Value { param($p) " + self.fail + " }\n")
        script = script.replace(CONNECT, fake)
        assert not any(word in script.lower() for word in NO_SCHEDULER), "送去跑的脚本里不许有任务计划程序"
        done = subprocess.run(windows.powershell_argv(script), capture_output=True, check=False, timeout=120,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = Done(done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace"))
        self.ran.append(result)
        return result


def _last_json(done: Done) -> dict[str, object]:
    return json.loads(done.stdout.strip().splitlines()[-1])


@WINDOWS_ONLY
@pytest.mark.parametrize("fail", list(NOT_FOUND.values()), ids=list(NOT_FOUND))
def test_7_not_found_is_no_folder_on_real_powershell(fail: str) -> None:
    shell = FakeServicePowerShell(fail)
    assert WindowsScheduler(shell).list("\\javmem\\") is None
    assert len(shell.ran) == 1 and shell.ran[0].code == 0, shell.ran
    assert _last_json(shell.ran[0]) == {"ok": True, "missing": True, "tasks": []}


@WINDOWS_ONLY
@pytest.mark.parametrize(("fail", "said"), list(FAILS.values()), ids=list(FAILS))
def test_7_other_errors_are_reported_on_real_powershell(fail: str, said: str) -> None:
    shell = FakeServicePowerShell(fail)
    with pytest.raises(SchedulerError) as caught:
        WindowsScheduler(shell).list("\\javmem\\")
    assert said in str(caught.value)
    assert len(shell.ran) == 1 and shell.ran[0].code == 1, shell.ran
    assert _last_json(shell.ran[0]).get("ok") is False


@WINDOWS_ONLY
def test_7_remove_keeps_installed_json_when_real_powershell_cannot_read_the_folder(world: World, tmp_path: Path,
                                                                                  files: dict[str, Path],
                                                                                  fixed: Path) -> None:
    """低 7 那一条测试（在 test_m29_rest.py：test_low7_remove_keeps_installed_json_when_the_folder_cannot_be_read）照真脚本
    走一遍：读文件夹拒绝访问，remove 报 2、只读了一回、installed.json 原样不动、不说清掉了。"""
    fake = FakeScheduler(other_task())
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    path = world.settings.data_dir / "logs" / "schedule" / "installed.json"  # type: ignore[operator]
    before = path.read_bytes()
    shell = FakeServicePowerShell(NET.format(-2147024891))
    code, said = _command(world.settings, WindowsScheduler(shell), "remove")
    assert code == 2 and len(shell.ran) == 1, said
    assert path.read_bytes() == before
    assert any("0x80070005" in line for line in said) and not any("清掉了" in line for line in said), said
