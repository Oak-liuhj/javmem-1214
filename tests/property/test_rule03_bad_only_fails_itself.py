"""规3（属性测试）：坏字符、坏文件、坏回复只让那一个失败、说清楚，不崩、不停整批、不卡后面的。

随机几包正常的话，再掺一个坏包（随机一种：正文里有不是 UTF-8 的字节、包头的 YAML 没闭合、少了必填的字段、包头里转义写出的孤立代理
字符、空文件），一起收件、抽、写账。对照：坏包进 failed/、旁边有一份说明；好的那几包收、抽、写出来的账，和根本没有坏包时一样。
另一条：模型对某一个窗口回回都回格式不对的，只有这个窗口抽不成，别的包照样写完。

钉的老毛病：`c3fe797`（孤立代理字符让包号卡死）、`df530e2`（一封怪信让整批停下）、`d81c1cb`（怪样子的回复让抽取崩）、A6（一个窗口
写账出错，整个写账停下）。管的代码：intake.py、packet.py、pipeline/extract.py。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import build_packet
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import OWNER, Line, Packet, desk, talk, tier

import javmem.infrastructure.models.llm

BAD_DAY = "2031-03-09"


def bad_packet(kind: str) -> bytes:
    good = build_packet(stamp=f"{BAD_DAY}_2330", body="## 原话 · 09:45\n- [09:45] 我：坏包里的一句话。\n",
                        created_at=f"{BAD_DAY}T23:30:00+08:00", covers_from=f"{BAD_DAY}T00:00:00+08:00", covers_to=f"{BAD_DAY}T23:30:00+08:00")
    if kind == "不是 UTF-8":
        return good.encode("utf-8").replace("坏包".encode("utf-8"), b"\xff\xfe\xfd")
    if kind == "YAML 没闭合":
        return good.replace("domain: [business]", "domain: [business").encode("utf-8")
    if kind == "少了字段":
        return "\n".join(line for line in good.split("\n") if not line.startswith("covers_to:")).encode("utf-8")
    if kind == "孤立代理":
        return good.replace("framework: demo-chat", 'framework: "demo\\udc80chat"').encode("utf-8")
    return b""


@tier(ci=15)
@given(chosen=talk(), kind=st.sampled_from(("不是 UTF-8", "YAML 没闭合", "少了字段", "孤立代理", "空文件")))
def test_a_bad_packet_fails_alone(template: Path, chosen: list[Packet], kind: str) -> None:
    with desk(template) as clean:
        clean.deliver(chosen)
        clean.write()
        expected = clean.content(skip=("review_queue.quotes",))
    with desk(template) as here:
        here.drop_bytes("desk-bot", f"{BAD_DAY}_2330_desk-bot.md", bad_packet(kind))
        here.drop(chosen)
        code = here.run("intake")
        event(f"{kind}：收件退出码 {code}")
        failed = sorted(path.name for path in (here.data / "failed").rglob("*") if path.is_file()) if (here.data / "failed").exists() else []
        assert any(name.startswith(f"{BAD_DAY}_2330_desk-bot") and not name.endswith(".error.txt") for name in failed), \
            f"坏包（{kind}）没进 failed/：{failed}\n{here.transcript()}"
        assert any(name.endswith(".error.txt") for name in failed), f"坏包（{kind}）旁边没有说明：{failed}"
        here.write()
        assert here.content(skip=("review_queue.quotes",)) == expected, f"掺了一个坏包（{kind}），好的那几包写出来的账不一样\n{here.transcript()}"


@tier(ci=10)
@given(chosen=talk())
def test_a_window_the_model_always_answers_badly_fails_alone(template: Path, chosen: list[Packet]) -> None:
    poisoned = Packet(9, (Line(45, OWNER, "这一包模型回回都回坏的。"),), stamp="2330")

    def answer(user: str) -> dict[str, object]:
        if "回回都回坏的" in user:
            return {"entities": [], "facts": [{"text": 1}]}
        from props_world import extract

        return extract(user)

    with desk(template) as clean:
        clean.deliver(chosen)
        clean.write()
        expected = clean.content(tables=["facts", "relations", "entities", "fact_claims", "relation_claims"])
    with desk(template) as here:
        here.deliver([*chosen, poisoned])
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(javmem.infrastructure.models.llm, "fake_extract", answer)
            here.run("extract", "--library", "prod", "--fake")
            here.run("extract", "--library", "prod", "--fake")
        here.run("write", "--library", "prod", "--fake", "--fake-embeddings")
        states = {row[0]: row[1] for row in here.rows("SELECT packet_id, extraction FROM packets")}
        assert states.pop(poisoned.packet_id) != "done", f"回回坏的那一包倒成了写完：{states}"
        assert set(states.values()) == {"done"}, f"一个窗口抽不成，别的包没写完：{states}\n{here.transcript()}"
        assert here.content(tables=["facts", "relations", "entities", "fact_claims", "relation_claims"]) == expected
