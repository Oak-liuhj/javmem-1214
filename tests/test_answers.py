"""D83（J4.6 第 2 段）：编号、问话里的编号、主人的回答照死规矩认。只测纯函数，例子都是编的。"""

from __future__ import annotations

import pytest

from javmem.domain.governance import answers
from javmem.domain.governance.answers import (
    DROP,
    KEEP_BOTH,
    KEEP_FROZEN,
    KEEP_HIDDEN,
    KEEP_NEW,
    code_of,
    find_code,
    interpret,
)


def test_the_code_follows_the_content_not_the_row() -> None:
    claims = {"frozen": "R1111111111111111", "new": "R2222222222222222"}
    code = code_of("frozen_conflict", claims)
    assert code.startswith("Q") and len(code) == 7 and code[1:] == code[1:].upper()
    assert code_of("frozen_conflict", dict(reversed(list(claims.items())))) == code  # 先后不算
    assert code_of("frozen_conflict", {**claims, "new": "R3333333333333333"}) != code
    assert code_of("same_time", {"reason": "same_time", "relations": ["R1", "R2"]}) != code


def test_a_fingerprint_wins_over_the_sentence_position() -> None:
    held = {"item": "relation", "reason": "correction", "key": "k", "packet": "p", "fingerprint": "f", "sentence": "p#1.2.1"}
    assert code_of("correction", held) == code_of("correction", {**held, "sentence": "p#1.5.1", "relation": "R9", "claim": "c"})


def test_the_judge_reason_is_not_in_the_code() -> None:
    """第 2 段审阅第 13 条：判断 C 拿不准的原因重建时可能变（llm_failed → llm_unsure），编号不跟着变。"""
    held = {"key": "k", "packet": "p", "fingerprint": "f", "sentence": "p#1.2.1"}
    assert code_of("manual_review", {**held, "reason": "C:llm_failed"}) == code_of("manual_review", {**held, "reason": "C:llm_unsure"})


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("按老周改吗？（待确认 Q3F9A1C）", "Q3F9A1C"),
        ("按老周改吗？(待确认:q3f9a1c)", "Q3F9A1C"),
        ("按老周改吗？（待确认：Q3F9A1C）", "Q3F9A1C"),
        ("按老周改吗？", None),
        ("（待确认 Q3F9A1C）还有（待确认 Q000001）", None),  # 写了两个：看不出问的是哪一条
        ("（待确认 Q3F9A1）", None),
    ],
)
def test_finding_the_code_in_a_question(text: str, code: str | None) -> None:
    assert find_code(text) == code


@pytest.mark.parametrize(
    ("text", "decision"),
    [
        ("是冉北辰。", KEEP_NEW),
        ("对，改吧。", KEEP_NEW),
        ("改吧", KEEP_NEW),
        ("用新的", KEEP_NEW),
        ("不用，留原来的。", KEEP_FROZEN),
        ("还是苗一帆。", KEEP_FROZEN),
        ("不用", KEEP_FROZEN),
        ("两个都对，他俩一起排。", KEEP_BOTH),
        ("这个回头再说。", None),
        ("不知道", None),
        ("嗯？", None),
        ("苗一帆和冉北辰我再想想", None),
        ("别改吧", KEEP_FROZEN),  # “改吧”前面有“别”：不算改，“别改”是留原来的
        ("今天天气不错", None),
        ("是冉北辰，不是苗一帆。", KEEP_NEW),  # “不是”后面的名字不算
    ],
)
def test_answers_to_a_frozen_conflict(text: str, decision: str | None) -> None:
    assert interpret("frozen_conflict", text, new_names=["冉北辰"], old_names=["苗一帆"]) == decision


# 外部内容说的和主人说的对不上，Bot 问“要不要照来信改？”（D322）：照平常的说法答，认得出是照改还是不改（复核低5）
@pytest.mark.parametrize(
    ("text", "decision"),
    [
        *((text, KEEP_NEW) for text in (
            "照邮件改。", "按邮件改吧。", "照来信改。", "就照邮件的改", "以邮件为准。", "以来信为准", "按邮件说的改", "邮件是对的。", "邮件说得对", "邮件没错，改。",
            "那就按邮件的。", "听他们的。", "改成邮件里的。", "用邮件里的", "邮件没说错", "要。", "要改", "对，以邮件为准。", "照他们说的改", "我记错了，照邮件改。",
            "按信上的来", "请照邮件改一下", "是邮件说的对")),
        *((text, KEEP_FROZEN) for text in (
            "邮件说错了。", "邮件写错了，不改。", "来信不对。", "邮件搞错了", "他们搞错了。", "对方说错了", "邮件是错的", "别照邮件改。", "不用照邮件改", "不用管邮件。",
            "以我说的为准。", "按我说的来", "听我的。", "我说的对。", "按原来的。", "照原计划。", "维持原样", "别听他们的", "邮件不准", "邮件说错日子了")),
        *((text, None) for text in (
            "可能邮件说错了。", "邮件说错了没？", "是不是邮件说错了", "我说错了。", "不以邮件为准", "上次就是照邮件改的。", "我当时就是按邮件说的。", "邮件说的对方改了。",
            "照我说的改。", "邮件对不对", "邮件错不了", "好像是照邮件改", "先看看邮件。", "邮件我没看。", "邮件说的对不上", "不按我说的", "你说的对不对", "谁说照邮件改了。", "应该是邮件说错了。", "货代的邮件和王总的信说错了。",
            "按邮件改的话你再看看")),
    ],
)
def test_answers_about_what_a_mail_said(text: str, decision: str | None) -> None:
    assert interpret("frozen_conflict", text, new_names=["12-09"], old_names=["12-03"], outer=True) == decision


@pytest.mark.parametrize("text", ["可能是 12-09。", "估计不用改。", "好像是 12-03", "搞不好要照来信改"])
def test_not_being_sure_is_not_an_answer(text: str) -> None:
    assert interpret("frozen_conflict", text, new_names=["12-09"], old_names=["12-03"], outer=True) is None


@pytest.mark.parametrize("text", ["按我说的来。", "以我说的为准。", "照邮件改。", "邮件说错了。", "我说的对。"])
def test_whose_words_they_are_matters(text: str) -> None:
    """冻结着的原值和主人自己后来说的对不上，问“要不要照新说的改”：“按我说的”多半是说新的，和邮件没关系的也不该认这几样，不定。"""
    assert interpret("frozen_conflict", text, new_names=["12-09"], old_names=["12-03"]) is None
    assert interpret("soft_change", text, change="D") is None


# 问的是同一条停没停、结束没结束：同一句“没停”，看邮件说的是哪一边。(回答, 主人说在做邮件说先停了, 反过来)
LOOKS = [("没停。", KEEP_FROZEN, KEEP_NEW), ("没停，还在做。", KEEP_FROZEN, KEEP_NEW), ("停了。", KEEP_NEW, KEEP_FROZEN), ("先停吧。", KEEP_NEW, KEEP_FROZEN),
         ("对，暂停了", KEEP_NEW, KEEP_FROZEN), ("不用改，没停", KEEP_FROZEN, None), ("还在吗？", None, None), ("可能停了。", None, None),
         ("还停着呢。", None, None), ("还停着。", KEEP_NEW, KEEP_FROZEN), ("恢复了。", KEEP_FROZEN, KEEP_NEW)]
# (回答, 主人说在邮件说转走了、离开了, 反过来：主人说转走了邮件又当它还在)
PLACES = [("还在。", KEEP_FROZEN, KEEP_NEW), ("没转走。", KEEP_FROZEN, KEEP_NEW), ("早就转走了。", KEEP_NEW, KEEP_FROZEN), ("已经离职了", KEEP_NEW, KEEP_FROZEN),
          ("又回来了。", KEEP_FROZEN, KEEP_NEW), ("他早走了", KEEP_NEW, KEEP_FROZEN), ("不在了。", KEEP_NEW, KEEP_FROZEN), ("下个月就不在那边了。", None, None),
          ("走了个流程。", None, None), ("没停。", None, None), ("不用改，还在。", KEEP_FROZEN, None), ("没离开，改吧", None, KEEP_NEW),
          ("李知远还在海港银行。", KEEP_FROZEN, KEEP_NEW), ("他还在那边", KEEP_FROZEN, KEEP_NEW), ("还在东岸证券。", None, None), ("从东岸转走了。", None, None),
          ("李知远上周从海港银行离职了。", KEEP_NEW, KEEP_FROZEN), ("还在办手续。", None, None), ("没走流程呢。", None, None), ("邮件还在吗", None, None)]


@pytest.mark.parametrize(("text", "held", "resumed"), LOOKS, ids=[one[0] for one in LOOKS])
def test_whether_it_is_on_hold(text: str, held: str | None, resumed: str | None) -> None:
    assert interpret("frozen_conflict", text, new_state="paused", old_state="active") == held
    assert interpret("frozen_conflict", text, new_state="active", old_state="paused") == resumed


@pytest.mark.parametrize(("text", "gone", "back"), PLACES, ids=[one[0] for one in PLACES])
def test_whether_it_is_over(text: str, gone: str | None, back: str | None) -> None:
    mine = ["李知远", "海港银行"]
    assert interpret("frozen_conflict", text, new_state="ended", old_state="active", own_names=mine) == gone
    assert interpret("frozen_conflict", text, new_state="active", old_state="ended", own_names=mine) == back


# 说得不干脆的（“先停一下”“可能改到哪天”），问的是“这句话是不是要改”。(回答, 那一句说先停, 说结束了, 说换成别的)
SOFT_ANSWERS = [("不用改。", "A", "A", "A"), ("不用。", "A", "A", "A"), ("邮件说错了。", "A", "A", "A"), ("留原来的", "A", "A", "A"),
                ("照邮件改。", "B", "C", "D"), ("改吧", "B", "C", "D"), ("要改。", "B", "C", "D"), ("先停着", "B", "B", "B"), ("以邮件为准", "B", "C", "D"), ("没停，还在做。", "A", "A", None),
                ("停了。", "B", None, None), ("转走了。", None, "C", None), ("没转走，还在", None, "A", None), ("先停吧", "B", "B", "B"),
                ("先不停。", None, None, None), ("可能停了", None, None, None), ("对。", None, None, None), ("下个月就不在那了", None, None, None),
                ("照旧，没停", "A", "A", "A"), ("不用改，先停", None, None, None)]


@pytest.mark.parametrize(("text", "paused", "ended", "other"), SOFT_ANSWERS, ids=[one[0] for one in SOFT_ANSWERS])
def test_answers_to_a_line_that_was_not_so_firm(text: str, paused: str | None, ended: str | None, other: str | None) -> None:
    assert interpret("soft_change", text, new_state="paused", old_state="active", change="B", outer=True) == paused
    assert interpret("soft_change", text, new_state="ended", old_state="active", change="C", outer=True) == ended
    assert interpret("soft_change", text, new_state="active", change="D", outer=True) == other


def test_the_same_words_mean_nothing_when_the_question_is_about_something_else() -> None:
    """问的是在哪一家、哪一天的（两边不差在状态）：“没停”“还在”说不上是哪一边，不定。"""
    for text in ("没停。", "还在。", "转走了。", "停了。"):
        assert interpret("frozen_conflict", text, new_names=["东岸证券"], old_names=["海港银行"]) is None
        assert interpret("frozen_conflict", text, new_state="active", old_state="active") is None


# 第 2 段审阅第 1 条：否定、条件句、顺口提到的名字不能认成确定的决定。(种类, 回答, 能接受的)：认不出 None，或者意思对的那个
MISREADS = [
    ("frozen_conflict", "不是阚星野。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "不，阚星野不对。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "对，改吧，宓春生早就调走了。", {None, KEEP_NEW}),
    ("frozen_conflict", "两个都不对。", {None}),
    ("frozen_conflict", "不要用新的。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "改吧，都是阚星野在管。", {None, KEEP_NEW}),
    ("frozen_conflict", "别按你说的改。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "要是不对就改。", {None}),
    ("frozen_conflict", "阚星野早就不管了。", {None, KEEP_FROZEN}),
    ("correction", "别照你说的改。", {None, KEEP_HIDDEN}),
    ("correction", "不按新的。", {None, KEEP_HIDDEN}),
    ("manual_review", "确实没有。", {None, DROP}),
    ("evidence_withdrawn", "别删掉。", {None, KEEP_FROZEN}),
    ("evidence_withdrawn", "不用删了。", {None, KEEP_FROZEN, KEEP_HIDDEN}),
    ("evidence_withdrawn", "不用留着。", {None, DROP}),
    ("soft_change", "不取消。", {None, "A"}),
    ("soft_change", "不继续了。", {None, "C"}),
    ("soft_change", "不用暂停。", {None, "A"}),
    ("soft_change", "不要交给阚星野。", {None}),
    ("ambiguous_entity", "不是两个人，是同一个。", {None}),
    ("same_time", "两个都不对。", {None}),
    # 复审第 N1 条：否定跟在词后面、双重否定、“一起”“都要”“都是”、否定在 4 个字以外
    ("frozen_conflict", "原来那个不对。", {None, KEEP_NEW}),
    ("frozen_conflict", "新的那个不对。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "按你说的不行。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "用新的不好。", {None, KEEP_FROZEN}),
    ("frozen_conflict", "还是原来的不行。", {None, KEEP_NEW}),
    ("frozen_conflict", "照旧不行。", {None, KEEP_NEW}),
    ("correction", "新的那个不对。", {None, KEEP_HIDDEN}),
    ("correction", "改过来不对。", {None, KEEP_HIDDEN}),
    ("soft_change", "继续不了。", {None, "C"}),
    ("soft_change", "取消不了。", {None, "A"}),
    ("frozen_conflict", "不改不行。", {None, KEEP_NEW}),
    ("correction", "不改不行。", {None, KEEP_NEW}),
    ("same_time", "都是海港银行的。", {None}),
    ("frozen_conflict", "一起改了吧。", {None, KEEP_NEW}),
    ("frozen_conflict", "都要改。", {None, KEEP_NEW}),
    ("frozen_conflict", "不用这么快就改。", {None}),
]


@pytest.mark.parametrize(("kind", "text", "ok"), MISREADS, ids=[f"{kind}:{text}" for kind, text, _ in MISREADS])
def test_opposite_answers_are_not_misread(kind: str, text: str, ok: set) -> None:
    assert interpret(kind, text, new_names=["阚星野"], old_names=["宓春生"]) in ok


@pytest.mark.parametrize(
    ("kind", "text", "decision"),
    [("correction", "不是这个意思。", KEEP_HIDDEN), ("manual_review", "没有这回事。", DROP)],
)
def test_phrases_from_the_design_table_are_recognised(kind: str, text: str, decision: str) -> None:
    assert interpret(kind, text) == decision


@pytest.mark.parametrize(
    ("text", "decision"),
    [
        ("还在，两边都在做。", KEEP_HIDDEN),
        ("不用改，那边也在。", KEEP_HIDDEN),
        ("改吧，那边早走了。", KEEP_NEW),
        ("已经不在了。", KEEP_NEW),
        ("对。", None),  # 问法是“还算不算”还是“要不要结束”分不清：不定
        ("他还在吗？", None),
    ],
)
def test_answers_about_the_other_one(text: str, decision: str | None) -> None:
    """只说了新的那一条时问旧的（correction_other）：还在、还算是不改；不在了、走了、改吧是结束旧的。光说“对”“不”的不定。"""
    assert interpret("correction_other", text) == decision


@pytest.mark.parametrize("text", ["换了个岗位而已。", "试用期结束了，转正了。", "换了领导。", "走了个流程，人还是那边的。",
                                  "合同到期了，续签了。", "他人不在那，出差了。"])
def test_job_answers_that_do_not_end_the_old_job(text: str) -> None:
    """审阅第 4 条、复审第 4 条：岗位、试用期、领导、流程这些“换了”“结束”“走了”，续签了、出差了，都不是人离开了那一家：
    不能认成结束旧的。"""
    assert interpret("correction_other", text) in (None, KEEP_HIDDEN)


@pytest.mark.parametrize("text", ["做完这个月就结束。", "下个月就不在那边了。", "月底离职了。"])
def test_job_answers_about_a_later_day_are_not_taken(text: str) -> None:
    """复审第 4 条：说的是以后才走（这个月、下个月、月底）：照“那一句的时候结束”会提前，不定。"""
    assert interpret("correction_other", text) is None


@pytest.mark.parametrize(
    ("kind", "text", "decision"),
    [
        ("correction", "对，改吧。", KEEP_NEW),
        ("correction", "是的", KEEP_NEW),
        ("correction", "不用", KEEP_HIDDEN),
        ("correction", "别改，原来的对", KEEP_HIDDEN),
        ("correction", "回头再说", None),
        ("correction_unmatched", "对", KEEP_NEW),
        ("correction_unmatched", "不是", KEEP_HIDDEN),
        ("manual_review", "对，有这回事", KEEP_NEW),
        ("manual_review", "没这回事", DROP),
        ("evidence_withdrawn", "留着吧", KEEP_FROZEN),
        ("evidence_withdrawn", "删掉", DROP),
        ("evidence_withdrawn", "先搁着", KEEP_HIDDEN),
        ("ambiguous_entity", "不是同一个人", KEEP_BOTH),
        ("ambiguous_entity", "是同一个", None),  # 合并照旧用合并工具
        ("same_time", "两个都对", KEEP_BOTH),
        ("same_time", "是前一个", None),
        ("soft_change", "先停，等报价出来", "B"),
        ("soft_change", "不做了", "C"),
        ("soft_change", "改成交给程序", "D"),  # “改成”“交给”都是 D：只算一种
        ("soft_change", "照旧", "A"),
        ("soft_change", "还没定", "E"),
        ("witness_mismatch", "对", None),  # 这一种还不能在对话里答
    ],
)
def test_answers_to_other_kinds(kind: str, text: str, decision: str | None) -> None:
    assert interpret(kind, text) == decision


def test_rules_have_a_version() -> None:
    assert answers.RULES_VERSION.startswith("answers-")


# ---------- 哪一句算回答 ----------

ASKED = "按冉北辰改吗？（待确认 Q3F9A1C）"


def said(role: str, minute: int, *texts: str, quoted: tuple[str, ...] = ()) -> answers.Said:
    parts = tuple((f"p#1.{minute}.{number}", text) for number, text in enumerate(texts, 1))
    return answers.Said(role, minute * 60, parts, tuple((f"p#1.{minute}.q{number}", text) for number, text in enumerate(quoted, 1)))


def test_the_owners_first_message_after_the_question_answers_it() -> None:
    messages = [said("bot", 0, "锦屏仓的盘点记着是苗一帆负责。", ASKED), said("other", 1, "我也不清楚"), said("owner", 2, "改吧。")]
    assert answers.question_for(messages, 2) == answers.Asked("p#1.0.2", "Q3F9A1C", "next", ("p#1.0.1", "p#1.0.2"))


@pytest.mark.parametrize(
    ("messages", "why"),
    [
        ([said("bot", 0, ASKED), said("owner", 1, "嗯"), said("owner", 2, "改吧。")], "不是问完以后的第一条"),
        ([said("bot", 0, ASKED), said("owner", 31, "改吧。")], "隔了 30 分钟以上"),
        ([said("bot", 0, "（待确认 Q3F9A1C）还有（待确认 Q000001）"), said("owner", 1, "改吧。")], "一句问了两条"),
        ([said("bot", 0, ASKED), said("bot", 1, "另外这一条呢？（待确认 Q000001）"), said("other", 2, "改吧。")], "别人答的"),
    ],
)
def test_not_an_answer(messages: list[answers.Said], why: str) -> None:
    assert answers.question_for(messages, len(messages) - 1) is None, why


def test_a_question_in_between_takes_the_answer() -> None:
    messages = [said("bot", 0, ASKED), said("bot", 1, "另外这一条呢？（待确认 Q000001）"), said("owner", 2, "改吧。")]
    assert answers.question_for(messages, 2) == answers.Asked("p#1.1.1", "Q000001", "next", ("p#1.1.1",))


def test_a_quoted_question_counts_any_time_later() -> None:
    messages = [said("owner", 3000, "是冉北辰。", quoted=(ASKED,))]
    assert answers.question_for(messages, 0) == answers.Asked("p#1.3000.q1", "Q3F9A1C", "quoted", ("p#1.3000.q1",))


def test_reaching_the_start_asks_for_the_packet_before() -> None:
    assert answers.question_for([said("other", 0, "早"), said("owner", 1, "改吧。")], 1) == answers.EARLIER
