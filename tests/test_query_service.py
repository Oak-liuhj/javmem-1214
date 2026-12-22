"""常驻查询程序（F2，H3.23 第四段，javmem.application.query.service）：握手（钥匙不发出去，审阅 12-14 第 1 条）、答的跟直接调工具一字不差、
认身份那一关挡什么、配置改了照新的、看着它的那几样。名字、句子都是编的（tests/query_world.py 那个小世界）。对面是哪个进程（进程链）、
哪个账户的，测试里换成假的：跑测试的这个程序不在 Grok、QBot、QoderWake 底下。
"""

from __future__ import annotations

import http.client
import json
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest
from helpers import REPO_ROOT, World, as_json, needs_ops
from query_world import build_world

from javmem.application.query import peers, tools
from javmem.application.query import service as qs
from javmem.domain.language import segment

KEY = ("made-up-key-for-tests-only-" * 3)[:64]  # 跟 --make-key 生成的一个样子：64 个字母、数字、- 和 _
OWN = "S-1-5-21-2031-0307-0001-1001"  # 编的账户
WAKE_CHAIN = ["python.exe", "qodercli-wake.exe", "qoderwake.exe"]
GROK_CHAIN = ["python.exe", "powershell.exe", "grok bot.exe"]
# JavBot（OpenMausBot）开机自启起来、机器人跑 Codex 起的连接器（D400；12-18 那回从终端起的多了 claude.exe，这里不靠它）
JAVBOT_CHAIN = ["python.exe", "python.exe", "codex.exe", "node.exe", "openmausbot.exe", "openmausbot.exe", "explorer.exe"]
UUID = "00000000-0000-4000-8000-0000000000a1"  # 编的 Grok 对话编号
ALLOW = {"startup": "Q:\\javmem\\bin\\javmem-prod.ps1", "allowed": [], "grok_bots": {UUID: "desk-bot"},
         "wake": ["desk-bot", "books-bot", "owner-console"]}
WINDOWS = sys.platform == "win32"


@pytest.fixture(scope="module")
def qworld(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_world(tmp_path_factory.mktemp("query-service"))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Running:
    """一个开在随便一个口上的常驻程序：进程链、账户照 chain、account 给（假的）；钥匙文件、ask.json 在自己的临时目录里。"""

    def __init__(self, world: World, chain: list[str] | None = WAKE_CHAIN, *, account: str | None = OWN,
                 allow: dict | None = None) -> None:
        self.world, self.chain, self.account = world, chain, account
        self.folder = Path(tempfile.mkdtemp(prefix="query-service-"))
        self.key_file = self.folder / "query-service.key"
        self.key_file.write_text(KEY + "\n", encoding="utf-8")
        self.allow_file = self.folder / "ask.json"
        self.allow_file.write_text(json.dumps(ALLOW if allow is None else allow), encoding="utf-8")
        port = free_port()
        self.service_settings = qs.ServiceSettings(port, self.key_file, self.allow_file)
        self.service = qs.QueryService(replace(world.settings, caller=None), self.service_settings)
        self.peer_calls = 0
        self.lookup_fails = False  # 这台电脑一时查不了（TCP 表、进程快照拿不到）

        def peer(client: tuple[str, int], server: tuple[str, int]) -> list[str]:
            self.peer_calls += 1
            if self.lookup_fails or self.chain is None:
                raise peers.LookupFailed("编的")
            return self.chain

        def account(client: tuple[str, int], server: tuple[str, int]) -> str | None:
            if self.lookup_fails:
                raise peers.LookupFailed("编的")
            return self.account

        self.service.gate = qs.Gate(port, own_sid=OWN, allowed=self.service.allow.current, sees_all=self.service._sees_all,
                                    peer=peer, account=account)
        self.httpd = qs.make_server(self.service)
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @property
    def port(self) -> int:
        return self.service_settings.port

    def connect(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)

    def hello(self, conn: http.client.HTTPConnection, key: str = KEY, data_dir: Path | None = None, *,
              valid: bool = True) -> tuple[str, str]:
        """握手头一步：回 (客户端的随机数, 那边的随机数)；那边的证明照 key、data_dir 核过：valid 说该不该对得上。"""
        mine = secrets.token_hex(32)
        conn.request("POST", "/v1/hello", body=json.dumps({"nonce": mine}).encode("ascii"),
                     headers={"Content-Type": "application/json"})
        reply = conn.getresponse()
        hello = json.loads(reply.read().decode("utf-8"))
        assert reply.status == 200 and hello["format"] == qs.FORMAT
        expected = qs.server_proof(key, mine, hello["nonce"], self.port, qs.canonical_data_dir(data_dir or self.world.data))
        assert (hello["proof"] == expected) == valid
        return mine, hello["nonce"]

    def tool(self, conn: http.client.HTTPConnection, body: object, nonces: tuple[str, str] | None, *, key: str = KEY,
             headers: dict | None = None) -> tuple[int, dict, str]:
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=True).encode("ascii")
        sent = {"Content-Type": "application/json"}
        data_dir = qs.canonical_data_dir(self.world.data)
        if nonces is not None:
            sent[qs.PROOF_HEADER] = qs.client_proof(key, nonces[0], nonces[1], self.port, data_dir, raw)
        sent.update({name: value for name, value in (headers or {}).items() if value is not None})
        if "Host" in sent:
            conn.putrequest("POST", "/v1/tool", skip_host=True, skip_accept_encoding=True)
            for name, value in sent.items():
                conn.putheader(name, value)
            conn.putheader("Content-Length", str(len(raw)))
            conn.endheaders(raw)
        else:
            conn.request("POST", "/v1/tool", body=raw, headers=sent)
        reply = conn.getresponse()
        data = reply.read()
        if nonces is not None and reply.status != 401:  # 过了证明的：每个回答都带证明，照这边的钥匙、随机数、口核得上（第二回专审第 1 条）
            expected = qs.answer_proof(key, nonces[0], nonces[1], self.port, data_dir, reply.status, data)
            assert reply.getheader(qs.ANSWER_PROOF_HEADER) == expected
        return reply.status, json.loads(data.decode("utf-8")), (reply.getheader("Connection") or "").lower()

    def ask(self, body: object, **kwargs: object) -> tuple[int, dict]:
        """一回完整的：握手、带证明问。"""
        conn = self.connect()
        try:
            status, answer, _ = self.tool(conn, body, self.hello(conn), **kwargs)  # type: ignore[arg-type]
            return status, answer
        finally:
            conn.close()

    def get(self, path: str = "/v1/health", headers: dict[str, str] | None = None) -> tuple[int, dict]:
        conn = self.connect()
        try:
            conn.request("GET", path, headers=headers or {})
            reply = conn.getresponse()
            return reply.status, json.loads(reply.read().decode("utf-8"))
        finally:
            conn.close()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        segment.share_base(False)
        shutil.rmtree(self.folder, ignore_errors=True)  # 编的钥匙、ask.json 不留在临时目录里（第二回专审零碎）


@pytest.fixture
def running(qworld: World) -> Iterator[Running]:
    one = Running(qworld)
    try:
        yield one
    finally:
        one.stop()


def ask_directly(world: World, tool: str, arguments: dict, caller: str) -> dict:
    return as_json(tools.call_tool(tool, arguments, settings=replace(world.settings, caller=caller)))  # type: ignore[return-value]


def refused_rows(world: World) -> list[dict]:
    path = world.data / qs.REFUSED_FILE
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


CALLS = [("memory_search", {"query": "越南那批订单最近怎么样"}), ("memory_search", {"query": "工资单"}),
         ("entity_card", {"entity": "小李"}), ("raw_search", {"query": "报价单"}),
         ("timeline", {"entity": "李明", "time_from": "2026-09-01", "time_to": "2026-12-01"})]
GOOD = {"tool": "memory_search", "arguments": {"query": "报价单"}, "caller": "desk-bot", "via": "wake"}


# ---------- 证明：两头照同一个写法算 ----------


@needs_ops
def test_ask_py_works_out_the_proofs_exactly_like_the_service() -> None:
    import runpy

    ask = runpy.run_path(str(REPO_ROOT / "ops" / "prod-bin" / "ask.py"), run_name="ask_proofs")
    for _ in range(20):
        key, cn, sn = secrets.token_urlsafe(48), secrets.token_hex(32), secrets.token_hex(32)
        body = secrets.token_bytes(64)
        folder = str(Path(tempfile.gettempdir()) / secrets.token_hex(4) / "Data")
        port, status = 1024 + secrets.randbelow(64000), secrets.choice((200, 403, 503))
        for long in (folder, "\\\\?\\" + folder):
            assert ask["canonical_data_dir"](long) == qs.canonical_data_dir(long) == qs.canonical_data_dir(folder)
        assert ask["server_proof"](key, cn, sn, port, folder) == qs.server_proof(key, cn, sn, port, folder)
        assert ask["client_proof"](key, cn, sn, port, folder, body) == qs.client_proof(key, cn, sn, port, folder, body)
        assert ask["answer_proof"](key, cn, sn, port, folder, status, body) == qs.answer_proof(key, cn, sn, port, folder, status, body)
        assert qs.server_proof(key, cn, sn, port, folder) != qs.server_proof(key, cn, sn, port + 1, folder)  # 口不一样就对不上
    assert ask["SERVICE_FORMAT"] == qs.FORMAT and ask["PROOF_HEADER"] == qs.PROOF_HEADER
    assert ask["ANSWER_PROOF_HEADER"] == qs.ANSWER_PROOF_HEADER and ask["IDENTITY_REFUSALS"] == qs.IDENTITY_REFUSALS
    proofs = {qs.server_proof(KEY, "a" * 64, "b" * 64, 47611, "x"), qs.client_proof(KEY, "a" * 64, "b" * 64, 47611, "x", b""),
              qs.answer_proof(KEY, "a" * 64, "b" * 64, 47611, "x", 200, b"")}
    assert len(proofs) == 3  # 三种证明不能互相顶


# ---------- 答的 ----------


@pytest.mark.parametrize(("tool", "arguments"), CALLS)
def test_it_answers_exactly_what_the_tool_answers(qworld: World, running: Running, tool: str, arguments: dict) -> None:
    status, answer = running.ask({"tool": tool, "arguments": arguments, "caller": "desk-bot", "via": "wake"})
    assert status == 200
    assert answer == ask_directly(qworld, tool, arguments, "desk-bot")


def test_the_resident_program_shares_one_base_dictionary(running: Running) -> None:
    """常驻程序一个进程答所有身份：起来就让所有身份共用一份切词的底词典（segment.share_base）。"""
    assert segment._shared


def test_every_answer_goes_into_the_bots_query_log(qworld: World, running: Running) -> None:
    log = qworld.data / qs.BOT_LOG
    before = log.read_text(encoding="utf-8").count("\n") if log.exists() else 0
    running.ask(GOOD)
    rows = log.read_text(encoding="utf-8").splitlines()
    assert len(rows) == before + 1 and json.loads(rows[-1])["caller"] == "desk-bot"


def test_an_answer_the_client_stopped_waiting_for_is_neither_sent_nor_logged(running: Running) -> None:
    """审阅 12-14 第 8 条：对面说它等多久（wait）；算完已经过了，它已经走了老路（那边记一行），这边不回、问答日志也不记，免得同一问
    记两行。没过的照回、回成了才记。"""
    written: list[str] = []
    delay = [0.0]

    def answer(tool: str, arguments: object, *, settings: object) -> dict:
        time.sleep(delay[0])
        deferred = tools.DEFER_LOG.get()
        assert deferred is not None  # 常驻程序里问答日志那一行先放着
        deferred.append(lambda: written.append(tool))
        return {"ok": True, "tool": tool}

    running.service.call = answer
    delay[0] = 0.7  # wait 1 秒，留 0.5 秒的余地：0.7 秒算完已经晚了
    assert running.ask({**GOOD, "wait": 1}) == (503, {"unavailable": "late"}) and written == []
    delay[0] = 0.0
    assert running.ask({**GOOD, "wait": 1}) == (200, {"ok": True, "tool": "memory_search"}) and written == ["memory_search"]


# ---------- 握手 ----------


def test_a_client_with_another_key_or_another_library_gets_no_valid_proof_and_cannot_ask(running: Running, tmp_path: Path) -> None:
    """钥匙不同的、认别的数据目录的：那边的证明对不上（客户端照这个不发身份和问话）；硬发的，这边认不出它的证明，401，不答。"""
    conn = running.connect()
    try:
        nonces = running.hello(conn, key="w" * 64, valid=False)  # 那边的证明对不上
        status, answer, close = running.tool(conn, GOOD, nonces, key="w" * 64)
        assert (status, answer, close) == (401, {"unavailable": "proof"}, "close")
    finally:
        conn.close()
    conn = running.connect()
    try:
        running.hello(conn, data_dir=tmp_path, valid=False)  # 别的数据目录：证明对不上
    finally:
        conn.close()


def test_a_tool_request_needs_its_own_fresh_hello_on_the_same_connection(running: Running) -> None:
    conn = running.connect()
    try:
        assert running.tool(conn, GOOD, None)[:2] == (401, {"unavailable": "no_hello"})  # 没握手
    finally:
        conn.close()
    conn = running.connect()
    try:
        nonces = running.hello(conn)
        assert running.tool(conn, GOOD, nonces)[0] == 200
        assert running.tool(conn, GOOD, nonces)[:2] == (401, {"unavailable": "no_hello"})  # 同一对随机数不能再用
    finally:
        conn.close()
    conn = running.connect()
    try:
        nonces = running.hello(conn)
        assert running.tool(conn, {**GOOD, "caller": "books-bot"}, nonces, headers={qs.PROOF_HEADER: "0" * 64})[:2] == (
            401, {"unavailable": "proof"})  # 证明不是照这个身子算的
    finally:
        conn.close()


# ---------- 认身份那一关 ----------


@pytest.mark.parametrize(("change", "kind"), [
    ({"caller": "cc"}, "see_all"),
    ({"caller": "Supervisor"}, "see_all"),
    ({"caller": "owner-console"}, "see_all"),  # 身份配置里 partitions、sensitive 是 "*" 的：也是看全部的（审阅 12-14 第 10 条）
    ({"caller": "两个 字"}, "caller"),
    ({"via": "elsewhere"}, "via"),
    ({"via": "grok"}, "origin_mismatch"),  # 进程链是 QoderWake 的，说自己是 Grok 来的
    ({"caller": "trial-bot"}, "not_allowed"),  # Wake 的名单上没有它（审阅 12-14 第 2 条）
])
def test_the_gate_refuses_and_writes_it_down_without_the_question(qworld: World, running: Running, change: dict, kind: str) -> None:
    assert running.ask({**GOOD, **change}) == (403, {"refused": kind})
    row = refused_rows(qworld)[-1]
    assert row["reason"] == kind and "报价单" not in json.dumps(row, ensure_ascii=False)


def test_a_process_of_another_account_is_refused(qworld: World) -> None:
    """审阅 12-14 第 2 条：对面进程的令牌用户跟常驻程序自己的不一样（别的账户起了个同名的 Bot 程序）、打不开的，都拒。"""
    for account in ("S-1-5-21-2031-0307-0001-1002", None):
        one = Running(qworld, account=account)
        try:
            assert one.ask(GOOD) == (403, {"refused": "other_account"})
        finally:
            one.stop()


def test_requests_from_outside_the_bot_platforms_are_refused(qworld: World) -> None:
    """进程链上认不出 Bot 平台的、空的（查到了，什么都没有）：403。一时查不了的是另一回事（503，见第二回专审第 5 条那一条）。"""
    for chain in (["python.exe", "bash.exe", "claude.exe"], []):
        one = Running(qworld, chain)
        try:
            assert one.ask(GOOD) == (403, {"refused": "unknown_origin"})
        finally:
            one.stop()
    assert refused_rows(qworld)[-1]["identity"] == "desk-bot"


def test_grok_and_qbot_callers_must_be_on_the_list(qworld: World) -> None:
    one = Running(qworld, GROK_CHAIN)
    try:
        assert one.ask({**GOOD, "via": "grok"})[0] == 200  # desk-bot 在 Grok 的名单上
        assert one.ask({**GOOD, "via": "grok", "caller": "books-bot"}) == (403, {"refused": "not_allowed"})
    finally:
        one.stop()


def test_javbot_callers_use_their_own_list_and_never_the_wake_list(qworld: World) -> None:
    """D400：JavBot（OpenMausBot）来的照 ask.json 的 javbot 一栏，不看 wake 那一栏；说自己是别处来的对不上；链上同时有 Grok
    的，算 JavBot。javbot 一栏没写的当空名单，一律拒（403，不像 wake 没写那样 503 走老路）；写坏了的当配置不全（503），客户端那头
    名单读不了也拒（ops/tests/test_javmem_serve.py 钉着）。"""
    one = Running(qworld, JAVBOT_CHAIN, allow={**ALLOW, "javbot": ["books-bot"]})
    try:
        assert one.ask({**GOOD, "via": "javbot", "caller": "books-bot"})[0] == 200
        assert one.ask({**GOOD, "via": "javbot"}) == (403, {"refused": "not_allowed"})  # desk-bot 在 wake、Grok 的名单上，不在这一栏
        for via in ("wake", "grok", "qbot"):
            assert one.ask({**GOOD, "via": via, "caller": "books-bot"}) == (403, {"refused": "origin_mismatch"})
        assert refused_rows(qworld)[-1]["via"] == "qbot"
        one.allow_file.write_text(json.dumps(ALLOW), encoding="utf-8")  # 没写 javbot 这一栏
        assert one.ask({**GOOD, "via": "javbot", "caller": "books-bot"}) == (403, {"refused": "not_allowed"})
        row = refused_rows(qworld)[-1]
        assert (row["reason"], row["via"], row["identity"]) == ("not_allowed", "javbot", "books-bot")
        assert row["chain"] == JAVBOT_CHAIN
        one.allow_file.write_text(json.dumps({**ALLOW, "javbot": "books-bot"}), encoding="utf-8")
        assert one.ask({**GOOD, "via": "javbot", "caller": "books-bot"}) == (503, {"unavailable": "allow_list"})
        one.allow_file.write_text(json.dumps({**ALLOW, "javbot": ["books-bot"]}), encoding="utf-8")
        one.chain = ["python.exe", "openmausbot.exe", "grok bot.exe"]  # 两样都有：算 JavBot
        assert one.ask({**GOOD, "via": "grok"}) == (403, {"refused": "origin_mismatch"})
        assert one.ask({**GOOD, "via": "javbot", "caller": "books-bot"})[0] == 200
    finally:
        one.stop()
    one = Running(qworld, WAKE_CHAIN, allow={**ALLOW, "javbot": ["books-bot"]})
    try:  # Wake 来的照旧只看 wake 那一栏
        assert one.ask({**GOOD, "via": "javbot", "caller": "books-bot"}) == (403, {"refused": "origin_mismatch"})
        assert one.ask(GOOD)[0] == 200
    finally:
        one.stop()


def test_a_missing_wake_list_or_a_broken_allow_list_means_the_client_takes_the_old_path(qworld: World) -> None:
    """名单没写全、读不了：不是身份的事，回 503，客户端走老路（审阅 12-14 第 4 条）。"""
    one = Running(qworld, allow={k: v for k, v in ALLOW.items() if k != "wake"})
    try:
        assert one.ask(GOOD) == (503, {"unavailable": "no_wake_list"})
        one.allow_file.write_text("{broken", encoding="utf-8")
        assert one.ask(GOOD) == (503, {"unavailable": "allow_list"})
    finally:
        one.stop()


def test_a_changed_allow_list_and_a_new_key_are_used_by_the_next_question(running: Running) -> None:
    """审阅 12-14 第 4 条：加了身份、换了钥匙，不用重起，下一问就照新的。"""
    assert running.ask({**GOOD, "caller": "trial-bot"}) == (403, {"refused": "not_allowed"})
    running.allow_file.write_text(json.dumps({**ALLOW, "wake": [*ALLOW["wake"], "trial-bot"]}), encoding="utf-8")
    assert running.ask({**GOOD, "caller": "trial-bot"})[0] == 200
    new_key = "n" * 64
    running.key_file.write_text(new_key + "\n", encoding="utf-8")
    conn = running.connect()
    try:
        nonces = running.hello(conn, key=new_key)  # 照新钥匙证明
        assert running.tool(conn, GOOD, nonces, key=new_key)[0] == 200
    finally:
        conn.close()
    running.key_file.unlink()
    conn = running.connect()
    try:
        conn.request("POST", "/v1/hello", body=json.dumps({"nonce": "a" * 64}).encode("ascii"), headers={"Content-Type": "application/json"})
        reply = conn.getresponse()
        assert (reply.status, json.loads(reply.read().decode("utf-8"))) == (503, {"unavailable": "key"})
    finally:
        conn.close()


# ---------- 没过钥匙那一关的：只计数 ----------


@pytest.mark.parametrize(("headers", "status", "kind"), [
    ({"Host": "evil.example:80"}, 403, "host"),  # DNS 重绑定：Host 不是本机
    ({"Host": "127.0.0.1:1"}, 403, "host"),
    ({"Origin": "http://evil.example"}, 403, "browser"),
    ({"Sec-Fetch-Mode": "cors"}, 403, "browser"),
    ({"Content-Type": "text/plain"}, 400, "content_type"),  # 表单、简单请求过不来
])
def test_requests_that_fail_before_the_proof_are_only_counted(running: Running, headers: dict, status: int, kind: str) -> None:
    """审阅 12-14 第 6 条：Host、浏览器、JSON 这几样不过的，不查进程链、不一条条写日志，只计数；回完关连接。"""
    sent = {"Host": f"127.0.0.1:{running.port}", **headers}
    conn = running.connect()
    try:
        got, answer, close = running.tool(conn, GOOD, None, headers=sent)
    finally:
        conn.close()
    assert got == status and kind in json.dumps(answer) and close == "close"
    assert running.peer_calls == 0 and running.service._counts[kind] >= 1


@pytest.mark.parametrize("body", [b"{not json", {"tool": "drop_everything", "arguments": {}, "caller": "desk-bot", "via": "wake"},
                                  {"tool": "memory_search", "arguments": "x", "caller": "desk-bot", "via": "wake"}])
def test_bad_requests_are_400(running: Running, body: object) -> None:
    assert running.ask(body)[0] == 400


def test_too_many_connections_are_closed_straight_away(running: Running, monkeypatch: pytest.MonkeyPatch) -> None:
    """审阅 12-14 第 6 条：同时的连接有上限，满了新来的直接关（Bot 那头走老路）。"""
    monkeypatch.setattr(qs, "MAX_CONNECTIONS", 2)
    idle = [socket.create_connection(("127.0.0.1", running.port), timeout=5) for _ in range(2)]
    try:
        time.sleep(0.3)
        extra = socket.create_connection(("127.0.0.1", running.port), timeout=5)
        try:
            extra.settimeout(5)
            assert extra.recv(1) == b""  # 关了
        finally:
            extra.close()
    finally:
        for one in idle:
            one.close()


def test_health_answers_without_the_key_but_only_locally(running: Running) -> None:
    status, answer = running.get(headers={"Host": f"127.0.0.1:{running.port}"})
    assert status == 200 and answer["ok"] and answer["port"] == running.port and answer["format"] == qs.FORMAT
    assert running.get(headers={"Host": f"localhost:{running.port}", "Origin": "http://evil.example"}) == (403, {"refused": "browser"})
    assert running.get("/v1/anything")[0] == 404


def test_the_address_and_port_are_held_exclusively(running: Running) -> None:
    other = qs.QueryService(running.service.settings, running.service_settings)
    with pytest.raises(OSError):
        qs.make_server(other)


def test_it_does_not_start_when_a_wide_listener_holds_its_port(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """审阅 12-14 第 1 条：同一个口上已经有 0.0.0.0、IPv6 在听：这边一停连接就归它。不起，写日志，让巡检报出来。"""
    import os

    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    s = qworld.settings
    for name, value in {"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file),
                        "JAVMEM_ACCESS_FILE": str(s.access_file), "JAVMEM_QUERY_SERVICE_KEY_FILE": str(key),
                        "JAVMEM_QUERY_SERVICE_PORT": str(free_port())}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(peers, "listeners", lambda port: [("0.0.0.0", os.getpid())])
    try:
        assert qs.main([]) == 3
    finally:
        segment.share_base(False)
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["kind"] == "not_started" and rows[-1]["addresses"] == ["0.0.0.0"]


def test_the_heartbeat_file(qworld: World, running: Running) -> None:
    running.service.beat()
    status = json.loads((qworld.data / qs.STATUS_FILE).read_text(encoding="utf-8"))
    assert status["format"] == qs.FORMAT and status["port"] == running.port and status["alive_at"]


def test_settings_from_env(tmp_path: Path) -> None:
    key = tmp_path / "query-service.key"
    key.write_text(KEY + "\n", encoding="utf-8")
    allow = tmp_path / "ask.json"
    allow.write_text(json.dumps(ALLOW), encoding="utf-8")
    got = qs.ServiceSettings.from_env({"JAVMEM_QUERY_SERVICE_KEY_FILE": str(key), "JAVMEM_QUERY_SERVICE_ALLOW_FILE": str(allow)})
    assert (got.port, got.key_file, got.allow_file) == (qs.DEFAULT_PORT, key, allow)
    assert qs.AllowList(allow).current() == {peers.QBOT: frozenset(), peers.GROK: frozenset({"desk-bot"}),
                                             peers.WAKE: frozenset({"desk-bot", "books-bot", "owner-console"}),
                                             peers.JAVBOT: frozenset()}  # 没写 javbot：空名单，谁都不给
    allow.write_text(json.dumps({**ALLOW, "javbot": ["books-bot"]}), encoding="utf-8")
    assert qs.AllowList(allow).current()[peers.JAVBOT] == frozenset({"books-bot"})
    for env in ({}, {"JAVMEM_QUERY_SERVICE_KEY_FILE": str(tmp_path / "missing")},
                {"JAVMEM_QUERY_SERVICE_KEY_FILE": str(key), "JAVMEM_QUERY_SERVICE_PORT": "80"},
                {"JAVMEM_QUERY_SERVICE_KEY_FILE": str(key), "JAVMEM_QUERY_SERVICE_ALLOW_FILE": str(tmp_path / "missing.json")}):
        with pytest.raises(qs.ConfigError):
            qs.ServiceSettings.from_env(env)
    key.write_text("short\n", encoding="utf-8")
    with pytest.raises(qs.ConfigError):
        qs.ServiceSettings.from_env({"JAVMEM_QUERY_SERVICE_KEY_FILE": str(key)})


def test_the_default_port_is_below_the_dynamic_range() -> None:
    """审阅 12-14 第 10 条：49152 以上是 Windows 随手分配、开机时还会被保留一段段的；口放在它下面。12-18：WSL（镜像联网）开机时
    在 Windows 这边整段占走 Linux 随手分配的那一段（ip_local_port_range，从 32768 起；那回是 44620–48715），原来的 47611 正在里面，
    重启后起不来。默认放到 32768 以下，跟正式库换上的 17611 一样。"""
    assert 1024 < qs.DEFAULT_PORT < 32768
    assert not 44620 <= qs.DEFAULT_PORT <= 48715
    assert qs.DEFAULT_PORT == 17611


def _service_env(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    s = qworld.settings
    for name, value in {"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file),
                        "JAVMEM_ACCESS_FILE": str(s.access_file), "JAVMEM_QUERY_SERVICE_KEY_FILE": str(key),
                        "JAVMEM_QUERY_SERVICE_PORT": str(free_port())}.items():
        monkeypatch.setenv(name, value)


def _cannot_bind(monkeypatch: pytest.MonkeyPatch, error: OSError, listening: object) -> list[float]:
    """绑不上：make_server 一直抛 error；口上谁在听照 listening（第一回问是看有没有通配地址的，只给它空的）。回等过的那几回。"""
    calls = {"n": 0}

    def listeners(port: int) -> object:
        calls["n"] += 1
        return [] if calls["n"] == 1 else listening

    def refuse(service: object) -> object:
        raise error

    slept: list[float] = []
    monkeypatch.setattr(peers, "listeners", listeners)
    monkeypatch.setattr(peers, "process_image", lambda pid: "C:\\编的\\python.exe" if pid == 4242 else None)
    monkeypatch.setattr(qs, "make_server", refuse)
    monkeypatch.setattr(qs.time, "sleep", slept.append)
    return slept


def _not_started_row(qworld: World) -> dict[str, object]:
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["kind"] == "not_started"
    return rows[-1]


def test_a_port_someone_listens_on_says_who(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    """12-18：口开不了时原来只说“多半另一个已经开着”。有程序在听的，报是哪个进程（进程号、程序名），记进日志 port_in_use。"""
    _service_env(qworld, monkeypatch, tmp_path)
    slept = _cannot_bind(monkeypatch, OSError(10048, "在用"), [("127.0.0.1", 4242), ("127.0.0.1", 977)])
    try:
        assert qs.main([]) == 3
    finally:
        segment.share_base(False)
    said = capsys.readouterr().err
    assert "已经有进程在听" in said and "4242（python.exe）" in said and "977" in said and "多半另一个常驻查询程序已经开着" in said
    assert "WSL" not in said and len(slept) == 9  # 上一个刚停、口还没放：照旧等着再绑
    row = _not_started_row(qworld)
    assert row["reason"] == "port_in_use" and row["pids"] == [977, 4242]


def test_the_program_name_is_read_by_windows_rules_whatever_path_the_machine_uses(monkeypatch: pytest.MonkeyPatch) -> None:
    """12-19 PR #14 的 Linux CI：程序名拿本机的 Path 取，Linux 的 Path 不认反斜杠，报成“4242（C:\\编的\\python.exe）”。
    程序文件是 Windows 给的路径（QueryFullProcessImageNameW），照 Windows 的规矩取名字；这里把 Path 换成 Linux 那种来模拟。"""
    monkeypatch.setattr(qs, "Path", PurePosixPath)
    monkeypatch.setattr(peers, "listeners", lambda port: [("127.0.0.1", 4242)])
    monkeypatch.setattr(peers, "process_image", lambda pid: "C:\\编的\\python.exe")
    reason, said, _ = qs.port_trouble(qs.DEFAULT_PORT, OSError(10048, "在用"))
    assert reason == "port_in_use" and "4242（python.exe）" in said and "编的" not in said


def test_a_port_nobody_listens_on_says_it_was_taken_by_the_system_or_wsl(qworld: World, monkeypatch: pytest.MonkeyPatch,
                                                                         tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """12-18 那回：WSL 开机占走了那一段，口上没有谁在听，却绑不上，原来说“多半另一个已经开着”把人带偏。现在说多半被系统或 WSL
    划走了，叫人看保留的口段，或者换口；不说另一个开着。"""
    _service_env(qworld, monkeypatch, tmp_path)
    _cannot_bind(monkeypatch, OSError(10048, "在用"), [])
    try:
        assert qs.main([]) == 3
    finally:
        segment.share_base(False)
    said = capsys.readouterr().err
    assert "没有谁在听" in said and "WSL" in said and "excludedportrange" in said and "JAVMEM_QUERY_SERVICE_PORT" in said
    assert "另一个" not in said
    assert _not_started_row(qworld)["reason"] == "port_blocked"


def test_access_denied_on_the_port_does_not_wait(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    """10013（系统自动划的保留段里）：等也没用，头一回就不起，照没人在听说。"""
    _service_env(qworld, monkeypatch, tmp_path)
    error = OSError(13, "拒绝")
    error.winerror = 10013  # type: ignore[attr-defined]
    slept = _cannot_bind(monkeypatch, error, [])
    try:
        assert qs.main([]) == 3
    finally:
        segment.share_base(False)
    assert slept == [] and "WSL" in capsys.readouterr().err
    row = _not_started_row(qworld)
    assert row["reason"] == "port_blocked" and row["error"] == 10013


def test_when_it_cannot_see_who_listens_it_names_both(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    """TCP 表拿不到（listeners 回 None）：不当“没有谁在听”，两种都提。"""
    _service_env(qworld, monkeypatch, tmp_path)
    _cannot_bind(monkeypatch, OSError(10048, "在用"), None)
    try:
        assert qs.main([]) == 3
    finally:
        segment.share_base(False)
    said = capsys.readouterr().err
    assert "看不出有没有谁在听" in said and "另一个已经开着" in said and "WSL" in said
    assert _not_started_row(qworld)["reason"] == "port_unclear"


@needs_ops
def test_ask_py_prints_a_service_answer_byte_for_byte_like_javmem_query(qworld: World) -> None:
    """Grok 的 Bot 走 ask.py：常驻程序答的，ask.py 打出来的字节跟老路（javmem query）打的一个都不差（ask.render 照它的样子写）。"""
    import os
    import runpy
    import subprocess
    import sys

    ask = runpy.run_path(str(REPO_ROOT / "ops" / "prod-bin" / "ask.py"), run_name="ask_render")
    s = qworld.settings
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("JAVMEM_")}
    env.update({"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file), "JAVMEM_ACCESS_FILE": str(s.access_file),
                "JAVMEM_LEXICON_FILE": str(s.lexicon_file), "JAVMEM_TIMEZONE": "+08:00", "JAVMEM_CALLER": "desk-bot",
                "PYTHONIOENCODING": "utf-8", "PYTHONPATH": os.pathsep.join([str(REPO_ROOT / "src"), env.get("PYTHONPATH", "")])})
    for tool, arguments in CALLS:
        done = subprocess.run([sys.executable, "-m", "javmem", "query", tool, json.dumps(arguments, ensure_ascii=False)], env=env,
                              capture_output=True, timeout=180, check=False)
        assert done.returncode == 0, done.stderr[-300:]
        assert ask["render"](json.loads(done.stdout.decode("utf-8"))) == done.stdout


def test_make_key_writes_a_long_key_only_three_can_read_and_force_replaces_the_file(tmp_path: Path) -> None:
    """装的时候生成钥匙文件：一行随机的、够长；已经有了的不盖；--force 先删掉原来的再建（别的账户建的也换主人、去掉原来的权限，
    审阅 12-14 第 10 条）；Windows 上去掉继承的权限，只给当前账户、管理员、SYSTEM。"""
    import sys

    path = tmp_path / "bin" / "query-service.key"
    qs.make_key(path)
    key = qs.read_key(path)
    assert len(key) >= 60
    with pytest.raises(qs.ConfigError):
        qs.make_key(path)
    qs.make_key(path, force=True)
    assert qs.read_key(path) != key
    if sys.platform == "win32":
        assert qs.key_file_readers(path) == {peers.current_sid(), "S-1-5-32-544", "S-1-5-18"}
        loose = tmp_path / "loose.txt"
        loose.write_text("x", encoding="utf-8")
        assert qs.key_file_readers(loose) is None  # 还继承着上一层的：不算收紧了


def icacls(path: Path, *args: str) -> None:
    """照 icacls 改一下这个文件的权限（测试里造“原来带着别的条目”的样子用）。"""
    import subprocess

    done = subprocess.run(["icacls", str(path), *args], capture_output=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.skipif(not WINDOWS, reason="钥匙文件的权限只在 Windows 上收紧")
def test_key_file_readers_spells_out_short_names_like_the_builtin_administrator(tmp_path: Path) -> None:
    """GitHub 的 runneradmin 是本机内置的 Administrator（RID 500）：icacls /save 出的 SDDL 里它写成 LA，不是 S-1-5-21-…-500。
    原来只认 SY、BA，make_key 在这种账户上收紧了也核不过、删了钥匙（CI 12-14 红的那一条）；现在简写都换成完整的 SID 再比。"""
    admin = peers.current_sid().rsplit("-", 1)[0] + "-500"  # 本机内置的 Administrator：跟当前账户同一个机器前缀
    path = tmp_path / "probe.key"
    path.touch()
    assert qs._tighten_key_file(path, admin)
    assert qs.key_file_readers(path) == {admin, "S-1-5-32-544", "S-1-5-18"}


@pytest.mark.skipif(not WINDOWS, reason="钥匙文件的权限只在 Windows 上收紧")
def test_a_key_file_one_more_account_can_read_is_still_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """换成完整的写法以后照旧严：多一个账户（本机的 Users，SDDL 里写 BU）读得到的，key_file_readers 照实说出来；make_key 收紧时
    多给了一个的，核下来不只那三个，删了钥匙、报错，不因为换写法放宽。"""
    own = peers.current_sid()
    wide = tmp_path / "wide.key"
    wide.touch()
    assert qs._tighten_key_file(wide, own)
    icacls(wide, "/grant", "*S-1-5-32-545:R")
    assert qs.key_file_readers(wide) == {own, "S-1-5-32-544", "S-1-5-18", "S-1-5-32-545"}
    real = qs._tighten_key_file

    def one_more(path: Path, sid: str) -> bool:  # make_key 那一回收紧完又多给了 Users 读
        done = real(path, sid)
        icacls(path, "/grant", "*S-1-5-32-545:R")
        return done

    monkeypatch.setattr(qs, "_tighten_key_file", one_more)
    key = tmp_path / "bin" / "query-service.key"
    with pytest.raises(qs.ConfigError, match="收紧不了"):
        qs.make_key(key)
    assert not key.exists()


@pytest.mark.skipif(not WINDOWS, reason="钥匙文件的权限只在 Windows 上收紧")
def test_an_owner_rights_entry_like_on_github_is_cleared_when_tightening(tmp_path: Path) -> None:
    """GitHub 上 Windows 那台新建的文件带着一条没标继承的 S-1-3-4（OWNER RIGHTS，12-15 CI 红的三条）：原来照 icacls /inheritance:r
    /grant:r 一条条换，它留下来，核出来四个。现在整张表一下子换成正好三条，它不留；也不认它（给的是文件现在的主人，主人能换）。"""
    own = peers.current_sid()
    old, new = tmp_path / "old.key", tmp_path / "new.key"
    for path in (old, new):
        path.touch()
        icacls(path, "/grant", "*S-1-3-4:F")  # 像 GitHub 那台：一条明着的 S-1-3-4
    icacls(old, "/inheritance:r", "/grant:r", f"*{own}:F", "*S-1-5-32-544:F", "*S-1-5-18:F")  # 原来 make_key 的收紧
    assert "S-1-3-4" in (qs.key_file_readers(old) or set())
    assert qs._tighten_key_file(new, own)
    assert qs.key_file_readers(new) == {own, "S-1-5-32-544", "S-1-5-18"}


@pytest.mark.skipif(not WINDOWS, reason="钥匙文件的权限只在 Windows 上收紧")
def test_make_key_clears_what_the_new_file_came_with(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """make_key 整条走一遍：新建的那个空文件像 GitHub 那台一样带着 S-1-3-4（这里建完立刻明着加一条），照样收紧到只剩三个、钥匙
    写得进去读得出来。改以前这一条红（核出来四个，删了钥匙、报错）。"""
    real = Path.touch

    def touch_like_github(self: Path, *args, **options) -> None:  # noqa: ANN002, ANN003
        real(self, *args, **options)
        icacls(self, "/grant", "*S-1-3-4:F")

    monkeypatch.setattr(Path, "touch", touch_like_github)
    key = tmp_path / "bin" / "query-service.key"
    qs.make_key(key)
    monkeypatch.undo()
    assert qs.key_file_readers(key) == {peers.current_sid(), "S-1-5-32-544", "S-1-5-18"}
    assert len(qs.read_key(key)) >= 60


@pytest.mark.skipif(not WINDOWS, reason="钥匙文件的权限只在 Windows 上收紧")
def test_a_key_file_that_cannot_be_tightened_is_deleted_not_left_half_made(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """换权限表没成（回 False），或者换的时候出了想不到的错：跟原来一样，删了钥匙文件、报 ConfigError，不留半截文件。"""
    def broken(path: Path, sid: str) -> bool:
        raise OSError("编的")

    for fake in (lambda path, sid: False, broken):
        monkeypatch.setattr(qs, "_tighten_key_file", fake)
        key = tmp_path / "bin" / "query-service.key"
        with pytest.raises(qs.ConfigError, match="收紧不了"):
            qs.make_key(key)
        assert not key.exists()


# ---------- 第二回专审（12-14）：口绑进证明、回答带证明、配置错和一时查不了的走老路、一点点发的到点就关 ----------


def test_a_relay_on_another_port_gets_proofs_that_do_not_match_its_port(running: Running) -> None:
    """第 1 条：ask.json 写的口跟常驻程序的不一样，口上一个没钥匙的程序把握手转给真的那个：证明里带着真的那个的口，客户端照自己连的口
    算就对不上（不发身份、问话）；客户端的证明带着它连的口，转过来这边也认不出（401）。"""
    conn = running.connect()
    try:
        mine = secrets.token_hex(32)
        conn.request("POST", "/v1/hello", body=json.dumps({"nonce": mine}).encode("ascii"), headers={"Content-Type": "application/json"})
        hello = json.loads(conn.getresponse().read().decode("utf-8"))
        data_dir = qs.canonical_data_dir(running.world.data)
        relay = running.port + 1  # 客户端以为常驻程序在这个口上
        assert hello["proof"] == qs.server_proof(KEY, mine, hello["nonce"], running.port, data_dir)
        assert hello["proof"] != qs.server_proof(KEY, mine, hello["nonce"], relay, data_dir)
        raw = json.dumps(GOOD).encode("ascii")
        conn.request("POST", "/v1/tool", body=raw, headers={"Content-Type": "application/json", qs.PROOF_HEADER: qs.client_proof(
            KEY, mine, hello["nonce"], relay, data_dir, raw)})
        reply = conn.getresponse()
        assert (reply.status, json.loads(reply.read().decode("utf-8"))) == (401, {"unavailable": "proof"})
    finally:
        conn.close()


def test_every_answer_after_the_proof_carries_its_own_proof(running: Running) -> None:
    """第 1 条：200、403、503、400 都带证明（Running.tool 每一回都核）；改了回答的一个字，证明就对不上。"""
    assert running.ask(GOOD)[0] == 200
    assert running.ask({**GOOD, "caller": "cc"}) == (403, {"refused": "see_all"})
    assert running.ask({"tool": "drop_everything", "arguments": {}, "caller": "desk-bot", "via": "wake"})[0] == 400
    cn, sn, data_dir = "a" * 64, "b" * 64, qs.canonical_data_dir(running.world.data)
    body = json.dumps({"ok": True, "items": []}).encode("utf-8")
    proof = qs.answer_proof(KEY, cn, sn, running.port, data_dir, 200, body)
    assert proof != qs.answer_proof(KEY, cn, sn, running.port, data_dir, 200, body.replace(b"[]", b"[1]"))
    assert proof != qs.answer_proof(KEY, cn, sn, running.port, data_dir, 403, body)


def test_without_an_allow_file_setting_every_caller_takes_the_old_path(qworld: World) -> None:
    """第 3 条：没设 JAVMEM_QUERY_SERVICE_ALLOW_FILE，原来 Grok、QBot 一律 403、不走老路。现在当配置不全：503，客户端走老路。"""
    for chain, via in ((GROK_CHAIN, "grok"), (WAKE_CHAIN, "wake")):
        one = Running(qworld, chain)
        try:
            one.service.allow.path = None
            assert one.ask({**GOOD, "via": via}) == (503, {"unavailable": "allow_list"})
        finally:
            one.stop()


def test_a_key_file_in_another_encoding_is_a_configuration_error(qworld: World, running: Running, monkeypatch: pytest.MonkeyPatch,
                                                                 tmp_path: Path) -> None:
    """第 4 条：钥匙文件存成别的编码（记事本的“Unicode”是 UTF-16），原来直接崩。现在：read_key 报 ConfigError，开着的回 503、客户端
    走老路，起的时候不起、照实记一行（不带钥匙）。手写的、不是 --make-key 那个样子的钥匙也不认（好猜的离线试得出来）。"""
    import os

    running.key_file.write_bytes(KEY.encode("utf-16"))
    with pytest.raises(qs.ConfigError):
        qs.read_key(running.key_file)
    conn = running.connect()
    try:
        conn.request("POST", "/v1/hello", body=json.dumps({"nonce": "a" * 64}).encode("ascii"), headers={"Content-Type": "application/json"})
        reply = conn.getresponse()
        assert (reply.status, json.loads(reply.read().decode("utf-8"))) == (503, {"unavailable": "key"})
    finally:
        conn.close()
    for weak in ("x" * 40, "password1234567890password1234567890", KEY + "!", KEY[:63]):
        running.key_file.write_text(weak + "\n", encoding="utf-8")
        with pytest.raises(qs.ConfigError):
            qs.read_key(running.key_file)
    key = tmp_path / "query-service.key"
    key.write_bytes(KEY.encode("utf-16"))
    s = qworld.settings
    for name, value in {"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file),
                        "JAVMEM_ACCESS_FILE": str(s.access_file), "JAVMEM_QUERY_SERVICE_KEY_FILE": str(key)}.items():
        monkeypatch.setenv(name, value)
    try:
        assert qs.main([]) == 2
    finally:
        segment.share_base(False)
    row = json.loads((qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()[-1])
    assert row["kind"] == "not_started" and row["reason"] == "config" and KEY not in json.dumps(row)
    assert os.environ["JAVMEM_QUERY_SERVICE_KEY_FILE"] == str(key)


def test_when_this_machine_cannot_look_up_the_peer_it_is_503_not_a_refusal(running: Running) -> None:
    """第 5 条：TCP 表、进程快照一时拿不到，原来当“认身份没过”回 403、客户端不走老路。现在回 503 lookup，走老路；查到了、不对的才 403。"""
    running.lookup_fails = True
    assert running.ask(GOOD) == (503, {"unavailable": "lookup"})
    running.lookup_fails = False
    assert running.ask(GOOD)[0] == 200


def test_an_unreadable_identity_config_is_503(running: Running, monkeypatch: pytest.MonkeyPatch) -> None:
    """看全部的照身份配置认（第 7 条，同一个判断：javmem.domain.governance.access.see_all_names）；身份配置读不了，是配置的事：503，走老路。"""
    monkeypatch.setattr(qs, "see_all_names", lambda settings: None)
    assert running.ask(GOOD) == (503, {"unavailable": "access"})


def test_a_connection_that_drips_its_request_is_closed_at_the_deadline(running: Running, monkeypatch: pytest.MonkeyPatch) -> None:
    """第 6 条：原来每收一回等 10 秒，一个字一个字地发能一直占着位子。现在请求行加头、身子各有一个总时限，到点就关。"""
    monkeypatch.setattr(qs, "HEAD_LIMIT", 1.5)
    monkeypatch.setattr(qs, "BODY_LIMIT", 1.5)
    request = (f"POST /v1/hello HTTP/1.1\r\nHost: 127.0.0.1:{running.port}\r\nContent-Type: application/json\r\n"
               "Content-Length: 80\r\n\r\n").encode("ascii")
    for cut in (10, len(request) + 5):  # 头没发完、身子没发完
        drip = socket.create_connection(("127.0.0.1", running.port), timeout=10)
        try:
            drip.sendall(request[:cut] if cut < len(request) else request + b'{"no')
            started = time.monotonic()
            closed = False
            while time.monotonic() - started < 8:
                try:
                    drip.sendall(b"x")
                    drip.settimeout(0.6)
                    if drip.recv(1) == b"":
                        closed = True
                        break
                except TimeoutError:
                    continue
                except OSError:
                    closed = True
                    break
            assert closed and time.monotonic() - started < 6
        finally:
            drip.close()
    assert running.service._counts["slow"] >= 2


def test_javmem_exe_hands_query_service_over_too() -> None:
    """手动跑 javmem.exe query-service（进的是命令行那一层）原来不认这个命令；现在也交给常驻程序。计划任务一直起得来：它经启动脚本
    跑 schedule run，再拿 python -X utf8 -m javmem query-service 起，走的是 __main__.py（第三回专审第 3 条更正）。"""
    from javmem.interfaces.commands.cli import main as cli_main

    with pytest.raises(SystemExit) as done:
        cli_main(["query-service", "--help"])
    assert done.value.code == 0


# ---------- 第三回专审（12-14 早上） ----------


def test_one_connection_greets_once_and_asks_once(running: Running) -> None:
    """第 4 条：一条连接隔几秒发一个完整的请求（/v1/health、/v1/hello）照样一直占着位子。现在一条连接只许握手一回、问一回：
    第二回握手 400 关掉；health、工具答完就关。"""
    conn = running.connect()
    try:
        running.hello(conn)
        conn.request("POST", "/v1/hello", body=json.dumps({"nonce": "a" * 64}).encode("ascii"), headers={"Content-Type": "application/json"})
        reply = conn.getresponse()
        assert (reply.status, json.loads(reply.read().decode("utf-8")), reply.getheader("Connection")) == (
            400, {"error": "hello_again"}, "close")
    finally:
        conn.close()
    raw = socket.create_connection(("127.0.0.1", running.port), timeout=10)
    try:
        one = f"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:{running.port}\r\n\r\n".encode("ascii")
        raw.sendall(one + one)  # 两个完整的请求一起发
        got = b""
        while True:
            chunk = raw.recv(4096)
            if not chunk:
                break
            got += chunk
    finally:
        raw.close()
    assert got.count(b"HTTP/1.1 200") == 1 and b"Connection: close" in got  # 答了头一个就关了
    status, answer, close = running.tool(running.connect(), GOOD, None)
    assert status == 401 and close == "close"


def test_without_its_own_account_it_is_503_not_a_refusal(running: Running) -> None:
    """零碎：起的时候连自己的账户都没拿到（current_sid 回 None），原来以后每一问都 403 other_account、不走老路。现在 503，走老路。"""
    running.service.gate.own_sid = None
    assert running.ask(GOOD) == (503, {"unavailable": "own_account"})


def test_the_service_pins_never_for_itself(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """第 8 条：它经启动脚本起，环境里是 admin；被人以管理员身份起了，查询那一层就会放行看全部的。起来时把自己设成 never。"""
    import os

    monkeypatch.setenv("JAVMEM_SEE_ALL", "admin")
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(qworld.settings.data_dir))
    monkeypatch.setenv("JAVMEM_QUERY_SERVICE_KEY_FILE", str(tmp_path / "missing.key"))  # 起不来也先设好
    try:
        assert qs.main([]) == 2
    finally:
        segment.share_base(False)
    assert os.environ["JAVMEM_SEE_ALL"] == "never"


def test_see_all_lists_the_identities_and_checks_ask_json(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                         capsys: pytest.CaptureFixture) -> None:
    """第 2 条：第 4 张卡加一步：照身份配置列出看全部的身份，跟 `ask.json` 里 allowed、grok_bots、wake 三样取交集，交集必须是空的。"""
    s = qworld.settings
    for name, value in {"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file),
                        "JAVMEM_ACCESS_FILE": str(s.access_file)}.items():
        monkeypatch.setenv(name, value)
    ask_json = tmp_path / "ask.json"
    ask_json.write_text(json.dumps(ALLOW), encoding="utf-8")  # wake 里写着 owner-console（身份配置里看全部）
    assert qs.main(["--see-all", str(ask_json)]) == 1
    said = capsys.readouterr().out
    assert "owner-console" in said.splitlines()[0] and "!! " in said and "wake" in said
    ask_json.write_text(json.dumps({**ALLOW, "wake": ["desk-bot"], "allowed": ["CC"]}), encoding="utf-8")
    assert qs.main(["--see-all", str(ask_json)]) == 1 and "allowed" in capsys.readouterr().out  # 名字大小写不论
    ask_json.write_text(json.dumps({**ALLOW, "wake": ["desk-bot"]}), encoding="utf-8")
    assert qs.main(["--see-all", str(ask_json)]) == 0
    assert qs.main(["--see-all"]) == 0 and "看全部的身份" in capsys.readouterr().out
    ask_json.write_text("{broken", encoding="utf-8")
    assert qs.main(["--see-all", str(ask_json)]) == 2


def test_see_all_says_which_part_of_ask_json_has_the_wrong_shape(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                                  capsys: pytest.CaptureFixture) -> None:
    """第四回专审第 4 条：grok_bots 写成列表、字符串，原来一大段 traceback、退出码 1；allowed、wake 写成字符串、名字带空格，原来悄悄
    退出码 0。现在照格式核，不对的一律 2、说是哪一样；名字两头的空白不算。没配身份配置的也是 2。"""
    s = qworld.settings
    for name, value in {"JAVMEM_DATA_DIR": str(s.data_dir), "JAVMEM_SOURCES_FILE": str(s.sources_file),
                        "JAVMEM_ACCESS_FILE": str(s.access_file)}.items():
        monkeypatch.setenv(name, value)
    ask_json = tmp_path / "ask.json"
    for key, wrong in (("grok_bots", ["desk-bot"]), ("grok_bots", "desk-bot"), ("grok_bots", {UUID: "two words"}),
                       ("allowed", "desk-bot"), ("allowed", ["two words"]), ("allowed", [1]), ("wake", "desk-bot"),
                       ("wake", ["desk-bot", None]), ("javbot", "desk-bot"), ("javbot", ["two words"])):
        ask_json.write_text(json.dumps({**ALLOW, key: wrong}), encoding="utf-8")
        assert qs.main(["--see-all", str(ask_json)]) == 2, (key, wrong)
        assert key in capsys.readouterr().err
    ask_json.write_text(json.dumps({k: v for k, v in ALLOW.items() if k != "allowed"}), encoding="utf-8")
    assert qs.main(["--see-all", str(ask_json)]) == 2 and "allowed" in capsys.readouterr().err
    ask_json.write_text(json.dumps({**ALLOW, "wake": [" owner-console "]}), encoding="utf-8")
    assert qs.main(["--see-all", str(ask_json)]) == 1  # 两头的空白不算：照样认出来
    capsys.readouterr()
    ask_json.write_text(json.dumps({**ALLOW, "wake": ["desk-bot"], "javbot": ["owner-console"]}), encoding="utf-8")
    assert qs.main(["--see-all", str(ask_json)]) == 1 and "javbot" in capsys.readouterr().out  # javbot 那一栏也核（D400）
    monkeypatch.delenv("JAVMEM_ACCESS_FILE")
    assert qs.main(["--see-all"]) == 2 and "JAVMEM_ACCESS_FILE" in capsys.readouterr().err


def test_it_warms_up_each_identity_once_without_the_query_log(qworld: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """查一句慢一倍查的结果（12-18）：刚重启、刚起的头一两问要等几秒（图没读进内存、向量服务、切词词典都是冷的）。起来以后先给
    ask.json 名单上每个身份空问一句 memory_search：不记问答日志，看全部的身份不问，在锁里一问一问地来（真问最多等一问），出错的
    记个数照常开着；query-service.log 记一行 warm（几个身份、几个没成、几秒）。"""
    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    allow = tmp_path / "ask.json"
    allow.write_text(json.dumps({**ALLOW, "allowed": ["books-bot", "cc", "gone-bot"], "javbot": ["jav-bot"]}), encoding="utf-8")
    calls: list[tuple[str, dict, str | None, object, bool]] = []
    paused: list[tuple[float, bool]] = []
    service: qs.QueryService

    def call(tool: str, arguments: dict, *, settings: object) -> dict:
        calls.append((tool, dict(arguments), settings.caller, settings.query_log, service.lock.locked()))  # type: ignore[attr-defined]
        if settings.caller == "jav-bot":  # type: ignore[attr-defined]
            raise RuntimeError("编的：这一问出错")
        if settings.caller == "gone-bot":  # type: ignore[attr-defined]  # 工具自己回的没答成（身份不认、账本连不上）：也算没成
            return {"ok": False, "tool": tool, "error": {"code": "unavailable", "message": "编的"}}
        return {"ok": True}

    monkeypatch.setattr(qs.time, "sleep", lambda seconds: paused.append((seconds, service.lock.locked())))

    service = qs.QueryService(replace(qworld.settings, caller=None, query_log=Path("logs/query-log.jsonl")),
                              qs.ServiceSettings(free_port(), key, allow), call=call)

    def lines(path: Path) -> int:
        return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0

    before = lines(qworld.data / "logs" / "query-log.jsonl")
    try:
        service.warm()
    finally:
        segment.share_base(False)
    assert sorted(caller for _, _, caller, _, _ in calls) == ["books-bot", "desk-bot", "gone-bot", "jav-bot"]  # cc、owner-console（看全部）不问
    assert all(tool == "memory_search" and arguments == {"query": qs.WARM_QUERY} for tool, arguments, _, _, _ in calls)
    assert all(log is None and locked for _, _, _, log, locked in calls)  # 不记问答日志；在锁里问
    assert lines(qworld.data / "logs" / "query-log.jsonl") == before  # 问答日志一行没多
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    warm = [row for row in rows if row.get("kind") == "warm"][-1]
    assert (warm["identities"], warm["failed"]) == (4, 2) and isinstance(warm["seconds"], float)  # 抛出来的、回 ok 是假的都算没成
    assert paused == [(qs.WARM_PAUSE, False)] * 4  # 每问放了锁以后让一下：Windows 的锁不排队，不然真问会被接着的热身抢在前面


def test_warming_up_stops_when_asked_and_survives_an_unreadable_list(qworld: World, tmp_path: Path) -> None:
    """停的时候不接着热；ask.json 读不了的不热（记一行 warm，identities 0、why allow_list），程序照常开着。"""
    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    allow = tmp_path / "ask.json"
    allow.write_text(json.dumps(ALLOW), encoding="utf-8")
    stop = threading.Event()
    calls: list[str] = []

    def call(tool: str, arguments: dict, *, settings: object) -> dict:
        calls.append(settings.caller)  # type: ignore[attr-defined]
        stop.set()
        return {"ok": True}

    service = qs.QueryService(replace(qworld.settings, caller=None), qs.ServiceSettings(free_port(), key, allow), call=call)
    try:
        service.warm(stop)
        assert len(calls) == 1
        allow.write_text("{坏的", encoding="utf-8")
        service.warm()
    finally:
        segment.share_base(False)
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    assert [row for row in rows if row.get("kind") == "warm"][-1]["why"] == "allow_list"


def test_main_warms_up_after_the_port_is_held(qworld: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """main() 绑上口以后才热（口先占住），热在旁边的线程里，不挡着答。"""
    _service_env(qworld, monkeypatch, tmp_path)
    order: list[str] = []
    monkeypatch.setattr(peers, "listeners", lambda port: [])

    class FakeServer:
        def serve_forever(self, poll_interval: float) -> None:
            order.append("serve")
            raise KeyboardInterrupt

        def server_close(self) -> None:
            pass

    def bind(service: object) -> FakeServer:
        order.append("bind")
        return FakeServer()

    warmed = threading.Event()

    def warm(self: object, stop: object = None) -> None:
        order.append("warm")
        warmed.set()

    monkeypatch.setattr(qs, "make_server", bind)
    monkeypatch.setattr(qs.QueryService, "warm", warm)
    monkeypatch.setattr(qs, "_heartbeat", lambda service, stop: None)
    try:
        assert qs.main([]) == 0
    finally:
        segment.share_base(False)
    assert warmed.wait(10) and order[0] == "bind" and "warm" in order  # 热在旁边的线程里：等它跑过再看


def test_a_real_warm_up_answers_and_writes_no_query_log(qworld: World, tmp_path: Path) -> None:
    """不换掉工具，真问一遍：都答得了（failed 0），问答日志一行不多。"""
    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    allow = tmp_path / "ask.json"
    allow.write_text(json.dumps(ALLOW), encoding="utf-8")
    log = qworld.data / "logs" / "query-log.jsonl"
    before = log.read_bytes() if log.exists() else b""
    service = qs.QueryService(replace(qworld.settings, caller=None, query_log=Path("logs/query-log.jsonl")),
                              qs.ServiceSettings(free_port(), key, allow))
    try:
        service.warm()
    finally:
        segment.share_base(False)
    assert (log.read_bytes() if log.exists() else b"") == before
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    warm = [row for row in rows if row.get("kind") == "warm"][-1]
    assert (warm["identities"], warm["failed"]) == (2, 0)  # desk-bot、books-bot；owner-console 看全部不问


def test_a_warm_up_for_a_name_the_identity_config_does_not_know_writes_no_denied_log(qworld: World, tmp_path: Path) -> None:
    """名单上有、身份配置里没有的名字（比如先占着的 javbot 那一栏）：热身那一问工具回“不认识这个身份”，原来照常写进 query-denied.log，
    巡检的 query_refused 会数它。热身的不记被拒日志，只算没成；真问照旧记。"""
    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    allow = tmp_path / "ask.json"
    allow.write_text(json.dumps({**ALLOW, "javbot": ["nobody-bot"]}), encoding="utf-8")
    denied = qworld.data / "logs" / "query-denied.log"
    before = denied.read_bytes() if denied.exists() else b""
    service = qs.QueryService(replace(qworld.settings, caller=None), qs.ServiceSettings(free_port(), key, allow))
    try:
        service.warm()
    finally:
        segment.share_base(False)
    assert (denied.read_bytes() if denied.exists() else b"") == before
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    warm = [row for row in rows if row.get("kind") == "warm"][-1]
    assert (warm["identities"], warm["failed"]) == (3, 1)
    from javmem.application.query import tools

    assert tools.call_tool("memory_search", {"query": "最近"}, settings=replace(qworld.settings, caller="nobody-bot"))["ok"] is False
    assert denied.read_bytes() != before  # 真问照旧记


def test_a_slow_warm_up_is_written_down_once_and_answers_go_on(qworld: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """热一遍超过 WARM_SLOW（20 秒）：不拖着不答（热在旁边的线程里，真问照常进来，最多等一问），query-service.log 记一行 warm_slow（热到
    第几个、几秒），只记一回，接着热完再记 warm。"""
    key = tmp_path / "query-service.key"
    key.write_text(KEY, encoding="utf-8")
    allow = tmp_path / "ask.json"
    allow.write_text(json.dumps({**ALLOW, "allowed": ["a-bot", "b-bot", "c-bot"]}), encoding="utf-8")
    clock = {"now": 1000.0}
    monkeypatch.setattr(qs.time, "monotonic", lambda: clock["now"])

    def call(tool: str, arguments: dict, *, settings: object) -> dict:
        clock["now"] += 15.0  # 一问 15 秒：第二问就过了 20 秒
        return {"ok": True}

    service = qs.QueryService(replace(qworld.settings, caller=None), qs.ServiceSettings(free_port(), key, allow), call=call)
    try:
        service.warm()
    finally:
        segment.share_base(False)
    rows = [json.loads(line) for line in (qworld.data / qs.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    kinds = [row["kind"] for row in rows if row.get("kind", "").startswith("warm")]
    assert kinds[-2:] == ["warm_slow", "warm"]
    slow = [row for row in rows if row.get("kind") == "warm_slow"][-1]
    assert (slow["done"], slow["identities"], slow["seconds"]) == (2, 5, 30.0)  # a、b、c 三个 bot 加 books-bot、desk-bot：热了两个、30 秒
