"""任务计划程序（Windows）：照 Plan 写每一条任务的 XML，经任务计划程序自带的 COM 接口（`Schedule.Service`）装上、拿掉、
马上跑一回、读状态、“只核写法、不注册”（`TASK_VALIDATE_ONLY`：真装、只核走的是同一个调用，只差一个标志）。

- 都是 PowerShell 脚本（`-EncodedCommand`，不用担心引号），脚本先把输出改成 UTF-8，结果打成一行 JSON。XML 放在临时文件里传。
  脚本里的值都写成单引号字符串（`_quote`）：PowerShell 把 U+2018 到 U+201B 这四个也当单引号，和 ASCII 那一个一样写两遍
  （审阅 m29 低 3）。
- 起 PowerShell 写系统目录底下那个全路径（`javmem.infrastructure.operations.proc.powershell_exe`，审阅 m29 低 5）：自己跑脚本、计划任务
  “程序”那一栏、quiet 起启动脚本都是。
- 读文件夹（`GetFolder`）只把“找不到”（0x80070002、0x80070003）当没有这个文件夹；拒绝访问、COM 一时出错这些照错报
  （`SchedulerError`），装的时候也只在找不到时才建（审阅 m29 低 7）。
- 谁跑：装的那个账户、“只在用户登录时运行”（`InteractiveToken`）、普通权限（`LeastPrivilege`）；不存密码，不要管理员。
- 认得出是哪一份 javmem 装的：`RegistrationInfo/Source` 写 `javmem-schedule <数据目录的指纹>`（`source_for`；从文件里读回来的
  照 `valid_source` 核写法）。只动写着这个数据目录的；别的数据目录装的（也是 javmem 装的）、不是 javmem 装的一律不碰。任务计划
  程序的名字不分大小写，比的时候也不分。
- 跑命令都经过一层 PowerShellRunner：测试换成假的。真的那一层在 pytest 正跑着（`PYTEST_CURRENT_TEST`）时一概不跑，防漏网。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from javmem.application.operations.schedule.plan import DAILY, LOGON, WEEKDAYS, WEEKLY, Task, Trigger
from javmem.infrastructure.operations.proc import powershell_exe

MIN_SCHEDULE_YEAR = 2000

SOURCE = "javmem-schedule"
TASK_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
TASK_CREATE_OR_UPDATE = 6
TASK_VALIDATE_ONLY = 1
TASK_LOGON_INTERACTIVE_TOKEN = 3
STATE_TEXT = {0: "unknown", 1: "disabled", 2: "queued", 3: "ready", 4: "running"}
HAS_NOT_RUN = 0x41303  # 任务计划程序的“还没跑过”
RUNNING = 0x41301  # “正在跑”
# 任务的优先级：7 是任务计划程序的默认，后台（处理器低于正常、读写盘低、内存排在后面）；4 三样都和手动跑一样（5、6 的内存还是
# 排在后面）。备份拿着锁从盘上读，7 会慢好几倍；一轮也要读写账本。这两条写 4，别的不急，照旧 7
BACKGROUND = 7
PRIORITY = {"backup": 4, "round": 4, "query-service": 4}  # 常驻查询程序要快：普通优先级（后台的会被挤在小核上，D321）


class SchedulerError(Exception):
    """任务计划程序那边没办成（拒绝访问、写法不对、找不到）：带着它自己说的那一句。"""


def install_id(data_dir: Path) -> str:
    """一个数据目录的指纹（12 位）：计划任务的“来源”带着它，几份 javmem 装在同一个文件夹里也分得清。"""
    text = str(Path(data_dir).resolve())
    if os.name == "nt":
        text = text.lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def source_for(data_dir: Path) -> str:
    return f"{SOURCE} {install_id(data_dir)}"


SOURCE_PATTERN = re.compile(re.escape(SOURCE) + r" [0-9a-f]{12}")  # source_for 写出来的样子


def valid_source(text: object) -> bool:
    """是不是 source_for 写得出来的那种“来源”（javmem-schedule 后面一个空格、12 位小写十六进制）。"""
    return isinstance(text, str) and SOURCE_PATTERN.fullmatch(text) is not None


@dataclass(frozen=True)
class Done:
    code: int
    stdout: str
    stderr: str


PowerShellRunner = Callable[[str, bool], Done]  # (脚本, 会不会改东西) → 结果


def powershell_argv(script: str) -> list[str]:
    """跑一段脚本的那一行：系统目录底下那个 powershell.exe（全路径），-EncodedCommand。"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]


def real_powershell(script: str, changes: bool) -> Done:
    """真的跑：powershell -EncodedCommand，不开窗口。pytest 正跑着的时候一概不跑（测试只许用假的）。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        raise SchedulerError("测试里不碰这台电脑真的任务计划程序：换成假的那一层")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:  # 问不出系统目录（OSError）也算起不来
        done = subprocess.run(
            powershell_argv(script), capture_output=True, check=False, timeout=300, creationflags=flags
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SchedulerError(f"PowerShell 起不来：{type(error).__name__}") from None
    return Done(done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace"))


SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"  # PowerShell 都当单引号：ASCII 那一个，加 U+2018 到 U+201B


def _quote(text: str) -> str:
    """PowerShell 单引号字符串：里面的单引号写两遍（两个连着的单引号读出来是一个）。U+2018 到 U+201B 这四个 PowerShell 也当
    单引号，不写两遍的话会提前收掉字符串，后面的就成了命令（账户名字里带 U+2019 这个字，临时目录在它底下，装任务那段脚本就断了）。"""
    return "'" + "".join(char * 2 if char in SINGLE_QUOTES else char for char in text) + "'"


def _signed(value: int) -> int:
    """HRESULT 照 .NET 那样当成有符号 32 位数（Exception.HResult 是 Int32）。"""
    return value - (1 << 32) if value >= 1 << 31 else value


NOT_FOUND = (0x80070002, 0x80070003)  # 找不到文件、找不到路径：GetFolder 只把这两个当“没有这个文件夹”

_HEAD = (
    """$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function Out-Result($value) { ConvertTo-Json -InputObject $value -Depth 5 -Compress }
function Test-NotFound($err) {
  for ($e = $err; $e -ne $null; $e = $e.InnerException) {
    if ("""
    + " -or ".join(f"$e.HResult -eq {_signed(code)}" for code in NOT_FOUND)
    + """) { return $true }
  }
  return $false
}
try {
  $svc = New-Object -ComObject Schedule.Service
  $svc.Connect()
"""
)
_TAIL = """
} catch {
  Out-Result @{ ok = $false; error = [string]$_.Exception.Message }
  exit 1
}
"""


def _folder_path(folder: str) -> str:
    """\\javmem\\ → \\javmem（COM 的写法）。"""
    return "\\" + folder.strip("\\")


def _list_script(folder: str) -> str:
    # 只有“找不到”才是没有这个文件夹；别的错（拒绝访问这类）照抛，外面那一层报出来
    return (
        _HEAD
        + f"""  try {{ $f = $svc.GetFolder({_quote(_folder_path(folder))}) }} catch {{ if (Test-NotFound $_.Exception) {{ Out-Result @{{ ok = $true; missing = $true; tasks = @() }}; exit 0 }}; throw }}
  $rows = @()
  foreach ($t in @($f.GetTasks(1))) {{
    $d = $t.Definition
    $a = $null
    foreach ($one in $d.Actions) {{ $a = $one; break }}
    $rows += [pscustomobject]@{{
      name = [string]$t.Name; enabled = [bool]$t.Enabled; state = [int]$t.State
      source = [string]$d.RegistrationInfo.Source; description = [string]$d.RegistrationInfo.Description
      execute = $(if ($a -ne $null -and $a.Type -eq 0) {{ [string]$a.Path }} else {{ '' }})
      arguments = $(if ($a -ne $null -and $a.Type -eq 0) {{ [string]$a.Arguments }} else {{ '' }})
      last_run = $t.LastRunTime.ToString('yyyy-MM-ddTHH:mm:ss'); last_result = [int64]$t.LastTaskResult
      next_run = $t.NextRunTime.ToString('yyyy-MM-ddTHH:mm:ss')
    }}
  }}
  Out-Result @{{ ok = $true; missing = $false; tasks = @($rows) }}"""
        + _TAIL
    )


def _register_script(folder: str, name: str, xml_path: Path, flags: int) -> str:
    if flags == TASK_VALIDATE_ONLY:  # 只核：放在根上核，一个都不建
        target = "  $f = $svc.GetFolder('\\')\n"
    else:  # 找不到才建；别的错照抛
        leaf = folder.strip("\\")
        target = (
            f"  try {{ $f = $svc.GetFolder({_quote(_folder_path(folder))}) }} "
            f"catch {{ if (-not (Test-NotFound $_.Exception)) {{ throw }}; "
            f"$f = $svc.GetFolder('\\').CreateFolder({_quote(leaf)}) }}\n"
        )
    return (
        _HEAD
        + target
        + f"""  $xml = [System.IO.File]::ReadAllText({_quote(str(xml_path))})
  $null = $f.RegisterTask({_quote(name)}, $xml, {flags}, $null, $null, {TASK_LOGON_INTERACTIVE_TOKEN})
  Out-Result @{{ ok = $true }}"""
        + _TAIL
    )


def _delete_script(folder: str, name: str) -> str:
    return (
        _HEAD
        + f"""  $f = $svc.GetFolder({_quote(_folder_path(folder))})
  $f.DeleteTask({_quote(name)}, 0)
  Out-Result @{{ ok = $true }}"""
        + _TAIL
    )


def _run_script(folder: str, name: str) -> str:
    return (
        _HEAD
        + f"""  $f = $svc.GetFolder({_quote(_folder_path(folder))})
  $null = $f.GetTask({_quote(name)}).Run($null)
  Out-Result @{{ ok = $true }}"""
        + _TAIL
    )


@dataclass(frozen=True)
class OsTask:
    """任务计划程序里的一条（读出来的样子）。"""

    name: str
    enabled: bool
    state: str
    source: str
    description: str
    execute: str
    arguments: str
    last_run: datetime | None
    last_result: int | None
    next_run: datetime | None

    @property
    def ours(self) -> bool:
        """是 javmem 装的（哪一份不管）。"""
        return self.source == SOURCE or self.source.startswith(SOURCE + " ")

    def mine(self, source: str) -> bool:
        """是这个数据目录装的。"""
        return self.source == source


def _moment(text: object) -> datetime | None:
    """COM 给的本机时间（没有时区）：2000 年以前的是“没有”（还没跑过、没有下一回）。"""
    if not isinstance(text, str) or not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.year < MIN_SCHEDULE_YEAR:
        return None
    return moment.astimezone()


def _result(done: Done) -> dict[str, object]:
    for line in reversed(done.stdout.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                found = json.loads(line)
            except ValueError:
                break
            if isinstance(found, dict):
                return found
    message = (done.stderr or done.stdout).strip().splitlines()
    raise SchedulerError(message[-1] if message else f"PowerShell 退出码 {done.code}，什么都没说")


class WindowsScheduler:
    """装、拿掉、马上跑、读状态、只核写法。runner 不给就是真的（测试一律给假的）。"""

    def __init__(self, runner: PowerShellRunner | None = None) -> None:
        self.runner = runner or real_powershell

    def _call(self, script: str, changes: bool) -> dict[str, object]:
        found = _result(self.runner(script, changes))
        if not found.get("ok"):
            raise SchedulerError(str(found.get("error") or "没说为什么"))
        return found

    def list(self, folder: str) -> list[OsTask] | None:
        """这个文件夹里的任务；没有这个文件夹（任务计划程序说找不到）返回 None。读不了的（拒绝访问这类）抛 SchedulerError：
        `remove` 不把它当成没有，也就不会照“已经不在了”把 installed.json 记着的那几条清掉。"""
        found = self._call(_list_script(folder), False)
        if found.get("missing"):
            return None
        rows = found.get("tasks") or []
        if isinstance(rows, dict):  # PowerShell 5.1 只有一条时可能不是数组
            rows = [rows]
        tasks = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            result = row.get("last_result")
            tasks.append(
                OsTask(
                    name=str(row.get("name") or ""),
                    enabled=bool(row.get("enabled")),
                    state=STATE_TEXT.get(int(row.get("state") or 0), "unknown"),
                    source=str(row.get("source") or ""),
                    description=str(row.get("description") or ""),
                    execute=str(row.get("execute") or ""),
                    arguments=str(row.get("arguments") or ""),
                    last_run=_moment(row.get("last_run")),
                    last_result=(int(result) & 0xFFFFFFFF) if isinstance(result, int) else None,
                    next_run=_moment(row.get("next_run")),
                )
            )
        return tasks

    def _register(self, folder: str, name: str, xml: str, flags: int) -> None:
        handle, path = tempfile.mkstemp(prefix="javmem-task-", suffix=".xml")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(xml.encode("utf-16"))  # 带 BOM 的 UTF-16，和 XML 开头写的一样
            self._call(_register_script(folder, name, Path(path), flags), flags != TASK_VALIDATE_ONLY)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def create(self, folder: str, name: str, xml: str) -> None:
        self._register(folder, name, xml, TASK_CREATE_OR_UPDATE)

    def validate(self, xml: str) -> str | None:
        """只核写法、不注册：没问题返回 None，有问题返回任务计划程序说的那一句。"""
        try:
            self._register("\\", "javmem-validate-only", xml, TASK_VALIDATE_ONLY)
        except SchedulerError as error:
            return str(error)
        return None

    def delete(self, folder: str, name: str) -> None:
        self._call(_delete_script(folder, name), True)

    def run_now(self, folder: str, name: str) -> None:
        self._call(_run_script(folder, name), True)


# ---------- XML ----------


def current_user() -> str:
    """装的那个账户：机器名\\用户名（任务的“谁跑”、登录时那一条“谁登录”都写它）。"""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            size = wintypes.ULONG(0)
            secur32 = ctypes.windll.secur32  # type: ignore[attr-defined]
            secur32.GetUserNameExW(2, None, ctypes.byref(size))  # NameSamCompatible
            buffer = ctypes.create_unicode_buffer(size.value or 256)
            if secur32.GetUserNameExW(2, buffer, ctypes.byref(size)) and buffer.value:
                return buffer.value
        except (OSError, AttributeError, ValueError):
            pass
    domain, user = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME") or os.environ.get("USER", "")
    return f"{domain}\\{user}" if domain else user


def next_start(trigger: Trigger, now: datetime) -> datetime:
    """这一条触发第一次在什么时候（不早于现在）：装的时候已经过了的那一回不算，免得一装上就当“错过了”补跑一回。"""
    assert trigger.at is not None
    hour, minute = (int(part) for part in trigger.at.split(":"))
    day: date = now.date()
    for _ in range(8):
        moment = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
        if (trigger.kind == DAILY or WEEKDAYS[day.weekday()] == trigger.day) and moment > now.replace(tzinfo=None):
            return moment
        day += timedelta(days=1)
    raise ValueError("算不出下一回")


def _duration(minutes: float) -> str:
    total = max(1, int(round(minutes)))
    hours, rest = divmod(total, 60)
    return "PT" + (f"{hours}H" if hours else "") + (f"{rest}M" if rest else "")


REPEAT_MINUTES = 15  # 一直开着的（常驻查询程序）：每隔这么久看一回；正在跑的不另起（IgnoreNew），没在跑的再起
REPEAT_FROM = "2026-01-01T00:00:00"  # 那个按时间的触发从这一刻（早就过去了）起算：装上、关了再开，都马上照它算下一回


def _trigger_xml(trigger: Trigger, user: str, now: datetime) -> str:
    if trigger.kind == LOGON:
        delay = f"\n      <Delay>{_duration(trigger.delay_minutes)}</Delay>" if trigger.delay_minutes else ""
        return (
            f"    <LogonTrigger>\n      <Enabled>true</Enabled>\n      <UserId>{escape(user)}</UserId>{delay}\n"
            "    </LogonTrigger>"
        )
    start = next_start(trigger, now).isoformat(timespec="seconds")
    if trigger.kind == WEEKLY:
        day = str(trigger.day).capitalize()
        schedule = (
            f"      <ScheduleByWeek>\n        <DaysOfWeek>\n          <{day} />\n        </DaysOfWeek>\n"
            "        <WeeksInterval>1</WeeksInterval>\n      </ScheduleByWeek>"
        )
    else:
        schedule = "      <ScheduleByDay>\n        <DaysInterval>1</DaysInterval>\n      </ScheduleByDay>"
    return (
        f"    <CalendarTrigger>\n      <StartBoundary>{start}</StartBoundary>\n      <Enabled>true</Enabled>\n"
        f"{schedule}\n    </CalendarTrigger>"
    )


def _repeat_xml() -> str:
    """一直开着的另加一个按时间的触发：起点早就过去了，每 REPEAT_MINUTES 分钟一回，不限期。挂在登录触发上的重复，要登录那一下
    触发过才开始算：登录以后才装上的、release.py 关了再开的，多半要等下回登录（deploy2 12-14 第三回）；这个装上、开回来就算。
    任务计划程序（只核不装，TASK_VALIDATE_ONLY）核过这个写法：它收，触发里几样的先后不论。"""
    return (
        f"    <TimeTrigger>\n      <Repetition>\n        <Interval>{_duration(REPEAT_MINUTES)}</Interval>\n      </Repetition>\n"
        f"      <StartBoundary>{REPEAT_FROM}</StartBoundary>\n      <Enabled>true</Enabled>\n    </TimeTrigger>"
    )


def task_xml(
    task: Task, *, user: str, execute: str, arguments: str, workdir: str, now: datetime, source: str = SOURCE
) -> str:
    """一条任务的 XML（任务计划程序 1.2 的写法）。now 是本机现在的时间（算第一次什么时候跑）；source 是“来源”那一栏。"""
    triggers = "\n".join(
        [
            *(_trigger_xml(trigger, user, now) for trigger in task.triggers),
            *([_repeat_xml()] if not task.timeout_minutes else []),
        ]
    )
    description = f"javmem schedule：{task.describe}。javmem 装的：要改就改 schedule.yaml 再 javmem schedule install，别在这里手改"
    # 忙了再试的加最后一回的时限：schedule run 自己先到点先停，这里是最后一道。不限时的（常驻查询程序）这里也不限（PT0S）
    limit = _duration(task.total_minutes + 30) if task.timeout_minutes else "PT0S"
    # 一直开着的（常驻查询程序）：任务计划程序认作“失败”的，隔一分钟再起，最多三回（专审 12-14 第 10 条）。程序自己退出、退出码
    # 不是 0 的，任务计划程序多半当成“跑完了”，不归这一条管：另加的那个按时间的触发每 REPEAT_MINUTES 分钟来一回，正在跑的不另起
    # （IgnoreNew），自己退出了的、起的时候口被占着没起来的，这么久里再起（第二回专审；deploy2 第三回：不挂在登录触发上）
    restart = (
        "\n    <RestartOnFailure>\n      <Interval>PT1M</Interval>\n      <Count>3</Count>\n    </RestartOnFailure>"
        if not task.timeout_minutes
        else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="{TASK_NS}">
  <RegistrationInfo>
    <Author>javmem</Author>
    <Description>{escape(description)}</Description>
    <Source>{escape(source)}</Source>
  </RegistrationInfo>
  <Triggers>
{triggers}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>{restart}
    <Priority>{PRIORITY.get(task.name, BACKGROUND)}</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(execute)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def launcher_argv(launcher: Path, args: Sequence[str]) -> list[str]:
    """启动脚本怎么起：.ps1 交给系统目录底下那个 PowerShell（全路径；不读配置文件、不要交互），.exe 直接跑。"""
    if launcher.suffix.lower() == ".ps1":
        return [
            powershell_exe(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(launcher),
            *args,
        ]
    return [str(launcher), *args]


def action_for(launcher: Path, args: Sequence[str], *, log: Path, pythonw: Path | None) -> tuple[str, str]:
    """计划任务的“程序”和“参数”。有 pythonw 的：它起启动脚本、不开窗口、启动脚本打的字记进 log；没有的：PowerShell 藏起窗口
    （每回开头会闪一下）。PowerShell 都写系统目录底下那个全路径（只写名字，会先在别的目录找同名的：见 javmem.infrastructure.operations.proc）。"""
    inner = launcher_argv(launcher, args)
    if pythonw is not None:
        return str(pythonw), subprocess.list2cmdline(
            ["-X", "utf8", "-m", "javmem.interfaces.operations.quiet", "--log", str(log), "--", *inner]
        )
    if launcher.suffix.lower() == ".ps1":
        return powershell_exe(), subprocess.list2cmdline(
            [
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(launcher),
                *args,
            ]
        )
    return str(launcher), subprocess.list2cmdline(list(args))
