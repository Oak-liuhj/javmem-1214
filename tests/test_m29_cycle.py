"""m29 只读审阅，甲修的三条：一轮在付钱的调用当中被强停、那几次不进账（严重 1）；今天的封顶停下的说成这一回的
（低 8）；--fake 照样写进正式库（低 11）。编的数、假的“跑命令的”，不连网、不碰真的记账。

复审以后（辛，新的几条在 test_m29_recheck_cycle.py）跟着改了四条：记“开了”多了 until；跨零点的那一回两天都算；抽取退出 2
算收尾；一次只抽一个包时后面几遍拿不到结果库的锁，一轮自己再试到时限，不整轮退出 3。"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_cycle import NOW, Stages, make_args, ok_extract, ok_write, run, status
from test_cycle_review import summary, waiting_write

from javmem.application.operations import cycle
from javmem.application.operations.cycle import run_cycle
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError
from javmem.shared.runtime.usage import TokenLedger

EVENING = datetime(2031, 3, 4, 18, 30, tzinfo=SHANGHAI)
NIGHT = datetime(2031, 3, 4, 20, 0, tzinfo=SHANGHAI)
TAG = "cycle-prod-20310304-063002"  # NOW 那一回的标签
UNCLOSED = "上一回（标签 cycle-prod-20310304-063002）没收尾，按它最多能花的 400000 算进 2031-03-04"


class Killed(BaseException):
    """当是一轮的进程在这一刻被强停了（注销、关机、到点 taskkill /F）：后面一行都不跑，什么都来不及记。"""


def spend(world: World, tag: str, tokens: int, at: str = "2031-03-04T06:40:00+08:00") -> None:
    """记一笔回来了的调用（输入、输出加起来 tokens）。"""
    TokenLedger(world.data / "logs" / "token-ledger.csv").append(
        {"at": at, "tag": tag, "purpose": "extract", "model": "m", "status": "ok", "input_tokens": tokens,
         "output_tokens": 0})


def tag_of(args: Sequence[str]) -> str:
    return list(args)[list(args).index("--tag") + 1]


def budget_of(stages: Stages, nth: int = 0) -> str:
    calls = [call for call in stages.calls if call[0] == "extract"]
    return calls[nth][calls[nth].index("--budget") + 1]


def killed_after(world: World, tokens: int) -> Callable[[Sequence[str]], int]:
    """抽取记了一笔回来了的调用，接着在等另外几次的回复时被强停：在途的那几次钱花了，账里没有。"""

    def step(args: Sequence[str]) -> int:
        spend(world, tag_of(args), tokens)
        raise Killed

    return step


def opened(world: World) -> list[dict[str, object]]:
    """记着“开了、没收尾”的那几回（没有这个文件就是一回都没有）。"""
    path = world.data / "logs" / "cycle-open.json"
    if not path.exists():
        return []
    found = json.loads(path.read_text(encoding="utf-8"))["open"]
    assert isinstance(found, list)
    return found


def normal() -> Stages:
    return Stages(extract=(0, ok_extract()), write=(0, ok_write()))


# ---------- 严重 1：没收尾的那一回按它最多能花的算 ----------


def test_killed_round_counts_its_allowed_and_is_reported_once(world: World) -> None:
    with pytest.raises(Killed):
        run(world.at(NOW).settings, Stages(extract=killed_after(world, 61)), budget=400000)
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert budget_of(stages) == "200000"  # 每天 60 万：被强停的那一回按它最多能花的 40 万算，不是账里记上的 61
    assert code == 1
    assert sum(UNCLOSED in line for line in said) == 1
    # 只说一次；那一天照样按 40 万算
    stages = normal()
    code, said = run(world.at(NIGHT).settings, stages, budget=400000)
    assert code == 0 and not any("没收尾" in line for line in said)
    assert budget_of(stages) == "200000"
    # 第二天不算它
    stages = normal()
    assert run(world.at(datetime(2031, 3, 5, 6, 30, tzinfo=SHANGHAI)).settings, stages, budget=400000)[0] == 0
    assert budget_of(stages) == "400000"


@pytest.mark.parametrize("step", [
    (5, {**ok_extract(), "stopped": "ledger: token 账写不进去（PermissionError）"}),  # 账写不进去：有摘要也不算收尾
    1,  # 没写摘要：多半是崩了
    (1, {**ok_extract(), "stopped": "interrupted"}),  # 被打断的
], ids=["exit-5-with-summary", "no-summary", "interrupted"])
def test_extract_that_did_not_close_counts_its_allowed(world: World, step: object) -> None:
    def extract(args: Sequence[str]) -> object:
        spend(world, tag_of(args), 61)
        return step

    code, _ = run(world.at(NOW).settings, Stages(extract=extract), budget=400000)
    assert code == 5
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert budget_of(stages) == "200000" and code == 1
    assert any(UNCLOSED in line for line in said)


def test_extract_busy_is_closed(world: World) -> None:
    """抽取说别的在跑（3）：拿不到结果库的锁，取包、调模型之前就退出了，一次都没调。没有摘要也算收了尾，照账里记的算。"""
    assert run(world.at(NOW).settings, Stages(extract=3), budget=400000)[0] == 3
    assert opened(world) == []
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert budget_of(stages) == "400000" and code == 0
    assert not any("没收尾" in line for line in said)


def test_one_packet_loop_busy_in_the_second_pass_counts_the_ledger(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v22")
    monkeypatch.setattr(cycle, "pause", lambda seconds: None)  # 忙了隔一会儿再试时等的那一下，不真等
    left = iter([(3, 0), (2, 0)])
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(left, (2, 0)))
    passes: list[str] = []

    def extract(args: Sequence[str]) -> object:
        passes.append(tag_of(args))
        if len(passes) == 1:
            spend(world, tag_of(args), 61)
            return 0, ok_extract()
        return 3  # 第二遍起：有人手动跑着 javmem extract，结果库的锁一直被占着

    code, said = run(world.at(NOW).settings, Stages(extract=extract, write=(0, ok_write())), budget=600000)
    assert code == 1 and any("抽取一直被占着" in line for line in said)  # 第一遍花过了：不整轮退出 3，自己再试到时限（复审中等 2）
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=600000)
    assert budget_of(stages) == "599939"  # 照账里这个标签记上的 61 算，不按最多能花的
    assert not any("没收尾" in line for line in said)


def test_extract_config_error_is_closed(world: World) -> None:
    """抽取退出 2（设置不对）是它自己好好退出来的：几乎都在调模型之前；调过了以后才报 2 这种（写 --summary、打字那一下出了
    OSError），调过的也都已经回来、记了账（几段的线程池都等在途的回来才走），账写不进去的报的是 5。所以 2 照账里这个
    标签的行算，不按最多能花的算（复审低 2，原来这条钉的是“2 不算收尾”）。"""
    assert run(world.at(NOW).settings, Stages(extract=2), budget=400000)[0] == 2
    assert opened(world) == []
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert budget_of(stages) == "400000" and code == 0
    assert not any("没收尾" in line for line in said)


def test_open_record_is_written_before_the_paid_call(world: World) -> None:
    seen: list[dict[str, object]] = []

    def extract(args: Sequence[str]) -> object:
        seen.extend(opened(world))  # 抽取正跑着的时候文件里记着的
        return 0, ok_extract()

    assert run(world.at(NOW).settings, Stages(extract=extract, write=(0, ok_write())), budget=400000)[0] == 0
    # until：最多 240 分钟，在途的那一次最多再等 15 分钟，抽取自己起来的那一会儿 5 分钟（复审中等 1）
    assert seen == [{"tag": TAG, "allowed": 400000, "started_at": "2031-03-04T06:30:02+08:00",
                     "until": "2031-03-04T10:50:02+08:00", "reported": False}]
    assert opened(world) == []  # 收了尾就划掉


def test_closed_round_counts_only_its_ledger_rows(world: World) -> None:
    def extract(args: Sequence[str]) -> object:
        spend(world, tag_of(args), 412345)
        return 1, summary("budget", missing=3, budget=1)

    assert run(world.at(NOW).settings, Stages(extract=extract, write=waiting_write(3)))[0] == 0
    assert opened(world) == []  # 收了尾：不留着
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages)
    assert budget_of(stages) == "187655" and code == 0  # 照账里记的算
    assert not any("没收尾" in line for line in said)


def test_one_packet_loop_killed_in_the_second_pass(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v22")
    left = iter([(3, 0), (2, 0)])
    monkeypatch.setattr(cycle, "backlog_packets", lambda settings, library: next(left, (2, 0)))
    passes: list[str] = []

    def extract(args: Sequence[str]) -> object:
        passes.append(tag_of(args))
        spend(world, tag_of(args), 61 if len(passes) == 1 else 23)
        if len(passes) == 1:
            return 0, ok_extract()  # 第一遍收了尾
        raise Killed  # 第二遍被强停

    with pytest.raises(Killed):
        run(world.at(NOW).settings, Stages(extract=extract, write=(0, ok_write())), budget=400000)
    assert passes == [TAG, TAG]
    stages = normal()
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert budget_of(stages) == "200000"  # 同一个标签一共最多 40 万：不再另加两遍记上的 84
    assert any(UNCLOSED in line for line in said)


def test_unclosed_counts_on_every_day_it_may_spend_and_is_cleaned_after_two_days(world: World) -> None:
    def extract(args: Sequence[str]) -> int:
        spend(world, tag_of(args), 61, at="2031-03-04T00:10:00+08:00")  # 过了零点回来的那一次
        raise Killed

    with pytest.raises(Killed):
        run(world.at(datetime(2031, 3, 3, 23, 50, tzinfo=SHANGHAI)).settings, Stages(extract=extract), budget=600000)
    stages = normal()
    code, said = run(world.at(NOW).settings, stages, budget=600000)
    # 它最多能花 60 万，算进 3 号，也算进 4 号（最晚 4 号 04:10 还可能在花钱：零点以后在途的是 4 号花的，复审中等 1）：4 号用完了
    assert stages.names() == ["intake", "write"]
    assert any("上一回（标签 cycle-prod-20310303-235000）没收尾，按它最多能花的 600000 算进 2031-03-03 到 2031-03-04" in line
               for line in said)
    assert [(one["tag"], one["reported"]) for one in opened(world)] == [("cycle-prod-20310303-235000", True)]
    run(world.at(datetime(2031, 3, 5, 6, 30, tzinfo=SHANGHAI)).settings, normal())
    assert len(opened(world)) == 1  # until（4 号 04:10）还没过两天
    run(world.at(datetime(2031, 3, 6, 6, 30, tzinfo=SHANGHAI)).settings, normal())
    assert opened(world) == []  # 过了两天清掉


def test_unclosed_message_keeps_the_exit_code_meanings(world: World) -> None:
    with pytest.raises(Killed):
        run(world.at(NOW).settings, Stages(extract=killed_after(world, 61)), budget=400000)
    stages = Stages(extract=(4, {**ok_extract(), "stopped": "auth: 密钥不对"}), write=(0, ok_write()))
    code, said = run(world.at(EVENING).settings, stages, budget=400000)
    assert code == 4 and any(UNCLOSED in line for line in said)  # 4 还是 4，没收尾的那一句照样说


def test_no_paid_call_when_the_open_record_cannot_be_written(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(path: Path, records: object) -> None:
        raise PermissionError("编的：别的程序锁着")

    monkeypatch.setattr(cycle, "write_opened", broken, raising=False)
    stages = normal()
    code, said = run(world.at(NOW).settings, stages)
    assert code == 5 and stages.names() == ["intake"]  # 记不上“开了”就不抽：被强停时会少算


@pytest.mark.parametrize("content", [
    b'{"format": ',
    b"[]",
    json.dumps({"format": "javmem-cycle-open/1", "open": [{"tag": TAG}]}).encode("utf-8"),
], ids=["cut-short", "not-an-object", "record-missing-fields"])
def test_unreadable_open_record_changes_nothing(world: World, content: bytes) -> None:
    path = world.data / "logs" / "cycle-open.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    stages = Stages()
    with pytest.raises(ConfigError, match="没收尾"):
        run_cycle(make_args(), world.at(NOW).settings, out=lambda _: None, runner=stages)
    assert stages.calls == []
    assert path.read_bytes() == content  # 不去改它


def test_fake_round_keeps_no_open_record(world: World) -> None:
    assert run(world.at(NOW).settings, normal(), fake=True)[0] == 0
    assert not (world.data / "logs" / "cycle-open.json").exists()  # 假模型不花钱，没有要记的


# ---------- 低 8：停在今天还剩的那里，是今天的封顶 ----------


def test_stop_at_what_is_left_today_is_day_budget(world: World) -> None:
    spend(world, "cycle-prod-20310304-010000", 412345, at="2031-03-04T01:10:00+08:00")  # 今天别的一轮用了的
    stages = Stages(extract=(1, summary("budget", missing=3, budget=1)), write=waiting_write(3))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 0 and budget_of(stages) == "187655"  # 能花的是今天还剩的，比每回的 30 万小
    assert status(world)["last"]["stopped"] == "day_budget"  # type: ignore[index]
    assert any("停下的原因：今天的封顶到了" in line for line in said)
    assert not any("这一回的封顶到了" in line for line in said)


def test_stop_at_the_round_cap_is_still_budget(world: World) -> None:
    stages = Stages(extract=(1, summary("budget", missing=3, budget=1)), write=waiting_write(3))
    code, said = run(world.at(NOW).settings, stages)
    assert code == 0 and status(world)["last"]["stopped"] == "budget"  # type: ignore[index]
    assert any("停下的原因：这一回的封顶到了" in line for line in said)


def four_rounds_behind(world: World) -> list[str]:
    said: list[str] = []
    codes = []
    for day, hour in ((4, 6), (4, 18), (5, 6), (5, 18)):
        moment = datetime(2031, 3, day, hour, 30, tzinfo=SHANGHAI)
        stages = Stages(extract=(1, summary("budget", missing=3, budget=1)), write=waiting_write(3))
        code, said = run(world.at(moment).settings, stages)
        codes.append(code)
    assert codes == [0, 0, 0, 1]
    return said


def test_four_rounds_behind_at_the_day_cap_name_the_day_budget(world: World) -> None:
    for day in (4, 5):  # 每天都有别的一轮先用了 412345：能花的是今天还剩的 187655
        spend(world, f"cycle-test-203103{day:02d}-010000", 412345, at=f"2031-03-{day:02d}T01:10:00+08:00")
    said = four_rounds_behind(world)
    assert any("连着 4 回" in line and "今天的封顶到了 4 回" in line and "每天的封顶（--day-budget）太紧了" in line
               for line in said)
    assert not any("--budget）" in line for line in said)


def test_four_rounds_behind_at_the_round_cap_name_the_round_budget(world: World) -> None:
    said = four_rounds_behind(world)
    assert any("连着 4 回" in line and "每回的封顶（--budget）太紧了" in line for line in said)
    assert not any("--day-budget" in line for line in said)


def test_four_rounds_behind_at_both_caps_name_both(world: World) -> None:
    spend(world, "cycle-test-20310305-010000", 412345, at="2031-03-05T01:10:00+08:00")  # 只有 5 号的两回停在今天还剩的
    said = four_rounds_behind(world)
    assert any("这一回的封顶到了 2 回" in line and "今天的封顶到了 2 回" in line
               and "每回的封顶（--budget）、每天的封顶（--day-budget）太紧了" in line for line in said)


# ---------- 低 11：--fake 只给测试库、临时目录 ----------


@pytest.fixture
def temp_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把系统临时目录当成在别处：这个测试的数据目录就不在它底下了。"""
    elsewhere = tmp_path / "other-temp"
    elsewhere.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(elsewhere))
    return elsewhere


def test_fake_on_prod_outside_temp_is_refused(world: World, temp_elsewhere: Path) -> None:
    stages = normal()
    with pytest.raises(ConfigError, match="--fake"):
        run_cycle(make_args(fake=True), world.at(NOW).settings, out=lambda _: None, runner=stages)
    assert stages.calls == []
    assert not (world.data / ".cycle.lock").exists()  # 什么都没做


def test_fake_refusal_is_exit_2_with_the_reason(world: World, temp_elsewhere: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("JAVMEM_GRAPH_SYNC", "off")
    assert main(["cycle", "--library", "prod", "--budget", "300000", "--fake"]) == 2
    error = capsys.readouterr().err
    assert "--library test" in error and "临时目录" in error and "正式库" in error


def test_fake_is_fine_on_the_test_library_or_a_data_dir_in_temp(world: World, temp_elsewhere: Path) -> None:
    assert run(world.at(NOW).settings, normal(), fake=True, library="test")[0] == 0
    inside = dataclasses.replace(world.at(NOW).settings, data_dir=temp_elsewhere / "data")
    assert run(inside, normal(), fake=True)[0] == 0


def test_fake_follows_links_out_of_temp(world: World, temp_elsewhere: Path) -> None:
    """临时目录底下一个联接（别的系统是符号链接），指到临时目录外面的数据目录：照它真的在哪算。"""
    link = temp_elsewhere / "data-link"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(world.data), str(link))
    else:
        os.symlink(world.data, link, target_is_directory=True)
    settings = dataclasses.replace(world.at(NOW).settings, data_dir=link)
    stages = normal()
    with pytest.raises(ConfigError, match="--fake"):
        run_cycle(make_args(fake=True), settings, out=lambda _: None, runner=stages)
    assert stages.calls == []
