"""写原文索引。全文索引 raw_fts、raw_norm_fts 靠触发器跟着 raw_sentences 走，这里不用管。

每一句多存一份统一写法（norm，javmem.zh.search.searchable，D77），raw_search 查的是它。
还存一份比引用用的写法的指纹（copy_key，D101）：取包时按它找账本里同样的话，看引用的旧信在不在。
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Collection

from javmem.packet.model import Packet
from javmem.raw.said import said
from javmem.raw.sentences import Sentence, iter_sentences
from javmem.timeutil import epoch, iso
from javmem.zh.search import searchable

_INSERT = (
    "INSERT INTO raw_sentences (sentence_id, packet_id, revision, seq, section_kind, section_no, line_no,"
    " sentence_no, field, text, speaker, speaker_role, said_at, said_at_epoch, origin, quoted,"
    " message_id, thread_id, subject, withdrawn_at, norm, copy_key)"
    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_FILL_BATCH = 2000

# 比引用用的写法（D101）：去掉开头的 >、压空白、去掉结尾的句末标点，和撤回认引用时一样（withdraw._quote_key）
_COPY_PREFIX = re.compile(r"^(?:>\s?)+")
_COPY_SPACES = re.compile(r"\s+")
COPY_TRAILING = " 　。．.!！?？;；"
COPY_MIN_CHARS = 8  # 太短的话（“好的，收到。”）谁都说过，不比


def copy_form(text: str) -> str:
    """比引用用的写法：“> We ship on Nov 15.”和原话“We ship on Nov 15”是一句。"""
    return _COPY_SPACES.sub(" ", _COPY_PREFIX.sub("", text.strip())).strip().rstrip(COPY_TRAILING)


def copy_key(text: str) -> str | None:
    """原文索引的 copy_key：比引用用的写法的指纹，8 个字以上才有。"""
    form = copy_form(text)
    if len(form) < COPY_MIN_CHARS:
        return None
    return hashlib.sha256(f"javmem-copy\n{form}".encode("utf-8")).hexdigest()


def _refill(conn: sqlite3.Connection, column: str, compute: Callable[[str], str | None]) -> int:
    """照 compute 重算每一句（raw_sentences）的 column，一批 _FILL_BATCH 句、照 id 往后走，只改变了的；返回改了几句。"""
    total = 0
    last = 0
    while True:
        rows = conn.execute(
            f"SELECT id, text, {column} FROM raw_sentences WHERE id > ? ORDER BY id LIMIT ?", (last, _FILL_BATCH)
        ).fetchall()
        if not rows:
            break
        changed = [(value, row[0]) for row in rows if (value := compute(row[1])) != row[2]]
        conn.executemany(f"UPDATE raw_sentences SET {column} = ? WHERE id = ?", changed)
        total += len(changed)
        last = rows[-1][0]
    return total


def fill_copy_key(conn: sqlite3.Connection) -> int:
    """按比引用用的写法补上每一句的 copy_key，返回改了几句。账本迁移（0012）在它的事务里调。"""
    return _refill(conn, "copy_key", copy_key)


def fill_norm(conn: sqlite3.Connection) -> int:
    """按现在的统一写法重算每一句的 norm，返回改了几句。全文索引靠触发器跟着改（旧的删掉、新的加上）。
    账本迁移（0010）在它的事务里调；以后统一写法改了，新的迁移也调它。"""
    return _refill(conn, "norm", searchable)


ANYONE = "\n"  # 记录里“不分是谁说的”：人名里没有换行，撞不上真的说话人
# 撤回记录的 cause 记它的：批注跨来源挪了格、删了重写（隔轮撤回，D482、D496、D500），旧包那一份撤下来，主人这一批别处还说着。不算点名撤回，不记 Bot 比对的
# 指纹（Bot 以后原样复述不挡）；别的包里引用它的行不跟着标，也不当跟着别的包标上的引用放回来；不是哪个包、哪条事实的编号，解除撤回哪个
# 包都不会放它。可那条批注是删了、挪走的，它带的附件跟点名撤回一样一起撤（javmem.pipeline.normalize._with_attachments）
MOVED_CAUSE = "moved"


def _fingerprint(speaker: str, text: str) -> str:
    return hashlib.sha256(f"{speaker}\n{text}".encode("utf-8")).hexdigest()


def sentence_hash(speaker: str, text: str) -> str:
    """一句原文的指纹：说话人加原句。单条撤回的记录、证据都按它认，不按句子编号（编号只是位置）。"""
    return _fingerprint(speaker, text)


def covered(records: Collection[tuple[str, str]], message_id: str | None, digest: str) -> bool:
    """单条撤回的记录 (message_id, 指纹) 里有没有这一句：同一封信的（邮件），或者整个包的（对话包、
    迁移 0011 以前没记是哪一封的邮件记录）。"""
    return (message_id or "", digest) in records or ("", digest) in records


def mark_withdrawn(conn: sqlite3.Connection, sentence_id: str, now: str, *, cause: str | None = None) -> list[str]:
    """把一句标成已撤回，返回这次新标上的句子编号（同一封信、同一个包里同一个人一字不差的话一起标）。
    要在调用方的事务里跑。

    记录按“这个包、这封信、这个人、这句话”记：换版本之后位置可能变了，只能靠这个认出它。对话包没有“这封信”，
    同一个包里同一个人一字不差的话会一起挡住，宁可多挡；邮件包只挡同一封信里的（D73 第 17 条）：同一个人别的信的
    发件人、称呼、署名、附件名那一行一字不差，不跟着标。别人说的同样的话不受影响。
    cause 是因为撤回哪个包才跟着标的（别的包里引用它的行），解除撤回那个包时按它解除；点名撤回的是空的。
    句子不存在，或者早就撤回了，返回空列表。
    """
    row = conn.execute(
        "SELECT packet_id, speaker, text, message_id FROM raw_sentences WHERE sentence_id = ?", (sentence_id,)
    ).fetchone()
    if row is None:
        return []
    mail = row["message_id"] or ""
    conn.execute(
        "INSERT INTO withdrawn_sentences (packet_id, message_id, sentence_hash, withdrawn_at, cause) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (packet_id, message_id, sentence_hash)"
        " DO UPDATE SET cause = CASE WHEN excluded.cause IS NULL THEN NULL ELSE cause END",
        (row["packet_id"], mail, _fingerprint(row["speaker"], row["text"]), now, cause),
    )
    same = "packet_id = ? AND coalesce(message_id, '') = ? AND speaker = ? AND text = ? AND withdrawn_at IS NULL"
    params = (row["packet_id"], mail, row["speaker"], row["text"])
    marked = [
        found["sentence_id"] for found in conn.execute(f"SELECT sentence_id FROM raw_sentences WHERE {same} ORDER BY seq", params)
    ]
    conn.execute(f"UPDATE raw_sentences SET withdrawn_at = ? WHERE {same}", (now, *params))
    return marked


def withdraw_sentence(conn: sqlite3.Connection, sentence_id: str, now: str) -> bool:
    """把一句标成已撤回（见 mark_withdrawn）。句子不存在时返回 False。"""
    exists = conn.execute("SELECT 1 FROM raw_sentences WHERE sentence_id = ?", (sentence_id,)).fetchone()
    if exists is None:
        return False
    mark_withdrawn(conn, sentence_id, now)
    return True


def withdrawn_lines(conn: sqlite3.Connection, packet_id: str) -> dict[str, str | None]:
    """这个包里单条撤回了的句子 → 因为什么：主人点名的是空的；跟着别的包撤回标上的、因为 Bot 又说了一遍挡下的，是那个包（事实）。"""
    records: dict[tuple[str, str], str | None] = {}
    for mail, digest, cause in conn.execute("SELECT message_id, sentence_hash, cause FROM withdrawn_sentences WHERE packet_id = ?", (packet_id,)):
        records[mail, digest] = cause
    out: dict[str, str | None] = {}
    for sentence_id, mail, speaker, text in conn.execute(
        "SELECT sentence_id, coalesce(message_id, ''), speaker, text FROM raw_sentences WHERE packet_id = ? AND withdrawn_at IS NOT NULL ORDER BY seq",
        (packet_id,)):
        digest = _fingerprint(speaker, text)
        found = [records[key] for key in ((mail, digest), ("", digest)) if key in records]
        out[sentence_id] = None if not found or None in found else found[0]
    return out


def _renamed(conn: sqlite3.Connection, packet_id: str, sentences: Collection[Sentence],
             records: Collection[sqlite3.Row]) -> dict[tuple[str, str], str]:
    """点名撤回过的话，这个包的新一版里换了说话人、写法稍微动了的（标点、空白、加个 [语音]，javmem.raw.said）：(哪封信, 新的指纹) → 什么时候
    撤回的。同一个包、同一封信里，原来撤回了的那句话，照原样的少了几处，别的地方一样的话就是它；原来就有别人说过一样的、没撤回的，不动。记录
    补上新的写法，以后再换版本、整本重建都认得出；新一版里整句没了、也没有别人还说着的，补一条不分是谁说的（ANYONE），哪一版又带回来也认得
    出。挪走撤的（MOVED_CAUSE：批注挪了格、删了重写，D496、D500）也跟着走，补的记录照旧记 moved（不挡 Bot 复述）：它是照撤回记录导进来的，
    收件时认不出来（D500 复审 B：整本重建带补包改了说话人，原来停在核撤回那一步）。同一句点名撤回的、挪走撤的都有，照点名撤回。跟着别的包
    标上的（cause 是包号、事实：引用行，Bot 又说了一遍挡下的）不跟着走，收件时照新的说话人再认。"""
    carried = {(row["message_id"], row["sentence_hash"]): (row["withdrawn_at"], row["cause"]) for row in records
               if row["cause"] is None or row["cause"] == MOVED_CAUSE}
    if not carried:
        return {}

    def stamp(mail: str, speaker: str, text: str) -> tuple[str, str | None] | None:
        digest = _fingerprint(speaker, text)
        return carried.get((mail, digest)) or carried.get(("", digest))

    gone: Counter[tuple[str, str]] = Counter()  # (哪封信, 归一以后的话) → 撤回了几处，新一版里找着一处减一处
    stamps: dict[tuple[str, str], tuple[str, str | None]] = {}  # → (什么时候撤回的, 原因：点名撤回的是空的，挪走撤的是 moved)
    kept: set[tuple[str, str, str]] = set()  # 没撤回的 (哪封信, 归一以后的话, 谁说的)
    for mail, text, speaker, withdrawn_at in conn.execute(
        "SELECT coalesce(message_id, ''), text, speaker, withdrawn_at FROM raw_sentences WHERE packet_id = ? AND quoted = 0", (packet_id,)
    ):
        where = (mail, said(text).key)
        if withdrawn_at is None:
            kept.add((*where, speaker))
        elif (found := stamp(mail, speaker, text)) is not None:
            gone[where] += 1
            if where not in stamps or stamps[where][1] is not None:  # 点名撤回的先于挪走撤的
                stamps[where] = found
    renamed: dict[tuple[str, str], set[tuple[str, str]]] = {}  # (哪封信, 归一以后的话) → 新的 (谁说的, 原话)
    still: set[tuple[str, str]] = set()  # 别人说的、没撤回的那一句还在
    for sentence in sentences:
        if sentence.quoted:
            continue
        where = (sentence.message_id or "", said(sentence.text).key)
        if where not in stamps:
            if (found := stamp(where[0], ANYONE, where[1])) is None:
                continue
            gone[where], stamps[where] = 1, found
        if stamp(where[0], sentence.speaker, sentence.text) is not None:
            gone[where] -= 1
        elif (*where, sentence.speaker) in kept:
            still.add(where)
        else:
            renamed.setdefault(where, set()).add((sentence.speaker, sentence.text))
    added = {
        (where[0], _fingerprint(speaker, text)): stamps[where]
        for where, count in gone.items() if count > 0
        for speaker, text in sorted(renamed.get(where) or (set() if where in still else {(ANYONE, where[1])}))
    }
    conn.executemany(
        "INSERT INTO withdrawn_sentences (packet_id, message_id, sentence_hash, withdrawn_at, cause) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (packet_id, message_id, sentence_hash) DO UPDATE SET cause = CASE WHEN excluded.cause IS NULL THEN NULL ELSE cause END",
        [(packet_id, mail, digest, when, cause) for (mail, digest), (when, cause) in added.items()],
    )
    return {key: when for key, (when, _) in added.items()}


def replace_packet_sentences(conn: sqlite3.Connection, packet: Packet) -> int:
    """把这个包的原文索引换成这一版的，返回有几行。要在调用方的事务里跑。

    单条撤回的内容不会因为替换又回来：按 withdrawn_sentences 的记录，新版本里的这些句子也标上（邮件只标同一封信的）。点名撤回的、
    挪走撤的，说话人变了、标点空白动了也照样算（_renamed）。
    """
    header = packet.header
    records = conn.execute(
        "SELECT message_id, sentence_hash, withdrawn_at, cause FROM withdrawn_sentences WHERE packet_id = ?", (header.packet_id,)
    ).fetchall()
    sentences = list(iter_sentences(packet))
    withdrawn = {(row["message_id"], row["sentence_hash"]): row["withdrawn_at"] for row in records}
    withdrawn.update(_renamed(conn, header.packet_id, sentences, records))

    def withdrawn_at(message_id: str | None, digest: str) -> str | None:
        found = withdrawn.get((message_id or "", digest))
        return found if found is not None else withdrawn.get(("", digest))

    conn.execute("DELETE FROM raw_sentences WHERE packet_id = ?", (header.packet_id,))

    rows = [
        (
            sentence.sentence_id,
            header.packet_id,
            header.revision,
            seq,
            sentence.section_kind,
            sentence.section_no,
            sentence.line_no,
            sentence.sentence_no,
            sentence.field,
            sentence.text,
            sentence.speaker,
            sentence.speaker_role,
            iso(sentence.said_at),
            epoch(sentence.said_at),
            sentence.origin,
            int(sentence.quoted),
            sentence.message_id,
            sentence.thread_id,
            sentence.subject,
            withdrawn_at(sentence.message_id, _fingerprint(sentence.speaker, sentence.text)),
            searchable(sentence.text),
            copy_key(sentence.text),
        )
        for seq, sentence in enumerate(sentences, 1)
    ]
    conn.executemany(_INSERT, rows)
    return len(rows)
