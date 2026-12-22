"""定过的软变化（先停、不做了、改成别的），要改的旧的那一句撤回了：定过的跟着不算，和从没说过那句一样；解除撤回又照算，不重新问（D344）。

随机的、合并过实体的在 property/test_rule21_soft_rulings.py（只有放在哪一家的），这里管事实、几个人说过、还有更早的、整本重建，和说给主人
听的几处。例子都是编的。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import World
from test_his_ruling_holds import MAIL, asking, literal, said
from test_relations_soft_edges import rebuilt_world
from test_soft_answer_holds import KINDS, live, run
from test_write import write

from javmem.application.governance.audit import describe, packet_trail
from javmem.application.governance.review import decide, lapsed_line
from javmem.application.governance.withdraw import unwithdraw, withdraw
from javmem.application.operations.patrol import patrol_report
from javmem.interfaces.commands.cli import main

P1, P3, P5 = (f"2026-11-{day:02d}_2330_desk-bot" for day in (1, 3, 5))


def ruled(world: World, kind: str, first: str = "我：", who: str = "desk-bot：", *, model: bool = False) -> set[str]:
    """11 月 1 日说了原来的，5 日说得不干脆的，定了要改：回定完以后现在算数的。"""
    old, maybe, letter, after = KINDS[kind]
    run(world, said(1, f"{first}{old}"), said(5, f"{who}{maybe}"), model=letter if model else None)
    if not model:
        (row,) = world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL")
        decide(world.settings, "prod", row["review_id"], letter)
    assert live(world) == after and asking(world) == []
    return after


def restored(world: World, *packets: str) -> None:
    """解除撤回，重抽重写。"""
    unwithdraw(world.settings, "prod", list(packets))
    write_again(world)


def write_again(world: World) -> None:
    write(world, literal).close()


@pytest.mark.parametrize("model", [False, True], ids=["his", "the-models"])
@pytest.mark.parametrize("who", ["desk-bot：", MAIL], ids=["a-bot", "mail"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_the_ruling_goes_with_the_old_words_and_comes_back_with_them(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, who: str, model: bool
) -> None:
    first = "desk-bot：" if model and who == MAIL else "我："  # 主人自己说的，来信要改，模型不替他定，要问他（D322）
    after = ruled(world, kind, first, who, model=model)
    withdraw(world.settings, "prod", packets=[P1])
    never = rebuilt_world(tmp_path, monkeypatch, "never")
    run(never, said(5, f"{who}{KINDS[kind][1]}"))
    assert live(world) == live(never) and asking(world) == asking(never)
    restored(world, P1)
    assert live(world) == after and asking(world) == []


@pytest.mark.parametrize("kind", list(KINDS))
def test_the_ruling_stays_while_someone_else_said_it_too(world: World, kind: str) -> None:
    """原来的那句，Bot 早先也说过：主人那句撤回了，旧的那条还在，定过的照旧算。"""
    run(world, said(2, f"desk-bot：{KINDS[kind][0]}"))
    after = ruled(world, kind)
    withdraw(world.settings, "prod", packets=[P1])
    assert live(world) == after and asking(world) == []


@pytest.mark.parametrize("kind", ["a-new-date", "another-place"])
def test_something_said_even_earlier_is_asked_about_anew(world: World, kind: str) -> None:
    """再往前还有人说过第三个：撤回了中间那句，定过的不算了；说得不干脆的那一句这回要改的是更早的那个，重新问。解除撤回，问的那一条没了。"""
    earlier = "青柚那批瓷砖 12-01 到港。" if kind == "a-new-date" else "X1 票据在松岚证券。"
    run(world, said(1, f"我：{earlier}"), said(3, f"我：{KINDS[kind][0]}"), said(5, f"desk-bot：{KINDS[kind][1]}"))
    (row,) = world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL")
    decide(world.settings, "prod", row["review_id"], "D")
    withdraw(world.settings, "prod", packets=[P3])
    assert live(world) == {"12-01" if kind == "a-new-date" else "松岚证券 active"} and asking(world) == ["soft_change"]
    restored(world, P3)
    assert live(world) == KINDS[kind][3] and asking(world) == []


@pytest.mark.parametrize("kind", ["a-new-date", "another-place"])
def test_ruled_again_about_something_earlier(world: World, kind: str) -> None:
    """中间那句撤回以后，同一句不干脆的话对着更早的又定了一回（照旧）：照这一回算。再把中间那句放回来，对着它定的那一回又算数，不是照后定的算；
    也不说头一回“要改的那句没了”。"""
    earlier, then = ("青柚那批瓷砖 12-01 到港。", "12-01") if kind == "a-new-date" else ("X1 票据在松岚证券。", "松岚证券 active")
    run(world, said(1, f"我：{earlier}"), said(3, f"我：{KINDS[kind][0]}"), said(5, f"desk-bot：{KINDS[kind][1]}"))
    for choice, after in (("D", KINDS[kind][3]), ("A", {then})):
        (row,) = world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL")
        decide(world.settings, "prod", row["review_id"], choice)
        assert live(world) == after and asking(world) == []
        if choice == "D":
            withdraw(world.settings, "prod", packets=[P3])
    assert lapsed_line(world.ledger()) is not None
    restored(world, P3)
    assert live(world) == KINDS[kind][3] and asking(world) == [] and lapsed_line(world.ledger()) is None


@pytest.mark.parametrize("kind", ["a-new-date", "another-place"])
def test_said_again_after_the_hedge_does_not_keep_the_ruling(world: World, kind: str) -> None:
    """原来的后来主人又说了一遍：以前那句撤回了，说得不干脆的那一句以前没人说过原来的，定过的不算；后来那句照旧算他最后说的。"""
    ruled(world, kind)
    run(world, said(9, f"我：{KINDS[kind][0]}"))
    now = live(world)
    withdraw(world.settings, "prod", packets=[P1])
    assert live(world) == now == {"12-03" if kind == "a-new-date" else "海港银行 active"} and asking(world) == []


def test_it_is_said_where_he_looks(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """撤回时、待确认、巡检、留痕都说得出哪一条不算了、为什么；巡检不算要看的。解除撤回以后都不提了，留痕多一行。"""
    ruled(world, "over")
    assert lapsed_line(world.ledger()) is None
    capsys.readouterr()
    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    out = capsys.readouterr().out
    (number,) = [row["review_id"] for row in world.rows("SELECT review_id FROM review_queue")]
    assert f"定过的软变化 1 条，现在不算了：#{number}" in out
    assert main(["review", "--library", "prod"]) == 0
    out = capsys.readouterr().out
    assert "待确认 0 条" in out and f"#{number}（不做了，" in out and "那句话没了" in out
    report = patrol_report(world.settings)
    assert [note for note in report.notes if f"#{number}" in note] and not [item for item in report.items if "软变化" in item.message]
    conn = world.ledger()
    try:
        lines = [describe(row) for row in packet_trail(conn, P5)["audit"]]
    finally:
        conn.close()
    assert f"#{number} 不算了：要改的那句没了" in lines[-1]
    restored(world, P1)
    assert lapsed_line(world.ledger()) is None
    conn = world.ledger()
    try:
        assert "又算数了" in [describe(row) for row in packet_trail(conn, P5)["audit"]][-1]
    finally:
        conn.close()


def test_writing_again_leaves_no_more_traces(world: World) -> None:
    """撤回以后再写几回账，只有撤回那一回记了一行。"""
    ruled(world, "over")
    withdraw(world.settings, "prod", packets=[P1])
    run(world, said(9, "我：X1 票据的复印件放抽屉里了。"))
    write_again(world)
    assert world.rows("SELECT count(*) FROM audit_log WHERE check_kind = 'soft_change' AND trusted = 'lapsed'")[0][0] == 1


@pytest.mark.parametrize("kind", list(KINDS))
def test_a_rebuild_agrees_and_the_old_words_can_still_come_back(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """撤回以后整本重建：一样不算、不问。在新账本里解除撤回、原包再投一次，定过的又算数。"""
    after = ruled(world, kind)
    withdraw(world.settings, "prod", packets=[P1])
    withdrawals, decisions = tmp_path / "withdrawals.json", tmp_path / "decisions.json"
    assert main(["withdraw", "--library", "prod", "--export", str(withdrawals)]) == 0
    assert main(["review", "--library", "prod", "--export", str(decisions)]) == 0
    fresh = rebuilt_world(tmp_path, monkeypatch)
    assert main(["init"]) == 0 and main(["withdraw", "--library", "prod", "--import", str(withdrawals)]) == 0
    run(fresh, said(1, f"我：{KINDS[kind][0]}"), said(5, f"desk-bot：{KINDS[kind][1]}"))
    assert main(["review", "--library", "prod", "--import", str(decisions)]) in (0, 1)
    assert live(fresh) == live(world) and asking(fresh) == asking(world) == []
    unwithdraw(fresh.settings, "prod", [P1])
    run(fresh, said(1, f"我：{KINDS[kind][0]}"))
    assert live(fresh) == after and asking(fresh) == []
