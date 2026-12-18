"""规43（属性测试）：MCP 每一回都照格式答：现行版（2026-07-28）的结果都带 resultType，tools/list、server/discover 另带缓存提示
（ttlMs 不小于 0 的整数、cacheScope 是 public 或 private）；握手版（2025-11-25、2025-06-18）不带这两项。

另起一个子进程跑 `javmem serve`（stdio），随机一段会话：随机挑一版协议（握手版先 initialize），随机发几条请求（tools/list、tools/call
五个工具随机入参、ping、server/discover、没有的方法、不是 JSON 的一行）。对照（版本、格式照开发说明“查询服务”那一节）：
- 每一条请求正好回一行，是 JSON-RPC 2.0，id 和请求一样，result、error 只有一个；
- 现行版：几样结果有该有的字段（tools/call 要 content，server/discover、tools/list 要缓存提示）；握手版的结果里没有 ttlMs、cacheScope
  （server/discover 只有现行版有，握手版的会话里问了照现行版答，不算）；
- tools/call 的 content 是一串 {type: text, text: 字}；标准输出里只有协议的消息。

钉的老毛病：D294（缺了缓存提示，qodercli 1.1.97 列出来 0 个工具）。管的代码：query/mcp.py。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import Desk, Packet, desk, talk, tier

MODERN = "2026-07-28"
HANDSHAKE = ("2025-11-25", "2025-06-18")
META = {"io.modelcontextprotocol/clientInfo": {"name": "property-test", "version": "1"}, "io.modelcontextprotocol/clientCapabilities": {}}
CALLS = [("raw_search", {"query": "到港"}), ("memory_search", {"query": "青柚那批瓷砖"}), ("entity_card", {"entity": "X1 票据"}),
         ("timeline", {"entity": "X1 票据", "time_from": "2031-03-01T00:00:00+08:00"}),
         ("relation_at", {"entity": "X1 票据", "relation": "托管于", "at": "2031-03-05"}), ("entity_card", {}), ("nope", {"x": 1})]
METHODS = ("tools/list", "tools/call", "ping", "server/discover", "no/such/method", "不是 JSON")
REQUIRED = {"server/discover": {"resultType", "ttlMs", "cacheScope", "supportedVersions", "capabilities"},
            "tools/list": {"resultType", "ttlMs", "cacheScope", "tools"}, "tools/call": {"resultType", "content"}, "ping": {"resultType"}}


def session(here: Desk, version: str, requests: list[tuple[str, int]]) -> list[tuple[str, dict | None, dict]]:
    """跑一回 javmem serve，发一串请求；回 (方法, 请求, 回复) 的列表。"""
    lines, sent = [], []
    if version != MODERN:
        lines.append({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                      "params": {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "property-test", "version": "1"}}})
        lines.append({"jsonrpc": "2.0", "method": "notifications/initialized"})
    for number, (method, pick) in enumerate(requests, start=1):
        if method == "不是 JSON":
            sent.append((method, None))
            lines.append("{这不是 JSON")
            continue
        params: dict = {}
        if method == "tools/call":
            name, arguments = CALLS[pick % len(CALLS)]
            params = {"name": name, "arguments": arguments}
        if version == MODERN:
            params["_meta"] = {**META, "io.modelcontextprotocol/protocolVersion": MODERN}
        request = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        sent.append((method, request))
        lines.append(request)
    text = "".join((line if isinstance(line, str) else json.dumps(line, ensure_ascii=False)) + "\n" for line in lines)
    env = {**os.environ, "JAVMEM_CALLER": "desk-bot", "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "javmem", "serve"], input=text.encode("utf-8"), capture_output=True,
                          env=env, timeout=120)
    replies = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines() if line.strip()]
    if version != MODERN:
        assert replies and replies[0].get("id") == 0 and "result" in replies[0], f"initialize 没答好：{replies[:1]}"
        replies = replies[1:]
    assert len(replies) == len(sent), f"发了 {len(sent)} 条请求，回了 {len(replies)} 行：{done.stdout.decode('utf-8')[-600:]}"
    return [(method, request, reply) for (method, request), reply in zip(sent, replies, strict=True)]


@tier(ci=6)
@given(chosen=talk(), version=st.sampled_from((MODERN, *HANDSHAKE)),
       requests=st.lists(st.tuples(st.sampled_from(METHODS), st.integers(0, 6)), min_size=1, max_size=6))
def test_every_reply_has_the_shape_its_protocol_version_wants(template: Path, chosen: list[Packet], version: str,
                                                              requests: list[tuple[str, int]]) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        here.write()
        for method, request, reply in session(here, version, requests):
            assert reply.get("jsonrpc") == "2.0" and ("result" in reply) != ("error" in reply), f"{method}：{reply}"
            if request is None:  # 不是 JSON 的那一行：回一个解析错，id 是 null
                assert "error" in reply and reply.get("id") is None, f"不是 JSON 的一行，回的是 {reply}"
                continue
            assert reply.get("id") == request["id"], f"{method} 的回复 id 对不上：{reply}"
            if "error" in reply:
                assert isinstance(reply["error"].get("code"), int) and isinstance(reply["error"].get("message"), str), reply
                continue
            result = reply["result"]
            if version == MODERN and method in REQUIRED:
                missing = REQUIRED[method] - set(result)
                assert not missing, f"现行版 {method} 缺 {sorted(missing)}：{result}"
                assert result["resultType"] == "complete"
                if "ttlMs" in REQUIRED[method]:
                    assert isinstance(result["ttlMs"], int) and not isinstance(result["ttlMs"], bool) and result["ttlMs"] >= 0
                    assert result["cacheScope"] in ("public", "private")
            if version != MODERN and method != "server/discover":  # server/discover 只有现行版有，握手版里问了照现行版答
                assert "ttlMs" not in result and "cacheScope" not in result, f"握手版 {version} 的 {method} 带了缓存提示：{result}"
            if method == "tools/call":
                assert all(item.get("type") == "text" and isinstance(item.get("text"), str) for item in result.get("content", [])), result
            event(f"{'现行版' if version == MODERN else '握手版'} {method} 答了")
