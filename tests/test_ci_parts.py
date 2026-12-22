"""GitHub 上按文件分份跑（tests/ci_parts.py，12-14）：几份合起来正好是全部、谁也不重，几台机器各算各的分法一样，重的文件分开放；
JAVMEM_TEST_PART 写错了开头就停。整套一起收的时候 ops/tests 也分，一份里开两个进程照样对得上。秒数都是编的，除了记着的那一份。
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import ci_parts
import pytest
from helpers import needs_ops

REPO = Path(__file__).resolve().parents[1]
SMALL = ("tests/test_textconv_d93.py", "ops/tests/test_example_configs.py")  # 两边各一个又小又快的文件
HEAVY = ("tests/test_007.py", "tests/test_008.py", "tests/test_009.py")


def test_a_part_is_written_as_which_of_how_many() -> None:
    assert ci_parts.parse_part(None) is None and ci_parts.parse_part("") is None and ci_parts.parse_part("  ") is None
    assert ci_parts.parse_part("2/3") == (2, 3) and ci_parts.parse_part(" 1/1 ") == (1, 1)
    for wrong in ("0/3", "4/3", "3", "1/0", "1/3/4", "-1/3", "a/b", "2/3x", "100/200", "２/３"):
        with pytest.raises(ValueError, match="JAVMEM_TEST_PART"):
            ci_parts.parse_part(wrong)


def test_every_file_lands_in_exactly_one_part_whatever_order_it_was_found_in() -> None:
    counts = {f"tests/test_{number:03d}.py": 1 + number % 7 for number in range(60)}
    seconds = {HEAVY[0]: 600.0, HEAVY[1]: 590.0, HEAVY[2]: 580.0, "tests/test_010.py": 5.0}
    planned = ci_parts.plan(counts, seconds, 3)
    names = [name for files, _ in planned for name in files]
    assert sorted(names) == sorted(counts) and len(names) == len(set(names))
    assert len({next(index for index, (files, _) in enumerate(planned) if heavy in files) for heavy in HEAVY}) == 3  # 重的分开放
    loads = [load for _, load in planned]
    assert sum(loads) == pytest.approx(sum(seconds.get(name, count * ci_parts.DEFAULT_SECONDS) for name, count in counts.items()))
    assert max(loads) - min(loads) <= 600.0  # 从重到轻往最空的放：差不过最重的那一个
    shuffled = list(counts.items())
    random.Random(2031).shuffle(shuffled)
    assert ci_parts.plan(dict(shuffled), dict(reversed(list(seconds.items()))), 3) == planned  # 几台机器各算各的，一样


def test_a_file_nobody_timed_counts_by_its_tests() -> None:
    planned = ci_parts.plan({"tests/test_new.py": 30, "tests/test_old.py": 1}, {"tests/test_old.py": 20.0}, 2)
    assert planned == [(["tests/test_new.py"], 30 * ci_parts.DEFAULT_SECONDS), (["tests/test_old.py"], 20.0)]
    assert ci_parts.plan({"tests/test_a.py": 1}, {}, 3) == [(["tests/test_a.py"], ci_parts.DEFAULT_SECONDS), ([], 0.0), ([], 0.0)]


def test_the_recorded_seconds_split_into_three_even_parts() -> None:
    """记着的那一份（12-14 估的）分成三份，最多差 5%：重的文件不扎堆，一份不会比别的长出一截。"""
    seconds = ci_parts.load_seconds()
    assert "tests/test_rebuild.py" in seconds and len(seconds) > 100
    loads = [load for _, load in ci_parts.plan(dict.fromkeys(seconds, 1), seconds, 3)]
    assert max(loads) <= 1.05 * min(loads)


def test_a_broken_seconds_file_stops_instead_of_guessing(tmp_path: Path) -> None:
    path = tmp_path / "seconds.json"
    good = ci_parts.SECONDS_FORMAT
    for text in ("{坏了", "[]", "[" * 5000 + "]" * 5000, json.dumps({"format": "x/1", "files": {}}),
                 json.dumps({"format": good, "files": []}), json.dumps({"format": good, "files": {"a.py": "3"}}),
                 json.dumps({"format": good, "files": {"a.py": -1}}), json.dumps({"format": good, "files": {"a.py": True}})):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match="seconds.json"):
            ci_parts.load_seconds(path)
    with pytest.raises(ValueError, match="读不了"):
        ci_parts.load_seconds(tmp_path / "none.json")


def test_totals_and_merge_carry_what_github_measured(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """GitHub 上一份跑完打一行 CI_PART_SECONDS；存下来的日志拿去 merge，量到的盖掉估的，没跑到的照旧。整个文件收的时候就跳过的
    （junit 里没有 classname）不算。"""
    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite><testcase classname="tests.test_a" name="x" time="1.6"/>'
                     '<testcase classname="tests.test_a.TestThing" name="y" time="2.0"/>'
                     '<testcase classname="" name="tests.test_skipped_whole" time="0.0"><skipped/></testcase>'
                     '<testcase classname="ops.tests.packers.test_b" name="z" time="0.2"/></testsuite></testsuites>',
                     encoding="utf-8")
    assert ci_parts.totals(junit) == {"ops/tests/packers/test_b.py": 1, "tests/test_a.py": 4}
    assert ci_parts.main(["totals", str(junit)]) == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith(ci_parts.MARK) and "\n" not in line
    log = tmp_path / "part-2.txt"
    log.write_text(f"2031-03-07T05:18:38.2933901Z {line}\n2031-03-07T05:18:39.0000000Z 别的行\n", encoding="utf-8")
    assert ci_parts.merge([log], {"tests/test_a.py": 9.0, "tests/test_c.py": 7.0}) == {
        "format": ci_parts.SECONDS_FORMAT, "files": {"ops/tests/packers/test_b.py": 1, "tests/test_a.py": 4, "tests/test_c.py": 7}}
    assert ci_parts.main(["totals", str(tmp_path / "none.xml")]) == 0  # 测试没跑完、没有计时：说一声，不算错
    assert ci_parts.main(["guess"]) == 2
    done = subprocess.run([sys.executable, str(Path(ci_parts.__file__)), "merge", str(log)], capture_output=True, check=False)
    assert done.returncode == 0 and b"\r" not in done.stdout  # 整份新的秒数只有 LF：Windows 上照文本往外写，每一行会变成 CRLF
    assert json.loads(done.stdout.decode("utf-8"))["files"]["tests/test_a.py"] == 4


def run_pytest(*args: str, part: str | None = None) -> subprocess.CompletedProcess[str]:
    """在仓库里另起一个 pytest（外面这一套的 PYTEST_*、JAVMEM_* 都不带进去）。"""
    env = {name: value for name, value in os.environ.items() if not name.startswith(("PYTEST_", "JAVMEM_"))}
    if part is not None:
        env[ci_parts.ENV] = part
    return subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args], cwd=REPO, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False)


def collected(done: subprocess.CompletedProcess[str]) -> list[str]:
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return [line.strip() for line in done.stdout.splitlines() if "::" in line]


@needs_ops  # 要收 ops/tests 底下的一个文件
def test_the_parts_of_a_whole_run_cover_it_once_ops_tests_included() -> None:
    whole = collected(run_pytest("--collect-only", *SMALL))
    first, second = (collected(run_pytest("--collect-only", *SMALL, part=f"{index}/2")) for index in (1, 2))
    assert {ci_parts.file_of(nodeid) for nodeid in whole} == set(SMALL)
    assert sorted(first + second) == sorted(whole) and not set(first) & set(second)
    assert {ci_parts.file_of(nodeid) for nodeid in first} != {ci_parts.file_of(nodeid) for nodeid in second}  # 一份一个文件


def test_a_wrong_part_stops_before_anything_runs() -> None:
    done = run_pytest("--collect-only", SMALL[0], part="4/3")
    assert done.returncode == 4 and ci_parts.ENV in done.stdout + done.stderr


@needs_ops  # 同上
def test_two_processes_in_one_part_agree_on_the_part() -> None:
    """一份里开两个进程（-n 2）：两个进程各自分一遍，收到的一模一样，pytest-xdist 才肯跑。"""
    wanted = collected(run_pytest("--collect-only", *SMALL, part="2/2"))
    done = run_pytest("-n", "2", *SMALL, part="2/2")
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    assert f"{len(wanted)} passed" in done.stdout


def test_ci_runs_every_windows_part_with_two_processes_and_a_short_temp() -> None:
    """ci.yml 里 windows 那几份要正好是 1/n 到 n/n：少写一行，就有一份测试从来没人跑。每份两个进程、短的 --basetemp（还得在
    tempfile.gettempdir() 底下：假模型跑一轮只认那底下的数据目录，指到别处 test_cycle 这几条就红），跑完打计时那一行。
    windows 那几份在 PR、main 和 ci/ 开头的分支上跑，推 dev 只跑 ubuntu（D335）；ubuntu 那一个每回都跑、不分份。"""
    import yaml

    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    trigger = workflow.get("on", workflow.get(True))  # YAML 1.1 里 on 读出来是 True
    assert trigger["push"]["branches"] == ["main", "dev", "ci/**"]
    ubuntu, windows = workflow["jobs"]["test"], workflow["jobs"]["windows"]
    assert ubuntu["runs-on"] == "ubuntu-latest" and "if" not in ubuntu and "strategy" not in ubuntu
    plain = next(step for step in ubuntu["steps"] if step.get("name") == "测试")
    assert plain["run"].strip() == "python -m pytest" and ci_parts.ENV not in str(plain)
    assert windows["runs-on"] == "windows-latest"
    assert windows["if"] == "github.event_name == 'pull_request' || github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/heads/ci/')"
    parts = sorted(ci_parts.parse_part(part) for part in windows["strategy"]["matrix"]["part"])
    assert parts and parts == [(index, parts[0][1]) for index in range(1, parts[0][1] + 1)]
    step = next(step for step in windows["steps"] if step.get("name") == "测试")
    assert step["env"][ci_parts.ENV] == "${{ matrix.part }}"
    assert all(piece in step["run"] for piece in ("-n 2", '--basetemp="$base"', "tempfile.gettempdir()", "ci_parts.py totals"))
    assert [step.get("uses") or step.get("name") for step in windows["steps"][:4]] == [
        step.get("uses") or step.get("name") for step in ubuntu["steps"][:4]]  # 钉的提交号、装、演示跟 ubuntu 那一个一样
