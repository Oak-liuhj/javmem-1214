"""常驻查询程序认来路用（F2，H3.5 重做，H3.23 第四段）：本机一条 TCP 连接对面是哪个进程、哪个账户的，这个进程往上一路的程序名，
从哪个平台来的；还有一个口上谁在听。认法跟 ops/prod-bin/ask.py 一样（那边只用标准库、单独一个文件，所以抄了一份，改一边要改
两边：tests/test_query_peers.py 钉着两边的程序名单一样、两边看到的一样）：

- 进程链上有 QoderWake 的程序（WAKE_EXES），是 "wake"（最严，先看）；
- 有 OpenMausBot（以后叫 JavBot）的程序（JAVBOT_EXES），是 "javbot"（D400；在 Grok 前面看：链上两样都有的，说自己是 grok 的对不上）；
- 有 Grok 桌面程序的（GROK_EXES），是 "grok"；
- 有 Qoder 桌面版的（QBOT_EXES，QBot 的“交给本机”在它底下跑），是 "qbot"；
- 别的（本机自己跑的、链断了的、太深的）是 "other"，常驻程序一律不答。

程序名只是同一个账户里的标签（Bot 存心改名挡不住，docs/security.md 第 1 节）；别的账户靠账户挡：process_sid 看对面进程的令牌
用户，常驻程序只答跟它自己同一个账户的（审阅 12-14 第 2 条）。这台电脑一时查不了的（TCP 表、进程快照拿不到，表里找不到这条连接）
抛 LookupFailed：那不是身份不对，常驻程序回 503、客户端走老路（第二回专审第 5 条）。客户端看口时还核在听的是不是正式库的 python
（serves_from：它自己或者它的父进程是那个 python.exe，venv 的 python 是个转手的；第二回专审第 1 条第 3 样）。只在 Windows 上能用。
"""

from __future__ import annotations

import ipaddress
import struct
import sys
from collections.abc import Callable, Iterable, Mapping

ERROR_INSUFFICIENT_BUFFER = 122

WAKE_EXES = frozenset({"qodercli-wake.exe", "qoderwake.exe", "qoderwakew.exe"})
GROK_EXES = frozenset({"grok bot.exe"})
QBOT_EXES = frozenset({"qoder.exe"})
JAVBOT_EXES = frozenset({"openmausbot.exe"})
MAX_CHAIN = 32
AF_INET = 2  # IPv4 地址族的编号（不为一个常数 import socket：查询模块不开端口，见 tests/test_query_no_ports.py）
AF_INET6 = 23  # IPv6 地址族的编号（`Windows` 上）
TABLE_LISTENER, TABLE_ALL = 3, 5  # GetExtendedTcpTable：TCP_TABLE_OWNER_PID_LISTENER、TCP_TABLE_OWNER_PID_ALL
WAKE, GROK, QBOT, JAVBOT, OTHER = "wake", "grok", "qbot", "javbot", "other"
SLACK_ROWS = 64  # 再要 TCP 表的时候多留这么多行（两次调用之间又多了连接）


class LookupFailed(Exception):
    """这台电脑一时查不了：TCP 表、进程快照拿不到，表里找不到这条连接，进程已经没了。不是身份不对。"""


def origin(chain: Iterable[str]) -> str:
    """进程链（程序名，小写，近的在前）从哪个平台来。照 ask.py 的 caller_origin，只是这里不看环境变量里的 Grok 标记（看不到
    对面进程的环境）：标记删了的 Grok 子进程链上照样有 Grok 的程序。"""
    names = {name.lower() for name in chain}
    if names & WAKE_EXES:
        return WAKE
    if names & JAVBOT_EXES:
        return JAVBOT
    if names & GROK_EXES:
        return GROK
    if names & QBOT_EXES:
        return QBOT
    return OTHER


def walk_chain(table: Mapping[int, tuple[int, str]], born: Callable[[int], int | None], pid: int) -> list[str]:
    """照进程表从 pid 往上走（ask.py 的 walk_chain）：table 是 编号 → (父编号, 程序名)，born(编号) 是那个进程起的时刻（拿不到
    给 None）。父进程比它起得晚的（编号被重用了）、不在了的、绕回来的，停在那里。回程序名（小写），近的在前，最多 MAX_CHAIN 层。"""
    chain: list[str] = []
    seen: set[int] = set()
    while pid in table and pid not in seen and len(chain) < MAX_CHAIN:
        seen.add(pid)
        parent, exe = table[pid]
        chain.append(exe.lower())
        if parent not in table or parent in seen:
            break
        mine, theirs = born(pid), born(parent)
        if mine is not None and theirs is not None and theirs > mine:
            break
        pid = parent
    return chain


def chain_of(pid: int) -> list[str]:
    """这个进程往上一路的程序名。拿不到进程快照的（不是 Windows、出错）、快照里没有这个进程的（已经没了）抛 LookupFailed。"""
    if sys.platform != "win32":
        raise LookupFailed("不是 Windows")
    try:
        table, born = _process_table()
    except OSError:
        raise LookupFailed("拿不到进程快照") from None
    if pid not in table:
        raise LookupFailed("快照里没有这个进程")
    return walk_chain(table, born, pid)


def tcp_owner(client: tuple[str, int], server: tuple[str, int]) -> int:
    """本机上从 client（对面那一头：127.0.0.1 和它的临时口）连到 server（常驻程序这一头）的那条 TCP 连接，client 那一头的进程
    编号。只认 IPv4 的本机回环；表拿不到、表里找不到、不是 Windows 抛 LookupFailed。"""
    if sys.platform != "win32":
        raise LookupFailed("不是 Windows")
    try:
        rows = _rows(AF_INET, TABLE_ALL)
    except OSError:
        raise LookupFailed("拿不到 TCP 表") from None
    for local, remote, pid in rows:
        if local == client and remote == server:
            return pid
    raise LookupFailed("表里找不到这条连接")


def listeners(port: int) -> list[tuple[str, int]] | None:
    """这台电脑上在 port 上听着的：[(地址, 进程编号)]。IPv4 的地址写成 "127.0.0.1"、"0.0.0.0"，IPv6 的写成 "::1"、"::"。
    看不了的（不是 Windows、出错）回 None：调用的人当“不知道”，不当“没有”。"""
    if sys.platform != "win32":
        return None
    try:
        rows = _rows(AF_INET, TABLE_LISTENER) + _rows(AF_INET6, TABLE_LISTENER)
    except OSError:
        return None
    return [(local[0], pid) for local, _, pid in rows if local[1] == port]


def wide_listeners(found: Iterable[tuple[str, int]]) -> list[str]:
    """listeners 回的里面，不只听本机 IPv4 回环的：0.0.0.0、任何 IPv6（:: 双栈的连 IPv4 也接）。同一个口上有它们在听，
    127.0.0.1 那一个一停，连接就归它们（审阅 12-14 第 1 条）。"""
    return sorted({address for address, _ in found if address == "0.0.0.0" or ":" in address})


def process_sid(pid: int) -> str | None:
    """这个进程是哪个账户的：令牌用户的 SID（S-1-5-21-… 这样）。打不开的（别的账户的、没了的、不是 Windows）回 None。"""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        return _token_sid(handle)
    finally:
        kernel32.CloseHandle(handle)


def process_image(pid: int) -> str | None:
    """这个进程的程序文件（完整路径，QueryFullProcessImageNameW）。打不开的（别的账户的、没了的、不是 Windows）回 None。"""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return buffer.value
    finally:
        kernel32.CloseHandle(handle)


def same_file(one: str | None, two: str | None) -> bool:
    """两个路径是不是同一个文件（大小写不论、照真实路径比，`\\\\?\\` 开头的长路径写法去掉那个头）。有一个没有的不算。"""
    import os

    if not one or not two:
        return False
    return os.path.normcase(_plain(os.path.realpath(_plain(one)))) == os.path.normcase(
        _plain(os.path.realpath(_plain(two)))
    )


def _plain(text: str) -> str:
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    return text[4:] if text.startswith("\\\\?\\") else text


def serves_from(pid: int, python: str) -> bool:
    """在听的这个进程是不是 python 那个程序起的：它自己就是，或者它的父进程是（venv 里的 python.exe 是个转手的，真干活的是它起的
    那个）。父进程要比它起得早（跟 walk_chain 一样：编号被重用了的不是真的父进程，第三回专审第 6 条），拿不到时刻的当不是。
    Docker、WSL 的转发程序（com.docker.backend.exe、wslrelay.exe）这类都不是。查不了的当不是。"""
    if same_file(process_image(pid), python):
        return True
    if sys.platform != "win32":
        return False
    try:
        table, born = _process_table()
    except OSError:
        return False
    parent = table.get(pid, (None, ""))[0]
    if parent is None or parent not in table:
        return False
    mine, theirs = born(pid), born(parent)
    if mine is None or theirs is None or theirs > mine:
        return False
    return same_file(process_image(parent), python)


def current_sid() -> str | None:
    """这个进程自己的账户（令牌用户的 SID）。"""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    return _token_sid(kernel32.GetCurrentProcess())


def _token_sid(process: object) -> str | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    try:
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))  # TokenUser：先问要多大
        if not needed.value:
            return None
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 1, buffer, needed, ctypes.byref(needed)):
            return None
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]  # TOKEN_USER 开头就是 SID 的指针
        text = ctypes.c_void_p()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return None
        try:
            return ctypes.wstring_at(text.value) if text.value is not None else None
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


def _table(family: int, table_class: int) -> bytes:
    """GetExtendedTcpTable 原样回的那一块。"""
    if sys.platform != "win32":
        raise OSError("仅 Windows 支持读取此连接表")
    import ctypes
    from ctypes import wintypes

    iphlpapi = ctypes.WinDLL("iphlpapi")
    iphlpapi.GetExtendedTcpTable.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.BOOL,
        wintypes.ULONG,
        ctypes.c_int,
        wintypes.ULONG,
    ]
    iphlpapi.GetExtendedTcpTable.restype = wintypes.DWORD
    size = wintypes.DWORD(0)
    row = 24 if family == AF_INET else 56
    for _ in range(5):  # 两次调用之间连接多了：再要一回，多留 SLACK_ROWS 行
        buffer = ctypes.create_string_buffer(max(size.value + (SLACK_ROWS * row if size.value else 0), 4))
        result = iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, family, table_class, 0)
        if result == 0:
            return buffer.raw[: size.value]
        if result != ERROR_INSUFFICIENT_BUFFER:  # ERROR_INSUFFICIENT_BUFFER
            raise OSError(f"GetExtendedTcpTable 回 {result}")
    raise OSError("GetExtendedTcpTable 一直嫌缓冲不够")


def _rows(family: int, table_class: int) -> list[tuple[tuple[str, int], tuple[str, int], int]]:
    """一张 TCP 表：每一条 (本地地址和口, 对面地址和口, 进程编号)。IPv4 一行 24 个字节，IPv6 一行 56 个字节（MIB_TCP6ROW_OWNER_PID）。"""
    raw = _table(family, table_class)
    (count,) = struct.unpack_from("<I", raw, 0)
    rows = []
    for index in range(count):
        if family == AF_INET:
            _, local_addr, local_port, remote_addr, remote_port, pid = struct.unpack_from("<6I", raw, 4 + index * 24)
            rows.append(
                ((_address(local_addr), _port(local_port)), (_address(remote_addr), _port(remote_port)), int(pid))
            )
        else:
            base = 4 + index * 56
            local = raw[base : base + 16]
            _, local_port = struct.unpack_from("<2I", raw, base + 16)
            remote = raw[base + 24 : base + 40]
            _, remote_port, _, pid = struct.unpack_from("<4I", raw, base + 40)
            rows.append(
                (
                    (str(ipaddress.IPv6Address(local)), _port(local_port)),
                    (str(ipaddress.IPv6Address(remote)), _port(remote_port)),
                    int(pid),
                )
            )
    return rows


def _address(value: int) -> str:
    """TCP 表里的 IPv4 地址（网络字节序存在一个 DWORD 里）→ "127.0.0.1" 这样。"""
    return ".".join(str(part) for part in struct.pack("<I", value))


def _port(value: int) -> int:
    """TCP 表里的口：低 16 位是网络字节序（高 16 位可能是垃圾），换成数。"""
    low = value & 0xFFFF
    return ((low & 0xFF) << 8) | (low >> 8)


def _process_table() -> tuple[dict[int, tuple[int, str]], Callable[[int], int | None]]:
    """进程快照（Toolhelp32，照 ask.py）：(编号 → (父编号, 程序名), born)。"""
    if sys.platform != "win32":
        raise OSError("仅 Windows 支持读取此进程快照")
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        raise OSError("拿不到进程快照")
    table: dict[int, tuple[int, str]] = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            table[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), str(entry.szExeFile))
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)

    def born(pid: int) -> int | None:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                return None
            return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        finally:
            kernel32.CloseHandle(handle)

    return table, born
