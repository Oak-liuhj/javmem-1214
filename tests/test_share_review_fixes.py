"""点名共享（H3.4）另找的子代理审出来的几处：每一条照审阅的复现写成“应该这样”的测试，修之前都是红的。

1. 收回、处理待确认时删掉，碰上结果库被占着（一轮抽取正在跑）：什么都不动、说忙，不留“清单说收回了、别的 Bot 还看得到”；
   命令行的 review --decide 也照样说忙，不冒错误。
2. 没写完的共享（小包收了、说法没写）、没做完的收回：碰上原条撤回、彻底删除，跟着撤回、彻底删除。
3. 收回共享不让原条那边的人改名、包重排队（共享那句话给的出处不算丢了的名字）。
4. 原条先被替代（问了一声）、后来又撤回：照样藏起来、开“原条撤回了”那一条，能放回来。
5. 整本重建（撤回记录先导进来）以后放回来：照共享清单重投小包、重写，一次就成。
6. 收回了的共享，原条的包彻底删除时小包也彻底删除；放回来过（主人担保）的，原条彻底删除以后原条那份样子抹掉。
7. 英文的名字要在词的边界上（“email”里的“Mai”不算）；按事实撤回了共享出去的那条，清单记成收回了、能再共享。
复审又提了三处小的：收回时收件正好把没写完的小包收进来；放回来断在中间以后接着藏着；彻底删除跟着删共享小包时碰上结果库
被占着。
名字、句子都是编的。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from helpers import World
from share_world import BOOKS, SHARE_PACKET_ID, build, extract, fact_of
from test_share_fact import ask, draft, ids, share
from test_write import write

from javmem.application.governance import share as sharing
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import decide, remind
from javmem.application.governance.withdraw import export_records, purge, unwithdraw, withdraw
from javmem.application.query.tools import memory_search, raw_search
from javmem.infrastructure.storage.store import ResultStore, StoreBusy
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

DESK_ID = "2026-12-08_2330_desk-bot"
ORIGIN_TEXT = "示例物流上班"  # 原条（抽取写的）那句话里的一段，默认共享出去的就是它


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return build(tmp_path / "old", monkeypatch)


def general(world: World) -> list[str]:
    return ids(ask(world, "general-bot", memory_search, {"query": "示例物流"}))


def general_raw(world: World) -> list[str]:
    return [str(item["id"]) for item in ask(world, "general-bot", raw_search, {"query": "示例物流"}).get("items", [])]  # type: ignore[union-attr]


def state(world: World, share_id: int = 1) -> str:
    return str(world.rows("SELECT state FROM shares WHERE share_id = ?", share_id)[0][0])


def open_reviews(world: World) -> list[tuple[int, str]]:
    return [(int(row[0]), json.loads(row[1])["reason"]) for row in world.rows(
        "SELECT review_id, claims FROM review_queue WHERE kind = 'other' AND decided_at IS NULL ORDER BY review_id")]


def where_is(db: Path, needle: str) -> list[str]:
    """账本里哪几张表、哪几列还有这一段字。"""
    conn = sqlite3.connect(db)
    found = []
    try:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
            try:
                columns = [row[1] for row in conn.execute(f"PRAGMA table_info('{table}')")]
            except sqlite3.DatabaseError:
                continue
            for column in columns:
                try:
                    hit = conn.execute(f"SELECT count(*) FROM '{table}' WHERE CAST(\"{column}\" AS TEXT) LIKE ?",
                                       (f"%{needle}%",)).fetchone()[0]
                except sqlite3.DatabaseError:
                    continue
                if hit:
                    found.append(f"{table}.{column}")
    finally:
        conn.close()
    return found


def files_with(root: Path, needle: str) -> list[str]:
    return [str(path.relative_to(root)) for path in root.rglob("*")
            if path.is_file() and path.suffix in (".md", ".json", ".jsonl", ".txt", ".yaml")
            and needle in path.read_text(encoding="utf-8", errors="ignore")]


def crash(*_: object, **__: object) -> None:
    raise KeyboardInterrupt


def later_extract_and_packet() -> tuple[str, object]:
    from test_share_follow import LATER, later_extract

    return LATER, later_extract


# ---------- 1. 结果库被占着 ----------


def test_undo_while_extraction_holds_the_store_changes_nothing(world: World) -> None:
    report = share(world, fact_of(world, "工作单位", "business"))
    store = ResultStore(world.data / "l3", exclusive=True)  # 一轮抽取正在跑
    try:
        with pytest.raises(StoreBusy):
            sharing.undo_share(world.settings, "prod", 1)
    finally:
        store.close()
    assert state(world) == "active" and general(world) == [report.item_id]  # 什么都没动：清单和看得到的对得上
    sharing.undo_share(world.settings, "prod", 1)  # 抽取跑完了再收回
    assert state(world) == "undone" and general(world) == [] and general_raw(world) == []


def test_decide_drop_while_the_store_is_busy_changes_nothing(world: World) -> None:
    later, later_extract = later_extract_and_packet()
    report = share(world, fact_of(world, "工作单位", "business"))
    world.drop("inbox/desk-bot", later)  # type: ignore[arg-type]
    world.intake()
    write(world, later_extract).close()  # type: ignore[arg-type]
    ((review_id, reason),) = open_reviews(world)
    assert reason == "share_origin_changed"
    store = ResultStore(world.data / "l3", exclusive=True)
    try:
        with pytest.raises(StoreBusy):
            decide(world.settings, "prod", review_id, "drop")
        assert main(["review", "--library", "prod", "--decide", str(review_id), "--drop"]) == 3  # 命令行说忙，不冒错误
    finally:
        store.close()
    assert open_reviews(world) == [(review_id, "share_origin_changed")]
    assert state(world) == "active" and general(world) == [report.item_id]
    decide(world.settings, "prod", review_id, "drop")
    assert state(world) == "undone" and general(world) == [] and open_reviews(world) == []


# ---------- 2. 没写完的共享、没做完的收回碰上原条撤回、彻底删除 ----------


def test_pending_share_with_a_live_packet_follows_the_origin(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    origin = fact_of(world, "工作单位", "business")
    picked = draft(world, origin)
    monkeypatch.setattr(sharing, "write_share_claim", crash)  # 小包投了、收了，说法还没写
    with pytest.raises(KeyboardInterrupt):
        sharing.share_fact(world.settings, "prod", origin, confirm=picked.fingerprint)
    monkeypatch.undo()
    assert state(world) == "pending" and general_raw(world)  # 小包那一句在原文层里
    done = withdraw(world.settings, "prod", packets=[DESK_ID])  # 主人撤回原条
    assert SHARE_PACKET_ID in done.packets
    assert state(world) == "undone" and general_raw(world) == []
    purge(world.settings, "prod", DESK_ID)
    assert state(world) == "purged" and general_raw(world) == []
    assert world.packet_row(SHARE_PACKET_ID)["purged_at"] is not None  # type: ignore[index]


def test_an_interrupted_undo_is_finished_by_the_next_withdrawal(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    world.execute("UPDATE shares SET state = 'undone', undone_at = '2026-12-10T15:31:00+08:00'")  # 记了收回、小包还没撤（老代码断在中间）
    assert general(world)
    done = withdraw(world.settings, "prod", packets=["2026-12-08_2330_books-bot"])  # 随便哪一次撤回都把它做完
    assert SHARE_PACKET_ID in done.packets
    assert general(world) == [] and general_raw(world) == []


# ---------- 3. 收回不动原条那边 ----------


def test_share_then_undo_leaves_the_private_zone_alone(world: World) -> None:
    origin = fact_of(world, "工作单位", "business")
    subject = world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", origin)[0][0]
    before = world.rows("SELECT canonical_name FROM entities WHERE entity_id = ?", subject)[0][0]
    packets_before = [tuple(row) for row in world.rows("SELECT packet_id, extraction FROM packets ORDER BY packet_id")]
    share(world, origin)
    undone = sharing.undo_share(world.settings, "prod", 1)
    assert undone.withdrawn is not None and undone.withdrawn.requeued == []
    assert world.rows("SELECT canonical_name FROM entities WHERE entity_id = ?", subject)[0][0] == before
    packets_after = [tuple(row) for row in world.rows(
        "SELECT packet_id, extraction FROM packets WHERE packet_id != ? ORDER BY packet_id", SHARE_PACKET_ID)]
    assert packets_after == packets_before


# ---------- 4. 原条先被替代、后撤回 ----------


def test_origin_superseded_then_withdrawn_opens_the_withdrawn_review(world: World) -> None:
    later, later_extract = later_extract_and_packet()
    report = share(world, fact_of(world, "工作单位", "business"))
    world.drop("inbox/desk-bot", later)  # type: ignore[arg-type]
    world.intake()
    write(world, later_extract).close()  # type: ignore[arg-type]
    assert [reason for _, reason in open_reviews(world)] == ["share_origin_changed"]
    withdraw(world.settings, "prod", packets=[DESK_ID])
    assert state(world) == "hidden" and general(world) == []
    ((review_id, reason),) = open_reviews(world)  # 替代那一条关掉了，换成撤回那一条
    assert reason == "share_origin_withdrawn"
    decide(world.settings, "prod", review_id, "frozen")  # 放回来
    assert state(world) == "active" and general(world) == [report.item_id]


# ---------- 5. 整本重建以后放回来 ----------


def test_put_back_after_a_rebuild(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    withdraw(world.settings, "prod", packets=[DESK_ID])
    exported = export_decisions(world.settings, "prod")
    records = export_records(world.settings, "prod")
    data = tmp_path / "new" / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    new = World(data.resolve(), Settings.from_env()).at(world.settings.now())
    assert main(["init"]) == 0
    withdraw(new.settings, "prod", records=records)  # 撤回记录先导进来，再收包：小包不收进新账本
    new.drop("inbox/books-bot", BOOKS)
    new.intake()
    write(new, extract).close()
    import_decisions(new.settings, "prod", exported)
    ((review_id, reason),) = open_reviews(new)
    assert reason == "share_origin_withdrawn"
    decide(new.settings, "prod", review_id, "frozen")  # 一次就成：照共享清单重投小包、重写
    assert state(new) == "active" and open_reviews(new) == []
    assert ask(new, "general-bot", memory_search, {"query": "示例物流"})["result"] == "hit"


# ---------- 6. 彻底删除以后不留字 ----------


def test_undone_share_is_purged_with_the_origin(world: World) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    sharing.undo_share(world.settings, "prod", 1)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    done = purge(world.settings, "prod", DESK_ID)
    assert done.shares == [SHARE_PACKET_ID]
    assert state(world) == "purged"
    assert where_is(world.data / "ledger" / "prod.db", ORIGIN_TEXT) == []
    assert files_with(world.data, ORIGIN_TEXT) == []


def test_drill_with_an_undone_share(world: World, tmp_path: Path) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    sharing.undo_share(world.settings, "prod", 1)
    target = tmp_path / "drill"
    code = main(["drill", "delete", "--from", str(world.data), "--to", str(target), "--library", "prod",
                 "--packet", DESK_ID, "--purge"])
    assert code == 0
    assert ORIGIN_TEXT.encode() not in (target / "data" / "ledger" / "prod.db").read_bytes()


def test_vouched_share_forgets_the_origin_value_after_purge(world: World) -> None:
    origin = fact_of(world, "工作单位", "business")
    share(world, origin, text="老周十二月起在一家物流公司上班", value="一家物流公司")
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, _),) = open_reviews(world)
    decide(world.settings, "prod", review_id, "frozen")  # 主人担保
    purge(world.settings, "prod", DESK_ID)
    assert state(world) == "active"
    assert "示例物流" not in str(world.rows("SELECT origin_shape FROM shares")[0][0])
    assert where_is(world.data / "ledger" / "prod.db", "示例物流") == []


# ---------- 7. 英文名字的边界、按事实撤回共享出去的那条 ----------


def test_latin_names_need_word_boundaries(world: World) -> None:
    origin = fact_of(world, "工作单位", "business")
    subject = world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", origin)[0][0]
    world.execute("INSERT INTO aliases (alias_id, entity_id, alias, status, created_at, alias_key) VALUES"
                  " ('Atest', ?, 'Mai', 'verified', '2026-12-01T00:00:00+08:00', 'mai')", subject)
    picked = draft(world, origin, text="老周十二月起在示例物流上班，有事发email")
    assert "Mai" not in [use.name for use in picked.names]
    picked = draft(world, origin, text="老周（Mai）十二月起在示例物流上班")
    assert "Mai" in [use.name for use in picked.names]  # 单独写出来的照样认


def test_withdrawing_the_shared_item_by_fact_counts_as_undo(world: World) -> None:
    origin = fact_of(world, "工作单位", "business")
    report = share(world, origin)
    withdraw(world.settings, "prod", facts=[report.item_id])
    assert state(world) == "undone" and general(world) == []
    again = share(world, origin, text="老周十二月起在示例物流上班")  # 能再共享
    assert again.share_id == 2 and general(world) == [again.item_id]
    assert remind  # 编的世界照旧


# ---------- 复审：三处小的 ----------


def test_undo_while_intake_takes_the_pending_packet_in(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    origin = fact_of(world, "工作单位", "business")
    picked = draft(world, origin)
    monkeypatch.setattr(sharing, "write_share_claim", crash)  # 小包投了、收了，说法还没写
    with pytest.raises(KeyboardInterrupt):
        sharing.share_fact(world.settings, "prod", origin, confirm=picked.fingerprint)
    monkeypatch.undo()
    assert general_raw(world)
    # 收回先看小包收没收进来：看的时候还没收（拿锁以前），记收回、拿到锁的时候收件已经把它收进来了
    monkeypatch.setattr(sharing, "_live_packet", lambda *_: False)
    undone = sharing.undo_share(world.settings, "prod", 1)
    assert undone.withdrawn is None
    assert state(world) == "undone" and general_raw(world) == []  # 锁里撤回，不等下一次跟着原条
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]


def test_keep_hidden_after_a_put_back_cut_in_the_middle(world: World) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, reason),) = open_reviews(world)
    assert reason == "share_origin_withdrawn"
    unwithdraw(world.settings, "prod", [SHARE_PACKET_ID], shared=True)  # 放回来断在中间：解除了撤回、还没重写
    assert general_raw(world)  # 小包那一句又查得到了
    decide(world.settings, "prod", review_id, "hidden")  # 接着藏着：先撤回小包
    assert state(world) == "hidden" and general_raw(world) == [] and open_reviews(world) == []


def test_purge_cascade_hitting_a_busy_store_says_what_is_left(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    import javmem.application.governance.withdraw as withdrawing

    share(world, fact_of(world, "工作单位", "business"))
    sharing.undo_share(world.settings, "prod", 1)
    withdraw(world.settings, "prod", packets=[DESK_ID])

    def busy(*_: object, **__: object) -> None:
        raise StoreBusy("结果库被占着")

    monkeypatch.setattr(withdrawing, "purge", busy)  # 跟着删共享小包那一步，正好一轮抽取占着结果库
    with pytest.raises(StoreBusy, match="再跑一次同一条彻底删除"):
        purge(world.settings, "prod", DESK_ID)
    assert world.packet_row(DESK_ID)["purged_at"] is not None  # type: ignore[index]  # 原条那个包删完了
    assert general_raw(world) == []  # 小包撤回着，别的 Bot 看不到
    monkeypatch.undo()
    done = purge(world.settings, "prod", DESK_ID)  # 再跑一次同一条
    assert done.shares == [SHARE_PACKET_ID] and state(world) == "purged"
    assert where_is(world.data / "ledger" / "prod.db", ORIGIN_TEXT) == []
