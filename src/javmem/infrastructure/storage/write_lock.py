"""写入互斥。所有可能重写同一账本的操作必须争用同一把锁。"""

from __future__ import annotations

from pathlib import Path

from javmem.infrastructure.operations.filelock import give, take

LOCK_FILE = ".write.lock"


class WriteBusy(Exception):
    """这个数据目录已经有一个写账在跑。"""


class WriteLock:
    """一个数据目录同一时间只能有一个 javmem write。锁跟着进程走，进程死了系统会放开。"""

    def __init__(self, directory: Path) -> None:
        """非阻塞申请目录锁；争用时报告写入忙。"""
        directory.mkdir(parents=True, exist_ok=True)
        self._handle = take(directory / LOCK_FILE, WriteBusy("这个数据目录已经有一个写账在跑"))

    def close(self) -> None:
        """释放当前目录的写入锁。"""
        give(self._handle)

    def __enter__(self) -> WriteLock:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
