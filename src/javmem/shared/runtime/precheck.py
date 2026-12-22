"""本地读写路径共用的预检查开关，模型参数仅在处理记忆时校验。"""

from __future__ import annotations

import os
from collections.abc import Mapping

ENV_PRECHECK = "JAVMEM_PRECHECK"


ON, OFF = "on", "off"


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """JAVMEM_PRECHECK 是不是 on。只看开关（进图的口子、账本视图用）；别的设置在 PrecheckSettings.from_env 核。"""
    env = os.environ if env is None else env
    return env.get(ENV_PRECHECK, "").strip().lower() == ON


def view_condition(alias: str) -> str:
    """J5.5 账本视图挑事实、关系时加的条件（开了进图前检查才加）：待确认的照接口文档 4.3 返回（标着还没定）；别的要谁认过，
    和进图的口子一样，主图连不上时答的和主图一样。"""
    return f"({alias}.status = 'pending' OR {alias}.judged_by IS NOT NULL)"
