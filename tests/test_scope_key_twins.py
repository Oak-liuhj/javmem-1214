"""撤回以后核“抽之前放进去的现有关系”（withdraw.stale_keys）拿账本算可见范围，跟 prer 放的时候记下的范围比：两边的
_scope_key 是两份（prer 在额外那一份里，withdraw 不 import 它），要一模一样，不然核出来对不上、该删的窗口不删
（审阅减肥块 2 低 2）。随便造的分区、敏感标记（空的、重复的、乱序的、敏感标记是 null 的）两份结果都一样。"""

from __future__ import annotations

import json

from hypothesis import example, given
from hypothesis import strategies as st

from javmem.application.extraction import prer
from javmem.application.governance import withdraw

TAGS = st.lists(st.sampled_from(["business", "family", "health", "money", "客户甲", "仓库乙"]), max_size=6)


@given(partitions=TAGS, sensitive=st.one_of(st.none(), TAGS))
@example(partitions=[], sensitive=None)
@example(partitions=[], sensitive=[])
@example(partitions=["family", "business", "family"], sensitive=["money", "health", "money"])
def test_the_two_scope_keys_agree(partitions: list[str], sensitive: list[str] | None) -> None:
    columns = (json.dumps(partitions, ensure_ascii=False), None if sensitive is None else json.dumps(sensitive, ensure_ascii=False))
    assert withdraw._scope_key(*columns) == prer._scope_key(*columns)


def test_the_two_scope_keys_are_written_the_same() -> None:
    """不光算出来一样：两份的写法也一样（改了一份忘了另一份，这里先红）。"""
    import inspect

    mine, theirs = inspect.getsource(withdraw._scope_key), inspect.getsource(prer._scope_key)
    assert mine.replace("_ScopeKey", "ScopeKey") == theirs
