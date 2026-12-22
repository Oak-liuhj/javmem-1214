"""主人定过的关系冲突（H3.23 A9 的复核）：定的是哪样东西就只管哪样东西；定过的以后一直算数——合并实体、包重发、整本重建都一样；
否过的外部说法不会自己又冒出来，答过的不再问第二遍。

以前只记“外部的哪一句话”：一封邮件一句话说了两样东西，主人只答一样，另一样跟着变；两样分开答，后答的把先答的翻过来。例子都是编的
（X1、X2 票据放在哪家，谁负责越南那批），抽取照每行字面写。
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World
from spotter import extract_into_store
from test_chat_answers import code_of_open, said
from test_merging import proposal_of
from test_merging_undo import merge_into
from test_owner_words import decided
from test_owner_words_dates import dated as by_date
from test_owner_words_relations import (
    AFTER,
    AGAIN,
    ASK_LINE,
    HELD,
    OWNER,
    PASTED,
    PoolSpot,
    open_pairs,
    open_review,
    rows,
    shape,
    state,
    told,
)
from test_owner_words_relations import run as run_one
from test_relations_judge import judged as judged_c
from test_relations_newold import ORDER
from test_relations_soft import apply, case_of, judged
from test_relations_write import resent
from test_relcheck import BANK, BROKER, NOTE, relation
from test_withdraw_review import rebuilt_world
from test_write import day_packet, deliver, write

from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import EXPIRE_DAYS, decide, freeze, remind
from javmem.domain.extraction.merge import DIRECTIVE_PREFIX, TimelineSegment, entity_id_of, name_key, relation_timeline
from javmem.interfaces.commands.cli import main

SONG = {"key": "e31", "mention": "松岚证券", "name": "松岚证券", "type": "公司或机构"}
NOTE2 = {"key": "e32", "mention": "X2 票据", "name": "X2 票据", "type": "订单或合同"}
BANKS = (BANK, BROKER, SONG)
MAIL = "desk-bot：[外部:邮件] 行里来信，"
AT = datetime(2026, 11, 6, 10, 0, tzinfo=SHANGHAI)


def person(name: str) -> dict[str, str]:
    return {"key": f"p-{name}", "mention": name, "name": name, "type": "人"}


WANG, LI, QIAN, ZHOU = person("王岳川"), person("李知远"), person("钱若水"), person("周予安")
PEOPLE = (WANG, LI, QIAN, ZHOU)


def places(window) -> dict[str, object]:  # noqa: ANN001
    """写着哪几样东西、哪一家，就都在那一家；写着“离开甲”“从甲”的，那一条已结束。“某人在甲”是任职于，“某人负责越南那批”照写。
    Bot 问待确认的那一句不抽。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        if "待确认" in text:
            continue
        for part in text.split("，"):
            for bank in BANKS:
                name = str(bank["name"])
                if name not in part:
                    continue
                gone = {"state": "已结束"} if f"从{name}" in part or f"离开{name}" in part or f"不在{name}" in part else {}
                found += [relation(note, "托管于", bank, (line.ref, text), **gone) for note in (NOTE, NOTE2) if str(note["name"]) in part]
                found += [relation(one, "任职于", bank, (line.ref, text), **gone) for one in PEOPLE if str(one["name"]) in part]
            found += [relation(one, "负责", ORDER, (line.ref, text)) for one in PEOPLE if f"{one['name']}负责越南那批" in part]
    return {"entities": [NOTE, NOTE2, *BANKS, *PEOPLE, ORDER], "facts": [], "relations": found}


def run(world: World, *packets: str) -> None:
    for packet in packets:
        world.drop("inbox/desk-bot", packet)
    world.intake()
    write(world, places).close()


def where(world: World, who: str, kind: str | None = None) -> dict[str, str]:
    """who 在哪几家（kind：只看哪种关系）：现行、等着、结束。"""
    found: dict[str, str] = {}
    for row in rows(world):
        if row["who"] == who and kind in (None, row["relation_type"]):
            live = "等着" if row["status"] == "pending" else "结束" if row["state"] == "ended" else "现行"
            found[row["where"]] = live if found.get(row["where"], "结束") == "结束" else found[row["where"]]
    return found


def holds(world: World, what: str) -> dict[str, str]:
    """谁负责 what：现行、等着、结束。"""
    return {row["who"]: "等着" if row["status"] == "pending" else "结束" if row["state"] == "ended" else "现行"
            for row in rows(world) if row["where"] == what}


def answer(world: World, who: str, choice: str, at: datetime | None = None) -> None:
    """答“who 说过的和外部说的对不上”那一条。"""
    name = {row["relation_id"]: row["who"] for row in rows(world)}
    (review,) = [int(row["review_id"]) for row in world.rows("SELECT review_id, claims FROM review_queue WHERE decided_at IS NULL")
                 if name[json.loads(row["claims"])["frozen"]] == who]
    decide((world.at(at) if at is not None else world.next_morning()).settings, "prod", review, choice)


def rebuilt(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *packets: str, fill=run) -> World:  # noqa: ANN001
    """整本重建：导出主人定的，新账本照这几包写完再导回。"""
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    fresh = rebuilt_world(tmp_path, monkeypatch)
    fill(fresh, *packets)
    report = import_decisions(fresh.settings, "prod", data)
    assert not report.skipped
    return fresh


TWO = (day_packet("2026-11-01", "我：X1 票据在海港银行。", "我：X2 票据在松岚证券。"),
       day_packet("2026-11-05", f"{MAIL}X1 票据和 X2 票据都放到东岸证券了。"))
X1_IS = {"new": {"海港银行": "结束", "东岸证券": "现行"}, "frozen": {"海港银行": "现行", "东岸证券": "结束"},
         "both": {"海港银行": "现行", "东岸证券": "现行"}}
X2_IS = {"new": {"松岚证券": "结束", "东岸证券": "现行"}, "frozen": {"松岚证券": "现行", "东岸证券": "结束"},
         "both": {"松岚证券": "现行", "东岸证券": "现行"}}


# ---------- 一句话说了两样东西 ----------


@pytest.mark.parametrize("choice", list(X1_IS))
def test_an_answer_is_only_about_the_thing_it_was_asked_about(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """邮件一句话说了 X1、X2 两样，主人只答了 X1：X2 照旧在原来那家、照旧在问；又来一封说 X2 的、整本重建，都一样。"""
    run(world, *TWO)
    answer(world, "X1 票据", choice)
    later = day_packet("2026-11-21", f"{MAIL}X2 票据在东岸证券。")
    for step in (lambda: None, lambda: run(world, later)):
        step()
        assert where(world, "X1 票据") == X1_IS[choice]
        assert where(world, "X2 票据") == {"松岚证券": "现行", "东岸证券": "等着"}
        assert open_pairs(world) == [("松岚证券", "东岸证券")]
    fresh = rebuilt(world, tmp_path, monkeypatch, *TWO, later)
    assert where(fresh, "X1 票据") == X1_IS[choice] and open_pairs(fresh) == [("松岚证券", "东岸证券")]


@pytest.mark.parametrize(("first", "second"), [(one, other) for one in X1_IS for other in X2_IS if one != other])
def test_a_second_answer_does_not_undo_the_first(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str, second: str
) -> None:
    """两样分开答，答得不一样：各算各的，以后又有人提到也不变。"""
    run(world, *TWO)
    answer(world, "X1 票据", first, AT)
    answer(world, "X2 票据", second, AT + timedelta(minutes=5))
    later = day_packet("2026-11-21", f"{MAIL}X1 票据在东岸证券。", f"{MAIL}X2 票据在东岸证券。")
    run(world, later)
    fresh = rebuilt(world, tmp_path, monkeypatch, *TWO, later)
    for one in (world, fresh):
        assert (where(one, "X1 票据"), where(one, "X2 票据")) == (X1_IS[first], X2_IS[second]) and open_pairs(one) == []


def test_two_answers_find_their_own_questions_in_a_rebuilt_ledger(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """一句话里两样、答得不一样，主人那一包后来重发挪了行（两条的编号都换了），再整本重建：各归各的。"""
    run(world, *TWO)
    answer(world, "X1 票据", "new", AT)
    answer(world, "X2 票据", "frozen", AT + timedelta(minutes=5))
    moved = resent("2026-11-01", "我：早上好。", "我：X1 票据在海港银行。", "我：X2 票据在松岚证券。")
    run(world, moved)
    fresh = rebuilt(world, tmp_path, monkeypatch, moved, TWO[1])
    for one in (world, fresh):
        assert (where(one, "X1 票据"), where(one, "X2 票据")) == (X1_IS["new"], X2_IS["frozen"]) and open_pairs(one) == []
    mine = {row["relation_id"] for row in rows(fresh) if row["owner_said"]}
    assert {json.loads(row["claims"])["frozen"] for row in fresh.rows("SELECT claims FROM review_queue")} == mine


@pytest.mark.parametrize("choice", ["new", "frozen"])
def test_the_one_nobody_answered_closing_by_itself_leaves_the_answer_alone(world: World, choice: str) -> None:
    """X2 答过了，X1 没管、30 天以后自动按两边都留关掉：X2 照答的。"""
    run(world, *TWO)
    (asked,) = world.rows("SELECT max(created_at) AS at FROM review_queue")
    at = datetime.fromisoformat(str(asked["at"]))
    answer(world, "X2 票据", choice, at + timedelta(minutes=5))
    assert len(remind(world.at(at + timedelta(days=EXPIRE_DAYS + 1)).settings, "prod", force=True).expired) == 1
    run(world, day_packet("2026-12-21", f"{MAIL}X2 票据在东岸证券。"))
    assert where(world, "X2 票据") == X2_IS[choice] and where(world, "X1 票据") == X1_IS["both"]


@pytest.mark.parametrize(("was", "moved_to"), [("海港银行", "东岸证券"), ("东岸证券", "海港银行")])
@pytest.mark.parametrize("choice", list(X1_IS))
def test_one_answer_settles_a_move_in_either_direction(world: World, choice: str, was: str, moved_to: str) -> None:
    """邮件说“从甲转到乙”，主人答一次就都定了，哪个方向都一样；以前答“照邮件改”，有一半的方向又问一遍“A 还是 B”。"""
    run(world, day_packet("2026-11-01", f"我：X1 票据在{was}。"), day_packet("2026-11-05", f"{MAIL}X1 票据从{was}放到{moved_to}了。"))
    answer(world, "X1 票据", choice)
    assert where(world, "X1 票据") == dict(zip((was, moved_to), X1_IS[choice].values()))
    assert not world.rows("SELECT 1 FROM review_queue WHERE decided_at IS NULL")


def test_two_kinds_of_relation_in_one_sentence_are_two_questions(world: World) -> None:
    """一句话里“李知远离开海港银行，X1 票据放到东岸证券”：只答了 X1，主人说过的“李知远在海港银行”没跟着结束。"""
    run(world, day_packet("2026-11-01", "我：X1 票据在海港银行。", "我：李知远在海港银行。"),
        day_packet("2026-11-05", f"{MAIL}李知远已经离开海港银行，X1 票据放到东岸证券。"))
    answer(world, "X1 票据", "new")
    run(world, day_packet("2026-11-20", "desk-bot：李知远在海港银行。"))
    assert where(world, "X1 票据") == X1_IS["new"]
    assert [row["owner_said"] for row in rows(world) if row["who"] == "李知远" and row["state"] == "active"] == [1]


def test_whose_side_the_person_is_on_keeps_two_answers_apart(world: World) -> None:
    """同一样东西，主人这边、对方那边各有一个人负责（D118）：邮件一句话把两边的都换了，分开问、分开答，各算各的。"""
    run(world, day_packet("2026-11-01", "我：钱若水在海港银行。", "我：周予安在海港银行。"),
        day_packet("2026-11-02", "我：王岳川负责越南那批。", "我：钱若水负责越南那批。"))
    before = {"王岳川": "现行", "钱若水": "现行"}
    assert holds(world, str(ORDER["name"])) == before
    run(world, day_packet("2026-11-05", f"{MAIL}李知远负责越南那批，周予安负责越南那批。"))
    assert holds(world, str(ORDER["name"])) == {**before, "李知远": "等着", "周予安": "等着"} and len(open_pairs(world)) == 2
    answer(world, "王岳川", "new", AT)
    assert holds(world, str(ORDER["name"])) == {"王岳川": "结束", "李知远": "现行", "钱若水": "现行", "周予安": "等着"}
    answer(world, "钱若水", "frozen", AT + timedelta(minutes=5))
    run(world, day_packet("2026-11-21", f"{MAIL}李知远负责越南那批。", f"{MAIL}周予安负责越南那批。"))
    assert holds(world, str(ORDER["name"])) == {"王岳川": "结束", "李知远": "现行", "钱若水": "现行", "周予安": "结束"}
    assert open_pairs(world) == []


# ---------- 换了编号、整本重建，定过的都还算数 ----------

OWNER_MOVED = resent("2026-11-01", "我：早上好。", "我：X1 票据在海港银行。")
PASTED_MOVED = resent("2026-11-05", "我：早上好。", "desk-bot：[外部:邮件] 行里来信，X1 票据转到东岸证券了。")


@pytest.mark.parametrize("which", [(OWNER_MOVED, PASTED), (OWNER, PASTED_MOVED), (OWNER_MOVED, PASTED_MOVED)], ids=["owner", "mail", "both"])
@pytest.mark.parametrize("choice", list(AFTER))
def test_resent_packets_then_a_rebuild_keep_the_answer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str, which: tuple[str, str]
) -> None:
    run_one(world, OWNER, PASTED)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    run_one(world, *(packet for packet in which if packet not in (OWNER, PASTED)))
    fresh = rebuilt(world, tmp_path, monkeypatch, *which, fill=run_one)
    for one in (world, fresh):
        assert state(one) == AFTER[choice] and open_pairs(one) == [] and len(decided(one)) == 1


@pytest.mark.parametrize(("last", "before"), [("frozen", "keep_new"), ("new", "keep_frozen")])
def test_the_answer_given_last_wins_whatever_row_it_is_in(world: World, last: str, before: str) -> None:
    """同一句话定过两回的，照定的时间算最后那一回，不照在表里排第几（整本重建导回来，先后可能不一样）。"""
    run_one(world, OWNER, PASTED)
    decide(world.at(AT).settings, "prod", open_review(world), last)
    world.execute("INSERT INTO review_queue (kind, claims, quotes, created_at, decision, decided_at, decided_by)"
                  " SELECT kind, claims, quotes, created_at, ?, ?, decided_by FROM review_queue", before, "2026-11-06T09:00:00+08:00")
    run_one(world, AGAIN)  # 又来一封一样的：整组重算
    assert state(world) == AFTER[last] and open_pairs(world) == []


@pytest.mark.usefixtures("chat_answers")
def test_taking_back_an_answer_given_in_chat_after_the_packet_was_resent(world: World) -> None:
    """对话里答的，主人那一包后来重发、那句话挪了一行；撤回回答：照样重新打开，接着问。"""
    run_one(world, OWNER, PASTED)
    run_one(world, day_packet("2026-11-06", ASK_LINE.format(code=code_of_open(world)), "我：不用改，留原来的。"))
    run_one(world, OWNER_MOVED)
    assert state(world) == AFTER["frozen"]
    assert main(["withdraw", "--library", "prod", "--sentence", said(world, "不用改，留原来的。")]) == 0
    assert state(world) == HELD and open_pairs(world) == [("海港银行", "东岸证券")] and decided(world) == []


POOL = [("柏廷舟", [("柏廷舟", "人", "柏廷舟")]), ("柏庭舟", [("柏庭舟", "人", "柏庭舟")]), ("柏停舟", [("柏停舟", "人", "柏停舟")]),
        ("小李", [("小李", "人", "小李")])]
POOL_LINES = (("2026-09-01", "我：柏廷舟负责资金池。"), ("2026-09-03", "desk-bot：[外部:邮件] 来信，柏廷舟不再负责资金池。"),
              ("2026-09-06", "我：柏庭舟周五请假。"))


def pool(world: World, lines: tuple[tuple[str, str], ...] = POOL_LINES) -> None:
    for day, line in lines:
        world.drop("inbox/desk-bot", day_packet(day, line))
    world.intake()
    extract_into_store(world, PoolSpot(POOL))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0


def merge_names(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """把写错的“柏廷舟”并到“柏庭舟”上。"""
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\naliases:\n  - type: 人\n    names: [柏庭舟, 柏廷舟]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "柏庭舟"), "--note", "测试"]) == 0
    assert "柏廷舟" not in {row["who"] for row in rows(world)}


@pytest.mark.parametrize("choice", ["frozen", "new", "both"])
def test_merging_two_spellings_then_a_rebuild_keeps_the_answer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """定了以后把写错的名字并到标准的上，再整本重建：照定的，不再问。"""
    pool(world)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    before = state(world)
    merge_names(world, tmp_path, monkeypatch)
    assert state(world) == before and open_pairs(world) == []
    fresh = rebuilt(world, tmp_path, monkeypatch, fill=pool)
    assert {row["who"] for row in rows(fresh)} == {"柏庭舟"} and state(fresh) == before and open_pairs(fresh) == []


@pytest.mark.parametrize("choice", ["frozen", "both"])
def test_merging_two_spellings_keeps_an_answer_about_a_frozen_one(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """主人冻结着的是小李负责，Bot 说柏廷舟（写错的）在负责，定过：两个写法合并以后照定的，不再问（以前只有冻结的那一边跟着换编号，另一边
    没换，又问一遍）。"""
    pool(world, (("2026-09-01", "我：小李负责资金池。"), POOL_LINES[2]))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    pool(world, (("2026-09-03", "desk-bot：柏廷舟负责资金池。"),))
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    before = holds(world, "资金池")
    merge_names(world, tmp_path, monkeypatch)
    assert holds(world, "资金池") == {name.replace("柏廷舟", "柏庭舟"): live for name, live in before.items()}
    assert open_pairs(world) == [] and len(decided(world)) == 1


def no_groups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """一份空的别名表（合并记录写在它旁边），返回路径。"""
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    return path


def settled_about(world: World) -> set[tuple[str, str, str]]:
    """定过的那一条，记着定的是哪几样东西。"""
    name = {row["entity_id"]: row["canonical_name"] for row in world.rows("SELECT entity_id, canonical_name FROM entities")}
    (row,) = world.rows("SELECT claims FROM review_queue WHERE decided_at IS NOT NULL")
    return {(name[one[0]], one[1], name[one[2]]) for one in json.loads(row["claims"])["about"]}


def about_the_pool(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *more: tuple[str, str]) -> Path:
    """主人说柏廷舟负责资金池，邮件说他不再负责；柏庭舟、柏停舟是另外两个人（more 另加几包）。别名表是空的，返回它的路径。"""
    pool(world, (*POOL_LINES, ("2026-09-07", "我：柏停舟周六请假。"), *more))
    return no_groups(tmp_path, monkeypatch)


def still_counts(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, who: str, choice: str, *more: tuple[str, str]) -> None:
    """定过的还算数：资金池照定的归 who（frozen 还在管，new 照邮件说的结束了），没有再问；整本重建也一样。"""
    fresh = rebuilt(world, tmp_path, monkeypatch, fill=lambda one: pool(one, (*POOL_LINES, ("2026-09-07", "我：柏停舟周六请假。"), *more)))
    assert main(["entities", "--library", "prod", "--sync"]) == 0
    for one in (world, fresh):
        assert {(row["who"], row["state"]) for row in rows(one) if row["status"] == "verified"} == {(who, "active" if choice == "frozen" else "ended")}
        assert {row["who"] for row in rows(one)} == {who} and open_pairs(one) == []


@pytest.mark.parametrize(("when", "undo", "choice"), [(0, "M0001", "frozen"), (0, "M0002", "new"), (1, "M0001", "new"), (1, "M0002", "frozen"),
                                                      (2, "M0001", "frozen"), (2, "M0002", "new")])
def test_an_answer_still_counts_after_undoing_one_of_two_merges(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: int, undo: str, choice: str
) -> None:
    """柏廷舟并到柏庭舟，柏庭舟又并到柏停舟，再撤销其中一次。主人定得早（合并以前）、中间、晚（合完两次）都还算数，不再问：以前撤第二次，跳转没
    指回来，早定的认不出；合并以后才定的，记的是合并以后的编号，撤了也认不出。"""
    path = about_the_pool(world, tmp_path, monkeypatch)
    for step in range(3):
        if step == when:
            decide(world.next_morning().settings, "prod", open_review(world), choice)
        if step < 2:
            merge_into(world, path, *(("柏庭舟", "柏廷舟", "柏庭舟"), ("柏停舟", "柏庭舟", "柏停舟"))[step])
    assert main(["entities", "--library", "prod", "--undo", undo, "--note", "测试"]) == 0
    still_counts(world, tmp_path, monkeypatch, "柏廷舟" if undo == "M0001" else "柏庭舟", choice)


def test_after_an_undo_the_answer_is_about_the_person_the_mail_named(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """柏庭舟也负责资金池（主人说的）；两个人并成一个以后才定，再撤销：定的只管邮件说的柏廷舟，不把柏庭舟也算进去。"""
    path = about_the_pool(world, tmp_path, monkeypatch, ("2026-09-02", "我：柏庭舟负责资金池。"))
    merge_into(world, path, "柏庭舟", "柏廷舟", "柏庭舟")
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    assert main(["entities", "--library", "prod", "--undo", "M0001", "--note", "测试"]) == 0
    assert settled_about(world) == {("柏廷舟", "负责", "资金池")}


@pytest.mark.parametrize("choice", ["frozen", "new", "both"])
def test_an_answer_between_two_people_still_counts_after_an_undo(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """主人说柏廷舟负责，邮件说是小李：柏廷舟并到柏庭舟以后才定，再撤销，两边都跟着走，照定的算、不再问。"""
    pool(world, (POOL_LINES[0], ("2026-09-03", "desk-bot：[外部:邮件] 来信，小李负责资金池。"), POOL_LINES[2]))
    merge_into(world, no_groups(tmp_path, monkeypatch), "柏庭舟", "柏廷舟", "柏庭舟")
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    before = holds(world, "资金池")
    assert set(before) == {"柏庭舟", "小李"} and open_pairs(world) == []
    assert main(["entities", "--library", "prod", "--undo", "M0001", "--note", "测试"]) == 0
    assert holds(world, "资金池") == {name.replace("柏庭舟", "柏廷舟"): live for name, live in before.items()} and open_pairs(world) == []
    assert settled_about(world) == {("柏廷舟", "负责", "资金池"), ("小李", "负责", "资金池")}


def test_an_answer_still_counts_when_the_next_merge_goes_back_to_an_old_name(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """柏停舟先并到柏庭舟；柏庭舟再和柏廷舟并成一个，标准名又用回柏停舟：主人早定过的照旧算数（以前照着前一次的跳转绕了回去，又问一遍）。"""
    path = about_the_pool(world, tmp_path, monkeypatch)
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    merge_into(world, path, "柏庭舟", "柏停舟", "柏庭舟")
    merge_into(world, path, "柏停舟", "柏庭舟", "柏廷舟")
    still_counts(world, tmp_path, monkeypatch, "柏停舟", "frozen")


def test_an_answer_still_counts_after_taking_a_nickname_off(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """“阿舟”照叫法挂在柏庭舟名下，主人定过他还管不管资金池；后来拆开，阿舟是另一个人：那几句说的就是阿舟，定过的跟着他走，不再问。"""
    for day, line in (("2026-09-01", "我：柏庭舟大家叫阿舟。"), ("2026-09-02", "我：阿舟负责资金池。"), ("2026-09-03", "desk-bot：[外部:邮件] 来信，阿舟不再负责资金池。")):
        world.drop("inbox/desk-bot", day_packet(day, line))
    world.intake()
    extract_into_store(world, PoolSpot([("大家叫", [("柏庭舟", "人", "阿舟")]), ("阿舟", [("阿舟", "人", "阿舟")])]))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    assert {row["who"] for row in rows(world)} == {"柏庭舟"}
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    path = tmp_path / "lexicon.yaml"
    path.write_text("format: javmem-lexicon/2\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    assert main(["entities", "--library", "prod", "--detach", entity_id_of("人", name_key("柏庭舟")), "--alias", "阿舟", "--note", "测试"]) == 0
    assert {row["who"] for row in rows(world)} == {"阿舟"} and open_pairs(world) == [] and len(decided(world)) == 1


def test_an_answer_about_an_end_judged_from_another_line_comes_back(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """一封邮件说在海港、又说可能要放到东岸，模型判海港那一条结束了；主人后来说“9 月 1 日起在海港”，答了“留原来的”。整本重建时软变化那一回
    还没导进来，两处先并成了一条：主人答过的照样导进来，不丢。"""
    packets = (day_packet("2026-10-05", f"{MAIL}X1 票据在海港银行。", f"{MAIL}X1 票据可能要放到东岸证券。"),
               day_packet("2026-11-13", "我：X1 票据 9 月 1 日起在海港银行。"))

    def fill(one: World, *all_packets: str) -> None:
        for packet in all_packets:
            deliver(one, packet)
            write(one, by_date).close()

    fill(world, packets[0])
    judged(world, case_of(world, "可能要放到"), "C")
    apply(world)
    fill(world, packets[1])
    assert open_pairs(world) == [("海港银行", "海港银行（已结束）")]
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    before = sorted((row["where"], row["state"], row["status"], row["valid_from"]) for row in rows(world))
    fresh = rebuilt(world, tmp_path, monkeypatch, *packets, fill=fill)
    assert sorted((row["where"], row["state"], row["status"], row["valid_from"]) for row in rows(fresh)) == before
    assert open_pairs(fresh) == [] and len(decided(fresh)) == len(decided(world))


# ---------- 定过以后，外部那几句算什么 ----------


def test_what_the_owner_turned_down_does_not_come_back_by_itself(world: World) -> None:
    """主人答过“留原来的”（邮件说的不对），后来主人说不在海港银行了、没说去哪：邮件说的那家不会自己变成现行的。"""
    run_one(world, OWNER, PASTED)
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    run_one(world, day_packet("2026-11-20", "我：X1 票据不在海港银行了。"))
    assert {name: (live, by) for name, (_, _, live, by) in state(world).items()} == {
        "海港银行": ("ended", None), "东岸证券": ("ended", "海港银行")}
    assert open_pairs(world) == []
    run_one(world, day_packet("2026-11-22", "desk-bot：[外部:邮件] 行里来信，X1 票据在东岸证券。"))  # 主人的话不在了，新来的照常算
    assert [row["where"] for row in rows(world) if row["state"] == "active" and row["status"] != "pending"] == ["东岸证券"]


def test_what_the_owner_turned_down_leaves_no_stint_behind(world: World) -> None:
    """主人否过以后自己说搬到松岚了：历史里是海港银行到松岚证券，没有“在东岸证券待过、到搬走那天为止”。"""
    run(world, OWNER, PASTED)
    answer(world, "X1 票据", "frozen")
    run(world, day_packet("2026-11-20", "我：X1 票据在松岚证券。"))
    found = {row["where"]: (row["state"], row["valid_to"]) for row in rows(world)}
    assert found == {"海港银行": ("ended", "2026-11-20"), "东岸证券": ("ended", None), "松岚证券": ("active", None)}


def test_taking_the_mails_word_counts_as_the_owners_own(world: World) -> None:
    """主人答了“照邮件改”：从此就当是他说的，下一封邮件又说回原来那家，先问，不直接换。"""
    run_one(world, OWNER, PASTED)
    decide(world.next_morning().settings, "prod", open_review(world), "new")
    run_one(world, day_packet("2026-11-20", "desk-bot：[外部:邮件] 行里来信，X1 票据在海港银行。"))
    assert state(world)["东岸证券"] == ("算数", None, "active", None) and open_pairs(world) == [("东岸证券", "海港银行")]


@pytest.mark.parametrize("line", ["我：X1 票据在海港银行。", "desk-bot：X1 票据在海港银行。", "desk-bot：X1 票据在东岸证券。"])
def test_keeping_both_survives_someone_mentioning_one_of_them(world: World, line: str) -> None:
    """主人定了两边都留，后来谁又提了一句其中一家：另一家还在。主人说搬到第三家了，两家才都结束。"""
    run(world, OWNER, PASTED)
    answer(world, "X1 票据", "both")
    run(world, day_packet("2026-11-20", line))
    assert where(world, "X1 票据") == X1_IS["both"] and open_pairs(world) == []
    run(world, day_packet("2026-11-25", "我：X1 票据在松岚证券。"))
    assert where(world, "X1 票据") == {"海港银行": "结束", "东岸证券": "结束", "松岚证券": "现行"}


def test_keeping_both_by_default_gives_way_once_the_old_place_is_mentioned(world: World) -> None:
    """30 天没人管、自动两边都留的（不是主人定的）：Bot 又说还在原来那家，两家照旧都留；他自己说了，外部说的那一家就算被它换掉了。"""
    run(world, OWNER, PASTED)
    (asked,) = world.rows("SELECT created_at AS at FROM review_queue")
    assert remind(world.at(datetime.fromisoformat(str(asked["at"])) + timedelta(days=EXPIRE_DAYS + 1)).settings, "prod", force=True).expired
    assert where(world, "X1 票据") == X1_IS["both"]
    run(world, day_packet("2026-12-20", "desk-bot：X1 票据在海港银行。"))
    assert where(world, "X1 票据") == X1_IS["both"] and open_pairs(world) == []
    run(world, day_packet("2026-12-21", "我：X1 票据在海港银行。"))
    assert where(world, "X1 票据") == X1_IS["frozen"] and open_pairs(world) == []


@pytest.mark.parametrize("answered", [False, True])
def test_mails_going_back_and_forth_are_not_asked_about_again_and_again(world: World, answered: bool) -> None:
    """外部来来回回说两家：没答的只问最后说的那一家；答过“留原来的”的，同一家再说不再问。"""
    run(world, OWNER)
    asked = 0
    for number, bank in enumerate(["东岸证券", "松岚证券"] * 3):
        run(world, day_packet(f"2026-11-{number + 2:02d}", f"{MAIL}X1 票据在{bank}。"))
        assert len(open_pairs(world)) <= 1
        if answered and open_pairs(world):
            asked += 1
            answer(world, "X1 票据", "frozen")
    assert where(world, "X1 票据")["海港银行"] == "现行"
    assert asked == 2 if answered else open_pairs(world) == [("海港银行", "松岚证券")]


def test_a_later_move_is_asked_about_even_after_a_no(world: World) -> None:
    """否过的是 11 月的事；邮件后来说 12 月 1 日起在那一家，是新的事，照问；没写日子、又说了一遍的不问。"""
    def dated(window) -> dict[str, object]:  # noqa: ANN001
        found = places(window)
        for one in found["relations"]:  # type: ignore[attr-defined]
            if "12 月 1 日起" in one["evidence"][0]["quote"]:
                one.update(valid_from="2026-12-01", time_precision="day")
        return found

    run(world, OWNER, PASTED)
    answer(world, "X1 票据", "frozen", AT)
    run(world, AGAIN)
    assert open_pairs(world) == []
    deliver(world, day_packet("2026-12-02", f"{MAIL}X1 票据 12 月 1 日起在东岸证券。"))
    write(world, dated).close()
    assert open_pairs(world) == [("海港银行", "东岸证券")] and where(world, "X1 票据")["海港银行"] == "现行"


def test_a_no_settles_everything_outside_had_said_by_then(world: World) -> None:
    """两封邮件，一封说从海港银行转走了、一封说在东岸证券，问了两条：主人答一条“留原来的”，另一条也不用问了。"""
    run(world, OWNER, day_packet("2026-11-04", f"{MAIL}X1 票据从海港银行转走了。"), day_packet("2026-11-05", f"{MAIL}X1 票据在东岸证券。"))
    assert sorted(open_pairs(world)) == [("海港银行", "东岸证券"), ("海港银行", "海港银行（已结束）")]
    review = next(int(row["review_id"]) for row in world.rows("SELECT review_id, claims FROM review_queue")
                  if json.loads(row["claims"])["new"] in {one["relation_id"] for one in rows(world) if one["where"] == "东岸证券"})
    decide(world.next_morning().settings, "prod", review, "frozen")
    assert open_pairs(world) == [] and where(world, "X1 票据") == X1_IS["frozen"]


def test_a_relation_the_owner_already_kept_is_not_asked_again(world: World) -> None:
    """外部说的、判断 C 又拿不准的一处，问主人“有没有这回事”，主人说有：就照它改，不再问第二遍“要不要照外部改”。"""
    run(world, OWNER)
    deliver(world, PASTED)
    write(world, places, order=judged_c("llm_unsure")).close()
    (review,) = world.rows("SELECT review_id, kind FROM review_queue WHERE decided_at IS NULL")
    assert review["kind"] == "manual_review"
    decide(world.next_morning().settings, "prod", int(review["review_id"]), "new")
    assert where(world, "X1 票据") == X1_IS["new"] and open_pairs(world) == []


# ---------- 走一遍（纯函数）：几种凑在一起的 ----------

DECIDED = "2031-02-20T10:00:00+08:00"


def walked(*claims: tuple[str, object], no: tuple[int, ...] = (), both: tuple[int, ...] = (), maybe: tuple[int, ...] = (),
           frozen: tuple[int, ...] = ()) -> list[TimelineSegment]:
    """照说的先后走一遍；第几处（从 0 数）主人答过“留原来的”（no）、“两边都留”（both）、是说得不干脆的（maybe）、冻结着（frozen）。"""
    members: dict[str, list] = {}
    for bank, claim in claims:
        members.setdefault(bank, []).append(claim)
    names = [claim.claim_id for _, claim in claims]  # type: ignore[attr-defined]
    return relation_timeline(members, one_at_a_time=True, rejected={names[number]: DECIDED for number in no},
                             both={names[number] for number in both}, candidates={names[number] for number in maybe},
                             frozen_claims={names[number] for number in frozen}, guarded_claims={names[number] for number in frozen})


def test_two_places_in_one_mail_sentence_become_a_or_b_once_the_owner_says_it_ended() -> None:
    """外部的同一句里说了两家，都等着主人；主人说原来那家结束了：和 R12 一样两个都问“A 或 B”，不会两家都算现行。"""
    both = (told(1, "东岸", "active", "outer", line="S1"), told(1, "松岚", "active", "outer", line="S1"))
    segments = walked(told(0, "海港", "active", "owner"), *both, told(2, "海港", "ended", "owner"))
    assert shape(segments) == [("海港", 2, True, None, None, None), ("东岸", 1, False, None, "other", "松岚"), ("松岚", 1, False, None, "other", "东岸")]
    assert shape(walked(told(0, "海港", "active", "owner"), both[0], told(2, "海港", "ended", "owner"))) == [
        ("海港", 2, True, None, None, None), ("东岸", 1, False, None, None, None)]


def test_a_pause_judged_for_the_waiting_place_does_not_bring_it_in() -> None:
    """软变化判出来、加给外部说的那一家的“先停”：只改那一处的样子，还等着主人定，不顶掉主人说的。"""
    bank, outer = told(1, "东岸", "active", "outer")
    pause = replace(told(2, "东岸", "paused", "bot")[1], claim_id=f"{DIRECTIVE_PREFIX}c02", sentences=())  # type: ignore[type-var]
    segments = walked(told(0, "海港", "active", "owner"), (bank, outer), (bank, pause))
    assert shape(segments) == [("海港", 1, False, None, None, None), ("东岸", 2, False, None, "frozen_conflict", "海港")]


def test_mails_that_agree_with_the_owner_join_his_words_even_after_a_no() -> None:
    """答过“留原来的”：否的是“从海港转走了”，后来邮件说还在海港，接在主人那一段上；否过的那一句正好跟主人（后来才收到的一包里）说的一样，也
    接在他那一段上。"""
    stay = told(0, "海港", "active", "owner")
    assert shape(walked(stay, told(1, "海港", "ended", "outer"), told(2, "海港", "active", "outer"), no=(1,))) == [
        ("海港", 2, False, None, None, None), ("海港", 1, True, None, None, None)]
    assert shape(walked(stay, told(1, "东岸", "active", "owner"), told(2, "东岸", "active", "outer"), no=(2,))) == [
        ("海港", 1, True, "东岸", None, None), ("东岸", 2, False, None, None, None)]


def test_what_was_turned_down_does_not_swallow_the_bots_own_words() -> None:
    """否过“11 月……转走了”那一处（主人的话后来撤回了），Bot 自己说了一样的日子：是另一段，照算，不归到没作数的那一段里。"""
    segments = walked(told(0, "海港", "ended", "outer", end="2031-01-20"), told(1, "海港", "ended", "bot", end="2031-01-20"), no=(0,))
    assert [(one.rejected is not None, len(one.members)) for one in segments] == [(True, 1), (False, 1)]


def test_a_no_about_a_frozen_one_is_left_to_the_frozen_rules() -> None:
    """主人说的那一条冻结着：外部那一处照“和冻结的冲突”那一对定的办，这里不另算。"""
    segments = walked(told(0, "海港", "active", "owner"), told(1, "东岸", "active", "outer"), no=(1,), frozen=(0,))
    assert shape(segments) == [("海港", 1, False, None, None, None), ("东岸", 1, False, None, "frozen_conflict", "海港")]


def test_tentative_words_are_judged_as_if_the_waiting_mail_were_not_there() -> None:
    """邮件说的还等着主人定。后来 Bot 说得不干脆的一句：只补历史的（写的日子早于主人说的开始）不用挡；主人说得不干脆、日子又早于邮件写的，
    会换掉现在的，先挡着。"""
    stay = told(5, "海港", "active", "owner", start="2031-02-01")
    for bank in ("东岸", "松岚"):
        segments = walked(stay, told(6, "东岸", "active", "outer"), told(7, bank, "active", "bot", start="2031-01-05"), maybe=(2,))
        assert shape(segments)[-1] == (bank, 1, True, "海港", None, None) and not segments[-1].held
    segments = walked(told(5, "东岸", "active", "outer", start="2031-02-03"), told(6, "海港", "active", "owner", start="2031-02-01"), maybe=(1,))
    assert shape(segments) == [("东岸", 1, False, None, None, None), ("海港", 1, True, None, "soft_change", None)]


def test_a_pause_of_the_owners_is_still_on_after_a_mail_mentions_it() -> None:
    """主人说先停，邮件又当它还在（先问主人，D322）；Bot 再说得不干脆地提一句“在”：现在还是停着的，这一句会让它又生效，先挡着。"""
    segments = walked(told(0, "海港", "paused", "owner"), told(1, "海港", "active", "outer"), told(2, "海港", "active", "bot"), maybe=(2,))
    assert shape(segments) == [("海港", 1, False, None, None, None), ("海港", 1, True, None, "frozen_conflict", "海港"),
                               ("海港", 1, True, None, "soft_change", None)] and segments[0].state == "paused"


def test_a_waiting_mail_does_not_settle_what_the_bot_left_open() -> None:
    """Bot 说“在海港或者松岚”，主人说在海港，邮件又说在东岸：东岸等着主人定，还没作数，不把 Bot 说的松岚顶掉。"""
    either = [told(0, bank, "active", "bot", line="S0") for bank in ("海港", "松岚")]
    segments = walked(*either, told(1, "海港", "active", "owner"), told(2, "东岸", "active", "outer"))
    assert {one.identity: (one.closed, one.pending) for one in segments} == {
        "海港": (False, "other"), "松岚": (False, "other"), "东岸": (False, "frozen_conflict")}


def test_the_bot_naming_two_places_is_a_or_b_whatever_a_mail_had_said() -> None:
    """邮件说在松岚（等主人定），Bot 一句话说“在东岸或者松岚”：主人原来说的那家换掉了，东岸、松岚两个问“A 或 B”。"""
    stay, mail = told(0, "海港", "active", "owner"), told(1, "松岚", "active", "outer")
    either = [told(2, bank, "active", "bot", line="S2") for bank in ("东岸", "松岚")]
    now = {one.identity: one.pending for one in walked(stay, mail, *either) if not one.closed}
    assert now == {"东岸": "other", "松岚": "other"}


def test_once_the_bot_says_it_too_both_places_just_stand() -> None:
    segments = walked(told(0, "海港", "active", "owner"), told(1, "东岸", "active", "outer"), told(2, "东岸", "active", "bot"), both=(1,))
    assert shape(segments) == [("海港", 1, False, None, None, None), ("东岸", 2, False, None, None, None)]


def test_an_older_mail_arriving_after_the_answer_goes_with_it() -> None:
    """主人答过“留原来的”以后，又收到更早的一封说一样的：整段都不算，不另问。"""
    segments = walked(told(0, "海港", "active", "owner"), told(1, "东岸", "active", "outer"), told(2, "东岸", "active", "outer"), no=(2,))
    assert shape(segments) == [("海港", 1, False, None, None, None), ("东岸", 2, True, "海港", None, None)]


def test_a_no_leaves_alone_what_the_owner_had_kept() -> None:
    """东岸定过两边都留；后来邮件又说松岚，答“留原来的”：松岚不算，东岸照留。没定过的那些才跟着不算。"""
    claims = (told(0, "海港", "active", "owner"), told(1, "东岸", "active", "outer"), told(2, "松岚", "active", "outer"))
    assert shape(walked(*claims, no=(2,), both=(1,))) == [
        ("海港", 1, False, None, None, None), ("东岸", 1, False, None, "frozen_conflict", "海港"), ("松岚", 1, True, "海港", None, None)]
    assert shape(walked(*claims, no=(2,))) == [
        ("海港", 1, False, None, None, None), ("东岸", 1, True, "海港", None, None), ("松岚", 1, True, "海港", None, None)]
    assert shape(walked(*claims, both=(1,)))[1] == ("东岸", 1, False, None, "frozen_conflict", "海港")  # 又说了第三家，定过都留的不被换掉


def test_an_answer_given_before_the_owners_packet_arrived_still_counts() -> None:
    """外部先说、主人后说（写的开始日子更早，一样在问）：答过“留原来的”，外部那一处算被主人那一段顶着，外部再说不再问；主人答过以后自己又
    换了一家，再说起来照问。"""
    claims = [told(0, "东岸", "active", "outer", start="2031-02-01"), told(1, "海港", "active", "owner", start="2031-01-20")]
    assert shape(walked(*claims)) == [("东岸", 1, False, None, "frozen_conflict", "海港"), ("海港", 1, False, None, None, None)]
    claims.append(told(5, "东岸", "active", "outer"))
    assert shape(walked(*claims, no=(0,))) == [("东岸", 2, True, "海港", None, None), ("海港", 1, False, None, None, None)]
    moved = [*claims[:2], told(30, "松岚", "active", "owner"), told(31, "东岸", "active", "outer")]
    assert shape(walked(*moved, no=(0,))) == [
        ("东岸", 1, True, "海港", None, None), ("海港", 1, True, "松岚", None, None), ("松岚", 1, False, None, None, None),
        ("东岸", 1, False, None, "frozen_conflict", "松岚")]


def test_saying_it_is_still_there_is_not_a_stint_that_ended() -> None:
    """外部说它结束了、主人后来又说还在：那一处不算真结束过一回，Bot 再从头说起来，归现在这一段。"""
    segments = walked(told(5, "海港", "active", "owner", start="2031-02-01"), told(6, "海港", "ended", "outer", end="2031-02-05"),
                      told(7, "海港", "active", "owner"), told(8, "海港", "active", "bot", start="2031-02-02"))
    assert shape(segments) == [("海港", 3, False, None, None, None), ("海港", 1, True, None, None, None)]


def test_a_denied_end_says_nothing_about_when_the_present_stint_began() -> None:
    """外部说它 2 月 5 日到 8 日放过、结束了，主人又说还在：不能拿这一段推出“现在这一段是 2 月 8 日以后的”。外部再说 2 月 1 日到 3 日就结束了，
    一样和主人说的对不上，照问。"""
    claims = (told(0, "海港", "active", "owner"), told(9, "海港", "ended", "outer", start="2031-02-05", end="2031-02-08"),
              told(10, "海港", "active", "owner"), told(11, "海港", "ended", "outer", start="2031-02-01", end="2031-02-03"))
    assert shape(walked(*claims)) == [
        ("海港", 2, False, None, None, None), ("海港", 1, True, None, None, None), ("海港", 1, True, None, "frozen_conflict", "海港")]


def test_the_owner_correcting_replaces_what_mails_said_too() -> None:
    """主人在纠正的（“不对，在海港”）：外部说的、写的日子更晚的也照样换掉，不留着问；外部那一段不写出结束早于开始。"""
    bank, fix = told(1, "海港", "active", "fix", start="2031-01-20")
    segments = walked(told(0, "东岸", "active", "outer", start="2031-02-01"), (bank, replace(fix, owner=True)))  # type: ignore[type-var]
    assert shape(segments) == [("东岸", 1, True, "海港", None, None), ("海港", 1, False, None, None, None)]
    assert segments[0].cut == (None, "unknown", None)
