"""进图前检查（J5.3）判事实的那一半（javmem.application.extraction.precheck_run，额外那一份）：问什么、一批调用、按键取判定、出数。
从 tests/test_precheck.py 原样挪出来（D314 ③ 减肥块 3），precheck.<搬走的名字> 改成 precheck_run.<同名>；测写账里“转人工”、
设置、进图的口子的留在那边。例子都是编的。"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from helpers import build_mail_packet, build_packet, file_name
from test_attachments import FILE_PACKET
from test_precheck import CASCADE_FACTS, LOCAL_FACTS, STRICT
from test_relcheck import BANK, NOTE, relation
from test_reljudge import OPTIONS, llm_answer
from test_window import mail_section
from test_write import l3_fact, ref_of

from javmem.application.extraction import precheck, precheck_run, reljudge
from javmem.application.extraction.extract import map_output
from javmem.application.extraction.precheck import LOCAL_NO_ANSWER
from javmem.application.extraction.reljudge import FAKE_LOCAL_NAME, LOCAL, NO_JUDGE, FakeLocal, JudgeSpec
from javmem.application.extraction.render import render_window
from javmem.application.extraction.verify import Checked, verify_window
from javmem.domain.extraction.normalize import normalize
from javmem.domain.extraction.window import Window, WindowConfig, build_windows
from javmem.domain.governance.redaction import default_patterns
from javmem.domain.intake.packet import parse_packet
from javmem.infrastructure.models.llm import FakeModel
from javmem.infrastructure.storage.store import ResultStore

PATTERNS = default_patterns()


def item_of(lines: tuple[str, ...], found: list[dict[str, object]], *, domain: str = "[business]", relations=(),
            entities=(), key: str = "l3-key") -> Checked:
    """一个对话包切出来的窗口，L3 抽出 found 这几条事实（和 relations 这几条关系），过一遍 L4。"""
    body = "## 原话 · 2026-11-08 10:30–10:40\n" + "".join(f"- [10:{30 + index:02d}] {line}\n" for index, line in enumerate(lines))
    raw = build_packet(body=body, domain=domain)
    packet = normalize(parse_packet(raw.encode("utf-8"), filename=file_name(raw)))
    window = build_windows([packet])[0]
    rendered = render_window(window, PATTERNS)
    extraction = map_output({"entities": list(entities), "facts": found, "relations": list(relations)}, window,
                            rendered.redacted_refs)
    return Checked(window, rendered, key, extraction, verify_window(window, rendered, extraction))


def fact_of(window: Window, phrase: str, text: str, **fields: object) -> dict[str, object]:
    return l3_fact(window, phrase, text, **fields)


def two_facts(domain: str = "[business]") -> Checked:
    """两条过了规则的事实：X1 票据的面值 50 万、X1 票据下周到期。"""
    lines = ("我：X1 票据面值 50 万。", "desk-bot：X1 下周到期。")
    probe = item_of(lines, [], domain=domain)
    window = probe.window
    return item_of(lines, [
        fact_of(window, "X1 票据面值 50 万", "X1 票据面值 50 万", attribute="面值", value="50 万"),
        fact_of(window, "X1 下周到期", "X1 票据下周到期", certainty="vague"),
    ], domain=domain)


@pytest.fixture
def store(tmp_path: Path) -> ResultStore:
    with ResultStore(tmp_path / "l3") as opened:
        yield opened


def by_fact(table: dict[str, object], default: object = 0.95) -> Callable[[str, str], object]:
    """假的本机模型：按问的是哪条事实（【事实】那一行里有没有这个词）回。"""

    def answer(system: str, user: str) -> object:
        first = user.split("\n", 1)[0]
        return next((value for word, value in table.items() if word in first), default)

    return answer


def codes(item: Checked) -> list[list[str]]:
    assert item.check is not None
    return [[finding.as_text() for finding in fact.failures] for fact in item.check.facts]


# ---------- 问什么 ----------


def test_the_request_has_the_fact_its_fields_certainty_and_the_evidence() -> None:
    item = two_facts()
    (_, first, request), (_, second, other) = precheck_run.fact_requests([item], PATTERNS)
    head, said = request.text.split("\n【原话】\n", 1)
    assert head == "【事实】X1 票据面值 50 万 〔属性〕面值 〔值〕50 万（说定了）"
    assert other.text.startswith("【事实】X1 票据下周到期（含糊）\n")
    assert "★" in said and request.prompt_version == "f1" and request.kind == "fact"
    assert request.key("local", FAKE_LOCAL_NAME) != reljudge.judge_key("local", FAKE_LOCAL_NAME, request.text)  # 和 c1 的键分得开
    assert request.basis == tuple((proof.sentence_id, proof.packet_id, proof.revision) for proof in first.proofs)
    assert set(request.context) >= {sentence for sentence, _, _ in request.basis}


def test_markup_in_the_fact_is_escaped_and_only_passed_facts_are_asked() -> None:
    lines = ("我：X1 票据面值 50 万。",)
    window = item_of(lines, []).window
    item = item_of(lines, [
        fact_of(window, "X1 票据面值 50 万", "X1 票据〔面值〕50 万"),
        fact_of(window, "X1 票据面值 50 万", "X1 票据面值 90 万"),  # 数字对不上：G2 拦下，不问
    ])
    requests = precheck_run.fact_requests([item], PATTERNS)
    assert len(requests) == 1
    line = requests[0][2].text.split("\n", 1)[0]
    assert line == "【事实】X1 票据［面值］50 万（说定了）"


# ---------- 两档怎么判 ----------


def test_local_line_blocks_low_and_keeps_the_rest(store: ResultStore) -> None:
    item = two_facts()
    local = FakeLocal([by_fact({"面值": 0.05, "到期": 0.5})] * 2)
    result = precheck_run.run_fact_judge([item], LOCAL_FACTS, store, local_model=local, patterns=PATTERNS, options=OPTIONS)
    assert result.relations == 2 and result.local.asked == 2
    assert all(system == precheck.load_fact_prompt() for system, _ in local.calls)
    (applied,) = precheck_run.apply([item], store, LOCAL_FACTS, PATTERNS, strict=STRICT)
    assert codes(applied) == [["C:local_unsupported"], []]
    kept = applied.check.facts[1]  # type: ignore[union-attr]
    assert kept.judge is not None and kept.judge["by"] == "local" and precheck.judged_tier(kept.judge) == "local"
    assert applied.check.facts[0].first_rule == "C"  # type: ignore[union-attr]
    links = store.fact_judgment_links()
    assert len(links) == 2 and {row["fact"] for row in links} == {0, 1} and store.judgment_links() == []
    again = FakeLocal()
    precheck_run.run_fact_judge([item], LOCAL_FACTS, store, local_model=again, patterns=PATTERNS, options=OPTIONS)
    assert again.calls == []  # 存过的不再问


def test_luna_line_finance_without_a_local_answer_goes_to_the_owner(tmp_path: Path) -> None:
    """D22（规矩题 1 甲）：luna 线本机没答上来（回的不是“是 / 否”、说太长）的，财务投资的转人工，别的照 C 的 luna 线留下。"""
    hold = [f"C:{LOCAL_NO_ANSWER}"]
    for domain, expected in (("[investment]", [hold, hold]), ("[business]", [[], []])):
        item = two_facts(domain)
        local = FakeLocal([by_fact({"面值": "other", "到期": "http400"})] * 2)  # 一条回的不是“是 / 否”，一条说太长
        with ResultStore(tmp_path / domain.strip("[]")) as own:
            precheck_run.run_fact_judge([item], LOCAL_FACTS, own, local_model=local, patterns=PATTERNS, options=OPTIONS)
            (applied,) = precheck_run.apply([item], own, LOCAL_FACTS, PATTERNS, strict=STRICT)
        assert codes(applied) == expected
        if domain == "[investment]":
            assert precheck.fact_hold(applied.check.facts[0]) == LOCAL_NO_ANSWER  # type: ignore[union-attr]


def test_luna_line_finance_relation_without_a_local_answer_goes_to_the_owner(store: ResultStore) -> None:
    lines = ("我：X1 票据放在海港银行。",)
    item = item_of(lines, [], domain="[investment]", relations=[relation(NOTE, "托管于", BANK, ("T1", "X1 票据放在海港银行"))],
                   entities=[NOTE, BANK])
    spec = JudgeSpec(LOCAL, FAKE_LOCAL_NAME, 0.1)
    reljudge.run_judge([item], spec, store, local_model=FakeLocal(["other"]), patterns=PATTERNS, options=OPTIONS)
    (c_only,) = reljudge.apply_judgments([item], store, spec, PATTERNS)
    assert c_only.check.relations[0].passed  # type: ignore[union-attr]  # 判断 C 照 luna 线留下
    (applied,) = precheck_run.apply([c_only], store, LOCAL_FACTS, PATTERNS, strict=STRICT)
    assert [finding.as_text() for finding in applied.check.relations[0].failures] == [f"C:{LOCAL_NO_ANSWER}"]  # type: ignore[union-attr]
    assert precheck_run.summarize([applied])["relations_held"] == 1


def test_sol_line_asks_the_second_tier_for_the_middle(store: ResultStore) -> None:
    lines = ("我：X1 票据面值 50 万。", "desk-bot：X1 下周到期。", "我：X2 也是 50 万。")
    window = item_of(lines, []).window
    item = item_of(lines, [
        fact_of(window, "X1 票据面值 50 万", "X1 票据面值 50 万"),
        fact_of(window, "X1 下周到期", "X1 票据下周到期"),
        fact_of(window, "X2 也是 50 万", "X2 票据面值 50 万"),
    ])
    local = FakeLocal([by_fact({"X1 票据面值": 0.9, "到期": 0.5, "X2": 0.4})] * 3)
    llm = FakeModel([llm_answer({"到期": "能", "X2": "拿不准"})] * 2)
    result = precheck_run.run_fact_judge([item], CASCADE_FACTS, store, local_model=local, llm_model=llm, patterns=PATTERNS,
                                     options=OPTIONS)
    assert result.llm is not None and len(llm.calls) == 2
    assert all(system.startswith(precheck.load_fact_prompt()) for system, _ in llm.calls)
    (applied,) = precheck_run.apply([item], store, CASCADE_FACTS, PATTERNS, strict=STRICT)
    assert codes(applied) == [[], [], ["C:llm_unsure"]]
    assert [precheck.judged_tier(fact.judge) for fact in applied.check.facts[:2]] == ["local", "llm"]  # type: ignore[union-attr]
    summary = precheck_run.summarize([applied])
    assert (summary["kept"], summary["held"], summary["held_by_code"]) == (2, 1, {"llm_unsure": 1})


def test_unjudged_facts_hold_the_window_or_block_when_merging(store: ResultStore) -> None:
    item = two_facts()
    (waiting,) = precheck_run.apply([item], store, LOCAL_FACTS, PATTERNS, strict=STRICT)
    assert waiting.check is None and waiting.skipped == NO_JUDGE
    (blocked,) = precheck_run.apply([item], store, LOCAL_FACTS, PATTERNS, strict=STRICT, unjudged=precheck.BLOCK)
    assert codes(blocked) == [["C:not_judged"], ["C:not_judged"]]


def test_plan_counts_without_calling(store: ResultStore) -> None:
    item = two_facts()
    plan = precheck_run.plan_fact_judge([item], store, CASCADE_FACTS, PATTERNS)
    assert (plan["facts"], plan["local_to_call"], plan["llm_unknown"]) == (2, 2, 2)


# ---------- 发过去的原话：抬头写全日期（D184，只给事实） ----------
#
# 窗口文字（L3 看的）跟上一段同一天、同一时区的抬头只写“时:分”（render._time，省字）。判的时候只发证据前后各两句，
# 写着日期的那个抬头常常不在里面，sol 就说“原话看不出是哪天”（J5.3 第 3 步：这种 655 条里挡了 69%）。
# 事实那段话的第一个抬头、和这一段里上一个抬头不是同一天的抬头写全日期；关系那段话照旧（关系那一行不带日子）。


DATED_LINES = ("我：先说别的。", "desk-bot：好的。", "我：再说一件。", "desk-bot：收到。", "我：还有一件。", "desk-bot：明白。",
               "我：X1 票据放在海港银行。", "desk-bot：记下了。")


HEADING = re.compile(r"^\[[^\]]+\][^：\n]*：$", re.M)


def said_headings(text: str) -> list[str]:
    """发过去的那段话里【原话】以后的抬头。"""
    return HEADING.findall(text.split("\n【原话】\n", 1)[1])


def windowed(raw: str, groups: list[tuple[str, ...]], *, config: WindowConfig | None = None, at: int = 0) -> Checked:
    """一个包切出来的第 at 个窗口，每组原话抽一条事实（一句一条证据，事实的文字就是这几句连起来），过一遍 L4。"""
    packet = normalize(parse_packet(raw.encode("utf-8"), filename=file_name(raw)))
    window = (build_windows([packet], config=config) if config is not None else build_windows([packet]))[at]
    rendered = render_window(window, PATTERNS)
    found = [{**l3_fact(window, group[0], "，".join(group)),
              "evidence": [{"ref": ref_of(window, phrase), "quote": phrase} for phrase in group]} for group in groups]
    extraction = map_output({"entities": [], "facts": found, "relations": []}, window, rendered.redacted_refs)
    return Checked(window, rendered, "l3-key", extraction, verify_window(window, rendered, extraction))


def only_request(item: Checked) -> reljudge.JudgeRequest:
    requests = precheck_run.fact_requests([item], PATTERNS)
    assert len(requests) == 1, [codes(item)]
    return requests[0][2]


def test_the_first_heading_sent_carries_the_full_date() -> None:
    """证据那一句的抬头只写“时:分”，写日期的抬头在前后两句以外：发过去的第一个抬头补上那一天，后面同一天的照旧。"""
    window = item_of(DATED_LINES, []).window
    item = item_of(DATED_LINES, [fact_of(window, "X1 票据放在海港银行", "X1 票据放在海港银行")])
    request = only_request(item)
    assert "\n[10:34] 我：\nT5 还有一件。\n" in item.rendered.text  # L3 看的窗口文字照旧只写时分
    assert said_headings(request.text) == ["[2026-11-08 10:34 +08:00] 我：", "[10:35] desk-bot：", "[10:36] 我：",
                                           "[10:37] desk-bot："]


def test_a_date_heading_inside_the_earlier_talk_still_counts() -> None:
    """写日期的抬头在【上文】里（前一个窗口的末尾），【正文】第一句和它同一天：正文的抬头也补上日期。"""
    body = "## 原话 · 10:00–10:59\n" + "".join(f"- [10:{n:02d}] 我：第{n}句{'话' * 30}。\n" for n in range(30))
    config = WindowConfig(max_chars=300, context_chars=100, context_units=3)
    probe = windowed(build_packet(body=body), [], config=config, at=1)
    first = next(block for block in probe.window.blocks if not block.context)
    item = windowed(build_packet(body=body), [(first.lines[0].text,)], config=config, at=1)
    rows = item.rendered.text.split("\n")
    body_heading = rows[rows.index("【正文】") + 1]
    assert body_heading == f"[{first.said_at:%H:%M}] 我："  # 窗口文字里正文的抬头只写时分（日期在上文的抬头里）
    assert said_headings(only_request(item).text)[0] == f"[{first.said_at:%Y-%m-%d %H:%M} +08:00] 我："


def test_a_heading_after_a_skipped_day_change_carries_its_own_date() -> None:
    """两处证据隔得远、跨了一天：后一处的抬头只写“时:分”（写日期的那个隔在中间、没发过去），补上它自己那一天。"""
    day1 = ("桌子", "香蕉", "橘子", "葡萄", "西瓜", "草莓")
    day2 = ("铅笔", "钢笔", "毛笔", "蜡笔", "粉笔", "画笔")
    body = ("## 原话 · 2026-11-07 10:30–2026-11-08 09:05\n"
            + "".join(f"- [2026-11-07 10:{30 + n}] 我：说到{word}。\n" for n, word in enumerate(day1))
            + "".join(f"- [09:0{n}] desk-bot：说到{word}。\n" for n, word in enumerate(day2)))
    item = windowed(build_packet(body=body, covers_from="2026-11-07T00:00:00+08:00"), [("说到香蕉", "说到粉笔")])
    assert "\n[09:02] desk-bot：\n" in item.rendered.text
    headings = said_headings(only_request(item).text)
    assert headings[0] == "[2026-11-07 10:30 +08:00] 我："  # 本来就写全
    assert "[2026-11-08 09:02 +08:00] desk-bot：" in headings and "[09:02] desk-bot：" not in headings
    assert "[09:03] desk-bot：" in headings  # 同一天接着的照旧


def test_a_later_mail_on_the_same_day_gets_its_date_and_its_own_zone() -> None:
    """邮件的抬头一样补；邮件保留原来的时区，补的是它自己的时区。"""
    first = mail_section("<a@x>", "<a@x>", "2026-11-03T09:12:00+07:00", "  第一封说到桌子。\n  第一封说到香蕉。\n")
    second = mail_section("<b@x>", "<a@x>", "2026-11-03T09:40:00+07:00",
                          "  第二封说到铅笔。\n  第二封说到钢笔。\n  第二封说到毛笔。\n  第二封说到蜡笔。\n", subject="Re: 报价")
    item = windowed(build_mail_packet(sections=first + second), [("第二封说到蜡笔",)])
    assert re.search(r"^\[09:40\] 邮件，发件人 ", item.rendered.text, re.M)
    assert said_headings(only_request(item).text)[0].startswith("[2026-11-03 09:40 +07:00] 邮件，发件人 ")


def test_an_attachment_heading_gets_the_date_too() -> None:
    """附件的抬头（谁发的哪个附件）一样补。"""
    item = windowed(FILE_PACKET, [("违约金按 5% 算",)])
    assert "\n[10:31] 我 发的附件 合同.txt（外部内容）：\n" in item.rendered.text
    first = said_headings(only_request(item).text)[0]
    assert re.fullmatch(r"\[\d{4}-\d{2}-\d{2} 10:31 [+-]\d{2}:\d{2}\] 我 发的附件 合同\.txt（外部内容）：", first)


def test_a_full_first_heading_sends_exactly_the_same_text() -> None:
    """第一个抬头本来就写全、中间没换日子的：发过去的话一个字不变（存下的判定照用，键不变）。"""
    lines = ("我：X1 票据放在海港银行。", "desk-bot：好的。", "我：明白。")
    window = item_of(lines, []).window
    request = only_request(item_of(lines, [fact_of(window, "X1 票据放在海港银行", "X1 票据放在海港银行")]))
    assert request.text == (
        "【事实】X1 票据放在海港银行（说定了）\n【原话】\n来源 desk-bot，对话。“我”是记忆的主人，desk-bot 是这个包的 Bot，"
        "标着“别人”的是群里的人或者别的 Bot。\n[2026-11-08 10:30 +08:00] 我：\n★T1 X1 票据放在海港银行。\n[10:31] desk-bot：\n"
        "T2 好的。\n[10:32] 我：\nT3 明白。\n"
    )


def test_relation_requests_are_sent_exactly_as_before() -> None:
    """只给事实补：关系那一行不带日子，判断 C 发过去的话和改以前一字不差（键不变，不用重判）。"""
    window = item_of(DATED_LINES, []).window
    proof = (ref_of(window, "X1 票据放在海港银行"), "X1 票据放在海港银行")
    item = item_of(DATED_LINES, [fact_of(window, "X1 票据放在海港银行", "X1 票据放在海港银行")],
                   relations=[relation(NOTE, "托管于", BANK, proof)], entities=[NOTE, BANK])
    (_, _, request), = reljudge.judge_requests([item], PATTERNS)
    assert request.text == (
        "【关系】X1 票据 —托管于→ 海港银行（状态：生效）\n【原话】\n来源 desk-bot，对话。“我”是记忆的主人，desk-bot 是这个包的 Bot，"
        "标着“别人”的是群里的人或者别的 Bot。\n[10:34] 我：\nT5 还有一件。\n[10:35] desk-bot：\nT6 明白。\n[10:36] 我：\n"
        "★T7 X1 票据放在海港银行。\n[10:37] desk-bot：\nT8 记下了。\n"
    )
    assert said_headings(only_request(item).text)[0] == "[2026-11-08 10:34 +08:00] 我："  # 同一个窗口，事实那段话补了
