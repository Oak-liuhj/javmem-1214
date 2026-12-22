"""常驻查询程序（F2“常驻服务，加本机 HTTP”，H3.23 第四段，主人 12-13 定的）：一直开着的 javmem 查询，只在本机 127.0.0.1 上答。

为什么：每问一句起一个程序（Grok 的 Bot 走 ask.py → javmem query），起程序、载模块、载分词词典、载图的驱动、连图就要一秒多；
常开着这些都是现成的，查一句约 0.3 秒。Wake 的连接器（javmem-serve.py）也把工具调用转到这里。它没开着、连不上、卡住、出错、
认不出是真的，两个客户端自己走老路照样答，答的一字不差（客户端的测试钉着）。

**起：** `python -m javmem query-service`（javmem/__main__.py 直接交给这里，不载命令行那一层）。正式库由登录时的计划任务
query-service 起（schedule.yaml 里写 `query-service: {at: logon, delay_minutes: 2}`），跟别的任务一样经启动脚本：读用户级的
JAVMEM_*、照 settings.ps1 盖上。装的时候先 `--make-key 文件` 生成钥匙文件。设置：

- JAVMEM_QUERY_SERVICE_PORT：口，默认 17611，只开在 127.0.0.1。挑在 32768 以下：Windows 随手分配的是 49152–65535，开机时还会
  一段段保留；WSL（镜像联网）开机时在 Windows 这边整段占走 Linux 随手分配的那一段（ip_local_port_range，默认从 32768 起，12-18
  那回是 44620–48715），netstat 和 excludedportrange 都看不见。原来的默认 47611 正落在里面（12-18 重启后起不来，正式库靠设置换到
  17611 并由主人占住）；
- JAVMEM_QUERY_SERVICE_KEY_FILE：钥匙文件（必填；里面一行，就是 --make-key 生成的那 64 个字符），装的时候生成、只给主人、管理员、
  SYSTEM；
- JAVMEM_QUERY_SERVICE_ALLOW_FILE：ask.py 旁边的 ask.json：Grok、QBot 能用哪几个身份，`wake` 是 Wake 的连接器配的那几个身份，
  `javbot` 是 JavBot（OpenMausBot）的连接器配的那几个身份（D400；没写这一栏的谁都不给，不像 wake 那样当配置不全）。
  每问看一眼，改了就照新的（不用重起）。没设、读不了、写坏了的，当配置不全：回 503，客户端走老路（第二回专审第 3 条）。

**起不来（退出码 3）：** 口开不了就不起。同一个口上已经有通配地址、IPv6 在听的，不起（审阅 12-14 第 1 条）；绑不上的说清是哪一种：
有程序在听（报进程号、程序名：多半另一个已经开着），还是没有谁在听、却绑不上（多半被系统或 WSL 划走了：看
`netsh int ipv4 show excludedportrange protocol=tcp`，WSL 占的那段这里看不见，换口就是设 JAVMEM_QUERY_SERVICE_PORT）。都照实记进
logs/query-service.log（`not_started`，`reason` 是 wide_listener、port_in_use、port_blocked；看不了谁在听的 port_unclear，
两种都提）。

**起来先热一遍：** 口占住以后，旁边一个线程给 ask.json 名单上每个身份（看全部的身份不问）空问一句 memory_search，不记问答日志，
在锁里一问一问地来，不拖着不答（真问最多等一问）；query-service.log 记一行 warm（几个身份、几个没成、几秒），热了 20 秒还没完的先记
一行 warm_slow。重启后头一问不用等几秒（查一句慢一倍查的结果，12-18）。

**问（javmem-query-service/3，审阅 12-14 第 1 条：先在同一条连接上互相证明手里有钥匙，钥匙本身从来不发出去；第二回专审第 1 条：
证明都绑着口，回答也带证明）：**

1. `POST /v1/hello`，身子 `{"nonce": 客户端的随机数}`。回 `{"format", "nonce": 这边的随机数, "proof": server_proof(...)}`：
   拿钥匙对（两个随机数、这边开着的口、数据目录）算的 HMAC。客户端照自己手里的钥匙、它连的口、它认的正式库数据目录算一遍，对不上
   就不用这个程序（走老路、记一笔）：占着这个口的不是它、是别的库的它、是在另一个口上替它转手的，都认得出来，身份、问话一个字都
   没发出去。
2. 同一条连接上 `POST /v1/tool`，身子 `{"tool", "arguments", "caller", "via", "wait"}`，头里 `X-Javmem-Proof: client_proof(...)`：
   拿钥匙对（两个随机数、口、数据目录、身子的 sha256）算的。两个随机数只用这一回。对不上 401，客户端走老路。
3. 答：工具回的那一份 JSON（跟 javmem query 打的一字不差），200；认身份那一关没过 403 `{"refused": 哪一种}`（只有这一种客户端
   不走老路）；配置、证明、查不了这类 401/503 `{"unavailable": 哪一种}`，请求本身不对 400，想不到的错 500：客户端都走老路。
   过了证明以后的回答，头里都带 `X-Javmem-Answer-Proof: answer_proof(...)`（两个随机数、口、数据目录、状态码、回答身子的 sha256）：
   客户端核对了才用 200、403，不对就走老路，转手的造不了回答，也造不了 403。
   对面说它等多久（wait）；算完已经过了，就不答、不记问答日志（它已经走了老路，那边记），免得同一问记两行。

`GET /v1/health`：活着没有（不要钥匙，只回编号、版本、什么时候起的，不回记忆里的东西）。

**认身份（H3.5 那几条照守）：**

1. 身份只认调用方给的：Grok 的 Bot 由 ask.py 先照 ask.json 认对话编号和身份，Wake 的由连接器配置里的 JAVMEM_CALLER。
2. 看全部的身份一律不答：cc、supervisor，再加身份配置里 partitions 或 sensitive 是 "*" 的（javmem.domain.governance.access.see_all_names：巡检、
   老路用的是同一个判断）。只能“以管理员身份运行”走启动脚本那条老路。身份配置读不了：503，客户端走老路。
3. 对面进程要跟这个程序是同一个账户（令牌用户一样）；打不开、不一样的拒（审阅 12-14 第 2 条）。
4. 来路自己认（javmem.application.query.peers）：照连接找出对面的进程，往上看进程链。认不出来路的不答；说的来路跟进程链对不上的不答；
   Grok、QBot、Wake、JavBot 来的身份都要在 ask.json 的名单里（Wake 的名单没写的：当配置不全，回 503，客户端走老路；JavBot 的
   名单没写的当空名单，一律拒）。这台电脑一时查不了
   （TCP 表、进程快照拿不到，表里找不到这条连接）的不是身份不对：回 503 `lookup`，客户端走老路（第二回专审第 5 条）。
5. 只认本机：只开在 127.0.0.1；请求头的 Host 只认 127.0.0.1、localhost 加这个口（防 DNS 重绑定）；带 Origin、Sec-Fetch-*
   （浏览器才带）的不答；只收 application/json。起来时同一个口上已经有通配地址、IPv6 的在听，就不起。
6. 问答日志一律记 Bot 那一本（logs/query-log.jsonl），格式不变。一次答一个（一把锁）。

跟今天一样，只防用错身份，不防 Bot 存心越权：它们都用主人的账户，读得到钥匙文件，也能自己起老路（docs/security.md 第 1 节）。

**看着它：** 开着的时候每分钟往数据目录写一回 logs/query-service.json；巡检看它多久没更新（javmem.application.operations.patrol）。过了钥匙那一关以后
拒了的，一行一条记进 logs/query-service-refused.jsonl（巡检数它）；没过钥匙那一关的只计数，一分钟最多往 logs/query-service.log
记一行。同时最多 MAX_CONNECTIONS 条连接；一个请求的请求行加头要在 HEAD_LIMIT 秒里收完，身子再 BODY_LIMIT 秒，一点点发的到时
关掉（第二回专审第 6 条：不让谁都能一直占着位子）。不记问话、内容、钥匙。
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from typing import Any

from javmem import __version__
from javmem.application.query import peers
from javmem.application.query.common import QUIET_DENIED
from javmem.domain.governance.access import SEE_ALL_ENV, SEE_ALL_NAMES, see_all_names
from javmem.shared.runtime.config import ConfigError, Settings

ACL_FIELD_COUNT = 6
HTTP_BAD_REQUEST = 400
LAST_BIND_ATTEMPT = 9
MAX_SERVICE_PORT = 65535
MIN_SERVICE_PORT = 1024
WSAEACCES = 10013

DEFAULT_PORT = 17611  # 32768 以下：躲开 Windows 随手分配的、WSL 开机整段占走的那一段（12-18，见模块开头）
FORMAT = "javmem-query-service/3"
STATUS_FILE = "logs/query-service.json"  # 数据目录里的相对路径：巡检看它
LOG_FILE = "logs/query-service.log"
REFUSED_FILE = (
    "logs/query-service-refused.jsonl"  # 过了钥匙那一关以后拒了的：巡检的 query_refused 数 logs/*-refused.jsonl
)
BOT_LOG = "logs/query-log.jsonl"  # 问答日志一律记 Bot 那一本（H3.5 丁）
VIAS = (peers.GROK, peers.QBOT, peers.WAKE, peers.JAVBOT)
TOOLS = ("memory_search", "entity_card", "timeline", "relation_at", "raw_search")
NAME_LIKE = re.compile(r"[A-Za-z0-9._-]{1,64}")
NONCE = re.compile(r"[0-9a-f]{64}")
MAX_BODY = 64 * 1024
HEARTBEAT_SECONDS = 60.0
WARM_TOOL = "memory_search"  # 起来以后先热一遍：每个身份空问这一句（查一句慢一倍查的结果，12-18）
WARM_QUERY = "最近"
WARM_SLOW = 20.0  # 秒：热了这么久还没热完，记一行 warm_slow（照常开着答，旁边接着热）
WARM_PAUSE = (
    0.05  # 秒：热完一问、放了锁以后让一下（Windows 的锁不排队：不让，等着的真问会被紧接着的下一问热身抢在前面）
)
PROOF_HEADER = "X-Javmem-Proof"
ANSWER_PROOF_HEADER = "X-Javmem-Answer-Proof"
KEY_LIKE = re.compile(r"[A-Za-z0-9_-]{64}")  # --make-key 生成的那一种（384 位）：手写的好猜的钥匙不认（离线试得出来）
BROWSER_HEADERS = ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest")
IDENTITY_REFUSALS = frozenset(
    {"caller", "see_all", "via", "other_account", "unknown_origin", "origin_mismatch", "not_allowed"}
)
MAX_CONNECTIONS = 32  # 同时最多这么多条连接，满了新来的直接关（Bot 那头走老路）
TIMEOUT = 10  # 秒：回答往外写最多等这么久
HEAD_LIMIT = 5.0  # 秒：一个请求的请求行加头，从开始等算起最多这么久收完
BODY_LIMIT = 5.0  # 秒：身子再最多这么久收完
DEFAULT_WAIT, MAX_WAIT = 20.0, 120.0  # 对面说它最多等几秒（没说的照 20）
LATE_MARGIN = 0.5  # 秒：算完离对面放弃不到这么久的，也当它已经走了（它那边走老路，这边不答、不记）
COUNT_EVERY = 60.0  # 没过钥匙那一关的，最多这么多秒往日志记一行计数


# ---------- 证明（两头照同一个写法算：ask.py 抄了一份，tests/test_query_service.py 钉着一样） ----------


def canonical_data_dir(path: str | os.PathLike[str]) -> str:
    """证明里带的数据目录：真实路径，大小写不论（`Windows` 上），`\\\\?\\` 开头的长路径写法去掉那个头（第二回专审零碎）。"""
    return os.path.normcase(_plain(os.path.realpath(_plain(os.fspath(path)))))


def _plain(text: str) -> str:
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    return text[4:] if text.startswith("\\\\?\\") else text


def server_proof(key: str, client_nonce: str, server_nonce: str, port: int, data_dir: str) -> str:
    """生成本次连接中服务端的身份凭证。"""
    message = "\n".join(("javmem-query-service/3 server", client_nonce, server_nonce, str(int(port)), data_dir)).encode(
        "utf-8"
    )
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def client_proof(key: str, client_nonce: str, server_nonce: str, port: int, data_dir: str, body: bytes) -> str:
    """生成当前查询请求的客户端凭证。"""
    message = "\n".join(
        (
            "javmem-query-service/3 client",
            server_nonce,
            client_nonce,
            str(int(port)),
            data_dir,
            hashlib.sha256(body).hexdigest(),
        )
    ).encode("utf-8")
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def answer_proof(
    key: str, client_nonce: str, server_nonce: str, port: int, data_dir: str, status: int, body: bytes
) -> str:
    """过了证明以后每一个回答的证明（第二回专审第 1 条）：客户端核了才用，转手的造不了回答。"""
    message = "\n".join(
        (
            "javmem-query-service/3 answer",
            client_nonce,
            server_nonce,
            str(int(port)),
            data_dir,
            str(int(status)),
            hashlib.sha256(body).hexdigest(),
        )
    ).encode("utf-8")
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()


class Refused(Exception):
    """认身份那一关没过：kind 是哪一种（写进日志、回给对面），不带问话。客户端照这个不走老路。"""

    def __init__(self, kind: str) -> None:
        """初始化当前实例所需的配置和运行状态。"""
        super().__init__(kind)
        self.kind = kind


class Unavailable(Exception):
    """这一回答不了，可不是身份的事（配置读不了、名单没写全这类）：回 503，客户端走老路。"""

    def __init__(self, kind: str) -> None:
        """初始化当前实例所需的配置和运行状态。"""
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class ServiceSettings:
    """本机查询服务配置及身份约束。"""

    port: int
    key_file: Path
    allow_file: Path | None  # ask.json；没给的当配置不全：一律 503，客户端走老路（第二回专审第 3 条）

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ServiceSettings:
        """读取并校验查询服务所需的环境配置。"""
        env = os.environ if env is None else env
        port_text = env.get("JAVMEM_QUERY_SERVICE_PORT", "").strip()
        try:
            port = int(port_text) if port_text else DEFAULT_PORT
        except ValueError:
            raise ConfigError("JAVMEM_QUERY_SERVICE_PORT 要写成端口号") from None
        if not MIN_SERVICE_PORT <= port <= MAX_SERVICE_PORT:
            raise ConfigError("JAVMEM_QUERY_SERVICE_PORT 要在 1024 到 65535 之间")
        key_file = env.get("JAVMEM_QUERY_SERVICE_KEY_FILE", "").strip()
        if not key_file:
            raise ConfigError("没设 JAVMEM_QUERY_SERVICE_KEY_FILE（钥匙文件）")
        read_key(Path(key_file))  # 起的时候先核一遍；以后每回握手现读（换了钥匙不用重起）
        allow_file = env.get("JAVMEM_QUERY_SERVICE_ALLOW_FILE", "").strip()
        if allow_file:
            read_allowed(Path(allow_file).read_bytes() if Path(allow_file).is_file() else b"")
        return cls(port, Path(key_file), Path(allow_file) if allow_file else None)


def read_key(path: Path) -> str:
    """钥匙文件：一行，--make-key 生成的那 64 个字符（字母、数字、- 和 _）。读不了、不是 UTF-8（第二回专审第 4 条）、不是这个样子的
    报 ConfigError（消息里不带钥匙）。"""
    try:
        key = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, ValueError) as error:  # ValueError：存成别的编码（UnicodeDecodeError）
        raise ConfigError(f"钥匙文件读不了（{type(error).__name__}）") from None
    if not KEY_LIKE.fullmatch(key):
        raise ConfigError("钥匙文件里要是 --make-key 生成的那一行（64 个字符）")
    return key


def read_allowed(raw: bytes) -> dict[str, frozenset[str] | None]:
    """`ask.json` 里的名单：qbot 用 allowed，grok 用 grok_bots 里的身份（对话编号和身份对不对得上，ask.py 已经核过），wake 用
    wake（各 Waker 的连接器配的身份；没写的是 None），javbot 用 javbot（JavBot 的连接器配的身份，D400；没写的是空的：谁都不给）。
    读不通、缺 allowed、grok_bots 的，wake、javbot 写了又不是列表的报 ConfigError。"""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise ConfigError(f"ask.json 读不了（{type(error).__name__}）") from None
    allowed = data.get("allowed") if isinstance(data, dict) else None
    bots = data.get("grok_bots") if isinstance(data, dict) else None
    wake = data.get("wake") if isinstance(data, dict) else None
    javbot = data.get("javbot", []) if isinstance(data, dict) else None
    if (
        not isinstance(allowed, list)
        or not isinstance(bots, dict)
        or not (wake is None or isinstance(wake, list))
        or not isinstance(javbot, list)
    ):
        raise ConfigError("ask.json 要有 allowed（列表）和 grok_bots（对象），wake、javbot 写的话也是列表")
    return {
        peers.QBOT: frozenset(str(one) for one in allowed),
        peers.GROK: frozenset(str(one) for one in bots.values()),
        peers.WAKE: None if wake is None else frozenset(str(one) for one in wake),
        peers.JAVBOT: frozenset(str(one) for one in javbot),
    }


class AllowList:
    """ask.json 的名单：每问看一眼文件，字节变了才重读（审阅 12-14 第 4 条：加了 Bot、拿掉身份，下一问就照新的）。读不了、写坏了
    的这一问抛 Unavailable（客户端走老路），不拿旧的顶着。"""

    def __init__(self, path: Path | None) -> None:
        """初始化当前实例所需的配置和运行状态。"""
        self.path = path
        self._digest: str | None = None
        self._lists: dict[str, frozenset[str] | None] = {}
        self._lock = threading.Lock()

    def current(self) -> dict[str, frozenset[str] | None]:
        """读取当前生效的配置或身份快照。"""
        if self.path is None:  # 没设 JAVMEM_QUERY_SERVICE_ALLOW_FILE：配置不全，不是身份的事（第二回专审第 3 条）
            raise Unavailable("allow_list")
        try:
            raw = self.path.read_bytes()
        except OSError:
            raise Unavailable("allow_list") from None
        digest = hashlib.sha256(raw).hexdigest()
        with self._lock:
            if digest != self._digest:
                try:
                    self._lists = read_allowed(raw)
                except ConfigError:
                    raise Unavailable("allow_list") from None
                self._digest = digest
            return self._lists


# ---------- 认身份那一关 ----------


class Gate:
    """一个请求过不过得了（见模块开头“认身份”）。peer(对面地址, 这一头地址) 回对面进程往上一路的程序名，account(同样两个) 回对面
    进程的账户（SID），allowed() 回现在的名单，sees_all(身份) 照身份配置说它是不是看全部的：测试都换得掉。"""

    def __init__(
        self,
        port: int,
        *,
        own_sid: str | None,
        allowed: Callable[[], Mapping[str, frozenset[str] | None]],
        sees_all: Callable[[str], bool] = lambda caller: caller.lower() in SEE_ALL_NAMES,
        peer: Callable[[tuple[str, int], tuple[str, int]], list[str] | None] | None = None,
        account: Callable[[tuple[str, int], tuple[str, int]], str | None] | None = None,
    ) -> None:
        """初始化当前实例所需的配置和运行状态。"""
        self.port = port
        self.own_sid = own_sid
        self.allowed = allowed
        self.sees_all = sees_all
        self.peer = peer or _peer_chain
        self.account = account or _peer_account

    def local_only(self, headers: Mapping[str, str] | Message) -> None:
        """Host 只认 127.0.0.1、localhost 加这个口（防 DNS 重绑定）；带浏览器才带的头的不答。"""
        host = (headers.get("Host") or "").strip().lower()
        if host not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            raise Refused("host")
        if any(headers.get(name) is not None for name in BROWSER_HEADERS):
            raise Refused("browser")

    def request(self, body: Mapping[str, Any], client: tuple[str, int], server: tuple[str, int]) -> tuple[str, str]:
        """证明过了以后：回 (身份, 来路)；不给的抛 Refused，答不了的抛 Unavailable。"""
        caller, via = body.get("caller"), body.get("via")
        if not isinstance(caller, str) or not NAME_LIKE.fullmatch(caller.strip()):
            raise Refused("caller")
        caller = caller.strip()
        if caller.lower() in SEE_ALL_NAMES or self.sees_all(caller):
            raise Refused("see_all")
        if via not in VIAS:
            raise Refused("via")
        if self.own_sid is None:  # 起的时候连自己的账户都没拿到：这边的事，不是对面身份不对（第三回专审零碎）
            raise Unavailable("own_account")
        try:  # 一时查不了的（TCP 表、进程快照拿不到，表里找不到这条连接）不是身份不对：503，客户端走老路（第二回专审第 5 条）
            who = self.account(client, server)
            if who is None or who != self.own_sid:  # 查到了、打不开（别的账户）或者不一样
                raise Refused("other_account")
            chain = self.peer(client, server)
        except peers.LookupFailed:
            raise Unavailable("lookup") from None
        if not chain:
            raise Refused("unknown_origin")
        seen = peers.origin(chain)
        if seen == peers.OTHER:
            raise Refused("unknown_origin")
        if seen != via:
            raise Refused("origin_mismatch")
        names = self.allowed().get(via)
        if names is None:  # Wake 的名单还没写：配置不全，不是身份的事（JavBot 的没写是空名单，走下面拒）
            raise Unavailable("no_wake_list")
        if caller not in names:
            raise Refused("not_allowed")
        return caller, via


def _peer_chain(client: tuple[str, int], server: tuple[str, int]) -> list[str]:
    """对面进程往上一路的程序名；查不了的抛 peers.LookupFailed。"""
    return peers.chain_of(peers.tcp_owner(client, server))


def _peer_account(client: tuple[str, int], server: tuple[str, int]) -> str | None:
    """对面进程的账户；进程打不开（别的账户的）回 None；查不了的抛 peers.LookupFailed。"""
    return peers.process_sid(peers.tcp_owner(client, server))


# ---------- 程序 ----------


class QueryService:
    """常驻的那一个：设置、认身份那一关、一把锁、回答。HTTP 那一层（_Handler）只管收发。"""

    def __init__(
        self,
        settings: Settings,
        service: ServiceSettings,
        *,
        gate: Gate | None = None,
        call: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        """初始化当前实例所需的配置和运行状态。"""
        from javmem.application.query import tools
        from javmem.domain.language import segment

        self.settings = settings
        self.service = service
        self.data_dir = canonical_data_dir(settings.data_dir) if settings.data_dir is not None else ""
        self.allow = AllowList(service.allow_file)
        self.gate = gate or Gate(
            service.port, own_sid=peers.current_sid(), allowed=self.allow.current, sees_all=self._sees_all
        )
        self.call = call or tools.call_tool
        self.defer = tools.DEFER_LOG
        self.lock = threading.Lock()
        segment.share_base(True)  # 一个进程答所有身份：切词的底词典共用一份，每个身份只另记自己的词
        self.started = datetime.now(timezone.utc).astimezone()
        self._counts: Counter[str] = Counter()
        self._counted_at = time.monotonic()
        self._count_lock = threading.Lock()

    def key(self) -> str:
        """钥匙每回现读（换了钥匙不用重起；审阅 12-14 第 4 条）。读不了、不像钥匙的抛 Unavailable（客户端走老路）。"""
        try:
            return read_key(self.service.key_file)
        except ConfigError:
            raise Unavailable("key") from None

    def _sees_all(self, caller: str) -> bool:
        """看全部的身份（javmem.domain.governance.access.see_all_names：cc、supervisor，加身份配置里 partitions 或 sensitive 是 "*" 的；巡检、老路
        用的是同一个判断）。身份配置读不了：配置的事，抛 Unavailable（客户端走老路，老路那边一样读不了就不答）。"""
        names = see_all_names(self.settings)
        if names is None:
            raise Unavailable("access")
        return caller in names or caller.lower() in SEE_ALL_NAMES

    def answer(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        caller: str,
        *,
        deadline: float,
        send: Callable[[int, Mapping[str, Any]], bool],
    ) -> None:
        """在锁里答、记、回：问答日志那一行先放着（tools.DEFER_LOG），算完已经过了对面等的时候，不记、不回（它走了老路，那边记），
        没过的先记、再回（回完对面马上去看日志，也看得到这一行）。"""
        settings = replace(self.settings, caller=caller, query_log=BOT_LOG)
        pending: list[Callable[[], None]] = []
        with self.lock:
            token = self.defer.set(pending)
            try:
                result = self.call(tool, arguments, settings=settings)
            finally:
                self.defer.reset(token)
            if time.monotonic() > deadline:
                self.count("late")
                send(503, {"unavailable": "late"})
                return
            for write in pending:
                write()
            send(200, result)

    def warm(self, stop: threading.Event | None = None) -> None:
        """起来以后先热一遍（查一句慢一倍查的结果，12-18）：刚重启、刚起的头一两问要等几秒（主图没读进内存、向量服务、切词词典、
        账本视图都是冷的）。给 ask.json 名单上每个身份（各路合起来，看全部的身份不问）空问一句 WARM_QUERY：不记问答日志
        （query_log 是 None），也不记被拒日志（QUIET_DENIED），在锁里一问一问地来，每问放了锁让一下（WARM_PAUSE），热的时候来的真问最多
        等一问。没答成的（抛出来的、回 ok 是假的）只记个数，照常开着；停的时候不接着热。
        query-service.log 记一行 warm：几个身份、几个没成、几秒（名单读不了的不热，记 why）。热了 WARM_SLOW 秒还没热完的，先记一行
        warm_slow（热到第几个、几秒）：程序早就开着答了，只是说一声，接着热。"""
        started = time.monotonic()
        try:
            lists = self.allow.current()
            names = sorted({name for one in lists.values() if one for name in one} - {""})
            names = [name for name in names if not self._sees_all(name)]
        except Unavailable as error:
            self.log(kind="warm", identities=0, failed=0, seconds=0.0, why=error.kind)
            return
        failed, slow = 0, False
        quiet = QUIET_DENIED.set(
            True
        )  # 热身问的不记被拒日志（名单上占着、身份配置里还没有的名字），巡检的 query_refused 不数它
        try:
            for done, name in enumerate(names):
                if stop is not None and stop.is_set():
                    break
                spent = time.monotonic() - started
                if not slow and spent > WARM_SLOW:  # 只记一回：不拖着不答（热在旁边的线程里），接着热
                    slow = True
                    self.log(kind="warm_slow", done=done, identities=len(names), seconds=round(spent, 2))
                settings = replace(self.settings, caller=name, query_log=None)
                with self.lock:
                    try:
                        result = self.call(WARM_TOOL, {"query": WARM_QUERY}, settings=settings)
                    except Exception:  # noqa: BLE001 热不成不碍事：真问来了照常答
                        result = None
                if (
                    not isinstance(result, dict) or result.get("ok") is False
                ):  # 抛出来的、工具回没答成的（身份不认、账本连不上）都算没成
                    failed += 1
                time.sleep(WARM_PAUSE)
        finally:
            QUIET_DENIED.reset(quiet)
        self.log(kind="warm", identities=len(names), failed=failed, seconds=round(time.monotonic() - started, 2))

    def health(self) -> dict[str, Any]:
        """返回查询服务可用状态。"""
        return {
            "ok": True,
            "format": FORMAT,
            "pid": os.getpid(),
            "version": __version__,
            "port": self.service.port,
            "started_at": self.started.isoformat(timespec="seconds"),
        }

    def _append(self, relative: str, row: Mapping[str, object]) -> None:
        data_dir = self.settings.data_dir
        if data_dir is None:
            return
        try:
            path = data_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def log(self, **fields: object) -> None:
        """日志一行（时刻、种类、来路、程序名）：不记问话、内容、钥匙。写不下也照样往下走。"""
        self._append(LOG_FILE, {"time": _now(), **fields})

    def refused(self, kind: str, identity: object, via: object, chain: list[str]) -> None:
        """过了钥匙那一关以后拒了的：记进 logs/query-service-refused.jsonl（巡检的 query_refused 数它），格式跟 ask.py 那本一样。"""
        self._append(
            REFUSED_FILE,
            {
                "time": _now(),
                "identity": identity if isinstance(identity, str) and NAME_LIKE.fullmatch(identity) else "?",
                "reason": kind,
                "via": via if via in VIAS else "?",
                "chain": list(chain)[: peers.MAX_CHAIN],
            },
        )

    def count(self, kind: str) -> None:
        """没过钥匙那一关的、连接满了的、连接断了的：只计数，一分钟最多记一行（审阅 12-14 第 6 条：不让谁都能一直写盘）。"""
        with self._count_lock:
            self._counts[kind] += 1
            if time.monotonic() - self._counted_at < COUNT_EVERY:
                return
            counts, self._counts = dict(self._counts), Counter()
            self._counted_at = time.monotonic()
        self.log(kind="counted", counts=counts)

    def beat(self) -> None:
        """还活着：写一回 logs/query-service.json（先写旁边的临时文件再换上）。"""
        data_dir = self.settings.data_dir
        if data_dir is None:
            return
        status = {**self.health(), "alive_at": _now()}
        path = data_dir / STATUS_FILE
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(path.name + ".part")
            part.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(part, path)
        except OSError:
            pass


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class _Deadline(io.RawIOBase):
    """从连接上收的那一层：每收一回都只等到 handler.deadline 为止（不是每回各等一份），一点点发的到点就算超时（第二回专审第 6 条）。"""

    def __init__(self, handler: _Handler) -> None:
        super().__init__()
        self.handler = handler

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        left = self.handler.deadline - time.monotonic()
        if left <= 0:
            self.handler.service.count("slow")
            raise TimeoutError("没在时限里收完")
        self.handler.connection.settimeout(left)
        try:
            return self.handler.connection.recv_into(buffer)
        except TimeoutError:
            self.handler.service.count("slow")
            raise


class _Handler(BaseHTTPRequestHandler):
    server_version = "javmem-query"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = TIMEOUT  # 秒：往外写回答最多等这么久（收的那一头照 deadline，见 _Deadline）
    nonces: tuple[str, str] | None = None  # 这一条连接上握过手的（客户端的、这边的随机数），只用一回
    greeted = False  # 这一条连接上握过一回手了：一条连接只许握手一回、问一回（第三回专审第 4 条）
    deadline = 0.0  # 这一回最晚收到什么时候（time.monotonic）

    def setup(self) -> None:
        super().setup()
        self.rfile = io.BufferedReader(_Deadline(self))

    def handle_one_request(self) -> None:
        self.deadline = time.monotonic() + HEAD_LIMIT  # 请求行加头：从开始等算起
        super().handle_one_request()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - 不记访问日志（路径、对面）
        return

    @property
    def service(self) -> QueryService:
        return self.server.service  # type: ignore[attr-defined]

    @property
    def port(self) -> int:
        """这边开着的口（证明里带的那个）。"""
        return int(self.server.server_address[1])  # type: ignore[index]

    def _send(
        self,
        status: int,
        payload: Mapping[str, Any],
        prove: tuple[str, tuple[str, str]] | None = None,
        close: bool = False,
    ) -> bool:
        """回一条；prove 是 (钥匙, 两个随机数)：给了的头里带上这个回答的证明；close（或者 400 以上）回完就关这条连接。对面已经断了的
        回 False（不往标准错误打报错）。"""
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except (
            UnicodeEncodeError
        ):  # 记忆里有写不进 UTF-8 的字（单独的代理项）：整条转义着写，照样是合法的 JSON（同 mcp.encode）
            body = json.dumps(payload).encode("ascii")
        try:
            self.connection.settimeout(TIMEOUT)  # 收的时候设的时限是剩下的那一点：往外写另算
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if prove is not None:
                key, (theirs, mine) = prove
                self.send_header(
                    ANSWER_PROOF_HEADER, answer_proof(key, theirs, mine, self.port, self.service.data_dir, status, body)
                )
            if (
                status >= HTTP_BAD_REQUEST or close
            ):  # 拒了、写得不对、出错：回完就关这条连接（身子可能没读完，留着会把剩下的当成下一个请求）；
                # 答完了的（health、工具）也关：一条连接只许握手一回、问一回，不让谁都能隔几秒发一个完整的请求一直占着位子
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            return True
        except OSError:
            self.close_connection = True
            self.service.count("connection_error")
            return False

    def _drain(self) -> None:
        """回错以前把身子读掉（最多 MAX_BODY）：Windows 上带着没读的字关连接是重置，对面可能连这一回的答都收不到。"""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if 0 < length <= MAX_BODY:
            self.deadline = time.monotonic() + BODY_LIMIT
            try:
                self.rfile.read(length)
            except OSError:  # 超时（TimeoutError）也在里面
                pass

    def _early(self) -> bool:
        """头那几样：只在本机、不是浏览器、只收 JSON。不过的只计数（不查进程链、不一条条记），回完关连接。"""
        try:
            self.service.gate.local_only(self.headers)
        except Refused as refused:
            self.service.count(refused.kind)
            self._drain()
            self._send(403, {"refused": refused.kind})
            return False
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            self.service.count("content_type")
            self._drain()
            self._send(400, {"unavailable": "content_type"})
            return False
        return True

    def _body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BODY:
            self.service.count("body_size")
            self._send(400, {"error": "body_size"})
            return None
        self.deadline = time.monotonic() + BODY_LIMIT  # 身子另给一份时限
        try:
            raw = self.rfile.read(length)
        except OSError:  # 超时（TimeoutError）也在里面：没在时限里发完，关掉
            self.close_connection = True
            return None
        if len(raw) != length:  # 对面没发完就关了
            self.close_connection = True
            return None
        return raw

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/v1/health":
            self._send(404, {"error": "not_found"})
            return
        try:
            self.service.gate.local_only(self.headers)
        except Refused as refused:
            self.service.count(refused.kind)
            self._send(403, {"refused": refused.kind})
            return
        self._send(200, self.service.health(), close=True)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/v1/hello":
            self._hello()
        elif self.path == "/v1/tool":
            self._tool()
        else:
            self._send(404, {"error": "not_found"})

    def _hello(self) -> None:
        """握手头一步：对面给个随机数，这边回自己的随机数和证明（钥匙不发出去）。一条连接只握一回手：第二回 400、关掉。"""
        self.nonces = None
        if not self._early():
            return
        if self.greeted:
            self.service.count("hello_again")
            self._drain()
            self._send(400, {"error": "hello_again"})
            return
        self.greeted = True
        raw = self._body()
        if raw is None:
            return
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            body = None
        nonce = body.get("nonce") if isinstance(body, dict) else None
        if not isinstance(nonce, str) or not NONCE.fullmatch(nonce):
            self.service.count("bad_hello")
            self._send(400, {"error": "bad_request"})
            return
        try:
            key = self.service.key()
        except Unavailable as missing:
            self._send(503, {"unavailable": missing.kind})
            return
        mine = secrets.token_hex(32)
        self.nonces = (nonce, mine)
        self._send(
            200,
            {
                "format": FORMAT,
                "nonce": mine,
                "proof": server_proof(key, nonce, mine, self.port, self.service.data_dir),
            },
        )

    def _tool(self) -> None:
        """握手第二步：身子带着对面的证明。证明对了才看身份、才答。"""
        started = time.monotonic()
        nonces, self.nonces = self.nonces, None  # 只用这一回
        if not self._early():
            return
        raw = self._body()
        if raw is None:
            return
        if nonces is None:
            self.service.count("no_hello")
            self._send(401, {"unavailable": "no_hello"})
            return
        try:
            key = self.service.key()
        except Unavailable as missing:
            self._send(503, {"unavailable": missing.kind})
            return
        given = (self.headers.get(PROOF_HEADER) or "").strip().lower()
        expected = client_proof(key, nonces[0], nonces[1], self.port, self.service.data_dir, raw)
        if not hmac.compare_digest(given.encode("ascii", "replace"), expected.encode("ascii")):
            self.service.count("proof")
            self._send(401, {"unavailable": "proof"})
            return

        def send(
            status: int, payload: Mapping[str, Any]
        ) -> bool:  # 过了证明以后的回答都带证明（第二回专审第 1 条），答完就关
            return self._send(status, payload, prove=(key, nonces), close=True)

        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            body = None
        if not isinstance(body, dict) or body.get("tool") not in TOOLS or not isinstance(body.get("arguments"), dict):
            send(400, {"error": "bad_request"})
            return
        wait = body.get("wait", DEFAULT_WAIT)
        wait = (
            float(wait)
            if isinstance(wait, (int, float)) and not isinstance(wait, bool) and 1 <= wait <= MAX_WAIT
            else DEFAULT_WAIT
        )
        client = (str(self.client_address[0]), int(self.client_address[1]))
        server = (str(self.server.server_address[0]), int(self.server.server_address[1]))  # type: ignore[index]
        try:
            caller, via = self.service.gate.request(body, client, server)
        except Refused as refused:
            try:
                chain = self.service.gate.peer(client, server) or []
            except peers.LookupFailed:
                chain = []
            self.service.refused(refused.kind, body.get("caller"), body.get("via"), chain)
            send(403, {"refused": refused.kind})
            return
        except Unavailable as missing:
            send(503, {"unavailable": missing.kind})
            return
        try:
            self.service.answer(
                str(body["tool"]), body["arguments"], caller, deadline=started + wait - LATE_MARGIN, send=send
            )
        except Exception as error:  # noqa: BLE001 - 想不到的错：记种类，回 500，客户端走老路
            self.service.log(kind="error", error=type(error).__name__, tool=body["tool"], via=via)
            send(500, {"error": "internal"})


class _Server(ThreadingHTTPServer):
    """只开在 127.0.0.1；Windows 上独占这个地址加口（SO_EXCLUSIVEADDRUSE：别的程序不能再绑 127.0.0.1 的同一个口。挡不住别人绑
    通配地址、IPv6 的同一个口：起来时、客户端每回问以前都看一眼，有就不用）。同时最多 MAX_CONNECTIONS 条连接；连接断了这类错
    只计数，不往标准错误打整段报错。"""

    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 64  # 几个 Bot 同时问：排队等接的多留一些（排满了 Windows 直接回“拒绝”，那一问就走了老路）

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._active = 0
        self._counted: set[int] = set()
        self._active_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request: Any, client_address: Any) -> bool:
        with self._active_lock:
            if self._active >= MAX_CONNECTIONS:
                full = True
            else:
                full = False
                self._active += 1
                self._counted.add(id(request))
        if full:
            self.service.count("too_many")  # type: ignore[attr-defined]
        return not full

    def close_request(self, request: Any) -> None:
        with self._active_lock:
            if id(request) in self._counted:
                self._counted.discard(id(request))
                self._active -= 1
        super().close_request(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        self.service.count("connection_error")  # type: ignore[attr-defined]


def make_server(service: QueryService) -> _Server:
    """仅在本机回环地址创建查询服务。"""
    httpd = _Server(("127.0.0.1", service.service.port), _Handler)
    httpd.service = service  # type: ignore[attr-defined]
    return httpd


def _heartbeat(service: QueryService, stop: threading.Event) -> None:
    while not stop.wait(0):
        service.beat()
        if stop.wait(HEARTBEAT_SECONDS):
            return


def make_key(path: Path, *, force: bool = False) -> None:
    """装的时候用：生成一把钥匙写进 path（一行，随机 64 个字符），Windows 上把这个文件收紧到当前用户、管理员、SYSTEM（去掉继承的
    权限，原来带着的别的条目也一概不留，见 _tighten_key_file）。已经有了的不盖；force 先删掉原来的再建（别的账户建的那个文件，换主人、
    去掉它原来的权限；审阅 12-14 第 10 条），建完核一遍只有那三个。钥匙不打出来。出错抛 ConfigError。"""
    if path.exists() and not force:
        raise ConfigError(f"{path} 已经有了：要换一把加 --force（换了以后下一回握手就用新的，不用重起常驻程序）")
    if path.exists():
        try:
            path.unlink()
        except OSError as error:
            raise ConfigError(
                f"原来的钥匙文件删不掉（{type(error).__name__}：别的账户建的？），让管理员删了再来"
            ) from None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    if sys.platform == "win32":
        # 先收紧一个空文件，再往里写：钥匙从来不在别人读得到的文件里待过
        own = peers.current_sid()
        try:
            tightened = bool(own) and _tighten_key_file(path, own)
        except Exception:  # noqa: BLE001 想不到的错也当收紧不了：照样删了、报错，不留半截文件
            tightened = False
        if not tightened or key_file_readers(path) != {own, "S-1-5-32-544", "S-1-5-18"}:
            path.unlink(missing_ok=True)
            raise ConfigError("钥匙文件收紧不了权限（换权限表没成，或者核下来不只那三个），删了没留")
    with path.open("r+", encoding="utf-8", newline="\n") as handle:
        handle.write(secrets.token_urlsafe(48) + "\n")
        handle.truncate()


def _tighten_key_file(path: Path, own: str) -> bool:
    """Windows：把 path 的整张权限表一下子换成正好三条（own、管理员、SYSTEM 各全权），表标成不继承；原来有什么一概不留。成了回 True。
    原来照 icacls /inheritance:r /grant:r 一条条换：那只去掉标着继承的、只换点了名的那三个，GitHub 上 Windows 那台新建的文件带着一条
    没标继承的 S-1-3-4（OWNER RIGHTS），换不掉，核出来四个（12-15）。S-1-3-4 不认：它给的是文件现在的主人，主人能换成别的账户。"""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"D:P(A;;FA;;;{own})(A;;FA;;;BA)(A;;FA;;;SY)", 1, ctypes.byref(descriptor), None
    ):  # 1：SDDL_REVISION_1
        return False
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if (
            not advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
            )
            or not present
            or not dacl
        ):
            return False
        # SE_FILE_OBJECT = 1；DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION：只换权限表，标成不继承上一层
        return advapi32.SetNamedSecurityInfoW(str(path), 1, 0x00000004 | 0x80000000, None, None, dacl, None) == 0
    finally:
        kernel32.LocalFree(descriptor)


def key_file_readers(path: Path) -> set[str] | None:
    """钥匙文件的权限给了谁（SID 的集合，都是 S-1-… 的写法）；还从上一层继承的、读不出来的回 None。照 icacls /save 出的 SDDL 认，
    不认显示的名字（显示的名字跟着系统语言变）。SDDL 里有的账户写成两个字母的简写（SY、BA，本机内置的 Administrator 是 LA……），
    都交给 Windows 换成 S-1-… 的写法（跟 peers 取 SID 用的同一套）：原来只认 SY、BA，当前账户是本机内置的 Administrator 时
    （GitHub 的 runneradmin 就是），核不过、make_key 删了钥匙（12-14）。换不了的当读不出来。"""
    import subprocess
    import tempfile

    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    with tempfile.TemporaryDirectory() as folder:
        saved = Path(folder) / "acl.txt"
        done = subprocess.run(["icacls", str(path), "/save", str(saved)], capture_output=True, check=False)
        if done.returncode != 0 or not saved.is_file():
            return None
        text = saved.read_bytes().decode("utf-16-le", "replace")
    sddl = next((line.strip() for line in text.splitlines() if line.strip().startswith("D:")), "")
    if not sddl.startswith("D:P"):  # 没去掉继承
        return None
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    def spelled_out(sid: str) -> str | None:
        """简写（或者本来就是 S-1-… 的）照 Windows 换成 S-1-… 的写法；换不了的回 None。"""
        binary = ctypes.c_void_p()
        if not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(binary)):
            return None
        try:
            out = ctypes.c_void_p()
            if not advapi32.ConvertSidToStringSidW(binary, ctypes.byref(out)):
                return None
            try:
                return ctypes.wstring_at(out.value)
            finally:
                kernel32.LocalFree(out)
        finally:
            kernel32.LocalFree(binary)

    readers = set()
    for ace in re.findall(r"\(([^()]*)\)", sddl):
        fields = ace.split(";")
        if len(fields) < ACL_FIELD_COUNT or fields[0] != "A":  # 不是“允许”的条目（建的时候不会有）：认不了，当读不出来
            return None
        sid = spelled_out(fields[5])
        if sid is None:  # 认不出是哪个账户：当读不出来（make_key 照旧当收紧不了）
            return None
        readers.add(sid)
    return readers


def _check_see_all(ask_json: str) -> int:
    """--see-all：照身份配置列出看全部的身份（javmem.domain.governance.access.see_all_names）；给了 ask.json 的，跟 allowed、grok_bots 的身份、wake、
    javbot 取交集，不是空的退出码 1（第三回专审第 2 条：认法比以前宽，sensitive 写 "*" 的也算，用这种身份的 Bot 一换上就查不了）。
    没配身份配置、身份配置读不了、ask.json 读不了或者哪一样写得不对（allowed、wake、javbot 要是身份名的列表，grok_bots 要是对象、值是身份名；
    名字两头的空白不算）的，退出码 2，说清是哪一样（第四回专审第 4 条）。Wake 上每个连接器配的身份就是 wake 那一栏，先写成草稿再核。"""

    def bad(why: str) -> int:
        print(f"javmem 常驻查询程序：{why}", file=sys.stderr, flush=True)
        return 2

    try:
        settings = Settings.from_env()
    except ConfigError as error:
        return bad(f"配置不对（{error}）")
    if settings.access_file is None:
        return bad("没配身份配置（JAVMEM_ACCESS_FILE），核不了：经启动脚本跑")
    names = see_all_names(settings)
    if names is None:
        return bad("身份配置读不了")
    print("看全部的身份：" + "、".join(sorted(names)), flush=True)
    if not ask_json:
        return 0
    try:
        data = json.loads(Path(ask_json).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as error:
        return bad(f"{ask_json} 读不了（{type(error).__name__}）")
    if not isinstance(data, dict):
        return bad(f"{ask_json} 最外面要是 {{…}}")

    def identities(value: object) -> list[str] | None:
        if not isinstance(value, list) or not all(
            isinstance(one, str) and NAME_LIKE.fullmatch(one.strip()) for one in value
        ):
            return None
        return [one.strip() for one in value]

    allowed = identities(data.get("allowed"))
    if allowed is None:
        return bad(f"{ask_json}：allowed 要是身份名的列表")
    bots = data.get("grok_bots")
    grok = identities(list(bots.values())) if isinstance(bots, dict) else None
    if grok is None:
        return bad(f"{ask_json}：grok_bots 要是对象（对话编号: 身份名）")
    wake = identities(data["wake"]) if "wake" in data else []
    if wake is None:
        return bad(f"{ask_json}：wake 要是身份名的列表")
    javbot = identities(data["javbot"]) if "javbot" in data else []
    if javbot is None:
        return bad(f"{ask_json}：javbot 要是身份名的列表")
    groups = {"allowed": allowed, "grok_bots": grok, "wake": wake, "javbot": javbot}
    bad_groups = {
        key: sorted({one for one in values if one in names or one.lower() in SEE_ALL_NAMES})
        for key, values in groups.items()
    }
    clash = {key: found for key, found in bad_groups.items() if found}
    for key, found in clash.items():
        print(
            f"!! {ask_json} 的 {key} 里有看全部的身份：{'、'.join(found)}（Bot 的路上一律不给：先改身份配置或者名单）",
            flush=True,
        )
    if not clash:
        print(f"{ask_json}：allowed、grok_bots、wake、javbot 里都没有看全部的身份", flush=True)
    return 1 if clash else 0


def _not_started(settings: Settings, why: str) -> None:
    """起不来：记一行到数据目录的 logs/query-service.log（为什么；消息里不带钥匙）。写不下就算了。"""
    if settings.data_dir is None:
        return
    try:
        path = settings.data_dir / LOG_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {"time": _now(), "kind": "not_started", "reason": "config", "error": why}, ensure_ascii=False
                )
                + "\n"
            )
    except OSError:
        pass


CHANGE_PORT = "换口就是设 JAVMEM_QUERY_SERVICE_PORT（32768 以下）"


def port_trouble(port: int, error: OSError) -> tuple[str, str, dict[str, object]]:
    """口绑不上：说清是哪一种（12-18 那回说“多半另一个已经开着”，其实是 WSL 开机划走了那一段，把人带偏了）。回 (reason, 那句话,
    记进日志的几栏)：有程序在听的 port_in_use，报进程号、程序名；没有谁在听的 port_blocked，叫人看系统保留的口段、WSL，或者换口。
    看不了谁在听（TCP 表拿不到、不是 Windows）的 port_unclear，两种都提。程序文件是 Windows 给的路径，照 Windows 的规矩取名字
    （PureWindowsPath），不拿本机的 Path：在 Linux 上跑测试时 Path 不认反斜杠，取出来是整条路径（12-19 PR #14 的 CI）。"""
    code = getattr(error, "winerror", None) or getattr(error, "errno", None)
    found = peers.listeners(port)
    if found:
        pids = sorted({pid for _, pid in found})
        names = [
            f"{pid}（{PureWindowsPath(image).name}）" if (image := peers.process_image(pid)) else str(pid)
            for pid in pids
        ]
        said = (
            f"口 {port} 开不了（{type(error).__name__} {code}）：已经有进程在听，进程号 {'、'.join(names)}，"
            f"多半另一个常驻查询程序已经开着；不是它的话停了那个程序，或者{CHANGE_PORT}"
        )
        return "port_in_use", said, {"pids": pids, "error": code}
    blocked = (
        "多半被系统或 WSL 划走了（看 netsh int ipv4 show excludedportrange protocol=tcp；WSL 镜像联网开机占的那一段"
        f"那里看不见），{CHANGE_PORT}"
    )
    if found is None:
        said = (
            f"口 {port} 开不了（{type(error).__name__} {code}）：看不出有没有谁在听（TCP 表拿不到）；有程序在听的话多半另一个"
            f"已经开着，没有的话{blocked}"
        )
        return "port_unclear", said, {"error": code}
    said = f"口 {port} 开不了（{type(error).__name__} {code}）：没有谁在听，却绑不上，{blocked}"
    return "port_blocked", said, {"error": code}


def main(argv: list[str] | None = None) -> int:
    """启动常驻查询服务并返回进程退出码。"""
    parser = argparse.ArgumentParser(
        prog="python -m javmem query-service", description="常驻查询程序（只在本机 127.0.0.1 上答）"
    )
    parser.add_argument(
        "--make-key", metavar="文件", help="装的时候用：生成钥匙文件（只给你、管理员、SYSTEM），不起程序"
    )
    parser.add_argument(
        "--force", action="store_true", help="跟 --make-key 一起：已经有钥匙文件也换一把（先删掉原来的）"
    )
    parser.add_argument(
        "--see-all",
        metavar="ask.json",
        nargs="?",
        const="",
        default=None,
        help="装的时候核：照身份配置列出看全部的身份；给了 ask.json 的，再跟它的 allowed、grok_bots、wake 取交集，"
        "不是空的退出码 1（这些身份 Bot 的路上一律不给）",
    )
    args = parser.parse_args(argv)
    if args.see_all is not None:
        return _check_see_all(args.see_all)
    if args.make_key:
        try:
            make_key(Path(args.make_key), force=args.force)
        except ConfigError as error:
            print(f"javmem 常驻查询程序：{error}", file=sys.stderr, flush=True)
            return 2
        print(f"钥匙放好了：{args.make_key}（只给你、管理员、SYSTEM；钥匙本身不打出来）", flush=True)
        return 0
    os.environ[SEE_ALL_ENV] = (
        "never"  # 它只答 Bot：看全部的身份查询那一层也一律不给，哪怕它被以管理员身份起了（第三回专审第 8 条）
    )
    try:
        settings = Settings.from_env()
        settings.require_data_dir()
    except ConfigError as error:
        print(f"javmem 常驻查询程序：配置不对（{error}），不起", file=sys.stderr, flush=True)
        return 2
    try:
        service = QueryService(settings, ServiceSettings.from_env())
    except (
        ConfigError
    ) as error:  # 钥匙读不了、不是那个样子（第二回专审第 4 条）这类：照实记进它的日志再退出，巡检报“没开着”
        _not_started(settings, str(error))
        print(f"javmem 常驻查询程序：配置不对（{error}），不起", file=sys.stderr, flush=True)
        return 2
    port = service.service.port
    wide = peers.wide_listeners(peers.listeners(port) or [])
    if wide:  # 审阅 12-14 第 1 条：同一个口上已经有通配地址、IPv6 在听，这边一停连接就归它：不起，让巡检报出来
        service.log(kind="not_started", reason="wide_listener", addresses=wide, port=port)
        print(
            f"javmem 常驻查询程序：口 {port} 上已经有 {'、'.join(wide)} 在听（不是只听本机的），不起",
            file=sys.stderr,
            flush=True,
        )
        return 3
    httpd = None
    for attempt in range(10):  # 上一个刚停、口还没放：等一会儿再绑
        try:
            httpd = make_server(service)
            break
        except OSError as error:
            if (
                getattr(error, "winerror", None) == WSAEACCES or attempt == LAST_BIND_ATTEMPT
            ):  # 10013 WSAEACCES：等也没用
                reason, said, fields = port_trouble(port, error)
                service.log(kind="not_started", reason=reason, port=port, **fields)
                print(f"javmem 常驻查询程序：{said}，不起", file=sys.stderr, flush=True)
                return 3
            time.sleep(1)
    assert httpd is not None
    stop = threading.Event()
    beating = threading.Thread(target=_heartbeat, args=(service, stop), name="javmem-query-heartbeat", daemon=True)
    beating.start()
    service.log(kind="start", pid=os.getpid(), port=port, version=__version__)
    threading.Thread(
        target=service.warm, args=(stop,), name="javmem-query-warm", daemon=True
    ).start()  # 口占住了再热，不挡着答
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
        service.log(kind="stop", pid=os.getpid())
    return 0


if __name__ == "__main__":
    sys.exit(main())
