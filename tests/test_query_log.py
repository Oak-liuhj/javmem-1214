"""查询服务记问答的开关（D243 ③，loop 要的）：JAVMEM_QUERY_LOG 不配就是关、和以前一字不差；配了每问一次记一行
（javmem.application.query.qalog）；撤回、彻底删除时把查回来的东西指着撤回内容的那几行整行删掉。

问的是查询接口那个编的小世界（tests/query_world.py：周建华、老周、李明、越南那批订单这些）。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import MAIL_ID, World, build_packet
from query_world import build_world
from test_query_mcp import ask

import javmem.interfaces.governance.withdrawal as cli
from javmem.application.governance.withdraw import PurgeReport, WithdrawReport, purge, withdraw
from javmem.application.query import qalog
from javmem.application.query.tools import TOOLS, call_tool, entity_card, memory_search
from javmem.domain.governance.redaction import REDACTION_TYPES
from javmem.interfaces.commands.cli import main
from javmem.interfaces.query.mcp import Server
from javmem.shared.runtime.config import ConfigError, Settings

P0920 = "2026-09-20_2330_desk-bot"  # 越南那批订单交给小李跟。
DEPOSIT = "2026-10-08_2330_desk-bot"  # 越南订单的定金到账了。（只有这一包说过：撤回以后这条事实、它的向量都删）


@pytest.fixture(scope="module")
def qworld(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_world(tmp_path_factory.mktemp("query-log"))


def logged(world: World, name: str, caller: str = "desk-bot") -> Settings:
    return replace(world.settings, caller=caller, query_log=f"logs/{name}.jsonl")


def rows(settings: Settings) -> list[dict[str, object]]:
    path = settings.query_log_file
    assert path is not None
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ---------- 不配：关着 ----------


def test_off_by_default_answers_the_same_and_writes_nothing(qworld: World) -> None:
    settings = replace(qworld.settings, caller="desk-bot")
    assert settings.query_log is None and settings.query_log_file is None
    assert Settings.from_env({"JAVMEM_DATA_DIR": str(qworld.data)}).query_log is None
    before = sorted(path.name for path in (qworld.data / "logs").iterdir()) if (qworld.data / "logs").exists() else []
    for name, plain in (("memory_search", memory_search), ("entity_card", entity_card)):
        arguments = {"query": "越南那批订单"} if name == "memory_search" else {"entity": "老周"}
        assert call_tool(name, arguments, settings=settings) == plain(arguments, settings=settings)
    after = sorted(path.name for path in (qworld.data / "logs").iterdir()) if (qworld.data / "logs").exists() else []
    assert after == before


# ---------- 配了：每问一行 ----------


def test_each_of_the_five_tools_writes_a_row(qworld: World) -> None:
    settings = logged(qworld, "five")
    asks = [("memory_search", {"query": "越南那批订单谁在跟"}), ("entity_card", {"entity": "老周", "recent_limit": 3}),
            ("timeline", {"entity": "越南那批订单", "time_from": "2026-09-01"}),
            ("relation_at", {"entity": "周建华", "relation": "负责", "at": "2026-11-10"}),
            ("raw_search", {"query": "报价单"})]
    answers = [call_tool(name, arguments, settings=settings) for name, arguments in asks]
    found = rows(settings)
    assert [row["tool"] for row in found] == [name for name, _ in asks]
    for row, (name, arguments), answer in zip(found, asks, answers):
        assert row["format"] == qalog.FORMAT and row["caller"] == "desk-bot" and row["library"] == "prod"
        assert row["arguments"] == arguments and row["ok"] is True and row["error"] is None
        assert row["time"] == answer["as_of"] and row["result"] == answer["result"] and isinstance(row["ms"], int)
        assert row["degraded"] == answer.get("degraded") and row["answered_from"] == answer.get("answered_from")
        assert row["sensitive"] == []
        assert "content" not in json.dumps(row["items"]) and "quote" not in json.dumps(row)  # 查回来的字不记
    search, card = found[0], found[1]
    assert search["answered_from"] == "graph" and search["items"]
    facts = [item for item in search["items"] if item["kind"] in ("fact", "relation")]
    assert facts and all(item["sentences"] and item["in"] == "items" for item in facts)
    assert [item["id"] for item in search["items"]] == [item["id"] for item in answers[0]["items"]]  # 先后就是名次
    assert card["items"][0] == {"kind": "entity", "id": answers[1]["entity"]["id"], "in": "entity"}
    assert {item["in"] for item in card["items"]} >= {"entity", "aliases", "relations"}
    raw = found[4]["items"]
    assert raw and all(item["kind"] == "raw" and item["sentences"] == [item["id"]] for item in raw)


def test_sensitive_marks_and_secrets(qworld: World) -> None:
    settings = logged(qworld, "books", caller="books-bot")
    answer = call_tool("raw_search", {"query": "工资单"}, settings=settings)
    assert answer["ok"] and answer["items"]
    call_tool("memory_search", {"query": "门禁的密码是 Kq7z9P2x 吗"}, settings=settings)
    first, second = rows(settings)
    assert first["sensitive"] == ["payroll"] and first["caller"] == "books-bot"
    assert "Kq7z9P2x" not in json.dumps(second, ensure_ascii=False) and f"[已隐去:{REDACTION_TYPES[0]}]" in second["arguments"]["query"]
    assert second["sensitive"] == [] or second["items"]  # 没查到东西的，查回来的没有敏感标记


def test_partitions_are_kept_beside_the_sensitive_marks(qworld: World) -> None:
    """另记查回来的在哪几个分区（审阅第 5 条）：敏感标记空的，查回来的照样可能在 finance 这类分区里。"""
    settings = logged(qworld, "parts", caller="books-bot")
    call_tool("raw_search", {"query": "工资单"}, settings=settings)
    call_tool("memory_search", {"query": "越南那批订单谁在跟"}, settings=replace(settings, caller="desk-bot"))
    call_tool("raw_search", {"query": "没有这个词的问话"}, settings=settings)
    books, desk, nothing = rows(settings)
    assert (books["partitions"], books["sensitive"]) == (["finance"], ["payroll"])
    assert (desk["partitions"], desk["sensitive"]) == (["business"], [])
    assert (nothing["partitions"], nothing["sensitive"], nothing["items"]) == ([], [], [])
    assert list(books)[-3:] == ["partitions", "sensitive", "ms"]


def test_refused_calls_are_logged_without_the_question(qworld: World) -> None:
    """被拒的（身份不认得、没权限）只记时间、哪个身份、哪个工具、为什么拒，不记问话（D244 ⑤，照 query-api 第 7 节）；
    参数不对的照记问话（太长的截掉）。"""
    settings = logged(qworld, "refused", caller="no-such-bot")
    call_tool("entity_card", {"entity": "只问一次的名字"}, settings=settings)
    call_tool("raw_search", {"query": "只问一次的另一个名字"}, settings=settings)
    desk = replace(settings, caller="desk-bot")
    call_tool("timeline", {"entity": "只问一次的第三个名字", "time_from": "2026-10-01", "partitions": ["finance"]}, settings=desk)
    call_tool("memory_search", {"query": "x" * 2500, "limit": 0}, settings=desk)
    unknown, unknown_raw, forbidden, wrong = rows(settings)
    for row, caller, tool, code in ((unknown, "no-such-bot", "entity_card", "unknown_identity"),
                                    (unknown_raw, "no-such-bot", "raw_search", "unknown_identity"),
                                    (forbidden, "desk-bot", "timeline", "forbidden")):
        assert row == {"format": qalog.FORMAT, "time": "2026-11-10T09:30:00+08:00", "caller": caller, "tool": tool, "ok": False,
                       "error": code}
    assert "只问一次" not in (qworld.data / "logs" / "refused.jsonl").read_text(encoding="utf-8")
    assert (wrong["error"], wrong["library"], wrong["items"]) == ("invalid_argument", None, [])
    assert len(wrong["arguments"]["query"]) == qalog.MAX_TEXT + 1  # 参数不对的照记问话：太长的截掉，后面一个“…”
    denied = (qworld.data / "logs" / "query-denied.log").read_text(encoding="utf-8")
    assert "只问一次" not in denied  # 被拒的日志照旧不带问话


def test_serve_and_raw_search_go_through_the_log(qworld: World, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    settings = logged(qworld, "serve")
    reply = ask(Server(settings), "tools/call", {"name": "memory_search", "arguments": {"query": "越南那批订单"}})
    assert reply["result"]["structuredContent"]["ok"]
    assert [row["tool"] for row in rows(settings)] == ["memory_search"]
    for key, value in {"JAVMEM_DATA_DIR": str(qworld.data), "JAVMEM_SOURCES_FILE": str(qworld.settings.sources_file),
                       "JAVMEM_ACCESS_FILE": str(qworld.settings.access_file),
                       "JAVMEM_LEXICON_FILE": str(qworld.settings.lexicon_file), "JAVMEM_CALLER": "desk-bot",
                       "JAVMEM_QUERY_LOG": "logs/serve.jsonl"}.items():
        monkeypatch.setenv(key, value)
    assert main(["raw-search", "报价单"]) == 0
    assert main(["query", "entity_card", '{"entity": "老周"}']) == 0
    assert [row["tool"] for row in rows(settings)] == ["memory_search", "raw_search", "entity_card"]
    assert set(TOOLS) == {"memory_search", "entity_card", "timeline", "relation_at", "raw_search"}


def test_a_log_that_cannot_be_written_does_not_break_the_answer(qworld: World, capsys: pytest.CaptureFixture[str]) -> None:
    (qworld.data / "logs" / "a-folder.jsonl").mkdir(parents=True, exist_ok=True)  # 指到了一个文件夹：写不进去
    settings = replace(qworld.settings, caller="desk-bot", query_log="logs/a-folder.jsonl")
    plain = memory_search({"query": "越南那批订单还是小李跟"}, settings=replace(settings, query_log=None))
    assert call_tool("memory_search", {"query": "越南那批订单还是小李跟"}, settings=settings) == plain
    said = capsys.readouterr().err
    assert "问答日志没记上" in said and "小李" not in said


@pytest.mark.parametrize(("text", "says"), [
    ("Q:/javmem/qa.jsonl", "相对路径"), ("/var/qa.jsonl", "相对路径"), ("\\\\host\\share\\qa.jsonl", "相对路径"),
    ("../qa.jsonl", "不能写"), ("logs/../../qa.jsonl", "不能写"), ("logs/a:b.jsonl", "冒号"),
])
def test_the_log_must_be_a_path_inside_the_data_dir(tmp_path: Path, text: str, says: str) -> None:
    with pytest.raises(ConfigError, match=says):
        Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path), "JAVMEM_QUERY_LOG": text})


def test_the_log_may_not_land_in_the_repo(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    with pytest.raises(ConfigError, match="仓库"):
        Settings.from_env({"JAVMEM_DATA_DIR": str(repo / "tests" / "no-such-data"), "JAVMEM_QUERY_LOG": "logs/qa.jsonl"})
    good = Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path), "JAVMEM_QUERY_LOG": " logs/qa.jsonl "})
    assert Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path), "JAVMEM_QUERY_LOG": "./logs/qa.jsonl"}).query_log == "logs/qa.jsonl"
    assert good.query_log == "logs/qa.jsonl" and good.query_log_file == tmp_path.resolve() / "logs" / "qa.jsonl"
    moved = replace(good, data_dir=tmp_path / "restored")  # 恢复出来的、拷出来的那一份：跟着换
    assert moved.query_log_file == tmp_path / "restored" / "logs" / "qa.jsonl"


# ---------- 撤回时一起清 ----------


def _touching(found: list[dict[str, object]], packet: str) -> list[dict[str, object]]:
    return [row for row in found if qalog._touches(row, {packet}, set())]


def test_withdraw_and_purge_clear_the_rows_that_point_at_withdrawn_content(tmp_path: Path) -> None:
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    call_tool("memory_search", {"query": "越南那批订单交给小李跟", "include_history": True}, settings=settings)  # 事实：P0920 的
    call_tool("raw_search", {"query": "小李"}, settings=settings)  # 原文句：有 P0920 的
    call_tool("entity_card", {"entity": "李明"}, settings=settings)  # 别名、关系：证据有 P0920 的
    call_tool("memory_search", {"query": "舱位什么时候订"}, settings=settings)
    call_tool("entity_card", {"entity": "越南那批"}, settings=replace(settings, caller="trial-bot"))  # 测试库的
    before = rows(settings)
    pointing = _touching(before, P0920)
    assert len(pointing) == 3 and len(before) == 5
    report = withdraw(settings, "prod", packets=[P0920])
    assert report.query_log_deleted == len(pointing) and report.to_dict()["query_log_deleted"] == len(pointing)
    after = rows(settings)
    assert _touching(after, P0920) == [] and len(after) == len(before) - len(pointing)
    assert any(row["library"] == "test" for row in after)  # 别的库的不动
    again = withdraw(settings, "prod")  # 不写目标再跑一次：没有要删的了
    assert again.query_log_deleted == 0
    call_tool("raw_search", {"query": "小李"}, settings=settings)  # 撤回以后再问：撤回的查不到，这一行不指着它
    purged = purge(settings, "prod", P0920)
    assert purged.query_log_deleted == 0 and purged.to_dict()["query_log_deleted"] == 0
    assert _touching(rows(settings), P0920) == []


def test_purging_an_old_revision_clears_only_its_query_logs(tmp_path: Path) -> None:
    """历史版本和当前版本共用包号时，彻底删除只清理历史版本产生的日志。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    old = call_tool("raw_search", {"query": "越南那批订单"}, settings=settings)
    assert old["items"] and old["items"][0]["evidence"][0]["revision"] == 1

    world.drop(
        "inbox/desk-bot",
        build_packet(
            packet_id=P0920,
            revision=2,
            body="## 原话 · 10:30\n- [10:30] 我：新版本仍然有效。\n",
        ),
    )
    world.intake()
    current = call_tool("raw_search", {"query": "新版本仍然有效"}, settings=settings)
    assert current["items"] and current["items"][0]["evidence"][0]["revision"] == 2

    report = purge(settings, "prod", P0920, revision=1)

    assert report.query_log_deleted == 1
    remaining = rows(settings)
    assert len(remaining) == 1
    assert remaining[0]["items"][0]["packet_revisions"] == [{"packet_id": P0920, "revision": 2}]
    call_tool("raw_search", {"query": "新版本仍然有效"}, settings=settings)
    assert len(rows(settings)) == 2


def test_withdrawing_one_fact_clears_the_rows_that_got_it(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    answer = call_tool("memory_search", {"query": "舱位什么时候订好"}, settings=settings)
    fact = next(item["id"] for item in answer["items"] if item["kind"] == "fact")
    call_tool("entity_card", {"entity": "老周"}, settings=settings)
    for key, value in {"JAVMEM_DATA_DIR": str(world.data), "JAVMEM_SOURCES_FILE": str(world.settings.sources_file),
                       "JAVMEM_ACCESS_FILE": str(world.settings.access_file),
                       "JAVMEM_LEXICON_FILE": str(world.settings.lexicon_file), "JAVMEM_QUERY_LOG": "logs/qa.jsonl",
                       "JAVMEM_GRAPH_SYNC": "off"}.items():
        monkeypatch.setenv(key, value)
    gone = [row for row in rows(settings) if any(item["id"] == fact for item in row["items"])]
    assert gone
    assert main(["withdraw", "--library", "prod", "--fact", fact]) in (0, 1)  # 1：主图没接（这个小世界没有主图）
    assert "问答日志：查回来的东西指着撤回内容的问答删了" in capsys.readouterr().out
    assert all(not any(item["id"] == fact for item in row["items"]) for row in rows(settings))


def test_without_the_log_the_reports_are_unchanged(qworld: World) -> None:
    """没配问答日志：撤回、彻底删除的报告里不写 query_log_deleted 这一栏，和以前一字不差。"""
    assert "query_log_deleted" not in WithdrawReport("prod").to_dict()
    assert "query_log_deleted" not in PurgeReport("prod", P0920).to_dict()
    assert WithdrawReport("prod", query_log_deleted=0).to_dict()["query_log_deleted"] == 0


def test_lines_it_cannot_read_are_kept(tmp_path: Path) -> None:
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path)}), query_log="logs/qa.jsonl")
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True)
    bad = b"not json\n"
    pointing = json.dumps({"format": qalog.FORMAT, "library": "prod", "items": [{"kind": "raw", "id": f"{P0920}#1.1.1"}]})
    other = json.dumps({"format": qalog.FORMAT, "library": "test", "items": [{"kind": "raw", "id": f"{P0920}#1.1.1"}]})
    path.write_bytes(bad + pointing.encode() + b"\n" + other.encode() + b"\n")
    assert qalog.clean_logs(settings, "prod", {P0920}, set()) == qalog.Cleaned(1, [])
    assert path.read_bytes() == bad + other.encode() + b"\n"
    # 没配、也没记过一笔的数据目录：没有问答日志（报告里不写那一栏）
    assert qalog.clean_logs(replace(settings, query_log=None), "prod", {P0920}, set()) == qalog.Cleaned(None, [])


# ---------- D243 修补：样子不对的行、几本日志、清不掉的、写了一半的、等锁（审阅 ②③ 第 2、4、6 到 10 条） ----------


def _append_rows(path: Path, *rows: object) -> None:
    with path.open("ab") as handle:
        for row in rows:
            handle.write((row if isinstance(row, bytes) else json.dumps(row, ensure_ascii=False).encode("utf-8")) + b"\n")


def _env_of(world: World, monkeypatch: pytest.MonkeyPatch, **extra: str) -> None:
    for key in [key for key in os.environ if key.startswith("JAVMEM_")]:
        monkeypatch.delenv(key)
    for key, value in {"JAVMEM_DATA_DIR": str(world.data), "JAVMEM_SOURCES_FILE": str(world.settings.sources_file),
                       "JAVMEM_ACCESS_FILE": str(world.settings.access_file),
                       "JAVMEM_LEXICON_FILE": str(world.settings.lexicon_file), "JAVMEM_TIMEZONE": "+08:00",
                       "JAVMEM_GRAPH_SYNC": "off", **extra}.items():
        monkeypatch.setenv(key, value)


def test_rows_of_another_shape_do_not_stop_a_withdrawal(tmp_path: Path) -> None:
    """合法的 JSON、样子却不对的行（别的格式、items 不是列表、编号不是字）照原样留着，撤回照常做完（清向量这些），
    指着撤回内容的行照常删掉（审阅第 2 条：以前抛 TypeError，账本那一半提交了、后面几步都跳过，再撤回还停在这一行）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    answer = call_tool("memory_search", {"query": "越南订单的定金到账了吗"}, settings=settings)  # 事实：只出自 DEPOSIT 那一包
    assert any(item["kind"] == "fact" for item in answer["items"])
    path = settings.query_log_file
    assert path is not None
    odd = [{"format": "javmem-query-log/2", "library": "prod", "items": [{"kind": "fact", "id": "F1", "sentences": 3}]},
           {"format": qalog.FORMAT, "library": "prod", "items": 5},
           {"format": qalog.FORMAT, "library": "prod",
            "items": [{"kind": "raw", "id": 7, "sentences": "x", "packets": 3}, 4, {"kind": "fact", "sentences": [None]}]}]
    _append_rows(path, *odd)
    kept = path.read_bytes().splitlines()[1:]
    report = withdraw(settings, "prod", packets=[DEPOSIT])
    assert report.query_log_deleted == 1 and report.query_log_problems == []
    assert report.vectors_deleted >= 1  # 清日志后面的几步照常做完
    assert path.read_bytes().splitlines() == kept
    assert withdraw(settings, "prod").query_log_deleted == 0  # 再撤回一次（不写目标）也不停


def test_a_log_that_fails_to_clean_is_reported_and_the_rest_still_runs(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """清日志出了想不到的错：报出来（报告、屏幕、退出码 1），不吞掉；账本、向量、主图那几步照常做完；再撤回一次接着清。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    call_tool("raw_search", {"query": "小李"}, settings=settings)  # 原文句：有 P0920 的
    _env_of(world, monkeypatch, JAVMEM_QUERY_LOG="logs/qa.jsonl")
    real_clean = qalog.clean_file
    graph_calls: list[str] = []
    real_graph = cli.graph_after_admin

    def counting_graph(settings: Settings, library: str, **kwargs: object) -> object:
        graph_calls.append(library)
        return real_graph(settings, library, **kwargs)  # type: ignore[arg-type]

    def broken(*args: object, **kwargs: object) -> int:
        raise RuntimeError("想不到的错")

    monkeypatch.setattr(qalog, "clean_file", broken)
    monkeypatch.setattr(cli, "graph_after_admin", counting_graph)
    capsys.readouterr()
    assert main(["withdraw", "--library", "prod", "--packet", P0920, "--report", str(tmp_path / "r.json")]) == 1
    said = capsys.readouterr().out
    assert "没做成：问答日志 logs/qa.jsonl 没清成（RuntimeError" in said
    found = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert found["packets"] == [P0920] and len(found["query_log_problems"]) == 1 and graph_calls == ["prod"]
    assert _touching(rows(settings), P0920)  # 还没清
    monkeypatch.setattr(qalog, "clean_file", real_clean)
    main(["withdraw", "--library", "prod"])  # 不写目标再撤回一次：接着清
    assert _touching(rows(settings), P0920) == [] and "没做成" not in capsys.readouterr().out


def test_purge_reports_a_log_that_fails_to_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    withdraw(settings, "prod", packets=[P0920])
    _env_of(world, monkeypatch, JAVMEM_QUERY_LOG="logs/qa.jsonl")

    def broken(*args: object, **kwargs: object) -> int:
        raise RuntimeError("想不到的错")

    monkeypatch.setattr(qalog, "clean_file", broken)
    report = purge(settings, "prod", P0920)
    assert report.sentences > 0 and len(report.query_log_problems) == 1 and report.incomplete == []
    assert main(["purge", "--library", "prod", "--packet", P0920, "--yes"]) == 1
    assert "没做成：问答日志 logs/qa.jsonl 没清成（RuntimeError" in capsys.readouterr().out


def test_every_log_this_data_dir_has_had_is_cleaned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    """撤回不管这个进程配没配 JAVMEM_QUERY_LOG，头一回写的时候记在 `logs/query-log-files.json` 的每一本都清（审阅第 4 条：
    以前只清这个进程配的那一本，没配就悄悄一行不清）。"""
    world = build_world(tmp_path / "w")
    first, second = logged(world, "desk"), logged(world, "bots/desk-two")
    call_tool("raw_search", {"query": "小李"}, settings=first)
    call_tool("raw_search", {"query": "小李"}, settings=second)
    call_tool("memory_search", {"query": "舱位什么时候订"}, settings=second)
    index = json.loads((world.data / "logs" / qalog.INDEX_FILE).read_text(encoding="utf-8"))
    assert index == {"format": qalog.INDEX_FORMAT, "files": ["logs/bots/desk-two.jsonl", "logs/desk.jsonl"]}
    _env_of(world, monkeypatch)  # 这个进程没配
    capsys.readouterr()
    main(["withdraw", "--library", "prod", "--packet", P0920])
    assert "问答日志：查回来的东西指着撤回内容的问答删了 2 行" in capsys.readouterr().out
    assert _touching(rows(first), P0920) == [] and _touching(rows(second), P0920) == [] and len(rows(second)) == 1
    plain = withdraw(replace(world.settings, query_log=None), "prod")
    assert plain.query_log_deleted == 0 and "query_log_deleted" in plain.to_dict()


def test_restore_check_passes_on_a_log_it_could_not_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """恢复核对照撤回清单再撤回、再彻底删除：问答日志没清成的照样记进它的 problems，不悄悄吞掉。"""
    from javmem.application.governance import withdraw as withdrawing
    from javmem.application.operations import backup

    world = build_world(tmp_path / "w")
    said = "问答日志 logs/qa.jsonl 没清成（PermissionError：可能有别的程序开着它）：再撤回一次（不写目标也行）接着清"
    monkeypatch.setattr(withdrawing, "withdraw", lambda settings, name, **kwargs: WithdrawReport(
        name, query_log_deleted=0, query_log_problems=[said]))
    monkeypatch.setattr(withdrawing, "purge", lambda settings, name, packet_id, **kwargs: PurgeReport(
        name, packet_id, query_log_deleted=0, query_log_problems=[said]))
    monkeypatch.setattr(backup, "_needs_purge", lambda *args: True)
    report = backup.RestoreReport("from", "to")
    records = {"library": "prod", "packets": [{"packet_id": P0920, "purged_at": "2031-01-02T03:04:05+08:00"}]}
    backup._withdraw_again(world.settings, [records], report)
    assert report.problems == [f"prod 库撤回以后：{said}", f"prod 库彻底删除 {P0920} 以后：{said}"]


def test_a_data_dir_that_never_had_a_query_log_reports_as_before(tmp_path: Path) -> None:
    world = build_world(tmp_path / "w")
    for found in (withdraw(world.settings, "prod", packets=[P0920]).to_dict(), purge(world.settings, "prod", P0920).to_dict()):
        assert "query_log_deleted" not in found and "query_log_problems" not in found


def test_a_broken_list_of_logs_is_reported_and_stops_new_rows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """记着有哪几本日志的那一笔读不了（手改坏了、写了数据目录外的路径）：撤回报出来（不抄里面写的），配着的那一本照样清；
    新的问也不再往日志里写（清不到的日志不能接着攒）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    call_tool("raw_search", {"query": "小李"}, settings=settings)
    index = world.data / "logs" / qalog.INDEX_FILE
    index.write_text(json.dumps({"format": qalog.INDEX_FORMAT, "files": ["logs/qa.jsonl", "../elsewhere.jsonl"]}), encoding="utf-8")
    capsys.readouterr()
    call_tool("raw_search", {"query": "报价单"}, settings=settings)
    assert "问答日志没记上" in capsys.readouterr().err and len(rows(settings)) == 1
    report = withdraw(settings, "prod", packets=[P0920])
    assert report.query_log_deleted == 1 and len(report.query_log_problems) == 1
    assert qalog.INDEX_FILE in report.query_log_problems[0] and "elsewhere" not in report.query_log_problems[0]
    nothing = withdraw(replace(settings, query_log=None), "prod")
    assert nothing.query_log_deleted == 0 and len(nothing.query_log_problems) == 1


@pytest.mark.parametrize("text", [
    "ledger/prod.db", "l3/l3.db", "logs/query-denied.log", "logs/versions-status.json", "logs/backup-status.json",
    "logs/token-ledger.csv", "inbox/desk-bot/2031-01-01_0000_desk-bot.md", "logs", "logs/", "logs/.jsonl", "qa.jsonl",
    "NUL", "CON", "logs/NUL.jsonl", "logs/com1.jsonl", "logs/qa.jsonl.", "logs./qa.jsonl", "~/qa.jsonl", "logs/qa\x00.jsonl",
    "logs/a*b.jsonl", "logs/a?.jsonl", "logs/a|b.jsonl", "logs/lexicon.merges.jsonl", "logs/query-log-files.json",
    "Logs/qa.jsonl", "logs/QA.JSONL",
])
def test_the_log_must_be_a_jsonl_file_under_logs(tmp_path: Path, text: str) -> None:
    """只收数据目录 `logs/` 底下的一个 `.jsonl`，javmem 自己的文件不收（审阅第 6 条：以前配成账本，账本尾巴上多出了字节）。"""
    with pytest.raises(ConfigError, match="JAVMEM_QUERY_LOG"):
        Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path), "JAVMEM_QUERY_LOG": text})


@pytest.mark.parametrize(("text", "kept"), [
    ("logs/query-log.jsonl", "logs/query-log.jsonl"), ("./logs/qa.jsonl", "logs/qa.jsonl"),
    ("logs\\bots\\desk.jsonl", "logs/bots/desk.jsonl"), ("logs//qa.jsonl", "logs/qa.jsonl"),
])
def test_jsonl_files_under_logs_are_taken(tmp_path: Path, text: str, kept: str) -> None:
    assert Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path), "JAVMEM_QUERY_LOG": text}).query_log == kept


def test_a_file_that_is_not_a_query_log_is_never_written(qworld: World, capsys: pytest.CaptureFixture[str]) -> None:
    """配的那个文件已经有了、开头却不是问答日志的样子（别的程序的、SQLite 库改了名字的）：一个字不往里写，这一问照常答。"""
    logs = qworld.data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    foreign = logs / "notes-of-another-tool.jsonl"
    foreign.write_bytes(b'{"note": "another tool wrote this"}\n')
    renamed = logs / "renamed-ledger.jsonl"
    shutil.copyfile(qworld.data / "ledger" / "prod.db", renamed)
    for path in (foreign, renamed):
        before = path.read_bytes()
        settings = replace(qworld.settings, caller="desk-bot", query_log=f"logs/{path.name}")
        plain = memory_search({"query": "越南那批订单谁在跟"}, settings=replace(settings, query_log=None))
        capsys.readouterr()
        assert call_tool("memory_search", {"query": "越南那批订单谁在跟"}, settings=settings) == plain
        assert path.read_bytes() == before
        said = capsys.readouterr().err
        assert "问答日志没记上" in said and "不是问答日志" in said


def test_a_half_written_line_is_not_joined_to_the_next(tmp_path: Path) -> None:
    """上一行只写了一半（进程被杀、盘满）：下一行另起一行，撤回清得掉；写了一半的那一行提到撤回的包的也清掉，
    别的照原样留着（审阅第 7 条：以前接在它后面，整行认不出来，撤回永远清不掉）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    torn = b'{"format": "javmem-query-log/1", "time": "2031-02-03T04:05:06+08:00", "library": "prod", "items": [{"ki'
    path.write_bytes(torn)
    call_tool("raw_search", {"query": "小李"}, settings=settings)  # 指着 P0920
    lines = path.read_bytes().splitlines()
    assert len(lines) == 2 and lines[0] == torn and json.loads(lines[1])["tool"] == "raw_search"
    mentioning = b'{"format": "javmem-query-log/1", "library": "prod", "items": [{"kind": "raw", "id": "' + P0920.encode() + b"#1"
    _append_rows(path, mentioning)
    assert withdraw(settings, "prod", packets=[P0920]).query_log_deleted == 2
    assert path.read_bytes() == torn + b"\n"


def test_a_busy_log_holds_an_answer_up_a_second_at_most(qworld: World, capsys: pytest.CaptureFixture[str]) -> None:
    """记一行等锁最多等 APPEND_WAIT 秒（撤回正在重写这一本），还拿不到这一行不记，标准错误打一行（审阅第 8 条：以前等满 10 秒）。"""
    settings = logged(qworld, "busy")
    path = settings.query_log_file
    assert path is not None and qalog.APPEND_WAIT <= 1.0
    # 拿不到锁隔几毫秒就再试（审阅 甲乙：以前隔 50 毫秒，几个查询服务一起写时抢不过的等满 1 秒、丢了那一行）
    assert qalog.LOCK_RETRY <= 0.005
    plain = memory_search({"query": "越南那批订单"}, settings=replace(settings, query_log=None))
    capsys.readouterr()
    with qalog._locked(path):
        started = time.monotonic()
        assert call_tool("memory_search", {"query": "越南那批订单"}, settings=settings) == plain
        waited = time.monotonic() - started
    assert waited < qalog.APPEND_WAIT + 1.5
    assert rows(settings) == [] and "问答日志没记上（锁一直被占着" in capsys.readouterr().err


def test_nothing_to_drop_means_no_rewrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """一行都不删的不重写、不写临时文件（审阅第 8 条：以前每次撤回都把整本写一遍临时文件）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    call_tool("memory_search", {"query": "舱位什么时候订"}, settings=settings)  # 不指着 P0920
    path = settings.query_log_file
    assert path is not None
    before = path.read_bytes()

    def no_rewrite(*args: object, **kwargs: object) -> None:
        raise AssertionError("一行都不删还换了一遍文件")

    monkeypatch.setattr(qalog, "_replace", no_rewrite)
    assert qalog.clean_file(path, "prod", {P0920}, set()) == 0
    assert path.read_bytes() == before and not list(path.parent.glob("*.part"))


def _raw_row(sentence_id: str) -> bytes:
    return json.dumps({"format": qalog.FORMAT, "library": "prod", "items": [{"kind": "raw", "id": sentence_id}]}).encode() + b"\n"


def test_a_row_being_written_while_a_withdrawal_cleans_is_not_left_behind(tmp_path: Path) -> None:
    """一问拿着日志的锁、照账本核过“没撤回”、正要追加，撤回这时候提交、清日志：一行都不删的时候也要拿一下锁，等那一行
    写完再看一眼它（审阅 甲乙：以前先不拿锁看一遍就回 0，那一行留了下来，要等下一次撤回）。"""
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path)}), query_log="logs/qa.jsonl")
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True)
    path.write_bytes(_raw_row("2031-01-02_2300_demo-bot#1.1.1"))
    pointing = _raw_row(f"{P0920}#1.1.1")
    holding, release = threading.Event(), threading.Event()

    def appender() -> None:
        with qalog._locked(path):  # 拿着锁、核过了，还没追加
            holding.set()
            release.wait(5)
            qalog._append(path, "logs/qa.jsonl", pointing)

    thread = threading.Thread(target=appender)
    thread.start()
    assert holding.wait(5)
    threading.Timer(0.3, release.set).start()
    try:
        assert qalog.clean_file(path, "prod", {P0920}, set()) == 1
    finally:
        release.set()
        thread.join()
    assert pointing not in path.read_bytes() and path.read_bytes() == _raw_row("2031-01-02_2300_demo-bot#1.1.1")


def test_a_first_line_cut_shorter_than_the_format_still_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """头一行只写了一点点就断了（比 format 那一截还短）：照样认它是问答日志，接着一行一行记（审阅 甲乙：以前看开头的
    29 个字节，后面接着的下一行也算进去了，这一本从此一个字不记）。删除演练也认得它。"""
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path)}), query_log="logs/qa.jsonl")
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"format": "jav')
    for index in range(3):
        qalog.record(settings, "raw_search", {"query": f"编的第{index}句问话"}, {"ok": True, "library": "prod", "items": []},
                     0.0, "2031-01-02T03:04:05+08:00")
    lines = path.read_bytes().splitlines()
    assert len(lines) == 4 and lines[0] == b'{"format": "jav'
    assert [json.loads(line)["arguments"]["query"] for line in lines[1:]] == [f"编的第{index}句问话" for index in range(3)]
    assert "问答日志没记上" not in capsys.readouterr().err and qalog.looks_like_log(path)
    (tmp_path / "logs" / "blank.jsonl").write_bytes(b"\n" + lines[1] + b"\n")
    assert not qalog.looks_like_log(tmp_path / "logs" / "blank.jsonl")  # 头一行是空的：不是这样写出来的


def test_a_log_cleaned_down_to_nothing_keeps_recording(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """撤回把一本里的行全删了，剩下一个空文件：它照样是问答日志，下一问照记（空文件不算“开头不是问答日志的样子”）。"""
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path)}), query_log="logs/qa.jsonl")
    path = settings.query_log_file
    assert path is not None
    qalog.record(settings, "raw_search", {"query": "编的问话"}, {"ok": True, "library": "prod",
                 "items": [{"kind": "raw", "id": f"{P0920}#1.1.1"}]}, 0.0, "2031-01-02T03:04:05+08:00")
    assert qalog.clean_file(path, "prod", {P0920}, set()) == 1 and path.read_bytes() == b""
    qalog.record(settings, "raw_search", {"query": "编的另一句问话"}, {"ok": True, "library": "prod", "items": []},
                 0.0, "2031-01-02T03:04:05+08:00")
    assert [json.loads(line)["arguments"]["query"] for line in path.read_bytes().splitlines()] == ["编的另一句问话"]
    assert "问答日志没记上" not in capsys.readouterr().err


def test_line_separators_in_a_question_stay_inside_their_row(tmp_path: Path) -> None:
    """问话里的 U+2028、U+2029、U+0085 照转义写（审阅 甲乙：原样写的话，按 str.splitlines() 读的程序会把一行断成几截）。"""
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path)}), query_log="logs/qa.jsonl")
    path = settings.query_log_file
    assert path is not None
    asked = "编的问话 第二截 第三截\x85第四截"
    qalog.record(settings, "memory_search", {"query": asked, "limit": 0},
                 {"ok": False, "tool": "memory_search", "error": {"code": "invalid_argument"}}, 0.0, "2031-01-02T03:04:05+08:00")
    text = path.read_text(encoding="utf-8")
    assert len(text.splitlines()) == 1 and json.loads(text)["arguments"]["query"] == asked


@pytest.mark.skipif(os.name != "nt", reason="只有 Windows 上别的程序开着的文件换不了")
def test_a_log_held_open_elsewhere_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """别的程序（比如 loop 读日志的）开着它：等一会儿还换不了就报出来（审阅第 9 条）；放开以后再撤回一次接着清。
    开一下就关的，等的这一会儿里换上了，不报。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    call_tool("raw_search", {"query": "小李"}, settings=settings)
    path = settings.query_log_file
    assert path is not None
    monkeypatch.setattr(qalog, "REPLACE_WAIT", 0.3)
    with open(path, "rb"):
        report = withdraw(settings, "prod", packets=[P0920])
    assert report.query_log_deleted == 0 and len(report.query_log_problems) == 1
    assert "PermissionError" in report.query_log_problems[0] and not list(path.parent.glob("*.part"))
    monkeypatch.setattr(qalog, "REPLACE_WAIT", 5.0)
    handle = open(path, "rb")  # noqa: SIM115 - 另一个线程过一会儿关
    closer = threading.Timer(0.5, handle.close)
    closer.start()
    try:
        again = withdraw(settings, "prod")
    finally:
        closer.join()
        handle.close()
    assert again.query_log_deleted == 1 and again.query_log_problems == []
    assert _touching(rows(settings), P0920) == []


def test_a_withdrawal_between_the_answer_and_the_row_is_not_missed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """撤回正好在答完以后、记下以前做完（审阅第 10 条，以前照代码推的）：拿到日志的锁以后照账本再核一遍，指着撤回内容的
    这一行不记。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    real_record = qalog.record

    def late(*args: object, **kwargs: object) -> None:
        withdraw(replace(settings, query_log=None), "prod", packets=[P0920])  # 撤回提交、清完日志，这一行才来
        real_record(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(qalog, "record", late)
    answer = call_tool("entity_card", {"entity": "李明"}, settings=settings)  # 别名、关系：证据有 P0920 的
    assert P0920 in json.dumps(answer)
    monkeypatch.setattr(qalog, "record", real_record)
    assert _touching(rows(settings), P0920) == []
    call_tool("entity_card", {"entity": "老周"}, settings=settings)  # 不指着撤回内容的照记
    assert [row["tool"] for row in rows(settings)] == ["entity_card"]


def test_evidence_comes_from_the_answers_own_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    """事实、关系、别名的全部证据句，在答的那个读事务里取（审阅第 10 条：以前答完另开连接读，撤回正好提交在中间，
    证据句就对不上答的时候的了）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")

    def no_second_read(*args: object, **kwargs: object) -> None:
        raise AssertionError("另开了一个连接读证据句")

    monkeypatch.setattr(qalog, "_read_evidence", no_second_read)
    capsys.readouterr()
    for tool, arguments in (("entity_card", {"entity": "李明"}), ("memory_search", {"query": "越南那批订单谁在跟"}),
                            ("timeline", {"entity": "越南那批订单", "time_from": "2026-09-01"}),
                            ("relation_at", {"entity": "周建华", "relation": "任职于", "at": "2026-11-10"})):
        call_tool(tool, arguments, settings=settings)
    assert "问答日志没记上" not in capsys.readouterr().err
    found = rows(settings)
    assert len(found) == 4
    for row in found:
        linked = [item for item in row["items"] if item["kind"] in ("fact", "relation", "alias")]
        assert linked and all(item["sentences"] for item in linked)


# ---------- D243 修补：审阅 甲乙 第 1、3 到 9 条 ----------

HOLDER = """\
import sys
from pathlib import Path
from javmem.application.query import qalog
with qalog._locked(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.readline()
"""


@pytest.mark.skipif(os.name != "nt", reason="只有 Windows 上的锁会挡住别的进程读这个文件")
def test_the_lock_files_stay_readable_while_held(tmp_path: Path) -> None:
    """问答日志的锁锁 .lock 文件远处的一个字节（照 backup.FAR_BYTE）：一问正拿着锁时，备份、推异地照样读得了它（第 1 条：
    以前锁第 0 个字节，这时候 javmem backup 整个没成）。锁照样锁得住。"""
    path = tmp_path / "logs" / "qa.jsonl"
    path.parent.mkdir(parents=True)
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              encoding="utf-8")
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        assert (path.parent / "qa.jsonl.lock").read_bytes() == b""
        with pytest.raises(qalog.LogBusy), qalog._locked(path, 0.2):
            pass
    finally:
        assert holder.stdin is not None
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(30)


def test_backup_and_the_drill_leave_the_query_log_locks_out(tmp_path: Path) -> None:
    """备份、删除演练拷数据目录时，问答日志旁边的 .lock 不拷（锁文件拷了没用）。日志、那一笔照拷。"""
    from javmem.application.operations import backup
    from javmem.evaluation.drill.common import copy_data_dir

    for name in ("qa.jsonl.lock", "desk-two.jsonl.lock", f"{qalog.INDEX_FILE}.lock"):
        assert backup._is_lock(name) and qalog.is_lock_name(name)
    assert not backup._is_lock("qa.jsonl") and not qalog.is_lock_name(qalog.INDEX_FILE)
    source = tmp_path / "source"
    logs = source / "logs"
    logs.mkdir(parents=True)
    for name in ("qa.jsonl", "qa.jsonl.lock", qalog.INDEX_FILE, f"{qalog.INDEX_FILE}.lock"):
        (logs / name).write_bytes(b"")
    copy_data_dir(source, tmp_path / "copy")
    assert sorted(path.name for path in (tmp_path / "copy" / "logs").iterdir()) == sorted([qalog.INDEX_FILE, "qa.jsonl"])


def test_a_log_left_out_of_the_list_is_still_cleaned(tmp_path: Path) -> None:
    """`logs/query-log-files.json` 删了、手改少了一本：撤回另外照 `logs/` 底下开头是问答日志样子的 `.jsonl` 找，照样清
    （第 3 条：以前只认那一笔，没人再写的那一本撤回再也清不到，删除演练却查得出来）。"""
    world = build_world(tmp_path / "w")
    old, still = logged(world, "old-bot"), logged(world, "still-bot")
    call_tool("raw_search", {"query": "小李"}, settings=old)
    call_tool("raw_search", {"query": "小李"}, settings=still)
    (world.data / "logs" / qalog.INDEX_FILE).unlink()
    call_tool("memory_search", {"query": "舱位什么时候订"}, settings=still)  # 还配着的那一本又记回那一笔，没配的那本没人记
    assert json.loads((world.data / "logs" / qalog.INDEX_FILE).read_text(encoding="utf-8"))["files"] == ["logs/still-bot.jsonl"]
    report = withdraw(replace(world.settings, query_log=None), "prod", packets=[P0920])
    assert report.query_log_deleted == 2 and report.query_log_problems == []
    assert _touching(rows(old), P0920) == [] and _touching(rows(still), P0920) == []


@pytest.mark.skipif(os.name != "nt", reason="联接（junction）只有 Windows 上有，建它不用管理员")
def test_a_logs_folder_that_leads_elsewhere_is_never_written(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """数据目录的 `logs` 是联接、指到别处（比如仓库里）：一个字不往那边写（第 4 条：以前只看写法，配置以后才换成联接的拦不住）。"""
    import _winapi

    data = tmp_path / "data"
    data.mkdir()
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(data)}), query_log="logs/qa.jsonl")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _winapi.CreateJunction(str(elsewhere), str(data / "logs"))
    qalog.record(settings, "raw_search", {"query": "编的问话"}, {"ok": True, "library": "prod", "items": []}, 0.0,
                 "2031-01-02T03:04:05+08:00")
    assert list(elsewhere.iterdir()) == []
    assert "问答日志没记上" in capsys.readouterr().err


def test_an_indented_json_file_is_not_taken_for_a_query_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """头一行就是一个 `{` 的缩进 JSON：不认成“头一行只写了一点点就断了”的问答日志，一个字不往里写，删除演练也不认它
    （第 5 条）。断得很短的头一行后面跟着的是完整的一行，才认。"""
    settings = replace(Settings.from_env({"JAVMEM_DATA_DIR": str(tmp_path)}), query_log="logs/export.jsonl")
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True)
    pretty = json.dumps({"note": "编的一份导出", "items": []}, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    path.write_bytes(pretty)
    qalog.record(settings, "raw_search", {"query": "编的问话"}, {"ok": True, "library": "prod", "items": []}, 0.0,
                 "2031-01-02T03:04:05+08:00")
    assert path.read_bytes() == pretty and not qalog.looks_like_log(path)
    assert "不是问答日志" in capsys.readouterr().err


def test_a_half_written_line_that_only_asks_about_the_packet_is_kept(tmp_path: Path) -> None:
    """写了一半的行，只在问话里提到撤回的包号（`items` 还没写到）的照原样留着：问话里提到的不删（第 6 条，D244 ②）；
    `items` 里写着它的照删。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    asking = b'{"format": "javmem-query-log/1", "library": "prod", "arguments": {"packet_id": "' + P0920.encode() + b'"}, "ok": tr'
    pointing = (b'{"format": "javmem-query-log/1", "library": "prod", "arguments": {}, "ok": true, "items": [{"kind": "raw", "id": "'
                + P0920.encode() + b"#1")
    _append_rows(path, asking, pointing)
    assert withdraw(settings, "prod", packets=[P0920]).query_log_deleted == 1
    assert path.read_bytes() == asking + b"\n"


def test_a_list_of_logs_saved_with_a_bom_is_read(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`logs/query-log-files.json` 带 BOM（PowerShell 5.1、老记事本存的）照读（第 7 条：以前读不了，从此一行不记、撤回报没清成）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    call_tool("raw_search", {"query": "小李"}, settings=settings)
    index = world.data / "logs" / qalog.INDEX_FILE
    index.write_bytes(b"\xef\xbb\xbf" + index.read_bytes())
    capsys.readouterr()
    call_tool("memory_search", {"query": "舱位什么时候订"}, settings=settings)
    assert "问答日志没记上" not in capsys.readouterr().err and len(rows(settings)) == 2
    report = withdraw(replace(settings, query_log=None), "prod", packets=[P0920])
    assert report.query_log_deleted == 1 and report.query_log_problems == []


def test_purge_cleans_the_log_by_the_same_rule_as_the_check_under_the_lock(tmp_path: Path) -> None:
    """彻底删除清日志认的，和拿锁以后照账本再核的是同一套（第 8 条）：发件人撤回了、结果库还没清的信（撤回中途断了），
    信里别的句子不是撤回的内容，指着它们的行不删（以前彻底删除多删了）。"""
    world = build_world(tmp_path / "w")
    settings = logged(world, "qa")
    (mail,) = world.rows("SELECT packet_id, revision, message_id, sentence_id FROM raw_sentences WHERE packet_id = ?"
                         " AND message_id IS NOT NULL ORDER BY id LIMIT 1", MAIL_ID)
    withdraw(settings, "prod", packets=[P0920])
    path = settings.query_log_file
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = _raw_row(str(mail["sentence_id"]))
    path.write_bytes(kept)
    conn = sqlite3.connect(world.data / "ledger" / "prod.db")
    try:
        conn.execute("INSERT INTO masked_mails (packet_id, revision, message_id, masked_at, store_cleaned_at)"
                     " VALUES (?, ?, ?, '2031-01-02T03:04:05+08:00', NULL)", (mail["packet_id"], mail["revision"], mail["message_id"]))
        conn.commit()
    finally:
        conn.close()
    assert purge(settings, "prod", P0920).query_log_deleted == 0
    assert path.read_bytes() == kept
