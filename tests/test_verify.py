"""L4 核对：G1 到 G7 每条规则各有拦下的例子和放过的例子，都是编的。"""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from helpers import CHAT_ID, CHAT_PACKET, MAIL_PACKET, SHANGHAI, World, build_packet, file_name

from javmem.application.extraction.extract import map_output
from javmem.application.extraction.render import RenderedWindow, render_window
from javmem.application.extraction.verify import (
    INFERRED,
    L4_VERSION,
    VERIFIED,
    FactCheck,
    cn_number,
    fold_quote,
    parse_occurred,
    sentence_times,
    summarize_checks,
    verify_window,
)
from javmem.domain.extraction.normalize import normalize
from javmem.domain.extraction.window import Window, build_windows
from javmem.domain.governance.redaction import default_patterns
from javmem.domain.intake.packet import parse_packet
from javmem.interfaces.commands.cli import main

PATTERNS = default_patterns()


def window_of(*lines: str, heading: str = "## 原话 · 2026-11-08 10:30–10:40") -> tuple[Window, RenderedWindow]:
    """一个对话包：lines 每个是一句话，写成 `说话人：原文`，从 10:30 起每句隔一分钟。"""
    rows = []
    for index, line in enumerate(lines):
        if line.startswith("  "):  # 续行、引用行原样接上
            rows.append(line)
            continue
        rows.append(f"- [10:{30 + index:02d}] {line}")
    raw = build_packet(body=heading + "\n" + "\n".join(rows) + "\n")
    packet = normalize(parse_packet(raw.encode("utf-8"), filename=file_name(raw)))
    window = build_windows([packet])[0]
    return window, render_window(window, PATTERNS)


def fact(text: str, *evidence: tuple[str, str], **fields: object) -> dict[str, object]:
    item: dict[str, object] = {
        "text": text,
        "subject": None,
        "attribute": None,
        "value": None,
        "occurred_at": None,
        "time_precision": "unknown",
        "certainty": "stated",
        "entities": [],
        "evidence": [{"ref": ref, "quote": quote} for ref, quote in evidence],
    }
    item.update(fields)
    return item


def check(lines: tuple[str, ...] | list[str], item: dict[str, object], entities: list[dict] | None = None) -> FactCheck:
    window, rendered = window_of(*lines)
    extraction = map_output({"entities": entities or [], "facts": [item]}, window, rendered.redacted_refs)
    return verify_window(window, rendered, extraction).facts[0]


def codes(result: FactCheck) -> list[str]:
    return [finding.as_text() for finding in result.failures]


# ---------- 比对的写法 ----------


def test_fold_quote_ignores_spaces_width_case_markdown_and_edge_punctuation() -> None:
    assert fold_quote("  单价 **12.5** 美元。") == fold_quote("单价12.5美元") == "单价12.5美元"
    assert fold_quote("“事实”") == fold_quote('"事实"') == '事实'
    assert fold_quote("ＡＢＣ　１２") == "abc12"
    assert fold_quote("| A | B |") == "ab"
    assert fold_quote("期限 --- ---: 6M") == fold_quote("期限 --- ---: --- 6M") == "期限6m"
    assert fold_quote("。") == ""


def test_cn_number() -> None:
    assert [cn_number(text) for text in ("三", "十五", "三千五百", "两万", "二〇二六", "一亿二千万", "x")] == [
        3, 15, 3500, 20000, 2026, 120000000, None
    ]


# ---------- G1 引文在原文里 ----------


def test_g1_passes_a_verbatim_quote_and_keeps_the_raw_text() -> None:
    result = check(["我：越南那批订单〔加急〕下周出货。"], fact("越南那批订单下周出货", ("T1", "越南那批订单［加急］下周出货")))
    assert result.passed
    assert result.proofs[0].quote == "越南那批订单〔加急〕下周出货"  # 模型看到的是［］，记下的是原句里的字


def test_g1_tolerates_spaces_and_markdown_but_not_other_characters() -> None:
    lines = ["desk-bot：单价 **12.5** 美元，交期 11-20。"]
    assert check(lines, fact("单价 12.5 美元", ("T1", "单价12.5美元"))).passed
    assert codes(check(lines, fact("单价 13.5 美元", ("T1", "单价13.5美元")))) == ["G1:quote_not_found"]


def test_g1_splits_a_quote_that_runs_over_two_sentences_of_one_line() -> None:
    result = check(["我：先关掉那个闹钟。再把这条记下来。"], fact("先关闹钟再记下来", ("T1", "先关掉那个闹钟。再把这条记下来")))
    assert result.passed
    assert [proof.ref for proof in result.proofs] == ["T1", "T2"]
    assert "G1:spans_lines" in result.notes


def test_g1_points_a_wrong_ref_at_the_only_line_that_has_the_quote() -> None:
    result = check(["我：价格不变。", "desk-bot：交期推到 11-20。"], fact("交期推到 11-20", ("T1", "交期推到 11-20")))
    assert result.passed
    assert [proof.ref for proof in result.proofs] == ["T2"]
    assert result.proofs[0].speaker == "desk-bot"
    assert "G1:ref_fixed" in result.notes


def test_g1_fails_a_quote_found_in_several_lines_or_only_in_quoted_text() -> None:
    lines = ["我：好的，按这个办。", "desk-bot：好的，按这个办。", "我：价格不变。"]
    assert codes(check(lines, fact("按这个办", ("T3", "好的，按这个办")))) == ["G1:quote_ambiguous"]
    quoted = ["我：对，就这样。", "  > [引用 10:20 desk-bot] 越南那批订单下周出货"]
    assert codes(check(quoted, fact("越南那批订单下周出货", ("T1", "越南那批订单下周出货")))) == ["G1:quote_in_context"]


def test_g1_drops_a_bad_quote_but_keeps_the_fact_when_another_quote_holds() -> None:
    result = check(["我：价格不变。"], fact("价格不变", ("T1", "价格不变"), ("T1", "价格涨了")))
    assert result.passed
    assert [finding.as_text() for _, finding in result.dropped] == ["G1:quote_not_found"]


def test_g1_empty_quote_after_punctuation() -> None:
    assert codes(check(["我：价格不变。"], fact("价格不变", ("T1", "。")))) == ["G1:empty_quote"]


def test_problems_from_l3_are_quarantined_directly() -> None:
    window, rendered = window_of("我：价格不变。")
    extraction = map_output(
        {"entities": [], "facts": [fact("价格不变", ("T9", "价格不变")), fact("价格不变", ("T1", "价格不变"))]},
        window,
        rendered.redacted_refs,
    )
    first, second = verify_window(window, rendered, extraction).facts
    assert codes(first) == ["L3:no_usable_evidence", "L3:unknown_ref"]
    assert second.passed


def test_g1_redacted_line_keeps_the_mask_not_the_secret() -> None:
    result = check(
        ["我：新邮箱的密码是 Xq7#Lm2pRz9。"],
        fact("新邮箱的密码已改", ("T1", "新邮箱的密码是 [已隐去:密码]")),
    )
    assert result.passed
    assert result.proofs[0].redacted
    assert "Xq7#Lm2pRz9" not in result.proofs[0].quote


# ---------- G2 数字、币种 ----------


def test_g2_fails_a_number_that_is_nowhere_in_the_window() -> None:
    assert codes(check(["desk-bot：单价 12.5 美元。"], fact("单价 13.5 美元", ("T1", "单价 12.5 美元")))) == [
        "G2:number_mismatch"
    ]


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("我转了 3200万日元。", "主人转了 32,000,000 日元"),  # 万和千分位是一个数
        ("仅 ≤阈值×0.85 才提醒。", "跌到阈值的 85% 以下才提醒"),  # 0.85 和 85%
        ("三个人去开会。", "3 个人去开会"),  # 中文写的数
        ("七八月份到期的那几张续上。", "7、8 月到期的那几张续上"),
        ("单价 45.0。", "单价 45"),
    ],
)
def test_g2_same_number_written_differently(source: str, claim: str) -> None:
    result = check([f"我：{source}"], fact(claim, ("T1", source.rstrip("。"))))
    assert "G2:number_mismatch" not in codes(result), codes(result)


def test_g2_number_from_another_line_of_the_window_passes_with_a_note() -> None:
    result = check(["desk-bot：账户 A 的余额是 8,000。", "我：那就转过去吧。"], fact("主人同意把账户 A 的 8,000 转过去", ("T2", "那就转过去吧")))
    assert result.passed
    assert "G2:number_elsewhere" in result.notes


def test_g2_currency_added_without_any_source() -> None:
    assert codes(check(["desk-bot：可用额度 50 万。"], fact("可用额度 50 万美元", ("T1", "可用额度 50 万")))) == [
        "G2:currency_added"
    ]
    elsewhere = check(
        ["desk-bot：这个账户是美元账户。", "desk-bot：可用额度 50 万。"],
        fact("可用额度 50 万美元", ("T2", "可用额度 50 万")),
    )
    assert elsewhere.passed and "G2:currency_elsewhere" in elsewhere.notes


def test_g2_does_not_count_dates_as_numbers() -> None:
    result = check(["我：明天发货。"], fact("2026-11-09 发货", ("T1", "明天发货")))
    assert result.passed


# ---------- G3 否定 ----------


def test_g3_negation_dropped() -> None:
    lines = ["我：老周不负责越南那批订单。"]
    assert codes(check(lines, fact("老周负责越南那批订单", ("T1", "老周不负责越南那批订单")))) == ["G3:negation_dropped"]
    assert check(lines, fact("老周不负责越南那批订单", ("T1", "老周不负责越南那批订单"))).passed


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("这周都是空跑、无新增。", "这周都是空跑"),  # 只是没写进来，没有说反
        ("收盘≥参考价按 1 份算。", "收盘不低于参考价时按 1 份算"),
        ("更正：是王小明，不是王晓明。", "负责人是王小明"),
        ("还没收到合同。", "尚未收到合同"),  # “没收”不是这里的意思
        ("旅行险（日本除外），保两人。", "旅行险不含日本，保两人"),
        ("仍待发票：付款 12/26。", "尚未开票，预计 12/26 付款"),
    ],
)
def test_g3_passes(source: str, claim: str) -> None:
    result = check([f"desk-bot：{source}"], fact(claim, ("T1", source.rstrip("。"))))
    assert not [code for code in codes(result) if code.startswith("G3")], codes(result)


def test_g3_negation_added() -> None:
    assert codes(check(["desk-bot：订单已发货。"], fact("订单未发货", ("T1", "订单已发货")))) == ["G3:negation_added"]
    elsewhere = check(
        ["desk-bot：这一版不写附录。", "我：好，就按这个发。"],
        fact("主人同意发出，这一版不写附录", ("T2", "好，就按这个发")),
    )
    assert elsewhere.passed and "G3:negation_elsewhere" in elsewhere.notes


# ---------- G4 条件 ----------


def test_g4_condition_dropped() -> None:
    lines = ["我：如果下周没到货，就取消订单。"]
    assert codes(check(lines, fact("主人要取消订单", ("T1", "如果下周没到货，就取消订单")))) == ["G4:condition_dropped"]
    assert check(lines, fact("如果下周没到货，主人要取消订单", ("T1", "如果下周没到货，就取消订单"))).passed


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("若通知来自总部，文末写标注。", "来自总部的通知，文末写标注"),  # 条件写成了限定
        ("拖后腿的主要是 B 线。", "B 线是主要拖后腿的"),  # “主要是”不是“要是”
        ("出勤 90% 是底线，否则不发奖金。", "出勤达不到 90% 就不发奖金"),
        ("只要蓝色和原来的字体一样。", "页面只用蓝色，字体和原来一样"),
    ],
)
def test_g4_passes(source: str, claim: str) -> None:
    result = check([f"我：{source}"], fact(claim, ("T1", source.rstrip("。"))))
    assert "G4:condition_dropped" not in codes(result), codes(result)


# ---------- G5 语气 ----------


def test_g5_modality_upgrade() -> None:
    lines = ["desk-bot：可能下周发货。"]
    assert codes(check(lines, fact("下周发货", ("T1", "可能下周发货")))) == ["G5:modality_upgrade"]
    assert check(lines, fact("可能下周发货", ("T1", "可能下周发货"))).passed
    vague = check(lines, fact("下周发货", ("T1", "可能下周发货"), certainty="vague"))
    assert vague.passed and vague.status == INFERRED


def test_g5_question_as_fact_but_not_a_request() -> None:
    assert codes(check(["我：越南那批订单发了吗？"], fact("越南那批订单已发", ("T1", "越南那批订单发了吗")))) == [
        "G5:question_as_fact"
    ]
    request = check(["我：可以帮我把上个月的账先结了吗？"], fact("主人要求先结上个月的账", ("T1", "可以帮我把上个月的账先结了吗")))
    assert request.passed


# ---------- G6 时间 ----------


def test_g6_text_date_must_match_the_evidence() -> None:
    lines = ["我：下周一发货。"]  # 2026-11-08 是星期天，下周一是 11-09
    assert check(lines, fact("2026-11-09 发货", ("T1", "下周一发货"))).passed
    assert codes(check(lines, fact("2026-11-20 发货", ("T1", "下周一发货")))) == ["G6:time_unsupported"]
    assert check(lines, fact("主人在 2026-11-08 说下周一发货", ("T1", "下周一发货"))).passed  # 说话那天总是算的


def test_g6_text_date_from_another_line_passes_with_a_note() -> None:
    result = check(["desk-bot：以下是 10/25 的盘点。", "desk-bot：仓库 A 有 120 箱。"], fact("仓库 A 在 2026-10-25 有 120 箱", ("T2", "仓库 A 有 120 箱")))
    assert result.passed and "G6:time_elsewhere" in result.notes


def test_g6_occurred_at_is_lowered_or_dropped_but_the_fact_stays() -> None:
    lines = ["我：刚下单了。"]
    exact = check(lines, fact("主人下单", ("T1", "刚下单了"), occurred_at="2026-11-08T10:30+08:00", time_precision="minute"))
    assert (exact.occurred_at, exact.time_precision, exact.notes) == ("2026-11-08T10:30+08:00", "minute", [])
    lowered = check(lines, fact("主人下单", ("T1", "刚下单了"), occurred_at="2026-11-08T09:00+08:00", time_precision="minute"))
    assert lowered.passed and (lowered.occurred_at, lowered.time_precision) == ("2026-11-08", "day")
    assert "G6:precision_lowered" in lowered.notes
    dropped = check(lines, fact("主人下单", ("T1", "刚下单了"), occurred_at="2025-03-01", time_precision="day"))
    assert dropped.passed and (dropped.occurred_at, dropped.time_precision) == (None, "unknown")
    assert "G6:time_dropped" in dropped.notes


def test_g6_explicit_date_wins_over_the_day_it_was_said() -> None:
    lines = ["desk-bot：10/24 那批已于 2026-10-28 全部到港。"]
    result = check(lines, fact("那批已全部到港", ("T1", "10/24 那批已于 2026-10-28 全部到港"), occurred_at="2026-11-08"))
    assert (result.occurred_at, result.time_precision) == ("2026", "year")  # 说话那天不算，只对得上年份
    assert check(lines, fact("那批已到港", ("T1", "10/24 那批已于 2026-10-28 全部到港"), occurred_at="2026-10-28")).occurred_at == "2026-10-28"


def test_sentence_times_month_only_and_said_day() -> None:
    said = datetime(2026, 11, 8, 10, 30, tzinfo=SHANGHAI)
    assert (2026, 10) in sentence_times("报价单 Oct 再更新", said).months
    assert (2026, 5) not in sentence_times("You may proceed", said).months
    plain = sentence_times("刚下单了", said)
    assert plain.days == {date(2026, 11, 8)} and (date(2026, 11, 8), 10, 30) in plain.minutes


# ---------- G6 “三天后、5 天以前”：从说话那天数（D340；SAID 是 2026-11-08） ----------

SAID = datetime(2026, 11, 8, 10, 30, tzinfo=SHANGHAI)


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("三天后", "2026-11-11"), ("3天后", "2026-11-11"), ("3 天后", "2026-11-11"), ("３天以后", "2026-11-11"), ("三天之后", "2026-11-11"),
        ("十天后", "2026-11-18"), ("二十五天后", "2026-12-03"), ("一百零五天后", "2027-02-21"), ("两天后", "2026-11-10"),
        ("三天前", "2026-11-05"), ("3 天以前", "2026-11-05"), ("十二天之前", "2026-10-27"),
    ],
)
def test_g6_days_from_the_day_it_was_said(words: str, day: str) -> None:
    quote = f"{words}越南那批订单发货"
    right = check([f"我：{quote}。"], fact(f"越南那批订单 {day} 发货", ("T1", quote), occurred_at=day, time_precision="day"))
    assert right.passed and (right.occurred_at, right.time_precision, right.notes) == (day, "day", [])
    for wrong in (1, -1):  # 算错一天的照旧隔离
        other = (date.fromisoformat(day) + timedelta(days=wrong)).isoformat()
        assert codes(check([f"我：{quote}。"], fact(f"越南那批订单 {other} 发货", ("T1", quote)))) == ["G6:time_unsupported"], other


def test_g6_days_later_written_another_way_in_the_fact() -> None:
    lines, quote = ["我：尾款改到三天后付。"], "尾款改到三天后付"  # 11 月 11 号，星期三
    for words in ("11月11日", "11/11", "11 号", "下周三", "三天后"):
        assert check(lines, fact(f"尾款 {words} 付", ("T1", quote))).passed, words
    assert codes(check(lines, fact("尾款后天付", ("T1", quote)))) == ["G6:time_unsupported"]  # 三天后写成了后天
    assert codes(check(lines, fact("尾款 10 号付", ("T1", quote)))) == ["G2:number_mismatch"]
    meeting = check(["我：三天后下午3点开会。"], fact("2026-11-11 15:00 开会", ("T1", "三天后下午3点开会"),
                                              occurred_at="2026-11-11T15:00+08:00", time_precision="minute"))
    assert meeting.passed and meeting.occurred_at == "2026-11-11T15:00+08:00"


def test_g6_days_later_takes_the_place_of_the_day_it_was_said() -> None:
    """和“后天付”一样：写了日子的，这件事不算在说话那天，occurred_at 写成说话那天的降到月。事实文字里写说话那天照旧行。"""
    for words in ("三天后", "后天"):
        result = check([f"我：尾款改到{words}付。"], fact("主人 2026-11-08 说尾款过几天付", ("T1", f"尾款改到{words}付"), occurred_at="2026-11-08"))
        assert result.passed and (result.occurred_at, result.time_precision) == ("2026-11", "month"), words


@pytest.mark.parametrize(
    "text",
    [
        # 数不准
        "两三天后付", "三五天后付", "二三十天后付", "十几天后付", "几十天后付", "20多天后付", "好几天后付", "3 到 5 天后付", "三到五天后付",
        "三天到五天后付", "三、五天后付", "1.5天后付", "半天后付", "第三天后付", "第 3 天后付", "至少三天后付", "每三天后付一次", "满30天后付",
        "T+3天后付", "0天后付", "三天前后付",
        # 从别的事那天数
        "到货三天后付", "到货后三天后付", "到货后，三天后付", "货到30天后付", "签完字五天后付", "收了货三天后付", "收到之日起 15 天后付", "起息日 3 天后付",
        "到期 3 天前通知", "开会两天前发", "两个月零三天后付", "1 个月 3 天后付", "签约的三天后付",
        # 前面紧挨着的不是句首、标点、“大约、将、会、再、说、需要、改到”这类：分不清从哪天数
        "出差 3 天后", "吃药 3 天后", "开机 3 天后", "上次见面 3 天后", "订单生成 3 天后", "他出差回来 3 天后", "开会三天后发纪要", "违约三天后", "通过三天后", "尾款三天后付",
        # 连成了别的词
        "7天后悔期", "5天后续费", "花三天前往", "三天前面那张",
        # 不是几天
        "两周后付", "三个月后付", "两年后付", "三日后付",
    ],
)
def test_g6_days_that_cannot_be_counted_from_the_day_it_was_said(text: str) -> None:
    assert sentence_times(text, SAID).days == {SAID.date()}, text  # 照没写日子算：只有说话那天
    assert sentence_times(text, SAID, said_day=False).empty, text


@pytest.mark.parametrize("text", ["三天后付", "尾款：三天后付", "（三天后付）", "先备车，三天后出发", "大约三天后到", "约三天后到", "将于三天后到", "他会三天后来", "再过三天后见",
                                  "他说三天后付", "需要三天后付", "就三天后吧", "预计三天后发货", "推迟到三天后", "定在三天后", "等三天后再说"])
def test_g6_days_counted_from_the_day_it_was_said(text: str) -> None:
    assert sentence_times(text, SAID, said_day=False).days == {date(2026, 11, 11)}


def test_g6_days_later_after_another_date_is_not_counted() -> None:
    """前面写了别的日子的，分不清从哪天数；后面才写的、说的就是今天的、几个“几天后”排在一起的，从说话那天数。"""
    for text, days in (
        ("15号到货，三天后付款", {15}), ("明天到货，三天后付款", {9}), ("下周三到货，三天后付款", {11}), ("签约当天付定金，三天后发货", {8}),
        ("三天后付款，15号到货", {11, 15}), ("今天到货，三天后付款", {8, 11}), ("3天后付首款，7天后付尾款", {11, 15}),
    ):
        assert {day.day for day in sentence_times(text, SAID).days} == days, text
    lines, quote = ["我：15号到货，三天后付款。"], "15号到货，三天后付款"
    assert codes(check(lines, fact("货款 2026-11-11 付", ("T1", quote)))) == ["G6:time_unsupported"]


def test_g5_a_hedge_on_days_later_is_still_seen() -> None:
    """日子对上了，丢了的“可能”照旧拦：“可能三天后发货”写成“11/11 发货”，和“可能明天发货”写成“11/9 发货”一样。"""
    for words, day in (("三天后", "11/11"), ("明天", "11/9")):
        lines, quote = [f"我：可能{words}发货。"], f"可能{words}发货"
        assert codes(check(lines, fact(f"{day} 发货", ("T1", quote)))) == ["G5:modality_upgrade"], words
        assert check(lines, fact(f"可能 {day} 发货", ("T1", quote))).passed, words
    # 小句里的“三天后”看不见前面的日子，不拿来认“说的不是一件事”
    lines, quote = ["我：15号到货，可能三天后付款。"], "15号到货，可能三天后付款"
    assert codes(check(lines, fact("15号到货，三天后付款", ("T1", quote)))) == ["G5:modality_upgrade"]


# ---------- G6 认原文里写着的日子（D347）：五种以前认不出的写法，每种配上像日子其实不是的 ----------


def held(source: str, claim: str, **fields: object) -> list[str]:
    """desk-bot 说了 source 这一句，事实写成 claim：没过的原因。"""
    return codes(check([f"desk-bot：{source}"], fact(claim, ("T1", source.rstrip("。")), **fields)))


@pytest.mark.parametrize(
    ("source", "right", "wrong"),
    [
        ("到货日期：11/20，先备车", "2026-11-20 到货，先备车", "2026-11-21 到货，先备车"),
        ("上次盘点：10-25 剩 120 箱", "2026-10-25 盘点剩 120 箱", "2026-10-24 盘点剩 120 箱"),
        ("盘点（10/25：1,260 箱）", "2026-10-25 盘点 1,260 箱", "2026-10-26 盘点 1,260 箱"),
        ("付款：11/20 支付定金", "2026-11-20 支付定金", "2026-11-19 支付定金"),
        ("王行长：11/20 到货", "王行长说 2026-11-20 到货", "王行长说 2026-12-20 到货"),
        ("说明会：14:20 开始", "说明会 14:20 开始", "说明会 14:50 开始"),
    ],
)
def test_g6_a_date_right_after_a_colon(source: str, right: str, wrong: str) -> None:
    assert held(source, right) == []
    assert held(source, wrong) == ["G6:time_unsupported"]


@pytest.mark.parametrize("source", ["单号：11-20", "编号：11/20", "规格：11-20", "版本：11-20", "电话：11-20", "比例：11/20", "进度：11/20", "得分：11-20",
                                    "报价：11-20", "报价：11-20 元", "用量：11/20 杯", "尺寸：11/20 寸", "涨幅：11-20%"])
def test_g6_numbers_after_a_colon_are_not_dates(source: str) -> None:
    assert sentence_times(source, SAID).days == {SAID.date()}
    assert held(f"样品的{source}。", "样品 2026-11-20 到货") == ["G6:time_unsupported"]


@pytest.mark.parametrize("words", ["11月16-20日", "11月16日至20日", "11 月 16–20 号", "十一月十六日到二十日", "11/16–20", "11/16-11/20", "11-16~11-20", "11-16~20",
                                   "11-16 - 11-20", "16–20 Nov", "Nov 16–20", "（日期：11/16–20）", "2026年11月16-20日"])
def test_g6_both_ends_of_a_range(words: str) -> None:
    source = f"展会 {words} 在西门"
    for day in ("2026-11-16", "2026-11-20"):
        result = check([f"desk-bot：{source}。"], fact(f"展会 {day} 在西门", ("T1", source), occurred_at=day, time_precision="day"))
        assert result.passed and (result.occurred_at, result.time_precision) == (day, "day"), day
    for day in ("2026-11-18", "2026-11-15", "2026-11-21", "2026-12-16"):  # 中间的、两头外面的，原文没写
        assert held(source, f"展会 {day} 在西门") == ["G6:time_unsupported"], day


def test_g6_ranges_over_a_year_and_two_days_written_together() -> None:
    for text in ("12月30日到1月2日放假", "12月30-1月2日放假"):  # 后一天是明年的
        assert sentence_times(text, SAID, said_day=False).days == {date(2026, 12, 30), date(2027, 1, 2)}, text
    assert sentence_times("11-20/21 成交", SAID, said_day=False).days == {date(2026, 11, 20), date(2026, 11, 21)}
    assert sentence_times("去年 8月3-5日", SAID, said_day=False).days == {date(2025, 8, 3), date(2025, 8, 5)}
    for text in ("第十周（10.23–10.27）摘要", "10.23-10.27_第十周工作总结", "10.23–10.27 那份周报"):  # 写成小数的：说话那天也照旧算
        assert sentence_times(text, SAID).days == {date(2026, 10, 23), date(2026, 10, 27), SAID.date()}, text


@pytest.mark.parametrize("source", ["报价 4.23–4.27 元", "汇率 7.1–7.3", "周报：汇率 7.1–7.3", "比例 11/16-20", "规格：11/16-20", "编号 11-16/17", "方案 11-16/20 那一版", "木板 3-1/2 寸", "用了 1/2-3 箱",
                                    "涨了 3/7-9%", "v3.1-3.4"])
def test_g6_number_ranges_are_not_dates(source: str) -> None:
    assert sentence_times(source, SAID).days == {SAID.date()}


@pytest.mark.parametrize(
    ("source", "right", "wrong"),
    [
        ("2031-32 学年的校历发了", "2031-32 学年的校历发了", "2032-33 学年的校历发了"),  # 学年
        ("2008-09 学年的校历发了", "2008-09 学年的校历发了", "2007-08 学年的校历发了"),  # 不是 2008 年 9 月
        ("工单 7720-0316-52b4 关了", "工单 7720-0316-52b4 关了", "工单 7720-0316-53b4 关了"),  # 编号
        ("2304-07 合同盖章了", "2304-07 合同盖章了", "2304-08 合同盖章了"),  # 房号
        ("客服电话 0371-66 转 3", "客服电话 0371-66 转 3", "客服电话 0371-67 转 3"),  # 电话
        ("装的是 2031-45 那一版", "装的是 2031-45 那一版", "装的是 2031-46 那一版"),  # 版本号
    ],
)
def test_g6_numbers_that_cannot_be_dates_are_compared_as_numbers(source: str, right: str, wrong: str) -> None:
    assert held(source, right) == []
    assert held(source, wrong) == ["G2:number_mismatch"]


def test_g6_impossible_dates_are_still_stopped() -> None:
    assert held("下周交货", "2026-02-30 交货") == ["G6:time_unsupported"]  # 没有这一天
    assert held("下周交货", "2026-13 交货") == ["G2:number_mismatch"]  # 没有这个月：当数比，原文里也没有


def test_g6_date_words_cut_out_of_other_words() -> None:
    assert held("日本那批订单下周发货", "desk-bot 说明日本那批订单下周发货") == []
    assert held("天气转凉了，先备暖炉", "目前天气转凉了，先备暖炉") == []
    assert held("方案 B2 用 15kW 的电机", "方案 B2:15kW 的电机") == []
    assert held("那批订单月底发货", "desk-bot 说明日发货") == ["G6:time_unsupported"]  # 真说了明日，原文没有
    assert held("那批订单下周发货", "那批订单前天发货") == ["G6:time_unsupported"]


@pytest.mark.parametrize("words", ["签于 2024", "（2024）", "（约 2024）", "2024~2026", "从 2024 到现在", "自 2024 以来", "还有 3 年 ~2024 那份", "signed in 2024",
                                   "since early 2024 for us", "2024 和 2026 的两年期"])
def test_g6_a_year_written_as_bare_digits(words: str) -> None:
    result = check([f"desk-bot：仓库租约 {words}。"], fact("仓库租约是 2024 年的", ("T1", f"仓库租约 {words}"), occurred_at="2024", time_precision="year"))
    assert result.passed and (result.occurred_at, result.time_precision, result.notes) == ("2024", "year", [])  # 证据这一句自己就写着
    assert held(f"仓库租约 {words}", "仓库租约是 2023 年的") == ["G6:time_unsupported"]


@pytest.mark.parametrize("words", ["2024 元", "$2024", "共 2024", "2024 箱", "2,024", "编号 2024", "编号：2024", "v2024.1", "2024.1 版", "2024-25 学年", "电话 2024-5566", "A2024", "2024GB", "涨到 2024", "收在 2024",
                                   "2024 号房", "第 2024 期", "订单 2024", "房间 2024", "端口 2024", "共有 2024", "有 2024 粉丝", "单号 2024~2031", "从 2024 箱减起"])
def test_g6_four_digits_that_are_not_a_year(words: str) -> None:
    assert held(f"仓库租约 {words}", "仓库租约是 2024 年的") == ["G6:time_unsupported"]


@pytest.mark.parametrize(
    ("said", "words", "days"),
    [
        ((2026, 12, 20), "1 月 5 号", {date(2027, 1, 5)}),  # 跨年：12 月说的 1 月是明年的
        ((2027, 1, 8), "12 月 30 号", {date(2026, 12, 30)}),  # 1 月说的 12 月是去年的
        ((2026, 9, 9), "2 月 16 号", {date(2026, 2, 16), date(2027, 2, 16)}),  # 隔了三个月以上：今年的也算
        ((2026, 3, 2), "10 月 8 号", {date(2025, 10, 8), date(2026, 10, 8)}),
        ((2026, 9, 9), "8/13", {date(2026, 8, 13)}),
        ((2026, 9, 9), "2025 年的 2 月 16 号", {date(2025, 2, 16), date(2026, 2, 16), date(2027, 2, 16)}),  # 同一句写过的那一年也算
        ((2026, 9, 9), "去年 2 月 16 号", {date(2025, 2, 16)}),
    ],
)
def test_g6_which_year_a_day_without_one_means(said: tuple[int, int, int], words: str, days: set[date]) -> None:
    moment = datetime(*said, 10, 30, tzinfo=SHANGHAI)
    assert sentence_times(f"{words}那一笔", moment).days == days
    months = {(day.year, day.month) for day in days}
    assert sentence_times(f"{words.split('月')[0]}月那一笔" if "月" in words else f"{words}那一笔", moment).months == months


def test_g6_the_wrong_year_is_still_stopped() -> None:
    def on(day: str, source: str, claim: str) -> list[str]:
        raw = build_packet(stamp=f"{day}_2330", body=f"## 原话 · {day} 10:30–10:40\n- [10:30] desk-bot：{source}。\n", created_at=f"{day}T23:30:00+08:00",
                           covers_from=f"{day}T00:00:00+08:00", covers_to=f"{day}T23:30:00+08:00")
        window = build_windows([normalize(parse_packet(raw.encode("utf-8"), filename=file_name(raw)))])[0]
        assert window.blocks[0].said_at.date().isoformat() == day
        rendered = render_window(window, PATTERNS)
        extraction = map_output({"entities": [], "facts": [fact(claim, ("T1", source))]}, window, rendered.redacted_refs)
        return codes(verify_window(window, rendered, extraction).facts[0])

    assert on("2026-12-20", "1 月 5 号交货", "2027-01-05 交货") == []
    assert on("2026-12-20", "1 月 5 号交货", "2026-01-05 交货") == ["G6:time_unsupported"]
    assert on("2027-01-08", "12 月 30 号到货", "2026-12-30 到货") == []
    assert on("2027-01-08", "12 月 30 号到货", "2027-12-30 到货") == ["G6:time_unsupported"]
    assert on("2026-09-09", "2 月成交过一笔", "2026-02 成交过一笔") == []
    assert on("2026-09-09", "2 月成交过一笔", "2025-02 成交过一笔") == ["G6:time_unsupported"]
    assert on("2026-10-17", "去年 5–7 月降过价", "2025 年 5–7 月降过价") == []


def test_g5_a_hedge_on_a_range_is_still_seen() -> None:
    source = "展会可能 11月2-6日 开"  # “2-6”不能认成 2 月 6 号：那样两边就像是说的两件事，丢了的“可能”看不见
    assert held(source, "展会 2026-11-02 至 2026-11-06 开") == ["G5:modality_upgrade"]
    assert held(source, "展会可能 2026-11-02 至 2026-11-06 开") == []


def test_long_runs_of_days_later_are_fast() -> None:
    started = time.monotonic()
    sentence_times("3天后" * 20000, SAID)
    sentence_times("一" * 20000 + "天后", SAID)
    assert time.monotonic() - started < 2.0


def test_parse_occurred() -> None:
    assert parse_occurred("2026-Q4").at("quarter") == "2026-Q4"
    assert parse_occurred("2026-11-05T10:30+08:00").at("minute") == "2026-11-05T10:30+08:00"
    assert parse_occurred("2026-13-01") is None
    assert parse_occurred("下周") is None


# ---------- G7 改写 ----------


def test_g7_fails_content_that_is_not_in_the_window() -> None:
    lines = ["我：价格不变。"]
    assert codes(check(lines, fact("董事会批准了收购计划", ("T1", "价格不变")))) == ["G7:paraphrase_unsupported"]
    assert check(lines, fact("主人说价格不变", ("T1", "价格不变"))).passed


def test_g7_empty_text_is_quarantined() -> None:
    assert codes(check(["我：价格不变。"], fact("   ", ("T1", "价格不变")))) == ["G7:empty_text"]


def test_g7_names_and_speakers_from_the_window_count() -> None:
    entities = [{"key": "e1", "mention": "他", "name": "Tran Mai", "type": "人"}]
    lines = ["desk-bot：Tran Mai 是越南那家的对接人。", "我：他同意了。"]
    result = check(lines, fact("Tran Mai 同意了", ("T2", "他同意了"), subject="e1"), entities)
    assert result.passed


# ---------- 一个窗口 ----------


def test_status_from_certainty_and_entities_with_problems() -> None:
    window, rendered = window_of("我：价格不变。")
    entities = [{"key": "e1", "mention": "我", "name": "主人", "type": "人"}] * 2
    extraction = map_output(
        {
            "entities": entities,
            "facts": [
                fact("价格不变", ("T1", "价格不变")),
                fact("价格不变", ("T1", "价格不变"), certainty="inferred"),
            ],
        },
        window,
        rendered.redacted_refs,
    )
    check_result = verify_window(window, rendered, extraction)
    assert [result.status for result in check_result.facts] == [VERIFIED, INFERRED]
    assert len(check_result.entities) == 1
    assert [finding.as_text() for _, finding in check_result.bad_entities] == ["L3:duplicate_key"]


def test_verify_command_counts_without_copying_text(world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world.drop("inbox/desk-bot", CHAT_PACKET)
    world.drop("inbox/mail-sales-a", MAIL_PACKET)
    world.intake()
    assert main(["verify", "--library", "prod", "--fake"]) == 2  # 还没抽：结果库都没有
    assert "没有这个 L3 结果库" in capsys.readouterr().err
    assert main(["extract", "--library", "prod", "--fake", "--packet", CHAT_ID]) == 0
    assert main(["verify", "--library", "prod", "--fake"]) == 1  # 邮件包那个窗口还没结果
    assert "没结果的 1" in capsys.readouterr().out
    assert main(["extract", "--library", "prod", "--fake"]) == 0
    report = tmp_path / "verify.json"
    assert main(["verify", "--library", "prod", "--fake", "--report", str(report)]) == 0
    summary = json.loads(report.read_text(encoding="utf-8"))
    assert (summary["windows"], summary["windows_without_result"]) == (2, 0)
    assert summary["facts"] == summary["passed"] + summary["quarantined"] > 0
    assert "越南" not in report.read_text(encoding="utf-8")


def test_summary_counts_each_rule_and_the_first_rule() -> None:
    window, rendered = window_of("desk-bot：单价 12.5 美元。", "我：订单已发货。")
    extraction = map_output(
        {
            "entities": [],
            "facts": [
                fact("单价 13.5 美元", ("T1", "单价 12.5 美元")),
                fact("订单未发货，单价 99", ("T2", "订单已发货")),
                fact("订单已发货", ("T2", "订单已发货")),
            ],
        },
        window,
        rendered.redacted_refs,
    )
    summary = summarize_checks([verify_window(window, rendered, extraction)])
    assert summary["l4_version"] == L4_VERSION
    assert (summary["facts"], summary["passed"], summary["quarantined"]) == (3, 1, 2)
    assert summary["by_rule"] == {"G2": 2, "G3": 1}
    assert summary["by_first_rule"] == {"G2": 2}


def test_explicit_and_relative_dates_in_one_sentence_keep_their_own_year() -> None:
    said = datetime(2026, 12, 31, 10, 30, tzinfo=SHANGHAI)
    times = sentence_times("2026-12-30 已付定金，明天发货，下个月 3 号付尾款。", said)
    assert times.days == {date(2026, 12, 30), date(2027, 1, 1), date(2027, 1, 3)}
    assert not times.invalid
