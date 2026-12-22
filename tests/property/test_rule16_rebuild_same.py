"""规16（属性测试）：从原文和人的决定整本重建出来的账，和一步步写出来的一样。

一步步：随机几包话分几批收、写账，中间随机冻结一条、定一条待确认、撤回一个包（都走命令行）。整本重建：照 `javmem rebuild`
那几步，只是在这个进程里跑：旧账导出决定（review --export）和撤回记录（withdraw --export），一个新的数据目录先导撤回记录、
收现行的包、抽、写账，再导回决定（review --import）。两本账比“说的是什么”：每条事实、每条关系现在什么样（值、状态、冻结、
被谁替代、日子），待确认有哪几条、定了什么（里面的编号换成它说的是哪个值、哪一家）。撤回了的不比（新账本里本来就没有）。

钉的老毛病：`2e68338`（冻结标记和决定整本重建以后丢了）、B2（冻结着、还在等主人定的关系，整本重建以后变成已结束）、
`1749e28`（增量和重建不一样）。管的代码：rebuild.py、decisions.py（导出导回）、pipeline/write.py。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import assume, event, example, given
from hypothesis import strategies as st
from props_world import BOT, EXTERNAL, HARBOR, OWNER, Desk, Line, Move, Packet, arrival, desk, talk, tier

ACTIONS = ("freeze", "decide", "withdraw")


def act(here: Desk, action: str, pick: int, keep: str) -> str:
    """做一件人做的事，回一句记下做了什么（没东西可做的回空）。"""
    if action == "freeze":
        items = [("--fact", row[0]) for row in here.rows("SELECT fact_id FROM facts WHERE frozen = 0 AND withdrawn_at IS NULL ORDER BY 1")]
        items += [("--relation", row[0]) for row in here.rows(
            "SELECT relation_id FROM relations WHERE frozen = 0 AND withdrawn_at IS NULL ORDER BY 1")]
        if not items:
            return ""
        flag, item = items[pick % len(items)]
        here.must("freeze", "--library", "prod", flag, item)
        return f"冻结 {item}"
    if action == "decide":
        rows = here.rows("SELECT review_id, kind FROM review_queue WHERE decided_at IS NULL ORDER BY review_id")
        if not rows:
            return ""
        row = rows[pick % len(rows)]
        code = here.run("review", "--library", "prod", "--decide", str(row["review_id"]), "--keep", keep)
        return f"定 #{row['review_id']}（{row['kind']}）{keep} → {code}"
    packets = [row[0] for row in here.rows(
        "SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL ORDER BY 1")]
    if not packets:
        return ""
    packet = packets[pick % len(packets)]
    here.must("withdraw", "--library", "prod", "--packet", packet)
    return f"撤回 {packet}"


def meaning(here: Desk) -> dict[str, list]:
    """账上说的是什么：编号换成它说的值、哪一家哪一段。"""
    facts = {row["fact_id"]: row for row in here.rows("SELECT * FROM facts WHERE withdrawn_at IS NULL")}
    relations = {row["relation_id"]: row for row in here.rows(
        "SELECT r.*, e.canonical_name AS bank FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
        " WHERE r.withdrawn_at IS NULL")}

    def name(item: object) -> object:
        if isinstance(item, str) and item in facts:
            return f"事实 {facts[item]['value']}"
        if isinstance(item, str) and item in relations:
            row = relations[item]
            return f"关系 {row['bank']} {row['valid_from']}"
        if isinstance(item, list):
            return sorted((name(one) for one in item), key=repr)
        if isinstance(item, dict):
            return {key: name(value) for key, value in sorted(item.items())}
        return item

    return {
        "facts": sorted((row["value"], row["status"], row["pending_reason"], row["frozen"], name(row["superseded_by"]),
                         row["superseded_at"], row["as_of"]) for row in facts.values()),
        "relations": sorted(((row["bank"], row["state"], row["valid_from"], row["valid_to"], row["valid_to_basis"], row["status"],
                              row["pending_reason"], row["frozen"], name(row["superseded_by"]), row["as_of"])
                             for row in relations.values()), key=repr),
        "review": sorted(((row["kind"], json.dumps(name(json.loads(row["claims"])), ensure_ascii=False, sort_keys=True),
                           row["decision"], row["decided_by"])
                          for row in here.rows("SELECT kind, claims, decision, decided_by FROM review_queue")), key=repr),
    }


def stale_conflict(here: Desk) -> bool:
    """B9 那一种：一条和冻结的冲突、还没处理的待确认，新说的那一条后来又被替代了（两边已经不冲突了，还挂着问）。"""
    return bool(here.rows(
        "SELECT 1 FROM review_queue AS q JOIN facts AS f ON f.fact_id = json_extract(q.claims, '$.new')"
        " WHERE q.kind = 'frozen_conflict' AND q.decided_at IS NULL AND (f.superseded_by IS NOT NULL OR f.status != 'pending')"))


def two_frozen_values(here: Desk) -> bool:
    """B21 那一种：同一组事实里两个值都冻结着（整本重建以后会再挂一条要问的）。"""
    return bool(here.rows("SELECT group_key FROM facts WHERE frozen = 1 AND withdrawn_at IS NULL AND group_key IS NOT NULL"
                          " GROUP BY group_key HAVING count(*) > 1"))


def step_by_step(template: Path, batches: list[list[Packet]], actions: list[tuple[str, int, str]], *,  # noqa: ANN201
                 allow_known: bool = False):
    """一批一批收、写，每批之后做一件人做的事；回账上说的、导出的决定和撤回记录、做了什么。"""
    with desk(template, follow=True) as here:
        done = []
        for number, batch in enumerate(batches):
            here.deliver(batch)
            here.write()
            if number < len(actions):
                done.append(act(here, *actions[number]))
        for extra in actions[len(batches):]:
            done.append(act(here, *extra))
        decisions, withdrawals = here.root / "decisions.json", here.root / "withdrawals.json"
        here.must("review", "--library", "prod", "--export", str(decisions))
        here.must("withdraw", "--library", "prod", "--export", str(withdrawals))
        current = {row[0] for row in here.rows("SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL")}
        if not allow_known:
            assume(not two_frozen_values(here) and not stale_conflict(here))  # B21、B9 没修，另有两条钉着
        return meaning(here), decisions.read_bytes(), withdrawals.read_bytes(), current, [one for one in done if one], here.transcript()


def rebuilt(template: Path, chosen: list[Packet], decisions: bytes, withdrawals: bytes, current: set[str]):  # noqa: ANN201
    with desk(template, follow=True) as here:
        (here.root / "decisions.json").write_bytes(decisions)
        (here.root / "withdrawals.json").write_bytes(withdrawals)
        here.must("withdraw", "--library", "prod", "--import", str(here.root / "withdrawals.json"))
        here.deliver([packet for packet in chosen if packet.packet_id in current])
        here.write()
        code = here.run("review", "--library", "prod", "--import", str(here.root / "decisions.json"))
        assert code in (0, 1), here.transcript()
        return meaning(here), here.transcript()


actions = st.lists(st.tuples(st.sampled_from(ACTIONS), st.integers(0, 99), st.sampled_from(("frozen", "new", "both"))), max_size=4)

FROZEN_THEN_MOVED = [Packet(2, (Line(45, OWNER, Move(HARBOR.name).text()),)),
                     Packet(5, (Line(45, BOT, Move(HARBOR.name, out=True).text(BOT)),))]
FROZEN_FACT = [Packet(2, (Line(45, OWNER, arrival("12-03")),)), Packet(3, (Line(45, EXTERNAL, arrival("12-09", EXTERNAL)),))]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 5：体检 B21 没修。同一组事实两个值都冻结着（冲突那一条"
                                                             "冻结时就关了），整本重建以后又挂出一条要问的")
def test_b21_two_frozen_values_are_not_asked_again_after_a_rebuild(template: Path) -> None:
    old, decisions, withdrawals, current, _, _ = step_by_step(template, [FROZEN_FACT], [("freeze", 0, "frozen")] * 2,
                                                             allow_known=True)
    new, after = rebuilt(template, FROZEN_FACT, decisions, withdrawals, current)
    assert new["review"] == old["review"], after


SAID_AGAIN_AFTER_FREEZE = [[Packet(2, (Line(45, OWNER, arrival("12-11")),))],
                           [Packet(3, (Line(45, OWNER, arrival("12-03")),)), Packet(4, (Line(45, OWNER, arrival("12-11")),))]]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 6：体检 B9 没修。冻结了 12-11，后来说 12-03（进待确认），"
                                                             "再后来又说回 12-11：两边已经不冲突了，一步步写的账里那条待确认还挂着问；"
                                                             "整本重建导回时认出不冲突了、不挂")
def test_b9_a_conflict_that_went_away_is_not_asked(template: Path) -> None:
    old, decisions, withdrawals, current, _, before = step_by_step(template, SAID_AGAIN_AFTER_FREEZE, [("freeze", 0, "frozen")],
                                                                   allow_known=True)
    new, after = rebuilt(template, [packet for batch in SAID_AGAIN_AFTER_FREEZE for packet in batch], decisions, withdrawals, current)
    assert old["review"] == new["review"], f"一步步：{old['review']}\n重建：{new['review']}"


@tier(ci=12)
@given(chosen=talk((OWNER, BOT, EXTERNAL)), steps=actions, cuts=st.integers(1, 3))
@example(chosen=FROZEN_THEN_MOVED, steps=[("freeze", 0, "frozen")], cuts=2)
@example(chosen=FROZEN_FACT, steps=[("freeze", 0, "frozen"), ("decide", 0, "both")], cuts=2)
def test_rebuilding_from_packets_and_decisions_says_the_same(template: Path, chosen: list[Packet], steps: list, cuts: int) -> None:
    size = -(-len(chosen) // cuts)
    batches = [chosen[start:start + size] for start in range(0, len(chosen), size)]
    old, decisions, withdrawals, current, done, before = step_by_step(template, batches, steps)
    for one in done:
        event(f"做了：{one.split()[0]}")  # 冻结、定、撤回各做了多少回（--hypothesis-show-statistics 看）
    new, after = rebuilt(template, chosen, decisions, withdrawals, current)
    for part in old:
        assert new[part] == old[part], (f"{part}：做了 {done}\n一步步：{old[part]}\n重建：{new[part]}\n—— 一步步 ——\n{before}"
                                        f"\n—— 重建 ——\n{after}")
