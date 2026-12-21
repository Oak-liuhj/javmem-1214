"""两半（D314 ③，H3.23 减肥）：src/javmem 是正式库装的那份，extra/src/javmem 是额外那一份（离线工具、正式库用不上的几样）。

钉住接法：找得到标记 javmem_extra 才接，只接和正在跑的这份 src 同一个检出里的那一半；没接上时 import 不到、命令说“没装”；
两半不许有同名的模块（主包那份会把另一份盖住）；额外那一半的顶上不许有 javmem/__init__.py（有了它会顶掉正式那一半）。
子进程用 -S、PYTHONPATH 自己给（和 tests/test_main_only.py 一样），不受开发机 .venv 里的 .pth 影响。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

import javmem
from javmem import cli

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
EXTRA_SRC = REPO / "extra" / "src"
SITE = sysconfig.get_paths()["purelib"]

JOINED = r"""
import json, javmem
try:
    import javmem.extra_commands as commands
    where = commands.__file__
except ModuleNotFoundError as error:
    where = f"缺：{error.name}"
from javmem import cli
print(json.dumps({"extra": javmem.EXTRA, "where": where, "path": list(javmem.__path__),
                  "registered": sorted(getattr(commands, "REGISTER", {})) if not where.startswith("缺") else None,
                  "table": sorted(cli.EXTRA_COMMANDS)}, ensure_ascii=False))
"""


def run_with(paths: list[Path], code: str, cwd: Path = REPO) -> dict[str, object]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    env.update(PYTHONPATH=os.pathsep.join([*map(str, paths), SITE]), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-S", "-X", "utf8", "-c", code], env=env, cwd=str(cwd), capture_output=True,
                          encoding="utf-8", errors="replace", check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def same(one: object, other: Path) -> bool:
    return os.path.normcase(os.path.abspath(str(one))) == os.path.normcase(os.path.abspath(str(other)))


# ---------- 接法 ----------


def test_without_the_marker_the_extra_half_stays_out() -> None:
    found = run_with([SRC], JOINED)
    assert found["extra"] is None
    assert found["where"] == "缺：javmem.extra_commands"
    assert [same(path, SRC / "javmem") for path in found["path"]] == [True]  # type: ignore[union-attr]


def test_with_the_marker_the_half_of_this_checkout_joins() -> None:
    found = run_with([SRC, EXTRA_SRC], JOINED)
    assert same(found["extra"], EXTRA_SRC)
    assert same(found["where"], EXTRA_SRC / "javmem" / "extra_commands.py")
    assert [same(path, want) for path, want in zip(found["path"], [SRC / "javmem", EXTRA_SRC / "javmem"])] == [True, True]  # type: ignore[arg-type]
    assert found["registered"] == found["table"]  # 两边的命令名一模一样


def test_only_the_half_next_to_the_running_src_joins(tmp_path: Path) -> None:
    """跑的是 a 检出的 src、标记从 b 检出来：接上的是 a 旁边那一半，b 的不混进来；哪个检出都没标记就都不接。"""
    for checkout in ("a", "b"):
        (tmp_path / checkout / "src" / "javmem").mkdir(parents=True)
        shutil.copy(SRC / "javmem" / "__init__.py", tmp_path / checkout / "src" / "javmem" / "__init__.py")
        half = tmp_path / checkout / "extra" / "src" / "javmem"
        half.mkdir(parents=True)
        (half / f"only_{checkout}.py").write_text(f"WHO = {checkout!r}\n", encoding="utf-8")
    (tmp_path / "b" / "extra" / "src" / "javmem_extra.py").write_text('"""标记"""\n', encoding="utf-8")
    code = r"""
import importlib, json, javmem
got = {}
for name in ("only_a", "only_b"):
    try:
        got[name] = importlib.import_module("javmem." + name).WHO
    except ModuleNotFoundError:
        got[name] = None
print(json.dumps({"extra": javmem.EXTRA, "got": got}))
"""
    found = run_with([tmp_path / "a" / "src", tmp_path / "b" / "extra" / "src"], code, cwd=tmp_path)
    assert same(found["extra"], tmp_path / "a" / "extra" / "src")
    assert found["got"] == {"only_a": "a", "only_b": None}
    alone = run_with([tmp_path / "a" / "src"], code, cwd=tmp_path)
    assert alone == {"extra": None, "got": {"only_a": None, "only_b": None}}


# ---------- 两半的样子 ----------


def modules_of(root: Path) -> set[str]:
    return {path.relative_to(root).as_posix() for path in root.rglob("*.py") if "__pycache__" not in path.parts}


def test_the_extra_half_has_no_package_init_on_top() -> None:
    assert (EXTRA_SRC / "javmem_extra.py").is_file()
    assert not (EXTRA_SRC / "javmem" / "__init__.py").exists()


def test_no_module_lives_in_both_halves() -> None:
    main, extra = modules_of(SRC / "javmem"), modules_of(EXTRA_SRC / "javmem")
    assert extra  # 找对了目录
    assert main & extra == set()


# ---------- 几个小件 ----------


def test_extend_joins_the_same_folder_of_the_extra_half(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "javmem" / "pipeline").mkdir(parents=True)
    path = ["主包那一份"]
    monkeypatch.setattr(javmem, "EXTRA", None)
    javmem.extend(path, "javmem.pipeline")
    assert path == ["主包那一份"]
    monkeypatch.setattr(javmem, "EXTRA", str(tmp_path))
    javmem.extend(path, "javmem.pipeline")
    javmem.extend(path, "javmem.pipeline")  # 接过的不再接
    javmem.extend(path, "javmem.soft")  # 额外那一半里没有这个目录
    assert path == ["主包那一份", os.path.join(str(tmp_path), "javmem", "pipeline")]


def test_extra_missing_owns_up_only_to_the_extra_half(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> ModuleNotFoundError:
        return ModuleNotFoundError(f"No module named {name!r}", name=name)

    monkeypatch.setattr(javmem, "EXTRA", None)
    assert javmem.extra_missing(missing("javmem.regress"), "javmem.regress")
    assert javmem.extra_missing(missing("javmem.regress.run"), "javmem.scoring", "javmem.regress")
    assert not javmem.extra_missing(missing("javmem.regressions"), "javmem.regress")  # 只是名字开头一样
    assert not javmem.extra_missing(missing("graphiti_core"), "javmem.side")  # 额外那一半自己缺东西
    assert not javmem.extra_missing(ImportError("cannot import name 'x'"), "javmem.regress")
    monkeypatch.setattr(javmem, "EXTRA", "接上了")
    assert not javmem.extra_missing(missing("javmem.regress"), "javmem.regress")  # 接上了还缺，是真毛病


def test_children_get_the_extra_half_on_their_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(javmem, "EXTRA", None)
    assert [same(path, SRC) for path in javmem.code_paths()] == [True]
    monkeypatch.setattr(javmem, "EXTRA", str(EXTRA_SRC))
    assert javmem.code_paths()[1:] == [str(EXTRA_SRC)] and same(javmem.code_paths()[0], SRC)


# ---------- 命令行：没装时的占位 ----------


def test_a_command_of_the_extra_half_says_it_is_not_installed(monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(javmem, "EXTRA", None)
    monkeypatch.setattr(cli, "EXTRA_COMMANDS", {"try-out": "编的一条命令"})
    assert cli.main(["try-out", "--anything", "x"]) == cli.EXIT_CONFIG
    said = capsys.readouterr()
    assert "javmem try-out（编的一条命令）在额外那一份里，这里没装" in said.err and said.out == ""
    assert cli.main(["try-out", "--help"]) == cli.EXIT_CONFIG  # 占位不出帮助，照样说没装
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "编的一条命令（在额外那一份里，这里没装）" in capsys.readouterr().out


def test_the_placeholder_takes_any_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(javmem, "EXTRA", None)
    monkeypatch.setattr(cli, "EXTRA_COMMANDS", {"try-out": "编的一条命令"})
    args = cli.build_parser().parse_args(["try-out", "build", "--suite", "某个文件", "-x"])
    assert args.func is cli._cmd_not_installed and args.rest == ["build", "--suite", "某个文件", "-x"]
    assert isinstance(cli.build_parser(), argparse.ArgumentParser)


def test_versions_leaves_the_extra_marker_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """开发机装了标记、正式库没装：版本基准的“包”那一节不列它，两边就不会差一行。"""
    from javmem import versions

    class Dist:
        def __init__(self, name: str, version: str) -> None:
            self.metadata = {"Name": name}
            self.version = version

    found = [Dist("javmem", "0.1.0"), Dist("javmem_extra", "0.1.0"), Dist("PyYAML", "6.0.3")]
    monkeypatch.setattr(versions.metadata, "distributions", lambda: found)
    assert versions.packages() == {"pyyaml": "6.0.3"}


# ---------- 审阅块 0 提的（D331） ----------


def test_every_shared_folder_joins_its_extra_half() -> None:
    """额外那一半里和主包同名的子目录（javmem.pipeline 这一类），主包那边的 __init__ 要写 extend(__path__, __name__)，不然接不上。"""
    missing = []
    for folder in sorted(path for path in (EXTRA_SRC / "javmem").rglob("*") if path.is_dir() and path.name != "__pycache__"):
        init = SRC / "javmem" / folder.relative_to(EXTRA_SRC / "javmem") / "__init__.py"
        if init.is_file() and "extend(__path__, __name__)" not in init.read_text(encoding="utf-8"):
            missing.append(folder.relative_to(EXTRA_SRC).as_posix())
    assert missing == []


def test_a_finder_that_breaks_counts_as_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """别的包装进来的找法、路径上的坏目录，找标记时出了错：当没装，import javmem 不跟着坏。"""

    class Broken:
        def find_spec(self, name: str, path: object = None, target: object = None) -> None:
            if name == javmem.MARKER:
                raise OSError("编的坏目录")
            return None

    monkeypatch.setattr(sys, "meta_path", [Broken(), *sys.meta_path])
    assert javmem._marker_found() is False


def test_the_placeholder_says_how_to_join_and_needs_no_settings(monkeypatch: pytest.MonkeyPatch,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    """占位的那句话说清两种接法；配置坏了也照样说没装（不先读配置）。"""
    monkeypatch.setattr(javmem, "EXTRA", None)
    monkeypatch.setattr(cli, "EXTRA_COMMANDS", {"try-out": "编的一条命令"})
    monkeypatch.setenv("JAVMEM_TIMEZONE", "编的坏时区")
    with pytest.raises(Exception):  # 配置真的坏了：别的命令读配置就报错
        cli.Settings.from_env()
    assert cli.main(["try-out"]) == cli.EXIT_CONFIG
    said = capsys.readouterr().err
    assert "在额外那一份里，这里没装" in said
    assert "pip install -e extra" in said and "PYTHONPATH 带上 extra/src" in said


# ---------- 审阅块 1 提的：帮助里的先后 ----------

# 搬以前（24611ef）命令表的先后（outward 是 D387 ① 新加的，挂在 share 后面）。搬走的命令挂回原来的位置（cli.build_parser 里的 put_back）：帮助、用法那一行一条不挪
BEFORE = ["version", "versions", "regress", "backup", "restore-check", "rebuild", "release", "cycle", "schedule", "sources",
          "drill", "demo", "gold", "selfcheck", "quiz", "init", "intake", "patrol", "raw-search", "serve", "query",
          "convert-1.2", "mail-import", "windows", "extract", "verify", "write", "retract", "withdraw", "purge", "freeze", "share",
          "outward", "review", "audit", "entities", "export-facts", "score", "soft", "side", "graph"]


def _command_table(parser: argparse.ArgumentParser) -> tuple[list[str], list[str]]:
    (table,) = [action for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
    return list(table.choices), [action.dest for action in table._choices_actions]


@pytest.mark.parametrize("joined", [True, False], ids=["接上了", "没接上"])
def test_moved_commands_keep_their_place_in_the_help(monkeypatch: pytest.MonkeyPatch, joined: bool) -> None:
    if joined and javmem.EXTRA is None:
        pytest.skip("这个进程没接上额外那一半")
    if not joined:
        monkeypatch.setattr(javmem, "EXTRA", None)
    names, listed = _command_table(cli.build_parser())
    assert names == BEFORE  # 用法那一行 {version,versions,regress,...}
    assert listed == BEFORE  # 帮助里一条一行


def test_a_moved_command_without_a_place_goes_last(monkeypatch: pytest.MonkeyPatch) -> None:
    """EXTRA_COMMANDS 里新加了、build_parser 里还没 put_back 的：照样挂上，放在最后（上面那条测试会红，提醒排位置）。"""
    monkeypatch.setattr(javmem, "EXTRA", None)
    monkeypatch.setattr(cli, "EXTRA_COMMANDS", {**cli.EXTRA_COMMANDS, "try-out": "编的一条命令"})
    names, listed = _command_table(cli.build_parser())
    assert names == [*BEFORE, "try-out"] and listed == names
