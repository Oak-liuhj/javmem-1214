"""合并卡片上模型的看法（javmem.application.extraction.samecheck_run，额外那一份）：送什么、调一次、存过的、额度、打码。从 tests/test_entities_card.py
原样挪出来（D314 ③ 减肥块 3），samecheck.<搬走的名字> 改成 samecheck_run.<同名>、sendable_of 改从 samecheck_run 拿。样例都是编的。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from test_entities_card import card_world, the_proposal  # noqa: F401  card_world 是 fixture

from javmem.application.extraction import samecheck, samecheck_run
from javmem.application.extraction.samecheck_run import sendable_of
from javmem.application.governance.entities import describe, find_proposals, quotes_of
from javmem.domain.extraction.merge import entity_id_of, name_key
from javmem.domain.governance.redaction import default_patterns
from javmem.domain.language.lexicon import load_lexicon
from javmem.infrastructure.models.llm import FakeModel, ModelReply, Usage
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.usage import TokenLedger


def request_of(conn, proposal, owner_keys=frozenset({name_key("柏松年")})):
    infos = describe(conn, proposal)
    return samecheck_run.build_request(
        proposal.proposal_id, {entity_id: sendable_of(conn, infos[entity_id]) for entity_id in proposal.entities}, default_patterns(), owner_keys
    )


def test_what_is_sent_is_redacted_without_owner_names(card_world) -> None:
    world, path = card_world
    conn, proposal = the_proposal(world, path)
    request = request_of(conn, proposal)
    assert isinstance(request, samecheck_run.JudgeRequest)
    assert "Lk38dhq2" not in request.text and "[已隐去:密码]" in request.text
    assert "柏松年" not in request.text and "主人让柏庭舟" in request.text
    assert "【实体 1】" in request.text and "【实体 2】" in request.text and not request.leftover
    conn.close()


def test_a_name_seen_only_in_private_packets_is_not_sent(card_world) -> None:
    world, path = card_world
    world.execute("UPDATE packets SET privacy = 'private' WHERE packet_id = '2026-09-01_2330_desk-bot'")
    conn, proposal = the_proposal(world, path)
    infos = describe(conn, proposal)
    typo = entity_id_of("人", name_key("柏廷舟"))
    assert sendable_of(conn, infos[typo]) is None
    assert all(quote.sentence_id.startswith("2026-09-0") for quote in quotes_of(conn, typo))  # 卡片上照样给主人看
    assert quotes_of(conn, typo, sendable=True) == []
    assert request_of(conn, proposal) == "有实体的名字只在 private 的包里出现过"
    conn.close()


def test_judgments_are_cached_accounted_and_never_merge(card_world, tmp_path: Path) -> None:
    world, path = card_world
    conn, proposal = the_proposal(world, path)
    request = request_of(conn, proposal)
    ledger = TokenLedger(tmp_path / "tokens.csv")

    def yes(system: str, user: str) -> ModelReply:
        body = {"same": "yes", "reason": "两处都在约人对报价，写法只差一个字（1.1、2.1）"}
        return ModelReply(json.dumps(body, ensure_ascii=False), "stop", Usage(120, 30), "fake-model", 0.0)

    model = FakeModel([yes])
    before = conn.execute("SELECT count(*) FROM entities").fetchone()[0]
    first = samecheck_run.judge(conn, request, model, ledger=ledger, budget=10_000_000)
    assert (first.status, first.same) == (samecheck.OK, "yes") and "只当参考" in first.line()
    again = samecheck_run.judge(conn, request, model, ledger=ledger, budget=10_000_000)
    assert again.status == samecheck.CACHED and len(model.calls) == 1  # 存过的不重调
    rows = list(csv.DictReader((tmp_path / "tokens.csv").open(encoding="utf-8")))
    assert [(row["tag"], row["purpose"], row["window_id"], row["input_tokens"]) for row in rows] == [
        ("javmem-merge", "merge_judgment", proposal.proposal_id, "120")
    ]
    assert conn.execute("SELECT count(*) FROM entities").fetchone()[0] == before  # 模型说是，也不会自己合
    assert proposal.proposal_id in {item.proposal_id for item in find_proposals(conn, load_lexicon(path))}
    system, user = model.calls[0]
    assert "只给人当参考" in system and user == request.text
    conn.close()


def test_no_call_when_the_budget_would_be_exceeded(card_world, tmp_path: Path) -> None:
    world, path = card_world
    conn, proposal = the_proposal(world, path)
    ledger = TokenLedger(tmp_path / "tokens.csv")
    ledger.append({"tag": "javmem", "purpose": "l3_extract", "input_tokens": 9_999_500, "output_tokens": 0})
    model = FakeModel()
    judgment = samecheck_run.judge(conn, request_of(conn, proposal), model, ledger=ledger, budget=10_000_000)
    assert judgment.status == samecheck.BUDGET and model.calls == []
    assert judgment.line() == "模型的看法（只当参考，不算数）：没调模型（额度不够）"
    conn.close()


def test_two_format_errors_give_no_judgment(card_world) -> None:
    world, path = card_world
    conn, proposal = the_proposal(world, path)
    model = FakeModel(["bad_json", "bad_json"])
    judgment = samecheck_run.judge(conn, request_of(conn, proposal), model, ledger=None, budget=None)
    assert judgment.status == samecheck.FAILED and len(model.calls) == 2
    assert judgment.line().startswith("模型的看法（只当参考，不算数）：模型没给出看法")
    assert conn.execute("SELECT count(*) FROM merge_judgments").fetchone()[0] == 0
    conn.close()


def test_withdrawing_a_sent_sentence_forgets_the_judgment(card_world) -> None:
    world, path = card_world
    conn, proposal = the_proposal(world, path)
    samecheck_run.judge(conn, request_of(conn, proposal), FakeModel(), ledger=None, budget=None)
    assert conn.execute("SELECT count(*) FROM merge_judgments").fetchone()[0] == 1
    conn.close()
    assert main(["withdraw", "--library", "prod", "--packet", "2026-09-02_2330_desk-bot"]) == 0
    assert world.rows("SELECT count(*) AS n FROM merge_judgments")[0]["n"] == 0


def test_the_judge_prompt_is_pinned() -> None:
    assert samecheck.judge_fingerprint() == samecheck.JUDGE_PROMPT_SHA256
    assert samecheck_run.parse_judgment('{"same": "no", "reason": "身份对不上"}') == {"same": "no", "reason": "身份对不上"}
    for bad in ('{"same": "maybe", "reason": "x"}', '{"same": "yes"}', '{"same": "yes", "reason": " "}', "不是 JSON"):
        with pytest.raises(samecheck_run.FormatError):
            samecheck_run.parse_judgment(bad)
