"""认人只看这个可见范围里的（D30，H3.23 A3）：看不到的一包话先用了同一个名字，不能把这边按别名认出来的一个人拆成两个。

实体照名字算编号，几个范围共用一行。以前只要库里有同名的就挂上去，不再按这个范围的别名找：财务那边先来过一句“李总……”，业务这边
“李总就是李明”“李总负责沙发订单”就挂到另一个“李总”上，问李明少答一条。名字、句子都是编的。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from helpers import ACCESS_YAML, SOURCES_YAML, World
from hypothesis import example, given, settings
from hypothesis import strategies as st
from test_query_view import one, view_of
from test_relcheck import relation
from test_write import day_packet, deliver, l3_fact, write

from javmem.application.extraction.write import LedgerWriter
from javmem.domain.extraction.merge import scope_key
from javmem.domain.extraction.normalize import Scope
from javmem.shared.runtime.config import Settings


def who(name: str, mention: str | None = None, key: str = "e1") -> dict[str, object]:
    return {"key": key, "mention": mention or name, "name": name, "type": "人"}


def extract(window) -> dict[str, object]:
    """“甲就是乙”：L3 给全名乙、写法甲；“甲管某单子”：L3 只看得到甲。每一句另记一条事实。"""
    entities, found, relations = {}, [], []
    for line in window.targets:
        text = line.text.rstrip("。")
        if match := re.fullmatch(r"(\S+)就是(\S+)", text):
            person = who(match[2], match[1], key=f"e{match[2]}")
        elif match := re.fullmatch(r"(\S+)负责(\S+订单)", text):
            person = who(match[1], key=f"e{match[1]}")
            order = {"key": f"o{match[2]}", "mention": match[2], "name": match[2], "type": "订单或合同"}
            entities[order["key"]] = order
            relations.append(relation(person, "负责", order, (line.ref, text)))
        else:
            continue
        entities[person["key"]] = person
        found.append(l3_fact(window, text, text, subject=person["key"]))
    return {"entities": list(entities.values()), "facts": found, "relations": relations}


def test_a_packet_one_cannot_see_does_not_split_a_person(world: World) -> None:
    deliver(world, day_packet("2031-02-01", "我：李总负责越南订单。", domain="[finance]"),
            day_packet("2031-02-02", "我：李总就是李明。"), day_packet("2031-02-03", "我：李总负责沙发订单。"))
    write(world, extract).close()
    with view_of(world) as view:  # desk-bot 只看业务区
        (found,) = view.find_by_name("李总")
        assert view.entity_name(found.entity_id) == "李明"
        row = one(view, "SELECT * FROM relations WHERE scope_partitions = '[\"business\"]'")
        assert view.relation_content(row) == "李明 负责 沙发订单"


def test_the_same_name_in_the_same_scope_is_still_the_same_person(world: World) -> None:
    """这个范围里已经用着的同名实体照旧就是它，后来才说“李总就是李明”的也不换。"""
    deliver(world, day_packet("2031-02-01", "我：李总负责越南订单。"), day_packet("2031-02-02", "我：李总就是李明。"),
            day_packet("2031-02-03", "我：李总负责沙发订单。"))
    write(world, extract).close()
    subjects = {row[0] for row in world.rows("SELECT e.canonical_name FROM relations AS r JOIN entities AS e ON e.entity_id = r.subject_entity_id")}
    assert subjects == {"李总"}


def test_what_counts_as_already_known_here(world: World) -> None:
    """一个实体在这个范围里算用着：有它的事实、关系、别名的出处、没处理的歧义，有一样就算（和删不删没人用的实体看的一样）；只在别的范围
    里有的不算。一样一样去掉，看是不是每样都认。"""
    deliver(world, day_packet("2031-02-01", "我：李总负责沙发订单。"))
    write(world, extract).close()
    (person,) = [row[0] for row in world.rows("SELECT entity_id FROM entities WHERE canonical_name = '李总'")]
    here, there = Scope(("business",), ()), Scope(("finance",), ())

    def used(conn) -> tuple[bool, bool]:  # noqa: ANN001
        writer = LedgerWriter(conn, extracted_by="", embedding_model="", register=False)
        return writer.entities.used_in(person, here), writer.entities.used_in(person, there)

    with closing(world.ledger()) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        assert used(conn) == (True, False)
        conn.execute("DELETE FROM evidence WHERE alias_id IS NOT NULL")
        assert used(conn) == (True, False)  # 别名的出处没了，还有事实、关系
        conn.execute("DELETE FROM relations")
        assert used(conn) == (True, False)  # 只剩事实
        conn.execute("DELETE FROM facts")
        assert used(conn) == (False, False)
        conn.execute("INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES ('ambiguous_entity', ?, '[]', '2031-02-01T00:00:00+08:00')",
                     (json.dumps({"entity_id": person, "candidates": [], "scope": scope_key(here)}),))
        assert used(conn) == (True, False)  # 只有一条没处理的歧义
        conn.rollback()


# ---------- 随机造：两边各说几句，看不到的那边怎么换，这边都一样 ----------

sentences = st.one_of(
    st.tuples(st.sampled_from(("李总", "小李")), st.sampled_from(("李明", "李总"))).filter(lambda two: two[0] != two[1]).map(
        lambda two: f"{two[0]}就是{two[1]}"),
    st.tuples(st.sampled_from(("李总", "小李", "李明")), st.sampled_from(("沙发", "越南"))).map(lambda two: f"{two[0]}负责{two[1]}订单"),
)
days = st.lists(st.tuples(st.sampled_from(("business", "finance")), sentences), min_size=2, max_size=7)


def business_side(told: list[tuple[str, str]]) -> list[tuple[object, ...]]:
    """写一遍账，业务区那边的样子：每条事实、关系挂在谁身上，谁有哪几个叫法，待确认。"""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "data").mkdir()
        (root / "sources.yaml").write_text(SOURCES_YAML, encoding="utf-8")
        (root / "access.yaml").write_text(ACCESS_YAML, encoding="utf-8")
        env = {"JAVMEM_DATA_DIR": str(root / "data"), "JAVMEM_SOURCES_FILE": str(root / "sources.yaml"),
               "JAVMEM_ACCESS_FILE": str(root / "access.yaml"), "JAVMEM_TIMEZONE": "+08:00"}
        os.environ.update(env)
        world = World((root / "data").resolve(), replace(Settings.from_env(env)))
        for number, (zone, text) in told:
            deliver(world, day_packet(f"2031-02-{number:02d}", f"我：{text}。", domain=f"[{zone}]"))
        write(world, extract).close()
        mine = "'[\"business\"]'"
        return [
            *[("事实", *row) for row in world.rows(f"SELECT content, subject_entity_id, status FROM facts WHERE scope_partitions = {mine} ORDER BY 1")],
            *[("关系", *row) for row in world.rows(
                f"SELECT subject_entity_id, object_entity_id, state, status FROM relations WHERE scope_partitions = {mine} ORDER BY 1, 2, 3")],
            *[("叫法", *row) for row in world.rows(
                "SELECT DISTINCT a.entity_id, a.alias_key FROM aliases AS a JOIN evidence AS v USING (alias_id) JOIN packets AS p"
                f" ON p.packet_id = v.packet_id WHERE p.partitions = {mine} ORDER BY 1, 2")],
            *[("待确认", *row) for row in world.rows(
                "SELECT json_extract(claims, '$.entity_id') FROM review_queue WHERE json_extract(claims, '$.scope') LIKE '%business%' ORDER BY 1")],
        ]


@settings(max_examples=25)
@given(told=days)
@example(told=[("finance", "李总负责越南订单"), ("business", "李总就是李明"), ("business", "李总负责沙发订单")])
def test_whatever_is_said_elsewhere_changes_nothing_here(told: list[tuple[str, str]]) -> None:
    """有没有看不到的那几包，业务区这边认到谁、现在是谁管、有没有待确认，一样。"""
    numbered = list(enumerate(told, 1))
    alone = [one_ for one_ in numbered if one_[1][0] == "business"]
    if alone:
        assert business_side(numbered) == business_side(alone)
