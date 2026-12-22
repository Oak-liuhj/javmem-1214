"""隔轮撤回（D482）：照撤回单撤。撤回单是 feed12 写的（convert12 --refs 认出来的目标），一条撤回、改正指着的一条一张，里面是目标那条
连同它一路改过来的每一版：投成的新包号、说话人、说话时刻、那一句每一小句的指纹、要撤的小句指纹。javmem retract 核同一来源、在它的
新包里认准那一句（同一个人、同一分钟、连着的小句一字不差，只在一个新包里），再照手动点名撤回一句（withdraw --sentence）撤。
例子都是编的。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from helpers import SHANGHAI, World, build_packet

from javmem.application.extraction.write import WriteLock
from javmem.application.governance import retract
from javmem.application.governance.withdraw import export_records, purge, unwithdraw, withdraw
from javmem.infrastructure.storage.raw_index import MOVED_CAUSE, sentence_hash
from javmem.interfaces.commands.cli import main

A = "2026-11-08_2330_desk-bot"
B = "2026-11-09_2330_desk-bot"
NOW = datetime(2026, 11, 10, 9, 0, tzinfo=SHANGHAI)
LINE = "老周下周到上海。下午三点的车。"
PARTS = ["老周下周到上海。", "下午三点的车。"]


def chat(packet_id: str, *lines: str, day: str = "2026-11-08", times: list[str] | None = None, revision: int = 1) -> str:
    """一个编的对话包：每一句 10:00、10:01……说的（times 给了就照它）；revision 给了是这个包的第几版。"""
    clock = times or [f"10:{number:02d}" for number in range(len(lines))]
    body = "## 原话 · 10:00\n" + "".join(f"- [{at}] {line}\n" for at, line in zip(clock, lines))
    return build_packet(packet_id=packet_id, created_at=f"{day}T23:30:00+08:00", covers_from=f"{day}T00:00:00+08:00",
                        covers_to=f"{day}T23:30:00+08:00", body=body, **({"revision": revision} if revision != 1 else {}))


def take(world: World, *packets: str) -> None:
    for packet in packets:
        world.drop("inbox/desk-bot", packet)
    world.intake()


def version(packets: list[str], texts: list[str], *, speaker: str = "我", line: list[str] | None = None,
            said: str = "2026-11-08T10:00:00+08:00", target: tuple[str, str] = ("desk-a-001", "r1")) -> dict:
    """撤回单的一版：那一句（line，不给就是 texts）在 said 那一分钟说的，要撤 texts 那几小句。"""
    return {"target_package": target[0], "target_record": target[1], "packets": packets, "speaker": speaker, "said_at": said,
            "line": [sentence_hash(speaker, text) for text in (line or texts)],
            "digests": [sentence_hash(speaker, text) for text in texts], "kept": len(line or texts) - len(texts)}


def slip(world: World, packets: list[str], texts: list[str], *, speaker: str = "我", name: str = "r1", source: str = "desk-bot",
         at: datetime = NOW, said: str = "2026-11-08T10:00:00+08:00", line: list[str] | None = None,
         versions: list[dict] | None = None) -> Path:
    item = {"source": source, "operation": "retract", "package_id": "desk-a-002", "record_id": "x-1",
            "target_package": "desk-a-001", "target_record": name,
            "versions": versions or [version(packets, texts, speaker=speaker, line=line, said=said, target=("desk-a-001", name))]}
    return retract.deliver_slip(retract.queue_dir(world.settings.library("prod")), item, made_by="测试", now=at)


def lines_of(world: World, packet_id: str, speaker: str = "我") -> list[dict]:
    """账本里这个包里这个人说的每一句话各一版（要撤整句）。冻结、共享那几条测试用：包是别的测试的编法，时刻照账本取。"""
    found: dict[tuple[int, int], list] = {}
    for row in world.rows("SELECT section_no, line_no, text, said_at FROM raw_sentences WHERE packet_id = ? AND speaker = ?"
                          " AND section_kind = 'raw' ORDER BY seq", packet_id, speaker):
        found.setdefault((row["section_no"], row["line_no"]), []).append(row)
    return [version([packet_id], [row["text"] for row in rows], speaker=speaker, said=rows[0]["said_at"]) for rows in found.values()]


def withdrawn(world: World) -> dict[str, bool]:
    return {f"{row['speaker']}：{row['text']}": row["withdrawn_at"] is not None for row in world.rows(
        "SELECT speaker, text, withdrawn_at FROM raw_sentences ORDER BY packet_id, seq")}


def by_packet(world: World) -> list[tuple[str, str, bool]]:
    return [(row["packet_id"], f"{row['speaker']}：{row['text']}", row["withdrawn_at"] is not None) for row in world.rows(
        "SELECT packet_id, speaker, text, withdrawn_at FROM raw_sentences ORDER BY packet_id, seq")]


def run(world: World, **options: object) -> retract.RetractReport:
    return retract.run(world.at(NOW).settings, "prod", **options)


def queue(world: World, folder: str = "") -> list[str]:
    return world.files(f"retract/{folder}" if folder else "retract")


def kinds(world: World, at: datetime = NOW) -> list[str]:
    from javmem.application.operations.patrol import patrol_report

    return sorted(item.kind for item in patrol_report(world.at(at).settings).items if item.kind.startswith("retract_"))


def test_a_slip_withdraws_the_line_like_naming_it(world: World) -> None:
    """撤了的就是点名撤回那一句（cause 空，D482 第 1 件）；同一包别的话不动；单子挪进 _done。"""
    take(world, chat(A, f"我：{LINE}", "小李：好的，我记下了。", "我：别的话。"))
    slip(world, [A], PARTS)
    report = run(world)
    assert [one.status for one in report.slips] == [retract.WITHDRAWN]
    assert withdrawn(world) == {"我：老周下周到上海。": True, "我：下午三点的车。": True, "小李：好的，我记下了。": False, "我：别的话。": False}
    assert {row["cause"] for row in world.rows("SELECT cause FROM withdrawn_sentences")} == {None}
    assert queue(world) == ["_done/desk-bot/" + report.slips[0].name]
    done = json.loads((world.data / "retract" / "_done" / "desk-bot" / report.slips[0].name).read_text(encoding="utf-8"))
    assert done["result"]["status"] == retract.WITHDRAWN and len(done["result"]["sentences"]) == 2


def test_only_the_sentences_it_asks_for(world: World) -> None:
    """改正：认准了那一句，只撤要撤的那几小句（新的里还有的不撤）。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], ["老周下周到上海。"], line=PARTS)
    run(world)
    assert withdrawn(world) == {"我：老周下周到上海。": True, "我：下午三点的车。": False}


def test_a_packet_not_yet_received_waits_then_goes(world: World) -> None:
    """目标包还没收进来：单子留着；收进来以后那一回就撤。"""
    take(world, chat(A, "我：别的话。"))
    slip(world, [B], PARTS, said="2026-11-09T10:00:00+08:00")
    assert [one.status for one in run(world).slips] == [retract.WAITING]
    assert len(queue(world)) == 1 and not queue(world, "_done")
    take(world, chat(B, f"我：{LINE}", day="2026-11-09"))
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert withdrawn(world) == {"我：别的话。": False, "我：老周下周到上海。": True, "我：下午三点的车。": True}


def test_fingerprints_that_do_not_match_fail_and_touch_nothing(world: World) -> None:
    """包在、那一句对不上（转换配置改过、那句话不在了）：不撤不猜，挪进 _failed，巡检报。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], ["老周下周到北京。"])
    report = run(world)
    assert [(one.status, one.reason) for one in report.slips] == [(retract.FAILED, retract.UNMATCHED)]
    assert not any(withdrawn(world).values())
    assert queue(world, "_failed") == ["desk-bot/" + report.slips[0].name]


def test_only_the_named_speakers_words(world: World) -> None:
    """同一包里别人同一分钟一字不差说了同样的话：指纹带说话人，只撤这个人的。"""
    take(world, chat(A, f"我：{LINE}", f"小李：{LINE}", times=["10:00", "10:00"]))
    slip(world, [A], PARTS)
    run(world)
    assert withdrawn(world) == {"我：老周下周到上海。": True, "我：下午三点的车。": True,
                                "小李：老周下周到上海。": False, "小李：下午三点的车。": False}


@pytest.mark.parametrize("packet", ["2026-11-08_2330_books-bot", "2026-11-08_2330_desk-bot-old", "../2026-11-08_2330_desk-bot"])
def test_another_sources_packet_is_refused(world: World, packet: str) -> None:
    """一个来源只撤自己的：撤回单放在哪个来源底下，目标包号就得是那个来源的。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [packet], [LINE])
    report = run(world)
    assert [(one.status, one.reason) for one in report.slips] == [(retract.FAILED, retract.OTHER_SOURCE)]
    assert not any(withdrawn(world).values())


# ---------- 复审第 3 条：只撤那一句，别的新包里一样的话不碰 ----------


def test_the_same_words_in_a_sibling_packet_are_not_touched(world: World) -> None:
    """一个 1.2 包拆成了两个新包：撤的那一句在头一个里，后一个里主人另一句一字不差的“好的。”不跟着撤（手动点名也碰不到它）。"""
    first, second = A, A + "_2"
    take(world, chat(first, "我：好的。老周下周到上海。"), chat(second, "我：好的。", times=["10:02"]))
    slip(world, [first, second], ["好的。", "老周下周到上海。"])
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert by_packet(world) == [(first, "我：好的。", True), (first, "我：老周下周到上海。", True), (second, "我：好的。", False)]


def test_the_same_line_in_two_packets_is_not_guessed(world: World) -> None:
    """同一个人、同一分钟、一字不差的那一句在两个新包里都有：不知道是哪一处，不猜，挪进 _failed。"""
    take(world, chat(A, f"我：{LINE}"), chat(A + "_2", f"我：{LINE}"))
    slip(world, [A, A + "_2"], PARTS)
    report = run(world)
    assert [(one.status, one.reason) for one in report.slips] == [(retract.FAILED, retract.AMBIGUOUS)]
    assert not any(withdrawn(world).values())


def test_the_same_line_twice_in_one_packet_is_withdrawn(world: World) -> None:
    """同一个新包里有两处：withdraw 本来就把同一包里同一个人一字不差的一起标，挑哪一处都一样，照撤。"""
    take(world, chat(A, f"我：{LINE}", f"我：{LINE}", times=["10:00", "10:00"]))
    slip(world, [A], PARTS)
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert all(withdrawn(world).values())


def test_a_line_said_at_another_minute_is_not_it(world: World) -> None:
    take(world, chat(A, f"我：{LINE}", times=["10:05"]))
    slip(world, [A], PARTS)
    assert [(one.status, one.reason) for one in run(world).slips] == [(retract.FAILED, retract.UNMATCHED)]


def test_part_of_a_longer_line_is_not_it(world: World) -> None:
    """那一句得一整句对上：别的话里含着这几小句的不算。"""
    take(world, chat(A, f"我：{LINE}还有别的。"))
    slip(world, [A], PARTS)
    assert [(one.status, one.reason) for one in run(world).slips] == [(retract.FAILED, retract.UNMATCHED)]


# ---------- 复审第 1 条：一张单子几版，一起撤 ----------


def test_every_version_goes_together(world: World) -> None:
    """改了再删：头一版（A）和改过的那一版（B）一起撤，一张单子。"""
    take(world, chat(A, f"我：{LINE}"), chat(B, "我：老周下周到北京。下午三点的车。", day="2026-11-09"))
    versions = [version([B], ["老周下周到北京。", "下午三点的车。"], said="2026-11-09T10:00:00+08:00", target=("desk-a-002", "c1")),
                version([A], ["下午三点的车。"], line=PARTS)]
    slip(world, [], [], versions=versions)
    report = run(world)
    assert [one.status for one in report.slips] == [retract.WITHDRAWN] and len(report.slips[0].sentences) == 3
    assert by_packet(world) == [(A, "我：老周下周到上海。", False), (A, "我：下午三点的车。", True),
                                (B, "我：老周下周到北京。", True), (B, "我：下午三点的车。", True)]


def test_a_version_that_does_not_match_goes_aside_and_the_rest_is_withdrawn(world: World) -> None:
    """一版对不上（打码表、转换配置改过）：那一版另成一张挪进 _failed，认得准的照撤（D482 复审二第 2 条）。"""
    take(world, chat(A, f"我：{LINE}"), chat(B, "我：别的话。", day="2026-11-09"))
    versions = [version([B], ["老周下周到北京。"], said="2026-11-09T10:00:00+08:00", target=("desk-a-002", "c1")),
                version([A], PARTS)]
    path = slip(world, [], [], versions=versions)
    report = run(world)
    assert sorted((one.status, one.reason) for one in report.slips) == [(retract.FAILED, retract.UNMATCHED), (retract.WITHDRAWN, None)]
    assert withdrawn(world) == {"我：老周下周到上海。": True, "我：下午三点的车。": True, "我：别的话。": False}
    (aside,) = queue(world, "_failed")
    assert aside != f"desk-bot/{path.name}" and queue(world, "_done") == [f"desk-bot/{path.name}"]
    split = json.loads((world.data / "retract" / "_failed" / aside).read_text(encoding="utf-8"))
    assert [one["target_record"] for one in split["versions"]] == ["c1"] and split["result"]["reason"] == retract.UNMATCHED


def test_a_version_still_on_its_way_waits_alone(world: World) -> None:
    """一版的包还没收进来：别的几版先撤，单子改成只剩它、留在队里；它收进来那一回再撤（复审二第 2 条）。"""
    take(world, chat(A, f"我：{LINE}"))
    versions = [version([B], ["老周下周到北京。"], said="2026-11-09T10:00:00+08:00", target=("desk-a-002", "c1")),
                version([A], PARTS)]
    path = slip(world, [], [], versions=versions)
    report = run(world)
    assert [(one.status, len(one.sentences), one.left) for one in report.slips] == [(retract.WITHDRAWN, 2, 1)]
    assert all(withdrawn(world).values())
    left = json.loads(path.read_text(encoding="utf-8"))
    assert [one["target_record"] for one in left["versions"]] == ["c1"] and left["last"]["status"] == retract.WAITING
    assert [len(one["sentences"]) for one in left["done"]] == [2]
    take(world, chat(B, "我：老周下周到北京。", day="2026-11-09"))
    assert [(one.status, len(one.sentences), one.left) for one in run(world).slips] == [(retract.WITHDRAWN, 1, None)]
    assert all(withdrawn(world).values()) and queue(world, "_done") == [f"desk-bot/{path.name}"]


def test_fifty_counts_different_words_not_copies(world: World) -> None:
    """一段改过几回再删：没改的那几句每一版都有一份，50 句照不同的话数，同一句在几个老包里只算一句（复审二第 1 条）。"""
    same = [f"第{number}件事办完了。" for number in range(1, 6)]
    days = [f"2026-11-{number:02d}" for number in range(1, 11)]
    packets = [f"{day}_2330_desk-bot" for day in days]
    take(world, *(chat(packet, f"我：{''.join(same)}第{number}版。", day=day) for number, (packet, day) in enumerate(zip(packets, days))))
    versions = [version([packet], [*same, f"第{number}版。"], said=f"{day}T10:00:00+08:00", target=(f"desk-a-{number:03d}", f"v{number}"))
                for number, (packet, day) in enumerate(zip(packets, days))]
    slip(world, [], [], versions=versions)
    report = run(world)
    assert [(one.status, len(one.sentences), one.words) for one in report.slips] == [(retract.WITHDRAWN, 60, 15)]
    assert all(withdrawn(world).values())


def test_already_named_sentences_are_not_named_again(world: World) -> None:
    """早就点名撤回了的那几句：不再交给 withdraw、不算进 50 句，单子算办完。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], PARTS)
    run(world)
    slip(world, [A], PARTS, name="r2")
    report = run(world)
    assert [(one.status, one.sentences) for one in report.slips] == [(retract.WITHDRAWN, [])]
    assert len(queue(world, "_done")) == 2


# ---------- D496：挪了格的不算点名撤回；同一包里另一条还在的批注也写着的先不撤 ----------


def test_moved_words_are_withdrawn_without_blocking_bot_repeats(world: World) -> None:
    """批注跨来源挪了格：旧格那一份整条撤；新格还说着的那句照 MOVED_CAUSE 撤，不算点名撤回，Bot 以后原样复述不挡；真删掉的那句照旧挡
    （Bot 复述只比 8 个字以上的话）。"""
    from javmem.application.governance.withdraw import MOVED_CAUSE

    still, gone = "老周下周二到上海虹桥站。", "下午三点从公司出发去车站。"
    take(world, chat(A, f"我：{still}{gone}"))
    moved = version([A], [still, gone])
    moved["moved"] = [sentence_hash("我", still)]
    slip(world, [], [], versions=[moved])
    report = run(world)
    assert [(one.status, len(one.sentences), one.moved) for one in report.slips] == [(retract.WITHDRAWN, 2, 1)]
    causes = {row["sentence_hash"]: row["cause"] for row in world.rows("SELECT sentence_hash, cause FROM withdrawn_sentences")}
    assert causes == {sentence_hash("我", still): MOVED_CAUSE, sentence_hash("我", gone): None}
    later = "2026-11-11_2330_desk-bot"
    take(world, chat(later, f"desk-bot：{still}", f"desk-bot：{gone}", day="2026-11-11"))
    rows = world.rows("SELECT text, withdrawn_at FROM raw_sentences WHERE packet_id = ? ORDER BY seq", later)
    assert [(row["text"], row["withdrawn_at"] is not None) for row in rows] == [(still, False), (gone, True)]


STILL, GONE = "老周下周二到上海虹桥站。", "下午三点从公司出发去车站。"  # 挪了格、新格里还说着的；真删掉的（编的）


def causes(world: World) -> dict[str, object]:
    return {row["sentence_hash"]: row["cause"] for row in world.rows("SELECT sentence_hash, cause FROM withdrawn_sentences")}


def moved_slip(world: World) -> None:
    take(world, chat(A, f"我：{STILL}{GONE}"))
    moved = version([A], [STILL, GONE])
    moved["moved"] = [sentence_hash("我", STILL)]
    slip(world, [], [], versions=[moved])


def test_a_slip_retried_after_a_failed_move_keeps_moved_words_moved(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """头一回撤成了，单子挪不进 _done（被杀毒、索引占着），照说好的留在原地，下一回再办：挪走撤的那句记录照旧是 moved，Bot 以后原样
    复述照旧不挡。原来下一回 _settle 把撤过的一律当点名撤回再点一遍，moved 改成了点名的，退不回来（0.13.0 发版前复审第 4 条）。"""
    moved_slip(world)

    def stuck(*_: object) -> None:
        raise PermissionError("被占着")

    with monkeypatch.context() as patch:
        patch.setattr(retract, "_write_json", stuck)
        first = run(world)
    assert first.problems and len(queue(world)) == 1
    assert causes(world) == {sentence_hash("我", STILL): MOVED_CAUSE, sentence_hash("我", GONE): None}
    run(world)
    assert len(queue(world, "_done")) == 1
    assert causes(world) == {sentence_hash("我", STILL): MOVED_CAUSE, sentence_hash("我", GONE): None}
    later = "2026-11-11_2330_desk-bot"  # Bot 以后原样复述新格里还说着的那句：不挡
    take(world, chat(later, f"desk-bot：{STILL}", day="2026-11-11"))
    rows = world.rows("SELECT text, withdrawn_at FROM raw_sentences WHERE packet_id = ? ORDER BY seq", later)
    assert [(row["text"], row["withdrawn_at"] is not None) for row in rows] == [(STILL, False)]


def test_a_slip_retried_after_the_process_died_keeps_moved_words_moved(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """同一个口子另一种来法：撤回提交了，进程在挪单子以前没了（一轮被掐、关机），单子照旧在队里，下一轮再办。"""
    moved_slip(world)

    def died(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(retract, "_finish", died)
        with pytest.raises(KeyboardInterrupt):
            run(world)
    assert len(queue(world)) == 1 and causes(world)[sentence_hash("我", STILL)] == MOVED_CAUSE
    run(world)
    assert causes(world) == {sentence_hash("我", STILL): MOVED_CAUSE, sentence_hash("我", GONE): None}


def test_a_line_another_live_note_still_says_is_spared(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """删一条批注：同一包里另一条还在的批注也写着一字不差的“待跟进。”，这一句先不撤（撤一处两处都没了），记个数、打一行，不算要看的
    （D496）。单子挪进 _kept，巡检不报。"""
    take(world, chat(A, "我：买牛奶。待跟进。", "我：周五开会。待跟进。", times=["10:00", "10:05"]))
    path = slip(world, [A], ["买牛奶。", "待跟进。"])
    capsys.readouterr()
    assert main(["retract", "--library", "prod"]) == 0
    out = capsys.readouterr().out
    assert "1 句同一包里另一条还在的话也说着，先不撤" in out and "要看" not in out
    assert by_packet(world) == [(A, "我：买牛奶。", True), (A, "我：待跟进。", False), (A, "我：周五开会。", False), (A, "我：待跟进。", False)]
    assert queue(world, "_kept") == [f"desk-bot/{path.name}"] and kinds(world, NOW + timedelta(days=5)) == []


def test_when_the_other_note_goes_too_the_shared_line_goes(world: World) -> None:
    """先不撤的那一句：同一包里那一条以后也删了，两处一起撤，先前那张从 _kept 挪进 _done。"""
    take(world, chat(A, "我：买牛奶。待跟进。", "我：周五开会。待跟进。", times=["10:00", "10:05"]))
    first = slip(world, [A], ["买牛奶。", "待跟进。"])
    run(world)
    slip(world, [A], ["周五开会。", "待跟进。"], name="n2", said="2026-11-08T10:05:00+08:00")
    report = run(world)
    assert [(one.status, one.spared) for one in report.slips] == [(retract.WITHDRAWN, [])]
    assert all(withdrawn(world).values()) and not queue(world, "_kept")
    assert f"_done/desk-bot/{first.name}" in queue(world)


def test_a_kept_correction_is_released_when_the_other_note_goes(world: World) -> None:
    """改正留着没改的那句（新的里还说着），又有一句同一包里另一条也写着、先不撤：那一条后来删了，两处一起撤，_kept 里那张挪进 _done；
    留着没改的那句照旧留着（复审第三眼第 2 条：放行只看先不撤的那几句）。"""
    take(world, chat(A, "我：早上去银行。待跟进。下午三点开会。", "我：周五交报告。待跟进。", times=["10:00", "10:05"]))
    first = slip(world, [A], ["待跟进。", "下午三点开会。"], line=["早上去银行。", "待跟进。", "下午三点开会。"])
    run(world)
    assert queue(world, "_kept") == [f"desk-bot/{first.name}"]
    slip(world, [A], ["周五交报告。", "待跟进。"], name="n2", said="2026-11-08T10:05:00+08:00")
    run(world)
    assert by_packet(world) == [(A, "我：早上去银行。", False), (A, "我：待跟进。", True), (A, "我：下午三点开会。", True),
                                (A, "我：周五交报告。", True), (A, "我：待跟进。", True)]
    assert not queue(world, "_kept") and f"_done/desk-bot/{first.name}" in queue(world)


def test_what_a_correction_still_says_keeps_another_notes_copy(world: World) -> None:
    """同一回：一张是改正（“早上去银行。”新的里还说着、留着），一张删了另一条也写着“早上去银行。”的批注。改正留着的那句还算数，
    删掉的那条里那句照 D496 先不撤，不把改正留着的那句一起撤掉（复审第三眼第 2 条：protected 只算要撤的）。"""
    take(world, chat(A, "我：早上去银行。下午三点开会。", "我：早上去银行。周五交报告。", times=["10:00", "10:05"]))
    slip(world, [A], ["下午三点开会。"], line=["早上去银行。", "下午三点开会。"])
    slip(world, [A], ["早上去银行。", "周五交报告。"], name="n2", said="2026-11-08T10:05:00+08:00")
    run(world)
    assert by_packet(world) == [(A, "我：早上去银行。", False), (A, "我：下午三点开会。", True),
                                (A, "我：早上去银行。", False), (A, "我：周五交报告。", True)]


def test_a_kept_slip_that_no_longer_matches_is_set_aside_not_released(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """_kept 里的单子，老包来了新一版、那一句认不出来了（这里改了说的时刻；补包改了说话人也一样）：原来当成“先不撤的都撤了”悄悄挪进
    _done，先不撤的那一句不再受保护，同一包里那一条以后删了，它也照 D496 先不撤，两处都留着、谁都不报。现在挪进 _failed 报出来，要撤就
    手动撤（D482 第十五节第 4 条）。"""
    take(world, chat(A, "我：买牛奶。待跟进。", "我：周五开会。待跟进。", times=["10:00", "10:05"]))
    first = slip(world, [A], ["买牛奶。", "待跟进。"])
    run(world)
    assert queue(world, "_kept") == [f"desk-bot/{first.name}"]
    take(world, chat(A, "我：买牛奶。待跟进。", "我：周五开会。待跟进。", times=["10:01", "10:05"], revision=2))
    second = slip(world, [A], ["周五开会。", "待跟进。"], name="n2", said="2026-11-08T10:05:00+08:00")
    capsys.readouterr()
    assert main(["retract", "--library", "prod"]) == 1
    out = capsys.readouterr().out
    assert f"desk-bot/{first.name}：先不撤的 1 句认不出来了（unmatched" in out
    assert f"desk-bot/{second.name}：撤了 1 句，1 句同一包里另一条还在的话也说着，先不撤" in out
    assert by_packet(world) == [(A, "我：买牛奶。", True), (A, "我：待跟进。", False), (A, "我：周五开会。", True), (A, "我：待跟进。", False)]
    assert queue(world, "_failed") == [f"desk-bot/{first.name}"] and queue(world, "_kept") == [f"desk-bot/{second.name}"]
    assert not queue(world, "_done") and kinds(world) == [retract.PATROL_FAILED]
    failed = json.loads((world.data / "retract" / "_failed" / "desk-bot" / first.name).read_text(encoding="utf-8"))
    assert failed["result"]["reason"] == retract.UNMATCHED and len(failed["result"]["spared"]) == 1


def test_two_notes_deleted_together_take_the_shared_line(world: World) -> None:
    take(world, chat(A, "我：买牛奶。待跟进。", "我：周五开会。待跟进。", times=["10:00", "10:05"]))
    slip(world, [A], ["买牛奶。", "待跟进。"])
    slip(world, [A], ["周五开会。", "待跟进。"], name="n2", said="2026-11-08T10:05:00+08:00")
    report = run(world)
    assert sorted(one.status for one in report.slips) == [retract.WITHDRAWN, retract.WITHDRAWN]
    assert all(withdrawn(world).values()) and not queue(world, "_kept")


# ---------- 复审第 2 条：一条指着几条，一条一张 ----------


def test_one_record_with_two_targets_is_two_slips(world: World) -> None:
    take(world, chat(A, "我：老周下周到上海。", "我：下午三点的车。", "我：别的话。"))
    first = slip(world, [A], ["老周下周到上海。"], name="r1")
    second = slip(world, [A], ["下午三点的车。"], name="r2", said="2026-11-08T10:01:00+08:00")
    assert first != second and len(queue(world)) == 2
    run(world)
    assert withdrawn(world) == {"我：老周下周到上海。": True, "我：下午三点的车。": True, "我：别的话。": False}


def test_a_whole_withdrawn_packet_keeps_the_line_when_it_comes_back(world: World) -> None:
    """目标包整包撤回过：照点名撤回把这一句也记上，以后解除整包撤回，它也不回来（别的话回来）。"""
    take(world, chat(A, f"我：{LINE}", "我：别的话。"))
    withdraw(world.settings, "prod", packets=[A])
    slip(world, [A], PARTS)
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    unwithdraw(world.settings, "prod", [A])
    world.intake()
    assert withdrawn(world) == {"我：老周下周到上海。": True, "我：下午三点的车。": True, "我：别的话。": False}


def test_moved_words_in_a_whole_withdrawn_packet_stay_gone_when_it_comes_back(world: World) -> None:
    """旧格那个包整包撤回着，挪了格的那条照挪走撤：这一批别处还说着的那句也记上（cause 是 moved），真删掉的照点名撤回记；以后解除整包撤回，
    两句都不回来，别的话回来（D482 第十五节第 4 条 withdraw._resolve：原来整包撤回着的 moved 不记，解除以后那句又回到旧格）。"""
    from javmem.application.governance.withdraw import MOVED_CAUSE

    still, gone = "老周下周二到上海虹桥站。", "下午三点从公司出发去车站。"
    take(world, chat(A, f"我：{still}{gone}", "我：别的话。"))
    withdraw(world.settings, "prod", packets=[A])
    moved = version([A], [still, gone])
    moved["moved"] = [sentence_hash("我", still)]
    slip(world, [], [], versions=[moved])
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    causes = {row["sentence_hash"]: row["cause"] for row in world.rows("SELECT sentence_hash, cause FROM withdrawn_sentences")}
    assert causes == {sentence_hash("我", still): MOVED_CAUSE, sentence_hash("我", gone): None}
    unwithdraw(world.settings, "prod", [A])
    world.intake()
    assert withdrawn(world) == {f"我：{still}": True, f"我：{gone}": True, "我：别的话。": False}


def test_a_purged_packet_is_done(world: World) -> None:
    take(world, chat(A, f"我：{LINE}"))
    withdraw(world.settings, "prod", packets=[A])
    purge(world.settings, "prod", A)
    slip(world, [A], [LINE])
    assert [one.status for one in run(world).slips] == [retract.PURGED]
    assert len(queue(world, "_done")) == 1


def _withdrawn_before_arrival(world: World, *packets: str) -> None:
    """整本重建时导进来的整包撤回记录：包号在 withdrawn_packets 里，包一直没收进来。"""
    conn = world.ledger()
    try:
        conn.executemany("INSERT INTO withdrawn_packets (packet_id, withdrawn_at) VALUES (?, ?)",
                         [(packet, "2026-11-09T12:00:00+08:00") for packet in packets])
        conn.commit()
    finally:
        conn.close()


# ---------- D508：新包整包撤回着、一直没收进来（整本重建以后），单子等它回来，回来那一轮照常认、照常撤 ----------


def test_a_packet_withdrawn_before_it_arrived_waits_for_it_to_come_back(world: World) -> None:
    """整包撤回着、一直没收进来：不当场记点名撤回（记的时候包不在账本里，看不到同一包里另一条还在的批注，D496 ② 绕过去），单子留在队里
    等那个包解除撤回、重投回来，不报巡检、不进 _failed、什么都不记。回来那一轮收件以后跑一回 retract，删掉的那句照常撤，同一包别的话
    照常（D508；以前当场记，D482 复审二第 5 条）。"""
    take(world, chat(A, "我：别的话。"))
    _withdrawn_before_arrival(world, B)
    path = slip(world, [B], PARTS, said="2026-11-09T10:00:00+08:00")
    assert [(one.status, one.parked) for one in run(world).slips] == [(retract.WAITING, 1)]
    assert queue(world) == [f"desk-bot/{path.name}"] and kinds(world, NOW + timedelta(days=5)) == []
    assert world.rows("SELECT count(*) FROM withdrawn_sentences")[0][0] == 0
    unwithdraw(world.settings, "prod", [B])
    take(world, chat(B, f"我：{LINE}", "我：今天的话。", day="2026-11-09"))
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert withdrawn(world) == {"我：别的话。": False, "我：老周下周到上海。": True, "我：下午三点的车。": True, "我：今天的话。": False}
    assert queue(world, "_done") == [f"desk-bot/{path.name}"]


def test_several_held_back_packets_wait_and_the_line_is_found_once_they_are_back(world: World) -> None:
    """拆开的几个新包都整包撤回着、没收进来：认不准那一句在哪一包，不记，也不进 _failed，等它们回来（D508；以前挪进 _failed）。回来以后
    照常认，在哪一包撤哪一包。"""
    take(world, chat(A, "我：别的话。"))
    _withdrawn_before_arrival(world, B, B + "_2")
    slip(world, [B, B + "_2"], PARTS, said="2026-11-09T10:00:00+08:00")
    assert [(one.status, one.parked) for one in run(world).slips] == [(retract.WAITING, 1)]
    assert not queue(world, "_failed") and world.rows("SELECT count(*) FROM withdrawn_sentences")[0][0] == 0
    unwithdraw(world.settings, "prod", [B, B + "_2"])
    take(world, chat(B, "我：前一段的话。", day="2026-11-09", times=["09:00"]), chat(B + "_2", f"我：{LINE}", day="2026-11-09"))
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert by_packet(world)[1:] == [(B, "我：前一段的话。", False), (B + "_2", "我：老周下周到上海。", True), (B + "_2", "我：下午三点的车。", True)]


def test_the_one_held_back_packet_left_is_where_the_line_is_once_it_is_back(world: World) -> None:
    """拆开的两个新包：头一个收进来了、里面没有那一句；另一个整包撤回着没收进来：等它回来再认，撤在它里面（D508；以前当场记点名撤回）。"""
    take(world, chat(B, "我：别的话。", day="2026-11-09"))
    _withdrawn_before_arrival(world, B + "_2")
    slip(world, [B, B + "_2"], PARTS, said="2026-11-09T10:00:00+08:00")
    assert [(one.status, one.parked) for one in run(world).slips] == [(retract.WAITING, 1)]
    assert world.rows("SELECT count(*) FROM withdrawn_sentences")[0][0] == 0
    unwithdraw(world.settings, "prod", [B + "_2"])
    take(world, chat(B + "_2", f"我：{LINE}", day="2026-11-09"))
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert {row[0] for row in world.rows("SELECT packet_id FROM withdrawn_sentences")} == {B + "_2"}


def test_a_line_another_live_note_still_says_is_spared_when_the_packet_comes_back(world: World) -> None:
    """等包解除撤回的单子，包回来那一轮照常认：同一包里另一条还在的批注也写着一字不差的“待跟进。”（Obsidian 每条都带的标签句就是这样），
    这一句先不撤、单子进 _kept（D496 ②）。当场记点名撤回的话，两处会一起撤，单句撤回又退不回来（D508）。"""
    take(world, chat(A, "我：别的话。"))
    _withdrawn_before_arrival(world, B)
    path = slip(world, [B], ["买牛奶。", "待跟进。"], said="2026-11-09T10:00:00+08:00")
    assert [(one.status, one.parked) for one in run(world).slips] == [(retract.WAITING, 1)]
    unwithdraw(world.settings, "prod", [B])
    take(world, chat(B, "我：买牛奶。待跟进。", "我：周五开会。待跟进。", day="2026-11-09", times=["10:00", "10:05"]))
    assert [(one.status, len(one.spared)) for one in run(world).slips] == [(retract.WITHDRAWN, 1)]
    assert by_packet(world)[1:] == [(B, "我：买牛奶。", True), (B, "我：待跟进。", False), (B, "我：周五开会。", False), (B, "我：待跟进。", False)]
    assert queue(world, "_kept") == [f"desk-bot/{path.name}"]


def test_moved_words_wait_too_and_go_as_moved_when_the_packet_comes_back(world: World) -> None:
    """等包解除撤回的那一版带着 moved（挪了格、删了重写，这一批别处还说着）：回来那一轮照 MOVED_CAUSE 撤，不算点名撤回，Bot 以后原样
    复述不挡；真删掉的照点名撤回（以前当场一律记点名撤回，D482 第十五节第 4 条、D508）。"""
    from javmem.application.governance.withdraw import MOVED_CAUSE

    still, gone = "老周下周二到上海虹桥站。", "下午三点从公司出发去车站。"
    take(world, chat(A, "我：别的话。"))
    _withdrawn_before_arrival(world, B)
    moved = version([B], [still, gone], said="2026-11-09T10:00:00+08:00")
    moved["moved"] = [sentence_hash("我", still)]
    slip(world, [], [], versions=[moved])
    assert [(one.status, one.parked) for one in run(world).slips] == [(retract.WAITING, 1)]
    unwithdraw(world.settings, "prod", [B])
    take(world, chat(B, f"我：{still}{gone}", day="2026-11-09"))
    assert [(one.status, one.moved) for one in run(world).slips] == [(retract.WITHDRAWN, 1)]
    causes = {row["sentence_hash"]: row["cause"] for row in world.rows("SELECT sentence_hash, cause FROM withdrawn_sentences")}
    assert causes == {sentence_hash("我", still): MOVED_CAUSE, sentence_hash("我", gone): None}


def test_a_packet_that_never_comes_back_keeps_its_slip_waiting_quietly(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """包一直不解除撤回：单子就一直等着，不报错、不进 _failed、不报巡检（不加新的巡检种类，D508）。javmem retract --list 数得出等包解除
    撤回的几张、各等了多久；只看，什么都不动。"""
    take(world, chat(A, "我：别的话。"))
    _withdrawn_before_arrival(world, B)
    path = slip(world, [B], PARTS, said="2026-11-09T10:00:00+08:00")
    run(world)
    later = NOW + timedelta(days=30)
    report = retract.run(world.at(later).settings, "prod")
    assert [(one.status, one.parked) for one in report.slips] == [(retract.WAITING, 1)] and not report.attention
    assert queue(world) == [f"desk-bot/{path.name}"] and kinds(world, later) == []
    listed = retract.listing(world.settings.library("prod"), later)
    assert [(one.place, one.name, one.status, round(one.days or 0)) for one in listed] == [("", path.name, retract.PARKED, 30)]
    before = path.read_bytes()
    capsys.readouterr()
    assert main(["retract", "--library", "prod", "--list"]) == 0
    out = capsys.readouterr().out
    assert "等包解除撤回 1 张" in out and f"desk-bot/{path.name}：等包解除撤回，等了" in out
    assert path.read_bytes() == before


def test_more_than_fifty_sentences_wait_for_a_look(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """一张单子要撤 50 句以上的先压着（D482 第 6 件），报出来；看过了 --approve 放行。"""
    many = "".join(f"第{number}件事办完了。" for number in range(1, 52))
    take(world, chat(A, f"我：{many}"))
    texts = [f"第{number}件事办完了。" for number in range(1, 52)]
    path = slip(world, [A], texts)
    report = run(world)
    assert [one.status for one in report.slips] == [retract.HELD] and not any(withdrawn(world).values())
    assert queue(world, "_held") == [f"desk-bot/{path.name}"]
    capsys.readouterr()
    assert main(["retract", "--library", "prod", "--approve", path.name]) == 0
    assert all(withdrawn(world).values()) and queue(world, "_done") == [f"desk-bot/{path.name}"]


def test_a_held_slip_does_not_lend_its_lines_to_another(world: World) -> None:
    """同一回两张单子都要撤同一包里的“待跟进。”，一张要撤的超过 50 句压进 _held：它那一处等人看、还没撤，不算“也是删掉的”，另一张照
    D496 ② 先不撤那一句、进 _kept（D482 第十五节第 4 条：原来 protected 在定压不压以前算，压着的那张那一处被另一张一起撤掉）。看过了
    放行，两处一起撤，_kept 那张挪进 _done。"""
    many = [f"第{number}件事办完了。" for number in range(1, 52)]
    take(world, chat(A, f"我：{''.join(many)}待跟进。", "我：周五开会。待跟进。", times=["10:00", "10:05"]))
    big = slip(world, [A], [*many, "待跟进。"])
    small = slip(world, [A], ["周五开会。", "待跟进。"], name="n2", said="2026-11-08T10:05:00+08:00")
    report = run(world)
    assert sorted((one.name, one.status) for one in report.slips) == sorted([(big.name, retract.HELD), (small.name, retract.WITHDRAWN)])
    lines = by_packet(world)
    assert not any(gone for _, _, gone in lines[:51])
    assert lines[51:] == [(A, "我：待跟进。", False), (A, "我：周五开会。", True), (A, "我：待跟进。", False)]
    assert queue(world, "_held") == [f"desk-bot/{big.name}"] and queue(world, "_kept") == [f"desk-bot/{small.name}"]
    assert main(["retract", "--library", "prod", "--approve", big.name]) == 0
    assert all(gone for _, _, gone in by_packet(world)) and not queue(world, "_kept")
    assert sorted(queue(world, "_done")) == sorted([f"desk-bot/{big.name}", f"desk-bot/{small.name}"])


def test_busy_leaves_the_slip_for_next_time(world: World) -> None:
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], PARTS)
    with WriteLock(world.data):
        report = run(world)
    assert report.busy and len(queue(world)) == 1 and not any(withdrawn(world).values())
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]


def test_a_bad_slip_is_set_aside(world: World) -> None:
    folder = retract.queue_dir(world.settings.library("prod")) / "desk-bot"
    folder.mkdir(parents=True)
    (folder / "bad.json").write_text("{不是 JSON", encoding="utf-8")
    report = run(world)
    assert [(one.status, one.reason) for one in report.slips] == [(retract.FAILED, retract.BAD_SLIP)]
    assert queue(world, "_failed") == ["desk-bot/bad.json"]


@pytest.mark.parametrize("change", [{"versions": []}, {"target_record": ""},
                                    {"versions": [{**version([A], PARTS), "digests": [sentence_hash("我", "别的。")]}]},
                                    {"versions": [{**version([A], PARTS), "said_at": "2026-11-08 10:00"}]}])
def test_a_slip_written_wrong_is_set_aside(world: World, change: dict) -> None:
    """写法不对的（没有版本、没写目标、要撤的不在那一句里、时刻没带时区）：挪进 _failed（bad_slip）。"""
    path = slip(world, [A], PARTS)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, **change}, ensure_ascii=False), encoding="utf-8")
    assert [(one.status, one.reason) for one in run(world).slips] == [(retract.FAILED, retract.BAD_SLIP)]


def test_a_slip_under_an_unregistered_source_is_set_aside(world: World) -> None:
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], [LINE], source="nobody-bot")
    report = run(world)
    assert [(one.status, one.reason) for one in report.slips] == [(retract.FAILED, retract.OTHER_SOURCE)]


def test_the_same_record_written_twice_is_one_slip(world: World) -> None:
    """feed12 重跑同一个包（投完、没来得及记就断了）：同一条撤回再写一遍是覆盖，不多一张。"""
    take(world, chat(A, f"我：{LINE}"))
    first = slip(world, [A], [LINE])
    second = slip(world, [A], [LINE])
    assert first == second and len(queue(world)) == 1


def test_bot_saying_it_again_is_held_back(world: World) -> None:
    """撤回单撤的算点名撤回（D482 第 1 件）：撤回以后才打的包里 Bot 原样又说的挡住；主人自己再说的照样算数。"""
    take(world, chat(A, "我：青柚那批瓷砖改到十二月九号到港。"))
    slip(world, [A], ["青柚那批瓷砖改到十二月九号到港。"])
    run(world)
    later = "2026-11-11_2330_desk-bot"
    take(world, chat(later, "desk-bot：青柚那批瓷砖改到十二月九号到港。", "我：青柚那批瓷砖改到十二月九号到港。", day="2026-11-11"))
    rows = world.rows("SELECT speaker, withdrawn_at FROM raw_sentences WHERE packet_id = ? ORDER BY seq", later)
    assert [(row["speaker"], row["withdrawn_at"] is not None) for row in rows] == [("desk-bot", True), ("我", False)]


def test_a_rebuild_keeps_what_was_retracted(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """整本重建：撤回记录照旧导出、导进，新账本收包时照记录标上。"""
    take(world, chat(A, f"我：{LINE}", "我：别的话。"))
    slip(world, [A], PARTS)
    run(world)
    records = export_records(world.settings, "prod")
    fresh_dir = tmp_path / "fresh"
    fresh_dir.mkdir()
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(fresh_dir))
    from javmem.shared.runtime.config import Settings

    fresh = World(fresh_dir, Settings.from_env())
    withdraw(fresh.settings, "prod", records=records)
    take(fresh, chat(A, f"我：{LINE}", "我：别的话。"))
    assert withdrawn(fresh) == {"我：老周下周到上海。": True, "我：下午三点的车。": True, "我：别的话。": False}


# ---------- 复审第 7、8 条：巡检、--dismiss、挪不动 ----------


def test_waiting_more_than_three_days_is_reported(world: World) -> None:
    """目标包一直没来：3 天以后巡检报（D482 第 5 件）。失败的、压着的也报。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [B], [LINE], name="w", at=NOW - timedelta(days=4))
    slip(world, [A], ["对不上的话。"], name="f")
    run(world)
    assert kinds(world) == [retract.PATROL_FAILED, retract.PATROL_WAITING]


def test_busy_for_days_is_reported_apart_from_waiting(world: World) -> None:
    """队里 3 天以上、最近一回是被占着没撤成的：报 retract_busy，不说“等目标包”（复审第 7 条）。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], PARTS, at=NOW - timedelta(days=4))
    with WriteLock(world.data):
        run(world)
    assert kinds(world) == [retract.PATROL_BUSY]
    run(world)
    assert kinds(world) == []


def test_dismiss_moves_a_slip_to_done_from_anywhere(world: World) -> None:
    """--dismiss：队里的、_failed 里的、_held 里的都挪进 _done 留痕，巡检就不报了。"""
    take(world, chat(A, f"我：{LINE}"))
    waiting = slip(world, [B], [LINE], name="w", at=NOW - timedelta(days=4))
    failed = slip(world, [A], ["对不上的话。"], name="f")
    run(world)
    assert kinds(world) == [retract.PATROL_FAILED, retract.PATROL_WAITING]
    assert main(["retract", "--library", "prod", "--dismiss", waiting.name, "--dismiss", failed.name]) == 0
    assert kinds(world) == [] and sorted(queue(world)) == sorted(f"_done/desk-bot/{one.name}" for one in (waiting, failed))
    done = json.loads((world.data / "retract" / "_done" / "desk-bot" / failed.name).read_text(encoding="utf-8"))
    assert done["result"]["status"] == retract.DISMISSED and done["result"]["reason"] == retract.FAILED_DIR
    assert not any(withdrawn(world).values())


@pytest.mark.parametrize("name", ["nothing.json", "../x.json", "*.json"])
def test_dismissing_what_is_not_there_says_so(world: World, name: str) -> None:
    slip(world, [B], [LINE])
    assert main(["retract", "--library", "prod", "--dismiss", name]) == 2
    assert len(queue(world)) == 1


def test_a_slip_that_cannot_be_moved_stays_and_is_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """单子挪不进 _done（被别的程序开着）：留在原地、报出来；下一回再挪，撤过的不再撤。"""
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], PARTS)

    def stuck(*_: object) -> None:
        raise PermissionError("被占着")

    with monkeypatch.context() as patch:
        patch.setattr(retract, "_write_json", stuck)
        report = run(world)
    assert report.problems and report.attention and len(queue(world)) == 1 and all(withdrawn(world).values())
    again = run(world)
    assert [(one.status, one.sentences) for one in again.slips] == [(retract.WITHDRAWN, [])] and not again.problems
    assert len(queue(world, "_done")) == 1


def test_patrol_does_not_trip_on_a_slip_moved_away(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """巡检读到一半单子被挪走了（别的在撤）：不报错，下一回照那时的样子报。"""
    gone = retract.queue_dir(world.settings.library("prod")) / "desk-bot" / "gone.json"
    monkeypatch.setattr(retract, "_slips", lambda _: [("desk-bot", gone)])
    assert retract.patrol_items(world.settings.library("prod"), NOW) == []


# ---------- 一轮里：收件以后、抽取以前 ----------


@pytest.mark.parametrize(("code", "look"), [(0, False), (1, True), (3, True)])
def test_a_round_runs_it_after_intake_when_slips_wait(world: World, code: int, look: bool) -> None:
    """队里有单子：收件以后、抽取以前跑 javmem retract；没单子不跑（一轮的段落不变）。它出什么事都不停这一轮。"""
    from test_cycle import Stages, ok_extract, ok_write
    from test_cycle import run as run_round

    settings = world.at(NOW).settings
    stages = Stages(extract=(0, ok_extract()), write=(0, ok_write()))
    run_round(settings, stages)
    assert stages.names() == ["intake", "extract", "write"]
    take(world, chat(A, f"我：{LINE}"))
    slip(world, [A], PARTS)
    stages = Stages(retract=code, extract=(0, ok_extract()), write=(0, ok_write()))
    result, said = run_round(settings, stages)
    assert stages.names() == ["intake", "retract", "extract", "write"]
    assert stages.call("retract") == ["retract", "--library", "prod"]
    assert (result == 1) == look


# ---------- 跟冻结、共享怎么相处：跟手动点名撤回一句一样 ----------


def test_a_frozen_fact_whose_line_is_retracted_asks_him(world: World) -> None:
    """冻结的事实，证据就是撤回单撤的那一句：藏起来进“证据都撤回了”的待确认，照旧问主人（D482 第 3 件）。"""
    from test_withdrawn_facts import packet
    from test_withdrawn_facts import run as write_days

    from javmem.application.governance.review import freeze

    write_days(world, (1, "我：青柚那批瓷砖 12-09 到港。"))
    (fact,) = [str(row[0]) for row in world.rows("SELECT fact_id FROM facts")]
    freeze(world.settings, "prod", [fact])
    slip(world, [], [], versions=lines_of(world, packet(1)))
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert world.rows("SELECT withdrawn_at FROM facts WHERE fact_id = ?", fact)[0][0] is not None
    reasons = [json.loads(row[0]).get("reason") for row in world.rows("SELECT claims FROM review_queue WHERE decided_at IS NULL")]
    assert reasons == ["evidence_withdrawn"]


def test_a_shared_fact_whose_line_is_retracted_is_hidden_and_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """点名共享出去的那条照的就是撤回单撤的那一句：跟手动撤回一样，藏起来、问主人（B3）。"""
    from share_world import build
    from test_share_follow import DESK_ID, general_sees, open_share_reviews, shared, state

    world = build(tmp_path, monkeypatch)
    shared(world)
    assert general_sees(world) != []
    slip(world, [], [], versions=lines_of(world, DESK_ID))
    assert [one.status for one in run(world).slips] == [retract.WITHDRAWN]
    assert state(world) == "hidden" and general_sees(world) == []
    assert [kind for _, kind in open_share_reviews(world)] == ["share_origin_withdrawn"]
