"""规23（属性测试）：彻底删除以后，数据目录里每个文件（账本、-wal、结果库、向量缓存、归档……）逐字节都找不到原话。

随机几包话，其中一包多一句只有它说过的话（“Vardo 船期的尾款是 83,910 元。”），全收、全抽、全写账，撤回那一包，再彻底删除
（purge --yes）。然后把数据目录底下每个文件按字节搜：那一句的 UTF-8、它里面只有它有的那几个字（“Vardo 船期”“83,910”）都不许有。

钉的老毛病：体检报告第五节规23 那 7 条（WAL、空页、旁库里留着原话这一类）、B3（共享以后删第一个包，通用区还查得到，共享这回不造）。
管的代码：withdraw.py 的 purge、backup 以外删文件的那几处、SQLite 的 secure_delete、VACUUM。
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st
from props_world import BOT, EXTERNAL, OWNER, Line, Packet, desk, talk, tier

MARKER = "Vardo 船期的尾款是 83,910 元。"
PIECES = [MARKER.rstrip("。"), "Vardo 船期", "83,910"]


def files_holding(root: Path) -> list[str]:
    """数据目录底下哪些文件里有那一句或者它的零碎（UTF-8）。"""
    found = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            hits = [piece for piece in PIECES if piece.encode("utf-8") in data]
            if hits:
                found.append(f"{path.relative_to(root).as_posix()}：{hits}")
    return found


@tier(ci=10)
@given(chosen=talk((OWNER, BOT, EXTERNAL)), carrier=st.integers(0, 5))
def test_after_a_purge_no_file_holds_the_words(template: Path, chosen: list[Packet], carrier: int) -> None:
    carrier %= len(chosen)
    packet = chosen[carrier]
    chosen[carrier] = Packet(packet.day, (*packet.lines, Line(47, OWNER, MARKER)), stamp=packet.stamp)
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        assert files_holding(here.data), "那一句压根没进数据目录，这个例子什么都证明不了"
        here.must("withdraw", "--library", "prod", "--packet", chosen[carrier].packet_id)
        here.must("purge", "--library", "prod", "--packet", chosen[carrier].packet_id, "--yes")
        left = files_holding(here.data)
        assert not left, f"彻底删除以后这些文件里还有：{left}\n{here.transcript()}"
