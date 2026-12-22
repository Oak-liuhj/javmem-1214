"""账本级可执行不变量检查。

SQLite 外键和 CHECK 约束覆盖了局部结构，但无法覆盖证据与来源包版本的对应关系、待确认状态的完整性等跨表规则。
这个模块只读当前连接，适合在写账事务提交前或巡检中调用。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from javmem.domain.extraction.states import MemoryState, MemoryStatus, PacketState


@dataclass(frozen=True, slots=True)
class LedgerViolation:
    """一条可定位的不变量违规。"""

    code: str
    table: str
    key: str
    detail: str

    def as_text(self) -> str:
        """返回适合日志和异常消息的定位文本。"""

        return f"{self.code} [{self.table}:{self.key}] {self.detail}"


class LedgerInvariantError(RuntimeError):
    """账本在事务提交前未通过不变量检查。"""

    def __init__(self, violations: Iterable[LedgerViolation]) -> None:
        """保存全部违规项，便于调用方展示和测试逐项断言。"""

        self.violations = tuple(violations)
        super().__init__("账本不变量检查失败：" + "；".join(item.as_text() for item in self.violations))


def find_ledger_violations(conn: sqlite3.Connection, *, window_id: str | None = None) -> tuple[LedgerViolation, ...]:
    """检查账本的跨表不变量，返回全部问题而不是遇到第一条就停止。"""

    violations: list[LedgerViolation] = []
    _check_current_packets(conn, violations)
    _check_claim_parents(conn, violations, window_id)
    _check_evidence_sources(conn, violations)
    _check_pending_rows(conn, violations)
    _check_paused_rows(conn, violations)
    return tuple(violations)


def assert_ledger_invariants(conn: sqlite3.Connection, *, window_id: str | None = None) -> None:
    """检查账本并在发现问题时抛出异常。"""

    violations = find_ledger_violations(conn, window_id=window_id)
    if violations:
        raise LedgerInvariantError(violations)


def _check_current_packets(conn: sqlite3.Connection, violations: list[LedgerViolation]) -> None:
    for row in conn.execute(
        "SELECT packet_id, count(*) AS total FROM packets WHERE state = ? GROUP BY packet_id HAVING total > 1",
        (PacketState.CURRENT.value,),
    ):
        violations.append(LedgerViolation("PACKET_CURRENT_UNIQUE", "packets", str(row[0]), f"现行版本 {row[1]} 个"))


def _check_claim_parents(conn: sqlite3.Connection, violations: list[LedgerViolation], window_id: str | None) -> None:
    window_clause = " AND c.window_id = ?" if window_id is not None else ""
    parameters: tuple[object, ...] = (window_id,) if window_id is not None else ()
    for table, parent, key in (("fact_claims", "facts", "fact_id"), ("relation_claims", "relations", "relation_id")):
        rows = conn.execute(
            f"SELECT c.claim_id, c.{key} FROM {table} AS c LEFT JOIN {parent} AS p ON p.{key} = c.{key}"
            f" WHERE p.{key} IS NULL{window_clause}",
            parameters,
        )
        for row in rows:
            violations.append(LedgerViolation("CLAIM_PARENT_MISSING", table, str(row[0]), f"{key}={row[1]} 不存在"))


def _check_evidence_sources(conn: sqlite3.Connection, violations: list[LedgerViolation]) -> None:
    checks = (
        ("evidence", "evidence_id", "fact_id"),
        ("relation_evidence", "evidence_id", "relation_id"),
    )
    for table, id_column, parent_column in checks:
        rows = conn.execute(
            f"SELECT e.{id_column}, e.{parent_column} FROM {table} AS e"
            " LEFT JOIN packets AS p ON p.packet_id = e.packet_id AND p.revision = e.revision"
            " WHERE p.packet_id IS NULL"
        )
        for row in rows:
            violations.append(
                LedgerViolation("EVIDENCE_PACKET_MISSING", table, str(row[0]), f"{parent_column}={row[1]}")
            )


def _check_pending_rows(conn: sqlite3.Connection, violations: list[LedgerViolation]) -> None:
    for table, key in (("facts", "fact_id"), ("relations", "relation_id")):
        rows = conn.execute(
            f"SELECT {key} FROM {table} WHERE status = ? AND (pending_reason IS NULL OR pending_reason = '')",
            (MemoryStatus.PENDING.value,),
        )
        for row in rows:
            violations.append(
                LedgerViolation("PENDING_REASON_REQUIRED", table, str(row[0]), "pending 状态缺少 pending_reason")
            )


def _check_paused_rows(conn: sqlite3.Connection, violations: list[LedgerViolation]) -> None:
    for table, key in (("relations", "relation_id"), ("relation_claims", "claim_id")):
        rows = conn.execute(
            f"SELECT {key} FROM {table} WHERE state <> ? AND pause_condition IS NOT NULL",
            (MemoryState.PAUSED.value,),
        )
        for row in rows:
            violations.append(
                LedgerViolation(
                    "PAUSE_CONDITION_ON_ACTIVE_ROW", table, str(row[0]), "非 paused 状态带有 pause_condition"
                )
            )
