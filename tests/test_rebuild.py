"""整本重建（H3.1，D244 ④）：javmem rebuild 拿一份备份快照，用这一份代码把原包重新收、抽、写成一个新的数据目录。

样例都是编的（和备份的测试同一批话）；模型、向量都用假的（extract --fake、write --fake --fake-embeddings）。
重建的每一步起子进程跑 javmem（和手动跑的一样），所以这些测试慢一点。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from helpers import World
from test_write import day_packet, deliver

from javmem.cli import main
from javmem.rebuild import child_env, current_packets, parse_dry_run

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
    import javmem.rebuild as rb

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
    import javmem.rebuild as rb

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
    from javmem.soft.verdicts import SoftStore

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
    import javmem.pipeline.store as store_module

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
    import javmem.rebuild as rb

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
    from javmem.soft.verdicts import SoftStore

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
    import javmem.rebuild as rb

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
    from javmem.ledger import connect_readonly
    from javmem.patrol import _gap_items, _warning_items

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
    from javmem.config import Settings
    from javmem.rebuild import carry_acks, child_env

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
    from javmem.patrol import Gap
    from javmem.rebuild import silenced_line

    gaps = [Gap("desk-bot", f"2026-11-{day:02d}T00:00:00+08:00", f"2026-11-{day:02d}T12:00:00+08:00", day, day + 1)
            for day in range(1, 8)]
    line = silenced_line("prod", gaps)
    assert "还有 2 段" in line and "acks_silenced" in line and "多半是" in line and "孤儿" in line
    assert silenced_line("prod", []) is None
