"""隐式不变量第 5 块：一轮的封顶和断点（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩（体检规09、规10、规29，巡检笔记 I6）：
- 抽取停在哪（被杀、断电），下一回都接得上：不丢窗口，最后账和没断过的一样；
- 结果存下了的窗口，以后不再花钱调一回；
- 封顶：一回抽取用的 token 不超过 --budget（留的是“输入的估计加一次最多的输出”，所以不会冲过去）。几回加起来也不超，
  靠的是 token 账（记账里已经有的也算）；假模型不写 token 账，这一半这里没走到，要真模型那一路；
- 一轮的退出码：各段的退出码不在 0 到 5 的当 5；碰上 2、3、5 当场停、回头一个；只有一处例外：抽取跑过了（可能花了钱）
  再碰上写账忙，不停、隔一会儿再试，一直忙的报“有要看的”（1，抽取报过 4 的照 4）——花过钱的轮不说“忙”（3），说 3 会让
  计划任务整轮重跑、多给一份预算。

怎么证：
- 抽取：4 个包（每包一个窗口）收好，跑真的 `javmem extract --fake`。在最底下数“动作”（开文件写——token 账是追加写的——、
  建目录、改名、结果库和账本的提交），和第 8 块用的是同一个数法；每个动作前断一回，像进程死了一样关掉开着的文件和库，再照常抽、
  写账，和没断过的比：每个窗口都有结果，账（事实、证据）一样；死的时候已经存下结果的窗口，接着抽时不再调（调一次在结果库的
  calls 里记一行，照它数），一个窗口最多调两回。封顶：几种预算各跑到停，再跑一遍，每一回用的不超过预算，存过结果的窗口
  不再调；深的那一档每种预算再在每个动作前断一回。
- 退出码：拿假的“跑命令的”（tests/test_cycle.py 的 Stages），收件、抽取（花没花钱）、写账各段的退出码全排，跑真的
  run_cycle，对照上面那几条。
"""

from __future__ import annotations

import csv
import itertools
import shutil
import sqlite3
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from inv_scope import FULL
from test_inv_intake_powercut import MOMENT, PowerCut, counted
from test_write import day_packet

from javmem.interfaces.commands.cli import main

DAYS = ("2031-03-07", "2031-03-08", "2031-03-09", "2031-03-10") if FULL else ("2031-03-07", "2031-03-08")  # 平时两包


@pytest.fixture
def stocked(world: World) -> World:
    """几个包收好（每包一个窗口，每个窗口里两句带数的话；平时 2 包、深的那一档 4 包），还没抽。"""
    for number, day in enumerate(DAYS):
        world.drop("inbox/desk-bot", day_packet(day, f"我：第 {number + 1} 批样品 {number + 3} 箱到了。", f"我：编号 {number + 7} 的那箱先放着。"))
    world.intake()
    return world


def tokens(data: Path) -> list[dict[str, object]]:
    """结果库里记的每一次调模型（假模型不写 token 账，调一次照样在结果库的 calls 里记一行）。"""
    path = data / "l3" / "l3.db"
    if not path.exists():
        return []
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(
            "SELECT run_id, window_id, status, input_tokens, output_tokens FROM calls ORDER BY call_id")]
    finally:
        conn.close()


def stored(data: Path) -> dict[str, str]:
    """结果库里每个窗口存下的结果（窗口 → 缓存键）。"""
    path = data / "l3" / "l3.db"
    if not path.exists():
        return {}
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return {row[0]: row[1] for row in conn.execute(
            "SELECT w.window_id, w.cache_key FROM windows w JOIN results r ON r.cache_key = w.cache_key")}
    finally:
        conn.close()


def facts(world: World) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(f"{world.settings.library('prod').db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return sorted(conn.execute("SELECT f.content, f.status, e.packet_id, e.sentence_id FROM facts f"
                                   " JOIN evidence e ON e.fact_id = f.fact_id").fetchall())
    finally:
        conn.close()


def extract(*extra: str) -> object:
    try:
        return main(["extract", "--library", "prod", "--fake", *extra])
    except SystemExit as error:
        return error.code


def write() -> object:
    return main(["write", "--library", "prod", "--fake", "--fake-embeddings"])


COPIES = itertools.count(1)


def copy(world: World, root: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> World:
    """拷一份数据目录（名字带个序号：Windows 上前一份有时删不干净，不拿同一个名字再拷）。"""
    target = root / f"{name}-{next(COPIES)}"
    shutil.copytree(world.data, target)
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(target))
    return World(target, replace(world.settings, data_dir=target)).at(MOMENT)


def cut_points(world: World, root: Path, monkeypatch: pytest.MonkeyPatch, *extra: str) -> int:
    """没断过的一回抽取有几个动作。"""
    probe = copy(world, root, "probe", monkeypatch)
    with counted(None) as cutter:
        extract(*extra)
    shutil.rmtree(probe.data, ignore_errors=True)
    return cutter.count


def killed_at(world: World, root: Path, monkeypatch: pytest.MonkeyPatch, first: int, *extra: str) -> World:
    """拷一份，抽取断在第 first 个动作以前（进程死了），回这一份。"""
    target = copy(world, root, f"cut-{first}", monkeypatch)
    with counted(first) as cutter:
        try:
            extract(*extra)
        except PowerCut:
            pass
        cutter.die()
    return target


def test_extraction_cut_anywhere_resumes_without_losing_or_paying_twice(stocked: World, tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    clean = copy(stocked, tmp_path, "clean", monkeypatch)
    assert extract() == 0 and write() == 0
    want_facts, want_windows = facts(clean), set(stored(clean.data))
    assert len(want_windows) == len(DAYS) and len(want_facts) >= len(DAYS), "没抽出东西，这一回什么都没证"
    total = cut_points(stocked, tmp_path, monkeypatch)
    assert total > len(DAYS)
    problems = []
    for first in range(1, total + 1):
        world = killed_at(stocked, tmp_path, monkeypatch, first)
        kept = set(stored(world.data))  # 死的时候已经存下结果的窗口
        before = Counter(row["window_id"] for row in tokens(world.data))
        assert extract() == 0 and write() == 0
        again = Counter(row["window_id"] for row in tokens(world.data)) - before
        if set(again) & kept:
            problems.append(f"断在第 {first} 个动作：存过结果的窗口又调了 {sorted(set(again) & kept)}")
        got = stored(world.data)
        if set(got) != want_windows:
            problems.append(f"断在第 {first} 个动作：窗口 {sorted(want_windows - set(got))} 没结果")
        if facts(world) != want_facts:
            problems.append(f"断在第 {first} 个动作：账和没断过的不一样")
        per_window = Counter(row["window_id"] for row in tokens(world.data))
        twice = [window for window, n in per_window.items() if n > 1]
        if any(n > 2 for n in per_window.values()) or len(twice) > 1:
            problems.append(f"断在第 {first} 个动作：重调了 {dict(per_window)}")
        shutil.rmtree(world.data, ignore_errors=True)
    assert not problems, problems[:5]


def budgets(per_call: int) -> list[int]:
    """几种预算：不够一次、刚够一次、一次半、两次、三次多、够全部。"""
    return [per_call // 2, per_call, per_call * 3 // 2, per_call * 2, per_call * 3 + 1, per_call * (len(DAYS) + 1)]


def reservation(world: World, root: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    """一次调用要留多少（输入的估计加一次最多的输出）：二分着试预算，刚好能抽成一个窗口的那个数（误差 500 以内）。"""
    def enough(budget: int) -> bool:
        probe = copy(world, root, f"budget-{budget}", monkeypatch)
        extract("--budget", str(budget), "--tag", "inv-budget")
        done = bool(stored(probe.data))
        shutil.rmtree(probe.data, ignore_errors=True)
        return done

    low, high = 0, 400_000
    assert enough(high), "预算给到 400000 也一个窗口都抽不成"
    while high - low > 500:
        middle = (low + high) // 2
        low, high = (low, middle) if enough(middle) else (middle, high)
    return high


def test_budget_holds_in_each_run_and_stored_windows_are_not_redone(stocked: World, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """几种预算：跑到停，再跑一遍，每一回用的 token（结果库 calls 里那一回的几行加起来）不超过预算；存过结果的窗口
    第二遍不再调；预算够全部的，两遍以后每个窗口都有结果。深的那一档每种预算第一遍再在每个动作前断一回。"""
    per_call = reservation(stocked, tmp_path, monkeypatch)
    problems = []
    for budget in budgets(per_call):
        cuts: list[int | None] = [None]
        if FULL:
            cuts += list(range(1, cut_points(stocked, tmp_path, monkeypatch, "--budget", str(budget), "--tag", "inv") + 1))
        for first in cuts:
            if first is None:
                world = copy(stocked, tmp_path, f"b{budget}", monkeypatch)
                extract("--budget", str(budget), "--tag", "inv")
            else:
                world = killed_at(stocked, tmp_path, monkeypatch, first, "--budget", str(budget), "--tag", "inv")
            before = Counter(row["window_id"] for row in tokens(world.data))
            done_before = set(stored(world.data))
            extract("--budget", str(budget), "--tag", "inv")
            used = Counter()
            for row in tokens(world.data):
                used[row["run_id"]] += int(row["input_tokens"] or 0) + int(row["output_tokens"] or 0)
            if any(n > budget for n in used.values()):
                problems.append(f"预算 {budget}（断在 {first}）：一回里用了 {max(used.values())}")
            again = Counter(row["window_id"] for row in tokens(world.data)) - before
            if set(again) & done_before:
                problems.append(f"预算 {budget}（断在 {first}）：存过结果的窗口又调了 {sorted(set(again) & done_before)}")
            if budget >= per_call * len(DAYS) and len(stored(world.data)) != len(DAYS):
                problems.append(f"预算 {budget}（断在 {first}）：够全部的预算，两遍以后还有窗口没结果")
            shutil.rmtree(world.data, ignore_errors=True)
    assert not problems, problems[:5]


# ---------- 一轮的退出码 ----------

STAGE_CODES = (0, 1, 2, 3, 4, 5, 6)


def cycle_cases() -> Iterator[tuple[int, int, bool, int]]:
    """收件、抽取、抽取花没花钱、写账的退出码。平时：每段的每个码配上别的段的 0、3；深的那一档全排。"""
    if FULL:
        yield from itertools.product(STAGE_CODES, STAGE_CODES, (False, True), STAGE_CODES)
        return
    seen = set()
    for intake, extract_code, spent, write_code in itertools.product(STAGE_CODES, STAGE_CODES, (False, True), STAGE_CODES):
        plain = sum(code not in (0, 3) for code in (intake, extract_code, write_code))
        if plain <= 1 and (intake, extract_code, spent, write_code) not in seen:
            seen.add((intake, extract_code, spent, write_code))
            yield intake, extract_code, spent, write_code


def test_cycle_exit_codes(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """忙了隔一会儿再试的那一等换成不等（cycle.pause 的说明叫测试这么换），退出码照最后那一回的算。"""
    import test_cycle

    from javmem.application.operations import cycle
    from javmem.application.operations.cycle import run_cycle

    waits: list[float] = []
    monkeypatch.setattr(cycle, "pause", waits.append)
    settings = world.at(test_cycle.NOW).settings
    problems = []
    for intake, extract_code, spent, write_code in cycle_cases():
        summary = test_cycle.ok_extract() if spent else test_cycle.ok_extract(done=0)
        stages = test_cycle.Stages(intake=intake, extract=(extract_code, summary), write=(write_code, test_cycle.ok_write()))
        code = run_cycle(test_cycle.make_args(), settings, out=lambda _: None, runner=stages)
        names = [name for name in stages.names() if name in ("intake", "extract", "write")]
        case = f"收件 {intake}、抽取 {extract_code}{'（花了钱）' if spent else ''}、写账 {write_code} → {code}，跑了 {names}"
        if code not in range(6):
            problems.append(f"退出码出了 0 到 5：{case}")
        stops = [(name, value) for name, value in (("intake", intake), ("extract", extract_code), ("write", write_code))
                 if name in names and (value in (2, 3, 5) or value not in range(6))]
        if stops and stops[0] == ("write", 3) and "extract" in names:
            # 抽取跑过了（可能花了钱）再碰上写账忙：不当场停、不说忙，隔一会儿再试；一直忙的，照“有要看的”报（抽取报过 4 的照 4）
            if names.count("write") < 2:
                problems.append(f"抽取以后写账忙，没再试：{case}")
            if code != (4 if extract_code == 4 else 1):
                problems.append(f"抽取以后写账一直忙，报的不是“有要看的”：{case}")
        elif stops:
            name, value = stops[0]
            expected = 5 if value not in range(6) else value
            if names[-1] != name:
                problems.append(f"碰上 {value} 没当场停：{case}")
            if code != expected:
                problems.append(f"停下回的不是头一个：{case}")
        if code == 3 and spent and "extract" in names and extract_code == 0:
            problems.append(f"花过钱的轮说“忙”：{case}")
    assert not problems, f"{len(problems)} 处，头几处：{problems[:6]}"
