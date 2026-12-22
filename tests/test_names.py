"""藏名字的边界（H3.23 A4）：名字接在一串英文、数字里的，这一整串要么换成占位，要么一个字不动，不留半截让人倒推；短的英文名碰巧是
别的英文单词的一段，那个单词不动。三处用的是同一份（javmem.domain.language.names）：查询返回的字、合并卡片发给模型以前换掉主人的名字，藏宁可多藏；
点名共享带出去的名字反过来，只认单独写着的，多问一句也不多带一个叫法。

前一半是点名的例子，后一半随机造名字、前后随便接什么，反复验（hypothesis）。名字、句子都是编的。
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter

import pytest
from helpers import World
from hypothesis import assume, example, given
from hypothesis import strategies as st
from query_world import relation
from share_world import build, fact_of
from test_query_view import one, view_of
from test_share_fact import ask, draft, share
from test_write import day_packet, deliver, l3_fact, write

from javmem.application.extraction.verify import fold, fold_map
from javmem.application.governance.withdraw import withdraw
from javmem.application.query import search as tools
from javmem.application.query.tools import entity_card, memory_search
from javmem.application.query.view import NO_NAME, mask_names
from javmem.domain.extraction.merge import name_key
from javmem.domain.language.names import name_spans

SHOWN = "〔某〕"  # 换上去的字（他现在写的名字）：不和名字、前后接的字重样
BLANK = NO_NAME  # 接在一串英文、数字里的：整串换成它，不换成他的名字


def masked(text: str, *names: str, seen: tuple[str, ...] = ()) -> str:
    return mask_names(text, {name_key(name): SHOWN for name in names}, {name_key(name) for name in seen})


# ---------- 点名的例子 ----------


@pytest.mark.parametrize(
    ("text", "name", "expected"),
    [
        # 挨着中文、标点、空白、下划线的
        ("说的是KVLT那家", "KVLT", "说的是〔某〕那家"),
        ("KVLT_报价_v2", "KVLT", "〔某〕_报价_v2"),
        ("Mai's order", "Mai", "〔某〕's order"),
        # 名字这一头是中文，旁边是字母、数字
        ("买了200远帆ADR", "远帆ADR", "买了200〔某〕"),
        ("ADR远帆2026年的合同", "ADR远帆", "〔某〕2026年的合同"),
        ("找K线甲乙丙X说的", "K线甲乙丙", "找〔某〕X说的"),
        # 不是字母、也不是数字的记号：照 NFKC 换成了 TM、II、TEL、1、2，别当成接着的字母、数字
        ("KVLT™的报价", "KVLT", "〔某〕™的报价"),
        ("KVLTⅡ期", "KVLT", "〔某〕Ⅱ期"),
        ("KVLT℡020", "KVLT", "〔某〕℡020"),
        ("3Z™ 的报价", "3Z", "〔某〕™ 的报价"),
        ("①2号楼漏水", "2号楼", "①〔某〕漏水"),
        ("②3Z 的报价", "3Z", "②〔某〕 的报价"),
        # 名字里的空格写成了点、横线、下划线
        ("发到 tran.mai@example.com", "Tran Mai", "发到 〔某〕@example.com"),
        ("看 tran_mai 那份", "Tran Mai", "看 〔某〕 那份"),
        ("Tran–Mai 到了", "Tran Mai", "〔某〕 到了"),
        ("约翰·奎隆说的", "约翰奎隆", "〔某〕说的"),
        # 看不见的字（零宽空格、软连字符）；音符拆开写的和合着写的
        ("KV\u200bLT 的报价", "KVLT", "〔某〕 的报价"),
        ("周\u00ad建华说的", "周建华", "〔某〕说的"),
        ("Zobe\u0301e 到了", "Zob\u00e9e", "〔某〕 到了"),
        ("Zob\u00e9e 到了", "Zobe\u0301e", "〔某〕 到了"),
    ],
)
def test_a_name_standing_alone_is_swapped(text: str, name: str, expected: str) -> None:
    assert masked(text, name) == expected


@pytest.mark.parametrize(
    ("text", "name", "expected"),
    [
        # 后面、前面紧挨数字
        ("给KVLT2026年的报价", "KVLT", f"给{BLANK}年的报价"),
        ("第3Kvlt Zorn的合同", "Kvlt Zorn", f"第{BLANK}的合同"),
        ("发到 tranmai88@example.com", "Tran Mai", f"发到 {BLANK}@example.com"),
        ("ＫＶＬＴ２０２６年的报价", "KVLT", f"{BLANK}年的报价"),
        # 大小写看得出接缝
        ("ZobADR 的报价", "Zob", f"{BLANK} 的报价"),
        ("KVLTs 的报价", "KVLT", f"{BLANK} 的报价"),
        ("3Zs 的报价", "3Z", f"{BLANK} 的报价"),
        ("ADRZob 的报价", "Zob", f"{BLANK} 的报价"),
        ("买了FCNkvlt", "KVLT", f"买了{BLANK}"),
        ("KvltADR2031年到期", "Kvlt", f"{BLANK}年到期"),
        # 一个现成的词：换成“老丁Talk”，认得这个词的一眼就看得出藏的是什么
        ("老丁在 ZobTalk 群里说周五交货", "Zob", f"老丁在 {BLANK} 群里说周五交货"),
        ("用 QuilBook 写的", "Quil", f"用 {BLANK} 写的"),
        ("ＺｏｂＰａｙ 付的", "Zob", f"{BLANK} 付的"),
        # 看不出接缝，名字长、名字带中文
        ("Zorblatson 公司的合同", "Zorblat", f"{BLANK} 公司的合同"),
        ("看 kvltzorngroup.com", "Kvlt Zorn", f"看 {BLANK}.com"),
        ("Kvlt Zornish 那家", "Kvlt Zorn", f"{BLANK} 那家"),
        ("远帆ADRS 的报价", "远帆ADR", f"{BLANK} 的报价"),
        # 长的号前面多了几位
        ("打 8613800138000", "13800138000", f"打 {BLANK}"),
    ],
)
def test_the_whole_run_around_a_name_goes(text: str, name: str, expected: str) -> None:
    """名字接在一串英文、数字里：整串换成不指人的占位。只换中间一段、换成他的名字，认得这个词的就倒推得出藏的是哪几个字。"""
    assert masked(text, name) == expected


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("有事发email", "Mai"),
        ("Please EMAIL me", "Mai"),
        ("ｅｍａｉｌ 发过去", "Mai"),
        ("Email 发过去", "Mail"),
        ("Zobé 来了", "Zob"),
        ("Linda 来了", "Li"),
        ("Zorblament 的事", "Zorbla"),
        ("Quilboard 到了", "Quil"),
        ("Tran Mai and Li", "Mai A"),  # 跨词凑出来的
        ("kazorb latim 那段", "Zorb Lat"),  # 长名字也会跨着几个词凑出来
        ("kazorb-latim 那段", "Zorb Lat"),
        ("a-i 那一列", "AI"),  # 太短的不管中间的点、横线
        ("参数是 zobs-quil", "Zob's Quil"),  # 名字自己带的撇、横线不去：不然撞上文件夹名、参数名
        ("QuilZorn 那份", "Quil-Zorn"),
        ("远帆1-2号楼", "远帆12"),  # 数字中间的横线、小数点不是可写可不写的
        ("KVLTⅡ期", "KVLTi"),  # Ⅱ 拆得出两个 i，可它是一个字
        ("ⅡKVLT", "ikvlt"),
        ("12号楼的钥匙", "2号楼"),
        ("12号院3单元501 漏水", "2号院3单元501"),  # 长，可也是另一个门牌
        ("单号 KVLT20319", "KVLT2031"),
        ("一共 12830 元", "283"),
        ("利率 0.05%", "5%"),
    ],
)
def test_another_word_or_number_is_left_whole(text: str, name: str) -> None:
    assert masked(text, name) == text


def test_the_shorter_hidden_name_is_still_hidden_when_the_longer_one_is_another_word() -> None:
    """“Mai Lin”里 maili 是跨词凑出来的，不换；可 mai 真写在那里，也要藏。原来最长的那个对不上，整处就放过了。"""
    assert masked("Mai Lin 说的", "Mai Li", "Mai") == "〔某〕 Lin 说的"
    assert masked("找12号楼", "2号楼", "号楼") == "找12〔某〕"
    assert masked("找ZobTalk", "Zob T", "Zob") == f"找{BLANK}"


def test_a_seen_name_keeps_nothing_hidden_unless_it_is_really_written_there() -> None:
    """看得到的名字护着叠住的那一段，可它自己要真写在那里：“KVLT ADR”里碰巧有 ta，不能因为它就把 KVLT 露出来。"""
    assert masked("KVLT ADR 的报价", "KVLT", seen=("TA",)) == "〔某〕 ADR 的报价"
    assert masked("TA 说 KVLT 到了", "KVLT", seen=("TA",)) == "TA 说 〔某〕 到了"
    assert masked("KVLT ADR 的报价", "KVLT", seen=("KVLT ADR",)) == "KVLT ADR 的报价"  # 整个在看得到的名字里：照旧不动
    assert masked("Tran Mai 到了", "Tran-Mai", seen=("Tran Mai",)) == "Tran Mai 到了"  # 只差一道横线，就是看得到的那一个
    assert masked("参数是 tran-mai", "Tran-Mai", seen=("Tran Mai",)) == "参数是 tran-mai"


def test_two_names_sharing_some_letters_leave_nothing_behind() -> None:
    """两个藏起来的名字叠住一半（“李明德”里的李明、明德），分不清写的是哪一个：一起换成占位，不留下半个名字。"""
    hidden = {"李明": "老李", "明德": "老明"}
    assert mask_names("李明德来了，李明走了", hidden, set()) == f"{BLANK}来了，老李走了"
    assert mask_names("李明德来了", dict(reversed(hidden.items())), set()) == f"{BLANK}来了"
    assert masked("哈哈哈来了", "哈哈") == "〔某〕来了"
    assert mask_names("找 ZobTalk", {"zob": "老丁", "zobtalk": "工作群"}, set()) == "找 工作群"  # 整个词自己就是一个名字
    assert mask_names("Tran Mai 到了", {"tran": "老陈", "tranmai": "老麦"}, set()) == "老麦 到了"  # 一个整个在另一个里面的，换长的


# ---------- 三处都从头走一遍 ----------

TRAN = {"key": "e1", "mention": "Mai", "name": "Tran Mai", "type": "人"}


def tran_facts(window):
    found = []
    for line in window.targets:
        text = line.text.rstrip("。")
        if text == "Mai 就是 Tran Mai":
            found.append(l3_fact(window, text, "Tran Mai 也叫 Mai", subject="e1", attribute="称呼", value="Mai"))
        if text == "Mai 的报价 2031 年 3 月到期":
            found.append(l3_fact(window, text, "Tran Mai2031年的报价3月到期", subject="e1", attribute="Tran Mai报价的到期日",
                                 value="2031年3月"))
    return {"entities": [TRAN], "facts": found}


def test_a_withdrawn_full_name_next_to_digits_does_not_come_back_in_an_answer(world: World) -> None:
    """撤回了“Mai 就是 Tran Mai”那一包，别的包里那条事实的字是 L3 写的，全名后面紧挨着年份：连年份整串换掉，哪个工具都不带出来。"""
    deliver(world, day_packet("2031-02-01", "我：Mai 就是 Tran Mai。"), day_packet("2031-02-02", "我：Mai 的报价 2031 年 3 月到期。"))
    write(world, tran_facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2031-02-01_2330_desk-bot"])
    with view_of(world) as view:
        item = view.fact_item(one(view, "SELECT * FROM facts"))
    assert item["content"] == f"{NO_NAME}年的报价3月到期" and item["fact"]["attribute"] == "Mai报价的到期日"
    answers = [memory_search({"query": "报价"}, settings=world.settings), entity_card({"entity": "Mai"}, settings=world.settings)]
    assert all(answer["result"] == "hit" for answer in answers)
    assert "tranmai" not in fold(json.dumps(answers, ensure_ascii=False))


@pytest.mark.parametrize(("full", "line", "word"), [
    ("Zob", "老丁在 ZobTalk 群里说周五交货", "ZobTalk"),
    ("Nam", "老丁在 VietNam 工厂说周五交货", "VietNam"),
    ("Ha", "老丁在 HaNoi 工厂说周五交货", "HaNoi"),
    ("KVLT", "老丁说KVLT2031年的单子周五交货", "KVLT2031"),
])
def test_an_answer_does_not_point_at_the_word_a_hidden_name_is_in(world: World, full: str, line: str, word: str) -> None:
    """撤回了“老丁就是 Zob”那一包，别的包里有 ZobTalk。写成“老丁Talk”，等于把撤回的那一句又说了一遍；写成占位，旁边又原样返回着那句原话，
    一比就知道藏的在 ZobTalk 里（复核）。那一整串原话里就有，一个字不动：返回的字、属性、值，按词找，主图那一道，都照这一份。"""
    def facts(window):
        found, name = [], "老丁"
        for item in window.targets:
            text = item.text.rstrip("。")
            if text == f"老丁就是 {full}":
                name = full
                found.append(l3_fact(window, text, f"{full} 也叫老丁", subject="e1", attribute="称呼", value="老丁"))
            if text == line:
                found.append(l3_fact(window, text, text, subject="e1", attribute=f"{word}的交货日", value=f"周五，{word}"))
        return {"entities": [{"key": "e1", "mention": "老丁", "name": name, "type": "人"}], "facts": found}

    deliver(world, day_packet("2031-02-01", f"我：老丁就是 {full}。"), day_packet("2031-02-02", f"我：{line}。"))
    write(world, facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2031-02-01_2330_desk-bot"])
    with view_of(world) as view:
        row = one(view, "SELECT * FROM facts")
        item = view.fact_item(row)
        assert tools._hidden_in(view, [("fact", row["fact_id"], row["content"])]) == set()
        assert tools._gain_facts(view, "老丁")  # 账上的叫法是藏着的：照旧认得出
    assert item["content"] == item["evidence"][0]["quote"].rstrip("。") == line
    assert (item["fact"]["attribute"], item["fact"]["value"]) == (f"{word}的交货日", f"周五，{word}")
    for query in ("交货", word):
        answer = memory_search({"query": query}, settings=world.settings)
        assert [one["content"] for one in answer["items"]] == [line] and answer["answered_from"] == "graph"


@pytest.mark.parametrize("sql", ["UPDATE raw_sentences SET withdrawn_at = '2031-02-04T00:00:00+08:00' WHERE text LIKE '%ZobTalk%'",
                                 "UPDATE packets SET partitions = '[\"finance\"]' WHERE packet_id LIKE '2031-02-02%'"], ids=["withdrawn", "unseen"])
def test_a_line_taken_back_no_longer_keeps_its_word_in_the_open(world: World, sql: str) -> None:
    """写着 ZobTalk 的那一句撤回了、它那一包看不到了，事实还靠别的句子在：原句不返回了，那一串照样换成占位。这里直接改账本，看这一道自己
    认不认。"""
    line = "老丁在 ZobTalk 群里说周五交货"

    def facts(window):
        found, name = [], "老丁"
        for item in window.targets:
            text = item.text.rstrip("。")
            if text == "老丁就是 Zob":
                name = "Zob"
                found.append(l3_fact(window, text, "Zob 也叫老丁", subject="e1", attribute="称呼", value="老丁"))
            if "周五交货" in text:
                found.append(l3_fact(window, text, line, subject="e1", attribute="交货", value="周五"))
        return {"entities": [{"key": "e1", "mention": "老丁", "name": name, "type": "人"}], "facts": found}

    deliver(world, day_packet("2031-02-01", "我：老丁就是 Zob。"), day_packet("2031-02-02", f"我：{line}。"),
            day_packet("2031-02-03", "我：老丁说周五交货。"))
    write(world, facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2031-02-01_2330_desk-bot"])
    with view_of(world) as view:
        assert view.fact_item(one(view, "SELECT * FROM facts"))["content"] == line
    world.execute(sql)
    with view_of(world) as view:
        assert view.fact_item(one(view, "SELECT * FROM facts"))["content"] == f"老丁在 {NO_NAME} 群里说周五交货"


def test_a_relations_own_words_are_read_the_same_way(world: World) -> None:
    """关系的几栏字（亲属说法、暂停条件）也照那条关系自己的原句看。"""
    lin = {"key": "e2", "mention": "小林", "name": "小林", "type": "人"}

    def extract(window):
        found, relations, name = [], [], "老丁"
        for line in window.targets:
            text = line.text.rstrip("。")
            if text == "老丁就是 Zob":
                name = "Zob"
                found.append(l3_fact(window, text, "Zob 也叫老丁", subject="e1", attribute="称呼", value="老丁"))
            if "表弟" in text:
                relations.append(relation(lin, "亲属", {"key": "e1", "mention": "老丁", "name": name, "type": "人"}, (line.ref, text),
                                          kinship="ZobTalk 群里认的表弟"))
        return {"entities": [{"key": "e1", "mention": "老丁", "name": name, "type": "人"}, lin], "facts": found, "relations": relations}

    deliver(world, day_packet("2031-02-01", "我：老丁就是 Zob。"), day_packet("2031-02-02", "我：小林是老丁在 ZobTalk 群里认的表弟。"))
    write(world, extract).close()
    world.execute("UPDATE relations SET state = 'paused', pause_condition = '等 ZobTalk 群里定，ZobPay 到账'")
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2031-02-01_2330_desk-bot"])
    with view_of(world) as view:
        item = view.relation_item(one(view, "SELECT * FROM relations"))
    assert item["content"] == "小林 亲属（ZobTalk 群里认的表弟） 老丁"
    assert item["relation"]["pause_condition"] == f"等 ZobTalk 群里定，{NO_NAME} 到账"  # 原句里没有 ZobPay


def test_a_word_only_the_ledger_wrote_is_still_replaced_whole(world: World) -> None:
    """那一串是 L3 自己连起来写的，原话里没有：照旧整串换成占位；按词找、主图那一道也当它藏着。"""
    def facts(window):
        found, name = [], "老丁"
        for item in window.targets:
            text = item.text.rstrip("。")
            if text == "老丁就是 Zob":
                name = "Zob"
                found.append(l3_fact(window, text, "Zob 也叫老丁", subject="e1", attribute="称呼", value="老丁"))
            if text.startswith("老丁在群里说"):
                found.append(l3_fact(window, text, "老丁在 ZobTalk 群里说周五交货", subject="e1", attribute="交货", value="周五"))
        return {"entities": [{"key": "e1", "mention": "老丁", "name": name, "type": "人"}], "facts": found}

    deliver(world, day_packet("2031-02-01", "我：老丁就是 Zob。"), day_packet("2031-02-02", "我：老丁在群里说周五交货，ZobTalker 不算。"))
    write(world, facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2031-02-01_2330_desk-bot"])
    with view_of(world) as view:
        row = one(view, "SELECT * FROM facts")
        assert view.fact_item(row)["content"] == f"老丁在 {NO_NAME} 群里说周五交货"  # 原话里是 ZobTalker，不是同一串
        assert tools._hidden_in(view, [("fact", row["fact_id"], row["content"])]) == {("fact", row["fact_id"])}
    assert "ZobTalk 群" not in json.dumps(memory_search({"query": "交货"}, settings=world.settings), ensure_ascii=False)


def test_what_was_shared_reads_like_the_owner_approved_it(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """共享出去的那一条：主人点过头的原话里有 ZobTalk，通用区看到的就是那句话，不在旁边另给一份打了占位的（那就把业务区才有的叫法指出来了）。"""
    text = "老周十二月起在示例物流的 ZobTalk 群里上班"
    world = build(tmp_path, monkeypatch)
    origin = fact_of(world, "工作单位", "business")
    alias(world, world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", origin)[0][0], "Zob")
    share(world, origin, text=text)
    (item,) = ask(world, "general-bot", memory_search, {"query": "示例物流"})["items"]
    assert item["content"] == item["evidence"][0]["quote"] == text


def test_the_same_run_means_the_same_whole_run() -> None:
    """“一模一样的一串”：整串都对得上才算，大小写、全角、中间隔着空白的照比对写法；原句里只有半截、多几个字的不算。"""
    def seen(text: str, name: str, *said: str) -> str:
        return mask_names(text, {name_key(name): SHOWN}, set(), lambda: said)

    assert seen("找 ZobTalk", "Zob", "别的一句", "找 ＺｏｂＴａｌｋ 那边") == "找 ZobTalk"
    assert seen("Tran Mai2031年的报价", "Tran Mai", "看 Tran Mai2031年的报价") == "Tran Mai2031年的报价"
    assert seen("找 ZobTalk", "Zob", "找 ZobTalker", "Talk 那边", "Zob") == f"找 {BLANK}"
    assert seen("Zob 在 ZobTalk", "Zob", "ZobTalk 里说的") == "〔某〕 在 ZobTalk"  # 单独写着的照换


def test_a_long_run_full_of_names_does_not_take_for_ever() -> None:
    """一长串里名字反复出现：每一处都从头扩到整串的话是平方的，两万字要半分钟（复核量过）。"""
    began = time.perf_counter()
    assert mask_names("zorblat" * 3000, {"zorblat": SHOWN}, set()) == BLANK
    assert mask_names("a" * 6000 + " 到了", {"a" * 8: SHOWN}, set()) == f"{BLANK} 到了"
    assert time.perf_counter() - began < 5


@pytest.mark.parametrize(("name", "spellings"), [("Tran Mai", ("Tran Mai", "tran.mai", "Tran-Mai")), ("Tran-Mai", ("Tran-Mai", "TRAN-MAI", "tran-mai"))])
def test_two_spellings_that_read_the_same_are_both_found(world: World, name: str, spellings: tuple[str, ...]) -> None:
    """账上写的是“给Tran Mai写信”“给tran.mai写信”，返回的都是“给阿麦小姐写信”：拿“小姐”去查，两条都要查得到，不然一查就知道底下写的不一样。
    名字自己带着横线的也一样。"""
    def facts(window):
        found = []
        for line in window.targets:
            text = line.text.rstrip("。")
            if text == f"阿麦小姐就是 {name}":
                found.append(l3_fact(window, text, f"{name} 也叫阿麦小姐", subject="e1", attribute="称呼", value="阿麦小姐"))
            for number, spelled in zip("一二三", spellings):
                if text == f"周{number}给阿麦小姐写信":
                    found.append(l3_fact(window, text, f"周{number}给{spelled}写信", subject="e1", attribute=f"周{number}的事", value="写信"))
        return {"entities": [{"key": "e1", "mention": "阿麦小姐", "name": name, "type": "人"}], "facts": found}

    deliver(world, day_packet("2031-02-01", f"我：阿麦小姐就是 {name}。"),
            *(day_packet(f"2031-02-0{day}", f"我：周{number}给阿麦小姐写信。") for day, number in ((2, "一"), (3, "二"), (4, "三"))))
    write(world, facts).close()
    world = world.as_caller("desk-bot")
    withdraw(world.settings, "prod", packets=["2031-02-01_2330_desk-bot"])
    answer = memory_search({"query": "小姐"}, settings=world.settings)
    assert sorted(one["content"] for one in answer["items"]) == ["周一给阿麦小姐写信", "周三给阿麦小姐写信", "周二给阿麦小姐写信"]


def alias(world: World, entity_id: str, name: str) -> None:
    world.execute("INSERT INTO aliases (alias_id, entity_id, alias, status, created_at, alias_key) VALUES"
                  " ('Atest', ?, ?, 'verified', '2026-12-01T00:00:00+08:00', ?)", entity_id, name, name_key(name))


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Zob", "老周十二月起在示例物流的 ZobTalk 群里上班"),
        ("Quil", "老周十二月起拿 QuilBook 在示例物流上班"),
        ("Zorblat", "老周十二月起在示例物流接 Zorblatson 的单子"),
        ("13800138000", "老周十二月起在示例物流值班，打 8613800138000"),
        ("Mai", "老周十二月起在示例物流上班，工号Mai2026"),
        ("远帆ADR", "老周十二月起在示例物流上班，买了200远帆ADR"),
        ("Tran Mai", "老周十二月起在示例物流上班，写信到 tran.mai"),
    ],
)
def test_sharing_does_not_carry_out_a_name_that_is_not_written_there(
    tmp_path, monkeypatch: pytest.MonkeyPatch, name: str, text: str
) -> None:
    """点名共享：话里只有装着它的一串，没有单独写它。卡上不列，也不记成叫法：不然点了头，通用区拿这个叫法就查得到他。"""
    world = build(tmp_path, monkeypatch)
    origin = fact_of(world, "工作单位", "business")
    alias(world, world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", origin)[0][0], name)
    assert name not in [use.name for use in draft(world, origin, text=text).names]
    share(world, origin, text=text)
    assert world.rows("SELECT 1 FROM evidence AS v JOIN aliases AS a ON a.alias_id = v.alias_id WHERE a.alias = ?", name) == []
    assert ask(world, "general-bot", entity_card, {"entity": name})["result"] == "none"
    assert ask(world, "general-bot", entity_card, {"entity": "老周"})["result"] == "hit"


def test_a_shared_sentence_with_the_name_stuck_to_digits_is_asked_about(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """名字后面紧挨着年份，说不准写的是不是他：多问一句（卡上说“没写他的名字”），不多带一个叫法。隔开写就认。"""
    world = build(tmp_path, monkeypatch)
    origin = fact_of(world, "工作单位", "business")
    subject = world.rows("SELECT subject_entity_id FROM facts WHERE fact_id = ?", origin)[0][0]
    alias(world, subject, "Mai")
    stuck = draft(world, origin, text="Mai2026年12月起在示例物流上班")
    assert "Mai" not in [use.name for use in stuck.names] and subject in [entity for entity, _ in stuck.unnamed]
    apart = draft(world, origin, text="Mai 2026年12月起在示例物流上班")
    assert "Mai" in [use.name for use in apart.names] and subject not in [entity for entity, _ in apart.unnamed]
    share(world, origin, text="Mai 2026年12月起在示例物流上班")
    quotes = world.rows("SELECT v.quote FROM evidence AS v JOIN aliases AS a ON a.alias_id = v.alias_id WHERE a.alias = 'Mai'")
    assert [row[0] for row in quotes] == ["Mai"]
    found = ask(world, "general-bot", memory_search, {"query": "示例物流"})
    assert [item["content"] for item in found["items"]] == ["Mai 2026年12月起在示例物流上班"]


# ---------- 随机造 ----------

HAN = "远帆周建华甲乙丙松岚的说在年号楼"
LETTERS = "abcdefghijklmnopqrstuvwxyz"
words = st.text(LETTERS, min_size=1, max_size=6)
latin_names = st.one_of(st.text(LETTERS, min_size=2, max_size=10), st.lists(words, min_size=2, max_size=3).map(" ".join))
han_names = st.text(HAN, min_size=2, max_size=4)
mixed_names = st.tuples(st.text(HAN, min_size=1, max_size=2), st.text(LETTERS + "0123456789", min_size=1, max_size=3), st.booleans()).map(
    lambda one: one[0] + one[1] if one[2] else one[1] + one[0])
numbers = st.text("0123456789", min_size=2, max_size=9)
names = st.one_of(latin_names, han_names, mixed_names, numbers)
# 前后随便接什么：同一种字、别的字、数字、下划线、标点、空白、全角、表情
around = st.text(st.sampled_from(LETTERS + LETTERS.upper() + "0123456789_-.,'@/  　，。（）“”Ａ９é🙂™Ⅱ①℡\u200b" + HAN), max_size=8)


@st.composite
def spelled(draw, source=names) -> tuple[str, str]:
    """一个名字，和它在字里的一种写法：大小写、全角随便换，字中间随便插空白。"""
    name = draw(source)
    written = []
    for char in name:
        way = draw(st.sampled_from(("same", "same", "same", "upper", "full", "space")))
        if way == "upper":
            char = char.upper()
        elif way == "full" and "!" <= char <= "~":
            char = chr(ord(char) + 0xFEE0)
        written.append(char + (" " if way == "space" else ""))
    return name, "".join(written)


def half(char: str) -> str:
    """全角的换成半角，别的原样（™、① 这类不是字母、数字）；大小写不分。"""
    return (chr(ord(char) - 0xFEE0) if "！" <= char <= "～" else char).lower()


def left_over(text: str, name: str) -> list[str]:
    """换完还剩下的、说不过去的那几处。说得过去的都是别的词、别的数里碰巧有这几个字：一头数字接着数字（长的、全是数字的号不算）；名字短
    （六个字以内）、没有中文，一头字母接着字母；隔着别的字、两头都是字母接着字母。照规矩另写一遍，不照代码：笨，可一眼看得懂。"""
    key, bad = name_key(name), []
    text = text.replace("\u200b", "")  # 看不见的字当没有
    for begin in range(len(text)):
        grown, finish = "", begin
        while finish < len(text) and len(grown) < len(key) and not (finish == begin and not fold(text[begin])):
            grown, finish = grown + fold(text[finish]), finish + 1
        if grown != key or not key:
            continue
        sides = [half(text[begin - 1]) + half(text[begin]) if begin else "", half(text[finish - 1]) + (half(text[finish]) if finish < len(text) else "")]
        digits = any(re.fullmatch("[0-9]{2}", side) for side in sides)
        letters = sum(bool(re.fullmatch("[a-zé]{2}", side)) for side in sides)
        spread = not text[begin:finish].isalnum()
        another_number = digits and not (key.isdigit() and len(key) > 6)
        another_word = letters and key.isascii() and len(key) <= 6 or letters == 2 and spread
        if not another_number and not another_word:
            bad.append(text[max(0, begin - 3) : finish + 3])
    return bad


def rest(out: str) -> list[str]:
    """换完没动的那几段。"""
    return re.split(f"{re.escape(SHOWN)}|{re.escape(BLANK)}", out)


@given(one=spelled(), before=around, after=around)
@example(one=("kvlt", "KVLT"), before="给", after="2026年的报价")
@example(one=("远帆adr", "远帆ADR"), before="买了200", after="")
@example(one=("tran mai", "Tran Mai"), before="", after="ne")
@example(one=("kvlt", "KVLT"), before="", after="™的报价")
@example(one=("2号楼", "2号楼"), before="①", after="漏水")
def test_whatever_is_around_it_the_name_is_gone(one: tuple[str, str], before: str, after: str) -> None:
    name, written = one
    if len(name_key(name)) >= 2:
        assert left_over(masked(before + written + after, name), name) == []


def runs(text: str) -> Counter[str]:
    """里面每一串连着的英文、数字。"""
    return Counter(re.findall("[0-9a-zé]+", "".join(half(char) if fold(char) else " " for char in text)))


@given(hidden=st.lists(spelled(), min_size=1, max_size=3), seen=st.lists(names, max_size=2), gaps=st.lists(around, min_size=4, max_size=4))
@example(hidden=[("zob", "Zob")], seen=[], gaps=["找 ", "Talk 群", "", ""])
@example(hidden=[("kvlt", "KVLT")], seen=[], gaps=["给", "2026年的报价", "", ""])
@example(hidden=[("zob", "Zob")], seen=["pay"], gaps=["", "Pay 付的", "", ""])
def test_nothing_left_hints_at_what_was_hidden(hidden: list[tuple[str, str]], seen: list[str], gaps: list[str]) -> None:
    """换完以后，剩下的字里看不出原来的名字：剩下的每一串英文、数字，原文里就是完整的一串，没有哪一串只剩半截。"""
    text = gaps[0] + "".join(written + gap for (_, written), gap in zip(hidden, gaps[1:], strict=False))
    out = masked(text, *[name for name, _ in hidden if len(name_key(name)) >= 2], seen=tuple(seen))
    assert runs(" ".join(rest(out))) <= runs(text)


@given(one=spelled(), before=around, after=around)
def test_only_the_name_itself_is_swapped(one: tuple[str, str], before: str, after: str) -> None:
    """没换的几段原样、先后不变；换成他的名字的就是名字那几个字，换成占位的是装着它的一整串英文、数字。"""
    name, written = one
    text = before + written + after
    key = name_key(name)
    spots = [match.start() for match in re.finditer(f"(?={re.escape(key)})", fold(text))]
    assume(len(key) >= 2 and all(second - first >= len(key) for first, second in zip(spots, spots[1:], strict=False)))  # 自己叠自己的另外钉
    out = masked(text, name)
    pieces = rest(out)
    assert text.startswith(pieces[0]) and text.endswith(pieces[-1])
    loose = r"[-._'\u200b]*".join(map(re.escape, key)) + "\u200b*"
    ways = {SHOWN: loose, BLANK: rf"[\w\u200b]*{loose}[\w\u200b]*"}
    swapped = re.findall(f"{re.escape(SHOWN)}|{re.escape(BLANK)}", out)
    pattern = re.escape(fold(pieces[0])) + "".join(ways[way] + re.escape(fold(piece)) for way, piece in zip(swapped, pieces[1:], strict=True))
    assert re.fullmatch(pattern, fold(text))


@given(
    name=st.text(LETTERS + "0123456789", min_size=2, max_size=10),
    before=st.text(LETTERS + LETTERS.upper() + "0123456789", max_size=6),
    after=st.text(LETTERS + LETTERS.upper() + "0123456789", max_size=6),
    caps=st.lists(st.booleans(), min_size=10, max_size=10),
)
@example(name="zob", before="", after="Talk", caps=[True, *[False] * 9])
@example(name="zorblat", before="", after="son", caps=[True, *[False] * 9])
@example(name="kvlt", before="", after="2026", caps=[True] * 10)
def test_a_run_is_left_whole_or_goes_as_a_whole(name: str, before: str, after: str, caps: list[bool]) -> None:
    """名字接在一串英文、数字里，大小写随便：这一串要么一个字不动，要么整串换成占位。不留半截，也不写出他的名字。"""
    if before or after:
        word = before + "".join(char.upper() if up else char for char, up in zip(name, caps, strict=False)) + after
        for text, hidden in ((word, BLANK), (f"给 {word} 的报价", f"给 {BLANK} 的报价"), (f"给{word}的报价", f"给{BLANK}的报价")):
            assert masked(text, name) in (text, hidden)


@given(
    name=st.text(LETTERS, min_size=2, max_size=6),
    before=st.text(LETTERS, max_size=6),
    after=st.text(LETTERS, max_size=6),
    way=st.sampled_from((str.lower, str.upper, str.capitalize)),
)
@example(name="mai", before="e", after="l", way=str.lower)
@example(name="zorbla", before="", after="ment", way=str.capitalize)
@example(name="mail", before="e", after="", way=str.capitalize)
def test_a_longer_word_is_never_broken_by_a_short_name(name: str, before: str, after: str, way) -> None:
    """一个整词（全小写、全大写、只有首字母大写）里碰巧有一个短名字，这个词一个字不动。"""
    if before or after:
        word = way(before + name + after)
        for text in (word, f"给{word}的报价", f"2 {word}, 3"):
            assert masked(text, name) == text


@given(name=st.text("0123456789", min_size=2, max_size=6), before=st.text("0123456789", max_size=6), after=st.text("0123456789", max_size=6))
def test_a_longer_number_is_never_broken_by_a_short_number(name: str, before: str, after: str) -> None:
    if before or after:
        text = f"一共 {before}{name}{after} 元"
        assert masked(text, name) == text


@given(hidden=st.lists(spelled(), min_size=1, max_size=4), gaps=st.lists(around, min_size=5, max_size=5))
@example(hidden=[("mai", "Mai"), ("mai li", "Mai Li")], gaps=["", "n ", "", "", ""])
@example(hidden=[("li", "li"), ("kvlt zorn", "kvltzorn")], gaps=["", "", "", "", ""])
def test_several_names_at_once_hide_every_one_of_them(hidden: list[tuple[str, str]], gaps: list[str]) -> None:
    """几个名字一起藏：有的是另一个的开头，有的紧挨在一起（旁边的换掉以后，它就单独露在那里了）。换完一段一段看，一个都不剩。"""
    several = [name for name, _ in hidden if len(name_key(name)) >= 2]
    text = gaps[0] + "".join(written + gap for (_, written), gap in zip(hidden, gaps[1:], strict=False))
    for piece in rest(masked(text, *several)):
        for name in several:
            assert left_over(piece, name) == []


@given(name=latin_names, other=latin_names, before=around, between=around, after=around)
@example(name="kvlt", other="ta", before="", between=" ADR", after="")
def test_a_seen_name_that_is_not_really_written_there_changes_nothing(name: str, other: str, before: str, between: str, after: str) -> None:
    """看得到的名字只是碰巧凑得出来、没真写在那里，藏不藏和没有它一样。"""
    text = (before + name + between + after).lower()
    key = name_key(other)
    if key and key != name_key(name) and (key not in fold(text) or not left_over(text, other)):
        assert masked(text, name, seen=(other,)) == masked(text, name)


def as_at_first(text: str, key: str) -> set[tuple[int, int]]:
    """点名共享最早怎么认（H3.4）：名字里有英文、数字的，两头都不能挨着英文、数字；没有的不看。"""
    folded, where = fold_map(text)
    spans = {(where[match.start()], where[match.start() + len(key) - 1] + 1) for match in re.finditer(f"(?={re.escape(key)})", folded)}
    return {(begin, finish) for begin, finish in spans
            if not re.search("[A-Za-z0-9]", text[begin:finish]) or not re.search("[A-Za-z0-9]", text[max(0, begin - 1) : begin] + text[finish : finish + 1])}


@given(one=spelled(), before=around, after=around)
@example(one=("zob", "Zob"), before="", after="Talk")
@example(one=("mai", "Mai"), before="", after="2026年")
@example(one=("远帆adr", "远帆ADR"), before="200", after="")
@example(one=("kvlt", "KVLT"), before="", after="Ａ")
@example(one=("kvlt", "KVLT"), before="", after="\u200b2026年")
@example(one=("zob", "Zob"), before="", after="\u0301 到了")
def test_sharing_never_counts_more_than_it_did_at_first(one: tuple[str, str], before: str, after: str) -> None:
    """点名共享认“带出去的名字”：只会比最早的规矩严（全角、带音符的也算挨着），不会多认一个。认了的，别的身份那边也一定藏。"""
    name, written = one
    text = before + written + after
    key = name_key(name)
    if len(key) >= 2:
        spans, first = set(name_spans(text, key)), as_at_first(text, key)
        assert spans <= first  # 原来的规矩只看半角的
        assert all(re.search("[０-９Ａ-Ｚａ-ｚé\u200b\u0301]", text[max(0, begin - 1) : finish + 1]) for begin, finish in first - spans)
        assert not spans or masked(text, name) != text
