"""测试的公共部分。样例都是编的，数据都放临时目录，不碰任何真实目录。"""

from __future__ import annotations

import os
from pathlib import Path

import ci_parts
import pytest
from helpers import ACCESS_YAML, SOURCES_YAML, World
from hypothesis import settings

from javmem.shared.runtime.config import Settings

# 随机造输入的测试（hypothesis，D314）：平时、CI 每条一百个，每次造的一样（红了谁跑都红），不限时，不在仓库里留找到过的反例；
# 合代码以前想多试的，python -m pytest --hypothesis-profile=deep：每条两万个，每次不一样；medium 每条两千个，tests/property 里
# 造账本的那些一条几分钟（属性测试平时每条只跑十几二十个，见 tests/property/props_world.py 的 tier）
settings.register_profile("javmem", max_examples=100, deadline=None, database=None, derandomize=True)
settings.register_profile("medium", max_examples=2_000, deadline=None, database=None)
settings.register_profile("deep", max_examples=20_000, deadline=None, database=None)
settings.load_profile("javmem")


def pytest_configure(config: pytest.Config) -> None:
    """GitHub 上分份跑（JAVMEM_TEST_PART，见 tests/ci_parts.py）：写错了、秒数那份读不了的，开头就停（退出码 4）。"""
    try:
        ci_parts.check()
    except ValueError as error:
        raise pytest.UsageError(str(error)) from None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """只留按文件分到这一份的测试；没设 JAVMEM_TEST_PART 的照旧全跑。tests/ 和 ops/tests/ 一起收的时候，这里看得到两边的。"""
    ci_parts.apply(config, items)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """每个测试都从干净的环境开始，机器上的 JAVMEM_* 影响不到测试，测试也碰不到真实的库。"""
    for name in list(os.environ):
        if name.startswith("JAVMEM_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("JAVMEM_TIMEZONE", "+08:00")


@pytest.fixture
def chat_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """聊天里一句话就算回答待确认（D83）：这个开关默认关着，测认答案的打开它。"""
    monkeypatch.setenv("JAVMEM_CHAT_ANSWERS", "on")


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(path))
    return path


@pytest.fixture
def world(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """数据目录加文档里的来源登记表和身份配置。"""
    sources = tmp_path / "sources.yaml"
    sources.write_text(SOURCES_YAML, encoding="utf-8")
    access = tmp_path / "access.yaml"
    access.write_text(ACCESS_YAML, encoding="utf-8")
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(sources))
    monkeypatch.setenv("JAVMEM_ACCESS_FILE", str(access))
    return World(data_dir.resolve(), Settings.from_env())


@pytest.fixture(autouse=True)
def _put_the_query_embedder_back():
    """回归的检索那一段（javmem.evaluation.regress.evidence._use_queries）为了只用存好的问话向量，把 javmem.application.graph.search.query_embedder
    换成自己的、不换回来：命令行一个进程跑完就散，没事；测试都在一个进程里跑，换回去，再关掉这期间留着的检索器（它们拿着换过的
    那个），免得排在后面的主图检索测试拿到它（块 1 把这些测试挪进 tests/extra 以后，它们排到了前面）。"""
    import javmem.application.graph.search as search

    original = search.query_embedder
    yield
    search.query_embedder = original
    search.close_searchers()
