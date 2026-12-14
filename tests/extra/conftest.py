"""额外那一份的测试（D314 ③，H3.23 减肥）：回归、演练、演示、校准工具包……的测试搬到这里，跟着 extra/src/javmem 那一半走。

全量测试要两半都装：没接上额外那一半就停下，不悄悄少测一块（共用的 .venv 装一次
`pip install --no-deps --no-build-isolation -e extra`，或者 PYTHONPATH 带上 extra/src）。帮手、编的数据照旧在上一层 tests/ 里。
"""

import javmem
import pytest

if javmem.EXTRA is None:
    pytest.exit("tests/extra 要两半都装：额外那一份没接上（pip install --no-deps --no-build-isolation -e extra，"
                "或者 PYTHONPATH 带上 extra/src），停下，免得少测一块还以为全过", returncode=4)


@pytest.fixture(autouse=True)
def _put_the_query_embedder_back():
    """回归的检索那一段（javmem.regress.evidence._use_queries）为了只用存好的问话向量，把 javmem.graph.search.query_embedder
    换成自己的、不换回来：命令行一个进程跑完就散，没事；测试都在一个进程里跑，换回去，再关掉这期间留着的检索器（它们拿着换过的
    那个），免得排在后面的主图检索测试拿到它（块 1 把这些测试挪进 tests/extra 以后，它们排到了前面）。"""
    import javmem.graph.search as search

    original = search.query_embedder
    yield
    search.query_embedder = original
    search.close_searchers()
