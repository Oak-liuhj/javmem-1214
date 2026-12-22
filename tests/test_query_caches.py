"""查询留在程序里的（H3.23 第四段，报告“提速-做法”第三处小改）：读好的别名表照内容留着；切词的词典不留，每问现算（审阅 12-14
第 1–3 条以后拿掉了留着的那一半）。答的跟另起的程序一字不差，见 tests/test_speed_query_net.py；这里钉细处。名字都是编的。
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
import query_world
from helpers import World
from query_world import build_world

from javmem.application.query import search as tools
from javmem.application.query.view import LedgerView
from javmem.domain.governance.access import load_identity
from javmem.domain.language import lexicon as lx
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.shared.runtime.config import ConfigError


@pytest.fixture(scope="module")
def qworld(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_world(tmp_path_factory.mktemp("query-caches"))


def view_of(world: World, caller: str) -> tuple[LedgerView, sqlite3.Connection]:
    s = replace(world.settings, caller=caller)
    identity = load_identity(s)
    conn = connect_readonly(s.library(identity.env).db_path)
    return LedgerView(conn, identity, s, as_of=s.now()), conn


def dictionary(world: World, caller: str) -> list[str]:
    view, conn = view_of(world, caller)
    try:
        return tools.search_dictionary(view)
    finally:
        conn.close()


# ---------- 别名表 ----------


def test_the_lexicon_is_kept_by_content_not_by_time(tmp_path: Path) -> None:
    path = tmp_path / "lexicon.yaml"
    path.write_text(query_world.LEXICON, encoding="utf-8")
    first = lx.load_lexicon_kept(path)
    assert lx.load_lexicon_kept(path) is first  # 一个字节没变：同一份
    os.utime(path, ns=(1_950_000_000 * 10**9, 1_950_000_000 * 10**9))
    assert lx.load_lexicon_kept(path) is first  # 只动了改动时刻：照旧
    moment = path.stat().st_mtime_ns
    path.write_text(query_world.LEXICON.replace("names: [李明, 小李]", "names: [小李, 李明]"), encoding="utf-8")
    os.utime(path, ns=(moment, moment))  # 大小一样、改动时刻摆回原样
    swapped = lx.load_lexicon_kept(path)
    assert swapped is not first and swapped.groups[0].names[0] == "小李"
    lx.merges_path(path).write_text('{"id": "M0001", "kind": "merge", "at": "2031-03-07T09:00:00+08:00", "by": "test", "note": "", '
                                    '"type": "人", "standard": "李明", "names": ["李明", "小李"], "old_ids": [], "new_id": ""}\n',
                                    encoding="utf-8")
    merged = lx.load_lexicon_kept(path)
    assert merged is not swapped and merged.groups[0].names[0] == "李明"  # 旁边的合并记录多了一条：另读


def test_a_broken_lexicon_is_reported_every_time_and_never_kept(tmp_path: Path) -> None:
    path = tmp_path / "lexicon.yaml"
    path.write_text("format: javmem-lexicon/2\naliases: 不是列表\n", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(ConfigError):
            lx.load_lexicon_kept(path)
    assert lx.load_lexicon_kept(None) is lx.EMPTY


def test_a_lexicon_that_changes_while_it_is_read_is_not_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """读到一半文件被改了（读前、读后指纹不一样）：这一份不留，下一回照文件现在的样子另读。"""
    path = tmp_path / "lexicon.yaml"
    path.write_text(query_world.LEXICON, encoding="utf-8")
    real = lx.load_lexicon

    def changing(where: Path) -> lx.Lexicon:
        loaded = real(where)
        where.write_text(query_world.LEXICON.replace("报价单", "定金单"), encoding="utf-8")
        return loaded

    monkeypatch.setattr(lx, "load_lexicon", changing)
    first = lx.load_lexicon_kept(path)
    monkeypatch.setattr(lx, "load_lexicon", real)
    again = lx.load_lexicon_kept(path)
    assert again is not first and "定金单" in again.words and "报价单" in first.words


# ---------- 切词的词典：每问现算 ----------


def test_the_dictionary_is_worked_out_in_every_question(qworld: World, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = tools._dictionary_now
    monkeypatch.setattr(tools, "_dictionary_now", lambda view: calls.append(view.identity.name) or real(view))
    assert dictionary(qworld, "desk-bot") == dictionary(qworld, "desk-bot")
    assert calls == ["desk-bot", "desk-bot"]
    assert not hasattr(tools, "keep_dictionaries")  # 照“第几代”留词典的那一样拿掉了（审阅 12-14），也就没有盯着账本的连接
