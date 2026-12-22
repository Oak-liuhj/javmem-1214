"""按内容缓存向量，写入账本前复查事实内容，避免覆盖服务调用期间的修改。"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Mapping

from javmem.infrastructure.models.embedding import EMBEDDING_DIM, Embedder, EmbedStats, RecordCall, embed_all
from javmem.infrastructure.storage.ledger import transaction
from javmem.infrastructure.storage.vectors import VectorCache, text_sha256
from javmem.shared.runtime.timeutil import local_timestamp


def missing_vectors(conn: sqlite3.Connection, model: str) -> dict[str, str]:
    """向量没有、或者不是这个模型、不是这段文字算的事实：事实编号 → 事实文字。

    向量表每一行带着 10 KB 的向量：这个模型的编号和指纹从迁移 0019 的索引里顺着读一遍，不连表一条条按编号回表找（事实多了
    每找一条都要读一页，一次写账跑两遍）。事实照原来的先后（rowid）顺着读，找出来的和原来连表查的一样：别的模型的向量不进
    字典，照样算缺；有这个模型的向量才算文字的指纹。两句在同一个读事务里，和原来一条语句一样看到的是同一个时刻。"""
    missing: dict[str, str] = {}
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        have = dict(
            conn.execute(
                "SELECT fact_id, text_sha256 FROM fact_vectors WHERE model = ? AND fact_id IS NOT NULL", (model,)
            )
        )
        for fact_id, content in conn.execute("SELECT fact_id, content FROM facts ORDER BY rowid"):
            if content and ((digest := have.get(fact_id)) is None or digest != text_sha256(content)):
                missing[fact_id] = content
    finally:
        if own and conn.in_transaction:  # 出了错 SQLite 可能自己回滚了：再提交会报错，盖掉原来那个错
            conn.execute("COMMIT")
    return missing


def fill_vectors(
    conn: sqlite3.Connection,
    cache: VectorCache,
    embedder: Embedder,
    *,
    record: RecordCall | None = None,
    sleep: Callable[[float], None] = time.sleep,
    stats: EmbedStats | None = None,
    rejected: set[str] | None = None,
) -> int:
    """把缺的向量补上：缓存里有的直接用，没有的调向量服务（每批算完就进缓存）。返回补了几条。

    服务一直拒的那几段文字跳过，记进 rejected，这一次不再发，下次再试；服务调不通抛 EmbeddingError，已经补上的留着。
    """
    rejected = rejected if rejected is not None else set()
    missing = missing_vectors(conn, embedder.name)
    if not missing:
        return 0
    texts = sorted(set(missing.values()))
    found = cache.get(embedder.name, texts)
    todo = [text for text in texts if text not in found and text not in rejected]

    def keep(done: dict[str, bytes]) -> None:
        cache.put(embedder.name, done)
        found.update(done)

    try:
        if todo:
            embed_all(todo, embedder, record=record, sleep=sleep, stats=stats, store=keep)
            rejected.update(text for text in todo if text not in found)
    finally:
        filled = _write_vectors(conn, embedder.name, missing, found)
    return filled


def _write_vectors(conn: sqlite3.Connection, model: str, missing: Mapping[str, str], found: Mapping[str, bytes]) -> int:
    now = local_timestamp()
    rows = [
        (fact_id, model, EMBEDDING_DIM, text_sha256(content), found[content], now)
        for fact_id, content in sorted(missing.items())
        if content in found
    ]
    if not rows:
        return 0
    with transaction(conn):  # 调服务的这几秒里收件可能删了、改了事实：只写还在、文字没变的
        cursor = conn.executemany(
            "INSERT OR REPLACE INTO fact_vectors (fact_id, model, dim, text_sha256, vector, created_at)"
            " SELECT ?1, ?2, ?3, ?4, ?5, ?6 WHERE EXISTS (SELECT 1 FROM facts WHERE fact_id = ?1 AND content = ?7)",
            [(*row, missing[row[0]]) for row in rows],
        )
    return max(cursor.rowcount, 0)
