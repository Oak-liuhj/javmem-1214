"""抽取、核对与写账共用的批次选择和模型选项。"""

from __future__ import annotations

import argparse
from dataclasses import replace

from javmem.application.extraction import precheck, reljudge
from javmem.application.extraction.batch import Batch, load_queued, queued_packets
from javmem.infrastructure.models.llm import FakeModel, LLMSettings, ModelName
from javmem.shared.runtime.config import ConfigError, Settings


def one_packet(settings: Settings, library: str, batch: Batch, *, verb: str = "抽") -> tuple[Batch, list[str]]:
    """提示词带现有关系时一次只处理一个包：这一批里导出最早的那个（包头的 covers_to，一样的按包号，和预处理 B 的先后一样）。
    选定以后照“只点名这一个包”重新取一遍（上文、邮件往来串里以前的信都只照这个包算），切出来的窗口和 javmem write --packet
    这个包时一样，键才对得上。返回只剩它的一批，和要打出来的话：还有几个排着；点了名、导出更早的还没写账的，提醒一句。"""
    if not batch.packets:
        return batch, []
    queued = queued_packets(settings, library)
    state = {packet_id: extraction for packet_id, _, extraction in queued}

    def order(packet: object) -> tuple[float, str]:
        return (packet.header.covers_to.timestamp(), packet.packet_id)  # type: ignore[attr-defined]

    # 写账标成 failed 的（有重调也没用的窗口，排队修）先跳过：不然它排在最前面，一次一个包就一直挑它；只剩它们的时候才挑
    waiting = [packet for packet in batch.packets if state.get(packet.packet_id) != "failed"]
    first = min(waiting or batch.packets, key=order)
    when = order(first)
    passed = [
        packet.packet_id for packet in batch.packets if state.get(packet.packet_id) == "failed" and order(packet) < when
    ]
    left = [packet_id for packet_id, _, extraction in queued if packet_id != first.packet_id and extraction != "failed"]
    earlier = [
        packet_id
        for packet_id, epoch, extraction in queued
        if packet_id != first.packet_id and extraction != "failed" and (epoch, packet_id) < when
    ]
    if verb == "抽":
        lines = [
            f"这次只抽 {first.packet_id}（一次一个包，这一批里导出最早的那个）；"
            + (
                f"还有 {len(left)} 个包排着：先 javmem write --packet {first.packet_id} 写完这个包，再接着抽"
                if left
                else "没有别的包排着"
            )
        ]
    else:
        lines = [f"这次只{verb} {first.packet_id}（提示词带现有关系：一次一个包，这一批里导出最早的那个）"]
    if passed:
        lines.append(
            f"导出更早的 {len(passed)} 个包标成了 failed（有重调也没用的窗口），先跳过；修好以后 javmem extract --retry-failed --packet 包号"
        )
    if earlier and verb == "抽":
        lines.append(f"注意：导出更早的 {len(earlier)} 个包还没写账，这个包看不到它们写进账本的关系")
    alone = load_queued(settings, library, packet_ids=[first.packet_id])
    problems = [*batch.problems, *(one for one in alone.problems if one not in batch.problems)]
    return replace(alone, problems=problems), lines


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
