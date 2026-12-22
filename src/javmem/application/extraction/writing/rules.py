"""写账规则登记。

规则表是写账算法和巡检之间的契约。登记逻辑集中在这里，LedgerWriter 只负责在初始化时协调它，避免规则
描述、别名指纹和窗口写账混在同一个类中。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from javmem.application.extraction import precheck
from javmem.application.extraction.relcheck import DECIDED_BY as RELATION_DECIDED_BY
from javmem.application.extraction.relcheck import RULES as RELATION_RULES
from javmem.application.extraction.verify import L4_VERSION, RULES
from javmem.domain.extraction.merge import L5_VERSION, RELATION_RULE_PREFIX
from javmem.domain.language.lexicon import Lexicon
from javmem.infrastructure.storage.ledger import transaction
from javmem.shared.runtime.timeutil import local_timestamp

L5_RULES = {
    "L5-merge": "同一可见范围、主体、属性和值的说法合成一条事实，证据合在一起；值里数的标点留着；值只是一个金额或日期的按统一写法比",
    "L5-supersede": "同一可见范围、主体、属性，值不同：按每一句，后说的替代先说的；同一时刻的、多值属性的、冻结的不替代；"
    "外部内容后来说的不替代主人原话说的，进待确认（D204）",
    "L5-entity": "实体按名字加类型对齐，对不上的按同一可见范围的别名，再按名字里拆出来的叫法、别名表里同组的名字，"
    "对上几个的进待确认；泛称不建实体；别名表第二版的组对到标准名算出来的编号，不建实体的名字照泛称办，"
    "按别名找到的候选里去掉记成不是同一个的",
    f"{RELATION_RULE_PREFIX}-merge": "同一可见范围、主体、关系、客体（亲属还有具体说法）的说法合成一条关系，证据合在一起；"
    "两头照事实的实体对齐；一头不建实体（泛称、一个字的名字、别名表里不建实体的）、两头对成同一个的进隔离表",
    f"{RELATION_RULE_PREFIX}-segment": "中间写了结束的，后来又说起是另一段（D115、卡 3 的 D101）；后来说起的开始日子不晚于前一段的"
    "结束，归那一段；说的是现在这一段开始以前就结束了的，另起一段；没写开始日子又说它结束了的，结束日子写法和已经结束的哪一段一样，"
    "归那一段（J4.6）",
    f"{RELATION_RULE_PREFIX}-correction": "主人在对话里纠正记着的关系（原话、纠正词，软变化优先）：纠正掉的那一段记着是哪一句，原话"
    "没写哪天的结束、开始日子空着；财务投资分区里的先挡住问主人，30 天没人管接着挡着；Bot 当场说错、主人紧接着纠正的不记"
    "（R05；和主人的纠正给成同一处说它结束了的说法的，Bot 那句不算证据）；同一对人纠正成另一种亲属的旧的结束；抽取没抽出来、对得上唯一一条现行关系的问主人",
}

LEXICON_RULE = "L5-lexicon"


def register_lexicon(conn: sqlite3.Connection, lexicon: Lexicon, now: str) -> None:
    """登记写账使用的别名表指纹，不自行开启事务。"""

    conn.execute(
        "INSERT INTO rules (rule_id, version, layer, from_questions, description, created_at) VALUES (?, ?, 'L5', '[]', ?, ?)"
        " ON CONFLICT (rule_id, version) DO UPDATE SET created_at = excluded.created_at",
        (LEXICON_RULE, lexicon.fingerprint[:16], "写账时用的别名表（人写的那份加合并记录）的指纹", now),
    )


def ledger_lexicon(conn: sqlite3.Connection) -> str | None:
    """读取账本最后一次登记的别名表指纹。"""

    row = conn.execute(
        "SELECT version FROM rules WHERE rule_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (LEXICON_RULE,)
    ).fetchone()
    return str(row[0]) if row is not None else None


@dataclass(frozen=True, slots=True)
class RuleRegistry:
    """负责写账规则登记的基础协作者。"""

    conn: sqlite3.Connection

    def register(self, *, lexicon: Lexicon, precheck_on: bool, now: str | None = None) -> None:
        """在一个事务中登记 L4、L5、关系和进图前检查规则。"""

        created_at = now or local_timestamp()
        rows = [(rule, L4_VERSION, "L4", text) for rule, text in RULES.items()]
        rows += [(rule, L5_VERSION, "L5", text) for rule, text in L5_RULES.items()]
        with transaction(self.conn):
            self.conn.executemany(
                "INSERT OR IGNORE INTO rules (rule_id, version, layer, from_questions, description, created_at)"
                " VALUES (?, ?, ?, '[]', ?, ?)",
                [(*row, created_at) for row in rows],
            )
            self.conn.executemany(
                "INSERT OR IGNORE INTO rules (rule_id, version, layer, from_questions, description, created_at, decided_by)"
                " VALUES (?, ?, 'L4', '[]', ?, ?, ?)",
                [
                    (rule, L4_VERSION, text, created_at, RELATION_DECIDED_BY.get(rule))
                    for rule, text in RELATION_RULES.items()
                ],
            )
            if precheck_on:
                self.conn.execute(
                    "INSERT OR IGNORE INTO rules (rule_id, version, layer, from_questions, description, created_at, decided_by)"
                    " VALUES ('C', ?, 'L4', '[]', ?, ?, ?)",
                    (precheck.FACT_PROMPT_VERSION, precheck.RULE_TEXT, created_at, precheck.RULE_DECIDED_BY),
                )
            register_lexicon(self.conn, lexicon, created_at)
