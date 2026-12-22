"""schedule.yaml：部署的人写的按时跑的单子，`javmem schedule install` 读它（规矩见 `javmem.schedule.cli` 开头）。

读出来的是一份 Plan：启动脚本、任务计划程序里的文件夹、库、每一条任务（叫什么、什么时候、跑哪一行 javmem 命令、时限）。
写错一个字、多了一个不认识的名字、少了要写的，都报设置错误（ConfigError），一个都不装。钱的数（一轮的 budget）没有默认值。
登录时起主图那一条（graph-up），compose 要是正式图那一份（`javmem.application.operations.graph_up.read_prod_compose` 核：容器、挂图目录那个变量
都对），抄成测试图、体检库、别的项目那一份的，读单子时就报设置错误（审阅 m29 中等 1）。

**忙了再试（`busy_retry_minutes`，不用写，照单子算）：** 一轮和备份要的锁有一半是同一把（收件、写账、结果库），撞上了
（最常见的是电脑夜里关着、登录时两条一起补跑）输的那一条退出码 3。`schedule run` 照这个数隔一会儿再跑一回（见
`javmem.application.operations.schedule.runlog`），每一回照样有 `timeout_minutes`，这一条一共最多两个加起来：
- 一轮：备份先拿到锁的，等它整个跑完（备份的时限），再加一回前面的程序的时间和 15 分钟余地；单子里没有备份的，等 60 分钟
  （手动跑的收件、抽取、写账一般用不了这么久）。
- 备份：一轮先拿到锁的，抽取一拿几个小时，要等过一整轮（一轮的时限加它自己再试的），再加一回备份自己等锁的时间和 15 分钟余地；
  没有一轮的，等 60 分钟。
- 别的几条（提醒、巡检、查版本、起主图）的命令不拿这几把锁、不会退出 3：不再试，时限不变。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from javmem.shared.runtime.config import ConfigError
from javmem.shared.runtime.yamlio import load_yaml

FORMAT = "javmem-schedule/1"
DEFAULT_FOLDER = "\\javmem\\"
DEFAULT_KEEP_DAYS = 180
TASK_NAMES = ("round", "remind", "patrol", "backup", "versions", "graph-up", "query-service")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEEKDAY_TEXT = dict(zip(WEEKDAYS, ("一", "二", "三", "四", "五", "六", "日"), strict=True))
LOGON = "logon"
DAILY, WEEKLY = "daily", "weekly"
_TIME = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_FOLDER = re.compile(r"\\[A-Za-z0-9][A-Za-z0-9_. -]{0,40}\\")
_TOP = frozenset({"launcher", "folder", "library", "keep_days", "tasks"})
_KEYS: dict[str, frozenset[str]] = {
    "round": frozenset(
        {"at", "budget", "day_budget", "max_minutes", "before", "before_minutes", "recheck", "timeout_minutes"}
    ),
    "remind": frozenset({"at", "timeout_minutes"}),
    "patrol": frozenset({"at", "timeout_minutes"}),
    "backup": frozenset({"at", "to", "push", "wait_seconds", "timeout_minutes"}),
    "versions": frozenset({"at", "weekly", "only", "timeout_minutes"}),
    "graph-up": frozenset({"at", "compose", "docker_desktop", "wait_minutes", "delay_minutes", "timeout_minutes"}),
    "query-service": frozenset({"at", "delay_minutes"}),
}
DESCRIBE = {
    "round": "一轮：前面的程序、收件、抽取（每回封顶）、写账、同步主图",
    "remind": "待确认的数量提醒",
    "patrol": "巡检",
    "backup": "备份（拷一份、推到异地）",
    "versions": "查模型、版本、探针有没有变",
    "graph-up": "登录时等 Docker 起来、起主图",
    "query-service": "登录时起常驻查询程序（一直开着，不限时；每 15 分钟看一回，没在跑的再起）",
}
SECRET_WORDS = ("key", "password", "secret", "token")  # yaml 里不收这样的名字：密钥不进单子、不进命令行
BUSY_RETRY_MINUTES = 60.0  # 一轮、备份撞不上对方（单子里只有一条）时，忙了再试的时间
BUSY_MARGIN_MINUTES = 15.0  # 算再试的时间时多留的余地（停进程、起进程、隔一会儿再试的那一下）
DEFAULT_BACKUP_WAIT_SECONDS = 300.0  # javmem backup --wait 不写时等锁的秒数（要和 javmem.application.operations.backup.DEFAULT_WAIT 一样，测试钉着）


@dataclass(frozen=True)
class Trigger:
    kind: str  # daily、weekly、logon
    at: str | None = None  # HH:MM（登录时的没有）
    day: str | None = None  # weekly 的星期几
    delay_minutes: float = 0.0  # 登录以后等几分钟

    def text(self) -> str:
        if self.kind == LOGON:
            return "登录时" + (f"（等 {self.delay_minutes:g} 分钟）" if self.delay_minutes else "")
        if self.kind == WEEKLY:
            return f"每周{WEEKDAY_TEXT[str(self.day)]} {self.at}"
        return f"每天 {self.at}"


@dataclass(frozen=True)
class Task:
    name: str
    triggers: tuple[Trigger, ...]
    command: tuple[str, ...]  # javmem 后面的参数
    timeout_minutes: float  # 一回最多跑多久（到了连子进程一起停）；0 是不限时（常驻查询程序）
    json_out: bool = False  # 标准输出存成 JSON（巡检）
    busy_retry_minutes: float = 0.0  # 忙（退出码 3）的话开始以后这么久里隔一会儿再试；一共最多它加 timeout_minutes

    @property
    def total_minutes(self) -> float:
        """这一条一共最多多久：忙了再试的时间，加最后一回的时限。"""
        return self.busy_retry_minutes + self.timeout_minutes

    @property
    def describe(self) -> str:
        return DESCRIBE[self.name]

    def when(self) -> list[str]:
        return [trigger.text() for trigger in self.triggers]


@dataclass(frozen=True)
class Plan:
    launcher: Path
    folder: str
    library: str
    keep_days: int
    tasks: tuple[Task, ...]
    digest: str  # schedule.yaml 的 sha256（装了哪一份）
    source: Path | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def task(self, name: str) -> Task | None:
        return next((task for task in self.tasks if task.name == name), None)


def _absolute(value: object, what: str, *, must_exist: bool = True, kind: str = "file") -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{what} 要写成一个路径")
    path = Path(value.strip())
    if not path.is_absolute():
        raise ConfigError(f"{what} 要写完整的路径（计划任务不在你现在的目录里跑）：{value}")
    if must_exist:
        if kind == "file" and not path.is_file():
            raise ConfigError(f"{what} 找不到这个文件：{path}")
        if kind == "dir" and path.exists() and not path.is_dir():
            raise ConfigError(f"{what} 不是目录：{path}")
    return path


def _number(value: object, what: str, *, low: float, high: float, integer: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (integer and not isinstance(value, int)):
        raise ConfigError(f"{what} 要写成{'整数' if integer else '数'}")
    if not low <= value <= high:
        raise ConfigError(f"{what} 要在 {low:g} 到 {high:g} 之间")
    return float(value)


def _times(value: object, what: str) -> list[str]:
    values = value if isinstance(value, list) else [value]
    found: list[str] = []
    for one in values:
        if isinstance(one, int) and not isinstance(one, bool):
            raise ConfigError(f"{what} 的时间要加引号写，比如 '18:30'（不加引号的 18:30 会被当成一个数）")
        if not isinstance(one, str) or not _TIME.fullmatch(one.strip()):
            raise ConfigError(f"{what} 要写成 'HH:MM'（比如 '06:30'），或者 logon（登录时）")
        if one.strip() in found:
            raise ConfigError(f"{what} 写了两个一样的时间：{one}")
        found.append(one.strip())
    if not found:
        raise ConfigError(f"{what} 至少写一个时间")
    return found


def _triggers(name: str, entry: dict[str, object]) -> tuple[Trigger, ...]:
    what = f"tasks.{name}.at"
    if "at" not in entry:
        raise ConfigError(f"{what} 要写（几点跑，或者 logon）")
    at = entry["at"]
    delay = 0.0
    if "delay_minutes" in entry:
        delay = _number(entry["delay_minutes"], f"tasks.{name}.delay_minutes", low=0, high=60)
    if at == LOGON:
        if "weekly" in entry:
            raise ConfigError(f"tasks.{name}：登录时跑的不能再写 weekly")
        return (Trigger(LOGON, delay_minutes=delay),)
    if "delay_minutes" in entry:
        raise ConfigError(f"tasks.{name}.delay_minutes 只给登录时跑的（at: logon）")
    times = _times(at, what)
    if "weekly" in entry:
        day = entry["weekly"]
        if not isinstance(day, str) or day.strip().lower() not in WEEKDAYS:
            raise ConfigError(f"tasks.{name}.weekly 要写星期几：{'、'.join(WEEKDAYS)}")
        return tuple(Trigger(WEEKLY, at=one, day=day.strip().lower()) for one in times)
    return tuple(Trigger(DAILY, at=one) for one in times)


def _round(entry: dict[str, object], library: str) -> tuple[tuple[str, ...], float]:
    if "budget" not in entry:
        raise ConfigError("tasks.round.budget 要写（这一回最多用多少 token，没有默认值）")
    budget = int(_number(entry["budget"], "tasks.round.budget", low=1, high=1e9, integer=True))
    command = ["cycle", "--library", library, "--budget", str(budget)]
    if "day_budget" in entry:
        day = int(_number(entry["day_budget"], "tasks.round.day_budget", low=1, high=1e10, integer=True))
        if day < budget:
            raise ConfigError("tasks.round.day_budget 比 budget 还小")
        command += ["--day-budget", str(day)]
    max_minutes = _number(entry.get("max_minutes", 240), "tasks.round.max_minutes", low=1, high=720)
    command += ["--max-minutes", f"{max_minutes:g}"]
    before_minutes = 0.0
    if "before" in entry:
        before = _absolute(entry["before"], "tasks.round.before")
        before_minutes = _number(entry.get("before_minutes", 30), "tasks.round.before_minutes", low=1, high=240)
        command += ["--before", str(before), "--before-minutes", f"{before_minutes:g}"]
    elif "before_minutes" in entry:
        raise ConfigError("tasks.round.before_minutes 只给写了 before 的")
    recheck = entry.get("recheck", False)
    if not isinstance(recheck, bool):
        raise ConfigError("tasks.round.recheck 要写 true 或者 false")
    if recheck:
        command.append("--recheck")
    timeout = max_minutes + before_minutes + 90  # 一次调用最多读 15 分钟，再加写账、同步的余地
    if "timeout_minutes" in entry:
        timeout = _number(entry["timeout_minutes"], "tasks.round.timeout_minutes", low=1, high=1440)
        if timeout < max_minutes + before_minutes + 15:
            raise ConfigError(
                "tasks.round.timeout_minutes 要比 max_minutes 加 before_minutes 多至少 15 分钟（一次调用最多读 "
                "15 分钟）：不然一轮会在花钱的调用当中被停掉，那几次调用记不上账"
            )
    return tuple(command), timeout


def _prod_compose(compose: Path) -> None:
    """登录时起的只能是正式图那一份 compose（容器 javmem-graph-neo4j、照 JAVMEM_GRAPH_NEO4J_DATA 挂图目录）：抄成测试图、
    体检库、别的项目那一份的，装的时候就报设置错误（审阅 m29 中等 1；graph up 跑的时候也照同一个核）。"""
    from javmem.application.operations.graph_up import read_prod_compose  # 用到才读进来：plan 别的地方用不着图那一块

    try:
        read_prod_compose(compose)
    except ConfigError as error:
        raise ConfigError(f"tasks.graph-up.compose：{error}") from None


def check_folder(value: object, what: str = "folder") -> str:
    """任务计划程序里的文件夹：一层，前后都有反斜杠（\\javmem\\ 这样）。单子里写的，remove、status、start 三条命令给了的
    （--folder），都照它核（审阅 m29 低 3），不对的抛 ConfigError（报 2）。"""
    if not isinstance(value, str) or not _FOLDER.fullmatch(value):
        raise ConfigError(f"{what} 要写成 \\javmem\\ 这样（一层，前后都有反斜杠）")
    return value


def _task(name: str, entry: object, library: str) -> Task:
    if not isinstance(entry, dict):
        raise ConfigError(f"tasks.{name} 要写成 {{名字: 值}}")
    unknown = sorted(str(key) for key in entry if key not in _KEYS[name])
    if unknown:
        raise ConfigError(f"tasks.{name} 里有不认识的名字：{'、'.join(unknown)}")
    triggers = _triggers(name, entry)
    json_out = False
    if name == "round":
        command, timeout = _round(entry, library)
    elif name == "remind":
        command, timeout = ("review", "--library", library, "--remind"), 30.0
    elif name == "patrol":
        command, timeout, json_out = ("patrol", "--json"), 30.0, True
    elif name == "backup":
        if "to" not in entry:
            raise ConfigError("tasks.backup.to 要写（暂存目录）")
        to = _absolute(entry["to"], "tasks.backup.to", kind="dir")
        parts = ["backup", "--to", str(to)]
        if "push" in entry:
            parts += ["--push", str(_absolute(entry["push"], "tasks.backup.push"))]
        if "wait_seconds" in entry:
            parts += ["--wait", f"{_number(entry['wait_seconds'], 'tasks.backup.wait_seconds', low=1, high=3600):g}"]
        command, timeout = tuple(parts), 120.0
    elif name == "versions":
        only = entry.get("only", "probes,served,models")
        if not isinstance(only, str) or not re.fullmatch(r"[a-z]+(,[a-z]+)*", only):
            raise ConfigError("tasks.versions.only 要写成 probes,served,models 这样")
        command, timeout = ("versions", "--check", "--only", only), 60.0
    elif name == "query-service":  # 常驻查询程序（F2）：只在登录时起，一直开着
        if triggers != (Trigger(LOGON, delay_minutes=triggers[0].delay_minutes),):
            raise ConfigError("tasks.query-service 只给登录时跑的（at: logon）：它一直开着")
        command, timeout = ("query-service",), 0.0
    else:  # graph-up
        if "compose" not in entry:
            raise ConfigError("tasks.graph-up.compose 要写（主图的 compose 文件）")
        compose = _absolute(entry["compose"], "tasks.graph-up.compose")
        _prod_compose(compose)
        wait = _number(entry.get("wait_minutes", 10), "tasks.graph-up.wait_minutes", low=1, high=60)
        parts = ["graph", "up", "--library", library, "--compose", str(compose), "--wait", f"{wait * 60:g}"]
        if "docker_desktop" in entry:
            parts += ["--docker-desktop", str(_absolute(entry["docker_desktop"], "tasks.graph-up.docker_desktop"))]
        command, timeout = tuple(parts), wait + 20
    if "timeout_minutes" in entry and name != "round":  # 一轮的在 _round 里核过
        timeout = _number(entry["timeout_minutes"], f"tasks.{name}.timeout_minutes", low=1, high=1440)
    return Task(name, triggers, command, timeout, json_out)


def _secret_names(value: object, where: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, inner in value.items():
            text = str(key).lower()
            if any(word in text for word in SECRET_WORDS):
                found.append(f"{where}{key}")
            found.extend(_secret_names(inner, f"{where}{key}."))
    return found


def parse_plan(text: str, *, source: Path | None = None) -> Plan:
    """读 schedule.yaml 的文字。设置不对抛 ConfigError（不抄原文：YAML 的错只报第几行）。"""
    try:
        raw = load_yaml(text)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = f"第 {mark.line + 1} 行" if mark is not None else "某一行"
        raise ConfigError(f"schedule.yaml 写得不对（{line}）") from None
    if not isinstance(raw, dict):
        raise ConfigError("schedule.yaml 要写成 {名字: 值}")
    secrets = _secret_names(raw)
    if secrets:
        raise ConfigError(
            f"schedule.yaml 不收密钥一类的名字（{'、'.join(secrets)}）：密钥由启动脚本读进进程，不进单子、不进命令行"
        )
    unknown = sorted(str(key) for key in raw if key not in _TOP)
    if unknown:
        raise ConfigError(f"schedule.yaml 里有不认识的名字：{'、'.join(unknown)}")
    if "launcher" not in raw:
        raise ConfigError("schedule.yaml 要写 launcher（跑 javmem 的启动脚本：它把设置、密钥读进进程再跑 javmem）")
    launcher = _absolute(raw["launcher"], "launcher")
    if launcher.suffix.lower() not in (".ps1", ".exe", ".sh", ""):
        raise ConfigError("launcher 要是 .ps1、.exe（Windows），或者一个能直接跑的脚本（Linux、macOS）")
    folder = check_folder(raw.get("folder", DEFAULT_FOLDER))
    library = raw.get("library", "prod")
    if library not in ("prod", "test"):
        raise ConfigError("library 要写 prod 或者 test")
    keep_days = int(_number(raw.get("keep_days", DEFAULT_KEEP_DAYS), "keep_days", low=7, high=3650, integer=True))
    tasks_raw = raw.get("tasks")
    if not isinstance(tasks_raw, dict) or not tasks_raw:
        raise ConfigError("schedule.yaml 要写 tasks（至少一条）")
    unknown = sorted(str(key) for key in tasks_raw if key not in TASK_NAMES)
    if unknown:
        raise ConfigError(f"tasks 里有不认识的任务：{'、'.join(unknown)}（认得的：{'、'.join(TASK_NAMES)}）")
    if library != "prod" and "graph-up" in tasks_raw:
        raise ConfigError("graph-up 只给正式库的图：测试库的图由回归、删除演练照锁文件起停，不交给登录时起")
    if library != "prod" and "query-service" in tasks_raw:
        raise ConfigError("query-service 只给正式库：Bot 查的是正式库")
    tasks = _busy_retry(tuple(_task(name, tasks_raw[name], library) for name in TASK_NAMES if name in tasks_raw))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Plan(launcher, folder, library, keep_days, tasks, digest, source)


def _option(command: tuple[str, ...], flag: str) -> float | None:
    """命令行里某个参数的数（单子拼出来的，一定是数）；没写的是 None。"""
    return float(command[command.index(flag) + 1]) if flag in command else None


def _busy_retry(tasks: tuple[Task, ...]) -> tuple[Task, ...]:
    """照单子算一轮、备份忙了再试的时间（见模块开头）：备份先拿到锁的，一轮等得过一整个备份；一轮先拿到锁的，备份等得过
    一整轮（连一轮自己再试的）。别的几条不再试。"""
    by = {task.name: task for task in tasks}
    round_, backup = by.get("round"), by.get("backup")
    if round_ is not None:
        retry = BUSY_RETRY_MINUTES
        if backup is not None:  # 每一回先跑前面的程序才去收件：等的时间再加它一回
            retry = max(
                retry,
                backup.timeout_minutes + (_option(round_.command, "--before-minutes") or 0.0) + BUSY_MARGIN_MINUTES,
            )
        round_ = replace(round_, busy_retry_minutes=retry)
    if backup is not None:
        retry = BUSY_RETRY_MINUTES
        if round_ is not None:  # 备份每一回自己先等 --wait 秒锁才退出 3：再加它一回
            wait = _option(backup.command, "--wait")
            retry = max(
                retry,
                round_.total_minutes
                + (DEFAULT_BACKUP_WAIT_SECONDS if wait is None else wait) / 60
                + BUSY_MARGIN_MINUTES,
            )
        backup = replace(backup, busy_retry_minutes=retry)
    done = {"round": round_, "backup": backup}
    return tuple(done.get(task.name) or task for task in tasks)


def load_plan(path: Path) -> Plan:
    """读 schedule.yaml：UTF-8；开头带 BOM 的也认（Windows 上记事本、PowerShell 的 > 存的是带 BOM 的 UTF-8、UTF-16）。"""
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ConfigError(f"schedule.yaml 读不了：{path}（{type(error).__name__}）") from None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    else:
        encoding = "utf-8"
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        raise ConfigError(f"schedule.yaml 不是 UTF-8 也不是带 BOM 的 UTF-16：{path}") from None
    return parse_plan(text, source=path)


EXAMPLE = """\
# javmem 按时跑的单子（javmem schedule install --file 这个文件 读它）。路径都是编的，照你的改；路径写完整的。
# 时间要加引号（不加引号的 18:30 会被当成一个数）。没写的任务不装。

launcher: 'Q:\\javmem\\bin\\javmem-run.ps1'   # 跑 javmem 的启动脚本：把设置、密钥读进进程，再跑 javmem（参数照传）
folder: '\\javmem\\'                          # 任务计划程序里的文件夹
library: prod
# keep_days: 180                              # 日志留几天（日志、状态都在数据目录的 logs/schedule/）

tasks:
  round:                       # 一轮：前面的程序、收件、抽取、写账、同步主图
    at: ['06:30', '18:30']
    budget: 300000             # 这一回最多用多少 token（没有默认值）
    day_budget: 600000         # 今天一轮一共最多用多少
    max_minutes: 240
    # before: 'Q:\\javmem\\bin\\feed.py'   # 收件之前先跑它（参数是数据目录，拿不到 JAVMEM_*）
  remind: {at: '08:30'}        # 待确认的数量提醒
  patrol: {at: '08:45'}        # 巡检（JSON 另存一份）
  backup: {at: '02:30', to: 'Q:\\javmem\\backup-staging', push: 'Q:\\javmem\\bin\\push.py'}
  # 一轮、备份撞上了（比如电脑夜里关着，登录时两条一起补跑），让开的那一条隔一会儿再试：一轮等得过一整个备份，
  # 备份等得过一整轮。两条一共最多跑多久照这个算好了（install 打出来的“时限”后面写着），不用自己写
  versions: {weekly: monday, at: '03:30'}   # 每周查模型、版本、探针（先存过基准）
  graph-up:                    # 登录时等 Docker 起来、起主图、核一遍是这本账的图
    at: logon
    compose: 'Q:\\javmem\\app\\deploy\\graph-neo4j\\compose.yaml'
    # docker_desktop: 'Q:\\Programs\\Docker\\Docker Desktop.exe'   # Docker 没起来就打开它
    wait_minutes: 10
  query-service:               # 登录时起常驻查询程序（一直开着，Bot 查一句约 0.4 秒；没开着照旧走老路）
    at: logon
    delay_minutes: 2
"""
