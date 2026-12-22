"""软变化设置的分层兼容入口，实际模型配置由基础设施模型适配器统一维护。"""

from javmem.infrastructure.models.claude import (
    DEFAULT_BASE_URL,
    DEFAULT_EFFORT,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT,
    EFFORTS,
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_EFFORT,
    ENV_MAX_OUTPUT_TOKENS,
    ENV_MODEL,
    ENV_PROXY_URL,
    ENV_TIMEOUT,
    SoftSettings,
)

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_EFFORT",
    "DEFAULT_MAX_OUTPUT_TOKENS",
    "DEFAULT_MODEL",
    "DEFAULT_TIMEOUT",
    "EFFORTS",
    "ENV_API_KEY",
    "ENV_BASE_URL",
    "ENV_EFFORT",
    "ENV_MAX_OUTPUT_TOKENS",
    "ENV_MODEL",
    "ENV_PROXY_URL",
    "ENV_TIMEOUT",
    "SoftSettings",
]
