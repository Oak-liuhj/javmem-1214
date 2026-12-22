"""合并卡片送给模型的那一段里藏名字（javmem.application.extraction.samecheck_run，额外那一份）：从 tests/test_names.py 原样挪出来（D314 ③ 减肥块 3），
samecheck.<搬走的名字> 改成 samecheck_run.<同名>。样例都是编的。"""

from __future__ import annotations

import pytest

from javmem.application.extraction import samecheck_run
from javmem.domain.governance.redaction import default_patterns

# ---------- 三处都从头走一遍 ----------


def sent_to_the_model(quote: str, speaker: str = "柏庭舟") -> str:
    """合并卡片问模型的那一段字里，这一句写成了什么样。"""
    line = ("2031-02-01_2330_desk-bot#1.1.1", "2031-02-01_2330_desk-bot", "2031-02-01", speaker, quote)
    item = samecheck_run.Sendable(name="柏庭舟", type="人", aliases=(), facts=1, first=None, last=None, quotes=(line,))
    request = samecheck_run.build_request("P1", {"E1": item}, default_patterns(), frozenset({"lokey"}))
    assert isinstance(request, samecheck_run.JudgeRequest) and request.leftover == ()
    return next(row for row in request.text.splitlines() if row.startswith("1.1（2031-02-01，")).removeprefix("1.1（2031-02-01，")


def test_the_owners_name_next_to_digits_is_not_sent_to_the_model() -> None:
    """合并卡片问模型以前，主人的名字换成“主人”；接在一串英文、数字里的，整串不发。"""
    assert sent_to_the_model("Lokey 的单子 blokeys 不算", "Lokey") == "主人）主人 的单子 blokeys 不算"
    assert sent_to_the_model("Lokey2031年的单子", "Lokey2031") == "[某]）[某]年的单子"
    assert sent_to_the_model("LokeyADR 到了") == "柏庭舟）[某] 到了"


@pytest.mark.parametrize("secret", ["Lokey2031", "Lokey@2031", "2031Lokey", "xLokey2031", "LokeyADR2031"])
def test_a_password_with_the_owners_name_in_it_is_still_redacted(secret: str) -> None:
    """密码里带着主人的名字：先打码、再换名字。先换的话“主人”两个字把那一串断开了，打码认不出来，原样发给了模型。"""
    sent = sent_to_the_model(f"网盘密码是 {secret}")
    assert sent.startswith("柏庭舟）网盘密码是 [已隐去:") and sent.endswith("]") and "主人" not in sent and "okey" not in sent
