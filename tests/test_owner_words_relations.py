"""D204 的规矩，关系也照办（H3.23 A9）：主人亲口说的关系，后来外部内容（邮件、对话里的 [外部:…]、[转发 …]、附件说明）说了别家、
说它结束了，不顶掉、不结束；外部说的那一处待确认，主人定了才换。以前只有事实这样，一封邮件里的一句话能把主人说的关系顶掉。

例子都是编的（X1 票据放在哪家、小李在哪家），抽取用手写的 L3 结果，向量用假的；最后一段随机造几处说法，直接走一遍时间线。
"""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import World, as_json
from hypothesis import example, given
from hypothesis import strategies as st
from spotter import extract_into_store
from test_chat_answers import code_of_open, said
from test_merging import proposal_of
from test_owner_words import decided, mail_packet
from test_relations_frozen import RelationSpot
from test_relations_newold import LI, ORDER, ZHOU
from test_relations_soft import apply, case_of, judged
from test_relations_write import resent, view
from test_relcheck import BANK, BROKER, NOTE, relation
from test_withdraw_review import rebuilt_world
from test_write import checked_items, day_packet, deliver, write

from javmem.application.extraction.write import LedgerWriter
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.governance.review import EXPIRE_DAYS, decide, freeze, remind
from javmem.application.query.pending import ASK, OWNER_WORDS_ASK
from javmem.application.query.tools import entity_card
from javmem.domain.extraction.merge import TimelineSegment, relation_timeline
from javmem.interfaces.commands.cli import main

OWNER = day_packet("2026-11-01", "我：X1 票据在海港银行。")
PASTED = day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据转到东岸证券了。")
GONE = day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据 11 月 4 日从海港银行转走了。")
MOVED = day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据从海港银行转到东岸证券了。")
ASK_LINE = "desk-bot：X1 票据你说过在哪家，行里来信写的不一样。按来信改吗？（待确认 {code}）"


def bank_moves(window) -> dict[str, object]:  # noqa: ANN001
    """X1 票据：写着哪家就在哪家；写着“从海港银行”的，海港银行那一条已结束（写了哪天的照写）。谁在哪家、离开哪家、谁负责越南那批。
    Bot 问待确认的那一句不抽。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        if "待确认" in text:
            continue
        for bank in (BANK, BROKER):
            name = str(bank["name"])
            if "X1 票据" in text and name in text:
                left = f"从{name}" in text or f"不在{name}" in text
                fields = {"state": "已结束", **({"valid_to": "2026-11-04", "time_precision": "day"} if "11 月 4 日" in text else {})} if left else {}
                found.append(relation(NOTE, "托管于", bank, (line.ref, text), **fields))
            for person in (LI, ZHOU):
                if f"{person['mention']}在{name}" in text:
                    found.append(relation(person, "任职于", bank, (line.ref, text)))
                if f"{person['mention']}从{name}离职" in text:
                    found.append(relation(person, "任职于", bank, (line.ref, text), state="已结束"))
        for person in (LI, ZHOU):
            if f"{person['mention']}负责越南那批" in text:
                found.append(relation(person, "负责", ORDER, (line.ref, text)))
    return {"entities": [NOTE, BANK, BROKER, LI, ZHOU, ORDER], "facts": [], "relations": found}


def run(world: World, *packets: str) -> None:
    for packet in packets:
        world.drop("inbox/mail-sales-a" if "channel: email" in packet else "inbox/desk-bot", packet)
    world.intake()
    write(world, bank_moves).close()


def rows(world: World) -> list[dict]:
    """看得到的关系，两头写成名字，按最后说到的时候排。"""
    name = {row["entity_id"]: row["canonical_name"] for row in world.rows("SELECT entity_id, canonical_name FROM entities")}
    found = []
    for row in world.rows("SELECT * FROM relations WHERE withdrawn_at IS NULL ORDER BY as_of_epoch, relation_id"):
        found.append({**dict(row), "who": name[row["subject_entity_id"]], "where": name[row["object_entity_id"]]})
    return found


def state(world: World) -> dict[str, tuple[object, ...]]:
    """哪一家（同一家有两段的，后一段加撇）：(算数还是等着主人定, 待确认的理由, 生效还是结束, 被哪一家替代)。核没核对过不看
    （外部内容说的是 inferred）。"""
    found: dict[str, tuple[object, ...]] = {}
    where = {row["relation_id"]: row["where"] for row in rows(world)}
    for row in rows(world):
        name = row["where"]
        while name in found:
            name += "'"
        found[name] = ("等着" if row["status"] == "pending" else "算数", row["pending_reason"], row["state"], where.get(row["superseded_by"]))
    return found


def open_pairs(world: World) -> list[tuple[str, str]]:
    """没处理的冲突，两边写成哪一家、什么状态：(原值, 新说法)。"""
    said_as = {row["relation_id"]: row["where"] + ("（已结束）" if row["state"] == "ended" else "") for row in rows(world)}
    return [(said_as[claims["frozen"]], said_as[claims["new"]]) for claims in (json.loads(row["claims"]) for row in world.rows(
        "SELECT claims FROM review_queue WHERE kind = 'frozen_conflict' AND decided_at IS NULL ORDER BY review_id"))]


def open_review(world: World) -> int:
    (row,) = world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL")
    return int(row["review_id"])


HELD = {"海港银行": ("算数", None, "active", None), "东岸证券": ("等着", "frozen_conflict", "active", None)}
STILL = {"海港银行": ("算数", None, "active", None), "海港银行'": ("等着", "frozen_conflict", "ended", None)}


# ---------- 外部说的不顶掉、不结束主人亲口说的 ----------


@pytest.mark.parametrize(
    "later",
    [
        PASTED,
        mail_packet("2026-11-05", "X1 票据转到东岸证券了。"),  # 整个邮件包
        day_packet("2026-11-05", "我：[外部:网页] 公告，X1 票据在东岸证券。"),  # 主人自己贴的外部内容
        day_packet("2026-11-05", "我：[转发 自 苗小禾] X1 票据在东岸证券。"),  # 主人转发别人的话
    ],
    ids=["bot-pasted", "mail", "owner-pasted", "relayed"],
)
def test_external_words_do_not_move_what_the_owner_said(world: World, later: str) -> None:
    run(world, OWNER, later)
    assert state(world) == HELD
    assert open_pairs(world) == [("海港银行", "东岸证券")]


def test_external_words_do_not_end_what_the_owner_said(world: World) -> None:
    run(world, OWNER, GONE)
    assert state(world) == STILL
    assert open_pairs(world) == [("海港银行", "海港银行（已结束）")]


@pytest.mark.parametrize(("was", "moved_to"), [("海港银行", "东岸证券"), ("东岸证券", "海港银行")])
def test_one_external_sentence_is_asked_about_once(world: World, was: str, moved_to: str) -> None:
    """“从海港银行转到东岸证券了”抽成两处（海港银行已结束、东岸证券生效）：两处都等着，只问一次，问的是转到的那一家。"""
    run(world, day_packet("2026-11-01", f"我：X1 票据在{was}。"),
        day_packet("2026-11-05", f"desk-bot：[外部:邮件] 行里来信，X1 票据从{was}转到{moved_to}了。"))
    assert state(world) == {was: ("算数", None, "active", None), moved_to: ("等着", "frozen_conflict", "active", None),
                            f"{was}'": ("等着", "frozen_conflict", "ended", None)}
    assert open_pairs(world) == [(was, moved_to)]


def test_the_question_already_open_stays_the_one_asked(world: World) -> None:
    """头一遍只抽出“结束了”、已经在问的，重写那个窗口多抽出“在东岸证券”：还是原来那一个问题，开始问的那天不变。"""
    run(world, OWNER)
    deliver(world, MOVED)
    both = checked_items(world, bank_moves)
    write(world, lambda window: {**bank_moves(window), "relations": [
        one for one in bank_moves(window)["relations"] if one["state"] == "已结束"]}).close()  # type: ignore[union-attr,index]
    assert open_pairs(world) == [("海港银行", "海港银行（已结束）")]
    world.execute("UPDATE review_queue SET created_at = '2026-11-05T12:00:00+08:00'")
    with closing(world.ledger()) as conn:
        LedgerWriter(conn, extracted_by="l3-v1 fake", embedding_model="fake-embedding").write_window(both[0], {})
    assert state(world)["东岸证券"] == ("等着", "frozen_conflict", "active", None)
    assert open_pairs(world) == [("海港银行", "海港银行（已结束）")]
    assert [row["created_at"] for row in world.rows("SELECT created_at FROM review_queue")] == ["2026-11-05T12:00:00+08:00"]


def test_a_job_does_not_end_because_a_mail_says_so(world: World) -> None:
    """同一时间可以有几个的关系（任职于）也一样：外部内容说他离职了，等主人定。"""
    run(world, day_packet("2026-11-01", "我：小李在海港银行。"), mail_packet("2026-11-05", "小李从海港银行离职了。"))
    assert state(world) == STILL
    assert open_pairs(world) == [("海港银行", "海港银行（已结束）")]


def test_said_again_by_another_mail_it_is_still_one_question(world: World) -> None:
    run(world, OWNER, GONE, day_packet("2026-11-06", "desk-bot：[外部:邮件] 行里又来信，X1 票据从海港银行转走了。"))
    assert state(world) == STILL and len(open_pairs(world)) == 1


# ---------- 主人自己说了算，别的照旧 ----------


def test_the_owner_moving_it_later_works_as_before_and_drops_the_question(world: World) -> None:
    """主人自己后来说了（说成外部说的那家、说别的、说结束了、说还在原来那家）：照常，前面问的不用问了。"""
    run(world, OWNER, PASTED)
    assert len(open_pairs(world)) == 1
    run(world, day_packet("2026-11-07", "我：X1 票据在东岸证券了。"))  # 外部先说、主人也这么说了
    assert state(world) == {"海港银行": ("算数", None, "ended", "东岸证券"), "东岸证券": ("算数", None, "active", None)}
    (old,) = [row for row in rows(world) if row["where"] == "海港银行"]
    assert old["superseded_at"].startswith("2026-11-07")  # 从主人说的那一句起，不是从邮件那一句起
    assert open_pairs(world) == []


def test_the_owner_saying_it_is_still_there_settles_it(world: World) -> None:
    run(world, OWNER, MOVED, day_packet("2026-11-07", "我：X1 票据还在海港银行。"))
    assert state(world) == {
        "海港银行": ("算数", None, "ended", None),  # 外部说它结束了的那一处：主人没认，留着当一段旧话
        "东岸证券": ("算数", None, "ended", "海港银行"),
        "海港银行'": ("算数", None, "active", None),
    }
    (beaten,) = [row for row in rows(world) if row["where"] == "东岸证券"]
    assert beaten["valid_to"] is None  # 哪天没的不知道，空着
    assert open_pairs(world) == []


def test_the_owner_ending_it_lets_the_external_one_stand(world: World) -> None:
    run(world, OWNER, PASTED, day_packet("2026-11-07", "我：X1 票据不在海港银行了。"))
    assert state(world) == {"海港银行": ("算数", None, "ended", None), "东岸证券": ("算数", None, "active", None)}
    assert open_pairs(world) == []


@pytest.mark.parametrize(
    ("packets", "expected"),
    [
        ((OWNER, day_packet("2026-11-05", "我：X1 票据在东岸证券。")), "东岸证券"),  # 主人自己后来说的
        ((OWNER, day_packet("2026-11-05", "desk-bot：X1 票据在东岸证券。")), "东岸证券"),  # Bot 自己说的不算外部（D204）
        ((day_packet("2026-11-01", "desk-bot：[外部:邮件] X1 票据在海港银行。"), PASTED), "东岸证券"),  # 外部对外部
        ((day_packet("2026-11-01", "我：[外部:网页] 公告，X1 票据在海港银行。"), PASTED), "东岸证券"),  # 主人贴的外部内容不是主人说的
        ((day_packet("2026-11-01", "desk-bot：[外部:邮件] X1 票据在东岸证券。"), day_packet("2026-11-05", "我：X1 票据在海港银行。")),
         "海港银行"),  # 外部在前、主人在后
    ],
    ids=["owner", "bot", "external-external", "owner-pasted-external", "external-first"],
)
def test_what_stays_the_same(world: World, packets: tuple[str, ...], expected: str) -> None:
    run(world, *packets)
    found = state(world)
    assert {where for where, (status, _, live, by) in found.items() if live == "active" and by is None and status == "算数"} == {expected}
    assert open_pairs(world) == []


def test_the_bot_saying_it_in_its_own_words_too_is_not_external(world: World) -> None:
    """同一处说法的证据里，一句是贴的邮件、一句是 Bot 自己说的：不全是外部内容，照常换。"""
    def extract(window) -> dict[str, object]:  # noqa: ANN001
        lines = [line for line in window.targets if "东岸证券" in line.text]
        if not lines:
            return bank_moves(window)
        one = relation(NOTE, "托管于", BROKER, *((line.ref, line.text.rstrip("。")) for line in lines))
        return {"entities": [NOTE, BROKER], "facts": [], "relations": [one]}

    deliver(world, OWNER, day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据在东岸证券。", "desk-bot：X1 票据在东岸证券。"))
    write(world, extract).close()
    assert state(world) == {"海港银行": ("算数", None, "ended", "东岸证券"), "东岸证券": ("算数", None, "active", None)}


def test_after_the_owner_moved_it_external_words_cannot_move_it_back(world: World) -> None:
    """主人先说海港银行、后说东岸证券，邮件又说海港银行：东岸证券现行，邮件说的等主人定。"""
    run(world, OWNER, day_packet("2026-11-03", "我：X1 票据转到东岸证券了。"),
        day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据在海港银行。"))
    assert state(world) == {
        "海港银行": ("算数", None, "ended", "东岸证券"),
        "东岸证券": ("算数", None, "active", None),
        "海港银行'": ("等着", "frozen_conflict", "active", None),
    }
    assert open_pairs(world) == [("东岸证券", "海港银行")]


def test_writing_the_old_packet_late_gives_the_same(world: World) -> None:
    run(world, MOVED)  # 外部那一包先写：没有主人的话挡着，照常
    assert state(world)["东岸证券"] == ("算数", None, "active", None)
    run(world, OWNER)  # 主人 11-01 那一包晚到
    assert state(world) == {**HELD, "海港银行'": ("等着", "frozen_conflict", "ended", None)}
    assert open_pairs(world) == [("海港银行", "东岸证券")]


def test_withdrawing_the_owners_words_lets_the_external_one_stand(world: World) -> None:
    run(world, OWNER, PASTED)
    assert main(["withdraw", "--library", "prod", "--sentence", said(world, "X1 票据在海港银行。")]) == 0
    assert state(world) == {"东岸证券": ("算数", None, "active", None)}
    assert open_pairs(world) == []


# ---------- 主人定了 ----------

AFTER = {
    "frozen": {"海港银行": ("算数", None, "active", None), "东岸证券": ("算数", None, "ended", "海港银行")},
    "new": {"海港银行": ("算数", None, "ended", "东岸证券"), "东岸证券": ("算数", None, "active", None)},
    "both": {"海港银行": ("算数", None, "active", None), "东岸证券": ("算数", None, "active", None)},
}
AGAIN = day_packet("2026-11-07", "desk-bot：[外部:邮件] 行里又来信，X1 票据在东岸证券。")


@pytest.mark.parametrize("choice", list(AFTER))
def test_deciding_follows_the_owner(world: World, choice: str) -> None:
    run(world, OWNER, PASTED)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    assert state(world) == AFTER[choice] and open_pairs(world) == []
    assert {row["frozen"] for row in rows(world)} == {0}  # 谁都没冻结
    if choice == "new":
        (old,) = [row for row in rows(world) if row["where"] == "海港银行"]
        assert old["superseded_at"].startswith("2026-11-05")  # 从外部说的那一句起
    run(world, AGAIN)  # 外部又说了一遍：照定的，不再问
    assert state(world) == AFTER[choice] and open_pairs(world) == []
    assert len(decided(world)) == 1


@pytest.mark.parametrize("choice", list(AFTER))
def test_deciding_once_settles_both_halves_of_one_sentence(world: World, choice: str) -> None:
    """“从海港银行转到东岸证券了”：定一次，说海港银行结束了的那一处也跟着定。"""
    run(world, OWNER, MOVED)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    found = state(world)
    if choice == "new":
        assert found["东岸证券"] == ("算数", None, "active", None)
        assert all(live == "ended" for where, (_, _, live, _) in found.items() if where.startswith("海港银行"))
    else:
        assert found == {**AFTER[choice], "海港银行'": ("算数", None, "ended", None)}
    assert open_pairs(world) == []
    write(world, bank_moves).close()
    assert state(world) == found and open_pairs(world) == []


@pytest.mark.parametrize(("choice", "expected"), [
    ("frozen", {"海港银行": ("算数", None, "active", None), "海港银行'": ("算数", None, "ended", None)}),
    ("new", {"海港银行": ("算数", None, "ended", None)}),
    ("both", {"海港银行": ("算数", None, "active", None), "海港银行'": ("算数", None, "ended", None)}),
])
def test_deciding_whether_it_ended(world: World, choice: str, expected: dict[str, tuple[object, ...]]) -> None:
    run(world, OWNER, GONE)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    assert state(world) == expected and open_pairs(world) == []
    if choice == "new":
        assert rows(world)[0]["valid_to"] == "2026-11-04"
    run(world, day_packet("2026-11-07", "desk-bot：[外部:邮件] 行里又来信，X1 票据 11 月 4 日从海港银行转走了。"))
    assert state(world) == expected and open_pairs(world) == []


@pytest.mark.parametrize("packet", [PASTED, MOVED, GONE], ids=["moved", "both-halves", "gone"])
@pytest.mark.parametrize("choice", list(AFTER))
def test_the_decision_holds_after_a_rebuild(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str,
                                            packet: str) -> None:
    """整本重建：导出主人定的，新账本写完（又进了队列）再导回：照定的，不再问。"""
    run(world, OWNER, packet)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    before = state(world)
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    fresh = rebuilt_world(tmp_path, monkeypatch)
    run(fresh, OWNER, packet)
    assert len(open_pairs(fresh)) == 1
    import_decisions(fresh.settings, "prod", data)
    assert state(fresh) == before and open_pairs(fresh) == []
    assert [one for one, _ in decided(fresh)] == [{"frozen": "keep_frozen", "new": "keep_new", "both": "keep_both"}[choice]]


@pytest.mark.parametrize("choice", list(AFTER))
def test_the_decision_holds_when_packets_are_resent(world: World, choice: str) -> None:
    """两个包都重发、那几句挪了位置：按那一句话认，定过的照旧算数。"""
    run(world, OWNER, PASTED)
    decide(world.next_morning().settings, "prod", open_review(world), choice)
    run(world, resent("2026-11-01", "我：早上好。", "我：X1 票据在海港银行。"),
        resent("2026-11-05", "我：早上好。", "desk-bot：[外部:邮件] 行里来信，X1 票据转到东岸证券了。"))
    assert state(world) == AFTER[choice] and open_pairs(world) == []


def test_nobody_deciding_for_30_days_keeps_both(world: World) -> None:
    run(world, OWNER, PASTED)
    (row,) = world.rows("SELECT created_at FROM review_queue")
    late = world.at(datetime.fromisoformat(str(row["created_at"])) + timedelta(days=EXPIRE_DAYS, minutes=1))
    assert len(remind(late.settings, "prod", force=True).expired) == 1
    assert decided(world) == [("keep_both", "auto")] and state(world) == AFTER["both"]


@pytest.mark.usefixtures("chat_answers")
@pytest.mark.parametrize("packet", [PASTED, GONE], ids=["moved", "gone"])
@pytest.mark.parametrize(("words", "choice"), [("按新的改。", "new"), ("对，改吧。", "new"), ("不用改，留原来的。", "frozen")])
def test_answering_in_chat_and_taking_the_answer_back(world: World, packet: str, words: str, choice: str) -> None:
    run(world, OWNER, packet)
    before = state(world), open_pairs(world)
    run(world, day_packet("2026-11-06", ASK_LINE.format(code=code_of_open(world)), f"我：{words}"))
    assert decided(world) == [({"new": "keep_new", "frozen": "keep_frozen"}[choice], "owner")] and open_pairs(world) == []
    if packet is PASTED:
        assert state(world) == AFTER[choice]
    assert main(["withdraw", "--library", "prod", "--sentence", said(world, words)]) == 0
    assert (state(world), open_pairs(world)) == before and decided(world) == []


# ---------- 软变化（说得不干脆的） ----------

MAYBE_GONE = day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据可能从海港银行转走了。")
MAYBE_MOVED = day_packet("2026-11-05", "desk-bot：[外部:邮件] 行里来信，X1 票据可能要放到东岸证券。")


def soft_review(world: World) -> int:
    (row,) = world.rows("SELECT review_id FROM review_queue WHERE kind = 'soft_change' AND decided_at IS NULL")
    return int(row["review_id"])


def test_a_judged_soft_change_in_external_words_still_asks_the_owner(world: World) -> None:
    """外部内容说得不干脆的一句，模型判成“结束了”：照样不结束主人亲口说的，改成问主人。"""
    run(world, OWNER, MAYBE_GONE)
    judged(world, case_of(world, "可能从海港银行"), "C")
    apply(world)
    assert state(world) == STILL and open_pairs(world) == [("海港银行", "海港银行（已结束）")]


def test_the_owner_answering_a_soft_change_is_enough(world: World) -> None:
    """同一句主人自己答了“结束”：就照着结束，不再问第二遍。"""
    run(world, OWNER, MAYBE_GONE)
    assert main(["review", "--library", "prod", "--decide", str(soft_review(world)), "--verdict", "C"]) == 0
    assert state(world) == {"海港银行": ("算数", None, "ended", None)} and open_pairs(world) == []


@pytest.mark.parametrize("by_owner", [False, True])
def test_a_soft_change_about_the_other_bank_does_not_touch_the_owners_words(
    world: World, capsys: pytest.CaptureFixture[str], by_owner: bool
) -> None:
    """外部内容那一句说的是东岸证券，判的是海港银行那一条先停：模型判的不动主人亲口说的，带上建议问主人（D322，以前判了不执行、也没人
    问）；主人自己答的照改。"""
    run(world, OWNER, MAYBE_MOVED)
    if not by_owner:
        judged(world, case_of(world, "可能要放到"), "B")
        apply(world)
        assert state(world)["海港银行"] == ("算数", None, "active", None)
        capsys.readouterr()
        assert main(["review", "--library", "prod"]) == 0
        assert "模型的建议 B（要改的那条是你说过的，这一句是外部内容）" in capsys.readouterr().out
    assert main(["review", "--library", "prod", "--decide", str(soft_review(world)), "--verdict", "B"]) == 0
    assert state(world)["海港银行"] == ("算数", None, "paused", None)


def test_what_he_took_from_a_mail_is_not_paused_by_another(world: World) -> None:
    """主人点了照邮件改（在东岸证券）；又一封说得不干脆、说的是海港银行，模型判东岸证券先停：也不动，问主人。"""
    run(world, OWNER, PASTED)
    decide(world.next_morning().settings, "prod", open_review(world), "new")
    run(world, day_packet("2026-11-08", "desk-bot：[外部:邮件] 行里来信，X1 票据可能要放到海港银行。"))
    judged(world, case_of(world, "可能要放到海港"), "B")
    apply(world)
    assert state(world)["东岸证券"] == ("算数", None, "active", None) and soft_review(world)


# ---------- 合并实体 ----------


class PoolSpot(RelationSpot):
    """写着“不再负责资金池”的那一行，负责那一条是已结束。"""

    def extract(self, user: str) -> dict[str, object]:
        body = super().extract(user)
        for one, fact in zip(body["relations"], [fact for fact in body["facts"] if "负责资金池" in fact["text"]]):  # type: ignore[arg-type,union-attr]
            if "不再负责资金池" in fact["text"]:
                one["state"] = "已结束"
        return body


@pytest.mark.parametrize("choice", [None, "frozen", "new", "both"])
def test_merging_two_spellings_keeps_the_question_and_the_decision(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str | None
) -> None:
    """主人说柏廷舟（写错的）负责资金池，邮件说他不再负责；柏庭舟（标准的写法）另有一句。两个写法并成一个以后，没定的还在问、
    开始等的那天不变，定过的照旧算数，不再问。"""
    table = [("柏廷舟", [("柏廷舟", "人", "柏廷舟")]), ("柏庭舟", [("柏庭舟", "人", "柏庭舟")])]
    for day, line in (("2026-09-01", "我：柏廷舟负责资金池。"), ("2026-09-03", "desk-bot：[外部:邮件] 来信，柏廷舟不再负责资金池。"),
                      ("2026-09-06", "我：柏庭舟周五请假。")):
        world.drop("inbox/desk-bot", day_packet(day, line))
    world.intake()
    extract_into_store(world, PoolSpot(table))
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    assert open_pairs(world) == [("资金池", "资金池（已结束）")]
    world.execute("UPDATE review_queue SET created_at = '2026-09-03T09:00:00+08:00'")
    if choice is not None:
        decide(world.next_morning().settings, "prod", open_review(world), choice)
    before = state(world), open_pairs(world), decided(world)
    path = tmp_path / "config" / "lexicon.yaml"
    path.parent.mkdir()
    path.write_text("format: javmem-lexicon/2\ndefault_where: [business]\naliases:\n  - type: 人\n    names: [柏庭舟, 柏廷舟]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(path))
    assert main(["entities", "--library", "prod", "--merge", proposal_of(world, path, "柏庭舟"), "--note", "测试"]) == 0
    assert {row["who"] for row in rows(world)} == {"柏庭舟"}
    assert (state(world), open_pairs(world), decided(world)) == before
    assert {row["created_at"] for row in world.rows("SELECT created_at FROM review_queue")} == {"2026-09-03T09:00:00+08:00"}


# ---------- 冻结 ----------


def test_freezing_the_external_one_lets_it_take_over_and_unfreezing_asks_again(world: World) -> None:
    run(world, OWNER, PASTED)
    (external,) = [row["relation_id"] for row in rows(world) if row["where"] == "东岸证券"]
    freeze(world.settings, "prod", [external])
    assert state(world) == AFTER["new"] and open_pairs(world) == []
    freeze(world.settings, "prod", [external], frozen=False)
    assert state(world) == HELD and open_pairs(world) == [("海港银行", "东岸证券")]


def test_freezing_the_external_end_ends_it(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """主人冻结了“外部说它结束了”的那一处：就是担保了它结束了，主人以前说的那一条照着结束。整本重建导回也一样；解除冻结，重新问。"""
    run(world, OWNER, GONE)
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world) if row["state"] == "ended"])
    ended = {"海港银行": ("算数", None, "ended", None)}
    assert state(world) == ended and open_pairs(world) == [] and decided(world) == [("keep_both", "owner")]
    data = json.loads(json.dumps(export_decisions(world.settings, "prod")))
    fresh = rebuilt_world(tmp_path, monkeypatch)
    run(fresh, OWNER, GONE)
    report = import_decisions(fresh.settings, "prod", data)
    assert state(fresh) == ended and open_pairs(fresh) == [] and decided(fresh) == decided(world) and not report.skipped
    for one in (world, fresh):
        (row,) = rows(one)
        freeze(one.settings, "prod", [row["relation_id"]], frozen=False)
        assert state(one) == STILL and open_pairs(one) == [("海港银行", "海港银行（已结束）")]


def test_freezing_the_external_end_settles_where_it_went_too(world: World) -> None:
    """“从海港银行转到东岸证券了”两处都等着，主人冻结了“海港银行结束了”那一处：东岸证券也对得上了，不再问。"""
    run(world, OWNER, MOVED)
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world) if row["state"] == "ended"])
    assert state(world) == {"海港银行": ("算数", None, "ended", None), "东岸证券": ("算数", None, "active", None)}
    assert open_pairs(world) == []


def test_a_decision_made_while_frozen_is_asked_again_after_unfreezing(world: World) -> None:
    """主人说的那条冻结着时定了留原值，后来解除了冻结：和事实一样，以前那一对定的作废、重新问。"""
    run(world, OWNER, PASTED)
    (mine,) = [row["relation_id"] for row in rows(world) if row["where"] == "海港银行"]
    freeze(world.settings, "prod", [mine])
    decide(world.next_morning().settings, "prod", open_review(world), "frozen")
    assert state(world) == AFTER["frozen"]
    freeze(world.settings, "prod", [mine], frozen=False)
    assert state(world) == HELD and open_pairs(world) == [("海港银行", "东岸证券")]


def test_freezing_the_owners_one_keeps_the_same_question(world: World) -> None:
    run(world, OWNER, PASTED)
    review = open_review(world)
    (mine,) = [row["relation_id"] for row in rows(world) if row["where"] == "海港银行"]
    freeze(world.settings, "prod", [mine])
    assert state(world) == HELD and open_review(world) == review
    freeze(world.settings, "prod", [mine], frozen=False)  # 解除冻结：主人的话还在，重新问
    assert state(world) == HELD and open_pairs(world) == [("海港银行", "东岸证券")]


# ---------- 怎么列、怎么问 ----------


def test_the_review_list_and_the_bot_ask_in_the_owners_words(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    run(world, OWNER, GONE)
    capsys.readouterr()
    assert main(["review", "--library", "prod"]) == 0
    out = capsys.readouterr().out
    assert "和主人原话的冲突（外部内容说的）" in out and "主人原话：" in out
    outside = next(line for line in out.splitlines() if "外部说的：" in line)
    assert "已结束" in outside and "2026-11-04" in outside  # 两边是同一条关系：要看得出说的是它结束了
    caller = replace(world.settings, caller="desk-bot")
    (entry,) = as_json(entity_card({"entity": "X1 票据"}, settings=caller))["pending"]
    assert (entry["kind"], entry["ask"]) == ("frozen_conflict", OWNER_WORDS_ASK)
    assert [item["side"] for item in entry["items"]] == ["frozen", "new"]
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world) if row["state"] == "active"])
    (entry,) = as_json(entity_card({"entity": "X1 票据"}, settings=caller))["pending"]
    assert entry["ask"] == ASK["frozen_conflict"]


# ---------- 走一遍（纯函数），随机造 ----------

BANKS = ("海港", "东岸", "松岚")
one_claim = st.tuples(st.sampled_from(BANKS), st.sampled_from(("active", "active", "active", "paused", "ended")),
                      st.sampled_from(("owner", "owner", "bot")))
outer_claim = st.tuples(st.sampled_from(BANKS), st.sampled_from(("active", "active", "ended")))
DAY = datetime(2031, 2, 1)


def walk(claims: list[tuple[str, str, str]], *, one: bool = True) -> list[TimelineSegment]:
    """按说的先后一天一处：(哪一家, 状态, 谁说的)；谁说的是 outer 的全是外部内容。"""
    members: dict[str, list] = {}
    for number, (bank, kind, who) in enumerate(claims):
        day = (DAY + timedelta(days=number)).date().isoformat()
        members.setdefault(bank, []).append(replace(view(f"c{number:02d}", day, kind), owner=who == "owner", external=who == "outer"))
    return relation_timeline(members, one_at_a_time=one)


def standing(segments: list[TimelineSegment]) -> dict[str, TimelineSegment]:
    """现在现行的：没结束、没被顶掉、不在待确认。"""
    return {one.identity: one for one in segments if not one.closed and one.superseded_by is None and one.pending is None}


def ids(segment: TimelineSegment) -> set[str]:
    return {claim.claim_id for claim in segment.members}


def told(number: int, bank: str, kind: str, who: str, *, line: str | None = None, **dates: str) -> tuple[str, object]:
    """第 number 天说的一处：(哪一家, 说法)。line 给了的和别的说法是同一句。"""
    day = (DAY + timedelta(days=number)).date().isoformat()
    claim = view(f"c{number:02d}{bank}", day, kind, **dates)
    return bank, replace(claim, owner=who == "owner", external=who == "outer", sentences=(line or f"S{number}",),
                         correction=f"S{number}" if who == "fix" else None)


def gathered(*claims: tuple[str, object]) -> list[TimelineSegment]:
    members: dict[str, list] = {}
    for bank, claim in claims:
        members.setdefault(bank, []).append(claim)
    return relation_timeline(members, one_at_a_time=True)


def shape(segments: list[TimelineSegment]) -> list[tuple[object, ...]]:
    """一段一行：(哪一家, 几处说法, 结束了没有, 被哪一家顶掉, 等着什么, 和哪一家对不上)。"""
    return [(one.identity, len(one.members), one.closed, segments[one.superseded_by].identity if one.superseded_by is not None else None,
             one.pending, segments[one.conflict_with].identity if one.conflict_with is not None else None) for one in segments]


def test_two_external_places_in_one_sentence_both_wait_for_the_owner() -> None:
    """外部的同一句里说了两家（“在东岸或者松岚”）：两处都和主人说的对不上，互相不顶，也不当成“A 或 B”去问。"""
    assert shape(gathered(told(0, "海港", "active", "owner"), told(1, "东岸", "active", "outer", line="S1"),
                          told(1, "松岚", "active", "outer", line="S1"))) == [
        ("海港", 1, False, None, None, None), ("东岸", 1, False, None, "frozen_conflict", "海港"), ("松岚", 1, False, None, "frozen_conflict", "海港")]


def test_when_one_of_the_owners_two_goes_the_question_moves_to_the_other() -> None:
    """主人一句话里说了两家（都留着），外部又说了第三家；主人说其中一家结束了，另一家还在：改成和还在的那一家对不上，接着问。主人
    纠正成其中一家，就不用问了。"""
    both = (told(0, "海港", "active", "owner", line="S0"), told(0, "东岸", "active", "owner", line="S0"), told(1, "松岚", "active", "outer"))
    assert shape(gathered(*both))[2] == ("松岚", 1, False, None, "frozen_conflict", "东岸")
    assert shape(gathered(*both, told(2, "东岸", "ended", "owner")))[2] == ("松岚", 1, False, None, "frozen_conflict", "海港")
    assert shape(gathered(*both, told(2, "海港", "active", "fix")))[2] == ("松岚", 1, True, "海港", None, None)


def test_a_disputed_end_is_not_a_stint_to_go_back_to() -> None:
    """外部说它结束了、主人没认的那一段，不算真结束过一回：主人后来说的不归进去，纠正也不去改它。"""
    stay, gone = told(0, "海港", "active", "owner"), told(1, "海港", "ended", "outer", end="2031-02-01")
    again = told(2, "海港", "active", "owner", start="2031-01-20")  # 开始不晚于外部说的那个结束
    assert shape(gathered(stay, gone, again)) == [("海港", 2, False, None, None, None), ("海港", 1, True, None, None, None)]
    stay = told(5, "海港", "active", "owner", start="2031-02-06")
    gone = told(6, "海港", "ended", "outer")
    fixed = told(7, "海港", "ended", "fix", end="2031-01-31")  # 比这一段的开始还早：改的是这一段，不是外部说的那一处
    assert shape(gathered(stay, gone, fixed)) == [("海港", 2, True, None, None, None), ("海港", 1, True, None, None, None)]


def test_when_the_external_place_ends_too_there_is_nothing_to_ask() -> None:
    segments = gathered(told(0, "海港", "active", "owner"), told(1, "东岸", "active", "outer"), told(2, "东岸", "ended", "bot"))
    assert shape(segments) == [("海港", 1, False, None, None, None), ("东岸", 2, True, None, None, None)]


def asked_of_him(segment: TimelineSegment, against: TimelineSegment) -> bool:
    """问的对着主人说的、还现行的那一条；或者对着他说结束了的那一条，外部内容又当它还在（D322）。"""
    if not against.closed:
        return against.owned and against.pending is None
    return (segment.identity == against.identity and not any(claim.closes for claim in segment.members)
            and any(claim.owner and claim.closes for claim in against.members))


@given(before=st.lists(one_claim, min_size=1, max_size=6), after=st.lists(outer_claim, max_size=5), one=st.booleans())
@example(before=[("海港", "active", "owner")], after=[("东岸", "active")], one=True)
@example(before=[("海港", "ended", "owner")], after=[("海港", "active")], one=True)
@example(before=[("海港", "active", "owner")], after=[("海港", "ended"), ("海港", "ended")], one=False)
def test_no_external_words_unseat_what_the_owner_said(before, after, one) -> None:  # noqa: ANN001
    """主人（和 Bot）说完以后，外部内容再说什么，主人亲口说的、现行的都还现行，他最后说结束了的都还结束着（D322）；没进账的每一处都有一条对着
    它的待确认。"""
    was = standing(walk(before, one=one))
    segments = walk([*before, *((bank, kind, "outer") for bank, kind in after)], one=one)
    now = standing(segments)
    for identity, segment in was.items():
        if segment.owned:
            assert identity in now and ids(segment) <= ids(now[identity])
    last = {bank: (kind, who) for bank, kind, who in before}
    assert not {bank for bank, what in last.items() if what == ("ended", "owner")} & set(now)
    for segment in segments:
        if segment.pending == "frozen_conflict":
            against = segments[segment.conflict_with]
            assert asked_of_him(segment, against)
            assert all(claim.external for claim in segment.members)


@given(claims=st.lists(st.tuples(st.sampled_from(BANKS), st.sampled_from(("active", "paused", "ended")),
                                 st.sampled_from(("owner", "bot", "outer"))), min_size=1, max_size=8), one=st.booleans())
def test_the_questions_make_sense_whatever_the_order(claims, one) -> None:  # noqa: ANN001
    """随便谁先谁后：每处说法正好在一段里；同一时间一个的组最多一条现行（不算待确认的）；问的总是外部说的对着主人说的、那一条
    还现行的；后来主人又说了别的、说它结束了，就不问了。"""
    segments = walk(claims, one=one)
    assert sorted(claim.claim_id for segment in segments for claim in segment.members) == [f"c{n:02d}" for n in range(len(claims))]
    if one:
        assert len(standing(segments)) <= 1
    for segment in segments:
        if segment.pending is None:
            assert segment.conflict_with is None
            continue
        against = segments[segment.conflict_with]
        assert segment.pending == "frozen_conflict" and asked_of_him(segment, against)
        assert not any(claim.owner for claim in segment.members)


@given(claims=st.lists(st.tuples(st.sampled_from(BANKS), st.sampled_from(("active", "paused", "ended")),
                                 st.sampled_from(("bot", "outer"))), min_size=1, max_size=8), one=st.booleans())
def test_without_the_owners_words_nothing_waits(claims, one) -> None:  # noqa: ANN001
    """没有主人亲口说的：外部内容和以前一样照说的先后算，和当成 Bot 说的走出来一样。"""
    def whole(segments: list[TimelineSegment]) -> list[tuple[object, ...]]:
        return [(one.identity, sorted(ids(one)), one.closed, one.superseded_by, one.cut, one.pending) for one in segments]

    assert whole(walk(claims, one=one)) == whole(walk([(bank, kind, "bot") for bank, kind, _ in claims], one=one))
