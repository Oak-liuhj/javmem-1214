"""软变化判定问 Claude 的设置（javmem.infrastructure.models.soft_settings，D314 ③）：默认值、代理只认本机、写错了报配置错误、不带密钥。
从 tests/extra/test_soft_claude.py 原样挪回主包这边（减肥块 3）；KEY、settings 那边也借。样例都是编的。"""

from __future__ import annotations

import pytest

from javmem.infrastructure.models.soft_settings import DEFAULT_MODEL, SoftSettings
from javmem.shared.runtime.config import ConfigError

KEY = "sk-test-not-a-real-key-0000"


def settings(**env: str) -> SoftSettings:
    return SoftSettings.from_env({"JAVMEM_SOFT_API_KEY": KEY, **env})


def test_defaults_and_description_without_the_key() -> None:
    soft = SoftSettings.from_env({})
    assert (soft.model, soft.effort, soft.base_url, soft.proxy) == (DEFAULT_MODEL, "high", "https://api.anthropic.com", None)
    assert DEFAULT_MODEL == "claude-sonnet-5-5" and soft.cache_name == "claude-sonnet-5-5@high"  # D166：默认 Sonnet 5.5
    with pytest.raises(ConfigError):
        soft.require_key()
    described = settings().describe()
    assert described["api_key_set"] is True and KEY not in str(described) and KEY not in repr(settings())


def test_proxy_falls_back_to_the_extraction_proxy_and_must_be_local() -> None:
    assert SoftSettings.from_env({"JAVMEM_LLM_PROXY_URL": "http://127.0.0.1:7890"}).proxy == ("127.0.0.1", 7890)
    assert SoftSettings.from_env({"JAVMEM_SOFT_PROXY_URL": "http://127.0.0.1:1080",
                                  "JAVMEM_LLM_PROXY_URL": "http://127.0.0.1:7890"}).proxy == ("127.0.0.1", 1080)
    with pytest.raises(ConfigError):
        SoftSettings.from_env({"JAVMEM_SOFT_PROXY_URL": "http://10.0.0.5:3128"})


@pytest.mark.parametrize(
    "env",
    [
        {"JAVMEM_SOFT_API_KEY": "sk test with spaces"},
        {"JAVMEM_SOFT_BASE_URL": "http://api.example.com"},
        {"JAVMEM_SOFT_BASE_URL": "https://user:pw@api.example.com"},
        {"JAVMEM_SOFT_EFFORT": "turbo"},
        {"JAVMEM_SOFT_MODEL": "claude opus"},
        {"JAVMEM_SOFT_MAX_OUTPUT_TOKENS": "12"},
        {"JAVMEM_SOFT_TIMEOUT_SECONDS": "soon"},
    ],
)
def test_bad_settings_are_config_errors_without_the_key(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError) as error:
        SoftSettings.from_env(env)
    assert "sk test" not in str(error.value)
