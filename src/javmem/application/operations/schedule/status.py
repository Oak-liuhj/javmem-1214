"""`javmem schedule status [--json]`：装着的每一条按没按时跑、跑成了没有（loop 的巡检用）。只读，不改任何东西。

两边一起看：
- **javmem 自己记的**（日志目录的 `status.json`，`schedule run` 写的）：上一回几点开始、几点完、退出码、日志在哪、是不是还在跑。
- **任务计划程序记的**（Windows）：装没装、停没停用、上一回几点跑的、结果、下一回几点。别的账户看不到这个账户的任务，
  只报 javmem 自己记的那一半，照实说。
- 装了什么照 `installed.json`（`install --yes` 写的）。

`problems` 一条一句：没装上、被停用了、没按时跑（最近该跑的那一回过了 2 小时还没开始）、上一回退出码不是 0（退出码 3：说让开了、
试了几回、等了多久）、任务计划程序记的结果不是 0 而 javmem 没记到那一回（启动脚本没起来：看 launcher.log）、装着的和
installed.json 不一样、跑过了时限（连忙了再试的）还没完。

**让开了的照实报：** 同一条另有一个在跑（比如有人手动跑着同一条）、按时的那一回起来让开的，`schedule run` 只记 `busy_at`：
它不早于该跑的那一回减 5 分钟，就算按时起了；任务计划程序记的结果是 3、`busy_at` 对得上的，也不说启动脚本没起来。活由正在跑的
那一个干，它自己的结果照样报，所以这不算要看的。那条命令一直忙、能再试的时间用完了还是退出码 3，算要看的（这一回没跑成）。
常驻查询程序（query-service）那一条的退出码 3 不是让开：是它自己起不来（口开不了：有程序在听、被系统或 WSL 划走了、同一个口上
有通配地址在听，见 javmem.application.query.service），照实说“起不来”，叫人看它的日志和数据目录的 logs/query-service.log（12-18 那回说成
“让开了：一直有别的拿着锁”，带偏了）。

installed.json 记着的来源写法不对的（不是 `source_for` 写得出来的）、记着的文件夹写法不对的（没照单子里那样写成 `\\名字\\`），
报设置错误，不照它读任务计划程序。
退出码：0 都好；1 有要看的；2 设置不对。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from javmem.application.operations.schedule.plan import LOGON, check_folder
from javmem.application.operations.schedule.runlog import (
    EXIT_BUSY,
    INSTALLED_FILE,
    LAUNCHER_LOG,
    STATUS_FILE,
    last_due,
    read_json,
)
from javmem.application.operations.schedule.windows import (
    HAS_NOT_RUN,
    RUNNING,
    OsTask,
    SchedulerError,
    WindowsScheduler,
    valid_source,
)
from javmem.shared.runtime.config import ConfigError
from javmem.shared.runtime.timeutil import iso, parse_aware

FORMAT = "javmem-schedule-status/1"
GRACE = timedelta(hours=2)  # 该跑的那一回过了这么久还没开始，算没按时跑
LATE_RUNNING = timedelta(minutes=60)  # 过了时限这么久还记着“在跑”的：多半被强停了


def _hex(value: int | None) -> str | None:
    return None if value is None else f"0x{value:08X}"


def checked_source(installed: dict[str, object], path: Path) -> str | None:
    """installed.json 记着的来源：没记的是 None；写法不对（不是 source_for 写得出来的）抛 ConfigError（报 2），免得照它拿掉、
    马上跑了别人的任务（比如向量服务那一条）。"""
    value = installed.get("source")
    if value is None or value == "":
        return None
    if not valid_source(value):
        raise ConfigError(
            f"{path} 记着的来源不是 javmem schedule 写的样子（要是 javmem-schedule 后面跟 12 位十六进制）："
            "不照它动计划任务。被手改过、拷错了的话，换回装的时候那一份，或者删掉它再 install"
        )
    return str(value)


def checked_folder(installed: dict[str, object], path: Path) -> str | None:
    """installed.json 记着的文件夹：没记的是 None；写法不对（不是单子里那样的 \\名字\\）抛 ConfigError（报 2）。install 只写
    核过的，不对的是被手改过、拷错了：不照它去问、去动任务计划程序（审阅 m29 低 3）。"""
    value = installed.get("folder")
    if value is None or value == "":
        return None
    try:
        return check_folder(value, f"{path} 记着的文件夹（folder）")
    except ConfigError as error:
        raise ConfigError(
            f"{error}：不照它动计划任务。被手改过、拷错了的话，换回装的时候那一份，或者把它改回装的时候那个文件夹"
        ) from None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _busy_said(run: dict[str, object]) -> str:
    """一直忙、不再试了的那一回怎么说：让开了，试了几回、等了多久。"""
    tries = _count(run.get("tries")) or 1
    return (
        f"上一回让开了：试了 {tries} 回、等了 {_number(run.get('waited_seconds')) / 60:.0f} 分钟，一直有别的拿着锁"
        f"（一轮、备份、手动跑的），这一回没跑成：看 {run.get('log')}"
    )


SERVICE_TASK = "query-service"  # 它的退出码 3 是起不来，不是让开（javmem.application.query.service.main）


def _service_down_said(run: dict[str, object]) -> str:
    """常驻查询程序那一条退出码 3 怎么说：起不来，口开不了；为什么写在它的日志里（有程序在听的报了进程号，没人听的叫人看保留的口段）。"""
    return (
        f"上一回退出码 3：常驻查询程序起不来（口开不了：有程序在听，或者被系统、WSL 划走了），为什么看 {run.get('log')}"
        "，数据目录的 logs/query-service.log 也记着"
    )


def gather(
    log_dir: Path,
    *,
    scheduler: WindowsScheduler | None,
    folder: str | None,
    now: datetime | None = None,
    source: str | None = None,
) -> dict[str, object]:
    """source 给了的只认来源是它的任务（这个数据目录装的）；不给照 installed.json 记的（写法不对的抛 ConfigError）。"""
    from javmem.application.operations.schedule import windows

    now = datetime.now().astimezone() if now is None else now
    installed = read_json(log_dir / INSTALLED_FILE)
    recorded = checked_source(installed, log_dir / INSTALLED_FILE)
    kept = checked_folder(installed, log_dir / INSTALLED_FILE)  # 给了 folder 也核：installed.json 被改坏了的不照它读
    runs_raw = read_json(log_dir / STATUS_FILE).get("tasks")
    runs = runs_raw if isinstance(runs_raw, dict) else {}
    folder = folder or kept
    source = source or recorded
    planned = (
        [one for one in installed.get("tasks", []) if isinstance(one, dict)]
        if isinstance(installed.get("tasks"), list)
        else []
    )
    problems: list[str] = []
    os_tasks: dict[str, OsTask] | None = None
    visible = None
    note = None
    owner = str(installed.get("user") or "")
    if scheduler is not None and owner:
        me = windows.current_user()
        if me.lower() != owner.lower():  # 任务计划程序只给创建的人看：别的账户问了也是“没有”，不去问
            note = f"这个账户（{me}）看不到 {owner} 装的计划任务：只报 javmem 自己记的那一半"
            scheduler = None
    if scheduler is not None and folder:
        try:
            found = scheduler.list(folder)
        except SchedulerError as error:
            problems.append(f"任务计划程序读不了：{error}")
            found = None
        else:
            visible = found is not None
        if found is not None:  # 名字不分大小写；别的数据目录装的、不是 javmem 装的不算
            os_tasks = {
                task.name.lower(): task for task in found if task.ours and (task.mine(source) if source else True)
            }
        elif visible is False and planned:
            problems.append(f"任务计划程序里没有 {folder} 这个文件夹（或者这个账户看不到）")
    names = [str(one.get("name")) for one in planned]
    for name in sorted(set(os_tasks or {}) - set(names)):
        if (os_tasks or {})[name].ours:
            names.append(name)
    for name in sorted(set(runs) - set(names)):
        names.append(name)
    installed_at = parse_aware(installed.get("installed_at"))
    tasks: list[dict[str, object]] = []
    for name in names:
        plan = next((one for one in planned if one.get("name") == name), {})
        run = runs.get(name) if isinstance(runs.get(name), dict) else {}
        assert isinstance(run, dict)
        os_task = (os_tasks or {}).get(name)
        entry: dict[str, object] = {
            "name": name,
            "when": plan.get("when") or [],
            "registered": None if os_tasks is None else os_task is not None,
            "enabled": None if os_task is None else os_task.enabled,
            "state": None if os_task is None else os_task.state,
            "windows_last_run_at": None if os_task is None or os_task.last_run is None else iso(os_task.last_run),
            "windows_last_result": None if os_task is None else _hex(os_task.last_result),
            "next_run_at": None if os_task is None or os_task.next_run is None else iso(os_task.next_run),
            "last_started_at": run.get("started_at"),
            "last_finished_at": run.get("finished_at"),
            "last_exit": run.get("exit"),
            "running": bool(run.get("running")),
            "tries": _count(run.get("tries")),
            "busy_tries": _count(run.get("busy_tries")),
            "waited_seconds": run.get("waited_seconds") if _count(run.get("tries")) else None,
            "next_try_at": run.get("next_try_at"),
            "busy_at": run.get("busy_at"),
            "yielded_at": None,
            "log": run.get("log"),
            "json": run.get("json"),
            "launcher_log": str(log_dir / name / LAUNCHER_LOG),
            "on_time": None,
        }
        say = [f"{name}："]

        def problem(text: str) -> None:
            problems.append(say[0] + text)

        if os_tasks is not None and plan:
            if os_task is None:
                problem("没装上（任务计划程序里没有这一条）")
            else:
                if not os_task.enabled:
                    problem("被停用了")
                if plan.get("arguments") and os_task.arguments != plan.get("arguments"):
                    problem("装着的和 installed.json 记的不一样（有人手改过？改 schedule.yaml 再 install）")
        started = parse_aware(run.get("started_at"))
        finished = parse_aware(run.get("finished_at"))
        busy_at = parse_aware(run.get("busy_at"))  # 同一条另有一个在跑、让开的那一回（它不动别的记录）
        if busy_at is not None and (started is None or busy_at > started):
            entry["yielded_at"] = run.get("busy_at")
        due = None
        for trigger in plan.get("triggers") or []:
            if not isinstance(trigger, dict) or trigger.get("kind") == LOGON:
                continue
            moment = last_due(str(trigger.get("kind")), trigger.get("at"), trigger.get("day"), now)  # type: ignore[arg-type]
            if moment is not None and (due is None or moment > due):
                due = moment
        if due is not None and (installed_at is None or due >= installed_at):
            soon = due - timedelta(minutes=5)
            on_time = (started is not None and started >= soon) or (
                busy_at is not None and busy_at >= soon
            )  # 起了、让开了的也算
            if not on_time and now < due + GRACE:
                on_time = True  # 还在宽限里
            entry["on_time"] = on_time
            if not on_time:
                problem(f"{iso(due)} 该跑的那一回到现在还没开始")
        code = run.get("exit")
        if entry["running"] and started is not None:
            limit = plan.get("timeout_minutes")
            if (
                isinstance(limit, (int, float)) and not isinstance(limit, bool) and limit > 0
            ):  # 0 是不限时（常驻查询程序）
                limit = float(limit) + _number(plan.get("busy_retry_minutes"))  # 忙了再试的时间也算在里面
                if now - started > timedelta(minutes=limit) + LATE_RUNNING:
                    problem(f"{iso(started)} 开始的那一回过了时限还记着“在跑”（多半被强停了）：看日志")
        elif code == EXIT_BUSY:
            problem(_service_down_said(run) if name == SERVICE_TASK else _busy_said(run))
        elif isinstance(code, int) and code != 0:
            problem(f"上一回退出码 {code}：看 {run.get('log')}")
        if (
            os_task is not None
            and os_task.last_result not in (None, 0, RUNNING, HAS_NOT_RUN)
            and os_task.last_run is not None
        ):
            edge = os_task.last_run - timedelta(minutes=2)
            seen = started is not None and started >= edge
            yielded = os_task.last_result == EXIT_BUSY and busy_at is not None and busy_at >= edge  # 起了、让开了
            if not seen and not yielded:
                problem(
                    f"任务计划程序记的上一回结果是 {_hex(os_task.last_result)}，javmem 没记到那一回（启动脚本没起来？看 launcher.log）"
                )
        if finished is not None and started is not None and finished < started:  # 记着开始、还没记上完（崩了、被强停）
            entry["running"] = True
        tasks.append(entry)
    return {
        "format": FORMAT,
        "at": iso(now),
        "folder": folder,
        "scheduler": "windows" if scheduler is not None else "none",
        "scheduler_visible": visible,
        "scheduler_note": note,
        "installed_at": installed.get("installed_at"),
        "log_dir": str(log_dir),
        "tasks": tasks,
        "problems": problems,
    }


def describe(found: dict[str, object]) -> list[str]:
    lines = [f"按时跑的（{found.get('folder') or '没装过'}，日志 {found.get('log_dir')}）："]
    if found.get("scheduler_note"):
        lines.append(f"  {found['scheduler_note']}")
    tasks = found.get("tasks") or []
    if not tasks:
        lines.append("  一条都没有（没 install --yes 过，也没跑过）")
    for task in tasks:  # type: ignore[union-attr]
        assert isinstance(task, dict)
        registered = {True: "装着", False: "没装上", None: "看不到任务计划程序"}[task.get("registered")]  # type: ignore[index]
        if task.get("enabled") is False:
            registered += "、停用了"
        last = task.get("last_started_at") or "还没跑过"
        code = task.get("last_exit")
        tries = _count(task.get("tries"))
        if task.get("running"):
            state = "在跑" + (f"（第 {tries} 回，前面的都忙）" if tries and tries > 1 else "")
        elif code is not None:
            state = f"退出码 {code}"
            if code == EXIT_BUSY and task.get("name") == SERVICE_TASK:
                state += "（起不来：口开不了）"
            elif code == EXIT_BUSY or (tries and tries > 1):
                state += (
                    f"（{'让开了：' if code == EXIT_BUSY else ''}试了 {tries or 1} 回、"
                    f"等了 {_number(task.get('waited_seconds')) / 60:.0f} 分钟）"
                )
        else:
            state = "-"
        if task.get("yielded_at"):
            state += f"；{task['yielded_at']} 起了、让开了（同一条另有一个在跑）"
        when = "、".join(task.get("when") or []) or "-"  # type: ignore[arg-type]
        lines.append(
            f"  {task['name']}（{when}）：{registered}；上一回 {last}，{state}；下一回 {task.get('next_run_at') or '-'}"
        )
    problems = found.get("problems") or []
    if problems:
        lines.append(f"要看的 {len(problems)} 条：")  # type: ignore[arg-type]
        lines.extend(f"  {line}" for line in problems)  # type: ignore[union-attr]
    else:
        lines.append("没有要看的")
    return lines
