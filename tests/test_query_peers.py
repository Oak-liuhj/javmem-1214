"""常驻查询程序认来路（javmem.application.query.peers，H3.23 第四段）：程序名单、进程链的认法跟 ops/prod-bin/ask.py 一样（那边单独一个
文件，抄了一份，这里钉着两边一样）；本机一条连接对面是哪个进程。名字都是编的。
"""

from __future__ import annotations

import os
import runpy
import socket
import sys

import pytest
from helpers import NO_OPS, OPS, REPO_ROOT

from javmem.application.query import peers


@pytest.fixture(scope="module")
def ask() -> dict:
    """ops/prod-bin/ask.py 载进来（拿它的名单、认法跟这边比）；公开快照不带 ops/，用到它的测试跳过。"""
    if not OPS.is_dir():
        pytest.skip(NO_OPS)
    return runpy.run_path(str(REPO_ROOT / "ops" / "prod-bin" / "ask.py"), run_name="ask_lists")


def test_the_program_lists_are_the_same_as_ask_py(ask: dict) -> None:
    assert (ask["WAKE_EXES"], ask["GROK_EXES"], ask["QBOT_EXES"], ask["JAVBOT_EXES"], ask["MAX_CHAIN"]) == (
        peers.WAKE_EXES, peers.GROK_EXES, peers.QBOT_EXES, peers.JAVBOT_EXES, peers.MAX_CHAIN)


@pytest.mark.parametrize(("chain", "seen"), [
    (["python.exe", "qodercli-wake.exe"], peers.WAKE),
    (["python.exe", "powershell.exe", "Grok Bot.exe", "qoderwake.exe"], peers.WAKE),  # QoderWake 最严，先看
    (["python.exe", "powershell.exe", "grok bot.exe"], peers.GROK),
    (["python.exe", "cmd.exe", "qoder.exe", "explorer.exe"], peers.QBOT),
    # JavBot（OpenMausBot，D400）：开机自启起来的，机器人经 Codex 起连接器；链上同时有 Grok 的算 JavBot，有 QoderWake 的算 Wake
    (["python.exe", "python.exe", "codex.exe", "node.exe", "openmausbot.exe", "OpenMausBot.exe", "explorer.exe"], peers.JAVBOT),
    (["python.exe", "openmausbot.exe", "grok bot.exe"], peers.JAVBOT),
    (["python.exe", "openmausbot.exe", "qoder.exe"], peers.JAVBOT),
    (["python.exe", "openmausbot.exe", "qodercli-wake.exe"], peers.WAKE),
    (["python.exe", "mausbot.exe", "openmaus.exe"], peers.OTHER),  # 名字像的不算
    (["python.exe", "bash.exe", "explorer.exe"], peers.OTHER),
    ([], peers.OTHER),
])
def test_origin(chain: list[str], seen: str) -> None:
    assert peers.origin(chain) == seen


def test_the_chain_is_walked_like_ask_py_does(ask: dict) -> None:
    """父进程比它起得晚（编号被重用了）、不在了、绕回来、太深的，两边都停在一样的地方。"""
    table = {10: (9, "python.exe"), 9: (8, "PowerShell.exe"), 8: (7, "Grok Bot.exe"), 7: (1, "explorer.exe"),
             20: (21, "python.exe"), 21: (20, "cmd.exe"),  # 绕回来
             30: (31, "python.exe"), 31: (32, "cmd.exe"),  # 31 比 30 起得晚：不是真的父进程
             40: (99, "python.exe")}  # 父进程不在了
    born = {10: 100, 9: 90, 8: 80, 7: 70, 20: 5, 21: 6, 30: 50, 31: 60, 40: 1}.get
    for pid in (10, 20, 30, 40, 12345):
        assert peers.walk_chain(table, born, pid) == ask["walk_chain"](table, born, pid)
    assert peers.walk_chain(table, born, 10) == ["python.exe", "powershell.exe", "grok bot.exe", "explorer.exe"]
    deep = {n: (n + 1, f"p{n}.exe") for n in range(100)}
    assert len(peers.walk_chain(deep, lambda pid: None, 0)) == peers.MAX_CHAIN


@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上认得出连接对面的进程")
def test_the_owner_of_a_local_connection_is_found() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    client = socket.create_connection(server.getsockname())
    conn, address = server.accept()
    try:
        assert peers.tcp_owner(address, conn.getsockname()) == os.getpid()
        with pytest.raises(peers.LookupFailed):  # 表里找不到这条连接：一时查不了，不是身份不对（第二回专审第 5 条）
            peers.tcp_owner(("127.0.0.1", 1), conn.getsockname())
        with pytest.raises(peers.LookupFailed):  # 快照里没有这个进程（已经没了）
            peers.chain_of(2 ** 31 - 3)
        assert peers.chain_of(os.getpid())[0] in ("python.exe", "pythonw.exe")
    finally:
        conn.close()
        client.close()
        server.close()


def test_addresses_and_ports_from_the_tcp_table_read_like_socket_would() -> None:
    """peers 不 import socket，自己换：跟 socket.inet_ntoa、ntohs 换出来的一样。"""
    import struct

    for address in ("127.0.0.1", "10.20.30.40", "255.0.0.1"):
        (value,) = struct.unpack("<I", socket.inet_aton(address))
        assert peers._address(value) == socket.inet_ntoa(struct.pack("<I", value)) == address
    for port in (57611, 80, 1, 65535, 0x1234):
        stored = struct.unpack("<I", struct.pack(">H", port) + b"\xab\xcd")[0]  # 高 16 位放垃圾
        assert peers._port(stored) == socket.ntohs(stored & 0xFFFF) == port


@pytest.mark.parametrize("chain", [["python.exe", "qodercli-wake.exe"], ["python.exe", "powershell.exe", "grok bot.exe"],
                                   ["python.exe", "cmd.exe", "qoder.exe"], ["python.exe", "bash.exe"], [],
                                   ["python.exe", "node.exe", "openmausbot.exe"], ["python.exe", "openmausbot.exe", "grok bot.exe"]])
def test_ask_py_reads_the_chain_like_the_service(ask: dict, chain: list[str]) -> None:
    """ask.py 问常驻程序以前先照只看进程链的来路核一遍（Grok 标记不算，审阅 12-14 第 8 条）：跟常驻程序看到的一样。"""
    assert ask["chain_origin"](chain) == peers.origin(chain)


@pytest.mark.skipif(sys.platform != "win32", reason="监听表、账户只在 Windows 上看得到")
def test_listeners_and_accounts_read_the_same_from_ask_py_and_from_the_service(ask: dict) -> None:
    """审阅 12-14 第 1、2 条：客户端问以前看这个口上谁在听（0.0.0.0、IPv6 的不用）、在听的是不是同一个账户。ask.py 抄的那一份跟
    javmem.application.query.peers 看到的一样。"""
    opened = []
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::"), (socket.AF_INET6, "::1")):
        one = socket.socket(family)
        one.bind((address, 0))
        one.listen()
        opened.append(one)
    try:
        for one in opened:
            port = one.getsockname()[1]
            mine = peers.listeners(port)
            assert mine == ask["listeners"](port) and mine and all(pid == os.getpid() for _, pid in mine)
            assert peers.wide_listeners(mine) == ask["wide_listeners"](mine)
        assert [peers.wide_listeners(peers.listeners(one.getsockname()[1])) for one in opened] == [[], ["0.0.0.0"], ["::"], ["::1"]]
    finally:
        for one in opened:
            one.close()
    assert peers.current_sid() == ask["current_sid"]() == peers.process_sid(os.getpid()) == ask["process_sid"](os.getpid())
    assert peers.current_sid().startswith("S-1-5-")
    assert peers.process_sid(4) is None and ask["process_sid"](4) is None  # 打不开的（System）：回 None，当别的账户


@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上看得到")
def test_the_program_behind_a_listener_reads_the_same_from_ask_py_and_from_the_service(ask: dict) -> None:
    """第二回专审第 1 条第 3 样：看口时核在听的是不是正式库的 python 起的。这个测试进程是 venv 的 python 转手起的：它自己的程序是
    装在本机的那个 python，它的父进程才是 venv 里的 python.exe（sys.executable）。两边认的一样；别的 venv、别的程序都不算。"""
    me = os.getpid()
    assert peers.process_image(me) == ask["process_image"](me) and peers.process_image(me)
    for python, expected in ((sys.executable, True), (r"Q:\javmem\app\.venv\Scripts\python.exe", False),
                             (r"C:\Windows\System32\wslrelay.exe", False)):
        assert peers.serves_from(me, python) is expected
        assert ask["serves_from"](me, python) is expected
    assert peers.process_image(4) is None and ask["process_image"](4) is None  # 打不开的（System）
    assert peers.same_file(sys.executable, sys.executable.upper()) and not peers.same_file(sys.executable, None)


def test_a_parent_that_started_later_is_not_trusted_and_long_paths_compare(ask: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """第三回专审第 6 条：父进程退了、编号被正式库的 python 重用了，转发程序原来也会当成“正式库的 python 起的”。现在跟 walk_chain
    一样核起的时刻：父进程比它起得晚的、拿不到时刻的都不算。零碎：`\\\\?\\` 开头的写法比得出是同一个。"""
    prod, relay = r"Q:\javmem\app\.venv\Scripts\python.exe", r"C:\Windows\System32\wslrelay.exe"
    images = {10: relay, 20: prod}
    for module, table_name, image_name in ((peers, "_process_table", "process_image"),
                                           (ask["serves_from"].__globals__, "_process_table", "process_image")):
        for born_child, born_parent, trusted in ((5, 3, True), (5, 9, False), (5, None, False)):
            table = {10: (20, "wslrelay.exe"), 20: (1, "python.exe")}
            times = {10: born_child, 20: born_parent}
            fake_table = (lambda table=table, times=times: (table, times.get))
            fake_image = (lambda pid: images.get(pid))
            if module is peers:
                monkeypatch.setattr(peers, table_name, fake_table)
                monkeypatch.setattr(peers, image_name, fake_image)
                monkeypatch.setattr(peers.sys, "platform", "win32")
                assert peers.serves_from(10, prod) is trusted
            else:
                monkeypatch.setitem(module, table_name, fake_table)
                monkeypatch.setitem(module, image_name, fake_image)
                monkeypatch.setattr(module["sys"], "platform", "win32")
                assert ask["serves_from"](10, prod) is trusted
    long = "\\\\?\\" + sys.executable
    assert peers.same_file(long, sys.executable) and ask["same_file"](long, sys.executable)
