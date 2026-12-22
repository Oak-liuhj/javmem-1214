"""规37（属性测试）：打分的尺子：同样的输入分数一字不差；换先后不变；加一条错的不会变高；分开打和一起打对得上。

金标准和“一边”的抽取结果用 tests/scoring_world.py 里编的那一套（三个单元、实体表、一边的事实和关系），走命令行 javmem score，
读它写的 scores.json（这一边那一段；打分的时刻、这一边从哪个文件读的不算）。

- a：同样的输入打两遍，一字不差；
- b：这一边的实体、事实、关系，金标准每个单元的条目，随机打乱先后，这一边的编号随机换个写法：分数一样；
- c：这一边随机多几条错的关系（金标准里没有的关系种类：负责、任职于、客户是、隶属于，两头随便挑）：关系的准确率、覆盖率都不会变高，
  算对的条数不变，事实、变化、别名的分数一点不动；
- d：一个单元一个单元分开打（--units），事实、变化、别名的条数加起来和一起打的一样（关系跨单元合成一条，不按单元加）。

钉的老毛病：体检 bug 清单规37 那 11 条（430 题号重复两段与一遍一致、431/434 候选核得太松不算虚高命中……）。管的代码：scoring/。
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import random
import tempfile
from pathlib import Path

from hypothesis import event, given
from hypothesis import strategies as st
from props_world import tier
from scoring_world import ENTITY_TABLE, gold_units, side_dict

from javmem.interfaces.commands.cli import main

WRONG_KINDS = ("负责", "任职于", "客户是", "隶属于")  # 编的金标准里只有持有、亲属
SIDE = "编的"


def score(gold: list[dict], side: dict, *extra: str) -> dict:
    """照命令行打一遍分，回这一边那一段（打分的时刻、从哪个文件读的去掉）。"""
    root = Path(tempfile.mkdtemp(prefix="sc"))
    folder = root / "gold"
    folder.mkdir()
    for data in gold:
        (folder / f"{data['unit']}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (folder / "实体表.json").write_text(json.dumps(ENTITY_TABLE, ensure_ascii=False), encoding="utf-8")
    (root / "side.json").write_text(json.dumps(side, ensure_ascii=False), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        code = main(["score", "--gold", str(folder), "--side", f"{SIDE}={root / 'side.json'}", "--out", str(root / "out"), *extra])
    assert code == 0, f"打分退出码 {code}"
    found = json.loads((root / "out" / "scores.json").read_text(encoding="utf-8"))["sides"][SIDE]
    found.pop("described", None)
    return found


def shuffled(seed: int, gold: list[dict], side: dict) -> tuple[list[dict], dict]:
    """打乱先后、换编号的写法（照 seed，回回一样）。"""
    order = random.Random(seed)
    gold = copy.deepcopy(gold)
    for data in gold:
        order.shuffle(data["items"])
    side = copy.deepcopy(side)
    renamed = {one["id"]: f"x{order.randrange(10**6)}-{one['id']}" for key in ("entities", "facts", "relations") for one in side[key]}

    def swap(value: object) -> object:
        if isinstance(value, str):
            return renamed.get(value, value)
        if isinstance(value, list):
            return [swap(one) for one in value]
        if isinstance(value, dict):
            return {name: (swap(inner) if name in ("id", "subject", "object", "superseded_by") else inner) for name, inner in value.items()}
        return value

    for key in ("entities", "facts", "relations"):
        side[key] = [swap(one) for one in side[key]]
        order.shuffle(side[key])
    return gold, side


@tier(ci=8)
@given(seed=st.integers(0, 10**6))
def test_a_b_same_input_same_score_whatever_the_order(seed: int) -> None:
    gold, side = gold_units(), side_dict(SIDE)
    first = score(gold, side)
    assert score(gold, side) == first, "同样的输入打两遍，分数不一样"
    assert score(*shuffled(seed, gold, side)) == first, f"换了先后、换了编号的写法（seed {seed}），分数变了"


@st.composite
def wrong_relations(draw: st.DrawFn) -> list[dict]:
    entities = [one["id"] for one in side_dict(SIDE)["entities"]]
    found = []
    for number in range(draw(st.integers(1, 4))):
        subject, other = draw(st.sampled_from(entities)), draw(st.sampled_from(entities))
        found.append({"id": f"w{number}", "subject": subject, "relation": draw(st.sampled_from(WRONG_KINDS)), "object": other,
                      "evidence": [f"2026-11-01_2330_desk-bot#1.{draw(st.integers(1, 9))}.1"]})
    return found


RATES = ("precision", "precision_strict", "precision_loose", "recall", "recall_strict", "recall_loose")


@tier(ci=8)
@given(extra=wrong_relations())
def test_c_a_wrong_relation_never_raises_a_score(extra: list[dict]) -> None:
    gold, side = gold_units(), side_dict(SIDE)
    before = score(gold, side)
    more = copy.deepcopy(side)
    more["relations"] += extra
    after = score(gold, more)
    event(f"多 {len(extra)} 条错的")
    for name in RATES:
        old, new = before["relations"][name], after["relations"][name]
        assert new is None or old is None or new <= old, f"多了错的关系 {extra}，{name} 从 {old} 变成 {new}"
    assert after["relations"]["verdicts"].get("对", 0) == before["relations"]["verdicts"].get("对", 0), "多了错的关系，算对的条数变了"
    for part in ("facts", "changes", "aliases"):
        assert after[part] == before[part], f"多了错的关系，{part} 的分数动了"


COUNTED = {"facts": ("gold", "complete", "subject_off", "partial", "missed"), "changes": ("gold", "right"), "aliases": ("gold", "right")}


@tier(ci=2)
@given(seed=st.integers(0, 10**6))
def test_d_units_scored_apart_add_up_to_scored_together(seed: int) -> None:
    gold, side = shuffled(seed, gold_units(), side_dict(SIDE))
    together = score(gold, side)
    apart = [score(gold, side, "--units", unit) for unit in together["units_scored"]]
    for part, names in COUNTED.items():
        for name in names:
            assert sum(one[part][name] for one in apart) == together[part][name], (
                f"{part} 的 {name}：分开打加起来 {[one[part][name] for one in apart]}，一起打 {together[part][name]}")
