"""隐式不变量（H3.23 第 4 件）的两档。

平时（CI、本机随手跑）走小范围，几块加起来一分钟以内；合代码以前想走大的，手动跑深的那一档：

    JAVMEM_INVARIANTS=full python -m pytest tests/invariants

这个环境变量在收测试的时候读：tests/conftest.py 的 clean_env 每条测试开头清掉 JAVMEM_*，那时这里已经读过了。
做法、每块走多大，见设计文档那边的《隐式不变量-做法》。
"""

from __future__ import annotations

import os

FULL = os.environ.get("JAVMEM_INVARIANTS", "").strip().lower() == "full"


def pick(small: object, full: object) -> object:
    """平时那一档用 small，深的那一档用 full。"""
    return full if FULL else small
