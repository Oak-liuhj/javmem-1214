"""预处理 A（〔日子：…〕）、B（〔指：…〕）往窗口里写标注共用的：标注里的字怎么洗、窗口文字的指纹、写进窗口、记的时间
（减肥块 5：javmem.pipeline.prea、preb 各一份，一字不差）。"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone

from javmem.pipeline.render import RenderedWindow
from javmem.timeutil import iso

_ESCAPE = str.maketrans({"〔": "［", "〕": "］", "\n": " ", "\r": " "})


def clean(text: object) -> str:
    """写进标注（和预处理 B 的名单）的字：〔〕换成［］、换行换成空格，伪造不了别的标注和行。"""
    return str(text).translate(_ESCAPE).strip()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def now() -> str:
    return iso(datetime.now(timezone.utc).astimezone())


def add_notes(rendered: RenderedWindow, notes: Mapping[str, Sequence[Sequence[str]]], label: str) -> RenderedWindow:
    """把标注写进窗口：那一行编号后面（开头已经有〔引用〕、别的预处理的〔…〕这类的，接在它们后面）加〔label：说法 = 值；…〕。
    别的行一字不变；shown（L4 比引文用的原文）不变。"""
    if not notes:
        return rendered
    out = []
    for row in rendered.text.split("\n"):
        ref, space, rest = row.partition(" ")
        pairs = notes.get(ref) if space else None
        if pairs and ref in rendered.shown:
            note = f"〔{label}：" + "；".join(f"{clean(said)} = {clean(value)}" for said, value in pairs) + "〕"
            at = 0  # 原文里的〔〕都换成了［］，开头连着的〔…〕只能是标注：接在它们后面
            while rest.startswith("〔", at) and "〕" in rest[at:]:
                at = rest.index("〕", at) + 1
            row = f"{ref} {rest[:at]}{note}{rest[at:]}"
        out.append(row)
    text = "\n".join(out)
    return replace(rendered, text=text, sha256=sha(text))
