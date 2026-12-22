"""隐式不变量第 3 块：点名共享（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩（docs 里点名共享那一节、share.py、写账的 _follow_shares，管理操作笔记“点名共享”那几条）：
- 共享清单记着“生效”的，只看通用区的身份查得到共享出去的那一条；记着收回、删了、藏着的，查不到；
- 藏着的总有一条待确认能定（或者主人定过“接着藏着”）；
- 同一条原条最多一条共享还活着（等确认、生效、藏着）；
- 通用区看得到的那一条，照着写的原句都没撤回过（主人放回来担保过的除外）。

怎么证：照“样子”宽度优先地走，跑真代码。小世界是点名共享测试那个（业务区一包、财务区一包，几种身份）。样子 = 每一次共享的
状态、原条在不在（现行、被替代、没了）、业务区那一包和原句撤没撤、删没删、有几包说过原条、共享的小包撤没撤、开着的共享
待确认是哪几种。每到一个新样子存一份数据目录；十来种事件（共享、收回、撤原条那一包、撤原条、解除撤回再写账、撤共享的小包、
定待确认的每一种定法、原条被后来的话替代、再有一包说同一句、彻底删除原条那一包）每种在拷贝上做一遍，查上面几条，新样子排队。
每个样子每种事件只做一次，比把事件逐串全排少得多。平时走 2 步，深的那一档走 4 步。
"""

from __future__ import annotations

import shutil
import sqlite3
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World, build_packet
from inv_scope import FULL
from share_world import DESK_LINE, build, extract
from test_share_fact import ask, ids, share
from test_share_follow import DESK_ID, LATER, later_extract
from test_write import write

from javmem.application.extraction.write import DECISIONS
from javmem.application.governance import share as sharing
from javmem.application.governance.review import open_items
from javmem.application.governance.withdraw import purge, unwithdraw, withdraw
from javmem.application.query.raw_search import raw_search
from javmem.application.query.tools import memory_search

LATER_ID = "2026-12-09_2330_desk-bot"  # 后来那一包（同一个人换了工作单位）
AGAIN_ID = "2026-12-09_0930_desk-bot"  # 又一包说了原条那一句
AGAIN = build_packet(stamp="2026-12-09_0930", created_at="2026-12-09T09:30:00+08:00", covers_from="2026-12-09T00:00:00+08:00",
                     covers_to="2026-12-09T09:30:00+08:00", body=f"## 原话 · 09:00\n- [09:00] 我：{DESK_LINE}\n")
LIVE = ("pending", "active", "hidden")


def read(world: World, sql: str, *params: object) -> list[sqlite3.Row]:
    """只读地查一句（不走 open_ledger：每次都核一遍升版，走一步要查十几回，太慢）。"""
    conn = sqlite3.connect(f"{world.settings.library('prod').db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def origin_of(world: World) -> str | None:
    """原条：业务区那一条“工作单位 示例物流”（被替代了也还是它）；没了回 None。"""
    rows = read(world, "SELECT fact_id FROM facts WHERE attribute = '工作单位' AND value = '示例物流'"
                      " AND EXISTS (SELECT 1 FROM json_each(scope_partitions) WHERE value = 'business')")
    return str(rows[0]["fact_id"]) if rows else None


def shares(world: World) -> list[dict[str, object]]:
    return [dict(row) for row in read(world, "SELECT share_id, state, packet_id, item_id, origin_id FROM shares ORDER BY share_id")]


def open_share_reviews(world: World) -> list[tuple[int, str]]:
    conn = sqlite3.connect(f"{world.settings.library('prod').db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [(item.review_id, item.kind) for item in open_items(conn, world.settings) if item.kind.startswith("share_")]
    finally:
        conn.close()


def packet_state(world: World, packet_id: str) -> str:
    rows = read(world, "SELECT state, withdrawn_at, purged_at FROM packets WHERE packet_id = ? ORDER BY revision DESC", packet_id)
    if not rows:
        return "没有"
    row = rows[0]
    return "删了" if row["purged_at"] else "撤了" if row["withdrawn_at"] else str(row["state"])


def picture(world: World) -> tuple[object, ...]:
    """这一刻的“样子”（排队、去重用）。"""
    origin = origin_of(world)
    status = read(world, "SELECT status, superseded_by IS NOT NULL AS old FROM facts WHERE fact_id = ?", origin)[0] if origin else None
    desk_line = read(world, "SELECT withdrawn_at IS NOT NULL AS gone FROM raw_sentences WHERE packet_id = ? AND text LIKE ?",
                           DESK_ID, f"%{DESK_LINE[:6]}%")
    return (
        tuple(str(one["state"]) for one in shares(world)),
        "没有" if status is None else "被替代" if status["old"] else str(status["status"]),
        packet_state(world, DESK_ID), bool(desk_line and desk_line[0]["gone"]),
        packet_state(world, AGAIN_ID), packet_state(world, LATER_ID),
        tuple(packet_state(world, str(one["packet_id"])) for one in shares(world)),
        tuple(sorted(kind for _, kind in open_share_reviews(world))),
    )


# ---------- 事件：每个都跑真代码；做不了的（这个样子不适用）回 False ----------

Event = Callable[[World], bool]
DRY = False  # True 时事件只回“这个样子能不能做”，不动账（走的时候先问，做不了的不拷数据目录）


def do_share(world: World) -> bool:
    origin = origin_of(world)
    if origin is None or any(one["state"] in LIVE for one in shares(world)):
        return False
    if DRY:
        return True
    try:
        share(world, origin)
    except sharing.ShareError:
        return False
    return True


def do_undo(world: World) -> bool:
    live = [one for one in shares(world) if one["state"] in LIVE]
    if not live:
        return False
    if DRY:
        return True
    sharing.undo_share(world.settings, "prod", int(live[-1]["share_id"]))
    return True


def do_withdraw_packet(world: World) -> bool:
    if packet_state(world, DESK_ID) != "current":
        return False
    if DRY:
        return True
    withdraw(world.settings, "prod", packets=[DESK_ID])
    return True


def do_withdraw_fact(world: World) -> bool:
    origin = origin_of(world)
    if origin is None:
        return False
    if DRY:
        return True
    withdraw(world.settings, "prod", facts=[origin])
    return True


def do_unwithdraw(world: World) -> bool:
    if packet_state(world, DESK_ID) != "撤了":
        return False
    if DRY:
        return True
    unwithdraw(world.settings, "prod", [DESK_ID])
    write(world, extract).close()
    return True


def do_withdraw_small(world: World) -> bool:
    current = [str(one["packet_id"]) for one in shares(world) if packet_state(world, str(one["packet_id"])) == "current"]
    if not current:
        return False
    if DRY:
        return True
    withdraw(world.settings, "prod", packets=[current[-1]])
    return True


def do_supersede(world: World) -> bool:
    if packet_state(world, LATER_ID) != "没有" or origin_of(world) is None:
        return False
    if DRY:
        return True
    world.drop("inbox/desk-bot", LATER)
    world.intake()
    write(world, later_extract).close()
    return True


def do_restate(world: World) -> bool:
    if packet_state(world, AGAIN_ID) != "没有":
        return False
    if DRY:
        return True
    world.drop("inbox/desk-bot", AGAIN)
    world.intake()
    write(world, extract).close()
    return True


def do_purge(world: World) -> bool:
    if packet_state(world, DESK_ID) != "撤了":
        return False
    if DRY:
        return True
    purge(world.settings, "prod", DESK_ID)
    return True


def decider(choice: str) -> Event:
    def do(world: World) -> bool:
        for review_id, kind in open_share_reviews(world):
            if choice in DECISIONS.get(kind, ()):
                if DRY:
                    return True
                sharing.decide(world.settings, "prod", review_id, choice)
                return True
        return False
    do.__name__ = f"定成{choice}"
    return do


EVENTS: dict[str, Event] = {
    "共享": do_share, "收回": do_undo, "撤原条那一包": do_withdraw_packet, "撤原条": do_withdraw_fact,
    "解除撤回再写账": do_unwithdraw, "撤共享的小包": do_withdraw_small, "原条被替代": do_supersede,
    "再有一包说同一句": do_restate, "彻底删除原条那一包": do_purge,
    **{f"定成{choice}": decider(choice) for choice in ("keep_frozen", "drop", "keep_hidden")},
}


# ---------- 规矩 ----------

def general_sees(world: World) -> set[str]:
    """只看通用区的身份查得到的事实（memory_search）。"""
    return set(ids(ask(world, "general-bot", memory_search, {"query": "示例物流"})))


def general_raw_packets(world: World) -> set[str]:
    """只看通用区的身份在原文层查得到的句子，出自哪几个包（raw_search，句子编号是“包号#…”）。"""
    return {one.split("#", 1)[0] for one in ids(ask(world, "general-bot", raw_search, {"query": "示例物流"}))}


def problems(world: World) -> list[str]:
    found = []
    seen = general_sees(world)
    raw = general_raw_packets(world)
    rows = shares(world)
    active = {str(one["item_id"]) for one in rows if one["state"] == "active" and one["item_id"]}
    for one in rows:
        item = str(one["item_id"]) if one["item_id"] else None
        if one["state"] == "active" and item not in seen:
            found.append(f"清单说第 {one['share_id']} 次共享生效，通用区查不到")
        # 收回以后又共享了一次：共享出去的那一条照内容编号，两次是同一个编号，看得到算后一次的
        if one["state"] in ("undone", "purged", "hidden") and item in seen and item not in active:
            found.append(f"清单说第 {one['share_id']} 次共享{one['state']}，通用区还查得到")
        if one["state"] in ("undone", "purged", "hidden") and str(one["packet_id"]) in raw:
            found.append(f"清单说第 {one['share_id']} 次共享{one['state']}，通用区原文层还查得到那个小包")
    hidden = [one for one in rows if one["state"] == "hidden"]
    reviews = open_share_reviews(world)
    decided_hidden = read(world, "SELECT 1 FROM review_queue WHERE decision = 'keep_hidden'")
    if hidden and not reviews and not decided_hidden:
        found.append("藏着的共享没有一条待确认能定")
    live = [one for one in rows if one["state"] in LIVE]
    if len({one["origin_id"] for one in live}) != len(live):
        found.append("同一条原条有两条共享还活着")
    return found


def withdrawn_source_problems(world: World) -> list[str]:
    """通用区看得到的共享那一条，照着写的原句（业务区那一包的那一句）撤回了、删了，又没被主人放回来担保过。"""
    vouched = read(world, "SELECT 1 FROM review_queue WHERE decision = 'keep_frozen' AND kind = 'other'")
    gone = packet_state(world, DESK_ID) in ("撤了", "删了") or picture(world)[3]
    if gone and not vouched and any(one["state"] == "active" for one in shares(world)) and general_sees(world):
        return ["原句撤了、删了，通用区还查得到照它写的那一条"]
    return []


def applicable(event: Event, world: World) -> bool:
    """这个样子上能不能做这件事（不动账）。"""
    global DRY
    DRY = True
    try:
        return event(world)
    finally:
        DRY = False


def walk(start: World, root: Path, depth: int) -> tuple[int, int, dict[str, list[str]], dict[str, list[str]]]:
    """宽度优先：回走过的样子数、做过的事件数、每条规矩破的头一个例子（事件串）、原句那条规矩破的例子。"""
    copies = iter(range(1, 1_000_000))

    def copy(world: World) -> World:
        target = root / f"s{next(copies)}"
        shutil.copytree(world.data, target)
        return World(target, replace(world.settings, data_dir=target))

    first = copy(start)
    seen = {picture(first): ()}
    queue = deque([(first, ())])
    steps = 0
    broken: dict[str, list[str]] = {}
    source: dict[str, list[str]] = {}
    while queue:
        world, path = queue.popleft()
        if len(path) >= depth:
            continue
        for name, event in EVENTS.items():
            if not applicable(event, world):
                continue
            trial = copy(world)
            if not event(trial):
                shutil.rmtree(trial.data, ignore_errors=True)
                continue
            steps += 1
            route = [*path, name]
            for problem in problems(trial):
                broken.setdefault(problem, route)
            for problem in withdrawn_source_problems(trial):
                source.setdefault(problem, route)
            shape = picture(trial)
            if shape in seen:
                shutil.rmtree(trial.data, ignore_errors=True)
                continue
            seen[shape] = tuple(route)
            queue.append((trial, tuple(route)))
    return len(seen), steps, broken, source


@pytest.fixture(scope="module")
def walked(tmp_path_factory: pytest.TempPathFactory) -> tuple[int, int, dict[str, list[str]], dict[str, list[str]]]:
    import os

    monkeypatch = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("share")
    try:
        for name in [one for one in os.environ if one.startswith("JAVMEM_")]:  # 比每条测试的 clean_env 先跑
            monkeypatch.delenv(name)
        start = build(root / "start", monkeypatch)
        monkeypatch.setenv("JAVMEM_TIMEZONE", "+08:00")
        return walk(start, root, 4 if FULL else 2)
    finally:
        monkeypatch.undo()


def test_share_list_and_what_general_sees_agree(walked: tuple[int, int, dict[str, list[str]], dict[str, list[str]]]) -> None:
    states, steps, broken, _ = walked
    assert states > 5 and steps > 10, "走得太少，这一回什么都没证"
    assert not broken, broken


def test_withdrawn_sources_seen_in_the_walk_all_come_from_the_known_case(
        walked: tuple[int, int, dict[str, list[str]], dict[str, list[str]]]) -> None:
    """走的时候碰上的“照撤了的原句写的还看得到”，都是下面 INV-3-1 那一种：原条另有一包说过同一句。"""
    _, _, _, source = walked
    assert all("再有一包说同一句" in route for route in source.values()), source


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="INV-3-1（体检“原句没撤回过”撞出来的 2 处，没修）：原条有两包说，共享出去的那句照第一包写；"
                                       "撤回第一包以后原条靠第二包还在，共享的照旧生效，通用区照样查得到照撤了的原句写的那一条。"
                                       "见《隐式不变量-找到的反例》")
def test_general_never_sees_a_share_written_from_a_withdrawn_sentence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = build(tmp_path, monkeypatch)
    for name in ("再有一包说同一句", "共享", "撤原条那一包"):
        assert EVENTS[name](world), name
    assert not problems(world), problems(world)
    assert not withdrawn_source_problems(world)
