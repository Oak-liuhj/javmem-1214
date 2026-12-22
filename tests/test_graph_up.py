"""登录时起主图：javmem graph up（D248）。假的 Docker、假的钟、假的“连图核标记”，不起真容器、不连真图。"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from helpers import REPO_ROOT, World

from javmem.application.operations.graph_up import DockerResult, read_compose, run_up
from javmem.infrastructure.graph.config import GraphTarget
from javmem.interfaces.commands.cli import main

COMPOSE = REPO_ROOT / "deploy" / "graph-neo4j" / "compose.yaml"
TEST_COMPOSE = REPO_ROOT / "deploy" / "graph-test-neo4j" / "compose.yaml"
TARGET = GraphTarget("prod", "bolt://127.0.0.1:7688", "neo4j")
CONTAINER = "javmem-graph-neo4j"


class FakeDocker:
    def __init__(self, *, info: Sequence[int] = (0,), inspect: Sequence[tuple[bool | None, list[str]]] = ((None, []),),
                 compose: int = 0) -> None:
        self.info = list(info)
        self.inspect = list(inspect)
        self.compose = compose
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, args: Sequence[str], env: Mapping[str, str], timeout: float) -> DockerResult:
        args = list(args)
        self.calls.append((args, dict(env)))
        if args[0] == "info":
            code = self.info.pop(0) if len(self.info) > 1 else self.info[0]
            return DockerResult(code, "27.0.3" if code == 0 else "", "" if code == 0 else "cannot connect")
        if args[0] == "inspect":
            entry = self.inspect.pop(0) if len(self.inspect) > 1 else self.inspect[0]
            if isinstance(entry, DockerResult):  # 问不出来（不是“没有这个容器”）
                return entry
            running, mounts = entry
            if running is None:
                return DockerResult(1, "", "No such object")
            import json

            return DockerResult(0, f"{str(running).lower()}|{json.dumps([{'Source': one} for one in mounts])}", "")
        if args[0] == "compose":
            return DockerResult(self.compose, "", "" if self.compose == 0 else "image not found locally")
        raise AssertionError(args)

    def compose_calls(self) -> list[list[str]]:
        return [args for args, _ in self.calls if args[0] == "compose"]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def graph_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "graph prod"
    monkeypatch.setenv("JAVMEM_GRAPH_NEO4J_DATA", str(path))
    monkeypatch.setenv("JAVMEM_LLM_API_KEY", "made-up-key-for-test")
    return path


def up(docker: FakeDocker, *, desktop: Path | None = None, wait: float = 600.0, checks: Sequence[int] = (0,),
       ports: Sequence[bool] = (True,), compose: Path = COMPOSE) -> tuple[int, list[str], list[Path], Clock]:
    clock = Clock()
    opened: list[Path] = []
    checks_left, ports_left = list(checks), list(ports)
    said: list[str] = []
    args = argparse.Namespace(library="prod", compose=str(compose), docker_desktop=str(desktop) if desktop else None,
                              wait=wait)
    code = run_up(args, None, TARGET, said.append, docker=docker, sleep=clock.sleep, clock=clock,  # type: ignore[arg-type]
                  opener=opened.append, port_open=lambda host, port: ports_left.pop(0) if len(ports_left) > 1 else ports_left[0],
                  checker=lambda target, settings: checks_left.pop(0) if len(checks_left) > 1 else checks_left[0])
    return code, said, opened, clock


def test_read_compose_finds_container_and_data_variable() -> None:
    assert read_compose(COMPOSE) == ("javmem-graph-neo4j", "JAVMEM_GRAPH_NEO4J_DATA")
    assert read_compose(TEST_COMPOSE) == ("javmem-graph-test-neo4j", "JAVMEM_GRAPH_TEST_NEO4J_DATA")


def test_already_running_with_our_folder_does_nothing(graph_dir: Path) -> None:
    docker = FakeDocker(inspect=[(True, [str(graph_dir / "data"), str(graph_dir / "logs")])])
    code, said, opened, _ = up(docker)
    assert code == 0 and docker.compose_calls() == [] and opened == []
    assert any("已经开着" in line for line in said)


def test_docker_not_up_opens_desktop_then_starts_container(graph_dir: Path, tmp_path: Path) -> None:
    desktop = tmp_path / "Docker Desktop.exe"
    desktop.write_text("", encoding="utf-8")
    docker = FakeDocker(info=[1, 1, 0], inspect=[(False, [str(tmp_path / "old" / "data")]), (True, [str(graph_dir / "data")])])
    code, said, opened, clock = up(docker, desktop=desktop)
    assert code == 0, said
    assert opened == [desktop]  # 只开一回
    assert docker.compose_calls() == [["compose", "-f", str(COMPOSE), "up", "-d"]]
    env = next(env for args, env in docker.calls if args[0] == "compose")
    assert env["JAVMEM_GRAPH_NEO4J_DATA"] == str(graph_dir)
    assert [name for name in env if name.startswith("JAVMEM_")] == ["JAVMEM_GRAPH_NEO4J_DATA"]  # 密钥不给 docker
    assert clock.slept == [5.0, 5.0]


def test_docker_never_up_gives_up_at_the_deadline(graph_dir: Path, tmp_path: Path) -> None:
    desktop = tmp_path / "Docker Desktop.exe"
    desktop.write_text("", encoding="utf-8")
    code, said, opened, clock = up(FakeDocker(info=[1]), desktop=desktop, wait=30)
    assert code == 4 and opened == [desktop]
    assert clock.now >= 30 and any("Docker 也没回话" in line for line in said)


def test_without_desktop_it_only_waits(graph_dir: Path) -> None:
    code, _, opened, _ = up(FakeDocker(info=[1]), wait=10)
    assert code == 4 and opened == []


def test_someone_elses_running_container_is_left_alone(graph_dir: Path, tmp_path: Path) -> None:
    docker = FakeDocker(inspect=[(True, [str(tmp_path / "testdata" / "data")])])
    code, said, _, _ = up(docker)
    assert code == 2 and docker.compose_calls() == []
    assert any("不去动它" in line for line in said)


def test_compose_failure_and_wrong_mount(graph_dir: Path, tmp_path: Path) -> None:
    code, said, _, _ = up(FakeDocker(inspect=[(None, [])], compose=1))
    assert code == 4 and any("docker compose up 没成" in line for line in said)
    code, said, _, _ = up(FakeDocker(inspect=[(None, []), (True, [str(tmp_path / "elsewhere" / "data")])]))
    assert code == 2 and any("挂的却不是" in line for line in said)


@pytest.mark.parametrize("checks, expect", [((0,), 0), ((1,), 1), ((2,), 2), ((4, 4, 0), 0)])
def test_marker_check_results(graph_dir: Path, checks: Sequence[int], expect: int) -> None:
    docker = FakeDocker(inspect=[(True, [str(graph_dir / "data")])])
    code, _, _, _ = up(docker, checks=checks, ports=(False, False, True))
    assert code == expect


def test_port_never_opens(graph_dir: Path) -> None:
    docker = FakeDocker(inspect=[(True, [str(graph_dir / "data")])])
    code, said, _, _ = up(docker, ports=(False,), wait=20)
    assert code == 4 and any("一直不通" in line for line in said)


def test_settings_problems(graph_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code, said, _, _ = up(FakeDocker(), compose=tmp_path / "missing.yaml")
    assert code == 2 and any("找不到" in line for line in said)
    monkeypatch.delenv("JAVMEM_GRAPH_NEO4J_DATA")
    docker = FakeDocker()
    code, said, _, _ = up(docker)
    assert code == 2 and docker.calls == [] and any("要设 JAVMEM_GRAPH_NEO4J_DATA" in line for line in said)


def test_command_is_wired(world: object, tmp_path: Path) -> None:
    assert main(["graph", "up", "--library", "prod", "--compose", str(tmp_path / "missing.yaml")]) == 2


# ---------- 只读审阅以后补的 ----------


def test_inspect_trouble_is_not_taken_as_no_container(graph_dir: Path) -> None:
    trouble = DockerResult(1, "", "permission denied while trying to connect to the docker API")
    docker = FakeDocker(inspect=[trouble])
    code, said, _, _ = up(docker)
    assert code == 4 and docker.compose_calls() == []  # 不 compose up：免得把正开着的别人的容器重建了
    assert any("问不出" in line for line in said)


def test_test_library_graph_is_left_to_regress_and_drills(graph_dir: Path, tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_GRAPH_TEST_NEO4J_DATA", str(tmp_path / "graph test"))  # 设齐了也不起：测试图归回归、演练
    args = argparse.Namespace(library="test", compose=str(TEST_COMPOSE), docker_desktop=None, wait=60.0)
    docker = FakeDocker()
    said: list[str] = []
    assert run_up(args, None, GraphTarget("test", "bolt://127.0.0.1:7689", "neo4j"), said.append,  # type: ignore[arg-type]
                  docker=docker) == 2
    assert docker.calls == []


def test_neo4j_still_starting_is_waited_for(world: World) -> None:
    """端口通了、库还没好（TransientError 这一类）：当连不上（4），到点之前接着等；不抛出来。
    假的图用 make_graph 传进去：不传就是真连，pytest 正跑着一概不跑（m29 审阅低 6）。"""
    neo4j_errors = pytest.importorskip("neo4j.exceptions")
    from javmem.application.graph.sync import enable
    from javmem.application.operations.graph_up import check_graph
    from javmem.infrastructure.storage.ledger import open_ledger

    conn = open_ledger(world.settings.library("prod"))
    try:
        enable(conn, "made-up-marker")
    finally:
        conn.close()

    class Starting:
        def __init__(self, target: GraphTarget, *, timeout: float | None = None) -> None:
            self.timeout = timeout

        def connect(self) -> None:
            raise neo4j_errors.TransientError("Neo.TransientError.Database.DatabaseUnavailable")

        def close(self) -> None:
            pass

    target = GraphTarget("prod", "bolt://127.0.0.1:7688", "neo4j", "made-up-password-1")
    assert check_graph(target, world.settings, make_graph=Starting) == 4
