"""属性测试共用的“造世界”（H3.23 第 3 件，做法见报告《属性测试-做法》）。

一个例子一个临时数据目录：一个进程先建一份空账本当模子，每个例子拷一份（几毫秒；从头建要零点几秒）。命令都在这个进程里调命令行
（javmem.interfaces.commands.cli.main），不起子进程。假模型：命令行 --fake 抽什么，看 javmem.infrastructure.models.llm.fake_extract；这里换成照话里写的抽（见 extract），
同一句话不管在哪个窗口、第几回写，抽出来都一样，所以账本只由包和人做的事定。

内部的名字只在这个文件里碰：javmem.interfaces.commands.cli.main、javmem.infrastructure.models.llm.fake_extract 和假模型的 complete（记下发了什么、让它出毛病），断点用的
javmem.application.extraction.write.LedgerWriter.write_window（另一种断点只碰标准库的 sqlite3.connect）。
减肥挪了它们，改这里，测试本身不动。账本照表读（sqlite3 只读打开），表的样子是对外的。
话、名字、日子都是编的：2031 年；青柚那批瓷砖、X1 票据、海港银行、东岸证券、松岚信托这些。

话怎么写、抽出什么（extract 照这个认，生成的包也只用这几种说法）：

- 事实：一行里写着“到港”和“月-日”的（“青柚那批瓷砖 12-03 到港。”），每个日子一条：青柚那批瓷砖、到港日期、那个日子；写着“可能”的
  是拿不准的（软变化，先挡着）。
- 关系：写着“X1 票据”和一家的，X1 票据托管于那一家（同一时间只放一家）：“在海港银行”现行；“从海港银行转走了”已结束；
  “3 月 9 日起放在东岸证券”从那天起；“3 月 9 日从海港银行转走了”到那天为止。
- 尾款（规13、规24 用）：“某某的尾款是 61,730 元。”，东西的名字、值都照话里写的（名字的各种写法、值的各种写法都原样交给写账）；
  “小青柚（就是青柚那批瓷砖）的尾款是……”：这回叫它小青柚，全名是括号里的（小青柚记成它的别名）。
- Bot 转的外部内容：说话人后面写“[外部:邮件] ”。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import random
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from helpers import ACCESS_YAML, SOURCES_YAML, build_packet
from hypothesis import HealthCheck, Phase, settings

import javmem.infrastructure.models.llm
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import Settings

YEAR = 2031
MONTH = 3


# ---------- 打码（规1 用，照 javmem.domain.governance.redaction 的三个对外的函数） ----------


def redacted(text: str) -> str:
    """照默认的打码规则打一遍码，回打完的文字（和发给模型以前那一步用的同一套规则）。"""
    from javmem.domain.governance.redaction import default_patterns, redact

    return redact(text, default_patterns())[0]


def secret_kinds(text: str) -> list[str]:
    """这段文字里还扫得出哪几类密码、密钥、令牌、验证码（打完码的应该一类都没有）。"""
    from javmem.domain.governance.redaction import default_patterns, scan_types

    return scan_types(text, default_patterns())


def old_ledger(path: Path, keep: int) -> int:
    """在 path 建一本只升到第 keep 版的账本（迁移照代码里的，只走前 keep 个），回它的版本号（规36 看只读的命令升不升账本）。"""
    from javmem.infrastructure.storage.ledger import connect, load_migrations, migrate, schema_version

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        migrate(conn, load_migrations()[:keep])
        return schema_version(conn)
    finally:
        conn.close()


def ledger_version(path: Path) -> int:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


# ---------- 例子数：CI 一档每条几个，换了档照那一档 ----------

CI_PROFILE_EXAMPLES = 100  # tests/conftest.py 里平时那一档（javmem）每条的数
CI_SHARE = 0.2  # 平时那一档每条随机的只跑 ci 的这么多（最少一个），点名的例子照跑：属性测试合起来本机三分钟上下（第五任 12-15）


IN_CI = settings.default.max_examples <= CI_PROFILE_EXAMPLES  # 跑的是平时那一档（--hypothesis-profile 在收测试以前就定了）
only_bigger = pytest.mark.skipif(IN_CI, reason="一个例子半分钟以上：平时那一档不跑，中档、深档跑（第五任 12-15 定的平时三分钟上下）")


def tier(ci: int, cap: int | None = None) -> settings:
    """这条属性测试的例子数：平时（CI）跑 ci 的两成（CI_SHARE，最少一个；0：只跑点名的例子）；--hypothesis-profile=medium、deep 时照那一档（两千、两万），
    给了 cap 的最多 cap 个（一个例子要跑几轮 javmem cycle、十几秒的）。造账本的每个例子零点一到零点三秒，所以 CI 只跑十几二十个，
    深档挑着跑（报告第三节）。"""
    base = settings.default
    in_ci = base.max_examples <= CI_PROFILE_EXAMPLES
    count = max(1, round(ci * CI_SHARE)) if in_ci else min(base.max_examples, cap or base.max_examples)
    # 不要“解释”那一步：造账本的例子一个零点几秒，红了以后它要再跑几百个，几分钟；缩到最小的反例照旧有
    phases = tuple(phase for phase in base.phases if phase != Phase.explain and (phase == Phase.explicit or not (in_ci and ci == 0)))
    return settings(base, max_examples=count, phases=phases, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])


# ---------- 编的东西 ----------


@dataclass(frozen=True)
class Thing:
    key: str
    name: str
    type: str

    def entity(self) -> dict[str, str]:
        return {"key": self.key, "mention": self.name, "name": self.name, "type": self.type}


TILES = Thing("e1", "青柚那批瓷砖", "订单或合同")
NOTE = Thing("e2", "X1 票据", "订单或合同")
HARBOR = Thing("e3", "海港银行", "公司或机构")
EAST = Thing("e4", "东岸证券", "公司或机构")
PINE = Thing("e5", "松岚信托", "公司或机构")
BANKS = (HARBOR, EAST, PINE)

OWNER = "我"
BOT = "desk-bot"
EXTERNAL = "外部"  # Bot 转的外部内容：desk-bot 说的，前面标 [外部:邮件]


@dataclass(frozen=True)
class Line:
    """包里的一条消息：几点几分（从 09:00 算起的分钟）、谁说的、说了什么（不带说话人）。"""

    minute: int
    who: str
    text: str
    quote: str | None = None  # 回复里引的旧话：“时分 说话人 原文”，写在这句下面（规范第 5 节的引用行）

    def render(self, source: str = BOT) -> str:
        hour, minute = divmod(9 * 60 + self.minute, 60)
        speaker, marker = (source, "[外部:邮件] ") if self.who == EXTERNAL else (source if self.who == BOT else self.who, "")
        quoted = f"\n  > [引用 {self.quote}" if self.quote else ""
        return f"- [{hour:02d}:{minute:02d}] {speaker}：{marker}{self.text}{quoted}"


@dataclass(frozen=True)
class Packet:
    """一个对话包：2031 年 3 月第几天、几点打的包（stamp，比如 2330），几条消息（照先后）。"""

    day: int
    lines: tuple[Line, ...]
    stamp: str = "2330"
    source: str = BOT
    revision: int = 1
    domain: str = "[business]"
    privacy: str = "normal"

    @property
    def date(self) -> str:
        return f"{YEAR}-{MONTH:02d}-{self.day:02d}"

    @property
    def packet_id(self) -> str:
        return f"{self.date}_{self.stamp}_{self.source}"

    def render(self) -> str:
        first, last = self.lines[0], self.lines[-1]
        span = "–".join(dict.fromkeys(line.render()[3:8] for line in (first, last)))
        body = f"## 原话 · {span}\n" + "".join(line.render(self.source) + "\n" for line in self.lines)
        hour, minute = self.stamp[:2], self.stamp[2:]
        return build_packet(
            source=self.source, stamp=f"{self.date}_{self.stamp}", body=body,
            created_at=f"{self.date}T{hour}:{minute}:00+08:00", covers_from=f"{self.date}T00:00:00+08:00",
            covers_to=f"{self.date}T{hour}:{minute}:00+08:00", domain=self.domain, revision=self.revision, privacy=self.privacy,
        )


def said_at(packet: Packet, line: Line) -> str:
    """这条消息说话的时刻，账本里的写法（到分钟、东八区）。"""
    hour, minute = divmod(9 * 60 + line.minute, 60)
    return f"{packet.date}T{hour:02d}:{minute:02d}:00+08:00"


# ---------- 几种说法：主人、Bot、外部内容各有各的写法 ----------
# Bot 照抄主人刚说的那句是复述（L1 只当上文，不当新说的），这里要的是各说各的；每种都带着东西的全名（证据里没有它，L4 的 G7 隔离）。

ARRIVALS = ("12-03", "12-09", "12-11")


def arrival(value: str, who: str = OWNER) -> str:
    """说青柚那批瓷砖哪天到港。"""
    if who == BOT:
        return f"查了一下，{TILES.name}到港日子是 {value}。"
    if who == EXTERNAL:
        return f"货代来信：{TILES.name} {value} 到港。"
    return f"{TILES.name} {value} 到港。"


@dataclass(frozen=True)
class Move:
    """说 X1 票据放在哪一家：在（out=False）还是转走了，哪天起、哪天转走的（3 月几号，没写是 None）。"""

    bank: str
    out: bool = False
    day: int | None = None

    def text(self, who: str = OWNER) -> str:
        when = f"3 月 {self.day} 日" if self.day else ""
        if self.out:
            core = f"{NOTE.name} {when}从{self.bank}转走了" if when else f"{NOTE.name}从{self.bank}转走了"
        else:
            core = f"{NOTE.name} {when}起放在{self.bank}" if when else f"{NOTE.name}在{self.bank}"
        if who == BOT:
            return f"查了一下，{core}，没错。"
        if who == EXTERNAL:
            return f"货代来信：{core}。"
        return f"{core}。"


def talk(speakers: tuple[str, ...] = (OWNER, BOT), *, facts: bool = True, relations: bool = True, max_days: int = 3):
    """随机几包话：二号到六号里挑几天，有的天两个包（23:30、23:31 打的），每包一到三句，分钟在 45、46 里挑（照先后），
    说到港日子或者 X1 票据放在哪一家。"""
    from hypothesis import strategies as st

    kinds = [kind for kind, on in (("fact", facts), ("relation", relations)) if on]
    moves = st.builds(Move, st.sampled_from([bank.name for bank in BANKS]), st.booleans(), st.one_of(st.none(), st.integers(1, 12)))

    @st.composite
    def build(draw: st.DrawFn) -> list[Packet]:
        days = draw(st.lists(st.integers(2, 6), min_size=1, max_size=max_days, unique=True))
        found = []
        for day in sorted(days):
            for stamp in ("2330", "2331")[: draw(st.integers(1, 2))]:
                lines = []
                for minute in sorted(draw(st.lists(st.sampled_from((45, 46)), min_size=1, max_size=3))):
                    who = draw(st.sampled_from(speakers))
                    if draw(st.sampled_from(kinds)) == "fact":
                        lines.append(Line(minute, who, arrival(draw(st.sampled_from(ARRIVALS)), who)))
                    else:
                        lines.append(Line(minute, who, draw(moves).text(who)))
                found.append(Packet(day, tuple(lines), stamp=stamp))
        return found

    return build()


# ---------- 假模型：照话里写的抽 ----------

_SPEAKER = re.compile(r"^\[[^\]]*\] (.+?)(?:（外部内容）)?：$")
_TARGET = re.compile(r"^(T\d+) (?:〔[^〕]*〕)?(.*)$")
_DAY = re.compile(r"(\d{1,2}) 月 (\d{1,2}) 日")
_OWED = re.compile(r"(.+?)的尾款是 ?(.+)")
_NAMED = re.compile(r"(.+?)（就是(.+?)）")  # “小青柚（就是青柚那批瓷砖）”：前一个是这回的叫法，括号里是它的全名


def _relation(bank: Thing, ref: str, quote: str, speaker: str, **fields: object) -> dict[str, object]:
    item: dict[str, object] = {
        "subject": NOTE.key, "relation": "托管于", "object": bank.key, "kinship": None, "state": "生效",
        "valid_from": None, "valid_to": None, "time_precision": "unknown", "certainty": "stated",
        "speaker": "主人" if speaker == OWNER else speaker, "evidence": [{"ref": ref, "quote": quote}],
    }
    item.update(fields)
    return item


def extract(user: str) -> dict[str, object]:
    """假模型的“抽取”：只看要抽的那几行（T 开头的），照模块说明里那几种说法抽。确定的，跟窗口怎么切、第几回抽都没关系。"""
    facts: list[dict[str, object]] = []
    relations: list[dict[str, object]] = []
    used: dict[str, Thing] = {}
    mentions: dict[str, str] = {}  # 这一回话里怎么叫它的（别名）
    speaker = ""
    for row in user.splitlines():
        heading = _SPEAKER.match(row)
        if heading:
            speaker = heading.group(1)
            continue
        found = _TARGET.match(row)
        if not found:
            continue
        ref, text = found.groups()
        quote = text.rstrip("。")
        if "到港" in quote:
            for value in re.findall(r"\d\d-\d\d", quote):
                used[TILES.key] = TILES
                facts.append({
                    "text": f"{TILES.name}到港日期是 {value}", "subject": TILES.key, "attribute": "到港日期", "value": value,
                    "occurred_at": None, "time_precision": "unknown", "certainty": "vague" if "可能" in quote else "stated",
                    "speaker": "", "entities": [{"key": TILES.key, "role": "subject"}],
                    "evidence": [{"ref": ref, "quote": quote}],
                })
        owed = _OWED.fullmatch(quote)
        if owed:  # 规13、规24：东西的名字照话里写的（各种写法；括号里写了全名的，这回的叫法是别名），值也照写的
            mention, value = owed.groups()
            named = _NAMED.fullmatch(mention)
            mention, name = (named.group(1), named.group(2)) if named else (mention, mention)
            key = f"n{len([one for one in used if one.startswith('n')]) + 1}"
            thing = next((one for one in used.values() if one.name == name), Thing(key, name, "订单或合同"))
            used[thing.key] = thing
            mentions[thing.key] = mention
            facts.append({
                "text": f"{name}的尾款是{value}", "subject": thing.key, "attribute": "尾款", "value": value,
                "occurred_at": None, "time_precision": "unknown", "certainty": "stated", "speaker": "",
                "entities": [{"key": thing.key, "role": "subject"}], "evidence": [{"ref": ref, "quote": quote}],
            })
            continue
        if NOTE.name in quote:
            day = _DAY.search(quote)
            when = f"{YEAR}-{int(day.group(1)):02d}-{int(day.group(2)):02d}" if day else None
            for bank in BANKS:
                if bank.name not in quote:
                    continue
                used[NOTE.key], used[bank.key] = NOTE, bank
                if f"从{bank.name}转走" in quote:
                    dated = {"valid_to": when, "time_precision": "day"} if when else {}
                    relations.append(_relation(bank, ref, quote, speaker, state="已结束", **dated))
                else:
                    dated = {"valid_from": when, "time_precision": "day"} if when and "起" in quote else {}
                    relations.append(_relation(bank, ref, quote, speaker, **dated))
    entities = [{**thing.entity(), "mention": mentions.get(thing.key, thing.name)} for thing in used.values()]
    return {"entities": entities, "facts": facts, "relations": relations}


# ---------- 一个例子的数据目录 ----------

WALL_CLOCK = {"created_at", "updated_at", "received_at", "indexed_at", "first_seen_at", "last_seen_at", "started_at", "finished_at",
              "queued_at", "applied_at"}
SURROGATE = {"evidence_id", "quarantine_id", "review_id", "audit_id", "id", "warning_id"}  # 自增的编号，没有别处引用
NOT_CONTENT = re.compile(r"^(raw_fts|raw_norm_fts|graph_|write_runs$|task_runs$|patrol_|sqlite_)")  # 索引页、跑的记录、主图的标记


@dataclass
class Desk:
    """一个例子的数据目录（data）：投包、跑命令、读账。"""

    root: Path
    outputs: list[str] = field(default_factory=list)
    patch: pytest.MonkeyPatch | None = None
    prompts: list[str] = field(default_factory=list)  # 假模型收到的每一回（系统提示加问话），规11 拿它搜不该发出去的字
    questions: list[str] = field(default_factory=list)  # 每一回的问话（不带系统提示：提示词里的例子也有 T 开头的行）
    moment: datetime | None = None  # desk(follow=True) 时的现在：最后一个投进来的包打包的那一刻，或者 at() 拨到的

    def at(self, day: int, hour: int = 12) -> None:
        """把钟拨到 3 月第几天几点（要 desk(follow=True)）。"""
        self.moment = datetime(YEAR, MONTH, day, hour, tzinfo=timezone(timedelta(hours=8)))

    def setenv(self, name: str, value: str) -> None:
        """这个例子里设一个环境变量（出了 desk 自动还原）。"""
        assert self.patch is not None
        self.patch.setenv(name, value)

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def ledger_path(self) -> Path:
        return self.data / "ledger" / "prod.db"

    def run(self, *args: str) -> int:
        """跑一条命令（进程里调命令行），回退出码；说的话记在 outputs 里，出错时看。"""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        self.outputs.append(f"$ javmem {' '.join(args)} → {code}\n{out.getvalue()}{err.getvalue()}")
        return code

    def must(self, *args: str) -> None:
        code = self.run(*args)
        assert code == 0, self.outputs[-1]

    def json(self, *args: str) -> object:
        """跑一条带 --json 的命令（要退出码 0），回它打出来的 JSON。"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main(list(args))
        assert code == 0, f"$ javmem {' '.join(args)} → {code}\n{out.getvalue()}"
        return json.loads(out.getvalue())

    def query(self, tool: str, arguments: dict[str, object], caller: str = "owner-console") -> dict[str, object]:
        """问一次查询工具（javmem query，身份照 JAVMEM_CALLER），回它打出来的 JSON。"""
        before = os.environ.get("JAVMEM_CALLER")
        os.environ["JAVMEM_CALLER"] = caller
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                main(["query", tool, json.dumps(arguments, ensure_ascii=False)])
            return json.loads(out.getvalue())
        finally:
            if before is None:
                os.environ.pop("JAVMEM_CALLER", None)
            else:
                os.environ["JAVMEM_CALLER"] = before

    def drop(self, packets: Iterable[Packet]) -> None:
        """按规范投递：先写 .tmp，再改名移进收件目录。"""
        for packet in packets:
            packed = datetime.fromisoformat(f"{packet.date}T{packet.stamp[:2]}:{packet.stamp[2:4]}:00+08:00")
            self.moment = packed if self.moment is None else max(self.moment, packed)
            folder = self.data / "inbox" / packet.source
            (folder / ".tmp").mkdir(parents=True, exist_ok=True)
            temporary = folder / ".tmp" / f"{packet.packet_id}.md"
            temporary.write_text(packet.render(), encoding="utf-8")
            os.replace(temporary, folder / f"{packet.packet_id}.md")

    def drop_bytes(self, source: str, name: str, data: bytes) -> None:
        """按规范投一个包的原样字节（规3、规5 造坏包、换写法用）：先写 .tmp，再改名移进收件目录。"""
        folder = self.data / "inbox" / source
        (folder / ".tmp").mkdir(parents=True, exist_ok=True)
        temporary = folder / ".tmp" / name
        temporary.write_bytes(data)
        os.replace(temporary, folder / name)

    def deliver(self, packets: Iterable[Packet]) -> None:
        self.drop(packets)
        self.must("intake")

    def write(self) -> None:
        """抽、写账：都用假的（模型、向量）。"""
        self.must("extract", "--library", "prod", "--fake")
        self.must("write", "--library", "prod", "--fake", "--fake-embeddings")

    def rows(self, sql: str, *params: object) -> list[sqlite3.Row]:
        conn = sqlite3.connect(f"{self.ledger_path.resolve().as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def content(self, *, skip: Iterable[str] = (), tables: Sequence[str] | None = None) -> dict[str, list[tuple[object, ...]]]:
        """账本的内容，逐表、逐行，排好：写的时刻、自增编号、索引页、跑的记录不算；skip 是另外不算的列（表.列 或 列）。"""
        conn = sqlite3.connect(f"{self.ledger_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            names = tables or [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
                               if not NOT_CONTENT.match(name)]
            found = {}
            for table in names:
                columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
                keep = [name for name in columns if name not in WALL_CLOCK | SURROGATE and name not in skip and f"{table}.{name}" not in skip
                        and not (table == "packets" and name == "superseded_at")]
                rows = conn.execute(f"SELECT {', '.join(keep)} FROM {table}").fetchall()
                found[table] = sorted((tuple(row) for row in rows), key=repr)
            return found
        finally:
            conn.close()

    def transcript(self) -> str:
        return "\n".join(self.outputs[-6:])


def build_template(root: Path) -> Path:
    """模子：建好空账本的数据目录，加上来源登记表、身份配置（照两份接口文档）。"""
    data = root / "data"
    data.mkdir(parents=True)
    (root / "sources.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (root / "access.yaml").write_text(ACCESS_YAML, encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        _environment(patch, root)
        assert Desk(root).run("intake") == 0
    return root


def _environment(patch: pytest.MonkeyPatch, root: Path) -> None:
    for name in list(os.environ):
        if name.startswith("JAVMEM_"):
            patch.delenv(name)
    patch.setenv("JAVMEM_TIMEZONE", "+08:00")
    patch.setenv("JAVMEM_DATA_DIR", str(root / "data"))
    patch.setenv("JAVMEM_SOURCES_FILE", str(root / "sources.yaml"))
    patch.setenv("JAVMEM_ACCESS_FILE", str(root / "access.yaml"))


def shuffled(seed: int):  # noqa: ANN201
    """假模型照样抽，只是每个窗口里列的先后打乱（每个窗口按 seed 和它的文字打乱，同一个窗口回回一样）。"""

    def extract_shuffled(user: str) -> dict[str, object]:
        found = extract(user)
        order = random.Random(f"{seed}:{user}")
        for name in ("entities", "facts", "relations"):
            order.shuffle(found[name])  # type: ignore[arg-type]
        return found

    return extract_shuffled


@contextlib.contextmanager
def desk(template: Path, *, shuffle: int | None = None, follow: bool = False) -> Iterator[Desk]:
    """拷一份模子当这个例子的数据目录，环境变量指过去，假模型换成照话里写的抽（shuffle 给了的，列的先后打乱）；出来以后都还原、删掉。"""
    root = Path(tempfile.mkdtemp(prefix="jp"))
    try:
        shutil.copytree(template, root, dirs_exist_ok=True)
        with pytest.MonkeyPatch.context() as patch:
            _environment(patch, root)
            patch.setattr(javmem.infrastructure.models.llm, "fake_extract", extract if shuffle is None else shuffled(shuffle))
            here = Desk(root, patch=patch)
            if follow:  # 包是 2031 年的：不拨钟的话，撤回都在说话以前，后来收的每一句都成了“撤回以后说的”（D343 照先后挡）
                real = Settings.now
                patch.setattr(Settings, "now", lambda settings: here.moment if here.moment and settings.clock is None else real(settings))
            complete = javmem.infrastructure.models.llm.FakeModel.complete

            def recorded(model, system, user, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
                here.prompts.append(f"{system}\n{user}")
                here.questions.append(user)
                return complete(model, system, user, *args, **kwargs)

            patch.setattr(javmem.infrastructure.models.llm.FakeModel, "complete", recorded)  # 模型是外面的东西：发了什么都记下来
            yield here
    finally:
        shutil.rmtree(root, ignore_errors=True)


@contextlib.contextmanager
def flaky(seed: int, chance: float) -> Iterator[dict[str, int]]:
    """假模型闹毛病：每个窗口头一回有 chance 的可能回一份格式不对的（照 seed 和这一回的问话定，同一个窗口回回一样），以后照常抽。
    回的字典是每一回问话问了几次。限流、断网这类要真等（等法写死在抽取的设置里），这里不造。"""
    seen: dict[str, int] = {}

    def answer(user: str) -> dict[str, object]:
        count = seen.get(user, 0)
        seen[user] = count + 1
        if count == 0 and random.Random(f"{seed}:{user}").random() < chance:
            return {"entities": [], "facts": [{"text": 1}]}  # 少字段、类型不对：格式错
        return extract(user)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(javmem.infrastructure.models.llm, "fake_extract", answer)
        yield seen


@contextlib.contextmanager
def model_fails(when: dict[str, str]) -> Iterator[None]:
    """假模型闹一种毛病（规28c 用）：问话里有 when 的键（一段编的记号）的，回回照它的值那样回（假模型认的那几种毛病：refusal、
    too_long、content_rejected、length、bad_json、bad_schema……），别的照常。"""
    current = javmem.infrastructure.models.llm.FakeModel.complete

    def complete(model, system, user, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        for marker, behaviour in when.items():
            if marker in user:
                return current(javmem.infrastructure.models.llm.FakeModel([behaviour], name=model.name), system, user, *args, **kwargs)
        return current(model, system, user, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(javmem.infrastructure.models.llm.FakeModel, "complete", complete)
        yield


@contextlib.contextmanager
def sqlite_steps(every: int = 1000) -> Iterator[list[int]]:
    """量 SQLite 干了多少活（规35 用，只碰标准库）：这一段里新开的每个连接都挂上进度回调，每 every 步数一下；回的列表里是数到的回数。
    跟机器忙不忙没关系，同样的活回回一样。"""
    real = sqlite3.connect
    count = [0]

    def tick() -> int:
        count[0] += 1
        return 0

    def connect(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        conn = real(*args, **kwargs)
        conn.set_progress_handler(tick, every)
        return conn

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sqlite3, "connect", connect)
        yield count


@contextlib.contextmanager
def interrupted_after(calls: int, every: int = 50) -> Iterator[list[int]]:
    """断点（只碰标准库）：这一段里新开的每个 SQLite 连接都挂上进度回调，几个连接合起来第 calls 回（每 every 步一回）时打断那一句，
    只打断一回：命令半路出错停下，像磁盘、锁出了事。回的列表里是打断了几回（0 或 1）。"""
    real = sqlite3.connect
    left = [calls]
    fired = [0]

    def tick() -> int:
        left[0] -= 1
        if left[0] == 0:
            fired[0] += 1
            return 1
        return 0

    def connect(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        conn = real(*args, **kwargs)
        conn.set_progress_handler(tick, every)
        return conn

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sqlite3, "connect", connect)
        yield fired


@contextlib.contextmanager
def interrupted_write(*, window: int, steps: int) -> Iterator[None]:
    """断点（只在这里碰写账的内部）：写到第 window 个窗口时，账本那个连接上 SQLite 跑了 steps 步就被打断（像磁盘、锁出了事），
    那个窗口的事务半路出错。别的窗口照常。"""
    from javmem.application.extraction.write import LedgerWriter

    original = LedgerWriter.write_window
    calls = [0]

    def write_window(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        calls[0] += 1
        if calls[0] != window:
            return original(self, *args, **kwargs)
        self.conn.set_progress_handler(lambda: 1, steps)
        try:
            return original(self, *args, **kwargs)
        finally:
            self.conn.set_progress_handler(None, 0)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LedgerWriter, "write_window", write_window)
        yield


def as_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


# ---------- 主图（规26 用）：内存里的图，照 javmem graph init、graph sync、graph check 做的那几样 ----------
# 这几样只在这里碰主图的内部（tests/memory_graph.py 的假图、javmem.application.graph.sync）。用到的那几回，调用的测试先把
# JAVMEM_GRAPH_SYNC、JAVMEM_GRAPH_SEARCH 设成 off：写账、查询都不去连真的图（没配密码本来也不连）。


def _ledger_for_graph():  # noqa: ANN202
    from javmem.infrastructure.storage.ledger import open_ledger
    from javmem.shared.runtime.config import Settings

    return open_ledger(Settings.from_env().library("prod"))


def _relation_vectors(cache):  # noqa: ANN001, ANN202
    from javmem.application.graph.sync import RelationVectors
    from javmem.infrastructure.models.embedding import FakeEmbeddings

    return RelationVectors(cache, FakeEmbeddings())


def graph_attach() -> object:
    """这个例子的账本接上一个新的内存里的图（照 javmem graph init）；回这张图。"""
    from memory_graph import (
        MemoryGraph,  # 测试用的假图（减肥块 5 从 javmem.evaluation.testing.memory_graph 挪到 tests/memory_graph.py）
    )

    from javmem.application.graph.project import PROJECTION_VERSION
    from javmem.application.graph.sync import enable

    graph = MemoryGraph()
    conn = _ledger_for_graph()
    try:
        marker = graph.create_marker("prod", PROJECTION_VERSION)
        graph.ensure_schema()
        enable(conn, marker)
    finally:
        conn.close()
    return graph


def graph_sync(graph: object, *, chunk: int = 500, mode: str = "incremental") -> None:
    """同步一回（照 javmem graph sync；mode 是 full 的是整张重算）。"""
    from datetime import timedelta, timezone

    from javmem.application.graph.sync import sync
    from javmem.infrastructure.storage.vectors import VectorCache

    conn = _ledger_for_graph()
    try:
        from javmem.shared.runtime.config import Settings

        with VectorCache(Settings.from_env().require_data_dir() / "vectors") as cache:
            sync(conn, graph, library="prod", tz=timezone(timedelta(hours=8)), vectors=_relation_vectors(cache), mode=mode, chunk=chunk)
    finally:
        conn.close()


def graph_gap(graph: object) -> dict[str, list[str]]:
    """图和照账本现在的样子算出来的“该有的图”逐条比（照 javmem graph check）：只在图里的、只在账本里的、不一样的。"""
    from datetime import timedelta, timezone

    from javmem.application.graph.sync import compare, expected_lines, export_lines
    from javmem.infrastructure.storage.vectors import VectorCache
    from javmem.shared.runtime.config import Settings

    conn = _ledger_for_graph()
    try:
        with VectorCache(Settings.from_env().require_data_dir() / "vectors") as cache:
            wanted = list(expected_lines(conn, tz=timezone(timedelta(hours=8)), vectors=_relation_vectors(cache), library="prod"))
        return compare(export_lines(graph), iter(wanted))
    finally:
        conn.close()


def graph_digest(graph: object) -> str:
    """图的样子的指纹（照 javmem graph export）。"""
    from javmem.application.graph.sync import export

    return export(graph)[0]
