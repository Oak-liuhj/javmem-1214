"""m29 只读审阅以后补的（graph up）：中等 1、低 6、低 12。

假 docker、假的钟、假的核标记；真跑 docker、打开 Docker Desktop、连图一次都不碰。新加的名字都从模块上取
（`graph_up.某某`），没修的代码上跑也只是那几条红，不会整个文件导入不了。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import types
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from helpers import REPO_ROOT, World
from test_graph_up import COMPOSE, CONTAINER, TARGET, TEST_COMPOSE, Clock, FakeDocker, graph_dir, up  # noqa: F401

from javmem.application.operations import graph_up as graph_up
from javmem.application.operations.graph_up import DockerResult, read_compose, run_up
from javmem.infrastructure.graph.config import GraphTarget
from javmem.shared.runtime.config import ConfigError, Settings

SIDE_COMPOSE = REPO_ROOT / "deploy" / "side-neo4j" / "compose.yaml"
OTHER_COMPOSE = """\
name: made-up-shop
services:
  db:
    image: made-up/shop-db:41
    container_name: made-up-shop-db
    volumes:
      - ${MADEUP_SHOP_DATA:?set it}/db:/var/lib/db
"""


class ComposeDocker:
    """照 compose 起停容器的假 docker：记着调了什么，不起真容器。

    - `compose -f 文件 up -d`：文件里那个容器开着，挂的是 compose 要的那个变量指的目录（data、logs）。
    - `compose -f 文件 stop`：那个容器停着（还在）。
    - `inspect`：带 `--type container` 只问容器；不带的，同名的卷也会被问到，模板读不出 `.State`（照真 docker 那样回）。
    """

    def __init__(self, *, running: Mapping[str, Sequence[str]] | None = None, volumes: Sequence[str] = (),
                 stop_code: int = 0) -> None:
        self.mounts: dict[str, list[str]] = {name: list(paths) for name, paths in (running or {}).items()}
        self.up: set[str] = set(self.mounts)
        self.volumes = set(volumes)
        self.stop_code = stop_code
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str], env: Mapping[str, str], timeout: float) -> DockerResult:
        args = list(args)
        self.calls.append(args)
        if args[0] == "info":
            return DockerResult(0, "27.0.3", "")
        if args[0] == "inspect":
            name = args[-1]
            only_containers = "--type" in args and args[args.index("--type") + 1] == "container"
            if name in self.mounts:
                state = "true" if name in self.up else "false"
                return DockerResult(0, f"{state}|{json.dumps([{'Source': one} for one in self.mounts[name]])}", "")
            if name in self.volumes and not only_containers:
                return DockerResult(1, "", 'template: :1:8: executing "" at <.State.Running>: map has no entry for key "State"')
            return DockerResult(1, "", f"Error: No such {'container' if only_containers else 'object'}: {name}")
        if args[:2] == ["compose", "-f"]:
            container, var = read_compose(Path(args[2]))
            if args[3:] == ["up", "-d"]:
                folder = Path(env[var])
                self.mounts[container] = [str(folder / "data"), str(folder / "logs")]
                self.up.add(container)
                return DockerResult(0, "", "")
            if args[3:] == ["stop"]:
                if self.stop_code:
                    return DockerResult(self.stop_code, "", "made-up: cannot stop it now")
                self.up.discard(container)
                return DockerResult(0, "", "")
        raise AssertionError(args)

    def compose_calls(self) -> list[list[str]]:
        return [args[3:] for args in self.calls if args[0] == "compose"]


def run_with(docker: Callable[..., DockerResult], checker: Callable[[GraphTarget, Settings], int], *,
             ports: Sequence[bool] = (True,), wait: float = 600.0) -> tuple[int, list[str]]:
    """和 test_graph_up 那个 up() 一样，只是核标记那一步自己给（要它抛错）。"""
    clock = Clock()
    said: list[str] = []
    ports_left = list(ports)
    args = argparse.Namespace(library="prod", compose=str(COMPOSE), docker_desktop=None, wait=wait)
    code = run_up(args, None, TARGET, said.append, docker=docker, sleep=clock.sleep, clock=clock,  # type: ignore[arg-type]
                  opener=lambda path: None,
                  port_open=lambda host, port: ports_left.pop(0) if len(ports_left) > 1 else ports_left[0],
                  checker=checker)
    return code, said


# ---------- 中等 1：只认正式图那一份 compose ----------


def _wrong_compose(which: str, tmp_path: Path) -> Path:
    if which == "test-graph":
        return TEST_COMPOSE
    if which == "side-graph":
        return SIDE_COMPOSE
    path = tmp_path / which / "compose.yaml"
    path.parent.mkdir(parents=True)
    prod = COMPOSE.read_text(encoding="utf-8")
    text = {
        "other-project": OTHER_COMPOSE,
        "test-container-name": prod.replace("container_name: javmem-graph-neo4j", "container_name: javmem-graph-test-neo4j"),
        "test-data-variable": prod.replace("JAVMEM_GRAPH_NEO4J_DATA", "JAVMEM_GRAPH_TEST_NEO4J_DATA"),
    }[which]
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.mark.parametrize("which", ["test-graph", "side-graph", "other-project", "test-container-name",
                                   "test-data-variable"])
def test_only_the_main_graph_compose_is_started(which: str, graph_dir: Path, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """中等 1：--compose 抄成测试图、体检库、别的项目那一份（或者容器名、图目录的变量只对一半），报 2，一个 docker 命令都不跑。
    那几个变量都设着（回归、演练本来就设着）：没修的会照着它去起测试图（复现 r1）。"""
    for name in ("JAVMEM_GRAPH_TEST_NEO4J_DATA", "JAVMEM_SIDE_NEO4J_DATA", "MADEUP_SHOP_DATA"):
        monkeypatch.setenv(name, str(tmp_path / "folders" / name.lower()))
    docker = ComposeDocker()
    code, said, opened, _ = up(docker, compose=_wrong_compose(which, tmp_path))  # type: ignore[arg-type]
    assert (code, docker.calls, opened) == (2, [], []), said
    assert any("不是正式图那一份" in line for line in said), said


def test_read_prod_compose_is_the_one_check(tmp_path: Path) -> None:
    """中等 1：认“是不是正式图那一份”只有一处（读单子时也能照它核）：正式图的认，别的报设置错误。"""
    assert graph_up.read_prod_compose(COMPOSE) == ("javmem-graph-neo4j", "JAVMEM_GRAPH_NEO4J_DATA")
    for path in (TEST_COMPOSE, SIDE_COMPOSE, _wrong_compose("test-data-variable", tmp_path)):
        with pytest.raises(ConfigError, match="不是正式图那一份"):
            graph_up.read_prod_compose(path)


# ---------- 低 6：真的那几层，pytest 正跑着一概不跑 ----------


@pytest.mark.parametrize("layer", ["docker", "desktop", "graph"])
def test_real_layers_refuse_inside_pytest(layer: str, world: World, tmp_path: Path,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """低 6：真跑 docker（real_docker）、打开 Docker Desktop（start_desktop）、连图（check_graph）三处，pytest 正跑着一概
    不跑，抛出来让那条测试当场出错（不归成 2、4 这样的退出码）。先把起子进程、NeoGraph 换成只记账的：没修的代码走到它们
    也碰不到真的。"""
    from javmem.application.graph.sync import enable
    from javmem.infrastructure.graph import neo
    from javmem.infrastructure.storage.ledger import open_ledger

    spawned: list[str] = []

    def fake_run(argv: Sequence[object], **kwargs: object) -> object:
        spawned.append(" ".join(map(str, argv)))
        return types.SimpleNamespace(returncode=0, stdout="27.0.3", stderr="")

    def fake_popen(argv: Sequence[object], **kwargs: object) -> None:
        spawned.append(" ".join(map(str, argv)))

    monkeypatch.setattr(graph_up, "subprocess", types.SimpleNamespace(run=fake_run, Popen=fake_popen,
                                                                       SubprocessError=subprocess.SubprocessError))
    connected: list[str] = []

    class Recorder:
        def __init__(self, target: GraphTarget, *, timeout: float | None = None) -> None:
            connected.append("made")

        def connect(self) -> None:
            connected.append("connect")

        def check_marker(self, marker: str, library: str) -> None:
            connected.append("marker")

        def close(self) -> None:
            pass

    monkeypatch.setattr(neo, "NeoGraph", Recorder)
    conn = open_ledger(world.settings.library("prod"))
    try:
        enable(conn, "made-up-marker")  # 接上了图：没修时 check_graph 会接着去连
    finally:
        conn.close()
    target = GraphTarget("prod", "bolt://127.0.0.1:7688", "neo4j", "made-up-password-1")
    calls: dict[str, Callable[[], object]] = {
        "docker": lambda: graph_up.real_docker(["info", "--format", "{{.ServerVersion}}"], {}, 5),
        "desktop": lambda: graph_up.start_desktop(tmp_path / "Docker Desktop.exe"),
        "graph": lambda: graph_up.check_graph(target, world.settings),
    }
    with pytest.raises(RuntimeError, match="测试里不") as caught:
        calls[layer]()
    assert not isinstance(caught.value, (OSError, ConfigError))  # 不会被当成“打不开”“设置不对”接住
    assert spawned == [] and connected == []


# ---------- 低 12：inspect 只问容器；自己起的、没核成的停掉 ----------


def test_same_named_volume_is_not_taken_for_the_container(graph_dir: Path) -> None:
    """低 12：没有这个容器、却有同名的卷（镜像、网络也一样）：只问容器，当“没有这个容器”照 compose 起，不报 4。"""
    docker = ComposeDocker(volumes=[CONTAINER])
    code, said, _, _ = up(docker)  # type: ignore[arg-type]
    assert code == 0, said
    assert docker.compose_calls() == [["up", "-d"]]
    inspects = [args for args in docker.calls if args[0] == "inspect"]
    assert inspects and all("--type" in args and args[args.index("--type") + 1] == "container" for args in inspects)


@pytest.mark.parametrize("case, expect", [("marker-or-password", 2), ("port-never-opens", 4), ("settings", 2)])
def test_own_container_is_stopped_when_it_does_not_check_out(case: str, expect: int, graph_dir: Path) -> None:
    """低 12：这一回自己起的，后面标记或密码不对（2）、端口一直不通（4）、设置不对（2）：停掉，不留着开着。"""
    docker = ComposeDocker()
    if case == "marker-or-password":
        code, said, _, _ = up(docker, checks=(2,))  # type: ignore[arg-type]
    elif case == "port-never-opens":
        code, said, _, _ = up(docker, ports=(False,), wait=20)  # type: ignore[arg-type]
    else:
        def checker(target: GraphTarget, settings: Settings) -> int:
            raise ConfigError("没有设置 JAVMEM_GRAPH_NEO4J_PASSWORD（编的）")

        code, said = run_with(docker, checker)
    assert code == expect, said
    assert docker.compose_calls() == [["up", "-d"], ["stop"]]
    assert CONTAINER not in docker.up
    assert any("停掉了" in line for line in said), said


@pytest.mark.parametrize("case, expect", [("mounted-elsewhere", 2), ("cannot-inspect", 4)])
def test_own_container_is_stopped_when_mounts_do_not_check_out(case: str, expect: int, graph_dir: Path,
                                                               tmp_path: Path) -> None:
    """低 12：这一回自己起的，起完挂的不是这本账的图目录（2），或者起完问不出样子（4）：也停掉。"""
    second = ((True, [str(tmp_path / "elsewhere" / "data")]) if case == "mounted-elsewhere"
              else DockerResult(1, "", "permission denied while trying to connect to the docker API"))
    docker = FakeDocker(inspect=[(None, []), second])  # type: ignore[list-item]
    code, said, _, _ = up(docker)
    assert code == expect, said
    assert docker.compose_calls() == [["compose", "-f", str(COMPOSE), "up", "-d"], ["compose", "-f", str(COMPOSE), "stop"]]


@pytest.mark.parametrize("case, expect", [("marker-or-password", 2), ("port-never-opens", 4)])
def test_container_that_was_already_running_is_never_stopped(case: str, expect: int, graph_dir: Path) -> None:
    """低 12：原来就开着的（挂的是这本账的图目录），后面核不过也不碰它：只收拾自己起的。"""
    docker = ComposeDocker(running={CONTAINER: [str(graph_dir / "data"), str(graph_dir / "logs")]})
    if case == "marker-or-password":
        code, said, _, _ = up(docker, checks=(2,))  # type: ignore[arg-type]
    else:
        code, said, _, _ = up(docker, ports=(False,), wait=20)  # type: ignore[arg-type]
    assert code == expect, said
    assert docker.compose_calls() == [] and CONTAINER in docker.up


@pytest.mark.parametrize("checks, expect", [((0,), 0), ((1,), 1), ((4,), 4)])
def test_own_container_is_kept_when_usable_or_still_starting(checks: Sequence[int], expect: int, graph_dir: Path) -> None:
    """低 12：自己起的，是这本账的图（0）、还没 graph init（1，init 要它开着）、端口通了到点图还在起（4，让它起完）：留着。"""
    docker = ComposeDocker()
    code, said, _, _ = up(docker, checks=checks, wait=20)  # type: ignore[arg-type]
    assert code == expect, said
    assert docker.compose_calls() == [["up", "-d"]] and CONTAINER in docker.up
    if expect == 4:
        assert any("留着开着" in line for line in said), said


def test_stop_that_fails_is_said_and_the_code_is_kept(graph_dir: Path) -> None:
    """低 12：停的时候 docker 没办成：照实说一句、给停的那一行命令，退出码还是原来的那个。"""
    docker = ComposeDocker(stop_code=1)
    code, said, _, _ = up(docker, checks=(2,))  # type: ignore[arg-type]
    assert code == 2, said
    assert docker.compose_calls() == [["up", "-d"], ["stop"]]
    assert any("没停成" in line and "stop" in line for line in said), said


def test_unexpected_error_after_own_start_still_stops_it(graph_dir: Path) -> None:
    """低 12：自己起了以后核的那一步抛了没想到的错：先停掉，错照样抛出去。"""
    docker = ComposeDocker()

    def checker(target: GraphTarget, settings: Settings) -> int:
        raise RuntimeError("made-up trouble")

    with pytest.raises(RuntimeError, match="made-up trouble"):
        run_with(docker, checker)
    assert docker.compose_calls() == [["up", "-d"], ["stop"]] and CONTAINER not in docker.up
