"""命令行输出与进程退出码，供各业务入口共用。"""

from __future__ import annotations

import argparse
import sys

EXIT_OK = 0
EXIT_ATTENTION = 1  # 有文件出错、巡检有要看的
EXIT_CONFIG = 2  # 配置或账本有问题，什么都没动
EXIT_BUSY = 3  # 已经有一个收件在跑
EXIT_STOPPED = 4  # 模型调不通（密钥、额度、请求本身、代理），停下了
EXIT_RUNTIME = 5  # 跑到一半出错：token 账、结果库、数据目录写不进去，已经调了的都记了账


def emit(text: str = "") -> None:
    """即时写入标准输出，供终端与计划任务取用。"""
    print(text, flush=True)


def print_error(error: Exception) -> None:
    """将错误写入标准错误，避免破坏命令的 JSON 输出。"""
    print(f"错误：{error}", file=sys.stderr, flush=True)


def count_text(counts: dict[str, int]) -> str:
    """按名称排序展示分类计数。"""
    return "，".join(f"{name} {count}" for name, count in sorted(counts.items())) or "没有"


def say(args: argparse.Namespace, line: str) -> None:
    """--json 的打到 stderr（标准输出只放 JSON），不然照常打。"""
    if getattr(args, "json", False):
        print(line, file=sys.stderr)
    else:
        emit(line)
