"""进图前检查（J5.3，D178、D22；设计稿 01 p4 的留痕表、02 p5 的四级、02 p6）。判断 C（javmem.application.extraction.reljudge）之外管四件事：

1. **事实也判“原文支不支持”**，照判断 C 的两档（D178 ②“沿用判断 C 的做法”）：过了 G1 到 G7 的事实，一处说法（一个窗口
   里的一条）问本机模型一次（提示词 f1，prompts/f1.md），只回“是 / 否”，P(能) 照 C 的算法；sol 线（local+llm）没把握的交
   抽取模型答“能 / 不能 / 拿不准”。给的原话、键、存法、记账、线都和判断 C 一样，只换提示词和问话（FACTS）。
   - 有把握说不能的挡下进隔离表：rule_id 是 C，原因 local_unsupported、llm_unsupported（item_kind 是 fact）。
   - 第二档拿不准、答不上（llm_unsure、llm_failed）照判断 C 对关系的办法（J4.4）：写成说法，记成待确认 manual_review。
   - 关系 C 在 L4 已经判过，这里不再问。
2. **财务投资“判不了”的转人工**（D22；规矩题 1 甲，主会话 11-18 照建议先定）：判不了是规则过了、模型也没给准话的。sol 线
   就是上面那两种（不分财务投资）；luna 线（local）是本机没答上来（回的不是“是 / 否”、说这条太长）的：财务投资的（窗口的
   分区里有 JAVMEM_STRICT_PARTITIONS 的）转人工，原因 local_no_answer，事实、关系都这样；别的照 C 的 luna 线留下。
3. **留痕**（01 p4、02 p6）：判事实的每一档一行 audit_log（check_kind fact_judge，和 C 的 relation_judge 一个样子）；转人工的
   一行（check_kind precheck、tier rule、trusted hold）；主人在 javmem review 定的、30 天没人管的一行（javmem.application.extraction.write）。
   javmem audit 只读地查（javmem.application.governance.audit）。
4. **进图的口子**（javmem.infrastructure.graph.gate，J5.2）：账本记着每条事实、关系是谁认的（judged_by：local 本机那一档、llm 第二档、
   owner 主人，冻结的算主人认的，没检查过的是空的；javmem.application.extraction.write 照说法算）。PrecheckGate 只放 judged_by 不是空的；
   J5.5 的账本视图照同一个条件挑（view_condition）。挡下的、转人工的本来就不进图（隔离表里的不在事实表；待确认的不进）。

**什么时候调模型：** 只在 javmem extract（L3、判断 C 之后，同一个标签、预算、截止时间；本机那一档另记在“标签-f1”下面，
不算进付钱的预算）。verify、write、合并工具照存下的判定办（apply），同步进图不调模型。过了规则的事实还有没判的窗口不写账，
包留着排队（skipped 是 NO_JUDGE，和 C 一样）。

**开关：** JAVMEM_PRECHECK=on 才开（不配、配 off 和以前一字不差）。开了要先配 JAVMEM_JUDGE_MODE：模式、本机模型、第二档都
照 C；事实挡、留的线可以另配 JAVMEM_PRECHECK_LOW、JAVMEM_PRECHECK_HIGH，不配和 C 的一样（线不在键里，改线不用重问）。
不和 G7 复核（--recheck）一起开：都是问事实“原文支不支持”，一条不判两遍。核的方式（checked_by）在 C 那一段后面再跟一段
`f1,模式,本机模型,下线[,上线,第二档的模型]`：换了线、模型，写过的窗口就重写。

提示词在 prompts/ 下，带版本号；改了提示词、问话或输出结构要换版本号，也要改 FACT_PROMPT_SHA256。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType

from javmem import extra_missing
from javmem.application.extraction import reljudge
from javmem.application.extraction.reljudge import (
    AUDIT_TIERS,
    BLOCK,
    CASCADE,
    DEFAULT_HIGH,
    HOLD,
    LLM_FAILED,
    LLM_UNSURE,
    LOCAL,
    RULE,
    TIER_LLM,
    TIER_LOCAL,
    UNSURE,
    JudgeProfile,
    JudgeSettings,
    JudgeSpec,
    read_threshold,
)
from javmem.application.extraction.verify import Checked, FactCheck
from javmem.domain.governance import correct
from javmem.infrastructure.graph.gate import AdmitAll, Gate, GateItem, GateResult, Verdict
from javmem.shared.runtime.config import ConfigError
from javmem.shared.runtime.precheck import view_condition as view_condition

FACT_PROMPT_VERSION = "f1"
FACT_PROMPT_SHA256 = (
    "3b58481e71e3661e3afe1d84253b1b40d5951ac66ae3eac97012055d9280e7d7"  # 提示词连同问话、格式要求的指纹
)
ENV_PRECHECK = "JAVMEM_PRECHECK"
ENV_LOW = "JAVMEM_PRECHECK_LOW"
ENV_HIGH = "JAVMEM_PRECHECK_HIGH"
ON, OFF = "on", "off"

CHECK_KIND = "fact_judge"  # audit_log.check_kind：判事实的每一档
HOLD_KIND = "precheck"  # audit_log.check_kind：转人工的那一笔
LOCAL_NO_ANSWER = "local_no_answer"  # luna 线、财务投资的：本机没答上来，转人工（D22）
HOLD_CODES = (LLM_UNSURE, LLM_FAILED, LOCAL_NO_ANSWER)  # 这几种不进隔离表，写成说法、记成待确认 manual_review
HOLD_TEXT = {LOCAL_NO_ANSWER: "D22 财务投资", LLM_UNSURE: "C 拿不准", LLM_FAILED: "C 答不上"}  # 留痕的 judge 写为什么
LOCAL_PURPOSE = "precheck_judge_local"  # 记账的用途
LLM_PURPOSE = "precheck_judge"
LLM_SCHEMA_NAME = "javmem_f1_judge"
LOCAL_ASK = "\n光看这几句原话，能不能看出上面这条事实？只回答一个字：是 或 否。"
LLM_ASK = "\n光看这几句原话，能不能看出上面这条事实？"
FACTS = JudgeProfile(
    FACT_PROMPT_VERSION, LOCAL_ASK, LLM_ASK, LOCAL_PURPOSE, LLM_PURPOSE, LLM_SCHEMA_NAME, "fact", "F", "事实的判断"
)

# judged_by：谁认的。一条事实、关系几处说法谁认的不一样时，取排在前面的
BY_OWNER, BY_LLM, BY_LOCAL = "owner", "llm", "local"
JUDGED_ORDER = (BY_OWNER, BY_LLM, BY_LOCAL)
BY_TIER = {TIER_LOCAL: BY_LOCAL, TIER_LLM: BY_LLM}

# 规则表里另登记一行（rule_id C、version 是提示词版本 f1）：开了才登记；隔离表里事实挡下的照样写 rule_id C
RULE_TEXT = "事实：判断（C，进图前检查 J5.3），本机模型判原话看不看得出这条事实，有把握说不能的不收；没把握的交抽取模型再判，说不能的不收，拿不准的转人工；luna 线财务投资的本机没答上来的转人工"
RULE_DECIDED_BY = (
    "主会话 11-18 照建议先定（D178 ②沿用判断 C 的做法；D22 财务投资判不了的转人工，规矩题 1 甲），等主人点头"
)

GATE_VERSION = "precheck-v1"
UNCHECKED = "unchecked"  # 口子挡下的原因：没过进图前检查（J5.3 没开时写的账），要整本重建
_CHUNK = 500


def load_fact_prompt() -> str:
    return reljudge.load_judge_prompt(FACT_PROMPT_VERSION)


def fact_fingerprint() -> str:
    return FACTS.fingerprint()


NOT_INSTALLED = (
    f"进图前检查（{ENV_PRECHECK}=on）判事实的那一半在额外那一份里，这里没装，什么都没动：去掉 {ENV_PRECHECK}，"
    "或者到装了它的环境里跑"
)


def precheck_half() -> ModuleType:
    """调模型、按键取判定、出数的那一半（javmem.application.extraction.precheck_run）。没装（正式库，没开过 f1）报配置错误：开了
    JAVMEM_PRECHECK 的抽取、核对、写账一进来就问它，什么都不动。"""
    try:
        import javmem.application.extraction.precheck_run as run
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.application.extraction.precheck_run"):
            raise ConfigError(NOT_INSTALLED) from None
        raise
    return run


# ---------- 设置 ----------


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """JAVMEM_PRECHECK 是不是 on。只看开关（进图的口子、账本视图用）；别的设置在 PrecheckSettings.from_env 核。"""
    env = os.environ if env is None else env
    return env.get(ENV_PRECHECK, "").strip().lower() == ON


@dataclass(frozen=True)
class PrecheckSettings:
    judge: JudgeSettings  # 判断 C 的设置：模式、本机模型、本机模型的地址
    low: float
    high: float | None
    strict: frozenset[str]  # 哪些分区算财务投资（JAVMEM_STRICT_PARTITIONS）

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PrecheckSettings | None:
        """JAVMEM_PRECHECK 没配、配 off：不开，返回 None。写错了、开了却没配 JAVMEM_JUDGE_MODE 的报配置错误，什么都不动。"""
        env = os.environ if env is None else env
        value = env.get(ENV_PRECHECK, "").strip().lower() or OFF
        if value not in (ON, OFF):
            raise ConfigError(f"{ENV_PRECHECK} 只能写 on 或 off")
        if value == OFF:
            return None
        judge = JudgeSettings.from_env(env)
        if judge is None:
            raise ConfigError(
                f"开 {ENV_PRECHECK} 要先配 {reljudge.ENV_MODE}（local 或 local+llm）：事实照判断 C 的模式、本机模型判"
            )
        low = read_threshold(env, ENV_LOW, judge.low)
        strict = correct.strict_partitions(env)
        if judge.mode == LOCAL:
            if env.get(ENV_HIGH, "").strip():
                raise ConfigError(f"{reljudge.ENV_MODE}={LOCAL} 只用 {ENV_LOW}（P 不高于它的挡），不用 {ENV_HIGH}")
            if low >= 1:
                raise ConfigError(f"{ENV_LOW} 要小于 1")
            return cls(judge, low, None, strict)
        high = read_threshold(env, ENV_HIGH, judge.high if judge.high is not None else DEFAULT_HIGH)
        if not low < high:
            raise ConfigError(f"{ENV_LOW} 要小于 {ENV_HIGH}")
        return cls(judge, low, high, strict)

    def spec(self, llm: str | None, *, local: str | None = None) -> JudgeSpec:
        """判事实用的设置（版本 f1）：llm 是第二档的模型在结果键里的名字（local+llm 模式要）；local 换掉本机模型的名字（--fake）。"""
        if self.judge.mode == CASCADE:
            if llm is None:
                raise ValueError("local+llm 模式要第二档的模型")
            return JudgeSpec(CASCADE, local or self.judge.model, self.low, self.high, llm, version=FACT_PROMPT_VERSION)
        return JudgeSpec(LOCAL, local or self.judge.model, self.low, version=FACT_PROMPT_VERSION)


def checked_by(recheck_model: str | None, judge_spec: JudgeSpec | None, fact_spec: JudgeSpec | None) -> str:
    """账本里记的核的方式：规则（加复核的带上复核）、判断 C 那一段，开了进图前检查的再跟一段 f1 的设置。"""
    base = reljudge.checked_by(recheck_model, judge_spec)
    return base if fact_spec is None else f"{base} {fact_spec.token()}"


def split_checked_by(checked: str) -> tuple[str, JudgeSpec | None, JudgeSpec | None]:
    """核的方式拆成（规则和复核那一段，判断 C 的设置，事实的判断的设置）。f1 那一段是最后一个词、以“f 加数字和逗号”开头；
    版本认不得的报 ValueError（合并工具：先整本重建）。"""
    fact = None
    head, sep, tail = checked.rpartition(" ")
    if sep and re.match(r"f\d+,", tail):
        fact = JudgeSpec.parse(tail, FACT_PROMPT_VERSION)
        checked = head
    rules, judge = reljudge.split_checked_by(checked)
    return rules, judge, fact


# ---------- 用存下的判定 ----------


def fact_hold(fact: FactCheck) -> str | None:
    """进图前检查转人工的事实（过了 G1 到 G7，只有 C 的一条原因，是 HOLD_CODES 之一）：返回那个原因。"""
    failures = list(fact.failures)
    if len(failures) == 1 and failures[0].rule == RULE and failures[0].code in HOLD_CODES:
        return failures[0].code
    return None


def judged_tier(info: object) -> str | None:
    """判的经过 → 谁认的（local、llm）。没判过、没留下的是 None。"""
    if not isinstance(info, Mapping) or info.get("by") not in BY_TIER:
        return None
    return BY_TIER[str(info["by"])]


def strongest(tiers: Collection[str | None]) -> str | None:
    """几处说法谁认的合起来：有一处没认过（None）就是没认过；不然取 JUDGED_ORDER 里排在前面的。没有说法是 None。"""
    if not tiers or any(tier is None for tier in tiers):
        return None
    return next(tier for tier in JUDGED_ORDER if tier in tiers)


# ---------- 留痕 ----------


def claim_id(item: Checked, index: int) -> str:
    """一处事实说法的编号（和 javmem.application.extraction.write 写进 fact_claims 的一样）。"""
    return f"{item.window.window_id}#{item.cache_key[:12]}#{index}"


def _basis(proofs: Sequence[object]) -> str:
    return json.dumps(list(dict.fromkeys(str(getattr(proof, "sentence_id")) for proof in proofs)), ensure_ascii=False)


def audit_rows(item: Checked, now: str) -> list[tuple[object, ...]]:
    """这个窗口进图前检查的留痕：判过的事实问过的每一档一行（fact_judge）；转人工的事实、关系一行（precheck）。
    一行的样子和 reljudge.audit_rows 一样。不抄原文、不抄理由。"""
    check = item.check
    if check is None:
        return []
    rows: list[tuple[object, ...]] = []
    for fact in check.facts:
        info = fact.judge
        steps = info.get("steps") if isinstance(info, Mapping) else None
        if not isinstance(steps, list) or not fact.proofs:
            continue
        basis = _basis(fact.proofs)
        first = fact.proofs[0]
        item_id = claim_id(item, fact.index)
        for step in steps:
            if not isinstance(step, Mapping) or step.get("tier") not in AUDIT_TIERS:
                continue
            p = step.get("p")
            rows.append(
                (
                    CHECK_KIND,
                    "fact",
                    item_id,
                    str(step.get("verdict") or UNSURE),
                    basis,
                    first.packet_id,
                    first.revision,
                    float(p) if isinstance(p, (int, float)) and not isinstance(p, bool) else None,
                    now,
                    AUDIT_TIERS[str(step["tier"])],
                    f"{step.get('model')} {FACT_PROMPT_VERSION}",
                )
            )
        code = fact_hold(fact)
        if code is not None:
            rows.append(
                (
                    HOLD_KIND,
                    "fact",
                    item_id,
                    "hold",
                    basis,
                    first.packet_id,
                    first.revision,
                    None,
                    now,
                    "rule",
                    HOLD_TEXT[code],
                )
            )
    for relation in check.relations:  # 转人工的关系（判断 C 拿不准、答不上的；财务投资本机没答上来的）
        failures = list(relation.failures)
        if len(failures) != 1 or failures[0].rule != RULE or failures[0].code not in HOLD_CODES or not relation.proofs:
            continue
        first = relation.proofs[0]
        rows.append(
            (
                HOLD_KIND,
                "relation",
                f"{item.window.window_id}#{item.cache_key[:12]}#R{relation.index}",
                "hold",
                _basis(relation.proofs),
                first.packet_id,
                first.revision,
                None,
                now,
                "rule",
                HOLD_TEXT[failures[0].code],
            )
        )
    return rows


def insert_audit(conn: sqlite3.Connection, rows: Sequence[tuple[object, ...]]) -> int:
    """写留痕（调用方开着事务）：一模一样的一行已经有了就不再写（和 reljudge.write_audit 一样），判的不一样另写一行，旧的
    留着（02 p6）。返回写了几行。"""
    written = 0
    for row in rows:
        kind, item_kind, item_id, trusted, basis, _, _, probability, _, tier, judge = row
        exists = conn.execute(
            "SELECT 1 FROM audit_log WHERE item_kind = ? AND item_id = ? AND check_kind = ? AND trusted = ? AND tier = ?"
            " AND judge = ? AND basis IS ? AND probability IS ? LIMIT 1",
            (item_kind, item_id, kind, trusted, tier, judge, basis, probability),
        ).fetchone()
        if exists is not None:
            continue
        conn.execute(
            "INSERT INTO audit_log (check_kind, item_kind, item_id, trusted, basis, packet_id, revision, probability,"
            " created_at, tier, judge) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            row,
        )
        written += 1
    return written


def write_audit(conn: sqlite3.Connection, item: Checked, now: str) -> int:
    return insert_audit(conn, audit_rows(item, now))


# ---------- 进图的口子（javmem.infrastructure.graph.gate） ----------


class PrecheckGate:
    """进图前检查的口子：只放账本里 judged_by 不是空的事实、关系（谁认过的）。只读账本这一列，不调模型，只回 ADMIT、HOLD。
    挡下的原因都是 unchecked：J5.3 没开时写的账（旧账本），要整本重建才进得了图（不悄悄放进去）。"""

    version = GATE_VERSION

    def admit(self, conn: sqlite3.Connection, library: str, items: Sequence[GateItem]) -> GateResult:
        result = GateResult()
        for kind, table, column in (("fact", "facts", "fact_id"), ("relation", "relations", "relation_id")):
            ids = sorted({item.item_id for item in items if item.kind == kind})
            judged: dict[str, object] = {}
            for start in range(0, len(ids), _CHUNK):
                part = ids[start : start + _CHUNK]
                marks = ", ".join("?" * len(part))
                judged.update(
                    (row[0], row[1])
                    for row in conn.execute(
                        f"SELECT {column}, judged_by FROM {table} WHERE {column} IN ({marks})", part
                    )
                )
            for one in ids:
                if judged.get(one):
                    result.verdicts[(kind, one)] = Verdict.ADMIT
                else:
                    result.verdicts[(kind, one)] = Verdict.HOLD
                    result.reasons[(kind, one)] = UNCHECKED
        return result


def gate(env: Mapping[str, str] | None = None) -> Gate:
    """同步进图用哪道口子：开了进图前检查是 PrecheckGate，没开是全放（和以前一字不差）。"""
    return PrecheckGate() if enabled(env) else AdmitAll()


# 判事实的那一半（apply、build_request、fact_requests、plan_fact_judge、run_fact_judge、summarize）在额外那一份的
# javmem.application.extraction.precheck_run（D314 ③）；用 precheck_half() 拿
__all__ = [
    "BLOCK",
    "CHECK_KIND",
    "FACTS",
    "FACT_PROMPT_SHA256",
    "FACT_PROMPT_VERSION",
    "HOLD",
    "HOLD_CODES",
    "HOLD_KIND",
    "LOCAL_NO_ANSWER",
    "NOT_INSTALLED",
    "PrecheckGate",
    "PrecheckSettings",
    "audit_rows",
    "checked_by",
    "enabled",
    "fact_fingerprint",
    "fact_hold",
    "gate",
    "precheck_half",
    "split_checked_by",
    "strongest",
    "view_condition",
    "write_audit",
]
