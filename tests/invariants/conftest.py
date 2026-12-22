"""隐式不变量几块共用的：
- query_world 那个小世界拿真代码写出来的一本账本（事实、关系、别名、冻结、待确认、邮件都有），整个测试过程只搭一次（搭一次一秒多），
  谁要谁拷一份；
- 分词的底词典共用一份。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from javmem.domain.language import segment


@pytest.fixture(scope="module", autouse=True)
def one_dictionary() -> Iterator[None]:
    """查询的分词共用一份底词典（常驻查询程序就是这么开的，切出来一字不差，tests/test_zh_shared_base.py 钉着）：不然换一个身份、
    换一次词典就各建一份，各要大半秒，这里几块要查几百回。一个文件跑完就关掉，别的目录的测试照旧各建各的。"""
    segment.share_base(True)
    yield
    segment.share_base(False)


@pytest.fixture(scope="session")
def query_world_ledger(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """搭好的账本（prod 那一本）拷出来的一份，只读着用；要改的自己再拷。"""
    import os

    import query_world

    root = tmp_path_factory.mktemp("query-world")
    patch = pytest.MonkeyPatch()  # 比每条测试的 clean_env 先跑：机器上的 JAVMEM_* 这里也先清掉
    try:
        for name in list(os.environ):
            if name.startswith("JAVMEM_"):
                patch.delenv(name)
        patch.setenv("JAVMEM_TIMEZONE", "+08:00")
        world = query_world.build_world(root)
        path = root / "latest.db"
        conn = sqlite3.connect(world.settings.library("prod").db_path)
        conn.execute("VACUUM INTO ?", (str(path),))
        conn.close()
    finally:
        patch.undo()
    return path
