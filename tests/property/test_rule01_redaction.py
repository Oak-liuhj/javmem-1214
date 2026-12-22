"""规1（属性测试）：a 任何写法的密码、密钥、令牌、验证码，打码以后整串都不留（不留半截）；b 普通话、技术名词不误伤，打过的再打一遍不变；
c 打码的时间随长度成直线。

照打码规则写明了要认的几种说法随机拼：关键词（密码、口令、password、密钥、api key、client_secret、令牌、token、验证码、OTP……）
× 连接（是、就是、为、冒号、等号、也是、还是、现在是、is、空格）× 引号（没有、中英文的）× 值（英文字母加数字），JSON 写法
（"password": "…"），验证码（字母加数字、纯数字、只有辅音的大写字母），不带关键词的几种（sk-、AKIA、ghp_、xoxb-、eyJ… 三段、
Telegram 机器人令牌，冒号写成全角或者 %3A），前后随机挨着中文、引号、标点、下划线、bot。对照：

- a：打完的文字里没有值的任何 6 个字一段，打码规则再扫也扫不出东西，占位 [已隐去:…] 在；
- b：只用普通词（含 SHA256、base64、HTTPS、版本号、年份、金额、“用密码还是 Face ID 登录”这类）拼的话一字不动；打过一遍的再打一遍不变；
- c：两万位数字、一大串空格这几种最坏的样子，长度乘 8，时间不超过乘 8 的好几倍（平方级会乘 64）；
- 整条路：包里带这些话，假模型收到的问话里一个值都没有。

钉的老毛病：体检 bug 清单规01 那 22 条（`1d33e97` “验证码就是 123456”、`5196227` 字母验证码、`2471f93` JSON 写法、`fd090c7`
client_secret、`231fbd2`/`273bc64` 裸写的机器人令牌和后面紧挨的字、`541f572` %3A、`27594c2` 两万位数字的平方级回溯、`0cd921d`
“token 现在是 base64 编码的”误打）。管的代码：redaction.py、render（发给模型以前打码）。
"""

from __future__ import annotations

import time
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st
from props_world import OWNER, Line, Packet, desk, redacted, secret_kinds, tier

ALNUM = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
CONSONANTS = "BCDFGHJKLMNPQRSTVWXZ"

# 值：Q 开头（不像任何技术名词、版本号、年份），英文字母和数字都有
values = st.tuples(st.text(ALNUM, min_size=5, max_size=14), st.sampled_from("23456789")).map(lambda pair: f"Q{pair[0]}{pair[1]}")
quotes = st.sampled_from(("", "“", "\"", "'", "「"))
CLOSE = {"": "", "“": "”", "\"": "\"", "'": "'", "「": "」"}
around = st.sampled_from(("", "仓库", "那台机器的", "Note: ", "（", "_", "-"))
after = st.sampled_from(("", "，别外传。", " 请勿泄露", "。", "）"))


@st.composite
def keyword_secrets(draw: st.DrawFn) -> tuple[str, str]:
    """关键词 + 连接 + 引号 + 值：回 (整句, 值)。"""
    keyword = draw(st.sampled_from(("密码", "口令", "password", "Password", "PASSWD", "pwd", "密钥", "私钥", "api key", "API_KEY",
                                    "secret key", "access-key", "client_secret", "app_secret", "令牌", "token", "Token")))
    connector = draw(st.sampled_from(("是", "就是", "为", "：", ":", "=", " = ", "也是", "还是", "现在是", "一直是", " is ", " ")))
    quote = draw(quotes)
    value = draw(values)
    return f"{draw(around)}{keyword}{connector}{quote}{value}{CLOSE[quote]}{draw(after)}", value


@st.composite
def json_secrets(draw: st.DrawFn) -> tuple[str, str]:
    keyword = draw(st.sampled_from(("password", "token", "api_key", "client_secret", "otp")))
    value = draw(values) if keyword != "otp" else draw(codes())
    sep = draw(st.sampled_from(("\"", "'")))
    return f"{{{sep}{keyword}{sep}: {sep}{value}{sep}}}", value


@st.composite
def codes(draw: st.DrawFn) -> str:
    """验证码：字母加数字（4 到 8 位）、纯数字（4 到 8 位）、只有辅音的大写字母（不会拼成单词）。"""
    kind = draw(st.sampled_from(("mixed", "digits", "letters")))
    if kind == "digits":
        return draw(st.text("0123456789", min_size=4, max_size=8))
    if kind == "letters":
        return draw(st.text(CONSONANTS, min_size=4, max_size=8))
    body = draw(st.text(ALNUM, min_size=2, max_size=6))
    return f"{draw(st.sampled_from('BCDFKQXZ'))}{body}{draw(st.sampled_from('2345'))}"[:8]


@st.composite
def code_secrets(draw: st.DrawFn) -> tuple[str, str]:
    keyword = draw(st.sampled_from(("验证码", "校验码", "动态码", "verification code", "Verification Code", "OTP", "otp")))
    connector = draw(st.sampled_from(("是", "就是", "为", "：", ":", " is ", "也是")))
    value = draw(codes())
    return f"{draw(around)}{keyword}{connector}{draw(quotes)}{value} {draw(after)}", value


@st.composite
def bare_tokens(draw: st.DrawFn) -> tuple[str, str]:
    """不带关键词、照长相认的：回 (整句, 令牌)。前面挨着的不是字母数字（机器人令牌只要不是数字）。"""
    pick = draw(st.sampled_from(("sk", "akia", "ghp", "xox", "jwt", "telegram")))
    random_part = draw(st.text(ALNUM, min_size=20, max_size=24))
    if pick == "sk":
        token = f"sk-{random_part}"
    elif pick == "akia":
        token = "AKIA" + "".join(char for char in random_part.upper() if char.isalnum())[:16].ljust(16, "Q")
    elif pick == "ghp":
        token = f"ghp_{random_part}"
    elif pick == "xox":
        token = f"xoxb-{random_part[:12]}"
    elif pick == "jwt":
        token = f"eyJ{random_part[:10]}.{random_part[10:20]}.{random_part[-6:]}"
    else:
        colon = draw(st.sampled_from((":", "：", "%3A", "%3a")))
        token = f"{draw(st.integers(100_000, 9_999_999_999))}{colon}AA{(random_part * 2)[:33]}"
    choices = ("", "接口地址 /bot", "令牌给你：", "“", " ", "（") if pick == "telegram" else ("", "给你：", "“", " ", "（")
    before = draw(st.sampled_from(choices))
    behind = draw(st.sampled_from(("", "_", "-backup", "，收好。", "”", "/getMe")))
    return f"{before}{token}{behind}", token


secrets = st.one_of(keyword_secrets(), json_secrets(), code_secrets(), bare_tokens())


def leaked(out: str, value: str) -> list[str]:
    """打完码的文字里还留着的值的零碎（6 个字以上的一段）。"""
    return sorted({value[start:start + 6] for start in range(max(1, len(value) - 5)) if len(value) >= 6 and value[start:start + 6] in out}
                  | ({value} if value in out else set()))


@tier(ci=300)
@given(said=st.lists(secrets, min_size=1, max_size=3), glue=st.sampled_from(("\n", " ", "；", "。")))
@example(said=[("验证码就是 820417 ", "820417")], glue=" ")
@example(said=[("Your OTP is BKQXZM please", "BKQXZM")], glue=" ")
@example(said=[('{"password": "Qm7Kx9wz"}', "Qm7Kx9wz")], glue=" ")
@example(said=[("接口地址 /bot1234567890%3AAAQm7Kx9wzQm7Kx9wzQm7Kx9wzQm7Kx9wzQ_backup",
                "1234567890%3AAAQm7Kx9wzQm7Kx9wzQm7Kx9wzQm7Kx9wzQ")], glue=" ")
def test_every_way_of_writing_a_secret_is_redacted(said: list[tuple[str, str]], glue: str) -> None:
    text = glue.join(sentence for sentence, _ in said)
    out = redacted(text)
    for _, value in said:
        assert not leaked(out, value), f"打完还留着：{leaked(out, value)}\n原文：{text!r}\n打完：{out!r}"
    assert secret_kinds(out) == [], f"打完再扫还扫得出 {secret_kinds(out)}：{out!r}"
    assert "[已隐去:" in out
    assert redacted(out) == out, f"打两遍不等于打一遍：{out!r}"


PLAIN_WORDS = ("今天", "仓库", "对账", "货代", "到港", "下午", "开会", "报价", "样品", "第 3 批", "3 月 9 日", "2031 年", "61,730 元", "12-03",
               "meeting", "report", "status", "shipping", "SHA256", "base64", "UTF8", "HTTPS", "JSON", "v1.2.3", "Face ID", "APPROVED",
               "RECEIVED", "B2B", "Q3", "A+B")
TRICKY = ("用密码还是 Face ID 登录", "token 现在是 base64 编码的", "密码都是 2031 年改的", "验证码是 HTTPS 页面",
          "Verification code: APPROVED", "verification code is required", "密码还是 v1.0.3", "the secret is out")


@tier(ci=300)
@given(words=st.lists(st.sampled_from(PLAIN_WORDS + TRICKY), min_size=1, max_size=8), glue=st.sampled_from((" ", "，", "。", "\n")))
def test_ordinary_text_is_left_alone(words: list[str], glue: str) -> None:
    text = glue.join(words)
    assert redacted(text) == text, f"普通话被打了码：{text!r} → {redacted(text)!r}"


@tier(ci=300)
@given(mixed=st.lists(st.one_of(secrets.map(lambda pair: pair[0]), st.sampled_from(PLAIN_WORDS + TRICKY)), min_size=1, max_size=6))
def test_redacting_twice_is_redacting_once(mixed: list[str]) -> None:
    once = redacted(" ".join(mixed))
    assert redacted(once) == once


WORST = {
    "两万位数字": lambda size: "编号 " + "7" * size,
    "密码是一大串空格": lambda size: "密码是" + " " * size + "x",
    "验证码后一大串空白": lambda size: "验证码" + " \t" * (size // 2) + "1",
    "一长串字母": lambda size: "token " + "a" * size,
    "机器人编号很长": lambda size: "8" * size + ":AA",
}


def seconds(text: str) -> float:
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        redacted(text)
        best = min(best, time.perf_counter() - start)
    return best


def test_redaction_time_grows_in_a_straight_line() -> None:
    """规1c：几种最坏的样子，长度乘 8，时间最多乘 8 的几倍（平方级的会乘 64）。机器忙的时候也稳：各取三回里最快的，再加 50 毫秒的余量。"""
    for name, build in WORST.items():
        small, big = seconds(build(2_500)), seconds(build(20_000))
        assert big <= 24 * small + 0.05, f"{name}：2,500 字 {small:.4f} 秒，20,000 字 {big:.4f} 秒，不像直线"


@tier(ci=10)
@given(said=st.lists(secrets, min_size=1, max_size=4))
def test_no_secret_reaches_the_model(template: Path, said: list[tuple[str, str]]) -> None:
    """整条路：包里一句一个（换行、句号都不加），收件、抽；假模型收到的问话里一个值都没有。"""
    lines = tuple(Line(40 + number, OWNER, sentence.replace("\n", " ")) for number, (sentence, _) in enumerate(said))
    with desk(template) as here:
        here.deliver([Packet(2, lines)])
        here.must("extract", "--library", "prod", "--fake")
        sent = "\n".join(here.questions)
        for _, value in said:
            assert not leaked(sent, value), f"发给模型的问话里还有 {leaked(sent, value)}\n{here.transcript()}"
