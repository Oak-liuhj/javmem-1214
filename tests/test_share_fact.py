"""点名共享第 2 步（H3.4）：javmem share 共享一条事实。

- 卡上那一份：共享出去的那句话、带出去的名字、谁看得到、指纹（拟两遍一样）；
- 写进去：小包进原文层、说法照点头的那一份写、原条一个字不动、共享清单记一笔、留痕、向量；
- 谁看得到：只看通用区的身份查得到新的那条、查不到原条和原句；只看业务区的（像群里的身份）、只看自己区的（像同事入口）
  看不到新的那条；没带出去的叫法按名字查不到；
- 不让共享的几种、敏感标记要多确认一次、private 一律不能、指纹对不上不写、改写的话里要有值；
- 中途断了，--resume 接着做完；合并工具碰上共享出去的那条，先叫收回。

名字、句子、数都是编的。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import World
from share_world import (
    BOOKS_TEXT,
    DESK_TEXT,
    SHARE_PACKET_ID,
    build,
    fact_of,
)

from javmem.application.governance import share as sharing
from javmem.application.query.raw_search import raw_search
from javmem.application.query.tools import entity_card, memory_search
from javmem.infrastructure.models.embedding import FakeEmbeddings
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return build(tmp_path, monkeypatch)


def draft(world: World, fact_id: str, **options: object) -> sharing.Draft:
    conn = open_ledger(world.settings.library("prod"))
    try:
        return sharing.make_draft(conn, world.settings, "prod", fact_id, **options)  # type: ignore[arg-type]
    finally:
        conn.close()


def share(world: World, fact_id: str, **options: object) -> sharing.ShareReport:
    """拟一遍、拿卡上的指纹写进去（主人点了头）。"""
    picked = draft(world, fact_id, **options)
    return sharing.share_fact(world.settings, "prod", fact_id, confirm=picked.fingerprint, embedder=FakeEmbeddings(),
                              **options)  # type: ignore[arg-type]


def snapshot(world: World, fact_id: str) -> tuple[object, ...]:
    """原条的样子：这一行、证据、涉及的实体、说法。共享前后要一字不差。"""
    row = world.rows("SELECT * FROM facts WHERE fact_id = ?", fact_id)[0]
    evidence = [tuple(one) for one in world.rows("SELECT packet_id, sentence_id, quote FROM evidence WHERE fact_id = ? ORDER BY 2", fact_id)]
    entities = [tuple(one) for one in world.rows("SELECT entity_id, role FROM fact_entities WHERE fact_id = ? ORDER BY 1, 2", fact_id)]
    claims = [tuple(one) for one in world.rows("SELECT claim_id, content FROM fact_claims WHERE fact_id = ? ORDER BY 1", fact_id)]
    return (tuple(row), evidence, entities, claims)


def ask(world: World, caller: str, tool: object, arguments: dict[str, object]) -> dict[str, object]:
    return tool(arguments, settings=world.as_caller(caller).settings)  # type: ignore[operator]


def ids(answer: dict[str, object]) -> list[str]:
    return [str(item["id"]) for item in answer.get("items", [])]  # type: ignore[union-attr]


# ---------- 卡上那一份 ----------


def test_draft_shows_what_will_go_out(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    picked = draft(world, fact_id)
    assert picked.text == DESK_TEXT and not picked.rewritten
    assert (picked.attribute, picked.value, picked.occurred_at, picked.time_precision) == ("工作单位", "示例物流", "2026-12", "month")
    assert [(use.name, use.role) for use in picked.names] == [("周建华", "subject"), ("示例物流", "object")]
    assert picked.unnamed == ()
    assert picked.seen == ("books-bot", "desk-bot", "general-bot")
    assert picked.wide == ("owner-console",)
    assert picked.unseen == ("colleague", "group-bot")
    assert picked.origin_partitions == ("business",) and picked.origin_sensitive == ()
    assert len(picked.fingerprint) == sharing.FINGERPRINT_CHARS
    assert draft(world, fact_id).fingerprint == picked.fingerprint  # 账本没变，指纹不变
    lines = sharing.card_lines(picked)
    assert any(DESK_TEXT in line and "照原条" in line for line in lines)
    assert any("谁看得到" in line and "general-bot" in line for line in lines)
    assert any("看不到" in line and "group-bot" in line and "colleague" in line for line in lines)
    assert lines[-1].endswith(picked.fingerprint)
    # 只拟不写：账本里没有共享，收件目录里没有小包
    assert world.rows("SELECT * FROM shares") == []
    assert world.files("inbox/owner-share") == []


def test_draft_with_another_name_and_unnamed_people(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    subject = str(world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", fact_id)[0][0])
    picked = draft(world, fact_id, text="老周十二月起去示例物流上班了")
    assert picked.rewritten
    assert [use.name for use in picked.names] == ["老周", "示例物流"]
    picked = draft(world, fact_id, text="他十二月起在示例物流上班")
    assert [use.name for use in picked.names] == ["示例物流"]
    assert picked.unnamed == ((subject, "周建华"),)
    assert any("没写 周建华" in line for line in sharing.card_lines(picked))
    picked = draft(world, fact_id, text="周建华（老周）十二月起在示例物流上班", names={subject: ["老周"]})
    assert [use.name for use in picked.names] == ["老周", "示例物流"]  # 指定了的只带指定的
    with pytest.raises(sharing.ShareError, match="不在共享出去的那句话里"):
        draft(world, fact_id, text="他十二月起在示例物流上班", names={subject: ["老周"]})
    with pytest.raises(sharing.ShareError, match="不是这条事实牵涉的实体"):
        draft(world, fact_id, names={"E0000000000000000": ["老周"]})


# ---------- 写进去 ----------


def test_share_writes_a_new_fact_in_general_and_leaves_the_original(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    before = snapshot(world, fact_id)
    report = share(world, fact_id)
    assert (report.share_id, report.packet_id) == (1, SHARE_PACKET_ID)
    assert report.item_id is not None and report.item_id != fact_id
    assert report.vectors >= 1
    assert snapshot(world, fact_id) == before  # 原条一个字不动

    (row,) = world.rows("SELECT * FROM shares")
    assert (row["state"], row["origin_id"], row["item_id"], row["packet_id"]) == ("active", fact_id, report.item_id, SHARE_PACKET_ID)
    assert json.loads(row["origin_partitions"]) == ["business"]
    assert row["content"] == DESK_TEXT and not row["rewritten"]
    assert all(len(one) == 5 for one in json.loads(row["origin_prints"]))
    assert "老周十二月" not in row["origin_prints"] and "老周十二月" not in row["origin_shape"]  # 原句不抄

    packet = world.packet_row(SHARE_PACKET_ID)
    assert packet is not None and (packet["extraction"], packet["state"], packet["partitions"]) == ("skipped", "current", '["general"]')
    new = world.rows("SELECT * FROM facts WHERE fact_id = ?", report.item_id)[0]
    assert (new["content"], new["attribute"], new["value"], new["status"]) == (DESK_TEXT, "工作单位", "示例物流", "verified")
    assert json.loads(new["scope_partitions"]) == ["general"] and json.loads(new["scope_sensitive"]) == []
    assert json.loads(new["sources"]) == ["owner-share"] and new["owner_said"] == 1 and new["secondhand"] == 0
    assert new["subject_entity_id"] == world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", fact_id)[0][0]
    (evidence,) = world.rows("SELECT * FROM evidence WHERE fact_id = ?", report.item_id)
    assert (evidence["packet_id"], evidence["quote"], evidence["source"]) == (SHARE_PACKET_ID, DESK_TEXT, "owner-share")
    (claim,) = world.rows("SELECT * FROM fact_claims WHERE fact_id = ?", report.item_id)
    assert (claim["window_id"], claim["extracted_by"], claim["speaker_role"]) == ("share:1", "owner-share", "owner")
    assert world.rows("SELECT 1 FROM fact_vectors WHERE fact_id = ?", report.item_id)
    (audit,) = world.rows("SELECT * FROM audit_log WHERE check_kind = 'share'")
    assert (audit["item_id"], audit["tier"], audit["trusted"]) == (report.item_id, "owner", "owner")
    # 带出去的名字记成别名，出处是小包那一句
    names = {row["alias"] for row in world.rows(
        "SELECT a.alias FROM aliases AS a JOIN evidence AS v ON v.alias_id = a.alias_id WHERE v.packet_id = ?", SHARE_PACKET_ID)}
    assert names == {"周建华", "示例物流"}


def test_who_sees_the_shared_fact(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    report = share(world, fact_id)
    new = str(report.item_id)

    # 只看通用区的：查得到新的那条，名字照带出去的写，出处是主人共享那一句；查不到原条、原句
    answer = ask(world, "general-bot", memory_search, {"query": "示例物流"})
    assert ids(answer) == [new]
    item = answer["items"][0]  # type: ignore[index]
    assert item["content"] == DESK_TEXT
    assert item["scope"] == {"partitions": ["general"], "sensitive": []}
    assert item["fact"]["subject"]["name"] == "周建华"
    assert [(one["source"], one["speaker_role"], one["quote"]) for one in item["evidence"]] == [("owner-share", "owner", DESK_TEXT)]
    assert fact_id not in json.dumps(answer, ensure_ascii=False)
    raw = ask(world, "general-bot", raw_search, {"query": "示例物流"})
    assert [one["evidence"][0]["packet_id"] for one in raw["items"]] == [SHARE_PACKET_ID]  # type: ignore[index]
    assert ask(world, "general-bot", raw_search, {"query": "老周"})["result"] == "none"

    # 没带出去的叫法（老周只在业务区那一句里）按名字查不到；带出去的查得到
    assert ask(world, "general-bot", entity_card, {"entity": "老周"})["result"] == "none"
    card = ask(world, "general-bot", entity_card, {"entity": "周建华"})
    assert card["result"] == "hit"
    assert [one["id"] for one in card["recent"]] == [new]  # type: ignore[index]
    assert "老周" not in json.dumps(card, ensure_ascii=False)

    # 两个区都看得到的：两条都在（内容一样、范围不同，query-api 3.2）
    assert sorted(ids(ask(world, "desk-bot", memory_search, {"query": "示例物流"}))) == sorted([new, fact_id])
    # 不看通用区的（像群里的身份）：只有原条；只看自己区的（像同事入口）：都没有
    assert ids(ask(world, "group-bot", memory_search, {"query": "示例物流"})) == [fact_id]
    assert ask(world, "colleague", memory_search, {"query": "示例物流"})["result"] == "none"
    assert ask(world, "colleague", raw_search, {"query": "示例物流"})["result"] == "none"


def test_cli_preview_then_yes(world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sharing, "default_embedder", lambda: FakeEmbeddings())
    fact_id = fact_of(world, "工作单位", "business")
    monkeypatch.setattr("javmem.interfaces.commands.cli.Settings.from_env", classmethod(lambda cls, env=None: world.settings))
    assert main(["share", "--library", "prod", "--fact", fact_id]) == 0
    out = capsys.readouterr().out
    picked = draft(world, fact_id)
    assert f"--yes --confirm {picked.fingerprint}" in out and DESK_TEXT in out
    assert world.rows("SELECT * FROM shares") == []
    assert main(["share", "--library", "prod", "--fact", fact_id, "--yes", "--confirm", "000000000000"]) == 1
    assert "指纹对不上" in capsys.readouterr().err
    assert world.rows("SELECT * FROM shares") == [] and world.files("inbox/owner-share") == []
    assert main(["share", "--library", "prod", "--fact", fact_id, "--yes", "--confirm", picked.fingerprint]) == 0
    assert "共享 #1" in capsys.readouterr().out
    assert main(["share", "--library", "prod", "--list"]) == 0
    listed = capsys.readouterr().out
    assert "#1 共享着" in listed and DESK_TEXT in listed
    assert main(["share", "--library", "prod", "--fact", fact_id]) == 1  # 同一条已经共享着
    assert "已经共享着" in capsys.readouterr().err


# ---------- 不让共享的、要多确认的 ----------


def test_sensitive_needs_a_second_yes_and_private_never(world: World) -> None:
    payroll = fact_of(world, "工资", "finance")
    with pytest.raises(sharing.ShareError, match="敏感标记"):
        draft(world, payroll)
    picked = draft(world, payroll, allow_sensitive=True)
    assert picked.origin_sensitive == ("payroll",) and picked.sensitive_ok
    assert any(line.startswith("  注意：原条带着敏感标记 payroll") for line in sharing.card_lines(picked))
    report = share(world, payroll, allow_sensitive=True)
    new = world.rows("SELECT scope_sensitive FROM facts WHERE fact_id = ?", report.item_id)[0]
    assert json.loads(new[0]) == []  # 共享出去的不带标记
    assert ids(ask(world, "general-bot", memory_search, {"query": "工资"})) == [report.item_id]

    desk = fact_of(world, "工作单位", "business")
    world.execute("UPDATE facts SET scope_sensitive = '[\"private\"]' WHERE fact_id = ?", desk)
    with pytest.raises(sharing.ShareError, match="private"):
        draft(world, desk, allow_sensitive=True)


@pytest.mark.parametrize(
    ("sql", "said"),
    [
        ("UPDATE facts SET status = 'pending', pending_reason = 'other' WHERE fact_id = ?", "待确认"),
        ("UPDATE facts SET superseded_by = 'F0000000000000000' WHERE fact_id = ?", "替代"),
        ("UPDATE facts SET withdrawn_at = '2026-12-01T00:00:00+08:00' WHERE fact_id = ?", "藏着"),
        ("UPDATE facts SET scope_partitions = '[\"business\", \"general\"]' WHERE fact_id = ?", "本来就在通用区"),
    ],
)
def test_refuses_what_cannot_be_shared(world: World, sql: str, said: str) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    world.execute("PRAGMA foreign_keys = OFF")
    conn = open_ledger(world.settings.library("prod"))
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(sql, (fact_id,))
    finally:
        conn.close()
    with pytest.raises(sharing.ShareError, match=said):
        draft(world, fact_id)


def test_unknown_fact(world: World) -> None:
    with pytest.raises(sharing.ShareError, match="库里没有"):
        draft(world, "F0000000000000000")


def test_text_checks(world: World) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    with pytest.raises(sharing.ShareError, match="没有这条的值"):
        draft(world, fact_id, text="周建华十二月起换了地方上班")
    picked = draft(world, fact_id, text="周建华十二月起换了一家物流公司上班", value="一家物流公司")
    assert picked.value == "一家物流公司"
    with pytest.raises(sharing.ShareError, match="一行"):
        draft(world, fact_id, text="周建华十二月起\n在示例物流上班")
    with pytest.raises(sharing.ShareError, match="太长"):
        draft(world, fact_id, text="示例物流" * 200)
    for marked in ("[转发 自 小李] 周建华十二月起在示例物流上班", "[外部:网页] 周建华十二月起在示例物流上班"):
        picked = draft(world, fact_id, text=marked)
        with pytest.raises(sharing.ShareError, match="原话的样子"):
            sharing.share_fact(world.settings, "prod", fact_id, confirm=picked.fingerprint, text=marked)
    secret = "周建华十二月起在示例物流上班，密码是 Abc12345xyz"
    picked = draft(world, fact_id, text=secret)
    with pytest.raises(sharing.ShareError, match="要打码"):
        sharing.share_fact(world.settings, "prod", fact_id, confirm=picked.fingerprint, text=secret)
    assert world.rows("SELECT * FROM shares") == [] and world.files("inbox/owner-share") == []


def test_no_share_source_is_a_config_error(world: World, tmp_path: Path) -> None:
    from share_world import SOURCES

    from javmem.domain.intake.sources import load_registry
    from javmem.shared.runtime.config import ConfigError

    plain = tmp_path / "plain.yaml"
    plain.write_text(SOURCES.split("  owner-share:")[0], encoding="utf-8")
    with pytest.raises(ConfigError, match="没有点名共享用的来源"):
        sharing.share_source(load_registry(plain), "prod")


# ---------- 中途断了、合并工具 ----------


def test_resume_after_a_crash_between_steps(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    fact_id = fact_of(world, "工作单位", "business")
    picked = draft(world, fact_id)

    def crash(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(sharing, "ingest_one", crash)
    with pytest.raises(KeyboardInterrupt):
        sharing.share_fact(world.settings, "prod", fact_id, confirm=picked.fingerprint)
    (row,) = world.rows("SELECT state, item_id FROM shares")
    assert (row["state"], row["item_id"]) == ("pending", None)
    assert world.files("inbox/owner-share") == [f"{SHARE_PACKET_ID}.md"]  # 投了，还没收
    with pytest.raises(sharing.ShareError, match="已经共享着"):
        draft(world, fact_id)  # 没做完的也算共享着：不会重复共享
    monkeypatch.undo()
    assert sharing.resume(world.settings, "prod") == [1]
    (row,) = world.rows("SELECT state, item_id FROM shares")
    assert row["state"] == "active" and row["item_id"]
    assert ids(ask(world, "general-bot", memory_search, {"query": "示例物流"})) == [row["item_id"]]
    assert sharing.resume(world.settings, "prod") == []


def test_merging_tool_asks_to_undo_the_share_first(world: World) -> None:
    """合并、拆开要重写牵涉这个人的窗口；共享写的说法不是从结果库来的，重写不了：先叫收回共享。"""
    from javmem.application.governance.merging import MergeError, _plan

    fact_id = fact_of(world, "工作单位", "business")
    report = share(world, fact_id)
    subject = str(world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", report.item_id)[0][0])
    record = {"id": "M1", "kind": "merge", "standard": "周建华", "names": ["周建华"], "type": "人",
              "old_ids": [subject], "new_id": subject}
    conn = open_ledger(world.settings.library("prod"))
    try:
        with pytest.raises(MergeError, match="共享 #1"):
            _plan(conn, [record], [record])
        other = {**record, "standard": "示例贸易", "names": ["示例贸易"], "type": "公司或机构", "old_ids": [], "new_id": "E1"}
        assert _plan(conn, [other], [other]).windows == set()  # 不牵涉共享的照常
    finally:
        conn.close()


def test_shared_fact_goes_into_the_graph_with_the_general_scope(world: World) -> None:
    """接了主图的账本：共享写的事实、带出去的名字照现成的投影进图，范围是通用区；图和账本一条条对得上。"""
    from test_graph import assert_matches_ledger, connect_graph, run_sync

    graph = connect_graph(world)
    run_sync(world, graph)
    report = share(world, fact_of(world, "工作单位", "business"))
    assert world.rows("SELECT count(*) FROM graph_dirty")[0][0] > 0  # 写共享时记下欠着的
    run_sync(world, graph)
    facts = {item["id"]: item["props"] for item in graph.iter_items("fact")}
    assert facts[report.item_id]["content"] == DESK_TEXT
    general = {item["id"] for item in graph.iter_items("scope") if item["props"].get("partitions") == ["general"]}
    assert facts[report.item_id]["scope_id"] in general
    assert_matches_ledger(world, graph)


def test_share_text_is_not_extracted_by_the_model(world: World) -> None:
    """共享以后跑一遍抽取：小包不在排队的包里，模型一次都不调。"""
    from javmem.application.extraction.batch import load_queued

    share(world, fact_of(world, "工作单位", "business"))
    assert [packet.packet_id for packet in load_queued(world.settings, "prod").packets] == []
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert world.rows("SELECT count(*) FROM fact_claims WHERE window_id LIKE 'share:%'")[0][0] == 1


def test_share_and_write_again_keeps_the_share(world: World) -> None:
    """共享以后再写一遍账（重写窗口）：共享的说法不在任何窗口里，不被清掉。"""
    from share_world import extract
    from test_write import write

    report = share(world, fact_of(world, "工作单位", "business"))
    world.execute("UPDATE packets SET extraction = 'queued' WHERE source = 'desk-bot'")
    write(world, extract).close()
    assert world.rows("SELECT 1 FROM facts WHERE fact_id = ?", report.item_id)
    assert world.rows("SELECT state FROM shares")[0][0] == "active"
    assert BOOKS_TEXT  # 财务那一条没动


@pytest.mark.parametrize("how", ["undo", "by-fact"])
def test_taking_a_share_back_does_not_withdraw_the_words(world: World, how: str) -> None:
    """收回共享用的是整包撤回小包；按事实撤回共享出去的那条，也是收回。原来那条还好好的：小包里的话不算撤回过，Bot 在原来的区里照那句说，不挡
    （D343）；一字不改地再共享一回，照样出去。"""
    from datetime import datetime

    from helpers import SHANGHAI, build_packet

    from javmem.application.governance.withdraw import export_records, withdraw
    from javmem.domain.intake.said import digest, said

    origin = fact_of(world, "工作单位", "business")
    report = share(world, origin)
    if how == "undo":
        sharing.undo_share(world.settings, "prod", 1)
    else:
        withdraw(world.settings, "prod", facts=[report.item_id])
    world = world.at(datetime(2026, 12, 12, 23, 40, tzinfo=SHANGHAI))
    world.drop("inbox/desk-bot", build_packet(
        stamp="2026-12-12_2330", created_at="2026-12-12T23:30:00+08:00", covers_from="2026-12-12T00:00:00+08:00",
        covers_to="2026-12-12T23:30:00+08:00", body=f"## 原话 · 10:00\n- [10:00] desk-bot：{DESK_TEXT}。\n"))
    world.intake()
    assert [row[0] for row in world.rows("SELECT withdrawn_at FROM raw_sentences WHERE packet_id = '2026-12-12_2330_desk-bot'")] == [None]
    assert world.rows("SELECT 1 FROM facts WHERE fact_id = ? AND withdrawn_at IS NULL", origin)
    assert not [one for one in export_records(world.settings, "prod")["texts"] if digest(said(DESK_TEXT).key) in one["key_hash"]]
    again = share(world, origin)
    assert again.item_id == report.item_id
    assert world.rows("SELECT 1 FROM facts WHERE fact_id = ? AND withdrawn_at IS NULL AND status != 'pending'", again.item_id)
