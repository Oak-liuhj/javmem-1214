"""抽取边界对象、状态转换和账本不变量的回归测试。"""

from __future__ import annotations

import pytest

from javmem.domain.extraction.contracts import ExtractionPayload
from javmem.domain.extraction.states import (
    ExtractionState,
    MemoryState,
    StateTransitionError,
    ensure_extraction_transition,
    ensure_memory_transition,
)
from javmem.infrastructure.storage.ledger import connect, migrate
from javmem.infrastructure.storage.ledger.invariants import (
    LedgerInvariantError,
    assert_ledger_invariants,
    find_ledger_violations,
)


def test_state_transitions_accept_idempotency_and_reject_invalid_edges() -> None:
    ensure_extraction_transition(ExtractionState.DONE.value, ExtractionState.DONE)
    ensure_memory_transition(MemoryState.PAUSED.value, MemoryState.ENDED)

    with pytest.raises(StateTransitionError):
        ensure_extraction_transition(ExtractionState.DONE.value, ExtractionState.RUNNING)


def test_extraction_payload_validates_window_and_keeps_mapping_compatibility() -> None:
    payload = ExtractionPayload.from_mapping(
        {"window_id": "window-1", "entities": [], "facts": [{"text": "事实"}], "relations": []},
        expected_window_id="window-1",
    )

    assert payload.window_id == "window-1"
    assert payload["facts"] == [{"text": "事实"}]
    assert payload.as_dict()["facts"] == [{"text": "事实"}]

    with pytest.raises(ValueError, match="窗口编号不匹配"):
        ExtractionPayload.from_mapping({"window_id": "window-2"}, expected_window_id="window-1")


def test_ledger_invariants_report_pending_rows_without_a_reason(tmp_path) -> None:
    conn = connect(tmp_path / "ledger.db")
    try:
        migrate(conn)
        conn.execute(
            "INSERT INTO facts (fact_id, content, status, scope_partitions, created_at, updated_at)"
            " VALUES ('F-test', '测试事实', 'pending', '[]', '2026-12-18T00:00:00+08:00', '2026-12-18T00:00:00+08:00')"
        )

        violations = find_ledger_violations(conn)
        assert [(item.code, item.key) for item in violations] == [("PENDING_REASON_REQUIRED", "F-test")]
        with pytest.raises(LedgerInvariantError):
            assert_ledger_invariants(conn)

        conn.execute("UPDATE facts SET pending_reason = 'manual_review' WHERE fact_id = 'F-test'")
        assert_ledger_invariants(conn)
    finally:
        conn.close()
