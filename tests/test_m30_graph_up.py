"""m30 复核低 2（子修的）：graph up 认正式图那一份 compose，核的只是 services 底下那一个服务。compose 顶上写了 include，
或者服务写了 extends、带着 file，带进来、接过来的那一份核不到（docker compose up 会把带进来的服务一起起）：读到这两样就拒，
报 2，docker 命令一个都不跑；读单子（javmem schedule install）调的也是 read_prod_compose，也一样拒。

假 docker、假的钟、假的核标记，真跑 docker、打开 Docker Desktop、连图一次都不碰。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_graph_up import COMPOSE, TEST_COMPOSE, graph_dir, up  # noqa: F401
from test_m29_graph_up import ComposeDocker

from javmem.application.operations import graph_up as graph_up
from javmem.shared.runtime.config import ConfigError


def crafted(tmp_path: Path, which: str) -> Path:
    """照正式图那一份抄一份，容器名、图目录的变量都没改，另加了 include，或者 extends 带着 file（照复现 n2 那样）。"""
    prod = COMPOSE.read_text(encoding="utf-8")
    if which == "include":
        text = "include:" + "\n" + f"  - '{TEST_COMPOSE}'\n" + prod
    else:
        extends = f"    extends:\n      file: '{TEST_COMPOSE}'\n      service: neo4j\n"
        text = prod.replace("services:\n  neo4j:\n", "services:\n  neo4j:\n" + extends)
        assert text != prod
    path = tmp_path / which / "compose.yaml"
    path.parent.mkdir(parents=True)
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.mark.parametrize("which", ["include", "extends"])
def test_n2_compose_pulling_in_another_file_is_refused(which: str, graph_dir: Path, tmp_path: Path,  # noqa: F811
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_GRAPH_TEST_NEO4J_DATA", str(tmp_path / "test graph"))  # 回归、演练本来就设着
    docker = ComposeDocker()
    code, said, opened, _ = up(docker, compose=crafted(tmp_path, which))  # type: ignore[arg-type]
    assert (code, docker.calls, opened) == (2, [], []), said
    assert any(which in line and "核不到" in line for line in said), said


@pytest.mark.parametrize("which", ["include", "extends"])
def test_n2_read_prod_compose_refuses_it(which: str, tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=which):
        graph_up.read_prod_compose(crafted(tmp_path, which))
    assert graph_up.read_prod_compose(COMPOSE) == ("javmem-graph-neo4j", "JAVMEM_GRAPH_NEO4J_DATA")  # 正式图那一份照旧认


def test_n2_anchors_and_extension_fields_are_still_fine(tmp_path: Path) -> None:
    """同一个文件里的写法（x- 开头的段、锚点和合并）带不进别的文件：照旧认，只核容器名、变量。"""
    text = COMPOSE.read_text(encoding="utf-8").replace("services:\n  neo4j:\n", "x-base: &base\n  restart: 'no'\n"
                                                       "services:\n  neo4j:\n    <<: *base\n")
    assert text != COMPOSE.read_text(encoding="utf-8")
    path = tmp_path / "compose.yaml"
    path.write_bytes(text.encode("utf-8"))
    assert graph_up.read_prod_compose(path) == ("javmem-graph-neo4j", "JAVMEM_GRAPH_NEO4J_DATA")


@pytest.mark.parametrize("which", ["include", "extends"])
def test_n2_plan_refuses_it_too(which: str, tmp_path: Path) -> None:
    """读单子时调的也是 read_prod_compose：装的时候就报设置错误。"""
    from javmem.application.operations.schedule.plan import parse_plan

    launcher = tmp_path / "javmem-run.ps1"
    launcher.write_bytes(b"# made-up launcher\n")
    compose = crafted(tmp_path, which)
    text = f"launcher: '{launcher}'\ntasks:\n  graph-up: {{at: logon, compose: '{compose}'}}\n"
    with pytest.raises(ConfigError, match=f"tasks.graph-up.compose.*{which}"):
        parse_plan(text)
