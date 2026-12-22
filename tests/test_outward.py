"""明说才放（D387 ①，javmem.application.governance.outward）：话题里格的话，主人或这个话题的管理人明说了，才抄一份到外格。

包、人名、话都是编的（管理人“林管理”“赵管理”，同事“王同事”），员工编号这一层在 Wake 打包程序里（认上了才写名单上的名字，
认不上的同名加“（不是管理人）”），这里照它写出来的样子造包。模型、向量都不调。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from helpers import ACCESS_YAML, SHANGHAI, SOURCES_YAML, World, build_packet
from test_write import l3_fact, write

from javmem.application.governance import outward
from javmem.application.governance import share as sharing
from javmem.application.governance.decisions import export_decisions, import_decisions
from javmem.application.intake.intake import run_intake
from javmem.application.operations.patrol import acknowledge, patrol_report
from javmem.application.query.raw_search import raw_search
from javmem.domain.extraction.window import Window
from javmem.domain.intake.sources import load_registry
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError, Settings

DAY = "2026-12-18"
NOON = datetime(2026, 12, 18, 12, 0, tzinfo=SHANGHAI)
MANAGER = "林管理"  # Lark 的管理人
WREN_MANAGER = "赵管理"  # Wren 的管理人
RENT = "三楼租金每月五万元。"
KEYS = "钥匙在前台，下班前还回来。"


def chat(source: str, *lines: tuple[str, str], domain: str, packet_id: str | None = None, **fields: object) -> str:
    """一个对话包：lines 每个是 (时:分, “说话人：话”)，日子是 DAY。"""
    first, last = lines[0][0], lines[-1][0]
    body = f"## 原话 · {DAY} {first}–{last}\n" + "".join(f"- [{clock}] {line}\n" for clock, line in lines)
    stamp = f"{DAY}_{last.replace(':', '')}"
    return build_packet(source, stamp, body=body, packet_id=packet_id, created_at=f"{DAY}T{last}:30+08:00",
                        covers_from=f"{DAY}T00:00:00+08:00", covers_to=f"{DAY}T{last}:00+08:00", domain=domain,
                        kind="adhoc", **fields)


def readback(source: str, code: str, group: str, *pieces: str) -> str:
    return f"{source}：【待放出 {code}】放到：{group}｜原话：{''.join(pieces)}｜要放就回：确认放出 {code}"


def undo_readback(source: str, code: str, number: int) -> str:
    return f"{source}：【待撤回 {code}】放出 #{number}｜原话：……｜要撤就回：确认撤回 {code}"


@pytest.fixture
def world(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """两个话题：Lark（里格 lark、外格 lark-group），Wren（wren、wren-group）。Wake 打包进 waker-*，Grok 进
    grok-*，总管 grok-kite；放出来源 outward-lark、outward-wren。身份加一个只看 lark-group 的对外机器人。"""
    sources = yaml.safe_load(SOURCES_YAML)
    sources["domains"] = [*sources["domains"], "lark", "lark-group", "wren", "wren-group"]
    chat_source = {"framework": "demo-chat", "env": "prod", "channel": "chat", "may_carry": []}
    for name, zone in (("waker-lark", "lark"), ("waker-lark-group", "lark-group"), ("grok-lark", "lark"),
                       ("grok-kite", "business"), ("waker-wren", "wren")):
        sources["sources"][name] = {**chat_source, "default_domain": [zone]}
    sources["sources"]["waker-lark"]["may_carry"] = ["payroll"]
    for name, zone in (("outward-lark", "lark-group"), ("outward-wren", "wren-group")):
        sources["sources"][name] = {**chat_source, "framework": "javmem", "default_domain": [zone], "outward": True}
    access = yaml.safe_load(ACCESS_YAML)
    # 对外的机器人只看这个群的外格；主人亲自放出去的 private 那几句带 from-private，要看得到就在身份里写上它（D424）
    access["identities"]["lark-group-bot"] = {"env": "prod", "partitions": ["lark-group"], "sensitive": ["from-private"]}
    plan = {
        "notify_dir": str(tmp_path / "outbox"),
        "anywhere_sources": ["grok-kite"],
        "weak_sources": ["grok-lark", "grok-kite"],
        "topics": {
            "lark": {"names": ["Lark", "云雀"], "inner": ["lark"], "source": "outward-lark",
                         "owner_sources": ["grok-lark", "waker-lark"], "managers": [MANAGER],
                         "manager_sources": ["waker-lark"]},
            "wren": {"names": ["Wren"], "inner": ["wren"], "source": "outward-wren", "owner_sources": ["waker-wren"],
                     "managers": [WREN_MANAGER], "manager_sources": ["waker-wren"]},
        },
    }
    for name, content in (("sources.yaml", sources), ("access.yaml", access), ("outward.yaml", plan)):
        (tmp_path / name).write_text(yaml.safe_dump(content, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(tmp_path / "sources.yaml"))
    monkeypatch.setenv("JAVMEM_ACCESS_FILE", str(tmp_path / "access.yaml"))
    monkeypatch.setenv("JAVMEM_OUTWARD_FILE", str(tmp_path / "outward.yaml"))
    return World(data_dir.resolve(), Settings.from_env()).at(NOON)


def feed(world: World, source: str, *packets: str) -> None:
    for packet in packets:
        world.drop(f"inbox/{source}", packet)
    world.intake()


def scan(world: World) -> outward.ScanReport:
    return outward.scan(world.settings, "prod")


def seen_outside(world: World, text: str) -> bool:
    answer = raw_search({"query": text}, settings=world.as_caller("lark-group-bot").settings)
    return answer["result"] != "none" and any(text in str(item.get("content")) for item in answer.get("items", []))


def releases(world: World) -> list[dict[str, object]]:
    return outward.list_releases(world.settings, "prod")


def notices(tmp_path: Path) -> list[dict[str, object]]:
    folder = tmp_path / "outbox"
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))] if folder.is_dir() else []


def manager_said(world: World, *extra: tuple[str, str]) -> None:
    """管理人上午在他跟 Lark 机器人的私聊里说了租金、钥匙（进里格）。"""
    feed(world, "waker-lark", chat("waker-lark", ("09:00", f"{MANAGER}：{RENT}"), ("09:01", f"{MANAGER}：{KEYS}"),
                                       ("09:02", "waker-lark：记下了。"), *extra, domain="[lark]",
                                       packet_id=f"{DAY}_0902_waker-lark"))


def manager_confirms(world: World, code: str = "4821", *pieces: str, group: str = "Lark 群", gap: int = 1,
                     who: str = MANAGER, answer: str | None = None, source: str = "waker-lark") -> None:
    """管理人（或者 who）在私聊里叫机器人放，机器人读回，他回确认。"""
    said = pieces or (RENT,)
    late = f"10:{gap:02d}"
    feed(world, source, chat(source, ("09:58", f"{who}：把租金那句放到群里。"), ("10:00", readback(source, code, group, *said)),
                             (late, f"{who}：{answer or f'确认放出 {code}'}"), domain="[lark]" if "lark" in source else "[wren]"))


# ---------- 放 ----------


def test_manager_releases_own_words_to_the_group(world: World, tmp_path: Path) -> None:
    manager_said(world)
    assert not seen_outside(world, "三楼租金")  # 里格的话，对外的机器人查不到
    manager_confirms(world)
    report = scan(world)
    assert report.released == [1] and not report.refused and report.notices == 1
    (row,) = releases(world)
    assert row["state"] == "active" and row["by_role"] == "manager" and row["by_name"] == MANAGER
    assert row["zone"] == "lark-group" and row["content"] == [RENT] and not row["weak"]
    assert row["origin_refs"] == [f"{DAY}_0902_waker-lark#1.1.1@1"]  # 来处只记在清单里（带第几版，复审 5-4）
    packet = world.packet_row(str(row["packet_id"]))
    assert packet is not None and packet["source"] == "outward-lark"
    assert json.loads(packet["partitions"]) == ["lark-group"] and json.loads(packet["sensitive"]) == []
    assert packet["extraction"] == "queued"  # 照常抽（D415 ⑤）
    (said,) = world.rows("SELECT text, speaker, speaker_role FROM raw_sentences WHERE packet_id = ?", row["packet_id"])
    assert (said["text"], said["speaker"], said["speaker_role"]) == (RENT, MANAGER, "other")
    archived = (world.data / str(packet["archive_path"])).read_text(encoding="utf-8")
    assert "waker-lark" not in archived and "0902" not in archived  # 对外那一份不写原来在哪
    assert seen_outside(world, "三楼租金")
    assert not seen_outside(world, "钥匙在前台")  # 没放的那句照旧在里面
    (notice,) = notices(tmp_path)
    assert notice["state"] == "active" and "放出 #1 到 Lark 群" in str(notice["text"])
    assert f"{MANAGER}确认的" in str(notice["text"]) and RENT in str(notice["text"])
    again = scan(world)  # 同一句确认不处理两回
    assert again.released == [] and again.refused == [] and again.notices == 0
    assert [tuple(one) for one in world.rows("SELECT kind, result FROM outward_events")] == [("release", "done")]


def test_inner_original_is_untouched_and_does_not_follow(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    before = [tuple(one) for one in world.rows("SELECT sentence_id, text, withdrawn_at FROM raw_sentences WHERE packet_id = ?",
                                                 f"{DAY}_0902_waker-lark")]
    assert all(one[2] is None for one in before)
    from javmem.application.governance.withdraw import withdraw

    withdraw(world.settings, "prod", packets=[f"{DAY}_0902_waker-lark"])  # 里面撤了，外面不跟（D387）
    scan(world)
    assert releases(world)[0]["state"] == "active" and seen_outside(world, "三楼租金")


def test_several_sentences_go_out_together(world: World) -> None:
    manager_said(world)
    manager_confirms(world, "4821", RENT, KEYS)
    assert scan(world).released == [1]
    (row,) = releases(world)
    assert row["content"] == [RENT, KEYS]
    texts = [one["text"] for one in world.rows("SELECT text FROM raw_sentences WHERE packet_id = ? ORDER BY seq", row["packet_id"])]
    assert texts == [RENT, KEYS]


def test_owner_releases_from_grok_and_patrol_reports_it(world: World, tmp_path: Path) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：楼下停车场周六关门这事放到云雀群。"),
                                      ("10:01", readback("grok-lark", "7310", "云雀群", "停车场周六关门。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    report = scan(world)
    assert report.released == [1]
    (row,) = releases(world)
    assert row["by_role"] == "owner" and row["weak"] == 1 and row["content"] == ["停车场周六关门。"]
    (said,) = world.rows("SELECT speaker, speaker_role FROM raw_sentences WHERE packet_id = ?", row["packet_id"])
    assert (said["speaker"], said["speaker_role"]) == ("我", "owner")
    assert "你确认的，在 Grok 上确认的" in str(notices(tmp_path)[0]["text"])
    patrol = patrol_report(world.settings)
    (weak,) = [item for item in patrol.items if item.kind == "outward_weak"]
    assert weak.stats == {"outward": 1, "state": "active"} and "--undo 1" in weak.message
    assert any("明说才放：最近" in note and "放出 1 条" in note and "lark-group 1 条" in note for note in patrol.notes)


def test_grok_needs_quiet_between_readback_and_confirm(world: World) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "停车场周六关门。")),
                                      ("10:02", "我：等一下"), ("10:03", "我：确认放出 7310"), domain="[lark]"))
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["readback_not_theirs"]


def test_owner_from_kite_may_name_any_group_but_not_from_a_topic_bot(world: World) -> None:
    feed(world, "grok-kite", chat("grok-kite", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-kite", "1001", "Wren 群", "下周一开会。")),
                                        ("10:02", "我：确认放出 1001"), domain="[business]"))
    feed(world, "grok-lark", chat("grok-lark", ("10:10", "我：这句放到 Wren 群。"), ("10:11", readback("grok-lark", "1002", "Wren 群", "下周二开会。")),
                                      ("10:12", "我：确认放出 1002"), domain="[lark]"))
    report = scan(world)
    assert report.released == [1] and [one["reason"] for one in report.refused] == ["not_this_topic"]
    assert releases(world)[0]["zone"] == "wren-group"


# ---------- 不是本人、不是自己说的、不在这儿说的 ----------


def test_manager_cannot_release_words_he_did_not_say(world: World) -> None:
    manager_said(world)
    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：明年租金涨一成。"), domain="[lark]"))
    manager_confirms(world, "4821", "明年租金涨一成。")  # 主人说的，管理人放不了
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["not_own_words"]
    manager_confirms(world, "4822", RENT, "明年租金涨一成。", gap=5)  # 差一句整单不放
    assert [one["reason"] for one in scan(world).refused] == ["not_own_words"]
    assert releases(world) == []


def test_partial_sentence_is_not_own_words(world: World) -> None:
    manager_said(world)
    manager_confirms(world, "4821", "三楼租金每月五万元")  # 少了句号照样认
    assert scan(world).released == [1]
    manager_confirms(world, "4822", "钥匙在前台。", gap=5)  # 半句不算
    assert [one["reason"] for one in scan(world).refused] == ["not_own_words"]


def test_others_cannot_confirm(world: World) -> None:
    manager_said(world)
    manager_confirms(world, who="王同事")  # 同事私聊也进这个目录
    manager_confirms(world, "4822", who=f"{MANAGER}（不是管理人）", gap=5)  # 打包认不上员工编号的同名
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["not_allowed_person"] * 2
    (stranger,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_stranger"]
    assert stranger.count == 2 and stranger.stats == {"sources": ["waker-lark"]}


def test_manager_in_the_group_or_other_topic_does_not_count(world: World) -> None:
    manager_said(world)
    manager_confirms(world, source="waker-lark-group")  # 群里说的：不是能说的地方，看都不看
    manager_confirms(world, "4822", group="Wren 群", gap=5)  # 管理人只能放自己话题的群
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["not_this_topic"]
    assert world.rows("SELECT count(*) AS n FROM outward_events")[0]["n"] == 1


def test_wren_manager_cannot_release_in_lark(world: World) -> None:
    manager_said(world)
    manager_confirms(world, who=WREN_MANAGER)
    assert [one["reason"] for one in scan(world).refused] == ["not_allowed_person"]


# ---------- 读回和确认怎么配 ----------


def test_confirm_pairs_only_with_its_own_code_in_a_mixed_folder(world: World) -> None:
    """Wake 一个目录里几个人的私聊交错打进一个包：管理人的确认只配他自己叫放、紧挨着的那一条读回。"""
    manager_said(world)
    feed(world, "waker-lark", chat("waker-lark", ("09:59", f"{MANAGER}：租金那句放群里。"),
                                       ("10:00", readback("waker-lark", "4821", "Lark 群", RENT)),
                                       ("10:01", f"{MANAGER}：确认放出 4821"), domain="[lark]"))
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == [RENT]


def test_confirm_cannot_take_someone_elses_readback(world: World) -> None:
    """同事让机器人吐了一条读回（编的话），管理人自己那条读回没进包：他的确认配不到同事那条上，什么都不放。"""
    manager_said(world)
    feed(world, "waker-lark", chat("waker-lark", ("09:59", "王同事：帮我把这句放群里。"),
                                       ("10:00", readback("waker-lark", "4821", "Lark 群", "明天全楼停水。")),
                                       ("10:01", f"{MANAGER}：确认放出 4821"), domain="[lark]"))
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["readback_not_theirs"]
    assert not seen_outside(world, "全楼停水")


def test_someone_flooding_readbacks_cannot_block_the_manager(world: World) -> None:
    """同事一遍遍让机器人吐带同一个记号的读回：都不是对着管理人的，管理人自己那条照样配得上、放得出去。"""
    manager_said(world)
    flood = [line for minute in range(40, 50, 2) for line in (
        (f"09:{minute:02d}", "王同事：帮我放。"),
        (f"09:{minute + 1:02d}", readback("waker-lark", "4821", "Lark 群", "明天全楼停水。")))]
    feed(world, "waker-lark", chat("waker-lark", *flood, ("09:59", f"{MANAGER}：租金那句放群里。"),
                                       ("10:00", readback("waker-lark", "4821", "Lark 群", RENT)),
                                       ("10:01", f"{MANAGER}：确认放出 4821"), domain="[lark]"))
    report = scan(world)
    assert report.released == [1] and report.refused == []
    assert releases(world)[0]["content"] == [RENT] and not seen_outside(world, "全楼停水")


def test_someone_speaking_between_readback_and_confirm_means_say_it_again(world: World) -> None:
    """读回和确认中间别人说了话（同一个目录里交错进来的）：配不上，要重新读回、确认（这是甲的代价）。"""
    manager_said(world)
    feed(world, "waker-lark", chat("waker-lark", ("09:59", f"{MANAGER}：租金那句放群里。"),
                                       ("10:00", readback("waker-lark", "4821", "Lark 群", RENT)),
                                       ("10:00", "王同事：你好。"), ("10:01", f"{MANAGER}：确认放出 4821"), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["readback_not_theirs"]


def test_readback_and_confirm_in_two_packets_do_not_pair(world: World) -> None:
    manager_said(world)
    feed(world, "waker-lark", chat("waker-lark", ("09:59", f"{MANAGER}：租金那句放群里。"),
                                       ("10:00", readback("waker-lark", "4821", "Lark 群", RENT)), domain="[lark]"))
    feed(world, "waker-lark", chat("waker-lark", ("10:01", f"{MANAGER}：确认放出 4821"), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["readback_not_theirs"]


def test_wrong_code_late_confirm_and_twin_codes_are_refused(world: World) -> None:
    manager_said(world)
    manager_confirms(world, "4821", answer="确认放出 9999")
    manager_confirms(world, "4822", gap=31)  # 隔了 31 分钟
    feed(world, "waker-lark", chat("waker-lark", ("10:59", f"{MANAGER}：放两句。"),
                                       ("11:00", readback("waker-lark", "5555", "Lark 群", RENT)),
                                       ("11:01", readback("waker-lark", "5555", "Lark 群", KEYS)),
                                       ("11:02", f"{MANAGER}：确认放出 5555"), domain="[lark]"))
    report = scan(world)
    assert report.released == []
    assert [one["reason"] for one in report.refused] == ["no_readback", "no_readback", "readback_ambiguous"]


def test_confirm_must_be_alone_and_exact(world: World) -> None:
    manager_said(world)
    manager_confirms(world, answer="确认放出 4821，谢谢")
    feed(world, "waker-lark", chat("waker-lark", ("11:00", f"{MANAGER}：我想问问确认放出是什么意思"), domain="[lark]"))
    report = scan(world)
    assert [one["reason"] for one in report.refused] == ["confirm_not_exact"]  # 顺带提到的不算确认，也不记
    manager_confirms(world, "4822", answer="确认放出 ４８２２。", gap=6)  # 全角数字、带句号照认
    assert scan(world).released == [1]


def test_confirm_before_readback_does_not_count(world: World) -> None:
    manager_said(world)
    feed(world, "waker-lark", chat("waker-lark", ("10:00", f"{MANAGER}：确认放出 4821"),
                                       ("10:00", readback("waker-lark", "4821", "Lark 群", RENT)), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["no_readback"]


def test_unknown_group_and_unreadable_readback(world: World) -> None:
    manager_said(world)
    manager_confirms(world, group="隔壁群")
    feed(world, "waker-lark", chat("waker-lark", ("10:19", f"{MANAGER}：再放一句。"),
                                       ("10:20", "waker-lark：【待放出 4823】放到 Lark 群，原话照上面"),
                                       ("10:21", f"{MANAGER}：确认放出 4823"), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["unknown_group", "readback_unreadable"]


def test_too_long_and_already_out(world: World) -> None:
    manager_said(world)
    manager_confirms(world, "4821", *(["好。"] * 11))
    manager_confirms(world, "4822", gap=5)
    manager_confirms(world, "4823", gap=9)
    report = scan(world)
    assert report.released == [1] and [one["reason"] for one in report.refused] == ["too_long", "already_out"]


def test_old_confirmations_are_left_alone(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    later = world.at(NOON + timedelta(days=4))  # 机器关了好几天：确认说了三天以上的不翻
    assert scan(later).released == [] and later.rows("SELECT count(*) AS n FROM outward_events")[0]["n"] == 0


# ---------- 敏感 ----------


def test_manager_sensitive_waits_for_the_owner(world: World, tmp_path: Path) -> None:
    """带标记的、扫到号码的、出自 private 的：管理人放的不拒，记成等主人再确认；管理人自己再确认不算（D415 ⑥，D423）。"""
    feed(world, "waker-lark", chat("waker-lark", ("09:00", f"{MANAGER}：工资下月五号发。"), domain="[lark]",
                                       sensitive="[payroll]", packet_id=f"{DAY}_0900_waker-lark"))
    feed(world, "waker-lark", chat("waker-lark", ("09:05", f"{MANAGER}：有事打 13800138000 找我。"), domain="[lark]",
                                       packet_id=f"{DAY}_0905_waker-lark"))
    feed(world, "waker-lark", chat("waker-lark", ("09:10", f"{MANAGER}：地下室备用钥匙压在花盆底下。"), domain="[lark]",
                                       privacy="private", packet_id=f"{DAY}_0910_waker-lark"))
    manager_confirms(world, "4821", "工资下月五号发。")
    manager_confirms(world, "4822", "有事打 13800138000 找我。", gap=5)
    manager_confirms(world, "4823", "地下室备用钥匙压在花盆底下。", gap=9)
    report = scan(world)
    assert report.released == [] and report.refused == [] and report.held == [1, 2, 3]
    rows = releases(world)
    assert [row["state"] for row in rows] == ["held"] * 3 and {row["by_name"] for row in rows} == {MANAGER}
    assert rows[0]["sensitive"] == ["payroll"] and rows[2]["sensitive"] == ["private"]
    assert rows[1]["sensitive"] and all(str(one).startswith("扫到:") for one in rows[1]["sensitive"])
    assert all(row["packet_id"] is None for row in rows)
    assert not any(seen_outside(world, text) for text in ("工资下月", "13800138000", "花盆底下"))
    held = [one for one in notices(tmp_path) if one["state"] == "held"]
    assert len(held) == 3 and all(f"{MANAGER}确认的" in str(one["text"]) for one in held)
    assert "不上云" in str(held[2]["text"]) and "云上的模型" in str(held[2]["text"]) and "不上云" not in str(held[0]["text"])
    feed(world, "waker-lark", chat("waker-lark", ("10:30", f"{MANAGER}：确认放出敏感 #1"), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["not_owner"]  # 管理人自己永远放不了
    assert releases(world)[0]["state"] == "held" and not seen_outside(world, "工资下月")
    feed(world, "waker-lark", chat("waker-lark", ("10:40", "我：确认放出敏感 #1"), domain="[lark]"))
    assert scan(world).released == [1]
    assert main(["outward", "--library", "prod", "--approve", "3"]) == 0
    rows = releases(world)
    assert [row["state"] for row in rows] == ["active", "held", "active"]
    assert seen_outside(world, "工资下月") and seen_outside(world, "花盆底下") and not seen_outside(world, "13800138000")
    packet = world.packet_row(str(rows[2]["packet_id"]))
    assert packet is not None and packet["privacy"] == "normal" and json.loads(packet["sensitive"]) == ["from-private"]
    assert packet["extraction"] == "queued"  # 主人再确认了：外面那份照常抽，出自 private 的带 from-private（D424）
    (said,) = world.rows("SELECT speaker, speaker_role FROM raw_sentences WHERE packet_id = ?", rows[2]["packet_id"])
    assert (said["speaker"], said["speaker_role"]) == (MANAGER, "other")


def test_owner_sensitive_waits_for_a_second_confirm(world: World, tmp_path: Path) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    report = scan(world)
    assert report.released == [] and report.held == [1]
    (row,) = releases(world)
    assert row["state"] == "held" and row["packet_id"] is None and row["sensitive"]
    assert not seen_outside(world, "13800138000")
    (notice,) = notices(tmp_path)
    assert notice["state"] == "held" and "「确认放出敏感 #1」" in str(notice["text"])
    (held,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_held"]
    assert held.stats == {"held": [1]}
    feed(world, "waker-lark", chat("waker-lark", ("10:30", "我：确认放出敏感 #1"), domain="[lark]"))
    assert scan(world).released == [1]
    assert releases(world)[0]["state"] == "active" and seen_outside(world, "13800138000")
    assert [one["state"] for one in notices(tmp_path)] == ["active", "held"]  # 文件名照编号、状态排


def test_only_owner_may_second_confirm_and_held_expires(world: World, tmp_path: Path) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    scan(world)
    feed(world, "waker-lark", chat("waker-lark", ("10:30", f"{MANAGER}：确认放出敏感 #1"), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["not_owner"]
    later = world.at(NOON + timedelta(days=8))
    assert scan(later).expired == [1]
    (gone,) = [one for one in notices(tmp_path) if one["state"] == "expired"]
    assert releases(later)[0]["state"] == "expired" and "等过了 7 天" in str(gone["text"])


def test_private_waits_for_the_owner_like_other_marks(world: World, tmp_path: Path) -> None:
    """private（不上云）也只走主人亲自再确认这一条路（D423）；通知里写明放了要送云上的模型。"""
    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：老宅密码锁是我生日。"), domain="[lark]", privacy="private"))
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "老宅密码锁是我生日。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    report = scan(world)
    assert report.refused == [] and report.released == [] and report.held == [1]
    (row,) = releases(world)
    assert row["state"] == "held" and row["sensitive"] == ["private"] and row["packet_id"] is None
    assert not seen_outside(world, "老宅密码锁")
    (notice,) = notices(tmp_path)
    assert notice["state"] == "held" and "不上云" in str(notice["text"]) and "云上的模型" in str(notice["text"])
    feed(world, "grok-lark", chat("grok-lark", ("10:20", "我：确认放出敏感 #1"), domain="[lark]"))
    assert [one["reason"] for one in scan(world).refused] == ["weak_approve"]  # Grok 上说的再确认照旧不收
    feed(world, "waker-lark", chat("waker-lark", ("10:30", "我：确认放出敏感 #1"), domain="[lark]"))
    assert scan(world).released == [1]
    assert releases(world)[0]["state"] == "active" and seen_outside(world, "老宅密码锁")


def test_cli_approve(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    scan(world)
    assert main(["outward", "--library", "prod", "--approve", "1"]) == 0
    assert "放出 #1" in capsys.readouterr().out
    assert releases(world)[0]["state"] == "active" and str(releases(world)[0]["approve_ref"]).startswith("cli:")
    assert main(["outward", "--library", "prod", "--approve", "1"]) == 1  # 早就放了


# ---------- 撤 ----------


def test_manager_undoes_owner_release_from_the_group(world: World, tmp_path: Path) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "停车场周六关门。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    scan(world)
    assert seen_outside(world, "停车场周六关门")
    feed(world, "waker-lark", chat("waker-lark", ("10:59", f"{MANAGER}：把放出去的那条撤了。"),
                                       ("11:00", undo_readback("waker-lark", "5531", 1)),
                                       ("11:01", f"{MANAGER}：确认撤回 5531"), domain="[lark]"))
    report = scan(world)
    assert report.undone == [1]
    (row,) = releases(world)
    assert row["state"] == "undone" and row["undone_by"] == MANAGER
    assert not seen_outside(world, "停车场周六关门")
    assert world.rows("SELECT withdrawn_at FROM packets WHERE packet_id = ?", row["packet_id"])[0]["withdrawn_at"]
    inner = world.rows("SELECT withdrawn_at FROM raw_sentences WHERE packet_id LIKE ?", "%grok-lark%")
    assert inner and all(one["withdrawn_at"] is None for one in inner)  # 里面的原话不动
    assert "撤了，林管理撤的" in str(notices(tmp_path)[-1]["text"])


def test_undo_refused_for_other_topic_manager_and_unknown_release(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    feed(world, "waker-wren", chat("waker-wren", ("10:59", f"{WREN_MANAGER}：把 Lark 群那条撤了。"),
                                   ("11:00", undo_readback("waker-wren", "5531", 1)),
                                   ("11:01", f"{WREN_MANAGER}：确认撤回 5531"), domain="[wren]"))
    feed(world, "waker-lark", chat("waker-lark", ("11:09", f"{MANAGER}：把 #9 撤了。"),
                                       ("11:10", undo_readback("waker-lark", "5532", 9)),
                                       ("11:11", f"{MANAGER}：确认撤回 5532"), domain="[lark]"))
    report = scan(world)
    assert report.undone == [] and [one["reason"] for one in report.refused] == ["not_this_topic", "no_such_release"]
    assert releases(world)[0]["state"] == "active"


def test_cli_undo_and_list(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    assert main(["outward", "--library", "prod", "--list"]) == 0
    listed = capsys.readouterr().out
    assert "#1 active → lark-group" in listed and RENT in listed
    assert main(["outward", "--library", "prod", "--undo", "1"]) == 0
    assert "撤了 #1" in capsys.readouterr().out
    assert releases(world)[0]["state"] == "undone" and not seen_outside(world, "三楼租金")
    assert main(["outward", "--library", "prod", "--undo", "1"]) == 1


def test_withdrawn_directly_is_marked_undone(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    from javmem.application.governance.withdraw import withdraw

    withdraw(world.settings, "prod", packets=[str(releases(world)[0]["packet_id"])])
    assert scan(world).undone == [1]
    assert releases(world)[0]["undone_by"] == "直接撤回"


# ---------- 没开、配置、整本重建、一轮 ----------


def test_disabled_without_outward_file(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    off = replace(world.settings, outward_file=None)
    assert not outward.scan(off, "prod").enabled
    monkeypatch.delenv("JAVMEM_OUTWARD_FILE")
    assert main(["outward", "--library", "prod", "--scan"]) == 0
    assert "没开明说才放" in capsys.readouterr().out
    assert main(["outward", "--library", "prod", "--undo", "1"]) == 2


@pytest.mark.parametrize(("change", "said"), [
    (lambda plan: plan.update(extra=1), "认不出的栏"),
    (lambda plan: plan["topics"]["lark"].update(source="waker-lark"), "outward: true"),
    (lambda plan: plan["topics"]["lark"].update(inner=["lark-group"]), "不能也写在 inner"),
    (lambda plan: plan["topics"]["lark"].update(manager_sources=[]), "manager_sources"),
    (lambda plan: plan["topics"]["lark"].update(managers=["主人"]), "不能写“我”“主人”"),
    (lambda plan: plan["topics"]["wren"].update(names=["云雀"]), "两个话题都叫"),
    (lambda plan: plan["topics"]["wren"].update(source="outward-lark"), "同一条放出来源"),
    (lambda plan: plan.update(weak_sources=["outward-wren"]), "要是对话来源"),
    (lambda plan: plan.update(held_days=0), "1 到 60"),
])
def test_bad_plan_is_a_config_error(world: World, tmp_path: Path, change: object, said: str) -> None:
    path = tmp_path / "outward.yaml"
    plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(plan)  # type: ignore[operator]
    path.write_text(yaml.safe_dump(plan, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match=said):
        outward.load_plan(world.settings, load_registry(world.settings.sources_file))


@pytest.mark.parametrize(("fields", "said"), [
    ({"default_domain": ["lark-group", "wren-group"]}, "只写一个区"),
    ({"may_carry": ["payroll"]}, "may_carry 要是空的"),
    ({"share": True}, "不能同时是"),
    ({"default_domain": ["wren-group"]}, "放到同一格"),
])
def test_bad_outward_source_is_a_config_error(world: World, tmp_path: Path, fields: dict[str, object], said: str) -> None:
    path = tmp_path / "sources.yaml"
    sources = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources["sources"]["outward-lark"].update(fields)
    path.write_text(yaml.safe_dump(sources, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match=said):
        load_registry(path)


def test_rebuild_carries_the_list_and_never_releases_twice(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    data = export_decisions(world.settings, "prod")
    assert [one["outward_id"] for one in data["outward"]["releases"]] == [1]  # type: ignore[index]
    # 新账本：原来的包照样收（放出那个小包不在新的收件目录里，比如归档丢了）
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    other = World(fresh, replace(world.settings, data_dir=fresh))
    for source in ("waker-lark",):
        for path in sorted((world.data / "archive").rglob(f"*{source}*.md")):
            other.drop(f"inbox/{source}", path.read_text(encoding="utf-8"), name=path.name)
    other.intake()
    report = import_decisions(other.settings, "prod", data)
    assert report.outward == [1] and report.outward_pending == [1]
    again = outward.scan(other.settings, "prod")
    assert again.released == [1] and again.refused == []  # 照清单重投，确认不再处理一回
    (row,) = outward.list_releases(other.settings, "prod")
    assert row["state"] == "active" and other.packet_row(str(row["packet_id"])) is not None
    assert other.rows("SELECT count(*) AS n FROM outward_releases")[0]["n"] == 1


def test_cycle_runs_outward_after_intake(world: World) -> None:
    from test_cycle import Stages, make_args

    from javmem.application.operations.cycle import run_cycle

    stages = Stages()
    run_cycle(make_args(), world.settings, out=lambda _: None, runner=stages)
    names = stages.names()
    assert names.index("intake") < names.index("outward") < names.index("extract")
    assert stages.call("outward") == ["outward", "--library", "prod", "--scan"]
    stages = Stages()
    run_cycle(make_args(), replace(world.settings, outward_file=None), out=lambda _: None, runner=stages)
    assert "outward" not in stages.names()


def test_cycle_keeps_going_when_outward_is_busy(world: World) -> None:
    from test_cycle import Stages, make_args

    from javmem.application.operations.cycle import run_cycle

    said: list[str] = []
    stages = Stages(outward=3)
    run_cycle(make_args(), world.settings, out=said.append, runner=stages)
    assert "extract" in stages.names()
    assert any("放出那一段被占着" in line for line in said)


# ---------- 零碎 ----------


@pytest.mark.parametrize(("text", "kinds"), [
    ("有事打 138-0013-8000 找我。", ["手机号"]),
    ("身份证 11010519491231002X。", ["身份证"]),
    ("卡号 6222 0212 3456 7890 123。", ["银行卡"]),
    ("发到 someone@example.org 就行。", ["邮箱"]),
    ("三楼租金每月五万元，2026 年 12 月 18 日起。", []),
])
def test_personal_numbers(text: str, kinds: list[str]) -> None:
    assert outward.personal_numbers([text]) == kinds


def test_bot_list_check_skips_outward_sources(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """别名表写了 Bot 名单时，出包的对话来源都要在名单里（D92）；放出来源不是 Bot，不要求。"""
    from javmem.application.extraction.write import writer_options

    names = ["desk-bot", "books-bot", "trial-bot", "waker-lark", "waker-lark-group", "grok-lark", "grok-kite", "waker-wren"]
    lexicon = tmp_path / "lexicon.yaml"
    lexicon.write_text("format: javmem-lexicon/2\naliases: []\nbots:\n" + "".join(f"  - names: [{name}]\n" for name in names),
                       encoding="utf-8")
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(lexicon))
    assert writer_options(Settings.from_env())["lexicon"].bots


def test_notice_is_written_again_when_the_outbox_was_unwritable(world: World, tmp_path: Path) -> None:
    (tmp_path / "outbox").write_text("挡路的文件", encoding="utf-8")  # 发件箱那个位置是个文件，目录建不起来
    manager_said(world)
    manager_confirms(world)
    first = scan(world)
    assert first.released == [1] and first.notices == 0 and first.problems
    (tmp_path / "outbox").unlink()
    again = scan(world)
    assert again.notices == 1 and not again.problems
    assert [one["state"] for one in notices(tmp_path)] == ["active"]


def test_patrol_reports_a_release_stuck_halfway(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    world.execute("UPDATE outward_releases SET state = 'pending', updated_at = '2026-12-18T09:00:00+08:00'")
    (stuck,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_stuck"]
    assert stuck.stats == {"stuck": [1]}
    assert scan(world).released == [1]  # 下一回接着做：小包已经收进来了，不再投一个
    assert world.rows("SELECT count(*) AS n FROM packets WHERE source = 'outward-lark'")[0]["n"] == 1


def test_patrol_says_nothing_when_nothing_was_released(world: World) -> None:
    manager_said(world)
    patrol = patrol_report(world.settings)
    assert not [item for item in patrol.items if item.kind.startswith("outward_")]
    assert not [note for note in patrol.notes if "明说才放" in note]


# ---------- 审阅以后补的 ----------


@pytest.mark.parametrize(("text", "kinds"), [
    ("+86 138 0013 8000", ["手机号"]),
    ("8613800138000", ["手机号"]),
    ("工号 7 13800138000", ["手机号"]),
    ("12 110101199003071234", ["身份证", "银行卡"]),
    ("编号 1234 5678 9012 3", ["长号码"]),
])
def test_personal_numbers_glued_or_prefixed(text: str, kinds: list[str]) -> None:
    assert outward.personal_numbers([text]) == kinds


def test_a_new_revision_of_the_confirm_packet_is_not_handled_again(world: World) -> None:
    """包换了一版、前面多了一句，确认那一句的句子编号挪了：照内容认出是同一句，撤了的不会又放出去。"""
    manager_said(world)
    lines = (("09:58", f"{MANAGER}：把租金那句放到群里。"), ("10:00", readback("waker-lark", "4821", "Lark 群", RENT)),
             ("10:01", f"{MANAGER}：确认放出 4821"))
    packet_id = f"{DAY}_1001_waker-lark"
    feed(world, "waker-lark", chat("waker-lark", *lines, domain="[lark]", packet_id=packet_id))
    assert scan(world).released == [1]
    outward.undo(world.settings, "prod", 1)
    feed(world, "waker-lark", chat("waker-lark", ("09:50", f"{MANAGER}：早。"), *lines, domain="[lark]",
                                       packet_id=packet_id, revision=2))
    assert world.rows("SELECT revision FROM packets WHERE packet_id = ? AND state = 'current'", packet_id)[0]["revision"] == 2
    again = scan(world)
    assert again.released == [] and again.refused == []
    assert world.rows("SELECT count(*) AS n FROM outward_events WHERE kind = 'release'")[0]["n"] == 1
    assert [one["state"] for one in releases(world)] == ["undone"]


def test_second_confirm_from_grok_or_another_topic_is_refused(world: World) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    assert scan(world).held == [1]
    feed(world, "grok-lark", chat("grok-lark", ("10:30", "我：确认放出敏感 #1"), domain="[lark]"))
    feed(world, "waker-wren", chat("waker-wren", ("10:40", "我：确认放出敏感 #1"), domain="[wren]"))
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["weak_approve", "not_this_topic"]
    assert releases(world)[0]["state"] == "held"


def test_private_in_another_zone_is_held_from_the_kite(world: World) -> None:
    feed(world, "waker-wren", chat("waker-wren", ("08:00", "我：保险柜在三楼东边。"), domain="[wren]", privacy="private"))
    feed(world, "grok-kite", chat("grok-kite", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-kite", "1001", "Lark 群", "保险柜在三楼东边。")),
                                        ("10:02", "我：确认放出 1001"), domain="[business]"))
    report = scan(world)
    assert report.refused == [] and report.held == [1] and releases(world)[0]["sensitive"] == ["private"]


def test_sensitive_in_another_zone_is_held(world: World) -> None:
    feed(world, "waker-lark", chat("waker-lark", ("08:00", "我：年终奖下周发。"), domain="[lark]", sensitive="[payroll]"))
    feed(world, "grok-kite", chat("grok-kite", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-kite", "1001", "Wren 群", "年终奖下周发。")),
                                        ("10:02", "我：确认放出 1001"), domain="[business]"))
    assert scan(world).held == [1]
    assert releases(world)[0]["sensitive"] == ["payroll"]


def test_patrol_still_reports_a_grok_release_that_was_undone(world: World) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "停车场周六关门。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    scan(world)
    outward.undo(world.settings, "prod", 1)
    (weak,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_weak"]
    assert weak.stats == {"outward": 1, "state": "undone"} and "现在已经撤了" in weak.message


def test_undo_notice_says_what_was_out(world: World, tmp_path: Path) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    outward.undo(world.settings, "prod", 1)
    (gone,) = [one for one in notices(tmp_path) if one["state"] == "undone"]
    assert RENT in str(gone["text"]) and "主人撤的" in str(gone["text"])


def test_withdrawn_packet_is_not_delivered_again(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    from javmem.application.governance.withdraw import withdraw

    withdraw(world.settings, "prod", packets=[str(releases(world)[0]["packet_id"])])
    world.execute("UPDATE outward_releases SET state = 'pending'")  # 比如整本重建导回时记成了没放完
    report = scan(world)
    assert report.released == [] and report.undone == [1]
    assert releases(world)[0]["state"] == "undone"
    assert world.rows("SELECT count(*) AS n FROM packets WHERE source = 'outward-lark'")[0]["n"] == 1


def test_rebuild_import_marks_a_directly_withdrawn_release_undone(world: World, tmp_path: Path) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    data = export_decisions(world.settings, "prod")
    fresh = tmp_path / "fresh2"
    fresh.mkdir()
    other = World(fresh, replace(world.settings, data_dir=fresh))
    for source in ("waker-lark", "outward-lark"):
        for path in sorted((world.data / "archive").rglob(f"*{source}*.md")):
            other.drop(f"inbox/{source}", path.read_text(encoding="utf-8"), name=path.name)
    rebuilding(other)
    run_intake(other.settings, outward_rebuild=True)  # 整本重建的收件照归档收放出来源的包（rebuild 给 intake --outward-rebuild）
    from javmem.application.governance.withdraw import withdraw

    packet = str(releases(world)[0]["packet_id"])
    withdraw(other.settings, "prod", packets=[packet])
    report = import_decisions(other.settings, "prod", data)
    assert report.outward == [1] and report.outward_pending == []
    (row,) = outward.list_releases(other.settings, "prod")
    assert row["state"] == "undone" and row["undone_by"] == "直接撤回"
    assert outward.scan(other.settings, "prod").released == []


def test_purging_the_released_copy_wipes_the_list(world: World) -> None:
    from javmem.application.governance.withdraw import purge

    manager_said(world)
    manager_confirms(world)
    scan(world)
    outward.undo(world.settings, "prod", 1)
    purge(world.settings, "prod", str(releases(world)[0]["packet_id"]))
    (row,) = releases(world)
    assert row["content"] == [] and row["origin_refs"] == [] and row["state"] == "undone"
    assert not world.rows("SELECT 1 FROM outward_releases WHERE content LIKE '%租金%'")


def test_purging_the_inner_original_cancels_what_is_not_out_yet(world: World) -> None:
    from javmem.application.governance.withdraw import purge, withdraw

    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：有事打 13800138000。"), domain="[lark]",
                                      packet_id=f"{DAY}_0800_grok-lark"))
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    assert scan(world).held == [1]
    withdraw(world.settings, "prod", packets=[f"{DAY}_0800_grok-lark"])
    purge(world.settings, "prod", f"{DAY}_0800_grok-lark")
    (row,) = releases(world)
    assert row["state"] == "undone" and row["content"] == [] and row["undone_by"] == "彻底删除"


# ---------- 第二回审阅以后补的 ----------


def rebuilding(world: World, **state: object) -> None:
    """把这个数据目录写成整本重建正在收包的样子：rebuild 自己写的 rebuild/state.json（样子对、没建完、还有库没收完包）。"""
    from javmem.application.operations.rebuild import STATE_DIR, STATE_FILE, STATE_FORMAT

    body = {"format": STATE_FORMAT, "finished": False, "libraries": {"prod": {"done": ["withdrawals"]}, "test": {"done": []}}}
    path = world.data / STATE_DIR / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**body, **state}, ensure_ascii=False), encoding="utf-8")


def stray(packet_id: str, text: str, revision: int = 1) -> str:
    return build_packet("outward-lark", packet_id[:15], body=f"## 原话 · 12:00\n- [12:00] 我：{text}\n", packet_id=packet_id,
                        framework="javmem", created_at=f"{DAY}T12:00:30+08:00", covers_from=f"{DAY}T12:00:00+08:00",
                        covers_to=f"{DAY}T12:00:00+08:00", domain="[lark-group]", kind="adhoc", revision=revision)


def test_outward_inbox_takes_only_what_javmem_put_there(world: World) -> None:
    feed(world, "outward-lark", stray(f"{DAY}_1200_outward-lark", "随便丢进来的一句。"))
    assert world.packet_row(f"{DAY}_1200_outward-lark") is None
    assert any(name.endswith(".error.txt") for name in world.files("failed/outward-lark"))
    assert "outward_unlisted" in "".join((world.data / "failed/outward-lark" / name).read_text(encoding="utf-8")
                                         for name in world.files("failed/outward-lark") if name.endswith(".error.txt"))
    manager_said(world)
    manager_confirms(world)
    scan(world)
    packet = str(releases(world)[0]["packet_id"])
    feed(world, "outward-lark", stray(packet, "换成别的话。", revision=2))  # 同号第二版：javmem 不出第二版
    assert world.rows("SELECT revision FROM packets WHERE packet_id = ? AND state = 'current'", packet)[0]["revision"] == 1
    assert seen_outside(world, "三楼租金") and not seen_outside(world, "换成别的话")


def test_a_stray_that_got_in_is_withdrawn_at_the_next_scan(world: World) -> None:
    world.drop("inbox/outward-lark", stray(f"{DAY}_1200_outward-lark", "随便丢进来的一句。"))
    rebuilding(world)
    run_intake(world.settings, outward_rebuild=True)  # 比如有人照整本重建那样收进来了
    assert seen_outside(world, "随便丢进来的一句")
    report = scan(world)
    assert [one["reason"] for one in report.refused] == ["outward_stray"] and report.problems
    assert not seen_outside(world, "随便丢进来的一句")
    (item,) = [one for one in patrol_report(world.settings).items if one.kind == "outward_stranger"]
    assert "不是 javmem 放出去的包" in item.message
    assert scan(world).refused == []  # 撤回了的不再报


def test_a_released_packet_that_changed_is_withdrawn(world: World) -> None:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    world.execute("UPDATE outward_releases SET packet_hash = 'not-the-same'")  # 收着的跟放出去时记的指纹对不上
    report = scan(world)
    assert report.undone == [1] and [one["reason"] for one in report.refused] == ["outward_stray"]
    (row,) = releases(world)
    assert row["state"] == "undone" and row["undone_by"] == "被换过" and not seen_outside(world, "三楼租金")


def test_held_release_does_not_go_to_a_changed_target(world: World, tmp_path: Path) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    assert scan(world).held == [1]
    path = tmp_path / "sources.yaml"
    sources = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources["domains"].append("lark-hall")
    sources["sources"]["outward-lark"]["default_domain"] = ["lark-hall"]  # 中间改了来源登记表
    path.write_text(yaml.safe_dump(sources, allow_unicode=True), encoding="utf-8")
    with pytest.raises(outward.OutwardError, match="去处变了|不在放出名单"):
        outward.approve(world.settings, "prod", 1)
    feed(world, "waker-lark", chat("waker-lark", ("10:30", "我：确认放出敏感 #1"), domain="[lark]"))
    report = scan(world)
    assert report.released == [] and [one["reason"] for one in report.refused] == ["target_changed", "target_changed"]
    assert releases(world)[0]["state"] == "undone" and releases(world)[0]["undone_by"] == "去处变了"
    assert not world.rows("SELECT 1 FROM packets WHERE source = 'outward-lark'")


def test_pending_release_with_a_moved_target_is_not_delivered(world: World, tmp_path: Path) -> None:
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    scan(world)
    world.execute("UPDATE outward_releases SET state = 'pending', zone = 'wren-group'")  # 记下的去处跟现在的对不上
    report = scan(world)
    assert report.released == [] and report.undone == [1] and report.problems
    assert releases(world)[0]["undone_by"] == "去处变了"
    assert not world.rows("SELECT 1 FROM packets WHERE source IN ('outward-lark', 'outward-wren')")


def test_held_release_is_dropped_when_its_confirm_was_withdrawn(world: World) -> None:
    from javmem.application.governance.withdraw import withdraw

    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]", packet_id=f"{DAY}_1002_grok-lark"))
    scan(world)
    withdraw(world.settings, "prod", packets=[f"{DAY}_1002_grok-lark"])
    feed(world, "waker-lark", chat("waker-lark", ("10:30", "我：确认放出敏感 #1"), domain="[lark]"))
    report = scan(world)
    assert report.released == [] and report.undone == [1]
    assert releases(world)[0]["undone_by"] == "原话撤回了" and not seen_outside(world, "13800138000")


def test_withdrawn_private_still_holds(world: World) -> None:
    from javmem.application.governance.withdraw import withdraw

    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：老宅密码锁是我生日。"), domain="[lark]", privacy="private",
                                      packet_id=f"{DAY}_0800_grok-lark"))
    withdraw(world.settings, "prod", packets=[f"{DAY}_0800_grok-lark"])  # 撤回了、还没彻底删
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "老宅密码锁是我生日。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    report = scan(world)
    assert report.refused == [] and report.held == [1] and releases(world)[0]["sensitive"] == ["private"]


def test_purge_removes_waiting_notices(world: World, tmp_path: Path) -> None:
    from javmem.application.governance.withdraw import purge

    manager_said(world)
    manager_confirms(world)
    scan(world)
    outward.undo(world.settings, "prod", 1)
    assert notices(tmp_path)
    purge(world.settings, "prod", str(releases(world)[0]["packet_id"]))
    assert notices(tmp_path) == []



# ---------- 第三回审阅以后补的 ----------


def rebuilt(world: World, tmp_path: Path, name: str, *sources: str) -> World:
    """另一个数据目录，照归档收这几个来源的包（像整本重建那样），还没导回放出清单。"""
    fresh = tmp_path / name
    fresh.mkdir()
    other = World(fresh, replace(world.settings, data_dir=fresh))
    for source in sources:
        for path in sorted((world.data / "archive").rglob(f"*{source}*.md")):
            other.drop(f"inbox/{source}", path.read_text(encoding="utf-8"), name=path.name)
    other.intake()
    return other


def released_once(world: World) -> tuple[dict[str, object], dict[str, object]]:
    manager_said(world)
    manager_confirms(world)
    scan(world)
    (row,) = releases(world)
    return row, export_decisions(world.settings, "prod")


def fake_of(packet_id: str) -> str:
    """同一个包号、换了内容的一个包（跟 javmem 出的样子一样，只是话不一样）。"""
    return stray(packet_id, "明天全楼停水，钥匙交给王同事。")


def test_a_same_id_fake_left_in_the_inbox_is_not_taken(world: World, tmp_path: Path) -> None:
    """整本重建导回以后放出的那条记成没放完（小包没在新账本里），有人往收件箱丢了一个同号的假包：收件不收，javmem 照自己记下的
    那一份重出、盖掉，放出去的还是管理人的那句。"""
    row, data = released_once(world)
    other = rebuilt(world, tmp_path, "fresh-a", "waker-lark")
    assert import_decisions(other.settings, "prod", data).outward_pending == [1]
    packet = str(row["packet_id"])
    other.drop("inbox/outward-lark", fake_of(packet))
    other.intake()
    assert other.packet_row(packet) is None  # 指纹对不上：拒收
    report = outward.scan(other.settings, "prod")
    assert report.released == [1] and not report.problems
    assert [one["text"] for one in other.rows("SELECT text FROM raw_sentences WHERE packet_id = ?", packet)] == [RENT]


def test_a_same_id_fake_that_got_in_first_is_withdrawn_and_the_release_dropped(world: World, tmp_path: Path,
                                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """同号的假包抢在 javmem 之前收进来了（不管怎么进来的）：javmem 不认它，撤回，这一条作废，要放重新明说。"""
    row, data = released_once(world)
    other = rebuilt(world, tmp_path, "fresh-b", "waker-lark")
    import_decisions(other.settings, "prod", data)
    packet = str(row["packet_id"])
    other.drop("inbox/outward-lark", fake_of(packet))
    # 有放出清单的账本不许 --outward-rebuild（v0.12.1 复审第 8 条）：这里当有人绕过了那一关，核后面这一道
    monkeypatch.setattr("javmem.application.intake.intake._refuse_outward_rebuild_on_a_live_ledger", lambda settings: None)
    run_intake(other.settings, outward_rebuild=True)
    assert other.packet_row(packet) is not None
    report = outward.scan(other.settings, "prod")
    assert report.released == [] and report.undone == [1] and report.problems
    (again,) = outward.list_releases(other.settings, "prod")
    assert again["state"] == "undone" and again["undone_by"] == "被换过"
    assert other.rows("SELECT withdrawn_at FROM packets WHERE packet_id = ?", packet)[0]["withdrawn_at"]


def test_a_swapped_active_packet_is_withdrawn(world: World, tmp_path: Path) -> None:
    """放着的那一包真被换了内容（整本重建收进来的是同号的假包）：每一轮照放出去时记下的指纹核，撤回、记成撤了。"""
    row, data = released_once(world)
    other = rebuilt(world, tmp_path, "fresh-c", "waker-lark")
    other.drop("inbox/outward-lark", fake_of(str(row["packet_id"])))
    rebuilding(other)
    run_intake(other.settings, outward_rebuild=True)
    assert import_decisions(other.settings, "prod", data).outward_pending == []  # 包号收着，导回照旧记成放着
    report = outward.scan(other.settings, "prod")
    assert report.undone == [1] and [one["reason"] for one in report.refused] == ["outward_stray"]
    (again,) = outward.list_releases(other.settings, "prod")
    assert again["state"] == "undone" and again["undone_by"] == "被换过"


def test_a_repended_release_whose_confirm_was_withdrawn_is_not_sent_again(world: World, tmp_path: Path) -> None:
    """整本重建导回、记成没放完的那一条：确认那一句在新账本里撤回了，就不再投。"""
    from javmem.application.governance.withdraw import withdraw

    row, data = released_once(world)
    other = rebuilt(world, tmp_path, "fresh-d", "waker-lark")
    confirm_packet = str(row["confirm_ref"]).split("#")[0]
    withdraw(other.settings, "prod", packets=[confirm_packet])
    import_decisions(other.settings, "prod", data)
    report = outward.scan(other.settings, "prod")
    assert report.released == [] and report.undone == [1]
    assert outward.list_releases(other.settings, "prod")[0]["undone_by"] == "原话撤回了"


def test_purging_the_readback_packet_wipes_what_is_not_out(world: World, tmp_path: Path) -> None:
    """主人放的那条带敏感、等再确认，读回、确认所在的包彻底删除了：清单里的原话、发件箱里那张等确认的通知一起抹掉。"""
    from javmem.application.governance.withdraw import purge, withdraw

    packet = f"{DAY}_1002_grok-lark"
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"),
                                      ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]", packet_id=packet))
    assert scan(world).held == [1]
    assert [one["state"] for one in notices(tmp_path)] == ["held"]
    withdraw(world.settings, "prod", packets=[packet])
    purge(world.settings, "prod", packet)
    (row,) = releases(world)
    assert row["content"] == [] and row["state"] == "undone" and row["undone_by"] == "彻底删除"
    assert notices(tmp_path) == []


def test_purging_the_inner_original_keeps_the_sent_notice_of_an_active_release(world: World, tmp_path: Path) -> None:
    from javmem.application.governance.withdraw import purge, withdraw

    manager_said(world)
    manager_confirms(world)
    scan(world)
    assert [one["state"] for one in notices(tmp_path)] == ["active"]
    inner = f"{DAY}_0902_waker-lark"
    withdraw(world.settings, "prod", packets=[inner])
    purge(world.settings, "prod", inner)
    (row,) = releases(world)
    assert row["state"] == "active" and row["content"] == [RENT] and row["origin_refs"] == []
    assert [one["state"] for one in notices(tmp_path)] == ["active"]  # 已放出的那张不删


# ---------- 第四回审阅（主会话的只读审阅）以后补的 ----------


def stuck_release(world: World) -> dict[str, object]:
    """管理人放了一条、小包收进来了，账上却还记着没放完（比如收进来以后、记成放着以前断了）。"""
    manager_said(world)
    manager_confirms(world)
    scan(world)
    world.execute("UPDATE outward_releases SET state = 'pending'")
    (row,) = releases(world)
    return row


def test_a_stuck_release_dropped_for_withdrawn_words_takes_its_packet_down_at_once(world: World) -> None:
    """卡在中间的一条，原话撤回了不放：已经收进来的小包这一回就撤回，不多活一轮。"""
    from javmem.application.governance.withdraw import withdraw

    row = stuck_release(world)
    withdraw(world.settings, "prod", packets=[f"{DAY}_0902_waker-lark"])
    report = scan(world)
    assert report.released == [] and report.undone == [1]
    (again,) = releases(world)
    assert again["state"] == "undone" and again["undone_by"] == "原话撤回了"
    packet = world.packet_row(str(row["packet_id"]))
    assert packet is not None and packet["withdrawn_at"] is not None
    assert not seen_outside(world, "三楼租金")


def test_a_stuck_release_whose_topic_left_the_plan_takes_its_packet_down(world: World, tmp_path: Path) -> None:
    """卡在中间的一条，话题从放出名单里删了：不放，已经收进来的小包当场撤回（那个来源以后没人照指纹核了，等不到下一轮）。"""
    row = stuck_release(world)
    plan = yaml.safe_load((tmp_path / "outward.yaml").read_text(encoding="utf-8"))
    del plan["topics"]["lark"]
    (tmp_path / "outward.yaml").write_text(yaml.safe_dump(plan, allow_unicode=True), encoding="utf-8")
    report = scan(world)
    assert report.released == [] and report.undone == [1] and report.problems
    (again,) = releases(world)
    assert again["state"] == "undone" and again["undone_by"] == "去处变了"
    packet = world.packet_row(str(row["packet_id"]))
    assert packet is not None and packet["withdrawn_at"] is not None
    assert not seen_outside(world, "三楼租金")


def test_cli_approve_takes_down_a_same_id_fake_it_runs_into(world: World, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """命令行再确认也把别的没放完的一起放：碰上同号的假包抢先收进来了，跟一轮扫的时候一样当场撤回，不等下一轮。"""
    manager_said(world)
    manager_confirms(world)
    feed(world, "waker-lark", chat("waker-lark", ("10:20", "我：这句放到群里。"),
                                       ("10:21", readback("waker-lark", "7310", "Lark 群", "有事打 13800138000。")),
                                       ("10:22", "我：确认放出 7310"), domain="[lark]"))
    first_scan = scan(world)
    assert first_scan.released == [1] and first_scan.held == [2]
    first = releases(world)[0]
    data = export_decisions(world.settings, "prod")
    other = rebuilt(world, tmp_path, "fresh-cli", "waker-lark")
    assert import_decisions(other.settings, "prod", data).outward_pending == [1]
    packet = str(first["packet_id"])
    other.drop("inbox/outward-lark", fake_of(packet))
    # 有放出清单的账本不许 --outward-rebuild（v0.12.1 复审第 8 条）：这里当有人绕过了那一关，核后面这一道
    monkeypatch.setattr("javmem.application.intake.intake._refuse_outward_rebuild_on_a_live_ledger", lambda settings: None)
    run_intake(other.settings, outward_rebuild=True)
    report = outward.approve(other.settings, "prod", 2)
    assert report.released == [2] and report.undone == [1] and report.problems
    assert [one["state"] for one in outward.list_releases(other.settings, "prod")] == ["undone", "active"]
    assert other.rows("SELECT withdrawn_at FROM packets WHERE packet_id = ?", packet)[0]["withdrawn_at"]


def test_patrol_reports_a_dropped_release_whose_packet_is_not_down_yet(world: World) -> None:
    """不放了、小包还没撤下来的（撤回那一步断了）：巡检照卡住的报，下一回 leftover_undo 接着撤。"""
    stuck_release(world)
    world.execute("UPDATE outward_releases SET undo_ref = 'auto:x:origin_withdrawn', undone_by = '原话撤回了',"
                  " updated_at = '2026-12-18T09:00:00+08:00'")
    (stuck,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_stuck"]
    assert stuck.stats == {"stuck": [1]}
    report = scan(world)
    assert report.released == [] and report.undone == [1] and not seen_outside(world, "三楼租金")
    (again,) = releases(world)
    assert again["state"] == "undone" and again["undone_by"] == "原话撤回了"


# ---------- 主人放出去的 private：外格那份带 from-private，点名共享拦（D424） ----------

SECRET = "老宅密码锁是我生日。"


def extract_released(window: Window) -> Mapping[str, object] | None:
    """假 L3：放出去的那两种话各抽成一条事实（主体是一个地方），别的不抽。"""
    picks = {SECRET: ("老宅", "密码锁", "主人生日"), RENT: ("三楼", "租金", "每月五万元")}
    entities: list[dict[str, object]] = []
    facts: list[dict[str, object]] = []
    for line in window.targets:
        if line.text not in picks:
            continue
        place, attribute, value = picks[line.text]
        key = f"e{len(entities) + 1}"
        entities.append({"key": key, "mention": place, "name": place, "type": "地点"})
        facts.append(l3_fact(window, line.text.rstrip("。"), line.text.rstrip("。"), subject=key, attribute=attribute, value=value,
                             entities=[{"key": key, "role": "subject"}]))
    return {"entities": entities, "facts": facts, "relations": []}


def outside_fact(world: World, attribute: str, zone: str = "lark-group") -> dict[str, object]:
    """抽完、写完账以后，外格（默认 lark-group）里这一条事实。"""
    write(world, extract_released).close()
    rows = world.rows("SELECT fact_id, scope_sensitive FROM facts WHERE attribute = ? AND EXISTS"
                      " (SELECT 1 FROM json_each(scope_partitions) WHERE value = ?)", attribute, zone)
    assert len(rows) == 1, rows
    return dict(rows[0])


def share_draft(world: World, fact_id: str, **options: object) -> sharing.Draft:
    conn = open_ledger(world.settings.library("prod"))
    try:
        return sharing.make_draft(conn, world.settings, "prod", fact_id, **options)  # type: ignore[arg-type]
    finally:
        conn.close()


def test_a_private_line_the_owner_released_stays_in_that_group(world: World) -> None:
    """主人亲自再确认放出去的 private 那一句：外格那份带 from-private，抽出来的事实也带着；点名共享碰到就拦，加
    --allow-sensitive 也不放（跟 private 一样）。放进的那个群照样查得到。"""
    feed(world, "grok-lark", chat("grok-lark", ("08:00", f"我：{SECRET}"), domain="[lark]", privacy="private"))
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", SECRET)),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    assert scan(world).held == [1]
    assert outward.approve(world.settings, "prod", 1).released == [1]
    (row,) = releases(world)
    packet = world.packet_row(str(row["packet_id"]))
    assert packet is not None and json.loads(packet["sensitive"]) == ["from-private"]
    assert packet["privacy"] == "normal" and packet["extraction"] == "queued"
    assert seen_outside(world, "老宅密码锁")
    fact = outside_fact(world, "密码锁")
    assert json.loads(str(fact["scope_sensitive"])) == ["from-private"]
    with pytest.raises(sharing.ShareError, match="from-private"):
        share_draft(world, str(fact["fact_id"]))
    with pytest.raises(sharing.ShareError, match="from-private"):
        share_draft(world, str(fact["fact_id"]), allow_sensitive=True)


def test_a_release_not_from_private_has_no_mark_and_can_still_be_shared(world: World) -> None:
    """不是 private 来的照旧：外格那份不带标记，抽出来的事实能拟共享的卡。"""
    manager_said(world)
    manager_confirms(world)
    assert scan(world).released == [1]
    packet = world.packet_row(str(releases(world)[0]["packet_id"]))
    assert packet is not None and json.loads(packet["sensitive"]) == []
    fact = outside_fact(world, "租金")
    assert json.loads(str(fact["scope_sensitive"])) == []
    assert share_draft(world, str(fact["fact_id"])).origin_id == fact["fact_id"]


def test_nobody_but_javmem_writes_the_from_private_mark(world: World, tmp_path: Path) -> None:
    """from-private 只有 javmem 放出时写在放出来源的包上：来源登记表里谁的 may_carry 都不能写它，别的来源的包带着它拒收。"""
    feed(world, "waker-lark", chat("waker-lark", ("09:00", f"{MANAGER}：{RENT}"), domain="[lark]",
                                       sensitive="[from-private]", packet_id=f"{DAY}_0900_waker-lark"))
    assert world.packet_row(f"{DAY}_0900_waker-lark") is None
    errors = [name for name in world.files("failed/waker-lark") if name.endswith(".error.txt")]
    assert errors and all("bad_header" in (world.data / "failed/waker-lark" / name).read_text(encoding="utf-8")
                          for name in errors)
    sources = yaml.safe_load((tmp_path / "sources.yaml").read_text(encoding="utf-8"))
    sources["sources"]["waker-lark"]["may_carry"] = ["payroll", "from-private"]
    (tmp_path / "sources.yaml").write_text(yaml.safe_dump(sources, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match="from-private"):
        load_registry(tmp_path / "sources.yaml")


def test_released_private_words_keep_the_mark_after_the_private_original_is_gone(world: World) -> None:
    """主人把 private 的一句放到 Lark 群（那份带 from-private），private 原包后来彻底删除了；他再从总管那儿把同一句放到
    Wren 群：只找得到 Lark 群那一份（原因只有 from-private），Wren 群那一份也要带 from-private，点名共享照样拦（第五回审阅）。"""
    from javmem.application.governance.withdraw import purge, withdraw

    feed(world, "grok-lark", chat("grok-lark", ("08:00", f"我：{SECRET}"), domain="[lark]", privacy="private",
                                      packet_id=f"{DAY}_0800_grok-lark"))
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", SECRET)),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    assert scan(world).held == [1]
    assert outward.approve(world.settings, "prod", 1).released == [1]
    withdraw(world.settings, "prod", packets=[f"{DAY}_0800_grok-lark"])
    purge(world.settings, "prod", f"{DAY}_0800_grok-lark")
    assert world.rows("SELECT count(*) AS n FROM raw_sentences WHERE packet_id = ?", f"{DAY}_0800_grok-lark")[0]["n"] == 0
    assert releases(world)[0]["state"] == "active"  # 放出去的那份是独立的，原包删了也照旧放着
    feed(world, "grok-kite", chat("grok-kite", ("10:20", "我：这句放到群里。"), ("10:21", readback("grok-kite", "1001", "Wren 群", SECRET)),
                                        ("10:22", "我：确认放出 1001"), domain="[business]"))
    assert scan(world).held == [2]
    assert releases(world)[1]["sensitive"] == ["from-private"]
    assert outward.approve(world.settings, "prod", 2).released == [2]
    packet = world.packet_row(str(releases(world)[1]["packet_id"]))
    assert packet is not None and json.loads(packet["sensitive"]) == ["from-private"]
    fact = outside_fact(world, "密码锁", "wren-group")
    assert json.loads(str(fact["scope_sensitive"])) == ["from-private"]
    with pytest.raises(sharing.ShareError, match="from-private"):
        share_draft(world, str(fact["fact_id"]))


# ---------- 通知带上话题（D425：哪个群的事由哪个群的机器人私聊发给主人） ----------


def test_notices_say_which_topic_they_belong_to(world: World, tmp_path: Path) -> None:
    """通知文件里写明话题（outward.yaml 的键）、群名（names 第一个）、外格；再确认照旧只认主人、只认能放这个群的私聊。"""
    feed(world, "grok-lark", chat("grok-lark", ("10:00", "我：这句放到群里。"), ("10:01", readback("grok-lark", "7310", "云雀群", "有事打 13800138000。")),
                                      ("10:02", "我：确认放出 7310"), domain="[lark]"))
    feed(world, "waker-wren", chat("waker-wren", ("09:00", f"{WREN_MANAGER}：季度报表周五交。"), domain="[wren]",
                                   packet_id=f"{DAY}_0900_waker-wren"))
    manager_confirms(world, "5521", "季度报表周五交。", group="Wren 群", who=WREN_MANAGER, source="waker-wren", gap=5)
    report = scan(world)
    assert report.held == [1] and report.released == [2]
    held, active = notices(tmp_path)
    assert (held["state"], held["topic"], held["group"], held["zone"]) == ("held", "lark", "Lark", "lark-group")
    assert (active["state"], active["topic"], active["group"], active["zone"]) == ("active", "wren", "Wren", "wren-group")
    feed(world, "waker-wren", chat("waker-wren", ("10:30", "我：确认放出敏感 #1"), domain="[wren]"))
    assert [one["reason"] for one in scan(world).refused] == ["not_this_topic"]  # 分了群也不放宽：别的话题的私聊不收
    feed(world, "waker-lark", chat("waker-lark", ("10:40", "我：确认放出敏感 #1"), domain="[lark]"))
    assert scan(world).released == [1]
    outward.undo(world.settings, "prod", 2)
    by_state = {(one["outward"], one["state"]): one for one in notices(tmp_path)}
    assert by_state[(1, "active")]["topic"] == "lark" and by_state[(2, "undone")]["group"] == "Wren"


# ---------- v0.12.1：不知情复审（03d918b）以后改的（第六任 12-20 核过；第 3 条主人 D488 ① 定：写成转述、带名字） ----------

WIDE = "客户甲的底价是八十万，别外传。"  # private 包里原样：全角逗号
NARROW = "客户甲的底价是八十万,别外传。"  # 读回写成半角逗号（NFKC 下一样）
COLLEAGUE = "王同事"
STILL_OUT = "放出 #1 还在 Lark 群（外面那份是独立的）：要撤就 javmem outward --library prod --undo 1"


def owner_releases(world: World, *pieces: str, code: str = "7310", at: str = "10", source: str = "waker-lark") -> None:
    """主人在 Lark 的钉钉私聊叫机器人放、机器人读回、主人紧接着确认（at 是钟点，放几回的时候错开）。"""
    feed(world, source, chat(source, (f"{at}:00", "我：这几句放到群里。"), (f"{at}:01", readback(source, code, "云雀群", *pieces)),
                             (f"{at}:02", f"我：确认放出 {code}"), domain="[lark]"))


@pytest.mark.parametrize(("original", "said_back", "probe"), [
    (WIDE, NARROW, "底价"),  # 复审人那句：全角逗号 → 半角
    ("老宅 密码锁是 4826。", "老宅密码锁是4826。", "密码锁"),  # 原话中间有空格，读回没有
    ("保险柜在二楼，柜号３０７。", "保险柜在二楼，柜号307。", "保险柜"),  # 全角数字 → 半角
])
def test_private_is_found_when_the_readback_differs_only_in_width_or_spaces(world: World, original: str, said_back: str,
                                                                             probe: str) -> None:
    """找出处、找 private 照折好的字比（跟判一样的 _same 一样）：全角半角、空格差一点也认得出，照样等主人再确认，origin_refs
    指着原句（彻底删除那一包找得到它；复审第 1 条）。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"我：{original}"), domain="[lark]", privacy="private",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, said_back)
    report = scan(world)
    assert report.released == [] and report.held == [1]
    (row,) = releases(world)
    assert row["state"] == "held" and row["sensitive"] == ["private"]
    assert any(str(ref).startswith(f"{DAY}_0800_waker-lark#") for ref in row["origin_refs"])  # type: ignore[union-attr]
    assert not seen_outside(world, probe)


def test_manager_words_are_his_even_when_the_readback_differs_in_width(world: World) -> None:
    """管理人自己说过的话，读回里全角半角不一样也认得出是他说的（以前拒 not_own_words）。"""
    feed(world, "waker-lark", chat("waker-lark", ("09:00", f"{MANAGER}：{WIDE}"), ("09:01", "waker-lark：记下了。"),
                                       domain="[lark]", packet_id=f"{DAY}_0901_waker-lark"))
    manager_confirms(world, "4821", NARROW)
    report = scan(world)
    assert report.refused == [] and report.released == [1]
    assert seen_outside(world, "底价")


def test_notices_of_sensitive_releases_carry_no_words(world: World, tmp_path: Path) -> None:
    """带敏感、private 的那几行：等再确认、过期、撤了、再确认以后放出去，通知都不带原话，只写编号、原因、看清单的命令；不带敏感的
    照旧带原话（复审第 2 条；主人知道了，比 D423 当时说的严）。"""
    feed(world, "grok-lark", chat("grok-lark", ("05:00", f"我：{SECRET}"), domain="[lark]", privacy="private"))
    owner_releases(world, SECRET, at="06")  # #1 private：等再确认，后来过期
    owner_releases(world, "有事打 13800138000。", code="7311", at="07")  # #2 扫到手机号：命令行再确认，放出去
    owner_releases(world, "夜里打 13900139000。", code="7312", at="08")  # #3 扫到手机号：撤了
    assert scan(world).held == [1, 2, 3]
    outward.approve(world.settings, "prod", 2)
    outward.undo(world.settings, "prod", 3)
    manager_said(world)
    manager_confirms(world)  # #4 管理人放租金：不带敏感
    assert scan(world).released == [4]
    scan(world.at(NOON + timedelta(days=8)))  # #1 等过了 7 天
    texts = {f"{one['outward']}-{one['state']}": str(one["text"]) for one in notices(tmp_path)}
    for key in ("1-held", "1-expired", "2-held", "2-active", "3-held", "3-undone"):
        assert key in texts, sorted(texts)
        assert not any(word in texts[key] for word in ("老宅", "密码锁", "13800138000", "13900139000")), (key, texts[key])
        assert "javmem outward --library prod --list" in texts[key], (key, texts[key])
    assert "private" in texts["1-held"] and "扫到:手机号" in texts["2-held"] and "确认放出敏感 #2" in texts["2-held"]
    assert "三楼租金" in texts["4-active"]  # 不带敏感的照旧带原话


def extract_leaving(window: Window) -> Mapping[str, object] | None:
    """假 L3：“下个月离职”那一句抽成一条事实（主体是王同事），别的不抽。"""
    for line in window.targets:
        if "下个月离职" in line.text:
            return {"entities": [{"key": "e1", "mention": COLLEAGUE, "name": COLLEAGUE, "type": "人"}],
                    "facts": [l3_fact(window, "下个月离职", f"{COLLEAGUE}下个月离职", subject="e1", attribute="离职", value="下个月")],
                    "relations": []}
    return {"entities": [], "facts": [], "relations": []}


def test_owner_releasing_a_colleagues_words_writes_them_as_relayed(world: World, tmp_path: Path) -> None:
    """主人放别人的话：外面那份写成主人转述「我：[转发 自 王同事] ……」，抽出来不算主人原话；通知里看得出是谁的话（D488 ①，
    复审第 3 条）。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：我下个月离职。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "我下个月离职。")
    assert scan(world).released == [1]
    (row,) = releases(world)
    assert row["content"] == [f"[转发 自 {COLLEAGUE}] 我下个月离职。"]
    out = world.rows("SELECT speaker, speaker_role, origin FROM raw_sentences WHERE packet_id = ?", row["packet_id"])
    assert [tuple(one) for one in out] == [("我", "owner", "relayed")]
    assert seen_outside(world, "下个月离职")
    (notice,) = notices(tmp_path)
    assert COLLEAGUE in str(notice["text"])
    write(world, extract_leaving).close()
    facts = world.rows("SELECT owner_said FROM facts WHERE attribute = '离职' AND EXISTS"
                       " (SELECT 1 FROM json_each(scope_partitions) WHERE value = 'lark-group')")
    assert facts and all(one["owner_said"] == 0 for one in facts)


def test_words_several_people_said_are_relayed_without_a_name(world: World) -> None:
    """几个人都说过一字不差的这一句、或者说的人认不出：写 [转发]，不写名字。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", "王同事：周五团建取消。"), ("08:01", "李同事：周五团建取消。"),
                                       ("08:02", "未认出的人：周六加班。"), domain="[lark]", packet_id=f"{DAY}_0802_waker-lark"))
    owner_releases(world, "周五团建取消。", "周六加班。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == ["[转发] 周五团建取消。", "[转发] 周六加班。"]


def test_owner_words_keep_the_old_shape_and_mixed_ones_go_line_by_line(world: World) -> None:
    """主人自己说过的、哪儿都找不到的照旧写“我”，小包还是老样子（一个说话人、续行）；跟别人的话放在一起时一句一行。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", "我：停车场周六关门。"), ("08:01", f"{COLLEAGUE}：我下个月离职。"),
                                       domain="[lark]", packet_id=f"{DAY}_0801_waker-lark"))
    owner_releases(world, "停车场周六关门。", "钥匙在前台。", at="09")  # #1 自己说过的 + 哪儿都没有的
    owner_releases(world, "停车场周六关门。", "我下个月离职。", code="7311", at="10")  # #2 自己的 + 王同事的
    assert scan(world).released == [1, 2]
    first, second = releases(world)
    assert first["content"] == ["停车场周六关门。", "钥匙在前台。"]
    rows = world.rows("SELECT line_no, origin FROM raw_sentences WHERE packet_id = ? ORDER BY seq", first["packet_id"])
    assert len({one["line_no"] for one in rows}) == 1 and {one["origin"] for one in rows} == {"said"}  # 老样子：一行加续行
    assert second["content"] == ["停车场周六关门。", f"[转发 自 {COLLEAGUE}] 我下个月离职。"]
    rows = world.rows("SELECT line_no, origin FROM raw_sentences WHERE packet_id = ? ORDER BY seq", second["packet_id"])
    assert [one["origin"] for one in rows] == ["said", "relayed"] and len({one["line_no"] for one in rows}) == 2


def test_bot_words_are_not_somebody_elses(world: World) -> None:
    """机器人自己说过的不算“别人的话”：主人放了照旧写“我”。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", "我：周六几点关门？"), ("08:01", "waker-lark：停车场周六关门。"),
                                       domain="[lark]", packet_id=f"{DAY}_0801_waker-lark"))
    owner_releases(world, "停车场周六关门。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == ["停车场周六关门。"]


def test_a_held_notice_says_whose_words_without_the_words(world: World, tmp_path: Path) -> None:
    """带敏感的通知不带原话，可照样写明是谁的话。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：我的手机 13800138000。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "我的手机 13800138000。")
    assert scan(world).held == [1]
    (notice,) = notices(tmp_path)
    assert COLLEAGUE in str(notice["text"]) and "13800138000" not in str(notice["text"])


def test_withdrawing_or_purging_the_original_says_the_copy_is_still_out(world: World) -> None:
    """撤回、彻底删除里面那句所在的包，外面那份照旧在群里（独立的一份）：报告里说一声，带上撤的命令（复审第 4 条）。"""
    from javmem.application.governance.withdraw import purge, withdraw

    manager_said(world)
    manager_confirms(world)
    scan(world)
    assert withdraw(world.settings, "prod", packets=[f"{DAY}_0902_waker-lark"]).outward == [STILL_OUT]
    assert purge(world.settings, "prod", f"{DAY}_0902_waker-lark").outward == [STILL_OUT]
    assert seen_outside(world, "三楼租金")


def test_withdrawing_the_one_sentence_says_the_copy_is_still_out(world: World) -> None:
    from javmem.application.governance.withdraw import withdraw

    manager_said(world)
    manager_confirms(world)
    scan(world)
    (sentence,) = world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text = ?", f"{DAY}_0902_waker-lark", RENT)
    assert withdraw(world.settings, "prod", sentences=[sentence["sentence_id"]]).outward == [STILL_OUT]


def test_purging_the_original_of_a_held_release_says_it_was_dropped(world: World) -> None:
    from javmem.application.governance.withdraw import purge, withdraw

    feed(world, "waker-lark", chat("waker-lark", ("08:00", "我：有事打 13800138000。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "有事打 13800138000。")
    assert scan(world).held == [1]
    withdraw(world.settings, "prod", packets=[f"{DAY}_0800_waker-lark"])
    assert purge(world.settings, "prod", f"{DAY}_0800_waker-lark").outward == ["放出 #1 还没放出去，跟着取消了"]
    assert releases(world)[0]["state"] == "undone"


@pytest.mark.parametrize("hidden", [
    "详情见[这里](http://example.invalid/a)。",  # markdown 链接：看得见“这里”，看不见地址
    "租金<!-- 内部价四万 -->每月五万元。",  # 注释
    "租金每月五万\u200b元。",  # 零宽字符
    "<span hidden>内部价四万</span>租金每月五万元。",  # HTML
    "[1]: http://example.invalid/a",  # 链接定义：整行看不见
])
def test_readback_with_hidden_text_is_refused(world: World, hidden: str) -> None:
    """读回的原话里有看不见的东西：整单拒，什么都不放（复审 5-1）。"""
    owner_releases(world, hidden)
    report = scan(world)
    assert [one["reason"] for one in report.refused] == ["hidden_text"] and releases(world) == []


def test_the_rebuild_switch_in_the_environment_does_not_open_the_outward_inbox(world: World,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """JAVMEM_OUTWARD_REBUILD 从用户的环境里带进来也不算数，平常收件照样拒冒名包；整本重建明说了（intake --outward-rebuild）
    才照归档收（复审 5-2）。"""
    monkeypatch.setenv("JAVMEM_OUTWARD_REBUILD", "on")
    feed(world, "outward-lark", stray(f"{DAY}_1200_outward-lark", "随便丢进来的一句。"))
    assert world.packet_row(f"{DAY}_1200_outward-lark") is None
    world.drop("inbox/outward-lark", stray(f"{DAY}_1201_outward-lark", "重建时照归档收的一句。"))
    rebuilding(world)
    run_intake(world.settings, outward_rebuild=True)
    assert world.packet_row(f"{DAY}_1201_outward-lark") is not None


def test_patrol_held_and_stuck_items_have_numbers_that_can_be_acked(world: World) -> None:
    """巡检：等再确认的、卡住的一条一个编号，能 ack；卡住那句说怎么撤；放出去的也列编号（复审 5-3）。"""
    manager_said(world)
    manager_confirms(world)  # #1 放出去
    owner_releases(world, "有事打 13800138000。", at="11")  # #2 等再确认
    scan(world)
    assert any("#1" in note for note in patrol_report(world.settings).notes if "明说才放" in note)
    world.execute("UPDATE outward_releases SET state = 'pending', updated_at = '2026-12-18T09:00:00+08:00' WHERE outward_id = 1")
    patrol = patrol_report(world.settings)
    held = [item for item in patrol.items if item.kind == "outward_held"]
    stuck = [item for item in patrol.items if item.kind == "outward_stuck"]
    assert [item.ref for item in held] == ["prod/OH2"] and [item.ref for item in stuck] == ["prod/OS1"]
    assert "--undo 1" in stuck[0].message
    acknowledge(world.settings, refs=["prod/OH2"])
    again = patrol_report(world.settings)
    assert not [item for item in again.items if item.kind == "outward_held"]
    assert [item.ref for item in again.items if item.kind == "outward_stuck"] == ["prod/OS1"]


def test_patrol_reports_a_broken_outward_list(world: World, tmp_path: Path) -> None:
    """放出名单写坏了：巡检报 outward_config，不让放出悄悄停着（复审 5-3）。"""
    (tmp_path / "outward.yaml").write_text("topics: [", encoding="utf-8")
    items = [item for item in patrol_report(world.settings).items if item.kind == "outward_config"]
    assert len(items) == 1 and "放出名单" in items[0].message


def test_a_held_release_is_dropped_when_its_original_packet_gets_a_new_revision(world: World) -> None:
    """放出清单记的句子编号带上第几版：原话那个包换了新一版（同一个编号上可能已经是别的话了），还没放出去的不放（复审 5-4）。"""
    lines = (("08:00", "我：有事打 13800138000。"),)
    feed(world, "waker-lark", chat("waker-lark", *lines, domain="[lark]", packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "有事打 13800138000。")
    assert scan(world).held == [1]
    assert all("@1" in str(ref) for ref in releases(world)[0]["origin_refs"])  # type: ignore[union-attr]
    feed(world, "waker-lark", chat("waker-lark", ("07:59", "我：早。"), *lines, domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark", revision=2))
    report = outward.approve(world.settings, "prod", 1)
    assert report.released == [] and releases(world)[0]["state"] == "undone"


def test_purging_one_revision_of_the_original_wipes_what_is_not_out(world: World) -> None:
    """只删一版的彻底删除也照“第几版”抹：还没放出去的取消、字抹掉（复审 5-4）。"""
    from javmem.application.governance.withdraw import purge

    lines = (("08:00", "我：有事打 13800138000。"),)
    feed(world, "waker-lark", chat("waker-lark", *lines, domain="[lark]", packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "有事打 13800138000。")
    assert scan(world).held == [1]
    feed(world, "waker-lark", chat("waker-lark", ("07:59", "我：早。"), *lines, domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark", revision=2))
    purge(world.settings, "prod", f"{DAY}_0800_waker-lark", revision=1)
    (row,) = releases(world)
    assert row["state"] == "undone" and row["content"] == [] and row["undone_by"] == "彻底删除"


# ---------- v0.12.1 复审（最高档，2f7b538）以后改的：反例照搬（人名、话、号码都是编的） ----------


def private_said(world: World, line: str, packet_id: str = f"{DAY}_0800_waker-lark") -> None:
    feed(world, "waker-lark", chat("waker-lark", ("08:00", line), domain="[lark]", privacy="private",
                                       packet_id=packet_id))


@pytest.mark.parametrize(("line", "said_back"), [
    ("我：Project Phoenix 下月上线。", "project phoenix 下月上线。"),  # 大小写
    ("我：客户乙的底价\u200b是七十万。", "客户乙的底价是七十万。"),  # 原话里带零宽字
    ("我：[语音] 客户丙的底价是九十万。", "客户丙的底价是九十万。"),  # 行首 [语音]
    ("我：[外部:网页] 客户丁的底价是六十万。", "客户丁的底价是六十万。"),  # 行首 [外部:…]
    ("我：[转发 自 王同事] 客户戊的底价是五十万。", "客户戊的底价是五十万。"),  # 行首 [转发 自 …]
    ("我：看这个\n  > 客户己的底价是四十万。", "客户己的底价是四十万。"),  # 引用行
    ('我：他说“下周裁员”。', '他说"下周裁员"。'),  # 句中引号
    ("waker-lark：[外部:工具] 张三月薪三万二。", "张三月薪三万二。"),  # 机器人转来的工具结果
])
def test_private_is_found_with_the_wide_comparison(world: World, line: str, said_back: str) -> None:
    """认 private、敏感标记照宽的比法（raw.said）：行首记号、引用的 “> ”、大小写、零宽字、引号都不算差别，等主人再确认，外面查不到
    （v0.12.1 复审第 1 条）。"""
    private_said(world, line)
    owner_releases(world, said_back)
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"], (row["state"], row["sensitive"])
    assert not seen_outside(world, said_back[:4])


def test_private_attachment_text_is_found(world: World) -> None:
    """private 包附件里的一句（原文索引 section_kind = attachment）也认得出。"""
    body = ("## 原话 · 2026-12-18 08:00–08:00\n- [08:00] 我：合同在附件里。\n\n## 附件\n"
            "### 附件 · 合同.txt\n\n```yaml\nname: \"合同.txt\"\ntype: \"text/plain\"\nof: {section: 1, line: 1}\ntext: full\n```\n\n"
            "  租约第七条月租八万元。\n")
    packet = build_packet("waker-lark", f"{DAY}_0800", body=body, packet_id=f"{DAY}_0800_waker-lark",
                          created_at=f"{DAY}T08:00:30+08:00", covers_from=f"{DAY}T00:00:00+08:00",
                          covers_to=f"{DAY}T08:00:00+08:00", domain="[lark]", kind="adhoc", privacy="private")
    feed(world, "waker-lark", packet)
    kinds = {row["section_kind"] for row in world.rows("SELECT section_kind FROM raw_sentences WHERE text LIKE '%月租八万%'")}
    assert kinds == {"attachment"}
    owner_releases(world, "租约第七条月租八万元。")
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"]


def test_owner_pasting_a_colleagues_words_first_is_still_relayed(world: World) -> None:
    """王同事 08:00 说的；主人 09:57 把这句原样贴给机器人，再叫它放：照样写成转述（v0.12.1 复审第 2 条）。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：我下个月离职。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    feed(world, "waker-lark", chat("waker-lark", ("09:57", "我：我下个月离职。"), ("09:58", "我：把上面这句放到云雀群。"),
                                       ("09:59", readback("waker-lark", "7310", "云雀群", "我下个月离职。")),
                                       ("10:00", "我：确认放出 7310"), domain="[lark]"))
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == [f"[转发 自 {COLLEAGUE}] 我下个月离职。"]


def test_owner_repeating_a_colleagues_words_later_is_still_relayed(world: World) -> None:
    """主人在别处比同事晚说了一字不差的一句（不带引用重打一遍）：不算主人自己先说的，照样写成转述。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：我下个月离职。"), ("08:30", "我：我下个月离职。"),
                                       domain="[lark]", packet_id=f"{DAY}_0830_waker-lark"))
    owner_releases(world, "我下个月离职。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == [f"[转发 自 {COLLEAGUE}] 我下个月离职。"]


def test_owner_words_he_withdrew_are_his_again_when_he_releases_them(world: World) -> None:
    """主人自己撤回过的一句、别人没说过：他现在叫放，照旧写“我”（撤回了的不算证据，也不算成别人的话）。"""
    from javmem.application.governance.withdraw import withdraw

    feed(world, "waker-lark", chat("waker-lark", ("08:00", "我：停车场周六关门。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    withdraw(world.at(datetime(2026, 12, 18, 9, 0, tzinfo=SHANGHAI)).settings, "prod", packets=[f"{DAY}_0800_waker-lark"])
    owner_releases(world, "停车场周六关门。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == ["停车场周六关门。"]


@pytest.mark.parametrize(("line", "marker"), [
    (f"{COLLEAGUE}：[语音] 我下个月离职。", f"[转发 自 {COLLEAGUE}] "),  # 王同事自己的语音：是他的话
    ("我：[外部:网页] 我下个月离职。", "[转发] "),  # 主人贴进来的外部内容：不是主人的话
    (f"{COLLEAGUE}：[转发 自 李同事] 我下个月离职。", "[转发] "),  # 王同事转来的
])
def test_others_words_behind_a_line_marker_are_relayed(world: World, line: str, marker: str) -> None:
    feed(world, "waker-lark", chat("waker-lark", ("08:00", line), domain="[lark]", packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "我下个月离职。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == [f"{marker}我下个月离职。"]


def test_names_come_only_from_live_lines_in_this_topic(world: World) -> None:
    """转述里写的名字只从这个话题里格、没撤回的句子里取（v0.12.1 复审第 3 条）：别的话题里说的、撤回了的，只写 [转发]。"""
    from javmem.application.governance.withdraw import withdraw

    feed(world, "waker-wren", chat("waker-wren", ("08:00", f"{COLLEAGUE}：我下个月离职。"), domain="[wren]",
                                   packet_id=f"{DAY}_0800_waker-wren"))
    feed(world, "waker-lark", chat("waker-lark", ("08:00", "李同事：周五团建取消。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    withdraw(world.at(datetime(2026, 12, 18, 9, 30, tzinfo=SHANGHAI)).settings, "prod",  # 确认（10:02）以前就撤回了
             packets=[f"{DAY}_0800_waker-lark"])
    owner_releases(world, "我下个月离职。", at="09")
    owner_releases(world, "周五团建取消。", code="7311", at="10")
    assert scan(world).released == [1, 2]
    assert [row["content"] for row in releases(world)] == [["[转发] 我下个月离职。"], ["[转发] 周五团建取消。"]]


@pytest.mark.parametrize("name", ["王同事\u202e", "王同事13800138000", "王；同事"])
def test_a_name_javmem_writes_passes_the_same_checks(world: World, name: str) -> None:
    """javmem 自己加进转述的名字也过看不见的字、号码、切句这几关（v0.12.1 复审第 3 条）：过不了的只写 [转发]，照样放。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{name}：我下个月离职。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "我下个月离职。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == ["[转发] 我下个月离职。"]


def test_original_withdrawn_after_the_confirm_but_before_the_scan_is_not_released(world: World) -> None:
    """10:02 确认、12:05 撤回原包、12:10 这一轮才记下：照样不放（撤回的先后从确认那一句说出来的时刻算，v0.12.1 复审第 7 条）。"""
    from javmem.application.governance.withdraw import withdraw

    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：周五团建取消。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "周五团建取消。")
    withdraw(world.at(NOON + timedelta(minutes=5)).settings, "prod", packets=[f"{DAY}_0800_waker-lark"])
    report = scan(world.at(NOON + timedelta(minutes=10)))
    assert report.released == [] and releases(world)[0]["state"] == "undone"


def test_withdrawn_in_the_same_second_as_the_record_counts_as_after(world: World) -> None:
    from javmem.application.governance.withdraw import withdraw

    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：有事打 13800138000。"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "有事打 13800138000。")
    assert scan(world).held == [1]
    withdraw(world.at(NOON).settings, "prod", packets=[f"{DAY}_0800_waker-lark"])
    report = outward.approve(world.at(NOON + timedelta(hours=1)).settings, "prod", 1)
    assert report.released == [] and releases(world)[0]["state"] == "undone"


def test_outward_rebuild_switch_is_refused_on_a_live_library(world: World) -> None:
    """--outward-rebuild 只给整本重建的新账本：这本账已经有放出清单的拒，一个文件都不动（v0.12.1 复审第 8 条）。"""
    manager_said(world)
    manager_confirms(world)
    scan(world)
    world.drop("inbox/outward-lark", stray(f"{DAY}_1300_outward-lark", "冒名主人的一句。"))
    assert main(["intake", "--outward-rebuild"]) != 0
    assert world.packet_row(f"{DAY}_1300_outward-lark") is None
    assert not seen_outside(world, "冒名主人")


def test_stuck_undo_does_not_advise_an_undo_that_refuses(world: World) -> None:
    """卡在撤的那一步：巡检不叫跑 --undo（会拒：早就记了要撤）；ack 的键带上卡在哪一步（v0.12.1 复审第 9 条）。"""
    manager_said(world)
    manager_confirms(world)
    scan(world)
    world.execute("UPDATE outward_releases SET state = 'pending', updated_at = '2026-12-18T09:00:00+08:00' WHERE outward_id = 1")
    (stuck,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_stuck"]
    assert stuck.ref == "prod/OS1" and "--undo 1" in stuck.message
    acknowledge(world.settings, refs=["prod/OS1"])
    world.execute("UPDATE outward_releases SET state = 'active', undo_ref = 'auto:2026-12-18T12:00:00+08:00:outward_stray',"
                  " undone_by = '被换过', updated_at = '2026-12-18T09:00:00+08:00' WHERE outward_id = 1")
    (stuck,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_stuck"]  # 标过的是放的那一步
    assert stuck.ref == "prod/OU1" and "--undo" not in stuck.message, stuck.message
    with pytest.raises(outward.OutwardError):
        outward.undo(world.settings, "prod", 1)


def test_the_list_hides_sensitive_words_unless_one_is_asked_for(world: World, tmp_path: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    """--list 默认不显示带敏感、private 那几行的原话，--show 编号才照给；通知、巡检叫主人在本机终端自己看，不叫 Claude 跑
    （v0.12.1 复审第 4 条）。"""
    feed(world, "grok-lark", chat("grok-lark", ("06:00", f"我：{SECRET}"), domain="[lark]", privacy="private"))
    owner_releases(world, SECRET, at="07")
    assert scan(world).held == [1]
    assert main(["outward", "--library", "prod", "--list"]) == 0
    out = capsys.readouterr().out
    assert "密码锁" not in out and "--show 1" in out
    assert main(["outward", "--library", "prod", "--list", "--json"]) == 0
    (item,) = json.loads(capsys.readouterr().out)
    assert item["content"] == [] and item["masked"] is True
    assert main(["outward", "--library", "prod", "--list", "--show", "1"]) == 0
    assert "密码锁" in capsys.readouterr().out
    assert main(["outward", "--library", "prod", "--show", "1"]) != 0  # --show 只跟 --list 一起
    (notice,) = notices(tmp_path)
    assert "本机终端" in str(notice["text"]) and "--list --show 1" in str(notice["text"]) and "让 Claude 跑" not in str(notice["text"])
    (held,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_held"]
    assert "本机终端" in held.message and "--list --show 1" in held.message


def test_patrol_config_line_names_only_the_field(world: World, tmp_path: Path) -> None:
    """放出名单写坏了：巡检那一行只写跟哪一栏有关，不抄名单里的字（来源编号、键名；D428，v0.12.1 复审第 6 条）。"""
    plan = yaml.safe_load((tmp_path / "outward.yaml").read_text(encoding="utf-8"))
    plan["topics"]["lark"]["owner_sources"] = ["waker-nonexistent-zz"]
    (tmp_path / "outward.yaml").write_text(yaml.safe_dump(plan, allow_unicode=True), encoding="utf-8")
    (item,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_config"]
    assert "owner_sources" in item.message and "waker-nonexistent-zz" not in item.message and "lark" not in item.message
    plan["zz-unknown-key"] = 1
    (tmp_path / "outward.yaml").write_text(yaml.safe_dump(plan, allow_unicode=True), encoding="utf-8")
    (item,) = [item for item in patrol_report(world.settings).items if item.kind == "outward_config"]
    assert "zz-unknown-key" not in item.message


@pytest.mark.xfail(strict=True, reason="后续（v0.12.1 复审第 11 条）：组合表情里的 U+200D 算看不见的字，整单拒（往严，误伤）")
def test_emoji_with_zero_width_joiner_is_not_hidden_text(world: World) -> None:
    owner_releases(world, "这事我也不清楚🤷\u200d♂️。")
    report = scan(world)
    assert [one["reason"] for one in report.refused] != ["hidden_text"]


@pytest.mark.xfail(strict=True, reason="后续（v0.12.1 复审第 14 条，v0.12.0 就有）：窄的比法 NFKC 把 10² 折成 102，管理人核自己说过的算成一样")
def test_manager_cannot_release_a_different_number_that_nfkc_folds_to_his(world: World) -> None:
    feed(world, "waker-lark", chat("waker-lark", ("09:00", f"{MANAGER}：仓库面积 10² 平方米。"), ("09:01", "waker-lark：记下了。"),
                                       domain="[lark]", packet_id=f"{DAY}_0901_waker-lark"))
    manager_confirms(world, "4821", "仓库面积 102 平方米。")
    assert scan(world).released == []



# ---------- --outward-rebuild 认重建自己写的进度（deploy2 12-20：放出清单 0 行时只看清单拦不住；第七任核过做法） ----------


def test_outward_rebuild_switch_is_refused_outside_a_rebuild(world: World) -> None:
    """正在用的库、放出清单 0 行（头一回放出以前）、没有 rebuild/state.json：--outward-rebuild 也拒，一个文件都不动。"""
    world.drop("inbox/outward-lark", stray(f"{DAY}_1200_outward-lark", "冒名主人的一句。"))
    with pytest.raises(ConfigError, match="state.json"):
        run_intake(world.settings, outward_rebuild=True)
    assert world.packet_row(f"{DAY}_1200_outward-lark") is None
    assert main(["intake", "--outward-rebuild"]) != 0
    assert world.packet_row(f"{DAY}_1200_outward-lark") is None


def test_outward_rebuild_switch_works_in_a_later_round_of_a_rebuild(world: World) -> None:
    """重建走到第 2 轮（账本里已经有包了）照收：认的是重建自己写的进度，不是账本里有没有包。"""
    manager_said(world)
    rebuilding(world)
    world.drop("inbox/outward-lark", stray(f"{DAY}_1201_outward-lark", "重建时照归档收的一句。"))
    run_intake(world.settings, outward_rebuild=True)
    assert world.packet_row(f"{DAY}_1201_outward-lark") is not None


@pytest.mark.parametrize("state", [
    {"finished": True},  # 建完了（对调进正式库的那一份就是这样）
    {"libraries": {"prod": {"done": ["withdrawals", "packets"]}, "test": {"done": ["packets"]}}},  # 收包那一步都做完了
    {"format": "javmem-rebuild/0"},  # 样子不对
])
def test_outward_rebuild_switch_is_refused_once_a_rebuild_is_past_packets(world: World, state: dict[str, object]) -> None:
    rebuilding(world, **state)
    world.drop("inbox/outward-lark", stray(f"{DAY}_1202_outward-lark", "冒名主人的一句。"))
    with pytest.raises(ConfigError):
        run_intake(world.settings, outward_rebuild=True)
    assert world.packet_row(f"{DAY}_1202_outward-lark") is None


def test_outward_rebuild_switch_is_refused_when_the_rebuild_state_is_unreadable(world: World) -> None:
    path = world.data / "rebuild" / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{", encoding="utf-8")
    world.drop("inbox/outward-lark", stray(f"{DAY}_1203_outward-lark", "冒名主人的一句。"))
    with pytest.raises(ConfigError):
        run_intake(world.settings, outward_rebuild=True)
    assert world.packet_row(f"{DAY}_1203_outward-lark") is None


# ---------- a0738fb 复审（最高档）以后补的：宽的比法不是窄的外面宽一圈，两边各对得上一些 ----------


@pytest.mark.parametrize(("line", "said_back"), [
    ("我：老板下个月要卖公司吗？", "老板下个月要卖公司吗"),  # 句末问号：窄的去掉、宽的留着
    ("我：柜号 12 7 在二楼。", "柜号127在二楼。"),  # 数字中间的空格：窄的去掉、宽的当两个数
])
def test_private_is_found_when_only_the_narrow_comparison_matches(world: World, line: str, said_back: str) -> None:
    """认 private、敏感标记取窄的、宽的两份对上的合起来（a0738fb 复审第 1 条：只取宽的那份，这两样比 v0.12.0 还松）。"""
    private_said(world, line)
    owner_releases(world, said_back)
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"], (row["state"], row["sensitive"])
    assert any(str(ref).startswith(f"{DAY}_0800_waker-lark#") for ref in row["origin_refs"])  # type: ignore[union-attr]


def test_the_sieve_does_not_pick_marker_characters_from_the_readback(world: World) -> None:
    """粗筛挑的字从读回的宽样子里挑（去掉行首记号以后）：读回写「[语音] ……」、原话没有这个记号，也筛得到（a0738fb 复审第 2 条：
    以前挑中了“语”“音”，原话里没有就筛掉、照放）。"""
    private_said(world, f"{COLLEAGUE}：客户庚的底价是三十万。")
    owner_releases(world, "[语音] 客户庚的底价是三十万。")
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"], (row["state"], row["sensitive"], row["content"])


def test_a_colleagues_words_read_back_without_the_question_mark_are_still_relayed(world: World) -> None:
    """认原来是谁说的也取窄的、宽的两份合起来（跟复审第 1 条同一个根子，这一处是自己补的）：同事问的「……吗？」读回成「……吗」，
    照样写成转述，不算主人原话。"""
    feed(world, "waker-lark", chat("waker-lark", ("08:00", f"{COLLEAGUE}：老板下个月要卖公司吗？"), domain="[lark]",
                                       packet_id=f"{DAY}_0800_waker-lark"))
    owner_releases(world, "老板下个月要卖公司吗")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == [f"[转发 自 {COLLEAGUE}] 老板下个月要卖公司吗"]


def test_private_withdrawn_before_the_confirm_goes_out_after_reapproval(world: World) -> None:
    """撤回过、还没彻底删的 private：确认以前撤回的不算“原话撤回了”，主人再确认以后照放（a0738fb 复审核过的，守着）。"""
    from javmem.application.governance.withdraw import withdraw

    private_said(world, "我：客户辛的底价是二十万。")
    withdraw(world.at(NOON - timedelta(hours=3)).settings, "prod", packets=[f"{DAY}_0800_waker-lark"])  # 09:00 撤回
    owner_releases(world, "客户辛的底价是二十万。")  # 10:02 确认
    assert scan(world).held == [1]
    assert outward.approve(world.at(NOON + timedelta(hours=1)).settings, "prod", 1).released == [1]


def test_config_line_does_not_copy_a_misplaced_name(world: World, tmp_path: Path) -> None:
    """放出名单里写错了地方的名字（认不出的栏），巡检那一行也不抄（D428，a0738fb 复审核过的，守着）。"""
    plan = (tmp_path / "outward.yaml").read_text(encoding="utf-8")
    (tmp_path / "outward.yaml").write_text(plan + "林管理: 写错了地方\n", encoding="utf-8")
    items = [item for item in patrol_report(world.settings).items if item.kind == "outward_config"]
    assert len(items) == 1 and "林管理" not in items[0].message and "写错了地方" not in items[0].message


@pytest.mark.xfail(strict=True, reason="后续（D477，等跟主人过；碰到 D488“转述带名字”）：主人自己也说过、同事先说的，现在写成转述")
def test_owner_words_said_on_his_own_are_not_credited_to_a_colleague(world: World) -> None:
    """王同事 12-17 说过「周五下午三点开会。」；主人 12-18 早上在 Grok 那边自己又定了一遍（不是贴给机器人的），后来叫机器人放。"""
    feed(world, "waker-lark", build_packet(
        "waker-lark", "2026-12-17_0900", body=f"## 原话 · 2026-12-17 09:00–09:00\n- [09:00] {COLLEAGUE}：周五下午三点开会。\n",
        packet_id="2026-12-17_0900_waker-lark", created_at="2026-12-17T09:00:30+08:00",
        covers_from="2026-12-17T00:00:00+08:00", covers_to="2026-12-17T09:00:00+08:00", domain="[lark]", kind="adhoc"))
    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：周五下午三点开会！"), domain="[lark]",
                                      packet_id=f"{DAY}_0800_grok-lark"))
    owner_releases(world, "周五下午三点开会。")
    assert scan(world).released == [1]
    assert not str(releases(world)[0]["content"][0]).startswith(f"[转发 自 {COLLEAGUE}]")  # type: ignore[index]



# ---------- 5264fe8 复审（最高档）以后补的：判“主人自己先说过”只认宽比法对上的 ----------


def colleague_line(world: World, text: str, clock: str = "09:00") -> None:
    feed(world, "waker-lark", build_packet(
        "waker-lark", f"{DAY}_{clock.replace(':', '')}", body=f"## 原话 · {DAY} {clock}–{clock}\n- [{clock}] {COLLEAGUE}：{text}\n",
        packet_id=f"{DAY}_{clock.replace(':', '')}_waker-lark", created_at=f"{DAY}T{clock}:30+08:00",
        covers_from=f"{DAY}T00:00:00+08:00", covers_to=f"{DAY}T{clock}:00+08:00", domain="[lark]", kind="adhoc"))


def test_owner_question_does_not_make_a_colleagues_statement_his_own(world: World) -> None:
    """主人 08:00 问「周五团建取消？」，王同事 09:00 说「周五团建取消。」，主人叫机器人放王同事这句：不算主人原话（窄的比法去掉问号，
    问话跟陈述算成一样，以前写成“我”、owner_said=1；判“主人自己先说过”只认宽的，5264fe8 复审）。"""
    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：周五团建取消？"), domain="[lark]",
                                      packet_id=f"{DAY}_0800_grok-lark"))
    colleague_line(world, "周五团建取消。")
    owner_releases(world, "周五团建取消。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == [f"[转发 自 {COLLEAGUE}] 周五团建取消。"]


def test_without_any_question_the_old_shapes_hold(world: World) -> None:
    """守着：主人自己先说的照旧写“我”，同事先说的照旧写 [转发 自 …]。"""
    feed(world, "grok-lark", chat("grok-lark", ("08:00", "我：停车场周六关门。"), domain="[lark]",
                                      packet_id=f"{DAY}_0800_grok-lark"))
    colleague_line(world, "我下个月离职。")
    owner_releases(world, "停车场周六关门。", "我下个月离职。")
    assert scan(world).released == [1]
    assert releases(world)[0]["content"] == ["停车场周六关门。", f"[转发 自 {COLLEAGUE}] 我下个月离职。"]


@pytest.mark.xfail(strict=True, reason="后续（D477，跟“什么算主人原话”那几笔一起等跟主人过）：同事只是问「……？」、读回丢了问号，"
                                       "写成了「[转发 自 同事] ……。」，陈述记到了只是提问的同事名下（往严，owner_said 是 0）")
def test_colleague_question_read_back_as_a_statement_is_not_named(world: World) -> None:
    colleague_line(world, "周五团建取消？")
    owner_releases(world, "周五团建取消。")
    assert scan(world).released == [1]
    assert not str(releases(world)[0]["content"][0]).startswith(f"[转发 自 {COLLEAGUE}]")  # type: ignore[index]


# ---------- 0.13.0 发版前复审第 1 条：原话跨了行、句首带重点记号，读回接成一行也认得出 private 和同事的话（反例照搬，话、人名都是编的） ----------

EIGHT = f"{DAY}_0800_waker-lark"


def said_at_eight(world: World, line: str, *, privacy: str | None = None) -> None:
    """Lark 私聊里 08:00 说的一句（line 里可以带续行）。"""
    fields = {"privacy": privacy} if privacy else {}
    feed(world, "waker-lark", chat("waker-lark", ("08:00", line), domain="[lark]", packet_id=EIGHT, **fields))


@pytest.mark.parametrize(("line", "said_back"), [
    ("我：客户甲的底价是八十万，\n  别外传。", "客户甲的底价是八十万，别外传。"),  # 一句话中间换了行（行尾是逗号），读回原样接起来
    ("我：老宅东门钥匙在花盆下面\n  别跟别人说", "老宅东门钥匙在花盆下面 别跟别人说"),  # 不打标点、一行一截地发，读回接起来留个空格
])
def test_private_words_typed_over_two_lines_still_wait_for_the_owner(world: World, line: str, said_back: str) -> None:
    """原文索引一行切一句（续行各切各的），读回接成一行，一句对一句哪一句都对不上：原来认不出 private，主人确认一回就当场放出去。现在
    读回连着的几段跟“一整句话”（续行接起来）比，对上了照样等主人再确认。"""
    said_at_eight(world, line, privacy="private")
    assert len(world.rows("SELECT text FROM raw_sentences WHERE packet_id = ?", EIGHT)) == 2  # 原文索引里是两句
    owner_releases(world, said_back)
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"]  # type: ignore[operator]
    assert not seen_outside(world, said_back[:4])


def test_a_colleagues_words_typed_over_two_lines_are_still_relayed(world: World) -> None:
    """同事的话跨了行，读回接成一行：照旧写成转述（[转发 自 王同事]），不写成主人自己说他下个月离职。"""
    said_at_eight(world, f"{COLLEAGUE}：我下个月离职，\n  先别跟别人说。")
    owner_releases(world, "我下个月离职，先别跟别人说。")
    assert scan(world).released == [1]
    (row,) = releases(world)
    assert str(row["content"][0]).startswith(f"[转发 自 {COLLEAGUE}]")  # type: ignore[index]


@pytest.mark.parametrize("line", ["waker-lark：🔴 客户丙的底价是九十万。", "我：🔴 客户丙的底价是九十万。"])
def test_private_line_with_a_leading_highlight_mark_still_waits_for_the_owner(world: World, line: str) -> None:
    """句首的重点记号（🔴 加空格，Bot 常这么写，raw.said 4a）：读回去掉了它也认得出（宽的比法带上去掉记号的写法，跟 javmem.application.governance.repeats 一样）。"""
    said_at_eight(world, line, privacy="private")
    owner_releases(world, "客户丙的底价是九十万。")
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"]  # type: ignore[operator]


def test_bot_reading_back_with_a_line_break_the_original_did_not_have(world: World) -> None:
    """反过来：原话一行，机器人读回时在中间换了行（续行），读回的两段接起来就是那一句，照样认出 private。"""
    said_at_eight(world, "我：客户乙的底价是七十万，别外传。", privacy="private")
    feed(world, "waker-lark", chat("waker-lark", ("10:00", "我：把早上那句放到云雀群。"),
                                       ("10:01", readback("waker-lark", "7311", "云雀群", "客户乙的底价是七十万，\n  别外传。")),
                                       ("10:02", "我：确认放出 7311"), domain="[lark]"))
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"]  # type: ignore[operator]


def test_private_words_inside_a_longer_readback_still_wait_for_the_owner(world: World) -> None:
    """敏感、private 那一边宁严：读回比原话多了几个字，原话整句在里面（8 个字以上），照样等主人再确认。"""
    said_at_eight(world, "我：客户丁的底价是六十五万元整。", privacy="private")
    owner_releases(world, "客户丁的底价是六十五万元整，大家心里有数。")
    scan(world)
    (row,) = releases(world)
    assert row["state"] == "held" and "private" in row["sensitive"]  # type: ignore[operator]


def test_plain_words_overlapping_a_longer_line_are_not_held(world: World) -> None:
    """对照：不带标记的话，读回只是跟原话有一大截一样，不压着（包含只管敏感那一边），当场放。"""
    said_at_eight(world, "我：周五下午三点在东门集合，别迟到。")
    owner_releases(world, "周五下午三点在东门集合。")
    assert scan(world).released == [1]
    (row,) = releases(world)
    assert row["state"] != "held" and not row["sensitive"]


# ---------- 0.13.0 发版前复审第 3 条：隔轮撤回撤了已经放到群里那句的原话，说一声外面那份还在（反例照搬，话是编的） ----------

NOTE = f"{DAY}_0900_obsidian-lark"  # 主人在 Obsidian 云雀格写的一条批注转出来的新包（编的）


@pytest.fixture
def noted(world: World, tmp_path: Path) -> World:
    """world 再登记一个 Obsidian 批注的来源 obsidian-lark（里格 lark）。"""
    path = tmp_path / "sources.yaml"
    sources = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources["sources"]["obsidian-lark"] = {**sources["sources"]["waker-lark"], "may_carry": [], "default_domain": ["lark"]}
    path.write_text(yaml.safe_dump(sources, allow_unicode=True), encoding="utf-8")
    return World(world.data, Settings.from_env()).at(NOON)


def test_a_retract_of_a_released_original_says_the_copy_is_still_out(noted: World, capsys: pytest.CaptureFixture[str]) -> None:
    """主人在 Obsidian 云雀格写了一条批注，后来叫机器人放到群里、确认了、放出去了；再后来在 Obsidian 里删了它，一轮里 javmem retract
    把里面那句撤了。外面那份照旧在群里（独立的一份，D387），可原来 retract 把 withdraw 的报告整个扔了，谁都不知道：现在跟手动撤回一样说一声
    （带撤的命令），算要看的（退出码 1）。"""
    from javmem.application.governance import retract
    from javmem.infrastructure.storage.raw_index import sentence_hash

    feed(noted, "obsidian-lark", chat("obsidian-lark", ("09:00", f"我：{RENT}"), domain="[lark]", packet_id=NOTE))
    owner_releases(noted, RENT)
    assert scan(noted).released == [1] and seen_outside(noted, "三楼租金")
    line = [sentence_hash("我", RENT)]
    item = {"source": "obsidian-lark", "operation": "retract", "package_id": "obsidian-lark-0002",
            "record_id": "page-a:0001:retract", "target_package": "obsidian-lark-0001", "target_record": "page-a:0001",
            "versions": [{"target_package": "obsidian-lark-0001", "target_record": "page-a:0001", "packets": [NOTE],
                          "speaker": "我", "said_at": f"{DAY}T09:00:00+08:00", "line": line, "digests": line, "kept": 0}]}
    retract.deliver_slip(retract.queue_dir(noted.settings.library("prod")), item, made_by="测试", now=NOON)
    capsys.readouterr()
    assert main(["retract", "--library", "prod"]) == 1
    out = capsys.readouterr().out
    rows = noted.rows("SELECT withdrawn_at FROM raw_sentences WHERE packet_id = ?", NOTE)
    assert rows and all(row["withdrawn_at"] is not None for row in rows)  # 里面那句撤了
    assert seen_outside(noted, "三楼租金")  # 外面那份照旧在群里
    assert f"要看：{STILL_OUT}" in out


@pytest.mark.parametrize("how", ["withdraw", "purge"])
def test_the_withdraw_and_purge_commands_print_that_the_copy_is_still_out(world: World, capsys: pytest.CaptureFixture[str],
                                                                           how: str) -> None:
    """手动撤回、彻底删除里面那句所在的包：报告里早就有这一栏（复审第 4 条），可命令行只在 --json、--report 里带出来，平常打的字里没有；
    现在平常也打出来（退出码照旧）。"""
    manager_said(world)
    manager_confirms(world)
    scan(world)
    packet = f"{DAY}_0902_waker-lark"
    if how == "purge":  # 彻底删除只删撤回了的包
        from javmem.application.governance.withdraw import withdraw

        withdraw(world.settings, "prod", packets=[packet])
    capsys.readouterr()
    assert main([how, "--library", "prod", "--packet", packet, *(["--yes"] if how == "purge" else [])]) == 0
    assert STILL_OUT in capsys.readouterr().out
