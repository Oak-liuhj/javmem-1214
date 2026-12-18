"""写入互斥。所有可能重写同一账本的操作必须争用同一把锁。"""

from __future__ import annotations

import sys
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

LOCK_FILE = ".write.lock"


class WriteBusy(Exception):
    """这个数据目录已经有一个写账在跑。"""


class WriteLock:
    """一个数据目录同一时间只能有一个 javmem write。锁跟着进程走，进程死了系统会放开。"""

    def __init__(self, directory: Path) -> None:
        """非阻塞地申请目录锁，已有写入者时抛出 WriteBusy。"""
        directory.mkdir(parents=True, exist_ok=True)
        self._handle = open(directory / LOCK_FILE, "a+b")  # noqa: SIM115
        try:
            if sys.platform == "win32":
                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(self._handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._handle.close()
            raise WriteBusy("这个数据目录已经有一个写账在跑") from None

    def close(self) -> None:
        """释放操作系统文件锁，锁文件本身保留以避免并发创建两个锁。"""
        if sys.platform == "win32":
            self._handle.seek(0)
            msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(self._handle, fcntl.LOCK_UN)
        self._handle.close()

    def __enter__(self) -> WriteLock:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
