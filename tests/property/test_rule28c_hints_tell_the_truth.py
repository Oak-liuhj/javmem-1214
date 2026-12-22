"""规28c（属性测试）：巡检、写账说给人听的和真的对得上：说是哪种原因、几段；照提示做就修得好，不照做（没加 --retry-failed）修不好；
写账说这一回标成 failed 几个，账上就新标了几个；按规矩不发的（private）不说成出错。

随机一到四包话（主人说的到港日子），每包随机一种下场：照常；整包 private；假模型回回出同一种毛病（拒答、太长、内容被挡、截断、
不是 JSON、格式不对：假模型认的那几种毛病，问话里有这一包的记号就这样回）。抽、写账，再巡检（--json）。对照：

- 写账 --summary 说这一回标成 failed 几个（this_run.packets_failed），账上标着 failed 的就是几个，就是出毛病的那几包（还挡着的每回写账
  都再标一遍，照样算；一轮里“新失败”只算前后的差，是一轮的事，见规29）；
- 巡检报的 extraction_failed 正好是出毛病的那几包，每包说的照它出的毛病（“拒答 1 段”……），叫人跑 --retry-failed；
  private 的包不说“抽取失败”，不叫人 --retry-failed（报了的要说“不是出错”）；
- 模型好了以后照常抽、写账：出毛病的那几包还是 failed（提示说要加 --retry-failed，不加就是修不好）；
  照提示加上 --retry-failed 抽、写账：都写好了，巡检不再报。

钉的老毛病：`7c8ae0a`（extraction_failed 不说是哪几种，按规矩不发的也当出错）、`b7e55f8`（叫人加 --retry-failed 却没用；写账打印的
failed 数不是真标的）。管的代码：patrol.py 说失败的那一段、
cli.py 写账的汇总、pipeline/write.py 标 failed。
"""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import event, example, given
from hypothesis import strategies as st
from props_world import ARRIVALS, OWNER, Desk, Line, Packet, arrival, desk, model_fails, tier

# 假模型的毛病 → 巡检说的那几个字
TROUBLES = {"refusal": "拒答", "too_long": "太长（超过模型能收的）", "content_rejected": "内容被挡", "length": "截断", "bad_json": "格式错",
            "bad_schema": "格式错"}
FATES = ("照常", "private", *TROUBLES)
MARKS = ("记号甲", "记号乙", "记号丙", "记号丁")


def packets_of(fates: list[str]) -> list[Packet]:
    return [Packet(2 + number, (Line(45, OWNER, f"{MARKS[number]} {arrival(ARRIVALS[number % len(ARRIVALS)])}"),),
                   privacy="private" if fate == "private" else "normal") for number, fate in enumerate(fates)]


def failed(here: Desk) -> set[str]:
    return {row[0] for row in here.rows("SELECT packet_id FROM packets WHERE extraction = 'failed'")}


def reported(found: object) -> list[dict]:
    """巡检 --json 打出来的每一条（带 kind、message 的）。"""
    if isinstance(found, dict):
        return ([found] if "kind" in found and "message" in found else []) + [one for value in found.values() for one in reported(value)]
    if isinstance(found, list):
        return [one for value in found for one in reported(value)]
    return []


def patrol(here: Desk) -> list[dict]:
    code = here.run("patrol", "--json")
    assert code in (0, 1), here.outputs[-1]
    return reported(json.loads(here.outputs[-1].split("\n", 1)[1]))


def extract_and_write(here: Desk, *flags: str) -> int:
    """抽、写账（假模型、假向量），回写账这一回说标成 failed 几个。"""
    assert here.run("extract", "--library", "prod", "--fake", *flags) in (0, 1), here.outputs[-1]
    summary = here.root / "write-summary.json"
    assert here.run("write", "--library", "prod", "--fake", "--fake-embeddings", "--summary", str(summary)) in (0, 1), here.outputs[-1]
    return int(json.loads(summary.read_text(encoding="utf-8"))["this_run"]["packets_failed"])


@tier(ci=10)
@given(fates=st.lists(st.sampled_from(FATES), min_size=1, max_size=4))
@example(fates=["private", "bad_json", "refusal"])  # 7c8ae0a、b7e55f8
def test_what_patrol_and_write_say_matches_what_happened(template: Path, fates: list[str]) -> None:
    chosen = packets_of(fates)
    troubled = {packet.packet_id: fate for packet, fate in zip(chosen, fates, strict=True) if fate in TROUBLES}
    private = {packet.packet_id for packet, fate in zip(chosen, fates, strict=True) if fate == "private"}
    with desk(template) as here:
        here.deliver(chosen)
        with model_fails({MARKS[number]: fate for number, fate in enumerate(fates) if fate in TROUBLES}):
            said_failed = extract_and_write(here)
        assert failed(here) == set(troubled), f"该标 failed 的是 {sorted(troubled)}，账上是 {sorted(failed(here))}\n{here.transcript()}"
        assert said_failed == len(troubled), f"写账说这一回标成 failed {said_failed} 个，真标了 {len(troubled)} 个\n{here.transcript()}"

        items = patrol(here)
        told = {item["packet_id"]: item["message"] for item in items if item["kind"] == "extraction_failed"}
        assert set(told) == set(troubled), f"巡检报抽取失败的是 {sorted(told)}，出毛病的是 {sorted(troubled)}"
        for packet_id, fate in troubled.items():
            assert f"{TROUBLES[fate]} 1 段" in told[packet_id] and "javmem extract --retry-failed" in told[packet_id], told[packet_id]
        for item in items:
            if item.get("packet_id") in private:
                assert "抽取失败" not in item["message"] and "--retry-failed" not in item["message"], item
                assert "不是出错" in item["message"], item

        # 模型好了。不照提示（没加 --retry-failed）：修不好
        said_failed = extract_and_write(here)
        assert failed(here) == set(troubled), f"没加 --retry-failed 就修好了，那提示是多余的：{sorted(failed(here))}"
        assert said_failed == len(troubled), f"写账说标成 failed {said_failed} 个，账上标着 {len(troubled)} 个\n{here.transcript()}"
        # 照提示做：修好了
        assert extract_and_write(here, "--retry-failed") == 0, here.transcript()
        assert not failed(here), f"照提示加了 --retry-failed，还有 failed 的：{sorted(failed(here))}\n{here.transcript()}"
        assert not [item for item in patrol(here) if item["kind"] == "extraction_failed"], "都修好了，巡检还在报抽取失败"
        event(f"出毛病 {len(troubled)} 包，private {len(private)} 包")
