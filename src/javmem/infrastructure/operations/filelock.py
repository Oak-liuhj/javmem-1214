"""文件锁（跟着进程走，进程死了系统会放开）：Windows 锁一个字节（msvcrt.locking），别处 flock。

拿不到不等、抛 OSError；谁拿哪个文件、拿不到抛什么、等不等，各处自己定。以前各处各写一份 msvcrt、fcntl：减肥块 5 把
主包 8 处（graph.sync、intake、preb_pick、结果库、写账、release 的软变化锁、schedule.runlog、soft.verdicts）、
额外那一份 3 处（drill.common、mailimport，还有块 6 搬过去的 side.store）并成这一份；块 6 再并了 backup.py 的 store_lock、
staging_lock，query/qalog.py 的 _locked（提速的地盘）。锁哪个文件、哪个字节照旧（备份锁和抽取锁是同一把，tests/test_backup.py
钉着）。
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

if sys.platform == "win32":
    import msvcrt
else:  # pragma: no cover
    import fcntl


def lock(handle: IO[bytes], byte: int = 0) -> None:
    """拿住 handle（"a+b" 开的锁文件）：Windows 锁第 byte 个字节，别处 flock 整个文件。拿不到抛 OSError，不等。"""
    if sys.platform == "win32":
        handle.seek(byte)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock(handle: IO[bytes], byte: int = 0) -> None:
    """放开 lock 拿的那一把（同一个字节）。"""
    if sys.platform == "win32":
        handle.seek(byte)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:  # pragma: no cover
        fcntl.flock(handle, fcntl.LOCK_UN)


def take(path: Path, busy: BaseException) -> IO[bytes]:
    """开着 path（"a+b"）拿住它（第 0 个字节），回开着的文件，拿着锁、用完交给 give；拿不到就关掉、抛 busy。"""
    handle = open(path, "a+b")  # noqa: SIM115 - 锁要一直拿着，give 才关
    try:
        lock(handle)
    except OSError:
        handle.close()
        raise busy from None
    return handle


def give(handle: IO[bytes]) -> None:
    """放开 take 拿的锁、关掉文件。"""
    unlock(handle)
    handle.close()


@contextmanager
def held(path: Path, busy: BaseException, byte: int = 0) -> Iterator[None]:
    """拿着 path 这把锁（"a+b" 开着、第 byte 个字节）做一段，做完放开；拿不到抛 busy（各处自己的“已经有一个在跑”）。"""
    with open(path, "a+b") as handle:
        try:
            lock(handle, byte)
        except OSError:
            raise busy from None
        try:
            yield
        finally:
            unlock(handle, byte)
