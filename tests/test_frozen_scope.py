"""冻结的事实，可见范围只收不放（D340），和跟着它走的几样：证据都没有了的、并到那个范围里已有的一条上的、主人定过的冲突、没写年份的日子、
编号被占着的。审阅第 1 到 7 条的反例都在这里。范围怎么变的全走、随机的长串在 tests/invariants/test_inv_scope_not_wider.py。

谁该看得到照人算，不照源码的算法算，见 scope_world.followed。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from scope_world import (
    DOOR,
    GOODS,
    MAIL,
    NARROW,
    NOTHING,
    PAY,
    PEOPLE,
    PRICE,
    RESEARCH,
    RESEARCH_PAY,
    WIDE,
    WIDE_PAY,
    ZHOU,
    chat,
    claims_of,
    extract,
    facts,
    followed,
    found,
    mail,
    new_world,
    save,
    scope_of,
    seen_by,
    take,
)
from spotter import SpotModel, extract_into_store
from test_merging import proposal_of
from test_precheck import judged
from test_write import l3_fact, write

from javmem.application.extraction.write import LedgerWriter
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.merging import MergeReport, _repoint_claimless
from javmem.application.governance.review import decide, freeze, open_items
from javmem.application.governance.share import ShareError, _origin
from javmem.application.governance.withdraw import export_records, purge, withdraw
from javmem.application.graph.sync import expected_lines
from javmem.domain.extraction.merge import fact_id_of, group_key, merge_key
from javmem.domain.extraction.normalize import Scope
from javmem.domain.language import segment
from javmem.infrastructure.storage.ledger import open_ledger, transaction
from javmem.interfaces.commands.cli import main

FIRST, SECOND, THIRD = "2031-03-07", "2031-03-08", "2031-03-09"
OLD, NEW, OTHER = "老周在示例物流上班。", "老周改去示例快递上班了。", "老周又去了示例航运。"
KEPT, REFUSED = "周建华在示例物流上班", "周建华在示例快递上班"


@pytest.fixture(scope="module", autouse=True)
def one_dictionary() -> Iterator[None]:
    """查询的分词共用一份底词典（和 tests/invariants 一样）：不然换一个身份就各建一份，各要大半秒。"""
    segment.share_base(True)
    yield
    segment.share_base(False)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return new_world(tmp_path / "one", monkeypatch)


def freeze_where(world: World, where: str) -> str:
    (row,) = facts(world, where)
    assert freeze(world.settings, "prod", [str(row["fact_id"])]) == [row["fact_id"]]
    return str(row["fact_id"])


def answer(world: World, kind: str, choice: str) -> None:
    """没处理的待确认里，这一种正好一条，定了它。"""
    conn = open_ledger(world.settings.library("prod"))
    (item,) = [one for one in open_items(conn, world.settings) if one.kind == kind]
    conn.close()
    decide(world.settings, "prod", item.review_id, choice)


def take_back(world: World, content: str) -> None:
    """单条撤回这条事实的那几句原话。"""
    withdraw(world.settings, "prod", sentences=[row[0] for row in world.rows(
        "SELECT e.sentence_id FROM evidence AS e JOIN facts AS f USING (fact_id) WHERE f.content = ?", content)])


def rebuilt(world: World, root: Path, monkeypatch: pytest.MonkeyPatch, *packets: str) -> World:
    """照这几版原包另写一本（撤回记录先搬过去），再把决定导回去。"""
    data, records = json.loads(json.dumps(export_decisions(world.settings, "prod"))), export_records(world.settings, "prod")
    again = new_world(root, monkeypatch)
    withdraw(again.settings, "prod", records=records)
    for one in packets:
        take(again, one)
    write(again, extract).close()
    import_decisions(again.settings, "prod", data)
    return again


def status_of(world: World) -> dict[str, tuple[object, ...]]:
    """工作单位那一组：内容 → (分区和标记, 冻没冻, 状态, 被谁替代（内容；自己就是 self）)。"""
    rows = facts(world, "attribute = '工作单位'")
    names = {row["fact_id"]: row["content"] for row in rows}
    return {str(row["content"]): (scope_of(row), bool(row["frozen"]), row["status"],
                                  "self" if row["superseded_by"] == row["fact_id"] else names.get(row["superseded_by"])) for row in rows}


# ---------- 只收不放 ----------


def test_dropping_the_sentence_and_widening_shows_it_to_nobody_new(world: World) -> None:
    """审阅第 1 条：第一版带工资标记；第二版把那句删了，标记去掉、两个区都能看。冻结的那条不跟着放宽；换个区也一样。"""
    for day, line, first, second in ((FIRST, GOODS, PAY, WIDE), (SECOND, DOOR, RESEARCH, NARROW)):
        save(world, chat(day, 1, first, line))
        freeze_where(world, f"content = '{line}'")
        before = seen_by(world, line, line)
        assert before == followed(first)
        save(world, chat(day, 2, second, NOTHING))
        assert seen_by(world, line, line) == followed(first, second) <= before


def test_taking_back_the_tagged_letter_does_not_widen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """审阅第 1 条的撤回那一半：两封信一起撑着一条，第一封加了工资标记，收住了；第一封整个撤回，证据只剩没有标记的那一封，也不放宽。
    整本重建也一样。两封标记不一样的，合起来算：只有一封带工资标记，不能看工资的一样看不到。"""
    world = new_world(tmp_path / "one", monkeypatch)
    letter, reply = (mail(stamp, 1, WIDE, line, reply=last) for stamp, line, last in (
        (f"{FIRST}_1800", f"{PRICE}.", False), (f"{SECOND}_1800", f"{PRICE}, as agreed.", True)))
    save(world, letter, reply)
    freeze_where(world, "1 = 1")
    assert len(world.rows("SELECT 1 FROM evidence")) == 2, "两封信没有一起撑着一条，什么都没证"
    take(world, mail(f"{FIRST}_1800", 2, PAY, f"{PRICE}.", reply=False))
    assert seen_by(world, PRICE, PRICE) == followed(WIDE, PAY) != followed(WIDE)
    withdraw(world.settings, "prod", packets=[f"{FIRST}_1800_mail-all"])
    write(world, extract).close()
    assert seen_by(world, PRICE, PRICE) == followed(WIDE, PAY)
    assert seen_by(rebuilt(world, tmp_path / "two", monkeypatch, reply), PRICE, PRICE) == followed(WIDE, PAY)


# ---------- 证据都没有了的 ----------


@pytest.mark.parametrize("order", ["先放回来", "藏着的时候收", "藏着的时候收，以前的代码"])
def test_a_fact_put_back_without_evidence_still_narrows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: str) -> None:
    """审阅第 2 条：那一句单条撤回了，冻结的藏起来，主人又放回来（没有证据，主人担保）。包后来加工资标记，或者藏着的时候已经加了（以前的
    代码写的账没跟着收，放回来的时候补上）：照样收。重建时带了补包、包又高了一版，也跟着。"""
    world = new_world(tmp_path / "one", monkeypatch)
    first, second = chat(FIRST, 1, WIDE, GOODS, DOOR), chat(FIRST, 2, WIDE_PAY, GOODS, DOOR)
    save(world, first)
    freeze_where(world, f"content = '{GOODS}'")
    take_back(world, GOODS)
    assert seen_by(world, GOODS, GOODS) == set()
    if order == "先放回来":
        answer(world, "evidence_withdrawn", "frozen")
        assert seen_by(world, GOODS, GOODS) == followed(WIDE)
        save(world, second)
    else:
        with monkeypatch.context() as patched:
            if "以前的代码" in order:
                patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
            save(world, second)
        answer(world, "evidence_withdrawn", "frozen")
    assert seen_by(world, GOODS, GOODS) == followed(WIDE, WIDE_PAY)
    again = rebuilt(world, tmp_path / "two", monkeypatch, first, second, chat(FIRST, 3, RESEARCH_PAY, NOTHING))
    assert seen_by(again, GOODS, GOODS) == followed(WIDE, WIDE_PAY, RESEARCH_PAY) != followed(WIDE, WIDE_PAY)


def test_an_old_revision_missing_from_the_rebuild_still_narrows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """审阅第 2 条的重建那一半：冻结的指着第一版，账是以前的代码写的（还是宽的），重建时第一版没进新账本，证据落不下。照样照现行的那一版
    收，以后包再收也跟着，再重建一回也不忘；照常看得到的，不来问主人。"""
    world = new_world(tmp_path / "one", monkeypatch)
    save(world, chat(FIRST, 1, WIDE, GOODS))
    freeze_where(world, "1 = 1")
    second = chat(FIRST, 2, WIDE_PAY, NOTHING)
    with monkeypatch.context() as patched:
        patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        take(world, second)
    assert seen_by(world, GOODS, GOODS) == followed(WIDE), "以前的代码就不漏，什么都没证"
    for name in ("two", "three"):
        world = rebuilt(world, tmp_path / name, monkeypatch, second)
        assert not world.rows("SELECT 1 FROM evidence WHERE fact_id IS NOT NULL")
        assert seen_by(world, GOODS, GOODS) == followed(WIDE, WIDE_PAY)
        assert not world.rows("SELECT 1 FROM review_queue WHERE decided_at IS NULL")
    take(world, chat(FIRST, 3, RESEARCH, NOTHING))
    assert seen_by(world, GOODS, GOODS) == followed(WIDE, WIDE_PAY, RESEARCH) != followed(WIDE, WIDE_PAY)


@pytest.mark.parametrize("old_code", [False, True])
def test_a_narrower_revision_in_between_counts_after_a_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_code: bool) -> None:
    """二审第 3 条：第二版带工资标记，第三版又去掉、那句话也没了。以前的代码写的账没收过，重建只导回一次：中间那一版也要算上，和一版一版收的一样。
    第一版以前更窄的（冻结以前的）不算。"""
    world = new_world(tmp_path / "one", monkeypatch)
    packets = [chat(FIRST, number, scope, line) for number, (scope, line) in enumerate(
        ((RESEARCH_PAY, GOODS), (WIDE, GOODS), (PAY, NOTHING), (WIDE, NOTHING)), 1)]
    save(world, packets[0])
    save(world, packets[1])
    freeze_where(world, "1 = 1")
    with monkeypatch.context() as patched:
        if old_code:
            patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        for one in packets[2:]:
            save(world, one)
    assert seen_by(world, GOODS, GOODS) == (followed(WIDE) if old_code else followed(WIDE, PAY))
    again = rebuilt(world, tmp_path / "two", monkeypatch, *packets)
    assert seen_by(again, GOODS, GOODS) == followed(WIDE, PAY) != followed(WIDE)


SECRET = (("business",), ("payroll", "private"))


@pytest.mark.parametrize(("wide", "narrow", "last"), [(WIDE, NARROW, NARROW), (WIDE, NARROW, PAY), (NARROW, PAY, PAY), (NARROW, PAY, SECRET)],
                         ids=["少一个区", "少一个区，窄的也收窄了", "多一个标记", "多一个标记，窄的也收窄了"])
def test_two_frozen_shells_meet_in_the_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wide, narrow, last) -> None:  # type: ignore[no-untyped-def]
    """以前的代码写的账：两包各冻了同一件事，一条宽、一条窄，那句话后来都没了，宽的那一包也收成了窄的。重建以后一条是一条的范围，范围一样的并成
    一条、两包的证据都在，跟编号排的先后没关系。以前照编号一条一条补，宽的先补、收窄，占了窄的那条的编号，再补窄的就
    撞号，整本导不进去。"""
    orders = set()
    for number, line in enumerate((GOODS, DOOR, OLD)):
        world = new_world(tmp_path / f"one{number}", monkeypatch)
        packets = [chat(FIRST, 1, wide, line), chat(SECOND, 1, narrow, line), chat(FIRST, 2, narrow, NOTHING), chat(SECOND, 2, last, NOTHING)]
        save(world, *packets[:2])
        freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world)])
        with monkeypatch.context() as patched:
            patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
            save(world, *packets[2:])
        ids = {scope_of(row): str(row["fact_id"]) for row in facts(world)}
        orders.add(ids[wide] < ids[narrow])
        again = rebuilt(world, tmp_path / f"two{number}", monkeypatch, *packets)
        sources = {scope_of(row): {one[0][:10] for one in again.rows("SELECT packet_id FROM evidence WHERE fact_id = ?", row["fact_id"])}
                   for row in facts(again, "frozen = 1")}
        assert sources == ({narrow: {FIRST, SECOND}} if last == narrow else {narrow: {FIRST}, last: {SECOND}}), line
        assert len(facts(again)) == len(sources)
    assert True in orders, "没有一句是宽的编号在前的：以前会撞号的那种没走到"


@pytest.mark.parametrize("when", ["导出以后才撤回", "导出时就藏着、正问着他"])
def test_a_hidden_shell_meets_one_that_is_seen_in_the_rebuild(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str) -> None:
    """同上，窄的那一包撤回了：补回来先藏着；宽的收窄以后和它成了一条，看得到，不来问他。不然他照着问话点了删掉，看得到的就没了。"""
    world = new_world(tmp_path / "one", monkeypatch)
    packets = [chat(FIRST, 1, WIDE, GOODS), chat(SECOND, 1, NARROW, GOODS), chat(FIRST, 2, NARROW, NOTHING)]
    save(world, *packets[:2])
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world)])
    with monkeypatch.context() as patched:
        patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        save(world, packets[2])
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    withdraw(world.settings, "prod", packets=[f"{SECOND}_2330_all-bot"])
    if when.startswith("导出时"):
        data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
        assert len(claims_of(world, "other")) == 1
    again = new_world(tmp_path / "two", monkeypatch)
    withdraw(again.settings, "prod", records=export_records(world.settings, "prod"))
    take(again, packets[0])
    save(again, packets[2])
    import_decisions(again.settings, "prod", data)
    assert seen_by(again, GOODS, GOODS) == followed(WIDE, NARROW) and not claims_of(again, "other")
    assert [one["decision"] for one in claims_of(again, "other", decided=True)] == (["resupported"] if when.startswith("导出时") else [])


@pytest.mark.parametrize("said_elsewhere", [False, True])
def test_taken_back_after_the_export_and_narrowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, said_elsewhere: bool) -> None:
    """冻结标记导出以后，包收窄了、那一句又撤回了，再照原包重建：藏起来的是收窄以后的那一条，问主人的一条也指着它，放回来还是窄的。收窄
    以后那个范围里另有一包说着同一句的，和它成了一条：看得到，不用问。"""
    world = new_world(tmp_path / "one", monkeypatch)
    packets = [chat(FIRST, 1, WIDE, GOODS, DOOR), *([chat(SECOND, 1, NARROW, GOODS)] if said_elsewhere else [])]
    save(world, *packets)
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world, f"content = '{GOODS}'") if scope_of(row) == WIDE])
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    packets.append(chat(FIRST, 2, NARROW, GOODS, DOOR))
    save(world, packets[-1])
    withdraw(world.settings, "prod", sentences=[row[0] for row in world.rows(
        "SELECT sentence_id FROM raw_sentences WHERE text = ? AND packet_id = ?", GOODS, f"{FIRST}_2330_all-bot")])
    records = export_records(world.settings, "prod")
    again = new_world(tmp_path / "two", monkeypatch)
    withdraw(again.settings, "prod", records=records)
    for one in packets:
        take(again, one)
    write(again, extract).close()
    import_decisions(again.settings, "prod", data)
    ((fact_id, scope, frozen, hidden),) = [(row["fact_id"], scope_of(row), row["frozen"], row["withdrawn_at"] is not None)
                                           for row in facts(again, f"content = '{GOODS}'")]
    assert (scope, frozen, hidden) == (NARROW, 1, not said_elsewhere)
    if said_elsewhere:
        assert not claims_of(again, "other")
    else:
        assert [one["fact"] for one in claims_of(again, "other")] == [fact_id]
        answer(again, "evidence_withdrawn", "frozen")
    assert seen_by(again, GOODS, GOODS) == followed(WIDE, NARROW)


# ---------- 并到那个范围里已有的一条上 ----------


def test_folding_into_a_hidden_one_brings_it_back(world: World) -> None:
    """审阅第 3 条：窄的范围里已有的那条正藏着（它那一句撤回了），宽的那条收过来：看得到，文字、证据是这一条的；问主人“证据都撤回了”的那条
    自动关掉，主人不会照着它把这一条也删了。撤回了的那一包以后再收窄，跟这一条没关系了。"""
    other = "周建华目前在示例物流上班"  # 撤回了的那一句写的，不能跟着放回来

    def two_wordings(window):  # type: ignore[no-untyped-def]
        written = extract(window)
        if window.scope.partitions == NARROW[0]:
            written["facts"][0]["text"] = other  # type: ignore[index]
        return written

    for one in (chat(FIRST, 1, WIDE, OLD), chat(SECOND, 1, NARROW, OLD, DOOR)):
        take(world, one)
        write(world, two_wordings).close()
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world, "attribute = '工作单位'")])
    take_back(world, other)
    assert {row["content"]: row["withdrawn_at"] is None for row in facts(world, "attribute = '工作单位'")} == {KEPT: True, other: False}
    take(world, chat(FIRST, 2, NARROW, NOTHING))
    ((content, evidence),) = [tuple(row) for row in world.rows(
        "SELECT f.content, e.packet_id FROM facts AS f LEFT JOIN evidence AS e USING (fact_id) WHERE f.frozen = 1")]
    assert (content, evidence) == (KEPT, f"{FIRST}_2330_all-bot")
    ((decision, by),) = [(one["decision"], one["by"]) for one in claims_of(world, "other", decided=True)]
    assert (decision, by) == ("resupported", "auto") and not claims_of(world, "other")
    take(world, chat(SECOND, 2, PAY, DOOR), chat(FIRST, 3, NARROW, NOTHING))
    assert {one.name for one in PEOPLE if current(world, one.name) == {"示例物流"}} == followed(WIDE, NARROW)


def test_folding_two_frozen_shells_keeps_both_sources(world: World) -> None:
    """审阅第 3 条：两条都只剩冻结的空壳，收到一个范围里成了一条：两包的证据都在、来源合起来、最后说的那天取晚的；其中一包撤回了，还
    看得到，不来问。"""
    save(world, chat(FIRST, 1, NARROW, GOODS), mail(f"{SECOND}_1800", 1, WIDE, GOODS, reply=False))
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world)])
    take(world, chat(FIRST, 2, NARROW, NOTHING), mail(f"{SECOND}_1800", 2, NARROW, NOTHING, reply=False))
    ((as_of, sources),) = [(row["as_of"], json.loads(str(row["sources"]))) for row in facts(world)]
    assert str(as_of).startswith(SECOND) and sources == ["all-bot", "mail-all"]
    assert sorted(row[0] for row in world.rows("SELECT packet_id FROM evidence")) == [f"{FIRST}_2330_all-bot", f"{SECOND}_1800_mail-all"]
    withdraw(world.settings, "prod", packets=[f"{FIRST}_2330_all-bot"])
    assert seen_by(world, GOODS, GOODS) == followed(WIDE, NARROW) and not claims_of(world, "other")


def test_the_question_says_where_the_frozen_words_came_from(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """二审第 2 条：冻结的那条收窄以后并到第二包正说着的那条上；第二包又撤回了，藏起来问主人。他冻的那一句在第一包里，没撤回：问他的那条写明
    是哪一句、撤回的是哪一包。以前只写着第二包，他容易当成整件事都撤回了。放回来以后照第一包接着收。重建以后问的一样。"""
    world = new_world(tmp_path / "one", monkeypatch)
    first, second = (f"{day}_2330_all-bot" for day in (FIRST, SECOND))
    packets = [chat(FIRST, 1, WIDE, GOODS), chat(SECOND, 1, NARROW, GOODS), chat(FIRST, 2, NARROW, NOTHING)]
    save(world, *packets[:2])
    freeze_where(world, "scope_partitions LIKE '%research%'")
    save(world, packets[2])
    assert [(scope_of(row), row["frozen"]) for row in facts(world)] == [(NARROW, 1)] and not claims_of(world, "other")
    withdraw(world.settings, "prod", packets=[second])
    (asked,) = claims_of(world, "other")
    assert (asked["packets"], asked["withdrawn"]) == ([first, second], [second])
    ((sentence, revision),) = [(one["sentence"], one["revision"]) for one in asked["said"]]
    assert sentence.startswith(f"{first}#") and revision == 1
    for one in (world, rebuilt(world, tmp_path / "two", monkeypatch, packets[0], packets[2])):  # 撤回了的那一包收不进来
        assert claims_of(one, "other") == [asked]
        monkeypatch.setenv("JAVMEM_DATA_DIR", str(one.data))
        capsys.readouterr()
        assert main(["review", "--library", "prod"]) == 0
        shown = capsys.readouterr().out
        assert f"证据所在的包撤回了：{second}\n" in shown and f"你冻结的那一句出自 {sentence}（第 1 版），那一包没撤回" in shown
        answer(one, "evidence_withdrawn", "frozen")
        assert seen_by(one, GOODS, GOODS) == followed(WIDE, NARROW)
        take(one, chat(FIRST, 3, PAY, NOTHING))
        assert seen_by(one, GOODS, GOODS) == followed(WIDE, NARROW, PAY)


def test_a_shell_said_again_by_another_packet_keeps_where_it_came_from(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """三审剩的那条低的（review-fix1 最后一看，_refresh_fact）：冻结的那条只剩空壳（第一包那句没了），第二包在同一个范围里又说了一遍，
    证据整个换成第二包的，第一包的出处原来不记一笔：第二包一撤回，问主人的那条只写第二包，看不出他冻的那一句出自第一包。现在照
    _fold_frozen 那样记一笔（_note_origin），问他的那条写全；第一包再说起它，冻结照旧跟着。"""
    world = new_world(tmp_path / "one", monkeypatch)
    first, second = (f"{day}_2330_all-bot" for day in (FIRST, SECOND))
    save(world, chat(FIRST, 1, NARROW, GOODS))
    freeze_where(world, "1 = 1")
    save(world, chat(FIRST, 2, NARROW, NOTHING))  # 那句话没了：冻结的空壳
    save(world, chat(SECOND, 1, NARROW, GOODS))  # 别的包在同一个范围里又说了
    assert [(scope_of(row), row["frozen"]) for row in facts(world)] == [(NARROW, 1)]
    assert [tuple(row) for row in world.rows("SELECT decision, code FROM review_queue")] == [("noted", "")]  # 记了一笔，不是问话
    withdraw(world.settings, "prod", packets=[second])
    (asked,) = claims_of(world, "other")
    assert (asked["packets"], asked["withdrawn"]) == ([first, second], [second])
    assert [(one["sentence"].split("#")[0], one["revision"]) for one in asked["said"]] == [(first, 1)]

@pytest.mark.parametrize("then", ["第一包也撤回了", "第一包又说起它", "那一版彻底删了", "解除冻结"])
def test_the_note_goes_when_it_no_longer_holds(world: World, then: str) -> None:
    """记着的“还出自第一包”，不作数了就不写：第一包也撤回了、又说着它了（证据里自己有了）、说过它的那一版彻底删了、主人解除过冻结（再冻上的是
    另一回）。"""
    first, second = (f"{day}_2330_all-bot" for day in (FIRST, SECOND))
    save(world, chat(FIRST, 1, WIDE, GOODS), chat(SECOND, 1, NARROW, GOODS))
    freeze_where(world, "scope_partitions LIKE '%research%'")
    save(world, chat(FIRST, 2, NARROW, NOTHING))
    if then == "第一包也撤回了":
        withdraw(world.settings, "prod", packets=[first])
    elif then == "第一包又说起它":
        save(world, chat(FIRST, 3, NARROW, GOODS))
        assert not world.rows("SELECT 1 FROM review_queue")
        withdraw(world.settings, "prod", packets=[first])
    elif then == "那一版彻底删了":
        purge(world.settings, "prod", first, revision=1)
    else:
        (row,) = facts(world)
        for frozen in (False, True):
            freeze(world.settings, "prod", [str(row["fact_id"])], frozen=frozen)
    withdraw(world.settings, "prod", packets=[second])
    (asked,) = claims_of(world, "other")
    assert asked["packets"] == [second] and not {"withdrawn", "said"} & set(asked)
    assert not world.rows("SELECT 1 FROM review_queue WHERE instr(claims, ?) OR decision = 'noted'", f"{first}#")


def test_the_note_is_only_about_frozen_facts_and_does_not_narrow_them(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """没冻结的，两包里一包重发，什么都不记。冻结的那条后来只剩第二包撑着过的空壳：它的文字是第二包的，第一包再收窄不跟着。"""
    save(world, chat(FIRST, 1, NARROW, DOOR), chat(SECOND, 1, NARROW, DOOR))
    save(world, chat(FIRST, 2, NARROW, NOTHING))
    assert not world.rows("SELECT 1 FROM review_queue")
    save(world, chat(FIRST, 3, WIDE, GOODS), chat(SECOND, 2, NARROW, GOODS))
    freeze_where(world, "scope_partitions LIKE '%research%'")
    save(world, chat(FIRST, 4, NARROW, NOTHING))
    assert [tuple(row) for row in world.rows("SELECT decision, code FROM review_queue")] == [("noted", "")]  # 不是问话，没有编号
    save(world, chat(SECOND, 3, NARROW, NOTHING))
    take(world, chat(FIRST, 5, PAY, NOTHING))
    again = rebuilt(world, tmp_path / "two", monkeypatch, chat(FIRST, 1, NARROW, NOTHING), chat(SECOND, 1, NARROW, NOTHING), chat(FIRST, 2, PAY, NOTHING))
    assert seen_by(world, GOODS, GOODS) == seen_by(again, GOODS, GOODS) == followed(NARROW)
    withdraw(world.settings, "prod", facts=[str(facts(world)[0]["fact_id"])])  # 点名删掉，记的那一行也跟着
    assert not world.rows("SELECT 1 FROM review_queue")


def test_the_question_is_put_right_when_the_other_packet_goes_too(world: World) -> None:
    """问主人的那条写着第一包没撤回；他还没答，第一包也撤回了：改成两包都撤回了，第一包的句子编号不留着。"""
    first, second = (f"{day}_2330_all-bot" for day in (FIRST, SECOND))
    save(world, chat(FIRST, 1, WIDE, GOODS), chat(SECOND, 1, NARROW, GOODS))
    freeze_where(world, "scope_partitions LIKE '%research%'")
    save(world, chat(FIRST, 2, NARROW, NOTHING))
    withdraw(world.settings, "prod", packets=[second])
    assert claims_of(world, "other")[0]["withdrawn"] == [second]
    withdraw(world.settings, "prod", packets=[first])
    (asked,) = claims_of(world, "other")
    assert asked["packets"] == [first, second] and not {"withdrawn", "said"} & set(asked)


def test_one_question_out_of_two_says_it_all(world: World) -> None:
    """藏着的两条收到一个范围里成了一条，头一条的问话写着还有没撤回的：合起来照样写着，撤回了的几包合在一起。"""
    first, second, third = (f"{day}_2330_all-bot" for day in (FIRST, SECOND, THIRD))
    save(world, chat(FIRST, 1, WIDE, GOODS), chat(SECOND, 1, NARROW, GOODS))
    freeze_where(world, "scope_partitions LIKE '%research%'")
    save(world, chat(FIRST, 2, NARROW, NOTHING))
    withdraw(world.settings, "prod", packets=[second])
    save(world, chat(THIRD, 1, RESEARCH, GOODS))
    freeze_where(world, "frozen = 0")
    withdraw(world.settings, "prod", sentences=[row[0] for row in world.rows(
        "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text = ?", third, GOODS)])
    assert len(claims_of(world, "other")) == 2
    take(world, chat(FIRST, 3, RESEARCH, NOTHING), chat(THIRD, 2, NARROW, NOTHING))
    (asked,) = claims_of(world, "other")
    assert (asked["packets"], asked["withdrawn"]) == ([first, second, third], [second, third])
    assert [one["revision"] for one in asked["said"]] == [1]


@pytest.mark.parametrize("old_code", [False, True])
def test_two_hidden_ones_become_one_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_code: bool) -> None:
    """两条都藏着、收到一个范围里成了一条：等主人定的只剩一条，两个包号都记着；放回来以后，哪一包再收都跟着。以前的代码写的账（没收），
    重建时成了一条的也一样。"""
    world = new_world(tmp_path / "one", monkeypatch)
    packets = [chat(FIRST, 1, WIDE, GOODS, DOOR), chat(SECOND, 1, NARROW, GOODS, DOOR), chat(FIRST, 2, NARROW, GOODS, DOOR)]
    save(world, *packets[:2])
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world, f"content = '{GOODS}'")])
    take_back(world, GOODS)
    assert len(claims_of(world, "other")) == 2
    with monkeypatch.context() as patched:
        if old_code:
            patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        take(world, packets[2])
    if old_code:
        assert len(claims_of(world, "other")) == 2
        world = rebuilt(world, tmp_path / "two", monkeypatch, *packets)
    (waiting,) = claims_of(world, "other")
    assert waiting["packets"] == [f"{FIRST}_2330_all-bot", f"{SECOND}_2330_all-bot"]
    answer(world, "evidence_withdrawn", "frozen")
    assert seen_by(world, GOODS, GOODS) == followed(WIDE, NARROW)
    take(world, chat(SECOND, 2, PAY, GOODS, DOOR))
    assert seen_by(world, GOODS, GOODS) == followed(WIDE, NARROW, PAY)


@pytest.mark.parametrize("old_code", [False, True])
def test_a_hidden_one_folds_into_one_still_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_code: bool) -> None:
    """藏着的那条收到的范围里，另一包正说着同一句：成了一条，看得到、还冻着；等主人定的那条自动关掉。以前的代码写的账（没收），重建时成了
    一条的也一样。"""
    world = new_world(tmp_path / "one", monkeypatch)
    packets = [chat(FIRST, 1, WIDE, GOODS, DOOR), chat(SECOND, 1, NARROW, GOODS), chat(FIRST, 2, NARROW, GOODS, DOOR)]
    save(world, packets[0])
    freeze_where(world, f"content = '{GOODS}'")
    take_back(world, GOODS)
    save(world, packets[1])
    with monkeypatch.context() as patched:
        if old_code:
            patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        take(world, packets[2])
    if old_code:
        assert len(claims_of(world, "other")) == 1
        world = rebuilt(world, tmp_path / "two", monkeypatch, *packets)
    assert [(scope_of(row), row["frozen"], row["withdrawn_at"]) for row in facts(world, f"content = '{GOODS}'")] == [(NARROW, 1, None)]
    assert not claims_of(world, "other") and [one["decision"] for one in claims_of(world, "other", decided=True)] == ["resupported"]


# ---------- 主人定过的冲突 ----------


def settled(world: World, choice: str, *, scope=WIDE) -> None:  # type: ignore[no-untyped-def]
    """老周先在示例物流（冻上），后来说改去示例快递；冲突进待确认，主人定了。"""
    save(world, chat(FIRST, 1, scope, OLD), chat(SECOND, 1, scope, NEW))
    freeze_where(world, f"content = '{KEPT}'")
    answer(world, "frozen_conflict", choice)


@pytest.mark.parametrize("choice", ["frozen", "both"])
def test_both_packets_narrow_and_nothing_is_asked_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str) -> None:
    """审阅第 4 条：两包一起收窄（原话都还在），后说的那条换了编号：主人定过的照旧算数，不再问。重建也一样。"""
    world = new_world(tmp_path / "one", monkeypatch)
    settled(world, choice)
    before = status_of(world)
    again = [chat(FIRST, 2, NARROW, OLD), chat(SECOND, 2, NARROW, NEW)]
    save(world, *again)
    expected = {content: (NARROW, *rest) for content, (_, *rest) in before.items()}
    assert status_of(world) == expected and not claims_of(world, "frozen_conflict")
    assert before[REFUSED][3] == (KEPT if choice == "frozen" else None)
    other = rebuilt(world, tmp_path / "two", monkeypatch, chat(FIRST, 1, WIDE, OLD), chat(SECOND, 1, WIDE, NEW), *again)
    assert status_of(other) == expected and not claims_of(other, "frozen_conflict")


def current(world: World, name: str) -> set[str]:
    """这个身份问老周在哪上班，现行的答案（照值认：人名照这个身份看得到的写）。"""
    return {str(item["fact"]["value"]) for item in found(world, name, "老周 上班 示例物流 示例快递 示例航运")  # type: ignore[index]
            if item["fact"]["attribute"] == "工作单位"}  # type: ignore[index]


def test_a_refused_claim_stays_refused_when_only_the_kept_one_narrows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """审阅第 4 条：主人定了留原来的，只有原来那一包加了工资标记：他否掉的那条，谁问都不是现行的。看不到原来那条的，两条都查不到。重建也
    一样，主图也一样；不能拿它去点名共享。"""
    world = new_world(tmp_path / "one", monkeypatch)
    settled(world, "frozen", scope=NARROW)
    packets = [chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, NEW), chat(FIRST, 2, PAY, OLD)]
    save(world, packets[-1])
    for one in (world, rebuilt(world, tmp_path / "two", monkeypatch, *packets)):
        refused_everywhere(one)
        (refused,) = facts(one, f"content = '{REFUSED}'")
        conn = open_ledger(one.settings.library("prod"))
        with pytest.raises(ShareError, match="主人否掉的"):
            _origin(conn, str(refused["fact_id"]))
        (line,) = [json.loads(line) for line in expected_lines(conn, tz=SHANGHAI) if f'"id": "{refused["fact_id"]}"' in line]
        assert not line["props"].get("replaces") and line["props"]["superseded_by"] == refused["fact_id"], "它没有替代谁"
        conn.close()


def refused_everywhere(world: World) -> None:
    """原来那条在加了工资标记的范围里、冻着；否掉的在原来的范围里，谁查都不现行；没有要问主人的冲突。"""
    assert status_of(world) == {KEPT: (PAY, True, "verified", None), REFUSED: (NARROW, False, "verified", "self")}
    assert [current(world, name) for name in ("biz", "biz-pay", "owner")] == [set(), {"示例物流"}, {"示例物流"}]
    assert not claims_of(world, "frozen_conflict")


@pytest.mark.parametrize("then", ["解除冻结", "点名删掉", "放回来", "删掉", "又有人说起"])
def test_when_the_kept_one_goes_away_the_refused_one_counts_again(world: World, then: str) -> None:
    """两条隔着范围的时候，和在一个范围里一样：原来那条不冻结了、没了、藏起来了，否掉的那条照常现行；放回来、又有人说起，又算否掉的。"""
    settled(world, "frozen", scope=NARROW)
    save(world, chat(FIRST, 2, PAY, OLD))
    refused_everywhere(world)
    (kept,) = [str(row["fact_id"]) for row in facts(world, "frozen = 1")]
    if then == "解除冻结":
        freeze(world.settings, "prod", [kept], frozen=False)
    elif then == "点名删掉":
        withdraw(world.settings, "prod", facts=[kept])
    else:
        take_back(world, KEPT)
        assert [current(world, name) for name in ("biz", "biz-pay")] == [{"示例快递"}, {"示例快递"}]
        if then == "又有人说起":
            save(world, chat(THIRD, 1, PAY, OLD))
        else:
            answer(world, "evidence_withdrawn", {"放回来": "frozen", "删掉": "drop"}[then])
    if then in ("放回来", "又有人说起"):
        refused_everywhere(world)
    else:  # 解除了冻结的那条原话还在，在它自己的范围里也照常现行
        still = {"示例物流"} if then == "解除冻结" else set()
        assert [current(world, name) for name in ("biz", "biz-pay")] == [{"示例快递"}, {"示例快递"} | still]


def test_taking_back_the_answer_given_in_chat(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """藏着的那条，主人在对话里答了“留着”，放回来；它的包收窄、换了编号；那句回答又撤回了：照现在的编号藏回去，否掉的那条照常现行。"""
    monkeypatch.setenv("JAVMEM_CHAT_ANSWERS", "on")
    settled(world, "frozen", scope=NARROW)
    take_back(world, KEPT)
    (waiting,) = world.rows("SELECT code FROM review_queue WHERE decided_at IS NULL")
    save(world, chat(THIRD, 1, NARROW, f"all-bot：老周在示例物流那一条，证据都撤回了，留着还是删掉？（待确认 {waiting['code']}）", "留着吧。"))
    assert not claims_of(world, "other"), "没认出他的回答，什么都没证"
    take(world, chat(FIRST, 2, PAY, NOTHING))
    refused_everywhere(world)
    withdraw(world.settings, "prod", sentences=[row[0] for row in world.rows("SELECT sentence_id FROM raw_sentences WHERE text = '留着吧。'")])
    assert [current(world, name) for name in ("biz", "biz-pay", "owner")] == [{"示例快递"}] * 3
    (item,) = claims_of(world, "other")
    assert item["fact"] == facts(world, "frozen = 1")[0]["fact_id"]


def test_a_refused_claim_does_not_push_out_a_third_one(world: World) -> None:
    """主人否掉的那条不参加新旧：原来那条收到别的范围去以后，留在那里的是更早说的第三条，不是被否掉的那条把它替代了。"""
    save(world, chat("2031-03-06", 1, NARROW, OTHER))
    settled(world, "frozen", scope=NARROW)
    save(world, chat(FIRST, 2, PAY, NOTHING))
    assert current(world, "biz") == {"示例航运"}


@pytest.mark.parametrize("twice", [False, True])
def test_a_refused_claim_stays_refused_when_its_own_packet_changes(world: World, twice: bool) -> None:
    """只有后说的那一包换了范围（写账以前连着换了两版也一样）：它跟着换了编号，还是主人否掉的。看得到它的都看得到原来那条的，写明被原来那条
    替代；放宽到有人看不到原来那条的，也不现行。"""
    settled(world, "frozen", scope=NARROW)
    if twice:
        take(world, chat(SECOND, 2, WIDE_PAY, NEW))
    take(world, chat(SECOND, 3, PAY, NEW))
    save(world)
    assert status_of(world) == {KEPT: (NARROW, True, "verified", None), REFUSED: (PAY, False, "verified", KEPT)}
    save(world, chat(SECOND, 4, WIDE, NEW))
    assert status_of(world)[REFUSED] == (WIDE, False, "verified", "self")
    assert [current(world, name) for name in ("res", "both")] == [set(), {"示例物流"}]
    assert not claims_of(world, "frozen_conflict") and len(claims_of(world, "frozen_conflict", decided=True)) == 1


def test_the_kept_one_comes_back_through_another_packet(world: World) -> None:
    """原来那条的包撤回了，藏着，否掉的那条（在别的范围）照常现行；另一包说过同一句、也冻着的，收窄以后和它成了一条，又看得到了：否掉的又算
    否掉的。"""
    save(world, chat(THIRD, 1, WIDE, OLD))
    freeze_where(world, f"content = '{KEPT}'")
    save(world, chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, NEW))
    freeze_where(world, f"content = '{KEPT}' AND frozen = 0")
    answer(world, "frozen_conflict", "frozen")
    save(world, chat(SECOND, 2, PAY, NEW))
    withdraw(world.settings, "prod", packets=[f"{FIRST}_2330_all-bot"])
    assert current(world, "biz-pay") == {"示例物流", "示例快递"}  # 宽的那条一直看得到
    take(world, chat(THIRD, 2, NARROW, NOTHING))
    assert current(world, "biz-pay") == {"示例物流"}
    assert status_of(world) == {KEPT: (NARROW, True, "verified", None), REFUSED: (PAY, False, "verified", KEPT)}


def test_the_kept_one_moves_after_the_refused_one_did(world: World) -> None:
    """后说的那一包先换了范围，原来那一包再换到第三个范围：两条一直不在一个范围里，否掉的还是否掉的，指着原来那条现在的编号。"""
    settled(world, "frozen")
    save(world, chat(SECOND, 2, RESEARCH_PAY, NEW))
    assert status_of(world)[REFUSED] == (RESEARCH_PAY, False, "verified", KEPT)
    take(world, chat(FIRST, 2, RESEARCH, NOTHING))
    assert status_of(world) == {KEPT: (RESEARCH, True, "verified", None), REFUSED: (RESEARCH_PAY, False, "verified", KEPT)}


def test_a_refused_claim_also_said_elsewhere(world: World) -> None:
    """后说的那条两包都说过，只有一包换了范围：两个范围里各有一条，都是主人否掉的；定过的多记一行，不再问。"""
    save(world, chat(THIRD, 1, NARROW, NEW))
    settled(world, "frozen", scope=NARROW)
    save(world, chat(SECOND, 2, PAY, NEW))
    assert sorted((scope_of(row), row["superseded_by"] is not None) for row in facts(world, f"content = '{REFUSED}'")) == [(NARROW, True), (PAY, True)]
    assert [current(world, name) for name in ("biz", "biz-pay")] == [{"示例物流"}, {"示例物流"}]
    assert len(claims_of(world, "frozen_conflict", decided=True)) == 2 and not claims_of(world, "frozen_conflict")
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world, "frozen = 1")], frozen=False)
    assert current(world, "biz-pay") == {"示例快递"}


def test_a_refused_claim_that_comes_back_in_another_scope(world: World) -> None:
    """后说的那条两包都说过，先后两版都没了那句；后来头一包换了范围又说起：还是他否掉的，不因为中间断过又现行。"""
    save(world, chat(THIRD, 1, NARROW, NEW))
    settled(world, "frozen", scope=NARROW)
    save(world, chat(SECOND, 2, NARROW, NOTHING))
    save(world, chat(THIRD, 2, NARROW, NOTHING))
    assert set(status_of(world)) == {KEPT}
    save(world, chat(SECOND, 3, PAY, NEW))
    assert status_of(world)[REFUSED] == (PAY, False, "verified", KEPT) and not claims_of(world, "frozen_conflict")


def test_what_he_never_refused_is_not_refused(world: World) -> None:
    """主人否掉的是那一包里说的那一条：别的范围里另有一包说了一样的话，没问过他，不跟着否掉；那一包换了范围、话也改成了别的一处，是新的一条，
    也不是他否掉的。"""
    settled(world, "frozen", scope=NARROW)
    save(world, chat(SECOND, 2, NARROW, NEW), chat(THIRD, 1, RESEARCH, NEW))
    assert current(world, "res") == {"示例快递"} and current(world, "biz") == {"示例物流"}
    save(world, chat(SECOND, 3, PAY, OTHER))
    assert current(world, "biz-pay") == {"示例物流", "示例航运"}


def test_another_person_with_the_same_job_is_not_refused(world: World) -> None:
    """主人否掉的是“老周去了示例快递”：同一包里小陈也去了示例快递，换了范围以后小陈那条照常现行，也没多问一条。"""
    chen = {"key": "e2", "mention": "小陈", "name": "陈望舒", "type": "人"}

    def with_chen(window):  # type: ignore[no-untyped-def]
        written = extract(window)
        for line in window.targets:
            if line.text == "小陈也去示例快递上班了。":
                written["entities"].append(chen)  # type: ignore[attr-defined]
                written["facts"].append(l3_fact(window, line.text.rstrip("。"), "陈望舒在示例快递上班", subject="e2",  # type: ignore[attr-defined]
                                                attribute="工作单位", value="示例快递", entities=[{"key": "e2", "role": "subject"}]))
        return written

    def both(*packets: str) -> None:
        take(world, *packets)
        write(world, with_chen).close()

    both(chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, NEW, "小陈也去示例快递上班了。"))
    freeze_where(world, f"content = '{KEPT}'")
    answer(world, "frozen_conflict", "frozen")
    both(chat(SECOND, 2, PAY, NEW, "小陈也去示例快递上班了。"))
    assert status_of(world) == {KEPT: (NARROW, True, "verified", None), REFUSED: (PAY, False, "verified", KEPT),
                                "陈望舒在示例快递上班": (PAY, False, "verified", None)}
    assert len(claims_of(world, "frozen_conflict", decided=True)) == 1


HIS, LETTER = chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, f"all-bot：{MAIL}{NEW}")


def his_words_settled(world: World) -> None:
    """原来那条是主人原话、没冻结的（D204），后说的是外部邮件，他定了留原来的。"""
    save(world, HIS, LETTER)
    answer(world, "frozen_conflict", "frozen")
    assert status_of(world) == {KEPT: (NARROW, False, "verified", None), REFUSED: (NARROW, False, "verified", KEPT)}


@pytest.mark.parametrize(("his", "letter", "expected"), [
    (None, PAY, {KEPT: (NARROW, False, "verified", None), REFUSED: (PAY, False, "verified", KEPT)}),  # 看得到信的都看得到他说的
    (PAY, None, {KEPT: (PAY, False, "verified", None), REFUSED: (NARROW, False, "verified", "self")}),  # 看不全的：谁问都不现行
    (PAY, PAY, {KEPT: (PAY, False, "verified", None), REFUSED: (PAY, False, "verified", KEPT)}),  # 两包一起换：照旧，不再问
])
def test_his_own_words_without_a_freeze_keep_the_ruling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, his, letter, expected) -> None:  # type: ignore[no-untyped-def]
    """INV-S-4：主人原话、没冻结的那条，和外部邮件对不上，他定了留原来的；后来一包或者两包换了范围（原话都还在）：定过的照旧算数，不再问，
    他否掉的不又成现行（和冻结的那一种一样，D340）。重建也一样。"""
    world = new_world(tmp_path / "one", monkeypatch)
    his_words_settled(world)
    again = [chat(FIRST, 2, his, OLD)] if his else []
    again += [chat(SECOND, 2, letter, f"all-bot：{MAIL}{NEW}")] if letter else []
    save(world, *again)
    for one in (world, rebuilt(world, tmp_path / "two", monkeypatch, HIS, LETTER, *again)):
        assert status_of(one) == expected and not claims_of(one, "frozen_conflict")
        assert current(one, "owner") == {"示例物流"}
        assert "示例快递" not in set().union(*(current(one, name) for name in ("biz", "biz-pay", "both")))


def test_his_own_words_gone_lets_the_letter_count(world: World) -> None:
    """INV-S-4 的另一半：他那句原话后来没了（包重发、那句话删了），定过的不再算：信里说的照常现行（没冻结的，谁后说听谁的）。"""
    his_words_settled(world)
    save(world, chat(SECOND, 2, PAY, f"all-bot：{MAIL}{NEW}"))
    save(world, chat(FIRST, 2, NARROW, NOTHING))
    assert status_of(world) == {REFUSED: (PAY, False, "verified", None)}


@pytest.mark.parametrize("letter", [None, PAY])
def test_his_later_words_win_over_his_old_ruling(world: World, letter) -> None:  # type: ignore[no-untyped-def]
    """审阅 S-4 第 1 条：他定了留原话（没冻结）；后来他自己也说了信里那个新值（和信在一个范围）：谁后说听谁的，新值现行。信换没换过范围
    都一样（以前换过范围的被老裁定压着）。冻结的那一种照旧挡着（D340）。"""
    his_words_settled(world)
    scope = letter or NARROW
    if letter:
        save(world, chat(SECOND, 2, letter, f"all-bot：{MAIL}{NEW}"))
    save(world, chat(THIRD, 1, scope, NEW))
    assert status_of(world)[REFUSED][3] is None
    assert "示例快递" in current(world, "biz-pay" if letter else "biz")


@pytest.mark.parametrize(("his", "letter"), [(PAY, WIDE), (WIDE, PAY), (PAY, WIDE_PAY), (WIDE_PAY, PAY)])
def test_both_moving_apart_in_one_round_keep_the_ruling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, his, letter) -> None:  # type: ignore[no-untyped-def]
    """审阅 S-4 第 2 条：原话、信在同一轮写账里换到两个不同的新范围：定过的照旧算数，不再问，和分两轮写一样。"""
    one = new_world(tmp_path / "one", monkeypatch)
    his_words_settled(one)
    save(one, chat(FIRST, 2, his, OLD), chat(SECOND, 2, letter, f"all-bot：{MAIL}{NEW}"))
    two = new_world(tmp_path / "two", monkeypatch)
    his_words_settled(two)
    save(two, chat(FIRST, 2, his, OLD))
    save(two, chat(SECOND, 2, letter, f"all-bot：{MAIL}{NEW}"))
    assert status_of(two)[REFUSED][3] is not None and not claims_of(two, "frozen_conflict")
    assert status_of(one) == status_of(two) and not claims_of(one, "frozen_conflict")


def test_his_words_dropping_out_lets_the_letter_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """审阅 S-4 第 3 条：原来那条还在（同事也说过），只是他那句原话没了（owner_said 1→0）：定过的不再算，信换到别的范围的那条照常现行，
    和他那句原话整条没了一样；整本重建也一样。"""
    world = new_world(tmp_path / "one", monkeypatch)
    friend = chat("2031-03-06", 1, NARROW, "小李：老周在示例物流上班。")  # 同事前一天说的，另一个包：他那句没了，原来那条照旧在
    save(world, friend, HIS, LETTER)
    answer(world, "frozen_conflict", "frozen")
    assert status_of(world)[REFUSED][3] == KEPT
    moved = chat(SECOND, 2, PAY, f"all-bot：{MAIL}{NEW}")
    save(world, moved)
    assert status_of(world)[REFUSED] == (PAY, False, "verified", KEPT)
    kept = world.rows("SELECT fact_id FROM facts WHERE content = ?", KEPT)[0][0]
    gone = chat(FIRST, 2, NARROW, NOTHING)
    save(world, gone)
    assert world.rows("SELECT fact_id, owner_said FROM facts WHERE content = ?", KEPT)[0][:] == (kept, 0)  # 没删、没换编号
    again = rebuilt(world, tmp_path / "two", monkeypatch, friend, HIS, LETTER, moved, gone)
    for one in (world, again):
        assert status_of(one)[REFUSED] == (PAY, False, "verified", None)


def test_merging_two_spellings_keeps_the_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """两条隔着范围的时候，把写错的名字并到标准的上：原来那条（空壳）、否掉的那条都换了主体，还是他否掉的，不问。"""
    path = tmp_path / "lexicon.yaml"
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\naliases:\n  - type: 人\n    names: [周建华, 周建桦]\n", encoding="utf-8")
    world = new_world(tmp_path / "one", monkeypatch)
    spot = SpotModel([("工号", [("周建华", "人", "老周")]), ("老周", [("周建桦", "人", "老周")])],  # 只有说工号那一包写对了
                     [("工号", "工号", "8807"), *((name, "工作单位", name) for name in ("示例物流", "示例快递"))])

    def put(*packets: str) -> None:
        take(world, *packets)
        extract_into_store(world, spot)
        assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0

    def check(name: str) -> None:
        assert [(row["value"], scope_of(row), row["frozen"], row["superseded_by"] == row["fact_id"], row["canonical_name"]) for row in world.rows(
            "SELECT * FROM facts JOIN entities ON entity_id = subject_entity_id WHERE attribute = '工作单位' ORDER BY frozen DESC")] == [
            ("示例物流", PAY, 1, False, name), ("示例快递", NARROW, 0, True, name)]
        assert current(world, "biz") == set() and not claims_of(world, "frozen_conflict")

    put(chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, NEW), chat(THIRD, 1, NARROW, "老周的工号是 8807。"))
    freeze_where(world, "value = '示例物流'")
    answer(world, "frozen_conflict", "frozen")
    put(chat(FIRST, 2, PAY, NOTHING))
    check("周建桦")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "周建华"), "--note", "测试"]) == 0
    check("周建华")


@pytest.mark.parametrize("undo", [False, True])
def test_merging_a_frozen_shell_renumbers_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool) -> None:
    """INV-M-1：冻结着、没有说法的那条（它的包重发、那句话没了），把写错的名字并到标准的上：键换了，编号也照键换。不然以后又有人说同一件事，
    那一窗写不进去（编号照键算，对不上那一行），那一包一直 failed、每次写账都再试。合并又撤销了的一样。"""
    path = tmp_path / "lexicon.yaml"
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\naliases:\n  - type: 人\n    names: [周建华, 周建桦]\n", encoding="utf-8")
    world = new_world(tmp_path / "one", monkeypatch)
    spot = SpotModel([("工号", [("周建华", "人", "老周")]), ("老周", [("周建桦", "人", "老周")])],
                     [("工号", "工号", "8807"), ("示例物流", "工作单位", "示例物流")])

    def put(*packets: str) -> None:
        take(world, *packets)
        extract_into_store(world, spot)
        assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0

    put(chat(FIRST, 1, NARROW, "老周的工号是 8807。"), chat(SECOND, 1, NARROW, OLD))
    shell = freeze_where(world, "attribute = '工作单位'")
    put(chat(SECOND, 2, NARROW, NOTHING))
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "周建华"), "--note", "测试"]) == 0
    (row,) = facts(world, "attribute = '工作单位'")
    assert row["fact_id"] == fact_id_of(str(row["merge_key"])) != shell and row["frozen"] == 1
    assert world.rows("SELECT canonical_name FROM entities WHERE entity_id = ?", row["subject_entity_id"])[0][0] == "周建华"
    if undo:
        assert main(["entities", "--library", "prod", "--undo", "M0001", "--note", "测试"]) == 0
    put(chat(THIRD, 1, NARROW, OLD))
    assert not world.rows("SELECT packet_id FROM packets WHERE state = 'failed'")
    (row,) = facts(world, "attribute = '工作单位'")
    assert (row["frozen"], row["withdrawn_at"]) == (1, None) and world.rows("SELECT 1 FROM fact_claims WHERE fact_id = ?", row["fact_id"])


def test_everything_that_names_the_old_id_is_rewritten(world: World) -> None:
    """换了编号，提到老编号的都改：拿它当旧的那条的软变化；对话里答的那一笔（撤回回答时照它藏回去，还是老编号的话就藏不住了）。没处理的
    冲突不改，跟着老编号删掉。"""
    save(world, chat(FIRST, 1, WIDE, OLD, GOODS), chat(SECOND, 1, WIDE, NEW))
    old = freeze_where(world, f"content = '{KEPT}'")
    conn = open_ledger(world.settings.library("prod"))
    with transaction(conn):
        for kind, claims, reply in (("soft_change", {"item": "fact", "fact": "F0", "old": old}, None),
                                    ("other", {"fact": old, "reason": "evidence_withdrawn", "packets": []}, {"decision": "keep_frozen", "restored": old})):
            conn.execute("INSERT INTO review_queue (kind, claims, quotes, decision, decided_at, decided_by, created_at, answer) VALUES (?, ?, '[]',"
                         " 'x', 'x', 'owner', 'x', ?)", (kind, json.dumps(claims), json.dumps(reply)))
    conn.close()
    take(world, chat(FIRST, 2, NARROW, NOTHING))
    (new,) = [str(row["fact_id"]) for row in facts(world, "frozen = 1")]
    assert new != old and not claims_of(world, "frozen_conflict")
    assert not world.rows("SELECT 1 FROM review_queue WHERE instr(claims, ?) OR instr(answer, ?)", old, old)
    assert [row[0] for row in world.rows("SELECT answer FROM review_queue WHERE kind = 'other'")] == [
        json.dumps({"decision": "keep_frozen", "restored": new})]


def test_two_frozen_facts_narrow_together(world: World) -> None:
    """两条都冻结了的（冲突算两边都留），两包一起收窄、原话都没了：不再问，也都还在。"""
    save(world, chat(FIRST, 1, WIDE, OLD), chat(SECOND, 1, WIDE, NEW))
    freeze_where(world, f"content = '{KEPT}'")
    freeze_where(world, f"content = '{REFUSED}'")
    save(world, chat(FIRST, 2, NARROW, NOTHING), chat(SECOND, 2, NARROW, NOTHING))
    assert status_of(world) == {content: (NARROW, True, "verified", None) for content in (KEPT, REFUSED)}
    assert not claims_of(world, "frozen_conflict")


# ---------- 包换了一版，冻结跟着那件事走 ----------


def job(world: World) -> list[tuple[object, bool, object]]:
    """“老周在示例物流上班”那一条（几条）：范围、冻没冻、状态。"""
    return [(scope_of(row), bool(row["frozen"]), row["status"]) for row in facts(world, f"content = '{KEPT}'")]


MOVES = {"误标过又改回来": (NARROW, PAY, NARROW), "整个换了区": (NARROW, RESEARCH), "换了区又换回来": (NARROW, RESEARCH, NARROW), "放宽了": (NARROW, WIDE)}


@pytest.mark.parametrize("written", [True, False], ids=["每一版都写账", "只写最后一版"])
@pytest.mark.parametrize("scopes", MOVES.values(), ids=MOVES)
def test_the_freeze_goes_with_the_sentence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scopes: tuple, written: bool) -> None:  # type: ignore[type-arg]
    """二审第 1 条：包换了范围，那句话一直都在：现行那一版写出来的那条照样冻着，只有一条，看得到它的人正好是看得到那一版的。后来有人说了别的，
    先问主人，不直接换掉。以前新写的那条没冻结，直接就换了，也不告诉他。整本重建、以前的代码写的账（冻结的还留在老的范围里）重建，都一样。"""
    packets = [chat(FIRST, number, scope, OLD) for number, scope in enumerate(scopes, 1)]
    worlds = {}
    for name in ("一步一步", "以前的代码"):
        world = worlds[name] = new_world(tmp_path / name, monkeypatch)
        save(world, packets[0])
        freeze_where(world, "1 = 1")
        with monkeypatch.context() as patched:
            if name == "以前的代码":
                patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
                patched.setattr(LedgerWriter, "_carry_freezes", lambda self, window, written, now: (set(), set()), raising=False)
            for one in packets[1:]:
                (save if written else take)(world, one)
            save(world)
    again = {f"{name}，重建": rebuilt(world, tmp_path / f"{name}2", monkeypatch, *packets) for name, world in worlds.items()}
    for name, world in {"一步一步": worlds["一步一步"], **again}.items():
        assert job(world) == [(scopes[-1], True, "verified")] and not world.rows("SELECT 1 FROM review_queue"), name
        assert {one.name for one in PEOPLE if "示例物流" in current(world, one.name)} == followed(scopes[-1]), name
        save(world, chat(SECOND, 1, scopes[-1], NEW))
        assert status_of(world) == {KEPT: (scopes[-1], True, "verified", None), REFUSED: (scopes[-1], False, "pending", None)}, name
        assert len(claims_of(world, "frozen_conflict")) == 1, name


def test_what_he_settled_goes_with_it_too(world: World) -> None:
    """他定过留原来的；原来那一包误标成工资，又改回来：他否掉的一直不现行，也不再问。"""
    settled(world, "frozen", scope=NARROW)
    before = status_of(world)
    save(world, chat(FIRST, 2, PAY, OLD))
    refused_everywhere(world)
    save(world, chat(FIRST, 3, NARROW, OLD))
    assert status_of(world) == before and not claims_of(world, "frozen_conflict")


def test_what_was_said_while_it_was_narrow_is_asked(world: World) -> None:
    """误标着的时候，有人在原来的范围里说了别的：那时候那个范围里没有冻结的，直接算数了。改回来以后补着问他，不是谁后说听谁的。"""
    save(world, chat(FIRST, 1, NARROW, OLD))
    freeze_where(world, "1 = 1")
    save(world, chat(FIRST, 2, PAY, OLD))
    save(world, chat(SECOND, 1, NARROW, NEW))
    assert current(world, "biz") == {"示例快递"} and not claims_of(world, "frozen_conflict")
    save(world, chat(FIRST, 3, NARROW, OLD))
    assert status_of(world) == {KEPT: (NARROW, True, "verified", None), REFUSED: (NARROW, False, "pending", None)}
    assert len(claims_of(world, "frozen_conflict")) == 1


def test_one_of_two_packets_moves_away(world: World) -> None:
    """两包都说过、冻成一条，头一包换了区：它在研究区另写一条，也冻着；业务区那条照旧。研究区里说了别的，问他；他解除了研究区那条的冻结，头一包
    再重发，不又冻上。"""
    save(world, chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, OLD))
    freeze_where(world, "1 = 1")
    save(world, chat(FIRST, 2, RESEARCH, OLD))
    assert job(world) == [(NARROW, True, "verified"), (RESEARCH, True, "verified")]
    save(world, chat(THIRD, 1, RESEARCH, NEW))
    assert len(claims_of(world, "frozen_conflict")) == 1 and current(world, "biz") == {"示例物流"}
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world, f"content = '{KEPT}'") if scope_of(row) == RESEARCH], frozen=False)
    save(world, chat(FIRST, 3, RESEARCH, OLD))
    assert job(world) == [(NARROW, True, "verified"), (RESEARCH, False, "verified")] and current(world, "res") == {"示例快递"}


def test_the_freeze_only_goes_where_its_own_packet_goes(world: World) -> None:
    """别的包在别的范围里也说过一样的话，主人没冻过那一条：冻结的那一包重发、换范围，都不连着它冻上。换了范围、话也改了的，是另一件事，也不冻。"""
    save(world, chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, RESEARCH, OLD))
    freeze_where(world, "scope_partitions = '[\"business\"]'")
    save(world, chat(FIRST, 2, PAY, OLD))
    save(world, chat(SECOND, 2, RESEARCH, OLD))
    assert job(world) == [(PAY, True, "verified"), (RESEARCH, False, "verified")]
    save(world, chat(FIRST, 3, NARROW, NEW))
    assert job(world) == [(PAY, True, "verified"), (RESEARCH, False, "verified")] and status_of(world)[REFUSED] == (NARROW, False, "verified", None)


def test_his_answer_in_the_same_packet_counts_first(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """冲突正问着他；原来那一包换了范围重发，里头还有他答的那一句：先照他答的定，冻结再跟过去，不把正问着的那条当没了。"""
    monkeypatch.setenv("JAVMEM_CHAT_ANSWERS", "on")
    save(world, chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, NEW))
    freeze_where(world, f"content = '{KEPT}'")
    (waiting,) = world.rows("SELECT code FROM review_queue WHERE decided_at IS NULL")
    save(world, chat(FIRST, 2, WIDE, OLD, f"all-bot：老周是不是改去示例快递了，要照新的改吗？（待确认 {waiting['code']}）", "不用改，照旧。"))
    assert [one["decision"] for one in claims_of(world, "frozen_conflict", decided=True)] == ["keep_frozen"], "没认出他的回答，什么都没证"
    assert job(world) == [(WIDE, True, "verified")] and not claims_of(world, "frozen_conflict")
    assert {name for name in ("biz", "both", "owner") if "示例快递" in current(world, name)} == set()


def test_what_only_the_old_one_mentioned_goes_with_it(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """并掉的那条涉及的公司，新写的那条没提到：没人用了，跟着删掉，和整本重建一样。"""
    company = {"key": "e2", "mention": "示例物流", "name": "示例物流", "type": "公司或机构"}

    def with_company(window):  # type: ignore[no-untyped-def]
        written = extract(window)
        if written["facts"] and window.scope.sensitive:  # 只有误标着的那一版抽出了公司
            written["entities"].append(company)  # type: ignore[attr-defined]
            written["facts"][0]["entities"].append({"key": "e2", "role": "object"})  # type: ignore[index]
        return written

    for number, scope in enumerate((NARROW, PAY, NARROW), 1):
        take(world, chat(FIRST, number, scope, OLD))
        write(world, with_company).close()
        if number == 1:
            freeze_where(world, "1 = 1")
        assert len(world.rows("SELECT 1 FROM entities")) == (2 if scope == PAY else 1)
    assert job(world) == [(NARROW, True, "verified")]
    # 以前的代码写的账，冻结的那条带着公司、留在老的范围里：重建导回时补回来、冻结跟过去，公司也不留着
    other = new_world(tmp_path / "old", monkeypatch)
    packets = [chat(FIRST, 1, PAY, OLD), chat(FIRST, 2, RESEARCH, OLD)]
    with monkeypatch.context() as patched:
        patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
        patched.setattr(LedgerWriter, "_carry_freezes", lambda self, window, written, now: (set(), set()))
        for one in packets:
            take(other, one)
            write(other, with_company).close()
            if one is packets[0]:
                freeze_where(other, "1 = 1")
    again = rebuilt(other, tmp_path / "again", monkeypatch, *packets)
    assert job(again) == [(RESEARCH, True, "verified")] and len(again.rows("SELECT 1 FROM entities")) == 1


@pytest.mark.parametrize("old_code", [False, True])
def test_the_judge_does_not_hold_what_he_froze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_code: bool) -> None:
    """换了区以后，进图前检查这一回拿不准、要转人工：冻结跟过来了，主人担保的不挡，也不问他。以前的代码写的账，重建导回时才跟过来的也一样。"""
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    sure, unsure = judged(lambda fact: None), judged(lambda fact: "llm_unsure")
    packets = [chat(FIRST, 1, NARROW, OLD), chat(FIRST, 2, RESEARCH, OLD)]
    world = new_world(tmp_path / "one", monkeypatch)
    take(world, packets[0])
    write(world, extract, order=sure).close()
    freeze_where(world, "1 = 1")
    with monkeypatch.context() as patched:
        if old_code:
            patched.setattr(LedgerWriter, "follow_packet", lambda self, packet_id: None)
            patched.setattr(LedgerWriter, "_carry_freezes", lambda self, window, written, now: (set(), set()))
        take(world, packets[1])
        write(world, extract, order=unsure).close()
    if old_code:
        assert job(world) == [(NARROW, True, "verified"), (RESEARCH, False, "pending")], "没有转人工的，什么都没证"
        data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
        world = new_world(tmp_path / "two", monkeypatch)
        for one in packets:
            take(world, one)
        write(world, extract, order=unsure).close()
        import_decisions(world.settings, "prod", data)
    assert [(scope_of(row), row["frozen"], row["status"], row["judged_by"]) for row in facts(world)] == [(RESEARCH, 1, "verified", "owner")]
    assert not world.rows("SELECT 1 FROM review_queue WHERE decided_at IS NULL")


def test_a_mislabelled_letter(world: World) -> None:
    """邮件那一路也一样：一封信误标成工资，又改回来，冻结的还是那一条。"""
    for revision, scope in ((1, WIDE), (2, PAY), (3, WIDE)):
        save(world, mail(f"{FIRST}_1800", revision, scope, GOODS, reply=False))
        if revision == 1:
            freeze_where(world, "1 = 1")
        assert [(scope_of(row), row["frozen"]) for row in facts(world)] == [(scope, 1)]


def test_one_of_two_packets_opens_up(world: World) -> None:
    """两包都说过、冻成一条，头一包放宽了：第二包还说着原来那条，两条都在、都冻着，第二包的说法不丢。"""
    save(world, chat(FIRST, 1, NARROW, OLD), chat(SECOND, 1, NARROW, OLD))
    freeze_where(world, "1 = 1")
    save(world, chat(FIRST, 2, WIDE, OLD))
    assert sorted(job(world)) == sorted([(NARROW, True, "verified"), (WIDE, True, "verified")])
    assert len(world.rows("SELECT 1 FROM fact_claims")) == 2


def test_another_letter_in_the_same_thread_does_not_carry_it(world: World) -> None:
    """同一往来串里，冻结的那封信里那句话没了，回信里有人说了一样的话：不是同一个包说的，回信那条不跟着冻。"""
    save(world, mail(f"{FIRST}_1800", 1, WIDE, GOODS, reply=False))
    freeze_where(world, "1 = 1")
    take(world, mail(f"{FIRST}_1800", 2, PAY, NOTHING, reply=False))
    save(world, mail(f"{FIRST}_1800", 3, WIDE, NOTHING, reply=False), mail(f"{SECOND}_1800", 1, WIDE, GOODS, reply=True))
    assert [(scope_of(row), row["frozen"]) for row in facts(world)] == [(PAY, 1), (WIDE, 0)]


def test_two_frozen_values_stay_side_by_side(world: World) -> None:
    """他在别的范围里冻过“示例物流”；业务区里他冻着“示例快递”，另一包说的示例物流正问着他。头一包改回业务区，冻结跟过来：两条他都冻了，照他自己冻的
    一样，那条问话算两边都留，不再问。"""
    save(world, chat(FIRST, 1, NARROW, OLD))
    freeze_where(world, "1 = 1")
    save(world, chat(FIRST, 2, PAY, OLD), chat(SECOND, 1, NARROW, NEW))
    freeze_where(world, f"content = '{REFUSED}'")
    save(world, chat(THIRD, 1, NARROW, OLD))
    assert len(claims_of(world, "frozen_conflict")) == 1
    save(world, chat(FIRST, 3, NARROW, OLD))
    assert status_of(world) == {content: (NARROW, True, "verified", None) for content in (KEPT, REFUSED)}
    assert not claims_of(world, "frozen_conflict")
    assert [(one["decision"], one.get("closed_by_freeze")) for one in claims_of(world, "frozen_conflict", decided=True)] == [("keep_both", True)]


def test_unfreezing_it_is_enough(world: World) -> None:
    """误标过又改回来的，账上只有一条：主人解除冻结就是解除了，不留一条窄的还冻着；包再重发也不又冻上。"""
    for number, scope in enumerate((NARROW, PAY, NARROW), 1):
        save(world, chat(FIRST, number, scope, OLD))
        if number == 1:
            freeze_where(world, "1 = 1")
    freeze(world.settings, "prod", [str(row["fact_id"]) for row in facts(world)], frozen=False)
    for number, scope in ((4, NARROW), (5, PAY), (6, NARROW)):
        save(world, chat(FIRST, number, scope, OLD))
        assert job(world) == [(scope, False, "verified")]


# ---------- 键、编号 ----------


def test_a_date_without_a_year_keeps_its_year(world: World) -> None:
    """审阅第 6 条：值是没写年份的日期，一条说法里两封信隔了四十天，键照说得早的那封算。两封都收窄，照样算得出写的时候那个键：原话还在，
    重写合回冻结的那一条，不会一条冻着一条没冻。合并两个人、主体换了的也一样。"""
    def due(window):  # type: ignore[no-untyped-def]
        said = [line for line in window.targets if "3月15日" in line.text]
        return {"entities": [ZHOU], "relations": [], "facts": [l3_fact(
            window, "3月15日", "周建华的合同 3月15日到期", subject="e1", attribute="到期日", value="3月15日",
            evidence=[{"ref": line.ref, "quote": line.text} for line in said], entities=[{"key": "e1", "role": "subject"}])] if len(said) > 1 else []}

    def both(revision: int, scope, *lines: str) -> None:  # type: ignore[no-untyped-def]
        take(world, *(mail(stamp, revision, scope, line, reply=last) for stamp, line, last in zip(
            ("2031-03-10_1800", "2031-04-20_1800"), lines, (False, True), strict=True)))
        write(world, due).close()

    said = ("老周的合同 3月15日到期，记得续签。", "回头一看，老周那份 3月15日已经过了，还没续。")
    both(1, WIDE, *said)
    freeze_where(world, "1 = 1")
    both(2, NARROW, *said)
    ((scope, frozen, claims),) = [(scope_of(row), row["frozen"], len(world.rows("SELECT 1 FROM fact_claims WHERE fact_id = ?", row["fact_id"])))
                                  for row in facts(world)]
    assert (scope, frozen, claims) == (NARROW, 1, 1)
    both(3, NARROW, NOTHING, NOTHING)
    conn = open_ledger(world.settings.library("prod"))
    with transaction(conn):
        conn.execute("INSERT INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key) VALUES ('Eabc', '周建桦', '人', 'x', 'x', '周建桦')")
        _repoint_claimless(conn, LedgerWriter(conn, extracted_by="", embedding_model="", register=False),
                           {str(facts(world)[0]["subject_entity_id"]): "Eabc"}, "x", MergeReport("prod"))
    conn.close()
    (row,) = facts(world)
    assert row["merge_key"] == merge_key(Scope(*NARROW), "Eabc", "到期日", "3月15日", "", said=date(2031, 3, 10))


def test_a_taken_id_does_not_keep_the_packet_out(world: World) -> None:
    """审阅第 7 条：新编号被别的行占着（以前合并过实体又撤销的，键换了、编号没换）：换一个编号收窄，这一版照常收进来；那一行不动。"""
    save(world, chat(FIRST, 1, NARROW, OLD))
    taken = freeze_where(world, "1 = 1")
    take(world, chat(FIRST, 2, NARROW, NOTHING))
    conn = open_ledger(world.settings.library("prod"))
    with transaction(conn):
        conn.execute("INSERT INTO entities (entity_id, canonical_name, type, created_at, updated_at, name_key) VALUES ('Eabc', '周总', '人', 'x', 'x', '周总')")
        scope = Scope(*NARROW)
        conn.execute("UPDATE facts SET subject_entity_id = 'Eabc', merge_key = ?, group_key = ?",
                     (merge_key(scope, "Eabc", "工作单位", "示例物流", KEPT), group_key(scope, "Eabc", "工作单位")))
    conn.close()
    save(world, chat(SECOND, 1, WIDE, OLD))
    freeze_where(world, "frozen = 0")
    take(world, chat(SECOND, 2, NARROW, NOTHING))
    rows = {row["subject_entity_id"]: row for row in facts(world)}
    moved = rows.pop(next(one for one in rows if one != "Eabc"))
    assert rows["Eabc"]["fact_id"] == taken == fact_id_of(str(moved["merge_key"])) != moved["fact_id"]
    assert (scope_of(moved), moved["frozen"]) == (NARROW, 1)
