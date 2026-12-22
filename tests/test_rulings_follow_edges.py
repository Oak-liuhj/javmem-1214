"""定过的冲突跟着走（_follow_rulings）的边角：整体复审（12-20）找到的。例子都是编的。"""

from __future__ import annotations

import json

from helpers import World
from test_repeats import clock  # noqa: F401
from test_withdrawn_facts import run

from javmem.application.extraction.write import LedgerWriter


def test_an_empty_group_with_an_old_ruling_does_not_crash(world: World, clock) -> None:  # noqa: ANN001, F811
    """一组的事实都没了（rows 是空的），记着的裁定里有老写法（D340 那时没记主体）的：不能 IndexError，什么都不做。"""
    run(world, (1, "我：青柚那批瓷砖 12-09 到港。"))
    (kept,) = [row[0] for row in world.rows("SELECT fact_id FROM facts")]
    conn = world.ledger()
    try:
        conn.execute("BEGIN")
        conn.execute("INSERT INTO review_queue (kind, claims, quotes, decision, decided_at, decided_by, created_at) VALUES"
                     " ('frozen_conflict', ?, '[]', 'keep_frozen', '2026-11-02T08:00:00+08:00', 'owner', '2026-11-02T08:00:00+08:00')",
                     (json.dumps({"frozen": "Fgone000000000000", "new": "Fnew0000000000000", "value_print": "v", "packets": ["p"]}),))
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
        writer._follow_rulings("g-empty", [], {})  # 记着的先读进来：原来那条不在，没有主体，放在 None 底下
        assert writer._moved_rulings is not None and None in writer._moved_rulings
        cached = writer._moved_rulings[None]
        writer._moved_rulings[None] = {(kept, "Fnew0000000000000"): value for value in cached.values()}
        writer._supersede("g-empty", "2026-11-08T08:00:00+08:00")  # 空了的一组
    finally:
        conn.execute("ROLLBACK")
        conn.close()
