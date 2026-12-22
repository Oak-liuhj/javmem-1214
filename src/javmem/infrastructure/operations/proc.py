"""起子进程、到点连它底下的子进程一起停（一轮的“前面的程序”、`schedule run` 跑的那条命令都用它）。

- Windows：子进程放进一个新的进程组，到点用系统自带的 `taskkill /T /F` 连它底下的一起停。
- 别的系统：子进程自己一个会话（`start_new_session`），到点给整个进程组发 SIGKILL。
- 起不来（程序找不到、没权限）返回 NOT_STARTED（一个不会是真退出码的数：别的系统上被信号停掉的是 -1 到 -64）；
  到点停掉的返回 None。

**起程序写全路径**（审阅 m29 低 5）：只写名字，Windows 先找正在跑的那个 python.exe 所在的目录、当前目录，再找系统目录、
PATH，放进去一个同名的就跑它。系统自带的（PowerShell、taskkill）照系统目录写全路径（`system_program`：系统目录问
`GetSystemDirectoryW`，不照 `SystemRoot` 这类环境变量，谁都改得了）；不在系统目录底下的（docker）用 `on_path`：只在 PATH
列着、写全了的目录里找，不找当前目录，也不找相对的那几项。
"""

from __future__ import annotations

import ntpath
import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any

NOT_STARTED = -(1 << 20)
WINDOWS_SYSTEM_DIR = "C:\\Windows\\System32"  # 别的系统上没有系统目录：拼给任务计划程序看的那几行（只有测试会拼）照它写
POWERSHELL = "WindowsPowerShell\\v1.0\\powershell.exe"  # 系统目录底下
TASKKILL = "taskkill.exe"


def system_dir() -> str:
    """系统目录：问 Windows（GetSystemDirectoryW）。问不出来的抛 OSError。
    别的系统上是 WINDOWS_SYSTEM_DIR。"""
    if os.name != "nt":
        return WINDOWS_SYSTEM_DIR
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    size = 260
    for _ in range(3):
        buffer = ctypes.create_unicode_buffer(size)
        got = kernel32.GetSystemDirectoryW(buffer, size)
        if got == 0:
            break
        if got < size:  # 放得下：got 是写进去的字数
            return buffer.value
        size = got + 1  # 放不下：got 是要多大
    raise OSError(ctypes.get_last_error(), "问不出系统目录（GetSystemDirectoryW）")  # type: ignore[attr-defined]


def system_program(relative: str) -> str:
    """系统目录底下那个程序的全路径（relative 是在系统目录底下的那一截，比如 taskkill.exe）。"""
    return ntpath.join(system_dir(), relative)


def powershell_exe() -> str:
    """系统目录底下那个 Windows PowerShell（powershell.exe）的全路径。"""
    return system_program(POWERSHELL)


def on_path(name: str, env: Mapping[str, str] | None = None) -> str | None:
    """在 PATH 列着的目录里找这个程序，返回全路径；找不到是 None。只认写全了的目录：空的、`.`、`bin` 这种相对的不找，
    当前目录也不找。Windows 上找 名字.exe（只写名字时系统也只补 .exe：.bat、.cmd 不算）；别的系统上要能执行。
    env 是给那个程序的环境（不给照这个进程的）。"""
    source = os.environ if env is None else env
    value = next((text for key, text in source.items() if key.upper() == "PATH"), "")
    windows = os.name == "nt"
    filename = name if not windows or name.lower().endswith(".exe") else name + ".exe"
    for entry in value.split(os.pathsep):
        entry = entry.strip().strip('"') if windows else entry
        if not entry or not Path(entry).is_absolute():
            continue
        candidate = os.path.join(entry, filename)
        if os.path.isfile(candidate) and (windows or os.access(candidate, os.X_OK)):
            return candidate
    return None


def without_javmem(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """环境里去掉所有 JAVMEM_*（和 backup --push 一样）：付钱的密钥、图的密码、数据目录都不给。"""
    source = os.environ if env is None else env
    return {name: value for name, value in source.items() if not name.startswith("JAVMEM_")}


def kill_tree(child: subprocess.Popen[Any]) -> None:
    """连子进程底下的一起停。停不掉的不报：调用的人照“到点了”记。"""
    if child.poll() is not None:
        return
    try:
        if os.name == "nt":  # 系统目录底下那个 taskkill（写全路径）；问不出系统目录的（OSError）照下面只停它自己
            subprocess.run(
                [system_program(TASKKILL), "/PID", str(child.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=60,
            )
        else:
            os.killpg(child.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        child.kill()
    except OSError:
        pass
    try:
        child.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def run_tree(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | Path | None = None,
    timeout: float | None = None,
    stdout: IO[Any] | int | None = None,
    stderr: IO[Any] | int | None = None,
) -> int | None:
    """跑一个子进程，等它完：返回退出码；起不来返回 NOT_STARTED；到点（timeout 秒）连它底下的一起停，返回 None。
    stdout、stderr 不给就照这个进程的（输出直接进同一个地方，计划任务跑时就是日志）。"""
    options: dict[str, Any] = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        child = subprocess.Popen(
            list(argv),
            env=None if env is None else dict(env),
            cwd=None if cwd is None else str(cwd),
            stdout=stdout,
            stderr=stderr,
            **options,
        )
    except OSError:
        return NOT_STARTED
    try:
        return child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(child)
        return None
    except BaseException:  # 自己被打断（Ctrl+C、被停）：子进程也别留着
        kill_tree(child)
        raise
