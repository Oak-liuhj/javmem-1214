"""点名共享第 4 步（H3.4，主人 12-09 第 2 件）：共享出去的那条跟着原条。

- 原条撤回了（按包、按事实）：共享的那条当场藏起来（小包跟着撤回，问答日志里查回过它的行跟着清），进待确认；
  放回来（不调模型，主人担保，以后不再跟）、删掉、接着藏着；
- 原条被新说法替代了：照旧留着，进待确认；照旧留着（同一个样子不再问）、收回；
- 原条编号变了：照证据的指纹认回来，不问；认不出的照旧留着，问一声；
- 原条的包彻底删除了：还没定的那条小包一起彻底删除，共享清单的字抹掉；
- 30 天没人管：撤回了的接着藏着，别的照旧留着；
- Bot 看不到这几条待确认（不进 entity_card 的 pending）。
名字、句子都是编的。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from helpers import World, build_packet
from share_world import DESK, DESK_LINE, LOGISTICS, SHARE_PACKET_ID, ZHOU, build, extract, fact_of
from test_share_fact import ask, draft, ids, share
from test_write import l3_fact, write

from javmem.application.governance import share as sharing
from javmem.application.governance.review import ReviewError, decide, open_items, remind
from javmem.application.governance.withdraw import purge, withdraw
from javmem.application.query.tools import call_tool, entity_card, memory_search
from javmem.domain.extraction.window import Window
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main

DESK_ID = "2026-12-08_2330_desk-bot"
LATER_LINE = "老周一月起改在示例快递上班。"
LATER = build_packet(
    stamp="2026-12-09_2330",
    created_at="2026-12-09T23:30:00+08:00",
    covers_from="2026-12-09T00:00:00+08:00",
    covers_to="2026-12-09T23:30:00+08:00",
    body=f"## 原话 · 10:00\n- [10:00] 我：{LATER_LINE}\n",
)
EXPRESS = {"key": "e3", "mention": "示例快递", "name": "示例快递", "type": "公司或机构"}


def later_extract(window: Window) -> Mapping[str, object] | None:
    """业务区后来那一包：同一个人换了工作单位（替代原条）。"""
    found = dict(extract(window) or {"entities": [], "facts": [], "relations": []})
    for line in window.targets:
        if line.text == LATER_LINE:
            found["entities"] = [*found["entities"], ZHOU, EXPRESS]  # type: ignore[list-item]
            found["facts"] = [*found["facts"], l3_fact(  # type: ignore[list-item]
                window, LATER_LINE.rstrip("。"), "周建华一月起改在示例快递上班", subject="e1", attribute="工作单位",
                value="示例快递", occurred_at="2027-01", time_precision="month",
                entities=[{"key": "e1", "role": "subject"}, {"key": "e3", "role": "object"}])]
    return found


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return build(tmp_path, monkeypatch)


def shared(world: World) -> tuple[str, sharing.ShareReport]:
    origin = fact_of(world, "工作单位", "business")
    return origin, share(world, origin)


def open_share_reviews(world: World) -> list[tuple[int, str]]:
    conn = open_ledger(world.settings.library("prod"))
    try:
        return [(item.review_id, item.kind) for item in open_items(conn, world.settings) if item.kind.startswith("share_")]
    finally:
        conn.close()


def state(world: World) -> str:
    return str(world.rows("SELECT state FROM shares WHERE share_id = 1")[0][0])


def general_sees(world: World) -> list[str]:
    return ids(ask(world, "general-bot", memory_search, {"query": "示例物流"}))


# ---------- 原条撤回了 ----------


def test_withdrawing_the_origin_hides_the_share(world: World) -> None:
    origin, report = shared(world)
    logged = replace(world.settings, caller="general-bot", query_log="logs/query-log.jsonl")
    assert ids(call_tool("memory_search", {"query": "示例物流"}, settings=logged)) == [report.item_id]

    done = withdraw(world.settings, "prod", packets=[DESK_ID])
    assert done.shares == [SHARE_PACKET_ID] and SHARE_PACKET_ID in done.packets
    assert done.query_log_deleted == 1  # 查回过共享那条的那一行，跟着撤回的规矩清了
    assert state(world) == "hidden"
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]
    assert world.rows("SELECT 1 FROM facts WHERE fact_id = ?", report.item_id) == []
    assert general_sees(world) == []
    assert open_share_reviews(world) == [(open_share_reviews(world)[0][0], "share_origin_withdrawn")]
    review = world.rows("SELECT claims, quotes FROM review_queue WHERE kind = 'other'")[0]
    assert json.loads(review["quotes"]) == [] and DESK_LINE not in review["claims"]  # 不带原文
    assert "shares" in done.to_dict()


def test_withdrawing_only_the_origin_fact_also_hides(world: World) -> None:
    origin, _ = shared(world)
    withdraw(world.settings, "prod", facts=[origin])
    assert state(world) == "hidden"
    assert general_sees(world) == []


def test_withdrawing_something_else_leaves_the_share(world: World) -> None:
    _, report = shared(world)
    done = withdraw(world.settings, "prod", packets=["2026-12-08_2330_books-bot"])
    assert done.shares == [] and "shares" not in done.to_dict()  # 和以前一字不差
    assert state(world) == "active" and general_sees(world) == [report.item_id]


def test_put_it_back(world: World) -> None:
    _, report = shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, _),) = open_share_reviews(world)
    assert decide(world.settings, "prod", review_id, "frozen") == review_id
    assert state(world) == "active"
    assert general_sees(world) == [report.item_id]  # 照共享清单重写，不调模型
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is None  # type: ignore[index]
    assert json.loads(world.rows("SELECT followed FROM shares")[0][0]).get("vouched")
    assert open_share_reviews(world) == []
    # 主人担保了：以后再撤回别的、写账，都不再跟着原条藏起来
    withdraw(world.settings, "prod", packets=["2026-12-08_2330_books-bot"])
    assert state(world) == "active" and general_sees(world) == [report.item_id]


def test_drop_and_keep_hidden(world: World) -> None:
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, _),) = open_share_reviews(world)
    decide(world.settings, "prod", review_id, "hidden")
    assert state(world) == "hidden" and open_share_reviews(world) == []
    with pytest.raises(ReviewError):
        decide(world.settings, "prod", review_id, "drop")  # 定过了


def test_drop_after_withdrawal(world: World) -> None:
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    ((review_id, _),) = open_share_reviews(world)
    with pytest.raises(ReviewError, match="不能这样定"):
        decide(world.settings, "prod", review_id, "new")
    decide(world.settings, "prod", review_id, "drop")
    assert state(world) == "undone"
    assert general_sees(world) == []


def test_pending_share_whose_origin_was_withdrawn_is_not_finished(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    origin = fact_of(world, "工作单位", "business")
    picked = draft(world, origin)

    def crash(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(sharing, "ingest_one", crash)
    with pytest.raises(KeyboardInterrupt):
        sharing.share_fact(world.settings, "prod", origin, confirm=picked.fingerprint)
    monkeypatch.undo()
    withdraw(world.settings, "prod", packets=[DESK_ID])
    assert sharing.resume(world.settings, "prod") == []
    assert state(world) == "undone"
    assert world.files("inbox/owner-share") == []
    assert general_sees(world) == []


# ---------- 原条被替代了、编号变了、没了 ----------


def test_superseded_origin_asks_and_keeps(world: World) -> None:
    origin, report = shared(world)
    world.drop("inbox/desk-bot", LATER)
    world.intake()
    write(world, later_extract).close()
    assert world.rows("SELECT superseded_by FROM facts WHERE fact_id = ?", origin)[0][0]
    assert state(world) == "active" and general_sees(world) == [report.item_id]  # 照旧留着
    ((review_id, kind),) = open_share_reviews(world)
    assert kind == "share_origin_changed"
    out = review_text(world)
    assert "原条被新说法替代了" in out and "示例快递" in out and "--keep frozen 照旧留着" in out

    decide(world.settings, "prod", review_id, "frozen")
    assert open_share_reviews(world) == []
    write(world, later_extract).close()  # 同一个样子不再问
    remind(world.settings, "prod", force=True)
    assert open_share_reviews(world) == []


def test_superseded_origin_drop_takes_the_share_back(world: World) -> None:
    shared(world)
    world.drop("inbox/desk-bot", LATER)
    world.intake()
    write(world, later_extract).close()
    ((review_id, _),) = open_share_reviews(world)
    decide(world.settings, "prod", review_id, "drop")
    assert state(world) == "undone"
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]
    assert general_sees(world) == []


def test_origin_moved_is_found_again_by_its_evidence(world: World) -> None:
    origin, _ = shared(world)
    world.execute("UPDATE shares SET origin_id = 'F0000000000000000'")
    remind(world.settings, "prod", force=True)  # 每天那一回兜底看一眼
    assert world.rows("SELECT origin_id FROM shares")[0][0] == origin
    assert open_share_reviews(world) == []


def test_origin_gone_without_withdrawal_asks(world: World) -> None:
    _, report = shared(world)
    world.execute("UPDATE shares SET origin_id = 'F0000000000000000', origin_prints = '[]'")
    remind(world.settings, "prod", force=True)
    ((_, kind),) = open_share_reviews(world)
    assert kind == "share_origin_gone"
    assert state(world) == "active" and general_sees(world) == [report.item_id]


# ---------- 彻底删除、30 天、Bot 看不到 ----------


def test_purging_the_origin_purges_an_undecided_share(world: World) -> None:
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    report = purge(world.settings, "prod", DESK_ID)
    assert report.shares == [SHARE_PACKET_ID]
    row = world.rows("SELECT state, content, names, shape, origin_shape FROM shares")[0]
    assert (row["state"], row["content"], row["names"], row["shape"], row["origin_shape"]) == ("purged", "", "[]", "{}", "{}")
    assert world.packet_row(SHARE_PACKET_ID)["purged_at"] is not None  # type: ignore[index]
    assert world.rows("SELECT count(*) FROM raw_sentences WHERE packet_id = ?", SHARE_PACKET_ID)[0][0] == 0
    assert open_share_reviews(world) == []
    blob = (world.data / "ledger" / "prod.db").read_bytes()
    assert "示例物流上班".encode() not in blob  # 那句话不留在账本文件里（整理过）


def test_purging_an_undone_share_packet_wipes_its_row(world: World) -> None:
    shared(world)
    sharing.undo_share(world.settings, "prod", 1)
    purge(world.settings, "prod", SHARE_PACKET_ID)
    row = world.rows("SELECT state, content FROM shares")[0]
    assert (row["state"], row["content"]) == ("purged", "")


def test_thirty_days_without_an_answer(world: World) -> None:
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    later = world.at(world.settings.now() + timedelta(days=31))
    reminder = remind(later.settings, "prod", force=True)
    assert len(reminder.expired) == 1
    assert state(world) == "hidden"  # 接着藏着
    decision = world.rows("SELECT decision, decided_by FROM review_queue WHERE kind = 'other'")[0]
    assert (decision["decision"], decision["decided_by"]) == ("keep_hidden", "auto")


def test_bots_are_not_asked_about_share_reviews(world: World) -> None:
    shared(world)
    world.drop("inbox/desk-bot", LATER)
    world.intake()
    write(world, later_extract).close()
    assert open_share_reviews(world)
    card = ask(world, "desk-bot", entity_card, {"entity": "示例物流"})
    assert not card.get("pending")


def review_text(world: World) -> str:
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert main(["review", "--library", "prod"]) == 0
    return buffer.getvalue()


def test_cli_decide_by_code(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    shared(world)
    withdraw(world.settings, "prod", packets=[DESK_ID])
    out = review_text(world)
    assert "点名共享：原条撤回了" in out and "--keep frozen 放回来" in out
    code = world.rows("SELECT code FROM review_queue WHERE kind = 'other'")[0][0]
    assert code and main(["review", "--library", "prod", "--decide", code, "--keep", "frozen"]) == 0
    assert state(world) == "active"
    assert LOGISTICS and DESK  # 编的世界照旧


# ---------- 原条的包后来标成了 private（INV-S-3） ----------

PRIVATE_DESK = build_packet(
    stamp="2026-12-08_2330",
    created_at="2026-12-08T23:30:00+08:00",
    covers_from="2026-12-08T00:00:00+08:00",
    covers_to="2026-12-08T23:30:00+08:00",
    body=f"## 原话 · 10:00\n- [10:00] 我：{DESK_LINE}\n",
    revision=2,
    privacy="private",
)


def turned_private(world: World) -> None:
    world.drop("inbox/desk-bot", PRIVATE_DESK)
    world.intake()
    write(world, extract).close()


@pytest.mark.parametrize("vouched", [False, True])
def test_an_origin_turned_private_hides_the_share_before_asking(world: World, vouched: bool) -> None:
    """INV-S-3：共享过的那一条，它的包重发成 private（不上云）：写账时共享的那条先藏起来（小包撤回），再问主人。以前照“原条没了”问，
    他回答以前通用区一直查得到。主人以前放回来、担保过的也一样：private 一律不能共享。只能删掉、接着藏着，不能放回来。"""
    _, report = shared(world)
    if vouched:  # 以前原条撤回过、主人放回来了（test_put_it_back 那样），以后不再跟着原条
        world.execute("UPDATE shares SET followed = '{\"vouched\": \"2026-12-10T16:00:00+08:00\"}'")
    assert general_sees(world) != []
    turned_private(world)
    assert state(world) == "hidden" and general_sees(world) == []
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]
    ((review_id, kind),) = open_share_reviews(world)
    assert kind == "share_origin_withdrawn"
    assert json.loads(world.rows("SELECT claims FROM review_queue WHERE review_id = ?", review_id)[0][0]).get("private") is True
    assert "放不回来" in review_text(world)
    with pytest.raises(ReviewError, match="private"):
        decide(world.settings, "prod", review_id, "frozen")
    assert state(world) == "hidden" and general_sees(world) == []
    decide(world.settings, "prod", review_id, "hidden")
    assert state(world) == "hidden" and open_share_reviews(world) == []


def test_an_origin_turned_private_can_be_dropped(world: World) -> None:
    shared(world)
    turned_private(world)
    ((review_id, _),) = open_share_reviews(world)
    decide(world.settings, "prod", review_id, "drop")
    assert state(world) == "undone" and general_sees(world) == []


# ---------- 原条换了编号（INV-M-1 的 renumber）：共享清单跟着改 ----------


def test_renumbering_the_origin_moves_the_share_with_it(world: World) -> None:
    """整体复审（12-20）：原条是冻结的空壳，合并实体、换了范围时照新键换编号（LedgerWriter.renumber，INV-M-1），共享清单里记的原条编号
    也要跟着换；不然跟着原条时认不回来（主体换了，照证据认也认不出），多问一条“原条没了”。"""
    from javmem.application.extraction.write import LedgerWriter
    from javmem.infrastructure.storage.ledger import transaction

    origin, _ = shared(world)
    other = next(str(row[0]) for row in world.rows("SELECT entity_id FROM entities")
                 if str(row[0]) != str(world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", origin)[0][0]))
    conn = world.ledger()
    try:
        with transaction(conn):
            conn.execute("UPDATE facts SET frozen = 1 WHERE fact_id = ?", (origin,))
            conn.execute("DELETE FROM fact_claims WHERE fact_id = ?", (origin,))
            writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
            key = "merged|" + origin
            new = writer.renumber(origin, key, {"merge_key": key, "subject_entity_id": other})  # 合并换了主体
            writer.follow_shares("2026-12-10T09:00:00+08:00")
    finally:
        conn.close()
    assert new != origin
    assert world.rows("SELECT origin_id FROM shares WHERE share_id = 1")[0][0] == new
    assert open_share_reviews(world) == []
