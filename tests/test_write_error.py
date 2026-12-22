"""一个窗口写账出错，只停它那个包，别的照写（H3.23 A6）：它的事务整个撤掉，包标成 failed、原因是“写账出错”，巡检、一轮的记录里
看得到，下一回写账再试。账本、磁盘自己出的错（锁住、磁盘满）换一个窗口也一样，照旧整个停下。话都是编的，不调模型。"""

from __future__ import annotations

import json
import sqlite3
from itertools import combinations
from pathlib import Path

import pytest
from helpers import World
from test_cycle import NOW, Stages, ok_extract, ok_write, run, status
from test_queue_failed import failed_items
from test_rebuild import rebuild, snapshot, stocked  # noqa: F401 - stocked 是夹具
from test_write import checked_items, day_packet, deliver, ship_extract, write

from javmem.application.extraction.write import LedgerWriter
from javmem.application.operations.patrol import extraction_message
from javmem.infrastructure.storage.ledger import open_ledger
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

WRITE = ["write", "--library", "prod", "--fake", "--fake-embeddings"]
DAYS = ("2026-11-01", "2026-11-03", "2026-11-05")
LINES = ("我：越南那批订单 11-15 出货。", "我：越南那批订单改到 11-20 出货。", "我：越南那批订单又改到 11-25 出货。")


def packet_id(day: str) -> str:
    return f"{day}_2330_desk-bot"


def states(world: World) -> dict[str, tuple[str, str | None]]:
    return {row["packet_id"][:10]: (row["extraction"], row["extraction_note"])
            for row in world.rows("SELECT packet_id, extraction, extraction_note FROM packets ORDER BY packet_id")}


def break_windows_of(monkeypatch: pytest.MonkeyPatch, days: tuple[str, ...], error: Exception) -> None:
    """这几天的包的窗口，写到重算那一步（说法、实体都写下了以后）抛这个错。"""
    real = LedgerWriter._refresh_relations

    def broken(self, identities, ambiguous, now):  # noqa: ANN001, ANN202
        rows = self.conn.execute("SELECT DISTINCT window_id FROM fact_claims WHERE rowid ="
                                 " (SELECT max(rowid) FROM fact_claims)").fetchall()
        if any(row["window_id"].startswith(packet_id(day)) for row in rows for day in days):
            raise error
        return real(self, identities, ambiguous, now)

    monkeypatch.setattr(LedgerWriter, "_refresh_relations", broken)


def content(world: World) -> dict[str, list[tuple]]:
    """账本里记着的东西，不带写的时刻、自动编的号。"""
    wanted = {
        "facts": "fact_id, content, attribute, as_of, status, superseded_by, scope_partitions",
        "fact_claims": "claim_id, fact_id, window_id, content, proofs",
        "entities": "entity_id, canonical_name, type",
        "aliases": "entity_id, alias",
        "evidence": "fact_id, sentence_id, quote",
        "packets": "packet_id, extraction, extraction_note",
    }
    return {table: sorted(map(tuple, world.rows(f"SELECT {columns} FROM {table}")), key=repr) for table, columns in wanted.items()}


def test_one_bad_window_leaves_the_other_packets_written(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """中间那一包的窗口出错：前后两包照写、改成 done，它标 failed、一个字都没写进去；退出码 1，说得出是哪种错、在哪一行，不带错里的话。"""
    deliver(world, *(day_packet(day, line) for day, line in zip(DAYS, LINES)))
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    secret = "账本里不该打出来的一句"
    break_windows_of(monkeypatch, (DAYS[1],), RuntimeError(secret))
    capsys.readouterr()
    summary = tmp_path / "summary.json"
    assert main([*WRITE, "--summary", str(summary)]) == 1
    said = capsys.readouterr()
    assert states(world) == {DAYS[0]: ("done", None), DAYS[1]: ("failed", "write_error=1"), DAYS[2]: ("done", None)}
    assert world.rows("SELECT count(*) AS n FROM fact_claims WHERE window_id LIKE ?", f"{packet_id(DAYS[1])}%")[0]["n"] == 0
    found = json.loads(summary.read_text(encoding="utf-8"))["this_run"]
    assert [name.partition("（")[0] for name in found["windows_write_failed"]] == ["RuntimeError"]
    assert found["packets_failed"] == 1 and found["packets_done"] == 2
    assert found["windows_written"] == 2
    assert found["claims"] == world.rows("SELECT count(*) AS n FROM fact_claims")[0]["n"]  # 撤掉的那几条不算进这一回写了多少
    assert "写账出错" in said.out and "RuntimeError" in said.out
    assert secret not in said.out + said.err + summary.read_text(encoding="utf-8")


def test_patrol_says_it_is_the_write_not_the_extraction(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(world, day_packet(DAYS[0], LINES[0]))
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    with monkeypatch.context() as patch:
        break_windows_of(patch, (DAYS[0],), KeyError("x"))
        assert main(WRITE) == 1
    items = failed_items(world)
    assert [item.packet_id for item in items] == [packet_id(DAYS[0])]
    assert "写账出错 1 段" in items[0].message and "抽取失败" not in items[0].message
    assert "--retry-failed" not in items[0].message  # 抽出来的都在，重调模型没用
    assert main(WRITE) == 0  # 毛病没了，下一回写账就写上，不用重抽
    assert states(world) == {DAYS[0]: ("done", None)} and failed_items(world) == []


def test_patrol_still_says_retry_when_another_window_needs_it() -> None:
    message = extraction_message("P", "format_error=1;write_error=2")
    assert "格式错 1 段" in message and "写账出错 2 段" in message and "--retry-failed" in message


@pytest.mark.parametrize("bad", [days for size in range(1, 4) for days in combinations(DAYS, size)])
def test_written_later_the_ledger_is_the_same_as_without_the_error(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, bad: tuple[str, ...]
) -> None:
    """哪几个包的窗口出错都一样：下一回写上以后，账和一回就写成的一字不差。"""
    packets = [day_packet(day, line) for day, line in zip(DAYS, LINES)]
    deliver(world, *packets)
    with monkeypatch.context() as patch:
        break_windows_of(patch, bad, ValueError("x"))
        write(world, ship_extract).close()
    assert {day for day, (state, _) in states(world).items() if state == "failed"} == set(bad)
    write(world, ship_extract).close()
    late = content(world)

    other = tmp_path / "once"
    other.mkdir()
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(other))
    once = World(other.resolve(), Settings.from_env())
    deliver(once, *packets)
    write(once, ship_extract).close()
    assert late == content(once)


def test_the_other_windows_of_the_same_packet_are_written_once(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """一个包两个窗口、后一个出错：前一个照写，包不算写完；下一回只补出错的那一个。"""
    long = "，".join(["这一句是编的、凑字数用的"] * 40)
    deliver(world, day_packet(DAYS[0], LINES[0], *(f"我：第 {n} 段，{long}。" for n in range(12)), LINES[1]))
    real = LedgerWriter.write_window
    written: list[str] = []

    def counted(self, item, vectors, *, done=()):  # noqa: ANN001, ANN202
        if item.window.window_id == bad["id"]:
            raise sqlite3.IntegrityError("UNIQUE constraint failed: relations.relation_id")
        written.append(item.window.window_id)
        return real(self, item, vectors, done=done)

    monkeypatch.setattr(LedgerWriter, "write_window", counted)
    windows = [item.window.window_id for item in checked_items(world, ship_extract)]
    assert len(windows) > 1
    bad = {"id": windows[-1]}
    write(world, ship_extract).close()
    assert states(world)[DAYS[0]] == ("failed", "write_error=1")
    first = [window for window in written if world.rows("SELECT 1 FROM fact_claims WHERE window_id = ?", window)]
    assert windows[0] in first
    written.clear()
    bad["id"] = ""
    write(world, ship_extract).close()
    assert states(world)[DAYS[0]] == ("done", None)
    assert windows[0] not in written and windows[-1] in written


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database or disk is full"), sqlite3.DatabaseError("malformed"), OSError("x")])
def test_a_ledger_or_disk_error_still_stops_the_whole_run(
    world: World, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """账本锁住、磁盘满、库坏了：换一个窗口也一样，整个停下（退出码 5），后面的包留着排队，不标 failed。"""
    deliver(world, *(day_packet(day, line) for day, line in zip(DAYS, LINES)))
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    break_windows_of(monkeypatch, (DAYS[1],), error)
    assert main(WRITE) == 5
    assert states(world) == {DAYS[0]: ("done", None), DAYS[1]: ("queued", None), DAYS[2]: ("queued", None)}


def test_a_packet_without_windows_that_cannot_be_cleaned_stops_alone(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """一个窗口都没有的包，收尾清它以前的窗口时出错：只有它没写完，别的没有窗口的包照样 done。"""
    deliver(world, *(day_packet(day, 'desk-bot：{"type": "system_event", "name": "rename"}') for day in DAYS[:2]))
    real = LedgerWriter.drop_stale_windows

    def broken(self, packet, keep):  # noqa: ANN001, ANN202
        if packet == packet_id(DAYS[0]):
            raise RuntimeError("x")
        return real(self, packet, keep)

    monkeypatch.setattr(LedgerWriter, "drop_stale_windows", broken)
    write(world, lambda window: None).close()
    assert states(world) == {DAYS[0]: ("failed", "write_error=1"), DAYS[1]: ("done", None)}


def test_what_the_writer_remembers_is_dropped_with_the_window(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """出错的窗口撤掉以后，写账的人脑子里记着的待确认也要作废：不然后面的窗口照着一条没写进去的待确认判。"""
    deliver(world, *(day_packet(day, line) for day, line in zip(DAYS, LINES)))
    dropped: list[bool] = []
    real = LedgerWriter.reviews_changed

    def noted(self) -> None:  # noqa: ANN001
        dropped.append(self.conn.in_transaction)
        real(self)

    break_windows_of(monkeypatch, (DAYS[1],), RuntimeError("x"))
    monkeypatch.setattr(LedgerWriter, "reviews_changed", noted)
    write(world, ship_extract).close()
    assert False in dropped  # 事务撤掉以后（不在事务里）作废过一次


# ---------- 一轮的记录、整本重建 ----------


def test_the_round_says_which_error_and_goes_on(world: World) -> None:
    settings = world.at(NOW).settings
    found = {**ok_write(), "this_run": {"windows_without_result": 0, "packets_failed": 1,
                                        "windows_write_failed": {"RuntimeError（write.py:3304）": 1}}}
    code, said = run(settings, Stages(extract=(0, ok_extract()), write=(1, found)))
    assert code == 1
    line = next(line for line in said if "写账出错" in line)
    assert "1 个窗口" in line and "RuntimeError（write.py:3304）" in line
    assert any("写账出错" in line for line in status(world)["last"]["attention"])  # type: ignore[index]
    assert not any("写账说有要看的" in line for line in said)  # 说清楚了，不再补那一句笼统的


def test_a_rebuild_stops_at_the_write_and_goes_on_from_there(
    stocked: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """整本重建：有窗口没写上就停在写账这一步——后面导主人的决定要对着写全了的账；毛病没了再跑一遍，接着写、接着导。"""
    import javmem.application.operations.rebuild as rb

    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    real = rb.javmem
    broken = {"on": True}
    ran: list[tuple[str, str]] = []

    def flaky(env, log, *args, **kwargs):  # noqa: ANN001, ANN202
        code, out = real(env, log, *args, **kwargs)
        ran.append((args[0], args[args.index("--library") + 1] if "--library" in args else ""))
        if args[0] == "write" and broken["on"]:
            path = Path(args[args.index("--summary") + 1])
            found = json.loads(path.read_text(encoding="utf-8"))
            found["this_run"].update(windows_write_failed={"IntegrityError（write.py:1）": 1}, packets_waiting=1, packets_failed=1)
            path.write_text(json.dumps(found), encoding="utf-8")
            return 1, out
        return code, out

    monkeypatch.setattr(rb, "javmem", flaky)
    report = tmp_path / "report.json"
    args = ("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report))
    assert rebuild(*args) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and not {"review", "entities"} & {step for step, _ in ran}
    assert any("写账出错" in line and "IntegrityError" in line for line in found["problems"])
    broken["on"] = False
    ran.clear()
    assert rebuild(*args) == 0
    assert ("write", "prod") in ran and ("extract", "prod") not in ran  # 从写账接着来，不重抽
    assert json.loads(report.read_text(encoding="utf-8"))["finished"] is True


def test_the_ledger_is_not_left_in_a_transaction(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(world, day_packet(DAYS[0], LINES[0]))
    break_windows_of(monkeypatch, (DAYS[0],), RuntimeError("x"))
    conn = write(world, ship_extract)
    assert not conn.in_transaction
    conn.close()
    other = open_ledger(world.settings.library("prod"))  # 别的连接照样写得进去
    other.execute("BEGIN IMMEDIATE")
    other.execute("ROLLBACK")
    other.close()
