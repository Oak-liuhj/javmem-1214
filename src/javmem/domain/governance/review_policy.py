"""待确认的分类、可选动作和超时策略。读取、写账、人工裁决统一使用本表。"""

from collections.abc import Mapping

from javmem.domain.extraction.soft import rules as soft_rules
from javmem.domain.governance import correct

# 待确认的决定（review_queue.decision）
KEEP_FROZEN = "keep_frozen"  # 留原值；证据都撤回了的冻结事实：放回来留着
KEEP_NEW = "keep_new"  # 用新值：解除冻结，照常按新旧；原值是主人原话的（D204，没冻结）：记着这一对照外部换
KEEP_BOTH = "keep_both"  # 两边都留（D6：30 天没人处理也这样）
KEEP_HIDDEN = "keep_hidden"  # 证据都撤回了的冻结事实：接着藏着，不删也不放回来
DROP = "drop"  # 证据都撤回了的冻结事实：删掉
UNFROZEN = "unfrozen"  # 主人解除冻结时，和它有关的冲突这样关掉（定过的也补一行，再冻结时重新问）
CLOSED_BY_FREEZE = "closed_by_freeze"  # 冻结新说法时自动关掉的冲突，claims 里记这一笔（D73 第 19 条）
RESUPPORTED = "resupported"  # 证据都撤回了的冻结事实又有了新说法，放回来了，这条待确认自动关掉
EVIDENCE_WITHDRAWN = "evidence_withdrawn"  # 待确认 other 的一种：冻结事实的证据都撤回了
SAME_TIME = "same_time"  # 待确认 other 的一种：同一时间一个的关系，同一句话里说了两个（R12：A 或 B，J4.4）
SOFT_CHANGE = soft_rules.REVIEW_KIND  # 软变化先挡住、等判的（J4.4 第 4 段）
MANUAL_REVIEW = (
    "manual_review"  # 判断 C 拿不准的关系，等主人说留不留（J4.4，主会话 11-17）；进图前检查转人工的事实（J5.3）
)
# 人工决定的留痕值与持久化格式保持一致，未决状态不得写为可信。
REVIEW_TRUSTED = {
    KEEP_NEW: "keep",
    DROP: "drop",
    KEEP_HIDDEN: "hidden",
}  # 主人定进图前检查转人工的那几条：留痕的 trusted
SOFT_VERDICTS = ("A", "B", "C", "D", "E")  # 主人能答的：和测试题一样六选一，F（判断不了）不用答
DECISIONS = {
    "frozen_conflict": (KEEP_FROZEN, KEEP_NEW, KEEP_BOTH),
    "ambiguous_entity": (KEEP_BOTH,),
    EVIDENCE_WITHDRAWN: (KEEP_FROZEN, DROP, KEEP_HIDDEN),
    SAME_TIME: (KEEP_BOTH,),
    SOFT_CHANGE: SOFT_VERDICTS,
    MANUAL_REVIEW: (KEEP_NEW, DROP, KEEP_HIDDEN),  # 留下（照常算）、不要（删掉，以后重写窗口照旧进隔离表）、接着搁着
    # 纠正（J4.6）：照纠正改（用新值）、不改（接着挡着，旧的照旧）
    correct.CORRECTION: (KEEP_NEW, KEEP_HIDDEN),
    correct.UNMATCHED: (KEEP_NEW, KEEP_HIDDEN),
    correct.OTHER: (KEEP_NEW, KEEP_HIDDEN),  # 只说了新的那一条：旧的不算了（结束）、还算（不改）
}
EXPIRY_ACTIONS = {
    "frozen_conflict": KEEP_BOTH,
    "ambiguous_entity": KEEP_BOTH,
    EVIDENCE_WITHDRAWN: KEEP_HIDDEN,
    SAME_TIME: KEEP_BOTH,
    SOFT_CHANGE: soft_rules.EXPIRE_ACTION,  # 30 天没人管当成不改（D151）：旧的照旧，新说法留成打算
    MANUAL_REVIEW: KEEP_HIDDEN,  # 30 天没人管：接着搁着，不现行、不再提醒（D125：没把握的不进），不自动留也不删
    # 纠正挡着的 30 天没人管：接着挡着，旧的照旧，不再提醒（主人 11-17 第 3 题 B）；抽取没抽出来的纠正、只说了新的那一条
    # 一样，不替主人改
    correct.CORRECTION: KEEP_HIDDEN,
    correct.UNMATCHED: KEEP_HIDDEN,
    correct.OTHER: KEEP_HIDDEN,
}


def review_type(kind: str, claims: object) -> str:
    """待确认的种类，other 里再分一层：证据都撤回了的冻结事实、冻结关系；同一时刻两个的关系（J4.4）。manual_review 这一种再分出
    纠正的两种（J4.6）：财务投资的纠正先挡住的（correction）、抽取没抽出来的纠正（correction_unmatched）。"""
    if kind == "other" and isinstance(claims, Mapping) and claims.get("reason") in (EVIDENCE_WITHDRAWN, SAME_TIME):
        return str(claims["reason"])
    if kind == MANUAL_REVIEW and isinstance(claims, Mapping) and claims.get("reason") in correct.REASONS:
        return str(claims["reason"])
    return kind
