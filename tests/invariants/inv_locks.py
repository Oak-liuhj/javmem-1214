"""第 4 块（锁的先后）用的记录器：在系统那一层记下每一次拿锁、放锁、写账本。

拿锁全走两个系统调用：msvcrt.locking（Windows），fcntl.flock（别的机器）。这里把这两个换成先记一笔再照做的，记下锁文件的
路径和锁的是第几个字节，换成锁的名字（LOCKS，认不出的报错）；账本连接换成 sqlite3 那一层的子类，每次提交（COMMIT、事务外
直接写的一句）记一笔，带着那一刻拿着哪几把锁。不碰 javmem 自己的函数名（减肥那边正在把十几份拿锁的代码并成一份）。
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

# 锁文件的路径（斜杠写法）→ 锁的名字。新加的锁照这里登记，认不出的测试会报。
LOCKS: list[tuple[str, re.Pattern[str]]] = [
    ("收件", re.compile(r"/\.intake\.lock$")),
    ("写账", re.compile(r"/\.write\.lock$")),
    ("结果库", re.compile(r"/l3\.lock$")),
    ("软变化", re.compile(r"/soft\.lock$")),
    ("主图", re.compile(r"/\.graph-[^/]+\.lock$")),
    ("一轮", re.compile(r"/\.cycle\.lock$")),
    ("暂存", re.compile(r"/\.javmem-backup\.lock$")),
    ("支线", re.compile(r"/\.side\.lock$")),
    ("计划任务", re.compile(r"/logs/schedule/\.[^/]+\.lock$")),
    ("向量服务", re.compile(r"/javmem-embedding\.lock$")),
    ("问答日志清单", re.compile(r"/logs/query-log-files\.json\.lock$")),  # 有哪几本问答日志的那一份
    ("问答日志", re.compile(r"/logs/[^/]+\.lock$")),  # 每一本问答日志各一把
    ("邮件导入", re.compile(r"\.lock$")),  # 最后兜底的不算数：认到这里的测试会报（邮件导入不在这一块走）
]


def lock_name(path: str) -> str:
    for name, pattern in LOCKS[:-1]:
        if pattern.search(path):
            return name
    return f"认不出的锁：{path}"


@dataclass
class Event:
    kind: str  # take（拿到了）、busy（拿不到）、give（放开）、write（账本提交）、block（用了会等的拿法）
    name: str
    held: tuple[str, ...]  # 这一刻已经拿着的（按拿的先后）
    path: str = ""  # 锁文件（写账本的是空的）


@dataclass
class Recorder:
    events: list[Event] = field(default_factory=list)
    held: dict[tuple[str, int], str] = field(default_factory=dict)  # (路径, 第几个字节) → 名字，按拿的先后

    def names(self) -> tuple[str, ...]:
        return tuple(self.held.values())

    def taken(self) -> list[Event]:
        return [one for one in self.events if one.kind == "take"]


RECORDER: Recorder | None = None


def path_of(fd: int) -> str:
    """这个文件描述符打开的是哪个文件（斜杠写法）。"""
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        handle = msvcrt.get_osfhandle(fd)
        buffer = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetFinalPathNameByHandleW(wintypes.HANDLE(handle), buffer, 32768, 0)
        found = buffer.value[:size] if size else f"fd{fd}"
        return found.removeprefix("\\\\?\\").replace("\\", "/")
    return os.readlink(f"/proc/self/fd/{fd}")


def _fd(target: object) -> int:
    return target if isinstance(target, int) else target.fileno()  # type: ignore[attr-defined]


class LedgerConnection(sqlite3.Connection):
    """账本连接（数据目录 ledger/ 底下的 .db）：每次提交记一笔“写账本”，带着那一刻拿着的锁。"""

    ledger = False

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:  # type: ignore[override]
        words = sql.split(None, 1)
        head = words[0].upper() if words else ""
        if RECORDER is not None and self.ledger and (head == "COMMIT" or head in {"INSERT", "UPDATE", "DELETE", "REPLACE"}
                                                       and not self.in_transaction):
            RECORDER.events.append(Event("write", "账本", RECORDER.names()))
        return super().execute(sql, *args)


@contextmanager
def recording() -> Iterator[Recorder]:
    """这一段里拿锁、放锁、写账本都记下来。"""
    global RECORDER
    recorder = Recorder()
    saved: list[tuple[object, str, object]] = []

    def note_take(fd: int, ok: bool) -> None:
        key = (path_of(fd), os.lseek(fd, 0, os.SEEK_CUR))
        name = lock_name(key[0])
        recorder.events.append(Event("take" if ok else "busy", name, recorder.names(), key[0]))
        if ok:
            recorder.held[key] = name

    def note_give(fd: int) -> None:
        key = (path_of(fd), os.lseek(fd, 0, os.SEEK_CUR))
        name = recorder.held.pop(key, None) or recorder.held.pop(next((one for one in recorder.held if one[0] == key[0]), key), None)
        recorder.events.append(Event("give", name or lock_name(key[0]), recorder.names(), key[0]))

    if sys.platform == "win32":
        import msvcrt

        real_locking = msvcrt.locking

        def locking(fd: int, mode: int, nbytes: int) -> None:
            if mode == msvcrt.LK_UNLCK:
                note_give(fd)
                return real_locking(fd, mode, nbytes)
            if mode not in (msvcrt.LK_NBLCK, msvcrt.LK_NBRLCK):
                recorder.events.append(Event("block", lock_name(path_of(fd)), recorder.names()))
            try:
                real_locking(fd, mode, nbytes)
            except OSError:
                note_take(fd, False)
                raise
            note_take(fd, True)

        saved.append((msvcrt, "locking", real_locking))
        msvcrt.locking = locking  # type: ignore[assignment]
    else:
        import fcntl

        real_flock = fcntl.flock

        def flock(target: object, operation: int) -> None:
            fd = _fd(target)
            if operation & fcntl.LOCK_UN:
                note_give(fd)
                return real_flock(target, operation)
            if not operation & fcntl.LOCK_NB:
                recorder.events.append(Event("block", lock_name(path_of(fd)), recorder.names()))
            try:
                real_flock(target, operation)
            except OSError:
                note_take(fd, False)
                raise
            note_take(fd, True)

        saved.append((fcntl, "flock", real_flock))
        fcntl.flock = flock  # type: ignore[assignment]

    real_connect = sqlite3.connect

    def connect(database: object, *args: object, **kwargs: object) -> sqlite3.Connection:
        text = str(database).replace("\\", "/")
        if "factory" in kwargs or not re.search(r"/ledger/[^/]+\.db$", text):
            return real_connect(database, *args, **kwargs)
        conn = real_connect(database, *args, factory=LedgerConnection, **kwargs)
        conn.ledger = True  # type: ignore[attr-defined]
        return conn

    saved.append((sqlite3, "connect", real_connect))
    sqlite3.connect = connect  # type: ignore[assignment]
    RECORDER = recorder
    try:
        yield recorder
    finally:
        RECORDER = None
        for owner, name, value in saved:
            setattr(owner, name, value)
