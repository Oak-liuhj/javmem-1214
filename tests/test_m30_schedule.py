"""m30 复核以后修（D248 按时跑），schedule 这一半的中等 1（癸）。任务计划程序一律用假的（在内存里），测试里一回都不碰这台电脑
真的计划任务；路径、账户、来源的指纹都是编的。

中等 1：原来那份数据目录还在用，只是 installed.json 没了（logs\\schedule 或者整个 logs 被人清了）；在它的一份旧拷贝上：
- install、remove 不把它当成搬走了：一条不碰、报 2，说这个数据目录是从那里拷来的、那边还在用，确定原来那份不用了的到原来
  那边 remove，或者照 deploy.md 第 5 节拿掉；照着做了再装，最后只有一套；
- status 不叫人直接 install --yes，start 不替它跑；
- “还在用”照 javmem 自己放东西的地方认：每个库的账本、归档、收件目录，L3 结果库，有一样在就算；有一样问不了的也当它还在用；
- 钉着：原来那个只剩一个空目录（或者只剩原来那几条又建出 logs\\schedule）照旧算搬过来的；从这边 remove --log-dir 这边的
  日志目录明说要拿掉的照旧拿得掉；status、start 说搬过来的那一句先说“确定原来那份不用了”。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import World
from test_schedule import FakeScheduler, files, fixed, install, other_task, plan_text, write_plan  # noqa: F401

from javmem.application.operations.schedule.windows import HAS_NOT_RUN, OsTask, source_for
from javmem.interfaces.operations import schedule_cli as schedule_cli
from javmem.shared.runtime.config import Settings

TWO = "\n  round: {at: '06:30', budget: 300000}\n  patrol: {at: '08:45'}\n"
ANOTHER = "javmem-schedule 0123456789ab"  # 另一个数据目录装的（编的指纹）
# 拷来的、原来那边还在用：那一句话里都要有的
IN_USE_WORDS = ("拷来的", "还在用", "不抢它的", "确定原来那份不用了的", "javmem schedule remove", "deploy.md 第 5 节")
# 一个在用的数据目录里会有的几样（库:哪一个库），各只留一样
PARTS = ["ledger:prod", "ledger:test", "archive:prod", "archive:test", "inbox:prod", "inbox:test", "l3"]
CLEARED = ["logs", "schedule", "installed"]  # 原来那一份 installed.json 怎么没的：整个 logs、logs\schedule、只那一个文件


class InFolder(FakeScheduler):
    """任务都在 folder 那一个文件夹里的假任务计划程序（别的文件夹没有）。"""

    def __init__(self, folder: str, *others: OsTask) -> None:
        super().__init__(*others)
        self.folder = folder

    def list(self, folder: str) -> list[OsTask] | None:
        return list(self.tasks.values()) if folder == self.folder else None


def _foreign(name: str) -> OsTask:
    return OsTask(name, True, "ready", ANOTHER, "", "pythonw.exe", "x", None, HAS_NOT_RUN, None)


def _sources(fake: FakeScheduler) -> dict[str, str]:
    return {name: task.source for name, task in fake.tasks.items()}


def _leave(settings: Settings, part: str) -> str:
    """数据目录里只建 part 那一样，照 javmem 自己放的地方（Settings.library 给的账本、归档、收件目录，抽取不写 --store 时那个
    l3 结果库）；返回它在数据目录底下那一层叫什么。"""
    data = settings.require_data_dir()
    name, _, library = part.partition(":")
    if name == "l3":
        path = data / "l3"
        path.mkdir(parents=True)
    else:
        found = settings.library(library)
        if name == "ledger":
            path = found.db_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"made up\n")
        else:
            path = getattr(found, name)
            path.mkdir(parents=True)
    return path.relative_to(data).parts[0]


def _live_and_copy(world: World, tmp_path: Path, files: dict[str, Path], *, part: str = "ledger:prod",
                   cleared: str = "logs", extra: str = "", fake: FakeScheduler | None = None
                   ) -> tuple[Settings, Settings, FakeScheduler, Path]:
    """X 是正在用的数据目录（里头还有 part 那一样），在 X 装了 round、patrol；Y 是 X 以前拷的一份（演练、查东西拷的，
    installed.json 跟着拷过来了）；后来 X 那边 installed.json 没了（cleared），它装的那几条照旧在任务计划程序里。
    返回 X、Y 两边各自的设置，假的任务计划程序，单子；装的时候建、删的记录清掉了，后面只看这以后的。"""
    live = world.settings
    assert live.data_dir is not None
    _leave(live, part)
    fake = fake if fake is not None else FakeScheduler(other_task(), _foreign("versions"))
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO, extra=extra))
    assert install(live, plan, fake, "--yes")[0] == 0
    fake.created.clear()
    fake.deleted.clear()
    copy = replace(live, data_dir=tmp_path / "copy" / "data")
    shutil.copytree(live.data_dir, copy.data_dir)  # type: ignore[arg-type]
    if cleared == "logs":
        shutil.rmtree(live.data_dir / "logs")
    elif cleared == "schedule":
        shutil.rmtree(live.data_dir / "logs" / "schedule")
    elif cleared == "installed":
        (live.data_dir / "logs" / "schedule" / "installed.json").unlink()
    return live, copy, fake, plan


def _run(settings: Settings, fake: object, command: str, **fields: object) -> tuple[int, list[str]]:
    defaults: dict[str, dict[str, object]] = {
        "remove": {"name": None, "folder": None, "log_dir": None, "yes": True},
        "start": {"name": "round", "folder": None, "log_dir": None},
        "status": {"json": True, "folder": None, "log_dir": None},
    }
    args = argparse.Namespace(schedule_command=command, **{**defaults[command], **fields})
    said: list[str] = []
    code = schedule_cli.run(args, settings, out=said.append, scheduler=fake, platform="windows")
    return code, said


def _says_in_use(said: list[str], live: Settings) -> str:
    """说的是“拷来的、原来那边还在用、不抢”，给的办法照着做得成（到原来那边、照文档）；没当成搬过来的。"""
    text = "\n".join(said)
    assert all(word in text for word in IN_USE_WORDS), text
    assert f"JAVMEM_DATA_DIR 指着 {live.data_dir}" in text, text
    assert "照这边的换掉" not in text and "搬过来" not in text and "拿掉了" not in text, text
    return text


def _untouched(fake: FakeScheduler, live: Settings) -> None:
    old = source_for(live.data_dir)  # type: ignore[arg-type]
    assert fake.created == [] and fake.deleted == [] and fake.started == []
    assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER, "round": old, "patrol": old}


def _refuse_stat(monkeypatch: pytest.MonkeyPatch, root: Path, error: OSError) -> None:
    """问 root（和它底下的）在不在时一律出 error（拒绝访问这类）；别的路径照常问。"""
    real = os.stat
    prefix = os.path.normcase(str(root)).rstrip("\\/")

    def stat(path, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if isinstance(path, (str, os.PathLike)):
            text = os.path.normcase(os.fspath(path))
            if text == prefix or text.startswith(prefix + os.sep):
                raise error
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)


# ---------- 中等 1：原来那份还在用、只是 installed.json 没了，拷来的那份上不抢 ----------


@pytest.mark.parametrize("cleared", CLEARED)
def test_m1_install_on_an_old_copy_leaves_the_live_tasks(world: World, tmp_path: Path, files: dict[str, Path],
                                                         fixed: Path, cleared: str) -> None:
    """复核复现 r9b 丁（原来那一份照实还有账本）：拷来的那一份上 install，只打出来、--check、--yes 都拒（报 2），一条不动，
    说是从那里拷来的、那边还在用；这边 installed.json 原样不动。"""
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files, cleared=cleared)
    record = copy.data_dir / "logs" / "schedule" / "installed.json"  # type: ignore[operator]
    before = record.read_bytes()
    for flags in (("--yes",), ("--check",), ()):
        code, said = install(copy, plan, fake, *flags)
        assert code == 2, said
        _says_in_use(said, live)
        assert "拒装" in said[-1], said
    _untouched(fake, live)
    assert fake.validated == [] and record.read_bytes() == before


@pytest.mark.parametrize("cleared", CLEARED)
def test_m1_remove_on_an_old_copy_leaves_the_live_tasks(world: World, tmp_path: Path, files: dict[str, Path],
                                                        fixed: Path, cleared: str) -> None:
    """复核复现 r9b 丁那一种，remove 这一半：加不加 --yes 都报 2、一条不拿，这边 installed.json 不清。"""
    live, copy, fake, _ = _live_and_copy(world, tmp_path, files, cleared=cleared)
    record = copy.data_dir / "logs" / "schedule" / "installed.json"  # type: ignore[operator]
    before = record.read_bytes()
    for yes in (True, False):
        code, said = _run(copy, fake, "remove", yes=yes)
        assert code == 2, said
        _says_in_use(said, live)
        assert "一条都没动" in said[-1], said
    _untouched(fake, live)
    assert record.read_bytes() == before


@pytest.mark.parametrize("part", PARTS)
def test_m1_any_one_part_left_counts_as_in_use(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path,
                                               part: str) -> None:
    """账本、归档、收件目录（两个库的）、L3 结果库，原来那边只剩其中一样也算还在用：install、remove 都报 2，说还有哪一样。"""
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files, part=part)
    name = _leave(replace(live, data_dir=tmp_path / "probe"), part)  # 那一样在数据目录底下叫什么
    code, said = install(copy, plan, fake, "--yes")
    assert code == 2, said
    assert f"还有 {name}" in _says_in_use(said, live)
    code, said = _run(copy, fake, "remove")
    assert code == 2, said
    _says_in_use(said, live)
    _untouched(fake, live)


def test_m1_status_and_start_on_an_old_copy(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path) -> None:
    """status 不叫人直接 install --yes 换掉（多报的那一条说拷来的、确定原来那份不用了再说），start 不替那边跑（报 2）。"""
    live, copy, fake, _ = _live_and_copy(world, tmp_path, files)
    code, said = _run(copy, fake, "status")
    assert code == 1, said
    problems = json.loads(said[0])["problems"]
    assert any(all(word in line for word in IN_USE_WORDS) for line in problems), problems
    assert not any("照这边的换掉" in line for line in problems), problems
    code, said = _run(copy, fake, "start")
    assert code == 2, said
    _says_in_use(said, live)
    _untouched(fake, live)


def test_m1_doing_what_it_says_at_the_live_side_leaves_one_set(world: World, tmp_path: Path, files: dict[str, Path],
                                                               fixed: Path) -> None:
    """照那一句做：到原来那边（JAVMEM_DATA_DIR 指着它）跑 javmem schedule remove --yes，拿掉的正是那几条；再回这边装上：
    最后只有一套，向量服务那一条、另一个数据目录的那一条一直没动。"""
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files)
    code, said = install(copy, plan, fake, "--yes")
    assert code == 2 and "javmem schedule remove --yes" in "\n".join(said), said
    code, said = _run(live, fake, "remove")
    assert code == 0, said
    assert sorted(fake.deleted) == ["patrol", "round"]
    code, said = install(copy, plan, fake, "--yes")
    assert code == 0, said
    mine = source_for(copy.data_dir)  # type: ignore[arg-type]
    assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER, "round": mine, "patrol": mine}


def test_m1_tasks_in_another_folder_get_the_folder_in_what_it_says(world: World, tmp_path: Path,
                                                                  files: dict[str, Path], fixed: Path) -> None:
    """单子里换了文件夹的：那一句给的命令带上 --folder（原来那边没有 installed.json 了，不写就照默认那个 \\javmem\\ 去找）；
    照着做得成。"""
    fake = InFolder("\\jobs\\", other_task())
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files, extra="folder: '\\jobs\\'\n", fake=fake)
    code, said = install(copy, plan, fake, "--yes")
    assert code == 2 and fake.created == [] and fake.deleted == [], said
    assert "javmem schedule remove --folder \\jobs\\ --yes" in _says_in_use(said, live)
    code, said = _run(live, fake, "remove", folder="\\jobs\\")
    assert code == 0 and sorted(fake.deleted) == ["patrol", "round"], said
    code, said = install(copy, plan, fake, "--yes")
    assert code == 0, said
    mine = source_for(copy.data_dir)  # type: ignore[arg-type]
    assert _sources(fake) == {"javmem-embed": "", "round": mine, "patrol": mine}


def test_m1_remove_with_this_log_dir_still_takes_them_off(world: World, tmp_path: Path, files: dict[str, Path],
                                                          fixed: Path) -> None:
    """钉着：从这边 remove --log-dir 这边的日志目录 --yes，是人自己指明了的，照这边 installed.json 记着的来源拿（就是原来
    那几条）；拿掉以后这边照新装。"""
    _, copy, fake, plan = _live_and_copy(world, tmp_path, files)
    code, said = _run(copy, fake, "remove", log_dir=str(copy.data_dir / "logs" / "schedule"))  # type: ignore[operator]
    assert code == 0, said
    assert sorted(fake.deleted) == ["patrol", "round"]
    assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER}
    code, said = install(copy, plan, fake, "--yes")
    assert code == 0, said


def test_m1_a_part_that_cannot_be_asked_counts_as_in_use(world: World, tmp_path: Path, files: dict[str, Path],
                                                         fixed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """原来那个数据目录在，里头的账本问不了（拒绝访问这类）：认不出还用不用，当它还在用，不抢；说哪一个问不了。"""
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files)
    ledger = live.data_dir / "ledger"  # type: ignore[operator]
    _refuse_stat(monkeypatch, ledger, PermissionError(13, "made up: access denied", str(ledger)))
    code, said = install(copy, plan, fake, "--yes")
    assert code == 2, said
    assert f"{ledger} 问不了" in _says_in_use(said, live)
    code, said = _run(copy, fake, "remove")
    assert code == 2, said
    _says_in_use(said, live)
    _untouched(fake, live)


def test_m1_live_dir_whose_record_is_of_another_install_is_not_taken_over(world: World, tmp_path: Path,
                                                                         files: dict[str, Path], fixed: Path) -> None:
    """原来那边留着一份 installed.json，记着的却是另一份装的（复核说的另一种“认成搬走了”），那个数据目录还在用：也不抢。"""
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files, cleared="nothing")
    path = live.data_dir / "logs" / "schedule" / "installed.json"  # type: ignore[operator]
    record = json.loads(path.read_text(encoding="utf-8"))
    record["source"] = "javmem-schedule 00000000abcd"  # 编的
    path.write_bytes(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    code, said = install(copy, plan, fake, "--yes")
    assert code == 2, said
    assert "另一份" in _says_in_use(said, live)
    code, said = _run(copy, fake, "remove")
    assert code == 2, said
    _untouched(fake, live)


# ---------- 钉着：只剩一个空目录的照旧算搬过来的 ----------


def _moved_away(world: World, tmp_path: Path, files: dict[str, Path], left: str
                ) -> tuple[Settings, Settings, FakeScheduler, Path]:
    """在 X 装了 round、patrol，X 整个搬到 Y（拷过去再删）；X 那里只剩（left）：一个空目录，或者原来那几条照旧按时跑、
    又建出 logs\\schedule（它们只写日志、状态、launcher.log，从不写 installed.json），或者什么都不剩。"""
    live = world.settings
    assert live.data_dir is not None
    fake = FakeScheduler(other_task(), _foreign("versions"))
    plan = write_plan(tmp_path, plan_text(files, tasks=TWO))
    assert install(live, plan, fake, "--yes")[0] == 0
    fake.created.clear()
    moved = replace(live, data_dir=tmp_path / "moved" / "data")
    shutil.copytree(live.data_dir, moved.data_dir)  # type: ignore[arg-type]
    shutil.rmtree(live.data_dir)
    if left != "nothing":
        live.data_dir.mkdir()
    if left == "schedule-logs":
        old_log = live.data_dir / "logs" / "schedule"
        (old_log / "round").mkdir(parents=True)
        for name in ("2031-03-04.log", "launcher.log"):
            (old_log / "round" / name).write_bytes(b"x\n")
        (old_log / "status.json").write_bytes(b"{}")
    return live, moved, fake, plan


@pytest.mark.parametrize("command", ["install", "remove"])
@pytest.mark.parametrize("left", ["empty", "schedule-logs"])
def test_m1_only_an_empty_dir_left_is_still_moved(world: World, tmp_path: Path, files: dict[str, Path], fixed: Path,
                                                  left: str, command: str) -> None:
    """钉着：原来那个数据目录只剩一个空目录，或者只剩原来那几条又建出 logs\\schedule：照旧算搬过来的，install 照这边的
    换掉，remove 拿掉。"""
    _, moved, fake, plan = _moved_away(world, tmp_path, files, left)
    if command == "install":
        code, said = install(moved, plan, fake, "--yes")
        assert code == 0, said
        mine = source_for(moved.data_dir)  # type: ignore[arg-type]
        assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER, "round": mine, "patrol": mine}
    else:
        code, said = _run(moved, fake, "remove")
        assert code == 0, said
        assert sorted(fake.deleted) == ["patrol", "round"]
        assert _sources(fake) == {"javmem-embed": "", "versions": ANOTHER}
    assert any("搬过来、恢复过来的" in line for line in said), said


@pytest.mark.parametrize("left", ["nothing", "empty"])
def test_m1_status_and_start_on_a_moved_dir_say_be_sure_first(world: World, tmp_path: Path, files: dict[str, Path],
                                                              fixed: Path, left: str) -> None:
    """status 说搬过来的那一句（start 也是）：先说确定原来那份不用了，再 install --yes 照这边的换掉。"""
    live, moved, fake, _ = _moved_away(world, tmp_path, files, left)
    sure = "确定原来那份不用了"
    code, said = _run(moved, fake, "status")
    assert code == 1, said
    lines = [line for line in json.loads(said[0])["problems"] if "install --file" in line]
    assert len(lines) == 1 and str(live.data_dir) in lines[0], lines
    assert sure in lines[0] and lines[0].index(sure) < lines[0].index("install --file"), lines
    code, said = _run(moved, fake, "start", name="patrol")
    assert code == 2 and fake.started == [], said
    text = "\n".join(said)
    assert sure in text and text.index(sure) < text.index("install --file"), text


# ---------- 主代理定的：拒绝动手的命令一律报 2，拷来的（原来那边 installed.json 还在）remove 也是 ----------


def test_copied_remove_refuses_with_2_and_touches_nothing(world: World, tmp_path: Path, files: dict[str, Path],
                                                          fixed: Path) -> None:
    """原来那一种拷来的：X 照旧在用、installed.json 也还在，Y 是它的拷贝。Y 上 remove 加不加 --yes 都报 2、一条不动（任务
    计划程序里另有一条来源是 Y 自己的，也不拿：报 2 就是一条都没动），Y 那边 installed.json 不清；说先到那边 remove --log-dir
    再回这边装。status 照旧报 1（只读），install 照旧报 2。"""
    live, copy, fake, plan = _live_and_copy(world, tmp_path, files, cleared="nothing")
    own = source_for(copy.data_dir)  # type: ignore[arg-type]
    # 任务计划程序里另有一条这边自己的（比如 Y 以前装到一半、installed.json 没写上）
    fake.tasks["remind"] = OsTask("remind", True, "ready", own, "", "pythonw.exe", "x", None, HAS_NOT_RUN, None)
    record = copy.data_dir / "logs" / "schedule" / "installed.json"  # type: ignore[operator]
    before = record.read_bytes()
    there = live.data_dir / "logs" / "schedule"  # type: ignore[operator]
    command = f"javmem schedule remove --log-dir {subprocess.list2cmdline([str(there)])} --yes"
    for yes in (True, False):
        code, said = _run(copy, fake, "remove", yes=yes)
        assert code == 2, said
        text = "\n".join(said)
        assert "拷来的" in text and "不抢它的" in text and command in text, text
        assert "一条都没动" in said[-1] and "拿掉了" not in text and "清掉了" not in text, said
    assert fake.deleted == [] and set(fake.tasks) == {"javmem-embed", "versions", "round", "patrol", "remind"}
    assert record.read_bytes() == before
    assert _run(copy, fake, "status")[0] == 1
    assert install(copy, plan, fake, "--yes")[0] == 2
    assert fake.created == [] and fake.deleted == []
