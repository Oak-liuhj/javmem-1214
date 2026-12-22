"""合并卡片上模型的看法（J3.6，D100 第 8 条）：只当参考，不算数，合不合都是人点了才算（04 p9）。

- **什么时候调：** `javmem entities --show` 出一条提议的卡片时调一次。结果按“提议里的实体、送出去的文字、提示词版本、
  模型”存在账本里（merge_judgments），同样的再出卡片不重调。列清单（--proposals）时不调。
- **送什么：** 每个实体的名字、类型、别的叫法、事实的条数和起止日子、两句原话。都只用不是 private 的包里的：
  名字、叫法要在不是 private 的包里有出处（标准名没有的用有出处的叫法代替），原话不送 private 的包里的句子；
  整段按打码模式表打一遍，再把主人的名字（主人的名字的配置）换成“主人”（夹在别的词里的，整个词换成“[某]”），还扫得出来的不发。
  有实体一个能送的名字都没有的，不发。
- **要它回什么：** JSON `{"same": "yes" | "no" | "unsure", "reason": "一句话"}`，用结构化输出，回来再校验一遍；
  格式错重试一次，还错就在卡片上写“模型没给出看法”。
- **调用的规矩和 L3 一样**（extract._Run）：用抽取在用的那个模型（JAVMEM_LLM_*），碰到限流退避，超时只再试一次；
  每次调用的输入、输出 token 记进 token 账（标签默认 javmem-merge，用途 merge_judgment），算在总的额度里。
  开调前看 token 账里一共用了多少（各个标签加起来），加上这一次的估计超过额度的不调，卡片上写“没调模型（额度不够）”。
- **撤回、彻底删除：** 存下的看法里理由是模型从原话写的，送过的句子撤回了、包撤回了或者删了，这一条删掉（forget_judgments）。

提示词在 prompts/ 下，带版本号；改了提示词或输出结构要换版本号，也要改 JUDGE_PROMPT_SHA256。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from importlib import resources
from types import ModuleType

from javmem import extra_missing
from javmem.infrastructure.models.llm import Usage

JUDGE_PROMPT_VERSION = "m1-v1"
JUDGE_PROMPT_SHA256 = "71b41816daf0d759662c67896ebb0a46bf306207b91e62e48e357c99664670a1"
SAME = ("yes", "no", "unsure")
SAME_TEXT = {"yes": "像同一个", "no": "不像同一个", "unsure": "拿不准"}
JUDGE_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["same", "reason"],
    "properties": {"same": {"type": "string", "enum": list(SAME)}, "reason": {"type": "string"}},
}

# 卡片上那一行的几种样子
OK = "ok"
CACHED = "cached"
NOT_SENT = "not_sent"
BUDGET = "budget"
FAILED = "failed"
OFF = "off"


NOT_INSTALLED = "这里没装"  # 卡片上那一行：没调模型（这里没装）


def samecheck_half() -> ModuleType | None:
    """送什么、调模型的那一半（javmem.samecheck_run）；没装（正式库，卡片都是 --no-model 出的）是 None：卡片照出，模型那一行写
    “没调模型（这里没装）”。"""
    try:
        import javmem.application.extraction.samecheck_run as run
    except ModuleNotFoundError as error:
        if extra_missing(error, "javmem.application.extraction.samecheck_run"):
            return None
        raise
    return run


_RUN_EXPORTS = frozenset(
    {
        "FormatError",
        "JUDGE_SCHEMA_NAME",
        "JudgeRequest",
        "Sendable",
        "build_request",
        "cached",
        "judge",
        "parse_judgment",
        "sendable_of",
    }
)


def __getattr__(name: str) -> object:
    """兼容旧调用方：模型判断的运行实现按需加载，避免和实体管理模块循环导入。"""
    if name not in _RUN_EXPORTS:
        raise AttributeError(name)
    from javmem.application.extraction import samecheck_run

    return getattr(samecheck_run, name)


def load_judge_prompt(version: str = JUDGE_PROMPT_VERSION) -> str:
    text = (resources.files("javmem.application.extraction") / "prompts" / f"{version}.md").read_text(encoding="utf-8")
    return text.replace("\r\n", "\n")


def judge_fingerprint(version: str = JUDGE_PROMPT_VERSION) -> str:
    """提示词连同输出结构的指纹。"""
    text = load_judge_prompt(version) + "\n" + json.dumps(JUDGE_SCHEMA, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Judgment:
    status: str
    same: str | None = None
    reason: str = ""
    detail: str = ""
    usage: Usage = field(default_factory=Usage)

    def line(self) -> str:
        """卡片上那一行：单独一行，标着只当参考。"""
        head = "模型的看法（只当参考，不算数）："
        if self.same is not None:
            return f"{head}{SAME_TEXT[self.same]}。理由：{self.reason}"
        text = {
            BUDGET: "没调模型（额度不够）",
            NOT_SENT: f"没调模型（{self.detail}）",
            OFF: "没调模型（这次不调）",
        }.get(self.status, f"模型没给出看法（{self.detail}）" if self.detail else "模型没给出看法")
        return head + text


# ---------- 回来的 ----------


def forget_judgments(conn: sqlite3.Connection) -> int:
    """撤回、彻底删除以后：送过的句子撤回了（或者原文索引里已经没有了）、包撤回了或者删了的看法删掉。不自己开事务。"""
    rows = conn.execute("SELECT judgment_key, sentences, packets FROM merge_judgments").fetchall()
    doomed = []
    for row in rows:
        packets = json.loads(row["packets"])
        gone = any(
            conn.execute(
                "SELECT 1 FROM packets WHERE packet_id = ?1 AND (withdrawn_at IS NOT NULL OR purged_at IS NOT NULL)"
                " UNION ALL SELECT 1 FROM withdrawn_packets WHERE packet_id = ?1 LIMIT 1",
                (packet_id,),
            ).fetchone()
            for packet_id in packets
        )
        if not gone:
            for sentence_id in json.loads(row["sentences"]):
                found = conn.execute(
                    "SELECT withdrawn_at FROM raw_sentences WHERE sentence_id = ?", (sentence_id,)
                ).fetchone()
                if found is None or found[0] is not None:
                    gone = True
                    break
        if gone:
            doomed.append(row["judgment_key"])
    for key in doomed:
        conn.execute("DELETE FROM merge_judgments WHERE judgment_key = ?", (key,))
    return len(doomed)
