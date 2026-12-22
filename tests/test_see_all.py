"""看全部的身份：常驻查询程序、巡检、老路三处用同一个判断（javmem.domain.governance.access：see_all_names、sees_everything、see_all_allowed；
提速第二回专审第 7 条）。身份、句子都是编的。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from query_world import build_world

from javmem.application.operations import patrol
from javmem.application.query import tools
from javmem.domain.governance import access


@pytest.fixture(scope="module")
def qworld(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_world(tmp_path_factory.mktemp("see-all"))


def test_the_names_and_a_star_in_either_field_count_and_every_place_agrees(qworld: World, tmp_path: Path) -> None:
    """cc、supervisor 这两个名字，加身份配置里 partitions 或 sensitive 写 "*" 的（原来巡检只认 partitions，老路只认名字）。"""
    config = tmp_path / "access.yaml"
    config.write_text("identities:\n"
                      "  desk-bot: {env: prod, partitions: [business], sensitive: []}\n"
                      "  all-parts: {env: prod, partitions: '*', sensitive: []}\n"
                      "  all-tags: {env: prod, partitions: [life], sensitive: '*'}\n"
                      "  cc: {env: prod, partitions: [life], sensitive: []}\n", encoding="utf-8")
    settings = replace(qworld.settings, access_file=config)
    names = access.see_all_names(settings)
    assert names == {"cc", "supervisor", "all-parts", "all-tags"}
    assert patrol._see_all_names(settings) == names  # 巡检
    for name in ("desk-bot", "all-parts", "all-tags", "cc"):
        assert access.sees_everything(access.load_identity(replace(settings, caller=name))) is (name in names)  # 查询那一层
    assert access.see_all_names(replace(settings, access_file=None)) == access.SEE_ALL_NAMES
    config.write_text("identities: [", encoding="utf-8")
    assert access.see_all_names(settings) is None and patrol._see_all_names(settings) is None


def test_whether_this_process_may_use_one_depends_on_the_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """never（ask.py、javmem-serve.py 起的老路，常驻程序）一律不给，提了权也不给；admin（正式库的启动脚本）只给提了权的；
    设了别的值（写错的）当 never（第三回专审第 8 条）；没设的照旧。"""
    everything = access.Identity("all-parts", "prod", None, frozenset())
    normal = access.Identity("desk-bot", "prod", frozenset({"business"}), frozenset())
    for elevated in (False, True):
        monkeypatch.setattr(access, "_elevated", lambda elevated=elevated: elevated)
        assert access.see_all_allowed(everything, {}) and access.see_all_allowed(normal, {"JAVMEM_SEE_ALL": "never"})
        for value in ("never", "NEVER", "nevr", "", "off"):
            assert not access.see_all_allowed(everything, {"JAVMEM_SEE_ALL": value}), value
        assert access.see_all_allowed(everything, {"JAVMEM_SEE_ALL": " Admin "}) is elevated
        assert access.see_all_allowed(normal, {"JAVMEM_SEE_ALL": "admin"})


ASKS = [("memory_search", {"query": "报价单"}), ("entity_card", {"entity": "小李"}),
        ("timeline", {"entity": "李明", "time_from": "2026-09-01", "time_to": "2026-12-01"}),
        ("relation_at", {"entity": "周建华", "relation": "负责", "at": "2026-11-10"}), ("raw_search", {"query": "工资单"})]


@pytest.mark.parametrize(("tool", "arguments"), ASKS)
@pytest.mark.parametrize(("mode", "elevated", "refused"), [("never", False, True), ("never", True, True), ("admin", False, True),
                                                           ("admin", True, False), (None, False, False)])
def test_every_tool_refuses_one_on_the_paths_that_must_not_use_it(qworld: World, monkeypatch: pytest.MonkeyPatch, tool: str,
                                                                   arguments: dict, mode: str | None, elevated: bool,
                                                                   refused: bool) -> None:
    """五个工具都过这一道（第三回专审第 1 条：原来只在 run_tool 里，raw_search 照样答出原文）。owner-console（身份配置里看全部区，
    不叫 cc、supervisor）：never 一律拒、admin 只给提了权的、没设的照旧；拒了的记进被拒的那一本。不是看全部的身份照答。"""
    monkeypatch.setattr(access, "_elevated", lambda: elevated)
    if mode is None:
        monkeypatch.delenv("JAVMEM_SEE_ALL", raising=False)
    else:
        monkeypatch.setenv("JAVMEM_SEE_ALL", mode)
    answer = tools.call_tool(tool, arguments, settings=qworld.as_caller("owner-console").settings)
    assert (answer.get("error", {}).get("message") == tools.SEE_ALL_REFUSED) is refused, answer
    if refused:
        assert answer["ok"] is False and answer["error"]["code"] == "forbidden"
    normal = tools.call_tool(tool, arguments, settings=qworld.as_caller("desk-bot").settings)
    assert normal.get("error", {}).get("message") != tools.SEE_ALL_REFUSED


def test_a_refusal_is_written_to_the_denied_log(qworld: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVMEM_SEE_ALL", "never")
    log = qworld.data / "logs" / "query-denied.log"
    before = log.read_text(encoding="utf-8").count("\n") if log.exists() else 0
    tools.call_tool("raw_search", {"query": "工资单"}, settings=qworld.as_caller("owner-console").settings)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == before + 1 and "owner-console" in lines[-1] and "raw_search" in lines[-1]


def test_calling_a_tool_directly_is_refused_too_and_the_two_reads_leave_no_gap(qworld: World,
                                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """第四回专审第 3 条：那一道挪到 TOOLS 以后，直接调工具函数、run_tool 的不过它了；它自己读一回身份配置，读不了就放过去，工具紧接着
    再读成了一个看全部的身份，中间有空子。现在 run_tool、raw_search 拿各自读好的身份再核一回。包的那一层留着原工具的名字、说明。"""
    from javmem.application.query.raw_search import raw_search

    monkeypatch.setenv("JAVMEM_SEE_ALL", "never")
    settings = qworld.as_caller("owner-console").settings
    for answer in (tools.memory_search({"query": "报价单"}, settings=settings), raw_search({"query": "工资单"}, settings=settings)):
        assert answer["error"]["message"] == access.SEE_ALL_REFUSED
    real, calls = tools.load_identity, {"n": 0}

    def flaky(found):  # noqa: ANN001, ANN202 - 那一道读的那一回读不了，工具那一回读成了
        calls["n"] += 1
        if calls["n"] == 1:
            raise access.UnknownIdentity
        return real(found)

    monkeypatch.setattr(tools, "load_identity", flaky)
    for tool, arguments in (("memory_search", {"query": "报价单"}), ("raw_search", {"query": "工资单"})):
        calls["n"] = 0
        assert tools.call_tool(tool, arguments, settings=settings)["error"]["message"] == access.SEE_ALL_REFUSED, tool
    assert [one.__name__ for one in tools.TOOLS.values()] == list(tools.TOOLS)
    assert all(one.__doc__ for one in tools.TOOLS.values())
