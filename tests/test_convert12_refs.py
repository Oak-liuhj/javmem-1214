"""隔批的撤回、改正（D482）：convert12 的 --refs。投过的 1.2 包只当参照（上一包也是），撤回、改正指着它们的不在重转里删，一条指着的
一条写成一张撤回单：目标那条连同它一路改过来的每一版各一项（说话人、说话时刻、那一句每一小句的指纹、要撤的小句指纹，照 javmem 收件时
的断句算）。改正不撤这一批里同一个来源、同一个人还说着的；删了的整条撤，还说着的记进 moved（D500）。认不出的写明原因。例子都是编的。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import World
from test_convert12 import FIXTURES, all_texts, registry, said  # noqa: F401

from javmem.application.intake import convert12
from javmem.application.intake.convert12 import (
    NOTE_SUPERSEDES_ELSEWHERE,
    RETRACT_ALREADY,
    RETRACT_AMBIGUOUS,
    RETRACT_CHAIN_TOO_LONG,
    RETRACT_NOT_FOUND,
    RETRACT_NOT_WRITTEN,
    RETRACT_NOTHING_LEFT,
    RETRACT_OTHER_SOURCE,
    RETRACT_OTHER_SPEAKER,
    RETRACT_UNREADABLE,
    ConvertReport,
    convert_directory,
    load_convert_config,
)
from javmem.domain.governance.redaction import default_patterns
from javmem.domain.intake.packet import Rejected, parse_packet
from javmem.domain.intake.sentences import iter_sentences
from javmem.domain.intake.sources import Registry
from javmem.infrastructure.storage.raw_index import sentence_hash

LINE = "老周下周到上海。下午三点的车。"
FIXED = "老周下周到北京。下午三点的车。"


def package(directory: Path, package_id: str, records: list[dict], *, day: str = "2026-11-08", previous: str | None = None) -> None:
    """在 directory 里放一个编的 1.2 包（字段照 test_convert12.one_package）。"""
    base = {"content_type": "message", "content_kind": "original", "representation": "verbatim_excerpt", "finality": "final",
            "truncated": False, "gaps": [], "delivery_role": "new"}
    data = {
        "schema_version": "1.2",
        "package_id": package_id,
        "packaged_at": f"{day}T23:30:00+08:00",
        "coverage": {"window_start": f"{day}T09:00:00+08:00", "window_end": f"{day}T23:30:00+08:00"},
        "continuity": {"previous_package_id": previous},
        "raw_records": [{**base, "sequence": number, **record} for number, record in enumerate(records, 1)],
        "summaries": [],
        "fact_candidates": [],
        "attachments": [],
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{package_id}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def batches(tmp_path: Path, tags: dict[str, str]) -> None:
    """参照目录的 manifest.json：哪几个包当初是一批转的（feed12 写）。"""
    (tmp_path / "refs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "refs" / "manifest.json").write_text(json.dumps({"batches": tags}), encoding="utf-8")


def convert(tmp_path: Path, registry: Registry, *, refs: bool = True, name: str = "out") -> ConvertReport:  # noqa: F811
    config = load_convert_config(FIXTURES / "convert.yaml", registry)
    return convert_directory(tmp_path / "in", tmp_path / name, config=config, registry=registry, patterns=default_patterns(),
                             refs_dir=(tmp_path / "refs") if refs else None)


def retract(target_package: str, target: str, at: str = "2026-11-09T10:00:00+08:00", **fields: object) -> dict:
    return said("", at, record_id=f"x-{target}", operation="retract",
                supersedes=[{"package_id": target_package, "item_id": target}], **fields)


def fix(target_package: str, target: str, text: str = FIXED, at: str = "2026-11-09T10:00:00+08:00", name: str | None = None) -> dict:
    return said(text, at, record_id=name or f"c-{target}", operation="correct",
                supersedes=[{"package_id": target_package, "item_id": target}])


def digests_of(tmp_path: Path, registry: Registry, package_id: str) -> dict[str, list[str]]:  # noqa: F811
    """把参照那个包当新包单独转一遍，照 javmem 收件的断句算每一句话（照 1.2 的 record_id）的小句指纹。"""
    single = tmp_path / f"single-{package_id}"
    (single / "in").mkdir(parents=True, exist_ok=True)
    (single / "in" / f"{package_id}.json").write_bytes((tmp_path / "refs" / f"{package_id}.json").read_bytes())
    report = convert(single, registry, refs=False)
    found: dict[str, list[str]] = {}
    for record in report.records:
        path = single / "out" / "desk-bot" / f"{record['packet_id']}.md"
        packet = parse_packet(path.read_bytes(), filename=path.name)
        found[str(record["record_id"])] = [sentence_hash(one.speaker, one.text) for one in iter_sentences(packet)
                                           if (one.section_no, one.line_no) == (record["section"], record["line"])]
    return found


def me(*texts: str) -> list[str]:
    return [sentence_hash("我", text) for text in texts]


def targets(item: dict) -> list[tuple[str, str]]:
    return [(str(version["target_package"]), str(version["target_record"])) for version in item["versions"]]


def test_a_retract_of_a_delivered_record_becomes_a_slip(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1"), said("别的话。", record_id="r2")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1")], day="2026-11-09")
    report = convert(tmp_path, registry)
    (item,) = report.retractions
    old = digests_of(tmp_path, registry, "desk-a-001")["r1"]
    assert item == {"source": "desk-bot", "operation": "retract", "package_id": "desk-a-002", "record_id": "x-r1",
                    "target_package": "desk-a-001", "target_record": "r1",
                    "versions": [{"target_package": "desk-a-001", "target_record": "r1", "speaker": "我",
                                  "said_at": "2026-11-08T10:00:00+08:00", "line": old, "digests": old, "kept": 0, "moved": []}]}
    assert old == me("老周下周到上海。", "下午三点的车。") and report.unresolved == []
    assert report.packages[0].notes.get(NOTE_SUPERSEDES_ELSEWHERE) is None
    assert not (tmp_path / "out" / "desk-bot").exists() or not list((tmp_path / "out" / "desk-bot").iterdir())  # 参照不写


def test_without_refs_it_is_as_before(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1"), said("今天的话。", "2026-11-09T11:00:00+08:00")],
            day="2026-11-09")
    report = convert(tmp_path, registry, refs=False)
    assert report.retractions == [] and report.unresolved == []
    assert report.packages[0].notes[NOTE_SUPERSEDES_ELSEWHERE] == 1


def test_a_correct_keeps_the_sentences_that_did_not_change(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """D482 第 2 件：改正只撤旧的里、新的没有的那几小句。新的那一句照常写进包。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1")], day="2026-11-09")
    report = convert(tmp_path, registry)
    (item,) = report.retractions
    (version,) = item["versions"]
    assert item["operation"] == "correct" and version["line"] == me("老周下周到上海。", "下午三点的车。")
    assert version["digests"] == me("老周下周到上海。") and version["kept"] == 1
    assert all_texts(tmp_path / "out") == [FIXED]


def test_a_correct_that_changes_nothing_left_is_not_a_slip(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said("下午三点的车。", record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1", "下午三点的车。再说一遍。")], day="2026-11-09")
    report = convert(tmp_path, registry)
    assert report.retractions == []
    assert [one["reason"] for one in report.unresolved] == [RETRACT_NOTHING_LEFT]


def test_the_previous_package_is_not_cut_by_a_retract(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """D453 第三节第 2 条：撤回指着上一包，以前在上一包重转的那一份里删掉（上一包这回不投，账本里那句照旧算数，新包号一变后面的包还投
    不进去）。现在上一包只当参照，照当初的样子转，新包号不变，撤回写成撤回单。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1"), said("今天的话。", "2026-11-09T11:00:00+08:00")],
            day="2026-11-09", previous="desk-a-001")
    report = convert(tmp_path, registry)
    alone = tmp_path / "alone"
    package(alone / "in", "desk-a-001", [said(LINE, record_id="r1")])
    first = convert(alone, registry, refs=False)
    assert report.refs == [{"package_id": "desk-a-001", "source": "desk-bot", "packets": first.packages[0].packets}]
    (packet,) = report.packages[0].packets
    path = tmp_path / "out" / "desk-bot" / f"{packet}.md"
    assert parse_packet(path.read_bytes(), filename=path.name).header.continues == first.packages[0].packets[-1]
    assert [item["target_record"] for item in report.retractions] == ["r1"]


@pytest.mark.parametrize(("target", "records", "reason"), [
    ("r1", [said(LINE, record_id="r1", role="assistant")], RETRACT_OTHER_SPEAKER),
    ("r1", [said(LINE, record_id="r1", delivery_role="context")], RETRACT_NOT_WRITTEN),
    ("r1", [said(LINE, record_id="r1", finality="partial")], RETRACT_NOT_WRITTEN),
    ("r1", [said(LINE, record_id="r1"), said("改过的话。", "2026-11-08T11:00:00+08:00", record_id="c1", operation="correct",
                                             supersedes=[{"item_id": "r1"}])], RETRACT_ALREADY),
    ("r1", [said(LINE, record_id="r1"), said("另一句。", record_id="r1")], RETRACT_AMBIGUOUS),
    ("r9", [said(LINE, record_id="r1")], RETRACT_NOT_FOUND),
])
def test_targets_it_will_not_take(tmp_path: Path, registry: Registry, target: str, records: list[dict], reason: str) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", records)
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", target)], day="2026-11-09")
    report = convert(tmp_path, registry)
    assert report.retractions == []
    assert [one["reason"] for one in report.unresolved] == [reason]
    assert report.unresolved[0]["target_package"] == "desk-a-001" and report.unresolved[0]["record_id"] == f"x-{target}"


def test_a_package_that_is_not_in_the_refs_is_not_found(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1")], day="2026-11-09")
    (tmp_path / "refs").mkdir()
    report = convert(tmp_path, registry)
    assert [one["reason"] for one in report.unresolved] == [RETRACT_NOT_FOUND]
    assert report.packages[0].notes[NOTE_SUPERSEDES_ELSEWHERE] == 1


def test_another_source_is_not_taken(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """一个来源只撤自己的：指着别的来源的包的，不出撤回单。"""
    package(tmp_path / "refs", "books-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("books-a-001", "r1")], day="2026-11-09")
    report = convert(tmp_path, registry)
    assert [one["reason"] for one in report.unresolved] == [RETRACT_OTHER_SOURCE]


def test_inside_the_batch_it_is_as_before(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """两包都是新的（都要投）：照旧在转换时删，不出撤回单。"""
    package(tmp_path / "in", "desk-a-001", [said(LINE, record_id="r1"), said("别的话。", record_id="r2")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1")], day="2026-11-09")
    (tmp_path / "refs").mkdir()
    report = convert(tmp_path, registry)
    assert report.retractions == [] and report.unresolved == []
    assert all_texts(tmp_path / "out") == ["别的话。"]


def test_the_digests_are_what_intake_indexes(world: World, registry: Registry, tmp_path: Path) -> None:  # noqa: F811
    """撤回单的指纹、说话时刻就是收件以后账本里那几句的。"""
    first = tmp_path / "first"
    package(first / "in", "desk-a-001", [said(LINE + "\n第二行。", record_id="r1"), said("别的话。", record_id="r2")])
    config = load_convert_config(FIXTURES / "convert.yaml", registry)
    convert_directory(first / "in", world.data / "inbox-test", config=config, registry=registry, patterns=default_patterns())
    world.intake()
    package(tmp_path / "refs", "desk-a-001", [said(LINE + "\n第二行。", record_id="r1"), said("别的话。", record_id="r2")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1")], day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    rows = world.rows("SELECT speaker, text, said_at FROM raw_sentences WHERE line_no = 1 ORDER BY seq", library="test")
    (version,) = item["versions"]
    assert version["digests"] == version["line"] == [sentence_hash(row["speaker"], row["text"]) for row in rows] and len(rows) == 3
    assert {row["said_at"] for row in rows} == {version["said_at"]}


# ---------- 复审第 1 条：改了再删、改了又改，链上每一版各一项 ----------


def test_deleting_an_edited_note_takes_every_version(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """改了一回（001 → 002），隔一轮删了改过的那条：最早那一版没改的小句也撤（同一批里转就一句不剩）。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "in", "desk-a-003", [retract("desk-a-002", "c1", at="2026-11-10T10:00:00+08:00")], day="2026-11-10")
    report = convert(tmp_path, registry)
    (item,) = report.retractions
    assert (item["target_package"], item["target_record"]) == ("desk-a-002", "c1")
    assert targets(item) == [("desk-a-002", "c1"), ("desk-a-001", "r1")]
    assert [version["digests"] for version in item["versions"]] == [me("老周下周到北京。", "下午三点的车。"),
                                                                    me("老周下周到上海。", "下午三点的车。")]
    assert report.unresolved == []


def test_editing_twice_takes_what_the_newest_drops_from_every_version(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "in", "desk-a-003", [fix("desk-a-002", "c1", "老周下周到北京。下午五点的车。", "2026-11-10T10:00:00+08:00", "c2")],
            day="2026-11-10")
    (item,) = convert(tmp_path, registry).retractions
    assert targets(item) == [("desk-a-002", "c1"), ("desk-a-001", "r1")]
    assert [version["digests"] for version in item["versions"]] == [me("下午三点的车。"), me("老周下周到上海。", "下午三点的车。")]
    assert [version["kept"] for version in item["versions"]] == [1, 0]


def test_a_correct_deleted_in_the_same_batch_keeps_nothing(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """改正和删掉在同一个后来的包里：改正那条同一批里就删了，旧的那一版一句都不留（复审第 1 条：kept 照这一批最后的样子算）。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1", name="c1"), retract("desk-a-002", "c1", "2026-11-09T10:30:00+08:00")],
            day="2026-11-09")
    report = convert(tmp_path, registry)
    (item,) = report.retractions
    assert item["record_id"] == "c1" and item["versions"][0]["digests"] == me("老周下周到上海。", "下午三点的车。")
    assert all_texts(tmp_path / "out") == []


def test_a_correct_corrected_again_in_the_same_batch_keeps_the_last(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1", name="c1"),
                                            fix("desk-a-002", "c1", "老周下周到上海。下午五点的车。", "2026-11-09T10:30:00+08:00", "c2")],
            day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    assert item["record_id"] == "c1" and item["versions"][0]["digests"] == me("下午三点的车。")


def test_a_correct_deleted_later_in_the_batch_counts_as_a_delete(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """改了、同一批里后来又删了（两回打包落进同一批 feed12：头一回改了，后一回删了，同一页又新写一条）：照删了的算（D500 复审 A），旧的
    那一版整条撤，这一批里新写的还说着的那句记进 moved。原来照改正算，还说着的那句不撤，留在旧包里没人撤，以后挡着同一包里别的批注。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "in", "desk-a-003", [retract("desk-a-002", "c1", "2026-11-09T12:00:00+08:00"),
                                            said("老周下周到上海。另写一句。", "2026-11-09T12:05:00+08:00", record_id="r3")], day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    (version,) = item["versions"]
    assert item["record_id"] == "c1" and version["digests"] == me("老周下周到上海。", "下午三点的车。") and version["kept"] == 0
    assert version["moved"] == me("老周下周到上海。")


def test_a_correct_corrected_again_then_deleted_in_the_batch_counts_as_a_delete(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """改了又改、同一批里最后删了：一路往后都划掉了，也照删了的算（D500 复审 A）。改了又改、最后那版留着的照改正算
    （test_a_correct_corrected_again_in_the_same_batch_keeps_the_last）。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1", name="c1"),
                                            fix("desk-a-002", "c1", "老周下周到上海。下午五点的车。", "2026-11-09T10:30:00+08:00", "c2")],
            day="2026-11-09")
    package(tmp_path / "in", "desk-a-003", [retract("desk-a-002", "c2", "2026-11-09T12:00:00+08:00"),
                                            said("老周下周到上海。另写一句。", "2026-11-09T12:05:00+08:00", record_id="r3")], day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    (version,) = item["versions"]
    assert item["record_id"] == "c1" and version["digests"] == me("老周下周到上海。", "下午三点的车。")
    assert version["moved"] == me("老周下周到上海。")


def test_a_version_dropped_in_its_own_batch_is_skipped_but_followed(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """002、003 当初一批转的：002 那一版（c1）当初就被 003 改掉、没写进包，不写它，可照样往前找到 001。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "refs", "desk-a-003", [fix("desk-a-002", "c1", "老周下周到北京。下午五点的车。", "2026-11-09T12:00:00+08:00", "c2")],
            day="2026-11-09")
    batches(tmp_path, {"desk-a-001": "第一批", "desk-a-002": "第二批", "desk-a-003": "第二批"})
    package(tmp_path / "in", "desk-a-004", [retract("desk-a-003", "c2", at="2026-11-10T10:00:00+08:00")], day="2026-11-10")
    report = convert(tmp_path, registry)
    (item,) = report.retractions
    assert targets(item) == [("desk-a-003", "c2"), ("desk-a-001", "r1")] and report.unresolved == []


def test_without_the_batches_every_package_is_its_own_batch(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "refs", "desk-a-003", [fix("desk-a-002", "c1", "老周下周到北京。下午五点的车。", "2026-11-09T12:00:00+08:00", "c2")],
            day="2026-11-09")
    package(tmp_path / "in", "desk-a-004", [retract("desk-a-003", "c2", at="2026-11-10T10:00:00+08:00")], day="2026-11-10")
    (item,) = convert(tmp_path, registry).retractions
    assert targets(item) == [("desk-a-003", "c2"), ("desk-a-002", "c1"), ("desk-a-001", "r1")]


def test_a_missing_earlier_version_is_reported_with_where(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """链上更早的那一版找不到：找得到的照写，找不到的报出来（带是哪一版）。"""
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "in", "desk-a-003", [retract("desk-a-002", "c1", at="2026-11-10T10:00:00+08:00")], day="2026-11-10")
    report = convert(tmp_path, registry)
    (item,) = report.retractions
    assert targets(item) == [("desk-a-002", "c1")]
    (problem,) = report.unresolved
    assert (problem["reason"], problem["link_package"], problem["link_record"]) == (RETRACT_NOT_FOUND, "desk-a-001", "r1")
    assert report.packages[0].notes.get(NOTE_SUPERSEDES_ELSEWHERE) is None  # 撤回那条自己的目标找到了


def test_a_chain_longer_than_the_limit_is_reported(tmp_path: Path, registry: Registry, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(convert12, "CHAIN_DEPTH", 1)
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "in", "desk-a-003", [retract("desk-a-002", "c1", at="2026-11-10T10:00:00+08:00")], day="2026-11-10")
    report = convert(tmp_path, registry)
    assert targets(report.retractions[0]) == [("desk-a-002", "c1")]
    assert [(one["reason"], one["link_record"]) for one in report.unresolved] == [(RETRACT_CHAIN_TOO_LONG, "r1")]


def test_a_chain_too_long_is_reported_only_the_first_time(tmp_path: Path, registry: Registry,  # noqa: F811
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """链长出上限的那一回报一次（超过上限的头一版就是最早那版）；以后每改一回链又长一版，不再报，退出码不再一回回是 1（复审二第 3 条）。"""
    monkeypatch.setattr(convert12, "CHAIN_DEPTH", 1)
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "refs", "desk-a-002", [fix("desk-a-001", "r1", name="c1")], day="2026-11-09")
    package(tmp_path / "refs", "desk-a-003", [fix("desk-a-002", "c1", "老周下周到北京。下午五点的车。", "2026-11-10T10:00:00+08:00", "c2")],
            day="2026-11-10")
    package(tmp_path / "in", "desk-a-004", [retract("desk-a-003", "c2", at="2026-11-11T10:00:00+08:00")], day="2026-11-11")
    report = convert(tmp_path, registry)
    assert targets(report.retractions[0]) == [("desk-a-003", "c2")] and report.unresolved == []


# ---------- 复审第 2 条：一条撤回指着几条，一条一项 ----------


def test_one_retract_with_two_targets_is_two_items(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    package(tmp_path / "refs", "desk-a-001", [said("老周下周到上海。", record_id="r1"), said("下午三点的车。", record_id="r2")])
    both = said("", "2026-11-09T10:00:00+08:00", record_id="x-both", operation="retract",
                supersedes=[{"package_id": "desk-a-001", "item_id": "r1"}, {"package_id": "desk-a-001", "item_id": "r2"}])
    package(tmp_path / "in", "desk-a-002", [both], day="2026-11-09")
    report = convert(tmp_path, registry)
    assert [(item["record_id"], item["target_record"]) for item in report.retractions] == [("x-both", "r1"), ("x-both", "r2")]


# ---------- 复审第 4 条：这一批里同一个人还说着的——改正不撤（kept）；删了的照挪走撤（moved，D500；跨来源也看） ----------


def test_what_the_owner_wrote_again_in_the_batch_is_withdrawn_as_moved(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """删了重写：删了的那条在旧包里整条撤；新写的那条里还说着的那句记进 moved，照单撤时照 MOVED_CAUSE 撤，不算点名撤回，Bot 以后原样
    复述不挡（复审第 4 条要护住的就是这个）。改正照旧不撤没改的（test_a_correct_keeps_the_sentences_that_did_not_change）。

    原来（复审第 4 条）删了的也减去这一批还说着的，旧包里那一份不撤、留着。D500（第七任 12-20 夜定）改了：主人点的是“删了当撤回”，
    删的那条在旧包里的话就该撤；留着的那一份没人再撤，同一包里别的批注以后删了，照 D496 ② 当成“另一条还写着”先不撤，单子一直在
    _kept 里挪不走。Obsidian 批注同一页每条都带一模一样的标签句，同一回里删一条、又写或改一条就碰上（test_retract_obsidian）。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1"),
                                            said("老周下周到上海。下午四点的车。", "2026-11-09T10:01:00+08:00", record_id="r2")],
            day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    (version,) = item["versions"]
    assert version["digests"] == me("老周下周到上海。", "下午三点的车。") and version["kept"] == 0
    assert version["moved"] == me("老周下周到上海。")


def test_a_correct_still_keeps_what_the_batch_says_again(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """D500 只改删了的：改正把两句都改了，改掉的那句同一批里另一条又说了，照旧算还说着、不撤（kept），也不记 moved。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [fix("desk-a-001", "r1", "老周下周到北京。下午四点的车。"),
                                            said("下午三点的车。", "2026-11-09T10:05:00+08:00", record_id="r2")], day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    (version,) = item["versions"]
    assert item["operation"] == "correct" and version["digests"] == me("老周下周到上海。") and version["kept"] == 1
    assert version["moved"] == []


def test_words_moved_to_another_source_are_withdrawn_as_moved(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """跨来源挪了格（旧格撤回、新格新写）：kept 只算同一个来源（D496），旧格那一份整条撤；新格里还说着的那几句记进 moved，照单撤时
    不算点名撤回，Bot 以后原样复述不挡。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1")], day="2026-11-09")
    package(tmp_path / "in", "books-a-002", [said("下午三点的车。", "2026-11-09T10:05:00+08:00", record_id="b1")], day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    (version,) = item["versions"]
    assert version["digests"] == me("老周下周到上海。", "下午三点的车。") and version["kept"] == 0
    assert version["moved"] == me("下午三点的车。")


def test_someone_else_saying_it_does_not_keep_it(tmp_path: Path, registry: Registry) -> None:  # noqa: F811
    """还说着的是同一个人说的才算：Bot 在这一批里说了同样的话，主人删了的照撤。"""
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1"),
                                            said("下午三点的车。", "2026-11-09T10:01:00+08:00", record_id="b1", role="assistant")],
            day="2026-11-09")
    (item,) = convert(tmp_path, registry).retractions
    assert item["versions"][0]["digests"] == me("老周下周到上海。", "下午三点的车。")


# ---------- 复审第 8 条：一句认不了不拖垮整批 ----------


def test_a_line_it_cannot_read_does_not_stop_the_batch(tmp_path: Path, registry: Registry, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    def broken(*_: object, **__: object) -> object:
        raise Rejected("bad_header", "编的")

    monkeypatch.setattr(convert12, "parse_packet", broken)
    package(tmp_path / "refs", "desk-a-001", [said(LINE, record_id="r1")])
    package(tmp_path / "in", "desk-a-002", [retract("desk-a-001", "r1"), said("今天的话。", "2026-11-09T11:00:00+08:00")],
            day="2026-11-09")
    report = convert(tmp_path, registry)
    assert report.retractions == [] and [one["reason"] for one in report.unresolved] == [RETRACT_UNREADABLE]
    assert all_texts(tmp_path / "out") == ["今天的话。"]
