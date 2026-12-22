"""整本重建（H3.1，D244 ④）：javmem rebuild 拿一份备份快照，用这一份代码把原包重新收、抽、写成一个新的数据目录。

样例都是编的（和备份的测试同一批话）；模型、向量都用假的（extract --fake、write --fake --fake-embeddings）。
重建的每一步起子进程跑 javmem（和手动跑的一样），所以这些测试慢一点。
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
from helpers import World
from test_write import day_packet, deliver

from javmem.application.operations.rebuild import child_env, current_packets, parse_dry_run
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

P1 = "2026-11-01_2330_desk-bot"
P2 = "2026-11-02_2330_desk-bot"
P3 = "2026-11-03_2330_desk-bot"
PACKETS = [
    day_packet("2026-11-01", "我：越南那批订单 11-15 出货。", "我：老周 9 点到仓库。"),
    day_packet("2026-11-02", "我：老周 9 点到仓库。", "我：报价 12.5 美元。"),
    day_packet("2026-11-03", "我：样品下周寄出。"),
]


def rows(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def current_facts(ledger: Path) -> set[tuple[str, int]]:
    return {(content, frozen) for content, frozen in rows(
        ledger, "SELECT content, frozen FROM facts WHERE withdrawn_at IS NULL")}


@pytest.fixture
def stocked(world: World) -> World:
    deliver(world, *PACKETS)
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    return world


def snapshot(world: World, tmp_path: Path) -> Path:
    staging = tmp_path / "snapshot"
    assert main(["backup", "--to", str(staging)]) == 0
    return staging


def rebuild(*args: str) -> int:
    return main(["rebuild", *args])


def test_rebuild_carries_facts_frozen_marks_and_withdrawals(stocked: World, tmp_path: Path) -> None:
    assert main(["withdraw", "--library", "prod", "--packet", P3]) == 0
    ledger = stocked.settings.library("prod").db_path
    fact = rows(ledger, "SELECT fact_id FROM facts WHERE withdrawn_at IS NULL ORDER BY fact_id")[0][0]
    assert main(["freeze", "--library", "prod", "--fact", fact]) == 0
    before = current_facts(ledger)
    assert (rows(ledger, f"SELECT content FROM facts WHERE fact_id = '{fact}'")[0][0], 1) in before
    # 造的包天和天之间差半小时，这条测的不是缺口：先标看过了（不然撤回的那一包挨着的缺口换上以后不报了，记成要看）
    assert main(["patrol", "--ack-kind", "daily_gap"]) == 0
    staging = snapshot(stocked, tmp_path)

    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0

    new_ledger = target / "ledger" / "prod.db"
    assert current_facts(new_ledger) == before  # 冻结标记跟过来了
    assert {row[0] for row in rows(new_ledger, "SELECT packet_id FROM packets WHERE state = 'current'")} == {P1, P2}
    assert {row[0] for row in rows(new_ledger, "SELECT packet_id FROM withdrawn_packets")} == {P3}
    # 撤回过的包不跟进新的数据目录（连跳过的副本都没有）
    assert not [path for path in (target / "archive").rglob("*") if P3 in path.name]
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True and found["exit"] == 0
    assert found["libraries"]["prod"]["packets"] == 2 and found["libraries"]["prod"]["withdrawn_skipped"] == 1
    assert found["libraries"]["prod"]["extract"]["new"] == 0  # 结果库拷过来了，键对得上的不再调模型
    assert (target / "l3" / "l3.db").is_file() and (target / "vectors" / "vectors.db").is_file()


def test_rebuild_resumes_and_a_second_run_does_nothing_new(stocked: World, tmp_path: Path) -> None:
    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings") == 0
    state = json.loads((target / "rebuild" / "state.json").read_text(encoding="utf-8"))
    assert state["finished"] is True and state["libraries"]["prod"]["done"] == [
        "withdrawals", "packets", "extract", "write", "entities", "decisions", "acks"]
    log = (target / "rebuild" / "steps.log").read_text(encoding="utf-8")
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings") == 0
    assert (target / "rebuild" / "steps.log").read_text(encoding="utf-8") == log  # 都做过了，一条命令都不再跑


def test_rebuild_dry_run_stops_after_intake_and_the_real_run_goes_on(stocked: World, tmp_path: Path) -> None:
    staging = snapshot(stocked, tmp_path)
    empty = tmp_path / "no-caches"
    empty.mkdir()
    target = tmp_path / "rebuilt"
    report = tmp_path / "dry.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--caches", str(empty), "--dry-run",
                   "--json", str(report)) == 1
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and found["stopped"] == "dry_run"
    assert found["libraries"]["prod"]["dry_run"]["to_call"] > 0  # 没给结果库：每个窗口都要调
    assert rows(target / "ledger" / "prod.db", "SELECT count(*) FROM facts")[0][0] == 0  # 没写账
    assert rebuild("--from", str(staging), "--to", str(target), "--caches", str(empty), "--fake",
                   "--fake-embeddings") == 0  # 接着建：同一个 --caches
    assert rows(target / "ledger" / "prod.db", "SELECT count(*) FROM facts WHERE withdrawn_at IS NULL")[0][0] > 0


def test_rebuild_stops_when_a_packet_is_rejected(stocked: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    staging = snapshot(stocked, tmp_path)
    sources = Path(str(stocked.settings.sources_file))
    other = tmp_path / "sources-without-desk-bot.yaml"
    text = sources.read_text(encoding="utf-8")
    assert "desk-bot" in text
    other.write_text(text.replace("desk-bot", "desk-bot-renamed"), encoding="utf-8")
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(other))  # 来源登记改过：快照里的包这一份收不下
    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and "收包没收全" in found["problems"][0]
    state = json.loads((target / "rebuild" / "state.json").read_text(encoding="utf-8"))
    assert "packets" not in state["libraries"]["prod"]["done"]


@pytest.mark.parametrize("where", ["live", "inside-snapshot", "foreign"])
def test_rebuild_refuses_unsafe_targets(stocked: World, tmp_path: Path, where: str) -> None:
    staging = snapshot(stocked, tmp_path)
    if where == "live":
        target = stocked.data
    elif where == "inside-snapshot":
        target = staging / "rebuilt"
    else:
        target = tmp_path / "somebody-else"
        target.mkdir()
        (target / "keep.txt").write_text("别人的东西", encoding="utf-8")
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings") == 2
    if where == "foreign":
        assert sorted(path.name for path in target.iterdir()) == ["keep.txt"]


def test_rebuild_needs_a_budget_for_real_extraction(stocked: World, tmp_path: Path) -> None:
    staging = snapshot(stocked, tmp_path)
    assert rebuild("--from", str(staging), "--to", str(tmp_path / "rebuilt")) == 2
    assert not (tmp_path / "rebuilt").exists()


def test_rebuild_refuses_a_half_built_target_from_another_snapshot(stocked: World, tmp_path: Path) -> None:
    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(staging), "--to", str(target), "--dry-run") == 1
    deliver(stocked, day_packet("2026-11-04", "我：样品下周寄出。"))
    other = tmp_path / "snapshot-2"
    assert main(["backup", "--to", str(other)]) == 0
    assert rebuild("--from", str(other), "--to", str(target), "--fake", "--fake-embeddings") == 2


def test_child_env_drops_graph_and_query_log_settings(tmp_path: Path) -> None:
    env = child_env(tmp_path, {"JAVMEM_GRAPH_NEO4J_PASSWORD": "x", "JAVMEM_GRAPH_NEO4J_URI": "bolt://127.0.0.1:7688",
                                "JAVMEM_QUERY_LOG": "logs/query-log.jsonl", "JAVMEM_DATA_DIR": "elsewhere",
                                "JAVMEM_TOKEN_LEDGER": "ledger.csv", "JAVMEM_SOURCES_FILE": "sources.yaml"})
    assert not [key for key in env if key.startswith("JAVMEM_GRAPH_NEO4J")]
    assert "JAVMEM_QUERY_LOG" not in env
    assert env["JAVMEM_GRAPH_SYNC"] == "off" and env["JAVMEM_DATA_DIR"] == str(tmp_path)
    assert env["JAVMEM_TOKEN_LEDGER"] == "ledger.csv" and env["JAVMEM_SOURCES_FILE"] == "sources.yaml"


def test_current_packets_skips_old_revisions_and_skipped_copies(tmp_path: Path) -> None:
    archive = tmp_path / "archive"
    for relative in ("2026/11/a.md", "2026/11/a.r1.md", "skipped/b.md", "2026/12/c.md"):
        (archive / relative).parent.mkdir(parents=True, exist_ok=True)
        (archive / relative).write_text("x", encoding="utf-8")
    assert [path.name for path in current_packets(archive)] == ["a.md", "c.md"]


def test_parse_dry_run_reads_the_printed_line() -> None:
    line = "12 个窗口：存过的 7，不发的 private 1，打码没打干净或者太长不发的 0，要调的 4，一共 3456 字（不算提示词）"
    assert parse_dry_run(line) == {"windows": 12, "stored": 7, "to_call": 4, "chars": 3456}
    assert parse_dry_run("什么都没有") is None


# ---------- 审阅第一轮（review-1）查出来的，写成测试 ----------

MARK = "样品下周寄出"  # 只在 P3 里


def q(path: Path, sql: str, *params: object) -> list[tuple]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def windows_with_mark(store: Path) -> int:
    return q(store, "SELECT count(*) FROM windows WHERE input_text LIKE ?", f"%{MARK}%")[0][0]


def test_stale_caches_do_not_bring_withdrawn_and_purged_text_back(stocked: World, tmp_path: Path) -> None:
    """S1：建的那一份是早先的快照，后来撤回、彻底删除了的包，它的原文不能跟着结果库回到新的那一套、换上以后的正式库。"""
    snap1 = snapshot(stocked, tmp_path)
    build = tmp_path / "build"
    assert rebuild("--from", str(snap1), "--to", str(build), "--fake", "--fake-embeddings") == 0
    assert windows_with_mark(build / "l3" / "l3.db") > 0
    assert main(["withdraw", "--library", "prod", "--packet", P3]) == 0
    assert main(["purge", "--library", "prod", "--packet", P3, "--yes"]) in (0, 1)
    live_store = stocked.data / "l3" / "l3.db"
    assert windows_with_mark(live_store) == 0
    snap2 = tmp_path / "snapshot-2"
    # 造的包天和天之间差半小时，这条测的不是缺口：先标看过了（不然撤回的那一包挨着的缺口换上以后不报了，记成要看）
    assert main(["patrol", "--ack-kind", "daily_gap"]) == 0
    assert main(["backup", "--to", str(snap2)]) == 0
    final = tmp_path / "final"
    assert rebuild("--from", str(snap2), "--to", str(final), "--caches", str(build), "--fake", "--fake-embeddings") == 0
    assert windows_with_mark(final / "l3" / "l3.db") == 0
    assert MARK.encode("utf-8") not in (final / "l3" / "l3.db").read_bytes()  # 空页里也没有
    assert main(["release", "swap", "--with", str(final), "--park", str(tmp_path / "park"),
                 "--snapshot", str(snap2)]) == 0
    assert windows_with_mark(live_store) == 0


def test_a_transient_failure_does_not_stick(stocked: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """M2：头一回抽取一时没抽成、写账还有包在等，再跑一遍都好了：建完了就是 0，不留着头一回的“要看”。"""
    import javmem.application.operations.rebuild as rb

    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    real = rb.javmem
    seen = {"extract": 0, "write": 0}

    def flaky(env, log, *args, **kwargs):  # noqa: ANN001, ANN202
        code, out = real(env, log, *args, **kwargs)
        if args and args[0] in seen and "--summary" in args:
            seen[args[0]] += 1
            if seen[args[0]] == 1:
                summary = Path(args[args.index("--summary") + 1])
                found = json.loads(summary.read_text(encoding="utf-8"))
                if args[0] == "extract":
                    found["this_run"].update(failed=1, failed_by={"transport": 1})
                else:
                    found["this_run"]["packets_waiting"] = 1
                summary.write_text(json.dumps(found), encoding="utf-8")
        return code, out

    monkeypatch.setattr(rb, "javmem", flaky)
    report = tmp_path / "report.json"
    args = ("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report))
    assert rebuild(*args) == 1
    assert json.loads(report.read_text(encoding="utf-8"))["finished"] is False
    assert rebuild(*args) == 0
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True and found["attention"] == []


def test_rebuild_stops_when_a_current_packet_is_missing_from_the_archive(stocked: World, tmp_path: Path) -> None:
    """M3：快照账本里现行、没撤回的包，归档里没有文件：不能悄悄少一个包，停下、说是哪一个。"""
    import os
    import stat

    archived = next((stocked.data / "archive").rglob(f"{P2}.md"))
    os.chmod(archived, stat.S_IWRITE)
    archived.unlink()
    staging = snapshot(stocked, tmp_path)
    report = tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(tmp_path / "built"), "--fake", "--fake-embeddings",
                   "--json", str(report)) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and P2 in found["problems"][0]


def test_archive_conflict_copies_are_skipped(world: World, tmp_path: Path) -> None:
    """L2：收件留在归档里的 .conflict.md 不是现行版本：跳过、报一句，不让每回重建都停在 5。"""
    stray = world.data / "archive" / "2026" / "11" / "2026-11-04_2330_desk-bot.md"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("不是这个包", encoding="utf-8")
    deliver(world, day_packet("2026-11-04", "我：样品下周寄出。"))
    assert list((world.data / "archive").rglob("*.conflict*.md"))
    staging = snapshot(world, tmp_path)
    report = tmp_path / "report.json"
    code = rebuild("--from", str(staging), "--to", str(tmp_path / "built"), "--fake", "--fake-embeddings",
                   "--json", str(report))
    found = json.loads(report.read_text(encoding="utf-8"))
    assert code == 1 and found["finished"] is True and any("conflict" in line for line in found["attention"])


def test_a_crash_after_the_decision_import_keeps_its_report(stocked: World, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """L1：导决定那一步跑完、记做到哪以前断了：再跑不把头一回的报告（补回来、没搬的那几条）盖掉。"""
    import javmem.application.operations.rebuild as rb

    ledger = stocked.settings.library("prod").db_path
    fact = q(ledger, "SELECT f.fact_id FROM facts f WHERE f.withdrawn_at IS NULL AND EXISTS (SELECT 1 FROM evidence e"
                     " WHERE e.fact_id = f.fact_id) AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.fact_id = f.fact_id"
                     " AND e.packet_id <> ?)", P1)[0][0]
    assert main(["freeze", "--library", "prod", "--fact", fact]) == 0
    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    real = rb.javmem
    crashed: list[int] = []

    def crash_once(env, log, *args, **kwargs):  # noqa: ANN001, ANN202
        code, out = real(env, log, *args, **kwargs)
        if args[:1] == ("review",) and "--import" in args and not crashed:
            crashed.append(code)
            raise OSError("模拟导完决定就断了")
        return code, out

    monkeypatch.setattr(rb, "javmem", crash_once)
    args = ("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings")
    assert rebuild(*args) == 5
    first = (target / "rebuild" / "decisions-prod.txt").read_text(encoding="utf-8")
    assert crashed == [1] and first.strip()
    assert rebuild(*args) == 1
    assert (target / "rebuild" / "decisions-prod.txt").read_text(encoding="utf-8") == first


def test_resuming_with_other_caches_is_refused(stocked: World, tmp_path: Path) -> None:
    """L12：接着建的那一回给了别的 --caches：结果库只在头一回拷，不生效，所以拒（退出码 2），不悄悄全部重抽。"""
    staging = snapshot(stocked, tmp_path)
    empty = tmp_path / "no-caches"
    empty.mkdir()
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(staging), "--to", str(target), "--caches", str(empty), "--dry-run") == 1
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings") == 2


# ---------- 审阅第二轮（review-2）查出来的，写成测试 ----------

SECRET = "旧版里的临时口令是蓝鲸四号"  # 编的，只在 P3 第 1 版里


def chat(day: str, *lines: str, revision: int = 1, continues: str | None = None) -> str:
    from helpers import build_packet

    body = f"## 原话 · {day} 10:30–10:59\n" + "".join(f"- [10:{30 + i:02d}] {line}\n" for i, line in enumerate(lines))
    fields: dict[str, object] = dict(created_at=f"{day}T23:30:00+08:00", covers_from=f"{day}T00:00:00+08:00",
                                     covers_to=f"{day}T23:30:00+08:00", domain="[business]")
    if revision != 1:
        fields["revision"] = revision
    if continues:
        fields["continues"] = continues
    return build_packet(source="desk-bot", stamp=f"{day}_2330", body=body, **fields)


def bytes_have(path: Path, text: str) -> bool:
    found = b""
    for one in (path, path.with_name(path.name + "-wal")):
        if one.exists():
            found += one.read_bytes()
    return text.encode("utf-8") in found


def fake_round() -> None:
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0


def test_a_purged_old_revision_does_not_come_back_via_stale_caches(world: World, tmp_path: Path) -> None:
    """第二轮 S1 甲：旧版本彻底删除了（包规范第 10 节：旧版本里有没打码的口令），早先建的那一份结果库里还有它的窗口，
    换的时候不能跟着回来。"""
    deliver(world, PACKETS[0], chat("2026-11-03", f"我：{SECRET}。", "我：样品下周寄出。"))
    fake_round()
    deliver(world, chat("2026-11-03", "我：样品下周寄出。", revision=2))
    fake_round()
    snap1 = tmp_path / "snap1"
    assert main(["backup", "--to", str(snap1)]) == 0
    build = tmp_path / "build"
    assert rebuild("--from", str(snap1), "--to", str(build), "--fake", "--fake-embeddings") == 0
    assert main(["purge", "--library", "prod", "--packet", P3, "--revision", "1", "--yes"]) in (0, 1)
    live_store = world.data / "l3" / "l3.db"
    assert not bytes_have(live_store, SECRET)
    snap2 = tmp_path / "snap2"
    assert main(["backup", "--to", str(snap2)]) == 0
    final = tmp_path / "final"
    assert rebuild("--from", str(snap2), "--to", str(final), "--caches", str(build), "--fake", "--fake-embeddings") == 0
    assert not bytes_have(final / "l3" / "l3.db", SECRET)
    assert main(["release", "swap", "--with", str(final), "--park", str(tmp_path / "park"),
                 "--snapshot", str(snap2)]) == 0
    assert not bytes_have(live_store, SECRET)


def test_soft_verdicts_come_from_the_snapshot_not_the_stale_caches(stocked: World, tmp_path: Path) -> None:
    """第二轮 S1 乙：软变化的判定引着原话，撤回的那几句清不干净：不从早先建的那一份拷，从快照（正式库撤回时清过的）拷。"""
    from javmem.application.extraction.soft.verdicts import SoftStore

    with SoftStore(stocked.data / "soft") as soft:
        soft._conn.execute(
            "INSERT INTO verdicts (key, case_id, prompt_version, model, request_sha, request, output, parsed, created_at)"
            " VALUES ('k1', 'c1', 'v1', 'm', 's', ?, '{}', '{}', '2026-11-05T00:00:00+08:00')",
            ("【包日期】2026-11-03\n【新的】\n- [10:30] 我：样品下周寄出。\n",))
    snap1 = snapshot(stocked, tmp_path)
    build = tmp_path / "build"
    assert rebuild("--from", str(snap1), "--to", str(build), "--fake", "--fake-embeddings") == 0
    assert main(["withdraw", "--library", "prod", "--packet", P3]) == 0
    snap2 = tmp_path / "snap2"
    # 造的包天和天之间差半小时，这条测的不是缺口：先标看过了（不然撤回的那一包挨着的缺口换上以后不报了，记成要看）
    assert main(["patrol", "--ack-kind", "daily_gap"]) == 0
    assert main(["backup", "--to", str(snap2)]) == 0
    final = tmp_path / "final"
    assert rebuild("--from", str(snap2), "--to", str(final), "--caches", str(build), "--fake", "--fake-embeddings") == 0
    assert q(final / "soft" / "soft.db", "SELECT count(*) FROM verdicts WHERE request LIKE ?", f"%{MARK}%")[0][0] == 0
    assert not bytes_have(final / "soft" / "soft.db", MARK)


def test_scrubbing_does_not_eat_freshly_written_facts(world: World, tmp_path: Path) -> None:
    """第二轮 M1：P2 接着 P1（continues），建了以后撤回 P1。早先那一份里 P2 的窗口拿 P1 当上文：清的时候只动结果库，
    不能把新写进去的 P2 的说法删了、把 P2 改回排队。"""
    deliver(world, chat("2026-11-01", "我：越南那批订单 11-15 出货。"),
            chat("2026-11-02", "我：报价 12.5 美元。", "我：老周 9 点到仓库。", continues=P1))
    fake_round()
    snap1 = tmp_path / "snap1"
    assert main(["backup", "--to", str(snap1)]) == 0
    build = tmp_path / "build"
    assert rebuild("--from", str(snap1), "--to", str(build), "--fake", "--fake-embeddings") == 0
    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    fake_round()  # 正式库照剩下的原文把 P2 重抽了
    snap2 = tmp_path / "snap2"
    # 造的包天和天之间差半小时，这条测的不是缺口：先标看过了（不然撤回的那一包挨着的缺口换上以后不报了，记成要看）
    assert main(["patrol", "--ack-kind", "daily_gap"]) == 0
    assert main(["backup", "--to", str(snap2)]) == 0
    final = tmp_path / "final"
    assert rebuild("--from", str(snap2), "--to", str(final), "--caches", str(build), "--fake", "--fake-embeddings") == 0
    ledger = final / "ledger" / "prod.db"
    assert q(ledger, "SELECT extraction FROM packets WHERE packet_id = ? AND state = 'current'", P2)[0][0] == "done"
    p2_facts = ("SELECT count(DISTINCT e.fact_id) FROM evidence e JOIN facts f ON f.fact_id = e.fact_id"
                " WHERE e.packet_id = ? AND f.withdrawn_at IS NULL")
    assert q(ledger, p2_facts, P2)[0][0] == q(world.settings.library("prod").db_path, p2_facts, P2)[0][0] > 0


# ---------- 第三轮审阅（主会话另找人审 237d88d，review-m51）查出来的，写成测试 ----------

NAME = "蓝鲸四号"  # 编的：预处理 B 从 P3 第 1 版里学来的名字（和上面 SECRET 里的同一个）


def add_learned_item(store: Path, packet_id: str, revision: int, sentence_id: str) -> None:
    """预处理 B 从一版里学到一个名字时，结果库 preb_items 里留下的那一行。"""
    conn = sqlite3.connect(store)
    try:
        conn.execute(
            "INSERT INTO preb_items (version, name, kind, partitions, sensitive, packet_id, revision, window_id, window_sha,"
            " ref, sentence_id, sources, created_at) VALUES ('b4', ?, 'thing', '[]', '[]', ?, ?, ?, 'x', 'T1', ?, ?, ?)",
            (NAME, packet_id, revision, f"{packet_id}#w1", sentence_id,
             json.dumps([[packet_id, revision, sentence_id]]), "2026-11-03T23:40:00+08:00"))
        conn.commit()
    finally:
        conn.close()


def items_named(store: Path) -> int:
    return q(store, "SELECT count(*) FROM preb_items WHERE name = ?", NAME)[0][0]


def purged_after_build(world: World, tmp_path: Path) -> tuple[Path, Path]:
    """正式库收了 P1、P3 第 1 版（结果库里有从第 1 版学来的名字）→ 拍快照、建 build → P3 发第 2 版、彻底删除第 1 版
    （正式库连学来的名字一起忘了）→ 再拍一份快照。回 (build, 第二份快照)。"""
    deliver(world, PACKETS[0], chat("2026-11-03", "我：口令写在旧版里。", "我：样品下周寄出。"))
    fake_round()
    ledger = world.settings.library("prod").db_path
    sentence = q(ledger, "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND revision = 1 ORDER BY seq LIMIT 1",
                 P3)[0][0]
    live_store = world.data / "l3" / "l3.db"
    add_learned_item(live_store, P3, 1, sentence)
    snap1 = tmp_path / "snap1"
    assert main(["backup", "--to", str(snap1)]) == 0
    build = tmp_path / "build"
    assert rebuild("--from", str(snap1), "--to", str(build), "--fake", "--fake-embeddings") == 0
    assert items_named(build / "l3" / "l3.db") == 1  # 拍第一份快照时第 1 版还是现行的：名字跟过来是对的
    deliver(world, chat("2026-11-03", "我：样品下周寄出。", revision=2))
    fake_round()
    assert main(["purge", "--library", "prod", "--packet", P3, "--revision", "1", "--yes"]) in (0, 1)
    assert items_named(live_store) == 0
    snap2 = tmp_path / "snap2"
    assert main(["backup", "--to", str(snap2)]) == 0
    return build, snap2


def test_names_learned_from_a_purged_revision_do_not_come_back(world: World, tmp_path: Path) -> None:
    build, snap2 = purged_after_build(world, tmp_path)
    final = tmp_path / "final"
    assert rebuild("--from", str(snap2), "--to", str(final), "--caches", str(build), "--fake", "--fake-embeddings") == 0
    assert items_named(final / "l3" / "l3.db") == 0


def test_a_scrub_stopped_halfway_still_forgets_a_purged_revision_on_rerun(world: World, tmp_path: Path,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """新-1：清结果库删完窗口、还没忘学来的名字就停了（盘满、被杀）。再跑时要清的那几版照快照导出的撤回记录算，不照结果库
    里剩下的窗口现算（窗口已经删了，现算是空的）：名字照样忘掉，换上去的正式库里也没有。"""
    import javmem.infrastructure.storage.store as store_module

    build, snap2 = purged_after_build(world, tmp_path)
    real = store_module.ResultStore.forget_preb
    calls: list[int] = []

    def stop_once(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("模拟：删完窗口就停了")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(store_module.ResultStore, "forget_preb", stop_once)
    final = tmp_path / "final"
    args = ("--from", str(snap2), "--to", str(final), "--caches", str(build), "--fake", "--fake-embeddings")
    assert rebuild(*args) == 5
    assert not json.loads((final / "rebuild" / "state.json").read_text(encoding="utf-8")).get("scrubbed")
    assert rebuild(*args) == 0
    assert items_named(final / "l3" / "l3.db") == 0
    assert main(["release", "swap", "--with", str(final), "--park", str(tmp_path / "park"),
                 "--snapshot", str(snap2)]) == 0
    assert items_named(world.data / "l3" / "l3.db") == 0


def test_a_resent_packet_does_not_make_the_rebuild_call_the_model_again(world: World, tmp_path: Path) -> None:
    """新-2：P1 只是重发了第 2 版（改了第 1 句；没撤回、没彻底删除）。P2 第一个窗口的上文是 P1 最后 6 句，没变，正式库也没
    动它（窗口登记的还是 P1 第 1 版）。重建照正式库的做法留着替换下来的旧版本：键一样的窗口拿存着的结果，不再调模型。"""
    lines = [f"我：第 {number} 件事照旧办。" for number in range(1, 9)]
    deliver(world, chat("2026-11-01", *lines), chat("2026-11-02", "我：报价 12.5 美元。", continues=P1))
    fake_round()
    live_store = world.data / "l3" / "l3.db"
    before = q(live_store, "SELECT cache_key, packets FROM windows WHERE window_id LIKE ?", f"{P2}%")
    assert len(before) == 1 and P1 in before[0][1]
    deliver(world, chat("2026-11-01", "我：第 1 件事改了。", *lines[1:], revision=2))
    fake_round()
    assert q(live_store, "SELECT cache_key, packets FROM windows WHERE window_id LIKE ?", f"{P2}%") == before
    staging = snapshot(world, tmp_path)
    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    found = json.loads(report.read_text(encoding="utf-8"))
    rebuilt = q(target / "l3" / "l3.db", "SELECT cache_key FROM windows WHERE window_id LIKE ?", f"{P2}%")
    assert rebuilt == [(before[0][0],)]
    assert found["libraries"]["prod"]["extract"]["new"] == 0
    assert json.loads((target / "rebuild" / "state.json").read_text(encoding="utf-8"))["scrubbed"]["windows"] == 0


def test_a_rerun_after_the_decision_import_points_at_the_real_report(stocked: World, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """新-3：导完决定、还没记上就断了；再跑时第二回导入被拒（新账本里已经有导进来的冻结标记，标准输出是空的）。认成上一回
    导完了：“要看”指头一回的报告（补回来、没搬的在那里），不指第二回那个空文件。"""
    import javmem.application.operations.rebuild as rb

    ledger = stocked.settings.library("prod").db_path
    fact = q(ledger, "SELECT f.fact_id FROM facts f WHERE f.withdrawn_at IS NULL AND EXISTS (SELECT 1 FROM evidence e"
                     " WHERE e.fact_id = f.fact_id) AND NOT EXISTS (SELECT 1 FROM evidence e WHERE e.fact_id = f.fact_id"
                     " AND e.packet_id <> ?)", P1)[0][0]
    assert main(["freeze", "--library", "prod", "--fact", fact]) == 0
    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    real = rb.javmem
    crashed: list[int] = []

    def crash_once(env, log, *args, **kwargs):  # noqa: ANN001, ANN202
        code, out = real(env, log, *args, **kwargs)
        if args[:1] == ("review",) and "--import" in args and not crashed:
            crashed.append(code)
            raise OSError("模拟：导完决定就断了")
        return code, out

    monkeypatch.setattr(rb, "javmem", crash_once)
    report = tmp_path / "report.json"
    args = ("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report))
    assert rebuild(*args) == 5
    assert rebuild(*args) == 1
    found = json.loads(report.read_text(encoding="utf-8"))
    line = next(text for text in found["attention"] if "冻结和决定" in text)
    assert "decisions-prod.txt" in line and "rerun" not in line
    assert not (target / "rebuild" / "decisions-prod.rerun.txt").exists()
    assert "补回来" in (target / "rebuild" / "decisions-prod.txt").read_text(encoding="utf-8")


def test_soft_verdicts_a_busy_withdrawal_left_behind_are_cleaned(stocked: World, tmp_path: Path) -> None:
    """新-6：正式库撤回 P3 时软变化判定正在跑（拿着 soft.db 的锁），这一回没清 soft.db，还没接着清就拍了快照。新账本里整包
    撤回的包没有原文句，以后的撤回认不出那条判定：重建拷完 soft.db 就照快照那本账（撤回了的包的原文句还在）清掉、整理。"""
    from javmem.application.extraction.soft.verdicts import SoftStore

    with SoftStore(stocked.data / "soft") as soft:
        soft._conn.execute(
            "INSERT INTO verdicts (key, case_id, prompt_version, model, request_sha, request, output, parsed, created_at)"
            " VALUES ('k1', 'c1', 'v1', 'm', 's', ?, '{}', '{}', '2026-11-05T00:00:00+08:00')",
            ("【包日期】2026-11-03\n【新的】\n- [10:30] 我：样品下周寄出。\n",))
    with SoftStore(stocked.data / "soft", exclusive=True):  # 判定正在跑
        assert main(["withdraw", "--library", "prod", "--packet", P3]) in (0, 1)
    live_soft = stocked.data / "soft" / "soft.db"
    assert q(live_soft, "SELECT count(*) FROM verdicts WHERE request LIKE ?", f"%{MARK}%")[0][0] == 1  # 没清成
    # 造的包天和天之间差半小时，这条测的不是缺口：先标看过了（不然撤回的那一包挨着的缺口换上以后不报了，记成要看）
    assert main(["patrol", "--ack-kind", "daily_gap"]) == 0
    staging = snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings") == 0
    assert q(target / "soft" / "soft.db", "SELECT count(*) FROM verdicts WHERE request LIKE ?", f"%{MARK}%")[0][0] == 0
    assert not bytes_have(target / "soft" / "soft.db", MARK)


# ---------- 第四轮审阅（主会话另找人审 1a40ebe 到 2116407，review-m52）查出来的，写成测试 ----------

OLD_SECRET = "旧版里的临时口令是青鸟七号"  # 编的，只在 P3 第 1 版里


def test_a_replaced_revision_can_still_be_purged_after_the_swap(world: World, tmp_path: Path) -> None:
    """新A（第五轮审阅改了修法）：P3 发了第 2 版（第 1 版里有一句不该有的）。重建照版本先后收（先第 1 版、再第 2 版，和正式库当初
    一样），第 1 版登记成替换下来的、归档里的旧版本文件也在；结果库一个窗口都不为它删。换上以后主人照包规范第 10 节
    purge --revision 1，照常删得掉，结果库里那句话跟着清掉。"""
    deliver(world, PACKETS[0], chat("2026-11-03", f"我：{OLD_SECRET}。", "我：样品下周寄出。"))
    fake_round()
    deliver(world, chat("2026-11-03", "我：样品下周寄出。", revision=2))
    fake_round()
    live_store = world.data / "l3" / "l3.db"
    assert bytes_have(live_store, OLD_SECRET)  # 正式库留着（它的账本还登记着第 1 版，删得掉）
    snap = tmp_path / "snap"
    assert main(["backup", "--to", str(snap)]) == 0
    final = tmp_path / "final"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(final), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    found = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]
    assert found["extract"]["new"] == 0 and found["packets"] == 2 and found["old_revisions"] == 1
    assert q(final / "ledger" / "prod.db", "SELECT revision, state FROM packets WHERE packet_id = ? ORDER BY revision", P3) \
        == q(world.settings.library("prod").db_path, "SELECT revision, state FROM packets WHERE packet_id = ? ORDER BY revision", P3)
    assert main(["release", "swap", "--with", str(final), "--park", str(tmp_path / "park"), "--snapshot", str(snap)]) == 0
    assert main(["purge", "--library", "prod", "--packet", P3, "--revision", "1", "--yes"]) in (0, 1)
    assert q(world.settings.library("prod").db_path, "SELECT purged_at IS NOT NULL FROM packets WHERE packet_id = ? AND revision = 1",
             P3) == [(1,)]
    assert not bytes_have(live_store, OLD_SECRET)


def test_a_window_this_rebuild_used_is_kept(world: World, tmp_path: Path) -> None:
    """新A1（第五轮审阅）：P2 窗口的预处理 B 标注用了从 P1 第 1 版学来的名字；P1 只是重发了第 2 版。重建照样用上 P2 的窗口、照它写账，
    新账本还引用着的窗口一个都不删：换上以后再建一回，也不用再调模型。"""
    lines = [f"我：第 {number} 件事照旧办。" for number in range(1, 4)]
    deliver(world, chat("2026-11-01", *lines), chat("2026-11-02", "我：报价 12.5 美元。"))
    fake_round()
    live_store = world.data / "l3" / "l3.db"
    ledger = world.settings.library("prod").db_path
    sentence = q(ledger, "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND revision = 1 ORDER BY seq LIMIT 1",
                 P1)[0][0]
    ((window_id, window_sha),) = q(live_store, "SELECT window_id, window_sha FROM windows WHERE window_id LIKE ?", f"{P2}%")
    conn = sqlite3.connect(live_store)  # 预处理 B 留下的：从 P1 第 1 版学来一个名字，P2 窗口的标注用了它
    try:
        item = conn.execute(
            "INSERT INTO preb_items (version, name, kind, partitions, sensitive, packet_id, revision, window_id, window_sha,"
            " ref, sentence_id, sources, created_at) VALUES ('b4', '老周', 'person', '[]', '[]', ?, 1, ?, 'x', 'T1', ?, ?, ?)",
            (P1, f"{P1}#w1", sentence, json.dumps([[P1, 1, sentence]]), "2026-11-01T23:40:00+08:00")).lastrowid
        conn.execute("INSERT INTO preb_note_items (window_id, window_sha, version, context, item_id) VALUES (?, ?, 'b4', 'c', ?)",
                     (window_id, window_sha, item))
        conn.commit()
    finally:
        conn.close()
    deliver(world, chat("2026-11-01", "我：第 1 件事改了。", *lines[1:], revision=2))  # 只是重发，没撤回、没彻底删除
    fake_round()
    snap = tmp_path / "snap"
    assert main(["backup", "--to", str(snap)]) == 0
    final = tmp_path / "final"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(final), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]["extract"]["new"] == 0
    assert q(final / "ledger" / "prod.db", "SELECT count(*) FROM fact_claims WHERE window_id = ?", window_id)[0][0] > 0
    assert q(final / "l3" / "l3.db", "SELECT count(*) FROM windows WHERE window_id = ?", window_id)[0][0] >= 1
    assert main(["release", "swap", "--with", str(final), "--park", str(tmp_path / "park"), "--snapshot", str(snap)]) == 0
    snap2 = tmp_path / "snap2"
    assert main(["backup", "--to", str(snap2)]) == 0
    report2 = tmp_path / "report2.json"
    assert rebuild("--from", str(snap2), "--to", str(tmp_path / "final2"), "--fake", "--fake-embeddings",
                   "--json", str(report2)) == 0
    assert json.loads(report2.read_text(encoding="utf-8"))["libraries"]["prod"]["extract"]["new"] == 0


def break_decisions_export(staging: Path) -> None:
    """导出的决定里塞一条没有 fact_id 的冻结事实：导入时抛 KeyError（命令行没接住：退出码 1、标准输出是空的）。"""
    path = staging / "exports" / "decisions-prod.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["facts"]["Faaaa-broken"] = {"frozen": True}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def frozen_snapshot(stocked: World, tmp_path: Path) -> Path:
    ledger = stocked.settings.library("prod").db_path
    fact = q(ledger, "SELECT fact_id FROM facts WHERE withdrawn_at IS NULL ORDER BY fact_id LIMIT 1")[0][0]
    assert main(["freeze", "--library", "prod", "--fact", fact]) == 0
    staging = snapshot(stocked, tmp_path)
    break_decisions_export(staging)
    return staging


def test_a_crashing_decision_import_stops_instead_of_looking_imported(stocked: World, tmp_path: Path) -> None:
    """新B：导决定的程序崩了（退出码 1、没打“导回：”那一行、新账本里一条冻结都没有）：算出错停下（5），不算“导完了有要看的”。"""
    staging = frozen_snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and any("冻结和决定" in line for line in found["problems"])
    assert q(target / "ledger" / "prod.db", "SELECT count(*) FROM facts WHERE frozen = 1") == [(0,)]


def test_after_a_stop_a_crashing_rerun_is_not_taken_as_already_imported(stocked: World, tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """新B：头一回导决定那一步就停了，再跑导入又崩了（退出码 1、输出空）：新账本里没有导进来的冻结标记，不认成“上一回导完了”。"""
    import javmem.application.operations.rebuild as rb

    staging = frozen_snapshot(stocked, tmp_path)
    target = tmp_path / "rebuilt"
    real = rb.javmem
    stopped: list[int] = []

    def stop_once(env, log, *args, **kwargs):  # noqa: ANN001, ANN202
        code, out = real(env, log, *args, **kwargs)
        if args[:1] == ("review",) and "--import" in args and not stopped:
            stopped.append(code)
            raise OSError("模拟：导决定那一步一回来就停了")
        return code, out

    monkeypatch.setattr(rb, "javmem", stop_once)
    report = tmp_path / "report.json"
    args = ("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report))
    assert rebuild(*args) == 5 and stopped == [1]
    assert rebuild(*args) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and not any("上一回导完" in line for line in found["attention"])


# ---------- 第六轮审阅（主会话另找人审 28b8f06，review-m54）查出来的，写成测试 ----------


def test_a_missing_current_file_stops_instead_of_bringing_back_the_old_revision(world: World, tmp_path: Path) -> None:
    """新K：快照归档里现行那一版的文件不在了（P3 第 2 版），旧版本 P3.r1.md 还在。照（包号, 第几版）核：新账本现行的版本要和
    快照账本一样，不一样就停，不能悄悄把替换掉的第 1 版当现行的换上去。"""
    deliver(world, PACKETS[0], chat("2026-11-03", f"我：{OLD_SECRET}。", "我：样品下周寄出。"))
    fake_round()
    deliver(world, chat("2026-11-03", "我：样品下周寄出。", revision=2))
    fake_round()
    snap = tmp_path / "snap"
    assert main(["backup", "--to", str(snap)]) == 0
    (current_file,) = list((snap / "data" / "archive").rglob(f"{P3}.md"))
    current_file.unlink()
    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 5
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and any(P3 in line for line in found["problems"])


def test_an_old_revision_todays_registry_rejects_does_not_stop_the_rebuild(world: World, tmp_path: Path) -> None:
    """新M：P3 第 1 版带着当时来源许可的敏感标记，后来登记表收窄、发了不带它的第 2 版（正式库好好的）。重建照今天的登记表收，
    第 1 版被拒：旧版本被拒不停整本重建，记成要看（包号、版本；换上以后它删不了），第 2 版照常收成现行的。"""
    import os

    import yaml
    from helpers import build_packet

    def set_may_carry(tags: list[str]) -> None:
        path = Path(os.environ["JAVMEM_SOURCES_FILE"])
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["sources"]["desk-bot"]["may_carry"] = tags
        path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    set_may_carry(["salary"])
    body = "## 原话 · 2026-11-03 10:30–10:59\n- [10:30] 我：样品下周寄出。\n- [10:31] 我：工资单月底发。\n"
    first = build_packet(source="desk-bot", stamp="2026-11-03_2330", body=body, sensitive="[salary]",
                         created_at="2026-11-03T23:30:00+08:00", covers_from="2026-11-03T00:00:00+08:00",
                         covers_to="2026-11-03T23:30:00+08:00", domain="[business]")
    deliver(world, PACKETS[0], first)
    fake_round()
    set_may_carry([])  # 登记表后来收窄了
    deliver(world, chat("2026-11-03", "我：样品下周寄出。", revision=2))
    fake_round()
    snap = tmp_path / "snap"
    assert main(["backup", "--to", str(snap)]) == 0
    target = tmp_path / "rebuilt"
    report = tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 1
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True and any(P3 in line and "旧版本" in line for line in found["attention"])
    assert q(target / "ledger" / "prod.db", "SELECT revision, state FROM packets WHERE packet_id = ?", P3) == [(2, "current")]
    assert not [path for path in (target / "failed").rglob("*") if path.is_file()]


# ---------- 12-10：换版本时把“看过了”带过去（第五任主会话转主人的卡：点名共享走 swap.py，这一处留给下一回换代码补） ----------


def span(start: str, end: str, line: str, *, stamp: str | None = None, source: str = "desk-bot",
         from_time: str = "00:00:00", domain: str = "[business]") -> str:
    """一个 daily 包：从 start 零点（from_time 给了照它）盖到 end 零点，包号的时分照 covers_to；stamp 给了照它（对不上的，收的时候记
    一条警告）。"""
    from helpers import build_packet

    body = f"## 原话 · {start} 10:30–10:59\n- [10:30] {line}\n"
    return build_packet(source=source, stamp=stamp or f"{end}_0000", body=body, created_at=f"{end}T00:00:00+08:00",
                        covers_from=f"{start}T{from_time}+08:00", covers_to=f"{end}T00:00:00+08:00", domain=domain)


def reminders(world: World, db_path: Path, *, refs: bool = False) -> list[tuple[str, str, str]]:
    """这一本账巡检会报的 daily 缺口和警告：(种类, 说的话, 编号)。警告的编号是账本里的行号，重建以后不一样，refs=False 不比它。"""
    from javmem.application.operations.patrol import _gap_items, _warning_items
    from javmem.infrastructure.storage.ledger import connect_readonly

    library = world.settings.library("prod")
    conn = connect_readonly(db_path)
    try:
        items = [*_gap_items(library, conn), *_warning_items(library, conn)]
    finally:
        conn.close()
    return sorted((item.kind, item.message, str(item.ref) if refs or "/G" in str(item.ref) else "") for item in items)


def test_seen_reminders_carry_over_and_a_withdrawn_daily_packet_opens_no_new_gap(world: World, tmp_path: Path) -> None:
    """整本重建另起一本账，巡检标的“看过了”都在旧账本里：daily 缺口照键（来源和起止）搬；标过的警告照种类、包号、第几版（连
    行号、细节）对上了搬；撤回过的 daily 包旧账本里还算覆盖过，新账本里没有它，那一段补记成看过了。换完巡检报的缺口、警告和
    换以前一样（12-10 bot-packing 按编号标了 64 条 daily_gap，整本重建换上去以后不能又冒出来）。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。"),  # 撤回它
            span("2026-11-03", "2026-11-04", "我：报价下周再定。"),
            span("2026-11-05", "2026-11-06", "我：样品下周寄出。", stamp="2026-11-06_0930"),  # 前面缺的一天、这条警告：标看过了
            span("2026-11-07", "2026-11-08", "我：周五开会。", stamp="2026-11-08_0930"))  # 前面缺的一天、这条警告：没标
    fake_round()
    live = world.settings.library("prod").db_path
    found = {message: ref for _, message, ref in reminders(world, live, refs=True)}
    seen_gap = next(ref for message, ref in found.items() if "2026-11-04T00:00:00+08:00 到 2026-11-05" in message)
    seen_warning = next(ref for message, ref in found.items() if message.startswith("2026-11-06_0930_desk-bot"))
    assert main(["patrol", "--ack", seen_gap, "--ack", seen_warning]) == 0
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-03_0000_desk-bot"]) == 0
    before = reminders(world, live)
    assert [kind for kind, _, _ in before].count("daily_gap") == 1  # 只有 11-06 到 11-07 那一段没看过

    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert reminders(world, target / "ledger" / "prod.db") == before
    found_report = json.loads(report.read_text(encoding="utf-8"))
    assert found_report["libraries"]["prod"]["acks"] == {"gaps": 1, "covered": 1, "warnings": 1, "more": 0, "reshaped": 0,
                                                         "silenced": 0, "warnings_more": 0, "warnings_less": 0}


def test_a_withdrawn_daily_packet_next_to_an_unseen_gap_keeps_it_reported_and_says_so(world: World,
                                                                                    tmp_path: Path) -> None:
    """撤回过的 daily 包挨着一段主人没看过的缺口：新账本里两段连成一段，里面有没看过的，照报（不标看过了），不悄悄藏掉；边界和
    换以前不一样，报告里记多报、少报几条，不当“要看”拦着换（造的包天和天之间都差半小时，撤回一包就会这样；换完 release.py
    照常打出巡检多了、少了哪几条）。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-03", "2026-11-04", "我：老周 9 点到仓库。"),  # 前面缺一天，没标；撤回它
            span("2026-11-04", "2026-11-05", "我：报价下周再定。"))
    fake_round()
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-04_0000_desk-bot"]) == 0
    live = world.settings.library("prod").db_path
    assert [message for _, message, _ in reminders(world, live)] == [
        "desk-bot 的 daily 包有缺口：2026-11-02T00:00:00+08:00 到 2026-11-03T00:00:00+08:00"]
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert [message for _, message, _ in reminders(world, target / "ledger" / "prod.db")] == [
        "desk-bot 的 daily 包有缺口：2026-11-02T00:00:00+08:00 到 2026-11-04T00:00:00+08:00"]
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True and found["attention"] == []
    assert found["libraries"]["prod"]["acks"] == {"gaps": 0, "covered": 0, "warnings": 0, "more": 1, "reshaped": 1,
                                                  "silenced": 0, "warnings_more": 0, "warnings_less": 0}


# ---------- 复核 m56（第五任另找人审的那一回）补的 ----------


def test_unseen_gaps_next_to_a_withdrawn_first_or_last_daily_packet_are_flagged(world: World, tmp_path: Path) -> None:
    """中1：某个来源第一个、最后一个 daily 包撤回过，挨着它的那段没看过的缺口，新账本里没有跟它重叠的缺口，换上以后巡检真不报了。
    记成要看（换以前主人看过点头），说清哪几段；不跟“边界变了、照报”的混在一起只记一个数。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),  # 第一个，撤回它
            span("2026-11-03", "2026-11-04", "我：老周 9 点到仓库。"),
            span("2026-11-04", "2026-11-05", "我：报价下周再定。"),
            span("2026-11-06", "2026-11-07", "我：样品下周寄出。"))  # 最后一个，撤回它
    fake_round()
    for packet_id in ("2026-11-02_0000_desk-bot", "2026-11-07_0000_desk-bot"):
        assert main(["withdraw", "--library", "prod", "--packet", packet_id]) == 0
    live = world.settings.library("prod").db_path
    assert [kind for kind, _, _ in reminders(world, live)].count("daily_gap") == 2
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 1
    assert [kind for kind, _, _ in reminders(world, target / "ledger" / "prod.db")].count("daily_gap") == 0
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is True and found["libraries"]["prod"]["acks"]["silenced"] == 2
    line = next(line for line in found["attention"] if "不报了" in line)
    assert "2026-11-02T00:00:00+08:00 到 2026-11-03T00:00:00+08:00" in line
    assert "2026-11-05T00:00:00+08:00 到 2026-11-06T00:00:00+08:00" in line
    assert found["libraries"]["prod"]["acks_silenced"] == [  # 复核 m56b 低F：一段不落都记下（只有来源和起止）
        ["desk-bot", "2026-11-02T00:00:00+08:00", "2026-11-03T00:00:00+08:00"],
        ["desk-bot", "2026-11-05T00:00:00+08:00", "2026-11-06T00:00:00+08:00"]]


def test_an_old_key_that_now_spans_unseen_gaps_is_not_carried(world: World, tmp_path: Path) -> None:
    """中1 的第三种：一整段缺口标过看过了，后来晚到一包把它切成两段（新键，没标），这一包又撤回了。新账本里又是原来那一整段、键
    对得上，可里面夹着主人没看过的两段：不照键当成看过了，照报（边界变了，记几条）。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-05", "2026-11-06", "我：样品下周寄出。"))
    fake_round()
    live = world.settings.library("prod").db_path
    whole = next(ref for _, message, ref in reminders(world, live) if "2026-11-02T00:00:00+08:00 到 2026-11-05" in message)
    assert main(["patrol", "--ack", whole]) == 0
    deliver(world, span("2026-11-03", "2026-11-04", "我：老周 9 点到仓库。"))  # 晚到的一包，把那一整段切成两段
    fake_round()
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-04_0000_desk-bot"]) == 0
    assert [message for _, message, _ in reminders(world, live)] == [
        "desk-bot 的 daily 包有缺口：2026-11-02T00:00:00+08:00 到 2026-11-03T00:00:00+08:00",
        "desk-bot 的 daily 包有缺口：2026-11-04T00:00:00+08:00 到 2026-11-05T00:00:00+08:00"]
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert [message for _, message, _ in reminders(world, target / "ledger" / "prod.db")] == [
        "desk-bot 的 daily 包有缺口：2026-11-02T00:00:00+08:00 到 2026-11-05T00:00:00+08:00"]
    acks = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]["acks"]
    assert (acks["more"], acks["reshaped"], acks["silenced"]) == (1, 2, 0)


def test_a_gap_next_to_an_archive_orphan_stays_reported(world: World, tmp_path: Path) -> None:
    """低5：归档里有个旧账本没登记的包（巡检报 archive_orphan 的那种），整本重建会把它收进新账本。它旁边的缺口旧账本里从来没报过，
    可那一段旧账本里既没有包盖着、也没人看过：照报，不补记成看过了（补记改成正面核：整段要是旧账本里收到过或者看过了的）。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。"))
    fake_round()
    archived = next(world.settings.library("prod").archive.rglob("2026-11-03_0000_desk-bot.md"))
    (archived.parent / "2026-11-06_0000_desk-bot.md").write_text(span("2026-11-05", "2026-11-06", "我：样品下周寄出。"),
                                                               encoding="utf-8")
    live = world.settings.library("prod").db_path
    assert "daily_gap" not in [kind for kind, _, _ in reminders(world, live)]
    staging = snapshot(world, tmp_path)
    target = tmp_path / "rebuilt"
    rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings")
    assert [message for _, message, _ in reminders(world, target / "ledger" / "prod.db")] == [
        "desk-bot 的 daily 包有缺口：2026-11-03T00:00:00+08:00 到 2026-11-05T00:00:00+08:00"]


def test_only_the_seen_one_of_several_same_warnings_in_a_packet_carries_over(world: World, tmp_path: Path) -> None:
    """同一个包里同一种警告好几条（行号不同），只标过一条：换完只有那一条是看过的，别的照报（照五样对，不会照种类、包号标一片）。"""
    from helpers import build_packet

    body = ("## 原话 · 2026-11-02 10:30–10:59\n- [10:30] 我：周五开会。\n- [10:20] 我：改到周六。\n"
            "- [10:40] 我：还是周五。\n- [10:10] 我：再说吧。\n")  # 时间倒退两回：两条 time_backwards
    deliver(world, build_packet(source="desk-bot", stamp="2026-11-02_2330", body=body,
                                created_at="2026-11-02T23:30:00+08:00", covers_from="2026-11-02T00:00:00+08:00",
                                covers_to="2026-11-02T23:30:00+08:00"))
    fake_round()
    live = world.settings.library("prod").db_path
    backwards = sorted((message, ref) for kind, message, ref in reminders(world, live, refs=True) if kind == "time_backwards")
    assert len(backwards) == 2
    assert main(["patrol", "--ack", backwards[0][1]]) == 0
    before = reminders(world, live)
    staging = snapshot(world, tmp_path)
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings") == 0
    assert reminders(world, target / "ledger" / "prod.db") == before
    assert rows(target / "ledger" / "prod.db", "SELECT count(*) FROM patrol_warnings"
                " WHERE kind = 'time_backwards' AND acknowledged_at IS NOT NULL") == [(1,)]


def test_carrying_the_seen_marks_again_changes_nothing(world: World, tmp_path: Path) -> None:
    """低6：acks 这一步带完、记进 state 以前断了，再跑一回：账本里不多记，回的数也和头一回一样（原来再跑回的都是 0）。"""
    from javmem.application.operations.rebuild import carry_acks, child_env
    from javmem.shared.runtime.config import Settings

    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。"),  # 撤回它：补记一段
            span("2026-11-03", "2026-11-04", "我：报价下周再定。"),
            span("2026-11-05", "2026-11-06", "我：样品下周寄出。"))  # 前面缺的一天：标看过了
    fake_round()
    live = world.settings.library("prod").db_path
    gap = next(ref for kind, _, ref in reminders(world, live) if kind == "daily_gap")
    assert main(["patrol", "--ack", gap]) == 0
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-03_0000_desk-bot"]) == 0
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    first = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]["acks"]
    assert (first["gaps"], first["covered"]) == (1, 1)
    after = reminders(world, target / "ledger" / "prod.db")
    acks = rows(target / "ledger" / "prod.db", "SELECT kind, key, acknowledged_at FROM patrol_acks ORDER BY key")
    again = carry_acks(staging / "data" / "ledger" / "prod.db", Settings.from_env(child_env(target)), "prod")
    assert (again.gaps, again.covered, again.warnings) == (first["gaps"], first["covered"], first["warnings"])
    assert rows(target / "ledger" / "prod.db", "SELECT kind, key, acknowledged_at FROM patrol_acks ORDER BY key") == acks
    assert reminders(world, target / "ledger" / "prod.db") == after


# ---------- 复核 m56b（第二回复审的低 10 条）补的 ----------


def test_two_sources_over_the_same_days_are_checked_apart(world: World, tmp_path: Path) -> None:
    """低I：补记照来源分开核。两个来源同一段时间：desk-bot 撤回过的包盖着的那一天（新账本里成了缺口）补记成看过了；books-bot 同一天
    那段主人没看过的缺口照报，不能拿 desk-bot 的包“核过”、悄悄补记成看过了（漏报）。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。"),  # 撤回它：补记一段
            span("2026-11-03", "2026-11-04", "我：报价下周再定。"))
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：十一月的工资单月底发。", source="books-bot", domain="[finance]"),
            span("2026-11-03", "2026-11-04", "我：尾款下周对账。", source="books-bot", domain="[finance]"),  # 前面缺一天，没标
            folder="inbox/books-bot")
    fake_round()
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-03_0000_desk-bot"]) == 0
    live = world.settings.library("prod").db_path
    before = reminders(world, live)
    assert [message for _, message, _ in before] == [
        "books-bot 的 daily 包有缺口：2026-11-02T00:00:00+08:00 到 2026-11-03T00:00:00+08:00"]
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert reminders(world, target / "ledger" / "prod.db") == before
    acks = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]["acks"]
    assert (acks["covered"], acks["more"], acks["reshaped"], acks["silenced"]) == (1, 0, 0, 0)


@pytest.mark.parametrize("hole", [False, True], ids=["end-to-end", "one-second-apart"])
def test_a_withdrawn_packet_next_to_a_seen_gap_joins_it_end_to_end(world: World, tmp_path: Path, hole: bool) -> None:
    """低I：撤回的包紧挨着一段标过看过了的缺口，新账本里两段连成一段缺口：旧账本里“收到过或者看过了”的几段端点相接的连成一段核，
    整段都在里面，补记成看过了，换完不报。后面那一包晚一秒才开头（撤回包和它中间有一秒没看过的缺口）就连不上：照报，边界变了、
    记几条。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-03", "2026-11-04", "我：老周 9 点到仓库。"),  # 前面缺一天：标看过了；撤回它
            span("2026-11-04", "2026-11-05", "我：报价下周再定。", from_time="00:00:01" if hole else "00:00:00"))
    fake_round()
    live = world.settings.library("prod").db_path
    seen = next(ref for _, message, ref in reminders(world, live) if "2026-11-02T00:00:00+08:00 到 2026-11-03" in message)
    assert main(["patrol", "--ack", seen]) == 0
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-04_0000_desk-bot"]) == 0
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    after = [message for _, message, _ in reminders(world, target / "ledger" / "prod.db")]
    acks = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]["acks"]
    if hole:
        assert after == ["desk-bot 的 daily 包有缺口：2026-11-02T00:00:00+08:00 到 2026-11-04T00:00:01+08:00"]
        assert (acks["covered"], acks["more"], acks["reshaped"]) == (0, 1, 1)
    else:
        assert after == []
        assert (acks["covered"], acks["more"], acks["reshaped"]) == (1, 0, 0)


def test_warnings_that_will_not_be_reported_after_the_swap_are_listed(world: World, tmp_path: Path) -> None:
    """低E：换上以后巡检不再报的警告，原来只记一个数（warnings_less），换以前没人知道是哪几条。现在照种类、包号、第几版、第几行记进
    报告的 acks_warnings_gone（不带细节）。这里是“撤回过的包号又来了”：收件当时记的，整本重建不会再记。"""
    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。"))
    fake_round()
    assert main(["withdraw", "--library", "prod", "--packet", "2026-11-03_0000_desk-bot"]) == 0
    deliver(world, span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。"))  # 撤回过的包号又来了
    live = world.settings.library("prod").db_path
    assert [kind for kind, _, _ in reminders(world, live)] == ["withdrawn_resent"]
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert reminders(world, target / "ledger" / "prod.db") == []
    found = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]
    assert found["acks"]["warnings_less"] == 1 and found["acks_silenced"] == []
    assert found["acks_warnings_gone"] == [["withdrawn_resent", "2026-11-03_0000_desk-bot", 1, 0]]


def test_a_warning_reported_in_other_words_is_not_listed_as_gone(world: World, tmp_path: Path) -> None:
    """复核 m57 低8：新代码把某种警告的细节写法改了，换上以后照样报，只是字不一样：原来照细节比，列成“换上以后不再报”。现在种类、包号、
    第几版、第几行这四样在新账本里还在报的不列；多了、少了几条照旧照细节数。"""
    import sqlite3

    deliver(world,
            span("2026-11-01", "2026-11-02", "我：越南那批订单 11-15 出货。"),
            span("2026-11-02", "2026-11-03", "我：老周 9 点到仓库。", stamp="2026-11-03_0930"))  # 包号对不上：一条警告
    fake_round()
    live = world.settings.library("prod").db_path
    conn = sqlite3.connect(live)
    with conn:
        assert conn.execute("UPDATE patrol_warnings SET detail = '以前的写法'").rowcount == 1
    conn.close()
    staging = snapshot(world, tmp_path)
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(staging), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report)) == 0
    assert len(reminders(world, target / "ledger" / "prod.db")) == 1  # 换上以后照样报
    found = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]
    assert (found["acks"]["warnings_more"], found["acks"]["warnings_less"]) == (1, 1)
    assert found["acks_warnings_gone"] == []


def test_the_silenced_line_points_at_the_full_list_and_does_not_claim_one_cause() -> None:
    """低F：超过 5 段的不再说“没列，换以前在正式库跑一回巡检看”（巡检分不出哪几段换上以后不报），指到报告里全的那一份；为什么不报
    了不写死成“第一个或最后一个包撤回过”（归档孤儿把整段盖住也会这样）。"""
    from javmem.application.operations.patrol import Gap
    from javmem.application.operations.rebuild import silenced_line

    gaps = [Gap("desk-bot", f"2026-11-{day:02d}T00:00:00+08:00", f"2026-11-{day:02d}T12:00:00+08:00", day, day + 1)
            for day in range(1, 8)]
    line = silenced_line("prod", gaps)
    assert "还有 2 段" in line and "acks_silenced" in line and "多半是" in line and "孤儿" in line
    assert silenced_line("prod", []) is None


# ---------- 补包（D313 补漏，12-15）：归档里的各版收完，再收比现行高一版的改正版 ----------


BOAT = "纸船比赛的 36 张报名表收齐了"  # 带数字：假模型照它抽出一条事实
BOT_LINE = f"别的 Bot（投资）：{BOAT}。"


def put(folder: Path, *packets: str, source: str = "desk-bot", name: str | None = None) -> Path:
    """补包照 <来源>/<包号>.md 放好（打包那边就是这样出的）。"""
    for packet in packets:
        packet_id = next(line.split(": ", 1)[1] for line in packet.splitlines() if line.startswith("packet_id: "))
        (folder / source).mkdir(parents=True, exist_ok=True)
        (folder / source / f"{name or packet_id}.md").write_text(packet, encoding="utf-8", newline="\n")
    return folder


@pytest.fixture
def mislabelled(world: World) -> World:
    """P1 里一句别的 Bot 的汇报标成了“我”；P2 接着 P1（窗口开头带着 P1 末尾几行当前文）。"""
    deliver(world, chat("2026-11-01", "我：老周 9 点到仓库。", f"我：{BOAT}。"),
            chat("2026-11-02", "我：样品下周寄出。", continues=P1))
    fake_round()
    return world


def relabelled(revision: int = 2) -> str:
    return chat("2026-11-01", "我：老周 9 点到仓库。", BOT_LINE, revision=revision)


def test_corrections_go_in_as_the_next_revision(mislabelled: World, tmp_path: Path) -> None:
    """补包高一版：重建照归档先收第 1 版，再收补包，补包成现行的、第 1 版让位；只给有补包的包加一版，快照一个字不动。
    下一包的窗口开头带着上一包的末尾，前文里的说话人也换了，跟着重抽。"""
    snap = snapshot(mislabelled, tmp_path)
    archive = {path.name: path.read_bytes() for path in (snap / "data" / "archive").rglob("*.md")}
    fixes = put(tmp_path / "fixes", relabelled())
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(target), "--corrections", str(fixes), "--fake", "--fake-embeddings",
                   "--json", str(report)) == 0
    ledger = target / "ledger" / "prod.db"
    assert q(ledger, "SELECT revision, state FROM packets WHERE packet_id = ? ORDER BY revision", P1) == [(1, "superseded"), (2, "current")]
    assert q(ledger, "SELECT revision, state FROM packets WHERE packet_id = ?", P2) == [(1, "current")]
    assert q(ledger, "SELECT speaker FROM raw_sentences WHERE packet_id = ? AND revision = 2 AND text LIKE ?", P1,
             f"%{BOAT}%") == [("别的 Bot（投资）",)]
    found = json.loads(report.read_text(encoding="utf-8"))["libraries"]["prod"]
    assert found["packets"] == 2 and found["old_revisions"] == 1 and found["corrected"] == 1
    assert found["extract"]["new"] == 2  # P1 自己的窗口，和接着它的 P2 的窗口
    (text,) = q(target / "l3" / "l3.db", "SELECT input_text FROM windows WHERE window_id LIKE ? ORDER BY built_at DESC LIMIT 1", f"{P2}%")[0]
    assert "别的 Bot（投资）" in text
    assert {path.name for path in (target / "archive").rglob(f"{P1}*.md")} == {f"{P1}.md", f"{P1}.r1.md"}
    assert {path.name: path.read_bytes() for path in (snap / "data" / "archive").rglob("*.md")} == archive


@pytest.mark.parametrize("case", ["same-revision", "skips-one", "unknown", "withdrawn", "wrong-folder", "wrong-name", "broken",
                                  "not-a-folder", "empty", "stray"])
def test_corrections_that_do_not_fit_stop_before_anything_is_built(mislabelled: World, tmp_path: Path, case: str) -> None:
    """补包放错、版本不对、包不在现行的里面：设置错误（2），什么都不建（新数据目录都不起）。"""
    if case == "withdrawn":
        assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    snap = snapshot(mislabelled, tmp_path)
    fixes = tmp_path / "fixes"
    if case == "same-revision":
        put(fixes, relabelled(1))
    elif case == "skips-one":
        put(fixes, relabelled(3))
    elif case == "unknown":
        put(fixes, chat("2026-11-05", BOT_LINE, revision=2))
    elif case == "withdrawn":
        put(fixes, relabelled())
    elif case == "wrong-folder":
        put(fixes, relabelled(), source="other-bot")
    elif case == "wrong-name":
        put(fixes, relabelled(), name=P2)
    elif case == "broken":
        put(fixes, relabelled())
        (fixes / "desk-bot" / f"{P1}.md").write_text("没有包头\n", encoding="utf-8")
    elif case == "not-a-folder":
        fixes.write_text("不是目录\n", encoding="utf-8")
    elif case == "empty":
        fixes.mkdir()
    else:  # 清单这类别的文件混在里面，多半是目录填错了
        put(fixes, relabelled())
        (fixes / "manifest.json").write_text("{}\n", encoding="utf-8")
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(target), "--corrections", str(fixes), "--fake", "--fake-embeddings",
                   "--json", str(report)) == 2
    assert "补包" in json.loads(report.read_text(encoding="utf-8"))["problems"][0]
    assert not target.exists()


def fixed_packet(**changes: object) -> str:
    """P1 的补包（换了说话人），包头再改几栏：有这一栏的换掉，没有的加上。"""
    packet = relabelled()
    for name, value in changes.items():
        packet, count = re.subn(rf"(?m)^{name}: .*$", f"{name}: {value}", packet, count=1)
        if not count:
            packet = packet.replace("\n---\n", f"\n{name}: {value}\n---\n", 1)
    return packet


def refused_before_building(snap: Path, tmp_path: Path, fixes: Path) -> str:
    """带着这一份补包重建：建以前就停（2），新数据目录都不起。回说的那一句。"""
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(target), "--corrections", str(fixes), "--fake", "--fake-embeddings",
                   "--json", str(report)) == 2
    assert not target.exists()
    (problem,) = json.loads(report.read_text(encoding="utf-8"))["problems"]
    assert "补包" in problem and P1 in problem
    return str(problem)


@pytest.mark.parametrize("changes, name", [({"privacy": "private"}, "privacy"), ({"covers_to": "2026-11-02T23:30:00+08:00"}, "covers_to"),
                                           ({"continues": P2}, "continues"), ({"covers_to": "2026-11-01T15:30:00+00:00"}, "covers_to")],
                         ids=["privacy", "covers_to", "continues", "same-moment-other-zone"])
def test_a_correction_may_not_change_the_header(mislabelled: World, tmp_path: Path, changes: dict, name: str) -> None:
    """包头跟现行那一版比，除了第几版、打包时刻、实体，有一栏不一样就停、说是哪一栏：私密的改成能送模型的、分区换了、起止挪了，
    谁看得到、送不送模型都跟着变。时刻连时区一起比：同一刻换成别的时区写，只写几点几分的行日期和时区照 covers_to 认，每句话都跟着挪。"""
    assert name in refused_before_building(snapshot(mislabelled, tmp_path), tmp_path, put(tmp_path / "fixes", fixed_packet(**changes)))


def test_a_correction_may_change_the_packing_time_and_entities(mislabelled: World, tmp_path: Path) -> None:
    """第几版、打包时刻、实体本来就会变：照收。"""
    fixes = put(tmp_path / "fixes", fixed_packet(created_at="2026-12-15T16:00:00+08:00", entities="[纸船比赛]"))
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(snapshot(mislabelled, tmp_path)), "--to", str(target), "--corrections", str(fixes), "--fake",
                   "--fake-embeddings") == 0
    assert q(target / "ledger" / "prod.db", "SELECT revision FROM packets WHERE packet_id = ? AND state = 'current'", P1) == [(2,)]


@pytest.mark.parametrize("case", ["env", "domain", "no-raw"])
def test_a_correction_the_intake_would_reject_is_named_before_building(mislabelled: World, tmp_path: Path, case: str) -> None:
    """收件会拒的（env 写错、分区不认得、没有原话小节）：建以前就照收件那一套连登记表核完，说是哪个包，不白建一半。"""
    if case == "no-raw":
        packet = fixed_packet().split("## 原话")[0] + "## 附件\n"
    else:
        packet = fixed_packet(**({"env": "produ"} if case == "env" else {"domain": "[no-such-area]"}))
    refused_before_building(snapshot(mislabelled, tmp_path), tmp_path, put(tmp_path / "fixes", packet))


@pytest.mark.parametrize("env", ["prod", "test"])
def test_a_correction_goes_to_the_library_its_env_names(mislabelled: World, tmp_path: Path, env: str) -> None:
    """正式库、测试库有同一个包号：照包头 env 认库，只改那一个库的。"""
    mislabelled.drop("inbox-test/desk-bot", chat("2026-11-01", "我：老周 9 点到仓库。").replace("env: prod", "env: test"))
    mislabelled.intake()
    target = tmp_path / "rebuilt"
    fixes = put(tmp_path / "fixes", fixed_packet(env=env))
    assert rebuild("--from", str(snapshot(mislabelled, tmp_path)), "--to", str(target), "--corrections", str(fixes), "--fake",
                   "--fake-embeddings") in (0, 1)
    found = {name: q(target / "ledger" / f"{name}.db", "SELECT max(revision) FROM packets WHERE packet_id = ? AND state = 'current'", P1)
             for name in ("prod", "test")}
    assert found == {name: [(2 if name == env else 1,)] for name in ("prod", "test")}


def test_a_correction_shadowed_by_the_archive_stops(mislabelled: World, tmp_path: Path) -> None:
    """快照归档里已经有同一版、内容不一样的（拍在收件归档了、还没转正的那一下）：收件当成收过了跳过，补包没收进去。收完比内容
    的指纹，对不上就停（2：快照没换，再跑多少回都一样，要换编号）、说是哪个包，不说“补了 1 个”。"""
    snap = snapshot(mislabelled, tmp_path)
    (current,) = list((snap / "data" / "archive").rglob(f"{P1}.md"))
    current.rename(current.with_name(f"{P1}.r1.md"))
    current.write_text(fixed_packet().replace(BOT_LINE, f"我：{BOAT}。"), encoding="utf-8", newline="\n")
    report = tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(tmp_path / "rebuilt"), "--corrections", str(put(tmp_path / "fixes", fixed_packet())),
                   "--fake", "--fake-embeddings", "--json", str(report)) == 2
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["finished"] is False and P1 in found["problems"][0] and "内容" in found["problems"][0]


def test_a_snapshot_file_that_cannot_be_read_now_is_not_blamed_on_the_corrections(mislabelled: World, tmp_path: Path) -> None:
    """快照归档里现行那一版一时读不了（被别的程序占着）：算读写出错（5），再跑一回就过；话里不提补包，release.py 不会叫人换编号、
    白丢一回建好的。测试里拿同名的目录顶着，读它一样是读不了。"""
    snap = snapshot(mislabelled, tmp_path)
    (current,) = list((snap / "data" / "archive").rglob(f"{P1}.md"))
    current.unlink()
    current.mkdir()
    report = tmp_path / "report.json"
    assert rebuild("--from", str(snap), "--to", str(tmp_path / "rebuilt"), "--corrections", str(put(tmp_path / "fixes", relabelled())),
                   "--fake", "--fake-embeddings", "--json", str(report)) == 5
    (problem,) = json.loads(report.read_text(encoding="utf-8"))["problems"]
    assert "补包" not in problem and problem.startswith("读写出错（")  # 报错的名字各系统不一样：Windows 是 PermissionError，别的是 IsADirectoryError


def withdraw_line(world: World, text: str, how: str) -> None:
    """点名撤回 P1 里这一句，或者撤回靠它的那条事实（它的证据原句都标撤回）。"""
    ledger = world.settings.library("prod").db_path
    (sentence,) = q(ledger, "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE ?", P1, f"%{text}%")[0]
    target = sentence if how == "sentence" else q(ledger, "SELECT fact_id FROM evidence WHERE sentence_id = ?", sentence)[0][0]
    assert main(["withdraw", "--library", "prod", f"--{how}", target]) in (0, 1)


@pytest.mark.parametrize("who", ["别的 Bot（投资）", "老周"])
@pytest.mark.parametrize("how", ["sentence", "fact"])
def test_a_withdrawn_line_does_not_come_back_when_its_speaker_changes(mislabelled: World, tmp_path: Path, how: str, who: str) -> None:
    """主人单条撤回过的那一句，补包换了说话人：照包号加原话认，还是撤回的（D343）。建得完，撤回过的那条事实不重新抽，原话不发给模型。
    同一份快照不带补包照常建，撤回也还在。"""
    withdraw_line(mislabelled, BOAT, how)
    snap = snapshot(mislabelled, tmp_path)
    fixes = put(tmp_path / "fixes", chat("2026-11-01", "我：老周 9 点到仓库。", f"{who}：{BOAT}。", revision=2))
    for target, extra, said_by in ((tmp_path / "rebuilt", ("--corrections", str(fixes)), who), (tmp_path / "plain", (), "我")):
        assert rebuild("--from", str(snap), "--to", str(target), *extra, "--fake", "--fake-embeddings") in (0, 1)
        ledger = target / "ledger" / "prod.db"
        assert q(ledger, "SELECT speaker, withdrawn_at IS NOT NULL FROM raw_sentences WHERE packet_id = ? AND text LIKE ?", P1,
                 f"%{BOAT}%") == [(said_by, 1)]
        assert q(ledger, "SELECT count(*) FROM facts WHERE content LIKE ?", f"%{BOAT}%") == [(0,)]
        assert q(target / "l3" / "l3.db", "SELECT count(*) FROM windows WHERE instr(input_text, ?) > 0", BOAT) == [(0,)]


def stopped_on_withdrawn(snap: Path, target: Path, *packets: str) -> str:
    """带着这几个补包重建（没给的不带）：收完、抽以前停下（2），结果库还没拷。回说的那一句。"""
    report = target.with_suffix(".json")
    extra = ("--corrections", str(put(target.with_suffix(".fixes"), *packets))) if packets else ()
    assert rebuild("--from", str(snap), "--to", str(target), *extra, "--fake", "--fake-embeddings", "--json", str(report)) == 2
    found = json.loads(report.read_text(encoding="utf-8"))
    state = json.loads((target / "rebuild" / "state.json").read_text(encoding="utf-8"))
    assert found["finished"] is False and state["caches"] is False and "packets" not in state["libraries"]["prod"]["done"]
    (problem,) = found["problems"]
    assert "撤回" in problem and BOAT not in problem
    return str(problem)


HOUSE = "我：老周 9 点到仓库。"
TOUCHED = {
    "no-full-stop": f"别的 Bot（投资）：{BOAT}",
    "full-width": f"别的 Bot（投资）：{BOAT.replace('36', '３６')}。",
    "one-more-space": f"别的 Bot（投资）：{BOAT.replace('36 张', '36  张')}。",
    "marked-as-relayed": f"我：[转发 自 投资] {BOAT}。",
}
CUT = {
    "two-in-one": [f"我：老周 9 点到仓库。{BOAT}。"],
    "one-in-two": [HOUSE, "我：纸船比赛的 36 张报名表", "我：收齐了。"],
    "dropped": [HOUSE],
}


@pytest.mark.parametrize("line", list(TOUCHED.values()), ids=list(TOUCHED))
def test_a_withdrawn_line_the_correction_touches_up_stays_withdrawn(mislabelled: World, tmp_path: Path, line: str) -> None:
    """撤回过的那一句，补包换说话人时顺手少个句号、全角数字、多个空格、加了转发标记：归一以后还是那一句，照样是撤回的，建得完，不发给模型。"""
    withdraw_line(mislabelled, BOAT, "sentence")
    fixes, target = put(tmp_path / "fixes", chat("2026-11-01", HOUSE, line, revision=2)), tmp_path / "rebuilt"
    assert rebuild("--from", str(snapshot(mislabelled, tmp_path)), "--to", str(target), "--corrections", str(fixes), "--fake",
                   "--fake-embeddings") in (0, 1)
    assert q(target / "ledger" / "prod.db", "SELECT withdrawn_at IS NOT NULL FROM raw_sentences WHERE packet_id = ? AND revision = 2"
             " AND text LIKE '%报名表%'", P1) == [(1,)]
    assert q(target / "l3" / "l3.db", "SELECT count(*) FROM windows WHERE instr(input_text, '报名表') > 0") == [(0,)]


@pytest.mark.parametrize("lines", list(CUT.values()), ids=list(CUT))
def test_a_withdrawn_line_the_correction_cuts_up_still_stops(mislabelled: World, tmp_path: Path, lines: list[str]) -> None:
    """撤回过的那一句，补包把它和别的并成一句、拆成两句，或者删掉了：认不出哪句是它。照包号、时刻、原话数撤回的，快照里撤回了几句，新账本里
    就得还有几句撤回着，少一句就停。"""
    withdraw_line(mislabelled, BOAT, "sentence")
    problem = stopped_on_withdrawn(snapshot(mislabelled, tmp_path), tmp_path / "rebuilt", chat("2026-11-01", *lines, revision=2))
    assert f"{P1} 1 句" in problem and "补包" in problem


def test_a_withdrawn_line_hidden_by_another_speaker_s_changed_line_stops(world: World, tmp_path: Path) -> None:
    """同一句老周也说过、没撤回：撤回的那句改成了老周说的，认不出哪句是哪句（他自己说的不动），他那句又动了一个标点，没撤回的一进一出
    数对上了。照撤回的数，还是少一句，停。"""
    deliver(world, chat("2026-11-01", f"我：{BOAT}。", f"老周：{BOAT}。"))
    fake_round()
    withdraw_line(world, BOAT, "sentence")
    problem = stopped_on_withdrawn(snapshot(world, tmp_path), tmp_path / "rebuilt",
                                   chat("2026-11-01", f"老周：{BOAT}。", f"老周：{BOAT}！", revision=2))
    assert f"{P1} 1 句" in problem


def test_a_line_withdrawn_in_an_older_revision_is_not_brought_back(world: World, tmp_path: Path) -> None:
    """第 1 版里撤回过、现行的第 2 版里已经没有的那句，补包（第 3 版）又带回来：说话人换没换都认得出，还是撤回的。第 1 版彻底删除了、撤回
    清单又是以前的代码导的（没记“不分是谁说的”那一条）：没得比，照撤回了的话的指纹（不带说话人）认出来，停。"""
    from javmem.infrastructure.storage.raw_index import sentence_hash

    deliver(world, chat("2026-11-01", HOUSE, f"我：{BOAT}。"))
    fake_round()
    withdraw_line(world, BOAT, "sentence")
    deliver(world, chat("2026-11-01", HOUSE, revision=2))
    fake_round()
    snap = snapshot(world, tmp_path)
    for name, line in (("changed", BOT_LINE), ("as-it-was", f"我：{BOAT}。")):
        assert rebuild("--from", str(snap), "--to", str(tmp_path / name), "--corrections",
                       str(put(tmp_path / f"{name}-fixes", chat("2026-11-01", HOUSE, line, revision=3))), "--fake", "--fake-embeddings") in (0, 1)
        assert q(tmp_path / name / "ledger" / "prod.db", "SELECT withdrawn_at IS NOT NULL FROM raw_sentences WHERE packet_id = ?"
                 " AND revision = 3 AND text LIKE ?", P1, f"%{BOAT}%") == [(1,)]
    assert main(["purge", "--library", "prod", "--packet", P1, "--revision", "1", "--yes"]) == 0
    (tmp_path / "later").mkdir()
    old = snapshot(world, tmp_path / "later")
    path = old / "exports" / "withdrawals-prod.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    records["sentences"] = [one for one in records["sentences"] if one["sentence_hash"] == sentence_hash("我", f"{BOAT}。")]
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    assert f"{P1} 1 句" in stopped_on_withdrawn(old, tmp_path / "purged", chat("2026-11-01", HOUSE, BOT_LINE, revision=3))


def test_a_lost_withdrawal_without_corrections_does_not_blame_them(mislabelled: World, tmp_path: Path) -> None:
    """没带补包、撤回没照上的（这里从快照的导出里抠掉那一条）：照样停，话里不提补包，release.py 不会叫人“改好补包”。"""
    withdraw_line(mislabelled, BOAT, "sentence")
    snap = snapshot(mislabelled, tmp_path)
    path = snap / "exports" / "withdrawals-prod.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**records, "sentences": []}, ensure_ascii=False), encoding="utf-8")
    assert "补包" not in stopped_on_withdrawn(snap, tmp_path / "rebuilt")


def test_a_moved_withdrawal_is_checked_like_a_named_one(mislabelled: World, tmp_path: Path) -> None:
    """照 MOVED_CAUSE 撤的（批注挪了格、删了重写，还说着的那句，D496、D500）也是照撤回记录导进来标的，新账本不会照规矩自己重认（跟 Bot
    又说了一遍才挡下的不一样）：记录在的照常建完，还是撤回的、cause 还是 moved；导出里少了它，跟点名撤回一样停（D482 第十五节第 4 条，
    原来带 cause 的一律当“新账本会重认”，少了也不停）。"""
    from javmem.application.governance.withdraw import MOVED_CAUSE, withdraw

    ledger = mislabelled.settings.library("prod").db_path
    (sentence,) = q(ledger, "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE ?", P1, f"%{BOAT}%")[0]
    withdraw(mislabelled.settings, "prod", moved=[sentence])
    assert q(ledger, "SELECT cause FROM withdrawn_sentences WHERE packet_id = ?", P1) == [(MOVED_CAUSE,)]
    snap = snapshot(mislabelled, tmp_path)
    assert rebuild("--from", str(snap), "--to", str(tmp_path / "kept"), "--fake", "--fake-embeddings") in (0, 1)
    rebuilt = tmp_path / "kept" / "ledger" / "prod.db"
    assert q(rebuilt, "SELECT withdrawn_at IS NOT NULL FROM raw_sentences WHERE packet_id = ? AND text LIKE ?", P1, f"%{BOAT}%") == [(1,)]
    assert q(rebuilt, "SELECT cause FROM withdrawn_sentences WHERE packet_id = ?", P1) == [(MOVED_CAUSE,)]
    path = snap / "exports" / "withdrawals-prod.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**records, "sentences": []}, ensure_ascii=False), encoding="utf-8")
    assert f"{P1} 1 句" in stopped_on_withdrawn(snap, tmp_path / "rebuilt")


def test_a_moved_line_whose_speaker_the_correction_changes_still_rebuilds(mislabelled: World, tmp_path: Path) -> None:
    """挪走撤的那一句，补包换了说话人：跟点名撤回的一样照包号加原话认（raw.index._renamed），建得完，还是撤回的，原因还是 moved
    （D500 复审 B：原来只跟点名撤回走，这里停在核撤回那一步，退出码 2）。"""
    from javmem.application.governance.withdraw import MOVED_CAUSE, withdraw

    ledger = mislabelled.settings.library("prod").db_path
    (sentence,) = q(ledger, "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE ?", P1, f"%{BOAT}%")[0]
    withdraw(mislabelled.settings, "prod", moved=[sentence])
    fixes = put(tmp_path / "fixes", relabelled())
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(snapshot(mislabelled, tmp_path)), "--to", str(target), "--corrections", str(fixes), "--fake",
                   "--fake-embeddings") in (0, 1)
    rebuilt = target / "ledger" / "prod.db"
    assert q(rebuilt, "SELECT speaker, withdrawn_at IS NOT NULL FROM raw_sentences WHERE packet_id = ? AND text LIKE ?", P1,
             f"%{BOAT}%") == [("别的 Bot（投资）", 1)]
    assert {cause for (cause,) in q(rebuilt, "SELECT cause FROM withdrawn_sentences WHERE packet_id = ?", P1)} == {MOVED_CAUSE}


def test_lines_withdrawn_elsewhere_do_not_stop_the_corrections(world: World, tmp_path: Path) -> None:
    """撤回的那一句说话人没改，别人说过一字不差的话也在（只撤回了一个人的）：不算回来，照常收补包，撤回的还是撤回的。"""
    deliver(world, chat("2026-11-01", "我：老周 9 点到仓库。", "老周：老周 9 点到仓库。", f"我：{BOAT}。"))
    fake_round()
    ledger = world.settings.library("prod").db_path
    sentence = q(ledger, "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND speaker = '我' AND text LIKE '%仓库%'", P1)[0][0]
    assert main(["withdraw", "--library", "prod", "--sentence", sentence]) in (0, 1)
    fixes = put(tmp_path / "fixes", chat("2026-11-01", "我：老周 9 点到仓库。", "老周：老周 9 点到仓库。", BOT_LINE, revision=2))
    target = tmp_path / "rebuilt"
    assert rebuild("--from", str(snapshot(world, tmp_path)), "--to", str(target), "--corrections", str(fixes), "--fake",
                   "--fake-embeddings") in (0, 1)
    assert q(target / "ledger" / "prod.db", "SELECT speaker, withdrawn_at IS NOT NULL FROM raw_sentences WHERE packet_id = ? AND revision = 2"
             " AND text LIKE '%仓库%' ORDER BY line_no", P1) == [("我", 1), ("老周", 0)]


# ---------- Bot 又说了撤回过的话（D343、D354，javmem.application.governance.repeats）：整本重建以后和原来一样 ----------


SAID = "青柚那批瓷砖 12 月 9 日到港，一共 83 箱。"
LOOSE = "青柚那批瓷砖12月9日到港, 一共83箱"
P5 = "2026-11-05_2330_desk-bot"


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """编的钟：收件、撤回、重建都照它。"""
    state = {"now": "2026-11-01T23:40:00+08:00"}
    monkeypatch.setattr(Settings, "now", lambda self: datetime.fromisoformat(state["now"]))
    return lambda moment: state.update(now=f"2026-{moment}:00+08:00")


def lines_of(ledger: Path) -> list[tuple]:
    """那句话现在在哪几个包里（没撤回的包）、谁说的、撤回了没有。"""
    return q(ledger, "SELECT s.packet_id, s.speaker, s.withdrawn_at IS NOT NULL FROM raw_sentences AS s JOIN packets AS p ON p.packet_id = s.packet_id"
             " AND p.revision = s.revision WHERE s.text LIKE '%83%' AND p.withdrawn_at IS NULL ORDER BY s.packet_id, s.seq")


def traces_of(ledger: Path) -> list[tuple]:
    """挡 Bot 又说的每一句，最后一行留痕怎么写的。"""
    return q(ledger, "SELECT item_id, trusted, basis, created_at FROM audit_log AS a WHERE check_kind = 'withdrawn_repeat' AND NOT EXISTS (SELECT 1"
             " FROM audit_log AS b WHERE b.item_id = a.item_id AND b.check_kind = a.check_kind AND b.audit_id > a.audit_id) ORDER BY item_id")


@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_a_snapshot_from_before_the_fingerprints_gets_them(world: World, tmp_path: Path, clock, how: str) -> None:  # noqa: ANN001
    """老代码的快照：撤回过、只有给引用行比的那种指纹，Bot 换了标点又说的那句当时没挡。重建时趁快照里还有原文，把指纹补上：收的时候就挡下，
    写不成事实，留痕。正式库头一回换上去走的就是这条路。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", "我：老周 9 点到仓库。"), chat("2026-11-03", f"desk-bot：{LOOSE}", "我：样品下周寄出。"))
    fake_round()
    ledger = world.settings.library("prod").db_path
    clock("11-02T08:00")
    assert main(["withdraw", "--library", "prod", *(("--packet", P1) if how == "packet" else ("--sentence", f"{P1}#1.1.1"))]) == 0
    old_code(world, "UPDATE raw_sentences SET withdrawn_at = NULL WHERE packet_id = '2026-11-03_2330_desk-bot'",
             "DELETE FROM withdrawn_sentences WHERE packet_id = '2026-11-03_2330_desk-bot'")
    clock("11-06T08:00")
    snap, target = snapshot(world, tmp_path), tmp_path / "rebuilt"
    path = snap / "exports" / "withdrawals-prod.json"
    records = json.loads(path.read_text(encoding="utf-8"))
    records["texts"] = [{"key_hash": one["key_hash"], "cause": one["cause"]} for one in records["texts"] if ":" not in one["key_hash"]]
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    old_code(World(snap / "data", world.settings), "DELETE FROM withdrawn_texts WHERE instr(key_hash, ':') > 0")
    assert (P3, "desk-bot", 0) in lines_of(ledger)
    clock("11-07T08:00")
    assert rebuild("--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings") in (0, 1)
    there = target / "ledger" / "prod.db"
    assert (P3, "desk-bot", 1) in lines_of(there) and [row[:2] for row in traces_of(there)] == [(f"{P3}#1.1.1", "blocked")]
    assert q(there, "SELECT content FROM facts WHERE content LIKE '%83%'") == []
    assert "83 箱" not in "".join(path.read_text(encoding="utf-8") for path in (target / "rebuild").glob("*.json"))


def old_code(world: World, *statements: str) -> None:
    """把账本改成老代码留下的样子。"""
    conn = sqlite3.connect(world.data / "ledger" / "prod.db")
    with conn:
        for statement in statements:
            conn.execute(statement)
    conn.close()


def test_the_traces_survive_a_rebuild(world: World, tmp_path: Path, clock) -> None:  # noqa: ANN001
    """挡下的几句（整包撤回的、点名撤回的，连同跟着标上的）在新账本里靠记录标上：留痕照记录补上，巡检还报，时刻、原因都一样；解除撤回还放得
    回来。换过一回再重建一回，也一样。"""
    other = "松岚的合同周五以前要寄给客户，一共 83 页。"
    deliver(world, chat("2026-11-01", f"我：{SAID}"), chat("2026-11-02", f"我：{other}"))
    fake_round()
    clock("11-03T08:00")
    assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
    assert main(["withdraw", "--library", "prod", "--sentence", f"{P2}#1.1.1"]) == 0
    clock("11-03T23:40")
    deliver(world, chat("2026-11-03", f"别的 Bot（投资）：{SAID}", f"desk-bot：收到，{SAID[:-1]}，我盯着。", f"desk-bot：{other}"))
    fake_round()
    source, clock_now = world.data, "11-05T08:00"
    for name in ("once", "twice"):
        clock(clock_now)
        ledger = source / "ledger" / "prod.db"
        before = lines_of(ledger), traces_of(ledger), q(ledger, "SELECT kind, packet_id, detail FROM patrol_warnings WHERE kind = 'withdrawn_repeat'")
        assert [row[2] for row in before[0]] == [1, 1, 1, 1] and [row[0] for row in before[1]] == [f"{P3}#1.1.1", f"{P3}#1.3.1"]
        assert main(["patrol", "--ack-kind", "daily_gap"]) == 0
        snap, target = tmp_path / f"snap-{name}", tmp_path / name
        assert main(["backup", "--to", str(snap)]) == 0
        assert rebuild("--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings") in (0, 1)
        there = target / "ledger" / "prod.db"
        assert (lines_of(there), traces_of(there), q(there, "SELECT kind, packet_id, detail FROM patrol_warnings WHERE kind = 'withdrawn_repeat'")) \
            == before
        source, clock_now = target, "11-06T08:00"
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("JAVMEM_DATA_DIR", str(target))
            if name == "twice":
                clock("11-07T08:00")
                assert main(["withdraw", "--library", "prod", "--undo", "--packet", P1]) == 0
                assert [row[2] for row in lines_of(there) if row[0] == P3] == [0, 0, 1]
                assert [row[1] for row in traces_of(there)] == ["released", "blocked"]


def said_again(revision: int, *lines: str) -> str:
    """11 月 2 日撤回以后又说的一包，4 日又发一版。"""
    from helpers import build_packet

    body = "## 原话 · 10:30–10:59\n" + "".join(f"- [10:{30 + at}] {line}\n" for at, line in enumerate(lines))
    return build_packet(stamp="2026-11-02_2340", created_at=f"2026-11-0{2 * revision}T23:40:00+08:00", covers_from="2026-11-02T00:00:00+08:00",
                        covers_to="2026-11-02T23:30:00+08:00", body=body, **({"revision": revision} if revision > 1 else {}))


@pytest.mark.parametrize("how", ["packet", "sentence"])
@pytest.mark.parametrize(("day", "blocked"), [(3, 0), (5, 1)])
def test_words_only_a_middle_version_had(world: World, tmp_path: Path, clock, how: str, day: int, blocked: int) -> None:  # noqa: ANN001
    """撤回以后老周又说了那句，他那一包第 2 版里又没有了：第 2 版以前 Bot 说的还算数，以后说的挡下。重建是一版一版地收：收到第 1 版时，后来挡下的
    也放回来了，都收完再认一遍；不停在半路，原地再跑一回也一样。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", HOUSE))
    clock("11-02T08:00")
    assert main(["withdraw", "--library", "prod", *(("--packet", P1) if how == "packet" else ("--sentence", f"{P1}#1.1.1"))]) == 0
    arriving = {2: said_again(1, f"老周：{SAID}", HOUSE), day: chat(f"2026-11-0{day}", f"desk-bot：{SAID}"), 4: said_again(2, HOUSE)}
    for received in sorted(arriving):
        clock(f"11-0{received}T23:45")
        deliver(world, arriving[received])
    before = lines_of(world.settings.library("prod").db_path)
    assert before[-1] == (P3 if day == 3 else P5, "desk-bot", blocked)
    same_after_a_rebuild(world, tmp_path, clock, before)


def same_after_a_rebuild(world: World, tmp_path: Path, clock, before: list[tuple]) -> None:  # noqa: ANN001
    clock("11-06T08:00")
    snap, target = snapshot(world, tmp_path), tmp_path / "rebuilt"
    for _ in range(2):  # 原地再跑一回也一样
        assert rebuild("--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings") in (0, 1)
        assert lines_of(target / "ledger" / "prod.db") == before


@pytest.mark.parametrize(("withdrawn", "blocked"), [("after-it-was-dropped", 1), ("before-it-was-dropped", 0)])
def test_the_rebuild_takes_the_moment_from_the_old_ledger(world: World, tmp_path: Path, clock, withdrawn: str, blocked: int) -> None:  # noqa: ANN001
    """老周那一包第 1 版里有那句、3 日收到的第 2 版里没有了。4 日才撤回主人那一包：那会儿没什么好记的，Bot 5 日说的挡下；重建时从头就认得那句，
    不能把换版本的时刻当成重建的这一刻，把它放回来。反过来，2 日就撤回了、用老代码收的（没记那一刻）：Bot 3 日早上说的，那会儿还算数。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", HOUSE))
    first = withdrawn == "before-it-was-dropped"
    for moment in ("11-02T08:00", "11-02T23:45", "11-03T23:45", "11-04T08:00"):
        clock(moment)
        if moment == ("11-02T08:00" if first else "11-04T08:00"):
            assert main(["withdraw", "--library", "prod", "--packet", P1]) == 0
        elif moment == "11-02T23:45":
            deliver(world, said_again(1, f"老周：{SAID}", HOUSE))
        elif moment == "11-03T23:45":
            if first:
                deliver(world, chat("2026-11-03", f"desk-bot：{SAID}"))
            deliver(world, said_again(2, HOUSE))
    clock("11-05T23:45")
    if first:
        old_code(world, "DELETE FROM withdrawn_texts WHERE key_hash LIKE 'was:%'")
    else:
        deliver(world, chat("2026-11-05", f"desk-bot：{SAID}"))
    before = lines_of(world.settings.library("prod").db_path)
    assert before[-1] == (P3 if first else P5, "desk-bot", blocked)
    same_after_a_rebuild(world, tmp_path, clock, before)


@pytest.mark.parametrize("how", ["packet", "sentence"])
def test_a_correction_that_gives_a_blocked_line_to_him_is_followed(world: World, tmp_path: Path, clock, how: str) -> None:  # noqa: ANN001
    """挡下的那句，补包说其实是主人说的（打包时标错了人）：照主人说的算，建得完。反过来，写成“我”、其实是别的 Bot 说的那句改对了：挡下。"""
    deliver(world, chat("2026-11-01", f"我：{SAID}", HOUSE))
    clock("11-02T08:00")
    assert main(["withdraw", "--library", "prod", *(("--packet", P1) if how == "packet" else ("--sentence", f"{P1}#1.1.1"))]) == 0
    clock("11-03T23:40")
    for who, right, blocked in (("别的 Bot（投资）", "我", 0), ("我", "别的 Bot（投资）", 1)):
        deliver(world, chat("2026-11-03", f"{who}：{SAID}", revision=1 + blocked))
        assert lines_of(world.settings.library("prod").db_path)[-1] == (P3, who, 1 - blocked)
        snap, target = tmp_path / f"snap{blocked}", tmp_path / f"rebuilt{blocked}"
        assert main(["backup", "--to", str(snap)]) == 0
        fixes = put(tmp_path / f"fixes{blocked}", chat("2026-11-03", f"{right}：{SAID}", revision=2 + blocked))
        assert rebuild("--from", str(snap), "--to", str(target), "--corrections", str(fixes), "--fake", "--fake-embeddings") in (0, 1)
        assert lines_of(target / "ledger" / "prod.db")[-1] == (P3, right, blocked)


def test_resuming_with_other_corrections_is_refused(mislabelled: World, tmp_path: Path) -> None:
    """建到一半（封顶、到点）再跑：补包要跟第一回一模一样，换了字、少给了都停；一样的接着建完。"""
    snap = snapshot(mislabelled, tmp_path)
    fixes = put(tmp_path / "fixes", relabelled())
    target, report = tmp_path / "rebuilt", tmp_path / "report.json"
    common = ("--from", str(snap), "--to", str(target), "--fake", "--fake-embeddings", "--json", str(report))
    assert rebuild(*common, "--corrections", str(fixes), "--dry-run") == 1
    assert rebuild(*common) == 2 and "补包" in json.loads(report.read_text(encoding="utf-8"))["problems"][0]
    changed = put(tmp_path / "changed", relabelled().replace("9 点", "10 点"))
    assert rebuild(*common, "--corrections", str(changed)) == 2
    assert rebuild(*common, "--corrections", str(fixes)) == 0
    assert q(target / "ledger" / "prod.db", "SELECT revision FROM packets WHERE packet_id = ? AND state = 'current'", P1) == [(2,)]


def test_a_rebuild_after_the_swap_keeps_the_corrections(mislabelled: World, tmp_path: Path) -> None:
    """换上以后补包就在归档里，是现行的：以后拍快照整本重建（退回去、下一回换版）不用再给补包，也不会变回“我”。"""
    snap = snapshot(mislabelled, tmp_path)
    fixes = put(tmp_path / "fixes", relabelled())
    final = tmp_path / "final"
    assert rebuild("--from", str(snap), "--to", str(final), "--corrections", str(fixes), "--fake", "--fake-embeddings") == 0
    assert main(["release", "swap", "--with", str(final), "--park", str(tmp_path / "park"), "--snapshot", str(snap)]) == 0
    later = tmp_path / "later"
    assert main(["backup", "--to", str(later)]) == 0
    again = tmp_path / "again"
    assert rebuild("--from", str(later), "--to", str(again), "--fake", "--fake-embeddings") == 0
    assert q(again / "ledger" / "prod.db", "SELECT revision, state FROM packets WHERE packet_id = ? ORDER BY revision", P1) \
        == [(1, "superseded"), (2, "current")]
