"""`javmem graph up --library 库 --compose compose 文件 [--docker-desktop 程序] [--wait 秒]`（D248）：登录时起主图。

只认正式图那一份 compose 文件（deploy/graph-neo4j/compose.yaml：容器 `javmem-graph-neo4j`，照 `JAVMEM_GRAPH_NEO4J_DATA`
挂图目录）。抄成测试图、体检库、别的项目那一份的，报 2，一个 docker 命令都不跑（m29 审阅中等 1）。顶上写了 include，或者
服务写了 extends、带着 file（从另一份文件接设置），也报 2：带进来、接过来的那一份核不到（m30 复核低 2）。

1. **等 Docker：** 问 `docker info`。没回话的：给了 `--docker-desktop` 就把它打开（Windows 直接起那个程序，macOS 用 `open -a`），
   每 5 秒问一回，一共最多等 `--wait` 秒（默认 600）。Linux 上 Docker 是系统服务，只等。
2. **起容器：** 那个容器（`docker inspect --type container` 只问容器，同名的镜像、卷、网络不算）开着、挂的就是这本账的图目录：
   什么都不做。开着、挂的却不是：有人在用，不去动它，退出码 2。没开着：`docker compose -f compose 文件 up -d`，起完再核一遍
   挂的是不是这个目录。docker 子进程拿不到 `JAVMEM_*`（和回归一样），只给 compose 要的那个图目录。
3. **核：** 等 bolt 端口通了，用密码连上，读防串库的标记：是这本账的图，退出码 0；图起来了、这本账还没接上图（还没
   `javmem graph init`），1；标记不是这本账的、密码不对，2；等到点 Docker 也没起来、图连不上，4。
4. **收拾（m29 审阅低 12）：** 容器是这一回自己起的，后面没核成（起完挂的目录不对、起完问不出样子、端口一直不通、标记或密码
   不对、设置不对，中途抛了错也算）：`docker compose -f compose 文件 stop` 停掉，不留着开着（容器还在，日志看得到）。
   核成了的（0），还没接上图的（1，`graph init` 要它开着），端口通了、到点图还在起的（4，让它起完），留着。
   原来就开着的，怎样都不碰。

compose 那份照旧不设开机自启（测试、删除演练也照它认容器）：正式的主图一直开着，靠登录时的这一条（`javmem schedule` 装的
graph-up）。只打编号、端口、目录，不打密码。真跑 docker、打开 Docker Desktop、连图这三处，pytest 正跑着一概不跑
（看 `PYTEST_CURRENT_TEST`，和任务计划程序那一层一样，m29 审阅低 6）：测试只许用假的那一层。
docker 写全路径：只在 PATH 列着、写全了的目录里找（`docker_argv`，m29 审阅低 5），不找当前目录、不找相对的那几项；
找不到的和原来起不来一样，当 Docker 没回话。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from javmem.infrastructure.graph.config import GraphTarget
from javmem.shared.runtime.config import ConfigError, Settings

EXIT_OK, EXIT_ATTENTION, EXIT_INPUT, EXIT_STOPPED = 0, 1, 2, 4
DEFAULT_WAIT = 600.0
POLL_SECONDS = 5.0
CHECK_TIMEOUT = 10.0  # 核标记时连图、取连接、事务重试各最多等这么久（驱动默认 30 秒）：还没好的过一会儿再试
STOP_TIMEOUT = 300.0  # 停容器最多等这么久：compose 文件写着停的时候等 120 秒（Neo4j 先做一次检查点），多留些
PROD_CONTAINER = "javmem-graph-neo4j"  # 正式图那一份 compose 文件（deploy/graph-neo4j/compose.yaml）写的容器名
PROD_DATA_ENV = "JAVMEM_GRAPH_NEO4J_DATA"  # 它照这个变量挂图目录
_VAR = re.compile(r"\$\{([A-Z][A-Z0-9_]*)")

Out = Callable[[str], None]


@dataclass(frozen=True)
class DockerResult:
    code: int
    stdout: str
    stderr: str


Docker = Callable[[Sequence[str], Mapping[str, str], float], DockerResult]  # (参数, 环境, 时限) → 结果


class RefusedInTests(RuntimeError):
    """pytest 正跑着，却走到了真跑 docker、打开 Docker Desktop、连图那一步：一概不跑，抛出来让那条测试当场出错（不归成
    哪个退出码）。测试只许用假的那一层：给 run_up 传 docker、opener、checker，给 check_graph 传 make_graph。"""


def _refuse_in_tests(what: str) -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        raise RefusedInTests(f"测试里不{what}：换成假的那一层")


def docker_argv(args: Sequence[str], env: Mapping[str, str]) -> list[str] | None:
    """真跑 docker 那一行：docker 写全路径，只在 PATH 列着、写全了的目录里找（审阅 m29 低 5）：不找当前目录，也不找相对的
    那几项（只写名字的话，Windows 会先找当前目录、跑 javmem 那个解释器所在的目录，放一个同名的就跑它）。找不到是 None。"""
    from javmem.infrastructure.operations.proc import on_path

    program = on_path("docker", env)
    return None if program is None else [program, *args]


def real_docker(args: Sequence[str], env: Mapping[str, str], timeout: float) -> DockerResult:
    """真跑 docker。pytest 正跑着一概不跑。"""
    _refuse_in_tests("跑 docker 命令")
    argv = docker_argv(args, env)
    if argv is None:  # 找不到：和原来起不来时一样报
        return DockerResult(-1, "", FileNotFoundError.__name__)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            argv,
            env=dict(env),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return DockerResult(-1, "", type(error).__name__)
    return DockerResult(done.returncode, done.stdout or "", done.stderr or "")


def start_desktop(program: Path) -> None:
    """把 Docker Desktop 打开（不等它）。pytest 正跑着一概不跑。"""
    _refuse_in_tests("打开 Docker Desktop")
    from javmem.infrastructure.operations.proc import without_javmem

    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(program)], env=without_javmem(), close_fds=True, creationflags=flags)  # noqa: S603
    else:
        subprocess.Popen(["open", "-a", str(program)], env=without_javmem(), close_fds=True)  # noqa: S603,S607


def read_compose(path: Path) -> tuple[str, str]:
    """compose 文件里的容器名、图目录那个环境变量的名字。只认一个文件里写全了的那一个服务：顶上写了 include（把另外几份 compose
    带进来），或者服务写了 extends、带着 file（从另一份文件接设置），带进来、接过来的那一份这里核不到，`docker compose up` 却会
    照它起（带进来的服务一起起），报设置错误（复核 m30 低 2）。"""
    try:
        found = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        raise ConfigError(f"compose 文件读不了：{path}") from None
    if isinstance(found, dict) and "include" in found:
        raise ConfigError(
            f"compose 文件顶上写了 include（把另外几份 compose 带进来）：{path}。带进来的服务这里核不到，"
            "docker compose up 会把它们一起起；graph up 只认一个文件里写全了的那一个服务，去掉 include 再来"
        )
    services = found.get("services") if isinstance(found, dict) else None
    if not isinstance(services, dict) or len(services) != 1:
        raise ConfigError(f"compose 文件要正好一个服务（主图那一个）：{path}")
    service = next(iter(services.values()))
    extends = service.get("extends") if isinstance(service, dict) else None
    if isinstance(extends, dict) and "file" in extends:
        raise ConfigError(
            f"compose 文件里的服务写了 extends、带着 file（从另一份文件接设置）：{path}。接过来的那一份这里核不到，"
            "起的可能不是正式图那一个；graph up 只认一个文件里写全了的那一个服务，去掉 extends 再来"
        )
    name = service.get("container_name") if isinstance(service, dict) else None
    volumes = service.get("volumes") if isinstance(service, dict) else None
    names = {match.group(1) for one in volumes or [] if isinstance(one, str) for match in _VAR.finditer(one)}
    if not isinstance(name, str) or len(names) != 1:
        raise ConfigError(f"compose 文件里认不出容器名、图目录的环境变量：{path}")
    return name, names.pop()


def read_prod_compose(path: Path) -> tuple[str, str]:
    """正式图那一份 compose 文件才认：容器名、图目录那个环境变量的名字（只能是 javmem-graph-neo4j、JAVMEM_GRAPH_NEO4J_DATA）。
    测试图、体检库、别的项目那一份（只有一个服务、卷带变量的），读得出也不认，报设置错误：抄错一行就会去起别人的容器
    （m29 审阅中等 1）。读单子（javmem schedule）时也能照它核。"""
    container, var = read_compose(path)
    if (container, var) != (PROD_CONTAINER, PROD_DATA_ENV):
        raise ConfigError(
            f"{path} 不是正式图那一份 compose（容器 {container}、变量 {var}；正式图那一份是 {PROD_CONTAINER}、"
            f"{PROD_DATA_ENV}）：graph up 只起正式图"
        )
    return container, var


def _env(var: str, data: Path) -> dict[str, str]:
    from javmem.infrastructure.operations.proc import without_javmem

    env = without_javmem()
    env[var] = str(data)
    return env


class DockerTrouble(Exception):
    """docker 问不出容器的样子（不是“没有这个容器”）：不去 compose up，免得把正开着的别人的容器重建了。"""


def _mounts(docker: Docker, name: str, env: Mapping[str, str]) -> tuple[bool | None, list[str]]:
    """容器开没开（没有这个容器是 None）、挂的本机目录。只问容器（`--type container`）：同名的镜像、卷、网络不算，不当成
    “问不出来”。问不出来的（不是“没有这个容器”）抛 DockerTrouble。"""
    found = docker(["inspect", "--type", "container", "-f", "{{.State.Running}}|{{json .Mounts}}", name], env, 60)
    if found.code != 0:
        said = (found.stderr or found.stdout).strip()
        if "no such" in said.lower():
            return None, []
        raise DockerTrouble(said.splitlines()[-1] if said else f"退出码 {found.code}")
    running, _, mounts = found.stdout.strip().partition("|")
    try:
        sources = [str(one.get("Source", "")) for one in json.loads(mounts or "[]")]
    except (ValueError, AttributeError):
        sources = []
    return running.strip().lower() == "true", sources


_DESKTOP = "/run/desktop/mnt/host/"
_DRIVE = re.compile(r"([a-zA-Z])(/.*)?$")  # /run/desktop/mnt/host/ 后面一个字母就是盘符（e/…）；wsl/… 这种不是


def host_dir(source: str) -> Path | None:
    """容器挂载的来源 → 本机的目录。Docker Desktop 写成 /run/desktop/mnt/host/q/… 的换成 Q:/…；
    /run/desktop/mnt/host/ 后面不是盘符的（WSL 的挂载）认不出，回 None。别的照原样。
    （原来在 javmem.regress.graph，回归搬进额外那一份以后挪到这里，D314 ③；回归那边照旧从这里拿。）"""
    text = source.replace("\\", "/")
    if text.lower().startswith(_DESKTOP):
        found = _DRIVE.match(text[len(_DESKTOP) :])
        if found is None:
            return None
        return Path(found.group(1).upper() + ":" + (found.group(2) or "/"))
    return Path(text)


def same_dir(source: str, want: Path) -> bool:
    """容器挂载的来源是不是本机的 want 这个目录（大小写、斜杠方向、末尾的斜杠都不算）。"""
    found = host_dir(source)
    if found is None:
        return False
    return str(found).replace("\\", "/").lower().rstrip("/") == str(want).replace("\\", "/").lower().rstrip("/")


def _ours(sources: Sequence[str], data: Path) -> bool:
    return any(same_dir(source, data / "data") for source in sources)


def _bolt(uri: str) -> tuple[str, int]:
    parts = urlsplit(uri)
    return parts.hostname or "127.0.0.1", parts.port or 7687


def check_graph(target: GraphTarget, settings: Settings, *, make_graph: Callable[..., Any] | None = None) -> int:
    """连上图、核防串库的标记。0 是这本账的图；1 这本账还没接上图；2 标记不对、密码不对；4 连不上。
    make_graph 不给就是真连（neo.NeoGraph）：pytest 正跑着一概不跑，测试给假的图。"""
    if make_graph is None:
        _refuse_in_tests("连图")
    from javmem.application.graph.sync import read_state
    from javmem.infrastructure.graph import neo
    from javmem.infrastructure.storage.ledger import open_ledger

    conn = open_ledger(settings.library(target.library))
    try:
        state = read_state(conn)
    finally:
        conn.close()
    if not state.enabled:
        return EXIT_ATTENTION
    target.require_password()
    from neo4j.exceptions import DriverError, Neo4jError

    graph = (make_graph or neo.NeoGraph)(target, timeout=CHECK_TIMEOUT)
    try:
        graph.connect()
        graph.check_marker(state.marker_id, target.library)
    except neo.GraphUnavailable:
        return EXIT_STOPPED
    except (neo.GraphAuthError, neo.GraphRefused):
        return EXIT_INPUT
    except (Neo4jError, DriverError):  # 图还在起（库还没好、事务要重试这类）：当连不上，到点之前接着等
        return EXIT_STOPPED
    finally:
        graph.close()
    return EXIT_OK


def run_up(
    args: argparse.Namespace,
    settings: Settings,
    target: GraphTarget,
    out: Out = print,
    *,
    docker: Docker | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    opener: Callable[[Path], None] | None = None,
    port_open: Callable[[str, int], bool] | None = None,
    checker: Callable[[GraphTarget, Settings], int] | None = None,
) -> int:
    docker = docker or real_docker
    opener = opener or start_desktop
    checker = checker or check_graph
    port_open = port_open or _port_open
    if target.library != "prod":
        out("graph up 只给正式库的图：测试库的图由回归、删除演练照锁文件起停")
        return EXIT_INPUT
    compose = Path(args.compose)
    if not compose.is_file():
        out(f"compose 文件找不到：{compose}")
        return EXIT_INPUT
    if not args.wait > 0:
        out("--wait 要大于 0")
        return EXIT_INPUT
    try:
        container, var = read_prod_compose(compose)  # 不是正式图那一份的，一个 docker 命令都不跑
    except ConfigError as error:
        out(str(error))
        return EXIT_INPUT
    value = os.environ.get(var, "").strip()
    if not value:
        out(f"要设 {var}（这本账的图目录，compose 照它挂）")
        return EXIT_INPUT
    data = Path(value)
    deadline = clock() + float(args.wait)
    desktop = Path(args.docker_desktop) if args.docker_desktop else None

    # 1. 等 Docker
    opened = False
    while True:
        found = docker(["info", "--format", "{{.ServerVersion}}"], _env(var, data), 60)
        if found.code == 0:
            break
        if desktop is not None and not opened:
            if not desktop.is_file():
                out(f"--docker-desktop 找不到：{desktop}")
                return EXIT_INPUT
            out(f"Docker 没回话：打开 {desktop}，最多等 {args.wait:g} 秒")
            try:
                opener(desktop)
            except OSError as error:
                out(f"Docker Desktop 打不开（{type(error).__name__}）")
                return EXIT_STOPPED
            opened = True
        if clock() >= deadline:
            out(f"等了 {args.wait:g} 秒 Docker 也没回话：主图没起，欠着的都留着")
            return EXIT_STOPPED
        sleep(POLL_SECONDS)
    out(f"Docker 回话了：{found.stdout.strip() or '?'}")

    # 2. 起容器
    try:
        running, sources = _mounts(docker, container, _env(var, data))
    except DockerTrouble as error:
        out(f"docker 问不出 {container} 的样子（{error}）：不去动它，主图没起")
        return EXIT_STOPPED

    def settle() -> tuple[int, bool]:
        return _settle(target, settings, deadline, out, sleep=sleep, clock=clock, port_open=port_open, checker=checker)

    if running and _ours(sources, data):
        out(f"{container} 已经开着，挂的就是 {data}")
        return settle()[0]  # 原来就开着的：后面核成核不成都不碰它
    if running:
        out(f"{container} 正开着、挂的不是 {data}（有人在用？）：不去动它")
        return EXIT_INPUT
    done = docker(["compose", "-f", str(compose), "up", "-d"], _env(var, data), 600)
    if done.code != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        out(f"docker compose up 没成（退出码 {done.code}）：{lines[-1] if lines else '没说为什么'}")
        return EXIT_STOPPED

    # 3. 这一回自己起的：核成了才留着，没核成的停掉（m29 审阅低 12）
    def checked() -> tuple[int, bool]:
        """(退出码, 留不留着开着)。"""
        try:
            _, sources = _mounts(docker, container, _env(var, data))
        except DockerTrouble as error:
            out(f"起完以后 docker 问不出 {container} 的样子（{error}）：不往下核")
            return EXIT_STOPPED, False
        if not _ours(sources, data):
            out(f"{container} 起了，挂的却不是 {data}：不往下核")
            return EXIT_INPUT, False
        out(f"{container} 起了，挂的是 {data}")
        code, port_reached = settle()
        if code == EXIT_STOPPED and port_reached:
            out(f"{container} 是这一回起的：端口通了、图还在起，留着开着让它起完（之后的同步照常去连）")
            return code, True
        return code, code in (EXIT_OK, EXIT_ATTENTION)  # 1：还没接上图，graph init 要它开着

    try:
        code, keep = checked()
    except Exception:
        _stop(docker, compose, container, _env(var, data), out)
        raise
    if not keep:
        _stop(docker, compose, container, _env(var, data), out)
    return code


def _settle(
    target: GraphTarget,
    settings: Settings,
    deadline: float,
    out: Out,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    port_open: Callable[[str, int], bool],
    checker: Callable[[GraphTarget, Settings], int],
) -> tuple[int, bool]:
    """等 bolt 端口通了、核标记：(退出码, 端口通过没有)。"""
    host, port = _bolt(target.uri)
    while not port_open(host, port):
        if clock() >= deadline:
            out(f"图的端口 {port} 一直不通：主图没起好")
            return EXIT_STOPPED, False
        sleep(2.0)
    while True:
        try:
            code = checker(target, settings)
        except ConfigError as error:
            out(f"设置不对：{error}")
            return EXIT_INPUT, True
        if code != EXIT_STOPPED or clock() >= deadline:
            break
        sleep(POLL_SECONDS)  # 端口通了，图可能还在起
    text = {
        EXIT_OK: "是这本账的图，好了",
        EXIT_ATTENTION: "图起来了，这本账还没接上图（javmem graph init）",
        EXIT_INPUT: "图里的标记不是这本账的，或者密码不对：不用它",
        EXIT_STOPPED: "图连不上",
    }
    out(f"主图 {target.uri}：{text.get(code, code)}")
    return code, True


def _stop(docker: Docker, compose: Path, container: str, env: Mapping[str, str], out: Out) -> None:
    """这一回自己起的、没核成的：照 compose 文件停掉（容器还在，日志看得到）。停不成的照实说，给停的那一行命令。"""
    done = docker(["compose", "-f", str(compose), "stop"], env, STOP_TIMEOUT)
    if done.code == 0:
        out(f"{container} 是这一回起的、没核成：停掉了，不留着开着")
        return
    lines = (done.stderr or done.stdout).strip().splitlines()
    out(
        f"{container} 是这一回起的、没核成，可没停成（退出码 {done.code}：{lines[-1] if lines else '没说为什么'}）："
        f"要手动停：docker compose -f {compose} stop"
    )


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False
