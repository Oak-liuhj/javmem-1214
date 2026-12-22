"""按亲属、组织和任职范围计算关联关系。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from javmem.application.extraction.relcheck import PART_OF
from javmem.application.extraction.writing.records import (
    placeholders,
)
from javmem.domain.extraction.merge import (
    KINSHIP,
    ONE_AT_A_TIME,
    OWNER_NAME,
    entity_id_of,
)

PART_OF_DEPTH = 5


@dataclass
class RelationFamilies:
    """在同一事务内查找需要一起重算的关系。"""

    conn: sqlite3.Connection

    def family(self, row: sqlite3.Row, identity: str) -> tuple[str, set[str]]:
        """这条关系和谁一起走一遍：同一时间一个的（托管于、负责），同一个可见范围里卡上那一头一样的都算（负责再按代表哪一家
        分开，在 _refresh_family 里分）；别的关系自己一个。返回 (组的名字, 里面的几条关系)。"""
        side = ONE_AT_A_TIME.get(row["relation_type"])
        if row["relation_type"] == KINSHIP:
            # 亲属同一时间可以几种（不同的人）；同一对人有纠正的（J4.6：“不是妹妹，是表妹”），这一对的几种放在一起走，
            # 只有纠正顶掉别的那种（relation_timeline 的 cut_only）
            pair = self.kin_pair(row) | {identity}
            if (
                len(pair) > 1
                and self.conn.execute(
                    f"SELECT 1 FROM relation_claims WHERE identity_key IN ({placeholders(sorted(pair))}) AND correction IS NOT NULL LIMIT 1",
                    sorted(pair),
                ).fetchone()
            ):
                key = "\n".join(
                    (
                        "family",
                        KINSHIP,
                        str(row["subject_entity_id"]),
                        str(row["object_entity_id"]),
                        row["scope_partitions"],
                        row["scope_sensitive"],
                    )
                )
                return key, pair
            return identity, {identity}
        if side is None:
            return identity, {identity}
        column = "subject_entity_id" if side == "subject" else "object_entity_id"
        end = row[column]
        found = {
            str(one[0])
            for one in self.conn.execute(
                f"SELECT DISTINCT identity_key FROM relations WHERE {column} = ? AND relation_type = ? AND scope_partitions = ?"
                " AND scope_sensitive = ? AND identity_key IS NOT NULL",
                (end, row["relation_type"], row["scope_partitions"], row["scope_sensitive"]),
            )
        }
        key = "\n".join(("family", row["relation_type"], str(end), row["scope_partitions"], row["scope_sensitive"]))
        return key, found | {identity}

    def kin_pair(self, row: sqlite3.Row) -> set[str]:
        """同一个可见范围里、同一对人（主体、客体一样）的几种亲属。"""
        return {
            str(one[0])
            for one in self.conn.execute(
                "SELECT DISTINCT identity_key FROM relations WHERE relation_type = ? AND subject_entity_id = ?"
                " AND object_entity_id = ? AND scope_partitions = ? AND scope_sensitive = ? AND identity_key IS NOT NULL",
                (
                    KINSHIP,
                    row["subject_entity_id"],
                    row["object_entity_id"],
                    row["scope_partitions"],
                    row["scope_sensitive"],
                ),
            )
        }

    def employer(self, subject: str, partitions: str, sensitive: str, *, outside: bool = True) -> str | None:
        """负责的“代表哪一家”还没有（D118）：先看这个人在账本里现行的任职于是哪家（同一个可见范围；还没定有没有这回事的不算，主人说
        留了才算，H3.23 A7：以前判断 C 拿不准的一句也算，能把他现行的负责顶掉；主人亲口说过他在哪家的，只有外部内容说的别家不算，
        不然一封邮件随口一句就看不出他代表谁了），每一家顺着隶属于往上找到最上面那家（D210、D215：同一家公司的部门、分公司算一家；
        top_unit），去掉重复的只剩一家，就是它；看不出的（主人这边的人、Bot、几家都有）当成主人这边（D153 第 2 条）。主人自己记了
        任职于哪家，也算主人这边。outside 是假的：他在哪家、那个部门归哪家，只有外部内容说的都不算（_sides）。"""
        if subject == entity_id_of("人", OWNER_NAME):
            return None
        rows = {
            self.top_unit(one, partitions, sensitive, outside)
            for one in self.current_objects(subject, "任职于", partitions, sensitive, outside)
        }
        return next(iter(rows)) if len(rows) == 1 else None

    def current_objects(
        self, subject: str, kind: str, partitions: str, sensitive: str, outside: bool = True
    ) -> set[str]:
        """同一个可见范围里，这个主体现行的这种关系（没结束、没撤回、没被替代，不是还没定有没有这回事的）的客体。待确认只因为名字
        对得上几家的（ambiguous_entity）也算：有这回事，只是没认清是哪家，当成单独一家（H3.23 复核）。有主人亲口说的、他认了的，只有
        外部内容说的不算；outside 是假的，一律不算。"""
        rows = self.conn.execute(
            "SELECT object_entity_id, owner_said = 1 OR judged_by IS 'owner' AS owned, secondhand FROM relations"
            " WHERE subject_entity_id = ? AND relation_type = ? AND scope_partitions = ? AND scope_sensitive = ? AND state != 'ended'"
            " AND withdrawn_at IS NULL AND superseded_by IS NULL"
            " AND (status <> 'pending' OR pending_reason NOT IN ('manual_review', 'soft_change', 'frozen_conflict'))",
            (subject, kind, partitions, sensitive),
        ).fetchall()
        said = not outside or any(row["owned"] for row in rows)
        return {str(row["object_entity_id"]) for row in rows if row["owned"] or not (said and row["secondhand"])}

    def top_unit(self, unit: str, partitions: str, sensitive: str, outside: bool = True) -> str:
        """顺着现行的隶属于一层层往上，找到最上面那家（D215）：最多走 PART_OF_DEPTH 层；没有上级、同时写着归两家（看不出是
        哪一家）、绕回走过的，就停在这一层。没有隶属于的就是它自己（和以前一样）。"""
        seen = [unit]
        for _ in range(PART_OF_DEPTH):
            parents = self.current_objects(seen[-1], PART_OF, partitions, sensitive, outside)
            if len(parents) != 1:
                break
            parent = parents.pop()
            if parent in seen:
                break
            seen.append(parent)
        return seen[-1]

    def unit_workers(self, unit: str, partitions: str, sensitive: str) -> set[str]:
        """在这个部门、和它下面（隶属于它的，往下最多 PART_OF_DEPTH 层）的部门任职的人：隶属于变了，他们代表哪一家可能跟着变。
        往下找时没结束的、结束了的隶属于都算（多重算几组不碍事，漏了才不对）。"""
        below, frontier = {unit}, {unit}
        for _ in range(PART_OF_DEPTH):
            if not frontier:
                break
            found = {
                str(one[0])
                for one in self.conn.execute(
                    f"SELECT DISTINCT subject_entity_id FROM relations WHERE relation_type = ? AND object_entity_id IN"
                    f" ({placeholders(sorted(frontier))}) AND scope_partitions = ? AND scope_sensitive = ? AND withdrawn_at IS NULL",
                    (PART_OF, *sorted(frontier), partitions, sensitive),
                )
            }
            frontier = found - below
            below |= found
        return {
            str(one[0])
            for one in self.conn.execute(
                f"SELECT DISTINCT subject_entity_id FROM relations WHERE relation_type = '任职于' AND object_entity_id IN"
                f" ({placeholders(sorted(below))}) AND scope_partitions = ? AND scope_sensitive = ? AND withdrawn_at IS NULL",
                (*sorted(below), partitions, sensitive),
            )
        }
