"""软变化判定正式库也用的那一半（javmem.application.extraction.soft.verdicts，D314 ③）：提示词的版本和指纹、发出去的写法、键、认日子、soft.db 只给一个人用。
从 tests/extra/test_soft_judge.py 原样挪回主包这边（减肥块 3）；编的题 pause_case 那边也借。样例都是编的。"""

from __future__ import annotations

from pathlib import Path

import pytest

from javmem.application.extraction.soft.verdicts import (
    PROMPT_SHA256,
    PROMPT_VERSION,
    SCHEMA,
    SoftStore,
    case_key,
    load_prompt,
    normal_date,
    prompt_fingerprint,
    render_case,
)
from javmem.domain.extraction.soft import rules
from javmem.domain.extraction.soft.cases import Case, Line, OldItem
from javmem.domain.governance.redaction import default_patterns


def pause_case(case_id: str = "Q01", *, text: str = "东湖那批先停一下，等客户回复再说。", private: bool = False) -> Case:
    return Case(
        case_id,
        (
            OldItem("O1", "relation", "林工 负责 东湖那批订单", "生效", "2026-10-12", "2026-11-02"),
            OldItem("O2", "relation", "林工 任职于 北岸纺织", "生效"),
        ),
        (
            Line("T1", "2026-11-07T10:28:00+08:00", "我", "owner", "东湖那批客户还没回样品意见。"),
            Line("T2", "2026-11-07T10:30:00+08:00", "我", "owner", text),
            Line("T3", "2026-11-07T10:31:00+08:00", "desk-bot", "bot", "好的，东湖那批先停〔已记下〕。", quoted=True),
        ),
        ("T2",),
        packet_date="2026-11-07",
        private=private,
    )


# ---------- 提示词 ----------


def test_prompt_fingerprint_is_pinned() -> None:
    """改了提示词或输出结构，要换 PROMPT_VERSION、改 PROMPT_SHA256：不然存下的旧结论会被当成新提示词的。"""
    assert prompt_fingerprint() == PROMPT_SHA256, f"{PROMPT_VERSION} 的指纹变了，换版本号并更新 PROMPT_SHA256"


def test_prompt_lists_six_verdicts_and_every_field() -> None:
    prompt = load_prompt()
    for letter, text in rules.VERDICT_TEXT.items():
        assert f"**{letter} {text}**" in prompt
    for name in SCHEMA["properties"]["items"]["items"]["properties"]:  # type: ignore[index]
        assert f"`{name}`" in prompt


# ---------- 发什么 ----------


def test_rendering_shows_old_items_lines_and_targets() -> None:
    request = render_case(pause_case())
    lines = request.text.splitlines()
    assert lines[0] == "【包日期】2026-11-07（要判的那几行是 2026-11-07 10:30 说的）"
    assert "O1 关系：林工 负责 东湖那批订单。生效；2026-10-12 起；最后一次说到 2026-11-02。" in lines
    assert "O2 关系：林工 任职于 北岸纺织。生效。" in lines
    assert "T2 [2026-11-07 10:30] 我：东湖那批先停一下，等客户回复再说。" in lines
    assert "T3 [2026-11-07 10:31] desk-bot〔引用〕：好的，东湖那批先停［已记下］。" in lines  # 原文的〔〕换成［］
    assert lines[-1] == "【要判的】T2"
    assert request.olds == ("O1", "O2") and request.targets == ("T2",)


def test_keys_depend_on_the_text_model_and_repeat() -> None:
    request = render_case(pause_case())
    assert case_key(request, "m@high") == case_key(render_case(pause_case()), "m@high")
    assert case_key(request, "m@high") != case_key(request, "m@medium")
    assert case_key(request, "m@high") != case_key(render_case(pause_case(text="东湖那批先放放。")), "m@high")
    assert case_key(request, "m@high", repeat=1) != case_key(request, "m@high")


# ---------- 一批怎么调 ----------


def test_only_one_judge_per_store(tmp_path: Path) -> None:
    from javmem.application.extraction.soft.verdicts import StoreBusy

    with SoftStore(tmp_path, exclusive=True):
        with pytest.raises(StoreBusy):
            SoftStore(tmp_path, exclusive=True)


# ---------- 审阅以后补的（先红后修） ----------


def test_secrets_across_speaker_and_text_are_not_sent() -> None:
    """每一段单独打码扫不出来，拼成一行“说话人：原文”就是一个验证码：照 L3，写出来的每一行再扫一遍，扫得出来的不发。"""
    case = Case("Q01", (OldItem("O1", "fact", "南港那张合同在走签字流程"),),
                (Line("T1", "2026-11-07T10:30:00+08:00", "招商银行动态码", "other", "835201"),), ("T1",))
    assert "验证码" in render_case(case, default_patterns()).leftover


def test_the_packet_date_is_masked_too() -> None:
    case = Case("Q01", (OldItem("O1", "fact", "南港那张合同在走签字流程"),),
                (Line("T1", "2026-11-07T10:30:00+08:00", "我", "owner", "南港那张合同先放放。"),), ("T1",),
                packet_date="后台密码是 Hx9k2mQ7pz")
    request = render_case(case, default_patterns())
    assert "Hx9k2mQ7pz" not in request.text


def test_more_date_shapes_are_read() -> None:
    said = "2026-11-07T10:30:00+08:00"
    assert normal_date("2026-11-09 10:30", said) == ("2026-11-09T10:30+08:00", "minute")
    assert normal_date("2026-11-09T10:30:00.250+08:00", said) == ("2026-11-09T10:30+08:00", "minute")
    assert normal_date("2026-11-09T10:30+0800", said) == ("2026-11-09T10:30+08:00", "minute")
