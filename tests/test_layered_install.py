"""验证本地单包发行的命令、资源以及子进程与当前安装的一致性。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import javmem
from javmem.application.operations import rebuild
from javmem.evaluation.examples import demo
from javmem.evaluation.regress import run
from javmem.evaluation.regress.suite import load_suite


def test_children_use_the_running_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """外部 PYTHONPATH 指向另一份旧代码时，三个入口都应优先使用当前安装。"""
    other = tmp_path / "previous"
    other.mkdir()
    (other / "javmem.py").write_text("raise RuntimeError('wrong checkout')", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(other))
    suite = load_suite(demo.default_source() / "suite.yaml")
    data, ledger = tmp_path / "data", tmp_path / "ledger.csv"
    for env in (
        demo.demo_env(tmp_path, data, ledger, {}, "Asia/Shanghai"),
        run.child_env(suite, {}, data, ledger),
        rebuild.child_env(data),
    ):
        assert Path(env["PYTHONPATH"].split(os.pathsep)[0]) == Path(javmem.__file__).resolve().parents[1]
        report = subprocess.run(
            [sys.executable, "-m", "javmem", "query-service", "--help"],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            timeout=45,
        )
        assert report.returncode == 0, report.stderr
        assert b"--make-key" in report.stdout


@pytest.mark.parametrize(
    "command", ["share", "outward", "retract", "rebuild", "release", "mail-import", "regress", "demo"]
)
def test_commands_have_real_handlers(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    """实际解析命令，不允许以“未安装”占位命令替代业务实现。"""
    from javmem.interfaces.commands.cli import main

    with pytest.raises(SystemExit) as stop:
        main([command, "--help"])
    assert stop.value.code == 0
    help_text = capsys.readouterr().out
    assert command in help_text and "没装" not in help_text
