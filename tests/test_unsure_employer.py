"""拿不准的“任职于”不拿来算这个人代表哪一家（H3.23 A7）：判断 C 拿不准、等主人看的，主人说留了才算。算上的话，他现行的“负责”会被
别人顶掉，或者早被顶掉的又回来。话都是编的，不调模型。"""

from __future__ import annotations

import pytest
from helpers import World
from test_relations_judge import judged
from test_relations_newold import LI, ORDER, ZHOU, responsible_extract
from test_relcheck import relation
from test_write import day_packet, deliver, write

from javmem.interfaces.commands.cli import main

LI_WORKS = day_packet("2026-11-01", "我：小李在海港银行。")
LI_LEADS = day_packet("2026-11-02", "我：小李负责越南那批。")
ZHOU_LEADS = day_packet("2026-11-05", "我：老周负责越南那批。")


def leads(world: World) -> set[str]:
    """现在谁负责越南那批。"""
    return {row["who"] for row in world.rows(
        "SELECT e.canonical_name AS who FROM relations AS r JOIN entities AS e ON e.entity_id = r.subject_entity_id"
        " WHERE r.relation_type = '负责' AND r.state != 'ended' AND r.status != 'pending' AND r.superseded_by IS NULL")}


def unsure(world: World, *packets: str) -> int:
    """再来几包，里面的关系判断 C 都拿不准：进待确认。返回那一条待确认的编号。"""
    deliver(world, *packets)
    write(world, responsible_extract, order=judged("llm_unsure")).close()
    (review,) = world.rows("SELECT review_id FROM review_queue WHERE decided_at IS NULL")
    return int(review["review_id"])


def test_an_unsure_second_employer_does_not_cost_him_his_duty(world: World) -> None:
    """小李在海港银行，老周是主人这边的，两家各有一个人跟同一张单子，都现行。一句拿不准的“小李在东岸证券”要是算上，小李有两家，
    看不出、当成主人这边，就被后来的老周顶掉了。"""
    deliver(world, LI_WORKS, LI_LEADS, ZHOU_LEADS)
    write(world, responsible_extract).close()
    assert leads(world) == {"李一舟", "周建宇"}
    unsure(world, day_packet("2026-11-06", "我：小李在东岸证券。"))
    assert leads(world) == {"李一舟", "周建宇"}


@pytest.mark.parametrize("decision, then", [(("--keep", "new"), {"李一舟", "周建宇"}), (("--drop",), {"周建宇"})])
def test_an_unsure_employer_counts_once_the_owner_says_so(world: World, decision: tuple[str, ...], then: set[str]) -> None:
    """两个人都看不出在哪家：后来的老周顶掉小李。一句拿不准的“小李在海港银行”先不算；主人说留，小李代表海港银行、重新分组，两个都现行；
    主人说不要，照旧。"""
    deliver(world, LI_LEADS, ZHOU_LEADS)
    write(world, responsible_extract).close()
    assert leads(world) == {"周建宇"}
    review = unsure(world, day_packet("2026-11-06", "我：小李在海港银行。"))
    assert leads(world) == {"周建宇"}
    assert main(["review", "--library", "prod", "--decide", str(review), *decision]) == 0
    assert leads(world) == then


def firm(name: str, mention: str | None = None) -> dict[str, str]:
    return {"key": f"c-{name}", "mention": mention or name, "name": name, "type": "公司或机构"}


def someone(name: str) -> dict[str, str]:
    return {"key": f"p-{name}", "mention": name, "name": name, "type": "人"}


def short_names(window) -> dict[str, object]:  # noqa: ANN001
    """“东岸就是某某，谁在那上班”：东岸记成那一家的叫法；“谁在东岸上班”：只写了东岸。“谁负责越南那批”照写。"""
    entities, found = {}, []
    for line in window.targets:
        text = line.text.rstrip("。")
        for name in ("陈启明", "许怀远", "王岳川", "李一舟"):
            if name not in text:
                continue
            one = entities.setdefault(name, someone(name))
            if "上班" in text:
                company = firm("东岸证券", "东岸") if "东岸就是东岸证券" in text else firm("东岸银行", "东岸") if "东岸就是东岸银行" in text else firm("东岸")
                entities[company["key"]] = company
                found.append(relation(one, "任职于", company, (line.ref, text)))
            if f"{name}负责越南那批" in text:
                entities["order"] = ORDER
                found.append(relation(one, "负责", ORDER, (line.ref, text)))
    return {"entities": list(entities.values()), "facts": [], "relations": found}


def test_a_company_name_that_fits_two_still_tells_the_sides_apart(world: World) -> None:
    """“东岸”对得上东岸证券、东岸银行两家：李一舟在哪家没认清，可他在外头那家上班是确定的，不是主人这边的人；他也负责越南那批，王岳川
    （主人这边）照旧现行。"""
    for day, line in (("2026-11-01", "我：东岸就是东岸证券，陈启明在那上班。"), ("2026-11-02", "我：东岸就是东岸银行，许怀远在那上班。"),
                      ("2026-11-03", "我：王岳川负责越南那批。"), ("2026-11-04", "我：李一舟在东岸上班。"), ("2026-11-05", "我：李一舟负责越南那批。")):
        deliver(world, day_packet(day, line))
        write(world, short_names).close()
    assert [row["kind"] for row in world.rows("SELECT kind FROM review_queue WHERE decided_at IS NULL")] == ["ambiguous_entity"]
    assert leads(world) == {"王岳川", "李一舟"}


def test_a_mail_about_another_employer_does_not_cost_him_his_duty(world: World) -> None:
    """主人说过小李在海港银行，小李、老周（主人这边）都负责越南那批，都现行。邮件随口一句“小李在东岸证券”：代表哪一家还照主人说的算。
    主人说他在海港的那一包撤回了：谁负责是主人说的（后来换成了老周），只有邮件说他在哪家，不拿来分边（D322）。"""
    deliver(world, LI_WORKS, LI_LEADS, ZHOU_LEADS)
    write(world, responsible_extract).close()
    mail = day_packet("2026-11-06", "desk-bot：[外部:邮件] 小李在东岸证券。")
    deliver(world, mail)
    write(world, responsible_extract).close()
    assert leads(world) == {"李一舟", "周建宇"}
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-01_2330_desk-bot"]) == 0
    assert leads(world) == {"周建宇"}


def test_mails_tell_the_sides_apart_when_the_owner_never_said_who_leads(world: World) -> None:
    """谁负责是 Bot 说的：邮件说小李在一家，两边各有一个人，都现行；邮件说了两家，看不出，当成主人这边，后来的老周顶掉他。"""
    deliver(world, day_packet("2026-11-02", "desk-bot：小李负责越南那批。"), day_packet("2026-11-05", "desk-bot：老周负责越南那批。"),
            day_packet("2026-11-06", "desk-bot：[外部:邮件] 小李在东岸证券。"))
    write(world, responsible_extract).close()
    assert leads(world) == {"李一舟", "周建宇"}
    deliver(world, day_packet("2026-11-08", "desk-bot：[外部:邮件] 小李在海港银行。"))
    write(world, responsible_extract).close()
    assert leads(world) == {"周建宇"}


@pytest.mark.parametrize("kept", [False, True], ids=["bot", "mail-the-owner-kept"])
def test_a_second_employer_that_is_not_just_a_mail_still_counts(world: World, kept: bool) -> None:
    """Bot 自己说他在另一家，或者邮件说的那一家判断 C 拿不准、主人说有这回事：是真有两家，看不出代表谁，照旧当成主人这边。"""
    deliver(world, LI_WORKS, LI_LEADS, ZHOU_LEADS)
    write(world, responsible_extract).close()
    if kept:
        review = unsure(world, day_packet("2026-11-06", "desk-bot：[外部:邮件] 小李在东岸证券。"))
        assert leads(world) == {"李一舟", "周建宇"}
        assert main(["review", "--library", "prod", "--decide", str(review), "--keep", "new"]) == 0
    else:
        deliver(world, day_packet("2026-11-06", "desk-bot：小李在东岸证券。"))
        write(world, responsible_extract).close()
    assert leads(world) == {"周建宇"}


def test_the_order_the_packets_arrive_in_does_not_matter(world: World) -> None:
    """拿不准的那一句先到、负责的后到，也一样不算。"""
    unsure(world, LI_WORKS)
    deliver(world, LI_LEADS, ZHOU_LEADS)
    write(world, responsible_extract).close()
    assert leads(world) == {"周建宇"}


def test_a_correction_about_a_duty_ignores_an_unsure_employer(world: World) -> None:
    """主人紧接着纠正 Bot 说错的“谁负责”时，认“同一组”（R05）也看他代表哪一家：拿不准的任职于一样不算。"""
    def extract(window):  # noqa: ANN001, ANN202
        found = responsible_extract(window)
        for line in window.targets:
            if "不是小李" in line.text:
                phrase = line.text.rstrip("。")
                found["relations"] = [relation(LI, "负责", ORDER, (line.ref, phrase), state="已结束"),
                                      relation(ZHOU, "负责", ORDER, (line.ref, phrase))]
        return found

    unsure(world, LI_WORKS)
    deliver(world, day_packet("2026-11-05", "desk-bot：小李负责越南那批。", "我：不对，不是小李，是老周在跟。"))
    write(world, extract).close()
    assert leads(world) == {"周建宇"}
