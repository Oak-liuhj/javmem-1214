"""J5.3 进图前检查（javmem.application.extraction.precheck，D178、D22）：设置、事实问什么、两档怎么判、财务投资判不了的转人工、写账（挡下的进
隔离表、转人工的写成待确认、不参加新旧、谁认的）、主人在待确认里定、留痕和 javmem audit、进图的口子、账本视图、打分、命令行。
例子都是编的；写账那几条把判的结论直接写在 FactCheck 上（和 precheck_run.apply 填的一样的样子），不调模型。"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from test_graph import assert_matches_ledger, connect_graph, run_sync
from test_reljudge import FAKE_LLM, scripted, two_relations
from test_write import day_packet, deliver, facts, l3_fact, write

import javmem.interfaces.extraction.extract as cli
from javmem.application.extraction import precheck, reljudge
from javmem.application.extraction.precheck import FACT_PROMPT_SHA256, LOCAL_NO_ANSWER, PrecheckGate, PrecheckSettings
from javmem.application.extraction.reljudge import CASCADE, FAKE_LOCAL_NAME, LOCAL, FakeLocal, JudgeSpec
from javmem.application.extraction.verify import L4_VERSION, Checked, FactCheck, Finding
from javmem.application.governance.review import remind
from javmem.domain.extraction.window import Window
from javmem.infrastructure.graph.gate import AdmitAll, GateItem, Verdict
from javmem.infrastructure.models.llm import FakeModel
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError

LOCAL_FACTS = JudgeSpec(LOCAL, FAKE_LOCAL_NAME, 0.1, version="f1")
CASCADE_FACTS = JudgeSpec(CASCADE, FAKE_LOCAL_NAME, 0.2, 0.8, FAKE_LLM, version="f1")
STRICT = frozenset({"finance", "investment"})


# ---------- 设置 ----------


def test_off_unless_on_and_on_needs_judge_c() -> None:
    assert PrecheckSettings.from_env({}) is None
    assert PrecheckSettings.from_env({"JAVMEM_PRECHECK": "off"}) is None
    with pytest.raises(ConfigError):
        PrecheckSettings.from_env({"JAVMEM_PRECHECK": "yes"})
    with pytest.raises(ConfigError):  # 开了却没配判断 C
        PrecheckSettings.from_env({"JAVMEM_PRECHECK": "on"})
    local = PrecheckSettings.from_env({"JAVMEM_PRECHECK": "on", "JAVMEM_JUDGE_MODE": "local"})
    assert local is not None and (local.low, local.high, local.strict) == (0.1, None, STRICT)
    cascade = PrecheckSettings.from_env({"JAVMEM_PRECHECK": " ON ", "JAVMEM_JUDGE_MODE": "local+llm", "JAVMEM_JUDGE_LOW": "0.3",
                                         "JAVMEM_PRECHECK_HIGH": "0.9", "JAVMEM_STRICT_PARTITIONS": "finance"})
    assert cascade is not None and (cascade.low, cascade.high, cascade.strict) == (0.3, 0.9, frozenset({"finance"}))
    spec = cascade.spec(FAKE_LLM)
    assert (spec.version, spec.token()) == ("f1", f"f1,local+llm,qwen3.8-27b,0.3,0.9,{FAKE_LLM}")
    for bad in ({"JAVMEM_PRECHECK_HIGH": "0.8"}, {"JAVMEM_PRECHECK_LOW": "1"}):  # luna 线只有一条线
        with pytest.raises(ConfigError):
            PrecheckSettings.from_env({"JAVMEM_PRECHECK": "on", "JAVMEM_JUDGE_MODE": "local", **bad})
    with pytest.raises(ConfigError):
        PrecheckSettings.from_env({"JAVMEM_PRECHECK": "on", "JAVMEM_JUDGE_MODE": "local+llm", "JAVMEM_PRECHECK_LOW": "0.9",
                                   "JAVMEM_PRECHECK_HIGH": "0.5"})
    assert precheck.enabled({"JAVMEM_PRECHECK": "On"}) and not precheck.enabled({})


def test_checked_by_carries_the_fact_spec_and_splits_back() -> None:
    judge = JudgeSpec(LOCAL, FAKE_LOCAL_NAME, 0.1)
    text = precheck.checked_by(None, judge, LOCAL_FACTS)
    assert text == f"{L4_VERSION} c1,local,{FAKE_LOCAL_NAME},0.1 f1,local,{FAKE_LOCAL_NAME},0.1"
    assert precheck.split_checked_by(text) == (L4_VERSION, judge, LOCAL_FACTS)
    assert precheck.split_checked_by(precheck.checked_by(None, judge, None)) == (L4_VERSION, judge, None)
    assert precheck.split_checked_by(L4_VERSION) == (L4_VERSION, None, None)
    cascade = precheck.checked_by(None, JudgeSpec(CASCADE, FAKE_LOCAL_NAME, 0.2, 0.8, FAKE_LLM), CASCADE_FACTS)
    assert precheck.split_checked_by(cascade)[2] == CASCADE_FACTS
    with pytest.raises(ValueError):
        precheck.split_checked_by(f"{L4_VERSION} c1,local,{FAKE_LOCAL_NAME},0.1 f9,local,{FAKE_LOCAL_NAME},0.1")


def test_prompt_is_pinned_and_differs_from_judge_c() -> None:
    assert precheck.fact_fingerprint() == FACT_PROMPT_SHA256
    assert precheck.load_fact_prompt() != reljudge.load_judge_prompt()
    assert "事实" in precheck.LOCAL_ASK and "是 或 否" in precheck.LOCAL_ASK


# ---------- 写账 ----------


def ship(window: Window) -> dict[str, object]:
    found = []
    for line in window.targets:
        for value in ("11-15", "11-20"):
            if value in line.text:
                found.append(l3_fact(window, line.text.rstrip("。"), f"越南那批订单 {value} 出货",
                                     subject="e1", attribute="出货日期", value=value))
    return {"entities": [{"key": "e1", "mention": "越南那批订单", "name": "越南那批订单", "type": "订单或合同"}], "facts": found}


def judged(code_of: Callable[[FactCheck], str | None], by: str = "local"):  # type: ignore[no-untyped-def]
    """把过了规则的事实都记成进图前检查判的（precheck_run.apply 那样）：code_of 给原因（None 是留下），判的经过一档本机。"""

    def order(items: list[Checked]) -> list[Checked]:
        out = []
        for item in items:
            if item.check is None:
                out.append(item)
                continue
            found = []
            for fact in item.check.facts:
                if not fact.passed:
                    found.append(fact)
                    continue
                code = code_of(fact)
                info = {"version": "f1", "mode": "local", "by": None if code else by, "verdict": "supported",
                        "steps": [{"tier": "local", "model": FAKE_LOCAL_NAME, "p": 0.5, "answer": "是", "verdict": "supported"}],
                        "context": [proof.sentence_id for proof in fact.proofs]}
                found.append(replace(fact, failures=[Finding("C", code)] if code else [], judge=info))
            out.append(replace(item, check=replace(item.check, facts=found)))
        return out

    return order


def value_code(table: dict[str, str]) -> Callable[[FactCheck], str | None]:
    return lambda fact: table.get(str(fact.raw.get("value")))


def test_a_held_fact_waits_for_the_owner_and_the_trail_shows_each_step(world: World, monkeypatch: pytest.MonkeyPatch,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship, order=judged(value_code({"11-15": "llm_unsure"}))).close()
    (row,) = world.rows("SELECT fact_id, status, pending_reason, judged_by FROM facts")
    assert (row["status"], row["pending_reason"], row["judged_by"]) == ("pending", "manual_review", None)
    (claim,) = world.rows("SELECT claim_id, judge_hold, judged_by FROM fact_claims")
    assert (claim["judge_hold"], claim["judged_by"]) == ("llm_unsure", None)
    assert world.rows("SELECT count(*) AS n FROM quarantine WHERE item_kind = 'fact'")[0]["n"] == 0
    (review,) = world.rows("SELECT review_id, kind, claims FROM review_queue")
    claims = json.loads(review["claims"])
    assert (review["kind"], claims["item"], claims["fact"], claims["claim"], claims["reason"]) == (
        "manual_review", "fact", row["fact_id"], claim["claim_id"], "C:llm_unsure")
    kinds = sorted((one["check_kind"], one["tier"], one["trusted"]) for one in world.rows("SELECT * FROM audit_log"))
    assert kinds == [("fact_judge", "judge", "supported"), ("precheck", "rule", "hold")]
    assert main(["review", "--library", "prod"]) == 0
    assert "转人工的那一处：越南那批订单 11-15 出货" in capsys.readouterr().out
    assert main(["review", "--library", "prod", "--decide", str(review["review_id"]), "--keep", "new"]) == 0  # 主人说留下
    (row,) = world.rows("SELECT status, pending_reason, judged_by FROM facts")
    assert (row["status"], row["pending_reason"], row["judged_by"]) == ("verified", None, "owner")
    owner = world.rows("SELECT trusted, judge FROM audit_log WHERE tier = 'owner'")
    assert [(one["trusted"], one["judge"]) for one in owner] == [("keep", "owner")]
    capsys.readouterr()
    assert main(["audit", "--library", "prod", "--item", claim["claim_id"]]) == 0
    out = capsys.readouterr().out
    assert "事实的判断：判断模型（本机）" in out and "进图前检查：规则" in out and "进图前检查：主人" in out


def test_a_held_newer_value_does_not_replace_the_current_one(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"), day_packet("2026-11-03", "我：越南那批订单改到 11-20 出货。"))
    conn = write(world, ship, order=judged(value_code({"11-20": "llm_failed"})))
    old, new = facts(conn)
    conn.close()
    assert (old["value"], old["superseded_by"], old["status"], old["judged_by"]) == ("11-15", None, "verified", "local")
    assert (new["value"], new["status"], new["pending_reason"]) == ("11-20", "pending", "manual_review")
    review = world.rows("SELECT review_id FROM review_queue")[0]["review_id"]
    assert main(["review", "--library", "prod", "--decide", str(review), "--keep", "new"]) == 0
    old, new = facts(open_ledger(world.settings.library("prod")))
    assert old["superseded_by"] == new["fact_id"] and new["status"] == "verified"


def test_dropping_a_held_fact_sends_it_to_quarantine_on_rewrite(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    order = judged(value_code({"11-15": "llm_unsure"}))
    write(world, ship, order=order).close()
    review = world.rows("SELECT review_id FROM review_queue")[0]["review_id"]
    assert main(["review", "--library", "prod", "--decide", str(review), "--drop"]) == 0
    assert world.rows("SELECT count(*) AS n FROM facts")[0]["n"] == 0
    world.execute("UPDATE packets SET extraction = 'queued'")  # 重抽、换了核的方式：窗口重写
    write(world, ship, order=order).close()
    assert world.rows("SELECT count(*) AS n FROM facts")[0]["n"] == 0
    (held,) = world.rows("SELECT reason, rule_id, payload FROM quarantine WHERE item_kind = 'fact'")
    assert (held["reason"], held["rule_id"]) == ("C:llm_unsure", "C")
    assert json.loads(held["payload"])["judge"]["version"] == "f1"
    assert [one["decision"] for one in world.rows("SELECT decision FROM review_queue")] == ["drop"]
    assert world.rows("SELECT trusted FROM audit_log WHERE tier = 'owner'")[0]["trusted"] == "drop"


def test_a_held_fact_left_alone_for_30_days_stays_held(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship, order=judged(value_code({"11-15": LOCAL_NO_ANSWER}))).close()
    review = world.rows("SELECT review_id FROM review_queue")[0]["review_id"]
    world.execute("UPDATE review_queue SET created_at = '2026-01-01T00:00:00+08:00'")
    assert remind(world.settings, "prod", force=True).expired == [review]
    (row,) = world.rows("SELECT status, pending_reason FROM facts")
    assert (row["status"], row["pending_reason"]) == ("pending", "manual_review")
    (trail,) = world.rows("SELECT tier, judge, trusted FROM audit_log WHERE judge = '30 天没人管'")
    assert (trail["tier"], trail["trusted"]) == ("rule", "hidden")
    assert world.rows("SELECT judge FROM audit_log WHERE trusted = 'hold'")[0]["judge"] == "D22 财务投资"


def test_the_owners_decision_on_a_held_fact_survives_a_rebuild(world: World, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """整本重建：导出待确认（javmem review --export），新账本照 J5.3 重写，再导回：主人定过“留下”的照搬，不再挡住。"""
    from javmem.application.governance.decisions import export_decisions, import_decisions
    from javmem.shared.runtime.config import Settings

    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    packet = day_packet("2026-11-01", "我：越南那批订单 11-15 出货。")
    order = judged(value_code({"11-15": "llm_unsure"}))
    deliver(world, packet)
    write(world, ship, order=order).close()
    review = world.rows("SELECT review_id FROM review_queue")[0]["review_id"]
    assert main(["review", "--library", "prod", "--decide", str(review), "--keep", "new"]) == 0
    exported = export_decisions(world.settings, "prod")
    data = tmp_path / "rebuilt"
    data.mkdir()
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(data))
    rebuilt = World(data.resolve(), Settings.from_env())
    deliver(rebuilt, packet)
    write(rebuilt, ship, order=order).close()
    assert rebuilt.rows("SELECT status FROM facts")[0]["status"] == "pending"  # 新账本写账时又挡住了
    import_decisions(rebuilt.settings, "prod", exported)
    (row,) = rebuilt.rows("SELECT status, pending_reason, judged_by FROM facts")
    assert (row["status"], row["pending_reason"], row["judged_by"]) == ("verified", None, "owner")
    assert [one["decision"] for one in rebuilt.rows("SELECT decision FROM review_queue")] == ["keep_new"]


def test_withdrawing_the_held_sentence_clears_the_fact_and_its_open_review(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from javmem.application.governance.withdraw import withdraw

    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship, order=judged(value_code({"11-15": "llm_unsure"}))).close()
    assert world.rows("SELECT count(*) AS n FROM review_queue WHERE decided_at IS NULL")[0]["n"] == 1
    sentence = json.loads(world.rows("SELECT claims FROM review_queue")[0]["claims"])["sentence"]
    withdraw(world.settings, "prod", sentences=[sentence])
    assert world.rows("SELECT count(*) AS n FROM facts")[0]["n"] == 0
    assert world.rows("SELECT count(*) AS n FROM review_queue WHERE decided_at IS NULL")[0]["n"] == 0


def test_the_merging_tool_reads_the_fact_spec_back() -> None:
    import sqlite3

    from javmem.application.governance.merging import MergeError, _written_by

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE fact_claims (window_id TEXT, extracted_by TEXT, l4_version TEXT)")
    judge = JudgeSpec(CASCADE, FAKE_LOCAL_NAME, 0.2, 0.8, FAKE_LLM)
    conn.execute("INSERT INTO fact_claims VALUES ('w1', ?, ?)", (f"l3-v17 {FAKE_LLM}", precheck.checked_by(None, judge, CASCADE_FACTS)))
    written = _written_by(conn, {"w1"})
    assert (written.judge, written.facts, written.recheck) == (judge, CASCADE_FACTS, None)
    conn.execute("UPDATE fact_claims SET l4_version = ?", (precheck.checked_by(None, judge, None) + " f9,local,x,0.1",))
    with pytest.raises(MergeError, match="进图前检查"):
        _written_by(conn, {"w1"})


def test_a_blocked_fact_is_quarantined_with_its_judgment(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship, order=judged(value_code({"11-15": "local_unsupported"}))).close()
    assert world.rows("SELECT count(*) AS n FROM facts")[0]["n"] == 0
    (row,) = world.rows("SELECT reason, rule_id, payload FROM quarantine WHERE item_kind = 'fact'")
    payload = json.loads(row["payload"])
    assert (row["reason"], row["rule_id"]) == ("C:local_unsupported", "C")
    assert payload["judge"]["context"] and payload["proofs"][0]["sentence_id"] in payload["judge"]["context"]
    assert world.rows("SELECT count(*) AS n FROM review_queue")[0]["n"] == 0


def test_frozen_facts_count_as_the_owners(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship, order=judged(lambda fact: None, by="llm")).close()
    fact_id = world.rows("SELECT fact_id, judged_by FROM facts")[0]
    assert fact_id["judged_by"] == "llm"
    assert main(["freeze", "--library", "prod", "--fact", fact_id["fact_id"]]) == 0
    assert world.rows("SELECT judged_by FROM facts")[0]["judged_by"] == "owner"
    assert main(["freeze", "--library", "prod", "--fact", fact_id["fact_id"], "--undo"]) == 0
    assert world.rows("SELECT judged_by FROM facts")[0]["judged_by"] == "llm"


def test_off_writes_nothing_new(world: World) -> None:
    """没开（JAVMEM_PRECHECK 不配）：说法、事实上谁认的都是空的，没有留痕、待确认（和以前一字不差）。"""
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship).close()
    assert [tuple(row) for row in world.rows("SELECT judge_hold, judged_by FROM fact_claims")] == [(None, None)]
    assert world.rows("SELECT judged_by FROM facts")[0]["judged_by"] is None
    assert world.rows("SELECT count(*) AS n FROM audit_log")[0]["n"] == 0


# ---------- 进图的口子、账本视图、打分 ----------


def test_the_gate_admits_only_what_someone_checked(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"), day_packet("2026-11-03", "我：越南那批订单改到 11-20 出货。"))
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    conn = write(world, ship, order=judged(lambda fact: None))
    ids = [row["fact_id"] for row in facts(conn)]
    conn.execute("UPDATE facts SET judged_by = NULL WHERE fact_id = ?", (ids[0],))  # 没检查过的（开 J5.3 以前写的）
    items = [GateItem("fact", one, ("business",), (), {}, "x") for one in ids] + [GateItem("relation", "R0", (), (), {}, "y")]
    result = PrecheckGate().admit(conn, "prod", items)
    conn.close()
    assert result.verdicts[("fact", ids[0])] is Verdict.HOLD and result.reasons[("fact", ids[0])] == precheck.UNCHECKED
    assert result.verdicts[("fact", ids[1])] is Verdict.ADMIT
    assert result.verdicts[("relation", "R0")] is Verdict.HOLD  # 账本里没有的不放
    assert isinstance(precheck.gate({}), AdmitAll) and isinstance(precheck.gate({"JAVMEM_PRECHECK": "on"}), PrecheckGate)


def test_sync_leaves_held_and_unchecked_facts_out_and_the_owner_brings_them_in(world: World,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship).close()  # 没开 J5.3 写的：没检查过
    graph = connect_graph(world)
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    report = run_sync(world, graph, gate=precheck.gate())
    assert list(graph.iter_items("fact")) == [] and report.gate.held == {precheck.UNCHECKED: 1}
    assert "挡了 1 条（unchecked 1）" in report.text()
    deliver(world, day_packet("2026-11-03", "我：越南那批订单改到 11-20 出货。"))
    world.execute("UPDATE packets SET extraction = 'queued'")
    world.execute("UPDATE fact_claims SET l4_version = 'l4-v6'")  # 以前的核的方式写的：窗口重写（整本照 J5.3 重写）
    write(world, ship, order=judged(value_code({"11-20": "llm_unsure"}))).close()
    run_sync(world, graph, gate=precheck.gate(), mode="all")
    assert [item["props"]["value"] for item in graph.iter_items("fact")] == ["11-15"]  # 转人工的不进图
    assert_matches_ledger(world, graph, gate=precheck.gate())
    review = world.rows("SELECT review_id FROM review_queue")[0]["review_id"]
    assert main(["review", "--library", "prod", "--decide", str(review), "--keep", "new"]) == 0
    run_sync(world, graph, gate=precheck.gate())
    assert sorted(item["props"]["value"] for item in graph.iter_items("fact")) == ["11-15", "11-20"]
    assert_matches_ledger(world, graph, gate=precheck.gate())


def test_the_ledger_view_uses_the_same_condition(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from javmem.application.query.view import LedgerView

    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship).close()  # 没检查过
    conn = open_ledger(world.settings.library("prod"))
    try:
        def shown() -> int:
            from javmem.domain.governance.access import Identity
            identity = Identity("owner", "prod", None, None)
            view = LedgerView(conn, identity, world.settings, as_of=world.settings.now())
            conditions, params = view.fact_conditions("f")
            return conn.execute(f"SELECT count(*) FROM facts AS f WHERE {' AND '.join(conditions)}", params).fetchone()[0]

        assert shown() == 1
        monkeypatch.setenv("JAVMEM_PRECHECK", "on")
        assert shown() == 0  # 开了：没检查过的不给
        conn.execute("UPDATE facts SET status = 'pending', pending_reason = 'manual_review'")
        assert shown() == 1  # 待确认的照接口文档 4.3 给（标着还没定）
    finally:
        conn.close()


def test_scoring_skips_held_facts_until_the_owner_keeps_them(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from javmem.evaluation.scoring.results import side_from_result

    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    deliver(world, day_packet("2026-11-01", "我：越南那批订单 11-15 出货。"))
    write(world, ship, order=judged(value_code({"11-15": "llm_unsure"}))).close()
    side, _ = side_from_result(world.data, ["2026-11-01_2330_desk-bot"], library="prod")
    assert side.facts == {}
    review = world.rows("SELECT review_id FROM review_queue")[0]["review_id"]
    assert main(["review", "--library", "prod", "--decide", str(review), "--keep", "new"]) == 0
    side, _ = side_from_result(world.data, ["2026-11-01_2330_desk-bot"], library="prod")
    assert len(side.facts) == 1


# ---------- 命令行 ----------


def one_fact(user: str) -> list[dict[str, object]]:
    ref = next(line.split(" ", 1)[0] for line in user.splitlines() if line[:1] == "T" and "海港银行" in line)
    return [{"text": "X1 票据放在海港银行", "subject": None, "attribute": None, "value": None, "occurred_at": None,
             "time_precision": "unknown", "certainty": "stated", "speaker": "", "entities": [],
             "evidence": [{"ref": ref, "quote": "X1 票据放在海港银行"}]}]


def test_cli_extract_judges_facts_after_c_and_write_follows(world: World, monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    deliver(world, day_packet("2026-11-01", "我：X1 票据放在海港银行。", "desk-bot：X2 也在东岸证券。"))
    monkeypatch.setenv("JAVMEM_JUDGE_MODE", "local")
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")

    def respond(system, user):  # type: ignore[no-untyped-def]
        reply = scripted(two_relations).script[0](system, user)  # type: ignore[operator]
        body = json.loads(reply.content)
        body["facts"] = one_fact(user)
        return replace(reply, content=json.dumps(body, ensure_ascii=False))

    monkeypatch.setattr(cli, "FakeModel", lambda: FakeModel([respond] * 5))
    local = FakeLocal([0.95, 0.95, 0.02])  # 两条关系留下，那条事实挡下
    monkeypatch.setattr(cli.reljudge, "FakeLocal", lambda: local)
    assert main(["extract", "--library", "prod", "--fake", "--dry-run"]) == 0
    assert f"事实的判断（f1,local,{FAKE_LOCAL_NAME},0.1）" in capsys.readouterr().out
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    out = capsys.readouterr().out
    assert "事实的判断这次：要判的事实 1 条" in out and "挡下 1（local_unsupported 1）" in out
    assert len(local.calls) == 3 and local.calls[2][1].startswith("【事实】")
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    (row,) = world.rows("SELECT reason, rule_id FROM quarantine WHERE item_kind = 'fact'")
    assert (row["reason"], row["rule_id"]) == ("C:local_unsupported", "C")
    assert {row["judged_by"] for row in world.rows("SELECT judged_by FROM relations")} == {"local"}
    checked = {row["l4_version"] for row in world.rows("SELECT l4_version FROM relation_claims")}
    assert checked == {precheck.checked_by(None, JudgeSpec(LOCAL, FAKE_LOCAL_NAME, 0.1), LOCAL_FACTS)}
    assert main(["verify", "--library", "prod", "--fake"]) == 0
    assert "事实的判断（f1" in capsys.readouterr().out
    assert main(["audit", "--library", "prod", "--summary"]) == 0
    assert "fact_judge / fact / judge / unsupported：1" in capsys.readouterr().out


def test_cli_precheck_with_recheck_or_without_judge_c_is_a_setting_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(world, day_packet("2026-11-01", "我：X1 票据放在海港银行。"))
    monkeypatch.setenv("JAVMEM_PRECHECK", "on")
    assert main(["extract", "--library", "prod", "--fake"]) == 2  # 没配判断 C
    monkeypatch.setenv("JAVMEM_JUDGE_MODE", "local")
    assert main(["extract", "--library", "prod", "--fake", "--recheck"]) == 2  # 和 G7 复核不一起开
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings", "--recheck"]) == 2
    assert not (world.data / "l3" / "l3.db").exists()


def test_cli_audit_says_when_nothing_is_found(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    deliver(world, day_packet("2026-11-01", "我：X1 票据放在海港银行。"))
    assert main(["audit", "--library", "prod", "--item", "F0000"]) == 1
    assert main(["audit", "--library", "prod", "--item", "x#y#3"]) == 1
    assert main(["audit", "--library", "prod", "--packet", "no-such-packet"]) == 1
    assert main(["audit", "--library", "prod", "--item", "a", "--packet", "b"]) == 2
