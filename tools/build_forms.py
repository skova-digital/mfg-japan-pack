# この PC で一度だけ実行する開発用。openpyxl と python-docx が要る。
# 帳票の雛形（.md）7本から、空欄の Excel / Word の様式を作って .md と同じフォルダに置く。
# パック本体と試験からは import しない（利用者の PC には openpyxl / python-docx が無い）。
#
#   python tools/build_forms.py
#
# 割り当て：Excel は 御見積書・見積内訳書_社内用・見積依頼書_調達先宛・検査成績書、
# Word は 不適合報告書・是正処置報告書・8D報告書_日本語版。
# .md に無い欄や規則は足さない。金額の計算は 御見積書 の数式だけ（.md に書かれた 10% をそのまま掛ける）。
import datetime
import io
import math
import os
import re
import unicodedata
import zipfile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.worksheet.pagebreak import Break
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = os.path.join(ROOT, "plugins", "mfg-japan-pack", "skills", "jp-templates", "templates")
ASSIGN = {
    "御見積書": "xlsx",
    "見積内訳書_社内用": "xlsx",
    "見積依頼書_調達先宛": "xlsx",
    "検査成績書": "xlsx",
    "不適合報告書": "docx",
    "是正処置報告書": "docx",
    "8D報告書_日本語版": "docx",
}
AUTHOR = "Skova Digital"
FIXED = datetime.datetime(2026, 11, 25, 0, 0, 0)
FIXED_ISO = "2026-11-25T00:00:00Z"
FONT = "游ゴシック"
TAX_RATE = "0.1"        # 御見積書.md の「消費税（10%）」。端数処理は .md に無いので掛けるだけ
KV_FIRST_CELLS = ("小計（税抜）",)   # 1行目が見出しではなく最初の項目である表（1行目に空欄がないもの）
NUMBER_COLUMNS = {"御見積書": ("数量", "単価（円）"), "見積内訳書_社内用": ("金額（円）",)}   # 右寄せの数値にする列
# 単価と1個あたりの金額は小数がありうるので、小数2桁まで見せる（見えない端数で計算が食い違わないように）
DECIMAL_COLUMNS = {"御見積書": ("単価（円）",), "見積内訳書_社内用": ("金額（円）",)}
# 数量は 1.5 kg のような小数もありうる。#,##0 だと 2 と見えて金額と合わないので、入れた値をそのまま見せる
QUANTITY_COLUMNS = {"御見積書": ("数量",)}
FORCED_BREAK_BEFORE = {"御見積書": ("取引条件",)}   # 小計〜端数の注記までを1ページ目に収める
PAGE_HEIGHT_PT = 760   # A4 縦の印刷できる高さ（余白を引いた値より少し小さめ）
# 計算した 0（無償品の金額、消費税 0 円）は表示する。未入力は式が "" を返すので、書式で隠す必要はない
YEN_FORMAT = '"￥"#,##0;-"￥"#,##0'


# ---------------------------------------------------------------- .md の読み取り
def parse_md(path):
    """Blocks: ("note", text) / ("h", level, text) / ("p", text) / ("bullet", text) / ("table", rows)."""
    with io.open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    blocks = []
    table = None
    for raw in lines:
        line = raw.strip()
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                continue
            if table is None:
                table = []
                blocks.append(("table", table))
            table.append(cells)
            continue
        table = None
        if not line:
            continue
        if line.startswith("<!--"):
            body = line[4:].rsplit("-->", 1)[0].strip()
            # 先頭の注記は2行だけ残す。著作権者の行（個人名を含む）は残さない
            if body.startswith("jp-pack 雛形") or body.startswith("SPDX-License-Identifier"):
                blocks.append(("note", body))
            continue
        m = re.match(r"(#{1,3})\s+(.*)", line)
        if m:
            blocks.append(("h", len(m.group(1)), m.group(2)))
        elif line.startswith("- "):
            blocks.append(("bullet", line[2:]))
        elif line == "-":
            blocks.append(("bullet", ""))
        else:
            blocks.append(("p", line))
    return blocks


# 一覧表の空行を足す（行の欄は .md のまま。行数だけ増やす）。Excel は表の1列目の見出し→行数
XLSX_ROWS = {
    "御見積書": {"No.": 10, "数量": 3},
    "見積依頼書_調達先宛": {"No.": 5},
    "検査成績書": {"No.": 10},
    "見積内訳書_社内用": {"工程": 5, "品番": 3},
}
WORD_LIST_ROWS = 3     # Word：見出し行のあとの行が、全セル空の1行だけの一覧表は3行にする


def expand_rows(base, ext, blocks):
    out = []
    for b in blocks:
        if b[0] != "table":
            out.append(b)
            continue
        rows = b[1]
        if ext == "xlsx":
            n = XLSX_ROWS.get(base, {}).get(rows[0][0])
            if n and len(rows) == 2:
                tmpl = rows[1]
                body = [([str(i)] + tmpl[1:]) if rows[0][0] == "No." else list(tmpl) for i in range(1, n + 1)]
                rows = [rows[0]] + body
        elif len(rows) == 2 and not is_kv(rows) and all(blank(c) for c in rows[1]):
            rows = [rows[0]] + [list(rows[1]) for _ in range(WORD_LIST_ROWS)]
        out.append(("table", rows))
    return out


def units(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in text)


def blank(text):
    return not text.strip().strip("　")


def is_kv(rows):
    """True when the first row has an empty cell: the table has no header row (label column only)."""
    return any(blank(c) for c in rows[0]) or rows[0][0] in KV_FIRST_CELLS


def boxed_note(blocks, i):
    kind, text = blocks[i][0], blocks[i][1] if blocks[i][0] != "h" else ""
    nxt = blocks[i + 1][0] if i + 1 < len(blocks) else ""
    return kind == "p" and text.endswith("：") and nxt != "table"


# ---------------------------------------------------------------- Excel
def spans_for(k, n):
    if k == n:
        return [1] * k
    if k == 1:
        return [n]
    if k == 2:
        a = max(1, n // 3)
        return [a, n - a]
    base, rest = divmod(n, k)
    sp = [base] * k
    for j in range(rest):
        sp[1 + j % (k - 1)] += 1
    return sp


def build_xlsx(blocks, base, out):
    ncols = max([len(b[1][0]) for b in blocks if b[0] == "table"] + [4])
    wb = Workbook()
    ws = wb.active
    ws.title = base[:31]
    thin = Side(style="thin", color="000000")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    grey = PatternFill("solid", fgColor="E7E6E6")
    widths = [10] * ncols   # 列幅は、各表の各セルの文字数を、そのセルがまたぐ列で割って決める（10〜20）
    for b in blocks:
        if b[0] != "table":
            continue
        sp = spans_for(len(b[1][0]), ncols)
        for r in b[1]:
            for j, text in enumerate(r):
                c1 = sum(sp[:j])
                for c in range(c1, c1 + sp[j]):
                    widths[c] = max(widths[c], min(20, (units(text) + 3) / sp[j]))
    for j, w in enumerate(widths):
        ws.column_dimensions[get_column_letter(j + 1)].width = w
    total_w = sum(widths)
    ws.sheet_view.showGridLines = False
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.5
    ws.page_margins.top = ws.page_margins.bottom = 0.5

    row = 1
    cell_of = {}

    def put(r, c1, c2, text, font, align, border=None, fill=None, value=None):
        if c2 > c1:
            ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
        for c in range(c1, c2 + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = font
            cell.alignment = align
            if border:
                cell.border = border
            if fill:
                cell.fill = fill
        top = ws.cell(row=r, column=c1)
        top.value = value if value is not None else (None if blank(text) else text)
        return top

    wrap_left = Alignment(wrap_text=True, vertical="top", horizontal="left")

    def lines_for(text, width):
        return max(1, math.ceil(units(text) * 1.1 / max(width, 1)))

    for i, b in enumerate(blocks):
        kind = b[0]
        if kind == "note":
            put(row, 1, ncols, b[1], Font(name=FONT, size=7, color="7F7F7F"), wrap_left)
            ws.row_dimensions[row].height = 11 * lines_for(b[1], total_w * 1.3) + 2
        elif kind == "h":
            size = {1: 16, 2: 12, 3: 11}[b[1]]
            align = Alignment(horizontal="center" if b[1] == 1 else "left", vertical="center")
            put(row, 1, ncols, b[2], Font(name=FONT, size=size, bold=True), align)
            ws.row_dimensions[row].height = {1: 30, 2: 24, 3: 20}[b[1]]
            if b[1] == 2:
                cell_of.setdefault("sections", []).append((row, b[2]))
        elif kind in ("p", "bullet"):
            text = b[1] if kind == "p" else "・" + b[1]
            boxed = boxed_note(blocks, i)
            put(row, 1, ncols, text, Font(name=FONT, size=10), wrap_left, border=box if boxed else None)
            h = 15 * lines_for(text, total_w) + 4
            if boxed:
                h = max(h, 60)
            elif kind == "bullet" and (text.endswith("：") or text == "・"):
                h = max(h, 30)
            ws.row_dimensions[row].height = h
        else:
            row = emit_table(ws, b[1], row, ncols, widths, base, put, box, grey, cell_of)
            ws.row_dimensions[row].height = 6   # 表のあとの間隔（空行。内容は足さない）
            row += 1
            continue
        row += 1
    set_page_breaks(ws, base, row, cell_of.get("sections", []), widths)
    if "total_cell" in cell_of:
        cell_of["total_cell"].value = "=" + cell_of["total"]
    wb.properties.creator = AUTHOR
    wb.properties.lastModifiedBy = AUTHOR
    wb.properties.title = base
    wb.properties.created = FIXED
    wb.properties.modified = FIXED
    wb.save(out)


def set_page_breaks(ws, base, last_row, sections, widths):
    """改ページは節（## の見出し）の直前だけに置く。見出しと表が別のページに分かれないようにする。"""
    width_pt = sum(w * 5.3 + 5 for w in widths)
    scale = min(1.0, 523 / width_pt)
    cap = PAGE_HEIGHT_PT / scale
    height = lambda a, b: sum(ws.row_dimensions[r].height or 15 for r in range(a, b + 1))
    ends = [r - 1 for r, _ in sections[1:]] + [last_row]
    acc = height(1, sections[0][0] - 1) if sections else 0
    for (start, title), end in zip(sections, ends):
        h = height(start, end)
        if (title in FORCED_BREAK_BEFORE.get(base, ())) or (acc > 0 and acc + h > cap):
            ws.row_breaks.append(Break(id=start - 1))
            acc = 0
        acc += h


def emit_table(ws, rows, row, ncols, widths, base, put, box, grey, cell_of):
    k = len(rows[0])
    sp = spans_for(k, ncols)
    starts = [1 + sum(sp[:j]) for j in range(k)]
    kv = is_kv(rows)
    header = rows[0]
    sign = header in (["作成", "確認", "承認"], ["検査者", "承認者"])
    is_detail = base == "御見積書" and header[0] == "No."
    for ri, cells in enumerate(rows):
        h = 20
        for j, text in enumerate(cells):
            c1, c2 = starts[j], starts[j] + sp[j] - 1
            head = (ri == 0 and not kv) or (kv and j == 0)
            font = Font(name=FONT, size=10, bold=head)
            align = Alignment(wrap_text=True, vertical="center", horizontal="center" if head and not kv else "left")
            value = None
            if base == "御見積書":
                value = quote_value(rows, ri, j, row, starts, cell_of)
            elif base == "見積内訳書_社内用":
                value = cost_value(rows, ri, j, row, starts, cell_of)
            is_no = header[j] == "No." and ri >= 1
            if is_no and text.isdigit():
                value = int(text)
            top = put(row, c1, c2, text, font, align, border=box, fill=grey if head else None, value=value)
            if is_no:
                top.alignment = Alignment(horizontal="center", vertical="center")
            elif value is None and not kv and ri >= 1 and header[j] in NUMBER_COLUMNS.get(base, ()):
                if header[j] in DECIMAL_COLUMNS.get(base, ()):
                    top.number_format = "#,##0.00"
                elif header[j] in QUANTITY_COLUMNS.get(base, ()):
                    top.number_format = "General"
                else:
                    top.number_format = "#,##0"
                top.alignment = Alignment(horizontal="right", vertical="center")
            elif value is not None:
                top.number_format = YEN_FORMAT if base == "御見積書" else '#,##0.00'
                top.alignment = Alignment(horizontal="right", vertical="center")
                if value == "=__TOTAL__":
                    cell_of["total_cell"] = top
            width = sum(widths[c1 - 1:c2])
            pad = 5 if is_detail and ri >= 1 else 6   # 御見積書の明細は10行あるので少し詰め、小計と注記まで1ページ目に収める
            h = max(h, 15 * max(1, math.ceil(units(text) * 1.1 / width)) + pad)
            if blank(text) and not head:
                h = max(h, 20 if is_detail else 22)
        if sign and ri >= 1:
            h = max(h, 42)
        ws.row_dimensions[row].height = h
        row += 1
    if is_detail:
        cell_of["last_item"] = row - 1
    return row


def cost_value(rows, ri, j, row, starts, cell_of):
    """見積内訳書：原価計 = 材料費〜梱包・運賃の SUM、見積単価 = 原価計 + 管理費 + 利益。
    どれかの費目が数でないあいだは空欄にする（SUM は空欄を飛ばすので、一部だけの原価が単価に見えてしまう）。"""
    if rows[0][0] != "項目" or j != 3 or ri < 1:
        return None
    label = rows[ri][0]
    col = get_column_letter(starts[3])
    if label == "材料費":
        cell_of["cost_first"] = row
    elif label.startswith("管理費"):
        cell_of["overhead"] = "%s%d" % (col, row)
    elif label.startswith("利益"):
        cell_of["profit"] = "%s%d" % (col, row)
    elif label == "原価計":
        cell_of["cost_total"] = "%s%d" % (col, row)
        span = "%s%d:%s%d" % (col, cell_of["cost_first"], col, row - 1)
        return '=IF(COUNT(%s)=%d,SUM(%s),"")' % (span, row - cell_of["cost_first"], span)
    elif label == "見積単価":
        parts = (cell_of["cost_total"], cell_of["overhead"], cell_of["profit"])
        return '=IF(AND(%s),%s,"")' % (",".join("ISNUMBER(%s)" % p for p in parts), "+".join(parts))
    return None


def quote_value(rows, ri, j, row, starts, cell_of):
    """御見積書の数式：金額 = 数量 × 単価、小計 = SUM、消費税 = 小計 × 率、税込 = 小計 + 消費税。
    書きかけの明細（品名・数量・単価のどれかがあり、数量か単価が数でない行）があるあいだは、
    小計から合計まで空欄にする（その行の金額が抜けた小計を、見積の総額に見せない）。"""
    header = rows[0]
    col = lambda name: get_column_letter(starts[header.index(name)])
    if header[0] == "No." and ri >= 1 and header[j] == "金額（円）":
        q, p = col("数量") + str(row), col("単価（円）") + str(row)
        cell_of.setdefault("amount_col", get_column_letter(starts[j]))
        cell_of.setdefault("item_col", col("品名・図番（改訂）"))
        cell_of.setdefault("qty_col", col("数量"))
        cell_of.setdefault("price_col", col("単価（円）"))
        cell_of.setdefault("first_item", row)
        # 金額は1円未満を切り捨てる（.md の注記どおり。見えない端数を小計に持ち込まない）。
        # 単価は表示と同じ小数2桁に丸めてから掛ける（33.333… を 33.33 と見せて 33.333… で計算すると、表示の数量×単価と合わない）。
        # 掛け算の結果を先に小数6桁で丸めるのは、100×0.29 が 28.999… になって 28 円に切られるのを防ぐため
        return '=IF(AND(ISNUMBER(%s),ISNUMBER(%s)),ROUNDDOWN(ROUND(%s*ROUND(%s,2),6),0),"")' % (q, p, q, p)
    if header[0] == "件名" and j == 1 and rows[ri][0].startswith("御見積金額"):
        return "=__TOTAL__"      # 合計（税込）のセルへの参照。表の後ろで確定する
    if header[0] == "小計（税抜）" and j == 1:
        label = rows[ri][0]
        v = get_column_letter(starts[1])
        if label.startswith("小計"):
            cell_of["subtotal"] = "%s%d" % (v, row)

            def rng(key):
                return "%s%d:%s%d" % (cell_of[key], cell_of["first_item"], cell_of[key], cell_of["last_item"])
            started = '(%s<>"")+(%s<>"")+(%s<>"")>0' % (rng("item_col"), rng("qty_col"), rng("price_col"))
            unfinished = "SUMPRODUCT((%s)*(1-ISNUMBER(%s)*ISNUMBER(%s)))" % (started, rng("qty_col"), rng("price_col"))
            # 金額が1行もない（雛形のまま）ときも空欄にし、未記入の見積に ￥0 と出さない
            return '=IF(OR(%s>0,COUNT(%s)=0),"",SUM(%s))' % (unfinished, rng("amount_col"), rng("amount_col"))
        if label.startswith("消費税"):
            cell_of["tax"] = "%s%d" % (v, row)
            sub = cell_of["subtotal"]
            return '=IF(ISNUMBER(%s),ROUNDDOWN(%s*%s,0),"")' % (sub, sub, TAX_RATE)
        if label.startswith("合計"):
            cell_of["total"] = "%s%d" % (v, row)
            sub = cell_of["subtotal"]
            return '=IF(ISNUMBER(%s),%s+%s,"")' % (sub, sub, cell_of["tax"])
    return None


# ---------------------------------------------------------------- Word
def set_font(style_or_run, size=None, bold=None, color=None):
    f = style_or_run.font
    f.name = FONT
    rpr = style_or_run.element.get_or_add_rPr() if hasattr(style_or_run.element, "get_or_add_rPr") else style_or_run.element.rPr
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    for a in list(fonts.attrib):
        del fonts.attrib[a]
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(a), FONT)
    if size:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if color is not None:
        f.color.rgb = color


def shade(cell, fill):
    pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pr.append(shd)


def build_docx(blocks, base, out):
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.PORTRAIT
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(18)
    sec.top_margin = sec.bottom_margin = Mm(18)
    body_w = 210 - 36
    normal = doc.styles["Normal"]
    set_font(normal, size=10)
    normal.paragraph_format.space_after = Pt(4)
    for name, size in (("Heading 1", 16), ("Heading 2", 12), ("Heading 3", 11)):
        st = doc.styles[name]
        set_font(st, size=size, bold=True, color=RGBColor(0, 0, 0))
        st.paragraph_format.space_before = Pt(10)
        st.paragraph_format.space_after = Pt(4)
    set_font(doc.styles["List Bullet"], size=10)

    for i, b in enumerate(blocks):
        kind = b[0]
        if kind == "note":
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(b[1])
            set_font(r, size=7.5, color=RGBColor(0x7F, 0x7F, 0x7F))
        elif kind == "h":
            h = doc.add_heading(b[2], level=b[1])
            h.paragraph_format.keep_with_next = True
            if b[1] == 1:
                h.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif kind == "p":
            p = doc.add_paragraph(b[1])
            if i + 1 < len(blocks) and blocks[i + 1][0] == "table":
                p.paragraph_format.keep_with_next = True
            if boxed_note(blocks, i):
                p.paragraph_format.space_after = Pt(42)
        elif kind == "bullet":
            p = doc.add_paragraph(b[1], style="List Bullet")
            if b[1] == "" or b[1].endswith("："):
                p.paragraph_format.space_after = Pt(18)
        else:
            add_table(doc, b[1], body_w)
            gap = doc.add_paragraph()
            gap.paragraph_format.space_after = Pt(0)
            set_font(gap.add_run(""), size=4)
            for r in gap.runs:
                r.font.size = Pt(4)
    cp = doc.core_properties
    cp.author = AUTHOR
    cp.last_modified_by = AUTHOR
    cp.title = base
    cp.created = FIXED
    cp.modified = FIXED
    cp.comments = ""
    cp.keywords = ""
    cp.subject = ""
    cp.category = ""
    cp.revision = 1
    doc.save(out)


def add_table(doc, rows, body_w):
    k = len(rows[0])
    kv = is_kv(rows)
    t = doc.add_table(rows=len(rows), cols=k)
    t.style = "Table Grid"
    t.autofit = False
    weights = []
    for j in range(k):
        u = max(units(r[j]) for r in rows)
        weights.append(min(24, max(8, u)))
    if k == 2:
        weights = [35, 65]
    tot = sum(weights)
    sign = rows[0] in (["作成", "確認", "承認"], ["検査者", "承認者"])
    for ri, cells in enumerate(rows):
        row = t.rows[ri]
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        row.height = Mm(16 if sign and ri >= 1 else 9)
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for j, text in enumerate(cells):
            cell = row.cells[j]
            cell.width = Mm(body_w * weights[j] / tot)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.keep_with_next = ri < len(rows) - 1   # 表を途中で分けない（最終行は除く）
            run = p.add_run("" if blank(text) else text)
            head = (ri == 0 and not kv) or (kv and j == 0)
            set_font(run, size=9, bold=head)
            if head:
                shade(cell, "E7E6E6")
                if not kv:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER


# ---------------------------------------------------------------- 後処理
def rewrite_parts(path):
    """core.xml の日時を固定し、残った作成ツール名を消す。失敗したら作りかけの .tmp と元の出力を消す。"""
    tmp = path + ".tmp"
    try:
        _rewrite_into(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        for p in (tmp, path):
            if os.path.exists(p):
                os.remove(p)
        raise


def _rewrite_into(path, tmp):
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/core.xml":
                s = data.decode("utf-8")
                s = re.sub(r"(<dcterms:(?:created|modified)[^>]*>)[^<]*(</)", r"\g<1>%s\2" % FIXED_ISO, s)
                data = s.encode("utf-8")
            if item.filename == "docProps/app.xml":
                # 作成ツール名（Application）を残さない。中身のない拡張プロパティにする
                data = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"/>').encode("utf-8")
            info = zipfile.ZipInfo(item.filename, date_time=(2026, 11, 25, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = item.external_attr
            zout.writestr(info, data)


def main():
    for base, ext in ASSIGN.items():
        blocks = expand_rows(base, ext, parse_md(os.path.join(FOLDER, base + ".md")))
        out = os.path.join(FOLDER, base + "." + ext)
        (build_xlsx if ext == "xlsx" else build_docx)(blocks, base, out)
        rewrite_parts(out)
        print("作成:", out)


if __name__ == "__main__":
    main()
