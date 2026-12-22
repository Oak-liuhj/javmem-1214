"""打分测试用的编的一套（减肥块 6 从 test_scoring.py 原样搬过来，打分的测试跟着 extra 走，属性测试规37 也用它）：三个单元的
金标准、实体表、一边的抽取结果。名字、句子都是编的。"""

from __future__ import annotations

P = "2026-11-01_2330_desk-bot"
Q = "2026-11-05_2330_desk-bot"
MAIL = "2026-11-02_1800_mail-sales-a"


def sid(tail: str, packet: str = P) -> str:
    return f"{packet}#{tail}"


def ev(tail: str, packet: str = P, role: str | None = None, sentence: str = "") -> dict[str, object]:
    out: dict[str, object] = {"sid": sid(tail, packet), "quote": "", "sentence": sentence or f"编的第 {tail} 句。"}
    if role:
        out["role"] = role
    return out


def item(item_id: str, kind: str, subject: tuple[str, str], evidence: list[dict[str, object]], **fields: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": item_id, "type": kind, "content": fields.pop("content", f"编的条目 {item_id}。"),
        "subject": {"name": subject[0], "type": subject[1]}, "evidence": evidence,
        "when": fields.pop("when", {"from": None, "to": None, "precision": "unknown", "basis": "不清楚"}),
        "certainty": "原话", "speaker": "主人", "flags": fields.pop("flags", []), "refs": [], "unsure": False,
        "important": False, "note": "",
    }
    base.update(fields)
    return base


def unit(name: str, packets: list[str], items: list[dict[str, object]], kind: str = "dialog", **extra: object) -> dict[str, object]:
    return {"schema": "javmem-gold-prelabel/1", "unit": name, "unit_kind": kind, "title": "编的单元", "packets": packets,
            "revisions": {p: 1 for p in packets}, "not_labeled": extra.pop("not_labeled", []),
            "new_entities": extra.pop("new_entities", []), "items": items, **extra}


OWNER = ("主人", "人")
FAR = ("远帆", "公司或机构")
FAR_ADR = ("远帆 ADR", "资产")
HE = ("林小禾", "人")


def gold_units() -> list[dict[str, object]]:
    u1 = unit("U1", [P], [
        item("U1-F001", "fact", FAR, [ev("1.1.1")], fact_class="事实", attribute="出货日期", value="2026-11-15",
             content="远帆的出货日期定在 2026-11-15。"),
        item("U1-F002", "fact", OWNER, [ev("1.4.1")], fact_class="主人的偏好和规矩", attribute="报价格式",
             value="先给草稿再外发", content="主人的规矩：报价先给草稿再外发。"),
        item("U1-F003", "fact", FAR, [ev("1.5.1")], fact_class="事实", attribute="付款方式", value="电汇",
             flags=["only_in_quote"]),
        item("U1-R001", "relation", OWNER, [ev("1.6.1")], relation="持有", object={"name": FAR_ADR[0], "type": FAR_ADR[1]},
             fields={}, state="生效", when={"from": "2026-10-13", "to": None, "precision": "day", "basis": "交割日"}),
        item("U1-R002", "relation", HE, [ev("1.7.1")], relation="亲属", object={"name": "主人", "type": "人"},
             fields={"kinship": "妻子"}, state="生效"),
        item("U1-S101", "change", FAR_ADR, [ev("1.2.1", role="before"), ev("1.3.1", role="after")],
             content="远帆 ADR 的报价从 12.5 改成 13.0。",
             change={"kind": "价格变了", "soft": False, "target": "报价", "before": "12.5", "after": "13.0", "is_change": True},
             when={"from": "2026-11-01 10:32", "to": None, "precision": "minute", "basis": "说话那天"}),
        item("U1-S102", "change", OWNER, [ev("1.8.1", role="after")], content="持有远帆 ADR 只是说明白了。",
             change={"kind": "说明白了（不算变化）", "soft": False, "target": "持有", "before": "持有", "after": "持有",
                     "is_change": False},
             when={"from": "2026-11-01 10:37", "to": None, "precision": "minute", "basis": "说话那天"}, links=["U1-R001"]),
        item("U1-A001", "alias", FAR, [ev("1.1.1")], alias={"mention": "远帆有限公司", "entity": "远帆", "entity_type": "公司或机构", "kind": "别名"}),
        item("U1-A002", "alias", FAR, [ev("1.9.1")], alias={"mention": "远帆物流", "entity": "远帆", "entity_type": "公司或机构", "kind": "不是同一个"}),
        item("U1-A003", "alias", HE, [ev("1.7.1")], alias={"mention": "小禾", "entity": "林小禾", "entity_type": "人", "kind": "简称"}),
    ], not_labeled=[{"range": ["2.1.1", "2.3.1"], "reason": "编的：记忆系统自己的活"}])
    u2 = unit("U2", [Q], [
        item("U2-R001", "relation", OWNER, [ev("1.3.1", Q)], relation="持有", object={"name": FAR_ADR[0], "type": FAR_ADR[1]},
             fields={}, state="生效", flags=["追加证据"], when={"from": "2026-10", "to": None, "precision": "month", "basis": "约"}),
        item("U2-F001", "fact", FAR_ADR, [ev("1.1.1", Q)], fact_class="和主人有关的行情", attribute="收盘价", value="13.2",
             content="远帆 ADR 收盘 13.2。"),
        item("U2-S201", "change", FAR_ADR, [ev("1.2.1", Q, role="after")], content="远帆 ADR 的收盘价只是说明白了。",
             change={"kind": "说明白了（不算变化）", "soft": False, "target": "收盘价", "before": "13.2", "after": "13.2",
                     "is_change": False},
             when={"from": "2026-11-05 10:31", "to": None, "precision": "minute", "basis": "说话那天"}),
    ])
    m9 = unit("M9", [MAIL], [item("M9-F001", "fact", FAR, [ev("1.1.1", MAIL)], fact_class="事实")], kind="mail_thread",
              thread_id="<thread@example.org>")
    return [u1, u2, m9]


ENTITY_TABLE = {
    "schema": "javmem-gold-entities/1",
    "entities": [
        {"name": "主人", "type": "人", "aliases": ["包里说话人“我”"], "from": "底表"},
        {"name": "远帆", "type": "公司或机构", "aliases": ["远帆集团"], "from": "底表"},
        {"name": "远帆 ADR", "type": "资产", "aliases": ["YF"], "from": "底表"},
        {"name": "林小禾", "type": "人", "aliases": [], "from": "底表"},
    ],
}


def side_dict(name: str = "编的一边") -> dict[str, object]:
    from javmem.domain.comparison.common import FORMAT  # 打分在额外那一份里（减肥块 6）：用到才 import

    return {
        "format": FORMAT,
        "side": name,
        "packets": [P, Q],
        "entities": [
            {"id": "e1", "name": "主人", "type": "人"},
            {"id": "e2", "name": "远帆", "type": "公司或机构", "aliases": ["远帆有限公司"]},
            {"id": "e3", "name": "远帆ADR（YF）", "type": "资产"},
            {"id": "e4", "name": "林小禾", "type": "人"},
            {"id": "e5", "name": "远帆物流", "type": "公司或机构"},
            {"id": "e6", "name": "某个编的基金", "type": "资产"},
        ],
        "facts": [
            {"id": "f1", "text": "远帆的出货日期是 2026-11-15。", "subject": "e2", "attribute": "出货日期", "value": "2026-11-15",
             "evidence": [sid("1.1.1")]},
            {"id": "f2", "text": "主人早上喝了一杯热的豆浆。", "subject": "e1", "evidence": [sid("1.10.1")]},
            {"id": "f3", "text": "不标的那一段里的一句。", "evidence": [sid("2.2.1")]},
            {"id": "f4", "text": "远帆 ADR 的报价是 12.5。", "subject": "e3", "attribute": "报价", "value": "12.5",
             "evidence": [sid("1.2.1")], "state": "被替代", "superseded_by": "f5"},
            {"id": "f5", "text": "远帆 ADR 的报价改成 13.0。", "subject": "e3", "attribute": "报价", "value": "13.0",
             "evidence": [sid("1.3.1")]},
            {"id": "f6", "text": "远帆 ADR 收盘 13.2。", "subject": "e3", "attribute": "收盘价", "value": "13.2",
             "evidence": [sid("1.1.1", Q)]},
            {"id": "f7", "text": "远帆 ADR 的收盘价记的是 13.1。", "subject": "e3", "attribute": "收盘价记录", "value": "13.1",
             "evidence": [sid("1.1.5", Q)], "state": "被替代", "superseded_by": "f8"},
            {"id": "f8", "text": "远帆 ADR 的收盘价记录改成 13.2。", "subject": "e3", "attribute": "收盘价记录", "value": "13.2",
             "evidence": [sid("1.2.1", Q)]},
        ],
        "relations": [
            {"id": "r1", "subject": "e1", "relation": "持有", "object": "e3",
             "when": {"from": "2026-10-14", "to": None, "precision": "day"}, "evidence": [sid("1.6.1")]},
            {"id": "r2", "subject": "e1", "relation": "亲属", "object": "e4", "fields": {"kinship": "丈夫"},
             "evidence": [sid("1.7.1")]},
            {"id": "r3", "subject": "e3", "relation": "持有", "object": "e1", "evidence": [sid("1.6.1")]},
            {"id": "r4", "subject": "e1", "relation": "持有", "object": "e6", "evidence": [sid("1.6.1")]},
            {"id": "r5", "subject": "e1", "relation": "持有", "object": "e3",
             "when": {"from": "2026-12-01", "to": None, "precision": "day"}, "evidence": [sid("1.3.1", Q)]},
        ],
    }
