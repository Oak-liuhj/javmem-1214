"""规29（属性测试）：一轮（javmem cycle）停在哪都能接着做；退出码、摘要、状态照实、彼此对得上；同一时刻只有一轮在跑。

一轮照它自己的做法起子进程跑收件、抽取、写账（--fake：假模型、假向量，数据目录在系统临时目录底下）。一轮几秒，例子少。

- a：几批话，每批投进收件目录以后跑一轮，每轮的时限随机（0.01 到 0.05 分钟，会在收件、抽取、写账当中到点停下；或者两分钟），
  最后再跑一轮时间够的。对照：和每批都跑一轮时间够的一样（写出来的东西逐表比）；每一轮退出码只有 0、1，和 --summary 的 exit、
  logs/cycle-status.json 最后那一回的 exit 一样；退出码 1 的摘要里说了要看什么，0 的什么都没说。头一轮给够时间（从没抽过的
  数据目录头一轮就到点，是毛病 10，见 c）。
- b：一轮在跑（它前面的程序等着），这时再起一轮：当场退出码 3，收件目录、账本都没动；前面那一轮接着跑完，退出码 0，和只跑它
  一轮一样。
- c：毛病 10，钉成预期失败：从没抽过的数据目录，头一轮在抽取以前就到点了，照样跑写账；写账说还没有 L3 结果库、报 2，一轮就报 2
  （设置不对），摘要里停下的原因却是“到点”。

钉的老毛病：`3aa8883`（到点的段认不出来；退出码和摘要对不上）、`888d26b`（时限不硬）。管的代码：cycle.py。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import OWNER, Desk, Line, Packet, arrival, desk, talk, tier
from test_rule22_withdraw import derived, differences

ENOUGH = "2"
SHORT = ("0.01", "0.02", "0.03", "0.05")


def one_round(here: Desk, minutes: str) -> tuple[int, dict, dict]:
    """跑一轮（假模型、假向量），回（退出码，--summary，logs/cycle-status.json）。"""
    summary = here.root / f"round-{len(here.outputs)}.json"
    code = here.run("cycle", "--library", "prod", "--budget", "100000", "--fake", "--max-minutes", minutes, "--summary", str(summary))
    said = json.loads(summary.read_text(encoding="utf-8"))
    status = json.loads((here.data / "logs" / "cycle-status.json").read_text(encoding="utf-8"))
    return code, said, status


def says_what_it_did(code: int, said: dict, status: dict, minutes: str, here: Desk) -> None:
    assert code in (0, 1), f"时限 {minutes} 分钟的一轮退出码 {code}\n{here.transcript()}"
    assert said["exit"] == code == status["last"]["exit"], f"退出码 {code}，摘要说 {said['exit']}，状态文件说 {status['last']['exit']}"
    assert bool(said["attention"]) == (code == 1), f"退出码 {code}，摘要里要看的：{said['attention']}\n{here.transcript()}"


@st.composite
def batches(draw: st.DrawFn) -> list[tuple[list[Packet], str]]:
    """几批话，每批跑一轮的时限；头一批给够时间。"""
    chosen = draw(talk(max_days=4))
    cuts = draw(st.integers(1, min(3, len(chosen))))
    size = -(-len(chosen) // cuts)
    parts = [chosen[start:start + size] for start in range(0, len(chosen), size)]
    return [(part, ENOUGH if number == 0 else draw(st.sampled_from((*SHORT, ENOUGH)))) for number, part in enumerate(parts)]


TWO_BATCHES = [([Packet(2, (Line(45, OWNER, arrival("12-03")),))], ENOUGH),
               ([Packet(3, (Line(45, OWNER, arrival("12-09")),)), Packet(4, (Line(45, OWNER, arrival("12-11")),))], "0.02")]


@tier(ci=0, cap=40)  # CI 只跑点名的那一组（一组二三十秒）
@given(plan=batches())
@example(plan=TWO_BATCHES)
def test_a_a_round_stopped_anywhere_is_picked_up_by_the_next(template: Path, plan: list[tuple[list[Packet], str]]) -> None:
    with desk(template) as calm:
        for part, _ in plan:
            calm.drop(part)
            code, said, status = one_round(calm, ENOUGH)
            says_what_it_did(code, said, status, ENOUGH, calm)
        want = derived(calm)
    with desk(template) as here:
        stops = []
        for part, minutes in plan:
            here.drop(part)
            code, said, status = one_round(here, minutes)
            says_what_it_did(code, said, status, minutes, here)
            stops.append(f"{minutes}:{said['stopped'] or '做完'}")
        code, said, status = one_round(here, ENOUGH)
        says_what_it_did(code, said, status, ENOUGH, here)
        event("、".join(stops))
        got = derived(here)
        assert got == want, f"几轮到点停下又接着做，和每轮时间都够的不一样（{stops}）：{differences(got, want)}\n{here.transcript()}"


WAITING = """import sys, time
from pathlib import Path
go = Path(sys.argv[0]).with_name("go")
print("前面的程序等着", flush=True)
for _ in range(600):
    if go.exists():
        break
    time.sleep(0.1)
"""


def inbox(here: Desk) -> dict[str, bytes]:
    return {path.relative_to(here.data).as_posix(): path.read_bytes() for path in sorted((here.data / "inbox").rglob("*"))
            if path.is_file()}


@tier(ci=1, cap=20)
@given(chosen=talk(max_days=2))
def test_b_only_one_round_at_a_time(template: Path, chosen: list[Packet]) -> None:
    with desk(template) as alone:
        alone.drop(chosen)
        code, said, status = one_round(alone, ENOUGH)
        says_what_it_did(code, said, status, ENOUGH, alone)
        want = derived(alone)
    with desk(template) as here:
        here.drop(chosen)
        waiting = here.root / "waiting.py"
        waiting.write_text(WAITING, encoding="utf-8")
        first = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "javmem", "cycle", "--library", "prod", "--budget", "100000",
                                  "--fake", "--max-minutes", ENOUGH, "--before", str(waiting)],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        try:
            heard = []
            while not heard or "前面的程序等着" not in heard[-1]:
                line = first.stdout.readline().decode("utf-8", "replace")
                assert line, "前面那一轮没等到前面的程序就完了：" + "".join(heard)
                heard.append(line)
            before = inbox(here)
            ledger_before = here.ledger_path.read_bytes()
            code = here.run("cycle", "--library", "prod", "--budget", "100000", "--fake", "--max-minutes", ENOUGH)
            assert code == 3, f"前面那一轮还在跑，又起的一轮退出码 {code}（该是 3）\n{here.transcript()}"
            assert inbox(here) == before and here.ledger_path.read_bytes() == ledger_before, "又起的那一轮说忙，却动了收件目录、账本"
        finally:
            (here.root / "go").write_text("", encoding="utf-8")
            rest = first.communicate(timeout=300)[0].decode("utf-8", "replace")
        assert first.returncode == 0, f"前面那一轮退出码 {first.returncode}\n{rest[-1500:]}"
        got = derived(here)
        assert got == want, f"中间有一轮说忙，和只跑一轮不一样：{differences(got, want)}"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="属性测试-毛病 10：从没抽过的数据目录，头一轮在抽取以前就到点了，"
                                                             "照样跑写账，写账说还没有 L3 结果库、报 2，一轮就报 2（设置不对），"
                                                             "摘要里停下的原因却是“到点”")
def test_c_a_first_round_out_of_time_is_not_a_settings_error(template: Path) -> None:
    with desk(template) as here:
        here.drop([Packet(2, (Line(45, OWNER, arrival("12-03")),))])
        code, said, status = one_round(here, "0.005")
        assert said["stopped"] == "deadline", said
        says_what_it_did(code, said, status, "0.005", here)
