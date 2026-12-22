"""L1 规整：认出原文里哪些不是新的一手内容。

原文不动，句子不重切。L1 给每一句原文句（javmem.infrastructure.storage.raw_index.iter_sentences 切出来的，编号和原文索引一样）
贴一个标签，说它是什么、能不能当抽取的证据。L2 按标签切窗，L3 只从能当证据的句子里抽。

标签：

| 标签 | 是什么 | 在窗口里 |
| --- | --- | --- |
| new | 新说的话、新写的内容 | 能当证据 |
| header | 邮件头：主题、发件人、收件人、抄送、密送、附件名 | 能当证据 |
| forwarded | 邮件里转发的内容，按转述处理 | 能当证据 |
| attachment | 附件的正文，接在它属于的那句话、那封信后面 | 能当证据 |
| signature_info | 发件人自己的签名里写公司、职位、部门的那几行（D101） | 能当证据 |
| quoted_only | 邮件引的旧信里新写的话，整本账本里找不到原话的，最早的那一份（D101，哪几句由 load_queued 定） | 能当证据 |
| quoted | 引用的旧话：对话的 > [引用 …]，邮件的 > 行和原始邮件块 | 只帮着理解 |
| quote_header | 引用上面那句 “On … wrote:”，“-----Original Message-----”、网易的“---- Replied Message ----”和它下面的邮件头 | 只帮着理解 |
| signature | 邮件签名：-- 之后，结尾的 Best,/谢谢 到引用抬头之间的署名，“发自我的 iPhone”，免责声明，[cid:…] 图片占位 | 只帮着理解 |
| forward_header | 转发块的分隔线和它下面的邮件头 | 只帮着理解 |
| restatement | Bot 把前面别人刚说的话又说了一遍 | 只帮着理解 |
| attachment_ref | 只有附件写法、没有别的话：[user attachment] 名字、[图片:名字]、[文件:名字] | 只帮着理解 |
| protocol | Bot 之间同步用的消息：整句话以 [全大写_带下划线] 的标记开头 | 不进窗口 |
| machine_event | 整句话是一段 {"type": …} 的 JSON：系统事件、工具的审批记录 | 不进窗口 |
| withdrawn | 单条撤回了的句子 | 不进窗口 |

附件小节的说明不进窗口：它是 Bot 写的，查询接口里它的 origin 只有原文句会有。附件的正文进窗口，
跟着它属于的那句话（对话）、那封信（邮件）：接在那个 Unit 的后面，同进同出，太长了一起按句子拆开。
那句话、那封信整个撤回了（每一句都是 withdrawn），附件的正文也是 withdrawn。
摘要小节解析时就不在 Packet 里，它不算证据。

原文句的 origin（said、relayed、external）原样往后传，不在这里改。邮件整封都是 external，
附件的正文也是 external，转发块里的内容另外标 forwarded，并记下转发块里写的原作者。

邮件的主题、发件人那一句撤回了、信里别的句子还在的（按事实撤回，D73 第 16 条），这封信的 Unit 的说话人、
往后传的主题写成“[已撤回]”：窗口里这封信和它的附件的抬头写的是说话人。
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from javmem import extra_missing
from javmem.domain.intake.packet.model import ROLE_BOT, ChatSection, Packet, PacketHeader
from javmem.domain.intake.quotations import MOVED_CAUSE, copy_form, copy_key
from javmem.domain.intake.sentences import SECTION_ATTACHMENT, Sentence, iter_sentences, split_sentences

MIN_WITHDRAWN_CHARS = 4

# l1-v7：认网易邮箱的回复抬头、转发抬头（旧信头不带冒号），原始邮件块里套着的转发块也是旧信；
# 签名放宽（结尾问候到引用抬头之间的几行，中间可以有空行，邮编门牌号不算），免责声明、[cid:…] 图片占位当签名
# l1-v8（D93）：签名收紧又补回几种（一句话带着邮箱、地址的是正文，短的决定不是名字，系统通知只标那一行；
# 聊天账号、带小写词的名字、中文的职位地址认得出），两种免责声明不吞正文，几种回复抬头，几处长行线性
# l1-v9（D96）：电话的字样写着业务字段的才不算电话（l1-v8 卡得太死，第 1 箱的签名少认了一大半）；
# 带着发、送、往的地名，会、要、将开头的短行，用 | 隔开的一串数字，都不算签名；
# 折成两行的引用抬头，上一行要写着年份和时刻才并；公司名、地址、名字加职位、名单里的会、要、将不算说话；
# 课长、店长、线长、秘书长，长的地名；结尾的“总”整行要短；写明邮件是自动发的那种通知，后面有数字的是正文；
# 签名里的字样补繁体（電話、手機、聯絡人……）
# l1-v10（D99）：折成两行的引用抬头，上一行要以尖括号邮箱、逗号、名字结尾才并；字样里认 #，日在前的日期也不当电话；
# 签名里写公司、职位、部门的那几行能当证据（signature_info，D101）；邮件引的旧信按一封信再认一遍（old_kind），
# 整本账本里找不到原话的，最早的那一份引用当证据（quoted_only，D101，哪几句由 load_queued 按账本定、传进来）
# l1-v11（第五轮）：签名里写公司、职位的那一行，混着电话、聊天账号、地名邮编、分机号的照旧只当上文（第 52 条）
# 引的旧信里又转发了一封的，转发块的作者照它的 From 认（第 53 条）；回信的人插在直接引的那一封里、写着记号的话
# （[名字]、【名字】、<<名字>>），算回信的人新写的（D103 第 6 条，第 53 条）
# l1-v12（第六轮）：认插话的记号收紧（3 个字母以上的缩写、大小写照原样、不用 @ 前面拆出来的段，>> 紧跟着字的不认，
# 第 58 条）；签名里公司职位那一条放宽（第 59 条）
L1_VERSION = "l1-v12"

NEW = "new"
HEADER = "header"
FORWARDED = "forwarded"
ATTACHMENT = "attachment"
QUOTED = "quoted"
QUOTE_HEADER = "quote_header"
SIGNATURE = "signature"
# 签名里写公司、职位、部门的那几行（D101）：能当证据，是发件人自己写的。问候、名字、电话、邮箱、网址、地址照旧是 signature
SIGNATURE_INFO = "signature_info"
FORWARD_HEADER = "forward_header"
RESTATEMENT = "restatement"
ATTACHMENT_REF = "attachment_ref"
PROTOCOL = "protocol"
MACHINE_EVENT = "machine_event"
WITHDRAWN = "withdrawn"
# 邮件引的旧信里新写的话，整本账本里找不到原话的，最早的那一份（D101）：能当证据，写给模型时按转发的写法标出原作者，
# L4 一律算推断。哪几句由 load_queued 按账本定，normalize 的 quote_evidence 传进来
QUOTED_ONLY = "quoted_only"

TARGET_KINDS = frozenset({NEW, HEADER, FORWARDED, ATTACHMENT, SIGNATURE_INFO, QUOTED_ONLY})
# 引的旧信里这几种能当证据（D101）：旧信新写的话、转发的内容、签名里写公司职位部门的行。旧信的问候、署名、
# 电话地址、免责声明、引用抬头不能
QUOTE_CONTENT = frozenset({NEW, FORWARDED, SIGNATURE_INFO})
# 当原话的（D101）：能当证据的话，邮件头不算（“Re: 主题”谁都抄），只在引用里看到过的那一份也不算
ORIGINAL_KINDS = frozenset({NEW, FORWARDED, ATTACHMENT, SIGNATURE_INFO})
CONTEXT_KINDS = frozenset({QUOTED, QUOTE_HEADER, SIGNATURE, FORWARD_HEADER, RESTATEMENT, ATTACHMENT_REF})
DROPPED_KINDS = frozenset({PROTOCOL, MACHINE_EVENT, WITHDRAWN})

PRIVATE_TAG = "private"


@dataclass(frozen=True, order=True)
class Scope:
    """可见范围：包的分区加包的敏感标记（query-api 3.2）。范围不同的不进同一个窗口（D30）。"""

    partitions: tuple[str, ...]
    sensitive: tuple[str, ...]  # 敏感标记，privacy 是 private 的包多一个 private

    @classmethod
    def of(cls, header: PacketHeader) -> Scope:
        return cls(tuple(sorted(set(header.domain))), tuple(sorted(set(header.tags))))

    @property
    def private(self) -> bool:
        return PRIVATE_TAG in self.sensitive

    def as_dict(self) -> dict[str, list[str]]:
        return {"partitions": list(self.partitions), "sensitive": list(self.sensitive)}


@dataclass(frozen=True)
class Line:
    """一句原文句和 L1 给它的标签。文字逐字，和原文索引里的一样。"""

    sentence_id: str
    text: str
    kind: str
    origin: str  # 原文句的 origin，原样
    quoted: bool  # 原文句的 quoted，原样
    field: str | None = None  # 邮件头字段
    line_no: int | None = None
    sentence_no: int | None = None
    relayed_from: str | None = None  # 转发块的邮件头里写的原作者；邮件的引用行是引用抬头里写的人（D101）
    restates: tuple[str, ...] = ()  # 复述的是前面哪几句
    old_kind: str | None = None  # 邮件的引用行在它引的那封旧信里是什么（new、signature……，D101）
    inserted: bool = (
        False  # 回信的人插在引用里的话：从引用里认出来、改成 new 的（第五轮第 53 条），取包时还要过一遍撤回
    )
    span: tuple[int, int] | None = None  # 在这句话（这封邮件）的 Unit.source_text 里的位置，打码用
    attachment: int | None = None  # 附件的正文：第几块附件（原文索引的 section_no）
    attachment_name: str | None = None  # 附件名，写给模型的抬头用

    @property
    def target(self) -> bool:
        return self.kind in TARGET_KINDS

    @property
    def dropped(self) -> bool:
        return self.kind in DROPPED_KINDS


@dataclass(frozen=True)
class MailInfo:
    message_id: str
    thread_id: str
    in_reply_to: str | None
    subject: str


@dataclass(frozen=True)
class Unit:
    """对话的一句话（连同续行和引用行），或者一封邮件（邮件头加正文）。"""

    unit_id: str  # 对话 包号#小节.第几句话，邮件 包号#第几封
    packet_id: str
    revision: int
    source: str
    channel: str
    section_no: int
    line_no: int | None  # 对话是第几句话，邮件是空的
    speaker: str
    speaker_role: str
    said_at: datetime
    origin: str
    lines: tuple[Line, ...]
    mail: MailInfo | None = None
    part: int = 0  # L2 把太长的一句话拆开时，第几段
    # 原样的全文：对话是这句话的每一行（引用行也算），邮件是邮件头的每个字段加正文的每一行，用换行连着。
    # 发给模型之前在它上面打码：密码切在两句之间、关键词在行尾而值在下一行，一句一句打认不出来
    source_text: str = ""

    @property
    def dropped(self) -> bool:
        """整句都不进窗口。"""
        return all(line.dropped for line in self.lines)


@dataclass(frozen=True)
class NormalizedPacket:
    header: PacketHeader
    scope: Scope
    units: tuple[Unit, ...]
    attachment_notes: int = 0  # 附件小节有几句，不进窗口
    kinds: dict[str, int] = field(default_factory=dict)  # 每种标签几句

    @property
    def packet_id(self) -> str:
        return self.header.packet_id


# ---------- 对话 ----------

# Bot 之间同步用的消息：整句话以 [全大写、下划线连着、_V 加版本号结尾的标记] 开头，比如 [ABC_SYNC_V1]。
# 只认这种写法，不认 Bot 的名字。[Max 的日记]、[转发 自 小李]、[MEETING_NOTES_1109] 这种都不算
_PROTOCOL = re.compile(r"\[[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+_V\d+\]")
# 系统事件、工具的审批记录：整句话就是一段 {"type": …} 的 JSON。type 是 text、message 这类的是内容，不算
_MACHINE = re.compile(r'\{\s*"type"\s*:\s*"([^"]*)"')
_CONTENT_TYPES = frozenset({"text", "message", "content", "output_text", "input_text", "markdown"})
# 只有附件、没有别的话。1.2 的写法是 [user attachment] 文件名，规范的写法是 [图片:名字]、[文件:名字]。
# 文件名里不能有中文的标点，扩展名要以字母开头：“金额是 3.5”“v2.0”不是文件名
_ATTACHMENT_ONLY = re.compile(
    r"\[(?:user attachment|attachment)\](?:\s*[^\s，。：；！？、][^\n，。：；！？、]{0,200}?\.[A-Za-z][A-Za-z0-9]{0,7})?\s*"
    r"|\[(?:图片|文件|附件)[:：][^\]\n]*\]\s*",
    re.IGNORECASE,
)
# 行首的标记（规范第 5 节）。认上面这几种之前先去掉：[外部:工具] 后面的 JSON 也是系统消息
_LEADING_MARKERS = re.compile(r"(?:\[(?:转发[^\]]*|外部[^\]]*|语音)\]\s*)+")

# 复述：Bot 的一句话和前面别人刚说的某一句差不多一样。按词对（中文一个字一个词，英文和数字一串一个词）算，
# Bot 这句里有多少词对在那一句里出现过。开头是“收到、好的”这类应答的，门槛低一点。
# Bot 这句里有那一句没有的数字或英文（算出来的总价、改了的行权价），就不是复述。
# 宁可少认：认错了，Bot 说的新内容就只剩上文、抽不到了；漏认了，只是多一条 Bot 说的事实
_TOKEN = re.compile(r"[0-9A-Za-z]+|[㐀-䶿一-鿿豈-﫿]")
_ACK = re.compile(r"(?:收到|好的|好|明白|了解|知道了|记下了|记住了|ok|okay|嗯)(?:[，,。！!：:\s]|$)", re.IGNORECASE)
RESTATE_MIN_PAIRS = 6  # 太短的不判，“直接看邮箱。”这种和哪句话都容易撞上
RESTATE_RATIO = 0.8
RESTATE_RATIO_AFTER_ACK = 0.6
RESTATE_LOOKBACK = 6  # 往前看别人的几句话
RESTATE_HORIZON = timedelta(hours=2)

_QUOTE_PREFIX = re.compile(r"^(?:>\s?)+")
_QUOTE_TAG = re.compile(r"^\[引用[^\]]*\]\s*")
_SPACES = re.compile(r"\s+")


def normal_text(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def quote_body(text: str) -> str:
    """引用行去掉开头的 > 和 [引用 时间 说话人]，剩下的是引用的原话。"""
    return normal_text(_QUOTE_TAG.sub("", _QUOTE_PREFIX.sub("", text)))


def attachment_only(text: str) -> bool:
    """整行只有附件的记号（[文件:…]、[图片:…]），没有别的话。"""
    return _ATTACHMENT_ONLY.fullmatch(_strip_markers(text)) is not None


def _strip_markers(text: str) -> str:
    match = _LEADING_MARKERS.match(text)
    return text[match.end() :] if match else text


def _pairs(text: str) -> frozenset[tuple[str, str]]:
    tokens = [token.lower() for token in _TOKEN.findall(text)]
    return frozenset(zip(tokens, tokens[1:], strict=False))


def _ascii_tokens(text: str) -> frozenset[str]:
    return frozenset(token.lower() for token in _TOKEN.findall(text) if token.isascii())


@dataclass(frozen=True)
class _Own:
    """别人说过的一句，复述拿它比。撤回了的也留着：Bot 复述撤回了的话，要一起挡住。"""

    sentence_id: str
    pairs: frozenset[tuple[str, str]]
    ascii: frozenset[str]
    withdrawn: bool


@dataclass
class _Said:
    said_at: datetime
    sentences: list[_Own]


def _restates(text: str, recent: deque[_Said], said_at: datetime, after_ack: bool) -> _Own | None:
    """复述的是前面哪一句；不是复述返回 None。一句一句比，几句拼起来比的话什么都像。"""
    pairs = _pairs(text)
    if len(pairs) < RESTATE_MIN_PAIRS:
        return None
    ascii_tokens = _ascii_tokens(text)
    threshold = RESTATE_RATIO_AFTER_ACK if after_ack else RESTATE_RATIO
    best: tuple[float, _Own | None] = (0.0, None)
    for said in recent:
        if not timedelta(0) <= said_at - said.said_at <= RESTATE_HORIZON:
            continue
        for own in said.sentences:
            ratio = len(pairs & own.pairs) / len(pairs)
            if ratio >= threshold and ratio > best[0] and ascii_tokens <= own.ascii:
                best = (ratio, own)
    return best[1]


def _utterance_kind(texts: list[str]) -> str | None:
    """整句话都不进窗口的两种。texts 是不算引用行的每一行，行首的标记去掉以后再看。"""
    if not texts:
        return None
    first = _strip_markers(texts[0])
    if _PROTOCOL.match(first):
        return PROTOCOL
    whole = "\n".join([first, *texts[1:]]).strip()
    match = _MACHINE.match(whole)
    if whole.startswith("{") and whole.endswith("}") and match and match.group(1).lower() not in _CONTENT_TYPES:
        return MACHINE_EVENT
    return None


def withdrawn_quote(text: str, withdrawn_texts: Collection[str]) -> bool:
    """引用的是撤回了的话：一样的、被截短了的（末尾 … 或者 ...）都算。"""
    body = quote_body(text)
    if body.endswith("…"):
        body = body[:-1].rstrip()
    elif body.endswith("..."):
        body = body[:-3].rstrip()
    return len(body) >= MIN_WITHDRAWN_CHARS and any(body in withdrawn_text for withdrawn_text in withdrawn_texts)


def locate_sentence(texts: list[str], sentences: list[Sentence]) -> list[tuple[int, int]] | None:
    """每一句在 texts 用换行连起来的全文里的位置。原文句是 split_sentences 从各行切出来的，按顺序找。"""
    spans: list[tuple[int, int]] = []
    offset = 0
    index = 0
    for text in texts:
        cursor = 0
        for part in split_sentences(text):
            if index >= len(sentences) or sentences[index].text != part:
                return None
            start = text.find(part, cursor)
            if start < 0:
                return None
            spans.append((offset + start, offset + start + len(part)))
            cursor = start + len(part)
            index += 1
        offset += len(text) + 1
    return spans if index == len(sentences) else None


def _chat_units(
    packet: Packet, groups: dict[tuple[int, int], list[Sentence]], withdrawn: Collection[str]
) -> Iterator[Unit]:
    header = packet.header
    recent: deque[_Said] = deque(maxlen=RESTATE_LOOKBACK)
    withdrawn_texts = {
        normal_text(sentence.text)
        for sentences in groups.values()
        for sentence in sentences
        if sentence.sentence_id in withdrawn
    }
    for section in packet.sections:
        assert isinstance(section, ChatSection)
        for utterance in section.utterances:
            sentences = groups.get((section.number, utterance.number), [])
            if not sentences:
                continue
            whole_kind = _utterance_kind([line.text for line in utterance.lines if line.text and not line.quoted])
            first = next((sentence.text for sentence in sentences if not sentence.quoted), "")
            after_ack = bool(_ACK.match(first))
            lines = []
            own: list[_Own] = []
            for sentence in sentences:
                restates: tuple[str, ...] = ()
                is_withdrawn = sentence.sentence_id in withdrawn
                if is_withdrawn:
                    kind = WITHDRAWN
                elif whole_kind is not None:
                    kind = whole_kind
                elif sentence.quoted:
                    # 引用的正好是撤回了的话：一起挡住，上文里也不出现
                    kind = WITHDRAWN if withdrawn_quote(sentence.text, withdrawn_texts) else QUOTED
                elif _ATTACHMENT_ONLY.fullmatch(_strip_markers(sentence.text)):
                    kind = ATTACHMENT_REF
                elif utterance.speaker_role == ROLE_BOT and (
                    match := _restates(sentence.text, recent, utterance.said_at, after_ack)
                ):
                    kind = WITHDRAWN if match.withdrawn else RESTATEMENT
                    restates = (match.sentence_id,)
                else:
                    kind = NEW
                if utterance.speaker_role != ROLE_BOT and (kind == NEW or is_withdrawn):
                    text = sentence.text
                    own.append(_Own(sentence.sentence_id, _pairs(text), _ascii_tokens(text), is_withdrawn))
                lines.append(
                    Line(
                        sentence_id=sentence.sentence_id,
                        text=sentence.text,
                        kind=kind,
                        origin=sentence.origin,
                        quoted=sentence.quoted,
                        line_no=sentence.line_no,
                        sentence_no=sentence.sentence_no,
                        restates=restates,
                    )
                )
            if own:
                recent.append(_Said(utterance.said_at, own))
            texts = [text_line.text for text_line in utterance.lines]
            spans = locate_sentence(texts, sentences)
            if spans is not None:
                lines = [replace(line, span=span) for line, span in zip(lines, spans, strict=True)]
            yield Unit(
                unit_id=f"{header.packet_id}#{section.number}.{utterance.number}",
                packet_id=header.packet_id,
                revision=header.revision,
                source=header.source,
                channel=header.channel,
                section_no=section.number,
                line_no=utterance.number,
                speaker=utterance.speaker,
                speaker_role=utterance.speaker_role,
                said_at=utterance.said_at,
                origin=utterance.origin,
                lines=tuple(lines),
                source_text="\n".join(texts),
            )


# ---------- 邮件 ----------
# 引用、签名、转发块的识别在 normalize_mail 中；这里定义聊天、邮件共用的数据结构。


class MailNotInstalled(RuntimeError):
    """要规整邮件包，这里没装邮件那一半（额外那一份）。取包时这一包记成“没用上”，别的包照做；撤回时记一条问题。"""

    def __init__(self) -> None:
        """初始化当前实例所需的配置和运行状态。"""
        super().__init__("是邮件包，这台没装邮件那一半（额外那一份）")


def mail_half_installed() -> bool:
    """邮件那一半（javmem.domain.extraction.normalize_mail）接上了没有。没接上（正式库）是 False：撤回点名邮件包里的句子先拒（撤回要照它
    找复述、引用）。"""
    try:
        import javmem.domain.extraction.normalize_mail as mail
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.domain.extraction.normalize_mail"):
            return False
        raise
    return mail is not None


def _mail_units(packet: Packet, groups: dict[int, list[Sentence]], withdrawn: Collection[str]) -> Iterator[Unit]:
    """邮件包一封信一个 Unit（javmem.domain.extraction.normalize_mail.mail_units）：碰上邮件包才 import，没装抛 MailNotInstalled。"""
    try:
        from javmem.domain.extraction.normalize_mail import mail_units
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.domain.extraction.normalize_mail"):
            raise MailNotInstalled from None
        raise
    return mail_units(packet, groups, withdrawn)


def classify_mail_body(
    body: list[str], subject: str, *, reply: bool | None = None
) -> list[tuple[str | None, str | None]]:
    """邮件分类的兼容入口，实际规则位于可选的 ``normalize_mail`` 模块。"""
    try:
        from javmem.domain.extraction.normalize_mail import classify_mail_body as classify
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.domain.extraction.normalize_mail"):
            raise MailNotInstalled from None
        raise
    return classify(body, subject, reply=reply)


def quote_sources(body: list[str], kinds: Sequence[str | None], *, depth: int = 0) -> dict[int, tuple[str, str | None]]:
    """邮件引用来源的兼容入口，实际规则位于可选的 ``normalize_mail`` 模块。"""
    try:
        from javmem.domain.extraction.normalize_mail import quote_sources as sources
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.domain.extraction.normalize_mail"):
            raise MailNotInstalled from None
        raise
    return sources(body, kinds, depth=depth)


# 邮件规则拆到可选模块后保留旧测试和集成方使用的两个只读名称。
_ZH_PLACE_WIDTH = 65


def zh_place(line: str) -> bool:
    """邮件地址识别规则的兼容入口。"""
    try:
        from javmem.domain.extraction.normalize_mail import zh_place as zh_place
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.domain.extraction.normalize_mail"):
            raise MailNotInstalled from None
        raise
    return zh_place(line)


@dataclass(frozen=True)
class QuoteCopy:
    """一行可以当证据的引用（D101）：引的旧信里新写的话。当不当证据由 load_queued 按账本定。"""

    sentence_id: str
    key: str  # 原文索引的 copy_key
    form: str  # 比引用用的写法，挡撤回了的话用
    order: tuple[int, str, int, int, int]  # 谁更早：这封信的时间、包号、第几封、第几行、第几句
    message_id: str
    in_reply_to: str | None


def quote_copies(packet: NormalizedPacket) -> list[QuoteCopy]:
    """这个包里可以当证据的引用行（D101）：邮件引的旧信里新写的话（old_kind 是 new、forwarded、signature_info），
    比引用用的写法 8 个字以上，没截短（末尾 … 或者 ...）。"""
    found = []
    for unit in packet.units:
        if unit.mail is None:
            continue
        for line in unit.lines:
            if (
                line.kind not in (QUOTED, QUOTED_ONLY)
                or line.old_kind not in QUOTE_CONTENT
                or line.attachment is not None
            ):
                continue
            if line.text.rstrip().endswith(("…", "...")):
                continue
            key = copy_key(line.text)
            if key is None:
                continue
            order = (
                int(unit.said_at.timestamp()),
                unit.packet_id,
                unit.section_no,
                line.line_no or 0,
                line.sentence_no or 0,
            )
            found.append(
                QuoteCopy(
                    line.sentence_id, key, copy_form(line.text), order, unit.mail.message_id, unit.mail.in_reply_to
                )
            )
    return found


def apply_quote_evidence(packet: NormalizedPacket, evidence: Collection[str]) -> NormalizedPacket:
    """evidence 里的引用行（旧信里新写的话）改标 quoted_only，能当证据（D101）。别的不动。"""
    chosen = set(evidence)
    if not chosen:
        return packet
    kinds = dict(packet.kinds)
    units = []
    for unit in packet.units:
        lines = []
        changed = False
        for line in unit.lines:
            if line.sentence_id in chosen and line.kind == QUOTED and line.old_kind in QUOTE_CONTENT:
                line = replace(line, kind=QUOTED_ONLY)
                kinds[QUOTED] -= 1
                kinds[QUOTED_ONLY] = kinds.get(QUOTED_ONLY, 0) + 1
                changed = True
            lines.append(line)
        units.append(replace(unit, lines=tuple(lines)) if changed else unit)
    if kinds.get(QUOTED) == 0:
        del kinds[QUOTED]
    return replace(packet, units=tuple(units), kinds=kinds)


def _with_attachments(
    packet: Packet, units: list[Unit], groups: dict[int, list[Sentence]], withdrawn: Collection[str]
) -> list[Unit]:
    """附件的正文接在它属于的那句话、那封信的 Unit 后面（packet-spec 第 3 节“附件小节”）。

    全文（source_text）也接上附件的每一行，打码时跨行的密码照样认得出。那句话、那封信每一句都撤回了的
    （引用行不算），附件也算撤回了：主人撤回的是这条消息，不该留下它带的文件。写着附件名的那一句撤回了的也是。
    找不到那个 Unit 的（那句话没有一句原文）不进窗口。因为 Bot 又说了一遍才挡下的句子不算：它的附件是新的（见 normalize）。
    批注跨来源挪了格撤下来的（cause 是 MOVED_CAUSE，D496）算撤回了：那条批注带着它的附件挪走了，附件跟点名撤回一样一起撤。
    """
    blocked = (
        {one for one, cause in withdrawn.items() if cause is not None and cause != MOVED_CAUSE}
        if isinstance(withdrawn, Mapping)
        else set()
    )
    by_owner: dict[tuple[int, int | None], int] = {
        (unit.section_no, unit.line_no): index for index, unit in enumerate(units)
    }
    for body in packet.attachments:
        sentences = groups.get(body.number, [])
        index = by_owner.get((body.of_section, body.of_line))
        if not sentences or index is None:
            continue
        unit = units[index]
        own = [line for line in unit.lines if line.attachment is None]
        said = [line for line in own if not line.quoted] or own  # 引用行不算新说的（规范第 5 节）
        owner_withdrawn = bool(said) and all(
            line.kind == WITHDRAWN and line.sentence_id not in blocked for line in said
        )
        # 写着附件名的那一句撤回了，附件也撤回：写给模型的抬头里有附件名。对话是这句话里写着名字的一句；
        # 邮件只认邮件头的附件名那一句（它列着这封信的所有附件），正文里提到附件名的不算（规范第 3 节，D79 第 14 条）
        named_withdrawn = any(
            line.kind == WITHDRAWN
            and line.sentence_id not in blocked
            and (
                line.field == "attachments" if unit.mail is not None else line.field is None and body.name in line.text
            )
            for line in own
        )
        lines = [
            Line(
                sentence_id=sentence.sentence_id,
                text=sentence.text,
                kind=WITHDRAWN
                if owner_withdrawn or named_withdrawn or sentence.sentence_id in withdrawn
                else ATTACHMENT,
                origin=sentence.origin,
                quoted=sentence.quoted,
                line_no=sentence.line_no,
                sentence_no=sentence.sentence_no,
                attachment=body.number,
                attachment_name=body.name,
            )
            for sentence in sentences
        ]
        texts = [line.text.strip() for line in body.lines]
        offset = len(unit.source_text) + 1
        spans = locate_sentence(texts, sentences)
        if spans is not None:
            lines = [
                replace(line, span=(start + offset, end + offset))
                for line, (start, end) in zip(lines, spans, strict=True)
            ]
        units[index] = replace(unit, lines=(*unit.lines, *lines), source_text="\n".join([unit.source_text, *texts]))
    return units


def normalize(
    packet: Packet, *, withdrawn: Collection[str] = (), quote_evidence: Collection[str] = ()
) -> NormalizedPacket:
    """L1。withdrawn 是单条撤回了的句子编号（原文索引里 withdrawn_at 不是空的）；给的是“编号 → 因为什么”（raw.withdrawn_lines，主人点名的
    是空的）时，因为 Bot 又说了一遍挡下的、跟着它标上的，不带走它的附件：附件是新的，没撤回过。quote_evidence 是当证据的引用行
    （D101，load_queued 按账本定：整本账本里找不到原话的，最早的那一份），这些行标 quoted_only。"""
    chat_groups: dict[tuple[int, int], list[Sentence]] = {}
    mail_groups: dict[int, list[Sentence]] = {}
    attachment_groups: dict[int, list[Sentence]] = {}
    notes = 0
    for sentence in iter_sentences(packet):
        if sentence.section_kind == SECTION_ATTACHMENT:
            if sentence.section_no is None:  # 附件小节的说明
                notes += 1
            else:  # 附件的正文：section_no 是第几块附件
                attachment_groups.setdefault(sentence.section_no, []).append(sentence)
            continue
        assert sentence.section_no is not None
        if packet.header.channel == "email":
            mail_groups.setdefault(sentence.section_no, []).append(sentence)
        else:
            assert sentence.line_no is not None
            chat_groups.setdefault((sentence.section_no, sentence.line_no), []).append(sentence)
    built = list(
        _mail_units(packet, mail_groups, withdrawn)
        if packet.header.channel == "email"
        else _chat_units(packet, chat_groups, withdrawn)
    )
    units = tuple(_with_attachments(packet, built, attachment_groups, withdrawn))
    kinds: dict[str, int] = {}
    for unit in units:
        for line in unit.lines:
            kinds[line.kind] = kinds.get(line.kind, 0) + 1
    return apply_quote_evidence(
        NormalizedPacket(packet.header, Scope.of(packet.header), units, notes, kinds), quote_evidence
    )
