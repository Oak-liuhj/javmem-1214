"""配置：都从环境变量读，前缀 JAVMEM_。

路径、身份这些放这里；模型密钥不走这个模块，用到的地方自己读环境变量，不打印。
真实的配置和数据都放仓库外。
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path, PurePosixPath, PureWindowsPath

MAX_MINUTE = 59
MAX_ZONE_HOURS = 14
MIN_LOG_PATH_PARTS = 2

ENV_DATA_DIR = "JAVMEM_DATA_DIR"
ENV_SOURCES_FILE = "JAVMEM_SOURCES_FILE"
ENV_ACCESS_FILE = "JAVMEM_ACCESS_FILE"
ENV_CALLER = "JAVMEM_CALLER"
ENV_TIMEZONE = "JAVMEM_TIMEZONE"
ENV_STALE_HOURS = "JAVMEM_STALE_HOURS"
ENV_REDACTION_FILE = "JAVMEM_REDACTION_FILE"
ENV_OWNER_FILE = "JAVMEM_OWNER_FILE"
ENV_LEXICON_FILE = "JAVMEM_LEXICON_FILE"
ENV_QUERY_LOG = (
    "JAVMEM_QUERY_LOG"  # D243 ③：问答日志，数据目录里的相对路径；不设就是关（javmem.application.query.qalog）
)
ENV_OUTWARD_FILE = "JAVMEM_OUTWARD_FILE"  # D387 ①：放出名单（话题、里外格、管理人、能说的地方），不设就是没开明说才放
ENV_WATCH_FILES = "JAVMEM_WATCH_FILES"  # H3.5 丁：巡检盯着的文件（身份表、启动器这些“门”），绝对路径，用 ; 隔开
MAX_WATCH_FILES = 64

PROD = "prod"
TEST = "test"
LIBRARY_NAMES = (PROD, TEST)

DEFAULT_STALE_HOURS = 26.0
MAX_STALE_HOURS = 8760.0  # 一年

_OFFSET = re.compile(r"([+-])(\d{2}):(\d{2})", re.ASCII)


class ConfigError(Exception):
    """配置缺了或者写错了。消息里不放配置文件的内容。"""


def parse_timezone(value: str) -> tzinfo:
    """时区只认固定偏移（+08:00）和 UTC。这样不用依赖系统的时区库。"""
    text = value.strip()
    if text.upper() == "UTC":
        return timezone.utc
    match = _OFFSET.fullmatch(text)
    if match is None:
        raise ConfigError(f"{ENV_TIMEZONE} 要写成 +08:00 这样的偏移，或者 UTC")
    sign, hours, minutes = match.groups()
    if int(hours) > MAX_ZONE_HOURS or int(minutes) > MAX_MINUTE:
        raise ConfigError(f"{ENV_TIMEZONE} 的偏移超出范围")
    delta = timedelta(hours=int(hours), minutes=int(minutes))
    return timezone(-delta if sign == "-" else delta)


def _optional_path(env: Mapping[str, str], name: str) -> Path | None:
    value = env.get(name, "").strip()
    return Path(value).resolve() if value else None


QUERY_LOG_DIR = "logs"  # 问答日志只放数据目录的 logs/ 底下（D243 修补）
QUERY_LOG_SUFFIX = ".jsonl"
_QUERY_LOG_TAKEN = (".merges.jsonl",)  # javmem 自己的 .jsonl：别名表旁边的合并记录（javmem.domain.language.lexicon）
_WINDOWS_DEVICES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"{name}{digit}" for name in ("COM", "LPT") for digit in "0123456789¹²³"),
    }
)
_BAD_PATH_CHARS = frozenset('<>:"|?*') | frozenset(chr(code) for code in range(32))


def query_log_relative(text: str) -> str:
    """问答日志的写法（`JAVMEM_QUERY_LOG`，也给 `logs/query-log-files.json` 记着的那几本用）：数据目录 `logs/` 底下的一个
    `.jsonl`，相对数据目录写（比如 `logs/query-log.jsonl`；/、\\ 都算分隔，./ 照去掉算）。这些报配置错误：盘符、根目录开头的，
    带 ..、冒号、控制字符、<>"|?* 的，哪一段是点、空格收尾的（`Windows` 会悄悄去掉），设备名（NUL、CON 这些），
    不在 `logs/` 底下的、不以 `.jsonl` 结尾的（账本、结果库、被拒的日志、状态文件都不是），javmem 自己的
    `*.merges.jsonl`（别名表旁边的合并记录）。返回统一成 / 的写法。"""
    text = text.strip()
    if PureWindowsPath(text).anchor or PurePosixPath(text).anchor:
        raise ConfigError(
            f"{ENV_QUERY_LOG} 写数据目录里的相对路径，比如 logs/query-log.jsonl（不写盘符，不从根目录写）"
        )
    parts = [part for part in re.split(r"[\\/]", text) if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ConfigError(f"{ENV_QUERY_LOG} 不能写 ..：问答日志只放数据目录里")
    if any(char in _BAD_PATH_CHARS for part in parts for char in part):
        raise ConfigError(f'{ENV_QUERY_LOG} 不能写冒号、控制字符、<>"|?* 这些字')
    if any(
        part.endswith((".", " ")) or part.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_DEVICES for part in parts
    ):
        raise ConfigError(f"{ENV_QUERY_LOG} 的哪一段不能用点、空格收尾，也不能是 NUL、CON 这类设备名")
    name = parts[-1] if parts else ""
    if (
        len(parts) < MIN_LOG_PATH_PARTS
        or parts[0] != QUERY_LOG_DIR
        or not name.endswith(QUERY_LOG_SUFFIX)
        or name == QUERY_LOG_SUFFIX
    ):
        raise ConfigError(
            f"{ENV_QUERY_LOG} 要写数据目录 logs/ 底下的一个文件（.jsonl），比如 logs/query-log.jsonl"
            "（账本、被拒的日志这些 javmem 自己的文件不行）"
        )
    if name.endswith(_QUERY_LOG_TAKEN):
        raise ConfigError(
            f"{ENV_QUERY_LOG} 不能用 *.merges.jsonl 这个名字：那是 javmem 自己的文件（别名表旁边的合并记录）"
        )
    return "/".join(parts)


def inside_repo(path: Path) -> bool:
    """这个目录在不在 javmem 的仓库里（有 .git、有 src/javmem 的那一层底下）：输出里有原话、金标准的，不能进仓库。
    原来住在 javmem.scoring.run（打分搬进额外那一份以后，正式库这几处还要用，D314 ③）；那边留着一行转手。"""
    for folder in (path.resolve(), *path.resolve().parents):
        if (folder / ".git").exists() and (folder / "src" / "javmem").is_dir():
            return True
    return False


def _query_log(env: Mapping[str, str], data_dir: Path | None) -> str | None:
    """JAVMEM_QUERY_LOG：问答日志放数据目录里哪个文件（写法见 query_log_relative）。这样它跟着数据目录走：备份、恢复核对、
    删除演练拷出来的那一份各是各的。数据目录在仓库里的也拒（日志里有问话，不能进仓库）。没设的是 None（关着）。"""
    text = env.get(ENV_QUERY_LOG, "").strip()
    if not text:
        return None
    relative = query_log_relative(text)
    if data_dir is not None and inside_repo(data_dir / relative):
        raise ConfigError(f"{ENV_QUERY_LOG} 落在仓库里了（数据目录在仓库里）：问答日志里有问话，数据目录要放仓库外")
    return relative


def _watch_files(env: Mapping[str, str]) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    """JAVMEM_WATCH_FILES（H3.5 丁）：巡检盯着有没有变的文件。写绝对路径，用 ; 隔开，空的段不算，重复的算一个，最多
    MAX_WATCH_FILES 个。写错的段不报配置错误（它在正式库的启动设置里，哪条命令都读：错一个字不能让每天的整理、备份、
    查询都停下，H3.5 审查 #4）：跳过它，说明记下来，巡检报 watch_files_unreadable。回 (盯着的, 写错的说明)。"""
    text = env.get(ENV_WATCH_FILES, "").strip()
    paths: list[Path] = []
    problems: list[str] = []
    for index, part in enumerate((one.strip() for one in text.split(";")), 1):
        if not part:
            continue
        try:
            if not Path(part).is_absolute():
                problems.append(f"第 {index} 段不是绝对路径")
                continue
            paths.append(Path(part).resolve())
        except (OSError, ValueError):
            problems.append(f"第 {index} 段不像路径")
    unique = list(dict.fromkeys(paths))
    if len(unique) > MAX_WATCH_FILES:
        problems.append(f"超过 {MAX_WATCH_FILES} 个，后面 {len(unique) - MAX_WATCH_FILES} 个没盯")
        unique = unique[:MAX_WATCH_FILES]
    return tuple(unique), tuple(problems)


# 巡检盯着的快慢（巡检加快慢检查，11-16）：越攒越多、攒多了写账会慢的几样，到了这些数就提醒，见开发说明“巡检”
ENV_PATROL_REVIEW_MAX = "JAVMEM_PATROL_REVIEW_MAX"
ENV_PATROL_GROUP_MAX = "JAVMEM_PATROL_GROUP_MAX"
ENV_PATROL_ENTITIES_MAX = "JAVMEM_PATROL_ENTITIES_MAX"
ENV_PATROL_DISK_RATIO = "JAVMEM_PATROL_DISK_RATIO"
ENV_PATROL_WRITE_RATIO = "JAVMEM_PATROL_WRITE_RATIO"
ENV_PATROL_WRITE_RUNS = "JAVMEM_PATROL_WRITE_RUNS"
ENV_PATROL_WRITE_MIN_RUNS = "JAVMEM_PATROL_WRITE_MIN_RUNS"
ENV_PATROL_RECOUNTED = "JAVMEM_PATROL_RECOUNTED"
_MAX_COUNT = 10**9
_MAX_RATIO = 100.0


def _env_count(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    text = env.get(name, "").strip()
    if not text:
        return default
    try:
        value = int(text)
    except ValueError:
        raise ConfigError(f"{name} 要写成 {low} 到 {high} 的整数") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} 要写成 {low} 到 {high} 的整数")
    return value


def _env_ratio(env: Mapping[str, str], name: str, default: float, low: float, *, above: bool) -> float:
    """倍数：above 是要大于 low，不然至少 low；最多 _MAX_RATIO。nan、inf 也是 float，一样不认。"""
    text = env.get(name, "").strip()
    if not text:
        return default
    rule = f"{name} 要写成倍数，{'大于' if above else '至少'} {low:g}，最多 {_MAX_RATIO:g}"
    try:
        value = float(text)
    except ValueError:
        raise ConfigError(rule) from None
    if not math.isfinite(value) or not (value > low if above else value >= low) or value > _MAX_RATIO:
        raise ConfigError(rule)
    return value


@dataclass(frozen=True)
class PatrolLimits:
    """巡检盯着的快慢到了这些数就提醒。现在都不慢，可会越攒越多（收件变慢报告第 4 节）。"""

    review_items: int = 2000  # 待确认（没处理的加处理过的）超过这么多条
    group_facts: int = 1000  # 事实最多的那一组超过这么多条
    entities: int = 20000  # 实体、别名任一超过这么多个
    disk_ratio: float = 2.0  # 账本所在的磁盘剩下的不到账本（连同 -wal）的这么多倍
    write_ratio: float = 2.0  # 最近一次写账按窗口算，是前几次（窗口数差不多的）中间数的这么多倍或更多
    write_runs: int = 30  # 和窗口数差不多的前这么多次比
    write_min_runs: int = 5  # 窗口数差不多、能拿来比的写账（连同最近一次）不到这么多次不报
    recounted: bool = False  # 报不报点名撤回过的话又有人说了、重新算数了（withdrawn_recounted，4b）：心跳、谷歌表、loop 都知道这一种以后才开

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> PatrolLimits:
        """从环境变量构造本地配置并校验必要字段。"""
        return cls(
            review_items=_env_count(env, ENV_PATROL_REVIEW_MAX, cls.review_items, 1, _MAX_COUNT),
            group_facts=_env_count(env, ENV_PATROL_GROUP_MAX, cls.group_facts, 1, _MAX_COUNT),
            entities=_env_count(env, ENV_PATROL_ENTITIES_MAX, cls.entities, 1, _MAX_COUNT),
            disk_ratio=_env_ratio(env, ENV_PATROL_DISK_RATIO, cls.disk_ratio, 1.0, above=False),
            write_ratio=_env_ratio(env, ENV_PATROL_WRITE_RATIO, cls.write_ratio, 1.0, above=True),
            write_runs=_env_count(env, ENV_PATROL_WRITE_RUNS, cls.write_runs, 1, 1000),
            write_min_runs=_env_count(env, ENV_PATROL_WRITE_MIN_RUNS, cls.write_min_runs, 2, 1000),
            recounted=bool(_env_count(env, ENV_PATROL_RECOUNTED, int(cls.recounted), 0, 1)),
        )


@dataclass(frozen=True)
class Library:
    """正式库或测试库：收件目录、归档和账本各是各的，互不相通。"""

    name: str
    inbox: Path
    archive: Path
    db_path: Path


@dataclass(frozen=True)
class Settings:
    """当前进程的目录、库和身份设置。"""

    data_dir: Path | None
    sources_file: Path | None
    access_file: Path | None
    caller: str | None
    timezone: tzinfo
    stale_hours: float = DEFAULT_STALE_HOURS
    redaction_file: Path | None = None
    owner_file: Path | None = None  # D62：主人的名字
    lexicon_file: Path | None = None  # J2.14：别名表和词典
    clock: Callable[[], datetime] | None = None  # 测试用，平时是现在
    patrol: PatrolLimits = field(default_factory=PatrolLimits)  # 巡检盯着的快慢到了多少提醒
    query_log: str | None = None  # D243 ③：问答日志，数据目录里的相对路径（/ 写法）；None 就是关
    watch_files: tuple[Path, ...] = ()  # H3.5 丁：巡检盯着有没有变的文件（JAVMEM_WATCH_FILES）
    watch_problems: tuple[str, ...] = ()  # JAVMEM_WATCH_FILES 里写错、没盯的段（巡检报，不报配置错误）
    outward_file: Path | None = None  # D387 ①：放出名单（javmem.application.governance.outward）；None 是没开

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """从环境变量构造本地配置并校验必要字段。"""
        env = os.environ if env is None else env

        tz_text = env.get(ENV_TIMEZONE, "").strip()
        # 没配时用这台机器现在的偏移
        tz = parse_timezone(tz_text) if tz_text else datetime.now().astimezone().tzinfo

        stale_text = env.get(ENV_STALE_HOURS, "").strip()
        try:
            stale_hours = float(stale_text) if stale_text else DEFAULT_STALE_HOURS
        except ValueError:
            raise ConfigError(f"{ENV_STALE_HOURS} 要写成小时数") from None
        # nan 和 inf 也是 float，太大的数算时间时会溢出
        if not 0 < stale_hours <= MAX_STALE_HOURS:
            raise ConfigError(f"{ENV_STALE_HOURS} 要大于 0，最多 {MAX_STALE_HOURS:.0f}")
        patrol = PatrolLimits.from_env(env)
        data_dir = _optional_path(env, ENV_DATA_DIR)
        watch_files, watch_problems = _watch_files(env)

        return cls(
            data_dir=data_dir,
            sources_file=_optional_path(env, ENV_SOURCES_FILE),
            access_file=_optional_path(env, ENV_ACCESS_FILE),
            caller=env.get(ENV_CALLER, "").strip() or None,
            timezone=tz,
            stale_hours=stale_hours,
            patrol=patrol,
            redaction_file=_optional_path(env, ENV_REDACTION_FILE),
            owner_file=_optional_path(env, ENV_OWNER_FILE),
            lexicon_file=_optional_path(env, ENV_LEXICON_FILE),
            query_log=_query_log(env, data_dir),
            watch_files=watch_files,
            watch_problems=watch_problems,
            outward_file=_optional_path(env, ENV_OUTWARD_FILE),
        )

    def require_data_dir(self) -> Path:
        """取得必需的数据根目录，配置缺失时立即报错。"""
        if self.data_dir is None:
            raise ConfigError(f"没有设置 {ENV_DATA_DIR}")
        return self.data_dir

    def library(self, name: str) -> Library:
        """按库名选择独立的目录和账本。"""
        data = self.require_data_dir()
        if name == PROD:
            return Library(PROD, data / "inbox", data / "archive", data / "ledger" / "prod.db")
        if name == TEST:
            return Library(TEST, data / "inbox-test", data / "archive-test", data / "ledger" / "test.db")
        raise ValueError(f"没有这个库：{name}")

    def libraries(self) -> list[Library]:
        """枚举已支持的库配置。"""
        return [self.library(name) for name in LIBRARY_NAMES]

    @property
    def failed_dir(self) -> Path:
        """返回失败包的存放目录。"""
        return self.require_data_dir() / "failed"

    @property
    def logs_dir(self) -> Path:
        """返回当前数据目录下的日志位置。"""
        return self.require_data_dir() / "logs"

    @property
    def query_log_file(self) -> Path | None:
        """问答日志（D243 ③）：数据目录底下 query_log 那个文件；没配的是 None。数据目录换了（恢复出来的、拷出来的那一份）
        跟着换。"""
        return None if self.query_log is None else self.require_data_dir() / self.query_log

    def now(self) -> datetime:
        """返回本地配置时区的当前时间。"""
        current = self.clock() if self.clock is not None else datetime.now(self.timezone)
        return current.replace(microsecond=0)
