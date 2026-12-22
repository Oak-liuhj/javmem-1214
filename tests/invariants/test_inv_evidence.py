"""隐式不变量（第六节随机那一张里归这边的一条）：证据一定是原句的一段，一定在要核的那几句里。

规矩（pipeline/verify.py 的 G1、pipeline/extract.py 换编号那一步）：写进账本的每一条证据，它的引文（照统一写法 fold 以后）
是它那一句原文的一段；那一句是这个窗口自己的正文（T 开头的那几句），不是带进来帮着理解的上文（C 开头的，上一包的末尾）。
体检时记的：前一半靠构造（G1 在原句里找得到才收），后一半只靠上一步换编号时打的 context_ref 记号，G1 自己不看。

怎么证（不随机，把 L3 会犯的几种错各造一条）：两包话（后一包的窗口带着前一包末尾当上文），假 L3 给每个窗口吐几条故意
引歪了的证据——照抄、前面带编号、前面带〔〕标注、指错了行（引文其实在另一句正文里）、一条引文跨两句、全角数字、哪儿都找
不到的、引的是上文那一句（编号也写上文的）、引的是上文那一句（编号写成正文的）——走真的 L4、写账。然后逐条看账本里的证据：
引文是那一句的一段；那一句不在上文里；该进隔离的（找不到的、引上文的）没进事实表；该收的（前六种）收了。
“跨两句”只在同一条消息里能跨（对话里每一行是一条消息），所以第六、七句放在同一条消息里。
"""

from __future__ import annotations

from collections.abc import Mapping

from helpers import World, build_packet
from test_write import day_packet, deliver, write

from javmem.application.extraction.verify import fold
from javmem.domain.extraction.window import Window

NAMES = "甲乙丙丁戊己庚辛"


def messages(word: str) -> tuple[str, ...]:
    """一包话：八句，第六、七句在同一条消息里（一条引文能跨的只有同一条消息里的几句）。"""
    said = [f"{name}{word} {n + 2} 号" + ("到货。" if word == "批" else "开票。") for n, name in enumerate(NAMES)]
    return (*(f"我：{one}" for one in said[:5]), f"我：{said[5]}{said[6]}", f"我：{said[7]}")


P1 = messages("批")
P2 = messages("队")
WIDE = str.maketrans("0123456789", "０１２３４５６７８９")
KEPT = ("照抄", "带编号", "带标注", "指错了行", "跨两句", "全角数字")
DROPPED = ("哪儿都没有", "引上文", "上文的话写正文的编号")


def phrase(text: str) -> str:
    return text.rstrip("。")


def cases(window: Window) -> dict[str, tuple[str, str, str]]:
    """这个窗口的几种引法：种类 → (写的编号, 引文, 事实的文字)。每种用自己的那一句，事实的文字就是那句话（别的规矩不挡）。"""
    targets = [line for line in window.lines if line.ref.startswith("T")]
    context = [line for line in window.lines if line.ref.startswith("C")]
    t = targets
    found = {
        "照抄": (t[0].ref, phrase(t[0].text), phrase(t[0].text)),
        "带编号": (t[1].ref, f"{t[1].ref} {phrase(t[1].text)}", phrase(t[1].text)),
        "带标注": (t[2].ref, f"〔引用〕{phrase(t[2].text)}", phrase(t[2].text)),
        "指错了行": (t[3].ref, phrase(t[4].text), phrase(t[4].text)),  # 引文其实在下一句
        "跨两句": (t[5].ref, f"{t[5].text}{phrase(t[6].text)}", f"{phrase(t[5].text)}，{phrase(t[6].text)}"),  # 同一条消息里的两句
        "全角数字": (t[7].ref, phrase(t[7].text).translate(WIDE), phrase(t[7].text)),
        "哪儿都没有": (t[0].ref, "壬批 11 号退货", "壬批 11 号退货"),
    }
    if len(context) >= 2:
        found["引上文"] = (context[-1].ref, phrase(context[-1].text), phrase(context[-1].text))
        found["上文的话写正文的编号"] = (t[0].ref, phrase(context[-2].text), phrase(context[-2].text))
    return found


def adversarial(window: Window) -> Mapping[str, object]:
    facts = [{"text": text, "subject": None, "attribute": None, "value": None, "occurred_at": None, "time_precision": "unknown",
              "certainty": "stated", "entities": [], "evidence": [{"ref": ref, "quote": quote}]}
             for ref, quote, text in cases(window).values()]
    return {"entities": [], "facts": facts, "relations": []}


def second_packet() -> str:
    """第二天那一包，包头写着接着第一天那一包（continues）：它的第一个窗口拿第一包的末尾几句当上文。"""
    body = "## 原话 · 2031-03-08 10:30–10:59\n" + "".join(f"- [10:{30 + n:02d}] {line}\n" for n, line in enumerate(P2))
    return build_packet(source="desk-bot", stamp="2031-03-08_2330", body=body, created_at="2031-03-08T23:30:00+08:00",
                        covers_from="2031-03-08T00:00:00+08:00", covers_to="2031-03-08T23:30:00+08:00", domain="[business]",
                        continues="2031-03-07_2330_desk-bot")


def test_evidence_is_a_piece_of_its_own_sentence(world: World) -> None:
    deliver(world, day_packet("2031-03-07", *P1), second_packet())
    seen: dict[str, dict[str, tuple[str, str, str]]] = {}

    def remember(window: Window) -> Mapping[str, object]:
        seen[window.window_id] = cases(window)
        return adversarial(window)

    write(world, remember).close()
    rows = world.rows(
        "SELECT f.content, e.quote, e.window_id, s.text, s.packet_id FROM evidence e JOIN facts f ON f.fact_id = e.fact_id"
        " JOIN raw_sentences s ON s.sentence_id = e.sentence_id AND s.revision = e.revision")
    assert rows, "一条证据都没写进去，这一回什么都没证"
    problems = []
    for row in rows:
        if fold(row["quote"]).strip() not in fold(row["text"]):
            problems.append(f"{row['content']}：引文不是那一句的一段")
        if row["window_id"].split("#", 1)[0] != row["packet_id"]:
            problems.append(f"{row['content']}：证据是上文里的那一句（{row['packet_id']}）")
    written = {(row["window_id"], row["content"]) for row in rows}  # 照窗口认：上文那一句在前一包里本来就是一条事实
    assert any(len(found) == len(KEPT) + len(DROPPED) for found in seen.values()), "没有一个窗口带着上文，引上文的那两种没走到"
    for window, found in seen.items():
        for kind, (_, _, text) in found.items():
            if kind in KEPT and (window, text) not in written:
                problems.append(f"{window} {kind}：该收的没收")
            if kind in DROPPED and (window, text) in written:
                problems.append(f"{window} {kind}：找不到、引上文的，这个窗口写进了事实表")
    assert not problems, problems
