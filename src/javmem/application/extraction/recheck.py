"""L4 的模型复核（D63）：规则（G1 到 G7）过了的事实，再让模型看一遍原文支不支持。

规则只能兜底：G7 只看事实文字有多少在窗口里看得到，原文只有“80%/12.5%”、事实写成“屏障 80%”这种一个词没着落的
放过了。所以过了规则的事实，一个窗口发一次，让模型逐条判：

- `supported`：事实说的每一点，正文里都说了，或者照字面就能得出。照常往下走。
- `partial`：主干有，但有一点正文没说、或者对不上。进隔离表，原因 `G7:model_partial`。
- `unsupported`：正文没说这件事，或者说反了。进隔离表，原因 `G7:model_unsupported`。

部分支持也隔离：放过的话，“屏障 80%”这种就挡不住；隔离表留着 L3 的原样、原因和模型说的问题，原文层也都在。

**发什么：** L3 当时看到的窗口文字（`render_window` 加打码模式表，就是 L3 发出去的那段），后面接【要核的事实】：
这个窗口过了规则的事实，按 L3 的顺序编 F1、F2……，一行一条，带上确定程度和过了 G1 的证据行，有属性、值的再接
〔属性〕〔值〕（查询时它们也交给 Bot）。事实文字、属性、值的换行换成空格、〔〕换成［］，伪造不了别的行和标注；
再按打码模式表打一遍，还扫得出来的不发（`unredacted`）。private、打码没打干净的窗口 L4 本来就不核（`NOT_SENT`），
这里也再查一遍，不发、不写；没有过了规则的事实的窗口不调。

**什么时候调、什么时候用：** 调模型只在 `javmem extract --recheck`（L3 之后，同一把结果库的锁、同一个预算标签）。
`javmem write --recheck`、`javmem verify --recheck` 只按键取存下的判定（apply_rechecks），不调模型；
过了规则却还没有判定的窗口，check 换成 None、skipped 是 NO_RECHECK，L6 不写它，包留着排队。
不加 `--recheck` 的和以前一样只用规则。

**键和存法：** 结果存在 L3 的结果库里（javmem.infrastructure.storage.store 的 rechecks、recheck_windows、recheck_calls），
键是“窗口文字、事实那一段、提示词版本、模型”（recheck_key），同样的输入不再调。撤回删窗口时一起删。

**调用的规矩和 L3 一样**（extract._Run）：同时最多 2 个请求，限流退避，预算按标签算，每次调用记账
（purpose 是 l4_recheck），超时只再试一次，格式错重试一次，截断、拒答、格式错过的默认不再调
（--retry-failed-recheck 才重调；--retry-failed 只管 L3）。

**核的方式记在账本里**（checked_by）：只用规则是 L4_VERSION；加了复核是 L4_VERSION 加提示词版本加模型。
说法的 l4_version、隔离表的 rule_version 写的就是它，写过的窗口按它判要不要重写。

提示词在 prompts/ 下，带版本号；改了提示词或输出结构要换版本号，也要改 RECHECK_PROMPT_SHA256。

写账和版本检查共用此处的判定格式、提示词指纹和 checked_by。模型调用和统计由 recheck_run 负责。
"""

from __future__ import annotations

import hashlib
import json
from importlib import resources
from types import ModuleType

from javmem import extra_missing
from javmem.application.extraction.verify import L4_VERSION
from javmem.shared.runtime.config import ConfigError

RECHECK_PROMPT_VERSION = "g7-v2"
RECHECK_PROMPT_SHA256 = "bef041a51e01394723ed0dec52284379751880ba8886cadd8ba0ec83f825d9cf"

SUPPORTED = "supported"
PARTIAL = "partial"
UNSUPPORTED = "unsupported"
VERDICTS = (SUPPORTED, PARTIAL, UNSUPPORTED)

RECHECK_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdicts"],
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "verdict", "problem"],
                "properties": {
                    "id": {"type": "string"},
                    "verdict": {"type": "string", "enum": list(VERDICTS)},
                    "problem": {"type": "string"},
                },
            },
        }
    },
}


def load_recheck_prompt(version: str = RECHECK_PROMPT_VERSION) -> str:
    text = (resources.files("javmem.application.extraction") / "prompts" / f"{version}.md").read_text(encoding="utf-8")
    return text.replace("\r\n", "\n")


def recheck_fingerprint(version: str = RECHECK_PROMPT_VERSION) -> str:
    """提示词连同输出结构的指纹。"""
    text = load_recheck_prompt(version) + "\n" + json.dumps(RECHECK_SCHEMA, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def checked_by(model: str | None) -> str:
    """账本里记的核的方式：只用规则是 L4_VERSION；加了复核再写上提示词版本和模型。"""
    return L4_VERSION if model is None else f"{L4_VERSION} {RECHECK_PROMPT_VERSION} {model}"


NOTHING = "nothing"
SKIPPED = "skipped"

NOT_INSTALLED = "模型复核（--recheck）在额外那一份里，这里没装，什么都没动：去掉 --recheck，或者到装了它的环境里跑"


def recheck_half() -> ModuleType:
    """调模型的那一半（javmem.application.extraction.recheck_run）。没装（正式库）报配置错误：加了 --recheck 的命令一进来就问它，什么都不动。"""
    try:
        import javmem.application.extraction.recheck_run as run
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.application.extraction.recheck_run"):
            raise ConfigError(NOT_INSTALLED) from None
        raise
    return run


def apply_rechecks(items, store, model, patterns):
    """按已存的 L4 判定补回窗口，真实实现按需从可选运行模块加载。"""
    return recheck_half().apply_rechecks(items, store, model, patterns)


_RUN_EXPORTS = frozenset(
    {
        "FACTS_HEADING",
        "MAX_RECHECK_CHARS",
        "RECHECK_SCHEMA_NAME",
        "RecheckRequest",
        "build_request",
        "fact_line",
        "parse_verdicts",
        "plan_recheck",
        "recheck_key",
        "run_recheck",
        "summarize_recheck",
    }
)


def __getattr__(name: str) -> object:
    """兼容旧调用方：模型复核的运行实现按需加载，避免固定的循环导入。"""
    if name not in _RUN_EXPORTS:
        raise AttributeError(name)
    from javmem.application.extraction import recheck_run

    return getattr(recheck_run, name)
