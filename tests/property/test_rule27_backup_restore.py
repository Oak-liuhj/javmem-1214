"""规27（属性测试）：a 恢复出来的和备份那一刻一样，备份以后才撤回的不跟着回来；b 出了错不说成功，下一回备份是完整的。

随机几包话收、抽、写账，备份（backup --to 暂存）；之后随机撤回一两个包，导出最新的撤回清单；拿暂存恢复核对（restore-check，给最新的
撤回清单）。对照：恢复出来的账本，写出来的东西（事实、关系、说法、证据、实体、别名、待确认……）和现在用着的这本一样，撤回的那几个包在恢复
出来的账本里也是撤回了的。另一条：备份拷文件拷到一半出错（第几个文件拷不过去，像盘满了），这一回不说“备份好了”、退出码不是 0；再备份
一回，拿它恢复，和现在用着的一样。

钉的老毛病：A19（恢复时不给最新的撤回清单，备份以后撤回的全回来）、体检 bug 清单规27 那 21 条（盘满、拷贝失败说成功这一类）。
管的代码：backup.py（备份、恢复核对、照撤回清单再删一遍）。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, talk, tier

BOOKKEEPING = ("packets", "raw_sentences", "withdrawn_packets", "withdrawn_sentences", "withdrawn_texts", "quote_holders", "quote_roles",
               "masked_mails", "purged_copies", "purged_mails", "rules")


def derived(here: Desk) -> dict:
    return {table: rows for table, rows in here.content(skip=("review_queue.quotes", "decided_at", "withdrawn_at")).items()
            if table not in BOOKKEEPING}


def restore(here: Desk, staging: Path, name: str) -> Desk:
    latest = here.root / f"{name}-withdrawals.json"
    here.must("withdraw", "--library", "prod", "--export", str(latest))
    target = here.root / name
    here.must("restore-check", "--from", str(staging), "--to", str(target), "--withdrawals", str(latest))
    return Desk(target)


@tier(ci=8)
@given(chosen=talk(), gone=st.lists(st.integers(0, 5), min_size=1, max_size=2, unique=True))
def test_a_restore_is_the_backup_moment_with_the_latest_withdrawals(template: Path, chosen: list[Packet], gone: list[int]) -> None:
    with desk(template, follow=True) as here:
        here.deliver(chosen)
        here.write()
        staging = here.root / "staging"
        here.must("backup", "--to", str(staging))
        withdrawn = sorted({chosen[pick % len(chosen)].packet_id for pick in gone})
        for packet_id in withdrawn:
            here.must("withdraw", "--library", "prod", "--packet", packet_id)
        event(f"备份以后撤回了 {len(withdrawn)} 个包")
        restored = restore(here, staging, "restored")
        assert derived(restored) == derived(here), f"恢复出来的和现在用着的不一样（备份以后撤回了 {withdrawn}）\n{here.transcript()}"
        back = {row[0] for row in restored.rows("SELECT packet_id FROM packets WHERE withdrawn_at IS NOT NULL")}
        assert set(withdrawn) <= back, f"备份以后撤回的包，恢复出来又没撤回：{set(withdrawn) - back}"


@tier(ci=8)
@given(chosen=talk(), broken=st.integers(1, 4))
def test_a_backup_that_fails_halfway_does_not_say_it_worked(template: Path, chosen: list[Packet], broken: int) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        staging = here.root / "staging"
        real = shutil.copyfile
        calls = [0]

        def copyfile(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            calls[0] += 1
            if calls[0] == broken:
                raise OSError(28, "No space left on device")
            return real(*args, **kwargs)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(shutil, "copyfile", copyfile)
            code = here.run("backup", "--to", str(staging))
        hit = calls[0] >= broken
        event(f"拷到第 {broken} 个出错{'' if hit else '（没拷那么多个）'}，退出码 {code}")
        if hit:
            assert code != 0 and "备份好了" not in here.outputs[-1], f"拷到一半出错，还说成功了\n{here.outputs[-1]}"
        here.must("backup", "--to", str(staging))
        restored = restore(here, staging, "restored")
        assert derived(restored) == derived(here), f"出过错以后再备份一回，恢复出来的不一样\n{here.transcript()}"
