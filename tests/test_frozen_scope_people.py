"""INV-S-4 复审第二轮：认回定过的冲突要看是哪个人。主人原话没冻结、定过留原来的；他那一包同时说了另一个人一样的值，那一包换范围：
裁定不能挪到另一个人身上（以前按值的指纹和包号认，指纹里没有主体）。例子照复审的探针改的，都是编的。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scope_world import MAIL, NARROW, PAY, chat, claims_of, extract, facts, new_world, take
from test_frozen_scope import FIRST, KEPT, NEW, OLD, REFUSED, SECOND, current, status_of
from test_write import l3_fact, write

from javmem.application.governance.review import decide, open_items
from javmem.infrastructure.storage.ledger import open_ledger

CHEN = {"key": "e2", "mention": "小陈", "name": "陈望舒", "type": "人"}
CHEN_OLD, CHEN_NEW = "小陈也在示例物流上班。", "小陈也去示例快递上班了。"


def with_chen(window):  # type: ignore[no-untyped-def]
    written = extract(window)
    for line in window.targets:
        text = line.text.removeprefix(MAIL)
        if text in (CHEN_OLD, CHEN_NEW):
            value = "示例物流" if text == CHEN_OLD else "示例快递"
            written["entities"].append(CHEN)  # type: ignore[attr-defined]
            written["facts"].append(l3_fact(window, line.text.rstrip("。"), f"陈望舒在{value}上班", subject="e2",  # type: ignore[attr-defined]
                                            attribute="工作单位", value=value, entities=[{"key": "e2", "role": "subject"}]))
    return written


def save2(world, *packets):  # type: ignore[no-untyped-def]
    if packets:
        take(world, *packets)
    write(world, with_chen).close()


def rulings(world):  # type: ignore[no-untyped-def]
    names = {row["fact_id"]: row["content"] for row in facts(world)}
    out = []
    for row in world.rows("SELECT claims, decision FROM review_queue WHERE kind = 'frozen_conflict' AND decided_at IS NOT NULL ORDER BY review_id"):
        c = json.loads(row[0])
        out.append((names.get(c["frozen"], c["frozen"]), names.get(c["new"], c["new"]), row[1]))
    return out


@pytest.mark.parametrize("chen_choice", [None, "new", "both"])
def test_his_packet_moves_with_another_person_same_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chen_choice) -> None:  # type: ignore[no-untyped-def]
    world = new_world(tmp_path / "one", monkeypatch)
    his = chat(FIRST, 1, NARROW, OLD, CHEN_OLD)
    letter = chat(SECOND, 1, NARROW, f"all-bot：{MAIL}{NEW}", f"all-bot：{MAIL}{CHEN_NEW}")
    save2(world, his, letter)
    conn = open_ledger(world.settings.library("prod"))
    items = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    names = {row["fact_id"]: row["content"] for row in facts(world)}
    for item in items:
        c = json.loads(world.rows("SELECT claims FROM review_queue WHERE review_id = ?", item.review_id)[0][0])
        if names[c["frozen"]] == KEPT:
            decide(world.next_morning().settings, "prod", item.review_id, "frozen")
        elif chen_choice is not None:
            decide(world.next_morning().settings, "prod", item.review_id, chen_choice)
    save2(world, chat(FIRST, 2, PAY, OLD, CHEN_OLD))
    # 期望：照 test_his_own_words_without_a_freeze_keep_the_ruling (PAY, None) 那一种，老周那封信说的“示例快递”谁问都不现行
    assert status_of(world)[REFUSED][3] is not None
    assert "示例快递" not in current(world, "biz") or chen_choice in ("new", "both")


CHEN_KEPT, CHEN_REFUSED = "陈望舒在示例物流上班", "陈望舒在示例快递上班"


@pytest.mark.parametrize("zhou_choice", [None, "new"])
def test_ruling_on_chen_moves_into_zhous_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zhou_choice) -> None:  # type: ignore[no-untyped-def]
    """反过来：主人定的是小陈那一对（留物流），老周那一对没定或定了用新的。他那一包换到 PAY。"""
    world = new_world(tmp_path / "one", monkeypatch)
    his = chat(FIRST, 1, NARROW, OLD, CHEN_OLD)
    letter = chat(SECOND, 1, NARROW, f"all-bot：{MAIL}{NEW}", f"all-bot：{MAIL}{CHEN_NEW}")
    save2(world, his, letter)
    conn = open_ledger(world.settings.library("prod"))
    items = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    names = {row["fact_id"]: row["content"] for row in facts(world)}
    for item in items:
        c = json.loads(world.rows("SELECT claims FROM review_queue WHERE review_id = ?", item.review_id)[0][0])
        if names[c["frozen"]] == CHEN_KEPT:
            decide(world.next_morning().settings, "prod", item.review_id, "frozen")
        elif zhou_choice is not None:
            decide(world.next_morning().settings, "prod", item.review_id, zhou_choice)
    save2(world)
    save2(world, chat(FIRST, 2, PAY, OLD, CHEN_OLD))
    chen = [r for r in facts(world) if r["content"] == CHEN_REFUSED][0]
    assert chen["superseded_by"] is not None, "主人否掉的小陈那条又现行了"


@pytest.mark.parametrize("chen_choice", ["new", "both"])
def test_corrupted_ruling_asks_again_later(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chen_choice) -> None:  # type: ignore[no-untyped-def]
    """小陈那一对定过（用新的/两边都留），被改指到老周身上以后，信也换到 PAY、和他那一包又到一个组：不该再问小陈那一对。"""
    world = new_world(tmp_path / "one", monkeypatch)
    his = chat(FIRST, 1, NARROW, OLD, CHEN_OLD)
    letter = chat(SECOND, 1, NARROW, f"all-bot：{MAIL}{NEW}", f"all-bot：{MAIL}{CHEN_NEW}")
    save2(world, his, letter)
    conn = open_ledger(world.settings.library("prod"))
    items = [one for one in open_items(conn, world.settings) if one.kind == "frozen_conflict"]
    conn.close()
    names = {row["fact_id"]: row["content"] for row in facts(world)}
    for item in items:
        c = json.loads(world.rows("SELECT claims FROM review_queue WHERE review_id = ?", item.review_id)[0][0])
        decide(world.next_morning().settings, "prod", item.review_id, "frozen" if names[c["frozen"]] == KEPT else chen_choice)
    before = {str(r["content"]): (r["status"], r["superseded_by"] is not None) for r in facts(world)}
    save2(world, chat(FIRST, 2, PAY, OLD, CHEN_OLD))
    save2(world, chat(SECOND, 2, PAY, f"all-bot：{MAIL}{NEW}", f"all-bot：{MAIL}{CHEN_NEW}"))
    after = {str(r["content"]): (r["status"], r["superseded_by"] is not None) for r in facts(world)}
    opened = claims_of(world, "frozen_conflict")
    assert not opened and before == after
