"""抽取、核对与写账共用的批次选择和模型选项。"""

from __future__ import annotations

import argparse

from javmem.application.extraction import precheck, reljudge
from javmem.application.extraction.batch import one_packet as one_packet
from javmem.infrastructure.models.llm import FakeModel, LLMSettings, ModelName
from javmem.shared.runtime.config import ConfigError


def results_model(args: argparse.Namespace) -> FakeModel | ModelName:
    """读结果库时算键用的模型名：要和抽的时候一样。--fake 是假模型抽的那些。不要密钥。"""
    return FakeModel() if args.fake else ModelName(LLMSettings.from_env())


def build_recheck_name(args: argparse.Namespace) -> str | None:
    """加了 --recheck：算复核键用的模型名（名字@档位/输出方式），要和 extract --recheck 时一样。不要密钥。"""
    if not args.recheck:
        return None
    return FakeModel().cache_name if args.fake else ModelName(LLMSettings.recheck_from_env()).cache_name


def build_judge_spec(args: argparse.Namespace, llm_name: str, prompt: str) -> reljudge.JudgeSpec | None:
    """配了判断 C（JAVMEM_JUDGE_MODE）：算键、定挡留用的设置，要和 extract 时一样（第二档就是抽取模型，llm_name 是它在
    结果键里的名字；--fake 用假的本机模型；prompt 是 L3 的提示词，判断 C 的版本跟着它）。不要密钥，不要本机模型的地址。
    没配是 None。"""
    judge = reljudge.JudgeSettings.from_env()
    if judge is None:
        return None
    return judge.spec(
        llm_name if judge.mode == reljudge.CASCADE else None,
        local=reljudge.FAKE_LOCAL_NAME if args.fake else None,
        version=reljudge.judge_version_for(prompt),
    )


def build_prechecks(recheck: bool) -> precheck.PrecheckSettings | None:
    """进图前检查（J5.3，JAVMEM_PRECHECK）的设置：没开是 None。写错了、开了却没配判断 C 的报配置错误；和 G7 复核（--recheck）
    不一起开（都是问事实原文支不支持，一条不判两遍）。"""
    found = precheck.PrecheckSettings.from_env()
    if found is not None and recheck:
        raise ConfigError(f"开了 {precheck.ENV_PRECHECK} 不能再加 --recheck：都是问事实原文支不支持，一条不判两遍")
    return found


def build_fact_spec(
    found: precheck.PrecheckSettings | None, args: argparse.Namespace, llm_name: str
) -> reljudge.JudgeSpec | None:
    """判事实用的设置（f1），要和 extract 时一样：第二档就是抽取模型（llm_name 是它在结果键里的名字）；--fake 用假的本机模型。"""
    if found is None:
        return None
    return found.spec(
        llm_name if found.judge.mode == reljudge.CASCADE else None,
        local=reljudge.FAKE_LOCAL_NAME if getattr(args, "fake", False) else None,
    )
