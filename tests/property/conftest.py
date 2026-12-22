"""属性测试（H3.23 第 3 件）：一个进程只建一回空账本的模子，每个例子拷一份（props_world.desk）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from props_world import build_template


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_template(tmp_path_factory.mktemp("template"))
