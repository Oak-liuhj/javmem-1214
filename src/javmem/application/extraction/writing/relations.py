"""将账本关系、冻结占位和软变化裁决转换为时间线输入。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from types import MappingProxyType

from javmem.application.extraction.writing.relation_evidence import proof_order
from javmem.domain.extraction.merge import (
    SHELL_PREFIX,
    RelationClaimView,
)
from javmem.domain.extraction.soft import rules as soft_rules
from javmem.domain.extraction.timeline import Place
from javmem.domain.intake.packet.model import ORIGIN_SAID, ROLE_OWNER
from javmem.shared.runtime.timeutil import parse_aware


def relation_view(
    row: sqlite3.Row,
    said_by: Mapping[tuple[str, int], tuple[str | None, str | None, str | None]] = MappingProxyType({}),
) -> RelationClaimView:
    """一处说法照 relation_claims 读出来的样子。said_by 给了的另认是不是主人说的、是不是全是外部内容（origin 不知道的不算）。"""
    proofs = json.loads(row["proofs"])
    told = [said_by.get((str(proof["sentence_id"]), int(proof["revision"])), (None, None, None)) for proof in proofs]
    first = min(proofs, key=proof_order) if proofs else None
    letter = told[proofs.index(first)][2] if first is not None else None
    said = parse_aware(str(first["said_at"])) if first is not None else parse_aware(str(row["said_from"]))
    return RelationClaimView(
        claim_id=row["claim_id"],
        state=row["state"],
        valid_from=row["valid_from"],
        valid_from_precision=row["valid_from_precision"],
        valid_from_basis=row["valid_from_basis"],
        valid_to=row["valid_to"],
        valid_to_precision=row["valid_to_precision"],
        valid_to_basis=row["valid_to_basis"],
        status=row["status"],
        speaker=row["speaker"],
        speaker_role=row["speaker_role"],
        attributed_to=row["attributed_to"],
        said_from=row["said_from"],
        said_from_epoch=row["said_from_epoch"],
        said_to=row["said_to"],
        said_to_epoch=row["said_to_epoch"],
        anchor=str(first["sentence_id"]) if first is not None else str(row["claim_id"]),
        said_day=said.date()
        if said is not None
        else datetime.fromtimestamp(row["said_from_epoch"], timezone.utc).date(),
        notes=tuple(json.loads(row["notes"])),
        extracted_by=row["extracted_by"],
        l4_version=row["l4_version"],
        paused_at=row["paused_at"],
        paused_at_precision=row["paused_at_precision"],
        pause_condition=row["pause_condition"],
        sentences=tuple(dict.fromkeys(str(proof["sentence_id"]) for proof in proofs)),
        correction=row["correction"],
        owner=any(origin == ORIGIN_SAID and role == ROLE_OWNER for origin, role, _ in told),
        external=bool(told) and all(origin is not None and origin != ORIGIN_SAID for origin, _, _ in told),
        place=claim_place(first) if first is not None and letter is None else None,
    )


def shell_view(row: sqlite3.Row) -> RelationClaimView:
    """没有说法的冻结关系当一处“说法”放进组里走一遍：说的时间是它最后一次被说的时候，各列照它自己的。"""
    said = parse_aware(str(row["as_of"])) if row["as_of"] else None
    moment = int(row["as_of_epoch"] or 0)
    return RelationClaimView(
        claim_id=SHELL_PREFIX + str(row["relation_id"]),
        state=row["state"],
        valid_from=row["valid_from"],
        valid_from_precision=row["valid_from_precision"],
        valid_from_basis=row["valid_from_basis"],
        valid_to=row["valid_to"],
        valid_to_precision=row["valid_to_precision"],
        valid_to_basis=row["valid_to_basis"],
        status=row["status"] if row["status"] in ("verified", "inferred") else "inferred",
        speaker=row["speaker"] or "",
        speaker_role=row["speaker_role"] or "other",
        attributed_to=row["attributed_to"],
        said_from=str(row["as_of"] or ""),
        said_from_epoch=moment,
        said_to=str(row["as_of"] or ""),
        said_to_epoch=moment,
        anchor=str(row["relation_id"]),
        said_day=said.date() if said is not None else datetime.fromtimestamp(moment, timezone.utc).date(),
        paused_at=row["paused_at"],
        paused_at_precision=row["paused_at_precision"],
        pause_condition=row["pause_condition"],
    )


def soft_view(view: RelationClaimView, action: Mapping[str, object]) -> RelationClaimView:
    """照软变化的结论（javmem.domain.extraction.soft.rules.Action.as_dict()）改一处关系说法的样子：暂停的从判的那天停、写上等什么；
    结束的到判的那天；换新的从判的那天开始（L3 写了开始日子的照它）。"""
    value = action.get("at")
    at = value if isinstance(value, str) else None
    precision = str(action.get("precision") or "unknown") if at else "unknown"
    if action.get("kind") == soft_rules.PAUSE:
        condition = action.get("condition")
        return replace(
            view,
            state="paused",
            paused_at=at,
            paused_at_precision=precision,
            pause_condition=str(condition) if condition else view.pause_condition,
        )
    if action.get("kind") == soft_rules.END:
        return replace(
            view,
            state="ended",
            valid_to=at or view.valid_to,
            valid_to_precision=precision if at else view.valid_to_precision,
        )
    if view.valid_from is None and at:
        return replace(view, valid_from=at, valid_from_precision=precision)
    return view


def claim_place(proof: Mapping[str, object]) -> Place | None:
    """证据那一句在哪一条消息里（包号、小节、行）。附件、邮件头的没有。"""
    position = proof.get("position")
    section, line = (position.get("section"), position.get("line")) if isinstance(position, Mapping) else (None, None)
    return (str(proof["packet_id"]), section, line) if isinstance(section, int) and isinstance(line, int) else None
