"""规19（属性测试）：a 冻结的、主人定过的，不被自动顶掉、不被别人说的结束或替代改掉，冲突进待确认；b 导出再导回、整本重建以后，冻结
标记、定过的决定、待确认不丢、不重、不变；c 待确认每一对只进一次，引的东西都在，等着定的每一条都有它那一行。

随机几包话（到港日子、X1 票据放在哪一家；主人、Bot、Bot 转的外部内容说）分几批收、写账，批和批之间随机做人做的事：冻结一条、解除冻结、
定一条待确认（留原值、用新值、两边都留）、撤回一个包。都走命令行。

- a：只冻结、不做别的时，冻结的那几条从冻结那一刻起，值、状态、关系的日子都不变，事实不被替代；
- b：导出决定，整本重建（新数据目录收现行的包、写账、导回），再导出一回，两份一样（编号、时刻不算）；
- c：每一对（冻结的, 新说的）没处理的待确认最多一行；没处理的引的事实、关系都在账上；等着定的（冲突挂起来的）都有一行没处理的待确认。

钉的老毛病：`9795bd0` 3（冻结着的关系被别人说的“结束”结束了）、`523f18b`（冻结的事实被自动替代；同一对进了两回）、`804a911` 1（导回定过
“不要”的又写出来）、`227f2be`（合并、导回以后定过的那一对又进一条）、`b41b3d2`（两条冻结的值之间同一对只进一次）。B9（不冲突了还在问）、
B21（两个值都冻结着，重建以后又问）没修，见规16 那两条；这里碰上就跳过。管的代码：review.py、decisions.py、pipeline/write.py 的冻结、待确认。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import assume, event, example, given
from hypothesis import strategies as st
from props_world import BOT, EXTERNAL, HARBOR, OWNER, Desk, Line, Move, Packet, arrival, desk, talk, tier
from test_rule16_rebuild_same import stale_conflict, two_frozen_values


def frozen_view(here: Desk) -> dict[str, tuple]:
    """冻结着的每一条：事实（值、状态、被谁替代），关系（哪一家、状态、开始、结束）。"""
    found = {row["fact_id"]: ("事实", row["value"], row["status"], row["superseded_by"])
             for row in here.rows("SELECT * FROM facts WHERE frozen = 1 AND withdrawn_at IS NULL")}
    found |= {row["relation_id"]: ("关系", row["object_entity_id"], row["state"], row["valid_from"], row["valid_to"])
              for row in here.rows("SELECT * FROM relations WHERE frozen = 1 AND withdrawn_at IS NULL")}
    return found


def act(here: Desk, action: str, pick: int, keep: str) -> str:
    """做一件人做的事（照 pick 在能做的里挑一个），回记下做了什么；没东西可做的回空。"""
    if action in ("freeze", "unfreeze"):
        frozen = int(action == "unfreeze")
        items = [("--fact", row[0]) for row in here.rows(
            "SELECT fact_id FROM facts WHERE frozen = ? AND withdrawn_at IS NULL ORDER BY 1", frozen)]
        items += [("--relation", row[0]) for row in here.rows(
            "SELECT relation_id FROM relations WHERE frozen = ? AND withdrawn_at IS NULL ORDER BY 1", frozen)]
        if not items:
            return ""
        flag, item = items[pick % len(items)]
        here.must("freeze", "--library", "prod", flag, item, *(["--undo"] if frozen else []))
        return f"{'解除冻结' if frozen else '冻结'} {item}"
    if action == "decide":
        rows = here.rows("SELECT review_id, kind FROM review_queue WHERE decided_at IS NULL ORDER BY review_id")
        if not rows:
            return ""
        row = rows[pick % len(rows)]
        code = here.run("review", "--library", "prod", "--decide", str(row["review_id"]), "--keep", keep)
        return f"定 #{row['review_id']}（{row['kind']}）{keep} → {code}"
    packets = [row[0] for row in here.rows("SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL ORDER BY 1")]
    if not packets:
        return ""
    packet = packets[pick % len(packets)]
    here.must("withdraw", "--library", "prod", "--packet", packet)
    return f"撤回 {packet}"


def batches_of(chosen: list[Packet], cuts: int) -> list[list[Packet]]:
    size = -(-len(chosen) // cuts)
    return [chosen[start:start + size] for start in range(0, len(chosen), size)]


# ---------- a：冻结的不被自动改掉 ----------


FROZEN_RELATION_ENDED = [Packet(2, (Line(45, OWNER, Move(HARBOR.name).text()),)),
                         Packet(4, (Line(45, BOT, Move(HARBOR.name, out=True).text(BOT)),))]
FROZEN_FACT_REPLACED = [Packet(2, (Line(45, OWNER, arrival("12-03")),)), Packet(3, (Line(45, OWNER, arrival("12-09")),))]


@tier(ci=8)
@given(chosen=talk((OWNER, BOT, EXTERNAL)), cuts=st.integers(2, 3), picks=st.lists(st.integers(0, 99), min_size=1, max_size=3))
@example(chosen=FROZEN_RELATION_ENDED, cuts=2, picks=[0])
@example(chosen=FROZEN_FACT_REPLACED, cuts=2, picks=[0])
def test_frozen_items_are_not_changed_by_what_is_said_later(template: Path, chosen: list[Packet], cuts: int, picks: list[int]) -> None:
    with desk(template) as here:
        kept: dict[str, tuple] = {}
        for number, batch in enumerate(batches_of(chosen, cuts)):
            here.deliver(batch)
            here.write()
            now = frozen_view(here)
            for item, view in kept.items():
                assert now.get(item) == view, f"冻结的 {item} 变了：冻结时 {view}，现在 {now.get(item)}\n{here.transcript()}"
            if number < len(picks):
                done = act(here, "freeze", picks[number], "frozen")
                if done:
                    item = done.split()[1]
                    kept[item] = frozen_view(here)[item]
        for item, view in kept.items():
            assert view[0] != "事实" or view[3] is None, f"冻结的事实 {item} 被替代了：{view}\n{here.transcript()}"
        event(f"冻结了 {len(kept)} 条")


# ---------- c：待确认一对一行，都对得上 ----------

ACTIONS = ("freeze", "unfreeze", "decide", "withdraw")
actions = st.lists(st.tuples(st.sampled_from(ACTIONS), st.integers(0, 99), st.sampled_from(("frozen", "new", "both"))), max_size=5)


def review_problems(here: Desk) -> list[str]:
    facts = {row[0]: row for row in here.rows("SELECT fact_id, status, pending_reason, withdrawn_at FROM facts")}
    relations = {row[0]: row for row in here.rows("SELECT relation_id, status, pending_reason, withdrawn_at FROM relations")}
    problems, pairs = [], {}
    open_refs: set[str] = set()
    for row in here.rows("SELECT review_id, kind, claims FROM review_queue WHERE decided_at IS NULL"):
        claims = json.loads(row["claims"])
        refs = [claims.get(key) for key in ("fact", "relation", "frozen", "new")] + list(claims.get("relations") or [])
        refs = [ref for ref in refs if isinstance(ref, str) and ref[:1] in "FR" and len(ref) == 17]
        open_refs |= set(refs)
        missing = [ref for ref in refs if ref not in facts and ref not in relations]
        if missing:
            problems.append(f"没处理的 #{row['review_id']}（{row['kind']}）引的 {missing} 账上没有")
        if row["kind"] == "frozen_conflict":
            pair = (claims.get("frozen"), claims.get("new"))
            pairs[pair] = pairs.get(pair, 0) + 1
    problems += [f"同一对 {pair} 没处理的有 {count} 行" for pair, count in pairs.items() if count > 1]
    waiting = [item for item, row in [*facts.items(), *relations.items()]
               if row["status"] == "pending" and row["pending_reason"] == "frozen_conflict" and row["withdrawn_at"] is None]
    problems += [f"{item} 挂着等定（frozen_conflict），可没有一行没处理的待确认引它" for item in waiting if item not in open_refs]
    return problems


@tier(ci=8)
@given(chosen=talk((OWNER, BOT, EXTERNAL)), steps=actions, cuts=st.integers(1, 3))
@example(chosen=FROZEN_FACT_REPLACED, steps=[("freeze", 0, "frozen"), ("decide", 0, "new")], cuts=2)
def test_each_conflict_is_asked_once_and_points_at_what_is_there(template: Path, chosen: list[Packet], steps: list, cuts: int) -> None:
    with desk(template, follow=True) as here:
        done = []
        batches = batches_of(chosen, cuts)
        for number, batch in enumerate(batches):
            here.deliver(batch)
            here.write()
            if number < len(steps):
                done.append(act(here, *steps[number]))
        for extra in steps[len(batches):]:
            done.append(act(here, *extra))
        assume(not stale_conflict(here) and not two_frozen_values(here))  # B9、B21 没修（规16 那两条钉着）
        problems = review_problems(here)
        assert not problems, f"做了 {[one for one in done if one]}：{problems}\n{here.transcript()}"
        for one in done:
            if one:
                event(f"做了：{one.split()[0]}")


# ---------- b：导出、重建、导回，再导出一样 ----------


def exported(path: Path) -> object:
    """导出文件里比的那几样：时刻、自增编号不算。"""
    def clean(value: object) -> object:
        if isinstance(value, dict):
            return {key: clean(item) for key, item in sorted(value.items())
                    if key not in ("exported_at", "decided_at", "created_at", "updated_at", "review_id", "at", "code")}
        if isinstance(value, list):
            return sorted((clean(item) for item in value), key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
        return value
    return clean(json.loads(path.read_text(encoding="utf-8")))


@tier(ci=8)
@given(chosen=talk((OWNER, BOT, EXTERNAL)), steps=actions, cuts=st.integers(1, 3))
@example(chosen=FROZEN_RELATION_ENDED, steps=[("freeze", 0, "frozen")], cuts=2)
def test_export_rebuild_import_and_export_again_gives_the_same_file(template: Path, chosen: list[Packet], steps: list, cuts: int) -> None:
    with desk(template, follow=True) as here:
        done = []
        batches = batches_of(chosen, cuts)
        for number, batch in enumerate(batches):
            here.deliver(batch)
            here.write()
            if number < len(steps):
                done.append(act(here, *steps[number]))
        assume(not stale_conflict(here) and not two_frozen_values(here))  # B9、B21 没修
        first, withdrawals = here.root / "decisions.json", here.root / "withdrawals.json"
        here.must("review", "--library", "prod", "--export", str(first))
        here.must("withdraw", "--library", "prod", "--export", str(withdrawals))
        current = {row[0] for row in here.rows("SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL")}
        files = first.read_bytes(), withdrawals.read_bytes()
        before = exported(first)
    with desk(template, follow=True) as fresh:
        (fresh.root / "decisions.json").write_bytes(files[0])
        (fresh.root / "withdrawals.json").write_bytes(files[1])
        fresh.must("withdraw", "--library", "prod", "--import", str(fresh.root / "withdrawals.json"))
        fresh.deliver([packet for packet in chosen if packet.packet_id in current])
        fresh.write()
        assert fresh.run("review", "--library", "prod", "--import", str(fresh.root / "decisions.json")) in (0, 1), fresh.transcript()
        again = fresh.root / "again.json"
        fresh.must("review", "--library", "prod", "--export", str(again))
        after = exported(again)
        assert after == before, f"做了 {[one for one in done if one]}：再导出一回不一样\n头一回：{before}\n再一回：{after}\n{fresh.transcript()}"
