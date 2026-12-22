"""m29 复审以后修（D248 按时跑），schedule 这一半的两条（壬）。任务计划程序一律用假的，测试里一回都不碰这台电脑真的计划任务；
路径、账户、来源的指纹都是编的。

- 复审低 4（原来那份所在的地方一时找不到，不算搬走）：认这个的在额外那一份（javmem.interfaces.operations.moved，D314 ③），那几条测试跟着搬进了
  tests/extra/test_m29_recheck_schedule_moved.py。
- 复审第三节第 7 条：读文件夹那段脚本（`_list_script`）在 Windows 上真跑一遍：起的是系统目录底下那个 powershell.exe，只是开头连
  任务计划程序的那两行换成一个编的对象，送去跑之前先核脚本里没有 Schedule.Service 这几个字；“找不到”（0x80070002、0x80070003）
  回“没有”，拒绝访问和别的错照错报，remove 碰上读不了的不清 installed.json。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

import pytest
from helpers import World
from test_schedule import FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401

from javmem.application.operations.schedule import windows
from javmem.application.operations.schedule.windows import Done, SchedulerError, WindowsScheduler
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import Settings

TWO = "\n  round: {at: '06:30', budget: 300000}\n  patrol: {at: '08:45'}\n"


# ---------- 跑一条 schedule 命令（复审低 4 那几条搬进了 tests/extra，第 7 条也用它） ----------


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
