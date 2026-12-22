"""程序报的号（H3.24，D327）：只写在 `src/javmem/__init__.py` 一处，主.次.补；pyproject.toml 照它读、不另写（写死在 [project] 里，
正式库的 release.py 会当成要重装、多一张卡）；打着 v 标签的提交，号跟标签一样（正式库的 release.py 换以前也照这个核）。"""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from javmem import __version__
from javmem.interfaces.commands.cli import main

ROOT = Path(__file__).resolve().parents[1]
NUMBER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
ASSIGN = re.compile(r"""^__version__\s*=\s*["']([^"']*)["']""", re.MULTILINE)


def written_number() -> str:
    """这个检出里写着的号（照文件读：PYTHONPATH 没设对、import 进来的是别处的 javmem，也核的是这一份）。"""
    found = ASSIGN.findall((ROOT / "src" / "javmem" / "__init__.py").read_text(encoding="utf-8"))
    assert len(found) == 1, found
    return found[0]


def test_the_number_is_major_minor_patch_and_is_what_the_program_reports(capsys: pytest.CaptureFixture[str]) -> None:
    assert NUMBER.fullmatch(written_number()), written_number()
    assert main(["version"]) == 0
    assert capsys.readouterr().out.strip() == f"javmem {__version__}"


def test_the_number_lives_in_one_place() -> None:
    """两半（src、extra/src）里只有 src/javmem/__init__.py 写号。"""
    places = [path.relative_to(ROOT).as_posix() for half in ("src", "extra/src") for path in (ROOT / half).rglob("*.py")
              if ASSIGN.search(path.read_text(encoding="utf-8"))]
    assert places == ["src/javmem/__init__.py"]


def test_pyproject_reads_the_number_and_never_writes_its_own() -> None:
    found = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in found["project"]
    assert "version" in found["project"]["dynamic"]
    assert found["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "javmem.__version__"}


def test_a_tagged_commit_carries_its_tag_s_number() -> None:
    """当前提交打着 v 开头的标签（主会话合进 main 以后手打的，或者正式库的 release.py 换好以后打的），写着的号就要跟标签一样。
    没有标签（GitHub 上取代码默认不取标签）、不是 git 检出的不核。"""
    if not (ROOT / ".git").exists():
        pytest.skip("不是 git 检出")
    done = subprocess.run(["git", "--no-optional-locks", "-C", str(ROOT), "tag", "--points-at", "HEAD", "--list", "v*"],
                          capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        pytest.skip("git 用不了")
    tags = [name for name in done.stdout.split() if NUMBER.fullmatch(name[1:])]
    assert all(name == f"v{written_number()}" for name in tags), (tags, written_number())
