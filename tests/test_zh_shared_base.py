"""切词：常驻查询程序里所有身份共用一份 jieba 底词典（segment.share_base，H3.23 第四段，第五任 12-14 点的）。

底词典里只有 jieba 自带的词，跟身份无关；每个身份的词（别名表里它看得到的名字、账本里它看得到的叫法）一律只进它自己那一层。
要钉住的：
- 切出来一字不差：40 套编的词典 × 1,000 句，共用的跟真从缓存读一份、各建各的（老路就是这样）一样；随机造的再比一遍；
- 一个身份的词怎么改，都不影响另一个身份切出来的；底词典一个词都不多；
- 留几个、最久没用的先丢；关掉以后照旧各建各的、底词典放掉。
词、问话都是编的（年份用 2031）。
"""

from __future__ import annotations

import random
from collections import ChainMap
from collections.abc import Iterator
from pathlib import Path

import jieba
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from javmem.domain.language import segment
from javmem.domain.language.segment import query_words

POOL = "乔一川柏庭舟岑小舟韩东林沅总明哥越南订单报价单定金到账合同付款仓库租金客户入职货到港工资财务新同事下周上个月那批几号多少什么时候发了没有的吗跟签"
QUESTION_POOL = POOL + "，？ 2031年3月7号ABC5万"
WORDS = st.lists(st.text(alphabet=POOL, min_size=2, max_size=5), max_size=40)
QUESTIONS = st.lists(st.text(alphabet=QUESTION_POOL, min_size=1, max_size=30), min_size=1, max_size=8)


@pytest.fixture(scope="module")
def cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("jieba-shared")
    segment.share_base(False)
    yield path
    segment.share_base(False)


@pytest.fixture
def sharing(cache: Path) -> Iterator[Path]:
    segment.share_base(True)
    try:
        yield cache
    finally:
        segment.share_base(False)


def loaded_fresh(words: list[str], cache: Path) -> jieba.Tokenizer:
    """老路的分词器：真从缓存读一份底词典，再一个个加词。"""
    tokenizer = jieba.Tokenizer()
    tokenizer.cache_file = str(cache / "jieba.cache")
    for word in words:
        tokenizer.add_word(word)
    return tokenizer


def own_copy(words: list[str], freq: dict[str, int], total: int) -> jieba.Tokenizer:
    """跟老路一样的分词器，快一点的造法：底词典整份拷一份（跟从缓存读一份一样），再一个个加词。"""
    tokenizer = jieba.Tokenizer()
    tokenizer.FREQ, tokenizer.total, tokenizer.initialized = dict(freq), total, True
    for word in words:
        tokenizer.add_word(word)
    return tokenizer


def test_forty_dictionaries_and_a_thousand_sentences_cut_like_their_own_tokenizer(sharing: Path) -> None:
    """第五任 12-14 要的那一条：40 套编的词典，每套 25 句，一共 1,000 句；共用底词典的跟老路（真从缓存读、各建各的）一字不差，
    带不带 HMM 都比。"""
    rng = random.Random(2031)

    def word() -> str:
        return "".join(rng.choice(POOL) for _ in range(rng.randint(2, 5)))

    def question() -> str:
        return "".join(rng.choice(QUESTION_POOL) for _ in range(rng.randint(4, 30)))

    compared = 0
    for case in range(40):
        words = list(dict.fromkeys(word() for _ in range(rng.randint(0, 60))))
        shared = segment._tokenizer(tuple(words), sharing, f"case-{case}")
        mine = loaded_fresh(words, sharing)
        for _ in range(25):
            text = question()
            assert shared.lcut(text) == mine.lcut(text), (case, text)
            assert shared.lcut(text, HMM=False) == mine.lcut(text, HMM=False), (case, text)
            compared += 1
    assert compared == 1000


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])  # 共用的底词典整条测试只建一回，故意不随例子重来
@given(words=WORDS, questions=QUESTIONS)
def test_a_shared_base_cuts_exactly_like_an_own_copy(sharing: Path, words: list[str], questions: list[str]) -> None:
    dictionary = list(dict.fromkeys(words))
    shared = segment._tokenizer(tuple(dictionary), sharing, "desk")
    freq, total = segment._bases[str(sharing)]
    size = len(freq)
    mine = own_copy(dictionary, freq, total)
    for question in questions:
        assert shared.lcut(question) == mine.lcut(question)
        assert shared.lcut(question, HMM=False) == mine.lcut(question, HMM=False)
    assert len(freq) == size  # 底词典一个都没多：加的词都在自己那层


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(theirs=WORDS, changes=st.lists(WORDS, min_size=1, max_size=4), questions=QUESTIONS)
def test_what_one_identity_adds_never_changes_how_another_cuts(sharing: Path, theirs: list[str], changes: list[list[str]],
                                                               questions: list[str]) -> None:
    """第五任 12-14 要的另一条：A 身份自己的词怎么改（加、换、清空），B 身份切出来的都一样；B 的分词器丢了重建也一样。"""
    words_b = list(dict.fromkeys(theirs))
    before = [query_words(q, words_b, cache_dir=sharing, slot="B") for q in questions]
    raw = [segment._slots["B"][1].lcut(q) for q in questions]
    freq, _ = segment._bases[str(sharing)]
    size = len(freq)
    for words_a in [*changes, []]:
        query_words("乔一川签了吗", words_a, cache_dir=sharing, slot="A")  # A 的词典换了一回
        assert [query_words(q, words_b, cache_dir=sharing, slot="B") for q in questions] == before
    with segment._lock:
        segment._slots.pop("B", None)
    assert [query_words(q, words_b, cache_dir=sharing, slot="B") for q in questions] == before
    assert [segment._slots["B"][1].lcut(q) for q in questions] == raw
    assert len(freq) == size


def test_query_words_are_the_same_with_and_without_sharing(cache: Path) -> None:
    """不共用的时候（老路）真从缓存读一份、各建各的，跟共用的切出来一样；共用的几个身份用的是同一份底词典，自己的词只在自己那层。"""
    cases = {"desk": ["乔一川", "柏庭舟"], "books": ["韩东林", "沅总"], "trial": []}
    questions = ["乔一川和柏庭舟签了吗", "沅总跟的越南订单到港了吗", "韩东林的报价单发了没有", "下周谁去见客户？", "5万场地费什么时候付"]
    plain = {slot: [query_words(q, words, cache_dir=cache, slot=slot) for q in questions] for slot, words in cases.items()}
    assert all(isinstance(held[1].FREQ, dict) for held in segment._slots.values())  # 老路：一个一份
    segment.share_base(True)
    try:
        shared = {slot: [query_words(q, words, cache_dir=cache, slot=slot) for q in questions] for slot, words in cases.items()}
        tokenizers = [held[1] for held in segment._slots.values()]
        assert all(isinstance(t.FREQ, ChainMap) for t in tokenizers)
        assert len({id(t.FREQ.maps[1]) for t in tokenizers}) == 1  # 三个身份共用同一份底词典
        assert "柏庭舟" in tokenizers[0].FREQ and "柏庭舟" not in tokenizers[1].FREQ  # 自己的词只在自己那层
    finally:
        segment.share_base(False)
    assert shared == plain


def test_how_many_are_kept_and_what_switching_clears(cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(segment, "SHARED_SLOTS", 3)
    segment.share_base(True)
    try:
        for n in range(5):
            query_words("乔一川签了吗", ["乔一川", f"编的{n}"], cache_dir=cache, slot=f"bot-{n}")
        assert list(segment._slots) == ["bot-2", "bot-3", "bot-4"]  # 留 SHARED_SLOTS 个，最久没用的先丢
        assert list(segment._bases) == [str(cache)]  # 底词典只建了一回
    finally:
        segment.share_base(False)
    assert not segment._slots and not segment._bases  # 关掉：分词器、底词典都放掉
