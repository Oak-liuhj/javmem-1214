"""隐式不变量第 4 块：锁的先后（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩：几条命令不会互相等死。以前没写在任何地方（体检时是从代码里抄出来的），这里写下来：

    ORDER（总的先后）：计划任务 → 暂存 → 一轮 → 支线 → 收件 → 写账 → 主图 → 结果库 → 软变化 → 问答日志 → 问答日志清单 → 向量服务

- 拿锁一律是“试一下，拿不到就让开”（系统那一层只用不等的拿法）；要等的（备份等三把、撤回等问答日志、抽取等向量服务）是
  命令自己隔一会儿再试一次，有到点的时候。
- 拿着一把锁再去拿另一把，后拿的一定排在 ORDER 里更后面。唯一的例外写在 EXCEPTIONS 里：抽取拿着结果库“试一下”写账
  （把几个包改回排队），拿不到就算了，不再试。
- 往账本里写，手上一定拿着收件锁或者写账的锁。
- 命令做完，拿过的锁都放了。

为什么这就证了“不会等死”：要等成一圈，得有人拿着排在后面的锁去等排在前面的锁；上面第二条说没有（例外那一处不等）。

怎么证：跑真命令。在系统那一层（msvcrt.locking、fcntl.flock）和 sqlite3 连接那一层记下每一次拿锁、放锁、写账本
（tests/invariants/inv_locks.py），在一个小世界里把 15 条命令各跑一遍，逐条核上面几条；每条命令真拿了哪几把、什么先后，
钉在 EXPECTED 里，以后加锁、改先后，这里先红，改的人顺手把单子改了。
没走到的（主图要 Neo4j、软变化要先有候选、支线要 Graphiti、一轮和对调是起子进程的、计划任务）照体检的附一，不在这里核；
它们的锁在 ORDER 里也有位置，认得出名字。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import share_world
from inv_locks import Event, recording
from test_write import day_packet

from javmem.interfaces.commands.cli import main

ORDER = ("计划任务", "暂存", "一轮", "支线", "收件", "写账", "主图", "结果库", "软变化", "问答日志", "问答日志清单", "向量服务")
EXCEPTIONS = {("抽取", "结果库", "写账")}  # 命令、拿着的、试一下的（拿不到就算了）

# 每条命令拿到锁的先后（只记拿到的，按时间）。照 12-15 在真命令上量的写；和体检附一的表对过（附一里“主图”那几处要 Neo4j，
# 这里没走到）
EXPECTED: dict[str, list[str]] = {
    "收件": ["收件"],
    "抽取": ["结果库"],
    "写账": ["写账"],
    "冻结": ["收件", "写账"],
    "看待确认": [],
    "巡检": ["收件"],
    "巡检标看过了": ["收件"],
    "备份": ["暂存", "收件", "写账", "结果库"],
    "查询": ["问答日志", "问答日志清单"],
    "共享": ["收件", "写账"],
    "收回共享": ["收件", "写账", "结果库", "问答日志清单", "问答日志", "收件", "写账"],  # 先整套撤回小包、放开，再拿一遍记收回
    "撤回": ["收件", "写账", "结果库", "问答日志清单", "问答日志"],
    "解除撤回": ["收件", "写账"],
    "再撤回": ["收件", "写账", "结果库", "问答日志清单", "问答日志"],
    # 删完放开，再拿一遍跟着删共享的，再拿一遍抹明说才放清单里的字（D387 ①）
    "彻底删除": ["收件", "写账", "结果库", "问答日志清单", "问答日志", "收件", "写账", "收件", "写账"],
}


def rank(name: str) -> int:
    return ORDER.index(name)


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[object, list[Event]]]:
    """点名共享那个小世界（两包写好账，几种身份），再投两包，把 15 条命令照先后各跑一遍，每条记下拿锁、放锁、写账本。"""
    import os

    monkeypatch = pytest.MonkeyPatch()
    tmp_path = tmp_path_factory.mktemp("locks")
    runs: dict[str, tuple[object, list[Event]]] = {}
    try:
        for name in [one for one in os.environ if one.startswith("JAVMEM_")]:  # 比每条测试的 clean_env 先跑
            monkeypatch.delenv(name)
        world = share_world.build(tmp_path, monkeypatch)
        monkeypatch.setenv("JAVMEM_TIMEZONE", "+08:00")

        def run(name: str, *args: str) -> str:
            import contextlib
            import io

            out = io.StringIO()
            with recording() as recorder, contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                try:
                    result: object = main(list(args))
                except SystemExit as error:
                    result = error.code
            runs[name] = (result, recorder.events)
            return out.getvalue()

        world.drop("inbox/desk-bot", day_packet("2031-03-07", "我：样品 3 箱今天到了。", "我：样品 5 号送去检测。"))
        world.drop("inbox/desk-bot", day_packet("2031-03-08", "我：检测排在 12 号。", "我：报告出来再定价。"))
        run("收件", "intake")
        run("抽取", "extract", "--library", "prod", "--fake")
        run("写账", "write", "--library", "prod", "--fake", "--fake-embeddings")
        sample = world.rows("SELECT fact_id FROM facts WHERE content LIKE '%样品%' ORDER BY fact_id LIMIT 1")[0]["fact_id"]
        run("冻结", "freeze", "--library", "prod", "--fact", sample)
        run("看待确认", "review", "--library", "prod")
        run("巡检", "patrol")
        run("巡检标看过了", "patrol", "--ack-kind", "inbox_stuck")
        run("备份", "backup", "--to", str(tmp_path / "staging"))
        monkeypatch.setenv("JAVMEM_CALLER", "owner-console")
        monkeypatch.setenv("JAVMEM_QUERY_LOG", "logs/query-log.jsonl")
        run("查询", "query", "raw_search", json.dumps({"query": "样品"}))
        origin = share_world.fact_of(world, "工作单位", "business")
        card = json.loads(main_json("share", "--library", "prod", "--fact", origin, "--json"))
        run("共享", "share", "--library", "prod", "--fact", origin, "--yes", "--confirm", card["fingerprint"])
        run("收回共享", "share", "--library", "prod", "--undo", "1")
        packet = "2031-03-07_2330_desk-bot"
        run("撤回", "withdraw", "--library", "prod", "--packet", packet)
        run("解除撤回", "withdraw", "--library", "prod", "--packet", packet, "--undo")
        run("再撤回", "withdraw", "--library", "prod", "--packet", packet)
        run("彻底删除", "purge", "--library", "prod", "--packet", packet, "--yes")
    finally:
        monkeypatch.undo()
    return runs


def main_json(*args: str) -> str:
    """不记锁地跑一条命令，回它打出来的字（JSON）。"""
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        main(list(args))
    return out.getvalue()


def test_every_command_ran_and_succeeded(recorded: dict[str, tuple[object, list[Event]]]) -> None:
    """15 条命令都跑完了（巡检有提醒时回 1，也算跑完）：不然下面几条核的是空的。"""
    assert set(recorded) == set(EXPECTED)
    bad = {name: result for name, (result, _) in recorded.items() if result not in (0, 1) or name != "巡检" and result != 0}
    assert not bad, bad


def test_every_lock_has_a_name_and_only_tries(recorded: dict[str, tuple[object, list[Event]]]) -> None:
    """拿的每一把锁都认得出（在 ORDER 里）；系统那一层没有一处用“拿不到就一直等”的拿法。"""
    problems = [f"{command}：{event.kind} {event.name}" for command, (_, events) in recorded.items() for event in events
                if event.kind == "block" or event.kind in ("take", "busy", "give") and event.name not in ORDER]
    assert not problems, problems


def test_locks_are_taken_in_the_one_order(recorded: dict[str, tuple[object, list[Event]]]) -> None:
    """拿着一把再拿另一把，后拿的排在后面（例外只有 EXCEPTIONS 那一处）。拿不到（busy）的不算：试一下就让开。"""
    problems = []
    for command, (_, events) in recorded.items():
        for event in events:
            if event.kind != "take":
                continue
            for held in event.held:
                if rank(held) >= rank(event.name) and (command, held, event.name) not in EXCEPTIONS:
                    problems.append(f"{command}：拿着{held}去拿{event.name}")
    assert not problems, problems


def test_ledger_writes_hold_the_intake_or_write_lock(recorded: dict[str, tuple[object, list[Event]]]) -> None:
    """往账本写的每一次（提交、事务外直接写的一句），手上都拿着收件锁或者写账的锁。"""
    problems = sorted({f"{command}：写账本时拿着的是 {event.held or '（什么都没拿）'}" for command, (_, events) in recorded.items()
                       for event in events if event.kind == "write" and not {"收件", "写账"} & set(event.held)})
    assert not problems, problems


def test_every_lock_is_given_back(recorded: dict[str, tuple[object, list[Event]]]) -> None:
    """命令做完，拿到的锁都放了：拿到几次就放几次。"""
    problems = []
    for command, (_, events) in recorded.items():
        taken = [event.name for event in events if event.kind == "take"]
        given = [event.name for event in events if event.kind == "give"]
        if sorted(taken) != sorted(given):
            problems.append(f"{command}：拿了 {taken}，放了 {given}")
    assert not problems, problems


def test_each_command_takes_what_the_list_says(recorded: dict[str, tuple[object, list[Event]]]) -> None:
    """每条命令真拿了哪几把、什么先后，和 EXPECTED 一样。改了锁的，改这张单子（先对一遍 ORDER）。"""
    found = {command: [event.name for event in events if event.kind == "take"] for command, (_, events) in recorded.items()}
    assert found == EXPECTED


# ---------- 认人认事：合并卡片、合并（体检 B12 说合并卡片什么锁都不拿却往账本写） ----------

def record(name: str, runs: dict[str, tuple[object, list[Event]]], *args: str) -> None:
    import contextlib
    import io

    with recording() as recorder, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            result: object = main(list(args))
        except SystemExit as error:
            result = error.code
    runs[name] = (result, recorder.events)


@pytest.fixture
def merge_runs(world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[object, list[Event]]]:
    """test_merging 的小世界（一个人两种写法），配上别名表，跑合并卡片（假模型）、合并。"""
    from test_merging import LEXICON_TEXT, deliver_all, proposal_of

    deliver_all(world)
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text(LEXICON_TEXT, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    proposal = proposal_of(world, path, "柏庭舟")
    runs: dict[str, tuple[object, list[Event]]] = {}
    record("合并卡片", runs, "entities", "--library", "prod", "--show", proposal, "--fake")
    record("合并实体", runs, "entities", "--library", "prod", "--merge", proposal, "--note", "测试")
    return runs


MERGE_EXPECTED = {"合并卡片": ["收件", "写账"], "合并实体": ["收件", "写账"]}


def test_merging_takes_locks_in_order_and_gives_them_back(merge_runs) -> None:
    """合并卡片、合并：都跑完了；拿锁照 ORDER；拿了的都放了；拿的先后和 MERGE_EXPECTED 一样。"""
    assert {name: result for name, (result, _) in merge_runs.items()} == {"合并卡片": 0, "合并实体": 0}
    for command, (_, events) in merge_runs.items():
        taken = [event.name for event in events if event.kind == "take"]
        assert taken == MERGE_EXPECTED[command], command
        assert sorted(taken) == sorted(event.name for event in events if event.kind == "give"), command
        assert all(rank(held) < rank(event.name) for event in events if event.kind == "take" for held in event.held), command
        assert not [event for event in events if event.kind == "block"], command


def test_merge_writes_hold_the_intake_or_write_lock(merge_runs) -> None:
    """合并：往账本写的时候拿着收件锁、写账的锁。"""
    _, events = merge_runs["合并实体"]
    assert [event.held for event in events if event.kind == "write"]
    assert all({"收件", "写账"} & set(event.held) for event in events if event.kind == "write")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-4-1（体检 B12 的根子）：合并卡片（entities --show）把模型的看法写进账本时什么锁都没拿，"
                                       "写完才去拿收件、写账两把。等模型的那一会儿另一边彻底删除了，照原话写的理由会写回来。"
                                       "见《隐式不变量-找到的反例》")
def test_merge_card_writes_hold_the_intake_or_write_lock(merge_runs) -> None:
    _, events = merge_runs["合并卡片"]
    assert all({"收件", "写账"} & set(event.held) for event in events if event.kind == "write")
