"""隐式不变量第 8 块：收件断电（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩（packet-spec 第 8 节、intake.py 的说明、收件笔记第 1–3 条）：一个包不管收几次、断在哪一步，最后正好一份：账上一行现行
（替换的旧版本一行旧的），原文句只属于现行那一版；归档里是只读的、指纹对得上；收件目录里的文件要么留着等下一轮，要么进
归档、跳过的、拒收的，不会悄悄没了；该有的提醒都在。

怎么证：在最底下数“动作”——改名、删文件、建目录、改只读、开文件写、账本提交（事务的 COMMIT，事务外直接写的一句）——
不挂在收件自己的函数名上。到第 k 个动作以前抛“断电”（BaseException，收件里的 except Exception 接不住），像进程死了一样把
它开着的文件、账本连接都关掉（没提交的事务回滚），再照常跑两遍收件（深的那一档三遍），和没断过的那一份逐项比：账上每个包的状态、指纹、
归档路径、原文句；没解决的提醒；收件、归档、跳过的、拒收的目录里每个文件的指纹和只读位。

每一种场景的每一个动作前都断一次（平时）；深的那一档再断两次：第一遍断在 k，恢复的头一遍又断在 j，k × j 全走。

已知的两处不算破：坏包挪进 failed/ 以后、写说明（.error.txt）以前断了，说明就没了——intake.py 那一段的注释写明了，巡检的
failed_without_note 会报。带明文密钥的坏包、被跳过的旧版本，断在挪走以后、写提醒以前，提醒就丢了——体检 A24，钉在最下面的
预期失败里。
"""

from __future__ import annotations

import builtins
import gc
import hashlib
import io
import os
import shutil
import sqlite3
import stat
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World, build_packet
from inv_scope import FULL

MOMENT = datetime(2031, 3, 7, 23, 40, tzinfo=SHANGHAI)


class PowerCut(BaseException):
    """断电。BaseException：收件里的 except Exception 接不住。"""


class Cutter:
    """数动作，到第 cut_at 个（从 1 数起）以前抛 PowerCut；cut_at 是 None 的只数不断。"""

    def __init__(self, cut_at: int | None) -> None:
        self.cut_at = cut_at
        self.count = 0
        self.files: weakref.WeakSet = weakref.WeakSet()
        self.ledgers: weakref.WeakSet = weakref.WeakSet()

    def tick(self) -> None:
        self.count += 1
        if self.cut_at is not None and self.count == self.cut_at:
            raise PowerCut

    def die(self) -> None:
        """进程死了：开着的文件、账本连接都关掉（没提交的事务跟着回滚，文件锁跟着放开）。"""
        for conn in list(self.ledgers):
            try:
                conn.close()
            except sqlite3.Error:
                pass
        for handle in list(self.files):
            try:
                handle.close()
            except OSError:
                pass
        gc.collect()


CUTTER: Cutter | None = None
WRITES = {"INSERT", "UPDATE", "DELETE", "REPLACE"}


class CutConnection(sqlite3.Connection):
    """账本连接：提交（COMMIT）、事务外直接写的一句，算一个动作。"""

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:  # type: ignore[override]
        words = sql.split(None, 1)
        head = words[0].upper() if words else ""
        if CUTTER is not None and (head == "COMMIT" or head in WRITES and not self.in_transaction):
            CUTTER.tick()
        return super().execute(sql, *args)


def writing(mode: str) -> bool:
    return any(flag in mode for flag in "wax+")


@contextmanager
def counted(cut_at: int | None) -> Iterator[Cutter]:
    """这一段里的动作都数（断）：换的是 os、io、sqlite3 那一层，不碰 javmem 自己的函数。"""
    global CUTTER
    cutter = Cutter(cut_at)
    real = {name: getattr(os, name) for name in ("replace", "rename", "remove", "unlink", "chmod", "mkdir", "rmdir")}
    real_open, real_io_open, real_os_open, real_connect = builtins.open, io.open, os.open, sqlite3.connect

    def action(name: str) -> Callable[..., object]:
        def wrapped(*args: object, **kwargs: object) -> object:
            cutter.tick()
            return real[name](*args, **kwargs)
        return wrapped

    def opened(opener: Callable[..., object]) -> Callable[..., object]:
        def wrapped(file: object, mode: str = "r", *args: object, **kwargs: object) -> object:
            if writing(mode):
                cutter.tick()
            handle = opener(file, mode, *args, **kwargs)
            try:
                cutter.files.add(handle)
            except TypeError:
                pass
            return handle
        return wrapped

    def os_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            cutter.tick()
        return real_os_open(path, flags, *args, **kwargs)

    def connect(*args: object, **kwargs: object) -> sqlite3.Connection:
        kwargs.setdefault("factory", CutConnection)
        conn = real_connect(*args, **kwargs)
        cutter.ledgers.add(conn)
        return conn

    patches = [(os, name, action(name)) for name in real]
    patches += [(builtins, "open", opened(real_open)), (io, "open", opened(real_io_open)), (os, "open", os_open),
                (sqlite3, "connect", connect)]
    saved = [(owner, name, getattr(owner, name)) for owner, name, _ in patches]
    for owner, name, value in patches:
        setattr(owner, name, value)
    CUTTER = cutter
    try:
        yield cutter
    finally:
        CUTTER = None
        for owner, name, value in saved:
            setattr(owner, name, value)


# ---------- 场景、照样子比 ----------

def body(*lines: str) -> str:
    return "## 原话 · 2031-03-07 10:30–10:59\n" + "".join(f"- [10:{30 + n:02d}] {line}\n" for n, line in enumerate(lines))


def packet(**fields: object) -> str:
    return build_packet(stamp="2031-03-07_2330", created_at="2031-03-07T23:30:00+08:00", covers_from="2031-03-07T00:00:00+08:00",
                        covers_to="2031-03-07T23:30:00+08:00", **fields)


GOOD = packet(body=body("我：样品 3 箱今天到了。", "desk-bot：好的。"))
SECOND = packet(revision=2, body=body("我：样品 3 箱今天到了。", "我：改成 4 箱。"))
BAD = packet(drop=("covers_to",), body=body("我：这一包少了一样东西。"))
SECRET = packet(body=body("我：测试账号的密码：Zq7v-Lm42-Rt9x 先别外传。"))
OTHER = build_packet(stamp="2031-03-08_2330", created_at="2031-03-08T23:30:00+08:00", covers_from="2031-03-08T00:00:00+08:00",
                     covers_to="2031-03-08T23:30:00+08:00", body=body("我：第二天的一句。"))
BAD_SECRET = packet(drop=("covers_to",), body=body("我：测试账号的密码：Zq7v-Lm42-Rt9x，这一包少了一样东西。"))
OLD_SECRET = packet(body=body("我：测试账号的密码：Zq7v-Lm42-Rt9x 先别外传。"), revision=1)

# 场景名 → (收件以前已经收好的几包, 这一轮放进收件目录的几包)
SCENES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "新包": ((), (GOOD,)),
    "换旧版本": ((GOOD,), (SECOND,)),
    "坏包": ((), (BAD,)),
    "同一版又来一遍": ((GOOD,), (GOOD,)),
    "带明文密钥的包": ((), (SECRET,)),
    "一好一坏一起到": ((), (OTHER, BAD)),
}
KNOWN_SCENES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {  # 体检 A24：断在挪走以后、写提醒以前，提醒丢了
    "带密钥的坏包": ((), (BAD_SECRET,)),
    "带密钥的旧版本被跳过": ((SECOND,), (OLD_SECRET,)),
}


def files_of(data: Path) -> list[tuple[str, str, bool]]:
    """收件、归档（含跳过的、冲突的）、拒收的目录里每个文件：相对路径、指纹、能不能写。"""
    found = []
    for folder in ("inbox", "archive", "failed"):
        root = data / folder
        if root.exists():
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    writable = bool(path.stat().st_mode & stat.S_IWRITE)
                    found.append((path.relative_to(data).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest(), writable))
    return found


def picture(world: World) -> dict[str, object]:
    """这一刻收件留下的样子。时钟停在 MOMENT，账上的时刻也一样，一起比。提醒只比种类、包、内容、解没解决。"""
    conn = sqlite3.connect(f"{world.settings.library('prod').db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        packets = conn.execute("SELECT packet_id, revision, source, state, content_hash, archive_path, inbox_path, extraction,"
                               " partitions, sensitive, privacy, received_at, superseded_at FROM packets ORDER BY 1, 2").fetchall()
        sentences = conn.execute("SELECT packet_id, revision, COUNT(*), group_concat(text, '|') FROM"
                                 " (SELECT * FROM raw_sentences ORDER BY id) GROUP BY 1, 2 ORDER BY 1, 2").fetchall()
        warnings = conn.execute("SELECT kind, packet_id, revision, detail, resolved_at IS NULL FROM patrol_warnings"
                                " ORDER BY 1, 2, 3, 4").fetchall()
    finally:
        conn.close()
    return {"packets": packets, "sentences": sentences, "warnings": warnings, "files": files_of(world.data)}


def without_error_notes(found: dict[str, object]) -> dict[str, object]:
    """拒收目录里的说明文件不算：坏包挪进 failed/ 以后、写说明以前断的，说明就没了（intake.py 的注释写明了，巡检报）。"""
    return {**found, "files": [one for one in found["files"] if not one[0].endswith(".error.txt")]}


def archive_problems(world: World) -> list[str]:
    """不看比不比得上，单看这一份对不对：账上有归档路径的每一包，归档里那个文件在、只读、指纹和账上登记的一样；
    现行的每个包号正好一行。"""
    from javmem.domain.intake.packet import content_hash

    found = []
    current: dict[str, int] = {}
    for packet_id, revision, _, state, digest, archive_path, *_ in picture(world)["packets"]:
        current[packet_id] = current.get(packet_id, 0) + (state == "current")
        if archive_path is None:
            continue
        path = world.data / archive_path
        if not path.is_file():
            found.append(f"{packet_id} 第 {revision} 版：归档里没有 {archive_path}")
        elif path.stat().st_mode & stat.S_IWRITE or content_hash(path.read_bytes()) != digest:
            found.append(f"{packet_id} 第 {revision} 版：归档里那个文件不是只读的，或者指纹对不上")
    found += [f"{packet_id} 现行的有 {n} 行" for packet_id, n in current.items() if n > 1]
    return found


def setup(base: World, root: Path, before: tuple[str, ...], incoming: tuple[str, ...]) -> Path:
    """搭场景，存一份数据目录：以前的几包先收好，这一轮的放进收件目录（还没收）。"""
    data = root / "start"
    data.mkdir(parents=True)
    world = moved(base, data)
    for library in ("prod", "test"):  # 两本账本先建好：建账本、升版断在哪一句是第 1 块的事，这里只数收件自己的动作
        world.ledger(library).close()
    for one in before:
        world.drop("inbox/desk-bot", one)
        world.intake()
    for one in incoming:
        world.drop("inbox/desk-bot", one)
    return data


def moved(base: World, data: Path) -> World:
    return World(data, replace(base.settings, data_dir=data)).at(MOMENT)


def fresh(base: World, start: Path, root: Path, name: str) -> World:
    target = root / name
    shutil.copytree(start, target)
    return moved(base, target)


def settle(world: World, times: int = 3 if FULL else 2) -> None:
    for _ in range(times):
        world.intake()


def check_scene(base: World, root: Path, before: tuple[str, ...], incoming: tuple[str, ...], *, twice: bool,
                first_only: bool = False) -> list[str]:
    """一个场景：每个动作前断一次（twice：再在恢复的头一遍断一次），和没断过的比，回不一样的那几处。"""
    start = setup(base, root, before, incoming)
    clean = fresh(base, start, root, "clean")
    with counted(None) as cutter:
        clean.intake()
    total = cutter.count
    settle(clean, 2)
    want = picture(clean)
    problems = archive_problems(clean)  # 没断过的那一份自己先得对；断过的和它一样，也就都对
    assert total > 3, "动作太少，这个场景什么都没证"
    for first in range(1, total + 1):
        seconds = range(1, total + 1) if twice else [None]
        for second in seconds:
            world = fresh(base, start, root, f"cut-{first}-{second}")
            with counted(first) as cutter:
                try:
                    world.intake()
                except PowerCut:
                    pass
                cutter.die()
            if second is not None:
                with counted(second) as cutter:
                    try:
                        world.intake()
                    except PowerCut:
                        pass
                    cutter.die()
            settle(world)
            got, wanted = without_error_notes(picture(world)), without_error_notes(want)
            if got != wanted:
                differs = [key for key in wanted if got[key] != wanted[key]]
                problems.append(f"断在第 {first} 个动作{f'、恢复时第 {second} 个' if second else ''}：{differs} 和没断过的不一样")
            shutil.rmtree(world.data, ignore_errors=True)
            if problems and first_only:
                return problems
    return problems


@pytest.mark.parametrize("scene", sorted(SCENES) if FULL else ["新包", "一好一坏一起到"])
def test_one_cut_anywhere_leaves_exactly_one_copy(world: World, tmp_path: Path, scene: str) -> None:
    before, incoming = SCENES[scene]
    problems = check_scene(world, tmp_path, before, incoming, twice=False)
    assert not problems, problems[:5]


@pytest.mark.skipif(not FULL, reason="断两次是深的那一档（JAVMEM_INVARIANTS=full）")
@pytest.mark.parametrize("scene", sorted(SCENES))
def test_two_cuts_anywhere_leave_exactly_one_copy(world: World, tmp_path: Path, scene: str) -> None:
    before, incoming = SCENES[scene]
    problems = check_scene(world, tmp_path, before, incoming, twice=True)
    assert not problems, problems[:5]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-8-1（体检 A24）：带明文密钥的坏包、被跳过的旧版本，断在挪走以后、写提醒以前，"
                                       "那一条“有明文密钥”的提醒就丢了。见《隐式不变量-找到的反例》")
@pytest.mark.parametrize("scene", sorted(KNOWN_SCENES))
def test_secret_warning_survives_a_cut(world: World, tmp_path: Path, scene: str) -> None:
    before, incoming = KNOWN_SCENES[scene]
    problems = check_scene(world, tmp_path, before, incoming, twice=False, first_only=not FULL)
    assert not problems, problems[:5]
