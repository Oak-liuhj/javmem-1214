"""隐式不变量第 2 块：谁看得到什么（H3.23 第 4 件，做法见设计文档那边的《隐式不变量-做法》第一节）。

规矩（docs/query-api.md 第 2 节、3.2）：
- 包看得到、一条事实或关系自己的范围看得到，代码里有三种写法：包的 SQL 条件（visible_packet）、范围的 SQL 条件
  （visible_scope）、Python 里算的那一个（sees）。三种是同一个算法，就是 3.2 写的那条：库对、没撤回、是最新那一版、
  分区有一个能看就过、敏感标记每个都要能看（“*”是全部，连 private）。
- 只会更紧、不会更松：身份少看一个分区或标记，一行多一个敏感标记或少一个分区，看得到的只少不多。
- 身份配置写错、缺字段、读不了，一律拒，不按默认放行；“*”只能整个字段写，不能夹在列表里。
- 看全部的身份（名字是 cc、supervisor，或者有一样写“*”）只给以管理员身份运行的启动脚本：JAVMEM_SEE_ALL 设了的，
  只有 admin 加提了权才给；没设的照旧（开发、测试）。

怎么证：在一个小宇宙里把所有情形全走一遍，跑的是真代码（两种 SQL 条件在真的 SQLite 里跑）。分区取 a、b、c 的每个子集，
敏感标记取 s、t、private 的每个子集（两个以上的再倒过来写一遍 JSON），两个库、三种包状态、撤没撤；身份的分区、敏感
各取“*”或任一子集，两个库。算法只看“在不在”，名字只是记号，三个已经够把“有交集”“是子集”的各种情形都走到。
"""

from __future__ import annotations

import itertools
import json
import sqlite3
from functools import cache
from pathlib import Path

import pytest
from inv_scope import FULL

from javmem.domain.governance import access
from javmem.domain.governance.access import Identity, UnknownIdentity
from javmem.shared.runtime.config import ENV_ACCESS_FILE, ENV_CALLER, LIBRARY_NAMES, Settings

PARTITIONS = ("a", "b", "c")
TAGS = ("s", "t", "private")
STATES = ("registered", "current", "superseded")
WITHDRAWN = (None, "2031-03-07T10:00:00+08:00")


def subsets(names: tuple[str, ...]) -> list[frozenset[str]]:
    return [frozenset(chosen) for size in range(len(names) + 1) for chosen in itertools.combinations(names, size)]


def spellings(chosen: frozenset[str]) -> list[str]:
    """同一组名字写成 JSON 列表：排好的一种，两个以上的再倒过来一种（账本里的列表不保证排过）。"""
    ordered = sorted(chosen)
    found = [json.dumps(ordered)]
    if len(ordered) > 1:
        found.append(json.dumps(ordered[::-1]))
    return found


def identities() -> list[Identity]:
    scopes_p = [None, *subsets(PARTITIONS)]
    scopes_s = [None, *subsets(TAGS)]
    return [Identity(f"id-{n}", env, parts, tags)
            for n, (env, parts, tags) in enumerate(itertools.product(LIBRARY_NAMES, scopes_p, scopes_s))]


def spec_scope(identity: Identity, partitions: frozenset[str], sensitive: frozenset[str]) -> bool:
    """3.2 照字面：分区里至少有一个在身份的 partitions 里（“*”是全部），每个敏感标记都在身份的 sensitive 里（“*”是全部）。"""
    parts_ok = identity.partitions is None or any(name in identity.partitions for name in partitions)
    tags_ok = identity.sensitive is None or all(tag in identity.sensitive for tag in sensitive)
    return parts_ok and tags_ok


def spec_packet(identity: Identity, row: tuple[str, str, str | None, frozenset[str], frozenset[str]]) -> bool:
    """3.2 照字面：库对、没被撤回、是这个包号最新的那一版（账本里的 current），再加范围那两条。"""
    env, state, withdrawn, partitions, sensitive = row
    return env == identity.env and withdrawn is None and state == "current" and spec_scope(identity, partitions, sensitive)


@cache
def universe() -> tuple[sqlite3.Connection, dict[int, tuple[str, str, str | None, frozenset[str], frozenset[str]]],
                        dict[int, tuple[frozenset[str], frozenset[str]]]]:
    """一个内存库：packets 表（包的五样）、scopes 表（事实、关系自己的两列），行号 → 这一行是什么。"""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE packets (id INTEGER PRIMARY KEY, env TEXT, state TEXT, withdrawn_at TEXT, partitions TEXT, sensitive TEXT)")
    conn.execute("CREATE TABLE scopes (id INTEGER PRIMARY KEY, partitions TEXT, sensitive TEXT)")
    packets: dict[int, tuple[str, str, str | None, frozenset[str], frozenset[str]]] = {}
    scopes: dict[int, tuple[frozenset[str], frozenset[str]]] = {}
    for parts, tags in itertools.product(subsets(PARTITIONS), subsets(TAGS)):
        for parts_json, tags_json in itertools.product(spellings(parts), spellings(tags)):
            cursor = conn.execute("INSERT INTO scopes (partitions, sensitive) VALUES (?, ?)", (parts_json, tags_json))
            scopes[cursor.lastrowid] = (parts, tags)
            for env, state, withdrawn in itertools.product(LIBRARY_NAMES, STATES, WITHDRAWN):
                cursor = conn.execute(
                    "INSERT INTO packets (env, state, withdrawn_at, partitions, sensitive) VALUES (?, ?, ?, ?, ?)",
                    (env, state, withdrawn, parts_json, tags_json))
                packets[cursor.lastrowid] = (env, state, withdrawn, parts, tags)
    return conn, packets, scopes


def sql_packets(identity: Identity) -> set[int]:
    conn, _, _ = universe()
    conditions, params = access.visible_packet(identity, "p")
    return {row[0] for row in conn.execute(f"SELECT p.id FROM packets AS p WHERE {' AND '.join(conditions)}", params)}


def sql_scopes(identity: Identity) -> set[int]:
    conn, _, _ = universe()
    conditions, params = access.visible_scope(identity, "s.partitions", "s.sensitive")
    where = " AND ".join(conditions) or "1"
    return {row[0] for row in conn.execute(f"SELECT s.id FROM scopes AS s WHERE {where}", params)}


def test_universe_is_what_the_docstring_says() -> None:
    """别让宇宙悄悄变小：8 × 8 种分区、标记（倒过来写的另算），81 种身份 × 两个库。"""
    _, packets, scopes = universe()
    assert len(subsets(PARTITIONS)) == len(subsets(TAGS)) == 8
    assert len(scopes) == 12 * 12
    assert len(packets) == 12 * 12 * len(LIBRARY_NAMES) * len(STATES) * len(WITHDRAWN)
    assert len(identities()) == 9 * 9 * len(LIBRARY_NAMES)


def test_three_ways_are_the_one_rule_in_the_docs() -> None:
    """三种写法逐行一样，也和 3.2 照字面写的一样。分区是空列表的包不会有（包头 domain 不能是空的），那几行只比三种写法
    互相一样，不拿去和 3.2 比（3.2 对“*”看不看得到没有分区的包没说）。"""
    _, packets, scopes = universe()
    problems: list[str] = []
    for identity in identities():
        got = sql_packets(identity)
        for row_id, row in packets.items():
            by_sql = row_id in got
            env, state, withdrawn, parts, tags = row
            by_python = env == identity.env and state == "current" and withdrawn is None and access.sees(identity, parts, tags)
            if by_sql != by_python or parts and by_sql != spec_packet(identity, row):
                problems.append(f"包 {identity} {row}: SQL {by_sql}、Python {by_python}、3.2 {spec_packet(identity, row)}")
        got = sql_scopes(identity)
        for row_id, (parts, tags) in scopes.items():
            by_sql = row_id in got
            by_python = access.sees(identity, parts, tags)
            if by_sql != by_python or parts and by_sql != spec_scope(identity, parts, tags):
                problems.append(f"范围 {identity} {sorted(parts)} {sorted(tags)}: SQL {by_sql}、Python {by_python}")
    assert not problems, f"{len(problems)} 处不一样，头几处：{problems[:5]}"


def test_only_tighter_never_looser() -> None:
    """身份看的少一样，看得到的只少不多；一行多一个标记、少一个分区，只会从看得到变看不到。三种写法上面证过是一个，
    这里拿 Python 那一个走（快）；包的 SQL 在下一条里照样比一遍。"""
    rows = list(itertools.product(subsets(PARTITIONS), subsets(TAGS)))
    people = [one for one in identities() if one.env == LIBRARY_NAMES[0]]

    def wider(big: frozenset[str] | None, small: frozenset[str] | None) -> bool:
        return big is None or small is not None and small <= big

    problems: list[str] = []
    seen = {one: {row for row in rows if access.sees(one, *row)} for one in people}
    for narrow, broad in itertools.product(people, repeat=2):
        if wider(broad.partitions, narrow.partitions) and wider(broad.sensitive, narrow.sensitive):
            if not seen[narrow] <= seen[broad]:
                problems.append(f"身份 {narrow} 比 {broad} 窄，却多看到 {sorted(seen[narrow] - seen[broad], key=str)[:2]}")
    for one in people:
        for (parts, tags), (fewer, more) in itertools.product(rows, rows):
            if fewer <= parts and tags <= more and access.sees(one, fewer, more) and not access.sees(one, parts, tags):
                problems.append(f"{one}：少了分区、多了标记反倒看得到 {sorted(fewer)} {sorted(more)}")
    assert not problems, problems[:5]


def test_narrower_identity_sees_a_subset_of_packets() -> None:
    """包的 SQL 上也照样只更紧：每一对“窄—宽”的身份（同一个库），窄的看到的包是宽的子集。"""
    people = [one for one in identities() if one.env == LIBRARY_NAMES[0]]
    found = {one: sql_packets(one) for one in people}

    def wider(big: frozenset[str] | None, small: frozenset[str] | None) -> bool:
        return big is None or small is not None and small <= big

    bad = [(narrow, broad) for narrow, broad in itertools.product(people, repeat=2)
           if wider(broad.partitions, narrow.partitions) and wider(broad.sensitive, narrow.sensitive)
           and not found[narrow] <= found[broad]]
    assert not bad, bad[:3]


# ---------- 身份配置：写错、缺字段一律拒，“*”只能整个字段写 ----------

MISSING = object()
FIELD_VALUES: list[object] = [
    "*", [], ["a"], ["a", "b"], ["*"], ["a", "*"], [""], [1], "a", None, {}, ["a", None], MISSING,
]
ENV_VALUES: list[object] = [*LIBRARY_NAMES, LIBRARY_NAMES[0].upper(), "", None, 1, MISSING]


def expected_scope(value: object) -> frozenset[str] | None | type[UnknownIdentity]:
    """字段该解成什么：“*”是全部（None），非空字符串的列表（不含“*”）是那几个，别的都是写错（拒）。"""
    if value == "*":
        return None
    if isinstance(value, list) and all(isinstance(item, str) and item and item != "*" for item in value):
        return frozenset(value)
    return UnknownIdentity


def write_access(path: Path, caller_fields: dict[str, object]) -> None:
    fields = {key: value for key, value in caller_fields.items() if value is not MISSING}
    path.write_text(json.dumps({"identities": {"bot": fields, "other": {"env": LIBRARY_NAMES[0], "partitions": "*",
                                                                          "sensitive": "*"}}}), encoding="utf-8")


def settings_for(path: Path, caller: str = "bot") -> Settings:
    return Settings.from_env({ENV_ACCESS_FILE: str(path), ENV_CALLER: caller, "JAVMEM_TIMEZONE": "+08:00"})


def config_cases() -> list[tuple[object, object, object]]:
    """平时：每个字段的每种写法各配上另两个字段的几种（一好一坏都有），约 300 种；深的那一档：三个字段全排，1,183 种
    （读一次 YAML 要几毫秒，全排要 9 秒）。三个字段代码里是各查各的，配对已经把“哪个错了都拒”走到。"""
    if FULL:
        return list(itertools.product(ENV_VALUES, FIELD_VALUES, FIELD_VALUES))
    some = ["*", ["a"], ["*"], MISSING]
    cases = [*itertools.product(ENV_VALUES, some, some),
             *((env, parts, tags) for env in (LIBRARY_NAMES[0], None) for parts in FIELD_VALUES for tags in some),
             *((env, parts, tags) for env in (LIBRARY_NAMES[0], None) for parts in some for tags in FIELD_VALUES)]
    unique: dict[tuple[str, str, str], tuple[object, object, object]] = {}
    for case in cases:  # 列表不能放进 set，照写法去重
        unique.setdefault(tuple("缺" if one is MISSING else repr(one) for one in case), case)
    return list(unique.values())


def test_identity_config_fails_closed(tmp_path: Path) -> None:
    """env × partitions × sensitive 每一种写法（含缺的）走一遍：该拒的都拒（UnknownIdentity），收下的和写的一字不差。
    JSON 是 YAML 的子集，身份配置照 YAML 读，这里写成 JSON 免得 YAML 自己再解释一遍。"""
    path = tmp_path / "access.yaml"
    settings = settings_for(path)
    problems: list[str] = []
    for env, parts, tags in config_cases():
        write_access(path, {"env": env, "partitions": parts, "sensitive": tags})
        want_parts, want_tags = expected_scope(parts), expected_scope(tags)
        accept = env in LIBRARY_NAMES and want_parts is not UnknownIdentity and want_tags is not UnknownIdentity
        try:
            got = access.load_identity(settings)
        except UnknownIdentity:
            if accept:
                problems.append(f"该收的拒了：env={env!r} partitions={parts!r} sensitive={tags!r}")
            continue
        if not accept:
            problems.append(f"该拒的收了：env={env!r} partitions={parts!r} sensitive={tags!r} → {got}")
        elif (got.name, got.env, got.partitions, got.sensitive) != ("bot", env, want_parts, want_tags):
            problems.append(f"收下的不是写的：{got} 对 env={env!r} partitions={parts!r} sensitive={tags!r}")
    assert not problems, f"{len(problems)} 处，头几处：{problems[:5]}"


@pytest.mark.parametrize("text", [
    None,  # 文件不在
    "identities: [bot]\n",  # identities 不是表
    "- bot\n",  # 整个文件不是表
    "identities:\n  bot: [prod]\n",  # 身份那一项不是表
    "identities: {another-bot: {env: prod, partitions: '*', sensitive: '*'}}\n",  # 没有这个身份
    "identities: {bot: {env: prod, partitions: '*', sensitive: '*'}\n",  # 坏 YAML
    "identities:\n  bot: {env: prod, partitions: [a], sensitive: []}\n  bot: {env: prod, partitions: '*', sensitive: '*'}\n",
])
def test_unreadable_or_odd_config_is_refused(tmp_path: Path, text: str | None) -> None:
    """读不了、样子不对的整份配置：一律拒。同一个身份写了两遍的，也不能拿后一遍的“*”放行（YAML 重复的键算写错）。"""
    path = tmp_path / "access.yaml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    with pytest.raises(UnknownIdentity):
        access.load_identity(settings_for(path))


def test_no_caller_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "access.yaml"
    write_access(path, {"env": LIBRARY_NAMES[0], "partitions": "*", "sensitive": "*"})
    for caller in ("", "   "):
        with pytest.raises(UnknownIdentity):
            access.load_identity(settings_for(path, caller))


# ---------- 看全部的身份（H3.5） ----------

def pretend_elevated(monkeypatch: pytest.MonkeyPatch, elevated: bool) -> None:
    """让“这个进程提没提权”照 elevated 答：换的是 Windows 那一层（shell32.IsUserAnAdmin），不碰 javmem 自己的函数；
    别的系统上也照样装一个，两边走的是同一条路。"""
    import ctypes
    from types import SimpleNamespace

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(shell32=SimpleNamespace(IsUserAnAdmin=lambda: int(elevated))),
                        raising=False)


NAMES = ("cc", " CC ", "Supervisor", "bot", "cc2")
SEE_ALL_VALUES = (None, "admin", " ADMIN ", "Admin\n", "never", "", "adm", "admin2", "yes", "administrator")


@pytest.mark.parametrize("elevated", [False, True])
def test_see_all_only_for_elevated_admin(monkeypatch: pytest.MonkeyPatch, elevated: bool) -> None:
    """名字 × 两个字段是不是“*” × JAVMEM_SEE_ALL 的写法 × 提没提权全走：不是看全部的一律能用；看全部的，没设照旧能用，
    设了的只有 admin（不管大小写、前后空白）加上这个进程提了权才能用，别的写法（写错的也算）都不给。"""
    pretend_elevated(monkeypatch, elevated)
    problems: list[str] = []
    for name, parts, tags, value in itertools.product(NAMES, (None, frozenset({"a"})), (None, frozenset()), SEE_ALL_VALUES):
        identity = Identity(name, LIBRARY_NAMES[0], parts, tags)
        see_all = name.strip().lower() in {"cc", "supervisor"} or parts is None or tags is None
        if access.sees_everything(identity) != see_all:
            problems.append(f"sees_everything 错：{identity}")
        env = {} if value is None else {access.SEE_ALL_ENV: value}
        allowed = not see_all or value is None or value.strip().lower() == "admin" and elevated
        if access.see_all_allowed(identity, env) != allowed:
            problems.append(f"see_all_allowed 错：{identity} JAVMEM_SEE_ALL={value!r} 提权={elevated}")
    assert not problems, problems[:5]


def test_config_and_parsed_identity_agree_on_see_all(tmp_path: Path) -> None:
    """同一个身份，照配置那一项判（sees_all_fields、see_all_names）和照解出来的身份判（sees_everything），结果一样。"""
    path = tmp_path / "access.yaml"
    problems: list[str] = []
    good = ["*", [], ["a"], ["a", "b"]]
    for name, parts, tags in itertools.product(NAMES, good, good):
        path.write_text(json.dumps({"identities": {name: {"env": LIBRARY_NAMES[0], "partitions": parts, "sensitive": tags}}}),
                        encoding="utf-8")
        settings = settings_for(path, name)
        fields = {"env": LIBRARY_NAMES[0], "partitions": parts, "sensitive": tags}
        by_fields = access.sees_all_fields(name, fields)
        try:
            by_identity = access.sees_everything(access.load_identity(settings))
        except UnknownIdentity:  # 名字前后有空白的，调用的人写不出这个名字（JAVMEM_CALLER 会去掉空白），不算
            by_identity = by_fields if name != name.strip() else None
        names = access.see_all_names(settings)
        if by_identity is None or by_fields != by_identity or names is None or (name in names) != by_fields:
            problems.append(f"{name!r} {parts!r} {tags!r}: 配置 {by_fields}、身份 {by_identity}、名单 {names}")
    assert not problems, problems[:5]
