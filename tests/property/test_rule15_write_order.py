"""规15（属性测试）：同一批包换先后写、分几批写、中途断了重写，账逐表一样；模型列的先后打乱，结果一样。

从包到账整条走：随机造几包话（到港日子、X1 票据放在哪一家，主人、Bot 说），一份一次收齐写完当标准；另一份照随机的先后分几批收、
每批写一回（旧的晚到就是这样），或者写到第几个窗口时出错停下、再写一回，或者假模型把抽出来的几条打乱了列。两本账逐表比：写的时刻、
自增的编号、索引页、跑的记录不算；待确认里“当时引的是哪几句”也不算（头一回问的时候引的，照设计跟着先后变，H3.23 B2 的复核）。

钉的老毛病：`1749e28`（增量写和整本重建不一样；按批次先后写，没按正文最早一句）、`aa64902` 4（同一句里“旧的哪天不管了 + 新的”，
模型列的先后不同结果不同）、`9795bd0` 6（亲属的具体说法取写的先后）、`c7dc5c0`（写账断在中间，留下两份说法）。
管的代码：pipeline/write.py 的写账（一个窗口一个事务）、run_write；pipeline/merge.py。
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from hypothesis import assume, event, example, given
from hypothesis import strategies as st
from props_world import (
    ARRIVALS,
    BOT,
    EAST,
    HARBOR,
    OWNER,
    Line,
    Move,
    Packet,
    arrival,
    desk,
    interrupted_write,
    talk,
    tier,
)

SKIP = ("review_queue.quotes",)


# 说法的编号带着它在模型那份回答里排第几（同一句话列了两条一样的，谁是 #0 谁是 #1 跟着先后换）：换先后比的时候不算，说法的内容照比
CLAIM_IDS = ("fact_claims.claim_id", "relation_claims.claim_id")


def without_positions(content: dict) -> dict:
    """隔离表里记着那一条在模型回答里排第几（index）：换先后比的时候拿掉，别的照比。"""
    found = dict(content)
    table = found.get("quarantine", [])
    columns = QUARANTINE_COLUMNS
    rows = []
    for row in table:
        values = dict(zip(columns, row, strict=True))
        payload = json.loads(values["payload"])
        payload.pop("index", None)
        values["payload"] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        rows.append(tuple(values.values()))
    found["quarantine"] = sorted(rows, key=repr)
    return found


# content() 里隔离表留下的那几列（写的时刻、自增编号不算），照表的先后
QUARANTINE_COLUMNS = ("packet_id", "revision", "item_kind", "payload", "reason", "rule_id", "rule_version", "window_id")


def written(template: Path, batches: list[list[Packet]], *, skip: tuple[str, ...] = (), **options: object) -> tuple[dict, str]:
    with desk(template, **options) as here:
        for batch in batches:
            here.deliver(batch)
            here.write()
        return here.content(skip=SKIP + skip), here.transcript()


def differences(one: dict, other: dict) -> str:
    lines = []
    for table in sorted(set(one) | set(other)):
        if one.get(table) != other.get(table):
            only_one = [row for row in one.get(table, []) if row not in other.get(table, [])]
            only_other = [row for row in other.get(table, []) if row not in one.get(table, [])]
            lines.append(f"{table}：只在一次写完的那本 {only_one[:3]}；只在另一本 {only_other[:3]}")
    return "\n".join(lines)


LATE_OLD = [Packet(3, (Line(45, OWNER, arrival("12-09")),)), Packet(2, (Line(45, OWNER, arrival("12-03")),))]
MOVED_LATE = [Packet(5, (Line(45, OWNER, Move(EAST.name, day=4).text()),)), Packet(2, (Line(45, OWNER, Move(HARBOR.name).text()),)),
              Packet(3, (Line(46, BOT, Move(HARBOR.name, out=True).text(BOT)),))]


@tier(ci=10)
@given(chosen=talk(), seed=st.integers(0, 10**6), cuts=st.integers(1, 3))
@example(chosen=LATE_OLD, seed=0, cuts=2)
@example(chosen=MOVED_LATE, seed=0, cuts=3)
def test_any_order_and_any_batches_give_the_same_ledger(template: Path, chosen: list[Packet], seed: int, cuts: int) -> None:
    once, _ = written(template, [chosen])
    shuffled = list(chosen)
    random.Random(seed).shuffle(shuffled)
    size = -(-len(shuffled) // cuts)
    batches = [shuffled[start:start + size] for start in range(0, len(shuffled), size)]
    split, transcript = written(template, batches)
    assert split == once, f"分 {len(batches)} 批（{[[p.packet_id for p in b] for b in batches]}）和一次写完不一样：\n" \
                          f"{differences(once, split)}\n{transcript}"


def same_value_twice_in_a_minute(chosen: list[Packet]) -> bool:
    """毛病 4 那一种：同一个包、同一分钟里两句说了同一个到港日子（事实的代表说法看模型列的先后）。"""
    for packet in chosen:
        said = [(line.minute, value) for line in packet.lines for value in ARRIVALS if value in line.text]
        if len(said) != len(set(said)):
            return True
    return False


@tier(ci=10)
@given(chosen=talk(), seed=st.integers(0, 10**6))
def test_the_order_the_model_lists_things_in_does_not_matter(template: Path, chosen: list[Packet], seed: int) -> None:
    assume(not same_value_twice_in_a_minute(chosen))
    once, _ = written(template, [chosen], skip=CLAIM_IDS)
    shuffled, transcript = written(template, [chosen], shuffle=seed, skip=CLAIM_IDS)
    once, shuffled = without_positions(once), without_positions(shuffled)
    assert shuffled == once, f"模型换个先后列：\n{differences(once, shuffled)}\n{transcript}"


OWNER_AND_BOT_SAME_MINUTE = [Packet(2, (Line(45, OWNER, arrival("12-11")), Line(45, BOT, arrival("12-11", BOT))))]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 4：同一个包、同一分钟里主人、Bot 先后说了同一个值，事实的代表说法（说话人、"
                                        "文字、时间取它的）照说法编号排，编号带着模型列的先后：模型先列 Bot 那句，事实就记成 Bot 说的"
                                        "（关系那边 A2 已经改成先按行号）")
def test_the_fact_is_said_by_whoever_said_it_first_in_the_minute(template: Path) -> None:
    assert same_value_twice_in_a_minute(OWNER_AND_BOT_SAME_MINUTE)
    for seed in range(4):  # 有一种打乱会把 Bot 那句排在前面
        with desk(template, shuffle=seed) as here:
            here.deliver(OWNER_AND_BOT_SAME_MINUTE)
            here.write()
            assert [tuple(row) for row in here.rows("SELECT speaker, speaker_role FROM facts")] == [("我", "owner")], seed


@tier(ci=10)
@given(chosen=talk(), stop=st.integers(1, 6), steps=st.integers(1, 400))
def test_a_write_that_stops_halfway_and_runs_again_ends_the_same(template: Path, chosen: list[Packet], stop: int, steps: int) -> None:
    """写到第 stop 个窗口时，账本那一头出错停下（SQLite 跑了 steps 步以后被打断，像磁盘、锁出了事），再写一回。"""
    once, _ = written(template, [chosen])
    with desk(template) as here:
        here.deliver(chosen)
        here.must("extract", "--library", "prod", "--fake")
        with interrupted_write(window=stop, steps=steps):
            code = here.run("write", "--library", "prod", "--fake", "--fake-embeddings")
        event(f"头一回写账退出码 {code}")  # 打断了的是 5（“错误：interrupted”），没走到第 stop 个窗口的是 0
        here.write()
        again = here.content(skip=SKIP)
        assert again == once, f"停在第 {stop} 个窗口、再写一回：\n{differences(once, again)}\n{here.transcript()}"
