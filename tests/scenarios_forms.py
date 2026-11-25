"""Office forms (xlsx / docx) shipped next to the Markdown templates of jp-templates.

Called from run_regression.py. Standard library only (zipfile and xml.etree): the
people who run this pack do not have openpyxl or python-docx, and the forms are
built once on the development PC by tools/build_forms.py.

How the Markdown is compared with the Office file (extraction rules):
  1. "#", "##", "###" lines: the heading text.
  2. Table lines (starting with "|"): the separator row (|---|) is skipped. Every
     cell of every row is taken (item names, the example text and choices in the
     second column, column titles). Cells that are empty after normalisation are
     skipped.
  3. Other non-empty lines (notes, "- " bullet text, checkbox lines): the text,
     with a leading "- " removed.
  4. Comment lines: only the line starting "jp-pack 雛形" and the line starting
     "SPDX-License-Identifier" are taken (the "<!--" and "-->" are removed). The
     SPDX-FileCopyrightText line is not taken: it carries a personal name, which
     must not appear in any part of the Office file.
Normalisation on both sides: every whitespace character, including U+3000, is
removed. Each string must occur in the Office text at least as many times as it
occurs among the strings taken from the .md, so an added row that repeats a name
used elsewhere is caught too. Cells that a formula fills in the Office file ("￥"
alone, or "￥" followed by "＿") and bare numbers are not compared. The Office text
is, for xlsx, every cell value of sheet1 read cell by cell, and for docx, every text
node of word/document.xml (see office_text).
Formulas are checked against the cells their labels name (quote_formula_checks,
cost_formula_checks), not only by their shape.
"""
import html
import io
import os
import re
import zipfile
import xml.etree.ElementTree as ET

TEMPLATES = os.path.join("plugins", "mfg-japan-pack", "skills", "jp-templates", "templates")
ASSIGN = {
    "御見積書": "xlsx",
    "見積内訳書_社内用": "xlsx",
    "見積依頼書_調達先宛": "xlsx",
    "検査成績書": "xlsx",
    "不適合報告書": "docx",
    "是正処置報告書": "docx",
    "8D報告書_日本語版": "docx",
}
REQUIRED = {"xlsx": "xl/workbook.xml", "docx": "word/document.xml"}
AUTHOR = "Skova Digital"
FIXED_TIME = "2026-11-25T00:00:00Z"
# compared in lower case: the author's name and the tools that built the files
FORBIDDEN = ("福西", "fukunishi", "openpyxl", "python-docx")
# any local path the build PC could leave behind: a drive letter path (C:\ or C:/), a file: URL, a Unix home or a
# user folder. A URL scheme such as "http://" does not match: its ":" follows more than one letter and is followed by "//".
# /home/ and /users/ count only at the start of a path (not inside a URL such as https://example.com/home/)
LOCAL_PATH = re.compile(r"(?<![a-z])[a-z]:[\\/](?![\\/])|file:/|(?<![\w.:/-])/(?:home|users)/|\\users\\")


def _norm(s):
    return re.sub(r"\s+", "", s)


def md_items(path):
    """Strings that must be found in the Office file (see the rules in the module comment)."""
    with io.open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    items = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("<!--"):
            body = line[4:].rsplit("-->", 1)[0].strip()
            if body.startswith("jp-pack 雛形") or body.startswith("SPDX-License-Identifier"):
                items.append(body)
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                continue
            items.extend(cells)
            continue
        m = re.match(r"#{1,3}\s+(.*)", line)
        if m:
            items.append(m.group(1))
        elif line.startswith("- "):
            items.append(line[2:])
        elif line != "-":
            items.append(line)
    return [i for i in items if _norm(i)]


def short_items(items, text):
    """Strings from the .md that the Office text lacks, or holds fewer times than the .md does.
    Cells that a formula fills ("￥" alone, or "￥" and "＿") are skipped, and so are bare numbers
    (the No. column of an Excel form holds numbers, not text; extra_checks checks them)."""
    wanted = [_norm(i) for i in items if not re.fullmatch(r"￥＿*|[0-9]+", _norm(i))]
    joined = "\x00".join(wanted)
    return [w for w in dict.fromkeys(wanted) if text.count(w) < joined.count(w)]


def office_text(zf, ext):
    """Normalised body text. xlsx: every cell value of sheet1 in row order, read per cell (the shared
    string table keeps a repeated string only once, so reading that table would undercount repeats).
    docx: every text node of word/document.xml."""
    if ext == "xlsx":
        rows = sheet_rows(zf)
        return _norm("".join(v for r in sorted(rows) for _, v in sorted(rows[r].items(), key=lambda kv: (len(kv[0]), kv[0]))))
    root = ET.fromstring(zf.read("word/document.xml"))
    return _norm("".join(e.text or "" for e in root.iter() if _local(e.tag) == "t"))


def _core(zf):
    root = ET.fromstring(zf.read("docProps/core.xml"))
    return {e.tag.rsplit("}", 1)[-1]: (e.text or "") for e in root}


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def sheet_rows(zf):
    """{row number: {column letter: text or number string}} of xl/worksheets/sheet1.xml.
    A row that has cells but no value still appears (as {}); a row without cells (a spacer) is not listed
    in the result with cells, so table length = consecutive listed rows after the header row."""
    shared = []
    if "xl/sharedStrings.xml" in zf.namelist():
        for si in ET.fromstring(zf.read("xl/sharedStrings.xml")):
            shared.append("".join(e.text or "" for e in si.iter() if _local(e.tag) == "t"))
    rows = {}
    for row in ET.fromstring(zf.read("xl/worksheets/sheet1.xml")).iter():
        if _local(row.tag) != "row":
            continue
        cells = {}
        for c in row:
            if _local(c.tag) != "c":
                continue
            col = re.match(r"[A-Z]+", c.get("r")).group(0)
            v = next((e for e in c if _local(e.tag) == "v"), None)
            text = ""
            if c.get("t") == "inlineStr":
                text = "".join(e.text or "" for e in c.iter() if _local(e.tag) == "t")
            elif v is not None:
                text = shared[int(v.text)] if c.get("t") == "s" else (v.text or "")
            cells[col] = text
        if cells:
            rows[int(row.get("r"))] = cells
    return rows


def cell_formats(zf):
    """{cell ref: (number format code, horizontal alignment)} from xl/styles.xml and sheet1.xml."""
    st = ET.fromstring(zf.read("xl/styles.xml"))
    codes = {"0": "General", "3": "#,##0", "4": "#,##0.00"}   # built-in number formats that openpyxl writes by id
    xfs = []
    for e in st.iter():
        if _local(e.tag) == "numFmt":
            codes[e.get("numFmtId")] = e.get("formatCode")
        elif _local(e.tag) == "cellXfs":
            for xf in e:
                al = next((a for a in xf if _local(a.tag) == "alignment"), None)
                xfs.append((xf.get("numFmtId", "0"), al.get("horizontal") if al is not None else None))
    out = {}
    for c in ET.fromstring(zf.read("xl/worksheets/sheet1.xml")).iter():
        if _local(c.tag) == "c":
            fid, hor = xfs[int(c.get("s", "0"))]
            out[c.get("r")] = (codes.get(fid, fid), hor)
    return out


def row_breaks(zf):
    return [int(b.get("id")) for b in ET.fromstring(zf.read("xl/worksheets/sheet1.xml")).iter()
            if _local(b.tag) == "brk" and b.get("man") == "1"]


# thousands separator with 0 or 2 decimals, or General (quantities: 1.5 kg must not show as 2)
NUMBER_FORMAT = re.compile(r"#,##0(\.00)?(;-#,##0(\.00)?;)?|General")


def number_cells_ok(rows, fmts, header_row, col_of_text, count):
    """Cells (of the `count` under header_row in the columns holding col_of_text) that are not a thousands-separated
    number format with 0 or 2 decimals (NUMBER_FORMAT, whole code) or not right aligned. Empty list = all good."""
    bad = []
    for text in col_of_text:
        col = next(c for c, v in rows[header_row].items() if v == text)
        for r in range(header_row + 1, header_row + 1 + count):
            fmt, hor = fmts.get("%s%d" % (col, r), (None, None))
            if not (NUMBER_FORMAT.fullmatch(str(fmt)) and hor == "right"):
                bad.append(("%s%d" % (col, r), fmt, hor))
    return bad


def format_cells_bad(rows, fmts, header_row, text, count, code):
    """Cells under header_row in the column titled `text` whose number format is neither `code` nor the
    formula-cell form "code;-code;" (which shows zero as blank)."""
    col = next(c for c, v in rows[header_row].items() if v == text)
    allowed = (code, "%s;-%s;" % (code, code))
    out = []
    for r in range(header_row + 1, header_row + 1 + count):
        fmt = fmts.get("%s%d" % (col, r), (None, None))[0]
        if fmt not in allowed:
            out.append(("%s%d" % (col, r), fmt))
    return out


def table_length(rows, header_text):
    """Number of data rows under the header row whose column A is header_text (None if no such table)."""
    start = next((r for r, c in sorted(rows.items()) if c.get("A") == header_text), None)
    if start is None:
        return None
    n = 0
    while start + 1 + n in rows:
        n += 1
    return n


def docx_row_counts(zf):
    root = ET.fromstring(zf.read("word/document.xml"))
    return [sum(1 for e in t if _local(e.tag) == "tr") for t in root.iter() if _local(t.tag) == "tbl"]


def docx_split_problems(zf):
    """Word tables must not split: every row has cantSplit, every row but the last keeps with the next
    (keepNext in every paragraph of every cell), and a non-empty paragraph just before a table keeps with it."""
    body = next(e for e in ET.fromstring(zf.read("word/document.xml")) if _local(e.tag) == "body")
    kids = list(body)
    bad = []
    for i, t in enumerate(kids):
        if _local(t.tag) != "tbl":
            continue
        trs = [e for e in t if _local(e.tag) == "tr"]
        for n, tr in enumerate(trs):
            if not any(_local(e.tag) == "cantSplit" for e in tr.iter()):
                bad.append("表%d 行%d に cantSplit がない" % (i, n))
            if n < len(trs) - 1:
                for p in (e for e in tr.iter() if _local(e.tag) == "p"):
                    if not any(_local(e.tag) == "keepNext" for e in p.iter()):
                        bad.append("表%d 行%d の段落に keepNext がない" % (i, n))
                        break
        prev = kids[i - 1] if i else None
        if prev is not None and _local(prev.tag) == "p" and "".join(e.text or "" for e in prev.iter() if _local(e.tag) == "t").strip():
            if not any(_local(e.tag) == "keepNext" for e in prev.iter()):
                bad.append("表%d の直前の段落に keepNext がない" % i)
    return bad


def md_headings(path):
    with io.open(path, encoding="utf-8") as f:
        return [(len(m.group(1)), m.group(1), m.group(2)) for m in (re.match(r"(#{1,3})\s+(.*)", l.strip()) for l in f) if m]


def md_expected_docx_rows(path):
    """Row count of every table in the .md; a list table (header row, one data row, every data cell empty) gets 3 data rows."""
    with io.open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    tables, cur = [], None
    for raw in lines:
        line = raw.strip()
        if not line.startswith("|"):
            cur = None
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            continue
        if cur is None:
            cur = []
            tables.append(cur)
        cur.append(cells)
    out = []
    for t in tables:
        head_blank = any(not _norm(c) for c in t[0])
        if not head_blank and len(t) == 2 and all(not _norm(c) for c in t[1]):
            out.append(4)
        else:
            out.append(len(t))
    return out


def extra_checks(base, ext, zf, md, check):
    name = "%s.%s" % (base, ext)
    if ext == "docx":
        want = md_expected_docx_rows(md)
        got = docx_row_counts(zf)
        bad = docx_split_problems(zf)
        check("%s の表は行の途中で分かれず、表と直前の見出しが同じページに置かれる" % name, not bad, bad[:3])
        check("%s の一覧表は、空行1行の表が3行に、ほかの表は .md の行数のまま" % name, got == want, (got, want))
        return
    rows = sheet_rows(zf)
    heads = {_norm(h[2]) for h in md_headings(md)}
    brk = row_breaks(zf)
    bad = [b for b in brk if _norm(" ".join(rows.get(b + 1, {}).values())) not in heads]
    check("%s の改ページは、節の見出しの直前だけに置かれる" % name, not bad, bad)
    if base == "見積内訳書_社内用":
        check("見積内訳書_社内用.xlsx の改ページがある（節の途中で切れないように置く）", len(brk) >= 1, brk)
    wants = {"御見積書": (("No.", 10), ("数量", 3)),
             "見積依頼書_調達先宛": (("No.", 5),),
             "検査成績書": (("No.", 10),),
             "見積内訳書_社内用": (("工程", 5), ("品番", 3))}.get(base, ())
    for head, n in wants:
        got = table_length(rows, head)
        check("%s の「%s」の表が %d 行" % (name, head, n), got == n, got)
        if head == "No.":
            top = min([k for k, c in rows.items() if c.get("A") == "No."] or [0])
            nums = [rows[r]["A"] for r in sorted(rows) if r > top][:n]
            check("%s の No. が 1 から %d" % (name, n), nums == [str(i) for i in range(1, n + 1)], nums)
    if base == "検査成績書":
        n = sum(1 for c in rows.values() for v in c.values() if v == "合・否")
        check("検査成績書.xlsx の判定の欄が 10 行とも「合・否」", n == 10, n)
    if base in ("御見積書", "見積内訳書_社内用"):
        fmts0 = cell_formats(zf)
        hidden = [(ref, fmts0.get(ref, (None, None))[0]) for ref in sorted(cell_formulas(zf))
                  if str(fmts0.get(ref, (None, None))[0]).endswith(";")]
        check("%s の式のセルは、計算した 0 を表示する書式（ゼロの区分が空でない）" % name, not hidden, hidden[:3])
    if base == "御見積書":
        quote_formula_checks(rows, cell_formulas(zf), check)
        fmts = cell_formats(zf)
        h = next(r for r, c in rows.items() if c.get("A") == "No.")
        bad = number_cells_ok(rows, fmts, h, ("数量", "単価（円）"), 10)
        check("御見積書.xlsx の明細の数量・単価の列が数値の書式で右寄せ", not bad, bad[:3])
        bad = format_cells_bad(rows, fmts, h, "数量", 10, "General")
        check("御見積書.xlsx の明細の数量が小数もそのまま見える（General。1.5 を 2 と見せない）", not bad, bad[:3])
        bad = format_cells_bad(rows, fmts, h, "単価（円）", 10, "#,##0.00")
        check("御見積書.xlsx の明細の単価が小数2桁まで見える（#,##0.00）", not bad, bad[:3])
        h2 = next(r for r, c in rows.items() if c.get("A") == "数量")
        bad = number_cells_ok(rows, fmts, h2, ("数量", "単価（円）"), 3)
        check("御見積書.xlsx の数量別単価の表の数量・単価が数値の書式で右寄せ", not bad, bad[:3])
        bad = format_cells_bad(rows, fmts, h2, "数量", 3, "General")
        check("御見積書.xlsx の数量別単価の表の数量が小数もそのまま見える（General）", not bad, bad[:3])
        bad = format_cells_bad(rows, fmts, h2, "単価（円）", 3, "#,##0.00")
        check("御見積書.xlsx の数量別単価の表の単価が小数2桁まで見える（#,##0.00）", not bad, bad[:3])
        brk = row_breaks(zf)
        term = next(r for r, c in rows.items() if c.get("A") == "取引条件")
        last = max(r for r, c in rows.items() if "1円未満は切り捨て" in " ".join(c.values()))
        check("御見積書.xlsx の 1 ページ目が 取引条件 の前（小計〜端数の注記まで）で区切れる",
              brk == [term - 1] and last == term - 1, (brk, term, last))
        check("御見積書.xlsx に金額と消費税の端数処理の注記がある", "金額と消費税の1円未満は切り捨て（工場の決まりに合わせて変える）" in " ".join(v for c in rows.values() for v in c.values()))
        check("御見積書.xlsx に、書きかけの明細があると小計と合計が出ない注記がある",
              "数量か単価が抜けた明細の行があると、小計、消費税、合計は空欄のまま" in " ".join(v for c in rows.values() for v in c.values()))
    if base == "見積内訳書_社内用":
        h = next(r for r, c in rows.items() if c.get("A") == "項目")
        bad = number_cells_ok(rows, cell_formats(zf), h, ("金額（円）",), 10)
        check("見積内訳書_社内用.xlsx の金額の列が数値の書式で右寄せ", not bad, bad[:3])
        bad = format_cells_bad(rows, cell_formats(zf), h, "金額（円）", 10, "#,##0.00")
        check("見積内訳書_社内用.xlsx の金額（1個あたり）が小数2桁まで見える（#,##0.00）", not bad, bad[:3])
        cost_formula_checks(rows, cell_formulas(zf), check)
        check("見積内訳書_社内用.xlsx に、該当しない費目は 0 と書く注記がある",
              "該当しない費目は 0 と書く（空欄や「なし」の費目があると、原価計と見積単価は空欄のまま）" in " ".join(v for c in rows.values() for v in c.values()))


def cell_formulas(zf):
    """{cell ref: formula without the leading "="} of xl/worksheets/sheet1.xml."""
    out = {}
    for c in ET.fromstring(zf.read("xl/worksheets/sheet1.xml")).iter():
        if _local(c.tag) == "c":
            f = next((e for e in c if _local(e.tag) == "f"), None)
            if f is not None:
                out[c.get("r")] = f.text or ""
    return out


def _col_of(rows, row, text):
    return next((c for c, v in rows.get(row, {}).items() if v == text), None)


def _row_of(rows, text, col="A"):
    return next((r for r, c in sorted(rows.items()) if c.get(col) == text), None)


def _formula_in_row(formulas, row):
    """(ref, formula) of the single formula cell in `row`, or (None, None)."""
    found = [(ref, f) for ref, f in formulas.items() if int(re.sub(r"[A-Z]+", "", ref)) == row]
    return found[0] if len(found) == 1 else (None, None)


def quote_formula_checks(rows, formulas, check):
    """御見積書.xlsx: every formula points at the cells the .md labels name (not only the right shape)."""
    h = _row_of(rows, "No.")
    item, qty, price, amt = (_col_of(rows, h, t) for t in ("品名・図番（改訂）", "数量", "単価（円）", "金額（円）"))
    data = range(h + 1, h + 11)

    def rng(c):
        return "%s%d:%s%d" % (c, data[0], c, data[-1])
    want = {"%s%d" % (amt, r): 'IF(AND(ISNUMBER(%s%d),ISNUMBER(%s%d)),ROUNDDOWN(ROUND(%s%d*ROUND(%s%d,2),6),0),"")' % (qty, r, price, r, qty, r, price, r)
            for r in data}
    bad = [(ref, formulas.get(ref)) for ref, f in want.items() if formulas.get(ref) != f]
    check("御見積書.xlsx の金額の式が 10 行とも、同じ行の 数量×単価（表示どおり小数2桁に丸めた単価）の1円未満切り捨て（掛け算の誤差を小数6桁で丸めてから）", not bad, bad[:3])
    sub_ref, sub_f = _formula_in_row(formulas, _row_of(rows, "小計（税抜）"))
    want_sub = ('IF(OR(SUMPRODUCT(((%s<>"")+(%s<>"")+(%s<>"")>0)*(1-ISNUMBER(%s)*ISNUMBER(%s)))>0,COUNT(%s)=0),"",SUM(%s))'
                % (rng(item), rng(qty), rng(price), rng(qty), rng(price), rng(amt), rng(amt)))
    check("御見積書.xlsx の小計（税抜）が 明細 10 行の金額の SUM で、書きかけの行（品名・数量・単価のどれかがあり、数量か単価が数でない）があるか、金額が1行もなければ空欄",
          sub_f == want_sub, (sub_ref, sub_f))
    tax_ref, tax_f = _formula_in_row(formulas, _row_of(rows, "消費税（10%）"))
    check("御見積書.xlsx の消費税（10%）が ROUNDDOWN(小計*0.1,0)（小計が空欄なら空欄）",
          sub_ref is not None and tax_f == 'IF(ISNUMBER(%s),ROUNDDOWN(%s*0.1,0),"")' % (sub_ref, sub_ref), (tax_ref, tax_f))
    tot_ref, tot_f = _formula_in_row(formulas, _row_of(rows, "合計（税込）"))
    check("御見積書.xlsx の合計（税込）が 小計＋消費税（小計が空欄なら空欄）",
          tax_ref is not None and tot_f == 'IF(ISNUMBER(%s),%s+%s,"")' % (sub_ref, sub_ref, tax_ref), (tot_ref, tot_f))
    top_ref, top_f = _formula_in_row(formulas, _row_of(rows, "御見積金額（税込）"))
    check("御見積書.xlsx の御見積金額（税込）が、合計（税込）のセルを参照する式",
          tot_ref is not None and top_f == tot_ref, (top_ref, top_f))
    check("御見積書.xlsx の式は、上の 14 個だけ", len(formulas) == 14, sorted(formulas))


def cost_formula_checks(rows, formulas, check):
    """見積内訳書_社内用.xlsx: 原価計 = SUM of the 6 cost rows, 見積単価 = 原価計 + 管理費 + 利益."""
    h = _row_of(rows, "項目")
    amt = _col_of(rows, h, "金額（円）")
    first, last = _row_of(rows, "材料費"), _row_of(rows, "梱包・運賃")
    cost_ref, cost_f = _formula_in_row(formulas, _row_of(rows, "原価計"))
    span = "%s%d:%s%d" % (amt, first or 0, amt, last or 0)
    check("見積内訳書_社内用.xlsx の原価計が 材料費〜梱包・運賃 の金額の SUM（6行。どれかが数でなければ空欄）",
          first is not None and last is not None and last - first == 5
          and cost_f == 'IF(COUNT(%s)=6,SUM(%s),"")' % (span, span), (cost_ref, cost_f))
    fee, profit = (next((r for r, c in sorted(rows.items()) if c.get("A", "").startswith(t)), None) for t in ("管理費", "利益"))
    unit_ref, unit_f = _formula_in_row(formulas, _row_of(rows, "見積単価"))
    fee_ref, profit_ref = "%s%d" % (amt, fee or 0), "%s%d" % (amt, profit or 0)
    check("見積内訳書_社内用.xlsx の見積単価が 原価計＋管理費＋利益 の金額（どれかが数でなければ空欄）",
          cost_ref is not None and unit_f == 'IF(AND(ISNUMBER(%s),ISNUMBER(%s),ISNUMBER(%s)),%s+%s+%s,"")'
          % (cost_ref, fee_ref, profit_ref, cost_ref, fee_ref, profit_ref), (unit_ref, unit_f))
    check("見積内訳書_社内用.xlsx の式は、上の 2 個だけ", len(formulas) == 2, sorted(formulas))


WORK_RULES = os.path.join("plugins", "mfg-japan-pack", "skills", "jp-export-prep", "reference", "work-folder-CLAUDE.md")
SKILL = os.path.join("plugins", "mfg-japan-pack", "skills", "jp-templates", "SKILL.md")
EXPORT_SKILL = os.path.join("plugins", "mfg-japan-pack", "skills", "jp-export-prep", "SKILL.md")
MANUAL = "使い方の手順書.md"
RULE_PHRASES = (
    (WORK_RULES, "8. **Word や Excel のファイルを作るために、外から部品を持ち込まない。**"),
    (WORK_RULES, "標準の Python（zipfile）で Office ファイルの中身を直接書き換えて、写しを作ることもしない"),
    (WORK_RULES, "9. **工場の様式が Excel のときは、書類の写しもその Excel から作る。**"),
    (WORK_RULES, "様式のファイルそのものは書き換えない。"),
    (WORK_RULES, "計算式のセル（金額、小計、消費税、合計など）には値を書き込まず、式のまま残す。"),
    (WORK_RULES, "担当者に Excel で開いて計算の結果を確かめてもらう"),
    (WORK_RULES, "見積内訳書（社内用）の写しは社内だけで使い、客先に出す書類に添えない。"),
    (SKILL, "作業フォルダの決まりの 9 により、その Excel から写しを作る"),
    (SKILL, "作業フォルダの決まりの 8。パッケージは入れない"),
    (SKILL, "作業フォルダの `CLAUDE.md` に決まりの 8 と 9 があるかを確かめる"),
    (EXPORT_SKILL, "作業フォルダの決まりをパックの新しい版に合わせて"),
    (MANUAL, "作業フォルダの決まりをパックの新しい版に合わせて"),
)


def rule_checks(root, check):
    print("\n[帳票の Excel / Word] 写しの作り方の決まり（作業フォルダの決まり 8 と 9、SKILL からの参照）")
    texts = {}
    for rel, phrase in RULE_PHRASES:
        if rel not in texts:
            with io.open(os.path.join(root, rel), encoding="utf-8") as f:
                texts[rel] = f.read()
        check("%s に「%s」" % (os.path.basename(rel), phrase), phrase in texts[rel])


def all_scenarios(root, check):
    rule_checks(root, check)
    print("\n[帳票の Excel / Word] 雛形の .md ごとに、割り当てどおりの Office ファイルが同梱されている")
    folder = os.path.join(root, TEMPLATES)
    for base, ext in ASSIGN.items():
        md = os.path.join(folder, base + ".md")
        office = os.path.join(folder, base + "." + ext)
        check("%s.md がある" % base, os.path.isfile(md))
        other = "docx" if ext == "xlsx" else "xlsx"
        check("%s.%s がある（%s ではない）" % (base, ext, other),
              os.path.isfile(office) and not os.path.exists(os.path.join(folder, base + "." + other)))
        if not os.path.isfile(office) or not os.path.isfile(md):
            continue
        try:
            zf = zipfile.ZipFile(office)
        except zipfile.BadZipFile as e:
            check("%s.%s が zip として開ける" % (base, ext), False, e)
            continue
        with zf:
            try:
                intact = zf.testzip() is None
            except (zipfile.BadZipFile, OSError):
                intact = False
            check("%s.%s が開けて %s がある" % (base, ext, REQUIRED[ext]),
                  intact and REQUIRED[ext] in zf.namelist(), zf.namelist()[:5])
            try:
                missing = short_items(md_items(md), office_text(zf, ext))
            except (KeyError, ET.ParseError, AttributeError, ValueError) as e:
                missing = [repr(e)]
            check("%s.%s に .md の見出し、項目名、表の中身が全部ある（同じ語の回数も足りる）" % (base, ext), not missing, missing[:3])
            try:
                core = _core(zf)
            except (KeyError, ET.ParseError) as e:
                check("%s.%s の作成者・最終更新者が %s" % (base, ext, AUTHOR), False, e)
                continue
            check("%s.%s の作成者・最終更新者が %s" % (base, ext, AUTHOR),
                  core.get("creator") == AUTHOR and core.get("lastModifiedBy") == AUTHOR, core)
            check("%s.%s のタイトルが書類名、日時が固定" % (base, ext),
                  base in core.get("title", "") and core.get("created") == FIXED_TIME
                  and core.get("modified") == FIXED_TIME, core)
            # Japanese text in the xlsx parts is stored as character references (&#31119;), so unescape first
            parts = {n: html.unescape(zf.read(n).decode("utf-8", "replace")).lower() for n in zf.namelist()}
            leaks = sorted({w for t in parts.values() for w in FORBIDDEN if w in t}
                           | {"%s: %s" % (n, m.group(0)) for n, t in parts.items() for m in LOCAL_PATH.finditer(t)})
            check("%s.%s のどの部品にも個人名・作成ツール名・ローカルパスがない" % (base, ext), not leaks, leaks)
            try:
                extra_checks(base, ext, zf, md, check)
            except (StopIteration, TypeError, KeyError, ValueError, IndexError, AttributeError, ET.ParseError) as e:
                # a label the layout checks look for is missing: report it as one failure, keep the run going
                check("%s.%s の形の検査が、必要な項目名を見つけられた" % (base, ext), False, repr(e))
