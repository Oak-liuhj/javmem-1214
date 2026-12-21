"""javmem：独立的记忆模块。记忆包进，查询接口出，不依赖任何 Bot 框架。

**两半**（D314 ③，H3.23 减肥）：正式库用不上的几样和离线工具（打分、回归、演练……）放在仓库的 `extra/src/javmem/`，和这里是
同一个包的两半，模块名一样。这个 Python 环境找得到标记 `javmem_extra`（开发机、CI 装一次 `pip install -e extra`，或者
PYTHONPATH 里带上 `extra/src`），才把**和这份 src 同一个检出里**的那一半接到 `__path__` 后面；别的检出、别的版本不会混进来。
正式库只装 src、不装标记：import 那几样就是没有，命令行说“没装”。

不用 `pkgutil.extend_path`：它把 sys.path 上所有叫 javmem 的目录都并进来，而开发用的 .venv、正式库建新版本时借的 .venv 里
都有指着另一份 src 的 .pth，两份代码会并成一个包，搬走的模块悄悄从旧代码里 import 到。
"""

import os as _os
import sys as _sys

# 程序报的号只写在这一行（H3.24，D327）：主.次.补，三段都是数字。pyproject.toml 照它读（dynamic），不另写；改号不算要重装。
# 合进 main 的那一回改：只修毛病补号加 1，有新功能次号加 1、补号归 0，1.0 留给能拿出去演示的那一刻；dev 上平时是上一回合进 main
# 的号。标签 v号 指着的提交里一定是这个号，正式库的 release.py 换以前核，换好以后在开发库本机打标签（见 ops/README 第四节）
__version__ = "0.13.1"

MARKER = "javmem_extra"
EXTRA: str | None = None
"""额外那一半接上了就是它的 src 目录（`<仓库>/extra/src`），没接上是 None。"""


def _marker_found() -> bool:
    """这个环境装没装额外那一份：用已经载着的找法找标记模块（不多载一个模块，一次约 0.4 毫秒）。哪个找法自己出了错
    （别的包装进来的怪找法、路径上有坏目录），当没装：宁可少接一半，也不让 import javmem 跟着坏。"""
    try:
        for finder in _sys.meta_path:
            find = getattr(finder, "find_spec", None)
            if find is not None and find(MARKER, None) is not None:
                return True
    except Exception:  # noqa: BLE001 - 见上
        return False
    return False


def _join_extra() -> None:
    global EXTRA
    src = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    half = _os.path.join(_os.path.dirname(src), "extra", "src", "javmem")
    if _os.path.isdir(half) and _marker_found():
        __path__.append(half)
        EXTRA = _os.path.dirname(half)


def extend(path: list[str], name: str) -> None:
    """子包（`javmem.pipeline` 这一类，两半都有东西的）在额外那一半里的同名目录，接到 path 后面；没接上额外那一半就什么都
    不做。子包的 `__init__` 里写 `extend(__path__, __name__)`。两半不许有同名的模块：主包那份会把另一份盖住（测试钉着）。"""
    if EXTRA is not None:
        extra = _os.path.join(EXTRA, *name.split("."))
        if _os.path.isdir(extra) and extra not in path:
            path.append(extra)


def code_paths() -> list[str]:
    """起 javmem 子进程时放进 PYTHONPATH 的：这份 src；接上了额外那一半就连它一起，不然子进程里接不上。"""
    src = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    return [src] if EXTRA is None else [src, EXTRA]


def extra_missing(error: BaseException, *names: str) -> bool:
    """这个 import 的错是不是“额外那一份没装”：没接上，缺的又正是 names 里的模块（或它底下的）。接上了还缺，或者额外那一半
    里自己 import 的东西缺了、写错了，都不算，照样往外抛，免得把真毛病说成没装。"""
    if EXTRA is not None or not isinstance(error, ModuleNotFoundError) or not error.name:
        return False
    return any(error.name == name or error.name.startswith(name + ".") for name in names)


_join_extra()
