"""正式库只用登记过的提示词（D244 ③；部署时定了在代码里挡）。

- 库是 prod 的 extract、verify、write、cycle，配了 JAVMEM_L3_PROMPT_FILE（包外面的文件）：配置错误（退出码 2），
  什么都不动，文件也不读；cycle 连前面的程序、收件都不跑、不拿锁；
- 测试库照旧能用包外面的文件（loop 在那里试候选，tests/test_l3_prompt_file.py 那一整圈就在测试库上）；
- 不配那个文件：正式库和以前一样。

全用假模型、假向量，包里的话、提示词正文都是编的。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from helpers import World, build_packet
from test_cycle import NOW, Stages, make_args, ok_extract, ok_write

from javmem.application.extraction import extract
from javmem.application.extraction.extract import prompt_for, prompt_from_env
from javmem.application.operations.cycle import run_cycle
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError

HEADER = "---\nformat: javmem-l3-prompt/1\npre_a: false\nrelations: 6\n---\n"
BODY = "你是编出来的抽取器，只在测试里用。\n\n## 规矩\n\n- 每一行带数字的话抽一条事实。\n"
PACKET_BODY = "## 原话 · 10:30–10:31\n- [10:30] 我：西边小仓里那台 K5 推车换了 6 个新轮子。\n- [10:31] desk-bot：记下了。\n"
REFUSED = "正式库只用登记过的提示词"


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """读过的文件提示词记在进程里：每个测试从空的开始。"""
    monkeypatch.setattr(extract, "_FILE_PROMPTS", {})


def candidate(tmp_path: Path) -> Path:
    path = tmp_path / "候选.md"
    path.write_bytes((HEADER + BODY).encode("utf-8"))
    return path


def stored_prompts(world: World) -> dict[str, int]:
    path = world.data / "l3" / "l3.db"
    if not path.exists():
        return {}
    with sqlite3.connect(path) as conn:
        return dict(conn.execute("SELECT prompt_version, count(*) FROM results GROUP BY 1").fetchall())


def test_prompt_for_refuses_a_file_on_the_prod_library_only(tmp_path: Path) -> None:
    path = candidate(tmp_path)
    with pytest.raises(ConfigError, match=REFUSED):
        prompt_for("prod", {"JAVMEM_L3_PROMPT_FILE": str(path)})
    with pytest.raises(ConfigError, match=REFUSED):  # 和登记过的一起配也一样先挡
        prompt_for("prod", {"JAVMEM_L3_PROMPT_FILE": str(path), "JAVMEM_L3_PROMPT": "l3-v20"})
    with pytest.raises(ConfigError, match=REFUSED):  # 文件不在也是这一句：根本不去读
        prompt_for("prod", {"JAVMEM_L3_PROMPT_FILE": str(tmp_path / "没有这个.md")})
    assert extract._FILE_PROMPTS == {}  # 一个都没读、没登记
    assert prompt_for("test", {"JAVMEM_L3_PROMPT_FILE": str(path)}) == extract.read_prompt_file(path).name
    for setting in ({}, {"JAVMEM_L3_PROMPT": "l3-v20"}, {"JAVMEM_L3_PROMPT_FILE": "  "}):  # 不配：和以前一样
        assert prompt_for("prod", setting) == prompt_from_env(setting)
        assert prompt_for("test", setting) == prompt_from_env(setting)


def test_prod_extract_verify_write_refuse_and_touch_nothing(world: World, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    world.drop("inbox/desk-bot", build_packet(body=PACKET_BODY))
    world.intake()
    queued = [tuple(row) for row in world.rows("SELECT packet_id, state FROM packets")]
    capsys.readouterr()
    monkeypatch.setenv("JAVMEM_L3_PROMPT_FILE", str(candidate(tmp_path)))
    for argv in (["extract", "--library", "prod", "--fake"], ["extract", "--library", "prod", "--dry-run"],
                 ["verify", "--library", "prod", "--fake"], ["write", "--library", "prod", "--fake", "--fake-embeddings"]):
        assert main(argv) == 2, argv
        said = capsys.readouterr()
        assert REFUSED in said.err and "JAVMEM_L3_PROMPT_FILE" in said.err and said.out == ""
    assert stored_prompts(world) == {} and extract._FILE_PROMPTS == {}
    assert [tuple(row) for row in world.rows("SELECT packet_id, state FROM packets")] == queued
    assert world.rows("SELECT count(*) AS n FROM fact_claims")[0]["n"] == 0

    monkeypatch.delenv("JAVMEM_L3_PROMPT_FILE")  # 去掉以后照常
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v20")
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    assert stored_prompts(world) == {"l3-v20": 1}
    written = {row["by"].split(" ")[0] for row in world.rows("SELECT extracted_by AS by FROM fact_claims")}
    assert written == {"l3-v20"}


def test_prod_round_refuses_before_anything_runs(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = world.at(NOW).settings
    monkeypatch.setenv("JAVMEM_L3_PROMPT_FILE", str(candidate(tmp_path)))
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    with pytest.raises(ConfigError, match=REFUSED):
        run_cycle(make_args(), settings, out=lambda _: None, runner=stages)
    assert stages.calls == []  # 前面的程序、收件、抽取、写账一样都没跑
    assert not (world.data / ".cycle.lock").exists()

    test_round = Stages(extract=(0, ok_extract()), write=(0, ok_write()))  # 测试库的一轮照旧认那个文件
    assert run_cycle(make_args(library="test"), settings, out=lambda _: None, runner=test_round) == 0
    assert test_round.names()[0] == "intake" and "extract" in test_round.names()


def test_prod_round_from_the_command_line_says_it_plainly(world: World, tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    marker = tmp_path / "跑过了.txt"
    before = tmp_path / "before.py"
    before.write_text(f"from pathlib import Path\nPath(r'{marker}').write_text('x')\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_L3_PROMPT_FILE", str(candidate(tmp_path)))
    code = main(["cycle", "--library", "prod", "--budget", "1000", "--before", str(before)])
    assert code == 2 and REFUSED in capsys.readouterr().err
    assert not marker.exists() and not (world.data / ".cycle.lock").exists()
