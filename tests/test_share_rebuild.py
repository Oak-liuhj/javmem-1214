"""点名共享第 6 步（H3.4）：整本重建、备份恢复、删除演练都带上共享。

- 整本重建：javmem review --export 带着共享清单；新账本收包时小包照样只进原文层，--import 照清单重写（不调模型），编号照旧，
  待确认照搬；小包没收进新账本的记成没写完，--resume 照清单重投；
- 恢复备份：备份以后才收回的，照撤回清单再撤一遍，共享清单跟着记成收回了；
- 删除演练：原条所在的包撤回、彻底删除，共享的那条跟着清，演练照样过。
名字、句子都是编的。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from helpers import World
from share_world import BOOKS, DESK, SHARE_PACKET_ID, build, extract, fact_of
from test_share_fact import ask, ids, share
from test_write import write

from javmem.application.governance import share as sharing
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.withdraw import export_records, withdraw
from javmem.application.query.tools import memory_search
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

DESK_ID = "2026-12-08_2330_desk-bot"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return build(tmp_path / "old", monkeypatch)


def rebuilt(old: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, with_share_packet: bool = True) -> World:
    """整本重建：新的数据目录，照归档里的包重新收（共享的小包也在归档里）、写账。配置照旧。"""
    data = tmp_path / "new" / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    new = World(data.resolve(), Settings.from_env()).at(old.settings.now())
    new.drop("inbox/desk-bot", DESK)
    new.drop("inbox/books-bot", BOOKS)
    if with_share_packet:
        archived = next((old.data / "archive").rglob(f"{SHARE_PACKET_ID}.md"))
        new.drop("inbox/owner-share", archived.read_bytes(), name=archived.name)
    new.intake()
    write(new, extract).close()
    return new


def test_rebuild_carries_the_share_over(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = share(world, fact_of(world, "工作单位", "business"))
    exported = export_decisions(world.settings, "prod")
    assert [one["share_id"] for one in exported["shares"]] == [1]  # type: ignore[index]
    new = rebuilt(world, tmp_path, monkeypatch)
    packet = new.packet_row(SHARE_PACKET_ID)
    assert packet is not None and packet["extraction"] == "skipped"  # 重建时小包照样只进原文层
    before = ask(new, "general-bot", memory_search, {"query": "示例物流"})
    assert [item["kind"] for item in before["items"]] == ["raw"]  # type: ignore[union-attr]  # 导回以前只有原文层那一句

    done = import_decisions(new.settings, "prod", exported)
    assert done.shares == [1] and done.shares_pending == []
    assert "shares" in done.to_dict()
    (row,) = new.rows("SELECT state, item_id, origin_id FROM shares")
    assert row["state"] == "active" and row["item_id"] == report.item_id  # 同一个名字、同一个范围：编号一样
    assert row["origin_id"] == fact_of(new, "工作单位", "business")
    assert ids(ask(new, "general-bot", memory_search, {"query": "示例物流"})) == [report.item_id]


def test_rebuild_without_the_share_packet_resumes_from_the_list(world: World, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    exported = export_decisions(world.settings, "prod")
    new = rebuilt(world, tmp_path, monkeypatch, with_share_packet=False)
    done = import_decisions(new.settings, "prod", exported)
    assert done.shares_pending == [1]
    assert new.rows("SELECT state FROM shares")[0][0] == "pending"
    assert sharing.resume(new.settings, "prod") == [1]  # 照清单重投（同一个包号、同一句话）
    assert ask(new, "general-bot", memory_search, {"query": "示例物流"})["result"] == "hit"


def test_rebuild_keeps_a_hidden_share_and_its_review(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    share(world, fact_of(world, "工作单位", "business"))
    withdraw(world.settings, "prod", packets=[DESK_ID])
    exported = export_decisions(world.settings, "prod")
    records = export_records(world.settings, "prod")
    data = tmp_path / "new" / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    new = World(data.resolve(), Settings.from_env()).at(world.settings.now())
    assert main(["init"]) == 0
    withdraw(new.settings, "prod", records=records)  # 整本重建：撤回记录先导进来，再收包
    new.drop("inbox/books-bot", BOOKS)
    new.intake()
    write(new, extract).close()
    done = import_decisions(new.settings, "prod", exported)
    assert done.shares == [1]
    assert new.rows("SELECT state FROM shares")[0][0] == "hidden"
    (review,) = new.rows("SELECT kind, claims, decided_at FROM review_queue WHERE kind = 'other'")
    assert json.loads(review["claims"])["reason"] == "share_origin_withdrawn" and review["decided_at"] is None


def test_restore_reapplies_an_undo_done_after_the_backup(world: World, tmp_path: Path) -> None:
    """恢复备份：备份那时共享着，备份以后收回了。恢复出来的账本照最新的撤回清单再撤一遍，共享清单跟着记成收回了。"""
    share(world, fact_of(world, "工作单位", "business"))
    ledger = world.data / "ledger" / "prod.db"
    copy = tmp_path / "backup-prod.db"
    shutil.copy2(ledger, copy)  # 备份那一刻的账本（这里没有 -wal：每个命令关的时候都并回去了）
    sharing.undo_share(world.settings, "prod", 1)
    records = export_records(world.settings, "prod")
    for sidecar in (ledger.with_name(ledger.name + "-wal"), ledger.with_name(ledger.name + "-shm")):
        sidecar.unlink(missing_ok=True)
    shutil.copy2(copy, ledger)  # 恢复
    assert world.rows("SELECT state FROM shares")[0][0] == "active"
    withdraw(world.settings, "prod", records=records)  # restore-check 照撤回清单再撤一遍
    assert world.rows("SELECT state FROM shares")[0][0] == "undone"
    assert ask(world, "general-bot", memory_search, {"query": "示例物流"})["result"] == "none"


def test_delete_drill_passes_with_a_share(world: World, tmp_path: Path) -> None:
    """删除演练：撤回、彻底删除原条所在的包；共享的那条跟着藏起来、跟着彻底删除，逐层查、逐字节搜都过。"""
    share(world, fact_of(world, "工作单位", "business"))
    target = tmp_path / "drill"
    code = main(["drill", "delete", "--from", str(world.data), "--to", str(target), "--library", "prod",
                 "--packet", DESK_ID, "--purge"])
    result = json.loads((target / "drill-delete.json").read_text(encoding="utf-8"))
    bad = {stage: {name: layer["bad"] for name, layer in layers.items() if layer["bad"]}
           for stage, layers in result["stages"].items()}
    assert code == 0, bad
    copied = target / "data"
    assert copied.is_dir()
    blob = (copied / "ledger" / "prod.db").read_bytes()
    assert "示例物流上班".encode() not in blob
