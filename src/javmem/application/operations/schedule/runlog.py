"""计划任务里实际跑的那一行：`javmem schedule run --name 名字 [--log-dir 目录] [--keep-days N] [--timeout-minutes M]
[--busy-retry-minutes R] [--json-out] -- 跑哪一条 javmem 命令…`。五件事：

1. 拿这一条自己的锁（日志目录的 `.名字.lock`，进程死了系统会放开）：同一条不会两个一起跑，手动跑的同一条也算；拿不到退出码 3，
   只记一笔“让开了”（`busy_at`；上一回的记录不动：那一条正在跑的那一个会记它自己的）。
2. 日志 `日志目录/名字/日子.log`：一天一个文件，每回接着往后写。开头一行几点、跑什么，最后一行退出码、用了多久。
   `--json-out`（巡检）另把标准输出存成 `日志目录/名字/日子-时分秒.json`。
3. 起子进程 `javmem 参数…`（同一个解释器；环境照这个进程的：启动脚本读进来的设置、密钥都在，不写进命令行），输出都进日志；
   到了时限（`--timeout-minutes`）还没完，连它底下的子进程一起停，记成 5。那条命令退出码 3（忙：一轮、备份、手动跑的拿着收件、
   写账、结果库的锁），又给了 `--busy-retry-minutes`，就隔一会儿再跑一回（头一回等 1 分钟，以后一回比一回长一倍，最长 10 分钟），
   一直试到开始以后这么多分钟：最后一回最晚在那时候起，每一回都照样最多跑 `--timeout-minutes` 分钟（留够跑完的时间），所以这一条
   一共最多 R 加 M 分钟。每试一回日志里记一行；只有退出码 3 才再试，别的照原样交回。再试的那几回（第 2 回起）给那条命令的环境里
   加 `JAVMEM_SCHEDULE_RETRY`（RETRY_ENV），值只是第几回，别的照这个进程的；头一回没有它（外面带进来的也去掉）。javmem cycle
   照它认自己是不是再试的那一回：只有再试的那一回，上一回让开前刚跑成的前面的程序才不再跑（复审第三回低 1）。
4. 记一笔 `日志目录/status.json`：开始时记“在跑”，每试一回记第几回、忙了几回、等了多久，完了记几点完、退出码、日志在哪，
   留最近 RECENT 回（先写旁边再换上；几条同时完的拿一把小锁排着写）。
5. 清旧日志：这一条的目录底下 `--keep-days` 天以前、自己写的那两种名字（`日子.log`、`日子-时分秒.json`，照写的时候的格式核）删掉；
   别的名字（launcher.log、别人放的）一个不动，别的目录不碰；这一条的目录是链接、联接的，一个都不删，也不顺着进去。

日志目录不写是 `数据目录/logs/schedule/`。退出码就是那条命令的（再试过的是最后一回的）；到点停掉的、起不来的是 5，拿不到锁的是 3。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from javmem.infrastructure.operations.proc import NOT_STARTED, run_tree
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.timeutil import iso

EXIT_BUSY, EXIT_RUNTIME = 3, 5
STATUS_FILE = "status.json"
STATUS_FORMAT = "javmem-schedule-runs/1"
INSTALLED_FILE = "installed.json"
LAUNCHER_LOG = "launcher.log"
RECENT = 10
DEFAULT_KEEP_DAYS = 180
DEFAULT_TIMEOUT_MINUTES = 60.0
BUSY_FIRST_PAUSE = 60.0  # 那条命令忙（退出码 3）：头一回等这么多秒再试，以后一回比一回长一倍
BUSY_MAX_PAUSE = 600.0  # 最长隔这么多秒再试
RETRY_ENV = (
    "JAVMEM_SCHEDULE_RETRY"  # 忙了再试的那几回（第 2 回起）给那条命令的环境里加这一个，值只是第几回：javmem cycle
)
# 照它认自己是不是再试的那一回（复审第三回低 1）
LOG_STAMP = "%Y-%m-%d"  # 日志的名字：日子.log（清旧日志照它核）
JSON_STAMP = "%Y-%m-%d-%H%M%S"  # 巡检另存的：日子-时分秒.json
NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")

Out = Callable[[str], None]
Child = Callable[..., int | None]  # 和 run_tree 一样的参数


FAR_BYTE = 1 << 30  # 锁文件远处的这一个字节（和备份的暂存锁、SQLite 一样）：Windows 上的锁是硬的，锁住第 0 个字节的话，
# 别的进程、别的句柄连读这个空文件都不行，备份拷数据目录时就会卡在它上面


class LockBusy(Exception):
    pass


@contextmanager
def file_lock(path: Path, wait: float = 0.0) -> Iterator[None]:
    """拿一把跟着进程走的锁（进程死了系统会放开）；wait 秒内拿不到抛 LockBusy。锁的是 FAR_BYTE，读这个文件不受影响。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    with open(path, "a+b") as handle:
        while True:
            try:
                if os.name == "nt":
                    handle.seek(FAR_BYTE)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockBusy(str(path)) from None
                time.sleep(0.2)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(FAR_BYTE)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def default_log_dir(settings: Settings) -> Path:
    return settings.require_data_dir() / "logs" / "schedule"


def read_json(path: Path) -> dict[str, object]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


REPLACE_TRIES = 40  # 换上去被挡住时（Windows 上有人正开着那个文件：读的程序、杀毒、索引），隔 0.25 秒再试，最多 10 秒


def write_json_beside(path: Path, value: object) -> None:
    """先写到旁边（.part）再换上去：读的人读不到写了一半的。Windows 上别的程序正开着它时换不上去（PermissionError），
    过一会儿再试；一直换不上的删掉旁边那份，照旧抛出来。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes((json.dumps(value, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(part, path)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                try:
                    part.unlink()
                except OSError:
                    pass
                raise
            time.sleep(0.25)


def record(
    log_dir: Path, name: str, update: Mapping[str, object], *, finished: Mapping[str, object] | None = None
) -> str | None:
    """改 `status.json` 的这一条；finished 给了的另接进最近几回。记不上返回一句话（不算这条命令出错）。"""
    try:
        with file_lock(log_dir / ".status.lock", wait=15):
            old = read_json(log_dir / STATUS_FILE)
            tasks = old.get("tasks") if isinstance(old.get("tasks"), dict) else {}
            assert isinstance(tasks, dict)
            entry = dict(tasks.get(name) or {}) if isinstance(tasks.get(name), dict) else {}
            entry.update(update)
            if finished is not None:
                recent = entry.get("recent") if isinstance(entry.get("recent"), list) else []
                assert isinstance(recent, list)
                entry["recent"] = (recent + [dict(finished)])[-RECENT:]
            tasks[name] = entry
            write_json_beside(log_dir / STATUS_FILE, {"format": STATUS_FORMAT, "tasks": tasks})
    except (LockBusy, OSError) as error:
        return f"{STATUS_FILE} 记不上（{type(error).__name__}）：status 看不到这一回"
    return None


def own_file(name: str) -> bool:
    """是不是 schedule run 自己写的那两种名字（`日子.log`、`日子-时分秒.json`）：照写的时候的格式核，再照它写一遍要一字不差
    （2031-1-1.log、2031-13-45.log 这种不是它写得出来的）。launcher.log、别人放的都不算。"""
    for suffix, stamp in ((".log", LOG_STAMP), (".json", JSON_STAMP)):
        if name.endswith(suffix):
            text = name[: -len(suffix)]
            try:
                moment = datetime.strptime(text, stamp)
            except ValueError:
                return False
            return moment.strftime(stamp) == text
    return False


def linked(path: Path) -> bool:
    """这个目录本身是不是链接、联接（junction）。"""
    return os.path.islink(path) or os.path.isjunction(path)


def prune(task_dir: Path, keep_days: int, now: float | None = None) -> int | None:
    """删掉这一条的目录底下 keep_days 天以前、自己写的日志（`own_file` 认的两种名字）。返回删了几个；这一条的目录是链接、联接的
    一个都不删、也不顺着进去，返回 None。"""
    if linked(task_dir):
        return None
    cutoff = (time.time() if now is None else now) - keep_days * 86400
    removed = 0
    try:
        entries = list(os.scandir(task_dir))
    except OSError:
        return 0
    for entry in entries:
        if not own_file(entry.name) or not entry.is_file(follow_symlinks=False):
            continue
        try:
            if entry.stat(follow_symlinks=False).st_mtime < cutoff:
                os.unlink(entry.path)
                removed += 1
        except OSError:
            continue
    return removed


def _line(handle: object, text: str) -> None:
    handle.write((text + "\n").encode("utf-8"))  # type: ignore[attr-defined]
    handle.flush()  # type: ignore[attr-defined]


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--name", required=True, help="这一条的名字（日志、锁、状态都照它）")
    parser.add_argument("--log-dir", help="日志、状态放哪，默认数据目录的 logs/schedule/")
    parser.add_argument("--keep-days", type=int, default=DEFAULT_KEEP_DAYS, help="日志留几天")
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=DEFAULT_TIMEOUT_MINUTES,
        help="一回最多跑多少分钟，到了连它底下的子进程一起停（记成 5）",
    )
    parser.add_argument(
        "--busy-retry-minutes",
        type=float,
        default=0.0,
        metavar="分钟",
        help="那条命令退出码 3（忙：别的拿着锁）的话，开始以后这么多分钟里隔一会儿再跑一回，每一回照样最多跑 "
        "--timeout-minutes 分钟；不写、写 0 是不再试",
    )
    parser.add_argument("--json-out", action="store_true", help="标准输出另存成 JSON（巡检）")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- 后面是 javmem 的参数")


def busy_retry_seconds(args: argparse.Namespace) -> float:
    """忙了再试的时间（秒）：命令行里没有这个参数的（以前装的、测试拼的参数）是 0，不再试。"""
    minutes = getattr(args, "busy_retry_minutes", None)
    return 0.0 if minutes is None else float(minutes) * 60


def run_task(
    args: argparse.Namespace,
    settings: Settings,
    *,
    out: Out = print,
    child: Child | None = None,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> int:
    """sleep、clock 是忙了再试时等、看钟用的（测试换成假的）。"""
    name = str(args.name)
    if not NAME.fullmatch(name):
        raise ConfigError("--name 只能是小写字母、数字、减号，字母开头")
    command = list(args.command or [])
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise ConfigError("-- 后面要写 javmem 的参数（跑哪一条命令）")
    if args.keep_days < 1:
        raise ConfigError("--keep-days 要大于 0")
    if not args.timeout_minutes > 0:
        raise ConfigError("--timeout-minutes 要大于 0")
    if not 0 <= busy_retry_seconds(args) < float("inf"):
        raise ConfigError("--busy-retry-minutes 要写成 0 或更大的分钟数")
    log_dir = Path(args.log_dir) if args.log_dir else default_log_dir(settings)
    task_dir = log_dir / name
    task_dir.mkdir(parents=True, exist_ok=True)
    child = child or run_tree
    try:
        with file_lock(log_dir / f".{name}.lock"):
            return _run(
                name,
                command,
                args,
                settings,
                log_dir,
                task_dir,
                out,
                child,
                sleep or time.sleep,
                clock or time.monotonic,
            )
    except LockBusy:
        moment = iso(settings.now())
        record(log_dir, name, {"busy_at": moment})
        out(f"schedule run {name}：这一条还有一个在跑，这一回让开（退出码 3）")
        return EXIT_BUSY


def child_env(tries: int) -> dict[str, str] | None:
    """那条命令第几回的环境：照这个进程的（启动脚本读进来的设置、密钥都在，和原来一样），只有 RETRY_ENV 由这里给：第 2 回起是
    第几回（只放这个数）；头一回没有，外面带进来的也去掉。头一回、外面也没带的，返回 None：照原样传下去（复审第三回低 1）。"""
    if tries <= 1 and RETRY_ENV not in os.environ:
        return None
    env = {name: value for name, value in os.environ.items() if name != RETRY_ENV}
    if tries > 1:
        env[RETRY_ENV] = str(tries)
    return env


def _attempt(
    child: Child,
    argv: list[str],
    args: argparse.Namespace,
    task_dir: Path,
    log: object,
    json_path: Path | None,
    env: Mapping[str, str] | None,
) -> tuple[int, bool]:
    """跑一回那条命令：返回（退出码，是不是到了时限）。到点、起不来、被信号停掉的记成 5。env 给了就照它，不给照这个进程的环境。"""
    timeout = float(args.timeout_minutes) * 60
    if json_path is not None:
        with open(json_path, "wb") as stdout:
            code = child(argv, env=env, cwd=task_dir, timeout=timeout, stdout=stdout, stderr=log)
    else:
        code = child(argv, env=env, cwd=task_dir, timeout=timeout, stdout=log, stderr=log)
    if code is None:
        _line(log, f"到了时限（{args.timeout_minutes:g} 分钟）还没完：连它底下的子进程一起停了")
        return EXIT_RUNTIME, True
    if code == NOT_STARTED:
        _line(log, "起不来（解释器找不到？）")
        return EXIT_RUNTIME, False
    if code < 0:  # 别的系统上被信号停掉的
        _line(log, f"被信号 {-code} 停掉了")
        return EXIT_RUNTIME, False
    return code, False


def _run(
    name: str,
    command: list[str],
    args: argparse.Namespace,
    settings: Settings,
    log_dir: Path,
    task_dir: Path,
    out: Out,
    child: Child,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> int:
    started = settings.now()
    log_path = task_dir / f"{started:{LOG_STAMP}}.log"
    json_path = task_dir / f"{started:{JSON_STAMP}}.json" if args.json_out else None
    window = busy_retry_seconds(args)
    shown = "javmem " + " ".join(command)
    problem = record(
        log_dir,
        name,
        {
            "started_at": iso(started),
            "finished_at": None,
            "running": True,
            "pid": os.getpid(),
            "command": command,
            "log": str(log_path),
            "json": str(json_path) if json_path else None,
            "tries": 1,
            "busy_tries": 0,
            "waited_seconds": 0.0,
            "next_try_at": None,
        },
    )
    begin = clock()
    tries, busy, waited, pause = 0, 0, 0.0, BUSY_FIRST_PAUSE
    with open(log_path, "ab") as log:
        _line(
            log,
            f"\n==== {iso(started)} 开始：{shown}"
            + (f"（忙的话开始以后 {window / 60:g} 分钟里隔一会儿再试）" if window else ""),
        )
        if problem:
            _line(log, problem)
        argv = [sys.executable, "-X", "utf8", "-m", "javmem", *command]
        while True:
            tries += 1
            if tries > 1:
                moment = settings.now()
                json_path = task_dir / f"{moment:{JSON_STAMP}}.json" if args.json_out else None
                _line(log, f"==== {iso(moment)} 第 {tries} 回：{shown}")
                record(
                    log_dir, name, {"tries": tries, "json": str(json_path) if json_path else None, "next_try_at": None}
                )
            code, timed_out = _attempt(child, argv, args, task_dir, log, json_path, child_env(tries))
            if code != EXIT_BUSY:
                break
            busy += 1
            left = window - (clock() - begin)
            if left <= 0:
                if window:
                    _line(
                        log, f"第 {tries} 回还是退出码 3（忙）：开始以后 {window / 60:g} 分钟里能再试的都试了，不再试"
                    )
                break
            wait = min(pause, left)
            _line(log, f"第 {tries} 回退出码 3（忙：别的拿着锁）：等 {wait:.0f} 秒再试")
            record(
                log_dir,
                name,
                {
                    "busy_tries": busy,
                    "waited_seconds": round(waited, 1),
                    "next_try_at": iso(settings.now() + timedelta(seconds=wait)),
                },
            )
            sleep(wait)
            waited += wait
            pause = min(pause * 2, BUSY_MAX_PAUSE)
        seconds = clock() - begin
        finished = settings.now()
        tried = f"；试了 {tries} 回（{busy} 回忙），等了 {waited:.0f} 秒" if tries > 1 else ""
        if json_path is not None:
            _line(log, f"JSON 存在 {json_path.name}")
        _line(log, f"==== {iso(finished)} 完：退出码 {code}（{seconds:.1f} 秒）{tried}")
    update: dict[str, object] = {
        "finished_at": iso(finished),
        "running": False,
        "pid": None,
        "exit": code,
        "seconds": round(seconds, 1),
        "timed_out": timed_out,
        "tries": tries,
        "busy_tries": busy,
        "waited_seconds": round(waited, 1),
        "next_try_at": None,
    }
    if code == 0:
        update["last_ok_at"] = iso(finished)
    problem = record(
        log_dir,
        name,
        update,
        finished={
            "started_at": iso(started),
            "exit": code,
            "seconds": round(seconds, 1),
            "tries": tries,
            "waited_seconds": round(waited, 1),
        },
    )
    removed = prune(task_dir, int(args.keep_days))
    out(
        f"schedule run {name}：退出码 {code}（{seconds:.0f} 秒）"
        + (f"，试了 {tries} 回（{busy} 回忙），等了 {waited / 60:.0f} 分钟" if tries > 1 else "")
        + f"，日志 {log_path}"
        + (f"；删了 {removed} 个旧日志" if removed else "")
        + ("；这一条的目录是链接或者联接：不清旧日志" if removed is None else "")
        + (f"；{problem}" if problem else "")
    )
    return code


def last_due(kind: str, at: str | None, day: str | None, now: datetime) -> datetime | None:
    """这一条最近该跑的那一回（不晚于 now）；登录时的没有。"""
    from javmem.application.operations.schedule.plan import DAILY, WEEKDAYS

    if at is None:
        return None
    hour, minute = (int(part) for part in at.split(":"))
    for back in range(8):
        moment = (now - timedelta(days=back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if moment > now:
            continue
        if kind == DAILY or WEEKDAYS[moment.weekday()] == day:
            return moment
    return None
