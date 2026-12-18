"""规36（属性测试）：空跑、只看的命令不写文件、不升账本。

随机几包话收、抽、写账以后，把数据目录底下每个文件（名字和字节）记下来，随机跑几条只看的命令（问五个工具、查原文、看待确认、看合并
提议、看留痕、看窗口、看版本、空跑抽取、只出数的核对），再看一遍：一个字节都没变，也没多出文件。只读打开 WAL 的库，最后一个连接关了
也删不掉旁边的 -wal、-shm（SQLite 本来就这样，正写着的时候只能这样读），这两样不算；体检 bug `0e4f519` 说的是拷出来的目录，打分那里
另有规矩。另一条：账本换成老一版的（迁移只走到倒数第二个），只看的命令跑完，账本还是那一版、字节不变（不升版：老代码还要接着用它的
时候，升了就打不开了）。

钉的老毛病：体检报告第六节“只看的命令不改账本：五条命令会升版”（`patrol.py:614`、`share.py:1143` 等，那时还没修），bug 清单规36
那 7 条；属性测试找到的毛病 7（看待确认、看合并提议会升版），D342 修的。管的代码：cli.py 各条命令开账本的那几处（只读的走
connect_readonly，列待确认、列合并提议走 _ledger_to_look）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, ledger_version, old_ledger, talk, tier

LOOKS = {
    "memory_search": ["query", "memory_search", '{"query": "青柚那批瓷砖"}'],
    "entity_card": ["query", "entity_card", '{"entity": "X1 票据"}'],
    "timeline": ["query", "timeline", '{"entity": "X1 票据", "time_from": "2031-03-01T00:00:00+08:00"}'],
    "relation_at": ["query", "relation_at", '{"entity": "X1 票据", "relation": "托管于", "at": "2031-03-05"}'],
    "raw_search": ["query", "raw_search", '{"query": "到港"}'],
    "raw-search": ["raw-search", "到港"],
    "review": ["review", "--library", "prod"],
    "review --json": ["review", "--library", "prod", "--json"],
    "entities": ["entities", "--library", "prod", "--proposals", "--json"],
    "audit": ["audit", "--library", "prod", "--summary"],
    "windows": ["windows", "--library", "prod"],
    "versions": ["versions", "--no-probe"],
    "extract --dry-run": ["extract", "--library", "prod", "--dry-run", "--fake"],
    "verify": ["verify", "--library", "prod", "--fake"],
}


def files(here: Desk) -> dict[str, bytes]:
    """数据目录底下每个文件的字节（SQLite 的 -wal、-shm 不算，见文件头）。"""
    return {path.relative_to(here.data).as_posix(): path.read_bytes() for path in sorted(here.data.rglob("*"))
            if path.is_file() and not path.name.endswith(("-wal", "-shm"))}


def look(here: Desk, name: str) -> int:
    """跑一条只看的命令（问查询工具、查原文的用主人身份），回退出码。"""
    here.setenv("JAVMEM_CALLER", "owner-console")
    return here.run(*LOOKS[name])


@tier(ci=10)
@given(chosen=talk(), names=st.lists(st.sampled_from(sorted(LOOKS)), min_size=1, max_size=6))
def test_looking_changes_no_byte_in_the_data_folder(template: Path, chosen: list[Packet], names: list[str]) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        before = files(here)
        codes = {name: look(here, name) for name in names}
        event(f"跑了 {len(names)} 条只看的")
        after = files(here)
        changed = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
        assert not changed, f"只看的命令（{codes}）改了这些文件：{changed}\n{here.transcript()}"


@pytest.mark.parametrize("name", sorted(LOOKS))
def test_looking_does_not_upgrade_an_older_ledger(template: Path, name: str) -> None:
    with desk(template) as here:
        version, before = older(here)
        code = look(here, name)
        assert ledger_version(here.ledger_path) == version, f"{name}（退出码 {code}）把老账本从第 {version} 版升了\n{here.transcript()}"
        assert here.ledger_path.read_bytes() == before, f"{name}（退出码 {code}）改了老账本的字节"


def older(here: Desk) -> tuple[int, bytes]:
    """把账本换成老一版的（迁移只走到倒数第二个），回 (第几版, 文件的字节)。"""
    ledger = here.ledger_path
    for extra in (ledger.with_name(ledger.name + suffix) for suffix in ("-wal", "-shm")):
        extra.unlink(missing_ok=True)
    ledger.unlink()
    version = old_ledger(ledger, keep=-1)
    return version, ledger.read_bytes()


LISTS = {"review": ["review"], "review --json": ["review", "--json"], "entities": ["entities"],
         "entities --proposals": ["entities", "--proposals"], "entities --proposals --json": ["entities", "--proposals", "--json"]}


@pytest.mark.parametrize("name", sorted(LISTS))
def test_the_lists_say_why_they_stop(template: Path, name: str) -> None:
    """列待确认、列合并提议（毛病 7）：账本老的、新的、没有的，都说清楚、退出码 2，不升、不改、不建。"""
    with desk(template) as here:
        command, *rest = LISTS[name]
        ledger = here.ledger_path
        older(here)
        assert here.run(command, "--library", "prod", *rest) == 2
        assert "账本不是最新的版本：先跑一次 javmem init" in here.outputs[-1]
        conn = sqlite3.connect(ledger)
        conn.execute("PRAGMA user_version = 9999")  # 账本比代码新（换回老代码、账本没换回来）
        conn.close()
        before = files(here)
        assert here.run(command, "--library", "prod", *rest) == 2
        assert "账本的版本比代码新，先升级代码" in here.outputs[-1] and files(here) == before
        for left in ledger.parent.glob("prod.db*"):
            left.unlink()
        before = files(here)
        assert here.run(command, "--library", "prod", *rest) == 2
        assert "prod 库还没有账本" in here.outputs[-1] and files(here) == before and not ledger.exists()


def test_deciding_still_upgrades(template: Path) -> None:
    """真要写的照旧：`review --decide` 先把老账本升到最新，再找那一条（这里没有）。"""
    with desk(template) as here:
        version, _ = older(here)
        assert here.run("review", "--library", "prod", "--decide", "1", "--keep", "new") == 1
        assert ledger_version(here.ledger_path) == version + 1
