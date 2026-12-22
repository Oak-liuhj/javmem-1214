"""新 Bot（javmem.application.operations.newbot）主会话核 m33 时复审出来的：每一条先在没修的代码上看它红，再修。

中等 A：新规则整包打的只取进这个区的规则整包打的（来源能带的只给新来源）；新 Bot 用的身份看不到新规则整包打的标记的，不拟。
低 B：--bot 写成已登记的来源编号时，加了 --same-as 那一条照走。
低 C：--same-as 只认正式库、对话的来源；身份不是正式库的，单独报 2（不归到“看得宽”）。
低 D：没给转换配置时照单子上记着的转换配置算“留好的区”，都没有的说没看规则；同名身份看得宽的空区不算留好的。
另外补 --same-as 没测到的三个分支：进好几个区、不在 Bot 名单里、进 general。

登记表、身份、别名表、转换配置、Bot 的名字都是编的。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from test_newbot import ACCESS, CONVERT, LEXICON, SOURCES, Configs, add, run_cli, write_configs

from javmem.application.intake.convert12 import load_convert_config
from javmem.application.operations import newbot
from javmem.domain.governance.access import load_identity, sees
from javmem.domain.intake.sources import load_registry
from javmem.domain.language.lexicon import load_lexicon


@pytest.fixture
def configs(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir)


def _lines(*parts: str) -> str:
    return "\n".join([*parts, ""])


# ---------- 中等 A：整包打的、能带的分开；身份要看得到新规则整包打的 ----------

# 区 orchard：来源 orchard-chat 能带 ripe-mark（包头标了才有），它的规则不整包打；身份 orchard 窄、不带标记
ORCHARD_SOURCES = SOURCES.replace("garden, general]", "garden, orchard, general]") + _lines(
    "  orchard-chat:", "    note: 编的果园 Bot", "    framework: demo-chat", "    env: prod", "    channel: chat",
    "    default_domain: [orchard]", "    may_carry: [ripe-mark]")
ORCHARD_ACCESS = ACCESS + _lines("  orchard:", "    env: prod", "    partitions: [orchard, general]", "    sensitive: []")
ORCHARD_LEXICON = LEXICON.replace("not_entities:", '  - names: ["orchard-chat", "Orchard Desk"]\nnot_entities:')
ORCHARD_CONVERT = CONVERT.replace("system_speaker:", _lines(
    "- match: ^orchard-chat-", "  source: orchard-chat", "  framework: demo-chat", "  domain:", "  - orchard",
    "  sensitive: []") + "system_speaker:")

# 区 vault：规则整包打 ledger-mark
VAULT_SOURCES = SOURCES.replace("garden, general]", "garden, vault, general]") + _lines(
    "  vault-a:", "    note: 编的保险柜", "    framework: demo-chat", "    env: prod", "    channel: chat",
    "    default_domain: [vault]", "    may_carry: [ledger-mark]")
VAULT_LEXICON = LEXICON.replace("not_entities:", '  - names: ["vault-a", "Vault Keeper"]\nnot_entities:')
VAULT_CONVERT = CONVERT.replace("system_speaker:", _lines(
    "- match: ^vault-a-", "  source: vault-a", "  framework: demo-chat", "  domain:", "  - vault",
    "  sensitive:", "  - ledger-mark") + "system_speaker:")


def _sees_own_rule(configs: Configs, source: str, caller: str) -> bool:
    registry = load_registry(configs.sources)
    rule = next(rule for rule in load_convert_config(configs.convert, registry).rules if rule.source == source)
    return sees(load_identity(replace(configs.settings(), caller=caller)), rule.domain, rule.sensitive)


def test_a_marks_a_source_may_carry_are_not_stamped_on_the_whole_packet(tmp_path: Path, data_dir: Path,
                                                                         monkeypatch: pytest.MonkeyPatch,
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=ORCHARD_SOURCES, access=ORCHARD_ACCESS,
                            lexicon=ORCHARD_LEXICON, convert=ORCHARD_CONVERT)
    assert add(configs, "orchard-b", "--bot", "Orchard Desk", "--framework", "other-pack", "--yes") == 0
    said = capsys.readouterr().out
    assert "这个区原来的规则不整包打敏感标记" in said
    assert "这个区原来的来源能带：ripe-mark" in said
    registry = load_registry(configs.sources)
    assert registry.sources["orchard-b"].may_carry == frozenset({"ripe-mark"})  # 能带的照给新来源
    assert load_convert_config(configs.convert, registry).rules[-1].sensitive == ()  # 不整包打
    assert _sees_own_rule(configs, "orchard-b", "orchard")  # 新 Bot 看得到它自己转出来的包


def test_a_a_new_identity_that_cannot_see_the_stamped_marks_is_refused(tmp_path: Path, data_dir: Path,
                                                                       monkeypatch: pytest.MonkeyPatch,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    access = ACCESS + _lines("  vault-reader:", "    env: prod", "    partitions: [vault, general]",
                             "    sensitive: [ledger-mark]")  # 看 vault 的身份名字和区名不一样
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=VAULT_SOURCES, access=access,
                            lexicon=VAULT_LEXICON, convert=VAULT_CONVERT)
    before = configs.snapshot()
    assert add(configs, "vault-b", "--bot", "Kite Club", "--framework", "other-pack", "--zone", "vault", "--yes") == 2
    err = capsys.readouterr().err
    assert "整包打 ledger-mark" in err and "新 Bot 用的身份 vault" in err and "它自己新平台的包也看不到" in err
    assert configs.snapshot() == before


def test_a_a_borrowed_identity_that_cannot_see_the_stamped_marks_is_refused(tmp_path: Path, data_dir: Path,
                                                                            monkeypatch: pytest.MonkeyPatch,
                                                                            capsys: pytest.CaptureFixture[str]) -> None:
    access = ACCESS + _lines("  vault:", "    env: prod", "    partitions: [vault, general]", "    sensitive: []")
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=VAULT_SOURCES, access=access,
                            lexicon=VAULT_LEXICON, convert=VAULT_CONVERT)
    before = configs.snapshot()
    assert add(configs, "vault-b", "--bot", "Vault Keeper", "--framework", "other-pack", "--yes") == 2
    err = capsys.readouterr().err
    assert "整包打 ledger-mark" in err and "新 Bot 用的身份 vault" in err
    assert configs.snapshot() == before


def test_a_without_a_new_rule_the_stamped_marks_do_not_matter(tmp_path: Path, data_dir: Path,
                                                              monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    """不用转的新格式包不加规则，整包打不打是打包方的事：身份窄也照登记，来源照能带。"""
    access = ACCESS + _lines("  vault:", "    env: prod", "    partitions: [vault, general]", "    sensitive: []")
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=VAULT_SOURCES, access=access,
                            lexicon=VAULT_LEXICON, convert=VAULT_CONVERT)
    assert run_cli(["sources", "add", "vault-b", "--bot", "Vault Keeper", "--framework", "other-pack", "--no-convert",
                    "--yes"]) == 0
    assert load_registry(configs.sources).sources["vault-b"].may_carry == frozenset({"ledger-mark"})


# ---------- 低 B：--bot 写成已登记的来源编号 ----------


def test_b_a_bot_named_by_its_source_id_goes_through_with_same_as(configs: Configs,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """照提示加了 --same-as、--bot 照写那个编号（单子上记的就是它）：照走，并进那一条。"""
    assert add(configs, "garden-b", "--bot", "garden-a", "--framework", "demo-chat") == 2
    assert "--same-as garden-a" in capsys.readouterr().err
    assert add(configs, "garden-b", "--bot", "garden-a", "--framework", "demo-chat", "--same-as", "garden-a", "--yes") == 0
    assert load_lexicon(configs.lexicon).bots[1].names[-1] == "garden-b"
    assert load_registry(configs.sources).sources["garden-b"].default_domain == ("garden",)


def test_b_a_source_id_name_with_another_same_as_is_refused(configs: Configs,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    before = configs.snapshot()
    assert add(configs, "garden-b", "--bot", "garden-a", "--framework", "demo-chat", "--same-as", "desk-bot", "--yes") == 2
    err = capsys.readouterr().err
    assert "和 --same-as 写的 desk-bot 对不上" in err and "--bot 写这个 Bot 叫什么" in err
    assert configs.snapshot() == before


# ---------- 低 C：--same-as 只认正式库、对话的来源；身份不是正式库的单独报 ----------

LAB_SOURCES = SOURCES.replace("garden, general]", "garden, lab, general]") + _lines(
    "  lab-a:", "    note: 编的实验台", "    framework: demo-chat", "    env: test", "    channel: chat",
    "    default_domain: [lab]", "    may_carry: []")
LAB_ACCESS = ACCESS + _lines("  lab:", "    env: test", "    partitions: [lab, general]", "    sensitive: []")
LAB_LEXICON = LEXICON.replace("not_entities:", '  - names: ["lab-a", "Lab Bench"]\nnot_entities:')


def _lab(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir, sources=LAB_SOURCES, access=LAB_ACCESS, lexicon=LAB_LEXICON)


def test_c_same_as_wants_a_prod_chat_source(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    configs = _lab(tmp_path, data_dir, monkeypatch)
    before = configs.snapshot()
    assert run_cli(["sources", "add", "lab-b", "--bot", "Lab Bench", "--framework", "demo-chat", "--no-convert",
                    "--same-as", "lab-a", "--yes"]) == 2
    err = capsys.readouterr().err
    assert "--same-as 要写一条正式库、对话的来源" in err and "lab-a 是 test 库" in err
    assert configs.snapshot() == before


def test_c_an_identity_of_another_library_is_its_own_refusal(tmp_path: Path, data_dir: Path,
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    configs = _lab(tmp_path, data_dir, monkeypatch)
    assert run_cli(["sources", "add", "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--no-convert",
                    "--zone", "lab"]) == 2
    err = capsys.readouterr().err
    assert "身份 lab 是 test 库的" in err and "看得宽" not in err and "--same-as" not in err


# ---------- 低 D：没给转换配置时“留好的区”多算；看得宽的空区不算留好的 ----------

# 区 pantry 有同名的窄身份，登记表里没有来源进它，可转换配置里有一条规则把 desk-bot 的包放进去
PANTRY_SOURCES = SOURCES.replace("garden, general]", "garden, pantry, general]")
PANTRY_ACCESS = ACCESS + _lines("  pantry:", "    env: prod", "    partitions: [pantry, general]", "    sensitive: []")
PANTRY_CONVERT = CONVERT.replace("system_speaker:", _lines(
    "- match: ^pantry-old-", "  source: desk-bot", "  framework: demo-chat", "  domain:", "  - pantry",
    "  sensitive: []") + "system_speaker:")


def _pantry(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Configs:
    return write_configs(tmp_path, monkeypatch, data_dir, sources=PANTRY_SOURCES, access=PANTRY_ACCESS,
                         convert=PANTRY_CONVERT)


def test_d_without_any_convert_config_the_reserved_list_says_rules_were_not_read(
        tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    configs = _pantry(tmp_path, data_dir, monkeypatch)
    assert run_cli(["sources", "add", "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat",
                    "--no-convert"]) == 2
    err = capsys.readouterr().err
    assert "留好的区（有同名的身份、还没有来源）：pantry" in err and "没看转换规则" in err


def test_d_the_convert_config_on_the_pending_list_is_read_even_without_a_new_rule(
        tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    configs = _pantry(tmp_path, data_dir, monkeypatch)
    newbot.note_pending(configs.data / "logs", "kite-club-a", framework="demo-chat", bot="Kite Club",
                        convert_config=str(configs.convert))
    assert run_cli(["sources", "add", "kite-club-a", "--no-convert"]) == 0  # pantry 有规则往里放包，不算留好的
    assert "区：kite-club，新区（照名字开的新区）" in capsys.readouterr().out
    assert run_cli(["sources", "add", "kite-club-a", "--no-convert", "--zone", "pantry"]) == 0
    said = capsys.readouterr().out
    assert "转换规则里进这个区的：desk-bot" in said and "这个区原来的规则不整包打敏感标记（这一回不加规则）" in said


def test_d_an_empty_zone_whose_identity_sees_more_is_not_reserved(tmp_path: Path, data_dir: Path,
                                                                  monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    sources = SOURCES.replace("garden, general]", "garden, atrium, general]")
    access = ACCESS + _lines("  atrium:", "    env: prod", '    partitions: "*"', "    sensitive: []")
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=sources, access=access)
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat") == 0
    assert "区：kite-club，新区（照名字开的新区）" in capsys.readouterr().out
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--zone", "atrium") == 2
    assert "这个区里还没有登记过的来源，借不了" in capsys.readouterr().err  # 看得宽的身份照旧不借


# ---------- --same-as 没测到的三个分支（复审“没测到的”） ----------


def _source(name: str, zones: str) -> str:
    return _lines(f"  {name}:", "    note: 编的", "    framework: demo-chat", "    env: prod", "    channel: chat",
                  f"    default_domain: [{zones}]", "    may_carry: []")


@pytest.mark.parametrize(("extra_source", "extra_bot", "same_as", "says"), [
    (_source("twin-a", "garden, business"), '  - names: ["twin-a"]\n', "twin-a", "进的不止一个区"),
    (_source("stray-a", "garden"), "", "stray-a", "不在别名表的 Bot 名单里"),
    (_source("shared-feed", "general"), '  - names: ["shared-feed"]\n', "shared-feed", "不放进 general"),
])
def test_same_as_refuses_what_it_cannot_follow(tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str], extra_source: str, extra_bot: str,
                                               same_as: str, says: str) -> None:
    lexicon = LEXICON.replace("not_entities:", extra_bot + "not_entities:")
    configs = write_configs(tmp_path, monkeypatch, data_dir, sources=SOURCES + extra_source, lexicon=lexicon)
    before = configs.snapshot()
    assert add(configs, "kite-club-a", "--bot", "Kite Club", "--framework", "demo-chat", "--same-as", same_as,
               "--yes") == 2
    assert says in capsys.readouterr().err and configs.snapshot() == before
