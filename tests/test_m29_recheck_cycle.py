"""m29 复审（照审阅修的那几个提交又审了一遍）一轮这边的几条，辛修的：

- 中等 1：跨过零点的一轮在零点以后被强停，在途那几次只算进了已经过去的那一天；
- 中等 2：这一回已经抽过（花了钱）以后写账那一段让开，整轮退出 3，schedule run 整轮重跑、又给一份封顶；
- 低 1：“上一回没收尾”那一句被紧接着让开的那一回用掉了；
- 低 2：抽取在调模型之前就报 2，也按最多能花的算进当天。

低 3（并发到封顶那一刻正好账写不进去）：抽取的摘要里没有这一回用了多少 token，一轮看不出来，没改（写在交接里）。
编的数、假的“跑命令的”、假的钟，不连网、不碰真的记账，日子都在 2031 年。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_cycle import NOW, Stages, make_args, ok_extract, ok_write, run, status
from test_cycle_review import summary
from test_m29_cycle import EVENING, NIGHT, UNCLOSED, Killed, budget_of, killed_after, normal, opened, spend, tag_of
from test_m29_schedule import FakeClock, busy_args

from javmem.application.operations import cycle
from javmem.application.operations.cycle import run_cycle
from javmem.application.operations.schedule import runlog
from javmem.shared.runtime.timeutil import parse_aware
from javmem.shared.runtime.usage import TokenLedger

LATE = datetime(2031, 3, 3, 23, 50, tzinfo=SHANGHAI)  # 3 号晚上手动跑的一轮（补跑、忙了往后推的也会到这时候）
MORNING_AFTER = datetime(2031, 3, 5, 6, 30, tzinfo=SHANGHAI)
STILL_BUSY = "抽出来的已经存下了，写账一直被占着"


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """忙了隔一会儿再试时等的那一下换成假的：记下要等几秒，不真等。"""
    slept: list[float] = []
    monkeypatch.setattr(cycle, "pause", slept.append, raising=False)
    return slept


def ledger(world: World) -> TokenLedger:
    return TokenLedger(world.data / "logs" / "token-ledger.csv")


def spent(world: World) -> int:
    path = world.data / "logs" / "token-ledger.csv"
    return sum(int(row.get("input_tokens") or 0) for row in TokenLedger(path).rows()) if path.exists() else 0


# ---------- 中等 1：没收尾的那一回，按它最多能花的算进它可能还在花钱的每一天 ----------


def killed_past_midnight(world: World, budget: int = 300000) -> None:
    """3 号 23:50 开始抽取，4 号 00:20 回来了一次（记上 61），00:30 被强停：另外两次在途，钱是 4 号花的，账里没有。"""

    def extract(args: Sequence[str]) -> int:
        spend(world, tag_of(args), 61, at="2031-03-04T00:20:00+08:00")
        raise Killed

    with pytest.raises(Killed):
        run(world.at(LATE).settings, Stages(extract=extract), budget=budget)


def test_m1_unclosed_round_counts_on_the_day_after_midnight_too(world: World) -> None:
    killed_past_midnight(world)
    stages = normal()
    code, said = run(world.at(NOW).settings, stages, budget=600000)
    assert budget_of(stages) == "300000"  # 4 号也按 30 万（它最多能花这么多）算，不是只减零点以后记上那 61
    assert code == 1
    assert any("上一回（标签 cycle-prod-20310303-235000）没收尾，按它最多能花的 300000 算进 2031-03-03 到 2031-03-04"
               in line for line in said)


def test_m1_each_day_of_the_span_counts_one_allowed(world: World) -> None:
    killed_past_midnight(world)
    records = cycle.read_opened(world.data / "logs" / "cycle-open.json")
    assert cycle.day_used(ledger(world), LATE + timedelta(minutes=5), records)[0] == 300000  # 3 号
    assert cycle.day_used(ledger(world), NOW, records)[0] == 300000  # 4 号：账里零点以后那 61 不另加
    assert cycle.day_used(ledger(world), MORNING_AFTER, records)[0] == 0  # 5 号它早就不花钱了


def test_m1_the_day_after_midnight_keeps_its_cap(world: World) -> None:
    """复审的复现：4 号两回加起来不超过每天封顶 60 万（零点以后在途的那几次算在 4 号）。"""
    killed_past_midnight(world)

    def spend_all(args: Sequence[str]) -> tuple[int, dict[str, object]]:
        spend(world, tag_of(args), int(list(args)[list(args).index("--budget") + 1]), at="2031-03-04T07:00:00+08:00")
        return 0, ok_extract()

    morning = Stages(extract=spend_all, write=(0, ok_write()))
    run(world.at(NOW).settings, morning, budget=300000)
    evening = normal()
    code, said = run(world.at(EVENING).settings, evening, budget=300000)
    assert budget_of(morning) == "300000"
    assert "extract" not in evening.names()  # 在途的按 30 万算进了 4 号，早上又花了 30 万：今天的用完了
    assert any("今天的封顶到了" in line for line in said)


def test_m1_open_record_says_how_late_it_may_still_spend(world: World) -> None:
    seen: list[dict[str, object]] = []

    def extract(args: Sequence[str]) -> object:
        seen.extend(opened(world))
        return 0, ok_extract()

    assert run(world.at(NOW).settings, Stages(extract=extract, write=(0, ok_write())))[0] == 0
    assert "until" in seen[0]
    # 06:30:02 开始、最多 240 分钟：10:30:02 以后不再开始新的调用；在途的那一次最多再等 15 分钟，抽取自己起来的那一会儿 5 分钟
    assert parse_aware(seen[0]["until"]) == datetime(2031, 3, 4, 10, 50, 2, tzinfo=SHANGHAI)


def test_m1_before_program_minutes_are_counted_in(world: World, tmp_path: Path) -> None:
    helper = tmp_path / "feed.py"
    helper.write_text("import sys\n", encoding="utf-8")
    seen: list[dict[str, object]] = []

    def extract(args: Sequence[str]) -> object:
        seen.extend(opened(world))
        return 0, ok_extract()

    stages = Stages(extract=extract, write=(0, ok_write()))
    assert run(world.at(NOW).settings, stages, before=str(helper), before_minutes=30.0)[0] == 0
    assert parse_aware(seen[0].get("until")) == datetime(2031, 3, 4, 11, 20, 2, tzinfo=SHANGHAI)  # 再加前面的程序 30 分钟


def test_m1_a_long_read_timeout_reaches_the_next_day(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """一回读最多等一个小时（JAVMEM_LLM_READ_TIMEOUT_SECONDS 写了 3600）：18:30 那一回 22:30 以后不再开始新的调用，在途的那一次
    还能等到过了零点。被强停的话，第二天也按它最多能花的算。"""
    monkeypatch.setenv("JAVMEM_LLM_READ_TIMEOUT_SECONDS", "3600")
    with pytest.raises(Killed):
        run(world.at(EVENING).settings, Stages(extract=killed_after(world, 61)), budget=300000)
    stages = normal()
    run(world.at(MORNING_AFTER).settings, stages, budget=600000)
    assert budget_of(stages) == "300000"


def test_m1_a_plain_evening_round_does_not_reach_the_next_day(world: World) -> None:
    """照常的设置（一回读等 2 分钟）：18:30 那一回最晚 22:50 也就不花钱了，被强停的只算进 4 号，第二天照满的算。"""
    with pytest.raises(Killed):
        run(world.at(EVENING).settings, Stages(extract=killed_after(world, 61)), budget=300000)
    stages = normal()
    run(world.at(MORNING_AFTER).settings, stages, budget=600000)
    assert budget_of(stages) == "600000"


def test_m1_longest_max_minutes_still_runs(world: World) -> None:
    """--max-minutes 最多 720（m30 复核低 1 以后：inf、比 720 大的报设置错误，见 test_m30_cycle.py）：写 720 照样能跑，
    until 是一轮开始以后 12 个小时，加在途的那一次 15 分钟、抽取起来的那一会儿 5 分钟。"""
    seen: list[dict[str, object]] = []

    def extract(args: Sequence[str]) -> object:
        seen.extend(opened(world))
        return 0, ok_extract()

    assert run(world.at(NOW).settings, Stages(extract=extract, write=(0, ok_write())), max_minutes=720.0)[0] == 0
    assert parse_aware(seen[0]["until"]) == datetime(2031, 3, 4, 18, 50, 2, tzinfo=SHANGHAI)


def test_m1_counted_as_the_larger_of_allowed_and_the_ledger(world: World) -> None:
    """预留是估计的，实际偶尔比最多能花的多一点：那一天照账里这个标签记上的算（取大的）。"""

    def extract(args: Sequence[str]) -> int:
        spend(world, tag_of(args), 300023)  # 比最多能花那 30 万多了 23
        raise Killed

    with pytest.raises(Killed):
        run(world.at(NOW).settings, Stages(extract=extract), budget=300000)
    assert cycle.day_used(ledger(world), EVENING, cycle.read_opened(world.data / "logs" / "cycle-open.json"))[0] == 300023


def test_m1_record_is_kept_until_its_last_day_is_two_days_past(world: World) -> None:
    killed_past_midnight(world)
    run(world.at(NOW).settings, normal(), budget=600000)  # 4 号说了：标上说过了，留着（4 号还要照它算）
    assert [(one["tag"], one["reported"]) for one in opened(world)] == [("cycle-prod-20310303-235000", True)]
    evening = normal()
    run(world.at(EVENING).settings, evening, budget=600000)
    assert budget_of(evening) == "300000"  # 4 号晚上照样按它算
    run(world.at(MORNING_AFTER).settings, normal())
    assert len(opened(world)) == 1  # 它最晚到 4 号 04:10，还没过两天
    run(world.at(datetime(2031, 3, 6, 6, 30, tzinfo=SHANGHAI)).settings, normal())
    assert opened(world) == []


# ---------- 中等 2：抽过了以后写账让开，一轮自己隔一会儿再试，不整轮退出 3 ----------


def scheduled_round(world: World, tmp_path: Path, writes: Sequence[object], day_budget: int | None = None
                    ) -> tuple[int, int, int]:
    """schedule run 那一层（假的钟），它跑的“那条命令”是在这个进程里跑 javmem cycle：抽取能花的都花了、停在封顶上，
    写账照 writes 排好的回。返回（schedule run 交回的退出码，跑了几回 cycle，账里一共记了多少）。"""
    settings = world.at(NOW).settings
    clock = FakeClock()
    plan = iter(writes)

    def extract(args: Sequence[str]) -> tuple[int, dict[str, object]]:
        spend(world, tag_of(args), int(list(args)[list(args).index("--budget") + 1]))
        return 1, summary("budget", missing=3, budget=1)

    tries: list[int] = []

    def child(argv, *, env=None, cwd, timeout, stdout, stderr):  # noqa: ANN001, ANN202
        tries.append(1)
        clock.now += 40 * 60
        return run_cycle(make_args(day_budget=day_budget), settings, out=lambda _: None,
                         runner=Stages(extract=extract, write=lambda args: next(plan)))

    args = busy_args(tmp_path, 165, "cycle", "--library", "prod", "--budget", "300000", name="round", timeout=360)
    code = runlog.run_task(args, settings, out=lambda _: None, child=child, sleep=clock.sleep, clock=clock)
    return code, len(tries), spent(world)


def test_m2_write_busy_after_extract_is_retried_inside_the_round(world: World, tmp_path: Path,
                                                                  waits: list[float]) -> None:
    code, tries, total = scheduled_round(world, tmp_path, [3, (0, ok_write())])
    assert (code, tries, total) == (0, 1, 300000)  # 一次按时跑只花一份 --budget
    assert waits == [60.0]  # 照 schedule run 再试的那种：头一回等 1 分钟


def test_m2_with_day_budget_the_evening_round_still_gets_its_share(world: World, tmp_path: Path,
                                                                    waits: list[float]) -> None:
    code, tries, total = scheduled_round(world, tmp_path, [3, (0, ok_write())], day_budget=600000)
    evening = normal()
    run_cycle(make_args(), world.at(EVENING).settings, out=lambda _: None, runner=evening)
    assert total == 300000 and budget_of(evening) == "300000"


def test_m2_write_busy_till_the_time_limit_is_attention_not_busy(world: World, waits: list[float]) -> None:
    def extract(args: Sequence[str]) -> tuple[int, dict[str, object]]:
        spend(world, tag_of(args), 61)
        return 0, ok_extract()

    stages = Stages(extract=extract, write=3)
    code, said = run(world.at(NOW).settings, stages)
    assert code == 1  # 不是 3：schedule run 不会整轮重跑、再给一份封顶
    assert any(STILL_BUSY in line and "下一回接着写" in line for line in said)
    assert waits[:5] == [60.0, 120.0, 240.0, 480.0, 600.0] and max(waits) == 600.0  # 一回比一回长一倍，最长 10 分钟
    assert sum(waits) <= 240 * 60  # 试到这一轮的时限（--max-minutes）为止
    assert stages.names().count("write") == len(waits) + 1
    assert stages.names().count("extract") == 1  # 抽取不再跑一遍


def test_m2_retry_in_the_scheduled_run_happens_once(world: World, tmp_path: Path, waits: list[float]) -> None:
    code, tries, total = scheduled_round(world, tmp_path, [3] * 100)
    assert (code, tries, total) == (1, 1, 300000)


def test_m2_write_busy_without_any_extract_still_yields(world: World, waits: list[float]) -> None:
    """这一回没抽（今天的封顶到了）：还没花钱，写账让开照旧退出 3，schedule run 整轮重跑也不会多花。"""
    spend(world, "cycle-prod-20310304-010000", 600000, at="2031-03-04T01:10:00+08:00")
    stages = Stages(write=3)
    assert run(world.at(NOW).settings, stages)[0] == 3
    assert stages.names() == ["intake", "write"] and waits == []


def test_m2_one_packet_loop_extract_busy_after_a_paid_pass_is_retried(world: World, waits: list[float],
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v22")
    left = iter([(2, 0), (1, 0), (0, 0)])
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(left, (0, 0)))
    passes: list[int] = []

    def extract(args: Sequence[str]) -> object:
        passes.append(1)
        if len(passes) == 2:
            return 3  # 第二遍：有人手动跑着 javmem extract，结果库的锁被占着；等一会儿就放开了
        spend(world, tag_of(args), 61)
        return 0, ok_extract()

    stages = Stages(extract=extract, write=(0, ok_write()))
    code, _ = run(world.at(NOW).settings, stages)
    assert code == 0 and waits == [60.0]
    assert stages.names() == ["intake", "extract", "write", "extract", "extract", "write"]


def test_m2_one_packet_loop_write_busy_then_free_goes_on(world: World, waits: list[float],
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v22")
    left = iter([(2, 0), (1, 0), (0, 0)])
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(left, (0, 0)))
    writes = iter([3, 3, (0, ok_write()), (0, ok_write())])
    stages = Stages(extract=(0, ok_extract()), write=lambda args: next(writes))
    code, _ = run(world.at(NOW).settings, stages)
    assert code == 0 and waits == [60.0, 120.0]
    assert stages.names() == ["intake", "extract", "write", "write", "write", "extract", "write"]


def test_m2_real_pause_refuses_to_wait_in_tests() -> None:
    """测试里没把等的那一下换成假的：真的那一下不真等（一回就是一分钟起，测试会卡住），当场报出来。"""
    with pytest.raises(RuntimeError, match="假的"):
        cycle.pause(60)


# ---------- 低 1：让开的那一回不算说过了 ----------


def test_l1_notice_waits_for_a_round_that_really_ran(world: World) -> None:
    with pytest.raises(Killed):  # 06:30 那一轮抽取当中被强停
        run(world.at(NOW).settings, Stages(extract=killed_after(world, 61)), budget=400000)
    code, _ = run(world.at(EVENING).settings, Stages(intake=3), budget=400000)  # 补跑：备份拿着收件的锁，一轮让开
    assert code == 3
    assert [one["reported"] for one in opened(world)] == [False]  # 让开的那一回不算说过了
    code, said = run(world.at(EVENING + timedelta(minutes=5)).settings, normal(), budget=400000)  # schedule run 再试
    assert code == 1 and any(UNCLOSED in line for line in said)
    assert any(UNCLOSED in line for line in status(world)["last"]["attention"])  # type: ignore[union-attr, index]
    assert [one["reported"] for one in opened(world)] == [True]
    code, said = run(world.at(NIGHT).settings, normal(), budget=400000)
    assert code == 0 and not any("没收尾" in line for line in said)  # 说过了，只说一次


def test_l1_extract_yield_does_not_use_up_the_notice_either(world: World) -> None:
    with pytest.raises(Killed):
        run(world.at(NOW).settings, Stages(extract=killed_after(world, 61)), budget=400000)
    assert run(world.at(EVENING).settings, Stages(extract=3), budget=400000)[0] == 3  # 结果库的锁被占着，一开头就让开
    assert [one["reported"] for one in opened(world)] == [False]
    code, said = run(world.at(NIGHT).settings, normal(), budget=400000)
    assert code == 1 and any(UNCLOSED in line for line in said)


# ---------- 低 2：抽取退出 2 算收尾，照账里这个标签的行算 ----------


def test_l2_config_error_before_any_call_eats_nothing(world: World) -> None:
    """复审的复现：密钥没设，06:30、18:30 两回抽取一开头就报 2，一分钱没花；补上以后那一回照满的抽，也不说没收尾。"""
    for hour in (6, 18):
        code, _ = run(world.at(datetime(2031, 3, 4, hour, 30, tzinfo=SHANGHAI)).settings, Stages(extract=2))
        assert code == 2
    assert opened(world) == []
    fixed = normal()
    code, said = run(world.at(datetime(2031, 3, 4, 20, 0, tzinfo=SHANGHAI)).settings, fixed)
    assert budget_of(fixed) == "300000" and code == 0
    assert not any("没收尾" in line for line in said)


def test_l2_config_error_after_calls_counts_the_ledger(world: World) -> None:
    """调过了以后才报 2 这种（写摘要那一下出了错）：调过的都已经回来、记了账，照账里这个标签的行算。"""

    def extract(args: Sequence[str]) -> int:
        spend(world, tag_of(args), 412345)
        return 2

    assert run(world.at(NOW).settings, Stages(extract=extract))[0] == 2
    stages = normal()
    run(world.at(EVENING).settings, stages)
    assert budget_of(stages) == "187655"


def test_l2_exit_2_that_hides_a_ledger_failure_is_not_closed(world: World) -> None:
    """账写不进去（本该报 5），后面打字又出了错、被盖成 2：摘要里写着 ledger，照旧按最多能花的算。"""
    step = (2, {**ok_extract(), "stopped": "ledger: token 账写不进去（PermissionError）"})
    assert run(world.at(NOW).settings, Stages(extract=step), budget=400000)[0] == 2
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert budget_of(stages) == "200000" and any(UNCLOSED in line for line in said)
