"""m30 复核（照 m29 审阅、复审修过的部分又核了一遍）一轮这边的两条，子修的：

- 低 1：手动跑时 --max-minutes 写得很大（inf、100000），被强停以后，没收尾的那一笔要算进好几个月、十年里的每一天。
  修法两样都做：--max-minutes 只收 0 到 720 分钟（和单子一样；--before-minutes 顺带照单子收到 240）；下一轮拿到一轮的锁、
  结果库的锁也空着时，以前没收尾那几笔最晚还可能花钱的时刻（until）截到现在，写回去。
- 低 3：schedule run 整轮再试时，每一回都重跑一遍前面的程序。修法：同一个库最近的一回让开了（退出码 3）、那一回前面的程序
  跑成了、之后没有真跑了的一回，而且跑成的那一刻离现在不超过 4 个小时，这一回不再跑它。cycle-status.json 记着每一回前面的
  程序跑没跑成。
- 复审第三回低 1（接着修低 3）：一轮分不出自己是不是 schedule run 再试的那一回，再试到放弃以后 4 个小时以内手动跑的一轮
  也跳过了。修法：schedule run 从第 2 回起给那条命令的环境里加 JAVMEM_SCHEDULE_RETRY（只放第几回），一轮看到它才照上面的
  条件跳；手动跑的、按时跑的头一回没有它，照跑。

编的数、假的“跑命令的”，前面的程序是测试自己写的一小段 Python（只往旁边的文件里记一行），不连网、不碰真的记账，日子都在 2031 年。
新加的名字都不从模块上取：没修的代码上跑也只是那几条红，不会整个文件导入不了。
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_cycle import NOW, Stages, make_args, ok_extract, ok_write, run, status
from test_m29_cycle import EVENING, NIGHT, Killed, budget_of, killed_after, normal, opened

from javmem.application.operations import cycle
from javmem.application.operations.cycle import run_cycle
from javmem.application.operations.schedule import runlog
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError
from javmem.shared.runtime.usage import TokenLedger

MORNING_AFTER = datetime(2031, 3, 5, 6, 30, tzinfo=SHANGHAI)
SKIPPED = "上一回刚跑过前面的程序（让开了），这回不再跑"
RETRY = "JAVMEM_SCHEDULE_RETRY"  # schedule run 从第 2 回起给那条命令的（复审第三回低 1）；名字照写，不从模块上取


def retry_of(monkeypatch: pytest.MonkeyPatch, number: int | None) -> None:
    """接下来那一轮当成 schedule run 再试的第几回（它从第 2 回起在环境里给 RETRY）；None 是手动跑的、按时跑的头一回。"""
    if number is None:
        monkeypatch.delenv(RETRY, raising=False)
    else:
        monkeypatch.setenv(RETRY, str(number))


def round_args(tmp_path: Path) -> argparse.Namespace:
    """schedule run 跑一轮的那一条：忙了 165 分钟里再试（照单子样子算的）。"""
    return argparse.Namespace(name="round", log_dir=str(tmp_path / "sched"), keep_days=180, timeout_minutes=360.0,
                              busy_retry_minutes=165.0, json_out=False,
                              command=["--", "cycle", "--library", "prod", "--budget", "300000"])


def write_open(world: World, *records: dict[str, object]) -> None:
    """直接写一份记着没收尾那几回的文件（修以前留下的那种）。"""
    path = world.data / "logs" / "cycle-open.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps({"format": "javmem-cycle-open/1", "open": list(records)}).encode("utf-8"))


def feed(tmp_path: Path, name: str = "feed.py", code: int = 0) -> tuple[Path, Path]:
    """前面的程序：每跑一回往旁边的文件里记一行，退出码照给的。返回（程序，记的那个文件）。"""
    runs = tmp_path / f"{name}.runs"
    program = tmp_path / name
    program.write_bytes((f"import sys\nwith open({str(runs)!r}, 'a', encoding='utf-8') as f:"
                         "\n    f.write('ran\\n')\n"
                         f"sys.exit({code})\n").encode("utf-8"))
    return program, runs


def ran(runs: Path) -> int:
    return len(runs.read_text(encoding="utf-8").splitlines()) if runs.exists() else 0


def at(minutes: float) -> datetime:
    return NOW + timedelta(minutes=minutes)


# ---------- 低 1：--max-minutes 只收有限的数，最多 720 分钟 ----------


@pytest.mark.parametrize("minutes", [float("inf"), 100000.0, 720.5, float("nan")],
                         ids=["inf", "100000", "720.5", "nan"])
def test_n1_max_minutes_must_be_finite_and_at_most_720(world: World, minutes: float) -> None:
    stages = Stages()
    with pytest.raises(ConfigError, match="720"):
        run_cycle(make_args(max_minutes=minutes), world.at(NOW).settings, out=lambda _: None, runner=stages)
    assert stages.calls == []
    assert not (world.data / ".cycle.lock").exists()  # 什么都没做


def test_n1_max_minutes_too_large_is_exit_2_with_the_reason(world: World, monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    stages = normal()
    monkeypatch.setattr(cycle, "javmem_runner", stages)  # 没修的代码会照着跑下去：换成假的，不起真的子进程
    assert main(["cycle", "--library", "prod", "--budget", "300000", "--max-minutes", "inf"]) == 2
    error = capsys.readouterr().err
    assert "--max-minutes" in error and "720" in error
    assert stages.calls == []


def test_n1_720_minutes_is_still_fine(world: World) -> None:
    assert run(world.at(NOW).settings, normal(), max_minutes=720.0)[0] == 0


@pytest.mark.parametrize("minutes", [float("inf"), 241.0], ids=["inf", "241"])
def test_n1_before_minutes_follow_the_plan_too(world: World, tmp_path: Path, minutes: float) -> None:
    """--before-minutes 也算进 until：照单子收到 240 分钟，不对的报设置错误，前面的程序一回都不跑。"""
    program, runs = feed(tmp_path)
    stages = Stages()
    with pytest.raises(ConfigError, match="240"):
        run_cycle(make_args(before=str(program), before_minutes=minutes), world.at(NOW).settings, out=lambda _: None,
                  runner=stages)
    assert stages.calls == [] and ran(runs) == 0


# ---------- 低 1：下一轮拿到锁、结果库也空着，没收尾那一笔最晚的时刻截到现在 ----------


def test_n1_far_until_left_on_disk_is_cut_at_the_next_round(world: World) -> None:
    """复核的复现（n1）：修以前手动跑了 --max-minutes inf、在抽取当中被停了，记着的最晚时刻到了 2041 年。下一轮拿到锁、
    结果库也没人用：截到现在，写回去。当天照样按它最多能花的算；60 天以后那一天不再算它，清掉。"""
    write_open(world, {"tag": "cycle-prod-20310304-090000", "allowed": 300000,
                       "started_at": "2031-03-04T09:00:00+08:00", "until": "2041-03-01T09:20:00+08:00", "reported": False})
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=600000)
    assert code == 1 and any("没收尾" in line for line in said)
    assert budget_of(stages) == "300000"  # 当天照样算它最多能花的那 30 万（宁多不少）
    assert [one["until"] for one in opened(world)] == ["2031-03-04T18:30:00+08:00"]
    later = normal()
    run(world.at(datetime(2031, 5, 3, 6, 30, tzinfo=SHANGHAI)).settings, later, budget=600000)
    assert budget_of(later) == "600000"  # 60 天以后：不再算它
    assert opened(world) == []


def test_n1_killed_round_is_cut_so_the_next_day_keeps_its_cap(world: World) -> None:
    """720 分钟的一轮 18:30 开始、抽取当中被强停：until 本来到 5 号 06:50（18:30 加 720 分钟，在途那一次 15 分钟，抽取起来
    5 分钟），要算进 5 号。20:00 那一轮拿到锁：那一回已经不在了，截到 20:00，5 号照满的算。"""
    with pytest.raises(Killed):
        run(world.at(EVENING).settings, Stages(extract=killed_after(world, 61)), budget=300000, max_minutes=720.0)
    assert opened(world)[0]["until"] == "2031-03-05T06:50:00+08:00"
    night = normal()
    run(world.at(NIGHT).settings, night, budget=300000)
    assert budget_of(night) == "300000"  # 4 号照样算它最多能花的那 30 万
    assert opened(world)[0]["until"] == "2031-03-04T20:00:00+08:00"
    morning = normal()
    run(world.at(MORNING_AFTER).settings, morning, budget=600000)
    assert budget_of(morning) == "600000"


def test_n1_cut_still_counts_every_day_it_touched(world: World) -> None:
    """3 号 23:50 开始、记着的最晚时刻很远；4 号 06:30 截到 06:30：3 号、4 号照样各算一份，5 号不算。"""
    write_open(world, {"tag": "cycle-prod-20310303-235000", "allowed": 300000,
                       "started_at": "2031-03-03T23:50:00+08:00", "until": "2031-05-12T20:00:00+08:00", "reported": False})
    stages = normal()
    run(world.at(NOW).settings, stages, budget=600000)
    assert budget_of(stages) == "300000"  # 4 号按它算了一份
    assert [one["until"] for one in opened(world)] == ["2031-03-04T06:30:02+08:00"]
    records = cycle.read_opened(world.data / "logs" / "cycle-open.json")
    ledger = TokenLedger(world.data / "logs" / "token-ledger.csv")
    assert cycle.day_used(ledger, datetime(2031, 3, 3, 23, 55, tzinfo=SHANGHAI), records)[0] == 300000  # 3 号
    assert cycle.day_used(ledger, NOW, records)[0] == 300000  # 4 号
    assert cycle.day_used(ledger, MORNING_AFTER, records)[0] == 0  # 5 号
    morning = normal()
    run(world.at(MORNING_AFTER).settings, morning, budget=600000)
    assert budget_of(morning) == "600000"


def test_n1_not_cut_while_an_extract_holds_the_result_store(world: World) -> None:
    """结果库的锁被占着（一轮被单独停掉、它起的抽取还开着，或者手动跑的抽取、备份拿着）：那一回的抽取可能还在花钱，先不截；
    结果库空了的那一轮再截。"""
    from javmem.application.operations.backup import store_lock

    with pytest.raises(Killed):
        run(world.at(EVENING).settings, Stages(extract=killed_after(world, 61)), budget=300000, max_minutes=720.0)
    with store_lock(world.data / "l3"):
        assert run(world.at(NIGHT).settings, Stages(extract=3), budget=300000)[0] == 3
    assert opened(world)[0]["until"] == "2031-03-05T06:50:00+08:00"  # 没截
    run(world.at(NIGHT + timedelta(minutes=30)).settings, normal(), budget=300000)
    assert opened(world)[0]["until"] == "2031-03-04T20:30:00+08:00"  # 结果库空了：截了


def test_n1_yield_round_cuts_too(world: World) -> None:
    """拿到一轮的锁、结果库也空着，就截：这一回后面在收件那一段让开了（退出码 3）也一样写回去。"""
    with pytest.raises(Killed):
        run(world.at(EVENING).settings, Stages(extract=killed_after(world, 61)), budget=300000, max_minutes=720.0)
    assert run(world.at(NIGHT).settings, Stages(intake=3), budget=300000)[0] == 3
    assert [(one["until"], one["reported"]) for one in opened(world)] == [("2031-03-04T20:00:00+08:00", False)]


# ---------- 低 3：schedule run 让开以后再试，前面的程序不再跑一遍 ----------
# 复审第三回低 1 以后，只有 schedule run 再试的那几回（环境里有 RETRY，它从第 2 回起给）才跳；下面再试的那几回都照它设上


def test_n3_retry_after_a_yield_does_not_run_the_before_program_again(world: World, tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    program, runs = feed(tmp_path)
    assert run(world.at(NOW).settings, Stages(intake=3), before=str(program))[0] == 3  # 备份拿着收件的锁
    assert ran(runs) == 1
    retry_of(monkeypatch, 2)
    code, said = run(world.at(at(1)).settings, normal(), before=str(program))  # schedule run 隔一分钟整轮再试
    assert code == 0 and ran(runs) == 1
    assert any(SKIPPED in line for line in said)
    retry_of(monkeypatch, 3)
    run(world.at(at(2)).settings, normal(), before=str(program))  # 上一回真跑了：照常跑
    assert ran(runs) == 2


def test_n3_scheduled_retry_runs_the_before_program_once(world: World, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """复核的样子：schedule run 那一层（假的钟），头两回收件被占着、整轮让开，第三回成了：前面的程序只跑了一回。
    进程里跑 cycle：schedule run 给那条命令的环境，这里照它把 RETRY 设上、去掉（复审第三回低 1）。"""
    program, runs = feed(tmp_path)
    settings = world.at(NOW).settings
    intakes = iter([3, 3, 0])
    clock = {"now": 0.0}

    def child(argv, *, env=None, cwd, timeout, stdout, stderr):  # noqa: ANN001, ANN202
        clock["now"] += 30
        retry_of(monkeypatch, None if env is None or RETRY not in env else int(env[RETRY]))
        stages = Stages(intake=lambda args: next(intakes), extract=(0, ok_extract()), write=(0, ok_write()))
        return run_cycle(make_args(before=str(program)), settings, out=lambda _: None, runner=stages)

    def sleep(seconds: float) -> None:
        clock["now"] += seconds

    code = runlog.run_task(round_args(tmp_path), settings, out=lambda _: None, child=child, sleep=sleep,
                           clock=lambda: clock["now"])
    assert code == 0 and ran(runs) == 1


def test_n3_skip_is_only_within_four_hours_of_the_real_run(world: World, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """一直让开：跳过的那几回照第一回真跑成的时刻算时限（不照最近让开的那一回），过了 4 个小时照常跑。"""
    program, runs = feed(tmp_path)
    for number, minutes in ((None, 0), (2, 30), (3, 239)):  # 06:30 跑成了、让开；07:00、10:29 都跳过、又让开
        retry_of(monkeypatch, number)
        assert run(world.at(at(minutes)).settings, Stages(intake=3), before=str(program))[0] == 3
    assert ran(runs) == 1
    retry_of(monkeypatch, 4)
    run(world.at(at(241)).settings, normal(), before=str(program))
    assert ran(runs) == 2


@pytest.mark.parametrize("code", [1, 3])
def test_n3_before_program_that_did_not_succeed_runs_again(world: World, tmp_path: Path, code: int,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    program, runs = feed(tmp_path, code=code)
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    retry_of(monkeypatch, 2)
    run(world.at(at(1)).settings, normal(), before=str(program))
    assert ran(runs) == 2


def test_n3_a_round_that_ran_in_between_means_run_it_again(world: World, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """prod 让开以后，测试库真跑了一回：之后又有真跑了的一回，照常跑。"""
    program, runs = feed(tmp_path)
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    assert run(world.at(at(1)).settings, normal(), library="test")[0] == 0
    retry_of(monkeypatch, 2)
    run(world.at(at(2)).settings, normal(), before=str(program))
    assert ran(runs) == 2


def test_n3_another_library_or_another_program_is_not_skipped(world: World, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    program, runs = feed(tmp_path)
    other, other_runs = feed(tmp_path, "feed-other.py")
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    retry_of(monkeypatch, 2)
    run(world.at(at(1)).settings, normal(), before=str(other))  # 换了一个前面的程序
    assert (ran(runs), ran(other_runs)) == (1, 1)
    run(world.at(at(2)).settings, Stages(intake=3), before=str(program), library="test")
    run(world.at(at(3)).settings, Stages(intake=3), before=str(program))  # 同一个库最近的一回是真跑了的
    assert ran(runs) == 3


def test_n3_status_says_whether_the_before_program_ran(world: World, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    program, runs = feed(tmp_path)
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    first = {"result": "ok", "program": str(program.resolve()), "ok_at": "2031-03-04T06:30:02+08:00"}
    assert status(world)["recent"][-1]["before"] == first  # type: ignore[index]
    retry_of(monkeypatch, 2)
    run(world.at(at(1)).settings, normal(), before=str(program))
    found = status(world)
    skipped = {**first, "result": "skipped"}  # 跳过的照记真跑成的那一刻
    assert found["recent"][-1]["before"] == skipped and found["last"]["before"] == skipped  # type: ignore[index]
    retry_of(monkeypatch, None)
    run(world.at(at(2)).settings, normal())
    assert status(world)["recent"][-1]["before"] is None  # type: ignore[index]
    failing, _ = feed(tmp_path, "fail.py", code=1)
    run(world.at(at(3)).settings, normal(), before=str(failing))
    assert status(world)["recent"][-1]["before"] == {  # type: ignore[index]
        "result": "failed", "program": str(failing.resolve()), "ok_at": None}


def test_n3_unreadable_status_runs_it_as_usual(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program, runs = feed(tmp_path)
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    (world.data / "logs" / "cycle-status.json").write_bytes(b'{"format": "javmem-cycle-status/1", "recent": [')
    retry_of(monkeypatch, 2)
    run(world.at(at(1)).settings, normal(), before=str(program))
    assert ran(runs) == 2


# ---------- 复审第三回低 1：只有 schedule run 再试的那几回才跳，手动跑的照跑 ----------


def test_r3_manual_round_after_the_scheduled_retries_gave_up_runs_it(world: World, tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """复审的复现：06:30 按时跑的那一次一直让开（schedule run 再试到 165 分钟放弃了），09:30 手动跑一轮：没有 RETRY，
    照跑前面的程序，06:30 以后小帮手那边新来的包这一回就转进来，不用等下一回按时跑。"""
    program, runs = feed(tmp_path)
    for number, minutes in enumerate((0, 1, 3, 7, 15, 31, 63, 127, 165), start=1):
        retry_of(monkeypatch, number if number > 1 else None)
        assert run(world.at(at(minutes)).settings, Stages(intake=3), before=str(program))[0] == 3
    assert ran(runs) == 1  # 按时跑的那一次：头一回跑了，再试的几回都没再跑
    retry_of(monkeypatch, None)
    code, said = run(world.at(at(180)).settings, normal(), before=str(program))
    assert code == 0 and ran(runs) == 2
    assert not any(SKIPPED in line for line in said)


def test_r3_manual_round_right_after_a_yield_runs_it(world: World, tmp_path: Path) -> None:
    program, runs = feed(tmp_path)
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    code, said = run(world.at(at(1)).settings, normal(), before=str(program))  # 别的什么起的一轮（手动跑的）
    assert code == 0 and ran(runs) == 2
    assert status(world)["recent"][-1]["before"]["result"] == "ok"  # type: ignore[index]


@pytest.mark.parametrize("value", ["", "1", "0", "-2", "2.5", "yes", "７"], ids=["empty", "1", "0", "-2", "2.5", "yes",
                                                                             "fullwidth"])
def test_r3_only_a_whole_number_from_2_counts_as_a_retry(world: World, tmp_path: Path, value: str,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """RETRY 只放第几回：不是 2 以上的整数的（外面随手设的、写坏了的），当不是再试的那一回，照跑。"""
    program, runs = feed(tmp_path)
    run(world.at(NOW).settings, Stages(intake=3), before=str(program))
    monkeypatch.setenv(RETRY, value)
    run(world.at(at(1)).settings, normal(), before=str(program))
    assert ran(runs) == 2


@pytest.mark.parametrize("inherited", [None, "7"], ids=["clean", "inherited"])
def test_r3_schedule_run_gives_the_retry_number_from_the_second_try(world: World, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch,
                                                                    inherited: str | None) -> None:
    """schedule run 从第 2 回起给那条命令的环境里加 RETRY，值只是第几回；别的照这个进程的（启动脚本读进来的设置都在）。
    头一回没有：外面带进来的也去掉；外面没带的，头一回照原样传下去（不另给环境）。"""
    retry_of(monkeypatch, None if inherited is None else int(inherited))
    monkeypatch.setenv("MADEUP_LAUNCHER_SETTING", "41")
    seen: list[dict[str, str] | None] = []

    def child(argv, *, env=None, cwd, timeout, stdout, stderr):  # noqa: ANN001, ANN202
        seen.append(None if env is None else dict(env))
        return 3 if len(seen) < 3 else 0

    clock = {"now": 0.0}

    def sleep(seconds: float) -> None:
        clock["now"] += seconds

    code = runlog.run_task(round_args(tmp_path), world.at(NOW).settings, out=lambda _: None, child=child, sleep=sleep,
                           clock=lambda: clock["now"])
    assert code == 0 and len(seen) == 3
    assert [None if env is None else env.get(RETRY) for env in seen] == [None, "2", "3"]
    if inherited is None:
        assert seen[0] is None
    else:
        assert seen[0] is not None and RETRY not in seen[0] and seen[0].get("MADEUP_LAUNCHER_SETTING") == "41"
    outside = {name: value for name, value in os.environ.items() if name != RETRY}
    for env in seen[1:]:
        assert env is not None and {name: value for name, value in env.items() if name != RETRY} == outside
