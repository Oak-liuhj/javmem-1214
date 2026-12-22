"""一段字里哪几处写着一个名字，把写着的换掉。查询返回的字（javmem.application.query.view.mask_names）、合并卡片发给模型以前换掉主人的名字
（javmem.application.extraction.samecheck）、点名共享认带出去的名字（javmem.share、写账那边的 _share_alias）都用这一份。两边的偏向正好相反：

**藏名字宁可多藏（swap_names）。** 照比对写法找（verify.fold_map：NFKC、不分大小写、去掉空白，和 L4、L5 认名字一样）；名字里的空格写成点、
横线、下划线的也认（tran.mai、Tran-Mai 都是 Tran Mai；名字自己带的横线、撇不去，不然撞上文件夹名、参数名），看不见的字当没有，拆开写的
音符当合着的。对上了再看它接没接在一串英文、数字里：

- 没接着（挨着的是中文、标点、空白；名字那一头是中文的不看）：换成他现在写的名字。
- 接着的，可能是它：一整串换成不指人的占位。后面、前面紧挨数字的（KVLT2026年）；字母挨字母、大小写看得出接缝的（ZobTalk、KVLTs），
  名字长的、带中文的（网址里的 kvltzorngroup）；长的号前面多了区号的。不只换中间一截，也不换成他的名字：ZobTalk 换成“老丁Talk”，认得
  这个词的一眼就倒推得出藏的是 Zob。给他看的原句里就有一模一样的那一串的，一个字不动：原句跟着答案一起原样返回，换成占位反而指着说“藏的
  名字就在这个词里”（H3.23 A4 的复核）。
- 接着的，多半不是它：一整串一个字不动。短的英文名、大小写看不出接缝的（“email”里的“mai”、“Linda”里的“li”）；前后多了数字的（12号楼里的
  2号楼、12830 里的 283）；隔着空白、点、横线，两头又都接着别的字母，几个词碰巧凑出来的（“kazorb latim”里的 Zorb Lat）。

**点名共享宁可少认（name_spans）。** 名字里有英文、数字的，两头挨着英文、数字就不算写着它，哪怕那一头是中文：卡上多问一句没什么，多认一个，
话里没写的叫法就记成别名、带到通用区去了。

短是 SHORT 个字以内。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cached_property

from javmem.domain.extraction.evidence import fold, fold_map

LATIN_EXTENDED_LIMIT = 0x1F00
LATIN_EXTENDED_START = 0x1E00
LATIN_LIMIT = 0x250

# 多短算短。正式库的账上数过：六个字以内的英文叫法夹在字母中间，几乎都是别的词；七个以上的，是把名字写进了网址、邮箱
MIN_NAME_CHARS = 2
SHORT = 6
LOOSE = 4  # 不到这么多字的名字，不管中间写没写点、横线

_GAPS = "._·・•-"  # 夹在字母中间、有时拿来当空格的
_MARKS = "\u0300-\u036f"  # 拆开写的音符
_UNSEEN = "\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff"  # 软连字符、零宽的、管方向的
_HIDDEN = re.compile(f"[{_UNSEEN}]")
_CELL = re.compile(f".[{_MARKS}{_UNSEEN}]*", re.S)
_DROPPED = re.compile(f"[{_UNSEEN}{_GAPS}]")


def bare(key: str) -> str:
    """粗查用：比对写法再去掉看不见的字和所有的点、横线。一段字里写着一个名字的，bare(名字) 一定在 bare(这段字的比对写法) 里；反过来
    不一定。"""
    return unicodedata.normalize("NFC", _DROPPED.sub("", key))


def _letter(char: str) -> bool:
    """拉丁字母，带音符的也算。别的文字不看边界：中文、日文的字本来就连着写，俄文这些名字后面直接接词尾。"""
    return char.isalpha() and (ord(char) < LATIN_LIMIT or LATIN_EXTENDED_START <= ord(char) < LATIN_EXTENDED_LIMIT)


def _digit(char: str) -> bool:
    return char.isascii() and char.isdigit()


def _plain(piece: str) -> str:
    """一格的字：看不见的去掉、音符合上、全角的换成半角。只换全角的：™、①、Ⅱ、℡ 不是字母、数字，照 NFKC 全换的话成了 TM、1、II、TEL，
    名字就像是和后面连着了（“KVLT™的报价”）。合不上的取头一个字。"""
    char = unicodedata.normalize("NFC", _HIDDEN.sub("", piece))[:1]
    return (
        unicodedata.normalize("NFKC", char) if char and unicodedata.decomposition(char).startswith("<wide>") else char
    )


@dataclass(frozen=True)
class _Reading:
    """一段字读成一格一格的：一个字连同后面拆开写的音符、看不见的字算一格。"""

    spans: list[tuple[int, int]]  # 每一格在原文里的起止
    chars: list[str]  # 每一格的字（_plain）
    exact: tuple[str, list[int]]  # 比对写法，和里面每个字是第几格的
    loose: tuple[str, list[int]]  # 再去掉夹在两个字母中间的点、横线、下划线

    def attached(self, at: int) -> bool:
        """第 at 格接不接着它前一格：都是英文、数字。"""
        return 0 < at < len(self.chars) and all(_letter(char) or _digit(char) for char in self.chars[at - 1 : at + 1])

    @cached_property
    def runs(self) -> list[tuple[int, int]]:
        """每一格在哪一整串英文、数字里，这一串从第几格到第几格；两头都不接着的就是它自己一格。"""
        found: list[tuple[int, int]] = []
        for at in range(1, len(self.chars) + 1):
            if not self.attached(at):
                found += [(len(found), at)] * (at - len(found))
        return found

    def seam(self, at: int) -> bool:
        """接着的两个字母，大小写看不看得出接缝：小写后面是大写（KvltADR）；大写后面是小写，再前面还是大写、数字（KVLTs、3Zs）；大写后面又起
        一个首字母大写的词（ADRKvlt）。"""
        before, after = self.chars[at - 1 : at + 1]
        if before.islower():
            return after.isupper()
        earlier, later = "".join(self.chars[at - 2 : at - 1]), "".join(self.chars[at + 1 : at + 2])
        return before.isupper() and (
            after.islower() and (earlier.isupper() or _digit(earlier)) or after.isupper() and later.islower()
        )


def _read(text: str) -> _Reading:
    letters: dict[int, str] = {}
    for char, index in zip(*fold_map(text), strict=True):
        letters[index] = letters.get(index, "") + char
    spans = [match.span() for match in _CELL.finditer(text)]
    chars = [_plain(text[begin:finish]) for begin, finish in spans]
    exact: tuple[list[str], list[int]] = ([], [])
    loose: tuple[list[str], list[int]] = ([], [])
    for number, (begin, finish) in enumerate(spans):
        piece = letters.get(begin, "")
        if piece and finish - begin > 1:
            piece = fold(unicodedata.normalize("NFC", _HIDDEN.sub("", text[begin:finish])))
        between = 0 < number < len(chars) - 1 and chars[number - 1].isalpha() and chars[number + 1].isalpha()
        for folded, cells in (exact,) if piece and piece in _GAPS and between else (exact, loose):
            folded.extend(piece)
            cells.extend([number] * len(piece))
    return _Reading(spans, chars, ("".join(exact[0]), exact[1]), ("".join(loose[0]), loose[1]))


def _written(read: _Reading, key: str) -> Iterator[tuple[int, int, bool]]:
    """key（比对写法）写着的每一处：第几格到第几格，是不是单独写着的。接着别的英文、数字，多半不是它的不给。"""
    name = _read(key).exact[0]
    found: set[tuple[int, int]] = set()
    for (folded, cells), needle in ((read.exact, name), (read.loose, name if len(name) >= LOOSE else "")):
        low = folded.find(needle) if needle else -1
        while low >= 0:
            high = low + len(needle)
            if (
                cells[low - 1 : low] != cells[low : low + 1] and cells[high - 1 : high] != cells[high : high + 1]
            ):  # Ⅱ、℡ 拆得出几个字母，不从中间算起
                found.add((cells[low], cells[high - 1] + 1))
            low = folded.find(needle, low + 1)
    for begin, finish in sorted(found):
        alone = not read.attached(begin) and not read.attached(finish)
        if alone or _could_be(read, name, begin, finish):
            yield begin, finish, alone


def _could_be(read: _Reading, name: str, begin: int, finish: int) -> bool:
    """接在一串英文、数字里的这一处，会不会真是它。"""
    blind = 0  # 几头是字母接着字母、大小写又看不出接缝
    for at in (begin, finish):
        if not read.attached(at):
            continue
        before, after = read.chars[at - 1 : at + 1]
        if _digit(before) and _digit(after) and not (name.isdigit() and len(name) > SHORT):
            return False  # 前后多了数字的是另一个数、另一个门牌；长的号才可能只是前面多了区号
        blind += _letter(before) and _letter(after) and not read.seam(at)
    if blind == MIN_NAME_CHARS and not all(char.isalnum() for char in read.chars[begin:finish]):
        return False  # 几个词碰巧凑出来的
    return not blind or len(name) > SHORT or not name.isascii()


def swap_names(
    text: str,
    names: Mapping[str, str],
    blank: str,
    keep: Collection[str] = (),
    said: Callable[[], Iterable[str]] | None = None,
) -> str:
    """text 里写着的 names（比对写法 → 换成什么）都换掉，返回换过的原文；别处原样不动。接在一串英文、数字里的，整串换成 blank；那一整串
    原样写在 said 里的（跟着这段字一起给人看的原句，用得着才去取）不换。

    - 一个名字整个在另一个里面的，换长的那个；长的其实没写在那里的，换短的（“Mai Lin”里 maili 不是，mai 是）。两处叠住一半的，分不清
      是哪一个，一起换成 blank：不留下半个名字。
    - keep 是要留着的名字：整个落在它里面的、和它叠住一半的不换（“周建”在“周建华”里）；它整个落在要换的里面的照换（“Mai”在
      “Tran Mai”里）。它自己也要写在那里才算：“KVLT ADR”里没有 ta。
    - 一遍换完，换上去的字不会再被换。"""
    if not text or not names:
        return text
    read = _read(text)
    kept = [(begin, finish) for name in keep for begin, finish, _ in _written(read, name)]
    lines: list[_Reading] | None = None
    quoted: dict[tuple[int, int], bool] = {}  # 哪一整串 → 看得到的原句里有没有一模一样的
    hits = []
    for key, shown in names.items():
        for begin, finish, alone in _written(read, key):
            if any(start < finish and begin < end and not (begin <= start and end <= finish) for start, end in kept):
                continue
            if not alone:
                begin, finish = read.runs[begin][0], read.runs[finish - 1][1]
                if (begin, finish) not in quoted:
                    if lines is None:
                        lines = [_read(line) for line in said()] if said is not None else []
                    whole = fold("".join(read.chars[begin:finish])) if lines else ""
                    quoted[begin, finish] = any(stands for line in lines for _, _, stands in _written(line, whole))
                if quoted[begin, finish]:
                    continue
            hits.append((begin, finish, shown if alone else blank))
    swaps: list[tuple[int, int, str]] = []
    for begin, finish, shown in sorted(hits, key=lambda hit: (hit[0], -hit[1], hit[2] == blank)):
        if not swaps or begin >= swaps[-1][1]:
            swaps.append((begin, finish, shown))
        elif finish > swaps[-1][1]:
            swaps[-1] = (swaps[-1][0], finish, shown if shown == swaps[-1][2] else blank)
    pieces: list[str] = []
    last = 0
    for begin, finish, shown in swaps:
        pieces += (text[last : read.spans[begin][0]], shown)
        last = read.spans[finish - 1][1]
    return "".join((*pieces, text[last:]))


def name_spans(text: str, key: str) -> list[tuple[int, int]]:
    """点名共享认“这句话里写着谁”：key（比对写法）在 text 里写着的每一处，原文的起止。比藏名字严得多，见模块开头。"""
    folded, where = fold_map(text)
    spans: list[tuple[int, int]] = []
    low = folded.find(key) if key else -1
    while low >= 0:
        begin, finish = where[low], where[low + len(key) - 1] + 1
        if not _wordy(text[begin:finish]) or not _wordy(text[max(0, begin - 1) : begin] + text[finish : finish + 1]):
            spans.append((begin, finish))
        low = folded.find(key, low + 1)
    return spans


def _wordy(piece: str) -> bool:
    """里面有没有英文、数字：全角的、带音符的都算；拆开写的音符、看不见的字，后面接着什么说不准，也当有。"""
    return any(
        unicodedata.combining(char) or _HIDDEN.match(char) or _letter(_plain(char)) or _digit(_plain(char))
        for char in piece
    )
