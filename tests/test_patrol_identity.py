"""巡检盯着身份防冒充留下的痕（H3.5 丁，12-09）：

- see_all_used：看全部的身份（身份配置里 partitions 写 "*" 的）最近被用了；
- query_refused：最近有查询被拒（javmem 自己的 logs/query-denied.log，加上仓库外的小程序记在 logs/*-refused.jsonl 里的）；
- watched_file_changed：JAVMEM_WATCH_FILES 盯着的文件（身份表、启动器这些“门”）跟记下的底数对不上。

只报身份、错误码、次数、时刻、文件名和指纹，不抄问话、不抄文件内容。巡检只读，底数只在 --ack 时记。
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World

from javmem.application.operations.patrol import AckError, PatrolItem, acknowledge, patrol_report, run_patrol
from javmem.application.query.qalog import FORMAT
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings
from javmem.shared.runtime.timeutil import iso

NOW = datetime(2031, 3, 7, 8, 45, tzinfo=SHANGHAI)
QUESTION = "编的问话：不该出现在巡检里"


def logs_of(world: World) -> Path:
    path = world.settings.logs_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


def query_row(caller: str, at: datetime, **more: object) -> str:
    row: dict[str, object] = {"format": FORMAT, "time": iso(at), "caller": caller, "tool": "memory_search",
                              "library": "prod", "arguments": {"query": QUESTION}, "ok": True}
    row.update(more)
    return json.dumps(row, ensure_ascii=False)


def write_lines(path: Path, lines: list[str]) -> None:
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def found(world: World, kind: str, at: datetime = NOW) -> list[PatrolItem]:
    return [item for item in run_patrol(world.at(at).settings) if item.kind == kind]


# ========== 看全部的身份被用了 ==========


def test_see_all_identity_used_in_the_window_is_reported(world: World) -> None:
    """最近 stale_hours（默认 26 小时）里，看全部的身份在哪一本问答日志里查过，就报：几次、最近一次。
    logs/ 底下每一本问答日志都算（Bot 的那本、管理查询的那本）；窗口外的、只看几个区的身份、坏了的行都不算。"""
    logs = logs_of(world)
    write_lines(logs / "query-log.jsonl", [
        query_row("owner-console", NOW - timedelta(hours=30)),  # 窗口外
        query_row("owner-console", NOW - timedelta(hours=3)),
        query_row("desk-bot", NOW - timedelta(hours=2)),  # 只看几个区
        "{坏了的一行",
        query_row("owner-console", NOW - timedelta(hours=1)),
        query_row("owner-console", NOW + timedelta(hours=1)),  # 巡检这一刻以后的不算（恢复时把钟拨回备份那一刻）
    ])
    write_lines(logs / "query-log-admin.jsonl", [query_row("owner-console", NOW - timedelta(minutes=5))])
    (item,) = found(world, "see_all_used")
    assert item.library is None and item.ref is None  # 是现在的样子，不能标
    assert item.stats == {"caller": "owner-console", "count": 3, "last_at": iso(NOW - timedelta(minutes=5)),
                          "hours": 26.0}
    assert "owner-console" in item.message and "3 次" in item.message and "26 小时" in item.message
    assert QUESTION not in json.dumps(item.to_dict(), ensure_ascii=False)
    assert found(world, "see_all_used", at=NOW + timedelta(hours=28)) == []  # 过了窗口就不报（最晚那一行是 NOW 后 1 小时）


def test_no_see_all_use_means_nothing_to_report(world: World) -> None:
    write_lines(logs_of(world) / "query-log.jsonl", [query_row("desk-bot", NOW - timedelta(hours=1))])
    (logs_of(world) / "other.jsonl").write_text(query_row("owner-console", NOW)[1:] + "\n", encoding="utf-8")  # 不是问答日志的样子
    assert found(world, "see_all_used") == []


def test_an_unreadable_access_file_skips_the_see_all_check(world: World) -> None:
    """身份配置读不了：认不出哪个身份看全部，这一样这回没看（checks_skipped，access_unreadable）；窗口里没人查过就不提。"""
    assert world.settings.access_file is not None
    world.settings.access_file.write_text("identities: [坏了", encoding="utf-8")
    report = patrol_report(world.at(NOW).settings)
    assert [item for item in report.skipped if item.reason == "access_unreadable"] == []
    write_lines(logs_of(world) / "query-log.jsonl", [query_row("owner-console", NOW - timedelta(hours=1))])
    report = patrol_report(world.at(NOW).settings)
    assert [item for item in report.items if item.kind == "see_all_used"] == []
    (skipped,) = [item for item in report.skipped if item.reason == "access_unreadable"]
    assert skipped.kind == "checks_skipped" and skipped.skipped == ("see_all_used",)


# ========== 查询被拒 ==========


def test_refusals_in_the_window_are_counted_without_their_text(world: World) -> None:
    """javmem 自己的被拒日志和 logs/*-refused.jsonl 都数：最近 stale_hours 里，谁、为什么、记在哪一本，各几次。
    谁、为什么不像身份名、错误码的（太长、带空格）记成“?”：日志里混进来的字不抄。"""
    logs = logs_of(world)
    write_lines(logs / "query-denied.log", [
        json.dumps({"time": iso(NOW - timedelta(hours=40)), "caller": "old-bot", "tool": "memory_search",
                    "code": "unknown_identity"}),
        json.dumps({"time": iso(NOW - timedelta(hours=2)), "caller": "trial-bot", "tool": "memory_search",
                    "code": "forbidden"}),
        json.dumps({"time": iso(NOW - timedelta(hours=1)), "caller": "trial-bot", "tool": "raw_search",
                    "code": "forbidden"}),
        "not json",
    ])
    write_lines(logs / "ask-refused.jsonl", [
        json.dumps({"time": iso(NOW - timedelta(hours=3)), "identity": "books-bot", "reason": "identity_mismatch",
                    "bot": "desk-bot", "conversation": None, "message": "编的拒绝说明"}, ensure_ascii=False),
        json.dumps({"time": iso(NOW - timedelta(hours=3)), "identity": "编的 问话 混进来", "reason": "x" * 100},
                   ensure_ascii=False),
    ])
    (item,) = found(world, "query_refused")
    assert item.library is None and item.ref is None
    assert item.stats["total"] == 4 and item.stats["hours"] == 26.0
    by = {(one["who"], one["why"], one["log"]): one["count"] for one in item.stats["by"]}
    assert by == {("trial-bot", "forbidden", "query-denied.log"): 2,
                  ("books-bot", "identity_mismatch", "ask-refused.jsonl"): 1,
                  ("?", "?", "ask-refused.jsonl"): 1}
    assert "4 次" in item.message and "trial-bot" in item.message
    text = json.dumps(item.to_dict(), ensure_ascii=False)
    assert "编的拒绝说明" not in text and "编的 问话" not in text and "old-bot" not in text


def test_no_refusals_means_nothing_to_report(world: World) -> None:
    assert found(world, "query_refused") == []
    write_lines(logs_of(world) / "query-denied.log", [
        json.dumps({"time": iso(NOW - timedelta(hours=40)), "caller": "old-bot", "tool": "memory_search",
                    "code": "unknown_identity"}),
    ])
    assert found(world, "query_refused") == []


# ========== 盯着的文件变了 ==========


@pytest.fixture
def watched(world: World, tmp_path: Path) -> tuple[World, Path, Path]:
    doors = tmp_path / "doors"
    doors.mkdir()
    door_a, door_b = doors / "ask.json", doors / "access.yaml"
    door_a.write_text('{"编的": 1}', encoding="utf-8")
    door_b.write_text("identities: {}\n", encoding="utf-8")
    settings = replace(world.settings, watch_files=(door_a.resolve(), door_b.resolve()))
    return replace(world, settings=settings), door_a.resolve(), door_b.resolve()


def baseline(world: World) -> Path:
    return world.settings.logs_dir / "watch-baseline.json"


def test_watched_files_start_without_a_baseline_and_ack_records_it(watched: tuple[World, Path, Path]) -> None:
    """头一回：每个盯着的文件报“还没记过底数”；巡检只读，不自己记；--ack-kind 照报的样子记下来，以后不再报。"""
    world, door_a, door_b = watched
    items = found(world, "watched_file_changed")
    assert sorted(item.stats["path"] for item in items) == sorted([str(door_a), str(door_b)])
    assert all("还没记过底数" in item.message and str(item.ref).startswith("watch/") for item in items)
    assert all(item.stats["before"] is None and len(item.stats["now"]) == 64 for item in items)
    assert not baseline(world).exists()  # 巡检只读
    marked = acknowledge(world.at(NOW).settings, kinds=["watched_file_changed"])
    assert sorted(marked) == sorted(str(item.ref) for item in items)
    assert json.loads(baseline(world).read_text(encoding="utf-8"))["format"] == "javmem-watch-baseline/1"
    assert found(world, "watched_file_changed") == []


def test_a_changed_or_missing_watched_file_is_reported_until_acked(watched: tuple[World, Path, Path]) -> None:
    world, door_a, door_b = watched
    acknowledge(world.at(NOW).settings, kinds=["watched_file_changed"])
    door_a.write_text('{"编的": 2}', encoding="utf-8")
    (item,) = found(world, "watched_file_changed")
    assert item.stats["path"] == str(door_a) and "变了" in item.message and "ask.json" in item.message
    assert item.stats["before"] != item.stats["now"]
    assert "编的" not in json.dumps(item.to_dict(), ensure_ascii=False)  # 不抄文件内容
    assert acknowledge(world.at(NOW).settings, refs=[str(item.ref)]) == [item.ref]
    assert found(world, "watched_file_changed") == []

    door_b.unlink()
    (item,) = found(world, "watched_file_changed")
    assert "不见了" in item.message and item.stats["now"] is None
    acknowledge(world.at(NOW).settings, refs=[str(item.ref)])
    assert found(world, "watched_file_changed") == []

    door_b.write_text("identities: {}\n", encoding="utf-8")
    (item,) = found(world, "watched_file_changed")
    assert "又有了" in item.message and item.stats["before"] is None


def test_a_broken_baseline_reports_every_watched_file_again(watched: tuple[World, Path, Path]) -> None:
    """底数文件读不了（被改坏了）：每个盯着的文件都照“还没记过底数”报，说底数读不了；标了重记。"""
    world, _, _ = watched
    acknowledge(world.at(NOW).settings, kinds=["watched_file_changed"])
    baseline(world).write_text("{坏了", encoding="utf-8")
    items = found(world, "watched_file_changed")
    assert len(items) == 2 and all("底数读不了" in item.message for item in items)
    acknowledge(world.at(NOW).settings, kinds=["watched_file_changed"])
    assert found(world, "watched_file_changed") == []


def test_acking_an_unknown_watch_ref_writes_nothing(watched: tuple[World, Path, Path]) -> None:
    world, _, _ = watched
    with pytest.raises(AckError):
        acknowledge(world.at(NOW).settings, refs=["watch/0000000000"])
    assert not baseline(world).exists()


def test_nothing_watched_means_no_watch_items(world: World) -> None:
    assert found(world, "watched_file_changed") == []


def test_watch_files_setting(tmp_path: Path) -> None:
    """JAVMEM_WATCH_FILES：绝对路径，用 ; 隔开，重复的算一个。写错的段不报配置错误（别的命令照跑，审查 #4），记下来给巡检报。"""
    door_a, door_b = tmp_path / "a.txt", tmp_path / "b.txt"
    settings = Settings.from_env({"JAVMEM_WATCH_FILES": f" {door_a} ; {door_b};;{door_a} "})
    assert settings.watch_files == (door_a.resolve(), door_b.resolve()) and settings.watch_problems == ()
    assert Settings.from_env({}).watch_files == ()
    settings = Settings.from_env({"JAVMEM_WATCH_FILES": f"relative/x.txt;{door_a};\"{door_b}\""})
    assert settings.watch_files == (door_a.resolve(),)
    assert len(settings.watch_problems) == 2 and "第 1 段" in settings.watch_problems[0]
    many = ";".join(str(tmp_path / f"{n}.txt") for n in range(70))
    settings = Settings.from_env({"JAVMEM_WATCH_FILES": many})
    assert len(settings.watch_files) == 64 and "64" in settings.watch_problems[0]


def test_a_bad_watch_setting_is_a_patrol_item_not_a_stop(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """写错了（比如路径带着引号贴进来）：收件这些命令照跑，巡检报 watch_files_unreadable（是现在的样子，不能标）。"""
    monkeypatch.setenv("JAVMEM_WATCH_FILES", r'"Q:\made-up\bin\ask.json"')
    assert main(["intake"]) != 2
    settings = Settings.from_env()
    (item,) = [item for item in run_patrol(settings) if item.kind == "watch_files_unreadable"]
    assert item.ref is None and "第 1 段" in item.message


def test_ack_refuses_a_report_whose_file_changed_again(watched: tuple[World, Path, Path]) -> None:
    """标的编号带着报的那一版的指纹：报了以后文件又变了，拿旧编号标就对不上（AckError），底数不动（审查 #5）。"""
    world, door_a, _ = watched
    acknowledge(world.at(NOW).settings, kinds=["watched_file_changed"])
    door_a.write_text('{"编的": "装卡改的"}', encoding="utf-8")
    (reviewed,) = found(world, "watched_file_changed")
    door_a.write_text('{"编的": "报了以后又改的"}', encoding="utf-8")
    before = baseline(world).read_text(encoding="utf-8")
    with pytest.raises(AckError):
        acknowledge(world.at(NOW).settings, refs=[str(reviewed.ref)])
    assert baseline(world).read_text(encoding="utf-8") == before
    (again,) = found(world, "watched_file_changed")
    assert again.ref != reviewed.ref and again.stats["now"] != reviewed.stats["now"]


def test_deeply_nested_lines_do_not_stop_the_patrol(watched: tuple[World, Path, Path]) -> None:
    """日志里一行嵌套得很深（json 解析会抛 RecursionError）：跳过这一行，巡检照跑；底数这样的当读不了（审查 #3）。"""
    world, _, _ = watched
    logs = logs_of(world)
    write_lines(logs / "ask-refused.jsonl", ["[" * 100000,
                                             json.dumps({"time": iso(NOW - timedelta(hours=1)), "identity": "books-bot",
                                                         "reason": "not_allowed"})])
    write_lines(logs / "query-log.jsonl", [query_row("owner-console", NOW - timedelta(hours=1)), "[" * 100000])
    baseline(world).write_text("[" * 100000, encoding="utf-8")
    (refused,) = found(world, "query_refused")
    assert refused.stats["total"] == 1
    assert len(found(world, "see_all_used")) == 1
    assert all("底数读不了" in item.message for item in found(world, "watched_file_changed"))


def test_names_that_are_not_plain_ascii_are_marks(world: World) -> None:
    """谁、为什么只认 ASCII 的身份名、错误码样子：中文（可能是错写在身份位置上的问话）记成“?”（审查 #6）。"""
    write_lines(logs_of(world) / "ask-refused.jsonl", [
        json.dumps({"time": iso(NOW - timedelta(hours=1)), "identity": "编的问话张三的手机号是多少", "reason": "not_allowed"},
                   ensure_ascii=False)])
    (item,) = found(world, "query_refused")
    assert item.stats["by"] == [{"who": "?", "why": "not_allowed", "log": "ask-refused.jsonl", "count": 1}]
    assert "编的问话" not in json.dumps(item.to_dict(), ensure_ascii=False)


def test_cli_shows_watch_items_and_acks_them(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    door = tmp_path / "javmem-prod.ps1"
    door.write_text("# 编的启动器\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_WATCH_FILES", str(door))
    main(["patrol", "--json"])
    (item,) = [item for item in json.loads(capsys.readouterr().out) if item["kind"] == "watched_file_changed"]
    assert main(["patrol", "--ack", item["ref"]]) == 0
    assert item["ref"] in capsys.readouterr().out
    main(["patrol", "--json"])
    assert [one for one in json.loads(capsys.readouterr().out) if one["kind"] == "watched_file_changed"] == []


def test_restore_check_does_not_compare_these_three() -> None:
    """恢复时比巡检不比这三种：问答日志、被拒日志不拿收件锁就往后加（备份拷完 logs/ 到记巡检之间正好来一问就对不上）；
    盯着的文件在数据目录外，恢复核对时可能已经换了新版、或者在别的机器上。"""
    from javmem.application.operations.backup import PATROL_NOT_COMPARED

    assert {"see_all_used", "query_refused", "watched_file_changed", "watch_files_unreadable"} <= PATROL_NOT_COMPARED
