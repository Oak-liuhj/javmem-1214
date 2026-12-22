"""软变化判定的那一次调用（J4.5）：一道题（javmem.domain.extraction.soft.cases）写成发给模型的文字，回来的结论校验好，存进 `soft.db`。

**发什么：** 提示词 prompts/soft-v3.md 当系统提示词（固定的，可以缓存）。每道题：

    【包日期】2026-11-07（要判的那几行是 2026-11-07 10:30 说的）
    【旧的】
    O1 关系：林工 负责 东湖那批订单。生效；2026-10-12 起；最后一次说到 2026-11-02。
    【前后文】
    T1 [2026-11-07 10:28] 我：……
    T2 [2026-11-07 10:30] desk-bot〔引用〕：……
    【要判的】T2

原文里的〔〕换成［］、换行换成空格（和 L3 一样，原文伪造不了我们的标注）；每一行、旧的那几句、说话人、包日期都按
打码模式表打一遍码，写出来的每一行再整行扫一遍（拼成“说话人：原文”可能就是一个验证码），还扫得出密码、密钥这类的，
这道题不发（`leftover`）；private 的不发；太长的不发（`too_big`）。

**回什么：** 结构化输出（SCHEMA），每条旧的一项：target、about、verdict（A 到 F）、condition、effective_at、
effective_precision、new_value、sure、finance、quote、reason。回来以后自己再校验一遍：不是 JSON、字段不对、旧的漏了、
多了、重复了，算格式错误，重试一次。另外算三样记在每一项上：`quote_ok`（引文在要判的那几行里找得到，比法和 L4 的 G1
一样）、`consistent`（说没说到它却判了暂停、结束、换新的，算说不通）、`date_ok`（effective_at 的写法认得出；认不出的
换成 null）。

**键和存法：** 键是“提示词版本和指纹、模型（带 effort）、发出去的文字、第几遍（--repeat）”，同样的输入不再调。存在
数据目录的 `soft.db`（不进账本，删了重跑）：`verdicts` 一个键一行（发出去的文字、原样的回复、校验过的结论、用量），
`calls` 每次调用一行（只有状态和 token），`runs` 跑一次一行。

**怎么调：** 照 javmem.application.extraction.extract 的那一套（L3、L4 复核都用它）：同时最多 2 个，限流退避，预算按标签算，每次调用
记账（purpose `soft_change`），超时只再试一次，格式错重试一次；截断、拒答、太长、格式错过的默认不再调（--retry-failed
才重调）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from javmem.application.extraction.extract import (
    CACHED,
    DONE,
    FAILED,
    NOT_STARTED,
    ExtractOptions,
    FormatError,
    Model,
    ModelRun,
    WindowOutcome,
)
from javmem.application.extraction.soft.verdicts import ITEM_FIELDS
from javmem.application.extraction.soft.verdicts import LOCK_FILE as LOCK_FILE
from javmem.application.extraction.soft.verdicts import PRECISIONS as PRECISIONS
from javmem.application.extraction.soft.verdicts import PROMPT_SHA256 as PROMPT_SHA256
from javmem.application.extraction.soft.verdicts import PROMPT_VERSION as PROMPT_VERSION
from javmem.application.extraction.soft.verdicts import SCHEMA as SCHEMA
from javmem.application.extraction.soft.verdicts import STORE_FILE as STORE_FILE
from javmem.application.extraction.soft.verdicts import SoftRequest as SoftRequest
from javmem.application.extraction.soft.verdicts import SoftStore as SoftStore
from javmem.application.extraction.soft.verdicts import StoreBusy as StoreBusy
from javmem.application.extraction.soft.verdicts import StoredVerdict as StoredVerdict
from javmem.application.extraction.soft.verdicts import case_key as case_key
from javmem.application.extraction.soft.verdicts import load_prompt as load_prompt
from javmem.application.extraction.soft.verdicts import normal_date as normal_date
from javmem.application.extraction.soft.verdicts import prompt_fingerprint as prompt_fingerprint
from javmem.application.extraction.soft.verdicts import render_case as render_case
from javmem.application.extraction.soft.verdicts import shown_text as shown_text
from javmem.application.extraction.soft.verdicts import store_signature as store_signature
from javmem.application.extraction.soft.verdicts import stored_items as stored_items
from javmem.application.extraction.verify import fold, fold_quote
from javmem.domain.extraction.soft import rules
from javmem.domain.extraction.soft.cases import Case
from javmem.domain.governance.redaction import RedactionPattern
from javmem.infrastructure.models.llm import ModelReply, Usage
from javmem.shared.runtime.usage import TokenLedger

SCHEMA_NAME = "javmem_soft_v1"
PURPOSE = "soft_change"
VERDICTS_FORMAT = "javmem-soft-verdicts/1"
UNSENT = "unsent"  # 不发的：private、打码没打干净、太长
_RANK = {"minute": 0, "day": 1, "month": 2, "quarter": 3, "year": 4}


def _check_item(raw: object, where: str) -> dict[str, object]:
    if not isinstance(raw, dict) or set(raw) != set(ITEM_FIELDS):
        raise FormatError(f"{where} 的字段不对")
    checks: dict[str, Callable[[object], bool]] = {
        "target": lambda v: isinstance(v, str),
        "about": lambda v: isinstance(v, bool),
        "verdict": lambda v: v in rules.VERDICTS,
        "condition": lambda v: v is None or isinstance(v, str),
        "effective_at": lambda v: v is None or isinstance(v, str),
        "effective_precision": lambda v: v in PRECISIONS,
        "new_value": lambda v: v is None or isinstance(v, str),
        "sure": lambda v: isinstance(v, bool),
        "finance": lambda v: isinstance(v, bool),
        "quote": lambda v: isinstance(v, str),
        "reason": lambda v: isinstance(v, str),
    }
    for name, ok in checks.items():
        if not ok(raw[name]):
            raise FormatError(f"{where}.{name} 不对")
    return dict(raw)


def quote_found(quote: str, request: SoftRequest) -> bool:
    """引文在要判的那几行里找得到：比法和 L4 的 G1 一样（空白、全半角、两头的标点不算差别），空的不算。"""
    folded = fold_quote(quote)
    return bool(folded) and any(folded in fold(request.shown.get(ref, "")) for ref in request.targets)


def parse_reply(content: str, request: SoftRequest) -> dict[str, object]:
    """校验模型的回复，不对抛 FormatError。返回 {"items": [...]}，每项照旧的的先后，加上 quote_ok、consistent、date_ok。"""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, RecursionError):
        raise FormatError("不是 JSON") from None
    if not isinstance(data, dict) or set(data) != {"items"} or not isinstance(data["items"], list):
        raise FormatError("要写成 {items: [...]}")
    items = [_check_item(raw, f"items[{n}]") for n, raw in enumerate(data["items"])]
    targets = [str(item["target"]) for item in items]  # 上面查过是字符串
    if sorted(targets) != sorted(request.olds) or len(set(targets)) != len(targets):
        raise FormatError("每条旧的要回一项，不漏、不多、不重复")
    order = {ref: n for n, ref in enumerate(request.olds)}
    out = []
    for item in sorted(items, key=lambda one: order[str(one["target"])]):
        at = item["effective_at"]
        normal = normal_date(str(at), request.said_at) if at is not None else None
        date_ok = at is None or normal is not None
        if normal is None:
            item["effective_at"], item["effective_precision"] = None, "unknown"
        else:
            item["effective_at"] = normal[0]
            claimed = str(item["effective_precision"])
            if claimed == "unknown" or _RANK[claimed] < _RANK[normal[1]]:
                item["effective_precision"] = normal[1]  # 精度没写、或者比写法还细的，照写法算
        item["quote_ok"] = quote_found(str(item["quote"]), request)
        item["consistent"] = item["about"] is True or item["verdict"] not in ("B", "C", "D")
        item["date_ok"] = date_ok
        out.append(item)
    return {"items": out}


# ---------- 存 ----------


@dataclass(frozen=True)
class _CaseRef:
    """extract.ModelRun 认的“窗口”：只用它的编号。"""

    window_id: str


class _SoftRun(ModelRun):
    purpose = PURPOSE
    schema = SCHEMA
    schema_name = SCHEMA_NAME

    def parse(self, content: str, request: object) -> dict[str, object]:
        assert isinstance(request, SoftRequest)
        return parse_reply(content, request)

    def save(
        self, window: object, request: object, key: str, reply: ModelReply, parsed: dict[str, object], usage: Usage
    ) -> None:
        assert isinstance(request, SoftRequest)
        cast(SoftStore, self.store).save_verdict(
            key=key, request=request, model=self.model.cache_name, reply=reply, parsed=parsed, usage=usage
        )  # type: ignore[attr-defined]

    def record_call(self, row: Mapping[str, object]) -> None:
        cast(SoftStore, self.store).record_call(row)


@dataclass
class JudgeResult:
    run_id: str
    outcomes: dict[str, WindowOutcome]  # 题号 → 这一次怎么样了
    requests: dict[str, SoftRequest]
    keys: dict[str, str]
    stopped: str | None

    def count(self, status: str) -> int:
        return sum(1 for outcome in self.outcomes.values() if outcome.status == status)

    def summary(self) -> dict[str, object]:
        statuses: dict[str, int] = {}
        for outcome in self.outcomes.values():
            statuses[outcome.status] = statuses.get(outcome.status, 0) + 1
        usage = Usage()
        for outcome in self.outcomes.values():
            usage = usage + outcome.usage
        return {
            "cases": len(self.outcomes),
            "statuses": dict(sorted(statuses.items())),
            "stopped": self.stopped,
            **usage.as_dict(),
        }


def plan(
    cases: Sequence[Case],
    model_name: str,
    store: SoftStore,
    patterns: Sequence[RedactionPattern],
    *,
    repeat: int = 0,
    max_input_chars: int = 60000,
    retry_failed: bool = False,
) -> dict[str, int]:
    """不调模型，数一数：几道题、存过的、不发的、以前失败过的、要调的、一共多少字。"""
    counts = {"cases": len(cases), "cached": 0, "unsent": 0, "failed_before": 0, "to_call": 0, "chars": 0}
    for case in cases:
        request = render_case(case, patterns)
        key = case_key(request, model_name, repeat=repeat)
        if request.private or request.leftover or len(request.text) > max_input_chars:
            counts["unsent"] += 1
        elif store.verdict(key) is not None:
            counts["cached"] += 1
        elif not retry_failed and store.last_failure(key) is not None:
            counts["failed_before"] += 1
        else:
            counts["to_call"] += 1
            counts["chars"] += len(request.text)
    return counts


def run_judge(
    cases: Sequence[Case],
    model: Model,
    store: SoftStore,
    *,
    patterns: Sequence[RedactionPattern] = (),
    ledger: TokenLedger | None = None,
    options: ExtractOptions | None = None,
    log: Callable[[str], None] | None = None,
    repeat: int = 0,
) -> JudgeResult:
    """一批题：存过的直接用，不发的、以前失败过的跳过，剩下的调模型。"""
    options = options or ExtractOptions(tag="javmem-soft")
    run = _SoftRun(model, store, ledger, options, log, system=load_prompt(), prompt=PROMPT_VERSION)  # type: ignore[arg-type]
    store.start_run(
        run.run_id,
        {
            "purpose": PURPOSE,
            "prompt": PROMPT_VERSION,
            "model": model.cache_name,
            "repeat": repeat,
            **options.describe(),
        },
    )
    outcomes: dict[str, WindowOutcome] = {}
    requests: dict[str, SoftRequest] = {}
    keys: dict[str, str] = {}
    todo: list[tuple[_CaseRef, SoftRequest, str]] = []
    for case in cases:
        request = render_case(case, patterns)
        key = case_key(request, model.cache_name, repeat=repeat)
        requests[case.id], keys[case.id] = request, key
        if request.private:
            outcomes[case.id] = WindowOutcome(case.id, key, UNSENT, detail="private")
        elif request.leftover:
            outcomes[case.id] = WindowOutcome(case.id, key, UNSENT, detail="leftover")
        elif len(request.text) > options.max_input_chars:
            outcomes[case.id] = WindowOutcome(case.id, key, UNSENT, detail="too_big")
        elif store.verdict(key) is not None:
            outcomes[case.id] = WindowOutcome(case.id, key, CACHED)
        elif not options.retry_failed and (failure := store.last_failure(key)) is not None:
            outcomes[case.id] = WindowOutcome(
                case.id, key, FAILED, detail=f"{failure}（以前失败过，--retry-failed 才重调）"
            )
        else:
            todo.append((_CaseRef(case.id), request, key))
    if options.limit is not None:
        for ref, _, key in todo[options.limit :]:
            outcomes[ref.window_id] = WindowOutcome(ref.window_id, key, NOT_STARTED, detail="limit")
        todo = todo[: options.limit]
    pool = ThreadPoolExecutor(max_workers=max(1, options.concurrency))
    try:
        futures = [pool.submit(run.work, ref, request, key) for ref, request, key in todo]  # type: ignore[arg-type]
        for future in futures:
            outcome = future.result()
            outcomes[outcome.window_id] = outcome
            run.progress(outcome, len(todo))
    except BaseException:  # Ctrl+C 这类：排着队的不再开始，正在调的停在下一次之前（和 L3 一样）
        run.halt("interrupted")
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    finally:
        pool.shutdown(wait=True)
    result = JudgeResult(run.run_id, {case.id: outcomes[case.id] for case in cases}, requests, keys, run.stopped)
    store.finish_run(run.run_id, result.summary())
    return result


# ---------- 结论写出去 ----------


def verdict_records(cases: Sequence[Case], result: JudgeResult, store: SoftStore) -> list[dict[str, object]]:
    """每道题一项：键、这一次的状态、每条旧的结论和 L5 的动作。没有结论的（不发、失败、没开始），items 是空的，
    L5 照“还没判”办（rules.not_judged）。"""
    out = []
    for case in cases:
        outcome = result.outcomes[case.id]
        stored = store.verdict(result.keys[case.id])
        items = []
        if stored is not None:
            for item in stored.parsed.get("items", []):  # type: ignore[union-attr]
                items.append({**item, "action": rules.action(item, said_at=case.said_at).as_dict()})
        out.append(
            {
                "case": case.id,
                "key": result.keys[case.id],
                "status": outcome.status if stored is None else (DONE if outcome.status == DONE else CACHED),
                "detail": outcome.detail,
                "response_model": stored.response_model if stored is not None else None,
                "items": items,
                "not_judged": None if stored is not None else rules.not_judged().as_dict(),
            }
        )
    return out


def dump_verdicts(records: Sequence[Mapping[str, object]], path: Path, *, model: str, repeat: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "format": VERDICTS_FORMAT,
        "prompt": PROMPT_VERSION,
        "model": model,
        "repeat": repeat,
        "written_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "cases": list(records),
    }
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
