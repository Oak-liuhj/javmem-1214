"""规6b（属性测试）：附件：坏的只让它自己读不了；Excel 格子里的字和显示的一样、位置不挪（邮件导入在额外那一份里，正式库不用）。

一封信（编的）带几个附件，先后随机：一张随机的 Excel（几行几列，格子随机是字、整数、两位小数或者空的，随机合并几格），几个坏的
（看着是 .xlsx、.pdf、.docx，里面是乱的字节），一个好的纯文字。跑 javmem mail-import（测试库）。

对照：正文照旧在；好的纯文字、Excel 读出来了（text: full），坏的各自 text: none、写着原因；Excel 那一块每一行照格子的先后用 Tab 隔开，
空格子留着位置（行尾的空格子、整行空的不算），合并的格子只在左上那一格有字；一格字都没有的 Excel 说读不出字（text: none）。

钉的老毛病：体检 bug 清单规6 的 b（152 Office 竖向合并崩、168/169 空格子后列位置前移、坏的恶意的只让这一个附件失败）。
管的代码：attachments.py（读 Excel 那一段）、extra 那一份的 mailimport.py。
"""

from __future__ import annotations

import io
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

import openpyxl
from hypothesis import event, given
from hypothesis import strategies as st
from props_world import desk, tier

BROKEN = {"坏的.xlsx": ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"), "坏的.pdf": ("application", "pdf"),
          "坏的.docx": ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")}
GOOD_TEXT = "好的附件：单价 7.25 元，周五前回复。"
cell = st.one_of(st.none(), st.sampled_from(("单号", "PO-7193", "备注", "风筝")), st.integers(0, 9999),
                 st.integers(100, 99999).map(lambda n: n / 100))


@st.composite
def sheets(draw: st.DrawFn) -> tuple[list[list[object]], list[tuple[int, int, int]]]:
    """（格子，合并的几块：(行, 起列, 止列)，横着合并）。"""
    rows, columns = draw(st.integers(1, 4)), draw(st.integers(1, 5))
    grid = [[draw(cell) for _ in range(columns)] for _ in range(rows)]
    merges = []
    for row in range(rows):
        if columns >= 2 and draw(st.integers(0, 3)) == 0:
            start = draw(st.integers(0, columns - 2))
            stop = draw(st.integers(start + 1, columns - 1))
            merges.append((row, start, stop))
            for column in range(start + 1, stop + 1):
                grid[row][column] = None  # 合并的格子：只有左上那一格有字
    return grid, merges


def xlsx(grid: list[list[object]], merges: list[tuple[int, int, int]]) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "示例"
    for row in grid:
        sheet.append(row)
    for row, start, stop in merges:
        sheet.merge_cells(start_row=row + 1, start_column=start + 1, end_row=row + 1, end_column=stop + 1)
    found = io.BytesIO()
    book.save(found)
    return found.getvalue()


def shown(value: object) -> str:
    """Excel 显示的样子（常规格式）：整数照写，两位小数去掉末尾的 0，空的是空串。"""
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def block(packet: str, name: str) -> str:
    start = packet.index(f"### 附件 · {name}")
    following = packet.find("\n### 附件 · ", start + 1)
    return packet[start: following if following != -1 else len(packet)]


@tier(ci=6, cap=800)
@given(sheet=sheets(), broken=st.lists(st.sampled_from(sorted(BROKEN)), unique=True, max_size=3), seed=st.randoms(use_true_random=False))
def test_a_broken_attachment_only_fails_itself_and_cells_keep_their_places(template: Path, sheet: tuple, broken: list[str], seed) -> None:  # noqa: ANN001
    grid, merges = sheet
    parts = [("表 1.xlsx", ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"), xlsx(grid, merges)),
             ("好的.txt", ("text", "plain"), GOOD_TEXT.encode("utf-8"))]
    parts += [(name, BROKEN[name], b"PK\x03\x04" + bytes(seed.randrange(256) for _ in range(200))) for name in broken]
    seed.shuffle(parts)
    message = EmailMessage(policy=SMTP)
    message["Subject"] = "第 1 封：表和附件"
    message["From"] = "Kite Ops <kite.ops@example.org>"
    message["To"] = "Li Ming <li.ming@example.com>"
    message["Date"] = "Mon, 02 Nov 2026 09:00:00 +0800"
    message["Message-ID"] = "<sheet-1@example.org>"
    message.set_content("见附件，第 1 批的表。\n")
    for name, (main, sub), data in parts:
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    with desk(template) as here:
        folder = here.root / "mails"
        folder.mkdir()
        (folder / "01.eml").write_bytes(bytes(message))
        out = here.root / "out"
        code = here.run("mail-import", str(folder), "--source", "mail-sales-a", "--work-dir", str(here.root / "work"), "--out", str(out),
                        "--env", "test")
        assert code == 0, here.transcript()
        packet = "\n".join(path.read_text(encoding="utf-8") for path in sorted(out.rglob("*.md")))
    event(f"{len(grid)} 行 {len(grid[0])} 列，合并 {len(merges)} 块，坏的 {len(broken)} 个")
    assert "见附件，第 1 批的表。" in packet, "正文没了"
    good = block(packet, "好的.txt")
    assert "text: full" in good and GOOD_TEXT in good, f"好的纯文字附件没读出来：\n{good}"
    for name in broken:
        bad = block(packet, name)
        assert "text: none" in bad and "reason:" in bad, f"坏的 {name} 没说读不了：\n{bad}"
    table = block(packet, "表 1.xlsx")
    want = [line for line in ("\t".join(shown(value) for value in row).rstrip("\t") for row in grid) if line]  # 空行不算
    if not want:  # 一格字都没有：读不出字，说清楚
        assert "text: none" in table and "reason:" in table, f"空的 Excel 没说读不出字：\n{table}"
        return
    assert "text: full" in table, f"Excel 没读出来：\n{table}"
    lines = [line[2:] for line in table.split("```\n", 2)[-1].splitlines() if line.startswith("  ")]
    got = [line for line in (row.rstrip("\t") for row in lines if not row.startswith("[工作表")) if line]
    assert got == want, f"Excel 读出来的行：{got}\n该是：{want}\n合并：{merges}"
