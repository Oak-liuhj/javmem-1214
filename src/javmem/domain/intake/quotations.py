"""引用匹配规则。短句不生成指纹，避免将同一句问候视为同一份证据。"""

import hashlib
import re

# 持久化到 raw_sentences.copy_role 的编码。读取批次和记录引用归属须保持一致。
ROLE_OTHER, ROLE_ORIGINAL, ROLE_COPY, ROLE_INSERTED = 0, 1, 2, 3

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


# 跨来源迁移的批注也按撤回处理，避免附件重新入账。
MOVED_CAUSE = "moved"
