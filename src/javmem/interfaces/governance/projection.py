"""管理命令提交后同步主图，撤回时额外提示残留的投影。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from javmem.application.graph import hook as graph_hook
from javmem.application.graph.sync import SyncReport
from javmem.infrastructure.storage.ledger import (
    LedgerError,
    connect_readonly,
    latest_version,
    schema_version,
)
from javmem.interfaces.commands.console import say
from javmem.shared.runtime.config import ConfigError, Settings


def graph_after_admin(settings: Settings, library: str, *, vectors: Path | None = None) -> SyncReport:
    """管理命令改完账本接着同步主图（J5.6，javmem.application.graph.hook.after_admin）：什么都不抛，结果在 SyncReport 里。"""
    return graph_hook.after_admin(settings, library, vectors_dir=vectors)


def say_graph(args: argparse.Namespace, report: SyncReport, *, withdrawn: bool = False) -> None:
    """主图那一行：这本账没接上图、没有要同步的不打；--json 的打到 stderr（标准输出只放 JSON）。withdrawn（撤回、
    彻底删除）：没同步成的再说一句撤回的内容可能还在主图里、怎么补。"""
    if report.status in ("idle", "not_set_up"):
        return
    lines = [report.text()]
    if withdrawn and report.status not in graph_hook.FINE:
        first = _GRAPH_FIX.get(report.status, "弄好以后")
        lines.append(
            "主图还没清：撤回、彻底删除的内容可能还在主图里（查询接口只拿图里的编号回账本取内容，答不出去），"
            f"{first}跑 javmem graph sync --library {args.library}"
        )
    for line in lines:
        say(args, line)


# 主图没同步成时，先做什么再补（J5.6）
_GRAPH_FIX = {
    "unavailable": "起图以后",
    "busy": "等正在跑的那个同步完了再",
    "disabled": "",  # javmem graph sync 不看 JAVMEM_GRAPH_SYNC，关着也能跑
    "no_password": "设好密码以后",
    "auth": "密码对上以后",
    "config": "设置改好以后",
    "refused": "先看连的是不是这本账的图（标记对不上），对了以后",
    "untracked": "",
    "unclean": "",
}


def ledger_to_look(settings: Settings, library: str) -> sqlite3.Connection:
    """只看的命令（列待确认、列合并提议）读的账本：只读打开，一个字节不写，没有账本也不建。版本对不上的不往下看，和 audit、
    windows 一样报出来（D342）：以前拿写的那种打开法看一眼，老账本当场就升了，老代码从此打不开。"""
    path = settings.library(library).db_path
    if not path.is_file():
        raise ConfigError(f"{library} 库还没有账本")
    conn = connect_readonly(path)
    try:
        version = schema_version(conn)
        if version > latest_version():
            raise LedgerError("账本的版本比代码新，先升级代码")
        if version < latest_version():
            raise LedgerError(
                "账本不是最新的版本：先跑一次 javmem init（或者收件）把账本升上去（升了以后老代码就打不开了；这条只看，不替你升）"
            )
    except BaseException:
        conn.close()
        raise
    return conn
