"""两句话是不是一样的话：归一以后再比（D343）。撤回过的话 Bot 又说（javmem.application.governance.repeats）、同一个包换了版本（raw.index）都照这里比。

**不算差别的：** 空白、标点、markdown 记号、网页标签、全角半角、大小写、零宽字；行首的 [转发 自 …]、[外部:…]、[语音]（包的记号）；
各种横线算一种；千分位的逗号。表情多一个、少一个不算。

**算差别的：** 字、数。数里头的小数点、冒号、斜线、横线，数前面的正负号，括号里只有一个数的（账上是负数）；百分号、币种、问号；
“C#”的井号；没做好、没通过、等着、涨、跌这几样记号（❌⏳▲▼，SIGNS）：✅ 换成 ❌ 不是一句。别的表情换成另一个的也不是一句。

**句首的重点记号（4a）：** Bot 常在句首放个 🔴🟠🟡🔄📈📉、后面空一格，当重点记号用。said 照旧当它是“没通过、等着、涨、跌”；比撤回过的话时
（javmem.application.governance.repeats）去掉了也比一回（forms、alike）。❌🚫⏳ 有意思，不去；不在句首的、后面没空的不算。同一个包换了版本（raw.index）不这样比。
已知不去的：前面带编号的（“1. 🔴 …”：编号算字）、两个记号挨着没空格的（“🔴🔴 …”）。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from functools import lru_cache
from typing import NamedTuple

ASCII_MAX = 127

MIN_CHARS = 8  # 太短的话（“好的，收到。”）谁都说过，不拿去和别的包比

_MARKER = re.compile(r"[\s*_~`]*\[(?:转发|外部|语音)[^\]]*\][\s*_~`]*")
_TAG = re.compile(r"</?[A-Za-z][^<>]{0,40}>|&nbsp;|ℹ")  # ℹ NFKC 以后成了字母 i
_KEYCAP = re.compile("([0-9#*])️?⃣")  # 1️⃣：行首的是列表的记号，别处的当那个数
_LONG_DASH = re.compile("[‐‑‒–—―−⁃-]{2,}")  # 破折号是标点
_DASH = re.compile("[‐‑‒–—―−⁃]")
_POWERS = str.maketrans({"¹": "^1", "²": "^2", "³": "^3"})  # 先写开：NFKC 以后 10² 就成了 102
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_RANGE = re.compile(r"(?<=\d)\s*[-~]\s*(?=\d)")
_NEGATIVE = re.compile(r"\(\s*([\d.,]+\s*%?)\s*\)")  # （300）：账上是负数
_IDENTIFIER = re.compile(r"(?<=[a-z0-9])_(?=[a-z0-9])", re.IGNORECASE)
# 零宽字（Unicode 的 Cf 那一类）、变体符、肤色。键帽的框（U+20E3）留着，后面认
_INVISIBLE = re.compile(
    "[\u00ad\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufe00-\ufe0f\ufeff\ufff9-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U0001f3fb-\U0001f3ff\U000e0001\U000e0020-\U000e007f"
    "\U000e0100-\U000e01ef]+"
)
_PART = re.compile(r"[^\W_]+|.", re.DOTALL)  # 连着的字和数照写；别的一个一个看
_SIGNS = {"×": "❌✖✗✘☒❎🔴👎🚫⛔🛑", "…": "⏳⌛🔄🟡🟠☐⬜🔲⏸", "↑": "▲△⬆🔺🔼📈⤴", "↓": "▼▽⬇🔻🔽📉⤵"}
_SIGN_OF = {char: sign for sign, chars in _SIGNS.items() for char in chars} | {"↑": "↑", "↓": "↓"}
_DONE = frozenset("✅✔☑🟢👍🆗✓")  # 打勾：加不加都一样
_KEPT = frozenset("%‰?°")  # 是标点、符号，可是有意思的
_LEAD = re.compile("[🔴🟠🟡🔄📈📉]\ufe0f?\\s+")  # 句首当重点记号的（4a）


class Said(NamedTuple):
    """携带来源和位置的原文发言。"""

    key: str  # 归一以后的话
    faces: str  # 话里别的表情，照先后


@lru_cache(maxsize=8192)
def said(text: str) -> Said:
    """一句话比的时候的写法（见模块开头）。"""
    while (marker := _MARKER.match(text)) is not None:
        text = text[marker.end() :]
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", _TAG.sub(" ", text).translate(_POWERS)).casefold())
    start = 0
    while start < len(text) and (keycap := _KEYCAP.match(text, start)) is not None:
        start = keycap.end()  # 行首的 1️⃣、2️⃣
    text = _KEYCAP.sub(r"\1", text[start:])
    text = _DASH.sub("-", _LONG_DASH.sub(" ", text))
    text = _IDENTIFIER.sub("\x00", _NEGATIVE.sub("\x01\\1\x02", _RANGE.sub("-", _THOUSANDS.sub("", text))))
    if text.startswith("> "):
        text = text.lstrip("> ")
    out: list[str] = []
    faces: list[str] = []
    dropped = False  # 刚去掉过东西
    for match in _PART.finditer(text):
        part = match[0]
        kept = part if part.isalnum() else _kept(text, match.start(), started=bool(out))
        if not kept:
            if ord(part) > ASCII_MAX and part not in _DONE and unicodedata.category(part) in ("So", "Sk", "Sm"):
                faces.append(part)
            dropped = True
            continue
        if dropped and out and out[-1][-1].isdigit() and kept[0].isdigit():
            out.append(" ")  # “1. 5 个箱子”不是“15 个箱子”
        out.append(kept)
        dropped = False
    return Said("".join(out), "".join(faces))


def _kept(text: str, index: int, *, started: bool) -> str:
    """这个字比的时候写成什么，不算的是空的。started：前面已经有算数的字了。"""
    char = text[index]
    if char in _SIGN_OF:
        return _SIGN_OF[char]
    if char == "\x00":
        return "_"
    if char == "\x01":
        return "("
    if char == "\x02":
        return ")"
    if char in _KEPT:
        return char
    before, after = text[index - 1 : index], text[index + 1 : index + 2]
    kind = unicodedata.category(char)
    if char.isspace() or kind in ("So", "Sk", "Cc", "Me", "Mn"):
        return ""
    if char in "<>+":  # “>5 万”“+5%”；行首引用的 “> ” 上面去掉了
        return char if after.isdigit() or char == "+" and started else ""
    if char == "#":
        return char if before.isascii() and before.isalpha() else ""
    if kind == "Sm":  # 箭头、约等号这些：行首的是列表的记号，句子中间的有意思（“甲 → 乙”）
        return char if started and char not in "|~" else ""
    if kind[0] != "P" and char not in "`|~":
        return char
    if not after.isdigit():
        return ""
    if char == "-":
        return char
    return char if before.isdigit() or char == "." and before != "." else ""


def same(one: str, other: str) -> bool:
    """两句话是不是一样的话。"""
    left, right = said(one), said(other)
    return left.key == right.key and same_faces(left.faces, right.faces)


def same_faces(one: str, other: str) -> bool:
    """判断两段发言的参与者是否相同。"""
    return not one or not other or one == other


def said_lead(text: str) -> Said | None:
    """句首有重点记号（_LEAD）的，去掉以后比的写法；没有的回 None。句首：前面只有 said 不算的东西（空白、markdown 记号、包的记号、别的
    表情）。几个连着的都去掉。"""
    rest, cut = text, False
    while (mark := _LEAD.search(rest)) is not None and not said(rest[: mark.start()]).key:
        rest, cut = rest[: mark.start()] + rest[mark.end() :], True
    return said(rest) if cut else None


@lru_cache(maxsize=8192)
def forms(text: str) -> tuple[Said, ...]:
    """比撤回过的话时一句话的几种写法：said 的；句首有重点记号的，再加上去掉了的。"""
    form, lead = said(text), said_lead(text)
    return (form,) if lead is None or lead.key == form.key else (form, lead)


def alike(one: str, other: str) -> bool:
    """比撤回过的话用的（javmem.application.governance.repeats）：same，或者句首的重点记号去掉了一样（一边有、两边都有都算）。"""
    return any(
        left.key == right.key and same_faces(left.faces, right.faces) for left in forms(one) for right in forms(other)
    )


def digest(key: str) -> str:
    """返回供重复发言核对的内容摘要。"""
    return hashlib.sha256(f"javmem-withdrawn-said\n{key}".encode("utf-8")).hexdigest()
