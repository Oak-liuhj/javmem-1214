"""新 Bot：发现、点一下确认（D256 第 8 件，javmem.application.operations.newbot）。

- 单子 logs/sources-pending.json：小帮手记（note_pending），巡检报 source_pending，登记了的不报；
- javmem sources add：照规矩拟好区、来源登记、转换规则、身份、Bot 名单，不加 --yes 什么都不写；加了只往里加，
  注释和写法照旧，写完照 javmem 的读法读得通；认不出写法、写完读不通、拟好以后被改过的，一份都不留改动。

登记表、身份、别名表、转换配置、Bot 的名字都是编的。
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import pytest
from helpers import SHANGHAI

from javmem.application.extraction.write import writer_options
from javmem.application.intake.convert12 import load_convert_config
from javmem.application.operations import newbot
from javmem.application.operations.patrol import patrol_report
from javmem.domain.governance.access import load_identity
from javmem.domain.intake.sources import load_registry
from javmem.domain.language.lexicon import load_lexicon
from javmem.interfaces.commands.cli import main
from javmem.shared.runtime.config import ConfigError, Settings

SOURCES = """# 编的来源登记表（测试用）
domains: [business, finance, garden, general]  # 区
sources:
  desk-bot:
    note: 日常用的 Bot
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [business]
    may_carry: []
  garden-a:
    note: 园子的 Bot 那一边
    framework: demo-chat
    env: prod
    channel: chat
    default_domain: [garden]
    may_carry: []
"""

ACCESS = """# 编的身份配置（测试用）
identities:
  desk:            # 日常
    env: prod
    partitions: [business, general]
    sensitive: []
  garden:
    env: prod
    partitions: [garden, general]
    sensitive: []
"""

LEXICON = """format: javmem-lexicon/2
aliases: []
bots:
  - names: ["desk-bot", "Desk Helper"]  # 甲
    plain: ["Desk Helper"]
  - names: ["garden-a", "Garden Keeper", "Keeper"]  # 乙
    plain: ["Keeper"]
not_entities:
  names: []
"""

CONVERT = """rules:
- match: ^desk-bot-
  source: desk-bot
  framework: demo-chat
  domain:
  - business
  sensitive: []
- match: ^garden-a-
  source: garden-a
  framework: demo-chat
  domain:
  - garden
  sensitive: []
system_speaker: 系统
"""


@dataclass
class Configs:
    sources: Path
    access: Path
    lexicon: Path
    convert: Path
    data: Path

    def files(self) -> list[Path]:
        return [self.sources, self.access, self.lexicon, self.convert]

    def snapshot(self) -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in self.files()}

    def settings(self) -> Settings:
        return Settings.from_env()


def write_configs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: Path, newline: str = "\n",
                  lexicon: str = LEXICON, sources: str = SOURCES, access: str = ACCESS, convert: str = CONVERT,
                  bom: bool = False) -> Configs:
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    found = Configs(folder / "sources.yaml", folder / "access.yaml", folder / "lexicon.yaml", folder / "convert-1.2.yaml",
                    data)
    for path, text in ((found.sources, sources), (found.access, access), (found.lexicon, lexicon), (found.convert, convert)):
        path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.replace("\n", newline).encode("utf-8"))
    owner = folder / "owner.yaml"  # 主人的名字（编的）：别名表有 Bot 名单时 --yes 要它（m32 低 2）
    owner.write_text("names: [编的主人]\n", encoding="utf-8")
    monkeypatch.setenv("JAVMEM_OWNER_FILE", str(owner))
    monkeypatch.setenv("JAVMEM_SOURCES_FILE", str(found.sources))
    monkeypatch.setenv("JAVMEM_ACCESS_FILE", str(found.access))
    monkeypatch.setenv("JAVMEM_LEXICON_FILE", str(found.lexicon))
    return found


@pytest.fixture
def configs(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir)


FINGERPRINT = re.compile(r"这一份的指纹：([0-9a-f]{10})")


def run_cli(argv: list[str]) -> int:
    """跑一回 sources add；带 --yes 又没写 --confirm 的，先照样不加 --yes 跑一遍（打出来的照样进 capsys），拿它打出来的
    指纹再加 --yes --confirm：就是人看过、点头的那一份（审阅 L1）。"""
    if "--yes" not in argv or "--confirm" in argv:
        return main(argv)
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        code = main([arg for arg in argv if arg != "--yes"])
    print(shown.getvalue(), end="")
    found = FINGERPRINT.search(shown.getvalue())
    if code != 0 or found is None:
        return code
    return main([*argv, "--confirm", found.group(1)])


def add(configs: Configs, stream: str, *extra: str) -> int:
    return run_cli(["sources", "add", stream, "--convert-config", str(configs.convert), *extra])




# ---------- 只打出来 ----------


def test_without_yes_it_only_prints(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    before = configs.snapshot()
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 0
    said = capsys.readouterr().out
    assert "区：kite-club，新区（照名字开的新区）" in said
    assert "domains 加上 kite-club" in said and "sources 加上 kite-club-a" in said
    assert "rules 加一条：包号照 ^kite-club-a- 认" in said and "identities 加上 kite-club" in said
    assert "Bot 名单新加一条：kite-club-a，Kite Club（当普通词）" in said
    assert "新 Bot 用的身份（JAVMEM_CALLER）：kite-club（新加的），它能看：kite-club、general，不带敏感标记" in said
    assert "+   kite-club-a:" in said and FINGERPRINT.search(said) and "只打出来了，什么都没写" in said
    assert configs.snapshot() == before
    assert not list(configs.sources.parent.glob("*.bak-*"))


# ---------- 写进去 ----------


def test_yes_adds_a_new_zone_and_everything_reads_back(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    newbot.note_pending(configs.data / "logs", "kite-club-a", framework="demo-chat", waiting=3, bot="Kite Club",
                        convert_config=str(configs.convert))
    newbot.note_pending(configs.data / "logs", "other-x", framework="demo-chat")
    before = configs.snapshot()
    assert run_cli(["sources", "add", "kite-club-a", "--yes"]) == 0  # 名字、打包的程序、转换配置照单子上记着的
    said = capsys.readouterr().out
    assert "写好了" in said and "单子上 kite-club-a 划掉了：下一轮小帮手就开始转它攒着的包" in said

    settings = configs.settings()
    registry = load_registry(settings.sources_file)
    assert registry.sources["kite-club-a"].default_domain == ("kite-club",) and "kite-club" in registry.domains
    assert registry.sources["kite-club-a"].env == "prod" and registry.sources["kite-club-a"].may_carry == frozenset()
    identity = load_identity(replace(settings, caller="kite-club"))
    assert identity.partitions == frozenset({"kite-club", "general"}) and identity.sensitive == frozenset()
    rule = load_convert_config(configs.convert, registry).rules[-1]
    assert (rule.pattern.pattern, rule.source, rule.domain, rule.sensitive) == ("^kite-club-a-", "kite-club-a", ("kite-club",), ())
    bots = load_lexicon(configs.lexicon).bots
    assert [bot.names for bot in bots][-1] == ("kite-club-a", "Kite Club") and bots[-1].plain == ("Kite Club",)
    writer_options(settings)  # 每个对话来源都在 Bot 名单里（D92）

    for path in configs.files():  # 注释、原来的写法都在；旁边留着原样的拷贝
        old = before[path].decode("utf-8")
        new = path.read_text(encoding="utf-8")
        assert all(line in new.splitlines() for line in old.splitlines() if line.lstrip().startswith("#"))
        backups = list(path.parent.glob(f"{path.name}.bak-*"))
        assert len(backups) == 1 and backups[0].read_bytes() == before[path]
    assert "domains: [business, finance, garden, general, kite-club]  # 区" in configs.sources.read_text(encoding="utf-8")
    assert [entry.stream for entry in newbot.read_pending(configs.data / "logs")] == ["other-x"]


def test_a_same_name_zone_with_other_sources_needs_the_zone_spelled_out(configs: Configs,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    before = configs.snapshot()
    assert add(configs, "garden-new", "--bot", "Garden", "--framework", "demo-chat", "--yes") == 2  # 审阅 M2
    err = capsys.readouterr().err
    assert "区 garden 里原来有：garden-a" in err and "--zone garden" in err
    assert configs.snapshot() == before

    access_before = configs.access.read_bytes()
    assert add(configs, "garden-new", "--bot", "Garden", "--framework", "demo-chat", "--zone", "garden", "--yes") == 0
    said = capsys.readouterr().out
    assert "区：garden，已有的区（你给的）" in said and "这个区里原来有：garden-a" in said
    assert "新 Bot 用的身份（JAVMEM_CALLER）：garden（已经有，不动），它能看：garden、general，不带敏感标记" in said
    assert configs.access.read_bytes() == access_before
    registry = load_registry(configs.sources)
    assert registry.sources["garden-new"].default_domain == ("garden",)
    assert sorted(registry.domains) == ["business", "finance", "garden", "general"]  # 没加新区
    assert [bot.names for bot in load_lexicon(configs.lexicon).bots][-1] == ("garden-new", "Garden")  # 不是同一个 Bot


def test_a_bot_already_on_the_bot_list_joins_its_zone_and_its_entry(configs: Configs,
                                                                    capsys: pytest.CaptureFixture[str]) -> None:
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "other-pack", "--yes") == 0
    said = capsys.readouterr().out
    assert "区：garden，已有的区（Bot 的名字 Garden Keeper 对上了 Bot 名单第 2 条（garden-a 那一条）里的 Garden Keeper" in said
    assert "Bot 名单里 garden-a 那一条（同一个 Bot）加上 garden-b" in said
    bots = load_lexicon(configs.lexicon).bots
    assert len(bots) == 2 and bots[1].names == ("garden-a", "Garden Keeper", "Keeper", "garden-b")
    assert '  - names: ["garden-a", "Garden Keeper", "Keeper", "garden-b"]  # 乙' in configs.lexicon.read_text(encoding="utf-8")
    assert load_registry(configs.sources).sources["garden-b"].default_domain == ("garden",)
    writer_options(configs.settings())


def test_zone_can_be_given(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--zone", "open-air", "--yes") == 0
    assert "区：open-air，新区（你给的）" in capsys.readouterr().out
    assert load_registry(configs.sources).sources["kite-club-a"].default_domain == ("open-air",)
    identity = load_identity(replace(configs.settings(), caller="open-air"))
    assert identity.partitions == frozenset({"open-air", "general"})


def test_values_yaml_would_misread_are_quoted(configs: Configs) -> None:
    assert newbot._scalar("kite-club") == "kite-club" and newbot._scalar("no") == '"no"'
    assert newbot._scalar("45") == '"45"' and newbot._scalar("a: b") == '"a: b"'
    assert add(configs, "off-bot", "--bot", "Off", "--framework", "demo-chat", "--yes") == 0  # 区名 off：YAML 1.1 读成 false
    registry = load_registry(configs.sources)
    assert "off" in registry.domains and registry.sources["off-bot"].default_domain == ("off",)
    assert load_identity(replace(configs.settings(), caller="off")).partitions == frozenset({"off", "general"})


def test_crlf_files_stay_crlf(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    configs = write_configs(tmp_path, monkeypatch, data_dir, newline="\r\n")
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    for path in configs.files():
        raw = path.read_bytes()
        assert raw.count(b"\n") == raw.count(b"\r\n") and b"kite-club" in raw
    assert load_registry(configs.sources).sources["kite-club-a"].default_domain == ("kite-club",)


# ---------- 不写的 ----------


@pytest.mark.parametrize(("argv", "says"), [
    (["desk-bot", "--bot", "Desk Helper", "--framework", "demo-chat"], "已经登记了"),
    (["kite-club-a", "--bot", "园丁", "--framework", "demo-chat"], "拼不出区名"),
    (["kite-club-a", "--bot", "General", "--framework", "demo-chat"], "不放进 general"),
    (["kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--zone", "general"], "不放进 general"),
    (["kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--zone", "Bad_Zone"], "--zone 只能写"),
    (["Kite Club!", "--bot", "Kite Club", "--framework", "demo-chat"], "--source-id"),
    (["kite-club-a", "--framework", "demo-chat"], "--bot"),
    (["kite-club-a", "--bot", "Kite Club"], "--framework"),
])
def test_refusals_write_nothing(configs: Configs, capsys: pytest.CaptureFixture[str], argv: list[str], says: str) -> None:
    before = configs.snapshot()
    assert add(configs, *argv, "--yes") == 2
    assert says in capsys.readouterr().err
    assert configs.snapshot() == before and not list(configs.sources.parent.glob("*.bak-*"))


def test_an_unrecognised_layout_writes_none_of_the_files(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    block_style = LEXICON.replace('  - names: ["garden-a", "Garden Keeper", "Keeper"]  # 乙\n',
                                  "  - names:  # 乙\n      - garden-a\n      - Garden Keeper\n      - Keeper\n")
    configs = write_configs(tmp_path, monkeypatch, data_dir, lexicon=block_style)
    before = configs.snapshot()
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat") == 0
    said = capsys.readouterr().out
    assert "这一份认不出写法" in said and '照这样手动加：names 里加上 "garden-b"' in said  # 审阅 L6 (d)
    assert add(configs, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat", "--yes") == 2
    assert "一份都没写" in capsys.readouterr().err
    assert configs.snapshot() == before and not list(configs.sources.parent.glob("*.bak-*"))


def test_a_failed_read_back_touches_no_file(configs: Configs, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    before = configs.snapshot()

    def broken(*_: object) -> None:
        raise ConfigError("编的：读不通")

    monkeypatch.setattr(newbot, "_check_after", broken)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 2
    assert "编的：读不通" in capsys.readouterr().err
    assert configs.snapshot() == before  # 先在拷贝上读一遍：读不通就一份都不动（审阅 M5）
    assert not list(configs.sources.parent.glob("*.bak-*"))


def test_a_file_changed_after_the_draft_is_not_overwritten(configs: Configs) -> None:
    args = argparse.Namespace(stream="kite-club-a", bot="Kite Club", zone=None, source_id=None, framework="demo-chat",
                              note=None, convert_config=str(configs.convert), no_convert=False, yes=True, confirm=None)
    settings = configs.settings()
    draft = newbot.make_draft(args, settings)
    late = "\n".join(["  late:", "    env: prod", "    partitions: [business]", "    sensitive: []", ""])
    configs.access.write_text(ACCESS + late, encoding="utf-8")
    changed = configs.access.read_bytes()
    with pytest.raises(ConfigError, match="被改过"):
        newbot.apply_draft(draft, settings, "20310307-091500")
    assert configs.access.read_bytes() == changed and "kite-club-a" not in configs.sources.read_text(encoding="utf-8")


def test_a_lexicon_without_a_bot_list_gets_none(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    no_bots = "format: javmem-lexicon/2\naliases: []\n"
    configs = write_configs(tmp_path, monkeypatch, data_dir, lexicon=no_bots)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--yes") == 0
    assert "别名表没写 Bot 名单：不加" in capsys.readouterr().out
    assert configs.lexicon.read_text(encoding="utf-8") == no_bots
    writer_options(configs.settings())


# ---------- 机器读的输出（--json，D443：工作台“自动建格子”读） ----------


def add_json(configs: Configs, capsys: pytest.CaptureFixture[str], *argv: str, code: int = 0) -> dict[str, object]:
    """跑一回 sources add --json：退出码对上，标准输出整个就是一份 JSON（人看的那几行不打）。"""
    assert main(["sources", "add", *argv, "--json"]) == code
    found = json.loads(capsys.readouterr().out)
    assert isinstance(found, dict)
    return found


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_json_draft_says_the_stream_the_zone_the_identity_the_fingerprint_and_the_files(
        configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    newbot.note_pending(configs.data / "logs", "kite-club-a", framework="demo-chat", waiting=3, bot="Kite Club",
                        convert_config=str(configs.convert))
    before = configs.snapshot()
    assert add(configs, "kite-club-a") == 0  # 人看的那一份：照旧，指纹一样
    human = FINGERPRINT.search(capsys.readouterr().out)
    draft = add_json(configs, capsys, "kite-club-a", "--convert-config", str(configs.convert))
    assert human is not None and draft["fingerprint"] == human.group(1)
    assert draft["format"] == newbot.ADD_FORMAT and draft["written"] is False and draft["can_write"] is True
    assert (draft["stream"], draft["source_id"], draft["bot"], draft["framework"], draft["waiting"], draft["from_list"]) == (
        "kite-club-a", "kite-club-a", "Kite Club", "demo-chat", 3, True)
    assert (draft["zone"], draft["zone_new"]) == ("kite-club", True) and draft["zone_why"] == "照名字开的新区"
    assert draft["identity"] == {"name": "kite-club", "new": True, "env": "prod", "partitions": ["kite-club", "general"],
                                 "sensitive": [], "narrow": True}
    assert draft["warnings"] == [] and draft["missing"] == []
    files = draft["files"]
    assert isinstance(files, list)
    assert [(one["kind"], one["label"], one["path"]) for one in files] == [
        ("sources", "来源登记", str(configs.sources)), ("convert", "转换规则", str(configs.convert)),
        ("access", "身份", str(configs.access)), ("lexicon", "别名表", str(configs.lexicon))]
    assert all(one["auto"] is True and one["why_not"] is None and one["lines"] for one in files)
    assert all("backup" not in one and "on_disk" not in one for one in files)
    assert configs.snapshot() == before and not list(configs.sources.parent.glob("*.bak-*"))  # 只拟，什么都没写

    assert main(["sources", "add", "kite-club-a", "--yes", "--confirm", str(draft["fingerprint"]), "--json"]) == 0
    written = json.loads(capsys.readouterr().out)
    assert written["written"] is True and written["fingerprint"] == draft["fingerprint"]
    assert written["pending_dropped"] is True and newbot.read_pending(configs.data / "logs") == []
    for planned, done in zip(files, written["files"], strict=True):
        path = Path(done["path"])
        assert path.read_bytes() != before[path]
        assert done["sha256"] == planned["sha256"] == sha(path.read_bytes()) and done["on_disk"] is True  # 写完那一刻
        backup = Path(done["backup"])
        assert backup.parent == path.parent and backup.name.startswith(f"{path.name}.bak-")
        assert backup.read_bytes() == before[path]


def test_json_for_an_existing_zone_says_the_identity_is_not_added_and_lists_only_the_files_it_writes(
        configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    draft = add_json(configs, capsys, "garden-new", "--bot", "Garden", "--framework", "demo-chat", "--zone", "garden",
                     "--convert-config", str(configs.convert))
    assert (draft["zone"], draft["zone_new"], draft["zone_why"]) == ("garden", False, "你给的")
    assert draft["identity"] == {"name": "garden", "new": False, "env": "prod", "partitions": ["garden", "general"],
                                 "sensitive": [], "narrow": True}
    assert [one["kind"] for one in draft["files"]] == ["sources", "convert", "lexicon"]  # 身份已经有，不动


def test_json_draft_of_an_unrecognised_layout_has_no_hash_for_that_file(tmp_path: Path, data_dir: Path,
                                                                        monkeypatch: pytest.MonkeyPatch,
                                                                        capsys: pytest.CaptureFixture[str]) -> None:
    block_style = LEXICON.replace('  - names: ["garden-a", "Garden Keeper", "Keeper"]  # 乙\n',
                                  "  - names:  # 乙\n      - garden-a\n      - Garden Keeper\n      - Keeper\n")
    configs = write_configs(tmp_path, monkeypatch, data_dir, lexicon=block_style)
    draft = add_json(configs, capsys, "garden-b", "--bot", "Garden Keeper", "--framework", "demo-chat",
                     "--convert-config", str(configs.convert))
    assert draft["can_write"] is False
    lexicon = next(one for one in draft["files"] if one["kind"] == "lexicon")
    assert lexicon["auto"] is False and lexicon["sha256"] is None and lexicon["why_not"]
    assert lexicon["manual"] == ['names 里加上 "garden-b"']
    assert all(one["sha256"] and one["manual"] == [] for one in draft["files"] if one["kind"] != "lexicon")


def test_json_without_the_identity_config_says_what_is_missing(configs: Configs, monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("JAVMEM_ACCESS_FILE")
    draft = add_json(configs, capsys, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--no-convert")
    assert draft["identity"] is None and draft["missing"] == ["身份配置（JAVMEM_ACCESS_FILE）"]
    assert draft["can_write"] is False and [one["kind"] for one in draft["files"]] == ["sources", "lexicon"]


def test_json_refusals_print_nothing_on_stdout(configs: Configs, capsys: pytest.CaptureFixture[str]) -> None:
    before = configs.snapshot()
    assert main(["sources", "add", "desk-bot", "--bot", "Desk Helper", "--framework", "demo-chat", "--json"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "已经登记了" in said.err  # 出错照旧：标准错误里一句，退出码 2
    assert main(["sources", "add", "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--no-convert",
                 "--yes", "--confirm", "0000000000", "--json"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "指纹对不上" in said.err
    assert configs.snapshot() == before


# ---------- 单子 ----------


def test_the_pending_list(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    assert newbot.read_pending(logs) == []
    first = datetime(2031, 3, 7, 9, 15, tzinfo=SHANGHAI)
    newbot.note_pending(logs, "kite-club-a", framework="demo-chat", found_in="Q:/编的/打包", waiting=2, bot="Kite Club",
                        convert_config="Q:/编的/转换.yaml", now=first)
    newbot.note_pending(logs, "kite-club-a", waiting=5, now=first.replace(hour=18))  # 没给的照旧
    [entry] = newbot.read_pending(logs)
    assert entry == newbot.Pending(stream="kite-club-a", framework="demo-chat", found_in="Q:/编的/打包",
                                   first_seen="2031-03-07T09:15:00+08:00", last_seen="2031-03-07T18:15:00+08:00",
                                   waiting=5, bot="Kite Club", convert_config="Q:/编的/转换.yaml")
    newbot.note_pending(logs, "kite-club-a", now=first.replace(hour=19))  # waiting 没给也照旧（审阅 L4 (a)）
    assert newbot.read_pending(logs)[0].waiting == 5
    data = json.loads((logs / newbot.PENDING_FILE).read_text(encoding="utf-8"))
    assert data["format"] == "javmem-sources-pending/1" and len(data["streams"]) == 1
    assert newbot.drop_pending(logs, "kite-club-a") and newbot.read_pending(logs) == []
    assert not newbot.drop_pending(logs, "kite-club-a")
    (logs / newbot.PENDING_FILE).write_text("{坏的", encoding="utf-8")
    with pytest.raises(newbot.PendingUnreadable):
        newbot.read_pending(logs)
    newbot.note_pending(logs, "other-x", now=first)  # 读不了的从空的重记
    assert [entry.stream for entry in newbot.read_pending(logs)] == ["other-x"]
    for bad in ({"format": "别的"}, {"format": newbot.PENDING_FORMAT, "streams": [{"stream": ""}]},
                {"format": newbot.PENDING_FORMAT, "streams": [{"stream": "x", "waiting": -1}]}):
        (logs / newbot.PENDING_FILE).write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(newbot.PendingUnreadable):
            newbot.read_pending(logs)


def test_sources_pending_lists_the_unregistered_and_the_half_registered(configs: Configs,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    newbot.note_pending(configs.data / "logs", "kite-club-a", framework="demo-chat", waiting=4, bot="Kite Club")
    newbot.note_pending(configs.data / "logs", "desk-bot", framework="demo-chat")  # 登记了，小帮手却还说没有规则（审阅 M1）
    assert main(["sources", "pending"]) == 0
    said = capsys.readouterr().out
    assert "kite-club-a（demo-chat，攒了 4 个包" in said and "没登记的流 1 条" in said
    assert "desk-bot：登记了，可转换配置里还没有对得上它的规则" in said
    assert main(["sources", "pending", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [(item["stream"], item["registered"]) for item in listed] == [("kite-club-a", False), ("desk-bot", True)]


# ---------- 巡检 ----------


def test_patrol_reports_unregistered_streams(configs: Configs) -> None:
    logs = configs.data / "logs"
    newbot.note_pending(logs, "kite-club-a", framework="demo-chat", waiting=4, bot="Kite Club",
                        convert_config="Q:/编的/转换.yaml", now=datetime(2031, 3, 7, 9, 15, tzinfo=SHANGHAI))
    found = [item for item in patrol_report(configs.settings()).items if item.kind == "source_pending"]
    assert [item.source for item in found] == ["kite-club-a"]
    assert ("javmem sources add kite-club-a --bot 'Kite Club' --convert-config 'Q:/编的/转换.yaml'" in found[0].message
            and "攒了 4 个包" in found[0].message)
    assert found[0].stats == {"framework": "demo-chat", "first_seen": "2031-03-07T09:15:00+08:00",
                              "last_seen": "2031-03-07T09:15:00+08:00", "waiting": 4, "bot": "Kite Club",
                              "convert_config": "Q:/编的/转换.yaml"}
    assert found[0].ref is None  # 不能 --ack

    (logs / newbot.PENDING_FILE).write_text("{坏的", encoding="utf-8")
    [broken] = [item for item in patrol_report(configs.settings()).items if item.kind == "source_pending"]
    assert "读不了" in broken.message


def test_patrol_without_a_pending_list_says_nothing(configs: Configs) -> None:
    assert not [item for item in patrol_report(configs.settings()).items if item.kind == "source_pending"]


def test_a_broken_registry_skips_the_pending_check_too(configs: Configs) -> None:
    newbot.note_pending(configs.data / "logs", "kite-club-a", framework="demo-chat")
    configs.sources.write_text("[不合法", encoding="utf-8")
    report = patrol_report(configs.settings())
    assert not [item for item in report.items if item.kind == "source_pending"]
    [skipped] = [item for item in report.skipped if item.reason == "sources_unreadable"]
    assert skipped.skipped == ("inbox_stray", "inbox_unknown_dir", "inbox_stuck", "source_pending")
