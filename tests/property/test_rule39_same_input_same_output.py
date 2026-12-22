"""规39（属性测试）：结果和哈希种子、字典先后、配置的时区无关；编号只由内容定。

随机几包话收进来，抽、写账三回：两回在子进程里跑命令行，PYTHONHASHSEED 不一样（集合、字典的先后跟着变）；一回在这个进程里跑，配置的
时区（JAVMEM_TIMEZONE）换成别的（包里的时间都带着时区，配置的只管没写时区的）。三本账逐表一样（写的时刻、自增编号不算），事实、
关系、实体的编号也一样。

钉的老毛病：体检 bug 清单规39 那 6 条（集合的先后让同一批写出来的编号、先后不一样这一类）。管的代码：写账、编号（entity_id_of、
fact 的编号）、query 时区。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from hypothesis import given
from props_world import Desk, Packet, desk, talk, tier

HERE = Path(__file__).resolve().parent
LAUNCH = ("import sys; sys.path[:0] = [{here!r}, {tests!r}]; import javmem.infrastructure.models.llm, props_world; "
          "javmem.infrastructure.models.llm.fake_extract = props_world.extract; from javmem.interfaces.commands.cli import main; raise SystemExit(main(sys.argv[1:]))")


def in_child(here: Desk, seed: str, *args: str) -> None:
    """在子进程里跑一条命令行（假模型照话里写的抽），哈希种子是 seed。"""
    code = LAUNCH.format(here=str(HERE), tests=str(HERE.parent))
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code, *args], env=env, capture_output=True, timeout=300)
    assert done.returncode == 0, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")


def ledger(here: Desk) -> dict:
    return here.content(skip=("review_queue.quotes",))


@tier(ci=2)
@given(chosen=talk())
def test_hash_seed_and_configured_time_zone_change_nothing(template: Path, chosen: list[Packet]) -> None:
    found = []
    for seed in ("1", "4242"):
        with desk(template) as here:
            here.deliver(chosen)
            in_child(here, seed, "extract", "--library", "prod", "--fake")
            in_child(here, seed, "write", "--library", "prod", "--fake", "--fake-embeddings")
            found.append(ledger(here))
    with desk(template) as here:
        here.setenv("JAVMEM_TIMEZONE", "-05:00")
        here.deliver(chosen)
        here.write()
        found.append(ledger(here))
    assert found[0] == found[1], "哈希种子不一样，写出来的账不一样"
    assert found[0] == found[2], "配置的时区不一样，写出来的账不一样"
