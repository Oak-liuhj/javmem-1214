"""合并工具（J3.6，D100）第二段：确认卡片和模型的看法（第 8 条：只当参考，按条记账）。卡片上有模型那一行、标着只当参考；
存过的不重调；额度不够不调、照样出卡片；送出去的文字打过码、没有 private 包的句子、没有主人的名字；模型说什么都不会自己合；
格式错两次写“模型没给出看法”；撤回以后存下的看法删掉；提示词钉住。名字和句子都是编的，从头写的。"""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import World
from spotter import SpotModel, extract_into_store
from test_write import day_packet

from javmem.application.governance.entities import find_proposals
from javmem.domain.extraction.merge import entity_id_of, name_key
from javmem.domain.language.lexicon import load_lexicon
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main

TABLE = [
    ("柏廷舟", [("柏廷舟", "人", "柏廷舟")]),
    ("柏松年让柏庭舟", [("柏庭舟", "人", "柏庭舟"), ("柏松年", "人", "柏松年")]),
    ("柏庭舟", [("柏庭舟", "人", "柏庭舟")]),
]
LINES = [
    ("2026-09-01", "我：柏廷舟说保险箱密码：Lk38dhq2，周五换。"),
    ("2026-09-02", "我：周五约柏庭舟对一下报价。"),
    ("2026-09-03", "我：柏松年让柏庭舟下周去看铺面。"),
]
LEXICON_TEXT = "format: javmem-lexicon/2\naliases:\n  - type: 人\n    names: [柏庭舟, 柏廷舟]\n"


@pytest.fixture
def card_world(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[World, Path]:
    owner = tmp_path / "owner.yaml"
    owner.write_text("names: [柏松年]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_OWNER_FILE", str(owner))
    for day, line in LINES:
        world.drop("inbox/desk-bot", day_packet(day, line, domain="[investment]"))
    world.intake()
    extract_into_store(world, SpotModel(TABLE))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0  # 没配别名表：两个写法各建一个
    path = tmp_path / "lexicon.yaml"
    path.write_text(LEXICON_TEXT, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    return world, path


def the_proposal(world: World, path: Path):
    conn = open_ledger(world.settings.library("prod"))
    proposal = next(item for item in find_proposals(conn, load_lexicon(path)) if item.name == "柏庭舟")
    return conn, proposal


def test_the_card_has_the_reference_line_quotes_and_choices(card_world, capsys: pytest.CaptureFixture[str]) -> None:
    world, path = card_world
    conn, proposal = the_proposal(world, path)
    conn.close()
    assert main(["entities", "--library", "prod", "--show", proposal.proposal_id, "--fake"]) == 0
    out = capsys.readouterr().out
    assert f"合并提议 {proposal.proposal_id}" in out and "建议：并成「柏庭舟」（人）" in out
    assert entity_id_of("人", name_key("柏庭舟")) in out
    assert "模型的看法（只当参考，不算数）：拿不准。理由：假模型，没看原话" in out
    assert "周五约柏庭舟对一下报价" in out  # 原话给主人看
    assert "Lk38dhq2" not in out and "[已隐去:密码]" in out  # 漏打的密码不进会话
    assert "选：1 合并，标准名用「柏庭舟」　2 合并，标准名用「柏廷舟」　3 不是同一个　4 先放着" in out
    assert main(["entities", "--library", "prod", "--show", proposal.proposal_id, "--no-model"]) == 0
    assert "没调模型（这次不调）" in capsys.readouterr().out
    assert main(["entities", "--library", "prod", "--show", "P00000000", "--no-model"]) == 1
