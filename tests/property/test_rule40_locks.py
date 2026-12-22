"""规40（属性测试）：拿不到锁就说忙（退出码 3）、不等死；说忙的什么都没动；锁不挡查询。

随机几包话收、抽、写账以后，另起一个进程拿住一把锁（收件锁或者写账锁，照 javmem 自己拿锁的那两个），这时随机跑一条要这把锁的命令
（收件、写账、撤回、备份 --wait 0）。对照：几秒之内退出，退出码 3；数据目录一个字节没变（-wal、-shm、logs/ 底下记尝试的状态文件不算）；同时拿主人身份问五个工具，
照常答。

钉的老毛病：体检 bug 清单规40 那 12 条（等锁没有上限、锁挡住了备份和读、拿不到锁还写了一半这一类）。管的代码：intake.intake_lock、
pipeline/write.WriteLock、filelock、各条命令拿锁的那几处。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, talk, tier

HOLD = {
    "收件锁": "from javmem.application.intake.intake import intake_lock as take",
    "写账锁": "from javmem.application.extraction.write import WriteLock as take",
}
NEEDS = {  # 哪条命令要哪把锁（照各条命令的说明）
    "收件锁": [["intake"], ["withdraw", "--library", "prod", "--packet", "{packet}"], ["backup", "--to", "{staging}", "--wait", "0"]],
    "写账锁": [["write", "--library", "prod", "--fake", "--fake-embeddings"], ["withdraw", "--library", "prod", "--packet", "{packet}"],
              ["backup", "--to", "{staging}", "--wait", "0"]],
}
HOLDER = ("import sys, time\nfrom pathlib import Path\n{take}\nwith take(Path(sys.argv[1])):\n    print('拿住了', flush=True)\n"
          "    time.sleep(120)\n")


def files(here: Desk) -> dict[str, bytes]:
    """数据目录底下的文件（-wal、-shm 不算；锁文件不读：别的进程锁着它的那个字节，Windows 上读不了；logs/ 底下的状态文件不算：
    备份每一回都记一笔，说忙的那一回也记，巡检拿它看备份多久没成了）。"""
    return {path.relative_to(here.data).as_posix(): path.read_bytes() for path in sorted(here.data.rglob("*"))
            if path.is_file() and not path.name.endswith(("-wal", "-shm", ".lock")) and path.relative_to(here.data).parts[0] != "logs"}


@tier(ci=8)
@given(chosen=talk(), lock=st.sampled_from(sorted(HOLD)), pick=st.integers(0, 2))
def test_a_held_lock_means_busy_at_once_and_nothing_changes(template: Path, chosen: list[Packet], lock: str, pick: int) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        command = [part.format(packet=chosen[0].packet_id, staging=str(here.root / "staging")) for part in NEEDS[lock][pick]]
        holder = subprocess.Popen([sys.executable, "-X", "utf8", "-c", HOLDER.format(take=HOLD[lock]), str(here.data)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        try:
            assert holder.stdout.readline().decode("utf-8").strip() == "拿住了", holder.stderr.read().decode("utf-8", "replace")
            before = files(here)
            start = time.monotonic()
            code = here.run(*command)
            took = time.monotonic() - start
            event(f"{lock} 拿着：{command[0]} → {code}")
            assert code == 3, f"{lock} 被别的进程拿着，{' '.join(command)} 退出码 {code}（该是 3，忙）\n{here.transcript()}"
            assert took < 30, f"{' '.join(command)} 等了 {took:.0f} 秒才说忙"
            assert files(here) == before, f"说忙了还动了数据目录：{' '.join(command)}"
            reply = here.query("raw_search", {"query": "到港"})
            assert reply.get("ok") is True, f"{lock} 拿着的时候查不了：{reply}"
        finally:
            holder.kill()
            holder.wait()
