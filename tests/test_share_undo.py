"""点名共享第 3 步（H3.4）：javmem share --undo 收回共享。

收回就是撤回那个小包（javmem.application.governance.withdraw 现成的那一套）：通用区里的那条、带出去的名字、向量、问答日志里查回过它的行、
主图都清掉；原条一个字不动；撤回清单里记着它；收回以后还能再共享。普通的解除撤回不许把小包放回来。断在两步中间的，
--resume 接着撤。名字、句子都是编的。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from share_world import DESK_TEXT, SHARE_PACKET_ID, build, fact_of
from test_share_fact import ask, draft, ids, share, snapshot

from javmem.application.governance import share as sharing
from javmem.application.governance.withdraw import WithdrawError, export_records, unwithdraw
from javmem.application.query.raw_search import raw_search
from javmem.application.query.tools import call_tool, entity_card, memory_search
from javmem.interfaces.commands.cli import main


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return build(tmp_path, monkeypatch)


def log_rows(world: World) -> list[dict[str, object]]:
    path = world.data / "logs" / "query-log.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_undo_clears_everything_the_share_put_out(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    before = snapshot(world, fact_id)
    report = share(world, fact_id)
    new = str(report.item_id)
    logged = replace(world.settings, caller="general-bot", query_log="logs/query-log.jsonl")
    assert ids(call_tool("memory_search", {"query": "示例物流"}, settings=logged)) == [new]
    assert len(log_rows(world)) == 1
    assert world.rows("SELECT 1 FROM fact_vectors WHERE fact_id = ?", new)

    undone = sharing.undo_share(world.settings, "prod", 1)
    assert (undone.share_id, undone.packet_id, undone.item_id) == (1, SHARE_PACKET_ID, new)
    assert undone.withdrawn is not None and undone.withdrawn.packets == [SHARE_PACKET_ID]
    assert undone.withdrawn.query_log_deleted == 1
    assert log_rows(world) == []

    (row,) = world.rows("SELECT state, undone_at FROM shares")
    assert row["state"] == "undone" and row["undone_at"]
    assert world.rows("SELECT 1 FROM facts WHERE fact_id = ?", new) == []
    assert world.rows("SELECT 1 FROM fact_vectors WHERE fact_id = ?", new) == []
    assert world.rows("SELECT 1 FROM evidence WHERE packet_id = ?", SHARE_PACKET_ID) == []
    assert world.rows("SELECT 1 FROM fact_claims WHERE window_id = 'share:1'") == []
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]
    assert snapshot(world, fact_id) == before  # 原条不动

    assert ask(world, "general-bot", memory_search, {"query": "示例物流"})["result"] == "none"
    assert ask(world, "general-bot", raw_search, {"query": "示例物流"})["result"] == "none"
    assert ask(world, "general-bot", entity_card, {"entity": "周建华"})["result"] == "none"
    assert ids(ask(world, "desk-bot", memory_search, {"query": "示例物流"})) == [fact_id]  # 原条照旧

    # 撤回清单里记着它：恢复备份时照清单再撤一遍
    assert SHARE_PACKET_ID in json.dumps(export_records(world.settings, "prod"), ensure_ascii=False)


def test_undo_twice_and_unknown(world: World) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    sharing.undo_share(world.settings, "prod", 1)
    with pytest.raises(sharing.ShareError, match="早就收回了"):
        sharing.undo_share(world.settings, "prod", 1)
    with pytest.raises(sharing.ShareError, match="没有共享 #9"):
        sharing.undo_share(world.settings, "prod", 9)


def test_share_again_after_undo(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    share(world, fact_id)
    sharing.undo_share(world.settings, "prod", 1)
    again = share(world, fact_id, text="老周十二月起在示例物流上班")
    assert again.share_id == 2 and again.packet_id == f"{SHARE_PACKET_ID}_2"  # 撤回过的包号不再收，换一个
    assert ids(ask(world, "general-bot", memory_search, {"query": "示例物流"})) == [again.item_id]
    card = ask(world, "general-bot", entity_card, {"entity": "老周"})
    assert card["result"] == "hit"


def test_plain_unwithdraw_cannot_bring_a_share_packet_back(world: World) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    sharing.undo_share(world.settings, "prod", 1)
    with pytest.raises(WithdrawError, match="点名共享的小包"):
        unwithdraw(world.settings, "prod", [SHARE_PACKET_ID])
    assert world.packet_row(SHARE_PACKET_ID)["withdrawn_at"] is not None  # type: ignore[index]


def test_resume_finishes_an_undo_cut_in_the_middle(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    share(world, fact_of(world, "工作单位", "business"))

    def crash(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(sharing, "_withdraw_packets", crash)
    with pytest.raises(KeyboardInterrupt):
        sharing.undo_share(world.settings, "prod", 1)
    # 先撤回再记（审阅第 1 条）：断在撤回里的，什么都没动，清单和看得到的对得上
    assert world.rows("SELECT state FROM shares")[0][0] == "active"
    assert ask(world, "general-bot", memory_search, {"query": "示例物流"})["result"] == "hit"
    monkeypatch.undo()
    # 老代码断在中间留下的样子（记了收回、小包还没撤）：下一次 javmem share 接着撤
    world.execute("UPDATE shares SET state = 'undone', undone_at = '2026-12-10T15:31:00+08:00'")
    assert ask(world, "general-bot", memory_search, {"query": "示例物流"})["result"] == "hit"  # 还没撤
    assert sharing.resume(world.settings, "prod") == []
    assert ask(world, "general-bot", memory_search, {"query": "示例物流"})["result"] == "none"


def test_undo_before_the_packet_was_taken_in(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """没写完（小包投了、还没收）就收回：收件目录里那个文件删掉，下一次收件不会把它收进来。"""
    fact_id = fact_of(world, "工作单位", "business")
    picked = draft(world, fact_id)

    def crash(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(sharing, "ingest_one", crash)
    with pytest.raises(KeyboardInterrupt):
        sharing.share_fact(world.settings, "prod", fact_id, confirm=picked.fingerprint)
    monkeypatch.undo()
    assert world.files("inbox/owner-share") == [f"{SHARE_PACKET_ID}.md"]
    undone = sharing.undo_share(world.settings, "prod", 1)
    assert undone.withdrawn is None
    assert world.files("inbox/owner-share") == []
    world.intake()
    assert world.packet_row(SHARE_PACKET_ID) is None


def test_someone_withdrew_the_share_packet_directly(world: World) -> None:
    """有人直接 javmem withdraw --packet 了小包（或者恢复备份时照撤回清单又撤了一遍）：共享清单跟着记成收回了。"""
    from javmem.application.governance.withdraw import withdraw

    share(world, fact_of(world, "工作单位", "business"))
    withdraw(world.settings, "prod", packets=[SHARE_PACKET_ID])
    assert sharing.resume(world.settings, "prod") == []
    assert world.rows("SELECT state FROM shares")[0][0] == "undone"
    assert ask(world, "general-bot", memory_search, {"query": "示例物流"})["result"] == "none"


def test_cli_undo(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    assert main(["share", "--library", "prod", "--undo", "1"]) == 0
    out = capsys.readouterr().out
    assert "收回共享 #1" in out and "原条不动" in out
    assert main(["share", "--library", "prod", "--undo", "1"]) == 1
    assert "早就收回了" in capsys.readouterr().err
    assert main(["share", "--library", "prod", "--list"]) == 0
    assert "#1 收回了" in capsys.readouterr().out
    assert DESK_TEXT  # 卡上的话还在共享清单里（列得出来），小包已经撤回


def test_graph_follows_the_undo(world: World) -> None:
    from test_graph import assert_matches_ledger, connect_graph, run_sync

    graph = connect_graph(world)
    report = share(world, fact_of(world, "工作单位", "business"))
    run_sync(world, graph)
    assert report.item_id in {item["id"] for item in graph.iter_items("fact")}
    sharing.undo_share(world.settings, "prod", 1)
    run_sync(world, graph)
    assert report.item_id not in {item["id"] for item in graph.iter_items("fact")}
    assert_matches_ledger(world, graph)
