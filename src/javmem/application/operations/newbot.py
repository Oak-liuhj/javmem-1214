"""新 Bot：自动发现、人点一下确认（D256 第 8 件）。

一、单子：数据目录 logs/sources-pending.json（javmem-sources-pending/1），记着打包目录里看到了、转换配置里还没有规则的流。
   写它的是仓库外转包的小帮手：它由跑 javmem 的同一个 Python 起（javmem cycle 的 --before），用这里的 note_pending 记一条
   （连同它用的转换配置）。javmem 自己不扫打包目录（在哪、怎么认流是部署的事）。巡检（javmem patrol）读它：来源登记表里没有的
   每条报一条 source_pending；登记了、小帮手却还在记的（转换配置里还没有对得上的规则）也报。没登记以前新 Bot 的包攒在打包
   目录里：小帮手不转、不收，也不丢。

二、javmem sources add <流的编号> --bot <Bot 的名字>：照规矩拟好下面几样，先只打出来（连同这一份的指纹）；人看过、点头了，
   再跑一遍加 --yes --confirm <指纹> 才写进配置（指纹对不上就是拟出来的和看过的不一样，不写）。
   1. 区：--same-as <已登记的来源编号> 明说了是同一个 Bot（新平台上的同一个）的，进那一条来源的区、并进它在 Bot 名单里的那一条。
      不然给了 --zone 就是它。再不然 Bot 名单里已经有这个 Bot 的（只拿 Bot 的名字对某一条的显示名：plain 里的普通词、登记过的
      来源编号都不算，流的编号、来源编号也不拿来和显示名比），进那一条里登记过的来源进的那个区；那一条还没有来源的，不拟，
      列出留好的区（区名单里有、有同名身份、还没有来源进它的），叫人 --zone 选。再不然照名字拼区名（英文、数字要占名字的
      一半以上、至少 3 个，不然拼不出来）：有这个区的，不自动进（要 --zone 明说）；没有的，还有留好的区就不拟（同上），
      没有留好的才开新区。一律不放进 general（general 只放专门挑过的）。
   2. 来源登记一条：正式库、对话、进上面那个区，能带这个区原来的来源能带的敏感标记（新区不带）；新区同时登记进 domains。
   3. 转换规则一条（1.2 的包才要：给 --convert-config，或者单子上记着的那一份；单子上的流没有转换配置又没说 --no-convert 的不拟）：
      match 是“^流的编号-”，整包打这个区原来的规则整包打的敏感标记（新区不打）；新 Bot 用的身份看不到这几个标记的，不拟。已有的规则会先对上这条流的（新规则轮不到），
      或者新规则会吃掉别的流的（来源编号、单子上的流），不拟。
   4. 身份：名字就是区名，只看自己的区和 general、不带标记；已经有这个名字的身份：新区撞上的是撞名，不拟；它看不到这个区的，
      不拟；看得比“自己的区加 general、不带标记”宽的，只有 --same-as 明说了是同一个 Bot 才借（Bot 名单照名字认出来的也不算），
      借了的在打出来的第二行醒目地说。打出来的写明新 Bot 用哪个身份、它能看什么。
   5. 别名表的 Bot 名单：同一个 Bot 已经有一条的，把来源编号加进那一条；没有就新加一条（名字是来源编号，Bot 的名字也加上、
      当普通词）。别名表没写 Bot 名单的不加：写了名单就要每个对话来源都在名单里（D92）。
   只拟最窄的：要看别的区、要敏感标记的不自动给，人另改；数据这一边最窄是多打标记，所以照这个区原来的规则打。不按内容自动分区（D256）。

写的时候只往里加、不改别的：在原文上找到那一块插进去，注释、写法、开头的 BOM、换行（\\r\\n 还是 \\n）照旧。插完先在内存里
照 YAML 读一遍，和“原来的加上这几样”比，对不上就不写（认不出写法：比如 Bot 名单那一条不是 names: [...] 那种一行的写法），
报 2，打出要手动加的那几行。别名表、身份配置没配的（终端没从部署的启动脚本跑），--yes 报 2：不然只写一半；别名表有 Bot 名单、
主人的名字没配的也一样：不然核不了主人的名字和 Bot 名单撞没撞（D62）。
写进去以前，先把四份改好的样子放进临时目录，照 javmem 自己的读法读一遍（来源登记表、转换配置、别名表连同 D92、身份）：
读不通就一份都不动。只打出来的那一遍也这样读一遍，读不通的不给指纹（D263 第 6 条）。读得通再写：每份在旁边留一份原样的
拷贝（.bak-日子-时分秒），拿拷贝再核一遍拟好以后没被改过（D263 第 2 条），照“停在哪一步都读得通”的先后换上（别名表、身份、
来源登记表、转换配置）；换不上（Windows 上被别的程序开着）隔一会儿再试几回；换上的那一份照原来那一份的权限（Windows 上用
ReplaceFileW，POSIX 上照原来的权限位）。中途出了任何事（连 Ctrl+C），倒着换回原样（D263 第 1 条）：本来就是原样的不用换，
哪一份换不回去就停，剩下的是写的先后里的一截前缀，读得通；说清是哪几份、拷贝在哪。成了把单子上那一条划掉（划不掉只提醒
一句：小帮手下一回会自己划）。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import yaml

from javmem.domain.intake.sources import DEFAULT_DOMAINS, SOURCE_ID, Registry, load_registry
from javmem.shared.runtime.config import PROD, ConfigError, Settings
from javmem.shared.runtime.yamlio import load_yaml

MIN_ASCII_LETTERS = 3

PENDING_FILE = "sources-pending.json"  # 数据目录 logs/ 下
PENDING_FORMAT = "javmem-sources-pending/1"
GENERAL = "general"
ZONE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)  # 区名和来源编号一个写法
_FRAMEWORK = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
MAX_STREAM = 128  # 单子上流的编号最长多少字
MAX_TEXT = 1000  # 单子上别的文字最长多少字
COMMAND_STREAM = 64  # 巡检拼进命令里的流的编号最长多少字
BOM = "﻿"
WRITE_ORDER = ("别名表", "身份", "来源登记", "转换规则")  # 停在哪一步都读得通的先后
ADD_FORMAT = "javmem-sources-add/1"  # sources add --json 的写法（D443：工作台“自动建格子”读）
FILE_KINDS = {
    "来源登记": "sources",
    "转换规则": "convert",
    "身份": "access",
    "别名表": "lexicon",
}  # --json 里每份配置的 kind
REPLACE_TRIES = 4
EXIT_OK, EXIT_CONFIG = 0, 2

Out = Callable[[str], None]


# ---------- 单子 ----------


@dataclass(frozen=True)
class Pending:
    """单子上的一条：一条没登记的流。只有编号、名字、路径、时间和数，不抄原文。"""

    stream: str
    framework: str | None = None
    found_in: str | None = None
    first_seen: str | None = None
    last_seen: str | None = None
    waiting: int | None = None
    bot: str | None = None
    convert_config: str | None = None  # 小帮手用的转换配置：登记这条流要加一条规则

    def to_dict(self) -> dict[str, object]:
        return {key: value for key, value in self.__dict__.items() if value is not None}


_TEXT_FIELDS = ("framework", "found_in", "first_seen", "last_seen", "bot", "convert_config")


class PendingUnreadable(Exception):
    """单子读不了、写法不对。只说哪一种，不抄内容。"""


def pending_path(logs_dir: Path) -> Path:
    return logs_dir / PENDING_FILE


def _one_line_text(value: object, longest: int) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= longest
        and all(char.isprintable() for char in value)
    )


def _bad_value(key: str, value: object) -> str | None:
    """单子上一个值的毛病（没有是 None）：note_pending 写以前、read_pending 读的时候都照这个核。"""
    if key == "stream":
        return None if _one_line_text(value, MAX_STREAM) else "流的编号要是一行、不空、不超过 128 字"
    if key == "waiting":
        ok = value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
        return None if ok else "waiting 要是不小于 0 的整数"
    return None if value is None or _one_line_text(value, MAX_TEXT) else f"{key} 要是一行、不空的文字"


def read_pending(logs_dir: Path) -> list[Pending]:
    """读单子。没有这个文件是空的；读不了、写法不对抛 PendingUnreadable。开头的 BOM 照读。"""
    try:
        text = pending_path(logs_dir).read_bytes().decode("utf-8-sig")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError):
        raise PendingUnreadable("读不了") from None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise PendingUnreadable("不是 JSON") from None
    if not isinstance(data, dict) or data.get("format") != PENDING_FORMAT or not isinstance(data.get("streams"), list):
        raise PendingUnreadable(f"写法不对（要 format: {PENDING_FORMAT}，streams 是列表）")
    found: list[Pending] = []
    for item in data["streams"]:
        if not isinstance(item, dict) or set(item) - {"stream", "waiting", *_TEXT_FIELDS}:
            raise PendingUnreadable("有一条写法不对")
        for key, value in item.items():
            if (problem := _bad_value(key, value)) is not None:
                raise PendingUnreadable(f"有一条的{problem}")
        if "stream" not in item:
            raise PendingUnreadable("有一条没写流的编号")
        found.append(
            Pending(
                stream=item["stream"].strip(),
                waiting=item.get("waiting"),
                **{key: item.get(key) for key in _TEXT_FIELDS},
            )
        )
    return found


def _replace_file_windows(target: Path, replacement: Path) -> None:
    """Windows：用 ReplaceFileW 换上，换上的那一份照原来那一份的权限（DACL）。"""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    replace_file = kernel32.ReplaceFileW
    replace_file.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
    ]
    replace_file.restype = wintypes.BOOL
    if not replace_file(str(target), str(replacement), None, 0x2, None, None):  # REPLACEFILE_IGNORE_MERGE_ERRORS
        code = ctypes.get_last_error()
        error = PermissionError if code in (5, 32, 33) else OSError  # 拒绝访问、共享冲突、锁冲突：隔一会儿再试
        raise error(code, ctypes.FormatError(code).strip(), str(target))


def _replace_bytes(path: Path, data: bytes) -> None:
    """先写旁边的临时文件再换上：读的人读不到写了一半的。换上的照原来那一份的权限；被别的程序开着换不上的隔一会儿再试；
    没换成的临时文件删掉。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(data)
        existed = path.exists()
        if existed and os.name != "nt":
            shutil.copymode(path, temporary)
            try:
                status = path.stat()
                os.chown(temporary, status.st_uid, status.st_gid)
            except (AttributeError, OSError):
                pass
        for attempt in range(REPLACE_TRIES):
            try:
                if existed and os.name == "nt":
                    _replace_file_windows(path, temporary)
                else:
                    os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    raise
                time.sleep(0.2 * (attempt + 1))
    finally:
        if temporary.exists():
            if (
                not path.exists()
            ):  # 出错时原来那份已经不在了（ReplaceFileW 报 1176 那种）：新的放回原处，不留个空（复审新 7）
                try:
                    os.replace(temporary, path)
                except OSError:
                    pass
            else:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass


def _replace_text(path: Path, text: str) -> None:
    _replace_bytes(path, text.encode("utf-8"))


def _write_pending(logs_dir: Path, entries: Sequence[Pending]) -> None:
    data = {"format": PENDING_FORMAT, "streams": [entry.to_dict() for entry in entries]}
    _replace_text(pending_path(logs_dir), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def note_pending(
    logs_dir: Path,
    stream: str,
    *,
    framework: str | None = None,
    found_in: str | None = None,
    waiting: int | None = None,
    bot: str | None = None,
    convert_config: str | None = None,
    now: datetime | None = None,
) -> None:
    """小帮手用：记下一条没登记的流。已经记着的，给了的换成这一回的、没给的照旧，first_seen 留第一次的。值不对（空的、
    多行的、负数）抛 ValueError、什么都不写。单子读不了的从空的重记：它只是提醒，小帮手每一回都会把还没登记的再记一遍。"""
    given = {
        "stream": stream,
        "framework": framework,
        "found_in": found_in,
        "waiting": waiting,
        "bot": bot,
        "convert_config": convert_config,
    }
    for key, value in given.items():
        if (problem := _bad_value(key, value)) is not None:
            raise ValueError(problem)
    stream = stream.strip()
    moment = (now or datetime.now().astimezone()).replace(microsecond=0).isoformat()
    try:
        entries = read_pending(logs_dir)
    except PendingUnreadable:
        entries = []
    old = next((entry for entry in entries if entry.stream == stream), None)

    fresh = Pending(
        stream,
        framework if framework is not None or old is None else old.framework,
        found_in if found_in is not None or old is None else old.found_in,
        old.first_seen if old and old.first_seen else moment,
        moment,
        waiting if waiting is not None or old is None else old.waiting,
        bot if bot is not None or old is None else old.bot,
        convert_config if convert_config is not None or old is None else old.convert_config,
    )
    _write_pending(
        logs_dir, [fresh if entry.stream == stream else entry for entry in entries] if old else [*entries, fresh]
    )


def drop_pending(logs_dir: Path, stream: str) -> bool:
    """划掉一条（登记好了）。单子没有、读不了、没有这一条的不动，回 False。"""
    try:
        entries = read_pending(logs_dir)
    except PendingUnreadable:
        return False
    kept = [entry for entry in entries if entry.stream != stream]
    if len(kept) == len(entries):
        return False
    _write_pending(logs_dir, kept)
    return True


_PS_QUOTES = "'‘’‚‛"  # PowerShell 把这几个弯引号也当单引号（复审 L5）


def _ps_quote(text: str) -> str:
    """PowerShell 的单引号字符串：里面什么都不展开，单引号（连同当单引号用的那几个弯引号）写两遍。"""
    return "'" + "".join(char * 2 if char in _PS_QUOTES else char for char in text) + "'"


def pending_message(entry: Pending, registry: Registry) -> str:
    """巡检、sources pending 说给人听的一句。拼进命令的只有合来源编号写法的流的编号，名字、路径用单引号（审阅 L5）。"""
    parts = [entry.framework or "打包的程序没记"]
    if entry.waiting is not None:
        parts.append(f"攒了 {entry.waiting} 个包")
    if entry.first_seen:
        parts.append(f"{entry.first_seen} 起")
    about = "，".join(parts)
    if entry.stream in registry.sources:
        return (
            f"流 {entry.stream} 登记了，可转换配置里还没有对得上它的规则（小帮手还在记它，{about}）：在转换配置里加一条"
            f"（match: ^{entry.stream}-），或者确认不用转了，从单子上删掉这一条"
        )
    if not (SOURCE_ID.fullmatch(entry.stream) and len(entry.stream) <= COMMAND_STREAM):
        return (
            f"发现没登记的流 {json.dumps(entry.stream, ensure_ascii=False)}（{about}），可能是新 Bot：它的名字不能直接当"
            "来源编号，登记时用 javmem sources add 加 --source-id 另起一个（小写英文、数字和连字符）"
        )
    command = [
        f"javmem sources add {entry.stream}",
        f"--bot {_ps_quote(entry.bot)}" if entry.bot else "--bot <Bot 的名字>",
    ]
    if entry.convert_config:
        command.append(f"--convert-config {_ps_quote(entry.convert_config)}")
    return (
        f"发现没登记的流 {entry.stream}（{about}），可能是新 Bot：先跑 {' '.join(command)} 拟好配置看一眼，"
        "点头了再加 --yes --confirm <打出来的指纹>"
    )


# ---------- 拟好 ----------


class CannotEdit(Exception):
    """认不出这份配置的写法，没法照原文插进去。"""


@dataclass
class FileChange:
    """一份配置要怎么改：打给人看的几行、要手动加的那几行，和改好的全文（认不出写法的是 None，附上原因）。"""

    label: str
    path: Path
    lines: list[str]
    old_text: str = ""
    new_text: str | None = None
    why_not: str | None = None
    manual: list[str] = field(default_factory=list)


@dataclass
class Draft:
    stream: str
    source_id: str
    bot: str
    framework: str
    zone: str
    zone_new: bool
    zone_why: str
    waiting: int | None
    convert_path: Path | None = None
    zone_lines: list[str] = field(default_factory=list)  # 这个区里原来有谁、谁能看
    identity_line: str = ""
    changes: list[FileChange] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # 没配的设置：--yes 报 2（审阅 L2）
    from_list: bool = False  # 单子上有这条流
    warnings: list[str] = field(default_factory=list)  # 紧跟着头一行打的醒目提醒（借了看得宽的身份，m32 中等 1）
    identity: dict[str, object] | None = (
        None  # 新 Bot 用的身份（--json 用）：名字、新加的还是已经有的、能看什么；没配身份配置的 None
    )


def _fold(text: str) -> str:
    from javmem.domain.extraction.merge import name_key

    return name_key(text)


def zone_from_name(name: str) -> str:
    """照 Bot 的名字拼区名：NFKC、小写，不是英文和数字的地方换成连字符。英文、数字不到 3 个，或者不到名字里字母、
    数字、汉字的一半（中文名夹一个字母那种），拼不出来，回空的（审阅 M2）。"""
    text = unicodedata.normalize("NFKC", name)
    letters = [char for char in text if unicodedata.category(char)[0] in "LN"]
    ascii_letters = [char for char in letters if char.isascii()]
    if len(ascii_letters) < MIN_ASCII_LETTERS or len(ascii_letters) * 2 < len(letters):
        return ""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _scalar(text: str) -> str:
    """一个值写成 YAML：编号这种原样读得回来的直接写，别的（no、on、纯数字这种会被读成别的，带空格、冒号的）用双引号
    （JSON 的写法也是 YAML 的双引号写法）。"""
    if ZONE.fullmatch(text):
        try:
            if load_yaml(text) == text:
                return text
        except yaml.YAMLError:
            pass
    return json.dumps(text, ensure_ascii=False)


def _flow(values: Sequence[str]) -> str:
    return "[" + ", ".join(_scalar(value) for value in values) + "]"


def _quoted(names: Sequence[str]) -> str:
    """Bot 名单照别名表原来的写法：名字都用双引号。"""
    return "[" + ", ".join(json.dumps(name, ensure_ascii=False) for name in names) + "]"


def _one_line(text: str) -> str:
    """写进注释的：压成一行。"""
    return " ".join(text.split())


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


_TOP_KEY = re.compile(r"^([A-Za-z_][\w-]*)[ \t]*:(?:[ \t]|$)")


def _bare(line: str) -> str:
    """比对用：去掉行尾的换行和行首的 BOM。"""
    return line.rstrip("\r\n").lstrip(BOM)


def _top_line(lines: Sequence[str], key: str) -> int | None:
    found = [number for number, line in enumerate(lines) if (m := _TOP_KEY.match(_bare(line))) and m.group(1) == key]
    if len(found) > 1:
        raise CannotEdit(f"顶上的 {key} 写了不止一次")
    return found[0] if found else None


def _block_end(lines: Sequence[str], start: int) -> int:
    """start 那一行（顶格的键）底下这一块最后一行有内容的行的下一行：插在这里。块是到下一个顶格的键为止。"""
    last = start
    for number in range(start + 1, len(lines)):
        stripped = lines[number].strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not lines[number][0].isspace() and not stripped.startswith("-"):
            break
        last = number
    return last + 1


def _after_tail_comments(lines: Sequence[str], end: int, indent: str) -> int:
    """最后一项底下紧跟着的、缩进比项深的注释算它的（比如注释掉的一行），插在它们后面（审阅 L6 (c)）。"""
    while end < len(lines) and lines[end].strip().startswith("#") and len(_indent(lines[end])) > len(indent):
        end += 1
    return end


def _first_child(lines: Sequence[str], start: int, end: int) -> int | None:
    """start 底下第一行有内容的行（注释、空行不算）。"""
    for number in range(start + 1, end):
        stripped = lines[number].strip()
        if stripped and not stripped.startswith("#"):
            return number
    return None


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip(" "))]


def _ensure_newline(lines: list[str], at: int, newline: str) -> None:
    """插在 at 以前：前一行要有换行。"""
    if at > 0 and not lines[at - 1].endswith(("\n", "\r")):
        lines[at - 1] += newline


def _keeping_bom(action: Callable[[str], str]) -> Callable[[str], str]:
    """开头有 BOM 的：去掉 BOM 改，改完放回去（审阅 L6 (a)）。"""

    def run(text: str) -> str:
        return BOM + action(text[1:]) if text.startswith(BOM) else action(text)

    return run


def _insert_mapping(text: str, key: str, entry_key: str, fields: Sequence[tuple[str, str]], comment: str = "") -> str:
    """在顶上的 key 那一块（映射）的最后加一项 entry_key，底下是 fields（已经写成 YAML 的值）。块空着的也行。"""
    newline = _newline(text)
    lines = text.splitlines(keepends=True)
    start = _top_line(lines, key)
    if start is None:
        raise CannotEdit(f"没有顶上的 {key}")
    rest = _bare(lines[start]).split(":", 1)[1].strip()
    if rest and not rest.startswith("#"):
        raise CannotEdit(f"{key} 不是分行写的映射")
    end = _block_end(lines, start)
    child = _first_child(lines, start, end)
    indent = _indent(lines[child]) if child is not None else "  "
    if not indent or (child is not None and lines[child].lstrip().startswith("-")):
        raise CannotEdit(f"{key} 底下不是映射")
    inner = indent * 2
    if child is not None:  # 照第一项底下那一行的缩进
        grandchild = _first_child(lines, child, end)
        if grandchild is not None and len(_indent(lines[grandchild])) > len(indent):
            inner = _indent(lines[grandchild])
    end = _after_tail_comments(lines, end, indent)
    block = [f"{indent}{_scalar(entry_key)}:{f'  # {_one_line(comment)}' if comment else ''}{newline}"]
    block += [f"{inner}{name}: {value}{newline}" for name, value in fields]
    _ensure_newline(lines, end, newline)
    return "".join([*lines[:end], *block, *lines[end:]])


def _insert_list_item(text: str, key: str, fields: Sequence[tuple[str, str]], comment: str = "") -> str:
    """在顶上的 key 那一块（列表，一项一个映射）的最后加一项。"""
    newline = _newline(text)
    lines = text.splitlines(keepends=True)
    start = _top_line(lines, key)
    if start is None:
        raise CannotEdit(f"没有顶上的 {key}")
    end = _block_end(lines, start)
    child = _first_child(lines, start, end)
    if child is None or not lines[child].lstrip().startswith("- "):
        raise CannotEdit(f"{key} 底下不是分行写的列表")
    indent = _indent(lines[child])
    end = _after_tail_comments(lines, end, indent)
    block = []
    for number, (name, value) in enumerate(fields):
        lead = f"{indent}- " if number == 0 else f"{indent}  "
        tail = f"  # {_one_line(comment)}" if number == 0 and comment else ""
        block.append(f"{lead}{name}: {value}{tail}{newline}")
    _ensure_newline(lines, end, newline)
    return "".join([*lines[:end], *block, *lines[end:]])


_FLOW_LINE = re.compile(
    r"^(?P<head>[ \t]*(?:-[ \t]+)?(?P<key>[A-Za-z_][\w-]*)[ \t]*:[ \t]*)(?P<flow>\[[^\[\]#]*\])(?P<tail>[ \t]*(?:#.*)?)$"
)


def _append_to_flow(line: str, value: str) -> str:
    """一行里的 [a, b] 后面加一个值：照原来的写法，只在 ] 前面插。"""
    body = line.rstrip("\r\n")
    ending = line[len(body) :]
    match = _FLOW_LINE.match(body)
    if match is None:
        raise CannotEdit("不是一行写完的列表")
    flow = match.group("flow")
    inside = flow[1:-1].rstrip()
    added = f"[{value}]" if not inside.strip() else f"[{inside}, {value}]"
    return f"{match.group('head')}{added}{match.group('tail')}{ending}"


def _add_domain(text: str, zone: str) -> str:
    """来源登记表的 domains 加一个区。没写 domains 的（用的是默认那六个）在最上面一个顶格的键前面加一行。"""
    newline = _newline(text)
    lines = text.splitlines(keepends=True)
    start = _top_line(lines, "domains")
    if start is None:
        first = next((number for number, line in enumerate(lines) if _TOP_KEY.match(_bare(line))), None)
        if first is None:
            raise CannotEdit("来源登记表里没有顶格的键")
        line = f"domains: {_flow([*DEFAULT_DOMAINS, zone])}{newline}"
        return "".join([*lines[:first], line, *lines[first:]])
    if _FLOW_LINE.match(lines[start].rstrip("\r\n")):
        lines[start] = _append_to_flow(lines[start], _scalar(zone))
        return "".join(lines)
    end = _block_end(lines, start)
    child = _first_child(lines, start, end)
    if child is None or not lines[child].lstrip().startswith("- "):
        raise CannotEdit("domains 的写法认不出")
    _ensure_newline(lines, end, newline)
    return "".join([*lines[:end], f"{_indent(lines[child])}- {_scalar(zone)}{newline}", *lines[end:]])


def _bot_entry_line(lines: Sequence[str], start: int, end: int, number: int) -> int:
    """Bot 名单第 number 条（从 0 数）那一行：要是 “- names: [...]” 一行写完的。"""
    items = [index for index in range(start + 1, end) if lines[index].lstrip().startswith("- ")]
    if number >= len(items):
        raise CannotEdit("Bot 名单的条数和读出来的对不上")
    index = items[number]
    match = _FLOW_LINE.match(lines[index].rstrip("\r\n"))
    if match is None or match.group("key") != "names":
        raise CannotEdit("Bot 名单那一条不是 names: [...] 一行写完的")
    return index


def _extend_bot(text: str, number: int, name: str) -> str:
    lines = text.splitlines(keepends=True)
    start = _top_line(lines, "bots")
    if start is None:
        raise CannotEdit("没有顶上的 bots")
    index = _bot_entry_line(lines, start, _block_end(lines, start), number)
    lines[index] = _append_to_flow(lines[index], json.dumps(name, ensure_ascii=False))
    return "".join(lines)


def _new_bot(text: str, names: Sequence[str], plain: Sequence[str], comment: str) -> str:
    fields = [("names", _quoted(names))]
    if plain:
        fields.append(("plain", _quoted(plain)))
    return _insert_list_item(text, "bots", fields, comment)


def _read(path: Path) -> tuple[str, object]:
    try:
        raw = path.read_bytes()
    except OSError:
        raise ConfigError(f"{path.name} 读不了") from None
    try:
        text = raw.decode("utf-8")
        return text, load_yaml(text)
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError):
        raise ConfigError(f"{path.name} 不是合法的 UTF-8 YAML") from None


def _same(change: FileChange, expected: object) -> None:
    """改好的全文照 YAML 读出来要和“原来的加上这几样”一模一样：不一样的不写。"""
    if change.new_text is None:
        return
    try:
        got = load_yaml(change.new_text)
    except (yaml.YAMLError, RecursionError):
        got = None
    if got != expected:
        change.new_text, change.why_not = None, "插进去以后读出来和要加的对不上（写法认不出）"


def _edit(change: FileChange, action: Callable[[str], str]) -> None:
    try:
        change.new_text = _keeping_bom(action)(change.old_text)
    except CannotEdit as error:
        change.new_text, change.why_not = None, str(error)


def _block_text(key: str, fields: Sequence[tuple[str, str]], comment: str = "", item: bool = False) -> list[str]:
    """认不出写法时叫人手动加的那几行（审阅 L6 (d)）。"""
    if item:
        lines = [
            f"- {name}: {value}" if number == 0 else f"  {name}: {value}" for number, (name, value) in enumerate(fields)
        ]
    else:
        lines = [f"{_scalar(key)}:"] + [f"  {name}: {value}" for name, value in fields]
    if comment:
        lines[0] += f"  # {_one_line(comment)}"
    return lines


# ---------- 区和身份 ----------


@dataclass(frozen=True)
class ZonePick:
    zone: str
    new: bool
    why: str
    entry: int | None  # Bot 名单里同一个 Bot 是第几条（没有是 None）：新来源编号加进那一条
    same_as: str | None = (
        None  # --same-as 明说了和哪一条已登记的来源是同一个 Bot：看得宽的身份只有这样才借（m32 中等 1）
    )


def _entry_names(item: object) -> list[str]:
    return (
        [str(name) for name in item["names"]] if isinstance(item, dict) and isinstance(item.get("names"), list) else []
    )


def _display_names(item: object, registered: Collection[str]) -> list[str]:
    """Bot 名单一条里拿来认“同一个 Bot”的显示名：names 里不在 plain 里的（plain 是普通词，审阅 M2 (c)），也不是登记过的
    来源编号（来源编号不拿来和 Bot 的名字比，m32 中等 1）。"""
    plain = item.get("plain") if isinstance(item, dict) and isinstance(item.get("plain"), list) else []
    skip = {_fold(str(name)) for name in plain} | {_fold(name) for name in registered}
    return [name for name in _entry_names(item) if _fold(name) not in skip]


def _sources_in(registry: Registry, zone: str) -> list[str]:
    return sorted(source.id for source in registry.sources.values() if zone in source.default_domain)


def _routed_into(rules: Sequence[object], zone: str) -> list[str]:
    """转换规则里进这个区的来源。"""
    return sorted({str(getattr(rule, "source", "")) for rule in rules if zone in getattr(rule, "domain", ())})


def _reserved_zones(registry: Registry, identities: object, rules: Sequence[object]) -> list[str]:
    """先留好的区（m32 中等 3）：区名单里有、有同名的窄身份，登记表、转换规则里却还没有来源进它。是给还没打包的 Bot 留的。
    同名身份看得宽的（看全部、带标记）不算：那不是留给新 Bot 的，借也借不了（m33 低 D）。"""
    if not isinstance(identities, Mapping):
        return []
    return [
        zone
        for zone in registry.domains
        if zone != GENERAL
        and zone in identities
        and _narrow(identities[zone], zone)
        and not _sources_in(registry, zone)
        and not _routed_into(rules, zone)
    ]


def _reserved_text(reserved: Sequence[str], rules_known: bool = True) -> str:
    text = f"留好的区（有同名的身份、还没有来源）：{'、'.join(reserved) if reserved else '没有'}"
    if reserved and not rules_known:  # m33 低 D
        text += "（没看转换规则：没给转换配置，规则可能已经往这几个区里放包，可能不准）"
    return text


def _not_general(pick: ZonePick) -> ZonePick:
    if pick.zone == GENERAL:
        raise ConfigError("新 Bot 不放进 general（general 只放专门挑过的东西）：加 --zone 换一个区")
    return pick


def _same_as(args: argparse.Namespace, bots: list, registry: Registry, entry: int | None, said: str) -> ZonePick:
    """--same-as 明说了和哪一条已登记的来源是同一个 Bot：进它的区、并进它在 Bot 名单里的那一条。和名字认出来的、--zone 对不上的报 2。"""
    same = registry.sources.get(args.same_as)
    if same is None:
        raise ConfigError(f"--same-as 要写一条已经登记的来源编号（{args.same_as} 没登记）")
    if same.env != PROD or same.channel != "chat":  # 新 Bot 登记成正式库、对话（m33 低 C）
        raise ConfigError(f"--same-as 要写一条正式库、对话的来源（{same.id} 是 {same.env} 库、{same.channel}）")
    if len(same.default_domain) != 1:
        raise ConfigError(
            f"来源 {same.id} 进的不止一个区（{'、'.join(same.default_domain)}）：认不出新 Bot 该进哪一个，"
            "改用 --zone 选"
        )
    zone = same.default_domain[0]
    if args.zone and args.zone != zone:
        raise ConfigError(f"--same-as 和 --zone 对不上：{same.id} 进的是 {zone}，--zone 写的是 {args.zone}")
    home = next(
        (number for number, item in enumerate(bots) if _fold(same.id) in {_fold(name) for name in _entry_names(item)}),
        None,
    )
    if bots and home is None:
        raise ConfigError(f"--same-as 写的 {same.id} 不在别名表的 Bot 名单里：认不出它是哪一个 Bot")
    if entry is not None and entry != home:
        raise ConfigError(f"{said}，--same-as 写的 {same.id} 在第 {(home or 0) + 1} 条：对不上。先弄清是哪一个 Bot")
    return ZonePick(zone, False, f"你说它和已登记的来源 {same.id} 是同一个 Bot（--same-as）", home, same.id)


def _pick_zone(
    args: argparse.Namespace,
    bot: str,
    bots: list,
    registry: Registry,
    reserved: Sequence[str] = (),
    rules_known: bool = True,
) -> ZonePick:
    key = _fold(bot)
    same_as = getattr(args, "same_as", None)
    source_named = next((source for source in registry.sources if _fold(source) == key), None)
    if source_named is not None and same_as != source_named:  # 明说了就是这一条的，照走（m33 低 B）
        if same_as:
            raise ConfigError(
                f"Bot 的名字 {bot} 是另一条已经登记的来源的编号，和 --same-as 写的 {same_as} 对不上："
                "--bot 写这个 Bot 叫什么"
            )
        raise ConfigError(
            f"Bot 的名字 {bot} 是一条已经登记的来源的编号：是同一个 Bot 就加 --same-as {source_named} 明说"
            "（进它的区、用它的身份，--bot 照写这个编号也行）；不然 --bot 写这个 Bot 叫什么"
        )
    # 只拿 Bot 的名字对显示名（m32 中等 1）：流的编号、来源编号和显示名长得一样（去掉空格、不分大小写）也不算
    matched = next(
        (
            (number, name)
            for number, item in enumerate(bots)
            for name in _display_names(item, registry.sources)
            if _fold(name) == key
        ),
        None,
    )
    entry = matched[0] if matched else None
    said = (
        (
            f"Bot 的名字 {bot} 对上了 Bot 名单第 {matched[0] + 1} 条（{_entry_names(bots[matched[0]])[0]} 那一条）"
            f"里的 {matched[1]}"
        )
        if matched
        else ""
    )
    if getattr(args, "same_as", None):
        return _not_general(_same_as(args, bots, registry, entry, said))
    if args.zone:
        if not ZONE.fullmatch(args.zone):
            raise ConfigError("--zone 只能写小写英文、数字和连字符")
        return _not_general(
            ZonePick(
                args.zone,
                args.zone not in registry.domains,
                f"你给的；{said}，新来源编号并进那一条" if said else "你给的",
                entry,
            )
        )
    if entry is not None:
        names = {_fold(name) for name in _entry_names(bots[entry])}
        zones = sorted(
            {
                zone
                for source in registry.sources.values()
                if _fold(source.id) in names
                for zone in source.default_domain
            }
        )
        if len(zones) > 1:
            raise ConfigError(f"{said}，它的来源在好几个区里（{'、'.join(zones)}）：加 --zone 选一个")
        if zones:
            return _not_general(ZonePick(zones[0], False, f"{said}，进它的来源的区", entry))
        # Bot 名单认出来了，它却还没有登记过的来源：它的区多半先留好了，不照名字另开（m32 中等 3）
        raise ConfigError(
            f"{said}，可它还没有登记过的来源：它进哪个区要你选。{_reserved_text(reserved, rules_known)}。"
            "加 --zone 选一个（真要开新区，--zone 写新区名）"
        )
    zone = zone_from_name(bot)
    if not zone:
        raise ConfigError(
            "Bot 的名字拼不出区名（英文字母、数字要有 3 个以上，还要占名字的一半以上）：加 --zone 写一个区名。"
            f"{_reserved_text(reserved, rules_known)}"
        )
    if zone == GENERAL:
        raise ConfigError("新 Bot 不放进 general（general 只放专门挑过的东西）：加 --zone 换一个区")
    # 照名字碰上已有的区，一律要 --zone 明说（复审 M2）：别的来源的包照转换规则、照包头也能进这个区，登记表里看不出来
    others = _sources_in(registry, zone)
    if others:
        raise ConfigError(
            f"区 {zone} 里原来有：{'、'.join(others)}。和它们不是同一个 Bot 的话，加 --zone 换一个区；"
            f"是同一个 Bot（新平台上的同一个），加 --same-as {others[0] if len(others) == 1 else '<其中一条的来源编号>'}"
            f"（进它的区、用它的身份）；或者加 --zone {zone} 明说"
        )
    if zone in registry.domains:
        raise ConfigError(
            f"区 {zone} 已经有了（登记表里看不出谁的包进它，可转换规则、包头也可能把包放进去）：不自动进。"
            f"确定要进它就加 --zone {zone} 明说，不然加 --zone 另起一个区"
        )
    if reserved:  # 还有留好的区没接上：可能就是给它留的，不自动开新区、新身份（m32 中等 3）
        raise ConfigError(
            f"照名字拼出来的区 {zone} 是新的，可还有{_reserved_text(reserved, rules_known)}。是给它留的就加 --zone 选那一个；"
            f"真是新 Bot、要开新区，加 --zone {zone} 明说"
        )
    return ZonePick(zone, True, "照名字开的新区", entry)


def _scope_text(fields: object) -> str:
    """一个身份能看什么，说给人听。"""
    if not isinstance(fields, Mapping):
        return "写法认不出"
    partitions, sensitive = fields.get("partitions"), fields.get("sensitive")
    if partitions == "*":
        zones = "看全部的区"
    elif isinstance(partitions, list) and partitions:
        zones = "、".join(str(name) for name in partitions)
    else:
        zones = "一个区都看不到"
    if sensitive == "*":
        marks = "全部敏感标记"
    elif isinstance(sensitive, list) and sensitive:
        marks = "标记 " + "、".join(str(name) for name in sensitive)
    else:
        marks = "不带敏感标记"
    env = fields.get("env")
    return f"{zones}，{marks}" + ("" if env == PROD else f"（库写的是 {env}）")


def _sees(fields: object, zone: str) -> bool:
    partitions = fields.get("partitions") if isinstance(fields, Mapping) else None
    return partitions == "*" or (isinstance(partitions, list) and zone in partitions)


def _narrow(fields: object, zone: str) -> bool:
    """只看自己的区（加 general）、不带标记、正式库：新 Bot 借得的身份。"""
    if not isinstance(fields, Mapping):
        return False
    partitions = fields.get("partitions")
    return (
        fields.get("env") == PROD
        and isinstance(partitions, list)
        and zone in partitions
        and set(partitions) <= {zone, GENERAL}
        and fields.get("sensitive") == []
    )


def _zone_stamps(rules: Sequence[object], zone: str) -> list[str]:
    """这个区原来的规则整包打的敏感标记（m32 中等 2）：新规则照打。数据这一边多打标记才是最窄：不照打的话，能看这个区、
    不带这个标记的身份，原来一个包都看不到，新平台的包却全看得到。"""
    return sorted(
        {str(mark) for rule in rules if zone in getattr(rule, "domain", ()) for mark in getattr(rule, "sensitive", ())}
    )


def _zone_carries(registry: Registry, rules: Sequence[object], zone: str) -> list[str]:
    """这个区原来的来源能带的敏感标记（包头标了才有，m33 中等 A：是许可，不是整包打）：新来源照给。规则整包打的也要能带，
    不然收件拒收，所以一起算上。"""
    marks = {
        str(mark) for source in registry.sources.values() if zone in source.default_domain for mark in source.may_carry
    }
    return sorted(marks | set(_zone_stamps(rules, zone)))


def _sees_marks(fields: object, marks: Sequence[str]) -> bool:
    """这个身份带不带这几个标记（"*" 是全部）。"""
    sensitive = fields.get("sensitive") if isinstance(fields, Mapping) else None
    return sensitive == "*" or (isinstance(sensitive, list) and set(marks) <= {str(mark) for mark in sensitive})


def _stamp_problem(zone: str, stamps: Sequence[str], scope: str, new: bool) -> str:
    """新 Bot 用的身份看不到新规则整包打的标记：它自己新平台的包它也看不到（m33 中等 A）。"""
    fix = f"先在身份配置里加好带这几个标记的 {zone} 身份" if new else f"先在身份配置里给 {zone} 加上这几个标记"
    return (
        f"新规则照这个区原来的规则整包打 {'、'.join(stamps)}，新 Bot 用的身份 {zone}（{'新加的，' if new else ''}"
        f"它能看：{scope}）不带这几个标记，它自己新平台的包也看不到：{fix}，再登记；不然加 --zone 换一个区"
    )


def _zone_lines(
    registry: Registry,
    identities: object,
    zone: str,
    rules: Sequence[object] = (),
    existing: bool = False,
    stamps: Sequence[str] = (),
    carries: Sequence[str] = (),
    rules_known: bool = True,
    adding_rule: bool = True,
) -> list[str]:
    """这个区里原来有谁（登记表、转换规则里进它的）、原来的规则整包打哪些标记、来源能带哪些、哪些身份看得到它（审阅 M2 (4)、
    复审 M2、m32 中等 2、m33 中等 A）。"""
    lines = []
    others = _sources_in(registry, zone)
    if others:
        lines.append(f"这个区里原来有：{'、'.join(others)}")
    routed = sorted(
        {str(getattr(rule, "source", "")) for rule in rules if zone in getattr(rule, "domain", ())} - set(others)
    )
    if routed:
        lines.append(f"转换规则里进这个区的：{'、'.join(routed)}")
    if existing:
        if rules_known:
            later = "" if adding_rule else "（这一回不加规则）"
            lines.append(
                f"这个区原来的规则整包打：{'、'.join(stamps)}{later or '（新规则照打）'}"
                if stamps
                else f"这个区原来的规则不整包打敏感标记{later}"
            )
        else:
            lines.append("没看转换规则（没给转换配置）：这个区原来的规则整包打什么不知道")
        lines.append(
            f"这个区原来的来源能带：{'、'.join(carries)}（包头标了才有；新来源照给）"
            if carries
            else "这个区原来的来源不带敏感标记"
        )
        lines.append("包头写这个区的包也会进来（新格式的包由打包方写区）：新 Bot 的身份都看得到")
    if isinstance(identities, Mapping):
        seeing = sorted(
            str(name)
            for name, fields in identities.items()
            if isinstance(fields, Mapping)
            and isinstance(fields.get("partitions"), list)
            and zone in fields["partitions"]
        )
        everything = sorted(
            str(name)
            for name, fields in identities.items()
            if isinstance(fields, Mapping) and fields.get("partitions") == "*"
        )
        line = f"能看这个区的身份：{'、'.join(seeing) if seeing else '还没有'}"
        if everything:
            line += f"（另外看全部的：{'、'.join(everything)}）"
        lines.append(line)
    return lines


# ---------- 拟好 ----------


def _check_rules(
    path: Path, registry: Registry, stream: str, source_id: str, match: str, pending: Sequence[Pending]
) -> None:
    """新规则会不会被已有的挡死，会不会吃掉别的流（审阅 M4）：拿“流的编号-0”这样的包号去试。"""
    from javmem.application.intake.convert12 import load_convert_config

    probe = f"{stream}-0"
    blockers = [
        rule.pattern.pattern for rule in load_convert_config(path, registry).rules if rule.pattern.search(probe)
    ]
    if blockers:
        raise ConfigError(
            f"已有的规则 {'、'.join(blockers)} 会先对上这条流的包（转换时第一条对上的算数），新规则一个包都"
            "轮不到：先把那几条写紧一点再加"
        )
    pattern = re.compile(match)
    others = sorted(
        {
            name
            for name in [*registry.sources, *(entry.stream for entry in pending)]
            if name not in (stream, source_id) and pattern.search(f"{name}-0")
        }
    )
    if others:
        raise ConfigError(
            f"新规则 {match} 会吃掉别的流的包：{'、'.join(others)}（它们的包号也是这样开头）：先给这条流另起一个"
            "流的编号，或者把规则写紧一点手动加"
        )


def make_draft(args: argparse.Namespace, settings: Settings) -> Draft:
    """拟好要改的几份配置（不写）。设置、参数不对抛 ConfigError。"""
    stream = args.stream.strip()
    source_id = (args.source_id or stream).strip()
    if not SOURCE_ID.fullmatch(source_id):
        raise ConfigError("来源编号只能有小写英文、数字和连字符：流的编号不是这样的，加 --source-id 另起一个")
    if settings.sources_file is None:
        raise ConfigError("没有设置 JAVMEM_SOURCES_FILE")
    registry = load_registry(settings.sources_file)
    if source_id in registry.sources:
        raise ConfigError(f"来源 {source_id} 已经登记了")
    try:  # 单子上记着的拿来当默认（Bot 的名字、打包的程序、转换配置）；没设数据目录、单子读不了的不用它
        listed = read_pending(settings.logs_dir) if settings.data_dir is not None else []
    except PendingUnreadable:
        listed = []
    pending = next((entry for entry in listed if entry.stream == stream), None)
    bot = (args.bot or (pending.bot if pending else None) or "").strip()
    if not bot:
        raise ConfigError("要写 --bot <Bot 的名字>（单子上也没记着）")
    framework = (args.framework or (pending.framework if pending else None) or "").strip()
    if not _FRAMEWORK.fullmatch(framework):
        raise ConfigError("要写 --framework（小写英文、数字和连字符，比如打包的程序叫什么；单子上也没记着）")
    if args.no_convert and args.convert_config:
        raise ConfigError("--convert-config 和 --no-convert 只能写一个")
    convert_text = args.convert_config or (pending.convert_config if pending and not args.no_convert else None)
    if convert_text is None and pending is not None and not args.no_convert:
        raise ConfigError(
            "这条流是小帮手从 1.2 打包目录里记下的，要加一条转换规则：加 --convert-config <转换配置>"
            "（新格式的包、确实不用转的，加 --no-convert）"
        )

    lexicon_text, lexicon_data = ("", None)
    if settings.lexicon_file is not None:
        lexicon_text, lexicon_data = _read(settings.lexicon_file)
    bots = lexicon_data.get("bots") if isinstance(lexicon_data, dict) else None
    bots = bots if isinstance(bots, list) else []
    access_text, access_data = ("", None)
    if settings.access_file is not None:
        access_text, access_data = _read(settings.access_file)
    identities = access_data.get("identities") if isinstance(access_data, dict) else None
    from javmem.application.intake.convert12 import load_convert_config

    rules: Sequence[object] = ()
    rules_known = False
    if convert_text:
        rules = load_convert_config(Path(convert_text), registry).rules
        rules_known = True
    elif (
        pending is not None and pending.convert_config
    ):  # 不加规则（--no-convert）也照单子上的转换配置看一眼（m33 低 D）
        try:
            rules = load_convert_config(Path(pending.convert_config), registry).rules
            rules_known = True
        except (ConfigError, OSError):
            rules = ()
    pick = _pick_zone(args, bot, bots, registry, _reserved_zones(registry, identities, rules), rules_known)
    zone = pick.zone
    draft = Draft(
        stream,
        source_id,
        bot,
        framework,
        zone,
        pick.new,
        pick.why,
        pending.waiting if pending else None,
        from_list=pending is not None,
    )
    # 照这个区原来的（m32 中等 2）：新规则整包打的只取规则整包打的，来源能带的只给新来源（m33 中等 A）
    stamps = [] if pick.new else _zone_stamps(rules, zone)
    marks = [] if pick.new else _zone_carries(registry, rules, zone)
    draft.zone_lines = _zone_lines(
        registry,
        identities,
        zone,
        rules,
        existing=not pick.new,
        stamps=stamps,
        carries=marks,
        rules_known=rules_known,
        adding_rule=bool(convert_text),
    )

    # 1. 来源登记
    sources_text, sources_data = _read(settings.sources_file)
    note = (args.note or f"{bot}（javmem sources add 加的）").strip()
    entry_fields = [
        ("note", _scalar(note)),
        ("framework", _scalar(framework)),
        ("env", PROD),
        ("channel", "chat"),
        ("default_domain", _flow([zone])),
        ("may_carry", _flow(marks)),
    ]
    change = FileChange("来源登记", settings.sources_file, [], sources_text)
    if pick.new:
        change.lines.append(f"domains 加上 {zone}")
        change.manual.append(f"domains 里加上 {_scalar(zone)}")
    carried = f"能带敏感标记 {'、'.join(marks)}（照这个区原来的）" if marks else "不带敏感标记"
    change.lines.append(f"sources 加上 {source_id}：进 {zone}，正式库、对话，{carried}")
    change.manual += ["sources 底下加：", *("  " + line for line in _block_text(source_id, entry_fields))]

    def edit_sources(text: str) -> str:
        return _insert_mapping(_add_domain(text, zone) if pick.new else text, "sources", source_id, entry_fields)

    _edit(change, edit_sources)
    expected = copy.deepcopy(sources_data)
    if isinstance(expected, dict):
        if pick.new:
            expected["domains"] = [*expected.get("domains", list(DEFAULT_DOMAINS)), zone]
        if isinstance(expected.get("sources"), dict):
            expected["sources"][source_id] = {
                "note": note,
                "framework": framework,
                "env": PROD,
                "channel": "chat",
                "default_domain": [zone],
                "may_carry": list(marks),
            }
    _same(change, expected)
    draft.changes.append(change)

    # 2. 转换规则（1.2 的包）
    if convert_text:
        path = Path(convert_text)
        convert_body, convert_data = _read(path)
        match = f"^{stream}-" if SOURCE_ID.fullmatch(stream) else f"^{re.escape(stream)}-"
        _check_rules(path, registry, stream, source_id, match, listed)
        draft.convert_path = path
        stamped = f"，整包打 {'、'.join(stamps)}（照这个区原来的规则）" if stamps else ""
        change = FileChange(
            "转换规则", path, [f"rules 加一条：包号照 {match} 认，转成 {source_id}，进 {zone}{stamped}"], convert_body
        )
        plain_match = match == f"^{stream}-" and load_yaml(match) == match  # 原来的规则都是这样不加引号写的
        fields = [
            ("match", match if plain_match else json.dumps(match, ensure_ascii=False)),
            ("source", _scalar(source_id)),
            ("framework", _scalar(framework)),
            ("domain", _flow([zone])),
            ("sensitive", _flow(stamps)),
        ]
        change.manual = ["rules 底下加：", *("  " + line for line in _block_text("", fields, item=True))]
        _edit(change, lambda text: _insert_list_item(text, "rules", fields))
        expected = copy.deepcopy(convert_data)
        if isinstance(expected, dict) and isinstance(expected.get("rules"), list):
            expected["rules"].append(
                {
                    "match": match,
                    "source": source_id,
                    "framework": framework,
                    "domain": [zone],
                    "sensitive": list(stamps),
                }
            )
        _same(change, expected)
        draft.changes.append(change)
    elif args.no_convert:
        draft.notes.append("说了不用转（--no-convert）：不加转换规则，新格式的包由打包方直接投")
    else:
        draft.notes.append("没给 --convert-config：不加转换规则（新格式的包由打包方直接投，不用转）")

    # 3. 身份
    if settings.access_file is None:
        draft.missing.append("身份配置（JAVMEM_ACCESS_FILE）")
        draft.identity_line = "新 Bot 用的身份：没配身份配置，不知道"
    elif isinstance(identities, Mapping) and zone in identities:
        existing, scope = identities[zone], _scope_text(identities[zone])
        if pick.new:
            raise ConfigError(
                f"身份配置里已经有 {zone} 这个身份（它能看：{scope}），可区名单里还没有 {zone} 这个区："
                "撞名了，新 Bot 不能借这个身份。加 --zone 换一个区名"
            )
        if isinstance(existing, Mapping) and existing.get("env") != PROD:  # 库不对不是“看得宽”（m33 低 C）
            raise ConfigError(
                f"身份 {zone} 是 {existing.get('env')} 库的（它能看：{scope}）：新 Bot 的来源登记成正式库，"
                "用这个身份查不到它自己的包。先改身份配置，或者加 --zone 换一个区"
            )
        if not _sees(existing, zone):
            raise ConfigError(
                f"{zone} 这个身份看不到区 {zone}（它能看：{scope}）：先改身份配置，或者加 --zone 换一个区"
            )
        if convert_text and stamps and not _sees_marks(existing, stamps):  # m33 中等 A
            raise ConfigError(_stamp_problem(zone, stamps, scope, new=False))
        if not _narrow(existing, zone):
            if pick.same_as is None:  # 看得宽的只有明说了才借，Bot 名单照名字认出来的也不算（m32 中等 1）
                here = _sources_in(registry, zone)
                hint = (
                    "这个区里还没有登记过的来源，借不了"
                    if not here
                    else f"确实是同一个 Bot（新平台上的同一个），加 --same-as "
                    f"{here[0] if len(here) == 1 else '<其中一条的来源编号：' + '、'.join(here) + '>'} 明说"
                )
                raise ConfigError(
                    f"身份 {zone} 能看的不止 {zone} 和 general（它能看：{scope}）：看得宽的身份不自动借给新 Bot。"
                    f"{hint}；不然加 --zone 换一个区"
                )
            draft.warnings.append(
                f"注意：新 Bot 将用看得宽的身份 {zone}（它能看：{scope}）：你用 --same-as {pick.same_as} "
                "说了它和那一条是同一个 Bot"
            )
        draft.identity_line = f"新 Bot 用的身份（JAVMEM_CALLER）：{zone}（已经有，不动），它能看：{scope}"
        draft.identity = {
            "name": zone,
            "new": False,
            "env": existing.get("env"),
            "partitions": existing.get("partitions"),
            "sensitive": existing.get("sensitive"),
            "narrow": _narrow(existing, zone),
        }
    else:
        if convert_text and stamps:  # 新加的身份不带标记（只拟最窄的），看不到新规则整包打的包（m33 中等 A）
            raise ConfigError(_stamp_problem(zone, stamps, f"{zone}、general，不带敏感标记", new=True))
        draft.identity_line = (
            f"新 Bot 用的身份（JAVMEM_CALLER）：{zone}（新加的），它能看：{zone}、general，不带敏感标记"
        )
        draft.identity = {
            "name": zone,
            "new": True,
            "env": PROD,
            "partitions": [zone, GENERAL],
            "sensitive": [],
            "narrow": True,
        }
        change = FileChange(
            "身份",
            settings.access_file,
            [f"identities 加上 {zone}：只看 {zone} 和 {GENERAL}，不带敏感标记"],
            access_text,
        )
        fields = [("env", PROD), ("partitions", _flow([zone, GENERAL])), ("sensitive", "[]")]
        comment = f"{bot}：javmem sources add 加的"
        change.manual = ["identities 底下加：", *("  " + line for line in _block_text(zone, fields, comment))]
        _edit(change, lambda text: _insert_mapping(text, "identities", zone, fields, comment))
        expected = copy.deepcopy(access_data)
        if isinstance(expected, dict) and "identities" in expected and expected["identities"] is None:
            expected["identities"] = {}  # identities: 空着的（审阅 L6 (b)）
        if isinstance(expected, dict) and isinstance(expected.get("identities"), dict):
            expected["identities"][zone] = {"env": PROD, "partitions": [zone, GENERAL], "sensitive": []}
        _same(change, expected)
        draft.changes.append(change)

    # 4. 别名表的 Bot 名单
    if settings.lexicon_file is None:
        draft.missing.append("别名表（JAVMEM_LEXICON_FILE）")
    elif not bots:
        draft.notes.append("别名表没写 Bot 名单：不加（写了名单就要每个对话来源都在名单里，D92）")
    else:
        assert isinstance(lexicon_data, dict)  # 有 bots 名单才能走到这里
        expected_lexicon = copy.deepcopy(lexicon_data)
        if pick.entry is not None:
            first = str(bots[pick.entry].get("names", ["?"])[0])
            change = FileChange(
                "别名表",
                settings.lexicon_file,
                [f"Bot 名单里 {first} 那一条（同一个 Bot）加上 {source_id}"],
                lexicon_text,
            )
            change.manual = [f"names 里加上 {json.dumps(source_id, ensure_ascii=False)}"]
            number = pick.entry
            _edit(change, lambda text: _extend_bot(text, number, source_id))
            expected_lexicon["bots"][number]["names"].append(source_id)
        else:
            plain = [bot] if _fold(bot) != _fold(source_id) else []
            change = FileChange(
                "别名表",
                settings.lexicon_file,
                [f"Bot 名单新加一条：{source_id}" + (f"，{bot}（当普通词）" if plain else "")],
                lexicon_text,
            )
            fields = [("names", _quoted([source_id, *plain]))] + ([("plain", _quoted(plain))] if plain else [])
            change.manual = ["bots 底下加：", *("  " + line for line in _block_text("", fields, item=True))]
            _edit(change, lambda text: _new_bot(text, [source_id, *plain], plain, "javmem sources add 加的"))
            new_entry: dict[str, object] = {"names": [source_id, *plain]}
            if plain:
                new_entry["plain"] = list(plain)
            expected_lexicon["bots"].append(new_entry)
        _same(change, expected_lexicon)
        draft.changes.append(change)
    for missing in draft.missing:
        draft.notes.append(f"没配{missing}：这一样不加，加了 --yes 也不写（从部署的启动脚本跑，它把设置都读进来）")
    if bots and settings.owner_file is None:  # m32 低 2
        draft.missing.append("主人的名字（JAVMEM_OWNER_FILE）")
        draft.notes.append(
            "没配主人的名字（JAVMEM_OWNER_FILE）：读一遍时核不了主人的名字和 Bot 名单撞没撞（D62），加了 --yes 也不写"
            "（不然写进去以后，按时跑的一轮写账可能每回报设置不对；从部署的启动脚本跑，它把设置都读进来）"
        )
    return draft


def fingerprint(draft: Draft) -> str:
    """这一份的指纹：拟出来的几样、每份配置原来的和改好的全文都算在里面。人看过的就是这一份（审阅 L1）。"""
    digest = hashlib.sha256()
    for part in (
        draft.stream,
        draft.source_id,
        draft.bot,
        draft.framework,
        draft.zone,
        draft.identity_line,
        *draft.notes,
        *draft.zone_lines,
        *draft.warnings,
    ):
        digest.update(part.encode("utf-8") + b"\0")
    for change in draft.changes:
        for part in (change.label, str(change.path), change.old_text, change.new_text or "", change.why_not or ""):
            digest.update(part.encode("utf-8") + b"\0")
    return digest.hexdigest()[:10]


# ---------- 写进去 ----------


def _backup_name(path: Path, stamp: str) -> Path:
    candidate = path.with_name(f"{path.name}.bak-{stamp}")
    number = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.bak-{stamp}-{number}")
        number += 1
    return candidate


def _check_after(draft: Draft, settings: Settings, convert_file: Path | None) -> None:
    """照 javmem 自己的读法读一遍：来源登记表、转换配置（头一条对上这条流的是新规则）、别名表（连同 D92、主人的名字）、
    新 Bot 用的身份（看得到这个区，看得到新规则转出来的包，m33 中等 A）。"""
    from javmem.application.extraction.write import writer_options
    from javmem.application.intake.convert12 import load_convert_config
    from javmem.domain.governance.access import UnknownIdentity, load_identity, sees

    registry = load_registry(settings.sources_file)
    source = registry.sources.get(draft.source_id)
    if source is None or draft.zone not in source.default_domain:
        raise ConfigError("读出来的来源登记表里没有这一条")
    first = None
    if convert_file is not None:
        probe = f"{draft.stream}-0"
        first = next(
            (rule for rule in load_convert_config(convert_file, registry).rules if rule.pattern.search(probe)), None
        )
        if first is None or first.source != draft.source_id:
            raise ConfigError("读出来的转换配置里，头一条对上这条流的规则不是新加的那一条")
    if settings.lexicon_file is not None:
        writer_options(settings)
    if settings.access_file is not None:
        try:
            identity = load_identity(replace(settings, caller=draft.zone))
        except UnknownIdentity:
            raise ConfigError(f"读出来的身份配置里 {draft.zone} 这个身份读不通") from None
        if identity.partitions is not None and draft.zone not in identity.partitions:
            raise ConfigError(f"{draft.zone} 这个身份看不到区 {draft.zone}")
        if first is not None and not sees(identity, first.domain, first.sensitive):
            raise ConfigError(f"{draft.zone} 这个身份看不到新规则转出来的包（整包打 {'、'.join(first.sensitive)}）")


def _check_before(draft: Draft, settings: Settings) -> None:
    """动文件以前：改好的几份放进临时目录（别名表旁边的合并记录一起拷），照 javmem 的读法读一遍；读不通就一份都不动
    （审阅 M5 (1)）。"""
    from javmem.domain.language.lexicon import merges_path

    with tempfile.TemporaryDirectory(prefix="javmem-newbot-") as folder:
        moved: dict[Path, Path] = {}
        for number, change in enumerate(draft.changes):
            target = Path(folder) / str(number) / change.path.name
            target.parent.mkdir()
            target.write_bytes((change.new_text or "").encode("utf-8"))
            moved[change.path] = target
        lexicon = settings.lexicon_file
        if lexicon is not None and lexicon in moved:
            merges = merges_path(lexicon)
            if merges.exists():
                shutil.copy2(merges, merges_path(moved[lexicon]))

        def place(path: Path | None) -> Path | None:
            return moved.get(path, path) if path is not None else None

        checking = replace(
            settings,
            sources_file=place(settings.sources_file),
            access_file=place(settings.access_file),
            lexicon_file=place(lexicon),
        )
        _check_after(draft, checking, place(draft.convert_path))


def _same_bytes(path: Path, backup: Path) -> bool:
    """这一份现在和原样的拷贝一字不差（读不了的当不一样）。"""
    try:
        return path.read_bytes() == backup.read_bytes()
    except OSError:
        return False


def _restore(backups: Sequence[tuple[FileChange, Path]]) -> list[str]:
    """倒着换回原样（D263 第 1 条）。写的先后是“停在哪一步都读得通”，所以倒着换，哪一份换不回去就停：剩下的是写的先后里的
    一截前缀，照样读得通。原来一份不行接着换下一份（审阅 M5 (2)），剩下的可能正好是“来源登记了、Bot 名单里没有”那种读不通的。
    内容本来就是原样的（没换上的）不用换：不然一份没动过、又换不上的会挡住真换上了的那几份。回没换回去的那几份：头一份是换不
    回去的，后面是为了剩下的读得通没再往回换的。"""
    for index in range(len(backups) - 1, -1, -1):
        change, backup = backups[index]
        if _same_bytes(change.path, backup):
            continue
        try:
            _replace_bytes(change.path, backup.read_bytes())
        except BaseException as error:  # noqa: BLE001 - 换不回去就停，连 Ctrl+C
            left = [f"{change.path.name}（{type(error).__name__}，原样的拷贝在 {backup}）"]
            left += [
                f"{earlier.path.name}（为了剩下的读得通没再往回换，原样的拷贝在 {copy}）"
                for earlier, copy in reversed(backups[:index])
                if not _same_bytes(earlier.path, copy)
            ]
            return left
    return []


def apply_draft(draft: Draft, settings: Settings, stamp: str) -> list[Path]:
    """写进去：先在临时目录里读一遍；读得通再留原样的拷贝、照“停在哪一步都读得通”的先后一份一份换上；中途出了任何事都
    把每一份换回原样（换不回去的说清楚）。回留下的拷贝。"""
    blocked = [change for change in draft.changes if change.new_text is None]
    if blocked:
        raise ConfigError(
            "有认不出写法的配置，一份都没写："
            + "；".join(f"{c.path.name}：{c.why_not}" for c in blocked)
            + "。照上面打出来的手动加"
        )
    for change in draft.changes:  # 拟的时候以后有人改过的，不盖
        if change.path.read_bytes().decode("utf-8", errors="replace") != change.old_text:
            raise ConfigError(f"{change.path.name} 在拟好以后被改过：一份都没写，再跑一遍")
    _check_before(draft, settings)
    ordered = sorted(draft.changes, key=lambda change: WRITE_ORDER.index(change.label))
    backups: list[tuple[FileChange, Path]] = []
    try:
        for change in ordered:
            backup = _backup_name(change.path, stamp)
            shutil.copy2(change.path, backup)
            backups.append((change, backup))
        # 在临时目录里读一遍的那几秒里别人改了的（D263 第 2 条）：拿留下的拷贝再和拟好时的原文比一遍，对不上一份都不换
        for change, backup in backups:
            if backup.read_bytes().decode("utf-8", errors="replace") != change.old_text:
                raise ConfigError(f"{change.path.name} 在拟好以后被改过：一份都没写，再跑一遍")
        for change in ordered:
            _replace_bytes(change.path, (change.new_text or "").encode("utf-8"))
        _check_after(draft, settings, draft.convert_path)
    except BaseException as error:
        failed = _restore(backups)
        if failed:
            raise ConfigError(
                f"写到一半出错（{type(error).__name__}），换回原样时这几份没换回去：{'；'.join(failed)}。"
                "照括号里的拷贝，照列的先后一份一份手动换回去（每换一份都读得通）"
            ) from error
        raise
    return [backup for _, backup in backups]


# ---------- 命令 ----------


def add_arguments(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="sources_command", required=True)
    add = commands.add_parser(
        "add", help="新 Bot：照规矩拟好区、来源登记、转换规则、身份、Bot 名单；不加 --yes 只打出来"
    )
    add.add_argument("stream", help="流的编号（打包目录里的名字，1.2 包号的开头）")
    add.add_argument("--bot", help="Bot 的名字；单子上记着的可以不写")
    add.add_argument("--zone", help="进哪个区；不写照规矩拟")
    add.add_argument(
        "--same-as",
        metavar="来源编号",
        help="明说它和这一条已登记的来源是同一个 Bot（新平台上的同一个）：进它的区、并进它在 Bot 名单里的那一条；"
        "它的身份看得宽的，只有这样明说了才借",
    )
    add.add_argument("--source-id", help="来源编号，默认就是流的编号（流的编号不合来源编号的写法时要写）")
    add.add_argument("--framework", help="打包的程序叫什么（小写英文、数字和连字符）；单子上记着的可以不写")
    add.add_argument("--note", help="来源登记里的说明，默认“Bot 的名字（javmem sources add 加的）”")
    add.add_argument(
        "--convert-config",
        metavar="convert-1.2.yaml",
        help="1.2 的包要的转换配置：同时加一条规则；单子上记着的可以不写",
    )
    add.add_argument("--no-convert", action="store_true", help="不加转换规则（新格式的包，不用转）")
    add.add_argument("--yes", action="store_true", help="写进配置（不加只打出来）；要带 --confirm")
    add.add_argument("--confirm", metavar="指纹", help="不加 --yes 时打出来的这一份的指纹：写的就是看过的那一份")
    add.add_argument(
        "--json",
        action="store_true",
        help="机器读的输出（给工作台）：只打一份 JSON（拟好的单子、指纹、要写哪几份、写完各自的 sha256），"
        "人看的那几行不打；出错照旧在标准错误里说、退出码 2",
    )
    pending = commands.add_parser("pending", help="看单子上没登记的流、登记了却还没转换规则的流（只读）")
    pending.add_argument("--json", action="store_true", help="输出 JSON")


def _added_lines(old: str, new: str) -> list[str]:
    """改好的比原来多出来、换掉的那几行（照真正的差异，原来别处也有的同样一行也算上）。"""
    import difflib

    before, after = old.lstrip(BOM).splitlines(), new.lstrip(BOM).splitlines()
    shown: list[str] = []
    for tag, _, _, start, end in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            shown.extend(after[start:end])
    return shown


def _show(draft: Draft, out: Out) -> None:
    waiting = f"；单子上记着攒了 {draft.waiting} 个包" if draft.waiting is not None else ""
    out(f"新 Bot：{draft.bot}（流 {draft.stream}，来源编号 {draft.source_id}，打包的 {draft.framework}{waiting}）")
    for warning in draft.warnings:
        out(warning)
    out(f"区：{draft.zone}，{'新区' if draft.zone_new else '已有的区'}（{draft.zone_why}）")
    for line in draft.zone_lines:
        out(f"  {line}")
    if draft.identity_line:
        out(draft.identity_line)
    for change in draft.changes:
        out(f"{change.label}（{change.path}）：")
        for line in change.lines:
            out(f"  {line}")
        if change.new_text is None:
            out(f"  这一份认不出写法（{change.why_not}），不会自动写")
            if len(change.manual) == 1:
                out(f"  照这样手动加：{change.manual[0]}")
            else:
                out("  照这样手动加：")
                for line in change.manual:
                    out(f"    {line}")
        else:
            for line in _added_lines(change.old_text, change.new_text):
                out(f"    + {line}")
    for note in draft.notes:
        out(note)


def _list_pending(args: argparse.Namespace, settings: Settings, out: Out) -> int:
    try:
        entries = read_pending(settings.logs_dir)
    except PendingUnreadable as error:
        out(f"logs/{PENDING_FILE} 读不了（{error}）")
        return EXIT_CONFIG
    registry = load_registry(settings.sources_file)
    if args.json:
        out(
            json.dumps(
                [{**entry.to_dict(), "registered": entry.stream in registry.sources} for entry in entries],
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK
    waiting = [entry for entry in entries if entry.stream not in registry.sources]
    for entry in waiting:
        count = entry.waiting if entry.waiting is not None else "?"
        out(
            f"{entry.stream}（{entry.framework or '打包的程序没记'}，攒了 {count} 个包，{entry.first_seen or '?'} 起）"
            + (f"：Bot 叫 {entry.bot}" if entry.bot else "")
        )
    for entry in entries:
        if entry.stream in registry.sources:
            out(f"{entry.stream}：登记了，可转换配置里还没有对得上它的规则（小帮手还在记它）")
    out(f"没登记的流 {len(waiting)} 条")
    return EXIT_OK


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _on_disk(path: Path, expected: str) -> bool | None:
    """这一份现在的 sha256 是不是写进去的那一份（读不了的 None）。"""
    try:
        return _sha256(path.read_bytes()) == expected
    except OSError:
        return None


def _machine_view(draft: Draft, seen: str, backups: Sequence[Path] | None = None) -> dict[str, object]:
    """--json 打的那一份（ADD_FORMAT，D443）：拟好的单子（流、来源编号、Bot、进哪个区、新 Bot 用的身份）、指纹、要写的每一份
    配置（kind、路径、写成什么样的 sha256：就是 apply_draft 换上去的那几个字节）。写了的（backups 不是 None）每份再加原样的
    拷贝在哪、写完那一刻读回来的 sha256 对不对得上（on_disk）；单子上那一条划掉没有（pending_dropped）由 run 划完再填。
    认不出写法的那一份没有 sha256，带上要手动加的几行。只拿 Draft 里已经有的，拟和写都不因为它变。"""
    files: list[dict[str, object]] = []
    for change in draft.changes:
        data = change.new_text.encode("utf-8") if change.new_text is not None else None
        one: dict[str, object] = {
            "kind": FILE_KINDS[change.label],
            "label": change.label,
            "path": str(change.path),
            "auto": data is not None,
            "why_not": change.why_not,
            "lines": list(change.lines),
            "manual": list(change.manual) if data is None else [],
            "sha256": _sha256(data) if data is not None else None,
        }
        if backups is not None and data is not None:
            one["backup"] = next(
                (
                    str(backup)
                    for backup in backups
                    if backup.parent == change.path.parent and backup.name.startswith(f"{change.path.name}.bak-")
                ),
                None,
            )
            one["on_disk"] = _on_disk(change.path, _sha256(data))
        files.append(one)
    return {
        "format": ADD_FORMAT,
        "written": backups is not None,
        "can_write": not draft.missing and all(change.new_text is not None for change in draft.changes),
        "fingerprint": seen,
        "stream": draft.stream,
        "source_id": draft.source_id,
        "bot": draft.bot,
        "framework": draft.framework,
        "waiting": draft.waiting,
        "from_list": draft.from_list,
        "zone": draft.zone,
        "zone_new": draft.zone_new,
        "zone_why": draft.zone_why,
        "zone_lines": list(draft.zone_lines),
        "identity": draft.identity,
        "files": files,
        "warnings": list(draft.warnings),
        "notes": list(draft.notes),
        "missing": list(draft.missing),
    }


def _dump(view: Mapping[str, object]) -> str:
    return json.dumps(view, ensure_ascii=False, indent=2, default=str)  # default：身份配置里写法怪的值照字面说


def run(args: argparse.Namespace, settings: Settings, *, out: Out = print, stamp: str | None = None) -> int:
    if args.sources_command == "pending":
        return _list_pending(args, settings, out)

    machine = getattr(args, "json", False)  # --json：人看的那几行都不打，最后只打一份 JSON（D443）

    def say(line: str) -> None:
        if not machine:
            out(line)

    draft = make_draft(args, settings)
    _show(draft, say)
    if not args.yes and not draft.missing and all(change.new_text is not None for change in draft.changes):
        # 只打出来的这一遍也先在临时目录里读一遍（D263 第 6 条、m32 第 11 条）：读不通的不给指纹，免得点了头才知道
        try:
            _check_before(draft, settings)
        except ConfigError as error:
            raise ConfigError(f"拟好的这一份在临时目录里读不通（{error}）：不给指纹，什么都没写") from None
    seen = fingerprint(draft)
    if not args.yes:
        if machine:
            out(_dump(_machine_view(draft, seen)))
            return EXIT_OK
        out(f"这一份的指纹：{seen}（看过没问题，再跑一遍加上 --yes --confirm {seen} 写进配置）")
        out("只打出来了，什么都没写。")
        return EXIT_OK
    if not args.confirm:
        raise ConfigError(f"--yes 要带上 --confirm <指纹>：写的要是看过的那一份。上面打出来的这一份，指纹是 {seen}")
    if args.confirm != seen:
        raise ConfigError(
            f"指纹对不上：现在拟出来的这一份（{seen}）和你看过的那一份（{args.confirm}）不一样，什么都没写。"
            "看一遍上面打出来的，再照新的指纹写"
        )
    if draft.missing:
        raise ConfigError(
            f"没配{'、'.join(draft.missing)}：只写一半、或者核不全就写的话，按时跑的一轮会报设置不对。"
            "从部署的启动脚本跑"
        )
    stamp = stamp or settings.now().strftime("%Y%m%d-%H%M%S")
    backups = apply_draft(draft, settings, stamp)
    view = (
        _machine_view(draft, seen, backups) if machine else {}
    )  # 写完那一刻就读回来核 sha256（D443：补 ack 以前拿它比）
    say(
        "写好了："
        + "、".join(change.label for change in draft.changes)
        + "。原样的拷贝："
        + "、".join(b.name for b in backups)
    )
    dropped: bool | None = None
    if settings.data_dir is not None:
        try:
            dropped = drop_pending(settings.logs_dir, draft.stream)
        except OSError as error:  # 单子只是提醒：写好了的不因为它报错（审阅 L3）
            say(f"单子上那一条没划掉（{type(error).__name__}）：小帮手下一回会自己划掉，不用管")
        else:
            if dropped and draft.convert_path is not None:
                say(f"单子上 {draft.stream} 划掉了：下一轮小帮手就开始转它攒着的包")
            elif dropped:
                say(f"单子上 {draft.stream} 划掉了")
    if machine:
        view["pending_dropped"] = dropped
        out(_dump(view))
    return EXIT_OK
