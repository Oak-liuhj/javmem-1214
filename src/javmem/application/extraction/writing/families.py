"""按组织上下级和亲属关系确定重算范围。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from javmem.application.extraction.relcheck import PART_OF
from javmem.application.extraction.writing.records import placeholders
from javmem.domain.extraction.merge import (
    KINSHIP,
    ONE_AT_A_TIME,
    OWNER_NAME,
    entity_id_of,
)

PART_OF_DEPTH = 5  # 负责的“代表哪一家”顺着隶属于最多往上（重算时往下）找几层（D215）


@dataclass(slots=True)
class RelationFamilies:
    """按组织上下级和亲属关系确定重算范围。"""

    conn: sqlite3.Connection

    def resolve(self, row: sqlite3.Row, identity: str) -> tuple[str, set[str]]:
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

    def employer(self, subject: str, partitions: str, sensitive: str) -> str | None:
        """负责的“代表哪一家”还没有（D118）：先看这个人在账本里任职于哪家（同一个可见范围、没结束的），每一家顺着隶属于往上
        找到最上面那家（D210、D215：同一家公司的部门、分公司算一家；top_unit），去掉重复的只剩一家，就是它；看不出的
        （主人这边的人、Bot、几家都有）当成主人这边（D153 第 2 条）。主人自己记了任职于哪家，也算主人这边。"""
        if subject == entity_id_of("人", OWNER_NAME):
            return None
        rows = {
            self.top_unit(str(one[0]), partitions, sensitive)
            for one in self.conn.execute(
                "SELECT DISTINCT object_entity_id FROM relations WHERE subject_entity_id = ? AND relation_type = '任职于'"
                " AND scope_partitions = ? AND scope_sensitive = ? AND state != 'ended' AND withdrawn_at IS NULL",
                (subject, partitions, sensitive),
            )
        }
        return next(iter(rows)) if len(rows) == 1 else None

    def _parents(self, unit: str, partitions: str, sensitive: str) -> set[str]:
        """这个部门、分公司现在归哪家：同一个可见范围里现行的隶属于（没结束、没撤回、没被替代、不是待确认的）的客体。"""
        return {
            str(one[0])
            for one in self.conn.execute(
                "SELECT DISTINCT object_entity_id FROM relations WHERE subject_entity_id = ? AND relation_type = ?"
                " AND scope_partitions = ? AND scope_sensitive = ? AND state != 'ended' AND withdrawn_at IS NULL"
                " AND superseded_by IS NULL AND status <> 'pending'",
                (unit, PART_OF, partitions, sensitive),
            )
        }

    def top_unit(self, unit: str, partitions: str, sensitive: str) -> str:
        """顺着现行的隶属于一层层往上，找到最上面那家（D215）：最多走 PART_OF_DEPTH 层；没有上级、同时写着归两家（看不出是
        哪一家）、绕回走过的，就停在这一层。没有隶属于的就是它自己（和以前一样）。"""
        seen = [unit]
        for _ in range(PART_OF_DEPTH):
            parents = self._parents(seen[-1], partitions, sensitive)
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

    def affected(self, identities: Iterable[str | None]) -> tuple[dict[str, set[str]], set[tuple[str, str, str]]]:
        """确定需要一起重算的关系，以及因雇主或部门变更受到影响的人员。"""
        families: dict[str, set[str]] = {}
        workers: set[tuple[str, str, str]] = set()
        units: set[tuple[str, str, str]] = set()
        for identity in sorted({one for one in identities if one}):
            row = self.conn.execute(
                "SELECT relation_type, subject_entity_id, object_entity_id, scope_partitions, scope_sensitive FROM relations"
                " WHERE identity_key = ? LIMIT 1",
                (identity,),
            ).fetchone()
            if row is None:
                continue
            key, members = self.resolve(row, identity)
            families.setdefault(key, set()).update(members)
            if row["relation_type"] == KINSHIP and members == {identity}:
                # 同一对人的别的几种亲属各自重算（J4.6）：纠正撤回了、不再放在一起走的时候，被它顶掉的那种要回来
                for other in sorted(self.kin_pair(row) - {identity}):
                    families.setdefault(other, set()).add(other)
            if row["relation_type"] == "任职于":
                workers.add((row["scope_partitions"], row["scope_sensitive"], row["subject_entity_id"]))
            elif row["relation_type"] == PART_OF:
                units.add((row["scope_partitions"], row["scope_sensitive"], row["subject_entity_id"]))
        for partitions, sensitive, unit in sorted(units):
            workers |= {(partitions, sensitive, person) for person in self.unit_workers(unit, partitions, sensitive)}
        # 负责要看任职于（代表哪一家）：任职于的组先算，负责的后算（第二轮审阅 G4：以前按组名排，负责有时先算、读到旧的）
        return families, workers

    def dependent(self, workers: set[tuple[str, str, str]], families: dict[str, set[str]]) -> dict[str, set[str]]:
        """在任职和组织关系更新后重新读取受影响的负责关系。"""
        extra: dict[str, set[str]] = {}
        for partitions, sensitive, subject in sorted(workers):
            for row in self.conn.execute(
                "SELECT DISTINCT identity_key, relation_type, subject_entity_id, object_entity_id, scope_partitions, scope_sensitive"
                " FROM relations WHERE subject_entity_id = ? AND relation_type = '负责' AND scope_partitions = ?"
                " AND scope_sensitive = ? AND identity_key IS NOT NULL",
                (subject, partitions, sensitive),
            ).fetchall():
                key, members = self.resolve(row, row["identity_key"])
                if key not in families:
                    extra.setdefault(key, set()).update(members)
        return extra
