"""Linux、macOS：照 Plan 打出要贴进 `crontab -e` 的几行（这一版不自己改 crontab）。

- 一条任务一个时间一行：`分 时 * * *`（每周的写星期几，1 是星期一），登录时的写 `@reboot`（开机时，cron 没有“登录时”）。
- 跑的是启动脚本：`启动脚本 schedule run --name 名字 … -- javmem 的参数`，启动脚本打的字记进 `日志目录/名字/launcher.log`。
- 密钥由启动脚本从那个用户自己的地方读（比如只有他读得了的文件），不写进 crontab。
- 夹在 BEGIN、END 两行中间：再打一遍，把中间那一段整个换掉。
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping, Sequence
from pathlib import Path

from javmem.application.operations.schedule.plan import LOGON, WEEKDAYS, WEEKLY, Plan, Task

BEGIN = "# BEGIN javmem schedule（javmem schedule install 打的；改 schedule.yaml 再打一遍，换掉这一段）"
END = "# END javmem schedule"


def crontab_lines(plan: Plan, commands: Mapping[str, Sequence[str]], log_dir: Path) -> list[str]:
    """commands：每条任务启动脚本后面的参数（schedule run …）。"""
    lines = [BEGIN]
    for task in plan.tasks:
        args = " ".join(shlex.quote(part) for part in [str(plan.launcher), *commands[task.name]])
        log = shlex.quote(str(log_dir / task.name / "launcher.log"))
        lines.append(f"# {task.name}：{task.describe}")
        for trigger in task.triggers:
            wait = ""
            if trigger.kind == LOGON:
                when = "@reboot"
                if trigger.delay_minutes:
                    wait = f"sleep {int(trigger.delay_minutes * 60)} && "
            else:
                assert trigger.at is not None
                hour, minute = (int(part) for part in trigger.at.split(":"))
                day = str(WEEKDAYS.index(str(trigger.day)) + 1) if trigger.kind == WEEKLY else "*"
                when = f"{minute} {hour} * * {day}"
            command = f"{wait}mkdir -p {shlex.quote(str(log_dir / task.name))} && {args} >> {log} 2>&1"
            lines.append(f"{when} {command.replace('%', chr(92) + '%')}")  # crontab 里不转义的 % 是换行
    lines.append(END)
    return lines


def plan_commands(plan: Plan, log_dir: Path) -> dict[str, Sequence[str]]:
    """按任务名生成与计划任务一致的运行参数。"""
    return {task.name: run_args(task, plan, log_dir) for task in plan.tasks}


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
