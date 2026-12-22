"""查询服务不开端口（U3，docs/security.md“查询服务和身份”）：`javmem serve` 只走 stdio。

身份靠部署（JAVMEM_CALLER 写在 Bot 的 MCP 配置里），没有网络上的鉴权，所以查询服务一定不能自己听端口：
javmem.application.query 下面的模块里不许出现开端口、起网络服务的写法；`javmem serve` 只交给 serve_stdio。
以后真要开 HTTP，得先加鉴权、改这里和 docs/security.md，不能悄悄开。

常驻查询程序（javmem.application.query.service，主人 12-13 点的做法）是照这条走的那一个例外：先加了认身份的那一关（钥匙、Host 只认本机、
不答浏览器、认进程链），再改这里和 docs/security.md。放过的只有它一个文件、只有它要的那两样 import；另外钉着它只开在 127.0.0.1
（0.0.0.0、::、局域网地址都不行）。别的查询模块照旧一样都不许有，`javmem serve` 照旧只走 stdio。
"""

from __future__ import annotations

import inspect
import ipaddress
import re
import socket
import subprocess
import sys
import types
from pathlib import Path

from javmem.interfaces.query import commands as cli

QUERY = Path(__file__).resolve().parents[1] / "src" / "javmem" / "application" / "query"
# 开端口、起网络服务的写法：这几样一个都不许有
FORBIDDEN = re.compile(
    r"^\s*(?:import|from)\s+(?:socket|socketserver|http\.server|asyncio\.(?:base_events|streams)|aiohttp|uvicorn|"
    r"starlette|fastapi|websockets|tornado|flask)\b"
    r"|\bstart_server\s*\(|\bcreate_server\s*\(|\bHTTPServer\b|\bTCPServer\b|\.listen\s*\(|\.bind\s*\(\s*\("
    # 审阅 12-14 第 9 条：这三样原来认不出（ThreadingHTTPServer 不在 \bHTTPServer\b 里；import 分开写；拿 importlib 现载）
    r"|\bThreadingHTTPServer\b|^\s*from\s+http\s+import\s+[^\n]*\bserver\b|\bimport_module\s*\(",
    re.MULTILINE,
)

EXCEPTION = "service.py"  # 常驻查询程序：唯一开口子的，只放过下面这几样
ALLOWED_IN_EXCEPTION = frozenset({"import socket", "from http.server"})
# ThreadingHTTPServer 在 service.py 里也只许出现在这两行：import 那一行、_Server 那个类（审阅 12-14 第 9 条：另起一个服务认得出）
ALLOWED_LINES = frozenset({"from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer", "class _Server(ThreadingHTTPServer):"})


def _allowed(path: Path, text: str, match: re.Match[str]) -> bool:
    if path.name != EXCEPTION:
        return False
    if match.group(0).strip() in ALLOWED_IN_EXCEPTION:
        return True
    line = text[text.rfind("\n", 0, match.start()) + 1: text.find("\n", match.start())].strip()
    return match.group(0) == "ThreadingHTTPServer" and line in ALLOWED_LINES


def test_the_query_modules_never_open_a_port() -> None:
    found = []
    for path in sorted([*QUERY.glob("*.py"), *(QUERY.parents[1] / "interfaces" / "query").glob("*.py")]):
        text = path.read_text(encoding="utf-8")
        found += [f"{path.name}:{text.count(chr(10), 0, match.start()) + 1}" for match in FORBIDDEN.finditer(text)
                  if not _allowed(path, text, match)]
    assert sorted(path.name for path in QUERY.glob("*.py"))  # 目录找对了
    assert found == []


def test_the_one_exception_listens_only_on_this_machine() -> None:
    """常驻查询程序起服务只有 make_server 这一处，绑的是 127.0.0.1：0.0.0.0、::、局域网地址都不行，也不是 IPv6 的口。
    真起一个（口给 0，系统随便给一个）看它绑在哪。"""
    from javmem.application.query import service

    text = (QUERY / EXCEPTION).read_text(encoding="utf-8")
    assert text.count("_Server((") == 1 and '_Server(("127.0.0.1", ' in inspect.getsource(service.make_server)
    assert service._Server.address_family == socket.AF_INET
    addresses = set(re.findall(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", text))
    assert addresses == {"127.0.0.1"}, addresses  # 局域网的、0.0.0.0 这样的地址一个都不写
    for wide in ('"::"', "'::'", '("",', "('',", "INADDR_ANY", "gethostname", "getfqdn", "AF_INET6"):  # ("", 口) 是所有网卡
        assert wide not in text, wide
    httpd = service.make_server(types.SimpleNamespace(service=types.SimpleNamespace(port=0)))  # type: ignore[arg-type]
    try:
        host = httpd.server_address[0]
        assert host == "127.0.0.1" and ipaddress.ip_address(host).is_loopback
    finally:
        httpd.server_close()


def test_serve_only_hands_over_to_stdio() -> None:
    source = inspect.getsource(cli._cmd_serve)
    assert "serve_stdio" in source and not FORBIDDEN.search(source)


def test_the_check_would_catch_a_server() -> None:
    """这道核自己管用：常见的几种开端口的写法都认得出。"""
    for text in ("import socket\n", "from http.server import HTTPServer\n", "await asyncio.start_server(handle, '0.0.0.0', 80)\n",
                 "server.listen(5)\n", "sock.bind(('127.0.0.1', 8080))\n", "import uvicorn\n",
                 "from http import server\n", "from http import client, server\n", "server.ThreadingHTTPServer(('0.0.0.0', 8080), H)\n",
                 "importlib.import_module('socket')\n"):  # 后四种：审阅 12-14 第 9 条
        assert FORBIDDEN.search(text), text
    service_text = (QUERY / EXCEPTION).read_text(encoding="utf-8")
    second = service_text + "\n\ndef other():\n    return ThreadingHTTPServer((\"\", 8080), _Handler)\n"
    found = [match for match in FORBIDDEN.finditer(second) if not _allowed(QUERY / EXCEPTION, second, match)]
    assert found, "service.py 里另起一个服务要认得出"


def test_serve_can_start_without_the_processing_pipeline() -> None:
    """客户端须能独立启动查询服务，写入和评测组件不参与协议初始化。"""
    command = """
import sys
for name in ("javmem.application.extraction", "javmem.application.governance",
             "javmem.infrastructure.models", "javmem.evaluation"):
    sys.modules[name] = None
from javmem.interfaces.commands.cli import main
raise SystemExit(main(["serve"]))
"""
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", command], input=b"", capture_output=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert not result.stdout
