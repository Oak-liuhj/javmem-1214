"""javmem regress 拆成两段（D243 ①，loop 要的）：`--stage build` 只建账、只出候选，不读金标准、出处；`--stage score` 只打分、
算命中、和基准比；两段出的数和一遍跑完的一字不差。证据命中率那一层（`evidence --dump`、`--score`）在查询接口的编的小世界
（tests/query_world.py）上量；命令那一层用假的子进程，看 build 那一段碰没碰金标准、出处（那几个文件根本不在）。

编的小套件整个两种都跑一遍、比一比的那一条只在 ubuntu 跑（和 test_regress_mini.py 一样：Windows 那一路一分钟不加）。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from query_world import build_world

from javmem.evaluation.regress import evidence
from javmem.evaluation.regress import run as regress
from javmem.evaluation.regress.suite import load_suite
from javmem.interfaces.commands.cli import main

QUESTIONS = [
    {"id": "S1", "query": "越南那批订单谁在跟？", "sources": ["2026-09-20_2330_desk-bot ｜ 越南那批订单交给小李跟。"]},
    {"id": "S2", "query": "老周在哪家公司？", "sources": ["2026-09-25_2330_desk-bot ｜ 老周就是周建华，在示例贸易管物流。"]},
    {"id": "S3", "query": "舱位哪天前订好", "sources": ["2026-11-09_2330_desk-bot ｜ 舱位 11 月 12 日前订好"]},
    {"id": "S4", "query": "东湖酒店的合同签了吗？", "absent": True, "sources": []},
]


def asks(questions: list[dict[str, object]]) -> list[dict[str, str]]:
    return [{"id": str(one["id"]), "query": str(one["query"])} for one in questions]


def quiet(line: str) -> None:
    pass


def but_seconds(found: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in found.items() if key != "seconds"}


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("stages")
    build_world(root)
    return root


@pytest.fixture
def asking(built: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """照 javmem regress 给子进程的那样配好环境：数据目录、配置、身份，主图关着。"""
    for key, value in {"JAVMEM_DATA_DIR": str(built / "data"), "JAVMEM_SOURCES_FILE": str(built / "sources.yaml"),
                       "JAVMEM_ACCESS_FILE": str(built / "access.yaml"), "JAVMEM_LEXICON_FILE": str(built / "lexicon.yaml"),
                       "JAVMEM_CALLER": "desk-bot", "JAVMEM_GRAPH_SEARCH": "off"}.items():
        monkeypatch.setenv(key, value)
    return built


def dumped() -> dict[str, object]:
    return json.loads(json.dumps(evidence.dump_candidates(asks(QUESTIONS), graph=False), ensure_ascii=False))


# ---------- 证据命中率那一层 ----------


def test_dump_then_score_gives_what_one_pass_gives(asking: Path) -> None:
    whole = evidence.measure(QUESTIONS, graph=False, log=quiet)
    candidates = dumped()
    scored = evidence.score_candidates(QUESTIONS, candidates, log=quiet)
    assert but_seconds(scored) == but_seconds(whole)
    assert whole["totals"]["ledger"]["5000"] > 0 and whole["totals"]["raw"]["5000"] > 0  # 量到了东西，不是两边都是 0
    assert [one["id"] for one in candidates["questions"]] == ["S1", "S2", "S3", "S4"]  # 记忆里没有的题也查（不知道是哪道）
    assert candidates["questions"][3]["ledger"] is not None and "sources" not in json.dumps(candidates)


def test_the_command_line_dump_and_score_match_one_pass(asking: Path, tmp_path: Path,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    full = tmp_path / "全的题.json"
    full.write_text(json.dumps({"format": "javmem-regress-questions/1", "questions": QUESTIONS}, ensure_ascii=False),
                    encoding="utf-8")
    only = tmp_path / "queries.json"
    only.write_text(json.dumps({"questions": asks(QUESTIONS)}, ensure_ascii=False), encoding="utf-8")
    asked = ["--embedding-model", "fake-embedding", "--fake-embeddings"]
    candidates = tmp_path / "candidates.json"
    assert evidence.main(["--dump", str(candidates), "--questions", str(full), *asked]) == 2  # 全的题带着出处：不收
    assert not candidates.exists() and "sources" in capsys.readouterr().err
    assert evidence.main(["--dump", str(candidates), "--questions", str(only), *asked]) == 0
    scored, whole = tmp_path / "scored.json", tmp_path / "whole.json"
    assert evidence.main(["--score", str(candidates), "--questions", str(full), "--out", str(scored),
                          "--data", str(asking / "data")]) == 0
    assert evidence.main(["--questions", str(full), "--out", str(whole), *asked]) == 0
    a, b = (json.loads(path.read_text(encoding="utf-8")) for path in (scored, whole))
    assert but_seconds(a) == but_seconds(b) and a["questions_sha256"] == hashlib.sha256(full.read_bytes()).hexdigest()
    with pytest.raises(SystemExit):  # 只算分、不查：查的那几样参数不收
        evidence.main(["--score", str(candidates), "--questions", str(full), "--out", str(scored), "--graph"])


@pytest.mark.parametrize("extra", [{"sources": []}, {"absent": True}, {"category": "简单回忆"}, {"answer": "三号仓"}])
def test_the_dump_takes_ids_and_queries_only(extra: dict[str, object]) -> None:
    with pytest.raises(evidence.CandidatesError, match=next(iter(extra))):
        evidence.load_queries(json.dumps({"questions": [{"id": "S1", "query": "问一句", **extra}]}).encode("utf-8"))
    for bad in ({"questions": [{"id": "S1", "query": " "}]}, {"questions": [{"id": "S1", "query": "a"}, {"id": "S1", "query": "b"}]},
                {"questions": []}, ["不是一段"]):
        with pytest.raises(evidence.CandidatesError):
            evidence.load_queries(json.dumps(bad, ensure_ascii=False).encode("utf-8"))
    assert evidence.load_queries(b'{"from": "x", "questions": [{"id": "S1", "query": "q"}]}') == [{"id": "S1", "query": "q"}]


def test_scoring_takes_the_evidence_from_the_ledger_not_the_dump(asking: Path) -> None:
    candidates = dumped()
    good = evidence.score_candidates(QUESTIONS, candidates, log=quiet)
    claimed = 0
    for question in candidates["questions"]:  # type: ignore[union-attr]
        for record in question["ledger"]:
            if "evidence" in record:
                record["evidence"] = ["2026-01-01_0000_x#1.1.1"]
                claimed += 1
    assert claimed and but_seconds(evidence.score_candidates(QUESTIONS, candidates, log=quiet)) == but_seconds(good)


def _first_fact(candidates: dict[str, object]) -> dict[str, str]:
    return next(record for question in candidates["questions"] for record in question["ledger"]  # type: ignore[union-attr]
                if record["kind"] in ("fact", "relation"))


@pytest.mark.parametrize("says", ["这本账里没有", "问话", "对不上", "账本", "candidates/1", "写得不对", "重了"])
def test_scoring_refuses_candidates_that_do_not_belong(asking: Path, says: str) -> None:
    candidates, questions = dumped(), [dict(one) for one in QUESTIONS]
    if says == "这本账里没有":
        _first_fact(candidates)["id"] = "F" + "0" * 16
    elif says == "问话":
        questions[0]["query"] = "越南那批订单现在谁在跟？"
    elif says == "对不上":
        candidates["questions"] = candidates["questions"][:3]  # type: ignore[index]
    elif says == "账本":
        candidates["ledger_version"] = 1
    elif says == "candidates/1":
        candidates["format"] = "something-else/1"
    elif says == "写得不对":
        _first_fact(candidates)["kind"] = "alias"
    else:
        candidates["questions"].append(candidates["questions"][0])  # type: ignore[union-attr]
    with pytest.raises(evidence.CandidatesError, match=says):
        evidence.score_candidates(questions, candidates, log=quiet)


def _files(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def test_scoring_only_reads_the_data_dir(asking: Path) -> None:
    candidates = dumped()
    before = _files(asking / "data")
    evidence.score_candidates(QUESTIONS, candidates, log=quiet)
    assert _files(asking / "data") == before


# ---------- 命令那一层（假的子进程） ----------

SUITE = """\
format: javmem-regress/1
name: 编的两段
config: {JAVMEM_TIMEZONE: "+08:00"}
gold:
  - line: a
    env: {JAVMEM_L3_PROMPT: l3-v17}
    packets: [packets/src/a.md]
    store: l3.db
    score: {gold: 外面/金标准, extra: [外面/盲测], bridges: [外面/桥.yaml], review: 外面/审阅.json}
retrieval:
  - line: a
    packets: [packets/src/a.md]
    store: l3.db
    questions: 外面/全的题.json
    queries: queries.json
    caller: someone
graph: {mode: "off"}
"""
OUTSIDE = "外面"
DUMP = {"format": evidence.DUMP_FORMAT, "routes": ["ledger", "raw"], "questions": [], "graph_degraded": 0,
        "graph_degraded_ids": [], "graph_vectors": None, "ledger_version": 1, "queries": None, "seconds": 0.0}
MEASURE = {"routes": ["ledger", "raw"], "totals": {"ledger": {"5000": 2, "1500": 1}, "raw": {"5000": 1, "1500": 1}},
           "full_at_5000": {}, "sources": 3, "resolved": 3, "questions": 1, "graph_degraded": 0, "graph_degraded_ids": [],
           "graph_vectors": None, "rows": {}, "ledger_version": 1, "queries": None, "seconds": 0.0, "questions_sha256": "x"}
SCORES = {"format": "javmem-score-result/1", "gold": {"items": 2}, "sides": {"javmem": {"facts": {"precision": 0.5}}}}


def suite_here(tmp_path: Path, text: str = SUITE) -> Path:
    (tmp_path / "packets" / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "packets" / "src" / "a.md").write_text("x", encoding="utf-8")
    (tmp_path / "l3.db").write_bytes(b"")
    (tmp_path / "queries.json").write_text(json.dumps({"questions": asks(QUESTIONS[:1])}, ensure_ascii=False),
                                           encoding="utf-8")
    path = tmp_path / "suite.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def outside_files(tmp_path: Path) -> None:
    """外面才有的：金标准、盲测、桥、审阅结果、全的题。build 那一段的测试里它们不在。"""
    for name in ("金标准", "盲测"):
        (tmp_path / OUTSIDE / name).mkdir(parents=True, exist_ok=True)
    (tmp_path / OUTSIDE / "桥.yaml").write_text("x: 1\n", encoding="utf-8")
    (tmp_path / OUTSIDE / "审阅.json").write_text("{}", encoding="utf-8")
    (tmp_path / OUTSIDE / "全的题.json").write_text(json.dumps({"questions": QUESTIONS[:1]}, ensure_ascii=False),
                                                   encoding="utf-8")


def children(calls: list[tuple[str, tuple[str, ...]]]):  # noqa: ANN201
    """假的子进程：照参数写出该写的文件，记下每一条命令。"""
    def run(env, log, *args, module="javmem"):  # noqa: ANN001, ANN202
        calls.append((module, args))
        if module == "javmem" and args[0] == "init":
            (Path(env["JAVMEM_DATA_DIR"]) / "ledger").mkdir(parents=True, exist_ok=True)
        if "--summary" in args:
            Path(args[args.index("--summary") + 1]).write_text(json.dumps({"this_run": {}, "facts": 3}), encoding="utf-8")
        if module == "javmem.evaluation.regress.evidence" and "--dump" in args:
            Path(args[args.index("--dump") + 1]).write_text(json.dumps(DUMP), encoding="utf-8")
        if module == "javmem.evaluation.regress.evidence" and "--score" in args:
            Path(args[args.index("--out") + 1]).write_text(json.dumps(MEASURE), encoding="utf-8")
        if module == "javmem" and args[0] == "score":
            out = Path(args[args.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "分数.json").write_text(json.dumps(SCORES), encoding="utf-8")
        return 0, ""

    return run


def test_build_reads_neither_the_gold_nor_the_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    """金标准、盲测、桥、审阅结果、全的题这几个文件都不在：build 那一段照样建好，一条命令都不带它们。"""
    path = suite_here(tmp_path)
    with pytest.raises(Exception, match="不在"):
        load_suite(path)  # 不分段的照旧要它们都在
    suite = load_suite(path, stage="build")
    assert suite.gold[0].score is None and suite.retrieval[0].questions is None
    assert suite.retrieval[0].queries == tmp_path / "queries.json"
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    out = tmp_path / "建好的"
    assert main(["regress", "--suite", str(path), "--stage", "build", "--out", str(out)]) == 0, capsys.readouterr().out
    assert [args[0] for module, args in calls if module == "javmem"] == ["init", "intake", "write", "init", "intake", "write"]
    asked = [args for module, args in calls if module == "javmem.evaluation.regress.evidence"]
    assert len(asked) == 1 and asked[0][:2] == ("--dump", str(out / "retrieval-a" / regress.CANDIDATES_FILE))
    assert asked[0][asked[0].index("--questions") + 1] == str(tmp_path / "queries.json") and "--out" not in asked[0]
    assert not any(OUTSIDE in " ".join(args) for _, args in calls)
    manifest = json.loads((out / regress.BUILD_FILE).read_text(encoding="utf-8"))
    assert manifest["format"] == regress.BUILD_FORMAT and manifest["gold"] == ["a"] and manifest["retrieval"] == ["a"]
    assert manifest["graph"] == "off"
    said = capsys.readouterr().out
    assert "建好了" in said and "分数" not in said and "金标准 a：" not in said

    # 外面：拿建好的打分，不建账、不接图
    outside_files(tmp_path)
    calls.clear()
    result = tmp_path / "result.json"
    assert main(["regress", "--suite", str(path), "--stage", "score", "--from", str(out), "--work", str(tmp_path / "work"),
                 "--json", str(result)]) == 0
    assert [(module, args[0]) for module, args in calls] == [("javmem", "score"), ("javmem.evaluation.regress.evidence", "--score")]
    scored = [args for module, args in calls if module == "javmem.evaluation.regress.evidence"][0]
    assert scored[scored.index("--questions") + 1] == str(tmp_path / OUTSIDE / "全的题.json")
    assert scored[scored.index("--data") + 1] == str(out / "retrieval-a" / "data")
    found = json.loads(result.read_text(encoding="utf-8"))
    assert found["gold"]["a"]["scores"]["gold"] == {"items": 2} and found["retrieval"]["a"]["facts"] == 3
    assert found["retrieval"]["a"]["totals"] == MEASURE["totals"] and found["paid_rows"] == 0
    assert not (out / "gold-a" / "score").exists()  # 打分写在这一段自己的工作目录，建好的那一份不动


def test_build_refuses_queries_with_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    path = suite_here(tmp_path)
    (tmp_path / "queries.json").write_text(json.dumps({"questions": QUESTIONS[:1]}, ensure_ascii=False), encoding="utf-8")
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    assert main(["regress", "--suite", str(path), "--stage", "build", "--out", str(tmp_path / "o")]) == 2
    assert "sources" in capsys.readouterr().out and calls == []  # 一开头就拒，什么都没建


def _vector_cache(path: Path, *tables: str) -> Path:
    conn = sqlite3.connect(path)
    try:
        for table in tables:
            conn.execute(table)
        conn.commit()
    finally:
        conn.close()
    return path


def test_build_takes_only_a_keys_and_vectors_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    """J2.15 的 calls.db 原件还存着判分发出去的全文：build 那一段只收 vectors(key, vector) 一张表、两栏的。"""
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    vectors = "CREATE TABLE vectors (key TEXT PRIMARY KEY, vector BLOB)"
    _vector_cache(tmp_path / "full.db", vectors, "CREATE TABLE calls (key TEXT, request TEXT, reply TEXT)")
    _vector_cache(tmp_path / "wide.db", "CREATE TABLE vectors (key TEXT PRIMARY KEY, vector BLOB, text TEXT)")
    _vector_cache(tmp_path / "only.db", vectors)
    for name, code in (("full.db", 2), ("wide.db", 2), ("only.db", 0)):
        path = suite_here(tmp_path, SUITE.replace("    caller: someone", f"    query_vectors: {name}\n    caller: someone"))
        assert main(["regress", "--suite", str(path), "--stage", "build", "--out", str(tmp_path / f"o-{name}")]) == code
        said = capsys.readouterr().out
        assert ("不只有 vectors(key, vector)" in said) == (code == 2), said


@pytest.mark.parametrize(("extra", "says"), [
    (["--stage", "build"], "要写 --out"),
    (["--stage", "build", "--out", "o", "--exact"], "不写 --exact"),
    (["--stage", "build", "--out", "o", "--json", "j.json"], "不写 --json"),
    (["--stage", "build", "--out", "o", "--save-baseline", "--note", "x"], "不写 --save-baseline"),
    (["--stage", "build", "--out", "o", "--work", "w"], "不写 --work"),
    (["--stage", "score"], "要写 --from"),
    (["--stage", "score", "--from", "o", "--no-graph"], "--no-graph"),
    (["--stage", "score", "--from", "o", "--out", "p"], "不写 --out"),
    (["--out", "o"], "只给 --stage build"),
    (["--from", "o"], "只给 --stage score"),
])
def test_stage_flags_must_fit(tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str], says: str) -> None:
    path = suite_here(tmp_path)
    named = {"o": str(tmp_path / "o"), "p": str(tmp_path / "p"), "w": str(tmp_path / "w"), "j.json": str(tmp_path / "j.json")}
    assert main(["regress", "--suite", str(path), *(named.get(arg, arg) for arg in extra)]) == 2
    assert says in capsys.readouterr().out
    assert not any((tmp_path / name).exists() for name in ("o", "p", "w", "j.json"))


def test_score_wants_a_build_of_the_same_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    path = suite_here(tmp_path)
    outside_files(tmp_path)
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    built = tmp_path / "b"
    built.mkdir()
    assert main(["regress", "--suite", str(path), "--stage", "score", "--from", str(built)]) == 2
    assert regress.BUILD_FILE in capsys.readouterr().out
    (built / regress.BUILD_FILE).write_text(json.dumps({"format": regress.BUILD_FORMAT, "graph": "off", "gold": ["b"],
                                                        "retrieval": ["a"]}), encoding="utf-8")
    assert main(["regress", "--suite", str(path), "--stage", "score", "--from", str(built)]) == 2
    assert "对不上" in capsys.readouterr().out and calls == []


# ---------- 编的小套件两种都跑一遍（只在 ubuntu） ----------

MINI = Path(__file__).resolve().parent / "fixtures" / "regress-mini"


def _mini_suite(tmp_path: Path) -> Path:
    """编的小套件照抄一份到临时目录（路径都指回仓库里那份，基准也是那一份、只读），另写一份只有编号、问话的 queries。"""
    import yaml

    full = json.loads((MINI / "questions.json").read_text(encoding="utf-8"))
    queries = tmp_path / "queries.json"
    queries.write_text(json.dumps({"questions": asks(full["questions"])}, ensure_ascii=False), encoding="utf-8")
    data = yaml.safe_load((MINI / "suite.yaml").read_text(encoding="utf-8"))

    def here(text: str) -> str:
        return (MINI / text).as_posix()

    data["config"] = {key: here(value) if key.endswith("_FILE") else value for key, value in data["config"].items()}
    for line in [*data["gold"], *data["retrieval"]]:
        line["packets"] = [here(one) for one in line["packets"]]
        line["store"] = here(line["store"])
    for line in data["gold"]:
        line["score"] = {**line["score"], "gold": here(line["score"]["gold"])}
    for line in data["retrieval"]:
        line["questions"] = here(line["questions"])
        line["queries"] = queries.as_posix()
    data["baseline"] = here(data["baseline"])
    path = tmp_path / "suite.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _lines(said: str) -> list[str]:
    """拿来比的几行：金标准、调试题、记账那几行（用时、目录、做完了几秒的不比）。"""
    return [line for line in said.splitlines() if line.startswith(("金标准 ", "调试题 ", "记账：", "    降了", "    变了"))
            and "做完" not in line]


@pytest.mark.skipif(sys.platform == "win32", reason="GitHub 那一层只在 ubuntu 跑（D205 ①：Windows 那一路一分钟不加）")
def test_the_made_up_suite_gives_the_same_numbers_both_ways(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    suite = _mini_suite(tmp_path)
    assert load_suite(suite).baseline == MINI / "baseline.json"
    one, two = tmp_path / "one.json", tmp_path / "two.json"
    assert main(["regress", "--suite", str(suite), "--work", str(tmp_path / "w1"), "--exact", "--no-graph",
                 "--json", str(one)]) == 0
    whole = _lines(capsys.readouterr().out)
    assert main(["regress", "--suite", str(suite), "--stage", "build", "--out", str(tmp_path / "b"), "--no-graph"]) == 0
    capsys.readouterr()
    before = _files(tmp_path / "b")
    assert main(["regress", "--suite", str(suite), "--stage", "score", "--from", str(tmp_path / "b"),
                 "--work", str(tmp_path / "w2"), "--exact", "--json", str(two)]) == 0
    assert _lines(capsys.readouterr().out) == whole and whole
    assert json.loads(one.read_text(encoding="utf-8")) == json.loads(two.read_text(encoding="utf-8"))
    assert _files(tmp_path / "b") == before  # 建好的那一份一个字不改


# ---------- 审阅查出来的（11-21） ----------


def test_scoring_leaves_no_sqlite_sidecars_in_a_copied_build(asking: Path, tmp_path: Path) -> None:
    """审阅第 1 条：拷出来的建好的目录（不带 -shm、-wal）算分以后一个文件都不多。"""
    import shutil

    candidates = dumped()
    copy = tmp_path / "copy"
    shutil.copytree(asking / "data", copy, ignore=shutil.ignore_patterns("*-shm", "*-wal"))
    before = _files(copy)
    env = {key: value for key, value in __import__("os").environ.items()}
    env["JAVMEM_DATA_DIR"] = str(copy)
    evidence.score_candidates(QUESTIONS, candidates, env=env, log=quiet)
    assert _files(copy) == before


def test_one_pass_counts_repeated_ids_the_old_way(asking: Path) -> None:
    """审阅第 2 条：题号重了的题文件，一遍跑完照旧每道题自己查原文层、账本视图（不是都用后一道的）。"""
    first, second = QUESTIONS[1], QUESTIONS[2]
    twice = [first, {**second, "id": first["id"]}]
    alone = [evidence.measure([one], graph=False, log=quiet)["totals"] for one in (first, second)]
    together = evidence.measure(twice, graph=False, log=quiet)["totals"]
    for route in ("ledger", "raw"):
        for budget in ("5000", "1500"):
            assert together[route][budget] == alone[0][route][budget] + alone[1][route][budget]


def test_scoring_refuses_a_graph_route_that_the_build_did_not_have(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """审阅第 3 条：build 那一笔写着接了图，候选里却没有主图那一路（反过来也一样）：对不上，跑不了。"""
    path = suite_here(tmp_path)
    outside_files(tmp_path)
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    built = tmp_path / "b"
    for where in ("gold-a/data/ledger", "retrieval-a/data/ledger"):
        (built / where).mkdir(parents=True)
    (built / "retrieval-a" / regress.CANDIDATES_FILE).write_text(json.dumps(DUMP), encoding="utf-8")
    (built / "retrieval-a" / "write-summary.json").write_text(json.dumps({"facts": 3}), encoding="utf-8")
    (built / regress.BUILD_FILE).write_text(json.dumps({"format": regress.BUILD_FORMAT, "graph": "given", "gold": ["a"],
                                                        "retrieval": ["a"]}), encoding="utf-8")
    assert main(["regress", "--suite", str(path), "--stage", "score", "--from", str(built),
                 "--work", str(tmp_path / "w")]) == 2
    assert "主图那一路" in capsys.readouterr().out


def _raw_records(candidates: dict[str, object]) -> list[dict[str, str]]:
    return [record for question in candidates["questions"] for record in question["raw"]]  # type: ignore[union-attr]


@pytest.mark.parametrize("break_it", ["empty", "not_the_sentence", "too_many_raw", "too_many_ledger", "bool_vectors"])
def test_scoring_refuses_candidates_the_search_could_not_have_given(asking: Path, break_it: str) -> None:
    """审阅第 4 条：候选里的字是空的、原文句的字对不上账本里那一句、一路比检索的上限还多：不是检索查出来的样子。"""
    candidates = dumped()
    raw = _raw_records(candidates)
    assert raw
    if break_it == "empty":
        _first_fact(candidates)["text"] = ""
    elif break_it == "not_the_sentence":
        raw[0]["text"] = raw[0]["text"] + "（多出来的）"
    elif break_it == "too_many_raw":
        question = candidates["questions"][0]  # type: ignore[index]
        question["raw"] = [dict(raw[0]) for _ in range(evidence.RAW_LIMIT + 1)]
    elif break_it == "too_many_ledger":
        question = candidates["questions"][0]  # type: ignore[index]
        question["ledger"] = [dict(_first_fact(candidates)) for _ in range(evidence.MAX_PAGES * evidence.PAGE_LIMIT + 1)]
    else:
        candidates["graph_vectors"] = 0
    with pytest.raises(evidence.CandidatesError):
        evidence.score_candidates(QUESTIONS, candidates, log=quiet)


def test_build_refuses_vector_caches_with_leftovers_or_extras(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    """审阅第 5 条：原件拷一份、删表不整理（空页里还有删掉的字）、带视图的：都不收。"""
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    vectors = "CREATE TABLE vectors (key TEXT PRIMARY KEY, vector BLOB)"
    dropped = _vector_cache(tmp_path / "dropped.db", vectors, "CREATE TABLE calls (key TEXT, reply TEXT)")
    conn = sqlite3.connect(dropped)
    conn.executemany("INSERT INTO calls VALUES (?, ?)", [(str(n), "编的判分全文" * 50) for n in range(200)])
    conn.commit()
    conn.execute("DROP TABLE calls")
    conn.commit()
    conn.close()
    _vector_cache(tmp_path / "view.db", vectors, "CREATE VIEW notes AS SELECT '编的一段字' AS text")
    _vector_cache(tmp_path / "quoted.db", vectors, 'CREATE TABLE "a""b" (x TEXT)')
    for name, says in (("dropped.db", "空页"), ("view.db", "notes"), ("quoted.db", "不只有")):
        path = suite_here(tmp_path, SUITE.replace("    caller: someone", f"    query_vectors: {name}\n    caller: someone"))
        assert main(["regress", "--suite", str(path), "--stage", "build", "--out", str(tmp_path / f"o-{name}")]) == 2
        said = capsys.readouterr().out
        assert says in said and "打不开" not in said, said
    assert calls == []


def test_score_keeps_its_work_and_json_out_of_the_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                        capsys: pytest.CaptureFixture[str]) -> None:
    """审阅第 7 条：--work、--json 落在 --from 底下的不收（会写进建好的目录，记账也会数两遍）。"""
    path = suite_here(tmp_path)
    outside_files(tmp_path)
    monkeypatch.setattr(regress, "javmem", children([]))
    built = tmp_path / "b"
    built.mkdir()
    for extra in (["--work", str(built / "w")], ["--work", str(tmp_path / "w2"), "--json", str(built / "r.json")]):
        assert main(["regress", "--suite", str(path), "--stage", "score", "--from", str(built), *extra]) == 2
        assert "建好的目录底下" in capsys.readouterr().out
    assert sorted(built.iterdir()) == []


def test_queries_with_a_bom_and_a_missing_questions_file(asking: Path, tmp_path: Path) -> None:
    """小地方：PowerShell 存的带 BOM 的题照收；--score 的全的题不在，退出码 2。"""
    assert evidence.load_queries(b"\xef\xbb\xbf" + json.dumps({"questions": asks(QUESTIONS)}).encode("utf-8"))
    candidates = tmp_path / "c.json"
    candidates.write_text(json.dumps(dumped(), ensure_ascii=False), encoding="utf-8")
    assert evidence.main(["--score", str(candidates), "--questions", str(tmp_path / "没有.json"),
                          "--out", str(tmp_path / "m.json")]) == 2


# ---------- D243 修补：① 第二轮审阅没修的几处 ----------


def test_a_raw_text_must_be_a_cut_window_can_give() -> None:
    """原文句的字要和 window() 截出来的一模一样（第 1 处）：原句 160 字以内的要和原句一样；更长的要有一个起点对得上。"""
    long = "".join(f"编的第{n}段话，" for n in range(40))
    assert len(long) > evidence.RAW_MAX_CHARS
    for term in ("", "第3段", "第30段", "编的"):
        assert evidence.cut_by_window(long, evidence.window(long, term))
    for shown in ("…", long[0], long[5:20], "…" + long[5:20] + "…", long, "…" + long[1:], long[:200]):
        assert not evidence.cut_by_window(long, shown)
    dotted = "…" + long  # 原句自己用“…”打头：从头截的那一段照样认
    assert evidence.cut_by_window(dotted, evidence.window(dotted, "")) and evidence.cut_by_window(dotted, evidence.window(dotted, "第30段"))
    short = "编的一句短话。"
    assert evidence.cut_by_window(short, short) and evidence.window(short, "短话") == short
    for shown in ("…", short[0], short[1:], short + "…", "…" + short):
        assert not evidence.cut_by_window(short, shown)


@pytest.mark.parametrize("shrink", ["ellipsis", "one_char", "inner"])
def test_scoring_refuses_raw_text_shrunk_below_a_window(asking: Path, shrink: str) -> None:
    """缩成一个“…”、原句里的一个字、中间一段的（以前两头的“…”去掉以后是原句里的一段就收）都拒：fill 照字数算预算，
    字缩短了就能多塞进上下文，命中数就虚了。"""
    candidates = dumped()
    one = _raw_records(candidates)[0]
    one["text"] = {"ellipsis": "…", "one_char": one["text"][0], "inner": one["text"][1:-1]}[shrink]
    with pytest.raises(evidence.CandidatesError, match="window"):
        evidence.score_candidates(QUESTIONS, candidates, log=quiet)


def test_build_counts_hidden_columns_and_names_a_missing_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    """问话的向量缓存（第 2、5 处）：栏照 pragma_table_xinfo 数，生成栏也算多一栏；根本没有 vectors 这张表的照实说；
    有空页的报错不说能查出删掉的字（空页是 0 也不等于没有）。"""
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(regress, "javmem", children(calls))
    _vector_cache(tmp_path / "generated.db",
                  "CREATE TABLE vectors (key TEXT PRIMARY KEY, vector BLOB, note TEXT GENERATED ALWAYS AS ('编的一段') VIRTUAL)")
    _vector_cache(tmp_path / "empty.db")
    _vector_cache(tmp_path / "other.db", "CREATE TABLE notes (x TEXT)")
    dropped = _vector_cache(tmp_path / "dropped.db", "CREATE TABLE vectors (key TEXT PRIMARY KEY, vector BLOB)",
                            "CREATE TABLE calls (key TEXT, reply TEXT)")
    conn = sqlite3.connect(dropped)
    conn.executemany("INSERT INTO calls VALUES (?, ?)", [(str(n), "编的判分全文" * 50) for n in range(200)])
    conn.commit()
    conn.execute("DROP TABLE calls")
    conn.commit()
    conn.close()
    for name, says in (("generated.db", "不只有 vectors(key, vector)"), ("empty.db", "没有 vectors 这张表"),
                       ("other.db", "没有 vectors 这张表"), ("dropped.db", "查不全")):
        path = suite_here(tmp_path, SUITE.replace("    caller: someone", f"    query_vectors: {name}\n    caller: someone"))
        assert main(["regress", "--suite", str(path), "--stage", "build", "--out", str(tmp_path / f"o-{name}")]) == 2
        said = capsys.readouterr().out
        assert says in said and "vectors 有 0 栏" not in said and "删过行" not in said, said
    assert calls == []


def test_full_questions_with_a_bom_are_taken(asking: Path, tmp_path: Path) -> None:
    """全的题文件带 BOM 的也收（第 4 处；只有问话的题早就收了）。指纹照去掉 BOM 算：只多了 BOM 不算题变了。"""
    data = json.dumps({"format": "javmem-regress-questions/1", "questions": QUESTIONS}, ensure_ascii=False).encode("utf-8")
    plain, bom = tmp_path / "plain.json", tmp_path / "bom.json"
    plain.write_bytes(data)
    bom.write_bytes(b"\xef\xbb\xbf" + data)
    only = tmp_path / "queries.json"
    only.write_text(json.dumps({"questions": asks(QUESTIONS)}, ensure_ascii=False), encoding="utf-8")
    asked = ["--embedding-model", "fake-embedding", "--fake-embeddings"]
    candidates = tmp_path / "c.json"
    assert evidence.main(["--dump", str(candidates), "--questions", str(only), *asked]) == 0
    found: dict[str, list[dict[str, object]]] = {}
    for name, path in (("plain", plain), ("bom", bom)):
        scored, whole = tmp_path / f"{name}-scored.json", tmp_path / f"{name}-whole.json"
        assert evidence.main(["--score", str(candidates), "--questions", str(path), "--out", str(scored),
                              "--data", str(asking / "data")]) == 0
        assert evidence.main(["--questions", str(path), "--out", str(whole), *asked]) == 0
        found[name] = [json.loads(one.read_text(encoding="utf-8")) for one in (scored, whole)]
    for a, b in zip(found["plain"], found["bom"]):
        assert but_seconds(a) == but_seconds(b)
    assert found["bom"][0]["questions_sha256"] == hashlib.sha256(data).hexdigest()
