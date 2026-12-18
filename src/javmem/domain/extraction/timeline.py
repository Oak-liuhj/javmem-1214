"""按发言时间重建关系历史。只计算时间段与冲突，不读写账本。"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from javmem.domain.extraction.evidence import parse_occurred
from javmem.shared.runtime.timeutil import MAX_DAY, MAX_MONTH, MONTHS_PER_QUARTER, shift_month

_MANUAL_REVIEW = "manual_review"
_SOFT_CHANGE = "soft_change"
_FROZEN_CONFLICT = "frozen_conflict"
_SIMULTANEOUS = "other"

_PRECISION_RANK = {"minute": 5, "day": 4, "month": 3, "quarter": 2, "year": 1, "unknown": 0}
SHELL_PREFIX = "~"  # 走一遍时没有说法的冻结关系当一处“说法”放进去，编号是 ~ 加关系编号
DIRECTIVE_PREFIX = (
    "!"  # 软变化判了暂停、结束的是同一组里别的那一条：照判的给它加一处“说法”（不存），编号是 ! 加挡住的那一处
)


def date_bounds(value: str | None) -> tuple[date, date] | None:
    """一个日子（ISO 写法，可能只到月、季、年）最早、最晚可能是哪一天。没写、认不出的是 None。"""
    parsed = parse_occurred(value) if value else None
    if parsed is None:
        return None
    try:
        if parsed.precision in ("minute", "day"):
            day = date(parsed.year, parsed.month or 1, parsed.day or 1)
            return day, day
        if parsed.precision in ("month", "quarter"):
            if parsed.precision == "quarter":
                first_month = ((parsed.quarter or 1) - 1) * MONTHS_PER_QUARTER + 1
                months = MONTHS_PER_QUARTER
            else:
                first_month = parsed.month or 1
                months = 1
            first = date(parsed.year, first_month, 1)
            next_year, next_month = shift_month(parsed.year, first_month, months)
            return first, date(next_year, next_month, 1) - timedelta(days=1)
        return date(parsed.year, 1, 1), date(parsed.year, MAX_MONTH, MAX_DAY)
    except ValueError:
        return None


@dataclass(frozen=True)
class RelationClaimView:
    """算关系用的一处说法，从 relation_claims 读出来的。anchor 是它最早那一句证据的句子编号，said_day 是那一句说话那天。
    paused_at 是这一处说的暂停那天（只有暂停的才有）。"""

    claim_id: str
    state: str  # active、paused、ended
    valid_from: str | None
    valid_from_precision: str
    valid_from_basis: str | None
    valid_to: str | None
    valid_to_precision: str
    valid_to_basis: str | None
    status: str  # verified、inferred
    speaker: str
    speaker_role: str
    attributed_to: str | None
    said_from: str
    said_from_epoch: int
    said_to: str
    said_to_epoch: int
    anchor: str
    said_day: date
    notes: tuple[str, ...] = ()
    extracted_by: str = ""
    l4_version: str = ""
    paused_at: str | None = None
    paused_at_precision: str = "unknown"
    pause_condition: str | None = None
    sentences: tuple[str, ...] = ()  # 这一处说法的证据句（同一句话里两个的 R12 按它认）
    correction: str | None = (
        None  # 主人在纠正（J4.6）：带纠正词的那一句的编号（javmem.domain.governance.correct），不是的是 None
    )

    @property
    def start(self) -> date | None:
        """按原文精度取最早可能生效日。"""
        bounds = date_bounds(self.valid_from)
        return bounds[0] if bounds else None

    @property
    def end(self) -> date | None:
        """按原文精度取最晚可能结束日。"""
        bounds = date_bounds(self.valid_to)
        return bounds[1] if bounds else None

    @property
    def closes(self) -> bool:
        """这一处说的是这一段已经结束了：标了已结束，或者结束日子最晚也在说这句话那天或以前（还没到的到期日不算）。"""
        if self.state == "ended":
            return True
        end = self.end
        return end is not None and end <= self.said_day

    @property
    def shell(self) -> bool:
        """没有说法的冻结关系放进来的那一处（不是真的说法）。"""
        return self.claim_id.startswith(SHELL_PREFIX)

    @property
    def pseudo(self) -> bool:
        """不是真的说法：没有说法的冻结关系放进来的那一处、软变化判出来加给旧的那一处。"""
        return self.claim_id[:1] in (SHELL_PREFIX, DIRECTIVE_PREFIX)


def claim_order(claim: RelationClaimView) -> tuple[int, str, str]:
    """按发言时间、原句和说法编号稳定排序，写账与时间线共用同一顺序。"""
    return (claim.said_from_epoch, claim.anchor, claim.claim_id)


@dataclass
class TimelineSegment:
    """走一遍以后的一段。superseded_by 是顶掉它的那一段在列表里的下标；cut 是被顶掉时的结束日子
    （写法、精度、basis：新的那段没写开始日子的，取说那句话那天、记成 approx）。"""

    identity: str
    members: list[RelationClaimView] = field(default_factory=list)
    closed: bool = False
    end: date | None = None  # 它自己写的结束（最晚可能那天）
    start: date | None = None
    start_text: str | None = None
    start_precision: str = "unknown"
    superseded_by: int | None = None
    superseded_at: str | None = None
    cut: tuple[str | None, str, str | None] | None = None  # 写法是 None 的：被主人纠正掉，哪天结束的不知道（J4.6）
    pending: str | None = None  # other：同一时刻两个（R12）；frozen_conflict：正管着的冻结着，或者说冻结着的结束了
    conflict_with: int | None = None
    frozen: bool = False
    guarded: bool = False  # 段里有冻结着、没结束的那一行原来的说法：不被别人说的结束结束掉
    held: bool = False  # 软变化的候选先挡住的那一处，自己一段（J4.4 第 4 段）
    corrected_by: RelationClaimView | None = None  # 这一段是被主人纠正掉的（J4.6）：结束它、顶掉它的那一处纠正

    def take_start(self, claim: RelationClaimView) -> None:
        """取最早生效日，同一天优先使用更精确的说法。"""
        start = claim.start
        if start is None:
            return
        rank = _PRECISION_RANK.get(claim.valid_from_precision, 0)
        if (
            self.start is None
            or start < self.start
            or (start == self.start and rank > _PRECISION_RANK.get(self.start_precision, 0))
        ):
            self.start, self.start_text, self.start_precision = start, claim.valid_from, claim.valid_from_precision


def _cut(segment: TimelineSegment, claim: RelationClaimView, index: int) -> None:
    """正管着的这一段被新开的那一段（下标 index，从 claim 起）顶掉：结束日子取新的那段的开始日子，没写的取说这句话那天、
    记成“约”（R37、5.10；卡 1 的 approx）。主人纠正的（J4.6，主人 11-17 第 1 题 A）：说“不对”的那天不是换的那天，
    原话没写哪天就空着，这一段记着是被这一处纠正掉的。"""
    segment.closed = True
    before_start = (
        claim.correction is not None
        and claim.start is not None
        and segment.start is not None
        and claim.start < segment.start
    )  # 纠正写的那天比这一段的开始还早：不写出结束早于开始的一段（第一轮审阅第 1 条）
    if claim.start is not None and not before_start:
        segment.cut = (str(claim.valid_from), claim.valid_from_precision, None)
    elif claim.correction is not None:
        segment.cut = (None, "unknown", None)
    else:
        segment.cut = (claim.said_day.isoformat(), "day", "approx")
    segment.superseded_by, segment.superseded_at = index, claim.said_from
    if claim.correction is not None:
        segment.corrected_by = claim


def _written_end(segment: TimelineSegment, claim: RelationClaimView) -> tuple[str | None, str, str | None]:
    """主人纠正时原话写了旧的哪天结束（“宓春生 10 月就不管了”）：照原话；没写、比这一段的开始还早的，空着。"""
    if claim.valid_to is None or (claim.end is not None and segment.start is not None and claim.end < segment.start):
        return (None, "unknown", None)
    return (claim.valid_to, claim.valid_to_precision, claim.valid_to_basis)


def _end_date(segment: TimelineSegment) -> date | None:
    """一段结束的那天：它自己写的，或者被顶掉的那天。"""
    if segment.end is not None:
        return segment.end
    bounds = date_bounds(segment.cut[0]) if segment.cut is not None else None
    return bounds[1] if bounds else None


def _written_ends(segment: TimelineSegment) -> set[str]:
    """一段结束日子的写法（又说了一遍那一段的结束，写法一样才认，K25 审阅）：被顶掉的是顶掉那天（记成“约”的、纠正掉
    日子空着的不算），自己写了结束的是写那天的那几处说法的写法。"""
    if segment.cut is not None:
        return {segment.cut[0]} if segment.cut[0] is not None and segment.cut[2] != "approx" else set()
    stop = _end_date(segment)
    return {
        str(member.valid_to)
        for member in segment.members
        if member.closes and member.valid_to is not None and member.end == stop
    }


def _same_correction(one: RelationClaimView, other: RelationClaimView) -> bool:
    """两处是主人同一次纠正说的：有同一句证据，或者是同一句纠正词（同一条消息里分两句说的，第二轮审阅第 7 条）。"""
    return bool(set(one.sentences) & set(other.sentences)) or (
        one.correction is not None and one.correction == other.correction
    )


def _is_backfill(claim: RelationClaimView, others: Sequence[TimelineSegment]) -> bool:
    """未标为纠正且开始日早于所有现任的记录，只补历史。"""
    start = claim.start
    return (
        claim.correction is None
        and start is not None
        and bool(others)
        and all(segment.start is not None and start < segment.start for segment in others)
    )


@dataclass(kw_only=True, slots=True)
class _RelationTimeline:
    """一次重建使用一个实例。下标指向创建顺序，全部处理完才转换为展示顺序。"""

    exclusive: bool
    frozen: Collection[str]
    guarded: Collection[str]
    soft_candidates: Collection[str]
    review_holds: Collection[str]
    forced_ends: Collection[str]
    financial_corrections: Collection[str]
    replacement_claims: Collection[str] | None
    segments: list[TimelineSegment] = field(default_factory=list, init=False)
    current: dict[str, int] = field(default_factory=dict, init=False)
    holders: list[int] = field(default_factory=list, init=False)
    evidence: dict[str, set[str]] = field(default_factory=dict, init=False)
    standing_evidence: dict[str, set[str]] = field(default_factory=dict, init=False)

    def build(self, members: Mapping[str, Sequence[RelationClaimView]]) -> list[TimelineSegment]:
        """先索引所有证据，确保同一句话的冲突判断不受事件遍历顺序影响。"""
        events = sorted(
            ((identity, claim) for identity, claims in members.items() for claim in claims),
            key=lambda item: (item[1].said_from_epoch, not item[1].shell, *claim_order(item[1])[1:], item[0]),
        )
        for identity, claim in events:
            self.evidence.setdefault(identity, set()).update(claim.sentences)
            if not claim.closes:
                self.standing_evidence.setdefault(identity, set()).update(claim.sentences)
        for identity, claim in events:
            self._apply(identity, claim)
        return self._ordered_segments()

    def _may_replace(self, claim: RelationClaimView) -> bool:
        return self.exclusive and (self.replacement_claims is None or claim.claim_id in self.replacement_claims)

    def _apply(self, identity: str, claim: RelationClaimView) -> None:
        active = self.current.get(identity)
        if claim.claim_id.startswith(DIRECTIVE_PREFIX) and (active is None or self.segments[active].guarded):
            return
        reason = self._review_reason(identity, claim, active)
        if reason is not None:
            # 待复核证据单独成段，不改变在任关系，也不继承冻结状态。
            held = TimelineSegment(identity, closed=True, pending=reason, held=True)
            held.members.append(claim)
            held.take_start(claim)
            self.segments.append(held)
        elif claim.closes:
            self._close(identity, claim, active)
        else:
            self._open_or_extend(identity, claim, active)

    def _review_reason(self, identity: str, claim: RelationClaimView, active: int | None) -> str | None:
        if claim.claim_id in self.review_holds:
            return _MANUAL_REVIEW
        soft = claim.claim_id in self.soft_candidates
        if not soft and claim.claim_id not in self.financial_corrections:
            return None
        if not self._alters_history(identity, claim, active):
            return None
        if soft:
            return _SOFT_CHANGE
        # 冻结冲突优先，同一财务纠正不重复生成复核任务。
        if active is not None:
            segment = self.segments[active]
            if segment.guarded and (claim.closes or claim.state != segment.members[-1].state):
                return None
        if not claim.closes and self._may_replace(claim):
            if any(self.segments[i].guarded for i in self.holders if self.segments[i].identity != identity):
                return None
        return _MANUAL_REVIEW

    def _alters_history(self, identity: str, claim: RelationClaimView, active: int | None) -> bool:
        def earlier(segment: TimelineSegment) -> bool:
            return min(member.said_from_epoch for member in segment.members) < claim.said_from_epoch

        prior = [segment for segment in self.segments if not segment.held and earlier(segment)]
        if not prior:
            return False
        if claim.closes:
            return (
                active is not None
                and earlier(self.segments[active])
                and self._closed_segment(identity, claim.start) is None
                and (claim.correction is not None or not self._before_current(claim.end, active))
            )
        if claim.claim_id not in self.guarded and self._closed_segment(identity, claim.start) is not None:
            return False
        others = [
            self.segments[i]
            for i in self.holders
            if self.segments[i].identity != identity and earlier(self.segments[i])
        ]
        if active is not None:
            segment = self.segments[active]
            if earlier(segment) and claim.state != segment.members[-1].state:
                return True
            return (
                claim.correction is not None and self._may_replace(claim) and any(not other.frozen for other in others)
            )
        return any(segment.identity == identity for segment in prior) or (
            self._may_replace(claim) and bool(others) and not _is_backfill(claim, others)
        )

    def _before_current(self, end: date | None, active: int | None) -> bool:
        start = self.segments[active].start if active is not None else None
        return start is not None and end is not None and end < start

    def _join(self, segment: TimelineSegment, claim: RelationClaimView) -> None:
        segment.members.append(claim)
        segment.frozen |= claim.claim_id in self.frozen
        segment.guarded |= claim.claim_id in self.guarded

    def _closed_segment(self, identity: str, start: date | None) -> int | None:
        if start is None:
            return None
        for index, segment in enumerate(self.segments):
            if segment.identity == identity and segment.closed and not segment.held:
                end = _end_date(segment)
                if end is not None and start <= end:
                    return index
        return None

    def _earlier_stint(self, identity: str, end: date | None, active: int | None) -> TimelineSegment | None:
        if end is None:
            return None
        for index in reversed(range(len(self.segments))):
            segment = self.segments[index]
            if index != active and segment.identity == identity and segment.closed and not segment.held:
                if segment.start is None or segment.start <= end:
                    return segment
        return None

    def _close(self, identity: str, claim: RelationClaimView, active: int | None) -> None:
        forced = claim.claim_id in self.forced_ends or claim.claim_id.startswith(DIRECTIVE_PREFIX)
        historical = None if forced else self._closed_segment(identity, claim.start)
        if historical is not None:
            self._join(self.segments[historical], claim)
            return
        predates_active = self._before_current(claim.end, active)
        if claim.correction is not None and predates_active:
            previous = self._earlier_stint(identity, claim.end, active)
            if previous is not None:
                self._join(previous, claim)
                previous.cut = _written_end(previous, claim)
                previous.end = claim.end
                previous.corrected_by = claim
                return
        if active is not None and (forced or claim.correction is not None or not predates_active):
            self._close_active(identity, claim, active, predates_active)
            return
        self._attach_historical_end(identity, claim, active, forced)

    def _close_active(self, identity: str, claim: RelationClaimView, active: int, predates_active: bool) -> None:
        segment = self.segments[active]
        if segment.guarded and claim.claim_id not in self.guarded:
            conflict = TimelineSegment(
                identity, closed=True, end=claim.end, pending=_FROZEN_CONFLICT, conflict_with=active
            )
            self._join(conflict, claim)
            conflict.take_start(claim)
            self.segments.append(conflict)
            return
        self._join(segment, claim)
        segment.take_start(claim)
        segment.closed = True
        segment.end = claim.end
        if claim.correction is not None:
            segment.corrected_by = claim
            if predates_active:
                # 纠正撤销了原安排，避免产生结束日在开始日之前的时间段。
                segment.cut, segment.end = (None, "unknown", None), None
        del self.current[identity]
        if active in self.holders:
            self.holders.remove(active)

    def _attach_historical_end(self, identity: str, claim: RelationClaimView, active: int | None, forced: bool) -> None:
        if active is None and self._join_correction(identity, claim):
            return
        if claim.claim_id not in self.guarded and not forced and claim.start is None and claim.valid_to is not None:
            for segment in reversed(self.segments):
                if segment.identity != identity or not segment.closed or segment.held or segment.frozen:
                    continue
                if claim.valid_to in _written_ends(segment):
                    self._join(segment, claim)
                    return
        historical = TimelineSegment(identity, closed=True, end=claim.end)
        self._join(historical, claim)
        historical.take_start(claim)
        self.segments.append(historical)

    def _join_correction(self, identity: str, claim: RelationClaimView) -> bool:
        for segment in reversed(self.segments):
            correction = segment.corrected_by
            if segment.identity != identity or correction is None or correction.correction is None:
                continue
            if _same_correction(claim, correction):
                self._join(segment, claim)
                if claim.valid_to is not None:
                    segment.cut = _written_end(segment, claim)
                return True
        return False

    def _open_or_extend(self, identity: str, claim: RelationClaimView, active: int | None) -> None:
        historical = None if claim.claim_id in self.guarded else self._closed_segment(identity, claim.start)
        if historical is not None:
            self._join(self.segments[historical], claim)
            return
        if active is not None:
            segment = self.segments[active]
            self._join(segment, claim)
            segment.take_start(claim)
            if claim.correction is not None and self._may_replace(claim):
                self._correct_other_holders(active, claim)
            return
        index = len(self.segments)
        new = TimelineSegment(identity)
        self._join(new, claim)
        new.take_start(claim)
        self.segments.append(new)
        self.current[identity] = index
        if not self.exclusive:
            return
        if claim.correction is not None:
            self._link_corrected_segments(index, claim)
        self._resolve_holders(index, claim)

    def _correct_other_holders(self, active: int, claim: RelationClaimView) -> None:
        current = self.segments[active]
        corrected: set[int] = set()
        evidence = set(claim.sentences)
        for index in self.holders:
            other = self.segments[index]
            if other.identity == current.identity or other.frozen or other.pending == _FROZEN_CONFLICT:
                continue
            if any(evidence.intersection(member.sentences) for member in other.members):
                continue
            self._replace(index, claim, active)
            corrected.add(index)
            if other.pending == _SIMULTANEOUS:
                other.pending = other.conflict_with = None
        self.holders = [index for index in self.holders if index not in corrected]
        if current.pending == _SIMULTANEOUS and current.conflict_with in corrected:
            current.pending = current.conflict_with = None

    def _replace(self, previous: int, claim: RelationClaimView, index: int) -> None:
        segment = self.segments[previous]
        _cut(segment, claim, index)
        self.current.pop(segment.identity, None)

    def _link_corrected_segments(self, index: int, claim: RelationClaimView) -> None:
        for segment in self.segments[:index]:
            correction = segment.corrected_by
            if (
                segment.identity == self.segments[index].identity
                or not segment.closed
                or segment.superseded_by is not None
            ):
                continue
            if correction is not None and correction.closes and _same_correction(correction, claim):
                segment.superseded_by, segment.superseded_at = index, claim.said_from
                segment.cut = segment.cut or _written_end(segment, correction)

    def _resolve_holders(self, index: int, claim: RelationClaimView) -> None:
        new = self.segments[index]
        others = [i for i in self.holders if self.segments[i].identity != new.identity]
        if not others or not self._may_replace(claim):
            self.holders.append(index)
            return
        if not new.frozen:
            if self._mark_simultaneous(index, claim, others):
                return
            if _is_backfill(claim, [self.segments[i] for i in others]):
                first = min(others, key=lambda i: self.segments[i].start or date.max)
                new.closed = True
                new.cut = (str(self.segments[first].start_text), self.segments[first].start_precision, None)
                new.superseded_by, new.superseded_at = first, claim.said_from
                del self.current[new.identity]
                return
        frozen = [i for i in others if self.segments[i].frozen]
        if frozen and not new.frozen:
            new.pending, new.conflict_with = _FROZEN_CONFLICT, frozen[0]
        for previous in others:
            if not self.segments[previous].frozen:
                self._replace(previous, claim, index)
        self.holders = [*frozen, index]

    def _mark_simultaneous(self, index: int, claim: RelationClaimView, others: list[int]) -> bool:
        # 同句的两种说法必须一起转人工。纠正只和仍主张有效的证据比较。
        evidence = self.standing_evidence if claim.correction is not None else self.evidence
        sentences = set(claim.sentences)
        conflicts = [
            i
            for i in others
            if not self.segments[i].frozen and sentences.intersection(evidence.get(self.segments[i].identity, set()))
        ]
        if not conflicts:
            return False
        self.segments[index].pending, self.segments[index].conflict_with = _SIMULTANEOUS, conflicts[0]
        for other in conflicts:
            self.segments[other].pending, self.segments[other].conflict_with = _SIMULTANEOUS, index
        self.holders.append(index)
        return True

    def _ordered_segments(self) -> list[TimelineSegment]:
        segments = self.segments
        order = sorted(
            range(len(segments)), key=lambda number: min(claim_order(claim) for claim in segments[number].members)
        )
        position = {old: new for new, old in enumerate(order)}
        result = [segments[number] for number in order]
        for segment in result:
            if segment.superseded_by is not None:
                segment.superseded_by = position[segment.superseded_by]
            if segment.conflict_with is not None:
                segment.conflict_with = position[segment.conflict_with]
        return result


def relation_timeline(
    members: Mapping[str, Sequence[RelationClaimView]],
    *,
    one_at_a_time: bool = False,
    frozen_claims: Collection[str] = frozenset(),
    guarded_claims: Collection[str] = frozenset(),
    candidates: Collection[str] = frozenset(),
    holds: Collection[str] = frozenset(),
    forced: Collection[str] = frozenset(),
    finance: Collection[str] = frozenset(),
    cut_only: Collection[str] | None = None,
) -> list[TimelineSegment]:
    """一组的几条关系（identity → 它的说法）按说的先后走一遍（见上面）。frozen_claims：原来在冻结的那几行上的说法
    （没有说法的冻结关系放进来的那一处也算），它们在的那一段是冻结的，不被顶掉。guarded_claims：其中冻结着、没结束的
    那几行上的，它们在的那一段也不被别人说的结束结束掉。candidates：软变化的候选（还没判的、判了不改的），会改到组里
    以前说的（结束、暂停、又开始、换一家）的先挡住，自己一段（held），不碰别的段。holds：判断 C 拿不准的，不管改不改得到
    以前说的，都自己一段挡着（manual_review，主人说留了才放进来）。forced：软变化判了结束、放出来的那几处（判出来加给
    旧的那一处也是）：照判的结束现在这一段，不当成“开始以前就结束了的旧事”（判的那天早于开始的，是取消了还没开始的安排）。
    finance：财务投资的关系被主人纠正、主人还没说照改的那几处（J4.6，D7）：和软变化的候选一样，会改到以前说的才挡住，
    挡住的那一段是 manual_review。cut_only：同一时间一个的组里只有这几处能顶掉别人（J4.6：同一对人的几种亲属放在一起走，
    只有纠正顶掉别的那种；None 是谁都能顶）。说法的 correction 有的（主人在纠正）：被它结束、顶掉的那一段记着它
    （corrected_by），顶掉时原话没写哪天的结束日子空着；纠正不当“只补历史”“开始以前就结束了的旧事”，原话写的那天比
    旧那段的开始还早的，旧那段的结束日子也空着；纠正成正管着的那一条时，同组别的没冻结的那几条也结束（第一轮审阅）。
    返回的各段按段里最早说的那一处排。"""
    # 同一时刻的，没有说法的冻结关系先走（它的时刻是最后一次被说的时候；包重发、同一时刻改了说法的，是后来的话）
    timeline = _RelationTimeline(
        exclusive=one_at_a_time,
        frozen=frozen_claims,
        guarded=guarded_claims,
        soft_candidates=candidates,
        review_holds=holds,
        forced_ends=forced,
        financial_corrections=finance,
        replacement_claims=cut_only,
    )
    return timeline.build(members)


def relation_segments(claims: Sequence[RelationClaimView]) -> list[list[RelationClaimView]]:
    """一条关系自己的几处说法分段（不看组里别人）。"""
    return [segment.members for segment in relation_timeline({"": claims})]


@dataclass(frozen=True)
class RelationSummary:
    """一段算出来的各列。"""

    anchor: str
    valid_from: str | None
    valid_from_precision: str
    valid_from_basis: str | None
    valid_to: str | None
    valid_to_precision: str
    valid_to_basis: str | None
    state: str
    status: str
    speaker: str
    speaker_role: str
    attributed_to: str | None
    as_of: str
    as_of_epoch: int
    notes: tuple[str, ...]
    extracted_by: str
    l4_version: str
    closed: bool  # 这一段写了结束
    paused_at: str | None = None
    paused_at_precision: str = "unknown"
    pause_condition: str | None = None


def summarize_segment(segment: Sequence[RelationClaimView]) -> RelationSummary:
    """一段的各列（见上面）。没有说法的冻结关系放进来的那一处不算（它自己的各列不动）。软变化判出来加给旧的那一处只算
    状态、日子（暂停、结束），说话人、最后说到、核对过没有只看真的说法（第三轮审阅小的第 1 条）。"""
    stateful = [claim for claim in segment if not claim.shell] or list(segment)
    real = [claim for claim in stateful if not claim.pseudo] or stateful
    ordered = sorted(stateful, key=claim_order)
    first = min(real, key=claim_order)
    last = max(real, key=lambda claim: (claim.said_to_epoch, claim.claim_id))
    dated = [claim for claim in ordered if claim.start is not None]
    best = (
        min(
            dated,
            key=lambda claim: (
                claim.start or date.max,
                -_PRECISION_RANK.get(claim.valid_from_precision, 0),
                *claim_order(claim),
            ),
        )
        if dated
        else None
    )
    closing = next((claim for claim in reversed(ordered) if claim.closes), None)
    ending = closing if closing is not None else next((claim for claim in reversed(ordered) if claim.valid_to), None)
    state = "ended" if closing is not None else ordered[-1].state  # 标了已结束的那一处自己就 closes
    paused = None
    if state == "paused":  # 最后一段连着的暂停里最早那一处（D153 第 3 条：暂停从那天算）
        for claim in reversed(ordered):
            if claim.state != "paused":
                break
            paused = claim
    anchor = min((claim.said_from_epoch, claim.anchor) for claim in real)[1]
    return RelationSummary(
        anchor=anchor,
        valid_from=best.valid_from if best else None,
        valid_from_precision=best.valid_from_precision if best else "unknown",
        valid_from_basis=best.valid_from_basis if best else None,
        valid_to=ending.valid_to if ending else None,
        valid_to_precision=ending.valid_to_precision if ending and ending.valid_to else "unknown",
        valid_to_basis=ending.valid_to_basis if ending and ending.valid_to else None,
        state=state,
        status="verified" if any(claim.status == "verified" for claim in real) else "inferred",
        speaker=first.speaker,
        speaker_role=first.speaker_role,
        attributed_to=first.attributed_to,
        as_of=last.said_to,
        as_of_epoch=last.said_to_epoch,
        notes=tuple(sorted({note for claim in real for note in claim.notes})),
        extracted_by=first.extracted_by,
        l4_version=first.l4_version,
        closed=closing is not None,
        paused_at=paused.paused_at if paused else None,
        paused_at_precision=paused.paused_at_precision if paused and paused.paused_at else "unknown",
        pause_condition=paused.pause_condition if paused else None,
    )
