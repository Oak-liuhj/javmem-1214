"""软变化判定问 Claude 的设置（J4.5，D314 ③ H3.23 减肥：从 javmem.soft.claude 原样劈出来）：JAVMEM_SOFT_* 怎么读、默认的
模型和官方地址（SoftSettings）。写账照存下的结论执行时按它算模型名，versions 列它，巡检认官方地址，都只用这一份。

请求、用量、错误换算、客户端、假模型在额外那一份的 javmem.soft.claude（它从这里转手这些名字，离线代码、测试照旧从
javmem.soft.claude import）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from javmem.config import ConfigError
from javmem.llm import ENV_PROXY_URL as ENV_LLM_PROXY_URL
from javmem.llm import _check_proxy, _is_loopback


ENV_API_KEY = "JAVMEM_SOFT_API_KEY"


ENV_MODEL = "JAVMEM_SOFT_MODEL"


ENV_EFFORT = "JAVMEM_SOFT_EFFORT"


ENV_BASE_URL = "JAVMEM_SOFT_BASE_URL"


ENV_PROXY_URL = "JAVMEM_SOFT_PROXY_URL"


ENV_TIMEOUT = "JAVMEM_SOFT_TIMEOUT_SECONDS"


ENV_MAX_OUTPUT_TOKENS = "JAVMEM_SOFT_MAX_OUTPUT_TOKENS"


DEFAULT_MODEL = "claude-sonnet-5-5"  # D166（主人 11-17 定的）：以前是 claude-opus-5-5


DEFAULT_EFFORT = "high"


DEFAULT_BASE_URL = "https://api.anthropic.com"


DEFAULT_TIMEOUT = 300.0


DEFAULT_MAX_OUTPUT_TOKENS = 16000


EFFORTS = ("low", "medium", "high", "xhigh", "max")


def proxy_url(proxy: tuple[str, int] | None) -> str | None:
    """代理的地址；IPv6 的主机加方括号（http://[::1]:7890）。"""
    if proxy is None:
        return None
    host, port = proxy
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    text = env.get(name, "").strip()
    if not text:
        return default
    try:
        value = float(text)
    except ValueError:
        raise ConfigError(f"{name} 要写成秒数") from None
    if not 1 <= value <= 3600:
        raise ConfigError(f"{name} 要在 1 到 3600 秒之间")
    return value


@dataclass(frozen=True)
class SoftSettings:
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    api_key: str = field(default="", repr=False)
    effort: str = DEFAULT_EFFORT
    proxy: tuple[str, int] | None = None
    timeout: float = DEFAULT_TIMEOUT
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SoftSettings:
        """写错了报 ConfigError，消息里不带密钥。密钥没配不报错：dry run、假模型用不着，真调之前再查（require_key）。"""
        env = os.environ if env is None else env
        base_url = env.get(ENV_BASE_URL, "").strip() or DEFAULT_BASE_URL
        try:
            parts = urlsplit(base_url)
            hostname, _ = parts.hostname, parts.port
        except ValueError:
            raise ConfigError(f"{ENV_BASE_URL} 要写成 https://… 的地址") from None
        if parts.scheme not in ("https", "http") or not hostname:
            raise ConfigError(f"{ENV_BASE_URL} 要写成 https://… 的地址")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ConfigError(f"{ENV_BASE_URL} 里不能带用户名、密码、? 后面的参数和 #")
        if parts.scheme == "http" and not _is_loopback(hostname):
            raise ConfigError(f"{ENV_BASE_URL} 不是本机的要用 https")
        api_key = env.get(ENV_API_KEY, "").strip()
        if api_key and not re.fullmatch(r"[\x21-\x7e]+", api_key):
            raise ConfigError(f"{ENV_API_KEY} 只能是一串可见的英文字母、数字和符号，中间不能有空格和换行")
        model = env.get(ENV_MODEL, "").strip() or DEFAULT_MODEL
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", model):
            raise ConfigError(f"{ENV_MODEL} 写法不对")
        effort = env.get(ENV_EFFORT, "").strip().lower() or DEFAULT_EFFORT
        if effort not in EFFORTS:
            raise ConfigError(f"{ENV_EFFORT} 只能是 {'、'.join(EFFORTS)}")
        proxy_text = env.get(ENV_PROXY_URL, "").strip() or env.get(ENV_LLM_PROXY_URL, "").strip()
        try:
            proxy = _check_proxy(proxy_text)
        except ConfigError:
            raise ConfigError(f"{ENV_PROXY_URL}（没配时用 {ENV_LLM_PROXY_URL}）只能是本机的 http 代理，比如 http://127.0.0.1:7890") from None
        tokens_text = env.get(ENV_MAX_OUTPUT_TOKENS, "").strip()
        try:
            tokens = int(tokens_text) if tokens_text else DEFAULT_MAX_OUTPUT_TOKENS
        except ValueError:
            raise ConfigError(f"{ENV_MAX_OUTPUT_TOKENS} 要写成整数") from None
        if not 1024 <= tokens <= 128000:
            raise ConfigError(f"{ENV_MAX_OUTPUT_TOKENS} 要在 1024 到 128000 之间")
        return cls(base_url.rstrip("/"), model, api_key, effort, proxy, _float(env, ENV_TIMEOUT, DEFAULT_TIMEOUT), tokens)

    def require_key(self) -> None:
        if not self.api_key:
            raise ConfigError(f"没配 {ENV_API_KEY}：真调 Claude 要密钥（配进用户级环境变量），测试用 --fake")

    @property
    def cache_name(self) -> str:
        """结论的键里用的“模型”：模型名加 effort，effort 也会改变回复。"""
        return f"{self.model}@{self.effort}"

    def describe(self) -> dict[str, object]:
        """不是密钥的设置，可以打印、写进报告。"""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "effort": self.effort,
            "proxy": proxy_url(self.proxy),
            "timeout": self.timeout,
            "max_output_tokens": self.max_output_tokens,
            "fallbacks": "default",
            "api_key_set": bool(self.api_key),
        }
