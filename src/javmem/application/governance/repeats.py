"""撤回过的话、撤回过的事实，Bot 又说了一遍的，挡住（D343、D354）。

主人撤回了一句话，Bot 隔天的汇报里原样又说一遍，以前会当新的话重新进记忆。现在收件时拿新来的包里 Bot 说的每一句和撤回过的话比，
一样的标上撤回：查不到、不当证据、不当上文，和别的撤回了的句子一样。

- **只挡 Bot：** 这个包自己的 Bot，别的 Bot（打包时写成“别的 Bot”“别的 Bot（名字）”的，Bot 名单、来源登记表里有的名字）。主人自己
  又说一遍照样算数；同事、外人说的照旧。Bot 贴出来的外部内容也算 Bot 说的。
- **一样的话：** 归一以后再比（javmem.domain.intake.said），8 个字以上。差几个字的不算。整行只有 [文件:…]、[图片:…] 的不比。句首当重点记号的
  🔴🟠🟡🔄📈📉（后面空一格）去掉了也比一回（4a，said.forms）：两种写法的指纹都记、都认。这以前撤回的只记了一种：句首带着记号撤回的，
  Bot 不带记号再说还是认不出（Bot 带着记号又说不带记号撤回的，认得出）。
- **整包撤回的：** Bot 在撤回那一刻以后说的，而且那会儿这句话别处都不算数了，才挡。别处还算数，就是同样的话更早说过、没撤回：换包重投
  的、Bot 天天说的那几句、主人撤回以后自己又说过的，都不挡。
- **点名撤回一句、一条事实的：** 主人嫌的是这句话本身，撤回以后才打的包里 Bot 说的都挡，哪怕是撤回以前说的、别处也说过：不然晚上撤了，
  夜里的包又把它带回来。主人自己、同事在撤回以后又说过的，重新算数，Bot 再说也不挡了。
- **点名撤回一条事实，Bot 换个说法讲的（D354）：** 事实的文字（每处说法的，用别的叫法写的：查询里给 Bot 看的就是这样）也拿来比；抽出来
  还是那一条的，写账时挡住，进隔离表（write.LedgerWriter._hold_back，照事实编号、关系的键认；模型换了个属性写、编号对不上的，同一个范围、
  同一个主体、文字一字不差的也是它）。
- **换个说法的那句原话也挡住（3c，主人 12-20 点的“原话也挡住”，D464、D471）：** 写账挪走那几处说法时，Bot 的那句原话只撑着这一条
  （write.LedgerWriter._sole_lines 判：撤回以后才打的包里的，还没撤回，别的事实、关系的证据里没有它，没挪走的说法、挪走的别的那一条也没引它），
  也标上撤回（cause 记这一条），查不到、不当上文，留痕，后一包拿它当过上文抽过的改回排队重抽；撑着别的的不动，别名的出处留着。这一条从
  某一刻起重新算数了（told_again），挪走的说法里有说到那一刻以后的，它跟着放回来（包换了新一版、它挪了位置也认得出），别的包里跟着它标上
  的引用行也放回来，包改回排队重抽。
- **同一句话换个包又投来**（同一刻说的、一样的话）：点名撤回过的照样是撤回的，谁说的都一样。
- **跟着挡下的那句标上的**（复述、引用它的行，withdraw._followers_in）：原因和那一句一样，一起放回来。附件不跟着走：它是新的。
- **解除撤回** 那个包以后，因为它挡下的放回来（withdraw.unwithdraw，照记录的 cause）。点名撤回的没有解除。
- **换了说话人：** 挡住的那一句，包的新一版改成主人说的，就照主人说的算（记录的 cause 不是空的，raw.replace_packet_sentences 只把
  点名撤回的跟着换了的说话人走）。
- **重新算数了说一声（4b，主人 12-20 点的“提醒我”，D464；换个说法的也报，D471）：** 点名撤回过的话（原样说的，收件时认；点名撤回过的事实、
  关系换个说法讲的，写账时认，LedgerWriter._hold_back），撤回以后有人（不在 Bot 名单上的名字：同事、主人自己，也可能是还没进名单的新 Bot、
  标错成“我”的 Bot）又说了一遍，从那句起重新算数，Bot 再说都放行：记一条巡检警告（withdrawn_recounted，note_recounted），
  哪个包、谁说的，不抄原话，主人好看要不要再撤一回。一个包的一版、一个人一条；已经有了的（标了看过的、包撤回了关掉的也算）不再记，整本
  再认一遍不又冒出来。整包撤回的不记（本来就是别处算数就放行）。巡检报不报看开关（JAVMEM_PATROL_RECOUNTED，默认不报，patrol.hidden_kinds）。
- **留痕：** 挡一句，留痕表（audit_log）记一行（check_kind 是 withdrawn_repeat，不抄原文），`javmem audit --packet 包号` 看得到；整本重建
  以后照记录补上。点名撤回过的另报一条巡检警告，一个包一条；整包撤回的巡检只说一声几句，不算要看的。

**一句挡不挡只看现在的记录**（_why），照说的先后一句一句认（settle）：先收哪个包、收件收到一半断了再来、整本重建，都一样。撤回了的包重建
时不收、换掉的旧版本收完就没有了，那会儿算不算数照 whole、was 两种指纹里的时刻认。

**指纹** 记在 withdrawn_texts 里，和给引用行比的那些放在一起（账本不用升版），只有指纹，没有原话：

    named:指纹:哪里@说的时刻~表情    点名撤回的一句（哪里是包号），点名撤回的事实的文字（哪里是事实编号、关系的键）
    whole:指纹:包号@说的时刻+~表情    整包撤回的；人说的后面有 +，Bot 说的没有
    was:指纹:包号.r第几版@说的时刻+~表情    那一版里算数到哪一刻：新一版里没有了的，更早点名撤回了的
    named::给引用行比的指纹:包号、whole::包号    这一句、这个包记过了
    held:指纹:句子编号    挡下的那一句
    item:哪一条    点名撤回过的事实、关系；again:哪一条    撤回以后人头一回又说它的时刻
    fact:范围和主体的指纹:文字的指纹:哪一条    点名撤回的事实的文字（几个字的也记）：模型换了个属性写、编号对不上的照它认
    sole:哪一条:包号:哪封信:那句的指纹@说到哪一刻    换个说法讲它、只撑着它的那句原话，写账挪走时跟着标上撤回的（3c）：信和指纹和
        withdrawn_sentences 的一样（对话包的信是空的；指纹是说话人加原句），包换了版本、句子挪了位置也认得出；说到哪一刻是挪走的那几处说法的。
        复审 review11 以前记的老格式（包号:指纹，没有信那一段）照那个包里哪封信的都算

彻底删除了、搬到新账本了也认得出。以前彻底删除了的、快照里已经没有原文的，只有给引用行比的那种指纹（没有“记过了”的），照那一种比：标点、
空白差一点就认不出，不为这个留原文。
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from javmem.application.intake.intake import add_warning
from javmem.domain.intake.packet.model import ROLE_BOT, ROLE_OWNER, Packet
from javmem.domain.intake.said import MIN_CHARS, Said, alike, digest, forms, said, same_faces
from javmem.domain.intake.sentences import iter_sentences
from javmem.domain.language.search import search_key
from javmem.infrastructure.storage.raw_index import MOVED_CAUSE, copy_key, mark_withdrawn, sentence_hash
from javmem.shared.runtime.config import ConfigError, Settings
from javmem.shared.runtime.timeutil import epoch, parse_aware

MIN_FRAGMENT_CHARS = 3

REPEATED = "withdrawn_repeat"  # 留痕的 check_kind，点名撤回过的那一种巡检警告也用它
FACT_REPEATED = "withdrawn_fact"  # 巡检警告：点名撤回过的事实，Bot 换个说法又说了（D354）
RECOUNTED = "withdrawn_recounted"  # 巡检警告：点名撤回过的话，撤回以后有人又说了一遍，重新算数了（4b，D464）
BLOCKED, RELEASED = "blocked", "released"  # 留痕里判成什么
_OTHER_BOT = re.compile(r"(?:别的|其他|另一个)\s*bot(?=$|\s*[（(])", re.IGNORECASE)  # 打包时写成“别的 Bot（名字）”
_SUFFIX = re.compile(r"\s*[（(][^（）()]*[）)]$")  # “小栈（投资）”：名单里的名字后面加的说明
UNKNOWN = ""  # 记录的 cause：只有老指纹的，认不出是哪个包里点名撤回的
_NAMED, _WHOLE, _WAS, _HELD, _ITEM, _AGAIN, _FACT, _SOLE = (
    "named:",
    "whole:",
    "was:",
    "held:",
    "item:",
    "again:",
    "fact:",
    "sole:",
)
MAX_WORDINGS = 200  # 一条事实最多记几种写法


def said_key(text: str) -> str:
    """根据发言来源和内容构造去重键。"""
    return said(text).key


def names_of(lexicon: object) -> frozenset[str]:
    """别名表 Bot 名单里的名字（比对写法）。"""
    from javmem.domain.extraction.merge import name_key

    return frozenset(name_key(name) for bot in lexicon.bots for name in bot.names) - {""}  # type: ignore[attr-defined]


def bot_names(settings: Settings) -> frozenset[str]:
    """Bot 名单、来源登记表里的名字（比对写法）。哪一样读不了就当那一样没有：收件不为它停，只是认不出它里面的那几个名字。"""
    from javmem.domain.extraction.merge import name_key
    from javmem.domain.intake.sources import load_registry
    from javmem.domain.language.lexicon import load_lexicon_kept

    names: frozenset[str] = frozenset()
    try:
        names |= names_of(load_lexicon_kept(settings.lexicon_file))
    except ConfigError:
        pass
    try:
        if settings.sources_file is not None:
            names |= {
                name_key(one.id)
                for one in load_registry(settings.sources_file).sources.values()
                if one.channel == "chat"
            }
    except ConfigError:
        pass
    return names - {""}


def said_by_a_bot(role: str, speaker: str, names: Collection[str]) -> bool:
    """判断原文发言是否来自机器人。"""
    if role in (ROLE_BOT, ROLE_OWNER):
        return role == ROLE_BOT
    from javmem.domain.extraction.merge import name_key

    return (
        _OTHER_BOT.match(speaker.strip()) is not None
        or name_key(speaker) in names
        or name_key(_SUFFIX.sub("", speaker)) in names
    )


def _moment(text: str | None) -> int | None:
    parsed = parse_aware(text)
    return None if parsed is None else epoch(parsed)


def _forms(text: str) -> tuple[Said, ...]:
    """拿来比的几种写法（said.forms：句首有重点记号的，去掉了的也是一种）；太短的、整行只有附件记号的不比。"""
    from javmem.domain.extraction.normalize import attachment_only

    return () if attachment_only(text) else tuple(form for form in forms(text) if len(form.key) >= MIN_CHARS)


# ---------- 指纹 ----------


def _recorded(conn: sqlite3.Connection, key: str) -> bool:
    return conn.execute("SELECT 1 FROM withdrawn_texts WHERE key_hash = ?", (key,)).fetchone() is not None


def _starting(conn: sqlite3.Connection, start: str) -> list[sqlite3.Row]:
    """键是 start 开头的几行（start 以冒号结尾）。"""
    return conn.execute(
        "SELECT t.key_hash, t.cause, coalesce(w.withdrawn_at, t.withdrawn_at) AS gone FROM withdrawn_texts AS t LEFT JOIN withdrawn_packets AS w"
        " ON w.packet_id = t.cause WHERE t.key_hash >= ? AND t.key_hash < ? ORDER BY t.key_hash",
        (start, start[:-1] + ";"),
    ).fetchall()


def _plain(text: str) -> str:
    from javmem.application.governance.withdraw import key_hash, quote_key

    return key_hash(quote_key(text))


def fingerprints(
    conn: sqlite3.Connection, names: Collection[str], because: Mapping[str, str] | None = None
) -> Iterator[tuple[str, str | None, str]]:
    """撤回了、这里还没记下指纹的话：(指纹, 因为什么, 什么时候撤回的)。只读：记不记由调用方。时刻照撤回记录里的，不照原文行、包登记上
    标的：撤回清单导进恢复出来的账本，标的是导进来的那一刻。names 是别的 Bot 的名字；because：哪几句是因为点名撤回哪一条事实才撤回的
    （withdraw_items）。点名共享的小包（H3.4）不算：撤回它是收回共享，原来那条还好好的，小包里的话不算撤回过。"""
    shared = _shared(conn)
    named: dict[str, dict[tuple[str, str], str]] = {}
    for packet_id, mail, hashed, when in conn.execute(  # 跟着别的包标上的（cause 不是空的）不算点名撤回的
        "SELECT packet_id, message_id, sentence_hash, withdrawn_at FROM withdrawn_sentences WHERE cause IS NULL"
    ):
        named.setdefault(packet_id, {})[mail, hashed] = when
    # 两句都不写 ORDER BY：SQLite 会为了排整张扫，不走撤回了的那两个索引（迁移 0018）。拿回来再排
    for row in (
        sorted(
            conn.execute(
                "SELECT id, packet_id, sentence_id, coalesce(message_id, '') AS mail, speaker, text, said_at_epoch FROM raw_sentences"
                " WHERE withdrawn_at IS NOT NULL AND quoted = 0"
            ),
            key=lambda found: found["id"],
        )
        if named
        else ()
    ):
        records = named.get(row["packet_id"])
        if records is None or _recorded(conn, marker := f"{_NAMED}:{_plain(row['text'])}:{row['packet_id']}"):
            continue
        hashed = sentence_hash(row["speaker"], row["text"])
        when = records.get((row["mail"], hashed)) or records.get(("", hashed))
        if when is None:
            continue
        yield marker, None, when
        for form in () if row["packet_id"] in shared else _forms(row["text"]):
            yield (
                f"{_NAMED}{digest(form.key)}:{row['packet_id']}@{row['said_at_epoch']}~{form.faces}",
                (because or {}).get(row["sentence_id"]),
                when,
            )
    for packet in sorted(
        conn.execute(
            "SELECT p.packet_id, p.revision, coalesce(w.withdrawn_at, p.withdrawn_at) AS gone FROM packets AS p"
            " LEFT JOIN withdrawn_packets AS w ON w.packet_id = p.packet_id WHERE p.withdrawn_at IS NOT NULL AND p.purged_at IS NULL"
            " AND p.state = 'current' AND NOT EXISTS (SELECT 1 FROM withdrawn_texts WHERE key_hash = ? || p.packet_id)",
            (f"{_WHOLE}:",),
        ),
        key=lambda found: found["packet_id"],
    ):
        yield f"{_WHOLE}:{packet['packet_id']}", packet["packet_id"], packet["gone"]
        prints: set[tuple[str, str | None, str]] = set()
        for line in (
            ()
            if packet["packet_id"] in shared
            else conn.execute(
                "SELECT packet_id, coalesce(message_id, '') AS mail, text, speaker, speaker_role, said_at_epoch, withdrawn_at FROM raw_sentences"
                " WHERE packet_id = ? AND revision = ? AND quoted = 0",
                (packet["packet_id"], packet["revision"]),
            )
        ):
            record = _record(conn, line) if line["withdrawn_at"] is not None else None
            for form in _forms(line["text"]) if record is None or record["cause"] is None else ():
                if record is None:
                    prints.add(
                        (_spot(_WHOLE, form, packet["packet_id"], line, names), packet["packet_id"], packet["gone"])
                    )
                else:  # 更早就点名撤回了
                    prints.add(
                        (
                            _spot(_WAS, form, f"{packet['packet_id']}.r{packet['revision']}", line, names),
                            None,
                            record["withdrawn_at"],
                        )
                    )
        yield from sorted(prints)


def _shared(conn: sqlite3.Connection, column: str = "packet_id") -> frozenset[str]:
    """点名共享出去的小包（column 是 item_id：共享出去的那几条）。老快照里还没有这张表。"""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'shares'").fetchone() is None:
        return frozenset()
    return frozenset(str(row[0]) for row in conn.execute(f"SELECT {column} FROM shares WHERE {column} IS NOT NULL"))


def _spot(kind: str, form: Said, where: str, line: sqlite3.Row, names: Collection[str]) -> str:
    who = "" if said_by_a_bot(line["speaker_role"], line["speaker"], names) else "+"
    return f"{kind}{digest(form.key)}:{where}@{line['said_at_epoch']}{who}~{form.faces}"


def leaving(conn: sqlite3.Connection, packet: Packet, names: Collection[str], now: str) -> None:
    """一个包的原文句换成新一版（现在 now）以前跑：撤回过的话，旧的一版里说过、算数的，新一版里没有了，记下它算数到这一刻。整本重建再换一遍，
    照头一回记的；头一回没记的（那时还没撤回，或者是以前的代码收的）见 replaced_at。"""
    if conn.execute("SELECT 1 FROM withdrawn_texts LIMIT 1").fetchone() is None:
        return
    kept = {form.key for sentence in iter_sentences(packet) if not sentence.quoted for form in forms(sentence.text)}
    for line in conn.execute(f"{_LINES} AND s.packet_id = ?", (packet.header.packet_id,)).fetchall():
        found = _forms(line["text"])
        if not found or any(form.key in kept for form in found) or not _compared(conn, line["text"]):
            continue
        record = _record(conn, line) if line["withdrawn_at"] is not None else None
        if record is not None and record["cause"] is not None:
            continue  # Bot 又说、挡下了的，没算过数
        conn.executemany(
            "INSERT OR IGNORE INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, NULL, ?)",
            [
                (
                    _spot(_WAS, form, f"{line['packet_id']}.r{line['revision']}", line, names),
                    now if record is None else record["withdrawn_at"],
                )
                for form in found
            ],
        )


def replaced_at(conn: sqlite3.Connection, old: sqlite3.Connection) -> None:
    """整本重建各版都收完了：老账本（old）里没记过的那些“算数到哪一刻”，是重建时记的，改成老账本里那样。那一句在老账本里是挡下的，没算过数，
    去掉（一版一版收的时候，有一阵子别处还算数，它也跟着算了）；别的，时刻换成老账本里那一版让位的时刻。"""
    when = {
        f"{row[0]}.r{row[1]}": row[2]
        for row in old.execute("SELECT packet_id, revision, superseded_at FROM packets WHERE superseded_at IS NOT NULL")
    }
    known = {str(row[0]) for row in old.execute("SELECT key_hash FROM withdrawn_texts")}
    held = {tuple(key.partition("#")[0].split(":")[1:]) for key in known if key.startswith(_HELD)}  # (指纹, 哪个包)
    for key in [str(row["key_hash"]) for row in _starting(conn, _WAS) if row["key_hash"] not in known]:
        _, hashed, rest = key.split(":", 2)
        where, _, spot = rest.partition("@")
        if "+" not in spot and (hashed, where.rpartition(".r")[0]) in held:
            conn.execute("DELETE FROM withdrawn_texts WHERE key_hash = ?", (key,))
        elif where in when:
            conn.execute("UPDATE withdrawn_texts SET withdrawn_at = ? WHERE key_hash = ?", (when[where], key))


def remember(conn: sqlite3.Connection, names: Collection[str], because: Mapping[str, str] | None = None) -> None:
    """还没记下指纹的记下。要在调用方的事务里跑；原文换掉、彻底删除以前也要跑一遍。"""
    conn.executemany(
        "INSERT OR IGNORE INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, ?, ?)",
        list(fingerprints(conn, names, because)),
    )


@dataclass(frozen=True)
class _Print:
    where: str  # 哪个包，或者哪一条事实、关系
    said: int  # 在那里什么时候说的（事实的文字是 0）
    gone: int  # 什么时候撤回的
    item: str | None  # 因为点名撤回哪一条事实、关系
    person: bool  # 整包撤回的、那会儿算数的：是人说的


def _prints(conn: sqlite3.Connection, kind: str, found: Iterable[Said]) -> Iterator[_Print]:
    """这几种写法（_forms）对得上的指纹。两种写法都记了的，同一处只回一回。"""
    seen: set[_Print] = set()
    for form in found:
        start = f"{kind}{digest(form.key)}:"
        for row in _starting(conn, start):
            where, _, rest = str(row["key_hash"])[len(start) :].rpartition("@")
            when, _, faces = rest.partition("~")
            gone = _moment(row["gone"])
            if gone is not None and same_faces(faces, form.faces):
                one = _Print(
                    where, int(when.rstrip("+")), gone, row["cause"] if kind == _NAMED else None, when.endswith("+")
                )
                if one not in seen:
                    seen.add(one)
                    yield one


@dataclass(frozen=True)
class _Old:
    cause: str  # 撤回了哪个包；点名撤回的是空的
    named: bool
    gone: int


def _old_print(conn: sqlite3.Connection, text: str) -> _Old | None:
    """只有给引用行比的那种指纹的（见模块开头“指纹”）：对得上就回。有新指纹的不算：上面照新的比过了，老的那种把句末的问号也去掉了。"""
    plain = _plain(text)
    row = conn.execute(
        "SELECT t.cause, t.withdrawn_at, w.withdrawn_at AS packet_gone FROM withdrawn_texts AS t LEFT JOIN withdrawn_packets AS w"
        " ON w.packet_id = t.cause WHERE t.key_hash = ?",
        (plain,),
    ).fetchone()
    if row is None or len(said(text).key) < MIN_CHARS:
        return None
    if row["cause"] is None:
        gone = _moment(row["withdrawn_at"])
        return None if gone is None or _starting(conn, f"{_NAMED}:{plain}:") else _Old("", True, gone)
    gone = _moment(row["packet_gone"])
    return None if gone is None or _recorded(conn, f"{_WHOLE}:{row['cause']}") else _Old(str(row["cause"]), False, gone)


# ---------- 一句挡不挡 ----------

_LINES = (
    "SELECT s.sentence_id, s.packet_id, s.revision, s.seq, s.text, s.speaker, s.speaker_role, s.said_at_epoch, s.withdrawn_at,"
    " coalesce(s.message_id, '') AS mail, p.created_at, CASE WHEN p.withdrawn_at IS NOT NULL THEN coalesce(w.withdrawn_at, p.withdrawn_at) END"
    " AS packet_gone FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id AND p.revision = s.revision"
    " LEFT JOIN withdrawn_packets AS w ON w.packet_id = p.packet_id WHERE s.quoted = 0"
)


@dataclass(frozen=True)
class _Why:
    """为什么挡：在哪里撤回过（包号，事实编号、关系的键；认不出的是 UNKNOWN），是不是点名撤回的。"""

    cause: str
    named: bool


def _record(conn: sqlite3.Connection, line: sqlite3.Row) -> sqlite3.Row | None:
    """标着撤回的这一行的记录：cause（主人点名的是空的）、什么时候撤回的。点名的优先。"""
    return conn.execute(
        "SELECT cause, withdrawn_at FROM withdrawn_sentences WHERE packet_id = ? AND message_id IN (?, '') AND sentence_hash = ?"
        " ORDER BY cause IS NOT NULL LIMIT 1",
        (line["packet_id"], line["mail"], sentence_hash(line["speaker"], line["text"])),
    ).fetchone()


_UNIT = re.compile(r"⟦[^⟧]*⟧|[^\W_]")  # 全文索引里的写法（zh.search）：一个数是一个，别的一个字是一个
_PIECE, _MAX_PIECES = 4, 12


def _pieces(text: str) -> list[str]:
    """到全文索引里找一样的话用的几小段，互相不搭着：账本里那一句的记号、标点插在别处（“青柚**那批**瓷砖”），断了一段，别的段还找得到。"""
    found: list[str] = []
    for run in re.findall(f"(?:{_UNIT.pattern})+", search_key(text)):
        units = _UNIT.findall(run)
        found += ["".join(units[at : at + _PIECE]) for at in range(0, len(units), _PIECE)]
    long = [piece for piece in dict.fromkeys(found) if len(piece) >= MIN_FRAGMENT_CHARS]
    good = [piece for piece in long if len(_UNIT.findall(piece)) > 1] or long  # 光一个数的太常见
    return good[:: max(1, -(-len(good) // _MAX_PIECES))]


def _same_words(conn: sqlite3.Connection, text: str) -> list[sqlite3.Row]:
    """账本里和它一样的话，谁说的、撤回了没有都算。先拿几小段查全文索引，再一句一句比（只有对上了指纹的少数几句走到这里）。"""
    found = {row["sentence_id"]: row for row in conn.execute(f"{_LINES} AND s.copy_key = ?", (copy_key(text),))}
    if pieces := _pieces(text):
        phrases = " OR ".join('"' + piece.replace('"', '""') + '"' for piece in pieces)
        found |= {
            row["sentence_id"]: row
            for row in conn.execute(
                f"{_LINES} AND s.id IN (SELECT rowid FROM raw_norm_fts WHERE raw_norm_fts MATCH ?)", (phrases,)
            )
        }
    return [row for row in found.values() if alike(row["text"], text)]


def _counted(conn: sqlite3.Connection, line: sqlite3.Row, when: int) -> bool:
    """这一行在 when 那一刻算不算数：没撤回，或者那以后才撤回的。Bot 又说、挡下了的那几处不算。"""
    if line["packet_gone"] is not None and (_moment(line["packet_gone"]) or 0) <= when:
        return False
    if line["withdrawn_at"] is None:
        return True
    record = _record(conn, line)
    return record is not None and record["cause"] is None and (_moment(record["withdrawn_at"]) or 0) > when


def _why(conn: sqlite3.Connection, line: sqlite3.Row, names: Collection[str]) -> _Why | None:
    """Bot 的这一句（_LINES 的一行）是不是撤回过的话又说一遍；不是的回 None。只看现在的记录。"""
    form = _forms(line["text"])
    if not form:
        return None
    when, packed = line["said_at_epoch"], _moment(line["created_at"]) or 0
    others: list[sqlite3.Row] | None = None  # 别处一样的话：用到才查

    def before(said_at: int, person: bool) -> bool:
        """比 Bot 这一句早。包里只写到分钟：同一分钟里人说的算早（他说了，Bot 跟着说），别的 Bot 说的分不出先后，不算。"""
        return said_at < when or person and said_at == when

    def told_since(gone: int, item: str | None) -> bool:
        """点名撤回（gone）以后、Bot 说这一句以前，主人、同事又说过它：这句话，或者这条事实（写账时认出来的）。"""
        nonlocal others
        if item is not None and (
            row := conn.execute(
                "SELECT withdrawn_at FROM withdrawn_texts WHERE key_hash = ?", (_AGAIN + item,)
            ).fetchone()
        ):
            if (_moment(row[0]) or when + 1) <= when:
                return True
        if any(
            one.person and gone < one.said <= when < one.gone
            for kind in (_WHOLE, _WAS)
            for one in _prints(conn, kind, form)
        ):
            return True  # 说过它的那一包后来撤回了、换了版本，那会儿还算数
        others = _same_words(conn, line["text"]) if others is None else others
        return any(gone < one["said_at_epoch"] <= when and person(one) and _counted(conn, one, when) for one in others)

    def person(one: sqlite3.Row) -> bool:
        return not said_by_a_bot(one["speaker_role"], one["speaker"], names)

    for one in _prints(conn, _NAMED, form):
        if packed > one.gone and not told_since(one.gone, one.item):
            return _Why(one.where, True)
    cause: str | None = None
    for one in _prints(conn, _WHOLE, form):
        if one.gone < when:
            cause = cause or one.where
        elif before(one.said, one.person):
            return None  # 说过它的这一包，那会儿还没撤回：话还算数
    if cause is None:
        old = _old_print(conn, line["text"])
        if old is None or old.gone >= (packed if old.named else when):
            return None
        if old.named:
            return None if told_since(old.gone, None) else _Why(UNKNOWN, True)
        cause = old.cause
    if any(when < one.gone and before(one.said, one.person) for one in _prints(conn, _WAS, form)):
        return None
    others = _same_words(conn, line["text"]) if others is None else others
    if any(before(one["said_at_epoch"], person(one)) and _counted(conn, one, when) for one in others):
        return None  # 别处还算数
    return _Why(cause, False)


def _repacked(conn: sqlite3.Connection, line: sqlite3.Row) -> str | None:
    """这一行是不是点名撤回过的那一句换个包又投来的：同一刻说的、一样的话，撤回以后才打的包。是的回原来在哪个包里。"""
    form, packed = _forms(line["text"]), _moment(line["created_at"]) or 0
    return next(
        (
            one.where
            for one in _prints(conn, _NAMED, form)
            if one.where != line["packet_id"] and one.said == line["said_at_epoch"] and packed > one.gone
        ),
        None,
    )


def _compared(conn: sqlite3.Connection, text: str) -> bool:
    """这句话有没有撤回过的指纹对得上。没有的是跟着挡下的那句标上的（复述、引用），不归这里放。"""
    form = _forms(text)
    return bool(form) and (
        any(True for kind in (_NAMED, _WHOLE) for _ in _prints(conn, kind, form)) or _old_print(conn, text) is not None
    )


# ---------- 认一遍 ----------


@dataclass
class Settled:
    """已确定来源的重复发言及其证据。"""

    marked: list[str] = field(default_factory=list)  # 这回挡下的句子
    requeue: set[str] = field(default_factory=set)  # 放回了句子的包，连同拿它当上文的后一包：要重抽


def settle(
    conn: sqlite3.Connection, now: str, names: Collection[str], lines: Iterable[sqlite3.Row] | None = None
) -> Settled:
    """这几行（None：现行的包里全部）照现在的撤回记录认一遍：点名撤回过的那一句换个包又投来的，照样标上（谁说的都一样）；Bot 说的，该挡的标
    上撤回，不该挡了的放回来（点名撤回的、挪走撤的不归这里放）。都留痕。早说的先认：挡下了就不算“别处还算数”。要在调用方的事务里跑。"""
    out = Settled()
    if conn.execute("SELECT 1 FROM withdrawn_texts LIMIT 1").fetchone() is None:
        return out
    if lines is None:
        lines = conn.execute(f"{_LINES} AND p.state = 'current' AND p.withdrawn_at IS NULL").fetchall()
    named: Counter[tuple[str, int, str]] = Counter()
    recounted: set[tuple[str, int, str]] = set()  # (包, 第几版, 谁说的)
    done: set[str] = set()
    for line in sorted(lines, key=lambda one: (one["said_at_epoch"], one["packet_id"], one["seq"])):
        if line["sentence_id"] in done or line["packet_gone"] is not None:
            continue
        if line["withdrawn_at"] is None and (origin := _repacked(conn, line)) is not None:
            fresh = mark_withdrawn(conn, line["sentence_id"], now)
            trace(conn, "sentence", fresh, line["packet_id"], line["revision"], BLOCKED, [origin], now)
            out.marked += fresh
            done |= set(fresh)
            continue
        if not said_by_a_bot(line["speaker_role"], line["speaker"], names):
            if line["withdrawn_at"] is None and _says_again(conn, line):
                recounted.add((line["packet_id"], line["revision"], str(line["speaker"])))
            continue
        record = _record(conn, line) if line["withdrawn_at"] is not None else None
        if record is not None and record["cause"] in (None, MOVED_CAUSE):
            # 主人点名撤回的；挪走撤的（批注挪了格、删了重写，D496、D500：补包改成了 Bot 说的也是它）不是 Bot 又说挡下的，这里不管，
            # 不然同一句别处点名撤回过、整包撤回过，会当成挡错了放回来（D482 第十五节第 4 条）
            continue
        why = _why(conn, line, names)
        if line["withdrawn_at"] is None:
            if why is None:
                continue
            fresh, when = mark_withdrawn(conn, line["sentence_id"], now, cause=why.cause), now
            out.marked += fresh
        elif why is None:
            if record is not None and _compared(conn, line["text"]):
                done |= _release(conn, line, str(record["cause"]), now)
                out.requeue.add(line["packet_id"])
            continue
        elif record is None or _traced(conn, line):
            continue
        else:  # 整本重建：靠记录标上的，没有留痕，照记录的时刻补一行
            fresh, when = [line["sentence_id"]], str(record["withdrawn_at"])
        done |= set(fresh)
        conn.executemany(
            "INSERT OR REPLACE INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, ?, ?)",
            [(f"{_HELD}{digest(form.key)}:{one}", why.cause, when) for one in fresh for form in _forms(line["text"])],
        )
        trace(
            conn,
            "sentence",
            fresh,
            line["packet_id"],
            line["revision"],
            BLOCKED,
            [why.cause] if why.cause else [],
            when,
        )
        if why.named:
            named[line["packet_id"], line["revision"], when] += len(fresh)
    for (packet_id, revision, when), count in sorted(named.items()):
        add_warning(conn, kind=REPEATED, now=when, packet_id=packet_id, revision=revision, detail=f"{count} 句")
    for packet_id, revision, speaker in sorted(recounted):
        note_recounted(conn, packet_id, revision, speaker, now)
    for packet_id in sorted(out.requeue):
        out.requeue |= {
            row[0]
            for row in conn.execute(
                "SELECT packet_id FROM packets WHERE state = 'current' AND continues = ?", (packet_id,)
            )
        }
    return out


def note_recounted(conn: sqlite3.Connection, packet_id: str, revision: int, speaker: str, now: str) -> None:
    """记一条 withdrawn_recounted：这个包这一版里“某某”又说了点名撤回过的话、事实，从那句起重新算数了。一个包的一版、一个人一条；已经有了的
    （标了看过的、关掉的也算）不再碰，整本再认一遍不又冒出来。包来了新一版是新的一条（和别的按版本记的提醒一样）。"""
    detail = f"是“{speaker}”说的"
    if (
        conn.execute(
            "SELECT 1 FROM patrol_warnings WHERE kind = ? AND packet_id = ? AND revision = ? AND line = 0 AND detail = ?",
            (RECOUNTED, packet_id, revision, detail),
        ).fetchone()
        is None
    ):
        add_warning(conn, kind=RECOUNTED, now=now, packet_id=packet_id, revision=revision, detail=detail)


def _says_again(conn: sqlite3.Connection, line: sqlite3.Row) -> bool:
    """人说的这一句（_LINES 的一行）是不是点名撤回过的话（一句，一条事实的文字），在撤回以后又说了一遍：从它起重新算数。"""
    form = _forms(line["text"])
    return bool(form) and any(one.gone < line["said_at_epoch"] for one in _prints(conn, _NAMED, form))


def _release(conn: sqlite3.Connection, line: sqlite3.Row, cause: str, now: str) -> set[str]:
    """挡下的这一句（同一个包里同一个人一字不差的一起）放回来。跟着它标上的（复述、引用它的行）也放回来：这个包里没有别的因为同一样挡下的话
    时。返回放回来的句子。"""

    def back(one: sqlite3.Row) -> list[str]:
        return _unmark(conn, one)

    ids = back(line)
    conn.executemany(
        "DELETE FROM withdrawn_texts WHERE key_hash = ?",
        [(f"{_HELD}{digest(form.key)}:{one}",) for one in ids for form in _forms(line["text"])],
    )
    trace(conn, "sentence", ids, line["packet_id"], line["revision"], RELEASED, [cause] if cause else [], now)
    rest = [
        one
        for one in conn.execute(
            _LINES.replace(" WHERE s.quoted = 0", " WHERE s.withdrawn_at IS NOT NULL AND s.packet_id = ?"),
            (line["packet_id"],),
        ).fetchall()
        if (record := _record(conn, one)) is not None and record["cause"] == cause
    ]
    if not any(_compared(conn, one["text"]) for one in rest):
        for one in rest:
            ids += back(one)
    return set(ids)


def _unmark(conn: sqlite3.Connection, one: sqlite3.Row) -> list[str]:
    """跟着别的标上撤回的这一句（_LINES 的一行，同一个包里同一个人一字不差的一起）放回来。返回放回来的句子。"""
    same_line = (one["packet_id"], one["mail"], one["speaker"], one["text"])
    ids = [
        row[0]
        for row in conn.execute(
            "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND coalesce(message_id, '') = ?"
            " AND speaker = ? AND text = ?",
            same_line,
        )
    ]
    conn.execute(
        "DELETE FROM withdrawn_sentences WHERE packet_id = ? AND message_id = ? AND sentence_hash = ? AND cause IS NOT NULL",
        (one["packet_id"], one["mail"], sentence_hash(one["speaker"], one["text"])),
    )
    conn.execute(
        "UPDATE raw_sentences SET withdrawn_at = NULL WHERE packet_id = ? AND coalesce(message_id, '') = ? AND speaker = ? AND text = ?",
        same_line,
    )
    return ids


def arrive(conn: sqlite3.Connection, now: str, names: Collection[str], packet_id: str) -> Settled:
    """收进来的这一包（原文索引换好了）：点名撤回过的那一句换个包又投来的，照样是撤回的；Bot 又说的挡住；别的包里挡下的，那会儿这句话在这一包
    里还算数的，放回来。"""
    remember(conn, names)
    if conn.execute("SELECT 1 FROM withdrawn_texts LIMIT 1").fetchone() is None:
        return Settled()
    held: dict[str, sqlite3.Row] = {}
    for line in conn.execute(f"{_LINES} AND s.packet_id = ?", (packet_id,)).fetchall():
        for row in (row for form in _forms(line["text"]) for row in _starting(conn, f"{_HELD}{digest(form.key)}:")):
            sentence_id = str(row["key_hash"]).split(":", 2)[2]
            found = conn.execute(
                f"{_LINES} AND s.sentence_id = ? AND s.withdrawn_at IS NOT NULL", (sentence_id,)
            ).fetchone()
            if found is not None and found["packet_id"] != packet_id:
                held[sentence_id] = found
    return settle(
        conn, now, names, [*conn.execute(f"{_LINES} AND s.packet_id = ?", (packet_id,)).fetchall(), *held.values()]
    )


def trace(
    conn: sqlite3.Connection,
    kind: str,
    items: Collection[str],
    packet_id: str,
    revision: int,
    what: str,
    basis: Collection[str],
    when: str,
) -> None:
    """追溯重复发言及其对应的原始记录。"""
    conn.executemany(
        "INSERT INTO audit_log (check_kind, item_kind, item_id, trusted, basis, packet_id, revision, created_at, tier, judge)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'rule', 'D343')",
        [(REPEATED, kind, item, what, json.dumps(list(basis)), packet_id, revision, when) for item in items],
    )


def _traced(conn: sqlite3.Connection, line: sqlite3.Row) -> bool:
    row = conn.execute(
        "SELECT trusted FROM audit_log WHERE item_kind = 'sentence' AND item_id = ? AND check_kind = ? AND revision = ?"
        " ORDER BY audit_id DESC LIMIT 1",
        (line["sentence_id"], REPEATED, line["revision"]),
    ).fetchone()
    return row is not None and row[0] == BLOCKED


def released(conn: sqlite3.Connection, cause: str, now: str) -> None:
    """解除撤回 cause 这个包以后：因为它挡下的、现在放回来了的句子，留痕里补一行。"""
    rows = conn.execute(
        "SELECT a.item_id, a.packet_id, a.revision FROM audit_log AS a JOIN raw_sentences AS s ON s.sentence_id = a.item_id AND s.revision = a.revision"
        " WHERE a.check_kind = ? AND a.trusted = ? AND a.basis = ? AND s.withdrawn_at IS NULL AND NOT EXISTS (SELECT 1 FROM audit_log AS later"
        " WHERE later.item_kind = a.item_kind AND later.item_id = a.item_id AND later.check_kind = a.check_kind AND later.audit_id > a.audit_id)",
        (REPEATED, BLOCKED, json.dumps([cause])),
    ).fetchall()
    for row in rows:
        trace(conn, "sentence", [row["item_id"]], row["packet_id"], row["revision"], RELEASED, [cause], now)


# ---------- 点名撤回的事实、关系（D354） ----------


def _scope(fact: sqlite3.Row) -> str:
    from javmem.domain.extraction.merge import scope_key
    from javmem.domain.extraction.normalize import Scope

    return scope_key(
        Scope(
            tuple(sorted(set(json.loads(fact["scope_partitions"])))),
            tuple(sorted(set(json.loads(fact["scope_sensitive"])))),
        )
    )


def relation_item(identity: str, ended: bool) -> str:
    """点名撤回的是哪一条关系：同一条关系的键，加上说的是它在，还是它结束了（点名撤回“转走了”，不挡“还在”）。"""
    return f"R{identity}{'-' if ended else '+'}"


def _spellings(conn: sqlite3.Connection, entity_id: str) -> list[str]:
    names = {
        str(row[0])
        for row in conn.execute(
            "SELECT canonical_name FROM entities WHERE entity_id = ?1 UNION SELECT alias FROM aliases WHERE entity_id = ?1",
            (entity_id,),
        )
    }
    return sorted(names - {""}, key=lambda name: (-len(name), name))


def about(scope: str, subject: str | None) -> str:
    """一条事实的可见范围（merge.scope_key）和主体合起来的指纹。"""
    return digest(f"{scope}\n{subject or ''}")


def text_print(text: str) -> str:
    """一条事实的文字归一以后的指纹；空的回空的。"""
    key = said(text).key
    return digest(key) if key else ""


def wordings(conn: sqlite3.Connection, texts: Iterable[str], entities: Iterable[str]) -> list[str]:
    """这几段文字，加上把里头的名字换成别的叫法写的。"""
    found = {text for text in texts if text}
    for entity_id in entities:
        names = _spellings(conn, entity_id)
        for text in sorted(found):
            written = next((name for name in names if name in text), None)
            if written is not None and len(found) < MAX_WORDINGS:
                found |= {text.replace(written, name) for name in names}
    return sorted(found)[:MAX_WORDINGS]


def withdraw_items(conn: sqlite3.Connection, ids: Iterable[str], now: str) -> dict[str, str]:
    """点名撤回这几条事实、关系：记下是哪几条、哪一刻，连同它们的文字的指纹。要在它们删掉以前跑。返回证据那几句各是因为哪一条。点名共享
    出去的那条不算：撤回它是收回共享，还能再共享。"""
    because: dict[str, str] = {}
    shared = _shared(conn, "item_id")
    for item_id in ids:
        if item_id in shared:
            continue
        fact = conn.execute(
            "SELECT content, subject_entity_id, scope_partitions, scope_sensitive FROM facts WHERE fact_id = ?",
            (item_id,),
        ).fetchone()
        if fact is not None:
            item = item_id
            texts = [
                fact[0],
                *(row[0] for row in conn.execute("SELECT content FROM fact_claims WHERE fact_id = ?", (item_id,))),
            ]
            entities = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT entity_id FROM fact_entities WHERE fact_id = ? ORDER BY entity_id", (item_id,)
                )
            ]
            proofs = conn.execute("SELECT sentence_id FROM evidence WHERE fact_id = ?", (item_id,))
        else:
            row = conn.execute(
                "SELECT identity_key, state, subject_entity_id, object_entity_id, relation_type, kinship FROM relations"
                " WHERE relation_id = ?",
                (item_id,),
            ).fetchone()
            if row is None or not row["identity_key"]:
                continue
            item = relation_item(str(row["identity_key"]), row["state"] == "ended")
            entities = [row["subject_entity_id"], row["object_entity_id"]]
            (one, *_), (other, *_) = (_spellings(conn, end) or [""] for end in entities)
            texts = [
                f"{one} {kind} {other}" for kind in (row["relation_type"], row["kinship"]) if kind
            ]  # 查询里显示的那句
            proofs = conn.execute("SELECT sentence_id FROM relation_evidence WHERE relation_id = ?", (item_id,))
        because |= {proof[0]: because.get(proof[0], item) for proof in proofs}
        rows: list[tuple[str, str | None]] = [(_ITEM + item, None)]
        worded = wordings(conn, texts, entities)
        rows += [
            (f"{_NAMED}{digest(form.key)}:{item}@0~{form.faces}", item) for text in worded for form in _forms(text)
        ]
        if fact is not None:
            where = about(_scope(fact), fact["subject_entity_id"])
            rows += [
                (f"{_FACT}{where}:{key}:{item}", None) for key in sorted({text_print(text) for text in worded} - {""})
            ]
        conn.execute("DELETE FROM withdrawn_texts WHERE key_hash = ?", (_AGAIN + item,))
        conn.executemany(
            "INSERT INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, ?, ?)"
            " ON CONFLICT (key_hash) DO UPDATE SET withdrawn_at = excluded.withdrawn_at",
            [(key, cause, now) for key, cause in rows],
        )
    return because


def withdrawn_items(conn: sqlite3.Connection) -> dict[str, int]:
    """点名撤回过的事实、关系 → 哪一刻撤回的。"""
    return {
        str(row["key_hash"])[len(_ITEM) :]: gone
        for row in _starting(conn, _ITEM)
        if (gone := _moment(row["gone"])) is not None
    }


def withdrawn_facts(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """点名撤回过的事实的文字：范围和主体的指纹（about）→ 文字的指纹 → 哪一条。"""
    found: dict[str, dict[str, str]] = {}
    for row in _starting(conn, _FACT):
        where, words, item = str(row["key_hash"])[len(_FACT) :].split(":", 2)
        found.setdefault(where, {})[words] = item
    return found


def told_again(
    conn: sqlite3.Connection,
    item: str,
    since: str | None,
    now: str,
    names: Collection[str],
    fresh: Collection[str] = (),
) -> set[str] | None:
    """写账时认出来：点名撤回过的这一条，撤回以后人头一回又说它是什么时候（没人说、说的那句也撤回了的是 None）。变了就记下，挡下的那几句重新认，
    跟着它标上撤回的原话（3c）该放的放回来，返回放回了句子、要重抽的包；没变的回 None。fresh：这一回写账才标上的原话，放回来不用重抽（抽取在标
    以前，窗口的字没变）。"""
    row = conn.execute("SELECT withdrawn_at FROM withdrawn_texts WHERE key_hash = ?", (_AGAIN + item,)).fetchone()
    if (row[0] if row is not None else None) == since:
        return None
    conn.execute("DELETE FROM withdrawn_texts WHERE key_hash = ?", (_AGAIN + item,))
    if since is not None:
        conn.execute(
            "INSERT INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, NULL, ?)", (_AGAIN + item, since)
        )
    prints = {
        str(one[0]).split(":", 2)[1]
        for one in conn.execute(
            "SELECT key_hash FROM withdrawn_texts WHERE cause = ? AND key_hash NOT LIKE ?", (item, f"{_SOLE}%")
        )
    }
    lines = [
        line
        for hashed in sorted(prints - {""})
        for held in _starting(conn, f"{_HELD}{hashed}:")
        if (
            line := conn.execute(
                f"{_LINES} AND s.sentence_id = ?", (str(held["key_hash"]).split(":", 2)[2],)
            ).fetchone()
        )
        is not None
    ]
    back = _sole_back(conn, item, since, now, fresh)
    back |= {
        row[0]
        for packet_id in sorted(back)
        for row in conn.execute("SELECT packet_id FROM packets WHERE state = 'current' AND continues = ?", (packet_id,))
    }
    back |= settle(conn, now, names, lines).requeue
    return back | quotes_back(
        conn, now
    )  # 放回来的原话（3c 的、settle 放的）的引用行，放回来以后再查（复审 review11）；这一条变了才走到这里


def hold_sole(conn: sqlite3.Connection, item: str, sentences: Mapping[str, int], now: str) -> list[str]:
    """3c：写账挪走点名撤回过的这一条（item）的几处说法时，只撑着它的那几句原话（sentences：句子 → 挪走的说法说到哪一刻；只撑着它是调用方
    判的，write.LedgerWriter._sole_lines）标上撤回，原因记这一条，留痕；记下 sole: 指纹，这一条重新算数时照它放回来（_sole_back）。已经撤回了
    的不动（别的原因标着的不记）。返回标上的句子。"""
    marked: list[str] = []
    for sentence_id, said_to in sorted(sentences.items()):
        line = conn.execute(f"{_LINES} AND s.sentence_id = ?", (sentence_id,)).fetchone()
        if line is None:
            continue
        if line["withdrawn_at"] is None:
            fresh = mark_withdrawn(conn, sentence_id, now, cause=item)
            trace(conn, "sentence", fresh, line["packet_id"], line["revision"], BLOCKED, [item], now)
            marked += fresh
        elif (record := _record(conn, line)) is None or record["cause"] != item:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO withdrawn_texts (key_hash, cause, withdrawn_at) VALUES (?, ?, ?)",
            (
                f"{_SOLE}{item}:{line['packet_id']}:{line['mail']}:{sentence_hash(line['speaker'], line['text'])}@{said_to}",
                item,
                now,
            ),
        )
    return marked


def _sole_back(
    conn: sqlite3.Connection, item: str, since: str | None, now: str, fresh: Collection[str] = ()
) -> set[str]:
    """3c：这一条从 since 那一刻起重新算数了。跟着它标上撤回的原话（sole:），挪走的说法有说到那一刻以后的（那几处也放回来了），放回来，留痕；
    主人点名撤回了的、别的原因标着的不动。返回放回了句子、要重抽的包（fresh 里的不算：见 told_again）。"""
    start = f"{_SOLE}{item}:"
    back_to = None if since is None else _moment(since)
    by_line: dict[
        tuple[str, str | None, str], list[tuple[str, int]]
    ] = {}  # (包号, 哪封信, 那句的指纹) → 记下的几个键、说到哪一刻
    for row in _starting(conn, start) if back_to is not None else ():
        where, _, said_to = str(row["key_hash"])[len(start) :].rpartition(
            "@"
        )  # 信的编号里可能有 @、冒号：说到哪一刻在最后，指纹没有冒号
        packet_id, _, rest = where.partition(":")
        mail: str | None = None  # 老格式（包号:指纹，没有信那一段，复审 review11 以前记的）：这个包里哪封信的都算
        if ":" in rest:
            mail, _, rest = rest.rpartition(":")
        by_line.setdefault((packet_id, mail, rest), []).append((str(row["key_hash"]), int(said_to)))
    packets: set[str] = set()
    for (packet_id, mail, hashed), keys in sorted(
        by_line.items(), key=lambda pair: (pair[0][0], pair[0][1] or "", pair[0][2])
    ):
        if back_to is None or max(said_to for _, said_to in keys) < back_to:
            continue
        conn.executemany("DELETE FROM withdrawn_texts WHERE key_hash = ?", [(key,) for key, _ in keys])
        for line in conn.execute(
            f"{_LINES} AND s.packet_id = ? AND p.state = 'current' AND s.withdrawn_at IS NOT NULL", (packet_id,)
        ).fetchall():
            if (
                (mail is not None and line["mail"] != mail)
                or sentence_hash(line["speaker"], line["text"]) != hashed
                or (record := _record(conn, line)) is None
                or record["cause"] != item
            ):
                continue
            ids = _unmark(conn, line)
            trace(conn, "sentence", ids, line["packet_id"], line["revision"], RELEASED, [item], now)
            if not set(ids) & set(fresh):
                packets.add(str(line["packet_id"]))
        # 现行那一版里已经没有这句了的：记录也去掉，以后哪一版又带回来不再挡
        conn.execute(
            "DELETE FROM withdrawn_sentences WHERE packet_id = ? AND (? IS NULL OR message_id = ?) AND sentence_hash = ? AND cause = ?",
            (packet_id, mail, mail, hashed, item),
        )
    return packets


def quotes_back(conn: sqlite3.Connection, now: str) -> set[str]:
    """跟着点名撤回过的事实、关系标上撤回的引用行，引的话哪儿都不撤回了的，放回来，留痕（withdraw.stale_quotes）。返回放回了引用行、要重抽的包。
    放回原话（3c 的、收件时就挡下的）以后、解除撤回以后、不带目标的撤回都跑一遍（复审 review11）。"""
    from javmem.application.governance.withdraw import stale_quotes

    packets: set[str] = set()
    for line, cause in stale_quotes(conn):
        trace(conn, "sentence", _unmark(conn, line), line["packet_id"], line["revision"], RELEASED, [cause], now)
        packets.add(str(line["packet_id"]))
    return packets
