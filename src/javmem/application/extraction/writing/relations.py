"""重算同组关系，按顺序迁移编号、写入证据和清理失效冲突。沿用外层写账事务。"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from javmem.application.extraction import precheck
from javmem.application.extraction.writing.entities import EntityResolver
from javmem.application.extraction.writing.evidence import EvidenceRepository
from javmem.application.extraction.writing.families import RelationFamilies
from javmem.application.extraction.writing.records import WriteStats, ledger_json, placeholders, scope_from_row
from javmem.application.extraction.writing.relation_evidence import proof_order
from javmem.application.extraction.writing.segment_ids import SegmentAssignment, assign_segment_ids
from javmem.domain.extraction.merge import KINSHIP, L5_VERSION, ONE_AT_A_TIME, relation_group_key
from javmem.domain.extraction.soft import rules as soft_rules
from javmem.domain.extraction.timeline import (
    DIRECTIVE_PREFIX,
    SHELL_PREFIX,
    RelationClaimView,
    TimelineSegment,
    claim_order,
    relation_timeline,
)
from javmem.domain.governance.review_policy import KEEP_FROZEN, RESUPPORTED, SAME_TIME
from javmem.shared.runtime.timeutil import parse_aware

_CONFLICT_PAIR_SIZE = 2


def _soft_view(view: RelationClaimView, action: Mapping[str, object]) -> RelationClaimView:
    """照软变化的结论（javmem.domain.extraction.soft.rules.Action.as_dict()）改一处关系说法的样子：暂停的从判的那天停、写上等什么；
    结束的到判的那天；换新的从判的那天开始（L3 写了开始日子的照它）。"""
    raw_at = action.get("at")
    at = raw_at if isinstance(raw_at, str) else None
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


@dataclass(slots=True)
class _Placement:
    organization: str | None
    segment: TimelineSegment
    timeline: list[TimelineSegment]
    assignment: SegmentAssignment


@dataclass(slots=True)
class RelationRewrite:
    """一个关系组的重算状态。编号变更完成后才能替换证据，最后处理冲突。"""

    conn: sqlite3.Connection
    evidence: EvidenceRepository
    entities: EntityResolver
    stats: WriteStats
    frozen_decision: Callable[[str, str], tuple[str, str] | None]
    existing: dict[str, sqlite3.Row] = field(init=False, default_factory=dict)
    templates: dict[str, sqlite3.Row] = field(init=False, default_factory=dict)
    before: dict[str, str] = field(init=False, default_factory=dict)
    by_claim: dict[str, sqlite3.Row] = field(init=False, default_factory=dict)
    views: dict[str, list[RelationClaimView]] = field(init=False, default_factory=dict)
    hidden_shells: dict[str, list[sqlite3.Row]] = field(init=False, default_factory=dict)
    frozen_claims: set[str] = field(init=False, default_factory=set)
    guarded_claims: set[str] = field(init=False, default_factory=set)
    holds: set[str] = field(init=False, default_factory=set)
    finance: set[str] = field(init=False, default_factory=set)
    group_of: dict[str, str] = field(init=False, default_factory=dict)
    partitions: dict[str | None, set[str]] = field(init=False, default_factory=dict)
    held: list[tuple[str, RelationClaimView]] = field(init=False, default_factory=list)
    conflicts: list[tuple[str, str, str]] = field(init=False, default_factory=list)
    relation_ids: dict[int, str] = field(init=False, default_factory=dict)
    known: dict[tuple[str, str], bool] = field(init=False, default_factory=dict)

    @staticmethod
    def _relation_view(row: sqlite3.Row) -> RelationClaimView:
        proofs = json.loads(row["proofs"])
        first = min(proofs, key=proof_order) if proofs else None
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
        )

    @staticmethod
    def _shell_view(row: sqlite3.Row) -> RelationClaimView:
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

    def load(self, identities: set[str]) -> bool:
        """读取旧编号和说法。已撤回的冻结关系只能由后续有效证据恢复。"""
        marks = placeholders(sorted(identities))
        existing = {
            row["relation_id"]: row
            for row in self.conn.execute(
                f"SELECT * FROM relations WHERE identity_key IN ({marks}) ORDER BY relation_id", sorted(identities)
            )
        }
        if not existing:
            return False
        rows = self.conn.execute(
            f"SELECT * FROM relation_claims WHERE identity_key IN ({marks}) ORDER BY claim_id", sorted(identities)
        ).fetchall()
        self.existing = existing
        for row in existing.values():
            self.templates.setdefault(row["identity_key"], row)
        for row in rows:
            claim_id = row["claim_id"]
            self.before[claim_id] = row["relation_id"]
            self.by_claim[claim_id] = row
            self.views.setdefault(row["identity_key"], []).append(self._relation_view(row))
            source = existing[row["relation_id"]]
            if source["frozen"]:
                self._freeze(claim_id, source)
        self._load_shells()
        return True

    def _freeze(self, claim_id: str, row: sqlite3.Row) -> None:
        self.frozen_claims.add(claim_id)
        if row["state"] != "ended" or row["superseded_by"] is not None:
            self.guarded_claims.add(claim_id)

    def _load_shells(self) -> None:
        with_claims = set(self.before.values())
        for row in self.existing.values():  # 没有说法的冻结关系：看得到的放进去走（冲突、接上）；藏着的等下面看接不接上
            if not row["frozen"] or row["relation_id"] in with_claims:
                continue
            if row["withdrawn_at"] is not None:
                self.hidden_shells.setdefault(row["identity_key"], []).append(row)
                continue
            shell = self._shell_view(row)
            self.views.setdefault(row["identity_key"], []).append(shell)
            self._freeze(shell.claim_id, row)

    def apply_soft(
        self, soft: dict[str, str], decided: dict[tuple[str, str], dict[str, object]]
    ) -> tuple[set[str], set[str]]:
        """返回尚需判断的候选和已明确结束的说法。跨关系指令只改变目标状态。"""
        views = self.views
        candidates = set(soft) - self.frozen_claims  # 主人冻结的那几行上的不挡
        forced: set[str] = set()  # 判了结束、放出来的：照判的结束现在这一段（merge.relation_timeline 的 forced）
        for claim_id, sentence in sorted(soft.items()):
            identity = str(self.by_claim[claim_id]["identity_key"])
            record = decided.get((sentence, identity))
            action = record.get("action") if record else None
            if record is None or not isinstance(action, Mapping) or action.get("kind") not in soft_rules.CHANGES:
                continue
            old_identity = str(record.get("old_identity") or identity)
            changed = _soft_view(next(one for one in views[identity] if one.claim_id == claim_id), action)
            if action.get("kind") == soft_rules.REPLACE or old_identity == identity:
                views[identity] = [changed if one.claim_id == claim_id else one for one in views[identity]]
                candidates.discard(claim_id)
                if action.get("kind") == soft_rules.END:
                    forced.add(claim_id)
            elif (
                old_identity in views
            ):  # 暂停、结束的是同一组里别的那一条：给它加一处判出来的（只带状态和那天），这一处照旧挡着
                views[old_identity].append(
                    replace(
                        changed,
                        claim_id=DIRECTIVE_PREFIX + claim_id,
                        valid_from=None,
                        valid_from_precision="unknown",
                        valid_from_basis=None,
                        sentences=(),
                    )
                )
        return candidates, forced

    def partition(self, families: RelationFamilies) -> None:
        """按代表的机构划分互斥范围，确认记录仍按原来的组键查找。"""
        kind = next(iter(self.templates.values()))["relation_type"]
        for identity in sorted(self.views):
            template = self.templates[identity]
            org = template["org_entity_id"]
            if kind == "负责" and org is None:
                org = families.employer(
                    template["subject_entity_id"], template["scope_partitions"], template["scope_sensitive"]
                )
            self.partitions.setdefault(org, set()).add(identity)
            self.group_of[identity] = relation_group_key(
                scope_from_row(template["scope_partitions"], template["scope_sensitive"]),
                kind,
                template["subject_entity_id"],
                template["object_entity_id"],
                org_id=org,
                identity=identity,
            )

    def _plan(self, candidates: set[str], forced: set[str], fixes: set[str]) -> list[_Placement]:
        kind = next(iter(self.templates.values()))["relation_type"]
        kinship_mode = kind == KINSHIP and len(self.views) > 1 and bool(fixes)
        placed: list[tuple[str | None, TimelineSegment, list[TimelineSegment]]] = []
        for org in sorted(self.partitions, key=lambda one: one or ""):
            timeline = relation_timeline(
                {identity: self.views[identity] for identity in sorted(self.partitions[org])},
                one_at_a_time=kind in ONE_AT_A_TIME or kinship_mode,
                frozen_claims=self.frozen_claims,
                guarded_claims=self.guarded_claims,
                candidates=candidates - self.holds,
                holds=self.holds,
                forced=forced,
                finance=self.finance,
                cut_only=set(fixes) if kinship_mode else None,
            )
            placed += [(org, segment, timeline) for segment in timeline]
        assignments = assign_segment_ids(
            [segment for _, segment, _ in placed],
            existing=self.existing,
            hidden_shells=self.hidden_shells,
            views=self.views,
            before=self.before,
        )
        return [_Placement(*placement, assignment) for placement, assignment in zip(placed, assignments, strict=True)]

    def _migrate(self, plan: list[_Placement], now: str) -> tuple[set[str], set[str]]:
        # 先建目标行再移动说法。所有编号确定后再改写冲突和冻结引用。
        after: dict[str, str] = {}
        for item in plan:
            segment, assignment = item.segment, item.assignment
            template = self.templates[segment.identity]
            relation_id = assignment.relation_id
            self.conn.execute(
                "INSERT OR IGNORE INTO relations (relation_id, subject_entity_id, relation_type, object_entity_id, kinship,"
                " org_entity_id, state, status, scope_partitions, scope_sensitive, merge_key, identity_key, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, 'active', 'inferred', ?, ?, ?, ?, ?, ?)",
                (
                    relation_id,
                    template["subject_entity_id"],
                    template["relation_type"],
                    template["object_entity_id"],
                    template["kinship"],
                    template["org_entity_id"],
                    template["scope_partitions"],
                    template["scope_sensitive"],
                    assignment.merge_key,
                    segment.identity,
                    now,
                    now,
                ),
            )
            for claim in segment.members:
                if not claim.pseudo:
                    after[claim.claim_id] = relation_id
        for claim_id, relation_id in sorted(after.items()):
            if self.before[claim_id] != relation_id:
                self.conn.execute(
                    "UPDATE relation_claims SET relation_id = ? WHERE claim_id = ?", (relation_id, claim_id)
                )
        return self._rename(after)

    def _rename(self, after: dict[str, str]) -> tuple[set[str], set[str]]:
        # 说法分散到多行时，冻结和待确认跟随数量最多的一行。平票按编号稳定选择。
        new_ids = set(self.relation_ids.values())
        moves: dict[str, Counter[str]] = {}
        for claim_id, old_id in self.before.items():
            if old_id not in new_ids:
                if old_id not in moves:
                    moves[old_id] = Counter()
                moves[old_id][after[claim_id]] += 1
        renamed = {old_id: max(counts, key=lambda target: (counts[target], target)) for old_id, counts in moves.items()}
        hidden_before = {old_id for old_id, row in self.existing.items() if row["withdrawn_at"] is not None}
        for old_id, new_id in sorted(renamed.items()):
            if self.existing[old_id]["frozen"]:
                self.conn.execute("UPDATE relations SET frozen = 1 WHERE relation_id = ?", (new_id,))
            self.evidence.rename_relation(old_id, new_id)
            if old_id in hidden_before:
                hidden_before.add(new_id)
        return set(renamed), hidden_before

    def _successor(self, item: _Placement) -> tuple[str | None, str | None]:
        # 只补历史或没有新关系的纠正也能结束当前段，不能凭空生成替代编号。
        index = item.segment.superseded_by
        if index is None:
            return None, None
        return self.relation_ids[id(item.timeline[index])], item.segment.superseded_at

    def _write_segment(self, item: _Placement, ambiguous: set[str], hidden_before: set[str], now: str) -> None:
        org, segment, timeline, assignment = item.organization, item.segment, item.timeline, item.assignment
        relation_id = assignment.relation_id
        template = self.templates[segment.identity]
        summary = assignment.summary
        scope = scope_from_row(template["scope_partitions"], template["scope_sensitive"])
        state, valid_to = summary.state, (summary.valid_to, summary.valid_to_precision, summary.valid_to_basis)
        superseded_by = superseded_at = None
        if segment.cut is not None:
            state, valid_to = "ended", segment.cut
            superseded_by, superseded_at = self._successor(item)
        status, reason = summary.status, None
        if segment.pending is not None and segment.conflict_with is not None:
            other = self.relation_ids[id(timeline[segment.conflict_with])]
            if segment.pending == "frozen_conflict":
                decided = self.frozen_decision(other, relation_id)
                if decided is None:
                    status, reason = "pending", "frozen_conflict"
                    self.conflicts.append(("frozen_conflict", other, relation_id))
                elif decided[0] == KEEP_FROZEN and timeline[segment.conflict_with].identity != segment.identity:
                    state, superseded_by, superseded_at = (
                        "ended",
                        other,
                        decided[1],
                    )  # 主人留原值：新的算被冻结的那条替代了
                # 同一条关系、说冻结的那条结束了的：主人留原值，这一段照它自己的（已结束），不算谁替代谁
            elif not self._same_time_decided(relation_id, other):
                status, reason = "pending", "other"  # R12：同一句话里两个（A 或 B），都进待确认
                self.conflicts.append(("same_time", relation_id, other))  # 哪一边都入队，同一对只进一次
        ends = (template["subject_entity_id"], template["object_entity_id"])
        if any(end in ambiguous or self.entities.has_open_ambiguity(end, scope, self.known) for end in ends):
            status, reason = "pending", "ambiguous_entity"
        if segment.held:  # 软变化先挡住的（判了再照结论）、判断 C 拿不准的（等主人）：待确认
            status, reason = "pending", str(segment.pending)
            self.held.append((relation_id, segment.members[0]))
        paused = state == "paused"
        # 亲属的具体说法按比对写法认（大小写不同的是同一条）：存的写法取这一段最早说的那一处，和写的先后无关（审阅第 6 条）
        first_real = min((claim for claim in segment.members if not claim.pseudo), key=claim_order)
        kinship = (
            self.by_claim[first_real.claim_id]["kinship"]
            if template["relation_type"] == KINSHIP
            else template["kinship"]
        )
        fixed = segment.corrected_by if state == "ended" else None  # 被主人纠正掉的（J4.6）：说那一句的时间、那一句
        tiers = self._judgment_tiers(segment)
        self.conn.execute(
            "UPDATE relations SET kinship = ?, valid_from = ?, valid_from_precision = ?, valid_from_basis = ?, valid_to = ?,"
            " valid_to_precision = ?, valid_to_basis = ?, state = ?, pause_condition = ?, paused_at = ?, paused_at_precision = ?,"
            " superseded_by = ?, superseded_at = ?, status = ?, pending_reason = ?, speaker = ?, speaker_role = ?,"
            " attributed_to = ?, as_of = ?, as_of_epoch = ?, notes = ?, extracted_by = ?, rule_version = ?, group_key = ?,"
            " corrected_at = ?, correction_sentence = ?, withdrawn_at = NULL, updated_at = ?,"
            " judged_by = CASE WHEN frozen = 1 THEN 'owner' ELSE ? END WHERE relation_id = ?",
            (
                kinship,
                summary.valid_from,
                summary.valid_from_precision,
                summary.valid_from_basis,
                valid_to[0],
                valid_to[1] if valid_to[0] else "unknown",
                valid_to[2] if valid_to[0] else None,
                state,
                summary.pause_condition if paused else None,
                summary.paused_at if paused else None,
                summary.paused_at_precision if paused and summary.paused_at else "unknown",
                superseded_by,
                superseded_at,
                status,
                reason,
                summary.speaker,
                summary.speaker_role,
                summary.attributed_to,
                summary.as_of,
                summary.as_of_epoch,
                ledger_json(list(summary.notes)),
                summary.extracted_by,
                f"{summary.l4_version} {L5_VERSION}",
                relation_group_key(
                    scope,
                    template["relation_type"],
                    template["subject_entity_id"],
                    template["object_entity_id"],
                    org_id=org,
                    identity=segment.identity,
                ),
                fixed.said_from if fixed is not None else None,
                fixed.correction if fixed is not None else None,
                now,
                precheck.strongest(tiers),
                relation_id,
            ),
        )
        self.evidence.replace_relation_evidence(
            relation_id, [self.by_claim[claim.claim_id] for claim in segment.members if not claim.pseudo], now
        )
        self.evidence.update_relation_provenance(relation_id, stated=summary.status == "verified")
        if relation_id in hidden_before:
            self._close_withdrawal_review(relation_id, now)

    def _close_withdrawal_review(self, relation_id: str, now: str) -> None:
        # 证据都撤回了、藏起来的冻结关系又有了说法：放回来（上面清了 withdrawn_at），那条待确认关掉（和事实一样）
        self.conn.execute(
            "UPDATE review_queue SET decision = ?, decided_at = ?, decided_by = 'auto' WHERE decided_at IS NULL"
            " AND kind = 'other' AND json_extract(claims, '$.relation') = ?",
            (RESUPPORTED, now, relation_id),
        )

    def _judgment_tiers(self, segment: TimelineSegment) -> list[str | None]:
        # 谁认的（J5.3 进图的口子看它）：照这一段的说法，判断 C 拿不准、主人还没说留下的不算，说留下的算主人认的；冻结的是主人
        tiers: list[str | None] = []
        for claim in segment.members:
            member = self.by_claim.get(claim.claim_id) if not claim.pseudo else None
            if member is None:
                continue
            if member["judge_hold"]:
                if claim.claim_id not in self.holds:
                    tiers.append(precheck.BY_OWNER)
                continue
            tiers.append(member["judged_by"])
        return tiers

    def persist(self, candidates: set[str], forced: set[str], fixes: set[str], ambiguous: set[str], now: str) -> None:
        """写入新段，回收无主旧段，最后用新证据生成待确认记录。"""
        plan = self._plan(candidates, forced, fixes)
        self.relation_ids = {id(item.segment): item.assignment.relation_id for item in plan}
        renamed, hidden_before = self._migrate(plan, now)
        for item in plan:
            if any(not claim.pseudo for claim in item.segment.members):
                self._write_segment(item, ambiguous, hidden_before, now)
        new_ids = set(self.relation_ids.values())
        for old_id, row in self.existing.items():
            if old_id in renamed or (old_id not in new_ids and not row["frozen"]):
                self.evidence.forget_relation(old_id)
        self._conflict_reviews(self.conflicts, now)
        if fixes:
            self._remove_resolved_conflicts(new_ids)

    def _remove_resolved_conflicts(self, new_ids: set[str]) -> None:
        # 主人纠正成了 R12（同一句话里两个）那一对里的一个：这一对重算以后不再是“A 或 B”，没处理的那条删掉（第二轮
        # 审阅第 5 条）。只在组里有纠正时看，别的照 J4.4
        live = {ledger_json(sorted((one, other))) for what, one, other in self.conflicts if what == "same_time"}
        for row in self.conn.execute(
            "SELECT review_id, claims FROM review_queue WHERE kind = 'other' AND decided_at IS NULL"
            " AND json_extract(claims, '$.reason') = ?",
            (SAME_TIME,),
        ).fetchall():
            pair = json.loads(row["claims"]).get("relations") or []
            if len(pair) == _CONFLICT_PAIR_SIZE and set(pair) <= new_ids and ledger_json(sorted(pair)) not in live:
                self.conn.execute("DELETE FROM review_queue WHERE review_id = ?", (row["review_id"],))

    def _same_time_decided(self, one: str, other: str) -> bool:
        """同一时刻两个（R12）这一对主人定过两边都留没有（30 天没人管也算）。"""
        pair = ledger_json(sorted((one, other)))
        return (
            self.conn.execute(
                "SELECT 1 FROM review_queue WHERE kind = 'other' AND decided_at IS NOT NULL AND json_extract(claims, '$.reason') = ?"
                " AND json_extract(claims, '$.relations') = json(?) LIMIT 1",
                (SAME_TIME, pair),
            ).fetchone()
            is not None
        )

    def _conflict_reviews(self, conflicts: Sequence[tuple[str, str, str]], now: str) -> None:
        """关系的冲突进待确认（没进过的才进）：和冻结的冲突照事实的写法（{frozen, new}）；同一时刻两个记成 other
        （{relations: [两条], reason: same_time}，主会话定的先用 other，接口文档没有更合适的原因）。"""
        for kind, one, other in conflicts:
            if kind == "frozen_conflict":
                if self.conn.execute(
                    "SELECT 1 FROM review_queue WHERE kind = 'frozen_conflict' AND decided_at IS NULL"
                    " AND json_extract(claims, '$.frozen') = ? AND json_extract(claims, '$.new') = ?",
                    (one, other),
                ).fetchone():
                    continue
                quotes = [
                    row[0]
                    for row in self.conn.execute(
                        "SELECT sentence_id FROM relation_evidence WHERE relation_id = ? ORDER BY evidence_id", (other,)
                    )
                ]
                self.conn.execute(
                    "INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES ('frozen_conflict', ?, ?, ?)",
                    (ledger_json({"frozen": one, "new": other}), ledger_json(quotes), now),
                )
                self.stats.frozen_conflicts += 1
                continue
            pair = sorted((one, other))
            if self.conn.execute(
                "SELECT 1 FROM review_queue WHERE kind = 'other' AND decided_at IS NULL AND json_extract(claims, '$.reason') = ?"
                " AND json_extract(claims, '$.relations') = json(?)",
                (SAME_TIME, ledger_json(pair)),
            ).fetchone():
                continue
            quotes = [
                row[0]
                for row in self.conn.execute(
                    "SELECT sentence_id FROM relation_evidence WHERE relation_id IN (?, ?) ORDER BY evidence_id",
                    tuple(pair),
                )
            ]
            self.conn.execute(
                "INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES ('other', ?, ?, ?)",
                (ledger_json({"relations": pair, "reason": SAME_TIME}), ledger_json(sorted(set(quotes))), now),
            )
