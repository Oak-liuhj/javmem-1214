"""GitHub 上把整套测试按文件分成几份，几台机器各跑一份（12-14：私有仓库的 Windows 机器只有 2 个 CPU，一台跑不完）。

环境变量 `JAVMEM_TEST_PART=第几份/一共几份`（比如 `2/3`）：只留分到这一份的测试，别的记成没选（deselected）；没设、设成空的，
照旧全跑。写错了（`0/3`、`4/3`、`3`……）开头就停，退出码 4，不悄悄全跑、也不一条不跑。

**怎么分：** 按整个文件分，同一个文件的测试在同一份。每个文件估一个秒数（`tests/ci_part_seconds.json`：GitHub 上 Windows 那台串着跑
大约几秒；没记过的新文件按一条 `DEFAULT_SECONDS` 秒算），从重到轻（一样重的按路径），一个个放进眼下估得最少的那一份（一样少的
放前面那份）。同一个提交、同一种机器上，几台机器各算各的，分法一样：合起来正好是全部，谁也不重。一份里再开几个进程（`-n 2`）
也一样，几个进程收到的测试一模一样。

**只在整套一起收的时候分：** `tests/conftest.py` 的 `pytest_collection_modifyitems` 调 `apply`，那时 `tests/` 和 `ops/tests/` 的测试
都在里头；单跑 `ops/tests` 不分。

**秒数从哪来、怎么更新：** 头一份是 12-14 估的（本机每条测试的计时，乘上 GitHub 两回日志里每个文件慢几倍）。GitHub 上每一份跑完，
测试那一步在日志最后打一行 `CI_PART_SECONDS {文件: 秒数}`（这一份每个文件的测试加起来几秒，`totals`）。分得不匀了（某一份比别的
长出一截），把三份的日志存下来：`python tests/ci_parts.py merge 日志… > 新的.json`，量到的盖掉估的，没跑到的照旧，再换上去。
只拿 GitHub 上量的：本机快得多，而且快的倍数每个文件不一样（起子进程多的那几个跟 GitHub 差不多，收包写账的快五倍）。
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

ENV = "JAVMEM_TEST_PART"
SECONDS_FILE = Path(__file__).with_name("ci_part_seconds.json")
SECONDS_FORMAT = "javmem-test-seconds/1"
DEFAULT_SECONDS = 1.0  # 没记过的文件，一条测试估几秒（12-14 GitHub 上 Windows 那台平均不到 1 秒）


def parse_part(text: str | None) -> tuple[int, int] | None:
    """“第几份/一共几份”：没设、空的回 None（全跑）；写错的抛 ValueError，说怎么写。"""
    if text is None or not text.strip():
        return None
    found = re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})", text.strip())  # 只认半角数字（\d 连全角的“２”也认）
    if found is None or not 1 <= int(found[1]) <= int(found[2]):
        raise ValueError(f"{ENV} 要写成 第几份/一共几份（比如 2/3），第几份从 1 数起、不大于一共几份；现在是 {text!r}")
    return int(found[1]), int(found[2])


def load_seconds(path: Path = SECONDS_FILE) -> dict[str, float]:
    """记着的每个文件估几秒。读不了、样子不对的抛 ValueError：分得不匀会让一份跑超时，不悄悄按条数凑合。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError(f"{path.name} 读不了（{type(error).__name__}）") from error
    files = data.get("files") if isinstance(data, dict) and data.get("format") == SECONDS_FORMAT else None
    if not isinstance(files, dict) or not all(
            isinstance(name, str) and isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds >= 0
            for name, seconds in files.items()):
        raise ValueError(f"{path.name} 样子不对：要 format 是 {SECONDS_FORMAT}，files 是 文件: 秒数")
    return {name: float(seconds) for name, seconds in files.items()}


def plan(counts: Mapping[str, int], seconds: Mapping[str, float], parts: int) -> list[tuple[list[str], float]]:
    """把文件分成几份（counts 是每个文件几条测试）：回每一份的文件（按路径排）和估的秒数。"""
    weight = {name: seconds.get(name, DEFAULT_SECONDS * count) for name, count in counts.items()}
    loads = [0.0] * parts
    chosen: list[list[str]] = [[] for _ in range(parts)]
    for name in sorted(weight, key=lambda one: (-weight[one], one)):
        index = min(range(parts), key=lambda part: (loads[part], part))
        chosen[index].append(name)
        loads[index] += weight[name]
    return [(sorted(files), load) for files, load in zip(chosen, loads)]


def file_of(nodeid: str) -> str:
    """测试编号里的文件（相对仓库，斜杠分隔），比如 ops/tests/test_ask.py。"""
    return nodeid.split("::", 1)[0]


def apply(config, items: list) -> None:  # noqa: ANN001 pytest 的 Config、Item
    """只留分到这一份的测试（没设 JAVMEM_TEST_PART 的什么都不做）。写错了的在 check 里已经停了。"""
    part = parse_part(os.environ.get(ENV))
    if part is None:
        return
    index, parts = part
    planned = plan(Counter(file_of(item.nodeid) for item in items), load_seconds(), parts)
    mine = set(planned[index - 1][0])
    keep = [item for item in items if file_of(item.nodeid) in mine]
    dropped = [item for item in items if file_of(item.nodeid) not in mine]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = keep
    reporter = config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:  # 一份里开了几个进程时，那几个进程不往屏幕上写，看“几条过了”就行
        estimates = " / ".join(f"{load / 60:.0f}" for _, load in planned)
        reporter.write_line(f"{ENV}={index}/{parts}：这一份 {len(mine)} 个文件、{len(keep)} 条测试，估 {planned[index - 1][1] / 60:.0f} 分钟"
                            f"（各份估 {estimates} 分钟）")


def check() -> None:
    """开头核一遍：JAVMEM_TEST_PART 写对了、秒数那份读得了。不对的抛 ValueError（conftest 换成 pytest 的用法错，退出码 4）。"""
    if parse_part(os.environ.get(ENV)) is not None:
        load_seconds()


MARK = "CI_PART_SECONDS "  # GitHub 上每一份跑完在日志里打的那一行的开头


def totals(junit: Path) -> dict[str, int]:
    """pytest --junitxml 的计时：每个文件的测试加起来几秒（不到 1 秒的记 1）。类名从 classname 里去掉；没有 classname 的
    （整个文件在收测试时就跳过了，比如没装 graphiti 的 test_side_graph）不算。"""
    import xml.etree.ElementTree as ET

    found: Counter[str] = Counter()
    for case in ET.parse(junit).getroot().iter("testcase"):
        if not case.get("classname"):
            continue
        names = case.get("classname", "").split(".")
        while names and names[-1][:1].isupper():
            names.pop()
        found["/".join(names) + ".py"] += float(case.get("time") or 0)
    return {name: max(1, round(seconds)) for name, seconds in sorted(found.items())}


def merge(logs: list[Path], base: Mapping[str, float]) -> dict[str, object]:
    """几份日志里的 CI_PART_SECONDS 那几行，盖到原来的秒数上（没跑到的照旧），回整份新的秒数。"""
    files = {name: round(seconds) for name, seconds in base.items()}
    for log in logs:
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if MARK in line:
                files.update(json.loads(line.split(MARK, 1)[1]))
    return {"format": SECONDS_FORMAT, "files": dict(sorted(files.items()))}


def main(args: list[str]) -> int:
    """`totals 计时.xml`：打那一行（xml 没有的说一声，不算错）；`merge 日志…`：打出新的秒数（JSON）。"""
    if len(args) == 2 and args[0] == "totals":
        junit = Path(args[1])
        if not junit.is_file():
            print(f"{MARK.strip()}：没有 {junit.name}（测试没跑完），这一回不打", file=sys.stderr)
            return 0
        print(MARK + json.dumps(totals(junit), ensure_ascii=False, separators=(",", ":")))
        return 0
    if len(args) >= 2 and args[0] == "merge":
        text = json.dumps(merge([Path(one) for one in args[1:]], load_seconds()), ensure_ascii=False, indent=1) + "\n"
        sys.stdout.flush()
        sys.stdout.buffer.write(text.encode("utf-8"))  # 照字节写：Windows 上照文本写，每一行会变成 CRLF
        sys.stdout.buffer.flush()
        return 0
    print("用法：python tests/ci_parts.py totals 计时.xml | merge 日志…", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
