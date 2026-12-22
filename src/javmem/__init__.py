"""javmem：独立的记忆模块。记忆包进，查询接口出，不依赖任何 Bot 框架。"""

__version__ = "0.13.1"

import os


def code_paths() -> list[str]:
    """子进程只加载当前安装目录中的代码，防止混用其他检出。"""
    return [os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]


def extra_missing(error: BaseException, *names: str) -> bool:
    """只识别目标组件缺失，不吞掉组件内部的依赖异常。"""
    return isinstance(error, ModuleNotFoundError) and error.name in names
