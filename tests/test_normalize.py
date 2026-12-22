"""L1 规整：每种情况一正一反。内容都是编的。"""

from __future__ import annotations

from helpers import CHAT_PACKET, MAIL_PACKET, build_mail_packet, build_packet, file_name, mail_header_block

from javmem.domain.extraction.normalize import (
    ATTACHMENT_REF,
    FORWARDED,
    HEADER,
    MACHINE_EVENT,
    NEW,
    PROTOCOL,
    QUOTED,
    RESTATEMENT,
    WITHDRAWN,
    NormalizedPacket,
    Scope,
    normalize,
)
from javmem.domain.intake.packet import parse_packet
from javmem.domain.intake.sentences import iter_sentences


def parsed(raw: str):
    return parse_packet(raw.encode("utf-8"), filename=file_name(raw))


def chat(body: str, **fields: object) -> NormalizedPacket:
    return normalize(parsed(build_packet(body=body, **fields)))


def kinds(packet: NormalizedPacket) -> dict[str, str]:
    """原文 → 标签。测试里每句原文都不一样。"""
    return {line.text: line.kind for unit in packet.units for line in unit.lines}


# ---------- 原文不动，编号和原文索引一样 ----------


def test_every_sentence_kept_with_raw_id_and_text() -> None:
    """原话的每一句都在，顺序不变；附件的正文（D72）接在它属于的那句话、那封信后面，见 test_attachments.py。"""
    for raw in (CHAT_PACKET, MAIL_PACKET):
        packet = parsed(raw)
        sentences = list(iter_sentences(packet))
        units = normalize(packet).units
        expected = [
            (sentence.sentence_id, sentence.text, sentence.origin, sentence.quoted)
            for sentence in sentences
            if sentence.section_kind == "raw"
        ]
        got = [
            (line.sentence_id, line.text, line.origin, line.quoted)
            for unit in units
            for line in unit.lines
            if line.attachment is None
        ]
        assert got == expected
        attached = [line.sentence_id for unit in units for line in unit.lines if line.attachment is not None]
        bodies = [s.sentence_id for s in sentences if s.section_kind == "attachment" and s.section_no is not None]
        assert attached == bodies


def test_origin_is_passed_on() -> None:
    lines = {line.text: line for unit in normalize(parsed(CHAT_PACKET)).units for line in unit.lines}
    assert lines["[转发 自 小李] 客户说出货可以推到 11 月 15 日。"].origin == "relayed"
    assert lines["[外部:网页] 海运 11 月中旬运力偏紧。"].origin == "external"
    assert lines["越南那批订单还是小李跟。"].origin == "said"
    mail = normalize(parsed(MAIL_PACKET))
    assert {line.origin for unit in mail.units for line in unit.lines} == {"external"}


def test_scope_is_partitions_plus_tags() -> None:
    packet = chat("## 原话 · 10:30–10:31\n- [10:30] 我：工资的事。\n", domain="[finance, business]",
                  sensitive="[payroll]", privacy="private")
    assert packet.scope == Scope(("business", "finance"), ("payroll", "private"))
    assert packet.scope.private
    assert not chat("## 原话 · 10:30–10:31\n- [10:30] 我：好。\n").scope.private


# ---------- 对话 ----------


def test_chat_quote_line_is_old_talk() -> None:
    packet = chat(
        "## 原话 · 10:30–10:40\n"
        "- [10:30] 我：越南那批订单还是小李跟。\n"
        "- [10:40] desk-bot：记下了，下周三开会。\n"
        "  > [引用 10:30 我] 越南那批订单还是小李跟。\n"
        "  会上要带报价单。\n"
    )
    lines = [(line.text, line.kind) for unit in packet.units for line in unit.lines]
    assert ("> [引用 10:30 我] 越南那批订单还是小李跟。", QUOTED) in lines
    assert ("会上要带报价单。", NEW) in lines  # 续行不是引用


def test_attachment_only_lines() -> None:
    got = kinds(
        chat(
            "## 原话 · 10:30–10:35\n"
            "- [10:30] 我：[user attachment] Statement 2026.pdf\n"
            "- [10:31] 我：[图片:报价单.jpg]\n"
            "- [10:32] 我：[user attachment] 帮我看下里面的数字\n"
            "- [10:33] 我：[文件:合同.pdf] 第三页的金额不对\n"
            "- [10:34] 我：[user attachment]\n"
        )
    )
    assert got["[user attachment] Statement 2026.pdf"] == ATTACHMENT_REF
    assert got["[图片:报价单.jpg]"] == ATTACHMENT_REF
    assert got["[user attachment]"] == ATTACHMENT_REF
    assert got["[user attachment] 帮我看下里面的数字"] == NEW  # 后面是话，不是文件名
    assert got["[文件:合同.pdf] 第三页的金额不对"] == NEW


def test_bot_sync_protocol_messages_are_dropped() -> None:
    packet = chat(
        "## 原话 · 10:30–10:35\n"
        "- [10:30] 我：[DEMO_SYNC_STATUS_V1] 只读对账。\n"
        "  不得执行任何任务。\n"
        "- [10:31] desk-bot：[DEMO_SYNC_SCHEMA_V1] {\"ok\": true}\n"
        "- [10:32] desk-bot：[Max 的日记] 今天学了数字。\n"
        "- [10:33] 我：[TODO_LIST] 买菜。\n"
        "- [10:34] 我：[转发 自 小李] 客户说可以。\n"
    )
    got = kinds(packet)
    assert got["[DEMO_SYNC_STATUS_V1] 只读对账。"] == PROTOCOL
    assert got["不得执行任何任务。"] == PROTOCOL  # 整句话，续行也是
    assert got['[DEMO_SYNC_SCHEMA_V1] {"ok": true}'] == PROTOCOL
    assert got["[Max 的日记] 今天学了数字。"] == NEW
    assert got["[TODO_LIST] 买菜。"] == NEW  # 只有一个下划线
    assert got["[转发 自 小李] 客户说可以。"] == NEW
    assert [unit.dropped for unit in packet.units] == [True, True, False, False, False]


def test_machine_events_are_dropped() -> None:
    got = kinds(
        chat(
            "## 原话 · 10:30–10:34\n"
            '- [10:30] 系统：{"type": "name-changed", "from": "a", "to": "b"}\n'
            '- [10:31] desk-bot：{"type": "auto-review", "status": "expired"}\n'
            '- [10:32] desk-bot：{"price": 12}\n'
            '- [10:33] 我：我说的是 {"type": 1}\n'
        )
    )
    assert got['{"type": "name-changed", "from": "a", "to": "b"}'] == MACHINE_EVENT
    assert got['{"type": "auto-review", "status": "expired"}'] == MACHINE_EVENT
    assert got['{"price": 12}'] == NEW  # 没有 type
    assert got['我说的是 {"type": 1}'] == NEW


def test_bot_restatement() -> None:
    packet = chat(
        "## 原话 · 10:30–13:00\n"
        "- [10:30] 我：越南那批订单还是小李跟，下周三出货。\n"
        "- [10:31] desk-bot：收到，越南那批订单还是小李跟，下周三出货。\n"
        "- [10:32] desk-bot：好的。\n"
        "- [10:33] desk-bot：越南那批订单数量是 300 件，单价 12.5 美元。\n"
        "- [10:34] 我：越南那批订单数量是 300 件，单价 12.5 美元。\n"
        "- [13:00] desk-bot：越南那批订单还是小李跟，下周三出货。\n"
    )
    lines = [line for unit in packet.units for line in unit.lines]
    assert lines[1].kind == RESTATEMENT
    assert lines[1].restates == (lines[0].sentence_id,)
    assert lines[2].kind == NEW  # 太短，不判
    assert lines[3].kind == NEW  # 前面没人说过
    assert lines[4].kind == NEW  # 主人说的不算复述
    assert lines[5].kind == NEW  # 隔了两个小时以上


def test_restatement_needs_one_matching_utterance() -> None:
    """几句话拼起来像，不算复述。"""
    packet = chat(
        "## 原话 · 10:30–10:33\n"
        "- [10:30] 我：越南那批订单下周出货。\n"
        "- [10:31] 我：新加坡的单子小李去跟。\n"
        "- [10:33] desk-bot：越南那批订单小李去跟，新加坡的单子下周出货。\n"
    )
    assert [line.kind for unit in packet.units for line in unit.lines] == [NEW, NEW, NEW]


def test_other_speakers_and_other_bots_are_their_own() -> None:
    packet = chat("## 原话 · 10:30–10:31\n- [10:30] Desk Star：主人让我转告：明天开会。\n")
    unit = packet.units[0]
    assert (unit.speaker, unit.speaker_role, unit.lines[0].kind) == ("Desk Star", "other", NEW)


def test_withdrawn_sentence() -> None:
    packet = parsed(build_packet(body="## 原话 · 10:30–10:31\n- [10:30] 我：第一句。第二句。\n"))
    first = next(iter_sentences(packet)).sentence_id
    got = kinds(normalize(packet, withdrawn={first}))
    assert got == {"第一句。": WITHDRAWN, "第二句。": NEW}


def test_summary_and_attachment_notes_never_enter() -> None:
    packet = chat(
        "## 原话 · 10:30–10:31\n- [10:30] 我：越南那批推迟了。\n\n"
        "## 摘要（Bot 写的）\n- 推断：越南那批订单推迟到 2026-11-15。\n\n"
        "## 附件\n- 附件 报价单.jpg，image/jpeg，1024 字节\n"
    )
    texts = [line.text for unit in packet.units for line in unit.lines]
    assert texts == ["越南那批推迟了。"]
    assert packet.attachment_notes == 1


# ---------- 邮件 ----------


def test_mail_headers_are_their_own_kind() -> None:
    packet = normalize(parsed(MAIL_PACKET))
    first = packet.units[0]
    assert [line.field for line in first.lines if line.kind == HEADER] == ["subject", "from", "to", "cc"]
    assert first.mail is not None and first.mail.thread_id == "<ship-0001@example.org>"
    assert first.speaker == "Tran Mai <tran.mai@example.org>"


def test_mail_sentences_follow_line_kinds() -> None:
    raw = build_mail_packet(
        sections="## 原话 · 邮件 · 2026-11-03 09:12\n\n"
        + mail_header_block(subject='"Fwd: 排期"')
        + "\n  看下。\n\n  ---------- 转发的邮件 ----------\n  发件人：Desk <desk@example.net>\n\n"
        "  运力偏紧。请提前订舱。\n"
    )
    lines = [line for unit in normalize(parsed(raw)).units for line in unit.lines]
    forwarded = [line for line in lines if line.kind == FORWARDED]
    assert [line.text for line in forwarded] == ["运力偏紧。", "请提前订舱。"]
    assert {line.relayed_from for line in forwarded} == {"Desk <desk@example.net>"}
    assert all(line.origin == "external" for line in lines)


# ---------- 审阅找到的：先红后修 ----------


def test_restatement_with_a_new_number_is_not_a_restatement() -> None:
    packet = chat(
        "## 原话 · 10:30–10:31\n"
        "- [10:30] 我：单价 12.5 美元，一共 300 件。\n"
        "- [10:31] desk-bot：好的，单价 12.5 美元，一共 300 件，总价 3750 美元。\n"
    )
    assert [line.kind for unit in packet.units for line in unit.lines] == [NEW, NEW]


def test_restatement_compares_single_sentences() -> None:
    packet = chat(
        "## 原话 · 10:30–10:31\n"
        "- [10:30] 我：越南那批订单下周出货。新加坡的单子小李去跟。\n"
        "- [10:31] desk-bot：越南那批订单小李去跟，新加坡的单子下周出货。\n"
    )
    assert [line.kind for unit in packet.units for line in unit.lines] == [NEW, NEW, NEW]


def test_echo_of_a_withdrawn_sentence_is_dropped_too() -> None:
    packet = parsed(
        build_packet(
            body="## 原话 · 10:30–10:32\n"
            "- [10:30] 我：越南那批订单还是小李跟，下周三出货。\n"
            "- [10:31] desk-bot：收到，越南那批订单还是小李跟，下周三出货。\n"
            "- [10:32] desk-bot：记下了。\n"
            "  > [引用 10:30 我] 越南那批订单还是小李跟，下周三出货。\n"
        )
    )
    first = next(iter_sentences(packet)).sentence_id
    got = [line.kind for unit in normalize(packet, withdrawn={first}).units for line in unit.lines]
    assert got == [WITHDRAWN, WITHDRAWN, NEW, WITHDRAWN]


def test_attachment_name_must_look_like_a_file() -> None:
    got = kinds(
        chat(
            "## 原话 · 10:30–10:34\n"
            "- [10:30] 我：[user attachment] 合同改好了，金额是 3.5\n"
            "- [10:31] 我：[user attachment] 发票金额 1,280.00\n"
            "- [10:32] 我：[user attachment] 新版本报价 v2.0\n"
            "- [10:33] 我：[user attachment] IMG_0001.png\n"
        )
    )
    assert got["[user attachment] 合同改好了，金额是 3.5"] == NEW
    assert got["[user attachment] 发票金额 1,280.00"] == NEW
    assert got["[user attachment] 新版本报价 v2.0"] == NEW
    assert got["[user attachment] IMG_0001.png"] == ATTACHMENT_REF


def test_protocol_tag_needs_a_version_suffix() -> None:
    got = kinds(
        chat(
            "## 原话 · 10:30–10:32\n"
            "- [10:30] 我：[MEETING_NOTES_1109] 今天和老周定了出货。\n"
            "- [10:31] 我：[DEMO_SYNC_STATUS_V2] 对账。\n"
        )
    )
    assert got["[MEETING_NOTES_1109] 今天和老周定了出货。"] == NEW
    assert got["[DEMO_SYNC_STATUS_V2] 对账。"] == PROTOCOL


def test_leading_markers_do_not_hide_machine_events_or_attachments() -> None:
    got = kinds(
        chat(
            "## 原话 · 10:30–10:32\n"
            '- [10:30] desk-bot：[外部:工具] {"type": "auto-review", "status": "expired"}\n'
            "- [10:31] 我：[转发 自 小李] [user attachment] quote.pdf\n"
        )
    )
    assert got['[外部:工具] {"type": "auto-review", "status": "expired"}'] == MACHINE_EVENT
    assert got["[转发 自 小李] [user attachment] quote.pdf"] == ATTACHMENT_REF


# ---------- 复看找到的 ----------


def test_relook_tool_json_content_is_kept() -> None:
    got = kinds(chat('## 原话 · 10:30–10:31\n- [10:30] desk-bot：[外部:工具] {"type": "text", "text": "海运费是 3200 美元"}\n'))
    assert got['[外部:工具] {"type": "text", "text": "海运费是 3200 美元"}'] == NEW


def test_relook_single_underscore_version_tag_is_not_protocol() -> None:
    assert kinds(chat("## 原话 · 10:30–10:31\n- [10:30] 我：[PLAN_V2] 越南那批改成 11 月 20 日出货。\n")) == {
        "[PLAN_V2] 越南那批改成 11 月 20 日出货。": NEW
    }


def test_relook_withdrawn_quotes_in_mail_and_truncated_quotes() -> None:
    raw = build_mail_packet(
        sections="## 原话 · 邮件 · 2026-11-03 09:12\n\n"
        + mail_header_block()
        + "\n  老周的工资是 2 万。\n\n## 原话 · 邮件 · 2026-11-03 10:00\n\n"
        + mail_header_block(message_id='"<b@example.org>"', in_reply_to='"<a@example.org>"', date="2026-11-03T10:00:00+07:00")
        + "\n  收到。\n\n  > 老周的工资是 2 万。\n"
    )
    packet = parsed(raw)
    salary = next(s.sentence_id for s in iter_sentences(packet) if s.text == "老周的工资是 2 万。")
    got = {line.text: line.kind for unit in normalize(packet, withdrawn={salary}).units for line in unit.lines}
    assert got["> 老周的工资是 2 万。"] == WITHDRAWN
    chat_packet = parsed(
        build_packet(
            body="## 原话 · 10:30–10:31\n- [10:30] 我：越南那批订单还是小李跟，下周三出货。\n"
            "- [10:31] desk-bot：记下了。\n  > [引用 10:30 我] 越南那批订单还是小李跟…\n"
        )
    )
    first = next(iter_sentences(chat_packet)).sentence_id
    got = {line.text: line.kind for unit in normalize(chat_packet, withdrawn={first}).units for line in unit.lines}
    assert got["> [引用 10:30 我] 越南那批订单还是小李跟…"] == WITHDRAWN


def test_spans_point_into_the_source_text() -> None:
    for raw in (CHAT_PACKET, MAIL_PACKET):
        for unit in normalize(parsed(raw)).units:
            for line in unit.lines:
                assert line.span is not None
                assert unit.source_text[line.span[0] : line.span[1]] == line.text


# ---------- 网易邮箱的回复抬头、转发抬头（l1-v7） ----------
# 分隔线下面的旧信头不带冒号：字段名后面空一格写值，或者字段名单独一行、值在下一行（中间还隔着空行），
# 或者几个字段挤在一行里；中文界面的字段名常和值连着写。被回的旧信不能当新写的话


def test_netease_reply_sentences_are_not_evidence() -> None:
    raw = build_mail_packet(
        sections="## 原话 · 邮件 · 2026-11-03 09:12\n\n"
        + mail_header_block(subject='"Re: Pallet count"')
        + "\n  Sure.\n\n  ---- Replied Message ----\n  From Lin Hao<lin.hao@example.net>\n  Subject Pallet count\n"
        "  The pickup moves to the 15th. Twenty pallets.\n"
    )
    lines = {line.text: line.kind for unit in normalize(parsed(raw)).units for line in unit.lines}
    assert lines["Sure."] == NEW
    assert lines["The pickup moves to the 15th."] == QUOTED
    assert lines["Twenty pallets."] == QUOTED
