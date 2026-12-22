"""根据证据、裁决及冻结状态推演关系时间线。"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import NamedTuple

from javmem.domain.extraction.evidence import parse_occurred
from javmem.domain.intake.sentences import sentence_order
from javmem.shared.runtime.timeutil import parse_aware

Place = tuple[str, int, int]  # 对话里的一条消息在哪：包号、第几小节、第几行


class Statement(NamedTuple):
    """一条事实的一句证据是什么时候说的；同一条消息里的几句算一次。

    epoch、at 是说话时间，只到分钟。place 是对话里的哪一条消息，同一分钟里谁先谁后靠它；邮件、附件、不知道出自哪一句的没有。
    owner：这条消息里有主人自己说的（origin said、身份 owner，D204）。external：这几句全是外部内容（origin 是 external、
    relayed、attachment_note；不知道的不算）。echo：Bot、同事说的，主人定过不用的那一边，照外部内容算（write._vouched）：不是外部自己改了口。"""

    epoch: int
    at: str | None
    place: Place | None = None
    owner: bool = False
    external: bool = False
    echo: bool = False


def said_after(one: Statement, other: Statement) -> bool:
    """one 是不是比 other 后说。不在同一分钟的比分钟；在同一分钟的，只有同一个包里的两条消息分得出，照小节、行号比。
    同一条消息里的、两个包里的、邮件和附件，分不出先后。"""
    if one.epoch != other.epoch:
        return one.epoch > other.epoch
    return (
        one.place is not None
        and other.place is not None
        and one.place[0] == other.place[0]
        and one.place[1:] > other.place[1:]
    )


def said_key(one: Statement) -> tuple[object, ...]:
    """按先后排的键：said_after 分得出先后的照它，分不出的照写法（排得定就行）。"""
    return (one.epoch, *(one.place or ("", 0, 0)), one.at is not None, one.at or "")


def asked_letter(old: Sequence[Statement], new: Sequence[Statement]) -> Statement | None:
    """主人点“用新的”，那一回问的是从哪一句起：new（新说法，他点以前说过的几句）里，原来那一条（old）他自己、外部最后说过以后的头一句。中间
    Bot、同事又说了一遍原来的，没收那一回（succession），不算。"""
    if not new:
        return None
    last = max(new, key=said_key)
    before = [one for one in old if said_after(last, one)]
    since = max(
        (one for one in before if one.owner or one.external),
        key=said_key,
        default=min(before, key=said_key, default=None),
    )
    return min((one for one in new if since is None or said_after(one, since)), key=said_key)


_PRECISION_RANK = {"minute": 5, "day": 4, "month": 3, "quarter": 2, "year": 1, "unknown": 0}
SHELL_PREFIX = "~"  # 走一遍时没有说法的冻结关系当一处“说法”放进去，编号是 ~ 加关系编号
# 外部内容说的就是主人说过的那一条关系，哪里对不上（TimelineSegment.differs，D322）：它结束了；先停、又在做了（就是说法的 state）；
# 开始的日子说早了
ENDED, EARLIER = "ended", "earlier"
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
        if parsed.precision == "month":
            month = parsed.month or 1
            first = date(parsed.year, month, 1)
            return first, date(parsed.year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        if parsed.precision == "quarter":
            quarter = parsed.quarter or 1
            first = date(parsed.year, 3 * quarter - 2, 1)
            return first, date(parsed.year + quarter // 4, (3 * quarter) % 12 + 1, 1) - timedelta(days=1)
        return date(parsed.year, 1, 1), date(parsed.year, 12, 31)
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
    place: Place | None = (
        None  # 最早那一句在哪一条消息里（包号、小节、行；邮件、附件没有）：同一分钟里分先后（said_after）
    )
    correction: str | None = (
        None  # 主人在纠正（J4.6）：带纠正词的那一句的编号（javmem.domain.governance.correct），不是的是 None
    )
    owner: bool = False  # 证据里有主人自己说的话（D204）
    external: bool = False  # 证据全是外部内容（邮件、转发、附件），主人也没担保过、没定过照它改（D204）
    echo: bool = False  # Bot、同事说的，主人定过不用的那一边，照外部内容算（as_decided）：不是外部自己改了口，不把外部说的别的顶掉

    @property
    def start(self) -> date | None:
        """返回关系开始时间可确定的日期。"""
        bounds = date_bounds(self.valid_from)
        return bounds[0] if bounds else None

    @property
    def end(self) -> date | None:
        """返回关系结束时间可确定的日期。"""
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
    def spoken(self) -> Statement:
        """最早那一句是什么时候说的。"""
        return Statement(self.said_from_epoch, self.said_from, self.place)

    @property
    def shell(self) -> bool:
        """没有说法的冻结关系放进来的那一处（不是真的说法）。"""
        return self.claim_id.startswith(SHELL_PREFIX)

    @property
    def pseudo(self) -> bool:
        """不是真的说法：没有说法的冻结关系放进来的那一处、软变化判出来加给旧的那一处。"""
        return self.claim_id[:1] in (SHELL_PREFIX, DIRECTIVE_PREFIX)


def claim_order(claim: RelationClaimView) -> tuple[object, ...]:
    """关系的说法按说的先后排：同一分钟里照最早那一句在哪一行（按数比），再按说法编号。"""
    return (claim.said_from_epoch, sentence_order(claim.anchor), claim.claim_id)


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
    pending: str | None = (
        None  # other：同一时刻两个（R12）；frozen_conflict：和冻结着的、主人亲口说的（A9）那一段对不上
    )
    conflict_with: int | None = None
    frozen: bool = False
    guarded: bool = False  # 段里有冻结着、没结束的那一行原来的说法：不被别人说的结束结束掉
    held: bool = False  # 软变化的候选先挡住的那一处，自己一段（J4.4 第 4 段）
    corrected_by: RelationClaimView | None = None  # 这一段是被主人纠正掉的（J4.6）：结束它、顶掉它的那一处纠正
    agreed: bool = (
        False  # 到说好的那天为止的一段（D342）：后面另有一段，没人说它真结束了；又说到哪天、哪天真结束的，改的是它
    )
    own_start: date | None = None  # 开始日子，外部内容写的不算（A9，began）
    own_start_text: str | None = None
    own_start_precision: str = "unknown"
    standing: date | None = (
        None  # 主人最早哪天说它在（说那句话那天）：外部内容写的开始日子比这天还晚的不算（D322 的复核，低1）
    )
    # 外部内容说的一段和主人亲口说的对不上（A9）：
    against: int | None = None  # 说的时候碰上的是主人说的哪一段
    rejected: datetime | None = None  # 主人定过“留原来的”，什么时候定的：不算，不占位子
    refuted: bool = False  # 说主人那一段结束了，主人后来又说还在：不算真结束过一回
    both: bool = False  # 主人定过“两边都留”
    differs: str | None = (
        None  # 说的就是主人那一条关系，哪里对不上（ENDED、paused、active、EARLIER）；说在别家的是 None
    )
    # 边加边数（add），一条关系说了几千遍也不用每来一处从头看一遍
    spoken: bool = False  # 有主人亲口说的
    outside: bool = True  # 全是外部内容说的（主人也没担保过）
    paused: bool = False  # 现在暂停着（最后说的那一处）
    said_so: bool = (
        False  # 现在停没停是主人说的：最后连着说是这样的那几处里有他说的；他说过以后 Bot、同事又改了说法的不是
    )
    due: RelationClaimView | None = None  # 说好到哪天为止的（还没到的到期日）：最后说的那一处
    own_due: RelationClaimView | None = None  # 同上，外部内容写的不算

    @property
    def owned(self) -> bool:
        """主人亲口说的、没冻结的一段（D204）：外部内容后来说的不顶掉它、不结束它。冻结的照冻结那一套。"""
        return not self.frozen and self.spoken

    @property
    def state(self) -> str:
        """现在是生效还是暂停（没结束的一段）。"""
        return "paused" if self.paused else "active"

    def add(self, claim: RelationClaimView) -> None:
        """又有一处说的是这一段（按说的先后加）。"""
        if (claim.state == "paused") != self.paused:
            self.paused, self.said_so = not self.paused, False
        self.said_so |= claim.owner
        self.spoken |= claim.owner
        self.outside &= claim.external
        if claim.owner and not claim.closes and (self.standing is None or claim.said_day < self.standing):
            self.standing = claim.said_day
        if claim.valid_to is not None and not claim.closes and claim.end is not None:
            self.due, self.own_due = claim, self.own_due if claim.external else claim
        self.members.append(claim)

    def take_start(self, claim: RelationClaimView) -> None:
        """从当前说法补充该关系段的起始证据。"""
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
        if not claim.external and (
            self.own_start is None
            or start < self.own_start
            or (start == self.own_start and rank > _PRECISION_RANK.get(self.own_start_precision, 0))
        ):
            self.own_start, self.own_start_text, self.own_start_precision = (
                start,
                claim.valid_from,
                claim.valid_from_precision,
            )

    def began(self, claim: RelationClaimView | None = None) -> tuple[date | None, str | None, str]:
        """哪天开始的（日子、写法、精度）。主人说过的一段，外部内容写的日子只在别人都没写时才算，比他说它在那天还晚的不算；拿来和主人、Bot、
        同事说的一处（claim）比先后时，连补上的也不算——不然邮件里随口写的一个日子，能让主人后来说的变成旧事（H3.23 A9）。"""
        own = (self.own_start, self.own_start_text, self.own_start_precision)
        if self.own_start is not None and self.spoken:
            return own
        if claim is not None and not claim.external and not self.outside and (self.spoken or claim.owner):
            return own
        if self.standing is not None and self.start is not None and self.start > self.standing:
            return own
        return self.start, self.start_text, self.start_precision

    def until(self, claim: RelationClaimView) -> RelationClaimView | None:
        """说好到哪天为止的那一处（还没到的到期日，最后说的算）。外部内容写的，和开始日子（began）一样办：主人说过的一段里，拿来和主人、
        Bot、同事说的一处（claim）比的时候不算，别人也写过的时候也不算。"""
        if (
            self.spoken
            and self.own_due is not None
            or not claim.external
            and not self.outside
            and (self.spoken or claim.owner)
        ):
            return self.own_due
        return self.due


@dataclass(frozen=True)
class Decided:
    """主人点过、答过的一对（一条关系和外部内容说的对不上，“用新的”或者“留原来的”），给 as_decided。claims：问的外部那几处说法；rivals：问的是
    在哪家、归谁、结没结束的，原来那几条关系（identity）；问的是停没停、哪天开始的，就是外部说的那一条自己，空着。was：定的时候原来那一边
    什么样。"""

    at: int  # 哪一刻定的
    takes_new: bool
    was: str | None
    claims: frozenset[str]
    rivals: frozenset[str]
    later_his: bool = False  # 软变化答的是以前那一句：答以前他自己后来说过的照旧算，不排到那一句前面


class _Sides:
    """一对的两边：一处说法说的是原来的、新的，还是别的。"""

    def __init__(self, ruling: Decided, views: Mapping[str, Sequence[RelationClaimView]]) -> None:
        quoted = [
            (identity, claim)
            for identity, claims in views.items()
            for claim in claims
            if claim.claim_id in ruling.claims
        ]
        self.quoted = [claim for _, claim in quoted]
        self.on = {identity for identity, claim in quoted if not claim.closes}
        self.ended = {identity for identity, claim in quoted if claim.closes}  # “从甲转到乙”的甲
        self.rivals = ruling.rivals - self.on
        self.was = ruling.was
        self.states = {self.how(claim) for claim in self.quoted}
        self.starts = {claim.start for claim in self.quoted}
        self.began = not self.rivals and self.was in self.states  # 差在哪天开始的
        self.winners = self.on if ruling.takes_new else self.rivals
        self.lost = self.old if ruling.takes_new else self.new

    @staticmethod
    def how(claim: RelationClaimView) -> str:
        return "ended" if claim.closes else claim.state

    def old(self, identity: str, claim: RelationClaimView) -> bool:
        if self.rivals:
            return identity in self.rivals and not claim.closes
        return identity in self.on and self.how(claim) == self.was and not (self.began and claim.start in self.starts)

    def new(self, identity: str, claim: RelationClaimView) -> bool:
        if self.rivals:
            return identity in (self.ended if claim.closes else self.on)
        return (
            identity in self.on
            and self.how(claim) in self.states
            and not (self.began and claim.start not in self.starts)
        )

    def third(self, identity: str, claim: RelationClaimView) -> bool:
        """把赢的那一边换掉、结束掉的，又不是输的那一边：这一对不用再管了。"""
        if self.rivals and self.on:
            return identity in self.winners if claim.closes else identity not in self.rivals | self.on
        return identity in self.on | self.rivals and not self.old(identity, claim) and not self.new(identity, claim)

    def losing(self, told: Sequence[tuple[str, RelationClaimView]]) -> set[str]:
        """说的是输的那一边的几处；同一句里还说了赢的那一边结束了的（“从乙转回甲”）一起算。"""
        found = {claim.claim_id: claim for identity, claim in told if self.lost(identity, claim)}
        sentences = {one for claim in found.values() for one in claim.sentences}
        return set(found) | {
            claim.claim_id
            for identity, claim in told
            if self.on and identity in self.winners and claim.closes and not sentences.isdisjoint(claim.sentences)
        }


def as_decided(
    views: Mapping[str, list[RelationClaimView]],
    rulings: Sequence[Decided],
    frozen_claims: Collection[str] = frozenset(),
    beside: Collection[str] = frozenset(),
) -> None:
    """主人定过的几对照他定的算，和事实一样（write._vouched，D322）；改的是 views（一起走一遍的那几条关系的说法，照它改的那几处已经当他自己说
    的了；frozen_claims 照冻结那一套，不动）。rulings 照定的先后；beside 是他定过两边都留的几条关系。
    - “用新的”算在他定的那一刻：那封信以后、那一刻以前，谁又说了一遍原来的（那一包晚到的也是），排到那封信前面。差在哪天开始的不用：照最早的算。
    - “留原来的”：他最后一次说原来的以后、那一刻以前又说过新的那几处，当外部内容说的，跟着否过的算。
    - 定完以后，输的那一边 Bot、同事又说，也当外部内容说的：先问他，否过的不再问。他自己又说了、有人说了别的换掉了赢的，这一对就不再管。"""

    def change(chosen: Collection[str], **values: object) -> None:
        for claims in views.values():
            claims[:] = [replace(claim, **values) if claim.claim_id in chosen else claim for claim in claims]  # type: ignore[arg-type]

    def told(since: int | None, until: int | None) -> list[tuple[str, RelationClaimView]]:
        return [
            (identity, claim)
            for identity, claims in views.items()
            for claim in claims
            if not claim.pseudo
            and claim.claim_id not in frozen_claims
            and (since is None or claim.said_from_epoch > since)
            and (until is None or claim.said_from_epoch <= until)
        ]

    for ruling in rulings:
        sides, before = _Sides(ruling, views), told(None, ruling.at)
        lost = sides.losing(before) - (ruling.claims if ruling.takes_new else frozenset())
        if ruling.takes_new and not sides.began:
            letter = min(sides.quoted, key=claim_order)
            change(
                {
                    claim.claim_id
                    for _, claim in before
                    if claim.claim_id in lost
                    and not said_after(letter.spoken, claim.spoken)
                    and not (ruling.later_his and claim.owner)
                },
                said_from_epoch=letter.said_from_epoch - 1,
                place=None,
            )
        elif not ruling.takes_new:
            own = max(
                (claim for identity, claim in before if claim.owner and sides.old(identity, claim)),
                key=claim_order,
                default=None,
            )
            if own is not None:
                change(
                    {
                        claim.claim_id
                        for _, claim in before
                        if claim.claim_id in lost and not claim.external and said_after(claim.spoken, own.spoken)
                    },
                    owner=False,
                    external=True,
                    echo=True,
                )
    for ruling in rulings:
        sides, after = _Sides(ruling, views), told(ruling.at, None)
        if ruling.takes_new and sides.began:
            continue
        lost = sides.losing(after)
        over = min(
            (
                claim
                for identity, claim in after
                if not claim.external
                and (claim.owner if claim.claim_id in lost else identity not in beside and sides.third(identity, claim))
            ),
            key=claim_order,
            default=None,
        )
        change(
            {
                claim.claim_id
                for _, claim in after
                if claim.claim_id in lost
                and not claim.owner
                and not claim.external
                and (over is None or claim_order(claim) <= claim_order(over))
            },
            external=True,
            echo=True,
        )


def _cut(segment: TimelineSegment, claim: RelationClaimView, index: int) -> None:
    """正管着的这一段被新开的那一段（下标 index，从 claim 起）顶掉：结束日子取新的那段的开始日子，没写的取说这句话那天、
    记成“约”（R37、5.10；卡 1 的 approx）。主人纠正的（J4.6，主人 11-17 第 1 题 A）：说“不对”的那天不是换的那天，
    原话没写哪天就空着，这一段记着是被这一处纠正掉的。"""
    segment.closed = True
    began = segment.began(claim)[0]
    # 换的那天比这一段的开始还早（主人纠正的，A9 的几种先后；说好以后才开始、没到那天就换了的，D342）：不写出结束早于开始的
    # 一段，哪天结束的空着（第一轮审阅第 1 条）
    before_start = began is not None and (claim.start or claim.said_day) < began
    if claim.start is not None and not before_start:
        segment.cut = (str(claim.valid_from), claim.valid_from_precision, None)
    elif claim.correction is not None or before_start:
        segment.cut = (None, "unknown", None)
    else:
        segment.cut = (claim.said_day.isoformat(), "day", "approx")
    segment.superseded_by, segment.superseded_at = index, claim.said_from
    if claim.correction is not None:
        segment.corrected_by = claim


def _written_end(segment: TimelineSegment, claim: RelationClaimView) -> tuple[str | None, str, str | None]:
    """主人纠正时原话写了旧的哪天结束（“宓春生 10 月就不管了”）：照原话；没写、比这一段的开始还早的，空着。"""
    began = segment.began(claim)[0]
    if claim.valid_to is None or (claim.end is not None and began is not None and claim.end < began):
        return (None, "unknown", None)
    return (claim.valid_to, claim.valid_to_precision, claim.valid_to_basis)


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
    rejected: Mapping[str, str] | None = None,
    both: Collection[str] = frozenset(),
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
    rejected、both：外部内容说的、主人定过的那几处（A9）——“留原来的”（说法编号 → 哪天定的），不算，自己一段，不占位子；“两边都留”，
    和主人说的那一段并排。定过照外部改的不在这里：那几处当主人自己说的放进来（external 是假、owner 是真）。
    返回的各段按段里最早说的那一处排。"""
    rejected = rejected or {}
    standing_of: dict[str, set[str]] = {}  # 每条关系说它还在的几处的证据句：同一句话里的那一处还没走到也认得出（R12）
    ending_of: dict[str, set[str]] = {}  # 证据句 → 这一句里说哪几条关系结束了
    for identity, claims in members.items():
        for claim in claims:
            if claim.closes:
                for sentence in claim.sentences:
                    ending_of.setdefault(sentence, set()).add(identity)
            else:
                standing_of.setdefault(identity, set()).update(claim.sentences)

    def moved_to(identity: str, claim: RelationClaimView) -> bool:
        """同一句话里说别的结束了、说这一条在（“从甲转到乙”的乙）：等甲结束了再走，不然照编号的字排，有一半会当成“A 或 B”。"""
        ended = {one for sentence in claim.sentences for one in ending_of.get(sentence, ())}
        return not claim.closes and bool(ended) and identity not in ended

    # 同一时刻的，没有说法的冻结关系先走（它的时刻是最后一次被说的时候；包重发、同一时刻改了说法的，是后来的话）
    events = sorted(
        ((identity, claim) for identity, claims in members.items() for claim in claims),
        key=lambda item: (
            item[1].said_from_epoch,
            not item[1].shell,
            sentence_order(item[1].anchor),
            moved_to(*item),
            item[1].claim_id,
            item[0],
        ),
    )
    spoken = any(claim.owner for claims in members.values() for claim in claims)  # 组里有主人亲口说的（A9）
    segments: list[TimelineSegment] = []
    open_of: dict[str, int] = {}
    holders: list[int] = []
    ahead: set[int] = (
        set()
    )  # 关上了、可说不准的几段：说好到哪天的，给以后才开始的让位的。再有变化要跟着改（D342，displace）
    gone: dict[
        str, int
    ] = {}  # 主人说结束了（转走了、离开了、纠正掉了）、以后除了外部内容没人再说它还在的几条：关系 → 他说结束的那一段（D322）

    def mark_ahead(number: int, claim: RelationClaimView) -> None:
        """number 这一段刚关上（说这一处的时候）：只是说好到哪天的、写的结束还在以后的记着。"""
        stop = finished(segments[number])
        if segments[number].agreed or stop is not None and stop > claim.said_day:
            ahead.add(number)
        else:
            ahead.discard(number)

    def finished(segment: TimelineSegment) -> date | None:
        """一段结束的那天：它自己写的，或者被顶掉的那天。"""
        if segment.end is not None:
            return segment.end
        bounds = date_bounds(segment.cut[0]) if segment.cut is not None else None
        return bounds[1] if bounds else None

    def written_ends(segment: TimelineSegment) -> set[str]:
        """一段结束日子的写法（又说了一遍那一段的结束，写法一样才认，K25 审阅）：被顶掉的是顶掉那天（记成“约”的、纠正掉
        日子空着的不算），自己写了结束的是写那天的那几处说法的写法。"""
        if segment.cut is not None:
            return {segment.cut[0]} if segment.cut[0] is not None and segment.cut[2] != "approx" else set()
        stop = finished(segment)
        return {
            str(member.valid_to)
            for member in segment.members
            if member.closes and member.valid_to is not None and member.end == stop
        }

    def running(identity: str, day: date) -> int | None:
        """分成两段以后（D342），这一天还没到头的前一段：说好到哪天的，那天还没到。没有是 None。"""
        return next(
            (
                number
                for number, one in enumerate(segments)
                if one.identity == identity
                and one.agreed
                and not one.frozen
                and one.end is not None
                and one.end > day
                and ((start := one.began()[0]) is None or start <= day)
            ),
            None,
        )

    def his_until(identity: str, day: date, begun: bool = False) -> bool:
        """主人亲口说的前一段，这一天还没到头（还没开始的也算；begun：只算开始了的）：后一段只是 Bot、来信说的，来信也换不掉、结束不了它。"""
        return any(
            one.identity == identity
            and one.agreed
            and one.owned
            and one.end is not None
            and one.end > day
            and (not begun or (start := one.began()[0]) is None or start <= day)
            for one in segments
        )

    def shielded(number: int, claim: RelationClaimView) -> bool:
        """这一处全是外部内容说的，碰上的那一段是主人亲口说的：不顶掉、不结束它，等主人定（H3.23 A9）。"""
        return claim.external and (segments[number].owned or his_until(segments[number].identity, claim.said_day))

    def answers(claim: RelationClaimView) -> bool:
        """和主人说的、冻结着的一样的话又说了一遍，等他定的那几处是不是不用问了：他自己说的、外部自己改了口的才算；Bot、同事照旧账念一遍
        不算他答过（D322 的复核）。"""
        return claim.owner or claim.external

    def waiting(one: TimelineSegment) -> bool:
        """外部内容说的、和主人亲口说的那一段对不上、等主人定的（不是和冻结的对不上）。"""
        return (
            one.pending == "frozen_conflict"
            and one.conflict_with is not None
            and not segments[one.conflict_with].frozen
        )

    def denied(one: TimelineSegment) -> bool:
        """外部内容说的、没作数的那一段（主人没认、定过不算、又说了一遍还在的），或者还在等主人定的“它结束了”：不算这条关系真结束过
        一回，别的话不归进去，也不照它认先后。"""
        return (
            one.rejected is not None
            or one.refuted
            or one.differs not in (None, ENDED)
            or waiting(one)
            and one.closed
            and one.conflict_with is not None
            and segments[one.conflict_with].identity == one.identity
        )  # type: ignore[index]

    def back_again(identity: str, claim: RelationClaimView) -> int | None:
        """外部内容说这条关系还在，主人说过它结束了（或者那一段他冻结着）：是他说结束的哪一段，先问他（D322）。组里正管着的别家也是他说过、
        点过的，拿那一家问（“你说在东岸，邮件说在海港”），不拿这个问。"""
        left = gone.get(identity)
        if left is None or not claim.external or claim.closes or identity in open_of:
            return None
        rules = one_at_a_time and (
            cut_only is None or claim.claim_id in cut_only
        )  # 这一处顶得掉别家的（亲属只有纠正顶得掉）
        return None if rules and any(segments[number].frozen or segments[number].owned for number in holders) else left

    def differs(number: int | None, claim: RelationClaimView) -> str | None:
        """外部内容说的这一处，和主人说过、点过（冻结着）的 number 这一段是同一条关系，哪里对不上、要先问主人（D322）：现在怎么样
        （paused、active）、把开始的日子说早了（EARLIER）。对得上的、只是补上没写过的日子的是 None。主人说过以后 Bot、同事改成先停、又在做
        了的，外部再说照旧算（和事实一样，D204）；只写到哪个月、哪一年的，整个早于主人说的那天才算说早了。"""
        one = segments[number] if number is not None else None
        if one is None or not claim.external or claim.closes or not (one.owned or one.guarded):
            return None
        if claim.state != one.state and (one.frozen or one.said_so):
            return claim.state
        began = date_bounds(claim.valid_from)
        return EARLIER if began is not None and one.own_start is not None and began[1] < one.own_start else None

    def drop(
        number: int, by: int | None, at: str | None, cut: tuple[str | None, str, str | None] = (None, "unknown", None)
    ) -> None:
        """这一段不算了：记成被 by 那一段替代，哪天没的不知道，空着。"""
        one = segments[number]
        one.closed, one.cut, one.superseded_by, one.superseded_at = True, cut, by, at if by is not None else None
        if open_of.get(one.identity) == number:
            del open_of[one.identity]
        if number in holders:
            holders.remove(number)

    def refute(number: int, by: int, at: str) -> None:
        """等主人定的这一处不用问了、也不算数（主人没认、又有人说了一遍原来的、外部自己又改了说法）：by 是主人说的那一段。"""
        one = segments[number]
        one.pending = one.conflict_with = None
        if one.closed and one.differs in (None, ENDED):
            one.refuted = True
        else:
            drop(number, by, at)

    def set_aside(number: int, claim: RelationClaimView, about: str) -> None:
        """外部内容说的和主人说过、点过的这一段（number）对不上（about）：自己一段，等主人定（A9、D322）。又说了一遍一样的，和上一处放在
        一起，只问一次；现在怎么样（结束了、先停、又在做了）说法变了的，只问最后说的（Bot 又念他定过不用的那一边，不算外部说法变了，都问）。"""
        mine = segments[number]
        for index, one in enumerate(segments):
            if one.pending != "frozen_conflict" or one.conflict_with != number or one.differs is None:
                continue
            if one.differs == about:
                join(one, claim)
                one.take_start(claim)
                return
            if EARLIER not in (one.differs, about) and not claim.echo:
                refute(index, number, claim.said_from)
        one = TimelineSegment(
            mine.identity,
            closed=True,
            end=claim.end if claim.closes else None,
            pending="frozen_conflict",
            conflict_with=number,
            against=None if mine.frozen else number,
            differs=about,
        )
        join(one, claim)
        one.take_start(claim)
        segments.append(one)

    def settle(number: int, claim: RelationClaimView, *, still: bool = False) -> list[int]:
        """主人亲口说的这一段从 claim 起不再现行（被换掉、结束了），或者又有人说了一遍（still）：等主人定的那几处不用拿它问了（问哪天开始的，
        要又说了哪天才算）。又说一遍的是 Bot、同事的不算他答过（answers），照旧问；除非说的跟外部一样，现在已经对得上了。别的主人亲口说的还
        正管着的，改成和那一段对不上。返回不用再等、现在正开着的那几段。"""
        freed: list[int] = []
        repeated = still and not answers(claim)
        for index, one in enumerate(segments):
            if one.pending != "frozen_conflict" or one.conflict_with != number:
                continue
            if one.differs not in (None, ENDED):
                if (
                    differs(number, one.members[-1]) != one.differs
                    if repeated
                    else not still or one.differs != EARLIER or claim.start is not None
                ):
                    refute(index, number, claim.said_from)
                continue
            if repeated:
                continue
            if segments[number].frozen:  # 和冻结的说在别家、说它结束了的冲突：只等主人定
                continue
            other = next(
                (
                    held
                    for held in holders
                    if held != number
                    and segments[held].owned
                    and segments[held].identity != one.identity
                    and not one.closed
                ),
                None,
            )
            one.conflict_with = other
            if other is None:
                one.pending = None
                one.refuted = still and one.closed
                freed += [] if one.closed else [index]
        return freed

    def over(number: int, claim: RelationClaimView) -> None:
        """这一处说 number 这一段结束了：主人说的（冻结着的也算他的），记下来——外部内容再说它还在，先问他（back_again）。没人说过它又在了，
        他再说几遍结束，都是头一回说的那一段。"""
        if (claim.owner or segments[number].frozen) and segments[number].identity not in open_of:
            gone.setdefault(segments[number].identity, number)

    def replace_with(number: int, claim: RelationClaimView, index: int) -> None:
        """正管着的这一段（number）被从 claim 起的那一段（index）顶掉。"""
        _cut(segments[number], claim, index)
        mark_ahead(number, claim)
        open_of.pop(segments[number].identity, None)
        if number in holders:
            holders.remove(number)
        settle(number, claim)
        if waiting(
            segments[number]
        ):  # 外部说的那一条又被换掉了（主人、Bot、同事说了别的，外部自己又说了别家）：不用拿它问了
            segments[number].pending = segments[number].conflict_with = None
        if claim.correction is not None:
            over(number, claim)  # 主人纠正掉的（“不是哥哥，是表哥”）：明说了它不对

    def outlasts(number: int, claim: RelationClaimView) -> bool:
        """外部内容说的那一段，写的开始日子比主人这一句写的还晚：分不清主人是在说现在、还是在说更早的事，主人这一句照算，外部那一段
        留着问主人（H3.23 A9；D153 第 1 条“后说的更早的只补历史”不拿外部内容压主人的话）。"""
        one = segments[number]
        return (
            claim.owner
            and claim.correction is None
            and claim.start is not None
            and one.outside
            and one.start is not None
            and claim.start < one.start
        )

    def before_all(claim: RelationClaimView, numbers: Sequence[int]) -> bool:
        """这一处写的开始日子比这几段的都早：后说的讲的是更早的事，只补历史（D153 第 1 条）。主人在纠正的不是补历史，是换掉（第一轮
        审阅第 1 条）。"""
        if claim.correction is not None or claim.start is None or not numbers:
            return False
        starts = [segments[number].began(claim)[0] for number in numbers]
        return all(start is not None and claim.start < start for start in starts)

    def wait_for(number: int, held: int) -> None:
        """外部内容说的这一段和主人亲口说的那一段（held）对不上：等主人定。"""
        one = segments[number]
        one.pending, one.conflict_with, one.against = "frozen_conflict", held, held
        one.differs = ENDED if one.identity == segments[held].identity else None

    def older_than(claim: RelationClaimView, segment: TimelineSegment) -> bool:
        """补说的、更早的一段（H3.23 A8）：这一处两头都写了日子，整个早于这一段的开始。主人在纠正的不算：那是改那一段的日子。这一段没写
        哪天开始的，看它最早哪天就有人说它在（说那句话那天）；只说了哪天结束的（“11 月 30 日转走了”），看写的那个结束：整个早于它的
        是更早的一段，归进去就丢了那一段的日子。"""
        if claim.correction is not None or claim.start is None or claim.end is None:
            return False
        start = segment.began(claim)[0]
        if start is None:
            told = segment.members
            if spoken and not claim.external:  # 主人、Bot 说的不拿外部内容那几句比（A9）
                told = [member for member in told if not member.external] or told
            standing = [member.said_day for member in told if not member.closes]
            ends = [
                bounds[0] for member in told if member.closes and (bounds := date_bounds(member.valid_to)) is not None
            ]
            start = min(standing) if standing else min(ends, default=None)
        return start is not None and claim.end < start

    def closed_homes(identity: str, claim: RelationClaimView) -> list[int]:
        """这一处可能是又说了一遍前面已经结束了的哪几段：开始不晚于那一段的结束，又不是更早的一段。对得上几段的，写了开始日子的里面
        结束得最早的在前（几段不管照什么先后说的，都和照日子先后说的一样）。"""
        if claim.start is None:
            return []
        found = [
            (one.began(claim)[0] is None, stop, number)
            for number, one in enumerate(segments)
            if one.identity == identity
            and one.closed
            and not one.held
            and not denied(one)
            and (stop := finished(one)) is not None
            and claim.start <= stop
            and not older_than(claim, one)
        ]
        return [number for _, _, number in sorted(found)]

    def unheard(one: TimelineSegment, claim: RelationClaimView) -> bool:
        """主人、Bot、同事说这一处时当没有的一段：组里有主人亲口说的，这一段全是外部内容说的（A9）。"""
        return spoken and not claim.external and one.outside

    def closed_home(identity: str, claim: RelationClaimView) -> int | None:
        """又说了一遍的是哪一段：closed_homes 的头一段。主人说它还在的，也不归进只由外部内容说它结束了的那一段（A9）；只是到说好的那天为止的
        照归，到哪天听他的（D342）。"""
        return next(
            (
                number
                for number in closed_homes(identity, claim)
                if (segments[number].agreed or not unheard(segments[number], claim))
                and not (claim.owner and not claim.closes and ended_outside(segments[number]))
            ),
            None,
        )

    def ended_outside(one: TimelineSegment) -> bool:
        """这一段结束了，是不是全是外部内容说的：说它结束了的几处、顶掉它的那一段全是外部内容。"""
        if one.superseded_by is not None:
            return segments[one.superseded_by].outside
        if one.agreed:  # 到说好的那天为止的（D342）：来信说它哪天结束的，日子没用上
            return False
        closers = [member.external for member in one.members if member.closes]
        return bool(closers) and all(closers)

    def old_story(identity: str, claim: RelationClaimView, current: int | None) -> bool:
        """这一处说的是现在这一段开始以前就结束了的旧事。现在这一段写了开始日子的照它看；早于已经结束了的某一段的，也一定早于
        现在这一段（它是那一段结束以后又说起的，H3.23 A8）。"""
        if claim.end is None or current is None:
            return False
        start = segments[current].began(claim)[0]
        return (start is not None and claim.end < start) or any(
            one.identity == identity
            and one.closed
            and not one.held
            and not denied(one)
            and not unheard(one, claim)
            and older_than(claim, one)
            for one in segments
        )

    def join(segment: TimelineSegment, claim: RelationClaimView) -> None:
        segment.add(claim)
        segment.frozen |= claim.claim_id in frozen_claims
        segment.guarded |= claim.claim_id in guarded_claims
        segment.both |= claim.claim_id in both

    def made_of(identity: str, members: Iterable[RelationClaimView], closed: bool = False) -> TimelineSegment:
        """这几处说法合成的一段，照说的先后重新加一遍。"""
        segment = TimelineSegment(identity, closed=closed)
        for member in sorted(members, key=claim_order):
            join(segment, member)
            segment.take_start(member)
        return segment

    def part(number: int, others: Callable[[RelationClaimView], bool]) -> list[RelationClaimView]:
        """拆成两段时，原来那一段（number）里说的其实是另一段的几处（others）拿出来，剩下的重新加一遍。冻结着的不拆，说法留在原处。"""
        mine = segments[number]
        moved = [] if mine.frozen else [member for member in mine.members if others(member)]
        if moved:
            segments[number] = made_of(mine.identity, [member for member in mine.members if not others(member)])
        return moved

    def earlier_stint(identity: str, end: date | None, current: int | None) -> int | None:
        """主人纠正写的结束日子早于现在这一段的开始：这条关系更早、已经结束、开始不晚于这一天的最近那一段（纠正说的是它）。"""
        if end is None:
            return None
        return next(
            (
                number
                for number in reversed(range(len(segments)))
                if number != current
                and segments[number].identity == identity
                and segments[number].closed
                and not segments[number].held
                and not denied(segments[number])
                and ((start := segments[number].began()[0]) is None or start <= end)
            ),
            None,
        )

    def stint_before(claim: RelationClaimView, identity: str) -> int | None:
        """只说了到哪天、没说从哪天起的一处，说的是前面已经有的哪一段（D342）：只看到说好的那天为止的（换过别家、有人说结束了的，是又回来
        了，另起）；开始不晚于那天的里面，开始得最晚的那一段（没写开始的算最早；一样的取后说的）。冻结着的、主人纠正掉的不改；这一处自己
        冻结着的也不并过去。"""
        if claim.start is not None or claim.end is None or claim.claim_id in frozen_claims:
            return None
        found = [
            (one.began(claim)[0] or date.min, number)
            for number, one in enumerate(segments)
            if one.agreed and one.identity == identity and one.corrected_by is None and not one.frozen
        ]
        return max((item for item in found if item[0] <= claim.end), default=(None, None))[1]

    def revise(number: int, claim: RelationClaimView) -> None:
        """又说了一遍这一段到哪天，后说的算。外部内容写的日子改不了主人说过的（D322），只记上这一处。"""
        segment = segments[number]
        join(segment, claim)
        segment.take_start(claim)
        if claim.external and segment.owned:
            return
        segment.end, segment.agreed = claim.end, not claim.closes
        segment.cut = (
            (claim.valid_to, claim.valid_to_precision, claim.valid_to_basis) if claim.valid_to is not None else None
        )
        mark_ahead(number, claim)

    def restate(number: int, claim: RelationClaimView) -> None:
        """又说了一遍已经结束了的那一段，归它。它只是到说好的那天为止、这一处又写了别的哪天的，改它到哪天（D342）；写的那天碰着后面那一段
        开始了的不改，冻结着的不改。还没到说好的那天就说它结束了、没写哪天的，也改：哪天结束的不知道，空着。"""
        one = segments[number]
        later = [
            other.began(claim)[0]
            or min(
                (member.said_day for member in other.members if not member.closes), default=None
            )  # 没写的：最早说它在那天
            for index, other in enumerate(segments)
            if index != number and other.identity == one.identity and not other.held and not denied(other)
        ]
        if (
            one.agreed
            and (agreed_end := one.end) is not None
            and (not one.frozen or claim.claim_id in frozen_claims)
            and (
                claim.closes and agreed_end > claim.said_day
                if (revised_end := claim.end) is None
                else not any(start is not None and agreed_end < start <= revised_end for start in later)
            )
        ):  # type: ignore[operator]
            revise(number, claim)
            return
        join(one, claim)
        one.take_start(claim)  # 那一段的开始跟着更早的说法走，后面认“是不是更早的一段”照它（H3.23 A8）

    def displace(index: int, claim: RelationClaimView) -> None:
        """从这一处说的那天起在这一家了（index 那一段）：别家说好到哪天、那天还没到的那一段，只到换的那天，被它替代（D342）；不然前一段照旧
        写到说好的那天，两家同一天都在。早先给这一家让过位的也一样（先说 25 号起在乙，甲就写到 25 号；又说现在在乙、到 15 号，甲只到现在）。
        冻结着的、等主人定的不动；外部内容说的换不掉主人说过的；主人定过两边都留的并排。"""
        mine = segments[index]
        if (
            not one_at_a_time
            or cut_only is not None
            and claim.claim_id not in cut_only
            or mine.pending is not None
            or claim.claim_id in both
        ):
            return
        day, left = claim.start or claim.said_day, finished(mine)
        for number in sorted(ahead):
            one = segments[number]
            if (
                one.identity == mine.identity
                or one.frozen
                or one.pending is not None
                or not (
                    one.agreed
                    or one.superseded_by is not None
                    and segments[one.superseded_by].identity == mine.identity
                )
                or shielded(number, claim)
            ):
                continue
            stop = finished(one)
            since = one.began(claim)[0] or min(
                member.said_day for member in one.members
            )  # 没写开始的：最早哪天有人说它在
            if stop is not None and stop > day and (left is None or since < left):
                one.end, one.agreed = None, False
                _cut(one, claim, index)
                mark_ahead(number, claim)
                if claim.correction is not None:
                    over(number, claim)

    def rejoin(number: int, claim: RelationClaimView) -> TimelineSegment:
        """后一段哪天开始只有来信说过，主人又说他这时就在了：那个日子不算（began）。和说好到哪天的前一段接得上的，还是一段，合回去（D342 的
        审阅），不然两段都没写哪天开始，同一天答两遍。接不上的（合起来也早到头了、中间到过别家）是又说在了，照旧两段；来信那几处归前一段，留在
        这一段，查询会当它从来信那天就在了。"""
        displace(number, claim)
        mine = segments[number]
        front = max(
            (
                index
                for index, one in enumerate(segments)
                if one.agreed and one.end is not None and one.identity == mine.identity and not one.frozen
            ),
            key=lambda index: segments[index].end or date.min,
            default=None,
        )  # type: ignore[arg-type,return-value]
        if front is None or mine.frozen or mine.pending is not None:
            return mine
        front_end = segments[front].end
        assert front_end is not None  # 候选只含已约定结束日的分段
        whole = made_of(mine.identity, segments[front].members + mine.members)
        due = whole.own_due or whole.due
        if (
            due is not None
            and due.end is not None
            and due.end <= claim.said_day
            or one_at_a_time
            and any(  # type: ignore[operator]
                one.identity != mine.identity and (stop := finished(one)) is not None and stop > front_end
                for one in segments
            )
        ):
            for member in part(number, lambda member: member.start is not None):
                join(segments[front], member)
            return segments[number]
        segments[number], segments[front] = (
            whole,
            TimelineSegment(mine.identity, closed=True, held=True),
        )  # 空了的那一段，最后不算
        for one in segments:
            if one.superseded_by == front:
                one.superseded_by = number
        return whole

    def same_fix(one: RelationClaimView, other: RelationClaimView) -> bool:
        """两处是主人同一次纠正说的：有同一句证据，或者是同一句纠正词（同一条消息里分两句说的，第二轮审阅第 7 条）。"""
        return bool(set(one.sentences) & set(other.sentences)) or (
            one.correction is not None and one.correction == other.correction
        )

    def same_words(one: TimelineSegment, claim: RelationClaimView) -> bool:
        """外部说的这一处，是不是把主人否过的那一段（one，说的是同一样）又说了一遍：哪天开始的，要说的是同一天；别的，没写日子，或者写的
        日子不晚于主人定的那天（更晚的是新的事）。"""
        if one.differs == EARLIER:
            return claim.start in {member.start for member in one.members}
        if one.differs == "paused" and claim.paused_at is not None:
            day, precision = date_bounds(claim.paused_at), claim.paused_at_precision
        else:
            day, precision = (
                date_bounds(claim.valid_to if claim.closes else claim.valid_from),
                (claim.valid_to_precision if claim.closes else claim.valid_from_precision),
            )
        if (
            day is None or precision == "minute" and day[0] == claim.said_day
        ):  # 说得不干脆、没写哪天的，判的时候拿说话那一刻顶上：也算没写
            return True
        return day[1 if claim.closes else 0] <= one.rejected.date()  # type: ignore[union-attr]

    def turned_down(identity: str, claim: RelationClaimView, current: int | None) -> bool:
        """主人定过“留原来的”（A9）：外部说的这一处不算，自己一段，不占位子，也不再问；那时候还在等的别的外部说法一样不算了。外部后来
        又说了一遍一样的，归那一段，只要主人说的那一条还在；写的日子比主人定的那天还晚的是新的事，照常问。碰上冻结着的不在这里管（照
        “和冻结的冲突”那一对定的）。返回 True 是这一处在这里放好了。"""
        when = rejected.get(claim.claim_id)
        left = back_again(identity, claim)
        about = ENDED if claim.closes else claim.state if left is not None else differs(current, claim)
        if when is None:
            again = next(
                (
                    one
                    for one in segments
                    if one.rejected is not None
                    and one.identity == identity
                    and one.differs == about
                    and one.against is not None
                    and (one.against == left if left is not None else not segments[one.against].closed)
                    and same_words(one, claim)
                ),
                None,
            )
            if again is None and claim.closes and current is not None:
                # “从甲转到乙”，“在乙”他否过了：说甲结束了的这一半一样不算，不另问
                moved = next(
                    (
                        one
                        for one in segments
                        if one.rejected is not None
                        and one.against == current
                        and one.differs is None
                        and not standing_of.get(one.identity, set()).isdisjoint(claim.sentences)
                    ),
                    None,
                )
                if moved is not None:
                    again = TimelineSegment(
                        identity, closed=True, end=claim.end, rejected=moved.rejected, against=current, differs=ENDED
                    )
                    segments.append(again)
            if again is None:
                return False
            join(again, claim)
            again.take_start(claim)
            return True
        mine = segments[current] if current is not None else None
        if (
            mine is not None
            and (mine.frozen or about is None and not waiting(mine))
            or any(segments[number].frozen for number in holders)
        ):
            return False  # 冻结着的；和主人现在说的正好一样的：照常接上
        held = (
            left
            if left is not None
            else current
            if about is not None
            else next(
                (
                    number
                    for number in holders
                    if segments[number].identity != identity and not waiting(segments[number])
                ),
                None,
            )
        )
        if mine is not None and about is None:
            number = current  # 还在等的那一段里有了定过的这一处（更早的一封信晚到）：整段都不算
        else:
            number = len(segments)
            segments.append(
                TimelineSegment(identity, closed=True, end=claim.end if claim.closes else None, differs=about)
            )
        one = segments[number]  # type: ignore[index]
        join(one, claim)
        one.take_start(claim)
        one.pending = one.conflict_with = None
        one.rejected, one.against = parse_aware(when), held
        if not claim.closes:
            drop(number, held, when)  # type: ignore[arg-type]
        for other, rival in enumerate(segments):  # 否的是哪天开始的，管不到在哪家、停没停；反过来也一样
            if (
                held is not None
                and waiting(rival)
                and rival.conflict_with == held
                and not rival.both
                and (rival.differs == EARLIER) == (about == EARLIER)
            ):
                refute(other, held, when)
        return True

    def stand(number: int, claim: RelationClaimView) -> None:
        """主人亲口说的这一处落在 number 这一段上：外部内容先说的、对不上的那几处记到它头上——说它结束了、主人这一句本来会归进去的，
        等主人定；主人定过“留原来的”，定的时候他说的就是这一段了，是它顶着的。"""
        mine = segments[number]
        if not claim.owner or claim.closes or not mine.owned:
            return
        ended = [
            other
            for other in closed_homes(mine.identity, claim)
            if segments[other].outside and segments[other].superseded_by is None
        ]
        for other in ended:  # 说过几回的，只问最后说的那一回
            if other == max(ended, key=lambda one: claim_order(segments[one].members[-1])):
                wait_for(other, number)
            else:
                refute(other, number, claim.said_from)
        for one in segments:
            if one.rejected is None or one.against is not None and claim.said_from_epoch > one.rejected.timestamp():
                continue
            if any(member.closes for member in one.members):
                one.against = number if one.identity == mine.identity else one.against
            elif (
                (one.identity == mine.identity)
                if one.differs is not None
                else (one.identity != mine.identity and number in holders)
            ):
                one.against = one.superseded_by = number
                one.superseded_at = next(
                    rejected[member.claim_id] for member in one.members if member.claim_id in rejected
                )

    for identity, claim in events:
        start, end = claim.start, claim.end
        current = open_of.get(identity)
        guarded = claim.claim_id in guarded_claims
        added = claim.claim_id.startswith(DIRECTIVE_PREFIX)
        if added and (current is None or segments[current].guarded or shielded(current, claim)):
            continue  # 软变化判出来加给旧的那一处：旧的那时已经不现行了，或者是主人冻结着的、亲口说的（外部内容说的），不改它
        if claim.claim_id in holds:  # 判断 C 拿不准的：自己一段挡着，等主人
            held = TimelineSegment(identity, closed=True, pending="manual_review", held=True)
            held.add(claim)
            held.take_start(claim)
            segments.append(held)
            continue
        if claim.external and turned_down(identity, claim, current):
            continue
        # 外部内容说的、还在等主人定的那几段，主人（Bot、同事）说这一句时当没有：该顶掉谁、算不算旧事，都照没有外部内容那样算（A9）。
        # 说的正好是那一家的，最后要另起一段时再并进它那一段
        unseen = () if claim.external else tuple(number for number, one in enumerate(segments) if waiting(one))
        adopted = None
        if current in unseen and not claim.closes and not added and not segments[current].both:  # type: ignore[index]
            adopted, current = current, None
        if claim.claim_id in candidates or claim.claim_id in finance:
            # 软变化的候选（J4.4 第 4 段）：会改到组里这句话以前说的（结束、暂停或者又生效、结束以后又开始、换一家）先挡住，
            # 自己一段，不改旧的、不顶掉旧的，判了再照结论；组里以前没说过的、只是又说了一遍的、同一句话里说的（不是“以前”，
            # 和 javmem.application.extraction.soft.find 配旧的一样）照常。财务投资的纠正（J4.6）一样挡，挡住的是 manual_review，等主人说照改
            def earlier(one: TimelineSegment) -> bool:  # 同一分钟里紧接着说的也分先后，和事实一样（H3.23 复核）
                return any(said_after(claim.spoken, member.spoken) for member in one.members)

            live = [
                one for number, one in enumerate(segments) if not one.held and number not in unseen and earlier(one)
            ]
            change = False
            # 亲属放在一起走时（cut_only），只有纠正那几处顶掉别的；软变化的候选照亲属原来的规矩（第一轮审阅第 14 条）
            one_way = one_at_a_time and (cut_only is None or claim.claim_id in cut_only)
            if live:
                if claim.closes:  # 纠正不当旧事（审阅第 1 条）
                    change = (
                        current is not None
                        and earlier(segments[current])
                        and closed_home(identity, claim) is None
                        and not (claim.correction is None and old_story(identity, claim, current))
                    )
                elif (None if guarded else closed_home(identity, claim)) is None:
                    if current is not None:
                        change = earlier(segments[current]) and claim.state != segments[current].state
                        if not change and claim.correction is not None and one_way:
                            # 纠正成正管着的这一条：会顶掉同组别的没冻结的那几条（第一轮审阅第 3 条）
                            change = any(
                                segments[number].identity != identity
                                and not segments[number].frozen
                                and earlier(segments[number])
                                for number in holders
                            )
                    else:
                        others_now = [
                            number
                            for number in holders
                            if segments[number].identity != identity
                            and number not in unseen
                            and earlier(segments[number])
                        ]
                        # 写了开始日子、比正管着的都早的，只补历史（D153 第 1 条），不改现在的：不挡（第三轮审阅 N4）。
                        # 主人纠正的不是补历史，是换掉（第一轮审阅第 1 条）
                        history = before_all(claim, others_now) and not any(
                            outlasts(number, claim) for number in others_now
                        )
                        change = any(one.identity == identity for one in live) or (
                            one_way and bool(others_now) and not history
                        )
            if change and claim.claim_id not in candidates:
                # 财务投资的纠正碰到冻结着的那一条：冻结的优先，照 J4.4 进“和冻结的冲突”，不再另挡一次（只问一次）；
                # 要改的是组里别的没冻结的，照挡（第一轮审阅第 7 条）
                touches_frozen = (
                    current is not None
                    and segments[current].guarded
                    and (claim.closes or claim.state != segments[current].state)
                )
                if not claim.closes and one_way:
                    touches_frozen = touches_frozen or any(
                        segments[number].guarded for number in holders if segments[number].identity != identity
                    )
                change = not touches_frozen
            if change:
                held = TimelineSegment(
                    identity,
                    closed=True,
                    held=True,
                    pending="soft_change" if claim.claim_id in candidates else "manual_review",
                )
                held.add(claim)
                held.take_start(claim)
                segments.append(held)
                continue
        if claim.closes:
            # 判了结束的（放出来的、判出来加给旧的那一处）：结束现在这一段，不看是不是旧事、又说了一遍哪一段（第三轮审阅 S1）
            forced_end = claim.claim_id in forced or added
            if (
                current is None
                and identity in gone
                and answers(claim)
                and not older_than(claim, segments[gone[identity]])
            ):
                settle(
                    gone[identity], claim, still=True
                )  # 他自己、外部又说它结束了，和他说的一样：外部内容说它还在的那几处不用问了
            home = None if forced_end else closed_home(identity, claim)
            if (
                home is None
                and not forced_end
                and claim.correction is None
                and start is None
                and end is not None
                and current is not None
            ):
                # 现在这一段是主人过了说好的那天又说在了、另起的（INV-7-4）：说它哪天结束、那天早于他说在的那天的，说的是到说好的那天为止的
                # 前一段（Bot 照旧表又念一遍“12 号结束”），归它；不然结束的是后一段，说法是 14、16 号的，结束却写 12 号（第六任 12-19 审阅）
                # 只管这一种：现在这一段没写哪天开始（standing 每一段都有；D342 那种“到 15 号”“17 号起”的后一段写了开始，说它“18 号结束”
                # 结束的就是它，不挂到前一段上，第六任 12-19 二审）
                since = segments[current].standing
                if since is not None and end < since and segments[current].began(claim)[0] is None:
                    home = next(
                        (
                            number
                            for number in reversed(range(len(segments)))
                            if number != current
                            and segments[number].identity == identity
                            and segments[number].agreed
                            and segments[number].closed
                            and not segments[number].frozen
                            and not segments[number].held
                            and not denied(segments[number])
                            and ((began := segments[number].began()[0]) is None or began <= end)
                        ),
                        None,
                    )
            if (
                home is not None
                and current is not None
                and segments[home].agreed
                and (home_end := segments[home].end) is not None
                and home_end > claim.said_day
                and shielded(home, claim)
            ):  # type: ignore[operator]
                set_aside(
                    current, claim, ENDED
                )  # 主人说好的那天还没到，来信说这一段（写明了哪天开始的）结束了：和没写明的一样，先问他
                continue
            past = old_story(identity, claim, current)
            front = None
            if home is None and claim.correction is None and claim.claim_id not in frozen_claims:
                front = running(
                    identity, claim.said_day if forced_end else end or claim.said_day
                )  # 判出来的日子可能比说好的还晚：看说的那天
            if front is not None and not shielded(front, claim):
                # 说它结束了、判了它结束的那天，还在说好的前一段里（“到 15 号”“25 号起”，12 号说转走了）：结束的是前一段，后一段照旧（D342）
                revise(front, claim)
                continue
            if claim.correction is not None and past and home is None:
                stint = earlier_stint(identity, end, current)
                if stint is not None:
                    # 纠正的是这条关系更早那一段的结束（“那次是去年 6 月就走了”）：改那一段，现在这一段照旧（第二轮审阅第 2 条）
                    segment = segments[stint]
                    join(segment, claim)
                    segment.cut, segment.end, segment.corrected_by = _written_end(segment, claim), end, claim
                    continue
            # 主人纠正的不当“开始以前就结束了的旧事”，照结束现在这一段办（第一轮审阅第 1 条）
            if home is None and current is not None and (forced_end or claim.correction is not None or not past):
                segment = segments[current]
                if shielded(current, claim):  # 主人亲口说的，外部内容说它结束了：不结束它，等主人定（H3.23 A9）
                    set_aside(current, claim, ENDED)
                    continue
                if segment.guarded and not guarded:
                    # 冻结着的一直现行（和不被顶掉一样）：别人说它结束了，不结束它。这一处自己一段，进待确认，主人定
                    new = TimelineSegment(
                        identity, closed=True, end=end, pending="frozen_conflict", conflict_with=current
                    )
                    join(new, claim)
                    new.take_start(claim)
                    segments.append(new)
                    continue
                join(segment, claim)
                segment.take_start(claim)
                segment.closed, segment.end = True, end
                if claim.correction is not None:  # 主人说它不对、早就没了（J4.6）：这一段记着是被这一处纠正掉的
                    segment.corrected_by = claim
                    if past:  # 写的结束早于这一段的开始（开始多半是 L3 照说话那天写的）：结束那天空着，不写出结束早于开始的一段
                        segment.cut, segment.end = (None, "unknown", None), None
                del open_of[identity]
                over(current, claim)
                if current in holders:
                    holders.remove(current)
                if waiting(segment):  # 外部内容说的那一条自己也结束了：没什么要问的了
                    segment.pending = segment.conflict_with = None
                freed = settle(current, claim)
                if (
                    len(freed) > 1
                ):  # 外部的同一句里说了两家（“在东岸或者松岚”），主人那一条没了：和 R12 一样，两个都留、都问
                    for number, other in zip(freed, freed[1:] + freed[:1]):
                        segments[number].pending, segments[number].conflict_with = "other", other
                continue
            if home is None and current is None:
                # 主人纠正的同一句话里，新的先走、已经顶掉了它（“是阚星野负责的，不是宓春生”，J4.6）：说它结束的这一处归被顶掉
                # 的那一段，不另起一段；原话写了它哪天结束的，照原话（第一轮审阅第 4 条）
                swapped = next(
                    (
                        number
                        for number in reversed(range(len(segments)))
                        if segments[number].identity == identity
                        and (by := segments[number].corrected_by) is not None
                        and by.correction is not None
                        and same_fix(claim, by)
                    ),
                    None,
                )
                if swapped is not None:
                    join(segments[swapped], claim)
                    over(swapped, claim)
                    if claim.valid_to is not None:
                        segments[swapped].cut = _written_end(segments[swapped], claim)
                    continue
            if home is None and not guarded and not forced_end and start is None and claim.valid_to is not None:
                # 又说了一遍已经结束了的那一段（真调测试题 K25：D83 回答那一包，Bot 问“你说……上个月就兑付了，去掉吗”、主人
                # “对，改吧”，L3 又抽成一处“已结束、到 10 月”，没写开始日子）：结束日子的写法和已经结束的那一段一样的，归那一段，
                # 不另起一段（J4.6）；几段都一样的归最近的那一段。冻结的那一段不归进去（没有说法的冻结关系会照新说法重算），
                # 写法不一样（写到哪一天的和只写到哪个月的）不算（K25 审阅）
                home = next(
                    (
                        number
                        for number in reversed(range(len(segments)))
                        if segments[number].identity == identity
                        and segments[number].closed
                        and not segments[number].held
                        and not segments[number].frozen
                        and not denied(segments[number])
                        and claim.valid_to in written_ends(segments[number])
                    ),
                    None,
                )
            before = stint_before(claim, identity) if home is None and not forced_end else None
            if before is not None:  # 说好到哪天的那一段，其实哪天就结束了（D342）
                revise(before, claim)
                continue
            if home is None:  # 现在这一段开始以前就结束了的旧事（或者这条关系第一次被说起就是已经结束了的）
                segment = TimelineSegment(identity, closed=True, end=end)
                join(segment, claim)
                segment.take_start(claim)
                segments.append(segment)
                over(len(segments) - 1, claim)
                continue
            restate(home, claim)
            over(home, claim)
            continue
        # 先看是不是又说了一遍前面已经结束了的那一段（和打分的合法一样）；冻结着、没结束的不归到已经结束了的那一段里去
        home = None if guarded else closed_home(identity, claim)
        if home is not None:
            restate(home, claim)
            displace(home, claim)
            continue
        if (
            current is not None
            and claim.correction is None
            and segments[current].pending is None
            and not (claim.external and (segments[current].owned or segments[current].guarded))
        ):
            # 同一条关系说的是另一段（D342）。主人在纠正的不分，改的是这一段的日子；外部内容写的日子改不了主人说过的、冻结着的那一段
            # （D322），也不在这里分。还在等主人定的不分：分出来的那一段就不用问了，也会多问一遍；他定了用它，再照他说的分
            segment = segments[current]
            due, began = segment.until(claim), segment.began(claim)[0]
            his = claim.external and any(
                one.identity != identity
                and one.owned
                and (one.agreed or one.superseded_by == current)
                and (stop := finished(one)) is not None
                and stop > (start or claim.said_day)
                for one in segments
            )
            if (
                end is not None and began is not None and end < began and not his
            ):  # 来信写的那几天，主人说的是在别家：日子不算
                # 说好到哪天为止，那天早于现在这一段的开始（先说“25 号起”，又说“到 15 号为止”）：是前面的一段，现在这一段不动。前面已经
                # 有一段的（“到 15 号”“25 号起”，又说“到 18 号”），改的是它到哪天，不另起
                next_start = began
                before, early = stint_before(claim, identity), []
                if before is None:
                    # 早先说过、说的其实是前一段的，跟着过去：没写哪天开始，到期日也没写、或者早于后一段的；来信写的开始早到前一段里去了的
                    # （Bot 说“28 号起”，来信说“19 号起”，主人说“到 21 号”）
                    early = part(
                        current,
                        lambda member: (
                            member.start <= end
                            if member.start is not None
                            else member.end is None or member.end < next_start
                        ),
                    )
                    before = len(segments)
                    segments.append(made_of(identity, early, closed=True))
                revise(before, claim)
                for member in [*early, claim]:  # 跟着过来的，说的那天就在这一家了
                    displace(before, member)
                continue
            if (
                start is None
                and claim.state == "active"
                and not claim.external
                and segment.outside
                and began is not None
                and began > claim.said_day
                and (end is None or end <= began)
            ):
                # 后一段只有来信说过、还没到：主人、Bot 说的“在东岸”“到几号”说的是前一段，那一段还没到头
                before = running(identity, claim.said_day)
                if before is not None:
                    if end is not None:
                        revise(before, claim)
                    else:
                        join(segments[before], claim)
                    continue
            theirs = (
                due is not None and guarded and segment.guarded and due.claim_id not in guarded_claims
            )  # 两处都冻结着，到期日是别人写的
            # 主人亲口说还在（没写日子），说好的到期日已经过了（INV-7-4 那一种：来信说到 12 号，他 14 号说还在）：是又说在了，从他说的那天算，
            # 过了的到期日不算（和 rejoin 里“合起来也早到头了”的一样）。Bot、来信照旧表念一遍的分不出是延了还是早到期了，不算；冻结着的不动
            # 这一段里已经有 Bot、主人写的“以后哪天起”（说好的那天以后的开始）的不算：那是另一种说不清的，照原来的办
            again = (
                start is None
                and end is None
                and claim.owner
                and not claim.external
                and claim.state == "active"
                and due is not None
                and due.end is not None
                and due.end < claim.said_day
                and not segment.guarded
                and not guarded  # type: ignore[operator]
                and not any(
                    member.start is not None and member.start > due.end and not member.external
                    for member in segment.members
                )
            )
            begins = start if start is not None else claim.said_day if again else None
            if (
                begins is not None
                and due is not None
                and (until := due.end) is not None
                and until < begins
                and not theirs
            ):
                # 写的开始晚于这一段说好的到期日（“到 15 号”以后又说“25 号开始”）：是下一段，这一段就到那天为止
                if segment.guarded and not guarded:  # 冻结着的不结束它：这一处自己一段，等主人定
                    next_segment = TimelineSegment(
                        identity, closed=True, pending="frozen_conflict", conflict_with=current
                    )
                    join(next_segment, claim)
                    next_segment.take_start(claim)
                    segments.append(next_segment)
                    continue
                # 已经说过后一段的，跟着过去。主人又说在了的那种不跟：那几处只会是来信写的（上面排除了别人写的），归前一段（和 rejoin 一样）
                late = [] if again else part(current, lambda member: member.start is not None and member.start > until)
                segment = segments[current]
                segment.closed, segment.end, segment.agreed = True, due.end, True
                segment.cut = (due.valid_to, due.valid_to_precision, due.valid_to_basis)
                mark_ahead(current, claim)
                index, next_segment = len(segments), made_of(identity, [*late, claim])
                segments.append(next_segment)
                open_of[identity] = index  # 接着管的还是这一条关系，换成后一段
                holders = [index if number == current else number for number in holders]
                for number, one in enumerate(segments):
                    if one.rejected is not None and one.against == current:
                        one.against = index  # 主人否过的：来信再说一遍，拿后一段认，不再问
                    if not waiting(one) or one.conflict_with != current or one.differs is not None:
                        continue
                    if answers(claim) and not one.both:  # 他自己又说了一遍还在这一家：来信说的别家不用问了
                        refute(number, index, claim.said_from)
                    else:  # Bot 又念了一遍，不算他答过：照旧问，拿后一段问
                        one.conflict_with, one.against = index, index
                settle(current, claim)  # 问前一段停没停、结束了没的，不用问了
                stand(index, claim)
                continue
        if current is not None:
            about = differs(current, claim)
            if about is not None:  # 外部内容说先停了、又在做了、开始得更早：主人说过、点过的照旧，先问（D322）
                set_aside(current, claim, about)
                continue
            segment = segments[current]
            began = segment.began()[0]
            join(segment, claim)
            segment.take_start(claim)
            if began is not None and segment.began()[0] is None:
                segment = rejoin(current, claim)
            elif start is not None:
                displace(current, claim)  # 把开始说早了（“25 号起”改成“15 号起”）：给它让位的别家也跟着早（INV-7-5）
            if current in unseen and not added:  # 主人定过两边都留的，主人（Bot、同事）自己也这么说了：并排，不用再等
                segment.pending = segment.conflict_with = None
            if segment.owned and answers(claim):
                # 他自己又说了一遍、外部自己又说回来了：外部内容中间说的那几条算被它替代了，哪天没的不知道，空着。主人定过两边都留的照留
                for number in [
                    number
                    for number in holders
                    if waiting(segments[number])
                    and segments[number].conflict_with == current
                    and not segments[number].both
                ]:
                    refute(number, current, claim.said_from)
            if segment.owned or segment.guarded:
                settle(current, claim, still=True)
                stand(current, claim)
            if claim.correction is not None and one_at_a_time and (cut_only is None or claim.claim_id in cut_only):
                # 纠正成正管着的这一条（两种亲属原来都现行、负责两边都留过、同一句话里两个）：同组以前就现行的、没冻结的那几条
                # 结束，记着被纠正（第一轮审阅第 3 条）。冻结的照旧；和冻结的在冲突里的照旧等主人定；和这一处同一句来的
                # （R12 的另一半，“是阚星野负责，宓春生也在帮忙”）不结束，照 R12 两个都问（第二轮审阅第 1、6 条）
                mine = set(claim.sentences)
                beaten = [
                    number
                    for number in holders
                    if segments[number].identity != identity
                    and not segments[number].frozen
                    and (segments[number].pending != "frozen_conflict" or waiting(segments[number]))
                    and not mine & {sentence for member in segments[number].members for sentence in member.sentences}
                ]
                for number in beaten:
                    replace_with(number, claim, current)
                    if segments[number].pending == "other":
                        segments[number].pending = segments[number].conflict_with = None
                if beaten:
                    if segment.pending == "other" and segment.conflict_with in beaten:
                        segment.pending = segment.conflict_with = None
            continue
        others = [number for number in holders if segments[number].identity != identity] if one_at_a_time else []
        # 主人亲口说的正管着、这一处全是外部内容说的（H3.23 A9）：不管是不是同一句来的，都等主人定，不当成 A 或 B
        kept = [number for number in others if shielded(number, claim)]
        # R12：同一句话里两个，分不出是“A 或 B”还是“A 和 B 一起”：都留着，都进待确认（按证据句认，不看先后，第二轮审阅 S4）。
        # 只看别的那条说它现在还在的几处：同一句里说旧的已结束、新的生效（“不是甲，是乙”“从甲转到乙”），是换掉，不是 A 或 B
        mine = set(claim.sentences)
        same_moment = [
            number
            for number in others
            if not segments[number].frozen
            and number not in unseen
            and mine & standing_of.get(segments[number].identity, set())
        ]
        beats = cut_only is None or claim.claim_id in cut_only  # 亲属：不是纠正的，几种照旧都留着（J4.6）
        # D153 第 1 条：后说的讲的是更早的事，只补历史，现在的不动。冻结的（主人定的）不当历史；等主人定的、主人这一句压过去的外部内容
        # 不算“现在的”
        rulers = [number for number in others if not waiting(segments[number]) and not outlasts(number, claim)]
        if claim.external and any(
            his_until(segments[number].identity, start or claim.said_day, begun=True) for number in others
        ):
            rulers = []  # 那几天主人说的是在别家：不当成更早的旧事补进去，先问他
        if (
            beats
            and claim.claim_id not in frozen_claims
            and (kept or not same_moment)
            and start is not None
            and before_all(claim, rulers)
        ):
            # 别家说好到哪天的那一段（D342），开始得比这一处晚的，先碰着的是它
            rulers += [
                number
                for number, one in enumerate(segments)
                if one.agreed
                and one.identity != identity
                and one.pending is None
                and (start_of := one.began(claim)[0]) is not None
                and start_of > start
            ]
            first = min(rulers, key=lambda number: segments[number].began(claim)[0])  # type: ignore[arg-type,return-value]
            boundary = segments[first].began(claim)
            bygone = TimelineSegment(
                identity,
                closed=True,
                cut=(str(boundary[1]), boundary[2], None),
                superseded_by=first,
                superseded_at=claim.said_from,
            )
            join(bygone, claim)
            bygone.take_start(claim)
            segments.append(bygone)
            mark_ahead(len(segments) - 1, claim)
            displace(len(segments) - 1, claim)
            continue
        left = back_again(identity, claim)
        if left is not None:  # 主人说它结束了，外部内容又当它还在：先问（D322）
            set_aside(left, claim, claim.state)
            continue
        if (
            adopted is not None
        ):  # 外部内容先说的那一段，主人（Bot、同事）自己也这么说了：从这一句起照常顶掉别的（H3.23 A9）
            index, new = adopted, segments[adopted]
            holders = [number for number in holders if number != index]
        else:
            index, new = len(segments), TimelineSegment(identity)
            segments.append(new)
        join(new, claim)
        new.take_start(claim)
        open_of[identity] = index
        if (
            not claim.external and (left := gone.pop(identity, None)) is not None
        ):  # 主人、Bot、同事说它又在了：外部说过的那几处不用问了
            for number in [
                number
                for number, one in enumerate(segments)
                if one.pending == "frozen_conflict" and one.conflict_with == left
            ]:
                refute(number, index, claim.said_from)
        if claim.correction is not None and one_at_a_time:
            # 同一句纠正里先说了旧的哪天结束、再说新的（“宓春生 10 月就不管了，现在是阚星野”）：旧的那一段指着新的，
            # 和新的先走时一样（第一轮审阅第 4 条）
            for corrected_segment in segments:
                by = corrected_segment.corrected_by
                if (
                    corrected_segment.identity != identity
                    and corrected_segment.closed
                    and corrected_segment.superseded_by is None
                    and by is not None
                    and by.closes
                    and same_fix(by, claim)
                ):
                    corrected_segment.superseded_by, corrected_segment.superseded_at = index, claim.said_from
                    corrected_segment.cut = corrected_segment.cut or _written_end(corrected_segment, by)
        frozen = [number for number in others if segments[number].frozen]
        if not one_at_a_time:
            pass
        elif not others:
            holders = [number for number in holders if segments[number].identity == identity] + [index]
        elif not beats:
            holders.append(index)
        elif new.frozen:  # 冻结的（主人定的）不被顶掉、也不当历史：顶掉没冻结的；两条都冻结的都现行（和事实一样）
            for number in others:
                if not segments[number].frozen:
                    replace_with(number, claim, index)
            holders = [number for number in holders if segments[number].frozen] + [index]
        elif same_moment and not kept:
            new.pending, new.conflict_with = "other", same_moment[0]
            for number in same_moment:
                segments[number].pending, segments[number].conflict_with = "other", index
            holders.append(index)
        elif frozen or kept:
            # 正管着的冻结着，或者是主人亲口说的、新的全是外部内容说的（H3.23 A9）：不顶掉，新的进待确认（frozen_conflict）。碰上冻结的，
            # 别的照常被新的顶掉（和事实一样，第二轮审阅 S3）；碰上主人亲口说的，新的还没作数，只顶掉外部内容以前说的别家（一回只问
            # 最后说的那一家；同一句里说了两个的互相不顶，各自等主人定；主人定过两边都留的照留；Bot 又念他定过不用的那一家，不顶外部说的）
            new.pending, new.conflict_with = "frozen_conflict", (frozen or kept)[0]
            new.against = None if frozen else kept[0]
            for number in others:
                one = segments[number]
                if (
                    number in frozen
                    or number in kept
                    or claim.echo
                    and one.pending == "frozen_conflict"
                    or kept
                    and (not waiting(one) or one.both or mine & standing_of.get(one.identity, set()))
                ):
                    continue
                replace_with(number, claim, index)
            holders = [number for number in holders if number in others] + [index]
        else:
            for number in others:
                if outlasts(number, claim):
                    wait_for(number, index)
                else:
                    replace_with(number, claim, index)
            holders = [number for number in others if waiting(segments[number])] + [index]
        displace(index, claim)
        stand(index, claim)
    order = sorted(
        (number for number, one in enumerate(segments) if one.members),
        key=lambda number: min(claim_order(claim) for claim in segments[number].members),
    )
    position = {old: new for new, old in enumerate(order)}
    result = [segments[number] for number in order]
    for segment in result:
        if segment.superseded_by is not None:
            segment.superseded_by = position[segment.superseded_by]
        if segment.conflict_with is not None:
            segment.conflict_with = position[segment.conflict_with]
    return result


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


def state_run(claims: Sequence[RelationClaimView]) -> list[RelationClaimView]:
    """最后连着说是一个样子（暂停着，或者没暂停）的那几处（claims 按说的先后给）。"""
    run: list[RelationClaimView] = []
    for claim in claims:
        if run and (claim.state == "paused") != (run[-1].state == "paused"):
            run = []
        run.append(claim)
    return run


def _counted(claims: Sequence[RelationClaimView], said: bool) -> list[RelationClaimView]:
    """写了同一样日子的几处里算数的：主人说过的一段（said），主人、Bot、同事写过的，外部内容写的就不算了（H3.23 A9）。"""
    return [claim for claim in claims if not claim.external] or list(claims) if said else list(claims)


def summarize_segment(segment: Sequence[RelationClaimView], cut: str | None = None) -> RelationSummary:
    """一段的各列（见上面）。没有说法的冻结关系放进来的那一处不算（它自己的各列不动）。软变化判出来加给旧的那一处只算
    状态、日子（暂停、结束），说话人、最后说到、核对过没有只看真的说法（第三轮审阅小的第 1 条）。cut：被顶掉的，顶掉那天。"""
    stateful = [claim for claim in segment if not claim.shell] or list(segment)
    real = [claim for claim in stateful if not claim.pseudo] or stateful
    ordered = sorted(stateful, key=claim_order)
    first = min(real, key=claim_order)
    last = max(real, key=lambda claim: (claim.said_to_epoch, claim.claim_id))
    said = any(claim.owner for claim in stateful)
    closers = [claim for claim in ordered if claim.closes]
    if said and any(claim.valid_to and not claim.external for claim in closers):  # 哪天结束的，外部内容后来另写的不算
        closers = _counted(closers, said)
    closing = closers[-1] if closers else None
    ending = (
        closing
        if closing is not None
        else next(reversed(_counted([claim for claim in ordered if claim.valid_to], said)), None)
    )
    standing = min((claim.said_day for claim in stateful if claim.owner and not claim.closes), default=None)
    dated = [
        claim
        for claim in _counted([claim for claim in ordered if claim.start is not None], said)
        if standing is None or not claim.external or (claim.start is not None and claim.start <= standing)
    ]  # 外部内容补的开始日子，比主人说它在那天还晚：不要
    last_day = date_bounds(cut or (closing.valid_to if closing is not None else None))
    if last_day is not None and (said or cut):  # 外部内容补的开始日子，比这一段的结束还晚：不要
        dated = [claim for claim in dated if not claim.external or claim.start <= last_day[1]]  # type: ignore[operator]
    best = (
        min(
            dated,
            key=lambda claim: (claim.start, -_PRECISION_RANK.get(claim.valid_from_precision, 0), *claim_order(claim)),
        )
        if dated
        else None
    )
    due = ending.end if closing is None and ending is not None else None
    if due is not None and ending is not None and best is not None and best.start is not None and due < best.start:
        # 说好的到期日比开始还早：同一条关系的两段走的时候就分开了（relation_timeline），还凑在一起的，有一头是外部内容写的、或者主人
        # 纠正的。只留一头：外部内容写的让着别人写的，别的听后说的（D342）
        if (not best.external, claim_order(best)) > (not ending.external, claim_order(ending)):  # type: ignore[union-attr]
            ending = None
        else:
            best = None
    run = state_run(ordered)
    state = (
        "ended" if closing is not None else "paused" if run[-1].state == "paused" else "active"
    )  # 标了已结束的那一处自己就 closes
    paused = run[0] if state == "paused" else None  # 最后一段连着的暂停里最早那一处（D153 第 3 条：暂停从那天算）
    return RelationSummary(
        anchor=first.anchor,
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
