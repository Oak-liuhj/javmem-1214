"""一轮里有一个包用不上（归档对不上、规整不了……），只它一个没用上，别的包照抽照写，一轮报“要看”但不停（规03）。

减肥块 2 靠着这一条：邮件那一半搬进额外那一份以后，正式库上万一来了一个邮件包，就走这一条路（记成没用上，别的包不受连累）。
这里钉的是今天的样子：拿一个归档被改过的对话包当“用不上的那一个”。走真的命令（子进程、假模型、假向量、不接图）。
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

from helpers import World
from test_write import day_packet

BAD = "2031-04-02_2330_desk-bot"
GOOD = "2031-04-03_2330_desk-bot"


def test_one_unusable_packet_does_not_hold_the_round_back(world: World, tmp_path: Path) -> None:
    world.drop("inbox/desk-bot", day_packet("2031-04-02", "我：仓库北门的锁换成了指纹锁。", "desk-bot：记下了。"))
    world.drop("inbox/desk-bot", day_packet("2031-04-03", "我：三号货架的标签全部重新贴好了。"))
    world.intake()
    archive = world.data / world.packet_row(BAD)["archive_path"]
    os.chmod(archive, stat.S_IWRITE | stat.S_IREAD)  # 归档收下来是只读的
    archive.write_bytes(archive.read_bytes() + "\n多出来的一行。\n".encode("utf-8"))  # 归档和包登记对不上

    summary = tmp_path / "round.json"
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "javmem", "cycle", "--library", "prod", "--budget", "300000", "--fake",
         "--summary", str(summary)], env={**os.environ, "JAVMEM_GRAPH_SYNC": "off"}, capture_output=True,
        encoding="utf-8", errors="replace", check=False)
    assert done.returncode == 1, done.stdout + done.stderr  # 要看，不是停下
    assert f"没用上 {BAD}：归档和包登记对不上" in done.stdout
    found = json.loads(summary.read_text(encoding="utf-8"))
    assert [stage["stage"] for stage in found["stages"]] == ["intake", "extract", "write"]  # 写账照样跑了

    assert world.packet_row(GOOD)["extraction"] == "done"
    assert world.packet_row(BAD)["extraction"] == "queued"  # 用不上的那一个留着排队，修好了下一轮接着抽
    written = {row[0] for row in world.rows("SELECT DISTINCT packet_id FROM raw_sentences")}
    assert GOOD in written
