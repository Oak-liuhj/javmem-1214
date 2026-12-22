"""隐式不变量（第六节随机那张归这边的）：判断只会让通过的更少。

规矩（recheck.py、reljudge.py、precheck.py 那几处的说明）：模型复核、判断 C、进图前检查这几道“判断”，只会把本来能写进账的
挡下来（进隔离、转人工、等着定），不会让本来写不进的写进去，也不会把别的东西变出来。体检时“读代码没看到”破的，没随机试过。

怎么证（随机判定，跑真代码）：几包话收好，一份不判（extract --fake、write --fake），一份开模型复核（extract --fake --recheck、
write --fake --recheck），复核的判定换成照种子随机给的（支持、部分支持、不支持；假模型 fake_recheck 那一层换掉，不碰 javmem
别的函数）。核：判过的那份账里的事实，都在不判的那份里（只更紧）；判了部分支持、不支持的，账上确实少了（判断起了作用）。
平时 3 个种子，深的那一档 30 个。判断 C、进图前检查要关系、要本机模型，这里没走到。
"""

from __future__ import annotations

import random
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from inv_scope import pick
from test_write import day_packet, deliver

from javmem.application.extraction.recheck import PARTIAL, SUPPORTED, UNSUPPORTED
from javmem.infrastructure.models import llm
from javmem.interfaces.commands.cli import main

LINES = [f"我：第 {n} 批货 {n + 3} 号发出。" for n in range(1, 7)]


def facts(world: World) -> set[str]:
    return {row["content"] for row in world.rows("SELECT content FROM facts WHERE withdrawn_at IS NULL")}


def copy(world: World, root: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> World:
    target = root / name
    shutil.copytree(world.data, target)
    monkeypatch.setenv("JAVMEM_DATA_DIR", str(target))
    return World(target, replace(world.settings, data_dir=target))


def test_rechecking_only_ever_holds_facts_back(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deliver(world, day_packet("2031-03-07", *LINES[:3]), day_packet("2031-03-08", *LINES[3:]))
    plain = copy(world, tmp_path, "plain", monkeypatch)
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    assert main(["write", "--library", "prod", "--fake", "--fake-embeddings"]) == 0
    everything = facts(plain)
    assert len(everything) >= len(LINES), "没抽出几条事实，什么都没证"
    problems = []
    for seed in range(pick(3, 30)):  # type: ignore[arg-type]
        judged = copy(world, tmp_path, f"seed{seed}", monkeypatch)
        rng = random.Random(seed)
        verdict_of: dict[str, str] = {}

        def fake_recheck(user: str, rng: random.Random = rng, verdict_of: dict[str, str] = verdict_of) -> dict[str, object]:
            found = REAL_RECHECK(user)
            for item in found["verdicts"]:  # type: ignore[union-attr]
                key = f"{len(verdict_of)}:{item['id']}"
                item["verdict"] = verdict_of.setdefault(key, rng.choice((SUPPORTED, PARTIAL, UNSUPPORTED)))
            return found

        monkeypatch.setattr(llm, "fake_recheck", fake_recheck)
        assert main(["extract", "--library", "prod", "--fake", "--recheck"]) == 0
        main(["write", "--library", "prod", "--fake", "--fake-embeddings", "--recheck"])
        monkeypatch.setattr(llm, "fake_recheck", REAL_RECHECK)
        kept = facts(judged)
        if not kept <= everything:
            problems.append(f"种子 {seed}：判过以后多出了 {sorted(kept - everything)[:2]}")
        held = {verdict for verdict in verdict_of.values() if verdict != SUPPORTED}
        if held and kept == everything:
            problems.append(f"种子 {seed}：判了不支持，账上一条都没少")
        shutil.rmtree(judged.data, ignore_errors=True)
    assert not problems, problems


REAL_RECHECK = llm.fake_recheck
