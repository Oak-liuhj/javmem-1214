"""INV-S-4R 第四轮复审的变体（复审的探针收进来）：冻结的关系和外部一句话说的几处对不上，主人只定了其中几处；只换一包、两包一起换、
整本重建以后，没定的那几处照问、定过的照定的。都是编的。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from scope_world import NARROW, PAY, chat, new_world, take
from test_frozen_relation_ruling import FIRST, HIS_LINE, LETTER_LINE, SECOND, every_row, open_conflicts
from test_owner_words_relations import bank_moves
from test_relcheck import NOTE, relation
from test_write import write

from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, freeze, open_items
from javmem.application.governance.withdraw import export_records, withdraw
from javmem.infrastructure.storage.ledger import open_ledger

THIRD = "2031-03-09"
BOTH_WAYS = "all-bot：[外部:邮件] 行里来信，X1 票据从海港银行转到东岸证券了。"
THREE_WAYS = "all-bot：[外部:邮件] 行里来信，X1 票据从海港银行转到东岸证券和松岚信托了。"
PINE = {"key": "e10", "mention": "松岚信托", "name": "松岚信托", "type": "公司或机构"}


def ext(window):  # type: ignore[no-untyped-def]
    found = bank_moves(window)
    for line in window.targets:
        if "松岚信托" in line.text and "X1 票据" in line.text:
            found["relations"].append(relation(NOTE, "托管于", PINE, (line.ref, line.text.rstrip("。"))))  # type: ignore[union-attr]
    found["entities"] = [*found["entities"], PINE]  # type: ignore[misc]
    return found


def put(world, *packets):  # type: ignore[no-untyped-def]
    take(world, *packets)
    write(world, ext).close()


def items(world):  # type: ignore[no-untyped-def]
    conn = open_ledger(world.settings.library("prod"))
    try:
        return [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    finally:
        conn.close()


def where(world, review_id):  # type: ignore[no-untyped-def]
    claims = json.loads(world.rows("SELECT claims FROM review_queue WHERE review_id = ?", review_id)[0][0])
    (row,) = world.rows("SELECT e.canonical_name, r.state FROM relations AS r JOIN entities AS e ON e.entity_id = r.object_entity_id"
                        " WHERE r.relation_id = ?", claims["new"])
    return str(row[0]), str(row[1])


def open_names(world):  # type: ignore[no-untyped-def]
    return sorted(where(world, one.review_id) for one in items(world))


def frozen_world(tmp_path, monkeypatch, *letters):  # type: ignore[no-untyped-def]
    world = new_world(tmp_path / "one", monkeypatch)
    put(world, chat(FIRST, 1, NARROW, HIS_LINE))
    (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
    freeze(world.settings, "prod", [mine[0]])
    for day, line in letters:
        put(world, chat(day, 1, NARROW, line))
    return world


def decide_on(world, target, choice="frozen", old_record=False):  # type: ignore[no-untyped-def]
    (item,) = [one for one in items(world) if where(world, one.review_id) == target]
    decide(world.settings, "prod", item.review_id, choice)
    if old_record:
        world.execute("UPDATE review_queue SET claims = json_remove(claims, '$.new_things') WHERE review_id = ?", item.review_id)


def rebuild(world, tmp_path, monkeypatch, *packets):  # type: ignore[no-untyped-def]
    data, records = json.loads(json.dumps(export_decisions(world.settings, "prod"))), export_records(world.settings, "prod")
    fresh = new_world(tmp_path / "two", monkeypatch)
    withdraw(fresh.settings, "prod", records=records)
    put(fresh, *packets)
    import_decisions(fresh.settings, "prod", data)
    return fresh


# ① 外部说了三处（海港银行结束了、在东岸、在松岚），只定一处：换不换范围，问的一样
def all_open(world):  # type: ignore[no-untyped-def]
    conn = open_ledger(world.settings.library("prod"))
    try:
        return sorted(one.kind for one in open_items(conn, world.settings))
    finally:
        conn.close()


@pytest.mark.parametrize("old_record", [False, True])
def test_three_places_one_decided(tmp_path, monkeypatch, old_record):  # type: ignore[no-untyped-def]
    results = {}
    for move in (False, True):
        world = frozen_world(tmp_path / str(move), monkeypatch, (SECOND, THREE_WAYS))
        first = open_names(world)
        decide_on(world, first[0], old_record=old_record)
        mid = (every_row(world), open_names(world), all_open(world))
        scope = PAY if move else NARROW
        put(world, chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, THREE_WAYS))
        results[move] = (first, mid, every_row(world), open_names(world), all_open(world))
    assert results[True][2:] == results[False][2:]


# ② 只定了跟冻结那条同一样东西的那一处（海港银行结束了），在东岸那一处照问；定的是“用新的”，解除冻结、不再有冻结冲突
@pytest.mark.parametrize("old_record", [False, True])
@pytest.mark.parametrize("move", [False, True])
def test_only_the_same_thing_decided(tmp_path, monkeypatch, move, old_record):  # type: ignore[no-untyped-def]
    world = frozen_world(tmp_path, monkeypatch, (SECOND, BOTH_WAYS))
    decide_on(world, ("海港银行", "ended"), old_record=old_record)
    scope = PAY if move else NARROW
    put(world, chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, BOTH_WAYS))
    assert [name for name, _ in open_names(world)] == ["东岸证券"]


@pytest.mark.parametrize("move", [False, True])
def test_same_thing_keep_new(tmp_path, monkeypatch, move):  # type: ignore[no-untyped-def]
    world = frozen_world(tmp_path, monkeypatch, (SECOND, BOTH_WAYS))
    decide_on(world, ("东岸证券", "active"), "new")
    before = (every_row(world), open_conflicts(world))
    scope = PAY if move else NARROW
    put(world, chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, BOTH_WAYS))
    assert (every_row(world), open_conflicts(world)) == before


# ④ 整本重建以后（两包换过范围）：定过的那一处照旧，没定的那一处照问
@pytest.mark.parametrize("target", [("东岸证券", "active"), ("海港银行", "ended")])
@pytest.mark.parametrize("move", [False, True])
def test_rebuild_after_move(tmp_path, monkeypatch, move, target):  # type: ignore[no-untyped-def]
    world = frozen_world(tmp_path, monkeypatch, (SECOND, BOTH_WAYS))
    decide_on(world, target)
    scope = PAY if move else NARROW
    again = [chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, BOTH_WAYS)]
    put(world, *again)
    before = (every_row(world), open_names(world))
    fresh = rebuild(world, tmp_path, monkeypatch, chat(FIRST, 1, NARROW, HIS_LINE), chat(SECOND, 1, NARROW, BOTH_WAYS), *again)
    after = (every_row(fresh), open_names(fresh))
    assert len(before[1]) == 1 and before[1][0] != target
    assert after == before


# ④b 重建以后再换范围
@pytest.mark.parametrize("target", [("东岸证券", "active"), ("海港银行", "ended")])
def test_move_after_rebuild(tmp_path, monkeypatch, target):  # type: ignore[no-untyped-def]
    world = frozen_world(tmp_path, monkeypatch, (SECOND, BOTH_WAYS))
    decide_on(world, target)
    first = [chat(FIRST, 1, NARROW, HIS_LINE), chat(SECOND, 1, NARROW, BOTH_WAYS)]
    fresh = rebuild(world, tmp_path, monkeypatch, *first)
    mid = (every_row(fresh), open_names(fresh))
    put(fresh, chat(FIRST, 2, PAY, HIS_LINE), chat(SECOND, 2, PAY, BOTH_WAYS))
    after = (every_row(fresh), open_names(fresh))
    assert len(mid[1]) == 1 and mid[1][0] != target
    assert len(after[1]) == 1 and after[1][0][0] == mid[1][0][0]


# ⑤ 同一冻结关系先后被两封信说到：第一封“转到东岸证券”定了留原来的；第二封“从海港银行转到东岸证券”。换不换范围，问的一样
@pytest.mark.parametrize("decide_second", [False, True])
def test_two_letters(tmp_path, monkeypatch, decide_second):  # type: ignore[no-untyped-def]
    results = {}
    for move in (False, True):
        world = frozen_world(tmp_path / str(move), monkeypatch, (SECOND, LETTER_LINE))
        decide_on(world, ("东岸证券", "active"))
        put(world, chat(THIRD, 1, NARROW, BOTH_WAYS))
        opened = open_names(world)
        if decide_second and opened:
            (item, *_) = items(world)
            decide(world.settings, "prod", item.review_id, "both")
        mid = (every_row(world), open_names(world))
        scope = PAY if move else NARROW
        put(world, chat(FIRST, 2, scope, HIS_LINE), chat(SECOND, 2, scope, LETTER_LINE), chat(THIRD, 2, scope, BOTH_WAYS))
        results[move] = (opened, mid, every_row(world), open_names(world))
    assert results[True][3] == results[False][3]
    assert results[True][2] == results[False][2]


# ⑥ 只有一包换范围（信换、他的不换；或者反过来）：一句说两处、只定了一处。两条不在一个范围里了，冻结的事实、关系都不再问（隔着范围
# 不算冲突，原来就这样，主会话另定）；这里管的是：没定的那一处不能被定过的那一对吞掉，跟主人什么都没定时一模一样
OTHER = {("东岸证券", "active"): "海港银行", ("海港银行", "ended"): "东岸证券"}


def letter_rows(world, name):  # type: ignore[no-untyped-def]
    """外部说的那一处（不是冻结那条）：every_row 里这一家、没冻结的几行。"""
    return [row for row in every_row(world) if row[0] == name and not row[4]]


def moved_one(tmp_path, monkeypatch, which, decided):  # type: ignore[no-untyped-def]
    world = frozen_world(tmp_path / str(decided), monkeypatch, (SECOND, BOTH_WAYS))
    for target, choice in decided:
        decide_on(world, target, choice)
    put(world, chat(SECOND, 2, PAY, BOTH_WAYS) if which == "letter" else chat(FIRST, 2, PAY, HIS_LINE))
    return world


@pytest.mark.parametrize("target", [("东岸证券", "active"), ("海港银行", "ended")])
@pytest.mark.parametrize("which", ["letter", "his"])
def test_one_packet_moves(tmp_path, monkeypatch, which, target):  # type: ignore[no-untyped-def]
    world = moved_one(tmp_path, monkeypatch, which, ((target, "frozen"),))
    control = moved_one(tmp_path, monkeypatch, which, ())
    assert letter_rows(world, OTHER[target]) == letter_rows(control, OTHER[target])
    assert open_names(world) == open_names(control)


@pytest.mark.parametrize("move", [None, "letter"])
def test_both_kept_one_packet_moves(tmp_path, monkeypatch, move):  # type: ignore[no-untyped-def]
    """定的是东岸那一处“两边都留”：海港银行结束了那一处他没定过。不换范围的照旧问；只信换了范围的，跟什么都没定一样。"""
    if move is None:
        world = frozen_world(tmp_path, monkeypatch, (SECOND, BOTH_WAYS))
        decide_on(world, ("东岸证券", "active"), "both")
        put(world, chat(SECOND, 2, NARROW, BOTH_WAYS))
        assert [name for name, _ in open_names(world)] == ["海港银行"]
        return
    world = moved_one(tmp_path, monkeypatch, move, ((("东岸证券", "active"), "both"),))
    control = moved_one(tmp_path, monkeypatch, move, ())
    assert letter_rows(world, "海港银行") == letter_rows(control, "海港银行")


# ⑦ 第三轮复审那一条：第一回只抽出“在东岸证券”、主人定了；信重发、这回也抽出“海港银行结束了”。不换范围的照常问；只有信换了范围的，
# 那一处跟什么都没定时一样
FULL = {"on": False}


def extractor(window):  # type: ignore[no-untyped-def]
    found = bank_moves(window)
    if not FULL["on"]:  # 第一回抽的时候只抽出“在东岸证券”，没抽出“海港银行结束了”
        found["relations"] = [one for one in found["relations"] if one.get("state") != "已结束"]  # type: ignore[index,union-attr]
    return found


def resent_fuller(tmp_path, monkeypatch, letter_scope, decided):  # type: ignore[no-untyped-def]
    FULL["on"] = False
    world = new_world(tmp_path / str(decided), monkeypatch)
    take(world, chat(FIRST, 1, NARROW, HIS_LINE))
    write(world, extractor).close()
    (mine,) = world.rows("SELECT relation_id FROM relations WHERE owner_said = 1")
    freeze(world.settings, "prod", [mine[0]])
    take(world, chat(SECOND, 1, NARROW, BOTH_WAYS))
    write(world, extractor).close()
    (item,) = items(world)
    if decided:
        decide(world.settings, "prod", item.review_id, "frozen")
    FULL["on"] = True
    take(world, chat(SECOND, 2, letter_scope, BOTH_WAYS))
    write(world, extractor).close()
    FULL["on"] = False
    return world


@pytest.mark.parametrize("letter_scope", [NARROW, PAY])
def test_the_other_half_of_the_sentence_is_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, letter_scope) -> None:  # type: ignore[no-untyped-def]
    world = resent_fuller(tmp_path, monkeypatch, letter_scope, True)
    if letter_scope == NARROW:
        assert open_conflicts(world) == 1, "海港银行结束了那一处主人没定过，该问"
        return
    control = resent_fuller(tmp_path, monkeypatch, letter_scope, False)
    assert letter_rows(world, "海港银行") == letter_rows(control, "海港银行")
