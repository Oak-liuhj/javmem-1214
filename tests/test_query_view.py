"""账本视图（J5.5，javmem.application.query.view）：看得到的规矩、名字、每条结果的四样和别的字段、证据。样例都是编的。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from helpers import SHANGHAI, World, as_json
from query_world import AS_OF, LOGISTICS, build_world, relation
from share_world import ACCESS, SOURCES
from spotter import SpotModel, extract_into_store
from test_merging import proposal_of
from test_merging_undo import merge_into
from test_owner_words import mail_packet
from test_write import day_packet, deliver, l3_fact, write

from javmem.application.governance.withdraw import withdraw
from javmem.application.query import targets as tools
from javmem.application.query.tools import entity_card, memory_search
from javmem.application.query.view import NO_NAME, LedgerView, mask_names, period
from javmem.domain.extraction.merge import entity_id_of, name_key
from javmem.domain.governance.access import load_identity
from javmem.infrastructure.storage.ledger import connect_readonly
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings


@pytest.fixture(scope="module")
def qworld(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_world(tmp_path_factory.mktemp("query-view"))


@contextmanager
def view_of(world: World, caller: str = "desk-bot", *, library: str | None = None, **options: object) -> Iterator[LedgerView]:
    settings = world.as_caller(caller).settings
    identity = load_identity(settings)
    conn = connect_readonly(settings.library(library or identity.env).db_path)
    try:
        conn.execute("BEGIN")
        yield LedgerView(conn, identity, settings, as_of=settings.now(), **options)  # type: ignore[arg-type]
    finally:
        conn.close()


def one(view: LedgerView, sql: str, *params: object) -> sqlite3.Row:
    (row,) = view.conn.execute(sql, params).fetchall()
    return row


# ---------- 时间段 ----------


def test_period_by_precision() -> None:
    tz = timezone(timedelta(hours=8))

    def span(text: str) -> tuple[str, str]:
        found = period(text, tz)
        assert found is not None
        return tuple(datetime.fromtimestamp(x, tz).isoformat() for x in found)  # type: ignore[return-value]

    assert span("2026-11-09") == ("2026-11-09T00:00:00+08:00", "2026-11-10T00:00:00+08:00")
    assert span("2026-11") == ("2026-11-01T00:00:00+08:00", "2026-12-01T00:00:00+08:00")
    assert span("2026-12") == ("2026-12-01T00:00:00+08:00", "2027-01-01T00:00:00+08:00")
    assert span("2026-Q4") == ("2026-10-01T00:00:00+08:00", "2027-01-01T00:00:00+08:00")
    assert span("2026-Q1") == ("2026-01-01T00:00:00+08:00", "2026-04-01T00:00:00+08:00")
    assert span("2026") == ("2026-01-01T00:00:00+08:00", "2027-01-01T00:00:00+08:00")
    assert span("2026-11-09T10:30+07:00") == ("2026-11-09T11:30:00+08:00", "2026-11-09T11:31:00+08:00")
    assert span("2026-11-09T10:30") == ("2026-11-09T10:30:00+08:00", "2026-11-09T10:31:00+08:00")
    for bad in (None, "", "下周", "2026-13", "2026-02-30", "2026-Q5"):
        assert period(bad, tz) is None


# ---------- 看得到的 ----------


def visible_attributes(view: LedgerView) -> set[str]:
    conditions, params = view.fact_conditions("f")
    return {row[0] for row in view.conn.execute(f"SELECT f.attribute FROM facts AS f WHERE {' AND '.join(conditions)}", params)}


def test_facts_follow_partitions_and_every_sensitive_tag(qworld: World) -> None:
    """管账的包是 finance 分区、payroll 标记：desk-bot 分区就不对，books-bot 两样都能看（文档 3.3）。测试身份开的是测试库。"""
    for caller, seen in (("desk-bot", False), ("books-bot", True), ("owner-console", True), ("trial-bot", False)):
        with view_of(qworld, caller) as view:
            assert ("发放时间" in visible_attributes(view)) is seen, caller
    with view_of(qworld, "trial-bot") as view:
        assert visible_attributes(view) == {"出货日期"}  # 测试库里只有测试包的那一条


def test_requested_partitions_narrow_what_is_seen(qworld: World) -> None:
    with view_of(qworld, "owner-console", partitions=["finance"]) as view:
        conditions, params = view.fact_conditions("f")
        rows = view.conn.execute(f"SELECT f.attribute FROM facts AS f WHERE {' AND '.join(conditions)}", params).fetchall()
        assert {row[0] for row in rows} == {"发放时间"}
        assert view.find_by_name("老周") == []  # 别名的出处都在 business 的包里


def test_an_entity_is_seen_through_facts_relations_or_aliases(qworld: World) -> None:
    with view_of(qworld, "desk-bot") as view:
        payroll = one(view, "SELECT entity_id FROM entities WHERE canonical_name = '十一月工资单'")[0]
        zhou = one(view, "SELECT entity_id FROM entities WHERE canonical_name = '周建华'")[0]
        assert view.entity_visible(zhou) and not view.entity_visible(payroll)
        assert view.find_by_id(payroll) is None
    with view_of(qworld, "books-bot") as view:
        assert view.entity_visible(payroll) and view.find_by_id(payroll) == payroll


def test_withdrawn_sentences_are_not_evidence_even_if_a_row_still_points_at_them(qworld: World, tmp_path) -> None:
    """撤回会去掉证据；这里直接把一句标成撤回（不经撤回命令），账本视图照样不给它。"""
    world = build_world(tmp_path / "w")
    with view_of(world) as view:
        row = one(view, "SELECT * FROM facts WHERE attribute = '定金'")
        assert view.fact_item(row)["evidence_total"] == 1
    world.execute("UPDATE raw_sentences SET withdrawn_at = '2026-11-10T00:00:00+08:00' WHERE text LIKE '%定金到账%'")
    with view_of(world) as view:
        item = view.fact_item(one(view, "SELECT * FROM facts WHERE attribute = '定金'"))
        assert (item["evidence"], item["evidence_total"]) == ([], 0)


# ---------- 名字 ----------


def test_standard_names_with_visible_evidence_or_from_the_lexicon_are_shown(qworld: World) -> None:
    with view_of(qworld) as view:
        names = {row[0]: view.entity_name(row[1]) for row in view.conn.execute("SELECT canonical_name, entity_id FROM entities")}
        assert names["周建华"] == "周建华"  # 原文里有“老周就是周建华”
        assert names["李明"] == "李明"  # 原文里没有“李明”，可它是别名表里写的标准名
        assert names["越南那批订单"] == "越南那批订单"


def test_a_standard_name_without_evidence_falls_back_to_the_earliest_alias(qworld: World) -> None:
    no_lexicon = replace(qworld, settings=replace(qworld.settings, lexicon_file=None))
    with view_of(no_lexicon) as view:
        liming = one(view, "SELECT entity_id FROM entities WHERE canonical_name = '李明'")[0]
        assert view.entity_name(liming) == "小李"
        assert [m.entity_id for m in view.find_by_name("李明")] == []  # 看不到的名字对不上
        assert [(m.entity_id, m.matched_alias) for m in view.find_by_name("小李")] == [(liming, "小李")]


ZHOU = {"key": "e1", "mention": "老周", "name": "周建华", "type": "人"}


def zhou_facts(window):
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        if text == "老周就是周建华":
            found.append(l3_fact(window, text, "周建华也叫老周", subject="e1", attribute="称呼", value="老周"))
        if text == "老周说舱位订好了":
            found.append(l3_fact(window, text, "周建华说舱位订好了", subject="e1", attribute="舱位", value="订好了"))
    return {"entities": [ZHOU], "facts": found}


def test_a_standard_name_whose_evidence_was_withdrawn_is_not_shown(world: World) -> None:
    """撤回了“老周就是周建华”那一包，别的包里“老周”的事实不能把全名带出来。"""
    first = day_packet("2026-11-01", "我：老周就是周建华。")
    deliver(world, first, day_packet("2026-11-02", "我：老周说舱位订好了。"))
    write(world, zhou_facts).close()
    world = world.as_caller("desk-bot")
    with view_of(world) as view:
        zhou = one(view, "SELECT entity_id FROM entities")[0]
        assert view.entity_name(zhou) == "周建华"
    withdraw(world.settings, "prod", packets=["2026-11-01_2330_desk-bot"])
    with view_of(world) as view:
        assert view.entity_name(zhou) == "老周"
        assert view.find_by_name("周建华") == []
        item = view.fact_item(one(view, "SELECT * FROM facts"))
        assert item["fact"]["subject"] == {"id": zhou, "name": "老周"}
        # 审阅第 2 条：事实的文字是 L3 写的，里面还写着全名：换成看得到的叫法
        assert item["content"] == "老周说舱位订好了"
    found = memory_search({"query": "周建华"}, settings=world.settings)
    assert found["result"] == "none"
    assert "周建华" not in json.dumps(memory_search({"query": "舱位"}, settings=world.settings), ensure_ascii=False)


def test_without_any_visible_name_the_standard_name_is_not_used_as_a_fallback(world: World) -> None:
    """审阅第 1 条：两个叫法的出处都只在撤回的那一句里，实体还靠别的事实看得到。名字不能退回去写标准名，
    拿标准名也对不上（3.2：标准名换成看得到的别名；第 9 节：撤回的内容查不到）。"""
    deliver(world, day_packet("2026-11-01", "我：老周就是周建华。", "我：老周说舱位订好了。"))
    write(world, zhou_facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", sentences=["2026-11-01_2330_desk-bot#1.1.1"])
    with view_of(world) as view:
        zhou = one(view, "SELECT entity_id FROM entities")[0]
        assert view.entity_visible(zhou)
        assert view.entity_name(zhou) == NO_NAME
        assert view.find_by_name("周建华") == [] and view.find_by_name("老周") == []
        assert view.find_by_id(zhou) == zhou


BAI = {"key": "e1", "mention": "柏庭舟", "name": "柏庭舟", "type": "人"}


def bai_facts(window):
    """柏庭舟在群里说自己的事：名字只在“说话人”一栏，L3 拿它当主体写进事实。"""
    found = [l3_fact(window, line.text.rstrip("。"), f"柏庭舟{line.text.rstrip('。')[1:]}", subject="e1", attribute="安排", value=line.text.rstrip("。")[1:])
             for line in window.targets if line.text.startswith("我")]
    return {"entities": [BAI] if found else [], "facts": found}


def test_a_name_written_only_as_the_speaker_is_shown(world: World) -> None:
    """名字只写在“说话人”一栏、没有哪句话写着它，记不下叫法的出处（H3.23 A4：群里 58 条有 17 条把说话人自己的名字藏成了“[没有看得到的
    叫法]”）。那一句的说话人本来就原样返回，名字照写；按名字也查得到。"""
    deliver(world, day_packet("2026-11-01", "柏庭舟：我下周换空调。"))
    write(world, bai_facts).close()
    world = world.as_caller("desk-bot")
    with view_of(world) as view:
        (bai,) = [row[0] for row in view.conn.execute("SELECT entity_id FROM entities")]
        assert view.conn.execute("SELECT count(*) FROM aliases").fetchone()[0] == 0
        assert view.entity_name(bai) == "柏庭舟" and [match.entity_id for match in view.find_by_name("柏庭舟")] == [bai]
        item = view.fact_item(one(view, "SELECT * FROM facts"))
        assert item["content"] == "柏庭舟下周换空调" and item["fact"]["subject"] == {"id": bai, "name": "柏庭舟"}
        assert [row["speaker"] for row in item["evidence"]] == ["柏庭舟"]
    assert memory_search({"query": "柏庭舟"}, settings=world.settings)["result"] == "hit"
    with view_of(world, partitions=("general",)) as view:  # 只看别的分区的，照旧什么都没有
        assert view.find_by_name("柏庭舟") == [] and view.entity_name(bai) == NO_NAME


def test_a_speaker_seen_only_in_a_relation_is_shown(world: World) -> None:
    deliver(world, day_packet("2026-11-01", "柏庭舟：我十一月起在示例物流上班。"))

    def extract(window) -> dict:
        (line,) = window.targets
        quote = (line.ref, line.text.rstrip("。"))
        return {"entities": [BAI, LOGISTICS], "facts": [], "relations": [relation(BAI, "任职于", LOGISTICS, quote)]}

    write(world, extract).close()
    with view_of(world.as_caller("desk-bot")) as view:
        assert view.relation_item(one(view, "SELECT * FROM relations"))["relation"]["subject"]["name"] == "柏庭舟"


def test_a_withdrawn_line_no_longer_shows_its_speaker(world: World) -> None:
    """那一句撤回了的，说话人那一栏也不给了。这里直接标成撤回，不经撤回命令：事实还在。"""
    deliver(world, day_packet("2026-11-01", "柏庭舟：我下周换空调。"))
    write(world, bai_facts).close()
    world.execute("UPDATE raw_sentences SET withdrawn_at = '2026-11-10T00:00:00+08:00'")
    with view_of(world.as_caller("desk-bot")) as view:
        assert view.fact_item(one(view, "SELECT * FROM facts"))["content"] == f"{NO_NAME}下周换空调"


def test_a_withdrawn_sender_is_not_shown_as_the_speaker(world: World) -> None:
    """邮件：发件人那一栏撤回了，信里别的句子的说话人写成“[已撤回]”，名字跟着藏。"""
    deliver(world, mail_packet("2026-11-02", "舱位订好了。"), folder="inbox/mail-sales-a")
    sender = world.rows("SELECT speaker FROM raw_sentences WHERE field IS NULL")[0][0]
    person = {"key": "e1", "mention": sender, "name": sender, "type": "人"}
    write(world, lambda window: {"entities": [person], "facts": [
        l3_fact(window, "舱位订好了", f"{sender}说舱位订好了", subject="e1", attribute="舱位", value="订好了")]}).close()
    caller = world.as_caller("owner-console")
    with view_of(caller, "owner-console") as view:
        assert view.fact_item(one(view, "SELECT * FROM facts"))["content"] == f"{sender}说舱位订好了"
    world.execute("UPDATE raw_sentences SET withdrawn_at = '2026-11-10T00:00:00+08:00' WHERE field = 'from'")
    with view_of(caller, "owner-console") as view:
        item = view.fact_item(one(view, "SELECT * FROM facts"))
    assert item["content"].startswith(NO_NAME) and [row["speaker"] for row in item["evidence"]] == ["[已撤回]"]


def test_the_speaker_of_another_line_does_not_give_the_name_away(world: World) -> None:
    """只认它自己那几条的证据：别处有个同名的人说过别的话，不算写着它（原话里是“他”，名字是 L3 补的）。"""
    deliver(world, day_packet("2026-11-01", "我：他说报关单据交了。"), day_packet("2026-11-02", "柏庭舟：周五开会。"))

    def extract(window) -> dict:
        found = [l3_fact(window, "他说报关单据交了", "柏庭舟说报关单据交了", subject="e1") for line in window.targets if line.text.startswith("他")]
        meeting = [l3_fact(window, "周五开会", "周五开会") for line in window.targets if line.text.startswith("周五")]
        return {"entities": [BAI] if found else [], "facts": found + meeting}

    write(world, extract).close()
    with view_of(world.as_caller("desk-bot")) as view:
        (bai,) = [row[0] for row in view.conn.execute("SELECT entity_id FROM entities")]
        assert view.entity_name(bai) == NO_NAME and view.find_by_name("柏庭舟") == []


def test_a_speaker_named_like_the_hidden_full_name_does_not_bring_it_back(world: World) -> None:
    """撤回了“老周就是周建华”，另一包里正好是周建华说的“老周说舱位订好了”：老周这个叫法还看得到，照旧写老周，不把两个名字连起来。"""
    deliver(world, day_packet("2026-11-01", "我：老周就是周建华。"), day_packet("2026-11-02", "周建华：老周说舱位订好了。"))
    write(world, zhou_facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2026-11-01_2330_desk-bot"])
    with view_of(world) as view:
        item = view.fact_item(one(view, "SELECT * FROM facts"))
        assert item["content"] == "老周说舱位订好了" and item["fact"]["subject"]["name"] == "老周"
        assert view.find_by_name("周建华") == []


def test_the_seen_alias_comes_before_the_speaker(world: World, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """全名的出处只在财务区；业务区里正好是他本人（说话人一栏写着全名）说起“老周”。看得到别名的写别名：写成全名，“老周”和说话人“周建华”就
    连起来了。"""
    for name, text in (("JAVMEM_SOURCES_FILE", SOURCES), ("JAVMEM_ACCESS_FILE", ACCESS)):
        path = tmp_path / f"{name}.yaml"
        path.write_text(text, encoding="utf-8")
        monkeypatch.setenv(name, str(path))
    world = World(world.data, Settings.from_env())
    deliver(world, day_packet("2026-11-01", "我：老周就是周建华。", source="books-bot", domain="[finance]"), folder="inbox/books-bot")
    deliver(world, day_packet("2026-11-02", "周建华：老周说舱位订好了。"))
    write(world, zhou_facts).close()
    with view_of(world) as view:
        item = view.fact_item(one(view, "SELECT * FROM facts WHERE attribute = '舱位'"))
    assert item["content"] == "老周说舱位订好了" and item["fact"]["subject"]["name"] == "老周"
    assert [row["speaker"] for row in item["evidence"]] == ["周建华"]


ACHU = {"key": "e2", "mention": "阿初", "name": "阿初", "type": "人"}


def speaker_world(world: World) -> World:
    """柏庭舟在群里说阿初的事、说自己和阿初的关系：柏庭舟只是涉及的人、关系的客体，名字只在说话人一栏。"""
    def extract(window) -> dict:
        (line,) = window.targets
        quote = line.text.rstrip("。")
        if "表弟" in quote:
            return {"entities": [BAI, ACHU], "facts": [], "relations": [relation(ACHU, "亲属", BAI, (line.ref, quote), kinship="表弟")]}
        fact = l3_fact(window, quote, "阿初下周跟柏庭舟去仓库", subject="e2", attribute="安排", value="去仓库",
                       entities=[{"key": "e2", "role": "subject"}, {"key": "e1", "role": "mention"}])
        return {"entities": [BAI, ACHU], "facts": [fact], "relations": []}

    deliver(world, day_packet("2026-11-01", "柏庭舟：阿初下周跟我去仓库。"), day_packet("2026-11-02", "柏庭舟：阿初是我表弟。"))
    write(world, extract).close()
    return world.as_caller("desk-bot")


def test_a_speaker_who_is_only_mentioned_or_on_the_other_end_is_shown(world: World) -> None:
    world = speaker_world(world)
    world.execute("UPDATE relations SET withdrawn_at = '2026-11-10T00:00:00+08:00'")  # 只在事实里被提到
    with view_of(world) as view:
        assert view.fact_item(one(view, "SELECT * FROM facts"))["content"] == "阿初下周跟柏庭舟去仓库"
    world.execute("UPDATE relations SET withdrawn_at = NULL")
    world.execute("DELETE FROM facts")  # 只是关系的客体
    with view_of(world) as view:
        assert view.relation_content(one(view, "SELECT * FROM relations")) == "阿初 亲属（表弟） 柏庭舟"
    world.execute("UPDATE relations SET org_entity_id = object_entity_id, object_entity_id = subject_entity_id")  # 只剩代表的那一家
    with view_of(world) as view:
        assert view.entity_name(one(view, "SELECT org_entity_id FROM relations")[0]) == "柏庭舟"


@pytest.mark.parametrize("sql", ["UPDATE packets SET partitions = '[\"finance\"]'", "UPDATE facts SET scope_partitions = '[\"finance\"]'"],
                         ids=["packet", "fact"])
def test_a_speaker_of_something_unseen_stays_hidden(world: World, sql: str) -> None:
    """说话人照的那一句要两样都看得到：它在的包，和照它记的那条事实。别处已经挡着一道，这里直接改账本看这一道自己挡不挡得住。"""
    deliver(world, day_packet("2026-11-01", "柏庭舟：我下周换空调。"))
    write(world, bai_facts).close()
    with view_of(world) as view:
        (bai,) = [row[0] for row in view.conn.execute("SELECT entity_id FROM entities")]
        assert view.entity_name(bai) == "柏庭舟"
    world.execute(sql)
    with view_of(world) as view:
        assert view.entity_name(bai) == NO_NAME


# ---------- 看不到的叫法从别处冒出来（A4 的复核） ----------


def test_the_hint_for_a_candidate_hides_names_in_the_kinship_too(world: World) -> None:
    """撤回了“老周就是周建华”，账上的亲属说法还写着“周建华的表弟”：候选的提示和关系的正文一样，换成老周。"""
    lin = {"key": "e2", "mention": "小林", "name": "小林", "type": "人"}

    def extract(window) -> dict:
        found, relations = [], []
        for line in window.targets:
            text = line.text.rstrip("。")
            if text == "老周就是周建华":
                found.append(l3_fact(window, text, "周建华也叫老周", subject="e1", attribute="称呼", value="老周"))
            if text == "小林是老周的表弟":
                relations.append(relation(lin, "亲属", ZHOU, (line.ref, text), kinship="周建华的表弟"))
        return {"entities": [ZHOU, lin], "facts": found, "relations": relations}

    deliver(world, day_packet("2026-11-01", "我：老周就是周建华。"), day_packet("2026-11-02", "我：小林是老周的表弟。"))
    write(world, extract).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2026-11-01_2330_desk-bot"])
    with view_of(world) as view:
        row = one(view, "SELECT * FROM relations")
        assert view.relation_content(row) == "小林 亲属（老周的表弟） 老周"
        assert tools._hint(view, row["subject_entity_id"]) == "亲属（老周的表弟） 老周"
        assert tools._hint(view, row["object_entity_id"]) == "小林 亲属（老周的表弟）"


class Completes(SpotModel):
    """和真的 L3 一样，把小名补成全名写进事实的字里。"""

    def extract(self, user: str) -> dict[str, object]:
        out = super().extract(user)
        names = {entity["key"]: entity for entity in out["entities"]}  # type: ignore[union-attr,index]
        for fact in out["facts"]:  # type: ignore[union-attr]
            fact["text"] = fact["text"].replace(names[fact["subject"]]["mention"], names[fact["subject"]]["name"])
        return out


def test_merging_two_people_brings_no_hidden_name_back(world: World, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """L3 把“老周”补成全名“周建华”写进字里，原话里没有全名，合并以前藏着。主人把周建华并到周建国名下，旧实体删了、“周建华”不是别名：藏的单子
    里没了它，字里的全名冒出来了（复核）。合并前后各看一遍，没有出处的叫法一个都不能露；那一组里别的写法（建国哥）照原样。"""
    world.drop("inbox/desk-bot", day_packet("2026-11-01", "我：老周说舱位订好了。"))
    world.drop("inbox/desk-bot", day_packet("2026-11-02", "我：周工（建国哥）说报关单据交了。"))
    world.intake()
    extract_into_store(world, Completes([("老周", [("周建华", "人", "老周")]), ("周工", [("周建国", "人", "周工")])],
                                        [("舱位", "舱位", "订好了"), ("报关", "报关", "交了")]))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\naliases:\n  - type: 人\n    names: [周建国, 周建华, 建国哥]\n", encoding="utf-8")

    def look() -> list[str]:
        world.settings = Settings.from_env()
        said = [memory_search({"query": word}, settings=world.as_caller("desk-bot").settings) for word in ("舱位", "报关", "周建华")]
        said += [entity_card({"entity": word}, settings=world.as_caller("desk-bot").settings) for word in ("老周", "周工", "周建华")]
        assert "周建华" not in json.dumps(said, ensure_ascii=False)
        return sorted(item["content"] for answer in said[:2] for item in answer["items"])

    assert look() == ["周工（建国哥）说报关单据交了", "老周说舱位订好了"]
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    look()  # 配上别名表、还没合并
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "周建国"), "--note", "测试"]) == 0
    assert look() == ["周建国说舱位订好了", "周建国（建国哥）说报关单据交了"]  # 周建国是主人配置里写的标准名，照写


def test_merging_a_company_into_an_asset_hides_its_name_too(world: World, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """并掉的是另一类的（公司并到资产）：编号跟着类型走，也认得出，公司的全名照旧藏着。"""
    group = "aliases:\n  - type: 资产\n    names: [Kvlt, Zorblat]\n    from_types: [公司或机构]\n"
    path = told_by_nicknames(world, tmp_path, monkeypatch, group, [
        ("2026-11-01", "我：那家公司的财报订好了。", ("那家公司", [("Zorblat", "公司或机构", "那家公司")])),
        ("2026-11-02", "我：那只票的报关单据交了。", ("那只票", [("Kvlt", "资产", "那只票")]))])
    assert hidden_names_in(world, "Zorblat") == []
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "Kvlt"), "--note", "测试"]) == 0
    assert world.rows("SELECT count(*) AS n FROM entities WHERE type = '公司或机构'")[0]["n"] == 0
    assert hidden_names_in(world, "Zorblat") == []


@pytest.mark.parametrize("undo", ["M0001", "M0002"])
def test_undoing_one_of_two_merges_brings_no_hidden_name_back(world: World, tmp_path, monkeypatch: pytest.MonkeyPatch, undo: str) -> None:
    """周建华并到周建国、周建国又并到周建中，再撤销其中一次：原话里都没有全名，撤哪一次都不露（复核：以前跳转没指回来，“周建华”又露出来）。"""
    path = told_by_nicknames(world, tmp_path, monkeypatch, "", [
        ("2026-11-01", "我：老周说舱位订好了。", ("老周", [("周建华", "人", "老周")])),
        ("2026-11-02", "我：周工说报关单据交了。", ("周工", [("周建国", "人", "周工")])),
        ("2026-11-03", "我：周总说尾款付了。", ("周总", [("周建中", "人", "周总")]))])
    merge_into(world, path, "周建国", "周建华", "周建国")
    merge_into(world, path, "周建中", "周建国", "周建中")
    assert main(["entities", "--library", "prod", "--undo", undo, "--note", "测试"]) == 0
    assert hidden_names_in(world, "周建华") == []


def told_by_nicknames(world: World, tmp_path, monkeypatch: pytest.MonkeyPatch, groups: str, days) -> Path:
    """几包话，原话里只有小名，全名是 L3 补的；写完账再配上别名表（groups 是那几组）。返回别名表的路径。"""
    for day, line, _ in days:
        world.drop("inbox/desk-bot", day_packet(day, line))
    world.intake()
    extract_into_store(world, Completes([spot for *_, spot in days], [("订好了", "舱位", "订好了"), ("交了", "报关", "交了"), ("付了", "尾款", "付了")]))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text(f"format: javmem-lexicon/2\ndefault_where: [business]\n{groups}", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    return path


def hidden_names_in(world: World, name: str) -> list[str]:
    """这个 Bot 看得到的每条事实里，还写着 name 的。"""
    with view_of(World(world.data, Settings.from_env()).as_caller("desk-bot")) as view:
        return [text for row in view.conn.execute("SELECT * FROM facts") if name in (text := str(view.fact_item(row)["content"]))]


def test_other_spellings_in_the_lexicon_are_left_as_they_are(world: World, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """别名表里写了几种写法是一个东西、没走过合并的：字里写着哪种就是哪种，不换成标准名。在正式库备份的拷贝上试过一律藏：一千多处变了，
    公司全称换成简称，一个 Bot 的名字换成另一个，照着用就错了。"""
    desk = {"key": "e1", "mention": "小台", "name": "小台", "type": "项目"}
    deliver(world, day_packet("2026-11-01", "我：小台每天八点发日报。"))
    write(world, lambda window: {"entities": [desk], "facts": [
        l3_fact(window, "小台每天八点发日报", "小台（Desk-B）每天八点发日报", subject="e1", attribute="日报", value="八点")]}).close()
    path = tmp_path / "lexicon.yaml"
    path.write_text("format: javmem-lexicon/2\naliases:\n  - type: 项目\n    names: [Desk-A, 小台, Desk-B]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    with view_of(World(world.data, Settings.from_env())) as view:
        assert view.fact_item(one(view, "SELECT * FROM facts"))["content"] == "小台（Desk-B）每天八点发日报"


def test_mask_names_works_in_the_l5_spelling_and_keeps_visible_names_whole() -> None:
    """复审 A、B、C：照比对写法找（空格、大小写、ß、İ 都认得出），换的是原文里对上的那一段；藏起来的名字整个落在
    看得到的名字里面的不换（“周建”在“周建华”里），看得到的名字落在藏起来的里面的照换（“Mai”在“Tran Mai”里）。"""
    assert mask_names("周建华和周建一起订舱位", {"周建": "老周"}, {"周建华"}) == "周建华和老周一起订舱位"
    assert mask_names("Tran Mai 说舱位订好了", {name_key("Tran Mai"): "Mai"}, {"mai"}) == "Mai 说舱位订好了"
    assert mask_names("周 建华说的", {"周建华": "老周"}, set()) == "老周说的"
    assert mask_names("Strauß sagte ja", {name_key("Strauß"): "S."}, set()) == "S. sagte ja"
    assert mask_names("İzmir'de buluştuk", {name_key("İzmir"): "某地"}, set()) == "某地'de buluştuk"
    assert mask_names("没有要换的", {"周建": "老周"}, set()) == "没有要换的"
    assert mask_names("周建周建", {"周建": "老周"}, {"老周"}) == "老周老周"
    assert mask_names("", {"周建": "老周"}, set()) == ""


def test_mask_names_keeps_words_and_straddled_visible_names_whole() -> None:
    """第二遍核查：英文的叫法要在词的边界上（“email”里的“mai”、“Linda”里的“li”、跨词凑出来的“maia”都不换）；
    藏起来的叫法和看得到的名字只叠住一部分的也不换（不然看得到的“周建”被拦腰换掉）。"""
    assert mask_names("email me", {"mai": "X"}, set()) == "email me"
    assert mask_names("deliver to Linda", {"li": "X"}, set()) == "deliver to Linda"
    assert mask_names("Tran Mai and", {"maia": "X"}, set()) == "Tran Mai and"
    assert mask_names("Mai said yes", {"mai": "M."}, set()) == "M. said yes"
    assert mask_names("Tran Mai 说的", {name_key("Tran Mai"): "Mai"}, {"mai"}) == "Mai 说的"
    assert mask_names("周建华说", {"建华": "X"}, {"周建"}) == "周建华说"


ZHOU_LATIN = {"key": "e1", "mention": "Mai", "name": "Tran Mai", "type": "人"}


def latin_facts(window):
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        if text == "Mai 就是 Tran Mai":
            found.append(l3_fact(window, text, "Tran Mai 也叫 Mai", subject="e1", attribute="称呼", value="Mai"))
        if text == "Mai 说舱位订好了":
            found.append(l3_fact(window, text, "Tran Mai 说舱位订好了", subject="e1", attribute="舱位", value="订好了"))
    return {"entities": [ZHOU_LATIN], "facts": found}


def test_a_withdrawn_latin_name_with_a_space_is_replaced_too(world: World) -> None:
    """复审 B：撤回以后只剩编号来历那一列的“tranmai”（去了空格、小写），原文里写的是“Tran Mai”，也要换掉。"""
    deliver(world, day_packet("2026-11-01", "我：Mai 就是 Tran Mai。"), day_packet("2026-11-02", "我：Mai 说舱位订好了。"))
    write(world, latin_facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2026-11-01_2330_desk-bot"])
    with view_of(world) as view:
        item = view.fact_item(one(view, "SELECT * FROM facts"))
    assert item["content"] == "Mai 说舱位订好了" and item["fact"]["subject"]["name"] == "Mai"
    # 问“Tran Mai”里含着看得到的“Mai”，认得出实体，可回的字里没有“Tran Mai”；只问“Tran”对不上（只在撤回了的那一包里）
    both = memory_search({"query": "Tran Mai"}, settings=world.settings)
    assert "tran" not in json.dumps(both, ensure_ascii=False).casefold()
    assert memory_search({"query": "Tran"}, settings=world.settings)["result"] == "none"


def test_names_match_by_the_l5_spelling(qworld: World) -> None:
    with view_of(qworld) as view:
        zhou = one(view, "SELECT entity_id FROM entities WHERE canonical_name = '周建华'")[0]
        for text in ("周建华", " 周建华 ", "周 建华", "周建华。"):
            assert [(m.entity_id, m.matched_alias) for m in view.find_by_name(text)] == [(zhou, None)], text
        assert view.find_by_name("周") == []  # 不是包含就算
        assert view.find_by_name("") == []


def test_merged_old_ids_follow_the_redirect_only_from_a_visible_name(qworld: World, tmp_path) -> None:
    """合并以前的旧编号照合并以后的答（第 5 节）；可旧编号是名字算出来的（审阅第 3 条），只认这个身份看得到的名字算出来
    的那种：不然猜一个看不到的旧名字、算出编号来，就能试出它并到了谁身上。"""
    world = build_world(tmp_path / "w")
    with view_of(world) as view:
        zhou = one(view, "SELECT entity_id FROM entities WHERE canonical_name = '周建华'")[0]
    seen_old = entity_id_of("人", name_key("老周"))  # “老周”是看得到的别名
    unseen_old = entity_id_of("人", name_key("周大炮"))  # 这个身份没见过的名字
    for old in (seen_old, unseen_old, "E0000000000000old"):
        world.execute("INSERT INTO entity_redirects (old_id, new_id, merge_id) VALUES (?, ?, 'M1')", old, zhou)
    with view_of(world) as view:
        assert view.find_by_id(seen_old) == zhou
        assert view.find_by_id(unseen_old) is None
        assert view.find_by_id("E0000000000000old") is None
        assert view.find_by_id("E00000000000none") is None
        assert view.find_by_id(zhou) == zhou


# ---------- 每条结果 ----------

FOUR = ("content", "status", "valid_time", "evidence")


def test_fact_item_has_the_four_things_and_the_fact_fields(qworld: World) -> None:
    with view_of(qworld) as view:
        item = as_json(view.fact_item(one(view, "SELECT * FROM facts WHERE attribute = '定金'")))
    assert all(name in item for name in FOUR)
    assert item["id"].startswith("F") and item["kind"] == "fact"
    assert item["content"] == "越南那批订单的定金到账" and item["status"] == "verified" and "pending_reason" not in item
    assert item["valid_time"] == {"from": "2026-10-08", "to": None, "precision": "day"}
    assert item["evidence"] == [
        {
            "packet_id": "2026-10-08_2330_desk-bot", "revision": 1, "quote": "越南订单的定金到账了。",
            "speaker": "我", "speaker_role": "owner", "said_at": "2026-10-08T15:20:00+08:00",
            "source": "desk-bot", "channel": "chat", "origin": "said", "position": {"section": 1, "line": 1, "sentence": 1},
        }
    ]
    assert item["evidence_total"] == 1 and item["scope"] == {"partitions": ["business"], "sensitive": []}
    assert item["secondhand"] is False
    assert item["fact"]["subject"]["name"] == "越南那批订单"
    assert (item["fact"]["attribute"], item["fact"]["value"], item["fact"]["frozen"]) == ("定金", "已到账", False)
    assert "superseded_by" not in item["fact"]


def test_pending_items_carry_the_reason(qworld: World) -> None:
    with view_of(qworld) as view:
        rows = view.conn.execute("SELECT * FROM facts WHERE attribute = '订舱期限' ORDER BY as_of_epoch").fetchall()
        frozen, new = (view.fact_item(row) for row in rows)
    assert (frozen["status"], frozen["fact"]["frozen"]) == ("verified", True) and "pending_reason" not in frozen
    assert (new["status"], new["pending_reason"]) == ("pending", "frozen_conflict")


def test_relation_item_fields_and_replacement(qworld: World) -> None:
    with view_of(qworld) as view:
        rows = {row["subject_entity_id"]: row for row in view.conn.execute("SELECT * FROM relations WHERE relation_type = '负责'")}
        names = {key: view.entity_name(key) for key in rows}
        items = {names[key]: as_json(view.relation_item(row)) for key, row in rows.items()}
    old, new = items["李明"], items["周建华"]
    assert old["content"] == "李明 负责 越南那批订单" and all(name in old for name in FOUR)
    assert old["valid_time"] == {"from": "2026-09-20", "to": "2026-11-09", "precision": "day"}
    assert old["relation"]["state"] == "ended" and old["relation"]["superseded_by"] == new["id"]
    assert new["relation"]["replaces"] == old["id"] and new["relation"]["state"] == "active"
    assert new["relation"]["pause_condition"] is None
    assert [e["quote"] for e in old["evidence"]] == ["越南那批订单还是小李跟。", "越南那批订单交给小李跟。"]  # 新的在前


def test_relation_state_is_now_not_when_it_was_written(qworld: World) -> None:
    """结束日子整段过去了的，现在答 ended，账本不改。"""
    later = qworld.at(datetime(2027, 1, 1, tzinfo=SHANGHAI))
    with view_of(qworld) as now_view, view_of(later) as later_view:
        row = one(now_view, "SELECT * FROM relations WHERE relation_type = '任职于' AND valid_from = '2026-10'")
        assert now_view.relation_state(row) == "active"
        patched = dict(row)
        patched["valid_to"] = "2026-12"
        assert later_view.relation_state(patched) == "ended"  # type: ignore[arg-type]
        assert now_view.relation_state(patched) == "active"  # type: ignore[arg-type]


def test_alias_items_have_unknown_time(qworld: World) -> None:
    with view_of(qworld) as view:
        row = one(view, "SELECT * FROM aliases WHERE alias = '老周'")
        item = view.alias_item(row)
    assert item["kind"] == "alias" and item["content"] == "老周" and item["status"] == "verified"
    assert item["valid_time"] == {"from": None, "to": None, "precision": "unknown"}
    assert item["evidence_total"] == 2 and item["scope"] == {"partitions": ["business"], "sensitive": []}


SAID = {"key": "e1", "mention": "老周", "name": "周建国", "type": "人"}


def said_often(window):
    found = []
    for line in window.targets:
        if "老周负责越南那批订单" in line.text:
            found.append(l3_fact(window, line.text.rstrip("。"), "周建国负责越南那批订单", subject="e1",
                                 attribute="负责的订单", value="越南那批订单"))
    return {"entities": [SAID], "facts": found}


def test_evidence_is_capped_at_five_newest_first_and_counted(world: World) -> None:
    days = [f"2026-11-{day:02d}" for day in range(1, 8)]
    deliver(world, *(day_packet(day, "我：老周负责越南那批订单。") for day in days))
    write(world, said_often).close()
    with view_of(world.as_caller("desk-bot")) as view:
        item = view.fact_item(one(view, "SELECT * FROM facts"))
    assert item["evidence_total"] == 7
    assert [e["said_at"][:10] for e in item["evidence"]] == days[::-1][:5]


def test_secondhand_is_about_the_visible_evidence(qworld: World) -> None:
    """转发的那一句（[转发 自 小李]）是转述：secondhand；主人自己说的不是。"""
    with view_of(qworld) as view:
        relayed = view.fact_item(one(view, "SELECT * FROM facts WHERE attribute = '出货日期'"))
        own = view.fact_item(one(view, "SELECT * FROM facts WHERE attribute = '定金'"))
    assert (relayed["secondhand"], relayed["evidence"][0]["origin"]) == (True, "relayed")
    assert own["secondhand"] is False
    assert json.loads(json.dumps(relayed["scope"])) == {"partitions": ["business"], "sensitive": []}
