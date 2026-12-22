"""隐式不变量（第六节随机那张归这边的）：读了原文、晚点才写的命令，写以前再核一遍撤没撤。

规矩（管理操作笔记“撤回、彻底删除”那几条）：命令读了原文、过一会儿（等模型、等向量服务）才往库里写照它来的东西，从读到写
要么一直拿着撤回也要拿的锁（撤回进不来），要么写以前照账本再核一遍。不然撤回清完以后，它又把撤回了的话写回去。

怎么证（两条命令交错，把另一条放在这一条的每一个缝里）：
- 合并卡片（javmem entities --show，假模型）：等模型的那一刻之前、之中、之后各撤回一次牵涉的那一包（真的 withdraw）；
  假模型照真模型那样在理由里引一句原话。最后账本里合并卡片的看法，不许牵涉撤回了的包、不许带着撤回了的那句话。
  之前、之后两种是对照；之中那一种就是体检 B12，钉成预期失败（INV-R-1，和第 4 块的 INV-4-1 是一个根子：它什么锁都没拿）。
- 抽取（javmem extract --fake）：等模型的那一刻去撤回，撤回拿不到结果库的锁，说忙，什么都不动；抽完再撤回，清干净。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from test_write import day_packet, deliver

from javmem.application.governance.withdraw import withdraw
from javmem.infrastructure.models import llm
from javmem.interfaces.commands.cli import main


def judgments(world: World) -> list[dict[str, object]]:
    path = world.settings.library("prod").db_path
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT proposal_id, packets, sentences, reason FROM merge_judgments")]
    finally:
        conn.close()


def card_with_withdrawal(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str) -> list[str]:
    """test_merging 的小世界（一个人两种写法），合并卡片要模型的看法；撤回放在 when（之前、之中、之后），回违规的几处。"""
    from test_merging import LEXICON_TEXT, LINES, deliver_all, proposal_of

    deliver_all(world)
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text(LEXICON_TEXT, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    proposal = proposal_of(world, path, "柏庭舟")
    day, line = LINES[0]  # 2026-09-01 那一包：“柏廷舟负责资金池”，提议牵涉它
    packet = f"{day}_2330_desk-bot"
    said = line.split("：", 1)[1].rstrip("。")

    def pull() -> None:
        withdraw(world.settings, "prod", packets=[packet])

    real = llm.FakeModel.complete

    def complete(self: llm.FakeModel, system: str, user: str, schema: object, schema_name: str) -> llm.ModelReply:
        reply = real(self, system, user, schema, schema_name)  # type: ignore[arg-type]
        if when == "之中" and said in user:
            pull()  # 等模型的这一会儿，另一边撤回了
        if said in user:  # 真模型的理由常照着原话写
            content = json.loads(reply.content)
            content["reason"] = f"两处都写着：{said}"
            reply = replace(reply, content=json.dumps(content, ensure_ascii=False))
        return reply

    monkeypatch.setattr(llm.FakeModel, "complete", complete)
    if when == "之前":
        pull()
    main(["entities", "--library", "prod", "--show", proposal, "--fake"])
    if when == "之后":
        pull()
    problems = []
    for row in judgments(world):
        if packet in json.loads(str(row["packets"])):
            problems.append(f"合并卡片的看法牵涉撤回了的包 {packet}")
        if said in str(row["reason"]):
            problems.append("合并卡片的看法里带着撤回了的那句话")
    assert world.rows("SELECT withdrawn_at FROM packets WHERE packet_id = ?", packet)[0]["withdrawn_at"], "撤回没做成"
    return problems


@pytest.mark.parametrize("when", ["之前", "之后"])
def test_merge_card_and_a_withdrawal_in_turn(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str) -> None:
    """对照：撤回在看合并卡片之前、之后（一前一后，不交错），账本里不留撤回了的话。"""
    assert not card_with_withdrawal(world, tmp_path, monkeypatch, when)


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="INV-R-1（体检 B12，和 INV-4-1 一个根子）：看合并卡片等模型的时候另一边撤回了那一包，模型照原话写的理由"
                          "照样写进账本，牵涉的包也是撤回了的那一个——合并卡片不拿锁，写以前也不再核。见《隐式不变量-找到的反例》")
def test_merge_card_with_a_withdrawal_while_it_waits(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert not card_with_withdrawal(world, tmp_path, monkeypatch, "之中")


def test_withdrawal_while_extraction_waits_for_the_model_is_refused(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """抽取等模型的时候去撤回：撤回拿不到结果库的锁，说忙，什么都不动（抽取一直拿着结果库的锁）；抽完再撤，清干净。"""
    from javmem.infrastructure.storage.store import StoreBusy

    deliver(world, day_packet("2031-03-07", "我：样品 3 箱今天到了。"))
    packet = "2031-03-07_2330_desk-bot"
    tried: list[str] = []
    real = llm.FakeModel.complete

    def complete(self: llm.FakeModel, system: str, user: str, schema: object, schema_name: str) -> llm.ModelReply:
        try:
            withdraw(world.settings, "prod", packets=[packet])
            tried.append("撤成了")
        except StoreBusy:
            tried.append("忙")
        return real(self, system, user, schema, schema_name)  # type: ignore[arg-type]

    monkeypatch.setattr(llm.FakeModel, "complete", complete)
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert tried and set(tried) == {"忙"}, tried
    assert not world.rows("SELECT 1 FROM packets WHERE packet_id = ? AND withdrawn_at IS NOT NULL", packet)
    monkeypatch.undo()
    withdraw(world.settings, "prod", packets=[packet])
    conn = sqlite3.connect(world.data / "l3" / "l3.db")
    try:
        assert not conn.execute("SELECT 1 FROM windows WHERE window_id LIKE ?", (f"{packet}%",)).fetchall()
    finally:
        conn.close()
