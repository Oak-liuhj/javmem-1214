"""谁负责，主人说过、点过的：外部内容一句“他在哪家”（邮件的签名），不能把他换掉的人弄回来，也不能让他否过的人自己现行（D322 的复核，中3）。

同一样东西，主人这边、对方那边可以各有一个人负责（D118），看人在哪家做事来分。以前这一家哪怕只是签名里写的也拿来分：他说换成李知远，后来
一封邮件的签名写着“李知远，东岸证券”，李知远就算对方那边的，换掉的王岳川又变回现行，不问。例子都是编的。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import World
from test_owner_words_decided import AT, MAIL, answer, holds, rebuilt, run
from test_owner_words_relations import open_pairs, rows
from test_relations_newold import ORDER
from test_relcheck import relation
from test_write import day_packet, deliver, write

from javmem.application.governance.review import freeze

SIGNED = "desk-bot：[外部:邮件] 签名里写着，"
WHAT = str(ORDER["name"])
WANG, LI = "王岳川", "李知远"


def said(day: int, line: str) -> str:
    return day_packet(f"2026-11-{day:02d}", line)


def test_a_signature_does_not_bring_back_whom_he_replaced(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    packets = [said(1, f"我：{WANG}负责越南那批。"), said(5, f"我：{LI}负责越南那批。"), said(20, f"{SIGNED}{LI}在东岸证券。")]
    run(world, *packets)
    assert holds(world, WHAT) == {WANG: "结束", LI: "现行"} and open_pairs(world) == []
    assert holds(rebuilt(world, tmp_path, monkeypatch, *packets), WHAT) == {WANG: "结束", LI: "现行"}


@pytest.mark.parametrize(("choice", "after"), [("new", {WANG: "结束", LI: "现行"}), ("frozen", {WANG: "现行", LI: "结束"}), ("both", {WANG: "现行", LI: "现行"})])
def test_a_signature_does_not_undo_what_he_clicked(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str, after: dict[str, str]
) -> None:
    """邮件说换成李知远，他点过了；后来才看到签名里他在哪家，邮件又说一遍：照他点的，不再问。"""
    packets = [said(1, f"我：{WANG}负责越南那批。"), said(5, f"{MAIL}{LI}负责越南那批。")]
    run(world, *packets)
    answer(world, WANG, choice, AT)
    for later in (said(20, f"{SIGNED}{LI}在东岸证券。"), said(25, f"{MAIL}{LI}负责越南那批。")):
        run(world, later)
        packets.append(later)
        assert holds(world, WHAT) == after and open_pairs(world) == []
    assert holds(rebuilt(world, tmp_path, monkeypatch, *packets), WHAT) == after


@pytest.mark.parametrize("who", [MAIL, "desk-bot："], ids=["a-mail", "the-bot"])
def test_what_he_took_over_a_frozen_one_is_not_undone_either(world: World, who: str) -> None:
    """王岳川是 Bot 说的、他冻结着；邮件（Bot）说是李知远，他点了用新的。谁负责他没亲口说过，点过的一样算：签名不能把王岳川弄回来。"""
    run(world, said(1, f"desk-bot：{WANG}负责越南那批。"))
    freeze(world.settings, "prod", [row["relation_id"] for row in rows(world)])
    run(world, said(5, f"{who}{LI}负责越南那批。"))
    answer(world, WANG, "new", AT)
    assert holds(world, WHAT) == {WANG: "结束", LI: "现行"}
    run(world, said(20, f"{SIGNED}{LI}在东岸证券。"))
    assert holds(world, WHAT) == {WANG: "结束", LI: "现行"} and open_pairs(world) == []


def test_the_bot_naming_the_old_one_again_does_not_put_him_back(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """邮件 3 日说换成李知远，他 6 日点过了：Bot 4 日说过还是王岳川（那一包后来才到），账不动；点完以后 Bot 又说，先问他。中间看到签名里李知远在哪家
    也一样。"""
    packets = {1: said(1, f"我：{WANG}负责越南那批。"), 3: said(3, f"{MAIL}{LI}负责越南那批。")}
    run(world, *packets.values())
    answer(world, WANG, "new", AT)
    for day, line, wang in ((4, f"desk-bot：{WANG}负责越南那批。", "结束"), (8, f"{SIGNED}{LI}在东岸证券。", "结束"), (12, f"desk-bot：{WANG}负责越南那批。", "等着")):
        packets[day] = said(day, line)
        run(world, packets[day])
        assert holds(world, WHAT) == {WANG: wang, LI: "现行"}
    fresh = rebuilt(world, tmp_path, monkeypatch, *(packets[day] for day in sorted(packets)))
    assert holds(fresh, WHAT) == {WANG: "等着", LI: "现行"}


def test_a_signature_first_still_leaves_the_choice_to_him(world: World) -> None:
    """先看到签名，后来邮件说是李知远负责：跟他说的王岳川对不上，先问；以前算成“对方那边的人”，直接两个都现行。"""
    run(world, said(1, f"{SIGNED}{LI}在东岸证券。"), said(2, f"我：{WANG}负责越南那批。"), said(5, f"{MAIL}{LI}负责越南那批。"))
    assert holds(world, WHAT) == {WANG: "现行", LI: "等着"} and open_pairs(world) == [(WHAT, WHAT)]


@pytest.mark.parametrize("who", ["我：", "desk-bot："])
def test_where_he_or_the_bot_says_someone_works_still_counts(world: World, who: str) -> None:
    """李知远在哪家是主人、Bot 说的：两边各有一个人负责，都现行，照旧（D118）。"""
    run(world, said(1, f"我：{WANG}负责越南那批。"), said(3, f"{who}{LI}在东岸证券。"), said(5, f"{MAIL}{LI}负责越南那批。"))
    assert holds(world, WHAT) == {WANG: "现行", LI: "现行"} and open_pairs(world) == []


def test_without_his_words_signatures_still_tell_the_sides_apart(world: World) -> None:
    """谁负责他一句没说过的：照旧拿签名分两边。"""
    run(world, said(1, f"desk-bot：{WANG}负责越南那批。"), said(3, f"{SIGNED}{LI}在东岸证券。"), said(5, f"desk-bot：{LI}负责越南那批。"))
    assert holds(world, WHAT) == {WANG: "现行", LI: "现行"}


def test_his_words_about_one_side_leave_the_other_side_alone(world: World) -> None:
    """他说过的是海港那边谁负责；主人这边的王岳川是 Bot 说的：签名里在东岸的李知远，照旧另算一边，不顶掉王岳川（和以前一样）。"""
    run(world, said(1, "我：钱若水在海港银行。"), said(2, "我：钱若水负责越南那批。"), said(3, f"desk-bot：{WANG}负责越南那批。"),
        said(4, f"{SIGNED}{LI}在东岸证券。"), said(5, f"{MAIL}{LI}负责越南那批。"))
    assert holds(world, WHAT) == {"钱若水": "现行", WANG: "现行", LI: "现行"} and open_pairs(world) == []


def test_a_mail_about_departments_does_not_merge_two_sides(world: World) -> None:
    """他说王岳川在海港、李知远在投行部，两边各管各的；邮件里一句“投行部归海港银行”，不能把他说的两个人并成一边、顶掉一个。"""
    from test_owner_words_decided import BANKS, PEOPLE

    unit = {"key": "e77", "mention": "海港投行部", "name": "海港投行部", "type": "公司或机构"}
    bank = next(one for one in BANKS if one["name"] == "海港银行")
    wang, li = (next(one for one in PEOPLE if one["name"] == name) for name in (WANG, LI))

    def extract(window) -> dict[str, object]:  # noqa: ANN001
        found = []
        for line in window.targets:
            text = line.text.rstrip("。")
            found += [relation(one, "负责", ORDER, (line.ref, text)) for one in (wang, li) if f"{one['name']}负责" in text]
            found += [relation(one, "任职于", where, (line.ref, text)) for one, where in ((wang, bank), (li, unit))
                      if f"{one['name']}在{where['name']}" in text]
            found += [relation(unit, "隶属于", bank, (line.ref, text))] if "归海港银行" in text else []
        return {"entities": [wang, li, bank, unit, ORDER], "facts": [], "relations": found}

    for day, line in ((1, f"我：{WANG}在海港银行。"), (2, f"我：{LI}在海港投行部。"), (3, f"我：{WANG}负责越南那批。"), (4, f"我：{LI}负责越南那批。"),
                      (9, f"{SIGNED}海港投行部归海港银行。")):
        deliver(world, said(day, line))
        write(world, extract).close()
    assert holds(world, WHAT) == {WANG: "现行", LI: "现行"}
