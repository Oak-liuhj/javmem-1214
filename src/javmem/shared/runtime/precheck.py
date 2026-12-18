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
