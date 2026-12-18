"""`javmem schedule`（D248）：把一轮（`javmem cycle`）和提醒、巡检、备份、查版本、登录时起主图注册成这台电脑的计划任务。

- `install --file schedule.yaml`：只打出来（装哪几条、几点、每条跑的整行命令、日志落在哪），什么都不装。加 `--check` 请任务计划
  程序“只核写法、不注册”（`TASK_VALIDATE_ONLY`，一条都不建）；加 `--yes` 才真装。再装一遍就照新的单子换掉，单子里没有了的
  （javmem 装的）拿掉。
- `remove [--name 名字] [--yes]`：拿掉 javmem 装的；不加 `--yes` 只说会拿掉哪几条。
- `status [--json]`：每一条按没按时跑、跑成了没有（loop 的巡检用；见 `javmem.application.operations.schedule.status`）。
- `start --name 名字`：请任务计划程序马上跑一回这一条（装完拿它验一下）。
- `run --name 名字 -- javmem 的参数`：计划任务里实际跑的那一行（日志、锁、状态、到点停，见 `javmem.application.operations.schedule.runlog`）。
- `example`：打一份带说明的 schedule.yaml（路径都是编的）。

**装成什么样（Windows）：** 任务计划程序里 `folder`（默认 `\\javmem\\`）底下一条任务一个名字（round、remind、patrol、backup、
versions、graph-up），跑 `install` 的那个账户、“只在用户登录时运行”、普通权限；不存密码，装的时候不要管理员。跑的是部署的人给的
启动脚本：`启动脚本 schedule run --name 名字 … -- javmem 的参数`，密钥由启动脚本读进进程，命令行里只有路径和数（装的时候核：
命令行里出现了哪个密钥的值就拒装）。正式那份 Python 旁边有 `pythonw.exe` 的，由它不开窗口地起启动脚本、记 launcher.log
（`javmem.interfaces.operations.quiet`）；没有的退回 PowerShell 藏窗口（每回开头会闪一下）。同一条还在跑不起第二个，错过的登录以后补跑一回，
不叫醒电脑。只在登录着的时候跑：重启以后没登录就不跑。一轮、备份撞上了（登录时一起补跑），让开的那一条隔一会儿再试，时限照这个
加长（见 `javmem.application.operations.schedule.plan` 开头）。

**只动自己装的：** 每条在“来源”写 `javmem-schedule <数据目录的指纹>`。`install`、`remove`、`start`、`status` 只认写着这个
数据目录的；文件夹里别的任务（比如向量服务那一条）、别的数据目录装的 javmem 一律不碰；同名（不分大小写）、却不是这个数据目录
装的，拒装。单子里的 `folder` 换了，先 `remove --yes` 拿掉原来那个文件夹里的再装。装了什么另记一份
`数据目录/logs/schedule/installed.json`（status 拿它比；记着来源、数据目录、日志目录）；日志、状态都在
`数据目录/logs/schedule/`，装的时候写进每一条的命令行。从文件里读回来的来源先照 `source_for` 写出来的样子核，不对的报 2、
一条不动。`remove`、`status`、`start` 三条命令，`--folder` 也照单子里那样核写法（一层，前后都有反斜杠），不对的报 2；
installed.json 记着的文件夹也照它核（这几条命令、`install` 换文件夹那道挡都是，给没给 `--folder` 都核），不对的报 2、一条不动。

**路径里不许有 %**（Windows）：任务计划程序跑的时候会把每一条“程序”“参数”“起始位置”里的 `%名字%` 换成那个环境变量的值，
跑起来路径就变了。启动脚本、数据目录、pythonw、单子里写的路径，哪个带了 % 就拒装（报 2），说是哪一个（`check_percent`）。

**数据目录换了地方**（照 deploy.md 第 9 节恢复到新目录、搬走、拷一份）：指纹跟着路径变，installed.json 跟着数据目录走，
所以照 installed.json 记着的来源认出原来那一份：
- 原来那边已经没有 installed.json 记着同一个来源，原来那个数据目录也不像还在用（搬过来、恢复过来的）：原来那几条就是这个数据
  目录的，`install --yes` 照新的换掉、单子里没有了的拿掉，`remove --yes` 拿掉；`status`、`start` 说一句，先说确定原来那份
  不用了再 install。“没有”要问得准：原来那个路径的盘在、原来那个数据目录的上一层也在；原来那个数据目录不在了，或者还在、可
  每个库的账本、归档、收件目录和 L3 结果库一样都没有了（空目录，或者只剩原来那几条又建出 logs\\schedule：它们只写日志、
  状态、锁），才算；
- 原来那边还在（拷了一份）：那几条是那边的，不抢。那几条还在的，`install` 拒装、`remove` 拒绝动手，都报 2、一条不动（`remove`
  连这个数据目录自己装的也不拿，也不清 installed.json；拒绝动手的命令一律报 2，status 报 1），都说先到那边拿掉
  （`remove --log-dir 那边的日志目录 --yes`）再回这边装；`status` 也说一句。
- 原来那个数据目录还在用，只是没有 installed.json 记着这一份了（logs\\schedule、logs 被人清了，或者那边那份记着别的来源）：
  上面那几样有一样在（或者问不了），就当拷来的，宁可不抢（m30 复核中等 1）：`install`、`remove`、`start` 报 2、一条不动（`remove`
  连这个数据目录自己装的也不拿），`status` 多报一条，都说确定原来那份不用了的，到原来那边（`JAVMEM_DATA_DIR` 指着它）
  `remove --yes`，或者照 deploy.md 第 5 节拿掉，再回这边装（那几条已经不在了的照新装）。从这边 `remove --log-dir 这边的日志
  目录 --yes` 明说要拿掉的，照旧拿得掉。
- 原来那边找不到（盘不在：U 盘拔了、网络盘断了；上一层不在；问不了：拒绝访问、盘没准备好，链接、联接指的地方不在）：认不出是
  搬走了还是一时没接上，不算搬走。那几条还在任务计划程序里的，一条不碰：`install`、`remove`、`start` 报 2，`status` 多报一条，
  都说接上再来；确定是搬走了的，先在原来那边拿掉，或者照 deploy.md 第 5 节在任务计划程序里手动删掉，再回这边装（那几条已经
  不在了的照新装）。
- installed.json 记着的日志目录就是这里（同一个目录换个写法，指纹不一样）：照旧是这里装的。

**Linux、macOS：** `install` 打出要贴进 `crontab -e` 的几行（`javmem.application.operations.schedule.cron`）；这一版不自己改 crontab，`--yes`、`--check`
都说一句、退出码 2。`run`、`status`（只有 javmem 自己记的那一半）照样能用。

**注册只在部署的人自己跑 `--yes` 的那一下。** 测试一律用假的任务计划程序（`WindowsScheduler(runner=…)`）；真的那一层在 pytest
正跑着时一概不跑。

退出码：0 没事；1 有没办成的（某一条没装上、没拿掉，只核写法有不对的，status 有要看的）；2 设置不对（单子写错、找不到启动脚本、
同名的不是 javmem 装的、命令行里有密钥、路径里有 %、--folder 写法不对、任务计划程序那边读不了、installed.json 记着的是原来那边
装的而那几条还在（原来那边还装着、还在用，或者所在的地方找不到）、这个系统不支持），一条都不动。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from javmem.application.operations.schedule.windows import WindowsScheduler

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from javmem.application.operations.schedule.plan import DEFAULT_FOLDER, EXAMPLE, Plan, Task, check_folder, load_plan
from javmem.application.operations.schedule.runlog import (
    INSTALLED_FILE,
    LAUNCHER_LOG,
    default_log_dir,
    read_json,
    write_json_beside,
)
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.timeutil import iso

_MIN_SECRET_CHARS = 8

EXIT_OK, EXIT_ATTENTION, EXIT_CONFIG = 0, 1, 2
INSTALLED_FORMAT = "javmem-schedule-installed/1"
SECRET_WORDS = ("KEY", "PASSWORD", "TOKEN", "SECRET")
HERE, MOVED, COPIED = (
    "here",
    "moved",
    "copied",
)  # installed.json 记着的那一份：就是这里装的、搬过来的、拷来的（原来那个还在）
UNREACHABLE = "unreachable"  # 原来那边找不到（盘不在、上一层不在、问不了）：认不出是搬走了还是一时没接上，不算搬走
IN_USE = "in_use"  # 原来那个数据目录还在用，只是没有 installed.json 记着这一份了（logs 被人清了）：当拷来的，不抢
APART = (COPIED, UNREACHABLE, IN_USE)  # 这几种记着的是原来那边的：那几条不算这个数据目录的
STORE_DIR = "l3"  # L3 结果库：抽取不写 --store 时就在数据目录底下这一个（备份、演练也照它拿锁）
_LOG_DIR_ARG = re.compile(r'--log-dir\s+(?:"([^"]*)"|(\S+))')

Out = Callable[[str], None]


@dataclass(frozen=True)
class Recorded:
    """数据目录底下 installed.json 记着的那一份装的（照它记的来源认）。"""

    source: str
    folder: str
    log_dir: Path | None  # 装的时候的日志目录（记着的；没记的是 None）
    data_dir: Path | None  # 装的时候的数据目录（没记的照日志目录推：数据目录/logs/schedule）
    where: str  # HERE、MOVED、COPIED、UNREACHABLE、IN_USE
    # UNREACHABLE：原来那边为什么找不到（哪个盘不在、哪一层不在、哪个问不了）；IN_USE：为什么当它还在用（里头还有哪几样）
    why: str | None = None


def _absolute_path(value: object) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value)
    return path if path.is_absolute() else None


def _same_dir(one: Path, other: Path) -> bool:
    try:
        return os.path.samefile(one, other)
    except OSError:
        return os.path.normcase(os.path.abspath(one)) == os.path.normcase(os.path.abspath(other))


def _look(path: Path) -> bool | None:
    """问 path 在不在：在是 True，确实没有是 False，问不了是 None（拒绝访问、盘没准备好这类；名字在、是个链接或者联接，指的
    地方却不在的，也算问不了：多半是那块盘没接上）。"""
    try:
        os.stat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        pass
    except (OSError, ValueError):
        return None
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return None
    return None


def _old_place(old_log: Path, source: str, settings: Settings) -> tuple[str, str | None]:
    """原来那个日志目录那边现在怎样：COPIED（那边还装着）、IN_USE（那边还在用）、MOVED（确实没有了）、UNREACHABLE（找不到）；
    IN_USE、UNREACHABLE 带一句为什么。
    Path.is_file 碰上盘符不在、路径找不到、盘没准备好不抛错、直接回 False（U 盘拔了、网络盘断了也成了“没有”），所以这里一层层
    自己问（m29 复审低 4）：原来那个路径的盘（anchor）在、原来那个数据目录的上一层也在，才往下问。盘不在、上一层不在、往下哪一层
    问不了，认不出是搬走了还是一时没接上：不算搬走。在、却读不了的照旧当还在（不抢它的）。
    原来那个数据目录不在了，是搬走了。还在、却没有 installed.json 记着这一份（logs\\schedule、logs 被人清了；或者那边那份记着
    别的来源），先看它还像不像一个在用的数据目录（m30 复核中等 1，见 _still_used）：搬走以后原来那几条照旧按时跑、把日志目录
    又建了出来的，schedule run 那一层只写日志、状态、锁，从不写 installed.json，照旧认得出是搬走了；它们跑的命令要是还照原来
    那个数据目录跑、又建出了账本这些，那边就是还在用。"""
    anchor = Path(old_log.anchor)
    state = _look(anchor)
    if state is not True:
        return UNREACHABLE, (
            f"{anchor} 这个盘不在（U 盘拔了、网络盘断了？）"
            if state is False
            else f"{anchor} 这个盘问不了（没准备好、没解锁？）"
        )
    data = old_log.parent.parent  # 原来那个数据目录（日志目录往上两层）
    upper = data.parent  # 它的上一层
    state = _look(upper)
    if state is not True or not os.path.isdir(upper):
        return UNREACHABLE, f"上一层 {upper} " + ("问不了（拒绝访问、没准备好？）" if state is None else "不在")
    path = upper
    for part in (old_log / INSTALLED_FILE).relative_to(upper).parts:
        path = path / part
        state = _look(path)
        if state is None:
            return UNREACHABLE, f"{path} 问不了（拒绝访问，或者是链接、联接，指的地方不在？）"
        if state is False:
            if path == data:
                return MOVED, None  # 原来那个数据目录不在了：搬走了
            return _still_used(data, settings, "那边没有 installed.json 了")
    found = read_json(path)
    if not found or found.get("source") == source:
        return COPIED, None
    return _still_used(data, settings, "那边留着一份 installed.json，记着的却是另一份装的")


def _in_use_parts(settings: Settings, data: Path) -> list[Path]:
    """一个在用的数据目录里会有的几样，照 javmem 自己放的地方（不猜名字）：每个库的账本所在的目录、归档、收件目录
    （Settings.library），L3 结果库（STORE_DIR）。schedule run 那一层只会把 logs\\schedule 建出来，所以 logs 不算。"""
    there = replace(settings, data_dir=data)
    parts: list[Path] = []
    for library in there.libraries():
        for path in (library.db_path.parent, library.archive, library.inbox):
            if path not in parts:
                parts.append(path)
    parts.append(data / STORE_DIR)
    return parts


def _still_used(data: Path, settings: Settings, gone: str) -> tuple[str, str | None]:
    """原来那个数据目录还在，只是没有 installed.json 记着这一份了（gone 说是哪一种）。还像一个在用的数据目录（_in_use_parts
    有一样在；有一样问不了的，认不出，也算）：当拷来的（IN_USE），宁可不抢，让人自己拿掉；一样都没有了（空目录，或者只剩原来
    那几条又建出 logs\\schedule）：照旧当搬走了（MOVED）。"""
    found: list[str] = []
    unknown: Path | None = None
    for path in _in_use_parts(settings, data):
        state = _look(path)
        if state:
            found.append(path.name)
        elif state is None and unknown is None:
            unknown = path
    if found:
        return IN_USE, f"{gone}，可那个数据目录还在，里头还有 {'、'.join(found)}，像是还在用"
    if unknown is not None:
        return IN_USE, (
            f"{gone}，可那个数据目录还在，里头 {unknown} 问不了（拒绝访问，或者是链接、联接，指的地方不在？），"
            "只好当它还在用"
        )
    return MOVED, None


def _recorded(log_dir: Path, current: str | None, settings: Settings) -> Recorded | None:
    """installed.json 记着的那一份，和现在这个数据目录（来源 current）比是哪一种（见模块开头“数据目录换了地方”）。
    没装过、没记来源的是 None；记着的来源、文件夹写法不对的抛 ConfigError。settings 只拿来认原来那个数据目录里各样东西放在哪。"""
    from javmem.application.operations.schedule.status import checked_folder, checked_source

    installed = read_json(log_dir / INSTALLED_FILE)
    source = checked_source(installed, log_dir / INSTALLED_FILE)
    folder = checked_folder(installed, log_dir / INSTALLED_FILE)
    if source is None:
        return None
    old_log = _absolute_path(installed.get("log_dir"))
    old_data = _absolute_path(installed.get("data_dir")) or (old_log.parent.parent if old_log is not None else None)
    why = None
    if current is None or source == current or (old_log is not None and _same_dir(old_log, log_dir)):
        where = HERE
    elif old_log is None:
        where = COPIED  # 不知道原来在哪的也当它还在：不抢
    else:
        where, why = _old_place(old_log, source, settings)
    return Recorded(source, folder or DEFAULT_FOLDER, old_log, old_data, where, why)


def _mine(source: str, recorded: Recorded | None) -> frozenset[str]:
    """认作“这个数据目录装的”来源：现算的，加上 installed.json 记着的那一份（就是这里装的，或者原来那个数据目录搬过来了）。
    拷来的（原来那个还在）、原来那边还在用的、找不到的都不算：那是原来那边的。"""
    if recorded is not None and recorded.where in (HERE, MOVED):
        return frozenset({source, recorded.source})
    return frozenset({source})


def _owned(task: object, mine: frozenset[str]) -> bool:
    return bool(getattr(task, "ours", False)) and getattr(task, "source", None) in mine


def _quoted(path: Path | None) -> str:
    return subprocess.list2cmdline([str(path)]) if path is not None else "原来那个日志目录"


def _there(recorded: Recorded) -> str:
    return str(recorded.data_dir) if recorded.data_dir is not None else "另一个数据目录"


def _remove_there(recorded: Recorded) -> str:
    return (
        f"要换到这边按时跑：先拿掉那边的（javmem schedule remove --log-dir {_quoted(recorded.log_dir)} --yes），"
        "再回这边装"
    )


def _copied_text(recorded: Recorded, names: Sequence[str]) -> str:
    """拷来的那一种：那几条是原来那边的，说清楚先到那边拿掉。"""
    return (
        f"{recorded.folder} 里的 {'、'.join(names)} 是 {_there(recorded)} 装的：这个数据目录是从那里拷来的"
        f"（installed.json 记着的是那一份），那边还在，不抢它的。{_remove_there(recorded)}"
    )


def _unreachable_advice(recorded: Recorded) -> str:
    return (
        "接上再来；确定是搬走了的，先在原来那边拿掉（javmem schedule remove --log-dir "
        f"{_quoted(recorded.log_dir)} --yes），或者照 deploy.md 第 5 节在任务计划程序里手动删掉这几条，再回这边装"
    )


def _unreachable_text(recorded: Recorded, names: Sequence[str]) -> str:
    """原来那边找不到的那一种：认不出是搬走了还是一时没接上，那几条不碰，说清楚接上再来。"""
    return (
        f"{recorded.folder} 里的 {'、'.join(names)} 是 {_there(recorded)} 装的（installed.json 记着的是那一份），"
        f"原来那份所在的地方现在找不到：{recorded.why}。认不出这个数据目录是从那里搬过来的，还是拷了一份、那边一时没接上，"
        f"不动它的。{_unreachable_advice(recorded)}"
    )


def _in_use_advice(recorded: Recorded) -> str:
    """原来那边还在用的那一种，要换到这边怎么办。到原来那边 remove 不写 --log-dir：那边 installed.json 没了（或者记着别的），
    照 JAVMEM_DATA_DIR 认才认得出那几条；单子里换了文件夹的带上 --folder（不写就照默认的去找）。"""
    folder = "" if recorded.folder == DEFAULT_FOLDER else f" --folder {subprocess.list2cmdline([recorded.folder])}"
    return (
        f"确定原来那份不用了的：到原来那边（JAVMEM_DATA_DIR 指着 {_there(recorded)}）跑 javmem schedule remove{folder} "
        "--yes，或者照 deploy.md 第 5 节的办法拿掉，再回这边装"
    )


def _in_use_text(recorded: Recorded, names: Sequence[str]) -> str:
    """原来那边还在用的那一种（m30 复核中等 1）：当它是拷来的，那几条不碰，说清楚为什么、要换到这边怎么办。"""
    return (
        f"{recorded.folder} 底下 {'、'.join(names)} 这几条是 {_there(recorded)} 装的：这个数据目录是从那里拷来的"
        f"（installed.json 记着的是那一份）。{recorded.why}，不抢它的。{_in_use_advice(recorded)}"
    )


def _apart_text(recorded: Recorded, names: Sequence[str]) -> str:
    """记着的是原来那边的（拷来的、原来那边还在用、找不到）：那几条怎么说。"""
    if recorded.where == UNREACHABLE:
        return _unreachable_text(recorded, names)
    if recorded.where == IN_USE:
        return _in_use_text(recorded, names)
    return _copied_text(recorded, names)


def _taken_over_text(recorded: Recorded, names: Sequence[str]) -> str:
    if recorded.where == MOVED:
        return (
            f"原来装在 {recorded.data_dir}（那边已经没有 installed.json 记着它，账本、归档、收件目录、结果库也都不在了："
            f"这个数据目录是搬过来、恢复过来的）：{'、'.join(names)} 是这个数据目录原来装的，照这边的换掉"
        )
    return f"{'、'.join(names)} 是这个数据目录换个写法（{recorded.log_dir}）装的，照现在的写法换掉"


def _log_dir_of(arguments: str) -> str | None:
    """计划任务那一行里 --log-dir 后面的目录（看是哪一份装的用）。"""
    found = _LOG_DIR_ARG.search(arguments or "")
    return None if found is None else (found.group(1) if found.group(1) is not None else found.group(2))


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from javmem.application.operations.schedule import runlog

    commands = parser.add_subparsers(dest="schedule_command", required=True)
    install = commands.add_parser("install", help="照 schedule.yaml 装计划任务：不加 --yes 只打出来")
    install.add_argument(
        "--file", required=True, metavar="schedule.yaml", help="按时跑的单子（javmem schedule example 打一份样子）"
    )
    install.add_argument("--yes", action="store_true", help="真装（不加只打出来）")
    install.add_argument("--check", action="store_true", help="请任务计划程序只核写法、不注册（Windows）")
    install.add_argument("--xml-dir", metavar="目录", help="每条任务的 XML 另写一份到这里（看一眼用）")
    remove = commands.add_parser("remove", help="拿掉 javmem 装的计划任务：不加 --yes 只说会拿掉哪几条")
    remove.add_argument("--name", action="append", help="只拿掉这一条，可以写几次；不写是 javmem 装的全部")
    remove.add_argument(
        "--folder",
        help=f"任务计划程序里的文件夹（写成 {DEFAULT_FOLDER} 这样），默认照 installed.json，再没有是 {DEFAULT_FOLDER}",
    )
    remove.add_argument("--log-dir", help="日志、状态放哪，默认数据目录的 logs/schedule/")
    remove.add_argument("--yes", action="store_true", help="真拿掉")
    status = commands.add_parser("status", help="每一条按没按时跑、跑成了没有（只读）")
    status.add_argument("--json", action="store_true", help="输出 JSON")
    status.add_argument("--folder", help=f"任务计划程序里的文件夹（写成 {DEFAULT_FOLDER} 这样），默认照 installed.json")
    status.add_argument("--log-dir", help="日志、状态放哪，默认数据目录的 logs/schedule/")
    start = commands.add_parser("start", help="请任务计划程序马上跑一回这一条")
    start.add_argument("--name", required=True, help="哪一条")
    start.add_argument("--folder", help=f"任务计划程序里的文件夹（写成 {DEFAULT_FOLDER} 这样），默认照 installed.json")
    start.add_argument("--log-dir", help="日志、状态放哪，默认数据目录的 logs/schedule/")
    run = commands.add_parser("run", help="计划任务里实际跑的那一行：日志、锁、状态、到点停")
    runlog.add_arguments(run)
    example = commands.add_parser("example", help="打一份带说明的 schedule.yaml（路径都是编的）")
    example.add_argument("--out", metavar="文件", help="写到这个文件（UTF-8；已经有了的不盖）")


def find_pythonw() -> Path | None:
    """正式那份 Python 旁边的 pythonw.exe（没有窗口）。"""
    if os.name != "nt":
        return None
    candidate = Path(sys.executable).with_name("pythonw.exe")
    return candidate if candidate.is_file() else None


def run(
    args: argparse.Namespace,
    settings: Settings,
    *,
    out: Out = print,
    scheduler: WindowsScheduler | None = None,
    platform: str | None = None,
) -> int:
    platform = platform or ("windows" if os.name == "nt" else "posix")
    command = args.schedule_command
    if command == "example":
        if not getattr(args, "out", None):
            out(EXAMPLE.rstrip("\n"))
            return EXIT_OK
        target = Path(args.out)
        if target.exists():
            out(f"{target} 已经有了：不盖")
            return EXIT_CONFIG
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(EXAMPLE.encode("utf-8"))
        out(
            f"写好了 {target}（UTF-8）：照你的改路径、几点、每回最多多少 token，再 javmem schedule install --file {target}"
        )
        return EXIT_OK
    if command == "run":
        from javmem.application.operations.schedule.runlog import run_task

        return run_task(args, settings, out=out)
    if scheduler is None and platform == "windows":
        from javmem.application.operations.schedule.windows import WindowsScheduler

        scheduler = WindowsScheduler()
    from javmem.application.operations.schedule.windows import SchedulerError

    try:
        if command == "install":
            return _install(args, settings, out, scheduler, platform)
        if command == "remove":
            return _remove(args, settings, out, scheduler, platform)
        if command == "status":
            return _status(args, settings, out, scheduler, platform)
        return _start(args, settings, out, scheduler, platform)
    except SchedulerError as error:
        out(f"任务计划程序那边没办成：{error}")
        return EXIT_CONFIG


def run_args(task: Task, plan: Plan, log_dir: Path) -> list[str]:
    """启动脚本后面的参数：schedule run --name … --log-dir … -- javmem 的参数。日志目录装的时候写死（数据目录的
    logs/schedule/）：启动脚本读进来的设置以后变了，计划任务照旧写到装的那一处；status、手动跑的同一条也认那一处。"""
    parts = [
        "schedule",
        "run",
        "--name",
        task.name,
        "--log-dir",
        str(log_dir),
        "--keep-days",
        str(plan.keep_days),
        "--timeout-minutes",
        f"{task.timeout_minutes:g}",
    ]
    if task.busy_retry_minutes:  # 那条命令忙（退出码 3）的话隔一会儿再试（plan 照单子算的）
        parts += ["--busy-retry-minutes", f"{task.busy_retry_minutes:g}"]
    if task.json_out:
        parts.append("--json-out")
    return [*parts, "--", *task.command]


def check_secrets(texts: Iterable[str], env: dict[str, str] | None = None) -> None:
    """命令行里不许有密钥：环境里名字像密钥的（KEY、PASSWORD、TOKEN、SECRET）的值出现在哪一行里就拒装。只报名字，不报值。"""
    joined = "\n".join(texts)
    source = os.environ if env is None else env
    for name, value in source.items():
        if (
            value
            and len(value) >= _MIN_SECRET_CHARS
            and any(word in name.upper() for word in SECRET_WORDS)
            and value in joined
        ):
            raise ConfigError(f"命令行里出现了 {name} 的值：拒装（密钥由启动脚本读进进程，不写进命令行、单子）")


def check_percent(lines: Iterable[tuple[str, str, str, str]], named: Sequence[tuple[str, str]]) -> None:
    """任务计划程序跑的时候，会把每一条“程序”“参数”“起始位置”里的 %名字% 换成那个环境变量的值（审阅 m29 低 4）：路径里带 %
    的（NTFS 允许），跑起来就成了别的路径，装之前核过的也不是它真跑的那一行。lines 是（名字，程序，参数，起始位置），哪一条
    带了 % 就拒装（ConfigError，报 2），说是哪个路径（named：拼进去的那几个路径，各是什么）。"""
    for name, execute, arguments, workdir in lines:
        part = next(
            (what for what, text in (("程序", execute), ("参数", arguments), ("起始位置", workdir)) if "%" in text),
            None,
        )
        if part is None:
            continue
        culprits = [f"{label}（{value}）" for label, value in named if "%" in value]
        where = "、".join(culprits) or f"{name} 这一条，{part}那一栏"
        raise ConfigError(
            f"{where}带着 %：任务计划程序跑的时候，会把程序、参数、起始位置里的 %名字% 换成那个环境变量的值"
            "（比如 %TEMP%），跑起来就成了别的路径，装之前核过的也不是它真跑的那一行。拒装，一条都没动："
            "换一个不带 % 的路径再装"
        )


def _named_paths(plan: Plan, log_dir: Path, pythonw: Path | None) -> list[tuple[str, str]]:
    """拼进计划任务那一行的路径，各是什么（说是哪一个带了 % 用）。"""
    named = [("启动脚本", str(plan.launcher)), ("数据目录底下的日志目录", str(log_dir))]
    if pythonw is not None:
        named.append(("pythonw.exe", str(pythonw)))
    for task in plan.tasks:
        named.extend((f"tasks.{task.name} 写的路径", value) for value in task.command if "%" in value)
    return named


def _log_dir(args: argparse.Namespace, settings: Settings) -> Path:
    return Path(args.log_dir) if getattr(args, "log_dir", None) else default_log_dir(settings)


def _source(args: argparse.Namespace, settings: Settings, log_dir: Path) -> str | None:
    """认哪一份装的（计划任务“来源”那一栏）：给了 --log-dir，就照那个目录下 installed.json 记着的；不然照这个数据目录算；
    都没有是 None。
    installed.json 记着的来源写法不对的抛 ConfigError（给没给 --log-dir 都核：不照它动任务）。"""
    from javmem.application.operations.schedule.status import checked_source
    from javmem.application.operations.schedule.windows import source_for

    recorded = checked_source(read_json(log_dir / INSTALLED_FILE), log_dir / INSTALLED_FILE)
    if getattr(args, "log_dir", None):
        return recorded
    if settings.data_dir is not None:
        return source_for(settings.data_dir)
    return recorded


def _require(source: str | None, log_dir: Path) -> str:
    """remove、start 要认得出是哪一份装的。"""
    if source is None:
        raise ConfigError(
            f"{log_dir / INSTALLED_FILE} 没记着来源（没有这个文件，或者不是 install 写的）：认不出是哪一份装的，"
            "一条不动。这个数据目录装的不用写 --log-dir；别的数据目录装的，--log-dir 指到装的那一份"
        )
    return source


def _install(
    args: argparse.Namespace, settings: Settings, out: Out, scheduler: WindowsScheduler | None, platform: str
) -> int:
    plan = load_plan(Path(args.file))
    data_dir = settings.require_data_dir()
    log_dir = default_log_dir(settings)
    commands = {task.name: run_args(task, plan, log_dir) for task in plan.tasks}
    out(f"按时跑的单子：{plan.source}（sha256 {plan.digest[:12]}…），库 {plan.library}，启动脚本 {plan.launcher}")
    if platform != "windows":
        from javmem.application.operations.schedule.cron import crontab_lines

        lines = crontab_lines(plan, commands, log_dir)
        check_secrets(lines)
        out("要贴进 crontab -e 的几行（开机、到点由 cron 叫启动脚本；密钥由启动脚本读，不写进 crontab）：")
        for line in lines:
            out(line)
        if args.check or args.yes:
            out(
                "这个系统上先只打出来：把上面 BEGIN 到 END 那一段贴进 crontab -e（这一版不自己改 crontab，也没有“只核写法”）"
            )
            return EXIT_CONFIG
        return EXIT_OK
    from javmem.application.operations.schedule import windows
    from javmem.application.operations.schedule.windows import SchedulerError, action_for, source_for, task_xml

    if plan.launcher.suffix.lower() not in (".ps1", ".exe"):
        raise ConfigError("Windows 上 launcher 要是 .ps1 或者 .exe（任务计划程序起不了别的）")
    source = source_for(data_dir)
    installed = read_json(log_dir / INSTALLED_FILE)
    recorded = _recorded(log_dir, source, settings)  # 记着的来源、文件夹写法不对的抛 ConfigError
    # 记着的是原来那边的（那边还装着、还在用，或者那边现在找不到）：它的文件夹不算这里的
    apart = recorded is not None and recorded.where in APART
    before = _installed_folder(log_dir)  # 换文件夹那道挡照它比：写法不对的报 2
    if not apart and before and before != plan.folder and installed.get("tasks"):
        out(
            f"原来装在 {before}，单子里改成了 {plan.folder}：先 javmem schedule remove --yes 拿掉原来那个文件夹里的"
            "（原来的已经不在了的话，它会把记着的清掉），再装"
        )
        return EXIT_CONFIG
    user = windows.current_user()
    pythonw = find_pythonw()
    now = datetime.now()
    built: list[tuple[Task, str, str, str]] = []
    for task in plan.tasks:
        execute, arguments = action_for(
            plan.launcher, commands[task.name], log=log_dir / task.name / LAUNCHER_LOG, pythonw=pythonw
        )
        xml = task_xml(
            task,
            user=user,
            execute=execute,
            arguments=arguments,
            workdir=str(plan.launcher.parent),
            now=now,
            source=source,
        )
        built.append((task, execute, arguments, xml))
    check_secrets(f"{execute} {arguments}" for _, execute, arguments, _ in built)
    check_percent(
        [(task.name, execute, arguments, str(plan.launcher.parent)) for task, execute, arguments, _ in built],
        _named_paths(plan, log_dir, pythonw),
    )  # 核过密钥再核这个：报错里要打出路径
    out(
        f"装到：任务计划程序 {plan.folder}；谁跑：{user}（只在登录时运行、普通权限、不存密码）"
        + (
            "；不开窗口（pythonw）"
            if pythonw is not None
            else "；没找到 pythonw.exe：PowerShell 藏窗口，每回开头会闪一下"
        )
    )
    for task, execute, arguments, _ in built:
        out(
            f"- {task.name}（{task.describe}）：{'、'.join(task.when())}；时限 {task.timeout_minutes:g} 分钟"
            + (
                f"（忙的话开始以后 {task.busy_retry_minutes:g} 分钟里隔一会儿再试，一共最多 {task.total_minutes:g} 分钟）"
                if task.busy_retry_minutes
                else ""
            )
        )
        out(f"    javmem {' '.join(task.command)}")
        out(
            f"    日志：{log_dir / task.name}{os.sep}<日子>.log" + ("（巡检的 JSON 另存一份）" if task.json_out else "")
        )
        out(f"    整行：{execute} {arguments}")
    assert scheduler is not None  # 非 Windows 分支已经返回。
    existing = scheduler.list(plan.folder) or []  # type: ignore[attr-defined]
    if apart:  # 原来那边还装着的、还在用的、找不到的，不抢：先到那边拿掉（找不到的接上再来）
        assert recorded is not None
        there = existing if recorded.folder == plan.folder else scheduler.list(recorded.folder) or []  # type: ignore[attr-defined]
        theirs = sorted(task.name for task in there if task.source == recorded.source)
        if theirs:
            out(_apart_text(recorded, theirs) + "。拒装，一条都没动")
            return EXIT_CONFIG
    mine = _mine(source, recorded)
    found = {task.name.lower(): task for task in existing}  # 任务计划程序的名字不分大小写
    names = {task.name.lower() for task in plan.tasks}
    foreign = sorted(found[name].name for name in names if name in found and not found[name].ours)
    elsewhere = sorted(
        (found[name] for name in names if name in found and found[name].ours and not _owned(found[name], mine)),
        key=lambda task: task.name,
    )
    if foreign:
        out(f"{plan.folder} 里已经有同名、却不是 javmem 装的：{'、'.join(foreign)}。拒装，一条都没动")
    if elsewhere:
        logs = sorted({one for one in (_log_dir_of(task.arguments) for task in elsewhere) if one})
        out(
            f"{plan.folder} 里已经有同名、是另一个数据目录装的：{'、'.join(task.name for task in elsewhere)}（也是 javmem 装的"
            + (f"，日志写在 {'、'.join(logs)}" if logs else "")
            + "）。拒装，一条都没动。那一份要是这个数据目录换地方以前装的"
            "（installed.json 没跟过来）：原来那边还在，就 javmem schedule remove --log-dir 原来的日志目录 --yes 拿掉；"
            "不在了，就在任务计划程序里手动删掉这几条；再回这边装。两份 javmem 真要都按时跑：单子里换一个 folder"
        )
    if foreign or elsewhere:
        return EXIT_CONFIG
    if recorded is not None and not apart and recorded.source != source:  # 搬过来的、换个写法的：原来那几条是这里的
        taken = sorted(task.name for task in existing if task.source == recorded.source)
        if taken:
            out(_taken_over_text(recorded, taken))
    stale = sorted(task.name for task in existing if _owned(task, mine) and task.name.lower() not in names)
    others = sorted(task.name for task in existing if not _owned(task, mine))
    if others:
        out(f"{plan.folder} 里不是这个数据目录装的（不碰）：{'、'.join(others)}")
    if stale:
        out(f"这个数据目录以前装的、单子里没有了（装的时候拿掉）：{'、'.join(stale)}")
    if args.xml_dir:
        target = Path(args.xml_dir)
        target.mkdir(parents=True, exist_ok=True)
        for task, _, _, xml in built:
            (target / f"{task.name}.xml").write_bytes(xml.encode("utf-16"))
        out(f"每条的 XML 写到了 {target}")
    if args.check:
        bad = 0
        out("请任务计划程序只核写法、不注册：")
        for task, _, _, xml in built:
            problem = scheduler.validate(xml)  # type: ignore[attr-defined]
            out(f"  {task.name}：{'写法没问题' if problem is None else '不对：' + problem}")
            bad += problem is not None
        if bad:
            out(f"{bad} 条写法不对：一条都没装")
            return EXIT_ATTENTION
        if not args.yes:
            out("只核了写法，一条都没装（要装加 --yes）")
            return EXIT_OK
    if not args.yes:
        out("只打出来，没装：要装加 --yes（可以先加 --check 请任务计划程序只核写法、不注册）")
        return EXIT_OK
    failed: list[str] = []
    done: list[dict[str, object]] = []
    for task, execute, arguments, xml in built:
        try:
            scheduler.create(plan.folder, task.name, xml)  # type: ignore[attr-defined]
        except SchedulerError as error:
            failed.append(task.name)
            out(f"  没装上：{plan.folder}{task.name}（{error}）")
            continue
        out(f"  装好了：{plan.folder}{task.name}")
        done.append(
            {
                "name": task.name,
                "when": task.when(),
                "triggers": [
                    {"kind": one.kind, "at": one.at, "day": one.day, "delay_minutes": one.delay_minutes}
                    for one in task.triggers
                ],
                "command": list(task.command),
                "timeout_minutes": task.timeout_minutes,
                "busy_retry_minutes": task.busy_retry_minutes,
                "execute": execute,
                "arguments": arguments,
            }
        )
    for name in stale:
        try:
            scheduler.delete(plan.folder, name)  # type: ignore[attr-defined]
            out(f"  拿掉了：{plan.folder}{name}（单子里没有了）")
        except SchedulerError as error:
            failed.append(name)
            out(f"  没拿掉：{plan.folder}{name}（{error}）")
    record = {
        "format": INSTALLED_FORMAT,
        "installed_at": iso(settings.now()),
        "folder": plan.folder,
        "library": plan.library,
        "launcher": str(plan.launcher),
        "file": str(plan.source),
        "digest": plan.digest,
        "user": user,
        "source": source,
        "data_dir": str(data_dir),
        "log_dir": str(log_dir),
        "tasks": done,
    }
    try:
        write_json_beside(log_dir / INSTALLED_FILE, record)
    except OSError as error:
        failed.append(INSTALLED_FILE)
        out(f"{INSTALLED_FILE} 记不上（{type(error).__name__}）：status 比不了装了什么")
    out(
        f"装好了 {len(done)} 条"
        + (f"，没办成的：{'、'.join(failed)}" if failed else "")
        + "；看状态：javmem schedule status，验一下：javmem schedule start --name patrol"
    )
    return EXIT_ATTENTION if failed else EXIT_OK


def _installed_folder(log_dir: Path) -> str | None:
    """installed.json 记着的文件夹（照单子里那样核写法，不对的抛 ConfigError，报 2）；没装过、没记的是 None。"""
    from javmem.application.operations.schedule.status import checked_folder

    return checked_folder(read_json(log_dir / INSTALLED_FILE), log_dir / INSTALLED_FILE)


def _folder(args: argparse.Namespace, log_dir: Path) -> str:
    """remove、start 看哪个文件夹：给了 --folder，就照单子里那样核写法（审阅 m29 低 3，不对的报 2）；没给，照 installed.json。
    installed.json 记着的文件夹给没给 --folder 都核（被改坏了的报 2，一回都不去问任务计划程序）。"""
    kept = _installed_folder(log_dir)
    if args.folder:
        return check_folder(args.folder, "--folder")
    return kept or DEFAULT_FOLDER


def _remove(
    args: argparse.Namespace, settings: Settings, out: Out, scheduler: WindowsScheduler | None, platform: str
) -> int:
    if platform != "windows":
        out("这个系统上 javmem 不自己装：从 crontab -e 里删掉 BEGIN javmem schedule 到 END 那一段")
        return EXIT_CONFIG
    from javmem.application.operations.schedule.windows import SchedulerError

    log_dir = _log_dir(args, settings)
    source = _require(_source(args, settings, log_dir), log_dir)  # 记着的来源写法不对的抛 ConfigError
    recorded = (
        None if args.log_dir else _recorded(log_dir, source, settings)
    )  # 给了 --log-dir：只认那一份（人自己指明的）
    mine = _mine(source, recorded)
    folder = _folder(args, log_dir)
    assert scheduler is not None  # 非 Windows 分支已经返回。
    existing = scheduler.list(folder) or []  # type: ignore[attr-defined]
    wanted = {name.lower() for name in args.name or []}
    ours = sorted(task.name for task in existing if _owned(task, mine) and (not wanted or task.name.lower() in wanted))
    missing = sorted(name for name in args.name or [] if name.lower() not in {one.lower() for one in ours})
    theirs = sorted(
        task.name
        for task in existing
        if recorded is not None and recorded.where in APART and task.source == recorded.source
    )
    if theirs and recorded is not None:
        # 记着的是原来那边的（那边还装着、还在用，或者找不到），那几条还在：拒绝动手，报 2、一条都不动（连这个数据目录自己
        # 装的也不拿），也不清 installed.json（拒绝动手的命令一律报 2，status 报 1：m30 主代理定的）
        out(_apart_text(recorded, theirs) + "。一条都没动")
        return EXIT_CONFIG
    if missing:
        out(f"{folder} 里没有这几条（或者不是这个数据目录装的，不碰）：{'、'.join(missing)}")
    if not ours:
        out(f"{folder} 里没有这个数据目录装的要拿掉")
        installed = read_json(log_dir / INSTALLED_FILE)
        if (
            args.yes
            and not wanted
            and installed.get("tasks")
            and _gone(scheduler, installed, folder, existing, log_dir / INSTALLED_FILE)
        ):
            installed["tasks"] = []  # 记着的那一份在任务计划程序里确实没有了（手删了、文件夹没了）：记着的也清掉
            try:
                write_json_beside(log_dir / INSTALLED_FILE, installed)
                out(f"{INSTALLED_FILE} 里记着的那几条已经不在了：清掉了（以后可以装到别的文件夹）")
            except OSError:
                out(f"{INSTALLED_FILE} 改不了：换文件夹装还会被挡")
                return EXIT_ATTENTION
        return EXIT_ATTENTION if missing else EXIT_OK
    out(f"会拿掉 {folder} 里这个数据目录装的：{'、'.join(ours)}")
    if recorded is not None and recorded.where == MOVED:
        before = sorted(task.name for task in existing if task.name in ours and task.source == recorded.source)
        if before:
            out(f"其中 {'、'.join(before)} 是这个数据目录原来在 {recorded.data_dir} 时装的（搬过来、恢复过来的）")
    others = sorted(task.name for task in existing if not _owned(task, mine))
    if others:
        out(f"不是这个数据目录装的（不碰）：{'、'.join(others)}")
    if not args.yes:
        out("只说会拿掉哪几条：要拿掉加 --yes")
        return EXIT_ATTENTION if missing else EXIT_OK
    failed = []
    for name in ours:
        try:
            scheduler.delete(folder, name)  # type: ignore[attr-defined]
            out(f"  拿掉了：{folder}{name}")
        except SchedulerError as error:
            failed.append(name)
            out(f"  没拿掉：{folder}{name}（{error}）")
    installed = read_json(log_dir / INSTALLED_FILE)
    if installed:
        removed = set(ours) - set(failed)
        listed = installed.get("tasks") if isinstance(installed.get("tasks"), list) else []
        installed["tasks"] = [one for one in listed if isinstance(one, dict) and one.get("name") not in removed]  # type: ignore[union-attr]
        try:
            write_json_beside(log_dir / INSTALLED_FILE, installed)
        except OSError:
            out(f"{INSTALLED_FILE} 改不了：status 会说这几条没装上")
    return EXIT_ATTENTION if failed or missing else EXIT_OK


def _gone(
    scheduler: WindowsScheduler, installed: dict[str, object], folder: str, existing: Sequence[object], path: Path
) -> bool:
    """installed.json（path）记着的那一份在任务计划程序里确实一条都没有了（照它记的来源、它记的文件夹看）。没记来源的照旧
    当没有了。"""
    from javmem.application.operations.schedule.status import checked_folder

    recorded = installed.get("source")
    if not recorded:
        return True
    kept = checked_folder(installed, path) or DEFAULT_FOLDER  # _folder 已经核过：这里再过一道，不照没核的去列
    tasks = existing if kept == folder else scheduler.list(kept) or []  # type: ignore[attr-defined]
    return not any(getattr(task, "source", None) == recorded for task in tasks)


def _status(
    args: argparse.Namespace, settings: Settings, out: Out, scheduler: WindowsScheduler | None, platform: str
) -> int:
    from javmem.application.operations.schedule.status import describe, gather

    log_dir = _log_dir(args, settings)
    folder = check_folder(args.folder, "--folder") if args.folder else None  # 写法不对的报 2，不去问任务计划程序
    source = _source(
        args, settings, log_dir
    )  # None：没装过、也没设数据目录，只认 javmem 装的；写法不对的抛 ConfigError
    recorded = None if args.log_dir or source is None else _recorded(log_dir, source, settings)
    if recorded is not None and recorded.where == HERE:
        source = recorded.source  # 就是这里装的（换个写法装的也是）：照装的时候记的认
    found = gather(
        log_dir,
        scheduler=scheduler if platform == "windows" else None,
        folder=folder,  # type: ignore[arg-type]
        source=source,
    )
    listed = read_json(log_dir / INSTALLED_FILE).get("tasks")
    if recorded is not None and recorded.where in (MOVED, *APART) and listed:  # 记着的是原来那个数据目录装的
        problems = found["problems"]
        assert isinstance(problems, list)
        if recorded.where == MOVED:  # 先说清楚：确定原来那份不用了再换（m30 复核中等 1）
            problems.append(
                f"installed.json 记着的是原来在 {recorded.data_dir} 时装的（那边已经没有 installed.json 记着它，"
                "账本、归档、收件目录、结果库也都不在了：多半是这个数据目录搬过来、恢复过来了，那几条还照原来的"
                "日志目录写）。确定原来那份不用了，再 javmem schedule install --file 单子 --yes 照这边的换掉"
            )
        elif recorded.where == IN_USE:
            problems.append(
                f"installed.json 记着的是 {_there(recorded)} 装的：这个数据目录是从那里拷来的。{recorded.why}，"
                "这边没装，不抢它的。" + _in_use_advice(recorded)
            )
        elif recorded.where == UNREACHABLE:
            problems.append(
                f"installed.json 记着的是 {_there(recorded)} 装的，原来那份所在的地方现在找不到：{recorded.why}。"
                "认不出这个数据目录是搬过来的还是拷来的，这边没装。" + _unreachable_advice(recorded)
            )
        else:
            problems.append(
                f"installed.json 记着的是 {_there(recorded)} 装的：这个数据目录是从那里拷来的，那边还在，这边没装。"
                + _remove_there(recorded)
            )
    if args.json:
        out(json.dumps(found, ensure_ascii=False, indent=1))
    else:
        for line in describe(found):
            out(line)
    return EXIT_ATTENTION if found["problems"] else EXIT_OK


def _start(
    args: argparse.Namespace, settings: Settings, out: Out, scheduler: WindowsScheduler | None, platform: str
) -> int:
    if platform != "windows":
        out("这个系统上 javmem 不自己装，也就不替你叫 cron：手动跑 crontab 里那一行")
        return EXIT_CONFIG
    log_dir = _log_dir(args, settings)
    source = _require(_source(args, settings, log_dir), log_dir)  # 记着的来源写法不对的抛 ConfigError
    recorded = None if args.log_dir else _recorded(log_dir, source, settings)
    folder = _folder(args, log_dir)
    assert scheduler is not None  # 非 Windows 分支已经返回。
    existing = scheduler.list(folder) or []  # type: ignore[attr-defined]
    task = next((one for one in existing if one.name.lower() == str(args.name).lower()), None)
    here = recorded is not None and recorded.where == HERE
    if task is not None and recorded is not None and task.source == recorded.source:  # 要跑的是记着的那一份装的
        if recorded.where in (UNREACHABLE, IN_USE):  # 原来那边找不到、还在用：不替它跑
            out(_apart_text(recorded, [task.name]))
            return EXIT_CONFIG
        if recorded.where == MOVED:
            out(
                f"{folder}{task.name} 是这个数据目录原来在 {recorded.data_dir} 时装的（日志还照原来的目录写）："
                "确定原来那份不用了，先 javmem schedule install --file 单子 --yes 照这边的换掉，再 start"
            )
            return EXIT_CONFIG
    if task is None or not _owned(task, _mine(source, recorded) if here else frozenset({source})):
        out(f"{folder} 里没有这个数据目录装的 {args.name}")
        return EXIT_CONFIG
    scheduler.run_now(folder, task.name)  # type: ignore[attr-defined]
    out(f"请任务计划程序马上跑了 {folder}{args.name}：过一会儿看 javmem schedule status")
    return EXIT_OK


def plan_commands(plan: Plan, log_dir: Path) -> dict[str, Sequence[str]]:
    return {task.name: run_args(task, plan, log_dir) for task in plan.tasks}
