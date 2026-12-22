"""巡检：常驻查询程序连不上（query_service_down，F2，H3.23 第四段）。日子都是编的（2031 年）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from helpers import SHANGHAI, World

import javmem.application.operations.patrol as patrol
from javmem.application.operations.patrol import (
    QUERY_SERVICE_ERROR,
    QUERY_SERVICE_FALLBACK_FILE,
    QUERY_SERVICE_FILE,
    SCHEDULE_UNREADABLE,
    patrol_report,
    run_patrol,
)

START = datetime(2031, 3, 7, 9, 0, tzinfo=SHANGHAI)


def found(world: World, minutes: float) -> list:
    return [item for item in run_patrol(world.at(START + timedelta(minutes=minutes)).settings) if item.kind == "query_service_down"]


def install(world: World, *names: str) -> None:
    folder = world.settings.logs_dir / "schedule"
    folder.mkdir(parents=True, exist_ok=True)
    tasks = [{"name": name, "command": [name]} for name in names]
    (folder / "installed.json").write_text(json.dumps({"format": "javmem-schedule-installed/1", "tasks": tasks}), encoding="utf-8")


def alive(world: World, at: datetime) -> None:
    world.settings.logs_dir.mkdir(parents=True, exist_ok=True)
    (world.settings.logs_dir / QUERY_SERVICE_FILE).write_text(json.dumps({"ok": True, "alive_at": at.isoformat()}), encoding="utf-8")


def fell_back(world: World, *moments: datetime, junk: bool = False) -> None:
    lines = [json.dumps({"time": moment.isoformat(), "client": "ask", "reason": "service_unavailable"}) for moment in moments]
    if junk:
        lines += ["{not json", json.dumps({"time": "昨天"}), json.dumps([1, 2])]
    (world.settings.logs_dir / QUERY_SERVICE_FALLBACK_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_nothing_is_said_when_the_service_is_not_installed(world: World) -> None:
    alive(world, START - timedelta(days=3))
    assert found(world, 0) == []
    install(world, "round", "patrol")
    assert found(world, 0) == []


def test_a_service_that_stopped_checking_in_is_reported(world: World) -> None:
    install(world, "round", "query-service")
    assert len(found(world, 0)) == 1 and "没记过还活着" in found(world, 0)[0].message  # 装了、从没开起来过
    alive(world, START)
    assert found(world, 14) == []
    (item,) = found(world, 16)
    assert "16 分钟" in item.message and item.stats["alive_at"] == START.isoformat() and item.library is None
    fell_back(world, START + timedelta(minutes=10), START + timedelta(minutes=12))
    assert "走老路 2 回" in found(world, 16)[0].message


def test_while_up_only_repeated_fallbacks_are_reported(world: World) -> None:
    install(world, "query-service")
    alive(world, START + timedelta(hours=30))
    fell_back(world, START, START + timedelta(hours=10), START + timedelta(hours=20), junk=True)
    assert found(world, 30 * 60) == []  # 头一回已经过了 24 小时：最近 24 小时只有 2 回（读不了的行不算）
    fell_back(world, START + timedelta(hours=10), START + timedelta(hours=20), START + timedelta(hours=29))
    (item,) = found(world, 30 * 60)
    assert "3 回" in item.message and "开着" in item.message and item.stats["fallbacks_24h"] == 3


def test_a_fallback_log_that_is_not_utf8_does_not_break_the_patrol(world: World) -> None:
    """专审 12-14 第 10 条：走老路的日志被写坏了（不是 UTF-8）：认得出的照数，认不出的不算，巡检不整个抛错。"""
    install(world, "query-service")
    alive(world, START + timedelta(hours=30))
    fell_back(world, START + timedelta(hours=10), START + timedelta(hours=20), START + timedelta(hours=29))
    path = world.data / "logs" / "query-service-fallback.jsonl"
    path.write_bytes(path.read_bytes() + b"\xff\xfe not utf-8 \x80\n")
    (item,) = found(world, 30 * 60)
    assert item.stats["fallbacks_24h"] == 3


def test_fallbacks_on_purpose_and_lines_nested_too_deep_do_not_count(world: World) -> None:
    """第二回专审零碎：故意不问它的（marker_only：Grok 的标记还在、进程链断了）不是它的毛病，原来一个 Bot 一直这样就天天报、还不能标；
    套得太深的一行原来让巡检抛错。"""
    install(world, "query-service")
    alive(world, START)
    rows = [json.dumps({"time": (START - timedelta(minutes=m)).isoformat(), "client": "ask", "reason": "marker_only"}) for m in (1, 2, 3, 4)]
    rows.append("[" * 5000 + "]" * 5000)
    (world.settings.logs_dir / QUERY_SERVICE_FALLBACK_FILE).write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert found(world, 0) == []


def test_an_install_record_that_cannot_be_read_is_noted_not_dropped_quietly(world: World) -> None:
    """第五任 12-14：计划任务的记录（logs/schedule/installed.json）在、却读不了（不是 JSON、不是 UTF-8、套得太深、是个目录）、样子不对
    （不是对象、没有 tasks 那一串）的，原来悄悄当没装，常驻程序停着也不报。现在照巡检的老规矩记一条“这回没看”（schedule_unreadable）；
    没有这个文件的照旧是没装，不报也不记。"""
    def noted() -> tuple[list, list]:
        got = patrol_report(world.at(START).settings)
        return ([item for item in got.items if item.kind == "query_service_down"],
                [one for one in got.skipped if one.reason == SCHEDULE_UNREADABLE])

    assert noted() == ([], [])  # 没有这个文件：没装
    path = world.settings.logs_dir / "schedule" / "installed.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    for broken in (b"{not json", b"\xff\xfe", b"[" * 5000 + b"]" * 5000, b"[]", b'{"tasks": "query-service"}', b"{}", None):
        if broken is None:
            path.unlink()
            path.mkdir()
        else:
            path.write_bytes(broken)
        down, (note,) = noted()
        assert down == [] and note.kind == "checks_skipped" and note.skipped == ("query_service_down",)
        assert "installed.json" in note.message and note.library is None and note.ref is None
    path.rmdir()
    install(world, "query-service")  # 读得了：照常看（从没开起来过，报）
    down, notes = noted()
    assert notes == [] and len(down) == 1


def test_a_status_file_nested_too_deep_is_read_as_never_checked_in(world: World) -> None:
    """提速七审阅 低 4：logs/query-service.json 套得太深，原来抛 RecursionError，整个巡检起不来、别的几十样一起没看。现在跟写坏了的、
    不是 UTF-8 的一样，当没记过还活着照报。"""
    install(world, "query-service")
    for broken in (b"{not json", b"\xff\xfe", b"[" * 5000 + b"]" * 5000):
        (world.settings.logs_dir / QUERY_SERVICE_FILE).write_bytes(broken)
        got = patrol_report(world.at(START).settings)
        (down,) = [item for item in got.items if item.kind == "query_service_down"]
        assert "没记过还活着" in down.message and down.stats["alive_at"] is None
        assert [one for one in got.skipped if one.reason == QUERY_SERVICE_ERROR] == []


def test_a_fallback_reason_that_is_not_a_word_still_counts(world: World) -> None:
    """提速七审阅 低 4：走老路的日志里 reason 写成列表、对象的一行，原来拿去 frozenset 里找抛 TypeError，整个巡检起不来。这一行时间
    认得出，就是走了一回老路；不是故意不问它的那一种（marker_only 这个字），照算。"""
    install(world, "query-service")
    alive(world, START)
    rows = [{"time": (START - timedelta(minutes=minute)).isoformat(), "client": "ask", "reason": reason}
            for minute, reason in ((1, []), (2, {"why": "marker_only"}), (3, ["marker_only"]))]
    (world.settings.logs_dir / QUERY_SERVICE_FALLBACK_FILE).write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
    (item,) = found(world, 0)
    assert "开着" in item.message and item.stats["fallbacks_24h"] == 3


def test_an_unexpected_error_in_the_service_check_is_noted_and_the_rest_still_runs(world: World,
                                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """提速七审阅 低 4：看常驻查询程序的那一段出了想不到的错，跟换版本那一段一样，记一条“这回没看”（query_service_error），别的照查，
    不让一处带倒整个巡检。"""
    install(world, "query-service")  # 从没开起来过：真查是要报的
    settings = world.at(START).settings
    checked = patrol_report(settings)

    def broken(_settings):  # noqa: ANN001, ANN202
        raise TypeError("编的")

    monkeypatch.setattr(patrol, "_query_service_items", broken)
    got = patrol_report(settings)
    assert [item.kind for item in got.items] == [item.kind for item in checked.items if item.kind != "query_service_down"]
    assert got.skipped[0].to_dict() == {"kind": "checks_skipped", "reason": QUERY_SERVICE_ERROR, "skipped": ["query_service_down"],
                                        "message": "常驻查询程序那一样这回没看成（TypeError）：query_service_down"}
    assert got.skipped[1:] == checked.skipped
