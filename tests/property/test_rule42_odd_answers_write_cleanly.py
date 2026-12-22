"""规42（属性测试）：模型回什么样（字段缺的、写法怪的、证据编号对不上的），写账都不崩；写进账本的每一列都在表允许的值里。

假模型照话里写的抽，再随机把每一条改怪：状态写成“生效”“已结束”“暂停”以外的、空的；日子写成不存在的（2031-13-40、明天）；精度、确定
程度写成表里没有的；证据编号指到窗口外面（T99）；引的话和原文对不上；实体的类型写成没有的。抽、写账：退出码只能是 0 或 1（有要看的），
不能崩；账本里关系的状态只有 active、paused、ended，确定程度只有 verified、inferred、pending，精度在 minute、day、month、quarter、
year、unknown 里，日子要么空、要么是真有的那一天（精度是月、年的存成那个月、那一年）；怪的那几条要么照规矩认成能认的样子，要么进隔离表。

钉的老毛病：体检 bug 清单规42 那 3 条（模型给的关系、实体丢了，开关怎么配都写得进这一类）、`d81c1cb`（怪样子的回复让整批崩）。
管的代码：pipeline/extract.py 的 map_output、L4 核对、pipeline/write.py。
"""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import pytest
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import desk, extract, talk, tier

import javmem.infrastructure.models.llm

ODD = {
    "state": ["生效", "已结束", "暂停", "未知", "", "ended", "结束了吧"],
    "valid_from": [None, "2031-03-09", "2031-13-40", "明天", "2031-02-30", "", "2031-03"],
    "valid_to": [None, "2031-03-05", "2031-00-10", "下周", "9999-99-99"],
    "time_precision": ["day", "month", "unknown", "weird", "", "year"],
    "certainty": ["stated", "vague", "inferred", "maybe", ""],
    "ref": [None, "T99", "T0", "C1"],
    "quote": [None, "原文里没有这句话", ""],
    "type": [None, "人", "公司或机构", "外星人", ""],
}


def wild(seed: int):  # noqa: ANN201
    """照话里写的抽，再按 seed 把每一条随机改怪（同一回问话回回一样）。"""

    def answer(user: str) -> dict[str, object]:
        found = extract(user)
        pick = random.Random(f"{seed}:{user}")
        for item in [*found["facts"], *found["relations"]]:  # type: ignore[misc]
            for name in ("state", "valid_from", "valid_to", "time_precision", "certainty"):
                if name in item and pick.random() < 0.4:
                    item[name] = pick.choice(ODD[name])
            if item.get("evidence") and pick.random() < 0.3:
                evidence = item["evidence"][0]
                ref, quote = pick.choice(ODD["ref"]), pick.choice(ODD["quote"])
                if ref is not None:
                    evidence["ref"] = ref
                if quote is not None:
                    evidence["quote"] = quote
        for entity in found["entities"]:  # type: ignore[union-attr]
            if pick.random() < 0.2 and pick.choice(ODD["type"]) is not None:
                entity["type"] = pick.choice(ODD["type"])
        return found

    return answer


def real_day(text: str | None) -> bool:
    """空的，或者真有的那一天（2031-03-09）、那个月（2031-03，精度是 month 时这么存）、那一年。"""
    if text is None:
        return True
    try:
        if len(text) == 4:
            return 1 <= int(text) <= 9999
        if len(text) == 7:
            date.fromisoformat(f"{text}-01")
            return True
        date.fromisoformat(text[:10])
        return len(text) == 10
    except ValueError:
        return False


@tier(ci=12)
@given(chosen=talk(), seed=st.integers(0, 10**6))
def test_odd_answers_never_crash_the_write_and_every_column_stays_legal(template: Path, chosen: list, seed: int) -> None:
    with desk(template) as here:
        here.deliver(chosen)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(javmem.infrastructure.models.llm, "fake_extract", wild(seed))
            extracted = here.run("extract", "--library", "prod", "--fake")
        written = here.run("write", "--library", "prod", "--fake", "--fake-embeddings")
        assert extracted in (0, 1) and written in (0, 1), f"怪的回复让抽取、写账崩了（{extracted}、{written}）\n{here.transcript()}"
        for row in here.rows("SELECT * FROM relations"):
            assert row["state"] in ("active", "paused", "ended") and row["status"] in ("verified", "inferred", "pending"), dict(row)
            assert row["valid_from_precision"] in ("minute", "day", "month", "quarter", "year", "unknown"), dict(row)
            assert real_day(row["valid_from"]) and real_day(row["valid_to"]), f"关系的日子不是真有的一天：{dict(row)}"
        for row in here.rows("SELECT * FROM facts"):
            assert row["status"] in ("verified", "inferred", "pending"), dict(row)
            assert row["time_precision"] in ("minute", "day", "month", "quarter", "year", "unknown"), dict(row)
        held = len(here.rows("SELECT 1 FROM quarantine"))
        event(f"隔离了 {min(held, 3)}{'+' if held > 3 else ''} 条")
