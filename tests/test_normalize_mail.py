"""L1 规整的邮件那一半：认邮件正文里的引用、引用抬头、签名、转发块（classify_mail_body，在额外那一份的
javmem.domain.extraction.normalize_mail，D314 ③）。从 tests/test_normalize.py 原样挪出来（减肥块 2），每种情况一正一反。内容都是编的。"""

from __future__ import annotations

import pytest

from javmem.domain.extraction.normalize import (
    FORWARD_HEADER,
    FORWARDED,
    NEW,
    QUOTE_HEADER,
    QUOTED,
    SIGNATURE,
    SIGNATURE_INFO,
)
from javmem.domain.extraction.normalize_mail import classify_mail_body


def body_kinds(text: str, subject: str = "Hello", *, info: bool = False) -> list[str | None]:
    """正文每一行的标签，空行是 None。签名里写公司、职位、部门的那几行（signature_info，D101）还是签名段的一部分：
    看签名段认得对不对的测试照旧算 signature，info=True 才分出来。"""
    kinds = [kind for kind, _ in classify_mail_body(text.split("\n"), subject)]
    return kinds if info else [SIGNATURE if kind == SIGNATURE_INFO else kind for kind in kinds]


# ---------- 邮件 ----------


def test_mail_quote_lines() -> None:
    assert body_kinds("我们同意。\n> 能推到 15 号吗？\n>> 仓库满了。\n>\n>5% 的增长不算高。") == [
        NEW,
        QUOTED,
        QUOTED,
        QUOTED,
        NEW,
    ]


def test_mail_attribution_line() -> None:
    text = "\n".join(["好的。", "", "On Tue, Nov 3, 2026 at 14:30, Li Ming <li.ming@example.com> wrote:", "> OK, Nov 15 works."])
    assert body_kinds(text) == [NEW, None, QUOTE_HEADER, QUOTED]
    assert body_kinds("在 2026年11月3日 14:30，王芳 写道：\n> 中午吃饭吗？") == [QUOTE_HEADER, QUOTED]
    # 普通的话以“写道：”结尾，后面不是引用、也没有日期和地址，不算
    assert body_kinds("他在信里写道：\n下周开始涨价。") == [NEW, NEW]


def test_mail_attribution_wrapped_over_two_lines() -> None:
    text = "\n".join(["收到。", "On Tue, Nov 3, 2026 at 14:30, Li Ming <", "li.ming@example.com> wrote:", "> OK."])
    assert body_kinds(text) == [NEW, QUOTE_HEADER, QUOTE_HEADER, QUOTED]


def test_mail_signature_delimiter() -> None:
    assert body_kinds("能推到 15 号吗？\n\n-- \nTran Mai\n采购部\n+84 000 000 0000") == [
        NEW,
        None,
        SIGNATURE,
        SIGNATURE,
        SIGNATURE,
        SIGNATURE,
    ]
    assert body_kinds("能推到 15 号吗？\n--\nTran Mai")[1:] == [SIGNATURE, SIGNATURE]
    # 三个横线、横线夹在话里，都不是签名
    assert body_kinds("报价如下\n---\n单价 12.5 美元\n价格 -- 待定") == [NEW, NEW, NEW, NEW]


def test_mail_closing_and_name() -> None:
    assert body_kinds("OK, Nov 15 works.\n\nBest,\nMing\n\n> Could we move it?") == [
        NEW,
        None,
        SIGNATURE,
        SIGNATURE,
        None,
        QUOTED,
    ]
    assert body_kinds("货已经发了。\n谢谢！") == [NEW, SIGNATURE]
    # 问候后面还有正文：不是结尾
    assert body_kinds("谢谢\n\n我们下周见面再谈价格。") == [NEW, None, NEW]
    assert body_kinds("Thanks Ming, Nov 15 confirmed.") == [NEW]


def test_mail_mobile_signature() -> None:
    assert body_kinds("可以。\n发自我的 iPhone") == [NEW, SIGNATURE]
    assert body_kinds("Sent from my phone") == [SIGNATURE]
    assert body_kinds("发自内心地感谢大家。") == [NEW]


def test_mail_forward_block() -> None:
    text = (
        "小李，转给你看下。\n\n"
        "---------- 转发的邮件 ----------\n"
        "发件人：Logistics Desk <desk@example.net>\n"
        "日期：2026年11月3日 15:40\n"
        "主题：仓库排期\n\n"
        "11 月中旬运力偏紧，请提前订舱。\n\n"
        "-- \n"
        "Logistics Desk"
    )
    result = classify_mail_body(text.split("\n"), "Fwd: 仓库排期")
    assert [kind for kind, _ in result] == [
        NEW,
        None,
        FORWARD_HEADER,
        FORWARD_HEADER,
        FORWARD_HEADER,
        FORWARD_HEADER,
        None,
        FORWARDED,
        None,
        SIGNATURE,
        SIGNATURE,
    ]
    assert result[7][1] == "Logistics Desk <desk@example.net>"
    # 长得像分隔线、却不是转发的
    assert body_kinds("---------- 分隔 ----------\n下面是新内容。") == [NEW, NEW]


def test_mail_forward_header_ends_without_blank_line() -> None:
    text = "\n".join(["Begin forwarded message:", "From: Desk <desk@example.net>", "Subject: Slots", "Nov 15 is full."])
    assert body_kinds(text, "Fwd: Slots") == [FORWARD_HEADER, FORWARD_HEADER, FORWARD_HEADER, FORWARDED]


def test_mail_original_message_block() -> None:
    text = (
        "同意，按这个价。\n\n"
        "-----Original Message-----\n"
        "From: Tran Mai <tran.mai@example.org>\n"
        "Sent: Tuesday, November 3, 2026 9:12 AM\n"
        "Subject: 报价\n\n"
        "单价 12.5 美元可以吗？"
    )
    assert body_kinds(text, "RE: 报价") == [NEW, None, QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, None, QUOTED]
    # 主题是转发的：原始邮件块就是转发的内容
    forwarded = classify_mail_body(text.split("\n"), "FW: 报价")
    assert [kind for kind, _ in forwarded][-1] == FORWARDED
    assert forwarded[-1][1] == "Tran Mai <tran.mai@example.org>"


def test_mail_outlook_header_without_separator() -> None:
    text = "\n".join(["好的。", "", "From: 王芳 <wang.fang@example.com>", "Sent: 2026-11-03 09:00", "To: 李明", "", "下午三点开会。"])
    assert body_kinds(text, "回复：开会") == [NEW, None, QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, None, QUOTED]
    # 只有 From:，下面没有 Sent:，是普通的话
    assert body_kinds("From: the warehouse side, Nov 15 is fine.\nWe will book it.") == [NEW, NEW]


def test_mail_underscore_rule() -> None:
    text = "可以。\n________________________________\n发件人: 王芳\n发送时间: 2026年11月3日\n\n开会吗？"
    assert body_kinds(text, "回复：开会")[1:] == [QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, None, QUOTED]
    assert body_kinds("报价\n________________________________\n单价 12.5 美元") == [NEW, NEW, NEW]


# ---------- 审阅找到的：先红后修 ----------


def test_valediction_as_first_line_is_not_a_signature() -> None:
    assert body_kinds("\n".join(["Thanks!", "Nov 15 works for us.", "", "> Could we move it?"])) == [NEW, NEW, None, QUOTED]
    assert body_kinds("\n".join(["谢谢！", "报价收到了，我们接受 12.5 美元。", "下周一安排出货。"])) == [NEW, NEW, NEW]
    assert body_kinds("\n".join(["货已发。", "Thank you.", "The payment of 3000 USD was sent today."])) == [NEW, NEW, NEW]
    assert body_kinds("\n".join(["货已发。", "谢谢", "PS：发票抬头改一下。", "", "> 旧信"])) == [NEW, NEW, NEW, None, QUOTED]
    # 真正的结尾照样认
    assert body_kinds("\n".join(["货已发。", "", "Best regards,", "Tran Mai", "Purchasing, Example Home Co."])) == [
        NEW, None, SIGNATURE, SIGNATURE, SIGNATURE,
    ]


def test_bare_from_and_date_lines_are_not_a_quote_block() -> None:
    text = "\n".join(["行程确认如下：", "From: Shanghai PVG", "To: Ho Chi Minh SGN", "Date: 2026-11-15 08:30", "", "总费用 3200 元。"])
    assert body_kinds(text, "行程") == [NEW, NEW, NEW, NEW, None, NEW]
    text = "\n".join(["发件人：行政部", "时间：11月15日 14:00", "地点：三楼会议室"])
    assert body_kinds(text, "开会") == [NEW, NEW, NEW]


def test_content_line_above_an_attribution_stays_new() -> None:
    text = "\n".join(["在 11 月 15 日之前必须订舱，费用 3000 美元。", "Li Ming <li.ming@example.com> 于2026年11月3日 14:30写道：", "> 好的"])
    assert body_kinds(text) == [NEW, QUOTE_HEADER, QUOTED]
    text = "\n".join(["On price: we accept 12.5 USD.", "Li Ming <li.ming@example.com> wrote:", "> ok"])
    assert body_kinds(text) == [NEW, QUOTE_HEADER, QUOTED]


def test_mobile_signature_needs_the_whole_form() -> None:
    assert body_kinds("来自我的客户的反馈：价格太高，要降到 11 美元。") == [NEW]
    assert body_kinds("Sent from the Hanoi warehouse today: 300 units.") == [NEW]
    assert body_kinds("\n".join(["可以。", "Sent from my Galaxy"])) == [NEW, SIGNATURE]
    assert body_kinds("\n".join(["可以。", "Get Outlook for iOS"])) == [NEW, SIGNATURE]


def test_traditional_chinese_and_vietnamese_reply_headers() -> None:
    text = "\n".join(["好的。", "", "寄件者: 王芳 <wang.fang@example.com>", "寄件日期: 2026年11月3日", "主旨: 開會", "", "下午三點開會？"])
    assert body_kinds(text, "回覆：開會")[2:] == [QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, None, QUOTED]
    text = "\n".join(["OK.", "", "Từ: Tran Mai <tran.mai@example.org>", "Đã gửi: 03/11/2026", "Chủ đề: Lô hàng", "", "Giao ngày 15?"])
    assert body_kinds(text, "RE: Lô hàng")[2:] == [QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, None, QUOTED]
    assert body_kinds("\n".join(["王芳 於 2026年11月3日 寫道：", "> 開會嗎？"])) == [QUOTE_HEADER, QUOTED]


# ---------- 复看找到的 ----------


def test_relook_greeting_is_not_content_before_a_closing() -> None:
    assert body_kinds("\n".join(["Hi Mai,", "", "Thanks!", "Nov 15 works for us.", "", "> Could we?"])) == [
        NEW, None, NEW, NEW, None, QUOTED,
    ]
    assert body_kinds("\n".join(["王总：", "谢谢！", "合同明天寄出", "", "> 旧信"])) == [NEW, NEW, NEW, None, QUOTED]


def test_relook_closing_block_rejects_sentences_and_numbers() -> None:
    assert body_kinds("\n".join(["收到。", "谢谢", "明天下午三点在 3 楼开会"])) == [NEW, NEW, NEW]
    assert body_kinds("\n".join(["收到。", "谢谢", "Nov 15 works for us."])) == [NEW, NEW, NEW]
    assert body_kinds("\n".join(["收到。", "", "Regards,", "Tran Mai", "+84 000 000 0000", "Example Home Co."])) == [
        NEW, None, SIGNATURE, SIGNATURE, SIGNATURE, SIGNATURE,
    ]


def test_relook_forwarded_part_starts_fresh() -> None:
    text = "\n".join(
        ["看下。", "", "---------- Forwarded message ---------", "From: Desk <desk@example.net>", "", "谢谢！", "下周一安排出货"]
    )
    assert body_kinds(text, "Fwd: 出货") == [NEW, None, FORWARD_HEADER, FORWARD_HEADER, None, FORWARDED, FORWARDED]


def test_relook_outlook_header_with_names_only() -> None:
    text = "\n".join(
        ["好的。", "", "From: Wang Fang", "Sent: Tuesday, November 3, 2026 9:00 AM", "To: Li Ming", "Subject: RE: 报价", "", "单价 12.5 美元可以吗？"]
    )
    assert body_kinds(text, "RE: 报价")[2:] == [QUOTE_HEADER] * 4 + [None, QUOTED]
    text = "\n".join(["好的。", "", "发件人: 王芳", "发送时间: 2026年11月3日 9:00", "收件人: 李明", "主题: 回复: 报价", "", "可以吗？"])
    assert body_kinds(text, "回复: 报价")[2:] == [QUOTE_HEADER] * 4 + [None, QUOTED]


def test_relook_more_mobile_signatures() -> None:
    assert body_kinds("\n".join(["可以。", "Sent from Yahoo Mail on Android"])) == [NEW, SIGNATURE]
    assert body_kinds("\n".join(["可以。", "Sent from Outlook"])) == [NEW, SIGNATURE]


# ---------- 网易邮箱的回复抬头、转发抬头（l1-v7） ----------
# 分隔线下面的旧信头不带冒号：字段名后面空一格写值，或者字段名单独一行、值在下一行（中间还隔着空行），
# 或者几个字段挤在一行里；中文界面的字段名常和值连着写。被回的旧信不能当新写的话


def test_netease_reply_header_one_field_a_line() -> None:
    text = "\n".join(
        [
            "Sure, the 15th works.",
            "",
            "---- Replied Message ----",
            "From Lin Hao<lin.hao@example.net>",
            "Date 11/03/2026 09:12",
            "To Tran Mai<tran.mai@example.org>,",
            "Ana Ruiz<ana.ruiz@example.org>",
            "Cc Desk<desk@example.net>",
            "Subject Re: Pallet count",
            "Hi Mai,",
            "Can we push the pickup to the 15th?",
        ]
    )
    assert body_kinds(text, "Re: Pallet count") == [NEW, None] + [QUOTE_HEADER] * 7 + [QUOTED, QUOTED]


def test_netease_reply_header_names_on_their_own_lines() -> None:
    text = "\n".join(
        ["OK.", "", "---- Replied Message ----", "", "From", "", "Lin Hao<lin.hao@example.net>", "", "Date", "",
         "11/03/2026 09:12", "", "Subject", "", "Pallet count", "", "Can we push it?"]
    )
    got = body_kinds(text, "Re: Pallet count")
    assert [kind for kind in got if kind is not None] == [NEW] + [QUOTE_HEADER] * 7 + [QUOTED]


def test_netease_reply_header_fields_on_one_line() -> None:
    text = "\n".join(
        [
            "Noted.",
            "---- Replied Message ----",
            "From Lin Hao<lin.hao@example.net> Date 11/03/2026 09:12 To Tran Mai<tran.mai@example.org>,",
            "Ana Ruiz<ana.ruiz@example.org> Subject Re: Pallet count",
            "Dear Mai,",
            "Pickup moved to the 15th.",
        ]
    )
    assert body_kinds(text, "Re: Pallet count") == [NEW, QUOTE_HEADER, QUOTE_HEADER, QUOTE_HEADER, QUOTED, QUOTED]


def test_netease_reply_header_chinese_names_glued_to_values() -> None:
    text = "\n".join(
        [
            "好，就照这个顺序装柜。",
            "",
            "---- 回复的原邮件 ----",
            "发件人 林浩<lin.hao@example.net>",
            "发送日期2027年3月4日 09:12",
            "收件人 陈楠<chen.nan@example.com>",
            "抄送人前台<desk@example.net>",
            "主题回复：托盘数",
            "陈楠，",
            "托盘改十八个行不行？",
        ]
    )
    assert body_kinds(text, "回复：托盘数") == [NEW, None] + [QUOTE_HEADER] * 6 + [QUOTED, QUOTED]


def test_netease_reply_is_old_mail_even_under_a_forward_subject() -> None:
    """Replied Message 只用在回复里；Original Message 在转发的主题下才算转发的内容。"""
    text = "\n".join(["See below.", "", "---- Replied Message ----", "From Lin Hao<lin.hao@example.net>", "Subject Slots", "Nov 15 is full."])
    assert body_kinds(text, "Fwd: Slots")[-1] == QUOTED


def test_netease_forward_header_without_colons_is_the_forwarded_mails_header() -> None:
    text = "\n".join(
        [
            "Please see below.",
            "",
            "---- Forwarded Message ----",
            "From Lin Hao<lin.hao@example.net>",
            "Date 11/03/2026 09:12",
            "To Chen Nan<chen.nan@example.com>",
            "Subject Pallet count",
            "Pickup moved to the 15th.",
        ]
    )
    result = classify_mail_body(text.split("\n"), "Fwd: Pallet count")
    assert [kind for kind, _ in result] == [NEW, None] + [FORWARD_HEADER] * 5 + [FORWARDED]
    assert result[-1][1] == "Lin Hao<lin.hao@example.net>"


def test_netease_forward_header_with_blank_lines_and_chinese_names() -> None:
    text = "\n".join(
        ["---- Forwarded Message ----", "", "", "From", "", "Lin Hao<lin.hao@example.net>", "", "", "Date", "",
         "11/03/2026 09:12", "", "", "Subject", "", "Pallet count", "", "", "Pickup moved to the 15th."]
    )
    result = classify_mail_body(text.split("\n"), "Fwd: Pallet count")
    assert [kind for kind, _ in result if kind is not None] == [FORWARD_HEADER] * 7 + [FORWARDED]
    assert result[-1][1] == "Lin Hao<lin.hao@example.net>"
    text = "\n".join(["---- 转发的原邮件 ----", "发件人 林浩<lin.hao@example.net>", "发送日期2027年3月4日", "主题托盘数", "", "托盘改十八个。"])
    result = classify_mail_body(text.split("\n"), "转发：托盘数")
    assert [kind for kind, _ in result] == [FORWARD_HEADER] * 4 + [None, FORWARDED]
    assert result[-1][1] == "林浩<lin.hao@example.net>"


def test_gmail_forward_header_with_colons_is_unchanged() -> None:
    text = "\n".join(["---------- Forwarded message ---------", "From: Desk <desk@example.net>", "To: Lin Hao <lin.hao@example.net>", "Subject: Slots", "", "From the dock side: Nov 15 is full."])
    assert body_kinds(text, "Fwd: Slots") == [FORWARD_HEADER] * 4 + [None, FORWARDED]


def test_forward_block_inside_an_old_mail_stays_old() -> None:
    """原始邮件块以下都是旧信：旧信里套着的转发块不是这封信转发的内容。"""
    text = "\n".join(
        [
            "OK.",
            "",
            "-----Original Message-----",
            "From: Tran Mai <tran.mai@example.org>",
            "Sent: Tuesday, November 3, 2026 9:12 AM",
            "Subject: FW: slots",
            "",
            "---------- Forwarded message ---------",
            "From: Desk <desk@example.net>",
            "Subject: Slots",
            "",
            "Nov 15 is full.",
        ]
    )
    got = body_kinds(text, "RE: slots")
    assert got[7:10] == [QUOTE_HEADER] * 3
    assert got[-1] == QUOTED


def test_netease_lookalikes_are_ordinary_lines() -> None:
    assert body_kinds("We replied message by message.\nFrom now on, Date and To fields are required.") == [NEW, NEW]
    assert body_kinds("---- Replied ----\nFrom Lin Hao the price is fine.") == [NEW, NEW]


def test_closing_right_above_a_netease_header_is_a_signature() -> None:
    text = "\n".join(["Nov 15 works.", "", "Thanks,", "Ming", "", "---- Replied Message ----", "From Lin Hao<lin.hao@example.net>"])
    assert body_kinds(text, "Re: Slots") == [NEW, None, SIGNATURE, SIGNATURE, None, QUOTE_HEADER, QUOTE_HEADER]


def test_netease_separator_glued_to_the_header() -> None:
    """有的信分隔线后面没换行，直接接着旧信头。"""
    text = "\n".join(["OK.", "---- Replied Message ----Lin Hao<lin.hao@example.net> Date11/03/2026 09:12", "Subject Slots", "Nov 15 is full."])
    assert body_kinds(text, "Re: Slots") == [NEW, QUOTE_HEADER, QUOTE_HEADER, QUOTED]


# ---------- 签名、免责声明、图片占位（l1-v7） ----------
# 结尾的问候到引用抬头（或者信的末尾）之间的几行算签名：中间可以有空行，最多 8 行署名，
# 电话、地址（邮编、门牌号）、网址可以带数字；里面有一句话的不算。免责声明、[cid:…] 占位照签名处理


def test_closing_runs_to_the_quote_header_across_blank_lines() -> None:
    text = "\n".join(
        [
            "The samples ship on Monday.",
            "",
            "Best regards,",
            "",
            "Lin Hao",
            "Sales Manager",
            "Example Home Co., Ltd.",
            "",
            "Room 1203, Building 3, No. 88 Example Road",
            "Pudong District, Shanghai 200120, China",
            "Tel: +86 21 0000 0000",
            "www.example.com",
            "",
            "From: Tran Mai <tran.mai@example.org>",
            "Sent: Tuesday, November 3, 2026 9:12 AM",
            "Subject: Samples",
        ]
    )
    assert body_kinds(text, "RE: Samples") == (
        [NEW, None, SIGNATURE, None] + [SIGNATURE] * 3 + [None] + [SIGNATURE] * 4 + [None] + [QUOTE_HEADER] * 3
    )


def test_closing_allows_postcodes_and_house_numbers() -> None:
    text = "\n".join(["Pallets are ready.", "", "Thanks & Best Regards,", "Lin Hao", "No. 18 Example Street", "", "200120 Shanghai", "P.C.: 200120"])
    assert body_kinds(text) == [NEW, None, SIGNATURE, SIGNATURE, SIGNATURE, None, SIGNATURE, SIGNATURE]
    text = "\n".join(["箱子都打好了。", "", "谢谢", "林浩", "上海市浦东新区样例路 88 号 3 栋 1203 室", "邮编：200120"])
    assert body_kinds(text) == [NEW, None, SIGNATURE, SIGNATURE, SIGNATURE, SIGNATURE]


def test_closing_followed_by_more_content_is_not_a_signature() -> None:
    text = "\n".join(["Pallets are ready.", "", "Thanks!", "", "Please confirm the pallet count by Friday", "", "From: Tran Mai <tran.mai@example.org>", "Sent: Tuesday, November 3, 2026 9:12 AM"])
    assert body_kinds(text, "RE: Pallets")[:5] == [NEW, None, NEW, None, NEW]
    assert body_kinds("\n".join(["收到。", "", "谢谢", "", "下周 3 号前付款"])) == [NEW, None, NEW, None, NEW]
    assert body_kinds("\n".join(["收到。", "谢谢", "", "包装纸箱外面要贴两张唛头标签"])) == [NEW, NEW, None, NEW]
    names = ["Lin Hao", "Sales", "Example Home", "Example Group", "Asia Desk", "North Team", "Second Floor", "Main Gate", "Back Office"]
    assert body_kinds("\n".join(["Pallets are ready.", "Regards,", *names]))[1] == NEW  # 署名超过 8 行


def test_valediction_variants() -> None:
    for closing in ("Thanks & Best Regards,", "Thank you in advance.", "Thanks and best regards", "Best  regards,", "Thanks a lot!"):
        assert body_kinds("\n".join(["Pallets are ready.", closing, "Lin Hao"])) == [NEW, SIGNATURE, SIGNATURE], closing


def test_closing_stops_at_an_attribution_wrapped_over_two_lines() -> None:
    text = "\n".join(["Fine.", "Thanks,", "Ming", "", "On Tue, Nov 3, 2026 at 14:30, Li Ming <", "li.ming@example.com> wrote:", "> OK."])
    assert body_kinds(text) == [NEW, SIGNATURE, SIGNATURE, None, QUOTE_HEADER, QUOTE_HEADER, QUOTED]


def test_disclaimers_are_treated_as_signatures() -> None:
    text = "\n".join(
        [
            "Invoice attached.",
            "",
            "Regards,",
            "Lin Hao",
            "",
            "CONFIDENTIALITY NOTICE: The contents of this note are meant for the",
            "named readers only and may be privileged.",
            "",
            "If you are not the addressee of this note, please erase it and let us know.",
            "",
            "From: Tran Mai <tran.mai@example.org>",
            "Sent: Tuesday, November 3, 2026 9:12 AM",
        ]
    )
    assert body_kinds(text, "RE: Invoice")[:9] == [NEW, None, SIGNATURE, SIGNATURE, None, SIGNATURE, SIGNATURE, None, SIGNATURE]
    # 没有结尾问候的也算
    text = "\n".join(["Invoice attached.", "", "This e-mail and its files are confidential and intended for the named reader only."])
    assert body_kinds(text) == [NEW, None, SIGNATURE]
    assert body_kinds("\n".join(["发票在附件里。", "", "保密声明：这封信只写给收件人本人看，旁人别读。"])) == [NEW, None, SIGNATURE]
    assert body_kinds("\n".join(["账单已出。", "为了账号安全，请勿转发此邮件。"])) == [NEW, SIGNATURE]


def test_disclaimer_lookalikes_stay_content() -> None:
    assert body_kinds("这份报价请勿转发给客户。\n请勿回复本邮件给仓库那边") == [NEW, NEW]
    assert body_kinds("Important notice: the dock closes early on Friday.\nThe confidential price list is attached.") == [NEW, NEW]
    assert body_kinds("If you are free, call me after lunch.") == [NEW]


def test_image_placeholders_are_signatures() -> None:
    text = "\n".join(
        [
            "Pallets are ready.",
            "[cid:image001.png@01DA0000.00000000]",
            "[cid:logo.png]<https://www.example.com/>",
            "[cid:icon-phone.png] +86 21 0000 0000",
            "[image: banner.png]",
            "[cid:photo.jpg] The carton was crushed on arrival",
        ]
    )
    assert body_kinds(text) == [NEW, SIGNATURE, SIGNATURE, SIGNATURE, SIGNATURE, NEW]


# ---------- D91 审阅找到的：每条先红再修 ----------


@pytest.mark.parametrize(
    "lines",
    [
        ["Pallets are ready.", "", "Thanks,", "Ming", "", "Please tell the driver we need the pallets before noon"],
        ["Pallets are ready.", "", "Thanks,", "", "Please add 20 more pallets to the Friday load"],
        ["Got them.", "Thanks!", "", "Order 556677 ships on Nov 15", "Container No. 8 is full"],
        ["收到。", "谢谢", "", "订单 123456 我们已经发货了"],
        ["收到。", "谢谢！", "", "另外，样品下周一寄出"],
        ["收到。", "谢谢", "", "市场部周五开会定新价格方案"],
        ["收到。", "Thanks,", "", "Friday works"],
        ["收到。", "谢谢", "", "下周三发货"],
    ],
)
def test_review_content_after_a_closing_is_not_swallowed(lines: list[str]) -> None:
    """问候下面隔着空行的正文不能吞进签名，要能当证据。"""
    assert body_kinds("\n".join(lines))[-1] == NEW


def test_review_titles_with_small_words_are_still_signatures() -> None:
    """l1-v6 认得出的署名：职位里有小写的词（manager、sales）。"""
    text = "\n".join(["The samples ship on Monday.", "", "Best regards,", "Lin Hao", "Sales manager, export department", "Example Home Co., Ltd."])
    assert body_kinds(text) == [NEW, None] + [SIGNATURE] * 4
    assert body_kinds("\n".join(["The samples ship on Monday.", "Thanks,", "Lin Hao", "Head of sales and marketing"]))[1:] == [SIGNATURE] * 3


@pytest.mark.parametrize(
    "line",
    [
        "[cid:photo1.jpg] Carton No. 8 was crushed on arrival",
        "[image: label.png] Please call +86 21 0000 0000 before delivery",
        "[cid:p.jpg] The truck waits at the gate on Example Road",
        "[cid:s.jpg] Invoice 202611 is still unpaid",
        "[cid:x.png] 订单 123456 已发货",
        "[cid:y.png] Please tell the driver to wait",
    ],
)
def test_review_an_image_placeholder_followed_by_words_is_content(line: str) -> None:
    assert body_kinds("\n".join(["Pallets are ready.", line]))[-1] == NEW


@pytest.mark.parametrize(
    ("lines", "content"),
    [
        (
            ["Hi Mai,", "", "If you are not the right recipient for this order, please tell me who is.",
             "We need 500 units delivered by Nov 15 at USD 12.50 each.", "", "Thanks,", "Ming"],
            [2, 3],
        ),
        (["王总：", "", "本邮件所附报价仅供贵司参考，单价 12.5 美元，有效期到月底。", "订金 30%，余款发货前付清。", "", "谢谢"], [2, 3]),
        (["Hi Mai,", "This email is confidential: the new unit price is USD 12.50 from Dec 1.", "Please keep it internal."], [1, 2]),
        (["Warehouse notice:", "Any unauthorized use of the forklift will be fined USD 100.", "Gate 3 closes at 18:00 on Friday."], [0, 1, 2]),
        (["Hi Mai,", "Disclaimer: I have not checked with the factory yet.", "But the ETA should be Nov 15 and the price stays at USD 12.50."], [1, 2]),
        (["王总：", "价格表见邮件附件，仅限内部使用，请勿转发。"], [1]),
    ],
)
def test_review_disclaimer_lookalikes_are_content(lines: list[str], content: list[int]) -> None:
    got = body_kinds("\n".join(lines))
    assert [got[index] for index in content] == [NEW] * len(content)


def test_review_closing_after_a_content_line_that_starts_like_a_disclaimer() -> None:
    lines = ["Hi Mai,", "", "If you are not the right recipient for this order, please tell me who is.", "", "Thanks,", "Ming"]
    assert body_kinds("\n".join(lines))[-2:] == [SIGNATURE, SIGNATURE]


def test_review_bare_forward_header_stops_at_the_forwarded_text() -> None:
    text = "\n".join(
        [
            "FYI.",
            "",
            "---- Forwarded Message ----",
            "From Lin Hao<lin.hao@example.net>",
            "Date 11/03/2026 09:12",
            "To Chen Nan<chen.nan@example.com>",
            "From now on we ship on Mondays",
            "To be safe, book the truck two days ahead",
            "Contact desk@example.net for the new slots",
            "Price stays at USD 12.50.",
        ]
    )
    assert body_kinds(text, "Fwd: Slots") == [NEW, None] + [FORWARD_HEADER] * 4 + [FORWARDED] * 4
    text = "\n".join(["---------- Forwarded message ---------", "To whom it may concern: the dock closes at 18:00 on Friday.", "Date of loading is Nov 15."])
    assert body_kinds(text, "Fwd: Slots") == [FORWARD_HEADER, FORWARDED, FORWARDED]
    text = "\n".join(["---- Forwarded Message ----", "From Lin Hao<lin.hao@example.net>", "Date 11/03/2026 09:12", "Subject", "", "Please load 20 pallets on Friday."])
    assert body_kinds(text, "Fwd: Slots")[-1] == FORWARDED


def test_review_forward_separator_glued_to_the_header() -> None:
    text = "\n".join(
        ["FYI.", "", "---- Forwarded Message ----From Lin Hao<lin.hao@example.net> Date 11/03/2026 09:12", "Subject Slots",
         "Nov 15 is full, we can only load on Nov 16."]
    )
    result = classify_mail_body(text.split("\n"), "Fwd: Slots")
    assert [kind for kind, _ in result] == [NEW, None, FORWARD_HEADER, FORWARD_HEADER, FORWARDED]
    assert result[-1][1] == "Lin Hao<lin.hao@example.net>"


def test_review_relayed_from_keeps_names_with_field_words() -> None:
    for first in ("From Back To Basics Ltd<info@example.net>", "From Back To Basics Ltd<info@example.net> Date 11/03/2026 09:12"):
        text = "\n".join(["---- Forwarded Message ----", first, "Subject Samples", "Samples ship Monday."])
        assert classify_mail_body(text.split("\n"), "Fwd: Samples")[-1] == (FORWARDED, "Back To Basics Ltd<info@example.net>")


@pytest.mark.parametrize(
    ("lines", "subject"),
    [
        (["Pallets are ready.", "Thanks,", "zip" + " " * 3000 + "x"], "Hello"),
        (["Pallets are ready.", "Thanks,", "PC" + " " * 3000 + "x"], "Hello"),
        (["Pallets are ready.", "Thanks,", "No" + " " * 60000 + "x"], "Hello"),
        (["Pallets are ready."] + ["[cid:a.png] zip" + " " * 185 + "x"] * 3000, "Hello"),
        (["OK.", "---- Replied Message ----", "From x" + " " * 30000 + "y"], "Re: Hello"),
        (["OK.", "---- Forwarded Message ----", "From x" + " " * 30000 + "y"], "Fwd: Hello"),
        (["OK.", "---- Replied Message ----", "a" * 150000], "Re: Hello"),
        (["Pallets are ready.", "[cid:" * 30000], "Hello"),
    ],
)
def test_review_long_lines_take_linear_time(lines: list[str], subject: str) -> None:
    import time

    started = time.perf_counter()
    classify_mail_body(lines, subject)
    assert time.perf_counter() - started < 5
