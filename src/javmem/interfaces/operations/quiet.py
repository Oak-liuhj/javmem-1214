"""计划任务里没有窗口的那一层（Windows）：`pythonw.exe -m javmem.interfaces.operations.quiet --log 文件 -- 启动脚本那一行`。

- 起启动脚本那一行，不给它开控制台窗口（`CREATE_NO_WINDOW`：它和它底下的程序都没有窗口），标准输入给空的。
- 它打的字记进 `--log`（启动脚本自己出错、javmem 根本没起来时，只有这里看得到），开头一行几点起了什么，最后一行退出码。
  文件过了 1 MB 只留最后 256 KB。
- 等它完，退出码照传回去：任务计划程序的“上次运行结果”就是它。起不来的返回 127。
- pythonw 没有标准输出：这里什么都不打印；不读 JAVMEM_*，也不 import javmem 别的东西。
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime

_LOG_OPTION_FIELDS = 2


MAX_BYTES = 1024 * 1024
KEEP_BYTES = 256 * 1024
CANNOT_START = 127


def _trim(path: str) -> None:
    try:
        if os.path.getsize(path) <= MAX_BYTES:
            return
        with open(path, "rb") as handle:
            handle.seek(-KEEP_BYTES, os.SEEK_END)
            tail = handle.read()
        with open(path, "wb") as handle:
            handle.write(tail)
    except OSError:
        pass


def _note(handle: object, text: str) -> None:
    if handle is None:
        return
    try:
        handle.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {text}\n".encode("utf-8"))  # type: ignore[attr-defined]
        handle.flush()  # type: ignore[attr-defined]
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    log: str | None = None
    if len(args) >= _LOG_OPTION_FIELDS and args[0] == "--log":
        log, args = args[1], args[2:]
    if args[:1] == ["--"]:
        args = args[1:]
    if not args:
        return 2
    handle = None
    if log:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(log)), exist_ok=True)
            _trim(log)
            handle = open(log, "ab")  # noqa: SIM115 - 一直开到子进程完
        except OSError:
            handle = None
    _note(handle, f"起：{subprocess.list2cmdline(args)}")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        target = handle if handle is not None else subprocess.DEVNULL
        code = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=target, stderr=target, creationflags=flags, check=False
        ).returncode
    except OSError as error:
        _note(handle, f"起不来：{type(error).__name__}")
        code = CANNOT_START
    _note(handle, f"完：退出码 {code}")
    if handle is not None:
        try:
            handle.close()
        except OSError:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
