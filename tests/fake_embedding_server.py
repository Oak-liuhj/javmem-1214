"""起在 127.0.0.1 随机端口上的假向量服务（OpenAI 兼容的 /embeddings、/models），测 HTTP 这一层用，测完就关。

只有测试用：减肥块 6 从 javmem.infrastructure.models.embedding 原样搬过来，正式库那份不带它。
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterable, Mapping

from javmem.infrastructure.models.embedding import DEFAULT_MODEL, EMBEDDING_DIM, _estimate_tokens, fake_vector


class FakeEmbeddingServer:
    """起在 127.0.0.1 随机端口上的假向量服务，OpenAI 兼容的 /embeddings 和 /models。

    with FakeEmbeddingServer(api_key="k") as server: server.base_url ……。replies 按顺序给出每个请求的回法：
    一个状态码（429、500、401……）、"bad_json"、"short"（少回一条）、"wrong_dim"、"bad_status"（坏的状态行）、
    "short_body"（说好的长度没发完就断）、"huge"（超出 float32 的数）、"bool"、"zero"、"redirect"（302 到别处，
    别处收到的请求头记在 redirected），用完了正常回。同一时间有几个请求在跑记在 peak。
    """

    def __init__(self, *, api_key: str = "", replies: Iterable[int | str] = (), model: str = DEFAULT_MODEL) -> None:
        self.api_key = api_key
        self.replies: list[int | str] = list(replies)
        self.model = model
        self.requests: list[dict[str, object]] = []
        self.redirected: list[dict[str, str]] = []
        self.peak = 0
        self._busy = 0
        self._lock = threading.Lock()
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def __enter__(self) -> FakeEmbeddingServer:
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # 不往 stderr 打
                pass

            def _send(self, status: int, payload: object, headers: Mapping[str, str] | None = None) -> None:
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/").endswith("/elsewhere"):
                    owner.redirected.append({"authorization": self.headers.get("Authorization", "")})
                    self._send(200, {"object": "list", "data": []})
                    return
                if self.path.rstrip("/").endswith("/models"):
                    self._send(200, {"object": "list", "data": [{"id": owner.model, "object": "model"}]})
                else:
                    self._send(404, {"error": {"type": "not_found"}})

            def do_POST(self) -> None:  # noqa: N802
                with owner._lock:
                    owner._busy += 1
                    owner.peak = max(owner.peak, owner._busy)
                try:
                    self._handle()
                finally:
                    with owner._lock:
                        owner._busy -= 1

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                if self.path.rstrip("/").endswith("/elsewhere"):
                    owner.redirected.append({"authorization": self.headers.get("Authorization", "")})
                    self._send(200, {"object": "list", "data": []})
                    return
                if owner.api_key and self.headers.get("Authorization") != f"Bearer {owner.api_key}":
                    self._send(401, {"error": {"type": "invalid_api_key", "message": "密钥不对"}})
                    return
                if not self.path.rstrip("/").endswith("/embeddings"):
                    self._send(404, {"error": {"type": "not_found"}})
                    return
                request = json.loads(raw.decode("utf-8"))
                owner.requests.append(request)
                texts = request.get("input")
                if isinstance(texts, str):
                    texts = [texts]
                with owner._lock:
                    reply = owner.replies.pop(0) if owner.replies else "ok"
                if isinstance(reply, int):
                    self._send(reply, {"error": {"type": "fake", "code": str(reply), "message": "原文" + "".join(texts)}},
                               {"Retry-After": "0"} if reply == 429 else None)
                    return
                if reply == "bad_json":
                    self._send(200, b"{not json")
                    return
                if reply == "bad_status":
                    self.wfile.write(b"HTTP/1.1 abc\r\n\r\n")
                    self.close_connection = True
                    return
                if reply == "short_body":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "100000")
                    self.end_headers()
                    self.wfile.write(b'{"data": [')
                    self.close_connection = True
                    return
                if reply == "redirect":
                    self.send_response(302)
                    self.send_header("Location", self.path.rsplit("/", 1)[0] + "/elsewhere")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                vectors = [fake_vector(text) for text in texts]
                if reply == "huge":
                    vectors = [[1e39] * EMBEDDING_DIM for _ in texts]
                if reply == "bool":
                    vectors = [[True] * EMBEDDING_DIM for _ in texts]
                if reply == "zero":
                    vectors = [[0.0] * EMBEDDING_DIM for _ in texts]
                if reply == "short":
                    vectors = vectors[:-1]
                if reply == "wrong_dim":
                    vectors = [vector[:-1] for vector in vectors]
                data = [{"object": "embedding", "index": index, "embedding": vector} for index, vector in enumerate(vectors)]
                tokens = _estimate_tokens(texts)
                self._send(200, {"object": "list", "data": data, "model": owner.model,
                                 "usage": {"prompt_tokens": tokens, "total_tokens": tokens}})

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        assert self._server is not None and self._thread is not None
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
