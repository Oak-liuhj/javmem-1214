"""问话切词（J2.14，query-api 5.1）：memory_search 在账本里没查到、回退原文层时，问句不能整句去搜，先切成词。

用 jieba（MIT 许可证），加上词典（`javmem.zh.lexicon`：仓库外配置里的人名、公司名，调用方还可以加账本里看得到的别名），
不然没见过的人名会切成单字、丢掉以后什么都查不到。切完丢掉不到两个字的词、问话的虚词（什么、多少、哪个……）。
金额不拼回去：“5万场地费什么时候付”剩下的是“场地”，不然任一词命中就算，会查到所有写着 5 万的句子。

jieba 第一次切词要建前缀词典（一秒左右），建好的缓存写在 cache_dir（调用方给数据目录下的地方）；不给就写系统的临时目录。

分词器记在进程里，一个 slot 一个（查询接口给身份：词典照身份分，J5.5）：第一次用时建，词典没变就一直用它；这个 slot 的
词典变了（写账以后别名变了、别名表改了）建一个新的、旧的不留。几个身份轮着查不互相挤掉；slot 最多 MAX_SLOTS 个（一个
分词器几十 MB），再多就丢最久没用的。不给 slot 的共用一个。

常开的、答很多身份的程序（常驻查询程序，H3.23 第四段）打开 share_base：所有 slot 共用一份 jieba 底词典，每个 slot 只另记
自己加的词，一个约 1 MB，留 SHARED_SLOTS 个。切出来跟各建一个一字不差（tests/test_zh_shared_base.py 钉着）。
"""

from __future__ import annotations

import logging
import re
import threading
from collections import ChainMap, OrderedDict
from collections.abc import Hashable, Iterable
from pathlib import Path

QUESTION_WORDS = frozenset(
    {
        "什么",
        "怎么",
        "怎样",
        "怎么样",
        "为什么",
        "为何",
        "哪个",
        "哪些",
        "哪里",
        "哪儿",
        "哪位",
        "哪天",
        "哪家",
        "多少",
        "几个",
        "几时",
        "何时",
        "什么时候",
        "是否",
        "是不是",
        "有没有",
        "能不能",
        "可不可以",
        "要不要",
        "会不会",
        "对不对",
        "好不好",
        "行不行",
        "多久",
        "多大",
        "多长",
        "如何",
        "请问",
        "时候",  # “什么时候”切成两个词
    }
)
MIN_WORD = 2
_SPACE_OR_PUNCT = re.compile(r"^[\W_]+$")
MAX_SLOTS = 4  # 进程里最多留几个分词器（一个几十 MB）：查询服务一个身份一个进程，只用一个
SHARED_SLOTS = 64  # 共用底词典的时候（share_base）最多留几个：一个只多记自己的词，约 1 MB

_lock = threading.Lock()
# slot → ((词典, 缓存目录), 分词器)，最久没用的在前
_slots: OrderedDict[Hashable, tuple[tuple[tuple[str, ...], str | None], object]] = OrderedDict()
_shared = False  # share_base 打开了没有
_bases: dict[str | None, tuple[dict[str, int], int]] = {}  # 缓存目录 → (底词典, 总词频)：共用的时候一个缓存目录只建一回


def share_base(on: bool = True) -> None:
    """常开的、答很多身份的程序里打开（常驻查询程序 javmem.query.service 起来时开）：所有 slot 共用一份 jieba 底词典，
    每个 slot 的分词器只另记自己加的词（ChainMap 叠一层：查的时候先看自己那层，没有再看底的；加词只写进自己那层，底的不动）。
    jieba 切词只是查词频、加总词频，叠一层跟整份拷一份查到的一样，切出来一字不差。一个 slot 约 1 MB、建一回约 0.15 秒
    （各建一个约 50 MB、0.5 秒），留 SHARED_SLOTS 个。一回一个程序的不用开：只建一个，各建各的反倒快一点（加词时查 ChainMap
    比查 dict 慢）。开、关都清掉记着的分词器；关的时候连底词典一起放掉。"""
    global _shared
    with _lock:
        _shared = on
        _slots.clear()
        if not on:
            _bases.clear()


def _base(cache_dir: Path | None) -> tuple[dict[str, int], int]:
    """共用的底词典（拿着 _lock 时调）：照缓存目录建一回，以后都用它。"""
    key = str(cache_dir) if cache_dir is not None else None
    held = _bases.get(key)
    if held is None:
        import jieba

        base = jieba.Tokenizer()
        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)
            base.cache_file = str(cache_dir / "jieba.cache")
        base.initialize()
        held = _bases[key] = (base.FREQ, base.total)
    return held


def _tokenizer(words: tuple[str, ...], cache_dir: Path | None, slot: Hashable) -> object:
    key = (words, str(cache_dir) if cache_dir is not None else None)
    with _lock:
        held = _slots.get(slot)
        if held is not None and held[0] == key:
            _slots.move_to_end(slot)
            return held[1]
        _slots.pop(slot, None)  # 这个 slot 的词典变了：旧的不留着
        import jieba  # 用到才加载：建前缀词典要一秒左右

        logging.getLogger("jieba").setLevel(logging.WARNING)
        tokenizer = jieba.Tokenizer()
        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tokenizer.cache_file = str(cache_dir / "jieba.cache")
        if _shared:  # 底词典共用，只叠自己这一层（share_base）
            freq, total = _base(cache_dir)
            tokenizer.FREQ, tokenizer.total, tokenizer.initialized = ChainMap({}, freq), total, True
        for word in words:
            tokenizer.add_word(word)
        while len(_slots) >= (SHARED_SLOTS if _shared else MAX_SLOTS):
            _slots.popitem(last=False)
        _slots[slot] = (key, tokenizer)
        return tokenizer


def query_words(
    question: str, words: Iterable[str] = (), *, cache_dir: Path | None = None, slot: Hashable = None
) -> list[str]:
    """问句切成拿去原文层查的词：按词典切，丢掉不到两个字的、问话的虚词，去掉重复的，顺序照问句。slot 是分词器记在
    进程里的名字（查询接口给身份，一个身份一份词典），不给的共用一个。"""
    dictionary = tuple(dict.fromkeys(word.strip() for word in words if word.strip()))
    tokenizer = _tokenizer(dictionary, cache_dir, slot)
    found: dict[str, None] = {}
    for word in tokenizer.lcut(question):  # type: ignore[attr-defined]
        word = word.strip()
        if len(word) < MIN_WORD or word in QUESTION_WORDS or _SPACE_OR_PUNCT.match(word):
            continue
        found.setdefault(word, None)
    return list(found)
