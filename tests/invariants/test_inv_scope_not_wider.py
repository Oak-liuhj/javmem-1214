"""隐式不变量（第六节随机那张归这边的）：看得到的事实，范围不比撑着它的包宽；冻结的跟着包收窄，永远不放宽（INV-S-1，体检 B6，D340）。

规矩（query-api 3.2“处理线不跨可见范围”、packet-spec 第 10 节、development.md“冻结和待确认”）：一条事实的可见范围（分区、敏感标记，
private 也是标记）就是它的证据所在的包现行那一版的范围。冻结只管内容和状态：包重发成新的一版，范围变窄，冻结的跟着收；变宽不跟着宽，
那句话也许正是新的一版里删掉的。那句话还在的，照常写在新的范围里，冻结跟过去（再有人说别的照旧先问主人，D322）：不因为包误标过一次、换了
区，冻结就悄悄不管用了。

标准照人算，不照源码的算法算（scope_world.followed）：冻结的那条，它出自的那几个包，从写出它的那一版起，**一版一版都看得到的人才看得
到**；那句话已经不在现行的任何一版里，**看得到的人只能少、不能多**（这一条什么算法都不用，前后一比就知道）。

怎么证（跑真的收件、假抽取、写账、冻结、查询）：
- 范围：业务、研究两个区的三种非空组合 × 没有标记、工资标记、private，九种。冻结那条事实，第一版 → 第二版每一对，第二版里那句
  话还在、没了两种。平时走八对（最宽的变成别的五种、那句话没了的、从窄变宽的那句话还在和没了两种）；深的那一档 81 对 × 两种全走，
  另走没冻结的做对照。每一对以后：七个身份各查一遍，查得到查不到，正好等于照人算的。
- 一版一版接着换：那句话没了的，收窄过，后来再宽也不放开；又说起来了的，冻结跟到现行那一版的范围里。
- 两包说同一句（同一条冻结的）：一包变窄、另一包没变，各有一条，都冻着；另一包也变窄，两条并成一条。
- 两封信一起撑着一条，各归各的区、没有都有的分区的：只剩看全部的身份看得到（深的那一档；标记不一样的、撤回了一封的在
  tests/test_frozen_scope.py）。
- 换了范围编号跟着换：内容、证据、涉及的实体、向量、定过的冲突都跟过去，新旧两个编号主图都记了欠着。
- 冻结的正和后来说的别的值冲突着：换了范围，没处理的待确认不指着已经没有的事实，冲突的两边都在一个范围里。
- 点名共享过的：原条的包重发成 private 的，冻没冻结一样，都来问主人共享出去的还留不留。
- 整本重建（导出、新账本重写、导回）和一步步写的一样，冻结的那一条范围、内容都一样；导出是以前的代码写的（范围还是老的），导回来
  也照包收。
- 随机的长串（收件、写账、冻结、定冲突、撤回一句、放回来，顺序随便编）：每一步以后照人算的那条线、主人否掉的不又成现行、定过的不再
  问、冻过没解除的那句话只要现行那一版还说着就还冻着、再算一遍什么都不变；最后整本重建一样。平时 4 串，深的那一档 150 串。
每一回最后都核两样：看得到的每条事实，看得到它的人都看得到它的证据所在的包现行的那一版，有说法的正好是那一版的范围；编号就是照键算的
那一个。
"""

from __future__ import annotations

import json
import random
import shutil
import sqlite3
from collections.abc import Mapping
from datetime import timedelta, timezone
from pathlib import Path

import pytest
from helpers import World
from inv_scope import FULL
from scope_world import (
    DOOR,
    GOODS,
    JOBS,
    NARROW,
    NOTHING,
    PAY,
    PEOPLE,
    PRICE,
    RESEARCH,
    WIDE,
    WIDE_PAY,
    Parts,
    chat,
    claims_of,
    copy,
    extract,
    facts,
    followed,
    mail,
    new_world,
    save,
    scope_of,
    seen_by,
    take,
)
from share_world import DESK, SHARE_PACKET_ID, build, fact_of
from share_world import extract as share_extract
from test_inv_access import spec_scope
from test_share_fact import share
from test_share_follow import open_share_reviews
from test_write import write

from javmem.application.extraction.write import LedgerWriter
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, freeze, open_items, remind
from javmem.application.governance.withdraw import export_records, withdraw
from javmem.application.graph.sync import expected_lines
from javmem.domain.extraction.merge import fact_id_of
from javmem.domain.extraction.window import Window
from javmem.infrastructure.graph.dirty import install_triggers
from javmem.infrastructure.storage.ledger import open_ledger, transaction

SCOPES: list[Parts] = [(parts, tags) for parts in (("business",), ("research",), ("business", "research"))
                       for tags in ((), ("payroll",), ("private",))]
DAY, NEXT = "2031-03-07", "2031-03-08"


def mine(world: World) -> list[dict[str, object]]:
    """样品那句话写的事实（看得到的、没藏的），冻结的在前。"""
    return facts(world, f"content = '{GOODS}' AND withdrawn_at IS NULL")


def off(world: World) -> list[str]:
    """看得到的事实里：有谁看得到它、看不到它的证据所在的包现行那一版的；有说法的、看得到它的人不是正好看得到那个包的；编号不是照键算
    的。谁看得到照第 2 块那个笨办法（query-api 3.2 照字面），一个身份一个身份比。"""
    def viewers(partitions: str, sensitive: str) -> set[str]:
        return {one.name for one in PEOPLE if spec_scope(one, frozenset(json.loads(partitions)), frozenset(json.loads(sensitive)))}

    wrong = []
    for row in facts(world, "withdrawn_at IS NULL"):
        seen = viewers(str(row["scope_partitions"]), str(row["scope_sensitive"]))
        written = bool(world.rows("SELECT 1 FROM fact_claims WHERE fact_id = ?", row["fact_id"]))
        for one in world.rows("SELECT DISTINCT p.packet_id, p.partitions, p.sensitive FROM evidence AS e JOIN packets AS p ON p.packet_id = e.packet_id"
                              " WHERE e.fact_id = ? AND p.state = 'current'", row["fact_id"]):
            allowed = viewers(one["partitions"], one["sensitive"])
            if not seen <= allowed or written and seen != allowed:
                wrong.append(f"{row['content']}（{'有说法' if written else '冻结的空壳'}）看得到的是 {sorted(seen)}，包 {one['packet_id']} 是 {sorted(allowed)}")
        if row["fact_id"] != fact_id_of(str(row["merge_key"])):
            wrong.append(f"{row['fact_id']}：编号不是照键算的")
    return wrong


def scope_changes() -> list[tuple[Parts, Parts, bool]]:
    """(第一版的范围, 第二版的范围, 第二版里那句话还在不在)。"""
    if FULL:
        return [(a, b, keep) for a in SCOPES for b in SCOPES for keep in (True, False)]
    seconds: list[Parts] = [NARROW, RESEARCH, PAY, WIDE_PAY, (("business", "research"), ("private",))]
    return [(WIDE, second, True) for second in seconds] + [(WIDE, NARROW, False), (PAY, WIDE, True), (PAY, WIDE, False)]


@pytest.mark.parametrize("frozen", [True, False] if FULL else [True])
def test_every_scope_change_only_narrows_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen: bool) -> None:
    """第一版写账（冻上），第二版换范围（那句话还在或没了）：七个身份查得到的，正好是两版都看得到的人，加上那句话还在的、看得到第二版的人；
    那句话没了的，看得到的人只少不多。冻结的正好一条，还冻着，内容没变。没冻结的：那句话没了，谁都查不到。"""
    problems: list[str] = []
    started: dict[Parts, tuple[World, set[str]] | None] = {}
    for number, (first, second, keep) in enumerate(scope_changes()):
        if first not in started:
            base = new_world(tmp_path / f"base{len(started)}", monkeypatch)
            save(base, chat(DAY, 1, first, GOODS))
            ids = [str(row["fact_id"]) for row in mine(base)]
            assert bool(ids) == ("private" not in first[1]), f"{first}：第一版写出的事实是 {ids}"  # private 的包不抽取，没有事实可冻
            if frozen and ids:
                assert freeze(base.settings, "prod", ids) == ids
            started[first] = (base, seen_by(base, GOODS, GOODS)) if ids else None
        here = started[first]
        if here is None:
            continue
        base, before = here
        world = copy(base, tmp_path, f"w{number}", monkeypatch)
        save(world, chat(DAY, 2, second, GOODS if keep else NOTHING))
        rows = mine(world)
        label = f"{first} → {second}{'' if keep else '（那句话没了）'}"
        if [bool(row["frozen"]) for row in rows].count(True) != int(frozen):
            problems.append(f"{label}：冻结的那一条没了、多了或者解冻了：{rows}")
        if frozen and keep and "private" not in second[1] and scopes_of(world) != [(second, True)]:
            problems.append(f"{label}：那句话还在，该只有一条、在第二版的范围里、冻着：{rows}")
        expected = (followed(first, second) if frozen else set()) | (followed(second) if keep and "private" not in second[1] else set())
        got = seen_by(world, GOODS, GOODS)
        if got != expected:
            problems.append(f"{label}：查得到的身份是 {sorted(got)}，该是 {sorted(expected)}（账上 {rows}）")
        if not keep and not got <= before:
            problems.append(f"{label}：那句话没了，又多了看得到的：{sorted(got - before)}")
        problems += [f"{label}：{one}" for one in off(world)]
        shutil.rmtree(world.data, ignore_errors=True)
    assert not problems, f"{len(problems)} 处，头几处：{problems[:4]}"


def test_narrowed_once_it_never_opens_up_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """一版一版接着换。冻结以前有过窄的一版，不算。那句话没了以后：同样宽的再来一版，不动；加了工资标记，收窄；又去掉，还是窄的，看得到的只有
    一路都看得到的。那句话又说起来了：写在现行那一版的范围里，冻着，只有这一条；再往后又照它收。"""
    world = new_world(tmp_path, monkeypatch)
    save(world, chat(DAY, 1, NARROW, GOODS))
    save(world, chat(DAY, 2, WIDE, GOODS))
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in mine(world)])
    for revision, scope, line, expected in ((3, WIDE, NOTHING, WIDE), (4, PAY, NOTHING, PAY), (5, WIDE, NOTHING, PAY), (6, WIDE, GOODS, WIDE),
                                            (7, PAY, GOODS, PAY), (8, WIDE, NOTHING, PAY)):
        save(world, chat(DAY, revision, scope, line))
        assert scopes_of(world) == [(expected, True)] and seen_by(world, GOODS, GOODS) == followed(expected), revision
        assert not off(world)


def scopes_of(world: World) -> list[tuple[Parts, bool]]:
    return [(scope_of(row), bool(row["frozen"])) for row in mine(world)]


def test_two_packets_behind_one_frozen_fact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """两包说同一句、同一个范围，并成一条，冻上。第一包变窄、第二包没变：原来那条照第二包（范围不动），第一包那一句另成一条，也冻着。第二包
    也变窄成一样的范围：只剩一条，窄的、冻着的。"""
    world = new_world(tmp_path, monkeypatch)
    save(world, chat(DAY, 1, WIDE, GOODS), chat(NEXT, 1, WIDE, GOODS))
    ids = [str(row["fact_id"]) for row in mine(world)]
    assert len(ids) == 1, ids
    freeze(world.settings, "prod", ids)
    save(world, chat(DAY, 2, NARROW, GOODS))
    assert sorted(scopes_of(world)) == sorted([(WIDE, True), (NARROW, True)])
    save(world, chat(NEXT, 2, NARROW, GOODS))
    assert scopes_of(world) == [(NARROW, True)]
    assert not off(world)
    assert seen_by(world, GOODS, GOODS) == followed(NARROW)


def test_two_packets_narrowed_differently(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """两包各变窄成不同的范围：各成一条，都冻着。"""
    world = new_world(tmp_path, monkeypatch)
    save(world, chat(DAY, 1, WIDE, GOODS), chat(NEXT, 1, WIDE, GOODS))
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in mine(world)])
    save(world, chat(DAY, 2, NARROW, GOODS))
    save(world, chat(NEXT, 2, RESEARCH, GOODS))
    assert sorted(scopes_of(world)) == sorted([(RESEARCH, True), (NARROW, True)])
    assert not off(world)


@pytest.mark.skipif(not FULL, reason="深的那一档才走：JAVMEM_INVARIANTS=full")
def test_two_mails_without_a_common_partition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """两封信一起撑着一条冻结的，后来各归各的区，没有都有的分区：只剩看全部的身份看得到，投影也照样算得出来。"""
    world = new_world(tmp_path, monkeypatch)
    texts = ((f"{DAY}_1800", f"{PRICE}.", False, NARROW), (f"{NEXT}_1800", f"{PRICE}, as agreed.", True, RESEARCH))
    save(world, *(mail(stamp, 1, WIDE, line, reply=reply) for stamp, line, reply, _ in texts))
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world)])
    for stamp, line, reply, scope in texts:
        take(world, mail(stamp, 2, scope, line, reply=reply))
    (row,) = facts(world, "frozen = 1")
    assert scope_of(row) == ((), ()) and not off(world)
    assert seen_by(world, PRICE, PRICE) == {"owner"}
    conn = open_ledger(world.settings.library("prod"))
    assert any(str(row["fact_id"]) in line for line in expected_lines(conn, tz=timezone(timedelta(hours=8))))
    conn.close()


# ---------- 冲突、重建 ----------

OLD_JOB, NEW_JOB, _ = JOBS


def jobs_world(root: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """老周先在示例物流（冻上），后来说改去示例快递：冻结的和后说的冲突，开着一条待确认。两包都在两个区。"""
    world = new_world(root, monkeypatch)
    save(world, chat(DAY, 1, WIDE, OLD_JOB), chat(NEXT, 1, WIDE, NEW_JOB))
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world, "value = '示例物流'")])
    assert len(claims_of(world, "frozen_conflict")) == 1, "没有冲突，什么都没证"
    return world


def conflicts_off(world: World) -> list[str]:
    """没处理的冲突里，指着没有的事实的、两边不在一个范围里的、没有编号（code，Bot 和主人照它说是哪一条）的。"""
    scopes = {row["fact_id"]: scope_of(row) for row in facts(world)}
    wrong = [f"{one}" for one in claims_of(world, "frozen_conflict")
             if one["frozen"] not in scopes or one["new"] not in scopes or scopes[one["frozen"]] != scopes[one["new"]]]  # type: ignore[index]
    return wrong + [f"第 {row[0]} 条没有编号" for row in world.rows("SELECT review_id FROM review_queue WHERE code IS NULL")]


@pytest.mark.parametrize("frozen_first", [True, False])
def test_open_conflicts_stay_inside_one_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen_first: bool) -> None:
    """冲突开着，两包一前一后变窄（谁先都走）：只变了一包的时候，两边不在一个范围里，不冲突，后说的那一条照常现行；都变窄了又冲突，
    重新问。每一步（收件以后、写账以后）没处理的都不指着没有的事实，两边都在一个范围里，都有编号。"""
    world = jobs_world(tmp_path, monkeypatch)
    again = [chat(DAY, 2, NARROW, OLD_JOB), chat(NEXT, 2, NARROW, NEW_JOB)]
    for left, one in zip((0, 1), again if frozen_first else reversed(again), strict=True):
        take(world, one)
        assert not conflicts_off(world) and not off(world)
        if not frozen_first:  # 后说的那一条先搬过去了：冻结的一搬过来，收件当场就重新问
            assert len(claims_of(world, "frozen_conflict")) == left
        elif not left:  # 冻结的搬走了：留在原来那个范围里的、后说的那一条不再等他定
            assert {row[0] for row in world.rows("SELECT status FROM facts")} == {"verified"}
        save(world)
        assert not conflicts_off(world) and not off(world)
        assert len(claims_of(world, "frozen_conflict")) == left
    assert [tuple(row) for row in world.rows("SELECT value, status, frozen, scope_partitions FROM facts ORDER BY frozen")] == [
        ("示例快递", "pending", 0, '["business"]'), ("示例物流", "verified", 1, '["business"]')]


def test_freeze_moves_to_the_fact_already_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """冻结的那一包变窄、那句话也没了；窄的范围里别的包早写着同一件事：冻结转给那一条，原来那一条没了，只有它用着的实体跟着删掉，
    和整本重建一样（留着的话，后来的按名字会对上它）。"""
    company = {"key": "e2", "mention": "示例物流", "name": "示例物流", "type": "公司或机构"}

    def with_company(window: Window) -> Mapping[str, object]:
        found = extract(window)
        if found["facts"] and window.scope.partitions == WIDE[0]:  # 只有两个区那一包写出公司这个实体
            found["entities"].append(company)  # type: ignore[attr-defined]
            found["facts"][0]["entities"].append({"key": "e2", "role": "object"})  # type: ignore[index]
        return found

    world = new_world(tmp_path, monkeypatch)
    take(world, chat(DAY, 1, WIDE, OLD_JOB), chat(NEXT, 1, NARROW, OLD_JOB))
    write(world, with_company).close()
    ids = {row["scope_partitions"]: row["fact_id"] for row in world.rows("SELECT fact_id, scope_partitions FROM facts")}
    assert len(ids) == 2 and len(world.rows("SELECT 1 FROM entities")) == 2, ids
    freeze(world.settings, "prod", [ids['["business", "research"]']])
    take(world, chat(DAY, 2, NARROW, NOTHING))
    assert [tuple(row) for row in world.rows("SELECT fact_id, frozen, judged_by FROM facts")] == [(ids['["business"]'], 1, "owner")]
    assert [row[0] for row in world.rows("SELECT canonical_name FROM entities")] == ["周建华"]
    assert not off(world)


def test_everything_moves_with_the_new_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """换了范围编号跟着换：这一行别的列、证据、涉及的实体、向量、定过的冲突都跟过去，一样不少；主图新旧两个编号都记了欠着。"""
    world = jobs_world(tmp_path, monkeypatch)
    conn = open_ledger(world.settings.library("prod"))
    (item,) = open_items(conn, world.settings)
    decide(world.settings, "prod", item.review_id, "both")
    with transaction(conn):
        install_triggers(conn)
    conn.execute("UPDATE graph_state SET gen = 1 WHERE id = 1")
    conn.execute("DELETE FROM graph_dirty")

    def picture() -> tuple[str, dict[str, object], list[tuple[object, ...]]]:
        (row,) = conn.execute("SELECT * FROM facts WHERE frozen = 1").fetchall()
        fact_id = row["fact_id"]
        moved = ("fact_id", "scope_partitions", "scope_sensitive", "merge_key", "group_key", "updated_at")
        rest = [tuple(one) for sql in (
            "SELECT 'evidence', packet_id, revision, sentence_id, quote, position, sentence_hash FROM evidence WHERE fact_id = ? ORDER BY 4",
            "SELECT 'entity', entity_id, role FROM fact_entities WHERE fact_id = ? ORDER BY 2, 3",
            "SELECT 'vector', model, dim, text_sha256, vector FROM fact_vectors WHERE fact_id = ?",
            "SELECT 'decided', decision, decided_by, code FROM review_queue WHERE json_extract(claims, '$.frozen') = ?",
        ) for one in conn.execute(sql, (fact_id,))]
        return fact_id, {name: row[name] for name in row.keys() if name not in moved}, rest

    old, before, rest = picture()
    assert {one[0] for one in rest} == {"evidence", "entity", "vector", "decided"}, rest
    take(world, chat(DAY, 2, PAY, NOTHING))
    new, after, moved = picture()
    assert new != old and (after, moved) == (before, rest)
    for table in ("facts", "evidence", "fact_entities", "fact_vectors"):
        assert not conn.execute(f"SELECT 1 FROM {table} WHERE fact_id = ?", (old,)).fetchone(), table
    assert {old, new} <= {row[0] for row in conn.execute("SELECT item_id FROM graph_dirty WHERE kind = 'fact'")}
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
    assert not off(world)


@pytest.mark.parametrize("frozen", [True, False] if FULL else [True])
def test_a_shared_fact_whose_packet_turns_private_is_asked_about(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen: bool) -> None:
    """点名共享过的那一条，它的包重发成 private 的：原条不在原来那个范围里了。冻没冻结一样，共享出去的那一条先藏起来（小包撤回），再问
    主人删掉还是接着藏着（INV-S-3：private 的一律不能共享，放不回来；以前照“原条没了”问，他回答以前通用区一直看得到），不悄悄接着共享。"""
    world = build(tmp_path, monkeypatch)
    origin = fact_of(world, "工作单位", "business")
    share(world, origin)
    if frozen:
        freeze(world.settings, "prod", [origin])
    world.drop("inbox/desk-bot", DESK.replace("privacy: normal", "privacy: private\nrevision: 2"))
    world.intake()
    write(world, share_extract).close()
    remind(world.settings, "prod", force=True)  # 每天那一回兜底看一眼
    assert [kind for _, kind in open_share_reviews(world)] == ["share_origin_withdrawn"]
    assert world.rows("SELECT state FROM shares")[0][0] == "hidden" and world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]
    assert not off(world)


@pytest.mark.parametrize(("keep", "old_code"), [(True, True), *([(False, False), (True, False), (False, True)] if FULL else [])])
def test_rebuild_gives_the_same_frozen_fact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keep: bool, old_code: bool) -> None:
    """一步步写（冻结、包变窄、那句话还在或没了）的账，导出决定、照原包的两版整本重写、导回：冻结的那一条范围、内容一样。old_code 是
    以前的代码写的账（冻结的还是老的范围；重建时带了补包、包比导出时又高了一版的，导出的也是老的范围）：重建以后也照包算，不把老的
    范围带过来。"""
    first, second = chat(DAY, 1, WIDE, GOODS), chat(DAY, 2, PAY, GOODS if keep else NOTHING)
    world = new_world(tmp_path / "steps", monkeypatch)
    save(world, first)
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in mine(world)])
    with monkeypatch.context() as patched:
        if old_code:
            patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        save(world, second)
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    assert (scopes_of(world) != [(PAY, True)]) if old_code else (scopes_of(world) == [(PAY, True)]), scopes_of(world)

    again = new_world(tmp_path / "again", monkeypatch)
    take(again, first)
    save(again, second)
    import_decisions(again.settings, "prod", data)
    assert scopes_of(again) == [(PAY, True)] and seen_by(again, GOODS, GOODS) == followed(WIDE, PAY)
    assert not off(again)


# ---------- 随机的长串 ----------


def told(line: str) -> str:
    """一句话写出来的事实（假抽取照这样写）。"""
    return f"周建华在{JOBS[line]}上班" if line in JOBS else line


class Walk:
    """一本账随便走：三包对话，各说老周在一处上班（值各不一样），另两句谁都可能说。每一步以后照人算、照主人定过的核（check）。"""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
        self.root, self.monkeypatch, self.rng = root, monkeypatch, random.Random(seed)
        self.world = new_world(root / "steps", monkeypatch)
        self.days = dict(zip((DAY, NEXT, "2031-03-09"), JOBS, strict=True))
        self.sent: list[tuple[str, int, Parts, tuple[str, ...]]] = []  # 收过的包，照先后
        self.refused: set[tuple[str, str]] = set()  # 主人定过留原来的：（原来的值, 否掉的值）
        self.kept: set[tuple[str, str]] = set()  # 主人定过、还算数的，不该再问
        self.written: dict[str, tuple[int, Parts, tuple[str, ...]]] = {}  # 哪一包写到第几版、什么范围、哪几句
        self.marked: set[tuple[str, str]] = set()  # 冻过、没解除的：（哪一包, 哪一句写出来的内容）
        self.log: list[str] = []

    # 一步一步

    def step(self) -> None:
        kind = self.rng.choices(("packet", "write", "freeze", "decide", "withdraw", "back", "unfreeze"), (9, 6, 5, 5, 1, 2, 1))[0]
        getattr(self, kind)()

    def packet(self) -> None:
        day = self.rng.choice(sorted(self.days))
        before = [one for one in self.sent if one[0] == day]
        lines = (self.days[day], *self.rng.sample((GOODS, DOOR), self.rng.randint(0, 2)))
        if before and self.rng.random() < 0.3:
            lines = (NOTHING,)
        scope = self.rng.choice((WIDE, NARROW, RESEARCH, PAY, WIDE_PAY))
        take(self.world, chat(day, len(before) + 1, scope, *lines))
        self.sent.append((day, len(before) + 1, scope, lines))
        self.log.append(f"收 {self.sent[-1]}")

    def write(self) -> None:
        save(self.world)
        self.written = {day: (revision, scope, lines) for day, revision, scope, lines in self.sent}
        self.log.append("写账")

    def pick(self, where: str) -> dict[str, object] | None:
        rows = sorted(facts(self.world, where), key=lambda row: (row["content"], scope_of(row)))
        return self.rng.choice(rows) if rows else None

    def freeze(self) -> None:
        if row := self.pick("frozen = 0 AND withdrawn_at IS NULL AND superseded_by IS NULL"):
            freeze(self.world.settings, "prod", [str(row["fact_id"])])
            self.marked |= {(day, str(row["content"])) for day, (_, scope, lines) in self.written.items()
                            if scope == scope_of(row) and row["content"] in map(told, lines)}
            self.log.append(f"冻结 {row['content']} {scope_of(row)}")

    def unfreeze(self) -> None:
        if row := self.pick("frozen = 1 AND withdrawn_at IS NULL"):
            freeze(self.world.settings, "prod", [str(row["fact_id"])], frozen=False)
            self.released(str(row["value"]), str(row["content"]))
            self.log.append(f"解除冻结 {row['content']} {scope_of(row)}")

    def released(self, value: str, content: str) -> None:
        """它不冻结了：照它定的不算数了。别的范围里也冻着一条的照旧，这里不另记，少核一点。"""
        self.refused = {pair for pair in self.refused if pair[0] != value}
        self.kept = {pair for pair in self.kept if value not in pair}
        self.marked = {one for one in self.marked if one[1] != content}

    def decide(self) -> None:
        conn = open_ledger(self.world.settings.library("prod"))
        items = [one for one in open_items(conn, self.world.settings) if one.kind == "frozen_conflict"]
        claims = {row[0]: json.loads(row[1]) for row in conn.execute("SELECT review_id, claims FROM review_queue")}
        conn.close()
        if not items:
            return
        item, choice = self.rng.choice(items), self.rng.choice(("frozen", "frozen", "both", "new"))
        values = {row["fact_id"]: str(row["value"]) for row in facts(self.world)}
        pair = values[claims[item.review_id]["frozen"]], values[claims[item.review_id]["new"]]
        decide(self.world.settings, "prod", item.review_id, choice)
        if choice == "new":
            self.released(pair[0], f"周建华在{pair[0]}上班")
        else:
            self.kept.add(pair)
            self.refused |= {pair} if choice == "frozen" else set()
        self.log.append(f"定 {pair} {choice}")

    def withdraw(self) -> None:
        line = self.rng.choice((GOODS, DOOR, *JOBS))
        ids = [row[0] for row in self.world.rows("SELECT sentence_id FROM raw_sentences WHERE text = ? AND withdrawn_at IS NULL", line)]
        if ids:
            withdraw(self.world.settings, "prod", sentences=ids)
            self.marked = {one for one in self.marked if one[1] != told(line)}
            self.log.append(f"撤回 {line}")

    def back(self) -> None:
        conn = open_ledger(self.world.settings.library("prod"))
        items = [one for one in open_items(conn, self.world.settings) if one.kind == "evidence_withdrawn"]
        conn.close()
        if items:
            decide(self.world.settings, "prod", items[0].review_id, "frozen")
            self.log.append("放回来一条")

    # 核

    def allowed(self, line: str) -> set[str]:
        """这句话写的事实，最多哪几个身份看得到：随便哪一包、从说过它的哪一版起，一版一版都看得到。"""
        people: set[str] = set()
        for day in self.days:
            scopes = [(scope, lines) for one, _, scope, lines in self.sent if one == day]
            people |= {name for start, (_, lines) in enumerate(scopes) if line in lines for name in followed(*(scope for scope, _ in scopes[start:]))}
        return people

    def check(self, world: World | None = None) -> None:
        world = world or self.world
        says = "；".join(self.log)
        assert not off(world), f"{off(world)}｜{says}"
        rows = facts(world, "withdrawn_at IS NULL")
        shown = {str(row["content"]): set[str]() for row in rows}
        scopes = {row["fact_id"]: scope_of(row) for row in rows}
        now: dict[str, set[str]] = {}  # 值 → 谁查得到它现行：没被替代，或者替代它的那条看不到（query-api 3.2）
        for row in rows:
            seen = followed(scope_of(row))
            shown[str(row["content"])] |= seen
            by = scopes.get(row["superseded_by"]) if row["superseded_by"] else None
            now.setdefault(str(row["value"]), set()).update(seen - (followed(by) if by is not None else set()))
        for line in (GOODS, DOOR, *JOBS):
            over = shown.get(told(line), set()) - self.allowed(line)
            assert not over, f"{line} 多看得到的：{sorted(over)}｜{says}"
        for day, content in sorted(self.marked):  # 收了还没写账的那一包，等写了再核
            revision, scope, lines = self.written[day]
            if content in map(told, lines) and revision == max(number for one, number, *_ in self.sent if one == day):
                assert [bool(row["frozen"]) for row in rows if row["content"] == content and scope_of(row) == scope] == [True], (
                    f"{day} 那一包还说着 {content}，冻结丢了｜{says}")
        frozen = {str(row["value"]) for row in rows if row["frozen"]}  # 原来那条撤回了、藏着的时候，否掉的照常现行
        for kept, refused in self.refused:
            assert kept not in frozen or not now.get(refused), f"主人否掉的 {refused} 又现行了，看得到的是 {now[refused]}｜{says}"
        values = {row["fact_id"]: str(row["value"]) for row in facts(world)}
        asked = [(values.get(one["frozen"]), values.get(one["new"])) for one in claims_of(world, "frozen_conflict")]
        assert not self.kept & set(asked) and not conflicts_off(world), f"没处理的 {asked}，定过的 {self.kept}｜{says}"
        self.settled(world, says)

    def settled(self, world: World, says: str) -> None:
        """每个组再算一遍，什么都不变：该重算的都算过了。"""
        conn = open_ledger(world.settings.library("prod"))
        again = sqlite3.connect(":memory:", autocommit=True)
        conn.backup(again)
        conn.close()
        again.row_factory = sqlite3.Row
        sql = "SELECT fact_id, status, pending_reason, superseded_by, superseded_at FROM facts ORDER BY fact_id"
        before = [tuple(row) for row in again.execute(sql)]
        writer = LedgerWriter(again, extracted_by="", embedding_model="", register=False)
        for (group,) in again.execute("SELECT DISTINCT group_key FROM facts WHERE group_key IS NOT NULL").fetchall():
            writer._supersede(group, "2031-04-01T09:00:00+08:00")
        after = [tuple(row) for row in again.execute(sql)]
        again.close()
        assert before == after, f"再算一遍变了：{sorted(set(before) ^ set(after), key=repr)}｜{says}"

    def picture(self, world: World) -> list[tuple[object, ...]]:
        names = {row["fact_id"]: row["content"] for row in facts(world)}
        return sorted((str(row["content"]), scope_of(row), row["frozen"], row["status"], row["withdrawn_at"] is None,
                       "自己" if row["superseded_by"] == row["fact_id"] else str(names.get(row["superseded_by"]))) for row in facts(world))

    def rebuild(self) -> None:
        """写完账，照原包重写一本、把决定导回去：和一步步写的一样。"""
        self.write()
        self.check()
        data = json.loads(json.dumps(export_decisions(self.world.settings, "prod")))
        records = export_records(self.world.settings, "prod")
        again = new_world(self.root / "again", self.monkeypatch)
        withdraw(again.settings, "prod", records=records)
        for day, revision, scope, lines in self.sent:
            take(again, chat(day, revision, scope, *lines))
        save(again)
        import_decisions(again.settings, "prod", data)
        assert self.picture(again) == self.picture(self.world), "；".join(self.log)
        self.check(again)


@pytest.mark.parametrize("seeds", [range(start, start + 25) for start in range(0, 150, 25)] if FULL else [range(4)],
                         ids=lambda seeds: f"{seeds.start}-{seeds.stop - 1}")
def test_random_walks_only_narrow_and_keep_every_ruling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seeds: range) -> None:
    """随便编的一串（收件、写账、冻结、解除冻结、定冲突、撤回一句、放回来），每一步以后都核一遍，最后整本重建一样。"""
    for seed in seeds:
        walk = Walk(tmp_path / f"s{seed}", monkeypatch, seed)
        walk.packet()
        for _ in range(walk.rng.randint(8, 16)):
            walk.step()
            walk.check()
        walk.rebuild()
        shutil.rmtree(tmp_path / f"s{seed}", ignore_errors=True)
