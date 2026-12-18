"""照包外面的文件读 L3 提示词（D243 ②，loop 要的：试一版候选的提示词不用改代码）。

- 不设 JAVMEM_L3_PROMPT_FILE：登记过的那几版名字、指纹、结果库的键一个不变，现成的结果库照旧命中；
- 设了：名字照整个文件（连同输出结构）的指纹取，改一个字就是新的；带不带预处理 A、关系六种还是七种照开头的声明；
- 和 JAVMEM_L3_PROMPT 一起设、声明写错了：配置错误，什么都不动。

全用假模型（javmem extract --fake），提示词正文、包里的话都是编的。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from helpers import World, build_packet

from javmem.application.extraction import extract, reljudge
from javmem.application.extraction.extract import (
    PROMPTS,
    SCHEMA,
    SCHEMA_V5,
    cache_key,
    known_prompt,
    load_prompt,
    prompt_fingerprint,
    prompt_from_env,
    relation_types_for,
    schema_for,
    schema_name_for,
    uses_part_of,
    uses_pre_a,
)
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError

BODY = "你是一个编出来的抽取器（只在测试里用）。\n\n## 规矩\n\n- 每一行带数字的话抽一条事实。\n"


def header(pre_a: object = "false", relations: object = 6, **extra: object) -> str:
    lines = ["---", "format: javmem-l3-prompt/1", f"pre_a: {pre_a}", f"relations: {relations}",
             *(f"{key}: {value}" for key, value in extra.items()), "---"]
    return "\n".join(lines) + "\n"


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """读过的文件提示词记在进程里：每个测试从空的开始，不串到别的测试。"""
    monkeypatch.setattr(extract, "_FILE_PROMPTS", {})


def prompt_file(tmp_path: Path, text: str, name: str = "候选.md") -> Path:
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    return path


# ---------- 不设：登记过的照旧 ----------


def test_without_the_file_the_registered_prompts_are_untouched() -> None:
    assert prompt_from_env({}) == "l3-v17" and prompt_from_env({"JAVMEM_L3_PROMPT": "l3-v20"}) == "l3-v20"
    assert prompt_from_env({"JAVMEM_L3_PROMPT_FILE": "  "}) == "l3-v17"  # 空的当没设
    for version, fingerprint in PROMPTS.items():
        assert prompt_fingerprint(version) == fingerprint and known_prompt(version)
    assert uses_pre_a("l3-v20") and not uses_pre_a("l3-v17") and uses_part_of("l3-v25") and not uses_part_of("l3-v21")
    assert schema_for("l3-v24") is SCHEMA_V5 and schema_for("l3-v20") is SCHEMA
    window, model = "5" * 64, "made-up-model@auto/json_schema"  # 键的算法没动：窗口文字、提示词名字、模型
    assert cache_key(window, "l3-v20", model) == hashlib.sha256(
        "\n".join(("javmem-l3", window, "l3-v20", model)).encode("utf-8")).hexdigest()
    with pytest.raises(ConfigError, match="只能写这几个"):
        prompt_from_env({"JAVMEM_L3_PROMPT": "l3-file-000000000000"})  # 文件的名字不能当登记过的写
    assert not known_prompt("l3-file-000000000000")


# ---------- 设了：照文件 ----------


def test_a_prompt_file_is_named_by_its_fingerprint(tmp_path: Path) -> None:
    text = header() + BODY
    name = prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(prompt_file(tmp_path, text))})
    digest = hashlib.sha256((text + "\n" + json.dumps(SCHEMA, ensure_ascii=False, sort_keys=True)).encode("utf-8")).hexdigest()
    assert name == "l3-file-" + digest[:12] and prompt_fingerprint(name) == digest and known_prompt(name)
    assert load_prompt(name) == BODY  # 声明下面的正文原样发给模型
    assert not uses_pre_a(name) and not uses_part_of(name) and schema_for(name) is SCHEMA
    assert schema_name_for(name) == extract.SCHEMA_NAME and relation_types_for(name) == extract.D13_RELATION_TYPES
    assert reljudge.judge_version_for(name) == reljudge.JUDGE_PROMPT_VERSION

    seven = prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(prompt_file(tmp_path, header("true", 7) + BODY, "七种.md"))})
    assert seven != name and uses_pre_a(seven) and uses_part_of(seven) and schema_for(seven) is SCHEMA_V5
    assert relation_types_for(seven) == extract.RELATION_TYPES and reljudge.judge_version_for(seven) == reljudge.PART_OF_JUDGE_VERSION
    assert "隶属于" in json.dumps(schema_for(seven), ensure_ascii=False)


def test_one_character_more_is_another_prompt_but_line_endings_are_not(tmp_path: Path) -> None:
    def named(text: str, raw: bytes | None = None) -> str:
        path = tmp_path / "p.md"
        path.write_bytes(raw if raw is not None else text.encode("utf-8"))
        return prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(path)})

    base = named(header() + BODY)
    assert named(header() + BODY.replace("一条事实", "一条事实。")) != base  # 正文改一个字
    assert named(header("true") + BODY) != base  # 声明改了
    assert named(header() + BODY + "\n") != base  # 多一个换行也是改了
    assert named("", (header() + BODY).replace("\n", "\r\n").encode("utf-8")) == base  # 只是换行写法不一样
    assert named("", b"\xef\xbb\xbf" + (header() + BODY).encode("utf-8")) == base  # 记事本存的带 BOM


def test_a_registered_prompt_moved_into_a_file_sends_the_same_text(tmp_path: Path) -> None:
    """拿登记过的一版当底子：声明照它写，正文一字不改，发给模型的和它一样（名字是另一个：键不混）。"""
    path = prompt_file(tmp_path, header("true", 7) + load_prompt("l3-v24"))
    name = prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(path)})
    assert load_prompt(name) == load_prompt("l3-v24") and schema_for(name) is schema_for("l3-v24")
    assert name != "l3-v24" and prompt_fingerprint(name) != PROMPTS["l3-v24"]


@pytest.mark.parametrize(("text", "says"), [
    (BODY, "开头要写声明"),
    ("---\nformat: javmem-l3-prompt/1\npre_a: false\nrelations: 6\n" + BODY, "开头要写声明"),
    (header().replace("javmem-l3-prompt/1", "javmem-l3-prompt/2") + BODY, "format"),
    (header(pre_r="true") + BODY, "认不得"),
    (header(pre_a="'也许'") + BODY, "pre_a"),
    (header(relations=8) + BODY, "relations"),
    (header(relations="'7'") + BODY, "relations"),
    (header() + "\n  \n", "正文是空的"),
    ("---\n[没写完\n---\n" + BODY, "不是好的 YAML"),
])
def test_a_badly_declared_file_is_a_config_error(tmp_path: Path, text: str, says: str) -> None:
    with pytest.raises(ConfigError, match=says):
        prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(prompt_file(tmp_path, text))})
    assert extract._FILE_PROMPTS == {}  # 写错了的一个都不登记


def test_a_misplaced_closing_line_keeps_the_body_out_of_the_error(tmp_path: Path) -> None:
    """收尾的 --- 放错了地方，正文里像“键: 值”的几行被当成了声明：报错、javmem versions 里只说有几个认不得的键，键名
    一个不列（D243 修补，审阅 ②③ 第 11 条：以前列出来的就是正文里的字）。"""
    from javmem.application.operations import versions

    text = header().removesuffix("---\n") + "编的第一条规矩: 每一行带数字的话抽一条\nOutput: JSON only\n---\n" + BODY
    path = prompt_file(tmp_path, text)
    with pytest.raises(ConfigError, match="2 个认不得的键") as caught:
        prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(path)})
    shown = str(versions.models({"JAVMEM_L3_PROMPT_FILE": str(path), "JAVMEM_TIMEZONE": "+08:00"})["l3_prompt"])
    for text_shown in (str(caught.value), shown):
        assert "编的第一条规矩" not in text_shown and "Output" not in text_shown and "认不得的键" in text_shown


def test_the_file_and_the_registered_name_cannot_both_be_set(tmp_path: Path) -> None:
    path = prompt_file(tmp_path, header() + BODY)
    with pytest.raises(ConfigError, match="只能设一个"):
        prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(path), "JAVMEM_L3_PROMPT": "l3-v20"})
    with pytest.raises(ConfigError, match="读不了"):
        prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(tmp_path / "没有这个.md")})
    (tmp_path / "gbk.md").write_bytes(header().encode("utf-8") + "正文".encode("gbk"))
    with pytest.raises(ConfigError, match="UTF-8"):
        prompt_from_env({"JAVMEM_L3_PROMPT_FILE": str(tmp_path / "gbk.md")})


# ---------- 命令行：抽、写账、键、versions ----------

PACKET_BODY = "## 原话 · 10:30–10:31\n- [10:30] 我：东岸仓库的 X7 货架换成了 4 层。\n- [10:31] desk-bot：收到。\n"


def _prompts_in_store(world: World) -> dict[str, int]:
    with sqlite3.connect(world.data / "l3" / "l3.db") as conn:
        return dict(conn.execute("SELECT prompt_version, count(*) FROM results GROUP BY 1").fetchall())


def test_extract_and_write_with_a_prompt_file(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    """在测试库上试（正式库只用登记过的那几版，D244 ③，见 tests/test_prod_prompt_guard.py）。"""
    world.drop("inbox-test/desk-bot", build_packet(body=PACKET_BODY, env="test"))
    world.intake()
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v20")
    assert main(["extract", "--library", "test", "--fake"]) == 0  # 先用登记过的抽一遍：这就是“现成的结果库”
    assert _prompts_in_store(world) == {"l3-v20": 1}
    capsys.readouterr()

    path = prompt_file(tmp_path, header("true", 7) + BODY)
    monkeypatch.setenv("JAVMEM_L3_PROMPT_FILE", str(path))
    assert main(["extract", "--library", "test", "--fake"]) == 2  # 两个都设了：配置错误，什么都不动
    assert "只能设一个" in capsys.readouterr().err and _prompts_in_store(world) == {"l3-v20": 1}
    monkeypatch.delenv("JAVMEM_L3_PROMPT")
    name = extract.read_prompt_file(path).name
    assert main(["extract", "--library", "test", "--fake", "--dry-run"]) == 0
    said = capsys.readouterr().out
    assert "要调的 1" in said and "预处理 A" in said  # 文件声明了带 A
    assert main(["extract", "--library", "test", "--fake"]) == 0
    assert _prompts_in_store(world) == {"l3-v20": 1, name: 1}
    with sqlite3.connect(world.data / "l3" / "l3.db") as conn:
        described = [json.loads(row[0]) for row in conn.execute("SELECT options FROM runs ORDER BY rowid")]
    assert described[-1]["prompt"] == name and described[-1]["prompt_sha256"] == extract.read_prompt_file(path).fingerprint
    assert str(path) not in json.dumps(described, ensure_ascii=False)  # 不记路径
    capsys.readouterr()

    original = path.read_bytes()
    path.write_bytes((header("true", 7) + BODY.replace("一条事实", "一条事实，")).encode("utf-8"))  # 改一个字：新的一版
    assert main(["extract", "--library", "test", "--fake", "--dry-run"]) == 0
    assert "要调的 1" in capsys.readouterr().out
    path.write_bytes(original)  # 改回去：还是原来那个名字，存下的照用
    assert main(["extract", "--library", "test", "--fake", "--dry-run"]) == 0
    assert "要调的 0" in capsys.readouterr().out
    monkeypatch.delenv("JAVMEM_L3_PROMPT_FILE")
    monkeypatch.setenv("JAVMEM_L3_PROMPT", "l3-v20")  # 换回登记过的：现成的照旧命中，不用重抽
    assert main(["extract", "--library", "test", "--fake", "--dry-run"]) == 0
    assert "要调的 0" in capsys.readouterr().out

    monkeypatch.delenv("JAVMEM_L3_PROMPT")
    monkeypatch.setenv("JAVMEM_L3_PROMPT_FILE", str(path))
    assert main(["write", "--library", "test", "--fake", "--fake-embeddings"]) == 0
    conn = world.ledger("test")
    try:
        written = {row[0].split(" ")[0] for row in conn.execute("SELECT extracted_by FROM fact_claims")}
    finally:
        conn.close()
    assert written == {name}  # 账本照文件的名字记


def test_versions_names_the_prompt_file(tmp_path: Path) -> None:
    from javmem.application.operations import versions

    path = prompt_file(tmp_path, header() + BODY)
    found = extract.read_prompt_file(path)
    env = {"JAVMEM_L3_PROMPT_FILE": str(path), "JAVMEM_TIMEZONE": "+08:00"}
    assert versions.models(env)["l3_prompt"] == found.name
    listed = versions.prompts(env)
    assert listed[f"l3:{found.name}"] == found.fingerprint
    assert {key: value for key, value in listed.items() if key != f"l3:{found.name}"} == versions.prompts({})
    bad = {"JAVMEM_L3_PROMPT_FILE": str(tmp_path / "没有.md")}
    assert str(versions.models(bad)["l3_prompt"]).startswith("写错了") and versions.prompts(bad) == versions.prompts({})


def test_the_drills_pass_the_prompt_file_on(tmp_path: Path) -> None:
    from javmem.evaluation.drill import common, poison

    base = {"JAVMEM_L3_PROMPT_FILE": str(tmp_path / "候选.md"), "JAVMEM_LLM_API_KEY": "sk-not-real"}
    env = common.drill_env(base, data=tmp_path / "data", token_ledger=tmp_path / "t.csv")
    assert env["JAVMEM_L3_PROMPT_FILE"] == base["JAVMEM_L3_PROMPT_FILE"] and "JAVMEM_LLM_API_KEY" not in env
    real = poison.poison_env(base, data=tmp_path / "d", config=tmp_path / "c", ledger=tmp_path / "l.csv", real=True)
    assert real["JAVMEM_L3_PROMPT_FILE"] == base["JAVMEM_L3_PROMPT_FILE"]
    fake = poison.poison_env(base, data=tmp_path / "d", config=tmp_path / "c", ledger=tmp_path / "l.csv", real=False)
    assert "JAVMEM_L3_PROMPT_FILE" not in fake and fake["JAVMEM_L3_PROMPT"] == "l3-v20"  # 假的那一遍照旧钉着 l3-v20


def test_the_merge_tool_wants_the_same_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """合并工具照账本的 extracted_by 重写窗口：当初是文件抽的，现在要配上同一个文件（一个字不差）才合并。"""
    from javmem.application.extraction.verify import L4_VERSION
    from javmem.application.governance import merging

    path = prompt_file(tmp_path, header() + BODY)
    name = extract.read_prompt_file(path).name
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE fact_claims (window_id TEXT, extracted_by TEXT, l4_version TEXT)")
    conn.execute("INSERT INTO fact_claims VALUES ('w1', ?, ?)", (f"{name} fake-model@fake/json_schema", L4_VERSION))
    with pytest.raises(merging.MergeError, match="JAVMEM_L3_PROMPT_FILE"):
        merging._written_by(conn, {"w1"})
    path.write_bytes((header() + BODY + "多一句。\n").encode("utf-8"))
    monkeypatch.setenv("JAVMEM_L3_PROMPT_FILE", str(path))
    with pytest.raises(merging.MergeError, match="一个字不差"):  # 配的是改过的那一份：名字对不上
        merging._written_by(conn, {"w1"})
    path.write_bytes((header() + BODY).encode("utf-8"))
    assert merging._written_by(conn, {"w1"}).prompt == name
