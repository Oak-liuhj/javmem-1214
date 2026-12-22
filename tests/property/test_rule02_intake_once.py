"""规2（属性测试）：一个包不管收几次、断在哪一步，收件目录加归档合起来正好一份完整；同一个包号的新一版换掉旧的；重跑接着做完。

随机几包话投进收件目录，有的包原样再投一回、有的投一个新版本；收件的时候账本那个 SQLite 跑到第几步被打断（只打断一回，像磁盘、锁出了事），
再收一回。和不打断、一回收完的比：账本里的包（包号、版本、现行不现行、内容指纹）、原文层的句子、归档里的文件（相对路径、内容）都一样；
收件目录收空了；failed/ 里没有东西，也没有落单的说明文件。

钉的老毛病：`c3fe797`（归档不是先落盘再删收件目录，中途失败可能丢包；拒收先写说明再挪文件，挪不动留下说明）、`12d7b9c`（归档里少了
现行那一版）。管的代码：intake.py、archive。
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, interrupted_after, talk, tier


def state(here: Desk) -> tuple:
    packets = sorted(tuple(row) for row in here.rows("SELECT packet_id, revision, state, content_hash FROM packets"))
    sentences = sorted(tuple(row) for row in here.rows("SELECT sentence_id, revision, text FROM raw_sentences"))
    archive = here.data / "archive"
    files = sorted((path.relative_to(archive).as_posix(), path.read_bytes()) for path in archive.rglob("*")
                   if path.is_file()) if archive.exists() else []
    return packets, sentences, files


def leftovers(here: Desk) -> list[str]:
    """收件目录（不算 .tmp）和 failed/ 里还剩的文件。"""
    found = []
    for folder in ("inbox", "failed"):
        root = here.data / folder
        if root.exists():
            found += [path.relative_to(here.data).as_posix() for path in root.rglob("*") if path.is_file() and ".tmp" not in path.parts]
    return found


def resend(packet: Packet) -> Packet:
    return Packet(packet.day, packet.lines, stamp=packet.stamp, revision=packet.revision + 1)


@tier(ci=15)
@given(chosen=talk(), again=st.lists(st.integers(0, 5), max_size=2), newer=st.lists(st.integers(0, 5), max_size=1),
       calls=st.integers(1, 300))
def test_each_packet_ends_up_once_whatever_breaks(template: Path, chosen: list[Packet], again: list[int], newer: list[int],
                                                  calls: int) -> None:
    rounds = [chosen, [chosen[pick % len(chosen)] for pick in again], [resend(chosen[pick % len(chosen)]) for pick in newer]]
    with desk(template) as clean:
        for batch in rounds:
            if batch:
                clean.deliver(batch)
        expected = state(clean)
        assert not leftovers(clean), leftovers(clean)
    with desk(template) as here:
        for number, batch in enumerate(rounds):
            if not batch:
                continue
            here.drop(batch)
            if number == 0:
                with interrupted_after(calls) as fired:
                    code = here.run("intake")
                event(f"头一回收件{'打断了' if fired[0] else '没碰上打断'}，退出码 {code}")
            here.must("intake")
        assert state(here) == expected, f"收件断过、再收一回，和一回收完的不一样\n{here.transcript()}"
        assert not leftovers(here), f"收件目录、failed/ 里还剩：{leftovers(here)}\n{here.transcript()}"
