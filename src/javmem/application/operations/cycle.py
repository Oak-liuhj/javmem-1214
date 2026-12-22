"""按时跑的一轮（D248）：`javmem cycle --library prod --budget 300000 [--day-budget 600000]`。

计划任务每天跑两回（`javmem schedule`），手动也能跑。一轮照这个先后走；每一段都起一个子进程跑现成的命令（和手动跑的
一字不差），输出都进这个进程的标准输出、标准错误（计划任务跑时就是日志）：

1. **一轮的锁：** 数据目录的 `.cycle.lock`（进程死了系统会放开；锁的是远处的一个字节，备份照样拷得了这个空文件）。
   上一轮还没完：退出码 3，什么都不做。同一个数据目录一次只有一轮，正式库、测试库也不并着跑。
2. **前面的程序**（`--before`，可以不给）：比如仓库外转 1.2 包的小帮手。参数是数据目录；`.py` 交给跑 javmem 的那个解释器，
   `.ps1` 交给系统目录底下那个 PowerShell（写全路径）；在一个用完就删的临时目录里跑；环境里的 `JAVMEM_*` 一个都不给
   （和 `backup --push` 一样，它要什么写进它自己的配置）；到点（`--before-minutes`）连它底下的子进程一起停。出错、到点了
   这一轮记成有要看的，照样往下收件：别的来源的包、上回欠下的照样处理。
   schedule run 整轮再试的那一回不再跑它（复核 m30 低 3）：只认 schedule run 再试的那几回（它从第 2 回起在环境里给
   `JAVMEM_SCHEDULE_RETRY`，只是第几回；手动跑的、按时跑的头一回没有它，照跑：复审第三回低 1），同一个库最近的一回让开了
   （退出码 3），那一回它跑成了（或者也是这样跳过的），之后没有真跑了的一回（哪个库的都算），而且跑成的那一刻离现在不超过
   BEFORE_FRESH（4 个小时）：说一句“上一回刚跑过前面的程序（让开了），这回不再跑”。`cycle-status.json` 每一回都记着它跑没
   跑成（`before`：跑成了、没成、跳过了，跑成的那一刻，是哪个程序）。
3. **收件：** `javmem intake`。收件自己只在“出错”时退出码 1，拒收不算：一轮另数这一回新写的拒收说明（`failed/` 底下的
   `*.error.txt`），有就算有要看的。
   收件以后、抽取以前：数据目录的 retract 目录里有撤回单（D482，隔轮撤回，feed12 写的）才跑 `javmem retract`，这一轮收进来的目标包抽取以前就撤了；它出什么事（被占着、有没撤成的）都不停这一轮，算有要看的。
4. **这一回能花多少：** 标签是 `cycle-库-日子-时分秒`（JAVMEM_TIMEZONE 的钟），只这一回用（账里已经有了的、没收尾记着的，
   后面加 -2、-3）。能花的是 `--budget` 和“今天还剩的”（`--day-budget` 减去今天已经用的）里小的那个。“今天用的”数所有一轮的
   标签（正式库、测试库，按时跑的、手动跑的都算），照每一行记账的时刻算日子（半夜跨过去的那一回，过了零点花的算第二天）；本机
   Qwen 记账时另起的标签（后面带 `-b4`、`-c2` 这样）、向量的（`-vectors`）不算。今天的用完了，这一回不抽，照样写账。记账照抽取
   那一本（`JAVMEM_TOKEN_LEDGER`，不设是数据目录的 `logs/token-ledger.csv`）。
   **没收尾的那几回**（审阅 m29 严重 1）：抽取的账是一次调用拿到回复以后才记的，一轮在付钱的调用当中被强停（注销、关机、到点
   `taskkill /F`）、崩了，或者账写不进去，在途的那几次钱花了、账里没有。所以开始抽取之前先在数据目录 `logs/cycle-open.json`
   （OPEN_FILE）记一笔“这一回开了”：标签、这一回最多能花的、开始抽取的时刻，和最晚还可能在花钱的时刻（`until`：一轮开始，
   加 `--max-minutes`（一轮的截止时间从一轮开始算，到了不再开始新的调用），给了前面的程序的再加 `--before-minutes`，加在途的
   那一次调用最长要等多久（连上的时限加两回读的时限，照抽取用的那份设置，至少 CALL_TAIL），再加抽取自己起来的那一会儿）。
   抽取回来、照它的退出码和摘要算收了尾的，划掉这一笔、照账里这个标签的行算：0、1、4 要拿得到摘要；2（设置不对）、3（拿不到
   结果库的锁）是抽取自己好好退出来的，没有摘要也算：调过的都已经回来、记了账，几段的线程池都等在途的回来才走（复审低 2）；
   退出 5 不算，摘要里写着账、结果库写不进去、被打断的（本该报 5，后面又出了错盖成了 2 这种）也不算。记着没划掉的，按它最多能花的
   算进它可能还在花钱的每一天（开始抽取那天到 until 那天：过了零点才被强停的，在途那几次是第二天花的，复审中等 1），那几天
   不再另加这个标签在账里的行（宁多不少；那一天账里这个标签记上的比它还多的照记上的算），别的日子照记上的算。拿到一轮的锁以后
   还记着的，一定是以前那一回留下的（同一个数据目录不会有两轮一起跑）：这一回说一句、算有要看的，只说一次，真跑了的那一回
   说了才算说过了（让开的那一回退出 3，不算，复审低 1）；说过了、until 也过了两天的清掉。拿到一轮的锁、结果库的锁也空着时，
   那一回起的抽取也一定不在跑了：它们最晚还可能花钱的时刻（until）截到现在，写回去（复核 m30 低 1：`--max-minutes` 写得
   很大的，不截要算进以后好几个月），截完以后碰到的每一天照样各算一份；结果库的锁被占着的先不截。这一笔记不上的不抽（当跑到
   一半出错）；这个文件读不了、格式不对的算设置错误，什么都不做（宁可不跑，也不少算）。`--fake` 不记（不花钱）。
5. **抽取：** `javmem extract --library 库 --tag 标签 --budget 能花的 --max-minutes 剩下的 --summary 临时文件`（`--recheck`
   照传）。`--budget` 是这个标签一共的，标签只这一回用，所以就是这一回的封顶。照抽取的 `--summary` 分清停下的原因：
   - 封顶、到点停下的（抽取说 `budget`、`deadline`，或者这一轮的时间过了），剩下的窗口下一回接着抽：不算出错。能花的是今天
     还剩的（比 `--budget` 小）又停在封顶上的，是今天的封顶到了（`day_budget`），不是这一回的。
   - 模型那边停下的（抽取说 `transport`、`server_error`、`rate_limit`、`unavailable` 连着出错，或者密钥、额度、代理、本机
     模型这几种）：模型调不通，最后报 4；已经抽出来的照样写账。
   - 这一回调了、没抽成的窗口（拒答、太长、内容被挡、格式错、截断这类）：有要看的。以前就没抽成、这一回没再调的（`failed_before`、
     打码没打干净、太大）写账会标 failed、巡检报，不算这一回的；偶尔一个窗口网络出错、限流、没连着出错的，下一回接着调，
     也不算；可同一个库连着 TRANSIENT_ROUNDS 回都有这样的窗口，算有要看的（同一个窗口一直这样，每回白花一次钱）。
   - 判断 C、事实的判断本机那一档说太长、没判上的（当没把握照规矩办了）：有要看的。
   - 抽取退出码 1 却没写摘要的：多半是崩了（没接住的错也是 1），当跑到一半出错（5）。写账一样。
   提示词是一次只抽一个包的那种（`PRE_R_PROMPTS`）：抽一个、写一个，循环到排完、封顶、到点；一遍没往前走就停，不空转。
6. **写账：** `javmem write --library 库 --tag 标签-vectors`（向量另一个标签，不占抽取的预算）。写完接着同步主图（写账本来就做）；
   写账说要整张同步的，提醒去跑 `javmem graph sync`（整张同步可能要几个小时，不在一轮里跑）。写账每回都会把以前就标成
   failed 的包再标一遍，所以“新标成 failed 的包”照这一轮前后标着 failed 的包数比。
   **抽过了以后哪一段说别的在跑**（复审中等 2）：这一回已经跑过抽取（钱可能花了），写账说别的在跑（3：备份、手动跑的拿着
   写账的锁），或者一次只抽一个包时后面几遍的抽取拿不到结果库的锁：不整轮退出 3（schedule run 看到 3 会整轮重跑，新的标签、
   新的一份封顶），一轮自己隔一会儿再试那一段，照 schedule run 再试的那种（头一回等 1 分钟，以后一回比一回长一倍，最长 10 分钟），
   一直试到这一轮的时限（`--max-minutes`，最后一回最晚在那时候起）。到了还是写不上：说一句“抽出来的已经存下了，写账一直被
   占着，下一回接着写”，算有要看的（1）；抽取一直拿不到的：前面几遍抽出来的都写了，剩下的下一回接着抽，也是 1。
7. **收尾：** 打一行总的；`--summary` 写成 JSON；数据目录 `logs/cycle-status.json` 记这一回（留最近 RECENT 回，记着是哪个库；
   这一回的标签记了多少 token 是 `used`，其中照最坏估的是 `estimated`：发出去没拿到回复、接口没给用量的那几行，D284 单列，
   封顶照旧连它一起算；有的话总的那一行也说），
   同一个库连着几回封顶还欠着照它数（说的时候分清是每回的、每天的封顶还是每回的时间太紧）；记着没收尾那几回的文件：以前
   没收尾的，这一回真跑了的（不是 3）标上说过了，说过了、until 也过了两天的清掉，这一回没收尾的留着。都只有数、编号、标签
   （还有前面的程序是哪一个），没有原文。
   **让开了的那几回**（退出码 3：还没花钱就让开的，见“退出码”；`schedule run` 撞上了会隔一会儿再跑一回）：不进“连着几回”的数，
   不算一回、也不打断前后连着的；同一个库上一回真跑了以后连着让开的几回只记一笔（最近的那一回，`yields` 几回、`first_yield_at`
   头一回几点、`used` 加起来：抽过了以后才忙的现在一轮自己再试、不退出 3，让开的那几回照理都是 0），不把真跑了的那几回从
   最近 RECENT 回里挤掉。

**试流程（`--fake`）：** 抽取用假模型、写账用假向量，结果照样写进结果库、账本，所以只给测试库（`--library test`），或者系统
临时目录（`tempfile.gettempdir()`）底下的数据目录用（联接、链接照它真的在哪算）；别的报设置错误，什么都不做（审阅 m29 低 11）。

**退出码：** 0 都做完了（封顶、到点停下、剩下的下一回接着抽的也是 0，`backlog` 里写着还欠多少）；1 跑完了，有要看的：
拒收的包、这一回没抽成的窗口、新标成 failed 的包、没用上的包、前面的程序出错、事实没向量、主图没同步上、要整张同步，
同一个库连着 TRANSIENT_ROUNDS 回都有窗口网络出错、限流这类没抽成，同一个库连着 BACKLOG_ROUNDS 回
（两天）都封顶停下还欠着（封顶太紧），以前有一回没收尾（第一次看到的这一回说），抽过了以后写账、抽取一直被占着、试到时限
也没成；2 设置不对（`--max-minutes` 最多 MAX_MINUTES 分钟、`--before-minutes` 最多 MAX_BEFORE_MINUTES 分钟，和单子
一样，复核 m30 低 1）；3 别的在跑，还没花钱就让开了（上一轮没完；收件有一个别的在跑；头一遍抽取一开头拿不到结果库的锁；
这一回没跑抽取（今天的封顶到了、时间到了）时写账有一个别的在跑）；4 模型或者向量服务调不通（已经抽出来的照样写账，最后报 4）；
5 跑到一半出错（一段崩了、写不进去）。2、3、5 当场停，后面的不跑；4 记着、最后报；再是 1；都没有是 0。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path

from javmem.application.operations.schedule.runlog import BUSY_FIRST_PAUSE, BUSY_MAX_PAUSE, RETRY_ENV, write_json_beside
from javmem.infrastructure.models.llm import AUTH, BAD_REQUEST, PROXY, QUOTA, RATE_LIMIT, SERVER, TRANSPORT, UNAVAILABLE
from javmem.infrastructure.operations.proc import NOT_STARTED, powershell_exe, run_tree, without_javmem
from javmem.shared.runtime.config import TEST, ConfigError, Library, Settings
from javmem.shared.runtime.timeutil import iso, parse_aware
from javmem.shared.runtime.usage import TokenLedger

FIRST_RETRY_ATTEMPT = 2

EXIT_OK, EXIT_ATTENTION, EXIT_CONFIG, EXIT_BUSY, EXIT_STOPPED, EXIT_RUNTIME = 0, 1, 2, 3, 4, 5
STOP_NOW = frozenset({EXIT_CONFIG, EXIT_BUSY, EXIT_RUNTIME})
FORMAT = "javmem-cycle/1"
STATUS_FORMAT = "javmem-cycle-status/1"
LOCK_FILE = ".cycle.lock"
STATUS_FILE = "cycle-status.json"  # 数据目录 logs/ 下
OPEN_FILE = "cycle-open.json"  # 数据目录 logs/ 下：抽取开了、还没收尾的那几回（审阅 m29 严重 1）
OPEN_FORMAT = "javmem-cycle-open/1"
OPEN_KEEP = timedelta(days=2)  # 没收尾的那一笔：说过了、最晚还可能花钱的那一刻（until）也过了这么久的，清掉
CALL_TAIL = timedelta(
    minutes=15
)  # 到了截止时间不再开始新的调用，在途的那一次至少还要等这么久（Flex 一回读就等 15 分钟）
START_SLACK = timedelta(minutes=5)  # 抽取自己起来、读设置的那一会儿：它的截止时间照它自己起来的时刻算，比一轮算的晚一点
MAX_MINUTES = 720.0  # --max-minutes 最多这么多分钟，和单子（tasks.round.max_minutes）一样（复核 m30 低 1）
MAX_BEFORE_MINUTES = 240.0  # --before-minutes 最多这么多分钟，和单子（tasks.round.before_minutes）一样
BEFORE_FRESH = timedelta(
    hours=4
)  # 上一回让开了、它前面的程序跑成了：跑成的那一刻离现在不超过这么久，这一回不再跑（复核 m30
# 低 3）。只管 schedule run 再试的那几回（复审第三回低 1）：照单子样子一轮忙了再试最多 165 分钟（备份的时限 120、前面的程序 30、
# 余地 15），盖得住；手动跑的、下一回按时跑的头一回本来就照跑
BEFORE_OK, BEFORE_FAILED, BEFORE_SKIPPED = (
    "ok",
    "failed",
    "skipped",
)  # cycle-status.json 记的前面的程序：跑成了、没成、跳过了
UNRECORDED = frozenset(
    {"ledger", "store", "interrupted"}
)  # 抽取摘要里写着这几种停下的：账可能没记全（本该报 5），不算收尾
RECENT = 40  # cycle-status.json 留最近几回：盯换版本要拿换上以前 7 天和以后 7 天比（release.watch_items），一天两轮是 28 回，余下的给让开的那几笔
BACKLOG_ROUNDS = 4  # 同一个库连着这么多回（一天两回，两天）都封顶、到点停下还欠着，算有要看的
TRANSIENT_ROUNDS = 2  # 同一个库连着这么多回都有窗口网络出错、限流这类没抽成（没连着出错停下），算有要看的
DEFAULT_MAX_MINUTES = 240.0
DEFAULT_BEFORE_MINUTES = 30.0
VECTOR_SUFFIX = "-vectors"
TAG = re.compile(r"cycle-(?:prod|test)-(\d{8})-\d{6}(?:-\d+)?")  # 一轮自己的标签
NORMAL_STOPS = frozenset({"budget", "day_budget", "deadline"})  # 这几种停下，剩下的下一回接着：不算出错
SERVICE_KINDS = frozenset({TRANSPORT, SERVER, RATE_LIMIT, UNAVAILABLE, AUTH, QUOTA, PROXY, BAD_REQUEST})  # 模型那边的
# （javmem.infrastructure.models.llm 的种类，超时也记成 transport）：连着出错停下的报 4；一个窗口偶尔一回的，下一回接着调
OLD_FAILURES = frozenset(
    {"failed_before", "unredacted", "too_big"}
)  # 以前就没抽成、这一回没再调的：写账标 failed、巡检报
GRAPH_FINE = frozenset({"ok", "idle", "not_set_up", "disabled"})  # 写账接着同步主图：这几种不用看

Runner = Callable[[Sequence[str]], int]
Out = Callable[[str], None]

_STOP_TEXT = {"budget": "这一回的封顶到了", "day_budget": "今天的封顶到了", "deadline": "这一轮的时间到了"}
_TIGHT = {
    "budget": "每回的封顶（--budget）",
    "day_budget": "每天的封顶（--day-budget）",
    "deadline": "每回的时间（--max-minutes）",
}  # 连着几回停下还欠着：是哪个数太紧


class CycleBusy(Exception):
    """上一轮还没跑完。"""


@contextmanager
def cycle_lock(data_dir: Path) -> Iterator[None]:
    """同一个数据目录同一时间只有一轮。锁跟着进程走，进程死了系统会放开；锁的是锁文件远处的一个字节
    （`runlog.FAR_BYTE`）：一轮正跑着的时候备份照样拷得了这个空文件。"""
    from javmem.application.operations.schedule.runlog import LockBusy, file_lock

    data_dir.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        try:
            stack.enter_context(file_lock(data_dir / LOCK_FILE))
        except LockBusy:
            raise CycleBusy("上一轮还没跑完（.cycle.lock 被占着），这一回不跑") from None
        yield


def javmem_runner(args: Sequence[str]) -> int:
    """跑一条 javmem 命令：子进程、同一个解释器，输出直接进这个进程的标准输出、标准错误。"""
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        return subprocess.run([sys.executable, "-X", "utf8", "-m", "javmem", *args], check=False).returncode
    except OSError:
        return NOT_STARTED


@dataclass(frozen=True)
class Opened:
    """抽取开了、还没收尾的一回，一回记一条（OPEN_FILE）：标签、这一回最多能花的、开始抽取的时刻、最晚还可能在花钱的时刻
    （until，见模块开头），以后的一回说过了没有。"""

    tag: str
    allowed: int
    started_at: datetime
    until: datetime
    reported: bool = False

    def span(self, tz: tzinfo | None) -> tuple[date, date]:
        """它可能还在花钱的头一天、最后一天（tz 那个时区的日子）。"""
        first = self.started_at.astimezone(tz).date()
        return first, max(first, self.until.astimezone(tz).date())

    def covers(self, day: date, tz: tzinfo | None) -> bool:
        first, last = self.span(tz)
        return first <= day <= last

    def days_text(self, tz: tzinfo | None) -> str:
        first, last = self.span(tz)
        if first == last:
            return first.isoformat()
        return f"{first.isoformat()} 到 {last.isoformat()}（跨了零点：它可能还在花钱的每一天各算一份）"

    def as_json(self) -> dict[str, object]:
        return {
            "tag": self.tag,
            "allowed": self.allowed,
            "started_at": iso(self.started_at),
            "until": iso(self.until),
            "reported": self.reported,
        }


def _opened_from(value: object) -> Opened | None:
    if not isinstance(value, dict):
        return None
    tag, allowed, reported = value.get("tag"), value.get("allowed"), value.get("reported")
    started, until = parse_aware(value.get("started_at")), parse_aware(value.get("until"))
    if not (
        isinstance(tag, str)
        and TAG.fullmatch(tag)
        and type(allowed) is int
        and allowed >= 0
        and started is not None
        and until is not None
        and isinstance(reported, bool)
    ):
        return None
    return Opened(tag, allowed, started, until, reported)


def read_opened(path: Path) -> list[Opened]:
    """读记着没收尾那几回的文件。没有这个文件就是一回都没有；读不了、格式不对的报设置错误：以前有没有没收尾的算不出来，
    宁可这一回不跑，也不少算今天花的。"""

    def unreadable(why: str) -> ConfigError:
        return ConfigError(
            f"记着没收尾那几回的文件 {path} {why}：以前有没有没收尾的一回算不出来，这一回什么都不做"
            "（宁可不跑，也不少算今天花的）。看一眼，确定没有要补算进今天的，删掉它再跑"
        )

    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as error:
        raise unreadable(f"读不了（{type(error).__name__}）") from None
    try:
        found = json.loads(raw.decode("utf-8-sig"))  # 有人拿记事本存过、带了 BOM 也认
    except ValueError:  # 写了一半的、编码不对的也在这里
        raise unreadable("读不出来") from None
    records = found.get("open") if isinstance(found, dict) and found.get("format") == OPEN_FORMAT else None
    if not isinstance(records, list):
        raise unreadable("格式不对")
    result = []
    for value in records:
        one = _opened_from(value)
        if one is None:
            raise unreadable("有一条格式不对")
        result.append(one)
    return result


def write_opened(path: Path, records: Sequence[Opened]) -> None:
    """整个换上去（先写旁边再换，读的人读不到写了一半的）。写不进去抛 OSError。"""
    write_json_beside(path, {"format": OPEN_FORMAT, "open": [one.as_json() for one in records]})


def _row_day(row: dict[str, str], tag_day: str, tz: object) -> date | None:
    moment = parse_aware(row.get("at"))
    if moment is not None:
        return moment.astimezone(tz).date()  # type: ignore[arg-type]
    try:
        return datetime.strptime(tag_day, "%Y%m%d").date()
    except ValueError:
        return None


def day_used(ledger: TokenLedger, now: datetime, opened: Sequence[Opened] = ()) -> tuple[int, set[str]]:
    """今天（now 那个时区的日子）一轮的标签一共用了多少 token（输入加输出，照每一行记账的时刻算），和一轮的标签都有哪些
    （账里的，加上没收尾记着的）。

    没收尾的那几回（opened）按它最多能花的数算进它可能还在花钱的每一天（开始抽取那天到 until 那天，复审中等 1），那几天不再
    另加这个标签在账里的行：在途的那几次钱花了、账里没有，它一共又花不过这个数（宁多不少）；那一天账里这个标签记上的比它还多的
    （预留是估计的，偶尔多一点），照记上的算。别的日子照记上的算。"""
    today, zone = now.date(), now.tzinfo
    whole: dict[str, int] = {}
    for one in opened:
        if one.covers(today, zone):
            whole[one.tag] = max(whole.get(one.tag, 0), one.allowed)
    tags = {one.tag for one in opened}
    counted: dict[str, int] = {}  # 今天记上的行：标签 → 加起来多少
    for row in ledger.rows():
        tag = row.get("tag") or ""
        found = TAG.fullmatch(tag)
        if found is None:
            continue
        tags.add(tag)
        if _row_day(row, found.group(1), zone) != today:
            continue
        for name in ("input_tokens", "output_tokens"):
            try:
                counted[tag] = counted.get(tag, 0) + int(row.get(name) or 0)
            except ValueError:
                continue
    total = sum(max(allowed, counted.get(tag, 0)) for tag, allowed in whole.items())
    total += sum(value for tag, value in counted.items() if tag not in whole)
    return total, tags


def call_tail() -> timedelta:
    """到了截止时间不再开始新的调用以后，在途的那一次最多还要等多久：连上的时限，加等回复、读正文各一回读的时限（照抽取用的
    那份设置：抽取、复核，还有判断 C 第二档，用的都是这一份），至少 CALL_TAIL。设置写错了的，抽取一开头就报设置错误、
    一次都不调，照 CALL_TAIL 算。"""
    from javmem.infrastructure.models.llm import LLMSettings

    try:
        llm = LLMSettings.from_env()
    except ConfigError:
        return CALL_TAIL
    return max(CALL_TAIL, timedelta(seconds=llm.timeout + 2 * llm.read_timeout))


def _capped(value: float, cap: float) -> float:
    """_check 收过的分钟数照原样；没过 _check、直接调的（inf、nan、比上限大的）按上限算：until 算得出来，也到不了好几个月以后。"""
    number = float(value)
    return number if 0 < number <= cap else cap


def latest_spend(args: argparse.Namespace, started_at: datetime) -> datetime:
    """这一回的抽取最晚还可能在花钱的时刻（Opened.until）：一轮开始，加 --max-minutes（一轮的截止时间从一轮开始算，到了不再
    开始新的调用；一次只抽一个包循环几遍也是这一个截止时间），给了前面的程序的再加 --before-minutes（它本来就在 --max-minutes
    里面，再加一遍，宁多不少），加在途的那一次最长要等多久（call_tail），再加抽取自己起来的那一会儿。到秒，往后进。
    两个分钟数都有上限（MAX_MINUTES、MAX_BEFORE_MINUTES，复核 m30 低 1），until 最晚也就在一轮开始以后十几个小时。"""
    minutes = _capped(args.max_minutes, MAX_MINUTES)
    if args.before is not None:
        minutes += _capped(args.before_minutes, MAX_BEFORE_MINUTES)
    until = started_at + timedelta(minutes=minutes) + call_tail() + START_SLACK
    return until.replace(microsecond=0) + timedelta(seconds=1) if until.microsecond else until


def pause(seconds: float) -> None:
    """忙了隔一会儿再试时等这么多秒。pytest 正跑着（PYTEST_CURRENT_TEST）时不真等、抛 RuntimeError：一回就是一分钟起，
    测试里真等就卡住了，测试要把它换成假的（monkeypatch 换掉 javmem.application.operations.cycle.pause）。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        raise RuntimeError("测试里不真等：把 javmem.application.operations.cycle.pause 换成假的")
    time.sleep(seconds)


def new_tag(library: str, now: datetime, used: set[str]) -> str:
    base = f"cycle-{library}-{now:%Y%m%d-%H%M%S}"
    if base not in used:
        return base
    number = 2
    while f"{base}-{number}" in used:
        number += 1
    return f"{base}-{number}"


def ledger_path(settings: Settings) -> Path:
    """和抽取记账的是同一份（javmem.cli、javmem.application.graph.hook）。"""
    from javmem.application.graph.hook import token_ledger_path

    return token_ledger_path(settings)


def before_argv(program: Path, data_dir: Path) -> list[str]:
    """前面的程序怎么起。.ps1 交给系统目录底下那个 PowerShell（写全路径，审阅 m29 低 5：只写名字的话，当前目录、跑 javmem
    那个解释器所在的目录，放一个同名的进去就跑它）；问不出系统目录的抛 OSError。"""
    suffix = program.suffix.lower()
    if suffix == ".py":
        return [sys.executable, str(program), str(data_dir)]
    if suffix == ".ps1":
        return [
            powershell_exe(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(program),
            str(data_dir),
        ]
    return [str(program), str(data_dir)]


_RETRY_NUMBER = re.compile(r"[0-9]{1,6}")


def schedule_retry() -> int | None:
    """这一轮是不是 schedule run 忙了再试的那一回、第几回：它从第 2 回起在那条命令的环境里给 RETRY_ENV，值只是第几回（复审
    第三回低 1）。没有它，或者不是 2 以上的整数（外面随手设的、写坏了的），都当不是：手动跑的、按时跑的头一回、别的什么起的一轮。"""
    text = os.environ.get(RETRY_ENV, "")
    if not _RETRY_NUMBER.fullmatch(text):
        return None
    number = int(text)
    return number if number >= FIRST_RETRY_ATTEMPT else None


def _before_just_ran(status: dict[str, object], library: str, program: Path, now: datetime) -> datetime | None:
    """schedule run 整轮再试的那一回（调的人先看 schedule_retry），前面的程序不用再跑（复核 m30 低 3）：同一个库最近的一回让开了
    （退出码 3），之后没有真跑了的一回（哪个库的都算），那一回的前面的程序是同一个、跑成了（或者它也是这样跳过的），跑成的那一刻
    离现在不超过 BEFORE_FRESH。是这样的，返回跑成的那一刻；别的（cycle-status.json 读不了、没记的也算）返回 None，照常跑。"""
    recent = status.get("recent")
    if not isinstance(recent, list):
        return None
    last: dict[str, object] | None = None
    for one in reversed(recent):
        if not isinstance(one, dict):
            continue
        if one.get("exit") != EXIT_BUSY:
            return None  # 之后有真跑了的一回（或者同一个库最近的一回就是真跑了的）
        if one.get("library") == library:
            last = one
            break
    before = last.get("before") if last is not None else None
    if not isinstance(before, dict) or before.get("result") not in (BEFORE_OK, BEFORE_SKIPPED):
        return None
    if before.get("program") != str(program):
        return None
    moment = parse_aware(before.get("ok_at"))
    if moment is None or not timedelta(0) <= now - moment <= BEFORE_FRESH:
        return None
    return moment


def _read_json(path: Path) -> dict[str, object]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _number(value: object) -> int:
    try:
        return int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0


def _kind(text: object) -> str:
    """停下的原因、没抽成的原因的种类：冒号前面那一段（`transport: 连着 3 个窗口出错` → transport）。"""
    return str(text or "").split(":", 1)[0].strip()


def _local_rejected(summary: dict[str, object]) -> int:
    """判断 C、事实的判断本机那一档这一回说太长、没判上的条数（抽取为这个退出码 1）。"""
    total = 0
    for name in ("judge", "precheck"):
        part = summary.get(name)
        this = part.get("this_run") if isinstance(part, dict) else None
        local = this.get("local") if isinstance(this, dict) else None
        if isinstance(local, dict):
            total += _number(local.get("rejected"))
    return total


def received_since(library: Library, since: datetime) -> int:
    """这一回收进来的包（新的、换了版本的都算）：包登记里收的时刻不早于这一轮开始的。"""
    if not library.db_path.exists():
        return 0
    from javmem.infrastructure.storage.ledger import connect_readonly

    conn = connect_readonly(library.db_path)
    try:
        rows = conn.execute("SELECT received_at FROM packets").fetchall()
    finally:
        conn.close()
    count = 0
    for (value,) in rows:
        moment = parse_aware(value)
        if moment is not None and moment >= since:
            count += 1
    return count


def rejected_since(failed_dir: Path, since: float) -> int:
    """这一回收件新写的拒收说明（`failed/<来源>/<文件>.error.txt`）有几个。"""
    count = 0
    try:
        folders = [entry for entry in os.scandir(failed_dir) if entry.is_dir(follow_symlinks=False)]
    except OSError:
        return 0
    for folder in folders:
        try:
            entries = list(os.scandir(folder.path))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.name.endswith(".error.txt") and entry.stat(follow_symlinks=False).st_mtime >= since:
                    count += 1
            except OSError:
                continue
    return count


def backlog_packets(settings: Settings, library: str) -> tuple[int, int]:
    """还排着队的包：(一共几个, 其中标成 failed 的)。账本还没有的算 0。"""
    if not settings.library(library).db_path.exists():
        return 0, 0
    from javmem.application.extraction.batch import queued_packets

    found = queued_packets(settings, library)
    return len(found), sum(1 for _, _, extraction in found if extraction == "failed")


@dataclass
class _Round:
    args: argparse.Namespace
    settings: Settings
    out: Out
    runner: Runner
    work: Path
    stages: list[dict[str, object]] = field(default_factory=list)
    attention: list[str] = field(default_factory=list)
    unreachable: list[str] = field(default_factory=list)
    stopped: str | None = None
    extract_runs: int = 0
    transient: int = 0  # 这一回网络出错、限流这类没抽成（没连着出错停下）的窗口
    failed_start: int | None = None  # 收件以后标着 failed 的包有几个
    windows: dict[str, int] = field(default_factory=dict)
    graph: dict[str, object] = field(default_factory=dict)
    opened_path: Path | None = None  # logs/cycle-open.json
    earlier: list[Opened] = field(default_factory=list)  # 以前那几回没收尾的（拿到锁以后读的）
    on_disk: list[Opened] = field(default_factory=list)  # 文件里现在记着的
    own: Opened | None = None  # 这一回开了、还没收尾的（抽取正跑着，或者没正常回来）
    own_started: datetime | None = None  # 这一回开始抽取的时刻（一次只抽一个包时循环几遍，都照第一遍的）
    until: datetime | None = None  # 这一回的抽取最晚还可能在花钱的时刻（latest_spend，一轮开始时算好）
    before: dict[str, object] | None = (
        None  # 前面的程序跑没跑成（记进 cycle-status.json；没给前面的程序是 None，复核 m30 低 3）
    )

    def look(self, text: str) -> None:
        if text not in self.attention:  # 一次只抽一个包时循环几遍，同一句不说几遍
            self.attention.append(text)

    def stage(self, name: str, title: str, args: Sequence[str]) -> int:
        self.out(f"== {title}：javmem {' '.join(args)}")
        started = time.monotonic()
        code = self.runner(list(args))
        seconds = time.monotonic() - started
        if code not in range(0, 6):  # 起不来、崩了（不是 javmem 自己的退出码）
            self.out(f"== {title} 退出码 {code}：起不来或者崩了，当跑到一半出错")
            code = EXIT_RUNTIME
        self.out(f"== {title} → 退出码 {code}（{seconds:.1f} 秒）")
        self.stages.append({"stage": name, "exit": code, "seconds": round(seconds, 1)})
        return code


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--library", choices=("prod", "test"), required=True, help="哪个库")
    parser.add_argument(
        "--budget",
        type=int,
        required=True,
        metavar="token",
        help="这一回最多用多少 token（照抽取记账的那一本；本机 Qwen、向量的不算）",
    )
    parser.add_argument(
        "--day-budget",
        type=int,
        metavar="token",
        help="今天一轮一共最多用多少（所有一轮加起来，照记账的时刻算日子）；不写不管",
    )
    parser.add_argument(
        "--max-minutes",
        type=float,
        default=DEFAULT_MAX_MINUTES,
        help=f"这一轮最多跑多少分钟，到了不再开始新的调用，剩下的下一回接着；默认 {DEFAULT_MAX_MINUTES:g}，"
        f"最多 {MAX_MINUTES:g}",
    )
    parser.add_argument(
        "--before",
        metavar="程序",
        help="收件之前先跑它（比如转 1.2 包的小帮手）：参数是数据目录，拿不到 JAVMEM_*；.py 交给跑 javmem 的那个解释器",
    )
    parser.add_argument(
        "--before-minutes",
        type=float,
        default=DEFAULT_BEFORE_MINUTES,
        help=f"前面的程序最多跑多少分钟，到了连它底下的子进程一起停；默认 {DEFAULT_BEFORE_MINUTES:g}，"
        f"最多 {MAX_BEFORE_MINUTES:g}",
    )
    parser.add_argument("--recheck", action="store_true", help="抽取、写账都加 --recheck（L4 的模型复核）")
    parser.add_argument("--summary", metavar="文件", help="把这一轮的数写成 JSON（只有数，没有原文）")
    parser.add_argument(
        "--fake",
        action="store_true",
        help="抽取用假模型、写账用假向量（试流程、测试用，不连网）；只给测试库，或者临时目录底下的数据目录",
    )


def _check(args: argparse.Namespace) -> Path | None:
    """参数不对报设置错误，什么都不做。返回前面的程序（没给是 None）。"""
    if args.budget <= 0:
        raise ConfigError("--budget 要大于 0")
    if args.day_budget is not None and args.day_budget <= 0:
        raise ConfigError("--day-budget 要大于 0")
    # 两个分钟数照单子收上限（复核 m30 低 1）：写成 inf、很大的数，被强停以后没收尾的那一回要算进以后好几个月的每一天
    if not 0 < args.max_minutes <= MAX_MINUTES:
        raise ConfigError(
            f"--max-minutes 要大于 0、最多 {MAX_MINUTES:g} 分钟（单子也最多这么久）：写成 inf、很大的数，"
            "被强停以后没收尾的那一回，要按它最多能花的算进以后好几个月的每一天"
        )
    if not 0 < args.before_minutes <= MAX_BEFORE_MINUTES:
        raise ConfigError(f"--before-minutes 要大于 0、最多 {MAX_BEFORE_MINUTES:g} 分钟（单子也最多这么久）")
    if args.recheck:  # 模型复核在额外那一份里：没装就在收件以前停下，库一点没动（不然收完件、抽取才报没装）
        from javmem.application.extraction.recheck import recheck_half

        recheck_half()
    from javmem.application.extraction import precheck

    if precheck.enabled():  # 开着进图前检查（f1）：判事实的那一半也是，收件以前问（写错了的照旧到抽取时报）
        precheck.precheck_half()
    if args.before is None:
        return None
    program = Path(args.before)
    if not program.is_file():
        raise ConfigError(f"--before 的程序找不到：{program}")
    return program.resolve()


def _check_fake(library: str, data_dir: Path) -> None:
    """--fake 只给测试库，或者系统临时目录底下的数据目录：假模型的结果、假的事实照样写进结果库、账本，正式库的那几个包
    就算写过了（审阅 m29 低 11）。联接、链接照它真的在哪算。"""
    if library == TEST:
        return
    temp = Path(tempfile.gettempdir()).resolve()
    real = data_dir.resolve()
    if temp in real.parents:
        return
    raise ConfigError(
        "--fake（假模型、假向量）只给测试库（--library test），或者系统临时目录底下的数据目录用：放在正式库上，假的结果会写进"
        f"结果库、假的事实会写进账本，那几个包就算写过了。这个数据目录 {real} 不在临时目录 {temp} 底下"
    )


def run_cycle(args: argparse.Namespace, settings: Settings, *, out: Out = print, runner: Runner | None = None) -> int:
    """跑一轮，返回退出码（见模块开头）。设置不对抛 ConfigError（命令行报退出码 2）。"""
    program = _check(args)
    data_dir = settings.require_data_dir()
    settings.library(args.library)
    if args.fake:
        _check_fake(args.library, data_dir)
    from javmem.application.extraction.extract import PRE_R_PROMPTS, prompt_for

    # L3 的提示词设置写错了、正式库配了包外面的提示词（D244 ③）：设置错误，什么都不做（前面的程序、收件都不跑）
    one_at_a_time = prompt_for(args.library) in PRE_R_PROMPTS
    try:
        with cycle_lock(data_dir):
            work = Path(tempfile.mkdtemp(prefix="javmem-cycle-"))
            try:
                state = _Round(args, settings, out, runner or javmem_runner, work)
                return _run(state, data_dir, program, one_at_a_time)
            finally:
                shutil.rmtree(work, ignore_errors=True)
    except CycleBusy as busy:
        out(str(busy))
        return EXIT_BUSY
    except ConfigError:
        raise
    except Exception:  # noqa: BLE001 - 一轮自己出了想不到的错：细节打到标准错误，退出码 5
        traceback.print_exc()
        out("一轮自己出了想不到的错（细节在标准错误里），退出码 5")
        return EXIT_RUNTIME


def _run(state: _Round, data_dir: Path, program: Path | None, one_at_a_time: bool) -> int:
    args, settings, out = state.args, state.settings, state.out
    started_at = settings.now()
    started_epoch = time.time()
    clock = time.monotonic()
    deadline = clock + float(args.max_minutes) * 60
    ledger = TokenLedger(ledger_path(settings))
    # 拿到了一轮的锁还记着“开了、没收尾”的，一定是以前那一回被强停、崩了、写不进账留下的（读不懂的：设置错误，什么都不做）
    state.opened_path = data_dir / "logs" / OPEN_FILE
    state.earlier = read_opened(state.opened_path)
    state.on_disk = list(state.earlier)
    _cut_earlier(state, data_dir, started_at)
    state.until = None if args.fake else latest_spend(args, started_at)
    used_today, used_tags = day_used(ledger, started_at, state.earlier)
    tag = new_tag(args.library, started_at, used_tags)
    for one in state.earlier:
        if not one.reported:  # 只说一次：真跑了的那一回（不是 3）收尾时标上说过了
            state.look(
                f"上一回（标签 {one.tag}）没收尾，按它最多能花的 {one.allowed} 算进 {one.days_text(started_at.tzinfo)}"
                "：多半是在调模型的时候被强停了、崩了，或者抽取写不进账，看那一回的日志"
            )
    allowed = int(args.budget)
    if args.day_budget is not None:
        allowed = max(0, min(allowed, int(args.day_budget) - used_today))
    day_text = f"，今天一轮已经用了 {used_today}，每天最多 {args.day_budget}" if args.day_budget is not None else ""
    out(
        f"一轮开始：{iso(started_at)}，库 {args.library}，标签 {tag}；这一回最多 {allowed} token"
        f"（每回最多 {args.budget}{day_text}），最多 {args.max_minutes:g} 分钟"
        + ("（假模型、假向量）" if args.fake else "")
    )

    def finish(code: int) -> int:
        return _finish(state, data_dir, started_at, clock, tag, ledger, allowed, used_today, code)

    # 前面的程序（schedule run 整轮再试的那一回，上一回让开前刚跑成了的，不再跑一遍：复核 m30 低 3；只认 schedule run 再试的
    # 那几回，手动跑的、按时跑的头一回照跑：复审第三回低 1）
    retry = schedule_retry()
    just_ran = None
    if program is not None and retry is not None:
        just_ran = _before_just_ran(_read_json(data_dir / "logs" / STATUS_FILE), args.library, program, started_at)
    if program is not None and just_ran is not None:
        out(
            f"== 前面的程序：上一回刚跑过前面的程序（让开了），这回不再跑（schedule run 再试的第 {retry} 回；"
            f"{iso(just_ran)} 跑成的：{program}）"
        )
        state.before = {"result": BEFORE_SKIPPED, "program": str(program), "ok_at": iso(just_ran)}
    elif program is not None:
        out(f"== 前面的程序：{program}")
        workdir = tempfile.mkdtemp(prefix="javmem-before-")
        begun = time.monotonic()
        try:
            sys.stdout.flush()
            sys.stderr.flush()
            try:
                argv: list[str] | None = before_argv(program, data_dir)
            except OSError:  # 问不出系统目录（.ps1 要它底下那个 PowerShell）：当起不来
                argv = None
            code = (
                NOT_STARTED
                if argv is None
                else run_tree(argv, env=without_javmem(), cwd=workdir, timeout=float(args.before_minutes) * 60)
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        seconds = time.monotonic() - begun
        shown = "到点停掉了" if code is None else ("起不来" if code == NOT_STARTED else f"退出码 {code}")
        out(f"== 前面的程序 → {shown}（{seconds:.1f} 秒）")
        state.stages.append({"stage": "before", "exit": code, "seconds": round(seconds, 1)})
        state.before = {
            "result": BEFORE_OK if code == 0 else BEFORE_FAILED,
            "program": str(program),
            "ok_at": iso(started_at) if code == 0 else None,
        }
        if code != 0:
            state.look(f"前面的程序{shown}：照样往下收件，看上面它打的")

    # 收件
    code = state.stage("intake", "收件", ["intake"])
    if code in STOP_NOW:
        return finish(code)
    if code == EXIT_ATTENTION:
        state.look("收件有出错的文件：看上面收件那一段")
    rejected = rejected_since(settings.failed_dir, started_epoch - 1)
    if rejected:
        state.look(f"收件拒收了 {rejected} 个文件：在 failed 目录里，为什么写在旁边的 .error.txt")

    # 隔轮撤回（D482）：队里有撤回单（数据目录 retract\，feed12 写的）才跑，收件以后、抽取以前：这一轮收进来的目标包，抽取以前就撤了。
    # 它出什么事都不停这一轮
    from javmem.application.governance import retract

    if retract.pending(settings, args.library):
        code = state.stage("retract", "隔轮撤回", ["retract", "--library", args.library])
        if code == EXIT_BUSY:
            state.look("隔轮撤回那一段被占着（别的拿着收件、写账、结果库的锁）：单子留着，下一轮再撤")
        elif code == EXIT_CONFIG:
            state.look("隔轮撤回的设置有问题：看上面那一段")
        elif code != EXIT_OK:
            state.look("隔轮撤回有要看的（没撤成的、压着的）：看上面那一段，javmem patrol 也报")

    # 明说才放（D387 ①）：收件以后、抽取以前，这一轮放出去的小包这一轮就跟着抽（D415 ⑤）。没开的（没设 JAVMEM_OUTWARD_FILE）
    # 不跑这一段。它出什么事都不停这一轮：别的包照常抽，放出下一轮再找
    if settings.outward_file is not None:
        code = state.stage("outward", "放出", ["outward", "--library", args.library, "--scan"])
        if code == EXIT_BUSY:
            state.look("放出那一段被占着（别的拿着收件、写账、结果库的锁）：这一轮没放，下一轮再找")
        elif code == EXIT_CONFIG:
            state.look("放出名单、来源登记表有问题：这一轮没放，看上面放出那一段")
        elif code != EXIT_OK:
            state.look("放出有要看的：看上面放出那一段")

    # 抽取、写账（一次只抽一个包的提示词：抽一个写一个，循环）。这一回已经跑过抽取（钱可能花了）以后哪一段说别的在跑（3）：
    # 一轮自己隔一会儿再试那一段，不整轮让开（schedule run 看到 3 会整轮重跑，新的标签、新的一份封顶，复审中等 2）
    total, failed = backlog_packets(settings, args.library)
    state.failed_start = failed
    queued_before = total - failed
    while True:
        ran_before = state.extract_runs > 0  # 前面几遍已经抽过
        code = _extract(state, tag, allowed, deadline)
        if code == EXIT_BUSY and ran_before:
            code = _until_free(state, deadline, code, lambda: _extract(state, tag, allowed, deadline), "抽取")
            if code == EXIT_BUSY:
                state.look(
                    "抽取一直被占着（别的拿着结果库的锁），试到这一轮的时限也没拿到：前面几遍抽出来的都写了，"
                    "剩下的下一回接着抽"
                )
                break
        if code in STOP_NOW:
            return finish(code)
        code = _write(state, tag)
        if code == EXIT_BUSY and state.extract_runs > 0:
            code = _until_free(state, deadline, code, lambda: _write(state, tag), "写账")
            if code == EXIT_BUSY:
                state.look(
                    "抽出来的已经存下了，写账一直被占着，下一回接着写（别的拿着写账的锁，试到这一轮的时限也没写上）"
                )
                break
        if code in STOP_NOW:
            return finish(code)
        if not one_at_a_time or state.stopped is not None or state.unreachable:
            break
        total, failed = backlog_packets(settings, args.library)
        left = total - failed
        if left == 0 or left >= queued_before:  # 排完了，或者这一遍没往前走（别空转）
            break
        queued_before = left
    return finish(EXIT_OK)


def _until_free(state: _Round, deadline: float, code: int, again: Callable[[], int], what: str) -> int:
    """这一回已经抽过（钱可能花了）以后，某一段说别的在跑（退出码 3）：一轮自己隔一会儿再试这一段，照 schedule run 再试的
    那种（头一回等 BUSY_FIRST_PAUSE 秒，以后一回比一回长一倍，最长 BUSY_MAX_PAUSE 秒），一直试到这一轮的时限（deadline，
    --max-minutes）：最后一回最晚在那时候起。返回最后一回的退出码（到了时限还是 3，就交回 3，调用的人照它说）。
    等了多久自己数着：钟要是不走（测试里等的那一下换成了假的），照等过的算，不会一直试下去。"""
    wait_for = BUSY_FIRST_PAUSE
    begin, waited = time.monotonic(), 0.0
    while code == EXIT_BUSY:
        left = deadline - max(time.monotonic(), begin + waited)
        if left <= 0:
            break
        wait = min(wait_for, left)
        state.out(f"== {what}说别的在跑（退出码 3）：这一回已经抽过了，不整轮让开，等 {wait:.0f} 秒再试")
        pause(wait)
        waited += wait
        wait_for = min(wait_for * 2, BUSY_MAX_PAUSE)
        code = again()
    return code


def _open_own(state: _Round, tag: str, allowed: int) -> bool:
    """开始抽取之前先记一笔“这一回开了”：被强停、崩了的，以后的一回照它按最多能花的算。记不上的不抽（返回 False）。"""
    assert state.opened_path is not None and state.until is not None
    if state.own_started is None:
        state.own_started = state.settings.now().replace(microsecond=0)  # 记下来的就到秒
    own = Opened(tag, allowed, state.own_started, max(state.until, state.own_started))
    records = [*state.earlier, own]
    try:
        write_opened(state.opened_path, records)
    except OSError as error:
        state.out(
            f"== 抽取：{OPEN_FILE} 记不上“这一回开了”（{type(error).__name__}）：记不上就不抽（被强停的话这一回花的会少算），"
            "当跑到一半出错"
        )
        return False
    state.own, state.on_disk = own, records
    return True


def _close_own(state: _Round) -> None:
    """这一回收了尾：划掉那一笔。划不掉的，以后的一回按这一回最多能花的算（宁多不少），说一句。"""
    assert state.opened_path is not None
    state.own = None
    try:
        write_opened(state.opened_path, state.earlier)
    except OSError as error:
        state.out(
            f"== {OPEN_FILE} 记不上这一回收了尾（{type(error).__name__}）：没划掉的那一笔，以后的一回照最多能花的算"
        )
        return
    state.on_disk = list(state.earlier)


def _save_opened(state: _Round, now: datetime, code: int) -> None:
    """收尾：以前没收尾的那几回，这一回真跑了的（退出码不是 3）说过了，标上；让开了的（3）不算说过了，留给真跑了的那一回说
    （复审低 1）。说过了、until 也过了两天的清掉（它可能还在花钱的日子都过去了）；这一回没收尾的留着，以后的一回说。"""
    if state.opened_path is None:
        return
    records = []
    for one in state.earlier:
        if code != EXIT_BUSY:
            one = replace(one, reported=True)
        if one.reported and now - one.until > OPEN_KEEP:
            continue
        records.append(one)
    if state.own is not None:
        records.append(state.own)
    if records == state.on_disk:
        return
    try:
        write_opened(state.opened_path, records)
    except OSError as error:
        state.out(f"{OPEN_FILE} 记不上（{type(error).__name__}）：以前没收尾的那几回，下一回再说一遍")
        return
    state.on_disk = records


def _store_in_use(data_dir: Path) -> bool:
    """结果库（数据目录 l3/）的锁有没有别的拿着：一个抽取正跑着（手动跑的；一轮被单独停掉了、它起的抽取还开着），或者备份
    拿着。只拿一下就放开，不打开结果库（javmem.application.operations.backup.store_lock：打开会建库、升表）。锁文件都还没有的，从没抽过，当没人用；
    拿锁时出了别的错的，当有人在用（宁多不少）。"""
    from javmem.application.operations.backup import store_lock
    from javmem.infrastructure.storage.store import LOCK_FILE as STORE_LOCK_FILE
    from javmem.infrastructure.storage.store import StoreBusy

    directory = data_dir / "l3"
    if not (directory / STORE_LOCK_FILE).exists():
        return False
    try:
        with store_lock(directory):
            return False
    except (StoreBusy, OSError):
        return True


def _cut_earlier(state: _Round, data_dir: Path, now: datetime) -> None:
    """拿到了一轮的锁还记着的那几回，那一轮的进程一定已经不在了；结果库的锁也空着的话，它起的抽取也不在跑了，钱都是现在以前
    花的。这时它们最晚还可能在花钱的时刻（until）截到现在，写回去（复核 m30 低 1：--max-minutes 写得很大、被强停了的，不截的话
    要算进以后好几个月）。宁多不少照旧：截完以后，开始抽取那天到现在碰到的每一天照样各算一份。结果库的锁被占着的先不截，下一轮
    再看；写不回去的，这一回照截了的算，下一回再截、再写。"""
    assert state.opened_path is not None
    later = [one.tag for one in state.earlier if one.until > now]
    if not later:
        return
    if _store_in_use(data_dir):
        state.out(
            f"== 结果库的锁被占着（抽取正跑着，或者备份拿着）：以前没收尾的那几回（{'、'.join(later)}）可能还在花钱，"
            "最晚的时刻先不截，下一轮再看"
        )
        return
    state.earlier = [replace(one, until=max(one.started_at, now)) if one.until > now else one for one in state.earlier]
    state.out(
        f"== 以前没收尾的那几回（{'、'.join(later)}）已经不在跑了（一轮的锁、结果库的锁都空着）：最晚还可能花钱的时刻"
        f"截到现在 {iso(now)}"
    )
    try:
        write_opened(state.opened_path, state.earlier)
    except OSError as error:
        state.out(f"== {OPEN_FILE} 写不回去（{type(error).__name__}）：这一回照截了的算，下一回再写")
        return
    state.on_disk = list(state.earlier)


def _behind_text(streak: int, reasons: Sequence[object]) -> str:
    """连着几回停下时都还没抽完：每一种停下的各几回，是哪个数太紧（审阅 m29 低 8：别叫人去调错的那个数）。"""
    names = [name for name in _TIGHT if name in reasons]
    counted = "，".join(f"{_STOP_TEXT[name]} {reasons.count(name)} 回" for name in names)
    tight = "、".join(_TIGHT[name] for name in names)
    return f"连着 {streak} 回停下时都还没抽完（{counted}）：{tight}太紧了，或者积压太多"


def _extract(state: _Round, tag: str, allowed: int, deadline: float) -> int:
    args, out = state.args, state.out
    if allowed <= 0 and not args.fake:
        state.stopped = "day_budget"
        out("== 抽取：今天的封顶到了，这一回不抽，只写账")
        return EXIT_OK
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        state.stopped = "deadline"
        out("== 抽取：这一轮的时间到了，这一回不再抽")
        return EXIT_OK
    state.extract_runs += 1
    summary_path = state.work / f"extract-{state.extract_runs}.json"
    command = [
        "extract",
        "--library",
        args.library,
        "--tag",
        tag,
        "--budget",
        str(max(allowed, 1)),
        "--max-minutes",
        f"{remaining / 60:.2f}",
        "--summary",
        str(summary_path),
    ]
    if args.recheck:
        command.append("--recheck")
    if args.fake:
        command.append("--fake")
    if not args.fake and not _open_own(state, tag, allowed):  # 假模型不花钱，不用记
        return EXIT_RUNTIME
    code = state.stage("extract", "抽取", command)
    summary = _read_json(summary_path)
    # 收了尾的照账里这个标签的行算。0、1、4 要拿得到摘要（没有的多半是崩了）；2、3 是抽取自己好好退出来的，没有摘要也算：
    # 3 只在拿不到结果库的锁时（取包、调模型之前），2 是设置不对（几乎都在调模型之前），或者调完了写摘要、打字出了错；调过的
    # 都已经回来、记了账（L3、复核、判断 C 这几段，线程池出什么事都等在途的回来才走），账写不进去的报的是 5（复审低 2）。
    # 退出 5 不算；摘要里写着账、结果库写不进去、被打断的也不算（本该报 5，后面又出了错盖成了 2 这种）
    stopped_kind = _kind(summary.get("stopped"))
    closed = (
        code != EXIT_RUNTIME and stopped_kind not in UNRECORDED and (bool(summary) or code in (EXIT_CONFIG, EXIT_BUSY))
    )
    if state.own is not None and closed:
        _close_own(state)
    if code in STOP_NOW:
        return code
    if not summary:  # 退出码 0、1、4 都会写摘要：没写的多半是崩了（没接住的错也是 1）
        out("== 抽取没写摘要：多半是崩了，当跑到一半出错")
        return EXIT_RUNTIME
    this = summary.get("this_run") if isinstance(summary.get("this_run"), dict) else {}
    assert isinstance(this, dict)
    stopped = summary.get("stopped")
    kind = _kind(stopped)
    if kind == "interrupted":
        out("== 抽取被打断了：当跑到一半出错")
        return EXIT_RUNTIME
    if code == EXIT_STOPPED or (stopped and kind not in NORMAL_STOPS):
        state.unreachable.append(f"抽取停下了（{stopped or '模型调不通'}）：已经抽出来的照样写账；看上面抽取那一段")
    elif kind == "budget":
        # 能花的是今天还剩的（比每回的封顶小）、又停在封顶上的：是今天的封顶到了，不是这一回的（审阅 m29 低 8）
        state.stopped = "day_budget" if allowed < int(args.budget) else "budget"
    elif kind == "deadline" or time.monotonic() >= deadline:
        state.stopped = "deadline"
    failed_by = this.get("failed_by") if isinstance(this.get("failed_by"), dict) else {}
    assert isinstance(failed_by, dict)
    kinds = {_kind(name): _number(count) for name, count in failed_by.items()}
    real = {
        name: count
        for name, count in kinds.items()
        if count and name not in OLD_FAILURES | NORMAL_STOPS | SERVICE_KINDS
    }
    old = sum(count for name, count in kinds.items() if name in OLD_FAILURES)
    problems = summary.get("problems") if isinstance(summary.get("problems"), list) else []
    if real:
        listed = "、".join(f"{name} {count}" for name, count in sorted(real.items()))
        state.look(f"这一回有 {sum(real.values())} 个窗口没抽成（{listed}）：看上面抽取那一段")
    if not state.unreachable:  # 没连着出错停下、偶尔几个窗口网络出错、限流的：下一回接着调，连着几回这样才说
        state.transient += sum(count for name, count in kinds.items() if name in SERVICE_KINDS)
    rejected = _local_rejected(summary)
    if rejected:
        state.look(
            f"判断 C、事实的判断本机那一档有 {rejected} 条说太长、没判上（当没把握照规矩办了）：看上面抽取那一段"
        )
    if old:
        out(
            f"== 以前就没抽成、这一回没再调的窗口 {old} 个（写账会把挡着的包标成 failed，巡检报；修好以后加 --retry-failed 重抽）"
        )
    if problems:
        state.look(f"{len(problems)} 个包没用上：看上面抽取那一段")
    explained = bool(
        real
        or old
        or problems
        or rejected
        or state.unreachable
        or state.stopped
        or any(kinds.get(name) for name in SERVICE_KINDS)
    )
    if code == EXIT_ATTENTION and not explained:
        state.look("抽取说有要看的：看上面抽取那一段")
    state.windows = {
        "total": _number(summary.get("windows")),
        "with_result": _number(summary.get("done")),
        "missing": _number(summary.get("missing")),
        "new": state.windows.get("new", 0) + _number(this.get("done")),
        "failed": state.windows.get("failed", 0) + sum(real.values()),
        "not_started": _number(this.get("not_started")),
    }
    return code


def _write(state: _Round, tag: str) -> int:
    args, out = state.args, state.out
    summary_path = state.work / f"write-{len(state.stages)}.json"
    command = ["write", "--library", args.library, "--tag", tag + VECTOR_SUFFIX, "--summary", str(summary_path)]
    if args.recheck:
        command.append("--recheck")
    if args.fake:
        command.extend(["--fake", "--fake-embeddings"])
    code = state.stage("write", "写账", command)
    if code in STOP_NOW:
        return code
    summary = _read_json(summary_path)
    if not summary:  # 退出码 0、1、4 都会写摘要：没写的多半是崩了
        out("== 写账没写摘要：多半是崩了，当跑到一半出错")
        return EXIT_RUNTIME
    this = summary.get("this_run") if isinstance(summary.get("this_run"), dict) else {}
    assert isinstance(this, dict)
    if code == EXIT_STOPPED:
        state.unreachable.append("写账时向量服务调不通：账照写了，缺的向量下一回补")
    missing_vectors = _number(summary.get("facts_without_vector"))
    packets_failed = _number(this.get("packets_failed"))
    problems = summary.get("problems") if isinstance(summary.get("problems"), list) else []
    without = _number(this.get("windows_without_result"))
    broken = this.get("windows_write_failed")
    if isinstance(broken, dict) and broken:  # H3.23 A6：一个窗口写账出错只停它那个包，别的照写
        listed = "、".join(f"{what} {_number(count)}" for what, count in sorted(broken.items()))
        state.look(
            f"写账出错，{sum(map(_number, broken.values()))} 个窗口没写（{listed}）：别的照写了，它们的包标成 failed、下一回再试；"
            "一直这样是程序的毛病，看上面写账那一段"
        )
    if missing_vectors and code != EXIT_STOPPED:
        state.look(f"还有 {missing_vectors} 条事实没有向量（向量服务拒了这几段），下一回再补")
    if problems:
        state.look(f"写账时 {len(problems)} 个包没用上：看上面写账那一段")
    if (
        code == EXIT_ATTENTION and not (missing_vectors or packets_failed or problems) and not without
    ):  # 标 failed 的收尾时比
        state.look("写账说有要看的：看上面写账那一段")
    # 窗口还没有结果、包留着排队：封顶、到点停下的，模型调不通的，没抽成的、以前就没抽成的，都是抽取那一段说过的，下一回接着
    graph = summary.get("graph") if isinstance(summary.get("graph"), dict) else {}
    assert isinstance(graph, dict)
    status = str(graph.get("status") or "")
    state.graph = {"status": status or None, "owed_after": graph.get("owed_after")}
    if status == "full_needed":
        state.look(
            f"主图要整张同步一遍（写账接着同步只做欠着的）：找个空的时候跑 javmem graph sync --library {args.library}"
        )
    elif status == "busy":
        out("主图正有别的在同步：欠着的下一回再同步")
    elif status and status not in GRAPH_FINE:
        message = str(graph.get("message") or "")
        state.look(f"主图没同步上（{status}{'：' + message if message else ''}）：欠着的都留着，看上面写账那一段")
    return code


def _with_entry(recent: list[dict[str, object]], entry: dict[str, object]) -> list[dict[str, object]]:
    """最近几回接上这一回，留最近 RECENT 回。这一回让开了的（退出码 3）：同一个库上一回真跑了以后连着让开的那几回并成一笔，
    留最近的这一回，记着一共几回（yields）、头一回几点（first_yield_at）、用了多少加起来（used：写账那一段才让开的，抽取花过了）。
    别的库的不并进来。这样撞上了隔一会儿再试很多回，也挤不掉真跑了的那几回。"""
    if entry.get("exit") != EXIT_BUSY:
        return (recent + [entry])[-RECENT:]
    earlier: list[dict[str, object]] = []  # 同一个库、上一回真跑了以后让开的那几回（从近到远）
    for one in reversed(recent):
        if one.get("library") != entry.get("library"):
            continue
        if one.get("exit") != EXIT_BUSY:
            break
        earlier.append(one)
    merged = dict(entry)
    merged["yields"] = 1 + sum(max(1, _number(one.get("yields"))) for one in earlier)
    merged["first_yield_at"] = (
        (earlier[-1].get("first_yield_at") or earlier[-1].get("at")) if earlier else entry.get("at")
    )
    merged["used"] = _number(entry.get("used")) + sum(_number(one.get("used")) for one in earlier)
    merged["estimated"] = _number(entry.get("estimated")) + sum(_number(one.get("estimated")) for one in earlier)
    kept = [one for one in recent if not any(one is other for other in earlier)]
    return (kept + [merged])[-RECENT:]


def _finish(
    state: _Round,
    data_dir: Path,
    started_at: datetime,
    clock: float,
    tag: str,
    ledger: TokenLedger,
    allowed: int,
    used_today: int,
    code: int,
) -> int:
    args, settings, out = state.args, state.settings, state.out
    library = settings.library(args.library)
    try:
        received = received_since(library, started_at)
    except sqlite3.Error:
        received = None
    try:
        queued, failed = backlog_packets(settings, args.library)
    except sqlite3.Error:
        queued, failed = None, None
    used = 0 if args.fake else ledger.used(tag)
    # 其中照最坏估的（D284）：发出去没拿到回复、接口没给用量的，记账照最坏算、封顶照旧连它一起算；单列出来，看得出真花的大概多少
    estimated = 0 if args.fake else ledger.used(tag, estimated_only=True)
    backlog_windows = state.windows.get("missing") if state.extract_runs else None
    behind = bool(state.stopped in NORMAL_STOPS and ((queued or 0) - (failed or 0) > 0 or (backlog_windows or 0) > 0))
    status_path = data_dir / "logs" / STATUS_FILE
    old = _read_json(status_path)
    recent = (
        [one for one in old.get("recent", []) if isinstance(one, dict)] if isinstance(old.get("recent"), list) else []
    )
    if failed is not None and state.failed_start is not None and failed > state.failed_start:
        state.look(
            f"{failed - state.failed_start} 个包新标成了 failed（重调也没用的窗口挡着，或者写账出错，巡检会报）：看上面写账那一段"
        )
    # 连着几回只数真跑了的：让开了的（退出码 3）不算一回，也不打断前后连着的
    mine = [one for one in recent if one.get("library") == args.library and one.get("exit") != EXIT_BUSY]
    if state.transient and code not in STOP_NOW:
        transient_streak = 1
        for one in reversed(mine):
            if _number(one.get("transient")):
                transient_streak += 1
            else:
                break
        if transient_streak >= TRANSIENT_ROUNDS:
            state.look(
                f"连着 {transient_streak} 回都有窗口因为网络出错、限流这类没抽成：同一个窗口一直这样的话每回白花一次钱，"
                "看上面抽取那一段是哪几个窗口"
            )
    streak = 0
    if behind and code not in STOP_NOW:
        streak = 1
        reasons: list[object] = [state.stopped]
        for one in reversed(mine):
            if one.get("behind"):
                streak += 1
                reasons.append(one.get("stopped"))
            else:
                break
        if streak >= BACKLOG_ROUNDS:
            state.look(_behind_text(streak, reasons))
    if code not in STOP_NOW:
        code = EXIT_STOPPED if state.unreachable else (EXIT_ATTENTION if state.attention else EXIT_OK)
    seconds = round(time.monotonic() - clock, 1)
    finished_at = settings.now()
    summary: dict[str, object] = {
        "format": FORMAT,
        "library": args.library,
        "started_at": iso(started_at),
        "finished_at": iso(finished_at),
        "seconds": seconds,
        "tag": tag,
        "budget": {
            "round": args.budget,
            "day": args.day_budget,
            "day_used_before": used_today,
            "allowed": allowed,
            "used": used,
            "estimated": estimated,
        },
        "stages": state.stages,
        "before": state.before,
        "received": received,
        "windows": state.windows or None,
        "stopped": state.stopped,
        "backlog": {"packets": queued, "packets_failed": failed, "windows": backlog_windows, "rounds_in_a_row": streak},
        "graph": state.graph or None,
        "attention": state.attention,
        "unreachable": state.unreachable,
        "exit": code,
    }
    entry = {
        "at": iso(started_at),
        "library": args.library,
        "tag": tag,
        "exit": code,
        "stopped": state.stopped,
        "behind": behind,
        "transient": state.transient,
        "backlog_packets": queued,
        "backlog_windows": backlog_windows,
        "used": used,
        "estimated": estimated,
        "before": state.before,
    }
    try:
        write_json_beside(status_path, {"format": STATUS_FORMAT, "last": summary, "recent": _with_entry(recent, entry)})
    except OSError as error:
        out(f"logs/{STATUS_FILE} 记不上（{type(error).__name__}）：连着几回欠着下一回数不准")
    _save_opened(state, finished_at, code)
    if state.own is not None:
        out(
            f"这一回的抽取没收尾：以后的一回按这一回最多能花的 {state.own.allowed} 算进 "
            f"{state.own.days_text(started_at.tzinfo)}"
        )
    if args.summary:
        try:
            Path(args.summary).write_bytes((json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        except OSError as error:
            out(f"--summary 写不进去（{type(error).__name__}）")
    for line in state.unreachable:
        out(f"！{line}")
    for line in state.attention:
        out(f"要看：{line}")
    if state.stopped is not None:
        out(f"停下的原因：{_STOP_TEXT.get(state.stopped, state.stopped)}，剩下的下一回接着抽")
    windows = state.windows
    window_text = (
        f"这一回新抽 {windows.get('new', 0)} 个窗口、还欠 {windows.get('missing', 0)} 个"
        if state.extract_runs
        else "这一回没抽"
    )
    minutes, rest = divmod(int(seconds), 60)
    out(
        f"一轮完了：退出码 {code}；收进来 {received if received is not None else '?'} 个包，{window_text}，"
        f"排着的包 {queued if queued is not None else '?'} 个，这一回用了 {used} token"
        f"{f'（其中照最坏估的 {estimated}）' if estimated else ''}，"
        f"主图 {(state.graph or {}).get('status') or '-'}，用了 {minutes} 分 {rest} 秒"
    )
    return code
