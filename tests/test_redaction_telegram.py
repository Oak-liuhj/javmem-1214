"""Telegram 机器人令牌（D276）：机器人编号 6 位以上数字、冒号、AA 开头一共 35 个字母数字或 _、-，整段换成 [已隐去:令牌]。

挨着中文、标点、引号，接口地址里挨着 bot 的也认得；时间、编号这种“数字:字母”的普通写法不算。
令牌都是编的，拼起来写，源文件里不出现一整串像令牌的字。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from helpers import SOURCES_YAML, World, build_packet, file_name
from test_convert12 import one_package, run, said

from javmem.application.extraction.render import render_window
from javmem.domain.extraction.normalize import normalize
from javmem.domain.extraction.window import build_windows
from javmem.domain.governance.redaction import default_patterns, redact, scan_types
from javmem.domain.intake.packet import parse_packet
from javmem.domain.intake.sources import load_registry

PATTERNS = default_patterns()
HIDDEN = "[已隐去:令牌]"

BOT_ID = "582173064"  # 9 位。编号本身不是秘密，整串写；令牌是编号和后面那一串拼起来的
BOT_ID_5 = "69305"
BOT_ID_6 = "830517"
BOT_ID_7 = "6104839"
BOT_ID_8 = "36905172"
BOT_ID_10 = "7403192586"
BOT_ID_11 = "17403192586"
BOT_ID_12 = "290364817520"
TAIL = "Fq7" + "vN2_kR" + "8xWm-Lp3" + "Zt0bYc" + "4HsJ9" + "dQe1G"  # AA 后面的 33 个，带 _ 和 -
TAIL_2 = "Rb3" + "Jk9-Ws" + "2Pn_Hx6Q" + "Tz8mVc" + "1Ld4F" + "gYo7E"
TAIL_SK = "Kd2" + "Xw7Tq0" + "_sk-" + "Pz5Lm8Rb3Vc6Nh1Jy4Wg"  # 中间有一段像 sk- 密钥
TAIL_AKIA = "m4" + "Rt9Wx1" + "-AKIA" + "Q7Z3K9P2B6X4M8D5" + "qw2e"  # 中间有一段像 AWS 的密钥编号


def token(bot_id: str = BOT_ID, tail: str = TAIL, *, colon: str = ":", head: str = "AA") -> str:
    return bot_id + colon + head + tail


TOKEN = token()
TOKEN_2 = token(BOT_ID_10, TAIL_2)


def test_the_made_up_tokens_have_the_real_shape() -> None:
    assert [len(tail) for tail in (TAIL, TAIL_2, TAIL_SK, TAIL_AKIA)] == [33] * 4
    ids = (BOT_ID_5, BOT_ID_6, BOT_ID_7, BOT_ID_8, BOT_ID, BOT_ID_10, BOT_ID_11, BOT_ID_12)
    assert [len(bot_id) for bot_id in ids] == [5, 6, 7, 8, 9, 10, 11, 12]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("", ""),
        ("机器人", "停用了"),
        ("（", "）"),
        ("“", "”"),
        ("「", "」"),
        ('"', '"'),
        ("'", "'"),
        ("`", "`"),
        ("(", ")"),
        ("<", ">"),
        ("", "，换掉"),
        ("", "。"),
        ("", "."),
        ("", "!"),
        ("\n", "\n"),
        ("https://api.telegram.org/bot", "/getMe"),  # 接口地址里前面挨着 bot
        ("TG_BOT_TOKEN=", ""),
        ('{"bot_token": "', '"}'),
        ("令牌：", ""),
        ("bot token is ", ""),
    ],
)
def test_the_token_is_hidden_whole_whatever_is_around_it(before: str, after: str) -> None:
    text = before + TOKEN + after
    assert scan_types(text, PATTERNS) == ["令牌"]
    assert redact(text, PATTERNS) == (before + HIDDEN + after, {"令牌": 1})


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("_", "_"),  # Markdown 斜体
        ("", "-backup"),
        ("", "ok"),
        ("", "x"),  # 一共 36 个了，前 35 个照样是令牌
        ("", "9"),
        ("bot", "-/x"),
        ("Bearer ", "XYZ"),
        ("token: ", "-x"),
    ],
)
def test_what_follows_the_35_is_kept_and_the_token_is_still_hidden(before: str, after: str) -> None:
    """冒号后面正好 35 个，结尾是定的：后面紧挨着的 _、-、字母、数字原样留下，令牌照样换掉（m35 中等 1）。"""
    text = before + TOKEN + after
    assert scan_types(text, PATTERNS) == ["令牌"]
    assert redact(text, PATTERNS) == (before + HIDDEN + after, {"令牌": 1})


@pytest.mark.parametrize(
    "secret",
    [
        token(BOT_ID_6),
        token(BOT_ID_7),
        token(BOT_ID_8),
        TOKEN_2,
        token(BOT_ID_11),
        token(BOT_ID_12),
        token(colon="："),
        token(colon="%3A"),
        token(colon="%3a"),
        token(tail="_" * 16 + "-" * 17),
    ],
    ids=[
        "6 位编号", "7 位编号", "8 位编号", "10 位编号", "11 位编号", "12 位编号",
        "中文冒号", "URL 编码的冒号", "URL 编码的冒号小写", "全是 _ 和 -",
    ],
)
def test_other_bot_id_lengths_and_the_chinese_colon(secret: str) -> None:
    """编号 6 位以上都算，前面连着的整串数字都是编号（D276 审阅低 1：早年的老机器人编号只有 7 位以内）。"""
    assert redact("新机器人：" + secret + "。", PATTERNS) == ("新机器人：" + HIDDEN + "。", {"令牌": 1})


def test_a_url_encoded_address_is_hidden_too() -> None:
    """整个接口地址 URL 编码过的，冒号写成 %3A（D276 审阅低 3）。"""
    head, tail = "https%3A%2F%2Fapi.telegram.org%2Fbot", "%2FgetMe"
    text = head + token(colon="%3A") + tail
    assert scan_types(text, PATTERNS) == ["令牌"]
    assert redact(text, PATTERNS) == (head + HIDDEN + tail, {"令牌": 1})


def test_two_tokens_count_twice() -> None:
    assert redact(TOKEN + " 和 " + TOKEN_2, PATTERNS) == (HIDDEN + " 和 " + HIDDEN, {"令牌": 2})


@pytest.mark.parametrize(
    "text",
    ["1" * 200_000 + ":AA", "1" * 200_000 + ":AA" + "x" * 20, (BOT_ID + ":" + "A" * 40 + " ") * 20_000],
    ids=["一长串数字", "一长串数字后面差几个", "很多个像令牌的"],
)
def test_long_runs_of_digits_take_linear_time(text: str) -> None:
    """编号不设上限以后，要从一串数字的开头认起，不然一长串数字会平方级地回溯。"""
    started = time.perf_counter()
    redact(text, PATTERNS)
    scan_types(text, PATTERNS)
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize(
    "text",
    [
        "彩排挪到 19:45",
        "2026-12-04 09:30:00",
        "16:9 的屏",
        "比分 3:2",
        "工单 " + BOT_ID_10 + ":待处理",
        BOT_ID + ":AA",
        BOT_ID + ": AA" + TAIL,  # 冒号后面隔着空格
        token(colon="%2F"),  # URL 编码的是斜杠，不是冒号
        token(head="aa"),  # AA 分大小写
        token(head="Aa"),
        token(head="AB"),
        token(BOT_ID_5),  # 编号只有 5 位
        token(tail=TAIL[:-1]),  # 一共 34 个
        token(tail=TAIL[:10] + "." + TAIL[11:]),  # 中间夹着点
        token(tail=TAIL[:10] + "+" + TAIL[11:]),
    ],
)
def test_ordinary_number_colon_letters_are_left_alone(text: str) -> None:
    assert scan_types(text, PATTERNS) == []
    assert redact(text, PATTERNS) == (text, {})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("验证码 " + token(BOT_ID_8), "验证码 " + HIDDEN),  # 验证码那一条会先把 8 位编号当成码，令牌整个露出来
        (token(tail=TAIL_SK), HIDDEN),
        (token(tail=TAIL_AKIA), HIDDEN),
    ],
    ids=["验证码", "sk-", "AKIA"],
)
def test_other_patterns_cannot_bite_off_a_piece_first(text: str, expected: str) -> None:
    """别的几条先换掉令牌的一截，剩下的就认不出来了，所以这一条排在整张表最前面。"""
    assert redact(text, PATTERNS) == (expected, {"令牌": 1})


# ---------- 用这张表的几处：收件巡检、发给模型以前、Bot 对话的转换 ----------


def test_intake_warns_with_the_type_only(world: World) -> None:
    body = "## 原话\n- [10:30] 我：新机器人用 " + TOKEN + " 登录。\n"
    world.drop("inbox/desk-bot", build_packet(body=body))
    assert world.intake().count("accepted") == 1
    rows = world.rows("SELECT kind, detail FROM patrol_warnings")
    assert [(row["kind"], row["detail"]) for row in rows] == [("redaction_hit", "令牌")]
    dump = json.dumps([dict(row) for row in world.rows("SELECT * FROM patrol_warnings")], ensure_ascii=False)
    assert TAIL not in dump and BOT_ID not in dump


def test_render_hides_the_token_before_it_is_sent() -> None:
    raw = build_packet(body="## 原话 · 10:30–10:31\n- [10:30] 我：新机器人用 " + TOKEN + " 登录。\n")
    window = build_windows([normalize(parse_packet(raw.encode("utf-8"), filename=file_name(raw)))])[0]
    rendered = render_window(window, PATTERNS)
    assert TAIL not in rendered.text and BOT_ID not in rendered.text
    assert "新机器人用 " + HIDDEN + " 登录。" in rendered.text
    assert rendered.redactions == {"令牌": 1}


def test_convert12_hides_the_token_in_a_bot_conversation(tmp_path: Path) -> None:
    sources = tmp_path / "sources.yaml"
    sources.write_text(SOURCES_YAML, encoding="utf-8")
    source = one_package(tmp_path, [said("新机器人用 " + TOKEN + " 登录。", record_id="r1")])
    report = run(source, tmp_path / "out", load_registry(sources))
    texts = [path.read_text(encoding="utf-8") for path in sorted((tmp_path / "out").rglob("*.md"))]
    assert texts and not any(TAIL in text or BOT_ID in text for text in texts)
    assert any("新机器人用 " + HIDDEN + " 登录。" in text for text in texts)
    assert [package.redactions for package in report.packages] == [{"令牌": 1}]
