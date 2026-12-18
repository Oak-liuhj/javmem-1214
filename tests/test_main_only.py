"""只装正式库那份也照常跑（D314 ③，H3.23 减肥）：正式库只把 app\\src 放进路径（ops/prod-bin/release.py），以后搬出去的那一份
（离线工具、正式库没用上的几样）它不装。所以下面这几样任何时候都要成立，搬的时候每一块都靠它们拦：

- src 底下每个模块单独 import 都行（哪个模块顶上 import 了搬走的东西，这里就红）；
- loop 封存的检索工具 d187_search 只给候选代码的 src、不处理 .pth：它 import 的那几个模块，连同顶上 import 的一整串，都只从 src 来；
- 每条命令 `--help` 都起得来；搬进额外那一份的那几条是占位，说“没装”、退出码 2；
- 一个只有对话包的测试库上走一整圈：一轮（收件、假模型抽取、写账）、巡检、查原文、备份、恢复核对、撤回、彻底删除。

子进程用 -S：不处理 site-packages 里的 .pth（开发用的 .venv 里有指着主检出 src 的那一个），PYTHONPATH 只给这份 src 和
site-packages（第三方的包从那儿来，和 d187_search 一样）。走一整圈的那两条拿 src 的一份拷贝跑（旁边没有 extra/）：一轮的几步是
它再起的子进程，不带 -S、会处理 .pth，开发机的 .venv 装了标记，拿工作区的 src 跑，子进程就接上了工作区旁边那一半。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World, build_mail_packet, mail_header_block
from test_entities_card import card_world  # noqa: F401  card_world 是 fixture
from test_m29_recheck_schedule import TWO, _command
from test_schedule import FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401  fixture
from test_write import day_packet

SRC = Path(__file__).resolve().parents[1] / "src"
SITE = sysconfig.get_paths()["purelib"]
# loop 的 d187_search（放在仓库外的测试数据目录里，封存的）和它借的 j215_*.py 用到的模块：路径和用法都不能变
LOOP_SEARCH = ["javmem.graph.search", "javmem.config", "javmem.embedding", "javmem.graph.neo", "javmem.graph.config",
               "javmem.query.graphhook", "javmem.query.tools", "javmem.access", "javmem.llm", "javmem.usage"]

IMPORTS = r"""
import importlib, json, os, sys
src, names = os.path.abspath(sys.argv[1]), json.loads(sys.argv[2])
bad = {}
for name in names:
    try:
        importlib.import_module(name)
    except Exception as error:  # noqa: BLE001 - 要的就是哪个起不来、为什么
        bad[name] = f"{type(error).__name__}: {error}"
import javmem
outside = sorted(name for name, module in list(sys.modules.items())
                 if name.split(".")[0] == "javmem" and getattr(module, "__file__", None)
                 and not os.path.abspath(module.__file__).startswith(src + os.sep))
print(json.dumps({"bad": bad, "outside": outside, "extra": getattr(javmem, "EXTRA", None)}, ensure_ascii=False))
"""

COMMANDS = r"""
import contextlib, io, json
from javmem.cli import EXTRA_COMMANDS, build_parser, main
parser = build_parser()
names = sorted(next(action for action in parser._actions if action.dest == "command").choices)
bad = {}
for name in names:
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = main([name, "--help"])
    except SystemExit as stop:
        code = stop.code
    except Exception as error:  # noqa: BLE001
        code = f"{type(error).__name__}: {error}"
    if code not in (0, None):
        bad[name] = code
print(json.dumps({"names": names, "bad": bad, "extra": sorted(EXTRA_COMMANDS)}, ensure_ascii=False))
"""


NO_SCORING = r"""
import json, sys
from pathlib import Path
import javmem.query.service  # 常驻查询程序
import javmem.backup as backup
from javmem.query import qalog
work = Path(sys.argv[1])
(work / "logs").mkdir()
qalog._check_place(work, "logs/query-log.jsonl")
backup._repo_check(work / "stage", "暂存")
import javmem
print(json.dumps({"loaded": sorted(name for name in sys.modules if name.split(".")[:2] == ["javmem", "scoring"]),
                  "extra": javmem.EXTRA is not None}))
"""


def only_src_env(src: Path = SRC, **extra: str) -> dict[str, str]:
    """子进程的环境：照这个测试现在的（conftest、world 设的 JAVMEM_* 都在），PYTHONPATH 只给这份 src 和 site-packages。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
    env.update(PYTHONPATH=os.pathsep.join([str(src), SITE]), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", **extra)
    return env


def run_only_src(*args: str, src: Path = SRC, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-S", "-X", "utf8", *args], env=only_src_env(src, **extra), cwd=str(src.parent),
                          capture_output=True, encoding="utf-8", errors="replace", check=False)


def javmem(*args: str, src: Path = SRC, **extra: str) -> subprocess.CompletedProcess[str]:
    return run_only_src("-m", "javmem", *args, src=src, **extra)


@pytest.fixture(scope="module")
def bare(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., subprocess.CompletedProcess[str]]:
    """拿只有 src、旁边没有 extra/ 的一份代码跑 javmem（正式库只用 app\\src，也不装标记）：一轮再起的子进程处理 .pth、找得到
    开发机装的标记，可旁边没有那一半，照样接不上。"""
    code = tmp_path_factory.mktemp("code")
    shutil.copytree(SRC, code / "src", ignore=shutil.ignore_patterns("__pycache__"))

    def run(*args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return javmem(*args, src=code / "src", **extra)

    return run


def src_modules() -> list[str]:
    found = []
    for path in sorted((SRC / "javmem").rglob("*.py")):
        parts = list(path.relative_to(SRC).with_suffix("").parts)
        if parts[-1] == "__main__":  # import 它就是跑命令
            continue
        found.append(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return found


def probe(names: list[str]) -> dict[str, object]:
    done = run_only_src("-c", IMPORTS, str(SRC), json.dumps(names))
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_every_module_imports_with_only_src() -> None:
    names = src_modules()
    assert len(names) > 100 and "javmem.cli" in names  # 找对了目录
    found = probe(names)
    assert found["bad"] == {}
    assert found["outside"] == []
    assert found["extra"] is None  # 没接上别的什么


@pytest.mark.parametrize("both", [False, True])
def test_checking_the_repo_does_not_load_the_scoring_package(tmp_path: Path, both: bool) -> None:
    """减肥块 1 审阅低 2：问答日志每记一条都核一遍“不在仓库里”（qalog._check_place），备份核暂存、输出也是（backup._repo_check）。
    原来两处都在函数里从 javmem.scoring.run 拿 inside_repo：常驻程序记第一条就把打分那一家（十个模块）载进来。现在都在模块开头
    从 javmem.config 拿。打分搬进了额外那一份（块 6）：只装 src 的，走到这里再 import 它就炸；两半都装的（开发机），也不许载。"""
    env = only_src_env()
    if both:
        env["PYTHONPATH"] = os.pathsep.join([str(SRC), str(SRC.parent / "extra" / "src"), SITE])
    done = subprocess.run([sys.executable, "-S", "-X", "utf8", "-c", NO_SCORING, str(tmp_path)], env=env, cwd=str(SRC.parent),
                          capture_output=True, encoding="utf-8", errors="replace", check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {"loaded": [], "extra": both}


# 主包里提到额外那一份的模块，全在这张单子上（文件 → 模块）。都是有意留的口子：用到才 import，没装的就说没装、绕过去，或者只给类型
# 检查看。要加一处，先想好只装主包时怎么办，再写进来；拿掉了就从这里删
EXTRA_DOORS: dict[str, set[str]] = {
    "javmem/backup.py": {"javmem.side.store", "javmem.side.sweep", "javmem.side.witness"},  # 恢复核对：接上了才扫支线
    "javmem/cli.py": {"javmem.extra_commands", "javmem.pipeline.prer"},  # 挂命令：接上了才挂；prer 只在选了那两版提示词时
    "javmem/pipeline/batch.py": {"javmem.pipeline.quotes"},
    "javmem/pipeline/extract.py": {"javmem.pipeline.prer"},
    "javmem/pipeline/normalize.py": {"javmem.pipeline.normalize_mail"},
    "javmem/pipeline/precheck.py": {"javmem.pipeline.precheck_run"},
    "javmem/pipeline/recheck.py": {"javmem.pipeline.recheck_run"},
    "javmem/pipeline/window.py": {"javmem.pipeline.window_mail"},
    "javmem/samecheck.py": {"javmem.samecheck_run"},
    "javmem/schedule/cli.py": {"javmem.schedule.cron", "javmem.schedule.moved"},
    "javmem/versions.py": {"javmem.pipeline.prer"},
    "javmem/withdraw.py": {"javmem.side", "javmem.side.hook"},
}


def half_modules(base: Path) -> set[str]:
    """一半里有哪些模块（包写成包名）。"""
    found = set()
    for path in (base / "javmem").rglob("*.py"):
        parts = path.relative_to(base).with_suffix("").parts
        found.add(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return found


def extra_mentions() -> dict[str, set[str]]:
    """src/javmem 每个文件、每一层（连函数里的、只给类型检查看的）的 import，连同 import_module("javmem.…") 那样写成字的，
    指到只在额外那一份里有的模块的。"""
    main, extra = half_modules(SRC), half_modules(SRC.parent / "extra" / "src")
    assert len(main) > 100 and len(extra) > 50 and not main & extra  # 找对了目录，两半没有同名的
    found: dict[str, set[str]] = {}
    for path in sorted((SRC / "javmem").rglob("*.py")):
        file = path.relative_to(SRC).as_posix()
        module = ".".join(path.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__")
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = ".".join(package.split(".")[:len(package.split(".")) - node.level + 1]) if node.level else ""
                source = ".".join(one for one in (base, node.module) if one)
                names = [source, *(f"{source}.{alias.name}" for alias in node.names)]
            elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and re.fullmatch(r"javmem(\.[A-Za-z_]\w*)+", node.value)):
                names = [node.value]
            else:
                continue
            for name in names:
                while name and name not in main | extra:
                    name = name.rpartition(".")[0]
                if name in extra:
                    found.setdefault(file, set()).add(name)
    return found


def test_the_main_package_reaches_the_extra_half_only_through_the_listed_doors() -> None:
    """只装主包的地方（正式库）没有额外那一份：主包里哪一处没想好就 import 它，走到那里才炸（常驻查询起不来、查询回 500），
    上面“每个模块单独 import”和跑一圈都不一定走得到。这里静态地扫：和单子一处不差，多了少了都红。"""
    assert extra_mentions() == EXTRA_DOORS


def test_the_loop_search_tool_only_needs_src() -> None:
    found = probe(LOOP_SEARCH)
    assert found["bad"] == {}
    assert found["outside"] == []


def test_every_command_starts_with_only_src() -> None:
    done = run_only_src("-c", COMMANDS)
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert {"cycle", "patrol", "backup", "restore-check", "query", "serve", "withdraw", "purge"} <= set(found["names"])
    assert found["bad"] == {name: 2 for name in found["extra"]}  # 额外那一份的占位：说没装


def test_a_chat_only_round_runs_with_only_src(world: World, tmp_path: Path,
                                              bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    world.drop("inbox/desk-bot", day_packet("2031-03-02", "我：模拟仓库的灯泡换成了绿色。", "desk-bot：记下了。"))
    world.drop("inbox/desk-bot", day_packet("2031-03-03", "我：蓝色试管第四排清点完毕。"))
    packet = "2031-03-02_2330_desk-bot"
    summary = tmp_path / "round.json"
    done = bare("cycle", "--library", "prod", "--budget", "300000", "--fake", "--summary", str(summary),
                  JAVMEM_GRAPH_SYNC="off")
    assert done.returncode == 0, done.stdout + done.stderr
    found = json.loads(summary.read_text(encoding="utf-8"))
    assert found["received"] == 2
    assert [stage["stage"] for stage in found["stages"]] == ["intake", "extract", "write"]
    assert all(stage["exit"] == 0 for stage in found["stages"])

    patrol = bare("patrol", "--json")
    assert patrol.returncode in (0, 1), patrol.stdout + patrol.stderr  # 1 是有要看的（这本账没接图、没备份过）
    json.loads(patrol.stdout)

    raw = bare("query", "raw_search", json.dumps({"query": "灯泡"}, ensure_ascii=False), JAVMEM_CALLER="desk-bot")
    assert raw.returncode == 0, raw.stdout + raw.stderr
    assert packet in raw.stdout

    staging = tmp_path / "staging"
    backup = bare("backup", "--to", str(staging))
    assert backup.returncode == 0, backup.stdout + backup.stderr
    check = bare("restore-check", "--from", str(staging), "--to", str(tmp_path / "restored"))
    assert check.returncode == 0, check.stdout + check.stderr

    withdraw = bare("withdraw", "--library", "prod", "--packet", packet)
    assert withdraw.returncode == 0, withdraw.stdout + withdraw.stderr
    purge = bare("purge", "--library", "prod", "--packet", packet, "--yes")
    assert purge.returncode == 0, purge.stdout + purge.stderr
    again = bare("query", "raw_search", json.dumps({"query": "灯泡"}, ensure_ascii=False), JAVMEM_CALLER="desk-bot")
    assert again.returncode == 0, again.stdout + again.stderr
    assert packet not in again.stdout


# ---------- 减肥块 2：邮件那一半在额外那一份里 ----------

MAIL = "2031-03-03_1800_mail-sales-a"


def mail_packet(*lines: str, revision: int = 1) -> str:
    """一个编的邮件包。正式库没有邮件包；万一来了一个，就是这个样子。lines 是正文再多的几行，revision 是第几版。"""
    header = mail_header_block(message_id='"<keys-2031@example.org>"', thread_id='"<keys-2031@example.org>"',
                               date="2031-03-03T09:12:00+08:00", subject='"备用钥匙"')
    body = "".join(f"  {line}\n" for line in ("备用钥匙放在前台第二个抽屉。", *lines))
    sections = f"## 原话 · 邮件 · 2031-03-03 09:12\n\n{header}\n{body}"
    return build_mail_packet(sections=sections, packet_id=MAIL, created_at="2031-03-03T18:00:00+08:00",
                             covers_from="2031-03-02T18:00:00+08:00", covers_to="2031-03-03T18:00:00+08:00",
                             **({"revision": revision} if revision != 1 else {}))


def test_a_mail_packet_is_left_out_with_only_src(world: World, tmp_path: Path,
                                                  bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """只装正式库那份，收件箱里来了一个邮件包：收件照收；抽的时候只它一个记成没用上，一轮报“要看”（退出码 1）、不停，
    对话包照抽照写；按句撤回这个邮件包里的一句先拒（退出码 1，什么都不动），整包撤回照旧。"""
    chat = "2031-03-02_2330_desk-bot"
    world.drop("inbox/desk-bot", day_packet("2031-03-02", "我：模拟仓库的灯泡换成了绿色。"))
    world.drop("inbox/mail-sales-a", mail_packet())
    summary = tmp_path / "round.json"
    done = bare("cycle", "--library", "prod", "--budget", "300000", "--fake", "--summary", str(summary),
                  JAVMEM_GRAPH_SYNC="off")
    assert done.returncode == 1, done.stdout + done.stderr  # 要看，不是停下
    assert f"没用上 {MAIL}：是邮件包，这台没装邮件那一半（额外那一份）" in done.stdout
    found = json.loads(summary.read_text(encoding="utf-8"))
    assert found["received"] == 2
    assert [stage["stage"] for stage in found["stages"]] == ["intake", "extract", "write"]
    assert world.packet_row(chat)["extraction"] == "done"
    assert world.packet_row(MAIL)["extraction"] == "queued"  # 留着排队：装了那一半的环境里照常抽

    [sentence] = [row[0] for row in world.rows(
        "SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%第二个抽屉%'", MAIL)]
    # 按句撤回邮件包里的一句（审阅减肥块 2 中 2）：只装 src 找不了复述、引用，先拒，退出码 1，账本一句没动
    withdraw = bare("withdraw", "--library", "prod", "--sentence", sentence, JAVMEM_GRAPH_SYNC="off")
    assert withdraw.returncode == 1, withdraw.stdout + withdraw.stderr
    assert f"点名的句子在邮件包里（{MAIL}），这台没装邮件那一半" in withdraw.stderr
    assert "整包撤回（--packet），或者到两半都装的地方撤" in withdraw.stderr
    assert world.rows("SELECT count(*) FROM raw_sentences WHERE withdrawn_at IS NOT NULL")[0][0] == 0
    assert world.rows("SELECT count(*) FROM withdrawn_sentences")[0][0] == 0
    # 整包撤回照旧
    whole = bare("withdraw", "--library", "prod", "--packet", MAIL, JAVMEM_GRAPH_SYNC="off")
    assert whole.returncode == 0, whole.stdout + whole.stderr
    assert world.packet_row(MAIL)["withdrawn_at"] is not None


def test_the_two_relation_prompts_are_not_installed_with_only_src(
        world: World, bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """放进账本里的现有关系那两版（l3-v22、v23）在额外那一份里：只装正式库那份时选了它们报“这台没装”、退出码 2、什么都不动；
    版本基准只少 3 行（规则的 pre_r，提示词的 l3:l3-v22、l3:l3-v23），别的一字不差；两半都装的地方（这个进程）一行不少。"""
    from javmem import versions

    chosen = bare("extract", "--library", "prod", "--dry-run", JAVMEM_L3_PROMPT="l3-v22")
    assert chosen.returncode == 2, chosen.stdout + chosen.stderr
    assert "l3-v22 在额外那一份里（放进账本里的现有关系那两版），这台没装" in chosen.stderr

    found = bare("versions", "--no-probe", "--json")
    assert found.returncode == 0, found.stdout + found.stderr
    alone = json.loads(found.stdout)
    rules, prompts = versions.rules(), versions.prompts()
    assert {key: value for key, value in rules.items() if key != "pre_r"} == alone["rules"] and "pre_r" in rules
    relation = {"l3:l3-v22", "l3:l3-v23"}
    assert {key: value for key, value in prompts.items() if key not in relation} == alone["prompts"]
    assert relation <= set(prompts)


# ---------- 减肥块 3：三个没开的开关在额外那一份里 ----------


def test_the_model_recheck_is_not_installed_with_only_src(
        world: World, bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """模型复核（--recheck）调模型的那一半在额外那一份里：只装正式库那份时，一轮、抽取、写账加了 --recheck 都说没装、退出码 2，
    什么都没动（一轮在收件以前就停下：收件箱里的包原样留着）。"""
    from javmem.pipeline.recheck import NOT_INSTALLED

    waiting = world.drop("inbox/desk-bot", day_packet("2031-03-02", "我：模拟仓库的灯泡换成了绿色。"))
    for args in (("cycle", "--library", "prod", "--budget", "300000", "--fake", "--recheck"),
                 ("extract", "--library", "prod", "--fake", "--recheck"),
                 ("write", "--library", "prod", "--fake", "--fake-embeddings", "--recheck")):
        done = bare(*args, JAVMEM_GRAPH_SYNC="off")
        assert done.returncode == 2, (args, done.stdout + done.stderr)
        assert NOT_INSTALLED in done.stderr, args
    assert waiting.is_file()  # 没收件
    assert world.rows("SELECT count(*) FROM packets")[0][0] == 0


def test_the_fact_precheck_is_not_installed_with_only_src(
        world: World, bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """进图前检查（JAVMEM_PRECHECK=on）判事实的那一半在额外那一份里：只装正式库那份时，一轮、抽取、核对、写账都说没装、
    退出码 2，什么都没动（一轮在收件以前就停下）。"""
    from javmem.pipeline.precheck import NOT_INSTALLED

    from javmem.pipeline.store import ResultStore

    ResultStore(world.data / "l3").close()  # 写账先看结果库在不在：给它一个空的，好走到问进图前检查那一步
    waiting = world.drop("inbox/desk-bot", day_packet("2031-03-02", "我：模拟仓库的灯泡换成了绿色。"))
    switched = {"JAVMEM_PRECHECK": "on", "JAVMEM_JUDGE_MODE": "local", "JAVMEM_GRAPH_SYNC": "off"}
    for args in (("cycle", "--library", "prod", "--budget", "300000", "--fake"),
                 ("extract", "--library", "prod", "--fake"),
                 ("verify", "--library", "prod", "--fake"),
                 ("write", "--library", "prod", "--fake", "--fake-embeddings")):
        done = bare(*args, **switched)
        assert done.returncode == 2, (args, done.stdout + done.stderr)
        assert NOT_INSTALLED in done.stderr, args
    assert waiting.is_file()  # 没收件
    assert world.rows("SELECT count(*) FROM packets")[0][0] == 0


def test_the_merge_card_says_the_model_half_is_not_installed_with_only_src(
        card_world: tuple[World, Path], bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """合并卡片上模型的看法（送什么、调模型）在额外那一份里：只装正式库那份时 entities --show 不带 --no-model，卡片照出，
    模型那一行写“没调模型（这里没装）”，退出码 0，不调模型、不记账。"""
    from test_entities_card import the_proposal

    world, path = card_world
    conn, proposal = the_proposal(world, path)
    conn.close()
    done = bare("entities", "--library", "prod", "--show", proposal.proposal_id, "--fake")
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"合并提议 {proposal.proposal_id}" in done.stdout
    assert "模型的看法（只当参考，不算数）：没调模型（这里没装）" in done.stdout


def test_a_new_revision_of_a_mail_packet_with_a_withdrawn_sentence_is_received_with_only_src(
        world: World, bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """审阅减肥块 2 中 1：两半都装的地方收了邮件包、单句撤回过；只装 src 时来了第 2 版。收件照收：第 2 版成了现行，
    它指着的归档文件就是第 2 版，第 1 版留档，没有登记一半的，再收一轮不卡；找复述、引用那一步做不了，记一条巡检警告。
    再按句撤回第 2 版里的一句：只装 src 先拒，退出码 1，账本一句没动。"""
    from javmem.cli import main as joined_main
    from javmem.packet import parse_packet

    world.drop("inbox/mail-sales-a", mail_packet())
    world.intake()  # 两半都装（这个测试进程）
    [first] = [row[0] for row in world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%第二个抽屉%'", MAIL)]
    assert joined_main(["withdraw", "--library", "prod", "--sentence", first]) == 0

    # 第 2 版多一句新话，再带一段 Outlook 那样不带 > 的旧信，里面引着撤回的那句（句号没了）：只有找复述、引用那一步认得出它
    outlook = ["钥匙柜的密码改成了六位数。", "", "-----Original Message-----", "From: Tran Mai <tran.mai@example.org>",
               "Sent: 2031-03-02 09:00", "Subject: 备用钥匙", "", "备用钥匙放在前台第二个抽屉"]
    world.drop("inbox/mail-sales-a", mail_packet(*outlook, revision=2))
    received = bare("intake")
    assert received.returncode == 0, received.stdout + received.stderr
    again = bare("intake")  # 不卡：没有登记一半等着下次接着做的
    assert again.returncode == 0, again.stdout + again.stderr

    current = world.packet_row(MAIL, revision=2)
    assert current["state"] == "current"
    assert world.packet_row(MAIL, revision=1)["state"] == "superseded"
    assert world.rows("SELECT count(*) FROM packets WHERE state = 'registered'")[0][0] == 0
    archived = world.data / current["archive_path"]
    assert parse_packet(archived.read_bytes(), filename=archived.name).content_hash == current["content_hash"]
    kept = world.data / world.packet_row(MAIL, revision=1)["archive_path"]
    assert kept.is_file() and kept != archived
    # 撤回过的那一句在第 2 版里照指纹标上了
    assert world.rows("SELECT withdrawn_at FROM raw_sentences WHERE packet_id = ? AND revision = 2 AND text LIKE '%第二个抽屉%'",
                      MAIL)[0][0] is not None
    patrol = json.loads(bare("patrol", "--json").stdout)  # 一行一条提醒的列表
    kinds = {(item["kind"], item.get("packet_id")) for item in patrol}
    assert ("followers_unmarked", MAIL) in kinds
    assert not {kind for kind, _ in kinds} & {"registration_stuck", "archive_orphan", "index_failed", "archive_missing"}

    quoted = "SELECT withdrawn_at FROM raw_sentences WHERE packet_id = ? AND revision = 2 AND text = '备用钥匙放在前台第二个抽屉'"
    assert world.rows(quoted, MAIL)[0][0] is None  # 引着撤回那句的旧信那一行：没标上，巡检提醒着

    [second] = [row[0] for row in world.rows("SELECT sentence_id FROM raw_sentences WHERE packet_id = ? AND text LIKE '%六位数%'", MAIL)]
    before = world.rows("SELECT count(*) FROM raw_sentences WHERE withdrawn_at IS NOT NULL")[0][0]
    refused = bare("withdraw", "--library", "prod", "--sentence", second, JAVMEM_GRAPH_SYNC="off")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "这台没装邮件那一半" in refused.stderr
    # 导撤回记录也一样先拒（审阅减肥块 3 低 3）：两半都装的地方导出来的记录里有这个邮件包的单句
    records = world.data.parent / "records.json"
    assert joined_main(["withdraw", "--library", "prod", "--export", str(records)]) == 0
    imported = bare("withdraw", "--library", "prod", "--import", str(records), JAVMEM_GRAPH_SYNC="off")
    assert imported.returncode == 1, imported.stdout + imported.stderr
    assert f"撤回记录里有邮件包里的单句（{MAIL}），这台没装邮件那一半" in imported.stderr
    # message_id 空的（迁移 0011 以前撤的）、没有这一栏的（更老的导出）也照包号挡（审阅减肥块 4 低 4）
    exported = json.loads(records.read_text(encoding="utf-8"))
    for how in ("blank", "missing"):
        for item in exported["sentences"]:
            if how == "blank":
                item["message_id"] = ""
            else:
                item.pop("message_id", None)
        records.write_text(json.dumps(exported, ensure_ascii=False), encoding="utf-8")
        imported = bare("withdraw", "--library", "prod", "--import", str(records), JAVMEM_GRAPH_SYNC="off")
        assert imported.returncode == 1, (how, imported.stdout + imported.stderr)
        assert f"撤回记录里有邮件包里的单句（{MAIL}），这台没装邮件那一半" in imported.stderr, how
    assert world.rows("SELECT count(*) FROM raw_sentences WHERE withdrawn_at IS NOT NULL")[0][0] == before

    # 归档读不了的那一回没找成：警告留着、那一行照旧没标；放回来再撤一回才补上、才关（审阅减肥块 4 低 1）
    unmarked = "SELECT count(*) FROM patrol_warnings WHERE kind = 'followers_unmarked' AND resolved_at IS NULL"
    aside = archived.with_name(archived.name + ".aside")
    archived.rename(aside)
    assert joined_main(["withdraw", "--library", "prod"]) == 0
    assert world.rows(quoted, MAIL)[0][0] is None
    assert world.rows(unmarked)[0][0] == 1
    aside.rename(archived)

    # 两半都装的地方随便撤回一回（不写目标）就补上（审阅减肥块 3 低 2）：旧信那一行标上撤回，警告关了
    assert joined_main(["withdraw", "--library", "prod"]) == 0
    assert world.rows(quoted, MAIL)[0][0] is not None
    assert world.rows(unmarked)[0][0] == 0



def test_withdrawing_a_fact_with_evidence_in_a_mail_packet_is_refused_with_only_src(
        world: World, bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """审阅减肥块 3 低 4：按事实撤回，证据在邮件包里，只装 src 时和按句一样先拒：退出码 1，账本一句没动。"""
    from test_write import l3_fact, write

    def keys_extract(window):  # noqa: ANN001, ANN202 - 证据是邮件里那句话的一条事实
        return {"entities": [], "facts": [l3_fact(window, "备用钥匙放在前台第二个抽屉", "备用钥匙放在前台第二个抽屉")]}

    world.drop("inbox/mail-sales-a", mail_packet())
    world.intake()  # 两半都装（这个测试进程）收件、写账
    write(world, keys_extract).close()
    facts = [row[0] for row in world.rows("SELECT DISTINCT fact_id FROM evidence WHERE packet_id = ?", MAIL)]
    assert facts, "假模型从邮件包里抽出了事实"
    before = (world.rows("SELECT count(*) FROM raw_sentences WHERE withdrawn_at IS NOT NULL")[0][0],
              world.rows("SELECT count(*) FROM facts")[0][0])
    refused = bare("withdraw", "--library", "prod", "--fact", facts[0], JAVMEM_GRAPH_SYNC="off")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert f"点名的句子在邮件包里（{MAIL}），这台没装邮件那一半" in refused.stderr
    assert (world.rows("SELECT count(*) FROM raw_sentences WHERE withdrawn_at IS NOT NULL")[0][0],
            world.rows("SELECT count(*) FROM facts")[0][0]) == before


# ---------- 计划任务：数据目录换了地方、Linux 的 crontab（减肥块 4） ----------


def test_the_moved_data_dir_half_of_schedule_is_not_installed_with_only_src() -> None:
    """认“数据目录换了地方”的（javmem.schedule.moved）、Linux、macOS 上打 crontab 的（javmem.schedule.cron）在额外那一份里：
    只装 src 时 moved_half() 是 None，cron 找不到。"""
    done = run_only_src("-c", "import importlib.util as u\nfrom javmem.schedule.cli import moved_half\n"
                        "print(moved_half() is None, u.find_spec('javmem.schedule.cron') is None)")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.split() == ["True", "True"]


@pytest.fixture
def no_schedule_half(monkeypatch: pytest.MonkeyPatch) -> None:
    """这个进程里装作只装了 src：额外那一半没接上，javmem.schedule.moved、cron 载不上（跟只装 src 时一样报 ModuleNotFoundError）。"""
    import javmem

    monkeypatch.setattr(javmem, "EXTRA", None)
    monkeypatch.setitem(sys.modules, "javmem.schedule.moved", None)
    monkeypatch.setitem(sys.modules, "javmem.schedule.cron", None)


UNKNOWN_SAYS = "这里只装了主包，认不出这个数据目录是从那里搬过来的还是拷来的，不动它们"


def remove_here(log_dir: Path) -> str:
    """只装 src 碰上别处装的，几句话里给的那条路（从这边 remove --log-dir 这边的日志目录 --yes）。"""
    return f"javmem schedule remove --log-dir {subprocess.list2cmdline([str(log_dir)])} --yes"


def test_a_moved_data_dir_leaves_the_old_tasks_alone_with_only_src(world: World, tmp_path: Path, files: dict[str, Path],
                                                                   fixed: Path, no_schedule_half: None) -> None:
    """只装 src：installed.json 记着的是别处装的（这里是整个搬过来的），认不出是搬过来的还是拷来的，当别处装的、一条不碰。
    话照实说（审阅减肥块 4 低 5）：那几条还在的时候 install、remove、start 报 2，status 多报一条，都说 installed.json 记着的是
    哪个数据目录装的、这里认不出，给从这边 remove --log-dir 这边的日志目录 --yes 那条路；照做拿掉原来那几条，再 install 就装上，
    最后只有一套。同一个目录换个写法装的照旧是这里装的（test_m29_schedule 里那几条，只装 src 也过）。"""
    from javmem.schedule.cli import moved_half
    from javmem.schedule.windows import source_for

    assert moved_half() is None
    fake = FakeScheduler(other_task())
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO))
    assert world.settings.data_dir is not None
    assert install(world.settings, plan, fake, "--yes")[0] == 0
    old = source_for(world.settings.data_dir)
    new_data = tmp_path / "moved" / "data"
    new_data.parent.mkdir()
    shutil.move(str(world.settings.data_dir), str(new_data))
    here = replace(world.settings, data_dir=new_data)
    log_dir = new_data / "logs" / "schedule"
    there = json.loads((log_dir / "installed.json").read_text(encoding="utf-8"))["data_dir"]
    before = {name: task.source for name, task in fake.tasks.items()}
    assert before == {"javmem-embed": "", "round": old, "patrol": old}

    code, said = install(here, plan, fake, "--yes")
    text = "\n".join(said)
    assert code == 2 and UNKNOWN_SAYS in text and remove_here(log_dir) in text and f"是 {there} 装的" in text, said
    assert "拒装，一条都没动" in text and "installed.json 没跟过来" not in text, said
    code, said = _command(here, fake, "status")
    problems = json.loads(said[0])["problems"]
    assert code == 1 and any(UNKNOWN_SAYS in line and remove_here(log_dir) in line for line in problems), problems
    code, said = _command(here, fake, "start")
    assert code == 2 and UNKNOWN_SAYS in "\n".join(said), said
    code, said = _command(here, fake, "remove")
    assert code == 2 and UNKNOWN_SAYS in "\n".join(said) and fake.deleted == [], said
    assert {name: task.source for name, task in fake.tasks.items()} == before

    code, said = _command(here, fake, "remove", log_dir=str(log_dir))
    assert code == 0 and sorted(fake.deleted) == ["patrol", "round"], said
    code, said = install(here, plan, fake, "--yes")
    assert code == 0, said
    mine = source_for(new_data)
    assert {name: task.source for name, task in fake.tasks.items()} == {"javmem-embed": "", "round": mine, "patrol": mine}


class Folders(FakeScheduler):
    """几个文件夹的假任务计划程序：每个文件夹各记各的（FakeScheduler 只认 \\javmem\\ 一个）。"""

    def __init__(self) -> None:
        super().__init__()
        self.folders: dict[str, dict[str, object]] = {}

    def _use(self, folder: str) -> None:
        self.tasks = self.folders.setdefault(folder, {})  # type: ignore[assignment]

    def list(self, folder: str) -> list:  # type: ignore[override]
        self._use(folder)
        return list(self.tasks.values())

    def create(self, folder: str, name: str, xml: str) -> None:
        self._use(folder)
        super().create(folder, name, xml)

    def delete(self, folder: str, name: str) -> None:
        self._use(folder)
        super().delete(folder, name)


def test_a_copy_with_another_folder_is_not_sent_round_in_circles_with_only_src(
        world: World, tmp_path: Path, files: dict[str, Path], fixed: Path, no_schedule_half: None) -> None:
    """只装 src、拷来的数据目录（原来那个还在）、单子里又换了文件夹（审阅减肥块 4 低 5 的绕圈）：以前 install 先撞上换文件夹那道挡，
    叫人先 remove --yes，照做什么都不动，再 install 还是被挡。现在记着的是别处装的不走那道挡：原来那几条还在，install 报 2，说是
    哪儿装的、给 remove --log-dir 那条路；照做以后 install 装进新文件夹，原来那个文件夹空了。"""
    from javmem.schedule.windows import source_for

    fake = Folders()
    assert install(world.settings, write_plan(tmp_path, plan_text(files, tasks=TWO)), fake, "--yes")[0] == 0
    assert world.settings.data_dir is not None
    copy = tmp_path / "copy" / "data"
    shutil.copytree(world.settings.data_dir, copy)
    here = replace(world.settings, data_dir=copy)
    log_dir = copy / "logs" / "schedule"
    elsewhere = write_plan(tmp_path, plan_text(files, tasks=TWO, extra="folder: '\\javmem-copy\\'\n"))

    code, said = install(here, elsewhere, fake, "--yes")
    text = "\n".join(said)
    assert code == 2 and UNKNOWN_SAYS in text and remove_here(log_dir) in text, said
    assert "单子里改成了" not in text, said  # 换文件夹那道挡不再叫人先 remove --yes
    code, said = _command(here, fake, "remove", log_dir=str(log_dir))
    assert code == 0 and sorted(fake.deleted) == ["patrol", "round"], said
    code, said = install(here, elsewhere, fake, "--yes")
    assert code == 0, said
    mine = source_for(copy)
    assert {name: task.source for name, task in fake.folders["\\javmem-copy\\"].items()} == {"round": mine, "patrol": mine}
    assert fake.folders["\\javmem\\"] == {}


def test_crontab_lines_are_not_installed_with_only_src(world: World, tmp_path: Path, files: dict[str, Path],
                                                       no_schedule_half: None) -> None:
    """Linux、macOS 上 install 打 crontab 那几行的在额外那一份里：只装 src 报设置错误（命令行退出码 2），什么都不装。"""
    from javmem.config import ConfigError
    from javmem.schedule.cli import CRON_NOT_INSTALLED

    with pytest.raises(ConfigError) as caught:
        install(world.settings, write_plan(tmp_path, plan_text(files)), None, platform="posix")
    assert str(caught.value) == CRON_NOT_INSTALLED


# ---------- 减肥块 6：支线在额外那一份里 ----------

SIDE_PACKET = "2031-04-02_2330_desk-bot"
SIDE_SAYS = "支线在额外那一份里，这里没装"
# 支线的库怎么来的 → 算不算用过支线（审阅块 6 上一份中 1）：没有；敲过一句只看的 side status（空壳，只有 meta）；0 字节的；
# 只接过体检库（meta 里有 marker_id）；跑过、有一组；坏得读不了的、是个文件夹的（照停）
SIDE_FILES = {"none": False, "status": False, "zero": False, "marker": True, "group": True, "broken": True, "folder": True}
# (支线的库, 账本里有第二证人的待确认)：支线的库算用过的，停在它那里，待确认有没有都一样，只走没有的
SIDE_CASES = [*((kind, False) for kind in SIDE_FILES), *((kind, True) for kind, used in SIDE_FILES.items() if not used)]


def side_db(world: World, kind: str) -> Path:
    """照 kind 造支线的库（side/prod/side.db）；none 不造。"""
    from javmem.cli import main
    from javmem.side.store import SideStore

    path = world.data / "side" / "prod" / "side.db"
    if kind == "status":
        assert main(["side", "status", "--library", "prod"]) == 0
        assert path.is_file()
    elif kind == "zero":
        path.parent.mkdir(parents=True)
        path.write_bytes(b"")
    elif kind == "broken":
        path.parent.mkdir(parents=True)
        path.write_bytes(b"made-up bytes 2031, not a database\n" * 40)
    elif kind == "folder":
        path.mkdir(parents=True)
    elif kind in ("marker", "group"):
        with SideStore.open(world.data, "prod") as store:
            if kind == "marker":
                store.set_meta("marker_id", "made-up-2031")
            else:
                store.conn.execute("INSERT INTO groups (group_id, packet_id, revision, partitions, sensitive, state, started_at)"
                                   " VALUES ('made-up-group', '2031-04-01_2330_desk-bot', 1, '[]', '[]', 'done',"
                                   " '2031-04-01T23:40:00+08:00')")
                store.conn.commit()
    return path


def side_world(world: World, kind: str, witness: bool) -> None:
    """一个只有对话包的库，写过账；再造“用过支线”的两样：支线的库（照 kind）、第二证人的待确认一条。"""
    from test_write import deliver, ship_extract, write

    deliver(world, day_packet("2031-04-02", "我：越南那批订单 11-15 出货。", "desk-bot：记下了。"))
    write(world, ship_extract).close()
    side_db(world, kind)
    if witness:
        claims = {"key": "k-2031", "witness": "graphiti", "kind": "missing", "packet": SIDE_PACKET, "revision": 1,
                  "relation": "说过", "main": {}, "side": {}}
        conn = sqlite3.connect(world.settings.library("prod").db_path)
        with conn:
            conn.execute("INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES (?, ?, ?, ?)",
                         ("witness_mismatch", json.dumps(claims, ensure_ascii=False), "[]", "2031-04-03T09:00:00+08:00"))
        conn.close()


def fingerprint(directory: Path) -> dict[str, str]:
    """数据目录里每个文件的指纹（-wal、-shm 是 SQLite 开着时的临时文件，不算）。"""
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*")) if path.is_file() and not path.name.endswith(("-wal", "-shm"))}


def test_the_side_kind_and_folder_are_the_ones_the_side_line_uses() -> None:
    """主包不 import 支线，认“用过支线”的那两样自己写了一份（javmem.withdraw.side_used）：和支线的要一模一样。"""
    from javmem.side.store import side_dir
    from javmem.side.witness import KIND
    from javmem.withdraw import SIDE_KIND, side_half

    assert SIDE_KIND == KIND
    assert side_dir(Path("数据"), "prod") / "side.db" == Path("数据") / "side" / "prod" / "side.db"
    assert side_half() is not None  # 这里两半都装了


@pytest.mark.parametrize("kind", [kind for kind in SIDE_FILES if kind != "none"])
def test_an_empty_side_db_is_a_shell(world: World, kind: str) -> None:
    """支线的库算不算用过（javmem.withdraw.side_empty）：刚建好、什么都没跑过的，0 字节的是空壳。"""
    from javmem.withdraw import side_empty

    assert side_empty(side_db(world, kind)) is not SIDE_FILES[kind]


def test_a_fresh_side_db_holds_just_the_two_meta_rows_the_main_package_knows(world: World) -> None:
    """空壳照 meta 里正好这两行认（SIDE_SHELL_META）：支线刚建库时写的哪天变了，这里红，主包跟着改。"""
    from javmem.side.store import SideStore
    from javmem.withdraw import SIDE_SHELL_META

    with SideStore.open(world.data, "prod") as store:
        assert {row[0] for row in store.conn.execute("SELECT key FROM meta")} == SIDE_SHELL_META


def test_a_side_db_that_only_looks_empty_is_not_a_shell(world: World, tmp_path: Path) -> None:
    """样子像空壳、其实用过（或者说不清）的，都当用过，撤回、彻底删除照停（审阅打分那一份低 2）：东西在没拷来的 -wal 里，主文件只剩第一页；
    主文件 0 字节、-wal 里还有东西（一打开 SQLite 会删掉它，所以不许动它）；旁边有没收尾的 -journal；meta 里多一行、少一行、
    换了名字；软链接过来的，-wal 在真文件旁边。旁边只有空的 -wal 的 0 字节文件，还是空壳。"""
    from javmem.side.store import SideStore
    from javmem.withdraw import side_empty

    def copy(name: str) -> Path:
        path = tmp_path / name / "side.db"
        path.parent.mkdir()
        return path

    with SideStore.open(world.data, "prod") as store:
        store.conn.execute("INSERT INTO blocked (at, host, layer) VALUES ('2031-04-01T23:40:00+08:00', '192.0.2.1', '主图')")
        store.conn.commit()
        path = world.data / "side" / "prod" / "side.db"
        first_page = copy("first-page")
        shutil.copyfile(path, first_page)
        assert path.with_name("side.db-wal").stat().st_size > 0
        zero = copy("zero")
        zero.write_bytes(b"")
        shutil.copyfile(path.with_name("side.db-wal"), zero.with_name("side.db-wal"))
        try:
            link = copy("link")
            link.symlink_to(path)
        except OSError:  # 这台建不了软链接（Windows 没开发者模式）
            link = None
        else:
            assert not side_empty(link)
    assert not side_empty(first_page)
    wal = zero.with_name("side.db-wal")
    size = wal.stat().st_size
    assert not side_empty(zero) and wal.stat().st_size == size
    wal.write_bytes(b"")
    assert side_empty(zero)

    for name, keys in (("more", ["schema", "library", "marker"]), ("less", ["schema"]), ("renamed", ["schema", "name"]),
                       ("journal", ["schema", "library"]), ("shell", ["schema", "library"])):
        made = copy(name)
        conn = sqlite3.connect(made)
        with conn:
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("CREATE TABLE groups (group_id TEXT PRIMARY KEY)")
            conn.executemany("INSERT INTO meta VALUES (?, '1')", [(key,) for key in keys])
        conn.close()
        if name == "journal":
            made.with_name("side.db-journal").write_bytes(b"made-up journal 2031")
        assert side_empty(made) is (name == "shell"), name


def test_a_side_db_with_rows_only_in_its_wal_is_not_a_shell(world: World, tmp_path: Path) -> None:
    """支线正在跑、东西还在 -wal 里没收尾的，照样看得见；side.db 是个文件夹的，当用过。"""
    from javmem.side.store import SideStore
    from javmem.withdraw import side_empty

    with SideStore.open(world.data, "prod") as store:
        store.conn.execute("INSERT INTO blocked (at, host, layer) VALUES ('2031-04-01T23:40:00+08:00', '192.0.2.1', '主图')")
        store.conn.commit()
        path = world.data / "side" / "prod" / "side.db"
        assert path.with_name("side.db-wal").stat().st_size > 0
        assert not side_empty(path)
    (tmp_path / "side.db").mkdir()
    assert not side_empty(tmp_path / "side.db")


@pytest.mark.parametrize(("kind", "witness"), SIDE_CASES)
def test_withdraw_and_purge_stop_first_when_the_side_line_was_used_with_only_src(
        world: World, bare: Callable[..., subprocess.CompletedProcess[str]], kind: str, witness: bool) -> None:
    """只装 src：用过支线的库（支线的库里有东西、接过体检库，或者读不了；或者账本里有第二证人的待确认）撤回、彻底删除一开头就停，
    退出码 2，数据目录一个字节不变（做完以后支线那边清不了）。没用过的（正式库；敲过一句 side status 的空壳、0 字节的也算）照常。"""
    side_world(world, kind, witness)
    before = fingerprint(world.data)
    withdraw = bare("withdraw", "--library", "prod", "--packet", SIDE_PACKET)
    if not (SIDE_FILES[kind] or witness):
        assert withdraw.returncode == 0, withdraw.stdout + withdraw.stderr
        purge = bare("purge", "--library", "prod", "--packet", SIDE_PACKET, "--yes")
        assert purge.returncode == 0, purge.stdout + purge.stderr
        assert "支线" not in withdraw.stdout + withdraw.stderr + purge.stdout + purge.stderr
        return
    assert withdraw.returncode == 2, withdraw.stdout + withdraw.stderr
    assert SIDE_SAYS in withdraw.stderr and "什么都没动" in withdraw.stderr
    assert ("数据目录里有支线的库" if SIDE_FILES[kind] else "账本里有第二证人的待确认") in withdraw.stderr
    assert fingerprint(world.data) == before
    purge = bare("purge", "--library", "prod", "--packet", SIDE_PACKET, "--yes")
    assert purge.returncode == 2, purge.stdout + purge.stderr
    assert SIDE_SAYS in purge.stderr
    assert fingerprint(world.data) == before


@pytest.mark.parametrize(("kind", "witness"), [("none", False), ("status", False), ("zero", False), ("marker", False),
                                               ("broken", False), ("none", True), ("status", True)])
def test_withdraw_and_purge_sweep_the_side_line_as_before_with_both_halves(world: World, kind: str, witness: bool) -> None:
    """两半都装：用没用过支线都照常撤回、彻底删除，做完以后照旧扫一遍支线（第二证人的待确认按账本的现状删；有组的在 test_side_hook）。"""
    from javmem.cli import main

    side_world(world, kind, witness)
    assert main(["withdraw", "--library", "prod", "--packet", SIDE_PACKET]) == 0
    assert main(["purge", "--library", "prod", "--packet", SIDE_PACKET, "--yes"]) == 0
    assert world.rows("SELECT count(*) AS n FROM review_queue WHERE kind = 'witness_mismatch'")[0]["n"] == 0


@pytest.mark.parametrize(("kind", "witness"), SIDE_CASES)
def test_restore_check_stops_first_when_the_backup_used_the_side_line_with_only_src(
        world: World, tmp_path: Path, bare: Callable[..., subprocess.CompletedProcess[str]], kind: str, witness: bool) -> None:
    """只装 src：备份里有用过的支线的库，恢复核对一开头就停（什么都没恢复）；账本里有第二证人的待确认，恢复、打开以后、再删一遍
    以前就停。没用过的（正式库，空壳也算）照常核完。都不动正在用的数据目录和暂存。"""
    from javmem.backup import MANIFEST

    side_world(world, kind, witness)
    staging = tmp_path / "staging"
    backup = bare("backup", "--to", str(staging))
    assert (staging / MANIFEST).is_file(), backup.stdout + backup.stderr
    if kind != "broken":  # 坏的支线的库，备份照实报一条、照拷
        assert backup.returncode == 0, backup.stdout + backup.stderr
    before = fingerprint(world.data), fingerprint(staging)
    restored = tmp_path / "restored"
    check = bare("restore-check", "--from", str(staging), "--to", str(restored), "--json")
    assert (fingerprint(world.data), fingerprint(staging)) == before
    report = json.loads(check.stdout)
    if not (SIDE_FILES[kind] or witness):
        assert check.returncode == 0, check.stdout + check.stderr
        assert report["problems"] == []
        return
    assert check.returncode == 1, check.stdout + check.stderr
    [problem] = report["problems"]
    assert SIDE_SAYS in problem
    if SIDE_FILES[kind] and kind != "folder":  # 文件夹不在清单的文件里：恢复出来才看得见，停在第二处
        assert "这份备份里有支线的库" in problem and "没往下恢复" in problem
        assert not (restored / "data").exists()
    else:
        assert f"prod 库用过支线（{'数据目录里有支线的库' if kind == 'folder' else '账本里有第二证人的待确认'}）" in problem
        assert "没往下再删一遍" in problem and "别用" in problem
        assert (restored / "data" / "ledger" / "prod.db").is_file()  # 恢复、打开了，再删一遍以前停的


@pytest.mark.parametrize("library", ["prod", "test"])
def test_the_second_stop_forgets_the_main_graph_before_writing_the_report_with_only_src(
        world: World, tmp_path: Path, bare: Callable[..., subprocess.CompletedProcess[str]], library: str) -> None:
    """恢复核对停在“再删一遍以前”的（账本里有第二证人的待确认，哪个库的都算，审阅块 6 上一份低 2、打分那一份低 5）：先让恢复
    出来的账本忘了主图，再写报告，盘上的跟打出来的一样，不再接着跑巡检；话里说清恢复出来的这一份还带着该删的、别用。"""
    from javmem.graph.sync import enable
    from javmem.ledger import open_ledger

    side_world(world, "none", False)
    conn = open_ledger(world.settings.library(library))
    try:
        enable(conn, "made-up-marker")
        conn.execute("INSERT INTO review_queue (kind, claims, quotes, created_at) VALUES ('witness_mismatch', '{}', '[]',"
                     " '2031-04-03T09:00:00+08:00')")
        conn.commit()
    finally:
        conn.close()
    staging = tmp_path / "staging"
    assert bare("backup", "--to", str(staging)).returncode == 0
    restored = tmp_path / "restored"
    check = bare("restore-check", "--from", str(staging), "--to", str(restored), "--json")
    assert check.returncode == 1, check.stdout + check.stderr
    printed = json.loads(check.stdout)
    on_disk = json.loads((restored / "restore-check.json").read_text(encoding="utf-8"))
    assert printed["detached"] == on_disk["detached"] == [library]
    assert printed["problems"] == on_disk["problems"] and "别用" in printed["problems"][0]
    assert printed["problems"][0].startswith(f"{library} 库用过支线（账本里有第二证人的待确认）")
    assert printed["patrol_now"] == {}
    ledger = sqlite3.connect(f"{(restored / 'data' / 'ledger' / f'{library}.db').resolve().as_uri()}?mode=ro", uri=True)
    try:
        assert ledger.execute("SELECT enabled, marker_id FROM graph_state WHERE id = 1").fetchone() == (0, None)
    finally:
        ledger.close()


def test_a_side_db_missing_from_the_backup_is_called_missing_and_nothing_is_written_with_only_src(
        world: World, tmp_path: Path, bare: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """取回来不全的备份（清单里有支线的库，文件没了）：核清单那一步说“缺”，暂存里不许建出一个空的来（审阅打分那一份低 3）。"""
    side_world(world, "marker", False)
    staging = tmp_path / "staging"
    assert bare("backup", "--to", str(staging)).returncode == 0
    gone = staging / "data" / "side" / "prod" / "side.db"
    gone.unlink()
    before = fingerprint(staging)
    check = bare("restore-check", "--from", str(staging), "--to", str(tmp_path / "restored"), "--json")
    assert check.returncode == 1, check.stdout + check.stderr
    assert json.loads(check.stdout)["files"]["missing"] == ["data/side/prod/side.db"]
    assert not gone.exists() and fingerprint(staging) == before
