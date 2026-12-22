"""待确认的分类、可选动作和超时策略。读取、写账、人工裁决统一使用本表。"""

from collections.abc import Mapping

from javmem.domain.extraction.soft import rules as soft_rules
from javmem.domain.governance import correct

# 待确认的决定（review_queue.decision）
KEEP_FROZEN = "keep_frozen"  # 留原值；证据都撤回了的冻结事实：放回来留着
KEEP_NEW = "keep_new"  # 用新值：解除冻结，照常按新旧；原值是主人原话的（D204，没冻结）：记着这一对照外部换
_NOT_DONE = {"frozen": "（冻结着，没执行）"}  # 软变化判了没照着改的，写在留痕里
OWNER_WORDS = "owner_words"  # 关系的冲突里，原值那条是主人亲口说的、没冻结（A9）：待确认的种类照旧是 frozen_conflict，这里分开只为一句话只问一次
KEEP_BOTH = "keep_both"  # 两边都留（D6：30 天没人处理也这样）
KEEP_HIDDEN = "keep_hidden"  # 证据都撤回了的冻结事实：接着藏着，不删也不放回来
DROP = "drop"  # 证据都撤回了的冻结事实：删掉
UNFROZEN = "unfrozen"  # 主人解除冻结时，和它有关的冲突这样关掉（定过的也补一行，再冻结时重新问）
CLOSED_BY_FREEZE = "closed_by_freeze"  # 冻结新说法时自动关掉的冲突，claims 里记这一笔（D73 第 19 条）
# 主人哪一刻定的：在对话里答的，是他说那句话的时候（answer 的 said_at，_apply_answer 记的），不是写账的时候；别的是点的时候
RULED_AT = "coalesce(json_extract(answer, '$.said_at'), decided_at)"
RESUPPORTED = "resupported"  # 证据都撤回了的冻结事实又有了新说法，放回来了，这条待确认自动关掉
EVIDENCE_WITHDRAWN = "evidence_withdrawn"  # 待确认 other 的一种：冻结事实的证据都撤回了
ORIGIN_NOTED = "noted"  # 同一种，不是问他的：记一笔冻结的这条还出自哪个包（LedgerWriter._note_origin）
SAME_TIME = "same_time"  # 待确认 other 的一种：同一时间一个的关系，同一句话里说了两个（R12：A 或 B，J4.4）
PART_OF_DEPTH = 5  # 负责的“代表哪一家”顺着隶属于最多往上（重算时往下）找几层（D215）
SOFT_CHANGE = soft_rules.REVIEW_KIND  # 软变化先挡住、等判的（J4.4 第 4 段）
WITHDRAWN_ITEM = (
    "withdrawn_item"  # 隔离原因：点名撤回过的事实、关系，撤回以后还没有人再说过，只有 Bot 又说（D354，_hold_back）
)
LAPSED, RESTORED = "lapsed", "restored"  # 留痕：定过的软变化不算了（要改的那句没了）、又算数了（D344）
MANUAL_REVIEW = (
    "manual_review"  # 判断 C 拿不准的关系，等主人说留不留（J4.4，主会话 11-17）；进图前检查转人工的事实（J5.3）
)
# 判断 C 的这两种原因挪进待确认；没判过的、有把握说不能的照旧进隔离表。local_no_answer 是进图前检查（J5.3）开着时 luna 线
# 财务投资的本机没答上来（D22），只有开了才有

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
    # 主人说过、点过的和外部内容说的对不上、没人点：和冻结的一样两边都留。要换成照主人说的算，改这一格（KEEP_FROZEN），两种都有测试
    OWNER_WORDS: KEEP_BOTH,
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
# 点名共享（H3.4，主人 12-09 第 2 件）：原条变了，共享出去的那条进待确认（kind 是 other，claims 是 {share, reason, ...}）。
# 原条的证据都撤回了：共享的那条当场藏起来（小包跟着撤回），主人定放回来、删掉、接着藏着；原条被替代、关系结束了、
# 重抽以后没了：共享的那条照旧留着，主人定照旧留着、收回。30 天没人管：撤回了的接着藏着，别的照旧留着（和冻结事实一样）。
# 放回来、删掉、收回要撤回、解除撤回小包，走 javmem.share.decide（javmem review --decide 认出是共享的转过去）。
SHARE_ORIGIN_WITHDRAWN = "share_origin_withdrawn"
SHARE_ORIGIN_CHANGED = "share_origin_changed"
SHARE_ORIGIN_GONE = "share_origin_gone"
SHARE_REPLACED = (
    "replaced"  # 原条被替代了、没了，问着的时候原条又撤回了：那一条这样关掉，换成“原条撤回了”那一条（审阅第 4 条）
)
SHARE_REASONS = (SHARE_ORIGIN_WITHDRAWN, SHARE_ORIGIN_CHANGED, SHARE_ORIGIN_GONE)
DECISIONS.update(
    {
        SHARE_ORIGIN_WITHDRAWN: (KEEP_FROZEN, DROP, KEEP_HIDDEN),
        SHARE_ORIGIN_CHANGED: (KEEP_FROZEN, DROP),
        SHARE_ORIGIN_GONE: (KEEP_FROZEN, DROP),
    }
)
EXPIRY_ACTIONS.update(
    {SHARE_ORIGIN_WITHDRAWN: KEEP_HIDDEN, SHARE_ORIGIN_CHANGED: KEEP_FROZEN, SHARE_ORIGIN_GONE: KEEP_FROZEN}
)


def review_type(kind: str, claims: object) -> str:
    """待确认的种类，other 里再分一层：证据都撤回了的冻结事实、冻结关系；同一时刻两个的关系（J4.4）。manual_review 这一种再分出
    纠正的两种（J4.6）：财务投资的纠正先挡住的（correction）、抽取没抽出来的纠正（correction_unmatched）。"""
    if (
        kind == "other"
        and isinstance(claims, Mapping)
        and claims.get("reason") in (EVIDENCE_WITHDRAWN, SAME_TIME, *SHARE_REASONS)
    ):
        return str(claims["reason"])
    if kind == MANUAL_REVIEW and isinstance(claims, Mapping) and claims.get("reason") in correct.REASONS:
        return str(claims["reason"])
    return kind
