"""规26（属性测试）：同步完以后图里的和照账本算出来的一条不差；断在半路的，下一回同步接着补齐；一步步同步的和整张重算的一样。

图用内存里的那一个（和不要 Neo4j 的那几条测试一样）；写账、查询都不去连真的图（JAVMEM_GRAPH_SYNC、JAVMEM_GRAPH_SEARCH 是 off，
也没配密码）。随机几包话分几批收、写账，批和批之间随机做人做的事（冻结、解除冻结、定一条待确认、撤回一个包），每一步以后同步一回
（每批几条随机），有的同步被打断（SQLite 那一句断了，像磁盘、锁出了事）。

对照：最后一回同步完，图和照账本算出来的一条不差（javmem graph check 那一套比法）；再清空重装一遍（javmem graph rebuild），图的指纹不变。

钉的老毛病：`0704ff3`（写进图的没先占位，断了认不出；被替代的那条改了、替代它的没记欠着；整张重建断在中间还报正常）、
`ba35b92`（撤回让标准名改名，图里用旧写法）。管的代码：graph/sync.py、graph/project.py、graph/dirty.py、ledger 里记欠账的触发器。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import (
    BOT,
    EXTERNAL,
    OWNER,
    Desk,
    Packet,
    desk,
    graph_attach,
    graph_digest,
    graph_gap,
    graph_sync,
    interrupted_after,
    talk,
    tier,
)
from test_rule19_decisions_kept import ACTIONS, act, batches_of


def act_here(here: Desk, action: str, pick: int, keep: str) -> str:
    """做一件人做的事（照规19 的那一套）；撤回在这里自己跑：接着图的账本撤回以后，图还没清，撤回说“有要看的”（退出码 1）。"""
    if action != "withdraw":
        return act(here, action, pick, keep)
    packets = [row[0] for row in here.rows("SELECT packet_id FROM packets WHERE state = 'current' AND withdrawn_at IS NULL ORDER BY 1")]
    if not packets:
        return ""
    packet = packets[pick % len(packets)]
    code = here.run("withdraw", "--library", "prod", "--packet", packet)
    assert code in (0, 1) and ("graph sync" in here.outputs[-1] or code == 0), here.outputs[-1]
    return f"撤回 {packet}"


steps = st.lists(st.tuples(st.sampled_from(ACTIONS), st.integers(0, 99), st.sampled_from(("frozen", "new", "both"))), max_size=4)
syncs = st.lists(st.tuples(st.integers(1, 40), st.one_of(st.none(), st.integers(1, 30))), min_size=1, max_size=8)


@tier(ci=6, cap=600)
@given(chosen=talk((OWNER, BOT, EXTERNAL)), cuts=st.integers(1, 3), actions=steps, plan=syncs)
def test_after_a_sync_the_graph_is_the_ledger_projected(template: Path, chosen: list[Packet], cuts: int, actions: list,
                                                        plan: list[tuple[int, int | None]]) -> None:
    """plan：每回同步（每批几条，断不断：第几回进度回调时断）。"""
    with desk(template) as here:
        here.setenv("JAVMEM_GRAPH_SYNC", "off")
        here.setenv("JAVMEM_GRAPH_SEARCH", "off")
        graph = graph_attach()
        done, broken, turn = [], 0, 0

        def sync_once() -> None:
            nonlocal broken, turn
            chunk, stop_at = plan[turn % len(plan)]
            turn += 1
            if stop_at is None:
                graph_sync(graph, chunk=chunk)
                return
            with interrupted_after(stop_at, every=20) as fired:
                try:
                    graph_sync(graph, chunk=chunk)
                except sqlite3.OperationalError:
                    pass
            broken += fired[0]

        for number, batch in enumerate(batches_of(chosen, cuts)):
            here.deliver(batch)
            here.write()
            sync_once()
            if number < len(actions):
                what = act_here(here, *actions[number])
                if what:
                    done.append(what)
                    here.write()
                    sync_once()
        graph_sync(graph)  # 最后一回，不断
        gap = graph_gap(graph)
        event(f"断了 {broken} 回，做了 {len(done)} 件")
        assert gap == {"only_graph": [], "only_ledger": [], "different": []}, (
            f"同步完了，图和账本对不上（做过 {done}，断过 {broken} 回）：{ {name: rows[:5] for name, rows in gap.items() if rows} }\n"
            f"{here.transcript()}")
        before = graph_digest(graph)
        graph_sync(graph, mode="rebuild")  # 清空了整张装一遍（javmem graph rebuild）
        assert graph_digest(graph) == before, "清空重装一遍，图变了：一步步同步出来的和整张装的不一样"
