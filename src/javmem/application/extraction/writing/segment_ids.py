"""为重算后的关系分段分配稳定编号。只读账本快照，不提交或变更事务。"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from javmem.domain.extraction.merge import relation_id_of, relation_merge_key
from javmem.domain.extraction.timeline import (
    SHELL_PREFIX,
    RelationClaimView,
    RelationSummary,
    TimelineSegment,
    claim_order,
    summarize_segment,
)


@dataclass(frozen=True, slots=True)
class SegmentAssignment:
    """同一段的持久化编号、合并键和摘要，按输入顺序返回。"""

    relation_id: str
    merge_key: str
    summary: RelationSummary
    owns_frozen_id: bool = False


def _initial_assignment(segment: TimelineSegment, existing: Mapping[str, sqlite3.Row]) -> SegmentAssignment:
    summary = summarize_segment(segment.members, segment.cut[0] if segment.cut else None)
    key = relation_merge_key(segment.identity, summary.anchor)
    shell_ids = [claim.claim_id.removeprefix(SHELL_PREFIX) for claim in segment.members if claim.shell]
    if shell_ids:
        owner = max(shell_ids, key=lambda rid: (existing[rid]["as_of_epoch"] or 0, rid))
        return SegmentAssignment(owner, key, summary, owns_frozen_id=True)
    return SegmentAssignment(relation_id_of(key), key, summary)


def _resumable_id(
    segment: TimelineSegment, hidden: Sequence[sqlite3.Row], claims: Sequence[RelationClaimView]
) -> str | None:
    # 撤回所有证据后，只有未结束的末段能接回被隐藏的冻结关系。
    if segment.closed or any(claim.shell for claim in segment.members):
        return None
    latest = max(
        (row for row in hidden if row["state"] != "ended"),
        key=lambda row: (row["as_of_epoch"] or 0, row["relation_id"]),
        default=None,
    )
    if latest is None:
        return None
    since = int(latest["as_of_epoch"] or 0)
    # 其间明确结束过，再次提及属于新的一段。
    if any(claim.closes and claim.said_from_epoch > since for claim in claims if not claim.shell):
        return None
    return str(latest["relation_id"])


def _restore_hidden(
    assignments: list[SegmentAssignment],
    segments: Sequence[TimelineSegment],
    hidden_shells: Mapping[str, Sequence[sqlite3.Row]],
    views: Mapping[str, Sequence[RelationClaimView]],
) -> None:
    # 同时刻同原句的分段保留输入顺序。此处不使用说法编号打破平局。
    last_by_identity: dict[str, tuple[tuple[object, ...], int]] = {}
    for index, segment in enumerate(segments):
        if segment.identity not in hidden_shells:
            continue
        start = min(map(claim_order, segment.members))
        previous = last_by_identity.get(segment.identity)
        if previous is None or start > previous[0]:
            last_by_identity[segment.identity] = (start, index)
    for identity, (_, index) in last_by_identity.items():
        resumed = _resumable_id(segments[index], hidden_shells[identity], views.get(identity, ()))
        if resumed is not None:
            assignments[index] = replace(assignments[index], relation_id=resumed, owns_frozen_id=True)


def _resolve_collisions(
    assignments: list[SegmentAssignment],
    segments: Sequence[TimelineSegment],
    protected: set[str],
    before: Mapping[str, str],
) -> None:
    # 包重发可能复用句子编号。优先保留冻结关系的编号，再按发言顺序分配。
    priority = sorted(
        range(len(segments)),
        key=lambda index: (not assignments[index].owns_frozen_id, min(map(claim_order, segments[index].members))),
    )
    taken: set[str] = set()
    for index in priority:
        segment = segments[index]
        assignment = assignments[index]
        relation_id = assignment.relation_id
        original_ids = {before.get(claim.claim_id) for claim in segment.members if not claim.pseudo}
        attempt = 0
        # 同一首句可能分出多段。优先保留冻结编号，碰撞时用首条说法与递增序号稳定消歧。
        while relation_id in taken or (
            relation_id in protected and not assignment.owns_frozen_id and relation_id not in original_ids
        ):
            attempt += 1
            first = min((claim for claim in segment.members if not claim.pseudo), key=claim_order)
            anchor = f"{assignment.summary.anchor}\n{first.claim_id}"
            if attempt > 1:
                anchor += f"\n{attempt}"
            key = relation_merge_key(segment.identity, anchor)
            relation_id = relation_id_of(key)
            assignments[index] = replace(assignment, merge_key=key, relation_id=relation_id)
        taken.add(relation_id)


def assign_segment_ids(
    segments: Sequence[TimelineSegment],
    *,
    existing: Mapping[str, sqlite3.Row],
    hidden_shells: Mapping[str, Sequence[sqlite3.Row]],
    views: Mapping[str, Sequence[RelationClaimView]],
    before: Mapping[str, str],
) -> list[SegmentAssignment]:
    """优先复用冻结编号，其他段按身份与首句计算。编号冲突时按发言顺序稳定消歧。"""
    assignments = [_initial_assignment(segment, existing) for segment in segments]
    if hidden_shells:
        _restore_hidden(assignments, segments, hidden_shells, views)
    protected = {rid for rid, row in existing.items() if row["frozen"] or row["withdrawn_at"] is not None}
    _resolve_collisions(assignments, segments, protected, before)
    return assignments
