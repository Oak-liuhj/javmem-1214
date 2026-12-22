"""换版本、退回去（H3.1，D244 ④）在 javmem 这边的三样：javmem release swap 对调账本这一摊、记一笔、巡检盯着。

样例都是编的（和备份的测试同一批话）；模型、向量都用假的。
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from test_admin_graph import plug
from test_graph import StopsHalfWay, assert_matches_ledger, connect_graph, run_sync
from test_write import day_packet, deliver

from javmem.application.extraction.write import WriteLock
from javmem.application.operations.patrol import patrol_report
from javmem.application.operations.release import RECORD_FORMAT, ledger_digest, watch_items
from javmem.interfaces.commands.cli import build_parser, main

PACKETS = [
    day_packet("2026-11-01", "我：越南那批订单 11-15 出货。", "我：老周 9 点到仓库。"),
    day_packet("2026-11-02", "我：老周 9 点到仓库。", "我：报价 12.5 美元。"),
]
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=SHANGHAI)


@pytest.fixture
def stocked(world: World) -> World:
    deliver(world, *PACKETS)
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    return world


def built_from(tmp_path: Path) -> tuple[Path, Path]:
    """拍一份快照、拿它重建一份。回 (快照, 建好的)。"""
    snapshot = tmp_path / "snapshot"
    assert main(["backup", "--to", str(snapshot)]) == 0
    built = tmp_path / "built"
    assert main(["rebuild", "--from", str(snapshot), "--to", str(built), "--fake", "--fake-embeddings"]) == 0
    return snapshot, built


def record(**fields: object) -> dict[str, object]:
    found: dict[str, object] = {"format": RECORD_FORMAT, "id": "r-new", "commit": "abc1234def",
                                "switched_at": (NOW - timedelta(days=2)).isoformat(),
                                "watch_until": (NOW + timedelta(days=5)).isoformat()}
    found.update(fields)
    return found


def test_swap_moves_the_ledger_set_in_and_leaves_logs_alone(stocked: World, tmp_path: Path) -> None:
    logs = stocked.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "keep.txt").write_text("日志一直接着记", encoding="utf-8")
    snapshot, built = built_from(tmp_path)
    (stocked.data / "ledger" / "old.txt").write_text("旧的", encoding="utf-8")
    (built / "ledger" / "new.txt").write_text("新的", encoding="utf-8")
    one = tmp_path / "record.json"
    one.write_text(json.dumps(record()), encoding="utf-8")
    park = tmp_path / "parked"
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot),
                 "--record", str(one)]) == 0
    assert (stocked.data / "ledger" / "new.txt").is_file() and not (stocked.data / "ledger" / "old.txt").exists()
    assert (park / "ledger" / "old.txt").is_file() and (park / "l3" / "l3.db").is_file()
    assert (logs / "keep.txt").read_text(encoding="utf-8") == "日志一直接着记"
    assert not (stocked.data / "rebuild").exists()  # 建的时候的记录留在建的那边
    assert json.loads((logs / "release.json").read_text(encoding="utf-8"))["id"] == "r-new"
    # 换进来的这一本照样能用：再收一包、写账
    deliver(stocked, day_packet("2026-11-03", "我：样品下周寄出。"))
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0


def test_swap_refuses_when_the_live_ledger_changed_after_the_snapshot(stocked: World, tmp_path: Path) -> None:
    snapshot, built = built_from(tmp_path)
    before = ledger_digest(stocked.settings.library("prod").db_path)
    deliver(stocked, day_packet("2026-11-03", "我：样品下周寄出。"))  # 拍快照以后又收了一包
    assert ledger_digest(stocked.settings.library("prod").db_path) != before
    park = tmp_path / "parked"
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot)]) == 1
    assert not park.exists() or not any(park.iterdir())
    assert (built / "ledger" / "prod.db").is_file()  # 建好的那一份原样在


def test_swap_refuses_when_a_reminder_was_marked_seen_after_the_snapshot(stocked: World, tmp_path: Path) -> None:
    """12-10：整本重建照快照里那一本把“看过了”带过去；拍快照以后又标的（daily 缺口、警告），建好的那一本里没有：照“正式库
    又变了”停下，重新拍、再建，不悄悄丢掉。"""
    from helpers import build_packet

    odd = build_packet(source="desk-bot", stamp="2026-11-03_0930", created_at="2026-11-03T23:30:00+08:00",
                       covers_from="2026-11-03T00:00:00+08:00", covers_to="2026-11-03T23:30:00+08:00",
                       body="## 原话 · 2026-11-03 10:30–10:59\n- [10:30] 我：样品下周寄出。\n")  # 包号对不上：一条警告
    deliver(stocked, odd)
    snapshot, built = built_from(tmp_path)
    ledger = stocked.settings.library("prod").db_path
    items = patrol_report(stocked.settings).items
    gap = next(str(item.ref) for item in items if item.kind == "daily_gap")
    warning = next(str(item.ref) for item in items if "/W" in str(item.ref))
    for ref in (gap, warning):
        before = ledger_digest(ledger)
        assert main(["patrol", "--ack", ref]) == 0
        assert ledger_digest(ledger) != before  # 标一条“看过了”，指纹就变
    park = tmp_path / "parked"
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot)]) == 1
    assert not park.exists() or not any(park.iterdir())


def test_swap_refuses_while_a_half_swap_is_on_record(stocked: World, tmp_path: Path) -> None:
    """复核 m56 低1：数据目录里记着上一回对调到一半、没挪回去（logs/release-swap-broken.json），javmem release swap 自己也不换（原来
    只有正式库的 release.py 拦，手动、别的工具再跑一回会把半截弄得更乱）：退出码 2，什么都不动。"""
    snapshot, built = built_from(tmp_path)
    logs = stocked.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "release-swap-broken.json").write_text("{}", encoding="utf-8")
    park = tmp_path / "parked"
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot)]) == 2
    assert not park.exists() or not any(park.iterdir())
    assert (built / "ledger" / "prod.db").is_file()


def test_swap_refuses_a_build_whose_ledger_is_gone(stocked: World, tmp_path: Path) -> None:
    """复核 m57 低5 连着的一处：上一回对调挪到一半、没挪全回来，建好的那一摊里账本不在了（rebuild/state.json 照样写着建完）：原来照换、
    退出码 0，正式数据目录就没有账本了。现在拒（退出码 2），正式库原样；少一个库的也拒。"""
    import shutil

    snapshot, built = built_from(tmp_path)
    before = ledger_digest(stocked.settings.library("prod").db_path)
    swap = ["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"), "--snapshot", str(snapshot)]
    (built / "ledger" / "test.db").rename(tmp_path / "test.db")
    assert main(swap) == 2
    shutil.rmtree(built / "ledger")
    assert main(swap) == 2
    assert ledger_digest(stocked.settings.library("prod").db_path) == before != "none"


def test_a_swap_that_cannot_move_back_says_what_is_where(stocked: World, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """复核 m57 低5：挪不动、挪回去也没成的，--json 里有一栏 not_moved_back（从哪、到哪、为什么），正式库的 release.py 照它认数据目录是
    不是半截的，不用认 problems 里的话；数据目录 logs 底下那一笔照记。"""
    import time

    import javmem.application.operations.release as rel

    snapshot, built = built_from(tmp_path)
    data, park, report = stocked.data.resolve(), (tmp_path / "parked").resolve(), tmp_path / "swap.json"
    real_move = rel._move

    def move(source, target, wait, sleep=time.sleep):  # noqa: ANN001, ANN202
        if source == built.resolve() / "l3" or target == data / "l3":  # 新的 l3 挪不进来，旧的也挪不回去
            raise PermissionError("模拟：被占着")
        real_move(source, target, wait, sleep)

    monkeypatch.setattr(rel, "_move", move)
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot),
                 "--json", str(report)]) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["moved_in"] == [] and found["not_moved_back"] == [
        {"from": str(park / "l3"), "to": str(data / "l3"), "why": "PermissionError"}]
    assert "l3" in (data / "logs" / "release-swap-broken.json").read_text(encoding="utf-8")
    assert (data / "ledger" / "prod.db").is_file() and (built / "ledger" / "prod.db").is_file()


def test_the_way_back_points_at_where_the_new_ledger_was_put_aside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """复核 m57b 低4：新账本从数据目录挪回建好的那一摊没成（有进程正开着），接着挪旧账本回来、发现原处有东西，把它挪到 intruded 底下，这回
    挪动了：数据目录里已经是原来那本账。单子上原来还写着从数据目录挪过去，照着挪就把原来那本挪走了；现在写挪开以后的地方。"""
    import javmem.application.operations.release as rel

    data, built, park = tmp_path / "data", tmp_path / "built", tmp_path / "parked"
    for folder, text in ((data / "ledger", "新的"), (park / "ledger", "旧的")):
        folder.mkdir(parents=True)
        (folder / "which.txt").write_text(text, encoding="utf-8")
    built.mkdir()

    def move(source: Path, target: Path, wait: float) -> None:
        if target == built / "ledger":
            raise PermissionError("模拟：新账本正被开着")
        os.replace(source, target)

    monkeypatch.setattr(rel, "_move", move)
    report = rel.SwapReport()
    rel._undo([("out", data / "ledger", park / "ledger"), ("in", built / "ledger", data / "ledger")], park, 0, report)
    assert (data / "ledger" / "which.txt").read_text(encoding="utf-8") == "旧的"
    aside = park / "intruded" / "ledger"
    assert report.not_moved_back == [{"from": str(aside), "to": str(built / "ledger"), "why": "PermissionError"}]
    assert (aside / "which.txt").read_text(encoding="utf-8") == "新的"
    told = (data / "logs" / "release-swap-broken.json").read_text(encoding="utf-8")
    assert "intruded" in told and "intruded" in report.problems[0] and "要人照原样挪回去" in report.problems[0]


def test_swap_refuses_a_build_that_lost_any_of_its_parts(stocked: World, tmp_path: Path) -> None:
    """复核 m57b 低5：原来只核账本；建好的那一摊里归档、结果库不见了，照样把正式的挪走、没有东西挪进来，退出码 0。现在建完那一刻在
    rebuild/state.json 里记下有哪几样，对调以前照着核，少了一样都不换。再跑一回 rebuild 不改这一栏；以前建的没有这一栏，只核账本。"""
    snapshot, built = built_from(tmp_path)
    state = built / "rebuild" / "state.json"
    entries = json.loads(state.read_text(encoding="utf-8"))["entries"]
    assert {"ledger", "l3", "archive"} <= set(entries) and all((built / name).exists() for name in entries)
    before = ledger_digest(stocked.settings.library("prod").db_path)
    swap = ["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"), "--snapshot", str(snapshot)]
    (built / "archive").rename(tmp_path / "archive")
    assert main(swap) == 2
    assert main(["rebuild", "--from", str(snapshot), "--to", str(built), "--fake", "--fake-embeddings"]) == 0
    assert json.loads(state.read_text(encoding="utf-8"))["entries"] == entries
    assert main(swap) == 2 and not (tmp_path / "parked").exists()
    assert ledger_digest(stocked.settings.library("prod").db_path) == before
    (tmp_path / "archive").rename(built / "archive")
    assert main(swap) == 0 and (stocked.data / "archive").is_dir()


def test_swap_refuses_a_build_that_is_not_finished(stocked: World, tmp_path: Path) -> None:
    snapshot = tmp_path / "snapshot"
    assert main(["backup", "--to", str(snapshot)]) == 0
    built = tmp_path / "built"
    assert main(["rebuild", "--from", str(snapshot), "--to", str(built), "--dry-run"]) == 1
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"),
                 "--snapshot", str(snapshot)]) == 2


def test_swap_waits_for_locks_and_gives_up_without_moving(stocked: World, tmp_path: Path) -> None:
    snapshot, built = built_from(tmp_path)
    with WriteLock(stocked.data):
        assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"),
                     "--snapshot", str(snapshot), "--wait", "0"]) == 3
    assert (built / "ledger" / "prod.db").is_file()


def test_swap_hands_the_graph_marker_to_the_new_ledger(stocked: World, tmp_path: Path,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    stocked.execute("UPDATE graph_state SET enabled = 1, marker_id = 'marker-1' WHERE id = 1")
    snapshot, built = built_from(tmp_path)
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"),
                 "--snapshot", str(snapshot)]) == 0
    row = stocked.rows("SELECT enabled, marker_id, rebuilt_at FROM graph_state WHERE id = 1")[0]
    assert (row["enabled"], row["marker_id"], row["rebuilt_at"]) == (1, "marker-1", None)  # 下一回要整张装
    triggers = stocked.rows("SELECT name FROM sqlite_master WHERE type = 'trigger'")
    assert triggers  # 记欠账的触发器装上了
    told = next(line for line in capsys.readouterr().out.splitlines() if "graph rebuild" in line)
    command = told.split("javmem ", 1)[1].split("（", 1)[0]
    assert build_parser().parse_args(command.split()).yes  # 教人接着跑的那一条跑得起来（不带 --yes 一定被拒，复核 m57 中4）


def test_a_new_ledger_knows_the_graph_it_took_over_is_not_empty(stocked: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    """换上来的新账本接着旧账本那张图，图里还是旧账本的东西：没重装以前、重装清到一半停了，撤回、彻底删除都不说“图里还没有东西”“图里已经没有
    了”，照实说、退出码 1。清完了、断在装的时候，不再算没清干净。再同步从头接着清，旧的一条不留。"""
    graph = connect_graph(stocked, StopsHalfWay())
    run_sync(stocked, graph)
    plug(monkeypatch, graph)
    snapshot, built = built_from(tmp_path)
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"), "--snapshot", str(snapshot)]) == 0

    def said(*args: str, code: int) -> str:
        capsys.readouterr()
        assert main([*args, "--library", "prod"]) == code
        return capsys.readouterr().out

    out = said("withdraw", "--packet", "2026-11-01_2330_desk-bot", code=1)
    assert "里面可能还有以前的东西，这次没同步：跑 javmem graph sync --library prod" in out and "图里还没有东西" not in out
    graph.fail_after = 2  # 清完了，断在装的时候
    said("graph", "rebuild", "--yes", "--fake-embeddings", code=4)
    graph.fail_after = None
    assert "没清干净" not in said("graph", "status", code=1)
    graph.stop = True  # 再来一回，清到一半停了
    said("graph", "rebuild", "--yes", "--fake-embeddings", code=4)
    assert "图的样子 没清干净" in said("graph", "status", code=1)
    out = said("purge", "--packet", "2026-11-01_2330_desk-bot", "--yes", code=1)
    assert "主图：这一次没同步成" in out and "图里已经没有了" not in out
    said("graph", "sync", "--fake-embeddings", code=0)
    assert_matches_ledger(stocked, graph)
    assert "没清干净" not in said("graph", "status", code=0)


def test_swap_never_writes_the_parked_ledgers(stocked: World, tmp_path: Path) -> None:
    """头一回整套换（--manual-rollback）退回去只能拿换下来的那一摊顶回去：对调（比账本、读主图标记）只读打开它，不升版、
    不写，挪出去的账本一个字节都不变。"""
    stocked.execute("UPDATE graph_state SET enabled = 1, marker_id = 'marker-1' WHERE id = 1")
    snapshot, built = built_from(tmp_path)

    def digests(folder: Path) -> dict[str, str]:
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.glob("*.db"))}

    before = digests(stocked.data / "ledger")
    assert before
    park = tmp_path / "parked"
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot)]) == 0
    assert digests(park / "ledger") == before


def test_an_error_after_the_moves_still_says_the_swap_happened(stocked: World, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """外-2（第三轮审阅）：六样都挪完以后写 logs/release.json 出错（盘满）：照样写 --json，挪进来、挪出去的都在，退出码 5、
    说挪完了，不能看着像什么都没换。"""
    import javmem.application.operations.release as rel

    snapshot, built = built_from(tmp_path)
    one = tmp_path / "record.json"
    one.write_text(json.dumps(record()), encoding="utf-8")

    def disk_full(settings, value):  # noqa: ANN001, ANN202
        raise OSError("模拟：写 logs/release.json 时盘满了")

    monkeypatch.setattr(rel, "write_record", disk_full)
    report = tmp_path / "swap.json"
    park = tmp_path / "park"
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot),
                 "--record", str(one), "--json", str(report)]) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["exit"] == 5 and "ledger" in found["moved_in"] and "ledger" in found["moved_out"]
    assert found["record"] is None and any("挪完了" in line for line in found["problems"])
    assert (stocked.data / "ledger" / "prod.db").is_file() and (park / "ledger" / "prod.db").is_file()


def test_a_graph_handover_error_after_the_moves_is_reported_and_the_record_still_written(
        stocked: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """外-2：挪完以后给新账本接主图出错：这个库不算接上（查询照旧不走图），说出来；记一笔照样写。"""
    import javmem.application.graph.sync as sync

    stocked.execute("UPDATE graph_state SET enabled = 1, marker_id = 'marker-1' WHERE id = 1")
    snapshot, built = built_from(tmp_path)
    one = tmp_path / "record.json"
    one.write_text(json.dumps(record()), encoding="utf-8")

    def locked(conn, marker):  # noqa: ANN001, ANN202
        raise sqlite3.OperationalError("模拟：database is locked")

    monkeypatch.setattr(sync, "enable", locked)
    report = tmp_path / "swap.json"
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "park"), "--snapshot", str(snapshot),
                 "--record", str(one), "--json", str(report)]) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["graph"] == {} and any("主图" in line for line in found["problems"])
    assert json.loads((stocked.data / "logs" / "release.json").read_text(encoding="utf-8"))["id"] == "r-new"


def test_a_full_disk_after_the_moves_still_says_the_swap_happened(stocked: World, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """新C（第四轮审阅）：盘满，挪完以后 logs/release.json、--json 都写不进去：退出码 5（不是 2），屏幕上说挪完了、挪了哪几样
    （正式库的 release.py 再照目录认一遍换没换）。"""
    import javmem.application.operations.release as rel

    snapshot, built = built_from(tmp_path)
    one = tmp_path / "record.json"
    one.write_text(json.dumps(record()), encoding="utf-8")

    def disk_full(settings, value):  # noqa: ANN001, ANN202
        raise OSError("模拟：盘满了（logs/release.json）")

    class FullDisk(type(Path())):  # type: ignore[misc]
        def write_text(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
            if self.name == "swap.json":
                raise OSError("模拟：盘满了（swap.json）")
            return super().write_text(*args, **kwargs)

    monkeypatch.setattr(rel, "write_record", disk_full)
    monkeypatch.setattr(rel, "Path", FullDisk)
    report = tmp_path / "swap.json"
    capsys.readouterr()
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "park"), "--snapshot", str(snapshot),
                 "--record", str(one), "--json", str(report)]) == 5
    assert not report.exists() and (tmp_path / "park" / "ledger" / "prod.db").is_file()
    shown = capsys.readouterr().out
    assert "挪完了" in shown and "ledger" in shown


def test_record_and_status(world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    one = tmp_path / "record.json"
    one.write_text(json.dumps(record(watch_until=None)), encoding="utf-8")
    assert main(["release", "record", "--file", str(one)]) == 0
    assert main(["release", "status"]) == 0
    assert "r-new" in capsys.readouterr().out
    one.write_text(json.dumps(record(switched_at="不是时刻")), encoding="utf-8")
    assert main(["release", "record", "--file", str(one)]) == 2


def write_log(world: World, lines: list[dict[str, object]]) -> None:
    logs = world.data / "logs"
    logs.mkdir(exist_ok=True)
    with (logs / "query-log.jsonl").open("w", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps({"format": "javmem-query-log/1", **line}, ensure_ascii=False) + "\n")


def asked(at: datetime, *, ok: bool = True, items: int = 3, degraded: bool = False) -> dict[str, object]:
    return {"time": at.isoformat(), "tool": "memory_search", "ok": ok, "items": [{"id": "F1"}] * items,
            "degraded": ["graph"] if degraded else []}


def test_watch_items_say_the_day_and_flag_drops(world: World) -> None:
    settings = replace(world.settings, clock=lambda: NOW)
    logs = world.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "release.json").write_text(json.dumps(record()), encoding="utf-8")
    switched = NOW - timedelta(days=2)
    (logs / "cycle-status.json").write_text(json.dumps({"recent": [
        {"at": (switched - timedelta(days=1)).isoformat(), "exit": 1},
        {"at": (switched + timedelta(hours=6)).isoformat(), "exit": 5}]}), encoding="utf-8")
    before = [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
    after = [asked(switched + timedelta(days=1, minutes=n), items=0 if n < 6 else 3) for n in range(10)]
    write_log(world, before + after)
    found, skipped = watch_items(settings)
    assert skipped == []
    kinds = [item.kind for item in found]
    assert kinds[0] == "release_watch" and "第 3 天" in found[0].message
    drops = [item.message for item in found if item.kind == "release_drop"]
    assert any("退出码 5" in message for message in drops)
    assert any("一条都没查到" in message and "6 回" in message for message in drops)
    assert not any("查询报错" in message for message in drops)


def write_rounds(world: World, rounds: list[tuple[datetime, int]]) -> None:
    logs = world.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "cycle-status.json").write_text(json.dumps({"recent": [{"at": at.isoformat(), "exit": code} for at, code in rounds]}),
                                            encoding="utf-8")


def test_a_drop_says_what_dropped_in_stats(world: World) -> None:
    """掉的是哪一样、哪天、几回、占多少，原来只写在那句话里，外面的程序只能拆话；现在 stats 里各有一栏，和话里说的一样。"""
    settings = replace(world.settings, clock=lambda: NOW)
    switched = NOW - timedelta(days=2)
    write_rounds(world, [(switched - timedelta(days=1), 1), (switched + timedelta(hours=2), 0), (switched + timedelta(hours=8), 3),
                         ((switched + timedelta(hours=14)).astimezone(timezone.utc), 5)])  # 让开了的不算一轮；世界时的前一天，这里已经是 19 号
    (world.data / "logs" / "release.json").write_text(json.dumps(record()), encoding="utf-8")
    before = [asked(switched - timedelta(days=3, minutes=n), items=0 if n < 2 else 3) for n in range(20)]
    after = [asked(switched + timedelta(days=1, minutes=n), items=0 if n < 6 else 3, degraded=n >= 5) for n in range(10)]
    write_log(world, before + after)
    found, skipped = watch_items(settings)
    watch = {"id": "r-new", "switched_at": record()["switched_at"], "watch_until": record()["watch_until"], "day": 3}
    assert skipped == [] and found[0].stats == watch
    assert [item.stats for item in found[1:]] == [
        {**watch, "what": "round_exit", "date": "2026-11-19", "count": 1, "all": 2, "share": 0.5, "before_share": 0.0, "exits": [5]},
        {**watch, "what": "query_degraded", "date": "2026-11-19", "count": 5, "all": 10, "share": 0.5, "before_share": 0.0},
        {**watch, "what": "query_empty", "date": "2026-11-19", "count": 6, "all": 10, "share": 0.6, "before_share": 0.1}]
    assert "2026-11-19 一条都没查到的问 6 回，占那天 10 问的 60%（换上以前 7 天 10%）" in found[3].message
    assert json.loads(json.dumps(found[1].to_dict()))["stats"]["exits"] == [5]  # patrol --json 原样带出去


def test_only_the_exit_codes_that_are_new_since_the_switch_are_counted(world: World) -> None:
    """一轮那一条的几回，原来把换上以前就有的退出码也数进去：以前就有 2，换上以后 2 出了三回、5 一回，说成“出过退出码 5（4 回）”。现在只数新冒
    出来的；换上以后出的都是以前就有的，不报。"""
    settings = replace(world.settings, clock=lambda: NOW)
    switched = NOW - timedelta(days=2)
    old = [(switched - timedelta(days=8), 5), (switched - timedelta(days=6), 2)]  # 8 天前的不在“换上以前 7 天”里
    again = [(switched + timedelta(hours=hours), 2) for hours in (1, 13, 25)]
    (world.data / "logs").mkdir(exist_ok=True)
    (world.data / "logs" / "release.json").write_text(json.dumps(record()), encoding="utf-8")

    def drops(rounds: list[tuple[datetime, int]]) -> list[tuple[str, list[object]]]:
        write_rounds(world, rounds)
        return [(item.message, [item.stats[key] for key in ("exits", "count", "all", "date")]) for item in watch_items(settings)[0][1:]]

    late = (switched + timedelta(hours=26), 5)
    (message, stats), = drops([*old, *again, late])
    assert "退出码 5（1 回）" in message and stats == [[5], 1, 4, "2026-11-19"]
    assert drops([*old, *again]) == []
    (message, stats), = drops([late, *again])  # 两个都是新冒出来的：合起来数，哪天说最近那一回
    assert "退出码 2、5（4 回）" in message and stats == [[2, 5], 4, 4, "2026-11-19"]


def test_watch_items_are_quiet_after_the_watch_or_without_a_record(world: World) -> None:
    settings = replace(world.settings, clock=lambda: NOW)
    assert watch_items(settings) == ([], [])
    logs = world.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "release.json").write_text(json.dumps(record(watch_until=(NOW - timedelta(hours=1)).isoformat())),
                                       encoding="utf-8")
    assert watch_items(settings) == ([], [])
    (logs / "release.json").write_text("{", encoding="utf-8")
    items, skipped = watch_items(settings)  # 读不了：照巡检的规矩记这回没看，不当成要看的
    assert items == [] and [(one.kind, one.reason, one.skipped) for one in skipped] == [
        ("checks_skipped", "release_unreadable", ("release_watch", "release_drop"))]
    assert "release_unreadable" in [one.reason for one in patrol_report(settings).skipped]


def test_patrol_carries_the_watch_line(world: World) -> None:
    settings = replace(world.settings, clock=lambda: NOW)
    logs = world.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "release.json").write_text(json.dumps(record()), encoding="utf-8")
    assert "release_watch" in [item.kind for item in patrol_report(settings).items]


def test_ledger_digest_ignores_reads_and_sees_a_decision(stocked: World) -> None:
    path = stocked.settings.library("prod").db_path
    first = ledger_digest(path)
    conn = sqlite3.connect(path)
    conn.execute("SELECT count(*) FROM facts").fetchone()
    conn.close()
    assert ledger_digest(path) == first
    fact = stocked.rows("SELECT fact_id FROM facts ORDER BY fact_id")[0]["fact_id"]
    assert main(["freeze", "--library", "prod", "--fact", fact]) == 0
    assert ledger_digest(path) != first
    assert ledger_digest(Path(os.devnull) / "none.db") == "none"


# ---------- 审阅第一轮（review-1）查出来的，写成测试 ----------


def test_swap_refuses_a_build_that_skipped_a_library(stocked: World, tmp_path: Path) -> None:
    """S2：只建了一个库（rebuild --library test），对调却要换两个库的账本、归档：拒（退出码 2），正式库原样。"""
    snapshot = tmp_path / "snapshot"
    assert main(["backup", "--to", str(snapshot)]) == 0
    built = tmp_path / "built"
    assert main(["rebuild", "--from", str(snapshot), "--to", str(built), "--library", "test", "--fake",
                 "--fake-embeddings"]) == 0
    before = ledger_digest(stocked.settings.library("prod").db_path)
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "park"),
                 "--snapshot", str(snapshot)]) == 2
    assert ledger_digest(stocked.settings.library("prod").db_path) == before


def test_a_ledger_created_in_the_swap_gap_is_moved_aside(stocked: World, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """M1：刚把账本挪出去，正好有人跑了一个会建账本的命令（init）：挪进来以前把那个新建的挪到 --park 底下，照样换好。"""
    import time

    import javmem.application.operations.release as rel

    snapshot, built = built_from(tmp_path)
    data = stocked.data.resolve()
    park = tmp_path / "park"
    real_move = rel._move

    fired: list[bool] = []

    def move(source, target, wait, sleep=time.sleep):  # noqa: ANN001, ANN202
        real_move(source, target, wait, sleep)
        if source == data / "ledger" and not fired:  # 只在真账本刚挪出去的那一下（挪开新建的那一下不算）
            fired.append(True)
            assert main(["init"]) == 0  # open_ledger 建了一本空的 data/ledger/prod.db（列待确认 D342 起只读，不建）

    monkeypatch.setattr(rel, "_move", move)
    assert main(["release", "swap", "--with", str(built), "--park", str(park), "--snapshot", str(snapshot),
                 "--wait", "0"]) == 0
    live = stocked.rows("SELECT count(*) AS n FROM packets WHERE state = 'current'")[0]["n"]
    assert live == 2  # 换进来的是建好的那一本
    assert (park / "intruded" / "ledger").is_dir()


def test_swap_without_the_graph_leaves_the_marker_alone(stocked: World, tmp_path: Path) -> None:
    """L6：演练用的拷贝不接图：--no-graph 不把换下来那本账的主图标记交给新账本。"""
    stocked.execute("UPDATE graph_state SET enabled = 1, marker_id = 'marker-1' WHERE id = 1")
    snapshot, built = built_from(tmp_path)
    assert main(["release", "swap", "--with", str(built), "--park", str(tmp_path / "parked"),
                 "--snapshot", str(snapshot), "--no-graph"]) == 0
    row = stocked.rows("SELECT enabled, marker_id FROM graph_state WHERE id = 1")[0]
    assert (row["enabled"], row["marker_id"]) == (0, None)


def test_watch_items_survive_an_unreadable_query_log(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """L13：盯着的时候问答日志读不了（锁、读写出错）：说一句，不让整个巡检崩；一轮出了新的退出码那一条照报。"""
    import javmem.application.query.qalog as qalog

    settings = replace(world.settings, clock=lambda: NOW)
    logs = world.data / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "release.json").write_text(json.dumps(record()), encoding="utf-8")

    def broken(_settings):  # noqa: ANN001, ANN202
        raise OSError("锁文件打不开")

    monkeypatch.setattr(qalog, "log_files", broken)
    write_rounds(world, [(NOW - timedelta(hours=6), 5)])
    found, skipped = watch_items(settings)
    assert [(item.kind, item.stats.get("what")) for item in found] == [("release_watch", None), ("release_drop", "round_exit")]
    assert [(one.reason, one.skipped) for one in skipped] == [("query_log_unreadable", ("release_drop",))]


def test_restore_check_skips_comparing_release_drop_but_not_release_watch() -> None:
    """合 dev 79f7558 以后（H3.5 的几张单子）：release_drop 照问答日志、一轮的状态算，两样不拿收件锁就往后写，恢复核对不比；
    release_watch 照 logs/release.json 和钟算，照比。两种都没有编号，--ack 本来就标不了。"""
    from javmem.application.operations.backup import PATROL_NOT_COMPARED

    assert "release_drop" in PATROL_NOT_COMPARED and "release_watch" not in PATROL_NOT_COMPARED


# ---------- 没走向量那一路的另算（第五任 12-14 定的甲）：日子是编的（2031 年）----------

LATER = datetime(2031, 3, 20, 12, 0, tzinfo=SHANGHAI)


def missed(at: datetime, *kinds: str) -> dict[str, object]:
    """一问：向量那一路没走（degraded 里有 "vector"，H3.23 第四段才记），别的照常查到了。"""
    return {**asked(at), "degraded": list(kinds or ("vector",))}


def watch_later(world: World, lines: list[dict[str, object]]) -> tuple[list[object], list[object]]:
    switched = LATER - timedelta(days=2)
    (world.data / "logs").mkdir(exist_ok=True)
    (world.data / "logs" / "release.json").write_text(json.dumps(record(
        switched_at=switched.isoformat(), watch_until=(LATER + timedelta(days=5)).isoformat())), encoding="utf-8")
    write_log(world, lines)
    return watch_items(replace(world.settings, clock=lambda: LATER))


def test_a_first_switch_does_not_call_missing_vectors_a_drop(world: World) -> None:
    """带 "vector" 的这一版头一回换上：换上以前 7 天是老代码写的，一行 vector 都记不下。原来 degraded 不空就算“降了级”，哪天向量那一路
    没走的有 5 回以上，就报“建议看要不要退回去：……降了级（没走图这类）……”，说的却是图。现在 vector 不算降级，也不跟以前比。"""
    switched = LATER - timedelta(days=2)
    before = [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
    day = switched + timedelta(days=1)
    after = [missed(day + timedelta(minutes=n)) if n < 6 else asked(day + timedelta(minutes=n)) for n in range(20)]  # 30%
    found, skipped = watch_later(world, before + after)
    assert skipped == [] and [item.kind for item in found] == ["release_watch"]


def test_missing_vectors_are_reported_on_their_own_only_past_half_the_day(world: World) -> None:
    """vector 另算 query_vector，不跟换上以前比：一天里至少 5 回、超过那天走了主图的 memory_search 问的一半才报，叫人先看向量服务
    开着没有。换上以前的（这里正好一半）不拿来比，只在 stats 的 before_share 里给人看；正好一半的、不到 5 回的不报，正好 5 回又过了
    一半的报。占多少带一位小数：刚过一半的不显示成 50%（提速七审阅 低 5）。"""
    switched = LATER - timedelta(days=2)
    before = [missed(switched - timedelta(days=3, minutes=n)) if n < 10 else asked(switched - timedelta(days=3, minutes=n))
              for n in range(20)]
    day = switched + timedelta(days=1)

    def after(vectorless: int, total: int) -> list[dict[str, object]]:
        return [missed(day + timedelta(minutes=n)) if n < vectorless else asked(day + timedelta(minutes=n)) for n in range(total)]

    def said(lines: list[dict[str, object]]) -> list[str]:
        return [item.message for item in watch_later(world, before + lines)[0] if item.kind == "release_drop"]

    found, skipped = watch_later(world, before + after(6, 10))
    (drop,) = [item for item in found if item.kind == "release_drop"]
    assert skipped == [] and drop.message == ("建议看要不要退回去：2031-03-19 没走向量那一路的问 6 回，"
                                              "占那天走了主图的 memory_search 10 问的 60.0%（先看向量服务开着没有）")
    assert {key: drop.stats[key] for key in ("what", "date", "count", "all", "share", "before_share")} == {
        "what": "query_vector", "date": "2031-03-19", "count": 6, "all": 10, "share": 0.6, "before_share": 0.5}
    assert said(after(5, 10)) == [] and said(after(4, 5)) == []  # 正好一半；八成可只有 4 回
    assert [line[line.index("占"):] for line in said(after(5, 9)) + said(after(101, 201))] == [  # 正好 5 回；刚过一半
        "占那天走了主图的 memory_search 9 问的 55.6%（先看向量服务开着没有）",
        "占那天走了主图的 memory_search 201 问的 50.2%（先看向量服务开着没有）"]


def test_degraded_still_counts_everything_but_vector_in_the_old_words(world: World) -> None:
    """“降了级”只数 vector 以外的，那句话一字不改；图没用上、又写着向量没走的一问（degraded 两样都有）只算降了级：主图没用上，
    向量那一路本来就轮不到它，不进 query_vector 的分母。"""
    switched = LATER - timedelta(days=2)
    before = [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
    day = switched + timedelta(days=1)
    after = [missed(day + timedelta(minutes=n), "graph", "vector") if n < 5 else missed(day + timedelta(minutes=n)) if n < 11
             else asked(day + timedelta(minutes=n)) for n in range(15)]
    found, _ = watch_later(world, before + after)
    assert {item.stats["what"]: item.message for item in found if item.kind == "release_drop"} == {
        "query_degraded": "建议看要不要退回去：2031-03-19 降了级（没走图这类）的问 5 回，占那天 15 问的 33%（换上以前 7 天 0%）",
        "query_vector": ("建议看要不要退回去：2031-03-19 没走向量那一路的问 6 回，"
                         "占那天走了主图的 memory_search 10 问的 60.0%（先看向量服务开着没有）")}


def test_missing_vectors_are_counted_against_the_memory_search_that_went_through_the_graph(world: World) -> None:
    """分母只数那天走了主图的 memory_search（提速七审阅 低 3）：别的工具、主图没用上的（degraded 里有 "graph"）、报错的问，向量那一路
    本来就轮不到。拿那天全部的问当分母，memory_search 占不到一半的日子，向量那一路整个坏了也报不出来：这一天 6/20 才三成。"""
    switched = LATER - timedelta(days=2)
    before = [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
    at = iter(switched + timedelta(days=1, minutes=n) for n in range(20))
    after = ([missed(next(at)) for _ in range(6)] + [asked(next(at)) for _ in range(2)]
             + [asked(next(at), degraded=True) for _ in range(4)]  # 主图没用上
             + [asked(next(at), ok=False) for _ in range(2)]  # 报错的
             + [{**asked(next(at)), "tool": tool} for tool in (("entity_card", "timeline", "relation_at", "raw_search") * 2)[:6]])
    found, skipped = watch_later(world, before + after)
    (drop,) = [item for item in found if item.kind == "release_drop"]
    assert skipped == [] and drop.message == ("建议看要不要退回去：2031-03-19 没走向量那一路的问 6 回，"
                                              "占那天走了主图的 memory_search 8 问的 75.0%（先看向量服务开着没有）")
    assert {key: drop.stats[key] for key in ("what", "count", "all", "share", "before_share")} == {
        "what": "query_vector", "count": 6, "all": 8, "share": 0.75, "before_share": 0.0}


def test_old_log_lines_without_a_degraded_list_count_as_neither(world: World) -> None:
    """老样子的行（提速七审阅 低 9）：没有 degraded 的、degraded 是 null 的，不算降了级、不算没走向量，也不进分母；degraded 不是
    列表的（写成一个字的 "vector"）照老规矩算降了级，不算没走向量。"""
    switched = LATER - timedelta(days=2)
    before = [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
    at = iter(switched + timedelta(days=1, minutes=n) for n in range(40))
    old = [{key: value for key, value in asked(next(at)).items() if key != "degraded"} for _ in range(5)]
    old += [{**asked(next(at)), "degraded": None} for _ in range(5)]
    found, _ = watch_later(world, before + old + [missed(next(at)) for _ in range(5)] + [asked(next(at)) for _ in range(4)])
    assert {item.stats["what"]: item.message for item in found if item.kind == "release_drop"} == {
        "query_vector": ("建议看要不要退回去：2031-03-19 没走向量那一路的问 5 回，"
                         "占那天走了主图的 memory_search 9 问的 55.6%（先看向量服务开着没有）")}
    word = [{**asked(next(at)), "degraded": "vector"} for _ in range(5)] + [asked(next(at)) for _ in range(4)]
    assert [item.stats["what"] for item in watch_later(world, before + word)[0] if item.kind == "release_drop"] == ["query_degraded"]


def test_the_names_the_vector_share_goes_by_are_the_ones_the_query_tools_write() -> None:
    """release 不为两个名字载查询那一大摊，自己抄了一份：跟查询写进日志的对不上，分母一回都数不着，向量那一路坏了也报不出来。"""
    from javmem.application.operations import release
    from javmem.application.query import execution, search

    assert (release.SEARCH_TOOL, release.RAW_TOOL, release.GRAPH_MISSED) == (
        execution.MEMORY_SEARCH, execution.RAW_SEARCH, search.GRAPH
    )


def test_raw_search_misses_are_not_counted_as_empty(world: World) -> None:
    """D386：12-17 巡检报“一条都没查到的问多了”占 43%，没查到的几乎都是逐字找词 raw_search（找不到是常事），正经的查询全中。
    现在“一条都没查到”只数正经的查询：逐字找词一条没找到，分子分母都不数；正经的查询真没查到，照报，分母也只是正经的查询。"""
    settings = replace(world.settings, clock=lambda: NOW)
    switched = NOW - timedelta(days=2)
    (world.data / "logs").mkdir(exist_ok=True)
    (world.data / "logs" / "release.json").write_text(json.dumps(record()), encoding="utf-8")

    def raw(at: datetime, items: int = 0) -> dict[str, object]:
        return {**asked(at, items=items), "tool": "raw_search"}

    before = [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
    day = switched + timedelta(days=1)
    write_log(world, before + [asked(day + timedelta(minutes=n)) for n in range(7)]
              + [raw(day + timedelta(minutes=30 + n)) for n in range(6)])  # 12-17 那样：逐字找词 6 回没找到，正经的 7 回全中
    found, skipped = watch_items(settings)
    assert skipped == [] and [item.kind for item in found] == ["release_watch"]

    write_log(world, before + [asked(day + timedelta(minutes=n), items=0 if n < 5 else 3) for n in range(10)]
              + [raw(day + timedelta(minutes=30 + n), items=2) for n in range(10)])  # 正经的真没查到 5 回：照报，分母是正经的 10 问
    drops = [item for item in watch_items(settings)[0] if item.kind == "release_drop"]
    assert [item.stats["what"] for item in drops] == ["query_empty"]
    assert (drops[0].stats["count"], drops[0].stats["all"], drops[0].stats["share"]) == (5, 10, 0.5)
    assert "2026-11-19 一条都没查到的问 5 回，占那天 10 问（逐字找词不算）的 50%（换上以前 7 天 0%）" in drops[0].message


def test_raw_search_errors_still_count(world: World) -> None:
    """逐字找词只是“没查到”不算；它报错了照样算查询报错（D386 只管没查到那一样）。"""
    settings = replace(world.settings, clock=lambda: NOW)
    switched = NOW - timedelta(days=2)
    (world.data / "logs").mkdir(exist_ok=True)
    (world.data / "logs" / "release.json").write_text(json.dumps(record()), encoding="utf-8")
    day = switched + timedelta(days=1)
    write_log(world, [asked(switched - timedelta(days=3, minutes=n)) for n in range(20)]
              + [{**asked(day + timedelta(minutes=n), ok=False), "tool": "raw_search"} for n in range(5)])
    drops = [item.stats for item in watch_items(settings)[0] if item.kind == "release_drop"]
    assert [(stats["what"], stats["count"], stats["all"]) for stats in drops] == [("query_error", 5, 5)]
