"""冻结着的关系，它自己那几句又写进来时挂回它上面（H3.23 B1）：包重发、重写以后账和原来一样，不多出一行，也不因为“编号撞了”写不下去。

冻结是主人点的那一行，说法没了也留着。以前包一重发，原来那几句当成新说的、另起一行；一句话里抽出过两段、冻结的是后一段的，算出来的编号
正好是冻结那一行的，写账就报错停住，以后每一轮都停在那里。话都是编的。"""

from __future__ import annotations

import itertools

import pytest
from helpers import World
from test_relations_write import bank_extract, resent
from test_relcheck import BANK, NOTE, relation
from test_write import day_packet, deliver, write

from javmem.application.governance.review import freeze

TWICE = "我：X1 票据 10 月 5 日、10 月 20 日两回从海港银行转走。"
HELLO = "我：早上好。"


def twice_ended(window) -> dict[str, object]:  # noqa: ANN001
    """写着“两回”的一句：同一条关系两处“已结束”，日子不一样（L3 在一个窗口里把它给了两次）。别的照 bank_extract。"""
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        if "两回" in text:
            found += [relation(NOTE, "托管于", BANK, (line.ref, text), state="已结束", valid_to=day, time_precision="day")
                      for day in ("2026-10-05", "2026-10-20")]
    return {"entities": [NOTE, BANK], "facts": [], "relations": found or bank_extract(window)["relations"]}


def rows(world: World) -> list[tuple[object, ...]]:
    return [tuple(row) for row in world.rows(
        "SELECT relation_id, state, valid_from, valid_to, status, frozen, superseded_by, withdrawn_at FROM relations ORDER BY relation_id")]


def claims_on(world: World) -> dict[str, int]:
    return {row["relation_id"]: row["n"] for row in world.rows(
        "SELECT relation_id, count(*) AS n FROM relation_claims GROUP BY relation_id")}


def relation_until(world: World, day: str | None) -> str:
    (row,) = world.rows("SELECT relation_id FROM relations WHERE valid_to IS ?", day)
    return str(row["relation_id"])


@pytest.mark.parametrize("day", ["2026-10-05", "2026-10-20"])
@pytest.mark.parametrize("moved", [False, True], ids=["same-place", "moved"])
def test_a_packet_resent_behind_a_frozen_one_of_two_writes_and_changes_nothing(world: World, day: str, moved: bool) -> None:
    """一句话里抽出的两段，冻结哪一段都一样：包重发（原样的、那一句挪了位置的），照写，还是那两行。"""
    deliver(world, day_packet("2026-11-01", TWICE))
    write(world, twice_ended).close()
    freeze(world.settings, "prod", [relation_until(world, day)])
    before = [row[1:] for row in rows(world)]
    deliver(world, resent("2026-11-01", *([HELLO] if moved else []), TWICE))
    write(world, twice_ended).close()
    assert sorted(map(repr, (row[1:] for row in rows(world)))) == sorted(map(repr, before))
    if not moved:
        assert relation_until(world, day) == next(row[0] for row in rows(world) if row[5])  # 冻结的还是那一行
    assert sum(claims_on(world).values()) == 2 and len(claims_on(world)) == 2  # 冻结的那一行又有说法了
    assert world.packet_row("2026-11-01_2330_desk-bot", 2)["extraction"] == "done"  # type: ignore[index]


@pytest.mark.parametrize("frozen_state", ["active", "ended"])
def test_the_same_words_sent_again_change_nothing(world: World, frozen_state: str) -> None:
    """先说转走了、后来又放回去：冻结其中哪一段，两个包照原样重发、重写，账一字不差。"""
    words = {"2026-11-01": "我：X1 票据从海港银行转走了。", "2026-11-10": "我：X1 票据又放回海港银行了。"}
    deliver(world, *(day_packet(day, line) for day, line in words.items()))
    write(world, bank_extract).close()
    freeze(world.settings, "prod", [row["relation_id"] for row in world.rows("SELECT relation_id FROM relations WHERE state = ?", frozen_state)])
    before = rows(world), claims_on(world)
    for day, line in words.items():
        deliver(world, resent(day, line))
        write(world, bank_extract).close()
        assert (rows(world), claims_on(world)) == before


def test_other_words_at_the_same_place_do_not_take_the_frozen_row(world: World) -> None:
    """同一个位置换了一句话（编号一样、说的不一样）：不是它原来那几句，不挂上去，冻结的照自己的样子留着，等主人定。"""
    deliver(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"))
    write(world, bank_extract).close()
    (frozen,) = world.rows("SELECT relation_id FROM relations")
    freeze(world.settings, "prod", [frozen["relation_id"]])
    deliver(world, resent("2026-11-01", "我：X1 票据早就从海港银行转走了。"))
    write(world, bank_extract).close()
    (kept,) = world.rows("SELECT state, status FROM relations WHERE relation_id = ?", frozen["relation_id"])
    assert tuple(kept) == ("active", "verified") and frozen["relation_id"] not in claims_on(world)
    (other,) = world.rows("SELECT state, status, pending_reason FROM relations WHERE frozen = 0")
    assert tuple(other) == ("ended", "pending", "frozen_conflict")


def test_the_same_words_read_differently_do_not_take_the_frozen_row(world: World) -> None:
    """同一句话重抽成了“已结束”（冻结的那一行说的是生效）：话是它的，说的不是，不挂上去；冻结的照旧现行，等主人定。"""
    deliver(world, day_packet("2026-11-01", "我：X1 票据在海港银行。"))
    write(world, bank_extract).close()
    (frozen,) = world.rows("SELECT relation_id FROM relations")
    freeze(world.settings, "prod", [frozen["relation_id"]])
    deliver(world, resent("2026-11-01", "我：X1 票据在海港银行。"))
    write(world, lambda window: {**bank_extract(window), "relations": [
        {**one, "state": "已结束"} for one in bank_extract(window)["relations"]]}).close()  # type: ignore[union-attr]
    assert {(row[0] == frozen["relation_id"], row[1], row[4]) for row in rows(world)} == {(True, "active", "verified"), (False, "ended", "pending")}


def test_a_resend_read_with_other_days_still_writes(world: World) -> None:
    """冻结的是一句话里抽出的第二段，重发以后同一句的第二段抽成了另一天：不是它那一处，另取一个编号，照写。"""
    line = "我：X1 票据 10 月 5 日、10 月 20 日、10 月 27 日几回从海港银行转走。"

    def on(*days: str):  # noqa: ANN202
        return lambda window: {"entities": [NOTE, BANK], "facts": [], "relations": [
            relation(NOTE, "托管于", BANK, (one.ref, one.text.rstrip("。")), state="已结束", valid_to=day, time_precision="day")
            for one in window.targets if "几回" in one.text for day in days]}

    deliver(world, day_packet("2026-11-01", line))
    write(world, on("2026-10-05", "2026-10-20")).close()
    frozen = relation_until(world, "2026-10-20")
    freeze(world.settings, "prod", [frozen])
    deliver(world, resent("2026-11-01", line))
    write(world, on("2026-10-05", "2026-10-27")).close()
    assert {row[3]: row[0] == frozen for row in rows(world)} == {"2026-10-05": False, "2026-10-20": True, "2026-10-27": False}
    assert world.packet_row("2026-11-01_2330_desk-bot", 2)["extraction"] == "done"  # type: ignore[index]


def test_one_frozen_row_does_not_take_the_words_of_another(world: World) -> None:
    """一句话里抽出两处一样的“已结束”，两行都冻结了；包重发以后只抽出一处：它挂回其中一行，以后再重算还在那一行，不被另一行要走。"""
    line = "我：X1 票据两回从海港银行转走。"

    def ended(times: int):  # noqa: ANN202
        return lambda window: {"entities": [NOTE, BANK], "facts": [], "relations": [
            relation(NOTE, "托管于", BANK, (one.ref, one.text.rstrip("。")), state="已结束")
            for one in window.targets if "两回" in one.text for _ in range(times)] or bank_extract(window)["relations"]}

    deliver(world, day_packet("2026-11-01", line))
    write(world, ended(2)).close()
    freeze(world.settings, "prod", [row[0] for row in rows(world)])
    deliver(world, resent("2026-11-01", line))
    write(world, ended(1)).close()
    before = rows(world), claims_on(world)
    assert len(before[0]) == 2 and len(before[1]) == 1
    for day in ("2026-11-05", "2026-11-06"):  # 同一条关系又说了一句：整组重算
        deliver(world, day_packet(day, "我：X1 票据在海港银行。"))
        write(world, ended(1)).close()
        assert before[1].items() <= claims_on(world).items()


@pytest.mark.parametrize("words", ["10 月 5 日、10 月 20 日、10 月 27 日几回", "几回"], ids=["with-days", "no-days"])
def test_any_number_of_rows_can_want_the_same_id(world: World, words: str) -> None:
    """一句话里同一条关系抽出三处“已结束”（写了哪天的、没写的），冻结其中哪几处、包重发几回都写得进去，还是那三行。"""
    line = f"我：X1 票据 {words}从海港银行转走。"

    def thrice(window) -> dict[str, object]:  # noqa: ANN001
        return {"entities": [NOTE, BANK], "facts": [], "relations": [
            relation(NOTE, "托管于", BANK, (one.ref, one.text.rstrip("。")), state="已结束", valid_to=day, time_precision="day")
            for one in window.targets if "几回" in one.text for day in ("2026-10-05", "2026-10-20", "2026-10-27")]}

    deliver(world, day_packet("2026-11-01", line))
    write(world, thrice).close()
    three = [row[0] for row in rows(world)]
    assert len(three) == 3
    revision = 1
    for size in (1, 2, 3):
        for chosen in itertools.combinations(three, size):
            freeze(world.settings, "prod", list(chosen))
            before = rows(world)
            revision += 1
            deliver(world, resent("2026-11-01", line, revision=revision))
            write(world, thrice).close()
            assert rows(world) == before and len(claims_on(world)) == 3
            freeze(world.settings, "prod", list(chosen), frozen=False)
