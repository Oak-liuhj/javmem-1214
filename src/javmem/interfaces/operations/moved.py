"""计划任务的“数据目录换了地方”（D314 ③，H3.23 减肥：从 javmem.interfaces.operations.schedule_cli 原样劈出来）：installed.json 记着的是别处装的时，认
它是搬过来的、拷来的、那边还在用还是找不到（_old_place），每一种怎么说（apart_text、status_problem 这些）。正式库的数据目
录没换过，不装这一半：cli 照指纹、日志目录认得出是这里装的就不问它；没装时记着的是别处装的一律当别处的（cli.moved_half）。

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
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from javmem.application.operations.schedule.plan import DEFAULT_FOLDER
from javmem.application.operations.schedule.runlog import INSTALLED_FILE, read_json
from javmem.interfaces.operations.schedule_cli import COPIED, IN_USE, MOVED, UNREACHABLE, Recorded
from javmem.shared.runtime.config import Settings

STORE_DIR = "l3"  # L3 结果库：抽取不写 --store 时就在数据目录底下这一个（备份、演练也照它拿锁）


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


def apart_text(recorded: Recorded, names: Sequence[str]) -> str:
    """记着的是原来那边的（拷来的、原来那边还在用、找不到）：那几条怎么说。"""
    if recorded.where == UNREACHABLE:
        return _unreachable_text(recorded, names)
    if recorded.where == IN_USE:
        return _in_use_text(recorded, names)
    return _copied_text(recorded, names)


def status_problem(recorded: Recorded) -> str:
    """status 多报的那一条：installed.json 记着的是原来那个数据目录装的（搬过来的、拷来的、那边还在用、找不到）。"""
    if recorded.where == MOVED:  # 先说清楚：确定原来那份不用了再换（m30 复核中等 1）
        return (
            f"installed.json 记着的是原来在 {recorded.data_dir} 时装的（那边已经没有 installed.json 记着它，"
            "账本、归档、收件目录、结果库也都不在了：多半是这个数据目录搬过来、恢复过来了，那几条还照原来的"
            "日志目录写）。确定原来那份不用了，再 javmem schedule install --file 单子 --yes 照这边的换掉"
        )
    if recorded.where == IN_USE:
        return (
            f"installed.json 记着的是 {_there(recorded)} 装的：这个数据目录是从那里拷来的。{recorded.why}，"
            "这边没装，不抢它的。" + _in_use_advice(recorded)
        )
    if recorded.where == UNREACHABLE:
        return (
            f"installed.json 记着的是 {_there(recorded)} 装的，原来那份所在的地方现在找不到：{recorded.why}。"
            "认不出这个数据目录是搬过来的还是拷来的，这边没装。" + _unreachable_advice(recorded)
        )
    return (
        f"installed.json 记着的是 {_there(recorded)} 装的：这个数据目录是从那里拷来的，那边还在，这边没装。"
        + _remove_there(recorded)
    )
