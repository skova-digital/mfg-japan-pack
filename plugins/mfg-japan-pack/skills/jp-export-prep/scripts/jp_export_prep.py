#!/usr/bin/env python3
"""Japanese plant exports -> the files Claude for Manufacturing recognises.

    python3 -I jp_export_prep.py --config jp-pack.json
    python3 -I jp_export_prep.py --config jp-pack.json --check [--profile plant-context.md] [--base <base plugin folder>]

One settings file, jp-pack.json in the plant's working folder, says where the
exports are, where the prepared files go, the plant's time zone, who confirmed
what each column means, and how each export maps to the plugin's columns. The
script reads each CSV as UTF-8 (BOM or not) or Shift_JIS (cp932) and writes
UTF-8 CSVs with the plugin's canonical column names. The source files are never
modified. It refuses to convert when nobody has confirmed the mapping.

The prepared folder is rebuilt on every run, so a file that failed tonight is
absent tonight instead of silently carrying last night's rows.

Column specs in "outputs": a plain string copies that column,
{"sub": [a, b]} is a - b, {"div": [a, n]} is a / n,
{"join": [...], "sep": s} joins the columns' text, {"value": x} is a constant.
Per rule, "pick": "latest" uses only the export with the newest date in its
file name (an export that carries several days per file), "all" uses every
match (one day per file). Standard library only. Exit 0 clean, 1 converted with
problems, 2 nothing usable.
"""
import argparse
import collections
import csv
import datetime
import fnmatch
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import sys
import traceback

ENCODINGS = ("utf-8-sig", "cp932")
csv.field_size_limit(16 * 1024 * 1024)   # a long remarks cell (a pasted log) must not stop the night
BASE_FIELD_LIMIT = 131072      # Python's default csv field limit, which the base engine reads with:
                               # a longer value may sit in an export column the mapping does not use,
                               # but never in a column the pack writes for the base engine
RECORD_SUFFIX = ".run.json"    # the run record sits beside the prepared folder, not in it:
                               # the base engine lists every file in the folder it reads

# code -> (what it means, what to do). The handbook's troubleshooting table is
# keyed by these codes.
PROBLEMS = {
    "P01": ("設定ファイル jp-pack.json が読めません", "ファイルの場所と、JSON の書き間違い（かっこ、カンマ）を確かめる"),
    "P02": ("対応表が未確認です（confirmed に、答えた人と日付と答えがありません）", "確認の質問に工場の担当者が答えてから、confirmed を書いて保存する"),
    "P03": ("書き出しフォルダがありません", "jp-pack.json の exports と、実際のフォルダを確かめる"),
    "P04": ("規則に合う書き出しがありません", "書き出しが届いているか、ファイル名の決まりが変わっていないかを確かめる"),
    "P05": ("書き出しを読めません（UTF-8 でも Shift_JIS でもない、または空）", "元のファイルを開いて中身を確かめる"),
    "P06": ("対応表の列が、書き出しの見出しにありません", "書き出しの1行目を見る。生産管理ソフトの更新で列名が変わったなら対応表を直す"),
    "P07": ("数として読めない値があります", "その列に文字や記号が入っていないかを確かめる"),
    "P08": ("同じ日付の行が、2つ以上の書き出しから来ています", "1ファイルに何日分入るかを確かめ、pick を latest にするか、古い書き出しを別のフォルダへ移す"),
    "P09": ("良品数が負になる行があります", "実績数が良品だけの数か、不良を含む加工数かを工場に確かめ直す"),
    "P10": ("終了が開始より前の停止があります", "日をまたぐ停止の記録の付け方を工場に聞く"),
    "P11": ("変換後のフォルダを安全に作り直せません", "prepared に、書き出しフォルダや他の用途のフォルダを指定していないかを確かめる"),
    "P12": ("最新の1本を選べません（ファイル名に日付がない書き出し、または同じ日付の書き出しが複数あります）", "古い書き出しを別のフォルダへ移すか、pick を all にする"),
    "P13": ("書き出しの見出しに、同じ列名が2つあります", "元のファイルの1行目を確かめる"),
    "P14": ("同じ出力に入る書き出しの列の並びが食い違っています", "対応表の、同じ出力に向けた規則の columns をそろえる"),
    "P15": ("対応表の出力ファイル名が正しくありません", "file にはフォルダを含めず、.csv で終わるファイル名だけを書く"),
    "P16": ("書き出しのファイル名の日付がそろっていません（届いていない書き出しがある可能性）", "日付の古いほうの書き出しが、昨夜出力されたかを確かめる。古い書き出しで出した数字は前の日のもの"),
    "P17": ("見出しより列の多い行があります（引用符のないカンマなどで列がずれています）", "元の書き出しのその行を見る。数字の桁区切りのカンマは、書き出しの設定で外すか引用符で囲んでもらう。1行目が表題（帳票名や出力日時）なら、書き出しの設定で外してもらう。この書き出しは使っていない"),
    "P18": ("合計や小計の行があります（その行は除いて変換しました）", "書き出しの設定で合計行を出さないようにしてもらう。除いた行の数は詳細に出る"),
    "P19": ("日付や時刻として読めない値があります（本体はその行を集計から外すか、時刻のない開始を0時、読めない終了を継続中として読み違えます）",
            "元の書き出しのその列を見る。空欄、2桁の年、月日だけ、時刻だけ、日付だけの開始や終了、実在しない日付や時刻（2月30日、午前13時）がないかを確かめる。直るまで、その行に関わる数字は使わない"),
    "P20": ("想定していない誤りで変換を止めました", "詳細を Claude に見せて原因を調べる。前回の変換後フォルダは消し、この晩は失敗として記録した"),
    "P21": ("値が欠けている行があります（途中で切れた行、または数量が空）", "元の書き出しのその行を見る。不良がゼロの日に空欄で出る書き出しなら、0 で出してもらうか対応表を工場と見直す"),
    "P22": ("見出しだけで、データの行がない書き出しがあります", "書き出しが空のまま届いていないか、その日の稼働がなかったかを確かめる"),
    "P23": ("同じ日の同じ直に、同じ作業指示番号の行が2つ以上あります（本体はこれを重複として報告します）",
            "書き出しに直（シフト）の列があれば、対応表の shift に足す。なければ、同じ指示を同じ日に分けて記録する理由と、書き出しを二重に連結していないかを工場に確かめる。作業指示番号の値は書き換えない（生産管理ソフトの指示と結び付かなくなる）"),
    "P24": ("対応表が、工場の人が確かめたときから変わっています（数字は確かめていない読み方で出ています）",
            "変えた点を工場の人に見せて確かめてもらい、答えを confirmed の answers に足して、--seal で記録し直す"),
    "P25": ("本体が読めない長さの値があります（131072 文字を超える）。その書き出しは使っていません",
            "元の書き出しのその列を見る。長い文を入れる列（備考など）なら、その列を対応表から外す"),
}
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
PACK_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *[os.pardir] * 5))
PINNED = os.path.join(PACK_ROOT, "base-pinned")     # the pack's own copy of the base it was verified against
REGRESSION = os.path.join(PACK_ROOT, "tests", "run_regression.py")
# What the pack was verified against is a fact about the pack, not about a plant,
# so it lives in one file beside the pack's scripts (never in a plant's jp-pack.json).
BASE_TESTED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reference", "base-tested.json")

DATE_COLUMNS = {"production_day", "plan_date", "started_at", "ended_at", "opened_date",
                "closed_date", "due_date", "promised_date", "found_at", "recorded_at"}
DAY_KEYS = ("production_day", "plan_date", "started_at")
# the engine reads these as a day from their first ten characters (parse_day), whatever follows:
# "2026-11-20T00:00:00.0000000" is 11/20 to the engine, so it is checked the same way here
WHOLE_DAY_COLUMNS = {"production_day", "plan_date"}   # one of these says which day a row belongs to
ERAS = {"令和": 2018, "R": 2018, "平成": 1988, "H": 1988}
DATE_RE = re.compile(
    r"^\s*(?:(?P<era>令和|平成|R|H)\s*(?P<ey>元|\d{1,2})|(?P<y>\d{4}))\s*[/\-.年]\s*"
    r"(?P<m>\d{1,2})\s*[/\-.月]\s*(?P<d>\d{1,2})\s*日?"
    r"(?:\s*(?:\([^)]*\)|（[^）]*）))?"
    r"(?:\s+(?P<H>\d{1,2})\s*[:時]\s*(?P<M>\d{1,2})\s*分?(?:\s*[:]\s*(?P<S>\d{2}))?)?\s*$")
YMD8_RE = re.compile(r"^\s*((?:19|20)\d{2})(\d{2})(\d{2})(\s+\d{1,2}\s*[:時].*)?\s*$")
NUMERIC_COLUMNS = re.compile(r"^(qty_\w+|planned_\w+|run_min_per_unit|minutes|std_cost)$")
# A standard cost in yen as a plant writes it: ¥1,250 / ￥1,250 / 1,250円. In Shift_JIS the yen
# sign is byte 0x5C, which cp932 reads as a backslash, so that is a yen sign here too. The engine
# multiplies the number as it is and converts no currency; any other unit stays unreadable (P07).
YEN_MARK = re.compile(r"^\s*[¥￥\\]\s*|\s*円\s*$")
MONEY_COLUMNS = {"std_cost"}
THOUSANDS = re.compile(r"^-?\d{1,3}(,\d{3})+(\.\d+)?$")
NAME_DATE = re.compile(r"(19|20)\d{6}")


class Stop(Exception):
    """A problem that ends one file's conversion, or the whole run."""

    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code, self.detail = code, detail


def problem(code, detail=""):
    what, todo = PROBLEMS[code]
    return {"code": code, "what": what, "detail": detail, "do": todo}


def read_rows(path):
    """(encoding, header, rows, short rows, digest of the bytes read)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:          # held open by another program, or not a file
        raise Stop("P05", "%s（%s）" % (os.path.basename(path), e.strerror or type(e).__name__))
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Stop("P05", os.path.basename(path))
    name = os.path.basename(path)
    try:
        # strict: an unclosed quote must not swallow the rows after it into one cell
        rows = list(csv.reader(io.StringIO(text.replace("\r\n", "\n").replace("\r", "\n")), strict=True))
    except csv.Error as e:
        raise Stop("P05", "%s（CSV の形が壊れています。引用符が閉じていない行などがないか: %s）" % (name, e))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise Stop("P05", name + "（空）")
    header = [h.strip() for h in rows[0]]
    while header and header[-1] == "":            # Excel often saves empty columns after the last heading
        header.pop()
    dup = sorted({h for h in header if header.count(h) > 1})
    if dup:
        raise Stop("P13", "%s: %s" % (name, "、".join(h or "（空の列名）" for h in dup)))
    n = len(header)
    # A row with more cells than the header has shifted columns (an unquoted
    # comma in a number or a reason): every value after the comma is in the
    # wrong column, so the file is not used. Empty trailing cells are harmless.
    over = [i for i, r in enumerate(rows[1:], 2) if len(r) > n and any(c.strip() for c in r[n:])]
    if over:
        raise Stop("P17", "%s の %d 行目%s" % (name, over[0], "ほか %d 行" % (len(over) - 1) if len(over) > 1 else ""))
    # A short row (a footer, a line cut off in transfer) is padded so a missing
    # cell reads as blank, and counted so the report says so (P21).
    short = sum(1 for r in rows[1:] if len(r) < n)
    return enc, header, [dict(zip(header, ([c.strip() for c in r] + [""] * n)[:n])) for r in rows[1:]], short, \
        hashlib.sha256(raw).hexdigest()[:16]


# Full-width digits and signs only. NFKC would also turn ² into 2 and ⑩ into 10.
FULLWIDTH = str.maketrans("０１２３４５６７８９．，－＋／：　（）", "0123456789.,-+/: ()")
PLAIN_NUMBER = re.compile(r"^[+-]?(\d{1,15}(\.\d*)?|\.\d{1,15})$")     # 10, +10, -3, 1.5, .5, 1.


def plain_number(text, col):
    """The cell as a number, or P07.

    Full-width digits are folded; "1,920" (thousands) loses its commas but "1,5"
    (a decimal comma, or a shifted cell) is refused; ▲5, △5, −5 and (5) are -5.
    Anything else (², ⑩, 1e3, 1_000, a unit) is not read as a number."""
    t = text.translate(FULLWIDTH).strip().replace("−", "-")
    neg = False
    if t[:1] in ("▲", "△"):
        neg, t = True, t[1:].strip()
    elif len(t) > 2 and t[0] == "(" and t[-1] == ")":
        neg, t = True, t[1:-1].strip()
    if "," in t:
        if not THOUSANDS.match(t):
            raise Stop("P07", "列「%s」の値「%s」" % (col, text))
        t = t.replace(",", "")
    if not PLAIN_NUMBER.match(t) or (neg and t.startswith(("-", "+"))):
        raise Stop("P07", "列「%s」の値「%s」" % (col, text))
    x = float(t)
    return -x if neg else x


def number(text, col):
    return plain_number(text, col)


def fmt(x):
    if float(x).is_integer():
        return str(int(x))
    s = ("%.10f" % x).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def iso_date(text):
    """'2026/11/20', '2026年11月20日', '令和8年11月20日', 'R8.11.20 9:40' -> ISO.

    A form it does not know, or a date that does not exist (13月, 令和0年),
    passes through unchanged. "25:30" on a plant's day is 01:30 the next day.
    """
    text = engine_time(clock_24h(text.translate(FULLWIDTH).strip()))
    m8 = YMD8_RE.match(text)       # 20261120 or 20261120 9:40, as many exports write a date
    if m8:
        text = "%s/%s/%s%s" % (m8.group(1), m8.group(2), m8.group(3), m8.group(4) or "")
    m = DATE_RE.match(text)
    if not m:
        return text
    if m.group("era"):
        ey = 1 if m.group("ey") == "元" else int(m.group("ey"))
        if ey < 1:
            return text
        year = ERAS[m.group("era")] + ey
    else:
        year = int(m.group("y"))
    try:
        day = datetime.date(year, int(m.group("m")), int(m.group("d")))
    except ValueError:
        return text
    if not m.group("H"):
        return day.isoformat()
    hour, minute = int(m.group("H")), int(m.group("M"))
    sec = int(m.group("S")) if m.group("S") else None
    if hour > 47 or minute > 59 or (sec is not None and sec > 59):
        return text
    if hour >= 24:
        try:
            day, hour = day + datetime.timedelta(days=1), hour - 24
        except OverflowError:       # 9999-12-31 25:00: reported as unreadable (P19), not a crash
            return text
    out = "%s %02d:%02d" % (day.isoformat(), hour, minute)
    return out + (":%02d" % sec if sec is not None else "")


ISO_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?$")


def engine_time(text):
    """An ISO time in the form the base engine reads on every Python it may run on. Before 3.11,
    fromisoformat reads only 3- or 6-digit fractions and +HH:MM offsets: 2026-11-19T23:30:00.5+0900
    and the seven digits .NET writes (.0000000Z) are dropped there without a word. The fraction
    becomes six digits (a tenth of a microsecond means nothing to a stop) and the offset gets its colon."""
    m = ISO_TIME.match(text)
    if not m:
        return text
    head, frac, offset = m.groups()
    out = head + ("." + frac[:6].ljust(6, "0") if frac else "")
    if offset and offset != "Z" and ":" not in offset:
        offset = offset[:3] + ":" + offset[3:]
    return out + (offset or "")
AMPM_JA = re.compile(r"(午前|午後)\s*(\d{1,2})\s*[:時]\s*(\d{1,2})\s*分?")
AMPM_EN = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp])\.?[Mm]\.?")
# The forms the base engine reads (datetime.fromisoformat): a space or a T, seconds, a fraction, Z or an offset.
ISO_OK = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:?\d{2})?)?$")


def iso_moment(value):
    """The date or datetime an ISO value names, or None when it does not exist ('2026-02-30', '24:60')."""
    if not ISO_OK.match(value):
        return None
    try:
        if len(value) == 10:
            return datetime.date.fromisoformat(value)
        # Python before 3.11 reads only +HH:MM and 3- or 6-digit fractions: write them that way
        text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value.replace("Z", "+00:00"))
        text = re.sub(r"\.(\d{1,6})", lambda m: "." + m.group(1).ljust(6, "0"), text)
        return datetime.datetime.fromisoformat(text)
    except ValueError:
        return None


def plant_now(tz):
    """Now on the plant's clock. Run days, today and the record's run_at are all the plant's
    calendar, so a PC set to another zone still treats one morning as one day."""
    return datetime.datetime.now(tz) if tz is not None else datetime.datetime.now().astimezone()


def local_day(value, tz):
    """The calendar day of a date or time as the plant sees it. A time with an offset
    (2026-11-19T23:30:00Z) is turned to the plant's zone first, as the base engine does."""
    moment = iso_moment(value)
    if isinstance(moment, datetime.datetime):
        if moment.tzinfo is not None and tz is not None:
            moment = moment.astimezone(tz)
        return moment.date().isoformat()
    if isinstance(moment, datetime.date):
        return moment.isoformat()
    return value[:10]


def valid_iso(value, need_time=False):
    """True only for a date (and time) that exists and that the base engine reads.
    A start or end of a stop needs its time: a date alone is read as midnight."""
    moment = iso_moment(value)
    if moment is None:
        return False
    return isinstance(moment, datetime.datetime) or not need_time


def clock_24h(text):
    """午後1:10 / 1:10 PM -> 13:10; 午前0:30 -> 0:30. An hour past 12 on a 12-hour clock
    (午前13:10, 13:10 AM) is left as written, so it is reported (P19), not turned into another time."""
    def ja(m):
        h, mi = int(m.group(2)), int(m.group(3))
        if h > 12 or mi > 59:
            return m.group(0)
        return "%d:%s" % (h % 12 + (12 if m.group(1) == "午後" else 0), m.group(3))

    def en(m):
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 12 or mi > 59:
            return m.group(0)
        return "%d:%s%s" % (h % 12 + (12 if m.group(4) in "Pp" else 0), m.group(2), ":" + m.group(3) if m.group(3) else "")
    return AMPM_EN.sub(en, AMPM_JA.sub(ja, text))


def need(header, *cols):
    for c in cols:
        if c not in header:
            raise Stop("P06", "列「%s」。見出しは「%s」" % (c, "、".join(header)))


def cell(row, spec, header):
    if isinstance(spec, str):
        need(header, spec)
        return row[spec]
    if "value" in spec:
        return str(spec["value"])
    if "join" in spec:
        need(header, *spec["join"])
        if any(row[c] == "" for c in spec["join"]):
            return ""          # an ongoing stop has no end; "日付 + 空" is not midnight
        return spec.get("sep", "-").join(row[c] for c in spec["join"])
    if "sub" in spec:
        a, b = spec["sub"]
        need(header, a, b)
        if row[a] == "" or row[b] == "":
            return ""          # absent is not zero
        return fmt(number(row[a], a) - number(row[b], b))
    if "div" in spec:
        a, n = spec["div"]
        need(header, a)
        return "" if row[a] == "" else fmt(number(row[a], a) / float(n))
    raise Stop("P06", "対応表の書き方が分かりません: %r" % (spec,))


EXCEL_SERIAL = re.compile(r"^\d{5}(\.\d+)?$")


def excel_date(col, value):
    """A date cell saved from Excel as its serial number (46346 = 2026-11-20), read as the base
    engine reads it (days since 1899-12-30, the fraction a time of day), or None for any other value.
    A day column gets the day; a time column the time to the second."""
    text = value.strip()
    if not EXCEL_SERIAL.match(text):
        return None
    moment = datetime.datetime(1899, 12, 30) + datetime.timedelta(seconds=round(float(text) * 86400))
    if col in WHOLE_DAY_COLUMNS:
        return moment.date().isoformat()
    return moment.isoformat(sep=" ")


def clean(col, value):
    """Dates to ISO; a quantity column must hold a number (or nothing) and is
    written as a plain decimal ("1,920" -> 1920, "▲5" -> -5). Anything else as is."""
    if col in DATE_COLUMNS:
        return excel_date(col, value) or iso_date(value)
    if NUMERIC_COLUMNS.match(col) and value != "":
        if col in MONEY_COLUMNS:
            # 未設定, 要見積, -, 1.250,00: that part has no usable cost. Left blank, the engine prices
            # it as "no standard cost on file" and every other part keeps its price; passed through,
            # "1.250,00" would read as 1.25
            try:
                return fmt(plain_number(YEN_MARK.sub("", value), col))
            except Stop:
                return ""
        return fmt(plain_number(value, col))
    return value


def check_rows(fn, cols, rows, tz=None, dedupe=False):
    """Values that convert cleanly but cannot be right. Reported, never fixed."""
    out = []
    for i, c in enumerate(cols):
        if c.startswith("qty_"):
            neg = sum(1 for r in rows if r[i].startswith("-"))
            if neg:
                out.append(problem("P09", "%s の %s が %d 行" % (fn, c, neg)))
    if "started_at" in cols and "ended_at" in cols:
        s, e = cols.index("started_at"), cols.index("ended_at")
        back = sum(1 for r in rows if ends_before(iso_moment(r[s]), iso_moment(r[e]), tz))
        if back:
            out.append(problem("P10", "%s に %d 行" % (fn, back)))
    # A date or time that did not become ISO is dropped by the base engine
    # without a word; a blank one in the column that places the row on a day too.
    for i, c in enumerate(cols):
        if c in DATE_COLUMNS:
            need_time = c in ("started_at", "ended_at")
            day_only = c in WHOLE_DAY_COLUMNS
            bad = [r[i] for r in rows if (r[i] and not valid_iso(r[i][:10] if day_only else r[i], need_time))
                   or (not r[i] and c in DAY_KEYS)]
            if bad:
                out.append(problem("P19", "%s の %s が %d 行（例: 「%s」）" % (fn, c, len(bad), bad[0] or "空")))
    for c in ("qty_good", "planned_qty"):
        if c in cols:
            blank = sum(1 for r in rows if r[cols.index(c)] == "")
            if blank:
                out.append(problem("P21", "%s の %s が空の行が %d 行（空はゼロとして数えない）" % (fn, c, blank)))
    if is_output_role(cols):
        # The base engine's grain for production output is (work order, shift, production
        # day), the day read from the first 10 characters, an empty work order included:
        # every row of a colliding key is held out of every total. Other exports (stops,
        # maintenance) may name one order many times, and the base engine does not mind.
        wo, day = cols.index("work_order"), cols.index("production_day")
        sh = cols.index("shift") if "shift" in cols else None
        # an output that removes exact duplicates (dedupe) writes one of two identical rows
        kept = list(dict.fromkeys(tuple(r) for r in rows)) if dedupe else rows
        counts = collections.Counter((r[wo], r[sh] if sh is not None else "", r[day][:10]) for r in kept)
        dups = sum(n for n in counts.values() if n > 1)
        if dups:
            first = next(k[0] for k, n in counts.items() if n > 1)
            out.append(problem("P23", "%s の作業指示番号が、同じ日の同じ直で重なる行が %d 行（例: 「%s」。この行は本体の合計にすべて入らない）"
                               % (fn, dups, first or "空")))
    return out


def is_output_role(cols):
    """The production output the base engine checks for duplicate keys: work order, day and good quantity."""
    return all(c in cols for c in ("work_order", "production_day", "qty_good"))


def ends_before(start, end, tz=None):
    """True when both are readable times and the end is earlier. A time without an offset
    is read in the plant's time zone, as the base engine reads it."""
    if not (isinstance(start, datetime.datetime) and isinstance(end, datetime.datetime)):
        return False
    if (start.tzinfo is None) != (end.tzinfo is None):
        if tz is None:
            return False
        start, end = (x if x.tzinfo else x.replace(tzinfo=tz) for x in (start, end))
    return end < start


TOTAL_WORDS = {"合計", "小計", "総計", "総合計", "計", "累計", "月計", "日計", "週計", "年計", "中計",
               "total", "subtotal", "grandtotal", "sum"}
TOTAL_STRIP = re.compile(r"[\s　【】\[\]〔〕（）()「」『』<>＜＞:：.．。・*＊]")


def source_columns(spec):
    """The export columns an output column is made from."""
    if isinstance(spec, str):
        return [spec]
    if isinstance(spec, dict):
        for key in ("join", "sub"):
            if isinstance(spec.get(key), list):
                return [c for c in spec[key] if isinstance(c, str)]
        if isinstance(spec.get("div"), list) and spec["div"] and isinstance(spec["div"][0], str):
            return [spec["div"][0]]
    return []


def total_columns(rule):
    """(columns the work order is read from, columns that place a row on a day,
    the work-order specs themselves)."""
    orders, days, specs = set(), set(), []
    for o in rule.get("outputs", []):
        for canon, spec in o.get("columns", {}).items():
            if canon == "work_order":
                orders.update(source_columns(spec))
                specs.append(spec)
            elif canon in DAY_KEYS:
                days.update(source_columns(spec))
    return orders, days, specs


def is_total_word(value):
    return TOTAL_STRIP.sub("", value).lower() in TOTAL_WORDS


PLACEHOLDERS = {"-", "\uff0d", "\u30fc"}       # -, full-width minus, long vowel mark: an "empty" cell


def has_total_word(row):
    return any(is_total_word(v) for v in row.values())


def is_total_row(row, orders, days, specs=()):
    """A total or subtotal line some exports append: one of its cells says 合計 / 小計 /
    TOTAL, and the line has no work order of its own (or, where the mapping reads no
    work order, nothing that places it on a day). A real line whose part is called SUM,
    or whose remark says TOTAL, keeps its work order or its date and stays; those lines
    are counted and shown at the top of the report (kept_total_rows), never dropped
    silently. A rule that reads neither a work order nor a day (a maintenance list)
    drops nothing: there is nothing to tell a total from a line by."""
    words = {c for c, v in row.items() if is_total_word(v)}
    if not words:
        return False
    keys = orders or days
    if not keys:
        return False
    # A subtotal line of an export without order numbers often says 合計 in a column the
    # work order is joined from (machine 合計, part 小計). That is the total's mark.

    def empty(c):
        v = row.get(c, "")
        return not v or v in PLACEHOLDERS
    if not orders or not specs:
        return bool(words & days) or all(empty(c) for c in days)
    # A line whose work order comes out empty in every output (a joined order with a
    # part missing: line 合計 with machine and part blank) is not a line of work. An
    # order is empty exactly when cell() would make it empty, or holds a placeholder.

    def order_empty(spec):
        if isinstance(spec, str):
            return empty(spec)
        if not isinstance(spec, dict) or "value" in spec:
            return False
        if isinstance(spec.get("join"), list) or isinstance(spec.get("sub"), list):
            return any(empty(c) for c in source_columns(spec))
        cols = source_columns(spec)
        return bool(cols) and all(empty(c) for c in cols)
    def no_order(spec):
        # a total word in a column this order is made from (machine 合計, part 小計) marks the
        # total line as surely as an empty order does; judged for each output on its own, so a
        # part named SUM in a joined order does not drop a line another output numbers WO-1
        return bool(words & set(source_columns(spec))) or order_empty(spec)
    return bool(specs) and all(no_order(s) for s in specs)


def load_config(path):
    try:
        with open(path, encoding="utf-8-sig") as f:    # Notepad saves a BOM
            cfg = json.load(f)
    except OSError as e:
        raise Stop("P01", "%s: 開けません（%s）" % (path, e.strerror or type(e).__name__))
    except UnicodeDecodeError:
        raise Stop("P01", "%s: UTF-8 で保存されていません。メモ帳などで UTF-8 を選んで保存し直す" % path)
    except json.JSONDecodeError as e:
        raise Stop("P01", "%s: JSON の書き方が正しくありません（%d 行目 %d 文字目付近。かっこやカンマを確かめる）" % (path, e.lineno, e.colno))
    if not isinstance(cfg, dict) or not isinstance(cfg.get("files"), list) or not cfg["files"]:
        raise Stop("P01", "%s: files（書き出しごとの規則）が1つもありません" % path)
    # base_tested in a plant's file is a leftover from 0.4.x: it is ignored (see BASE_TESTED)
    for key in ("exports", "prepared", "time_zone"):
        if key in cfg and not (isinstance(cfg[key], str) and cfg[key].strip()):
            raise Stop("P01", "%s: %s は文字列で書く（今は %r）" % (path, key, cfg[key]))
    for n, rule in enumerate(cfg["files"], 1):      # a hand-written rule with a missing part
        outs = rule.get("outputs") if isinstance(rule, dict) else None
        if not isinstance(rule, dict) or not isinstance(rule.get("match"), str) or not isinstance(outs, list) \
                or not all(isinstance(o, dict) and isinstance(o.get("file"), str)
                           and isinstance(o.get("columns"), dict) for o in outs):
            raise Stop("P01", "%s: files の %d 番目の規則に match、outputs、file、columns のどれかがありません" % (path, n))
        if rule.get("pick", "latest") not in ("latest", "all"):
            raise Stop("P01", "%s: files の %d 番目の規則の pick は latest か all（今は %r）" % (path, n, rule.get("pick")))
        if not isinstance(rule.get("own_schedule", False), bool):
            raise Stop("P01", "%s: files の %d 番目の規則の own_schedule は true か false（引用符なし）で書く" % (path, n))
        for o in outs:
            if not isinstance(o.get("dedupe", False), bool):
                raise Stop("P01", "%s: %s の dedupe は true か false（引用符なし）で書く" % (path, o["file"]))
            for col, spec in o["columns"].items():
                why = spec_error(spec)
                if why:
                    raise Stop("P01", "%s: %s の列「%s」の書き方: %s" % (path, o["file"], col, why))
    return cfg


def spec_error(spec):
    """Why a column spec cannot work, or None. Checked before anything is converted."""
    if isinstance(spec, str):
        return None if spec else "空の列名"
    if not isinstance(spec, dict) or len(spec.keys() - {"sep"}) != 1:
        return "列名の文字列か、value・join・sub・div のどれか1つを書く（今は %r）" % (spec,)
    if "value" in spec:
        return None if isinstance(spec["value"], (str, int, float)) and not isinstance(spec["value"], bool) else "value は文字か数"
    names = lambda xs: isinstance(xs, list) and xs and all(isinstance(x, str) and x for x in xs)
    if "join" in spec:
        return None if names(spec["join"]) and isinstance(spec.get("sep", "-"), str) else "join は列名の並び、sep は文字"
    if "sub" in spec:
        return None if names(spec["sub"]) and len(spec["sub"]) == 2 else "sub は列名を2つ"
    if "div" in spec:
        d = spec["div"]
        ok = isinstance(d, list) and len(d) == 2 and isinstance(d[0], str) and d[0] \
            and isinstance(d[1], (int, float)) and not isinstance(d[1], bool) and math.isfinite(d[1]) and d[1] != 0
        return None if ok else "div は [列名, 0 でない数]"
    return "value・join・sub・div のどれでもない（今は %r）" % (spec,)


def bad_output_name(name):
    """An output name the base engine or Windows cannot take as a plain file in the folder."""
    stem = name.split(".")[0].upper()      # Windows reads con.txt.csv as the device CON
    return (os.path.basename(name) != name or not name.lower().endswith(".csv") or stem in RESERVED_NAMES
            or not os.path.splitext(name)[0] or any(ch in name for ch in '<>:"|?*') or any(ord(ch) < 32 for ch in name))


def confirmed(cfg):
    c = cfg.get("confirmed")
    return isinstance(c, dict) and bool(c.get("by")) and bool(c.get("on")) and bool(c.get("answers"))


def mapping_digest(cfg):
    """A fingerprint of what was confirmed: the rules and the time zone (which moves the
    day a row falls on), not key order or indentation."""
    text = json.dumps({"files": cfg["files"], "time_zone": cfg.get("time_zone")},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def mapping_drift(cfg):
    """None when the rules are the ones the plant confirmed; otherwise what is wrong, in words.

    Claude may edit the rules after the plant answered (a renamed column, P06);
    the record of the answers must not keep vouching for rules nobody saw."""
    want = cfg["confirmed"].get("mapping_digest")
    if not want:
        return "確認の記録に対応表の指紋（mapping_digest）がない。確かめた後に --seal を実行していない"
    if want != mapping_digest(cfg):
        return "対応表（files）か時刻帯（time_zone）が、%s の確認の後で変わっている" % cfg["confirmed"].get("on")
    return None


def seal(path, cfg):
    """Record the fingerprint of the confirmed rules in jp-pack.json. Run only after the plant answered."""
    digest = mapping_digest(cfg)
    with open(path, encoding="utf-8-sig", newline="") as f:
        text = f.read()
    raw = json.loads(text)                 # rewrite the file as it is, adding one field
    raw["confirmed"]["mapping_digest"] = digest
    nl = "\r\n" if "\r\n" in text else "\n"   # keep the file's own line endings
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(raw, ensure_ascii=False, indent=2).replace("\n", nl) + nl)
    os.replace(tmp, path)
    return digest


def pick_files(rule, names):
    """The exports one rule reads tonight, the ones it leaves, and a problem if it cannot choose."""
    hits = [f for f in names if fnmatch.fnmatch(f, rule["match"])]
    if len(hits) <= 1 or rule.get("pick", "latest") == "all":
        return hits, [], None
    dated = [(NAME_DATE.search(f).group(0), f) for f in hits if NAME_DATE.search(f)]
    if len(dated) != len(hits):
        return [], hits, problem("P12", "規則「%s」に %s" % (rule["match"], "、".join(hits)))
    top = max(dated)[0]
    newest = [f for d, f in dated if d == top]
    if len(newest) > 1:     # e.g. 実績_20261120.csv and 実績_20261120 (1).csv: which is right is not ours to guess
        return [], hits, problem("P12", "規則「%s」で同じ日付 %s の書き出しが %s" % (rule["match"], top, "、".join(newest)))
    return newest, [f for f in hits if f != newest[0]], None


def under_git(path):
    p = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(p, ".git")):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent


def record_path(out):
    return out.rstrip("/\\") + RECORD_SUFFIX


def read_record(out):
    try:
        with open(record_path(out), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def remove_tree(path):
    """rmtree that also removes read-only files (a copied export can carry the attribute)."""
    def clear_and_retry(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)
    shutil.rmtree(path, onerror=clear_and_retry)


def moved_forward(now, before):
    """True when an output made from one export was made from last night's: the same file name as
    yesterday (written again in place), or a name whose date is later than yesterday's. False when
    it is not known (a record from before the pack kept the names, or names without a date)."""
    if not isinstance(before, list) or len(now) != 1 or len(before) != 1:
        return False
    if now[0] == before[0]:
        return True
    new, old = NAME_DATE.search(now[0]), NAME_DATE.search(str(before[0]))
    return bool(new and old and new.group(0) > old.group(0))


def run_day(value):
    """The day part of a run_at, or None when it is not a date (a record edited by hand)."""
    try:
        return datetime.date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def snapshot(value):
    """A {run_on, digests, from} kept in a record, or None when its shape is not that."""
    ok = isinstance(value, dict) and run_day(value.get("run_on")) and isinstance(value.get("digests"), dict) \
        and all(isinstance(d, list) for d in value["digests"].values())
    if not ok:
        return None
    sources = value.get("from")
    if not isinstance(sources, dict):
        # a record from before the names were kept, or edited by hand: no names, so nothing is called fresh
        return dict(value, **{"from": {}})
    return value


def last_good(previous):
    """The exports of the most recent run that converted something, as {run_on, digests, from}.

    A failed run converts nothing, so it carries the last good run forward (last_good):
    a good run and a failed one on the same morning must not lose that morning's exports."""
    if not isinstance(previous, dict):
        return None
    if previous.get("status") == "failed":
        return snapshot(previous.get("last_good"))
    written, day = previous.get("written"), run_day(previous.get("run_at"))
    if not isinstance(written, dict) or not day:
        return None
    digests = {k: v["digests"] for k, v in written.items()
               if isinstance(v, dict) and isinstance(v.get("digests"), list)}
    sources = {k: v["from"] for k, v in written.items()
               if k in digests and isinstance(v.get("from"), list)}
    return {"run_on": day, "digests": digests, "from": sources} if digests else None


def baseline(previous, today):
    """The exports of the last good run on an earlier day, to tell whether tonight's arrived.

    A second run on the same morning (the morning report, then a nonconformance report)
    keeps comparing with that earlier day instead of with itself; so does a failed night."""
    good = last_good(previous)
    if good and good["run_on"] < today:
        return good
    return snapshot(previous.get("compared_with")) if isinstance(previous, dict) else None


def write_record(out, data):
    """Write the run record whole or not at all: tomorrow's comparison is read from it."""
    tmp = record_path(out) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, record_path(out))
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def record_failure(out, exports, prob, tz=None):
    """A night that converted nothing must not leave last night's files looking current.

    Returns the problem, with a note added when last night's files could not be removed."""
    if not os.path.exists(record_path(out)) or not safe_to_rebuild(out, exports):
        return prob                 # not a folder this script made: leave it alone
    previous, today = read_record(out), plant_now(tz).date().isoformat()   # read before anything is removed
    base, good = baseline(previous, today), last_good(previous)
    try:
        if os.path.exists(out):
            remove_tree(out)
    except OSError as e:
        prob = dict(prob, detail="%s。前回の変換後フォルダを消せなかった（%s）。このフォルダの数字は前回のもの" % (prob["detail"], e))
    try:
        write_record(out, {"status": "failed", "run_at": plant_now(tz).isoformat(timespec="seconds"),
                           "exports": exports, "prepared": out, "written": {}, "problems": [prob],
                           "compared_with": base, "last_good": good})
    except OSError:
        pass                        # the problem is still printed; the record could not be written
    return prob


def same_place(p):
    """A path in the form two paths can be compared in (Windows ignores case; links resolved)."""
    return os.path.normcase(os.path.realpath(p))


def safe_to_rebuild(out, exports):
    """Only a folder this script made (or an empty or absent one) may be replaced."""
    a, b = same_place(out), same_place(exports)
    if a == b or b.startswith(a.rstrip(os.sep) + os.sep):   # the exports must never sit inside the folder that is replaced
        return False
    if not os.path.exists(out):
        return True
    return os.path.isdir(out) and (not os.listdir(out) or os.path.exists(record_path(out)))


def convert_file(rule, fn, exports, state, rule_no=0):
    """One export through every output of its rule. state collects rows, days, problems and the log."""
    try:
        enc, header, rows, short, digest = read_rows(os.path.join(exports, fn))
    except Stop as e:
        state["problems"].append(problem(e.code, e.detail))
        return
    state["digests"][fn] = digest
    if short:
        state["problems"].append(problem("P21", "%s に列が足りない行が %d 行（途中で切れた行の可能性。足りない値は空として読んだ）" % (fn, short)))
    orders, days, specs = total_columns(rule)
    totals = [r for r in rows if is_total_row(r, orders, days, specs)]
    if totals:      # summed again downstream, a total row would double every figure
        rows = [r for r in rows if not is_total_row(r, orders, days, specs)]
        state["problems"].append(problem("P18", "%s の %d 行を除いた" % (fn, len(totals))))
    kept = sum(1 for r in rows if has_total_word(r))
    if kept:        # shown at the top of the report: a total kept as a line doubles that day
        state["kept_totals"][fn] = state["kept_totals"].get(fn, 0) + kept   # one file can feed two rules
        state["log"].append("注意：%s に、合計の語（合計、TOTAL など）を含むが、作業指示番号や日付があるので明細として残した行が %d 行ある。"
                            "合計の行なら、書き出しの設定で合計行を外してもらう" % (fn, kept))
    if not rows:
        state["problems"].append(problem("P22", fn))
    for o in rule["outputs"]:
        if bad_output_name(o["file"]):
            state["problems"].append(problem("P15", o["file"]))
            continue
        clash = [k for k in state["written"] if k.lower() == o["file"].lower() and k != o["file"]]
        if clash:            # Windows would write both names into one file
            state["problems"].append(problem("P15", "%s と %s は大文字小文字だけが違う" % (o["file"], clash[0])))
            continue
        cols = list(o["columns"])
        try:
            out_rows = [[clean(c, cell(r, o["columns"][c], header)) for c in cols] for r in rows]
        except Stop as e:
            state["problems"].append(problem(e.code, "%s: %s" % (fn, e.detail)))
            continue
        too_long = [c for row in out_rows for c, v in zip(cols, row) if len(v) > BASE_FIELD_LIMIT]
        if too_long:    # the base engine reads with Python's default field limit and would stop on this file
            state["problems"].append(problem("P25", "%s の %s（%s 行）" % (fn, "、".join(sorted(set(too_long))), len(too_long))))
            continue
        buf = state["written"].setdefault(
            o["file"], {"cols": cols, "rows": [], "from": [], "dedupe": bool(o.get("dedupe"))})
        if buf["cols"] != cols:
            state["problems"].append(problem("P14", "%s と %s" % (fn, o["file"])))
            continue
        if fn in buf["from"]:
            continue           # two rules matched the same file: each file feeds each output once
        for p in check_rows(fn, cols, out_rows, state.get("tz"), buf["dedupe"]):    # one problem per file, not one per output that shares the column
            if p not in state["problems"]:
                state["problems"].append(p)
        buf["rows"].extend(out_rows)
        buf["from"].append(fn)
        if "production_day" in cols and "qty_good" in cols:     # only rows that were written count
            i = cols.index("production_day")
            days_seen = [r[i][:10] for r in out_rows if valid_iso(r[i][:10])]    # the engine's parse_day reads [:10]
            ahead = [d for d in days_seen if d > state["today"]]
            running = [d for d in days_seen if d == state["today"]]
            # the report is about a finished day: today's rows in a morning export are a day still running
            state["production_days"].update(d for d in days_seen if d < state["today"])
            if ahead:       # a mistyped year must not become the day the report is about
                state["log"].append("注意：%s の生産日に、実行日より先の日付が %d 行ある（例: %s）。対象日の候補から外した"
                                    % (fn, len(ahead), ahead[0]))
            if running:
                state["log"].append("注意：%s に、実行日（%s）の途中までの実績が %d 行ある。終わっていない日なので対象日の候補から外した"
                                    % (fn, state["today"], len(running)))
        key = next((c for c in DAY_KEYS if c in cols), None)
        if key and not o.get("dedupe"):
            i = cols.index(key)
            for r in out_rows:
                if r[i]:   # keyed by rule: two rules (two lines' exports) may feed one output for the same day
                    day = local_day(r[i], state.get("tz")) if key == "started_at" else r[i][:10]   # as the engine reads each
                    state["days"].setdefault((rule_no, o["file"], day), set()).add(fn)
        state["log"].append("%s（%s、%d 行）→ %s" % (fn, "Shift_JIS" if enc == "cp932" else "UTF-8", len(rows), o["file"]))


def write_csvs(folder, written, exports):
    for name, buf in written.items():
        if buf["dedupe"]:      # a master table (e.g. routings) repeated on every daily row
            seen, rows = set(), []
            for r in buf["rows"]:
                if tuple(r) not in seen:
                    seen.add(tuple(r))
                    rows.append(r)
            buf["rows"] = rows
        path = os.path.join(folder, name)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(buf["cols"])
            w.writerows(buf["rows"])
        # The base engine reads a file's modification time as "when the export arrived".
        # A copy made this morning must not make a three-day-old export look fresh.
        arrived = max((os.path.getmtime(os.path.join(exports, fn)) for fn in buf["from"]), default=None)
        if arrived is not None:
            os.utime(path, (arrived, arrived))


def carry_others(exports, folder, names, used, log):
    """Files the mapping does not name are never dropped silently."""
    copied = []
    for f in names:
        if f in used:
            continue
        if f.lower().endswith(".xlsx"):
            src, dst = os.path.join(exports, f), os.path.join(folder, f)
            shutil.copyfile(src, dst)      # not copy2: a read-only source would make the copy undeletable tomorrow
            st = os.stat(src)
            os.utime(dst, (st.st_atime, st.st_mtime))
            copied.append(f)
            log.append("%s → 変換せずにそのまま写した" % f)
        else:
            log.append("%s → 対応表にないため変換していない" % f)
    return copied


def zone(name):
    """The plant's time zone, or None when it cannot be loaded (the check reports that)."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name or "Asia/Tokyo")
    except Exception:       # ZoneInfoNotFoundError, a malformed key, no tz database
        return None


def last_days(days):
    """{output file: the last readable day it covers}."""
    out = {}
    for (_rule, name, day) in days:
        if valid_iso(day) and day > out.get(name, ""):
            out[name] = day
    return out


def export_names(exports):
    """The files in the exports folder, without Excel's lock files (~$name) and hidden files.
    The check and the conversion use this one list, so they never disagree about what arrived."""
    return sorted(f for f in os.listdir(exports)
                  if os.path.isfile(os.path.join(exports, f)) and not f.startswith(("~$", ".")))


def convert(cfg, exports, out):
    """Returns the report dict. Raises Stop when nothing usable can be written."""
    if not confirmed(cfg):
        raise Stop("P02")
    if not os.path.isdir(exports):
        raise Stop("P03", exports)
    if not safe_to_rebuild(out, exports):
        raise Stop("P11", out)
    # Excel's lock file (~$name) and hidden files are not exports
    names = export_names(exports)
    csvs = [f for f in names if f.lower().endswith(".csv")]
    state = {"log": [], "problems": [], "written": {}, "days": {}, "production_days": set(), "kept_totals": {},
             "tz": zone(cfg.get("time_zone")), "digests": {}}
    state["today"] = plant_now(state["tz"]).date().isoformat()
    drift = mapping_drift(cfg)
    if drift:
        state["problems"].append(problem("P24", drift))
    used = set()
    repo = under_git(exports)
    if repo:
        state["log"].append("注意：書き出しフォルダは git の記録の対象です（%s）。実在の工場のデータはここに置かない" % repo)
    newest = {}     # rule -> the newest date in the names of the exports it used
    for rule_no, rule in enumerate(cfg["files"]):
        chosen, left, prob = pick_files(rule, csvs)
        used.update(chosen)
        used.update(left)
        if prob:
            state["problems"].append(prob)
            continue
        if not chosen:
            state["problems"].append(problem("P04", "規則「%s」" % rule["match"]))
            continue
        for fn in left:
            state["log"].append("%s → 古い書き出しのため使っていない（pick: latest）" % fn)
        for fn in chosen:
            convert_file(rule, fn, exports, state, rule_no)
        dates = [NAME_DATE.search(f).group(0) for f in chosen if NAME_DATE.search(f)]
        if dates and not rule.get("own_schedule"):     # a weekly export is not late beside the nightly ones
            newest[rule["match"]] = max(dates)
    for (_rule, name, day), srcs in sorted(state["days"].items()):
        if len(srcs) > 1:
            state["problems"].append(problem("P08", "%s の %s が %s から" % (name, day, "、".join(sorted(srcs)))))
    if len(set(newest.values())) > 1:
        # One export did not arrive and an older one is still in the folder:
        # picking the newest per rule would report an earlier day as if complete.
        state["problems"].append(problem("P16", "、".join("%s は %s" % kv for kv in sorted(newest.items()))))
    previous = read_record(out)
    tmp = out.rstrip("/\\") + ".tmp-%d" % os.getpid()
    try:
        os.makedirs(tmp)
        write_csvs(tmp, state["written"], exports)
        copied = carry_others(exports, tmp, names, used, state["log"])
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)      # leave no half-made folder beside the working folder, whatever failed
        raise
    written, problems = state["written"], state["problems"]
    digests = {k: [state["digests"][fn] for fn in v["from"]] for k, v in written.items()}
    base = baseline(previous, state["today"])
    own = {o["file"] for r in cfg["files"] if r.get("own_schedule") for o in r["outputs"]}   # weekly: same on most days
    # A list with no day column (open maintenance orders) is often the same on a normal
    # day; only outputs whose rows belong to a day say whether a new night arrived.
    dated = {o["file"] for r in cfg["files"] for o in r["outputs"]
             if any(source_columns(o.get("columns", {}).get(k)) for k in DAY_KEYS)}   # a constant day is no day
    compared = sorted(k for k in digests if base and k in dated and k not in own and k in base["digests"])
    # nothing new: every export this output was made from was already there last time
    # (an old file archived away changes the list, not the content)
    unchanged = sorted(k for k in compared if set(digests[k]) <= set(base["digests"].get(k) or []))
    yesterday = (datetime.date.fromisoformat(state["today"]) - datetime.timedelta(days=1)).isoformat()
    # only a change since yesterday's conversion shows that last night's export arrived;
    # a change since an older run may be an export that arrived once and then stopped
    # an output two rules feed (two lines' exports) changes when either line's export does, so a
    # change does not show that both arrived: such an output is never called fresh
    feeds = {}
    for r in cfg["files"]:
        for o in r["outputs"]:
            feeds[o["file"]] = feeds.get(o["file"], 0) + 1
    # the same holds for one rule that reads several exports into one output (pick: all over two
    # lines' files): even on a morning it holds one export, another may have stopped since yesterday,
    # so an output of a pick: all rule is never called fresh, whatever it was made from
    gathered = {o["file"] for r in cfg["files"] if r.get("pick", "latest") == "all" for o in r["outputs"]}
    # and the export it was made from must be last night's: the same file written again, or a file
    # whose name carries a later date than yesterday's. If last night's file was moved away and an
    # older one is picked instead, the content changes too, but nothing arrived
    fresh = sorted(k for k in compared if k not in unchanged and base["run_on"] == yesterday
                   and feeds.get(k) == 1 and k not in gathered
                   and moved_forward(written[k]["from"], (base.get("from") or {}).get(k)))
    if unchanged:
        state["log"].append("注意：%s は、前回の変換（%s）と中身が同じ書き出しから作った（新しい書き出しが届いていない可能性。"
                            "工場の休み明けなら正常）" % ("、".join(unchanged), base["run_on"]))
    report = {"status": "ok" if not problems else ("partial" if written else "failed"),
              "run_at": plant_now(state["tz"]).isoformat(timespec="seconds"),
              "time_zone": cfg.get("time_zone"), "exports": exports, "prepared": out,
              "confirmed": {k: cfg["confirmed"].get(k) for k in ("by", "on")},
              "written": {k: {"rows": len(v["rows"]), "from": v["from"], "digests": digests[k]} for k, v in written.items()},
              # outputs made from exports whose content is the same as on the last earlier day the
              # conversion ran: the export did not arrive, or the plant was closed. With no earlier
              # day to compare with, compared_with is None and arrival is not known
              "unchanged_outputs": unchanged, "compared_with": base,
              # the outputs that were compared at all: an output missing here (no earlier digest,
              # own_schedule, no day column) has an unknown arrival, not a new one
              "compared_outputs": compared,
              # compared with yesterday's conversion and changed: last night's export arrived
              "fresh_outputs": fresh,
              # rows that hold a total word but were kept as lines (a work order or a day of
              # their own): the report puts them in its first paragraph
              "kept_total_rows": dict(sorted(state["kept_totals"].items())),
              # the day to pass as --day when no one named one: the base engine alone would take the
              # last day every export covers, a day early when the last day had no stop
              "latest_production_day": max(state["production_days"], default=None),
              # the last day each output covers: a stop record that ends a day early is either a
              # day without stops or an export that did not arrive, and the report must say which
              "last_day_by_output": last_days(state["days"]),
              "copied": copied, "log": state["log"], "problems": problems}
    try:
        if os.path.exists(out):
            remove_tree(out)
        os.replace(tmp, out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)      # leave no half-made folder beside the working folder, whatever failed
        raise
    if report["status"] == "failed":     # nothing converted: carry the last good run forward
        report["last_good"] = last_good(previous)
    write_record(out, report)
    return report


def check_profile(profile, tz):
    """The base plugin reads the first word of its Time zone line as the zone name."""
    item = "本体の設定ファイルの時刻帯の行が「%s」だけ" % tz
    try:
        with open(profile, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {"level": "注意", "item": item,
                "do": "本体の設定ファイルが見つからない（%s）。初期設定が済んでいるかを確かめる" % profile}
    m = re.search(r"\*\*Time ?zone:\*\*\s*(.*)", text)
    value = m.group(1).strip() if m else ""
    return {"level": "OK" if value == tz else "注意", "item": item + "（今は「%s」）" % value,
            "do": "本体の再設定で、時刻帯の行を %s だけにする（注記やかっこを付けない）。集計には --tz を付けているので今回の数字には影響しない" % tz}


def load_base_tested():
    with open(BASE_TESTED, encoding="utf-8") as f:
        bt = json.load(f)
    if not (isinstance(bt, dict) and isinstance(bt.get("files"), dict) and bt["files"]):
        raise ValueError("files がない")
    return bt


def file_digest(path):
    with open(path, "rb") as f:
        # line endings differ by how git checked the plugin out; they are not a change
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def fingerprint(base_dir):
    """The version and the digests of the files the pack depends on, for the base in base_dir."""
    with open(os.path.join(base_dir, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        version = json.load(f).get("version", "")
    files = {name: file_digest(os.path.join(base_dir, *name.split("/"))) for name in load_base_tested()["files"]}
    return {"plugin": os.path.basename(os.path.normpath(base_dir)), "version": version, "files": files}


def check_base(base_dir, cfg):
    """The pack was verified against one version of the base plugin; say when that has moved.

    Three answers, never silence: compared and equal (OK), compared and
    different (注意), or not compared against the installed base (未確認)."""
    try:
        bt = load_base_tested()
        if not isinstance(bt, dict) or not isinstance(bt.get("files"), dict):
            raise ValueError("version と files の辞書ではない")
    except (OSError, ValueError) as e:
        return {"level": "未確認", "item": "本体プラグインの版（パックの記録が読めない: %s）" % BASE_TESTED,
                "do": "パックのファイルが欠けている（%s）。パックを入れ直す" % e}
    tested = bt.get("version", "")
    item = "本体プラグインが、パックを確かめた版（%s）と同じ" % tested
    if not base_dir:
        return {"level": "未確認", "item": item + "（比べていない）",
                "do": "--base に導入済みの本体のフォルダを渡して比べる。渡せなかったときは、報告に「本体の版を比べていない」と書く"}
    where = os.path.abspath(base_dir)
    if where == PINNED or where.startswith(PINNED + os.sep):
        return {"level": "未確認", "item": item + "（パックの中の写しと比べた: %s）" % where,
                "do": "写しではなく、導入済みの本体のフォルダ（morning-plant-pulse スキルのフォルダの2つ上）を --base に渡す"}
    changed, missing = [], []
    try:
        with open(os.path.join(where, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        if not isinstance(manifest, dict):
            raise ValueError("plugin.json is not an object")
        now = manifest.get("version", "")
    except (OSError, ValueError):
        return {"level": "未確認", "item": item + "（比べた先: %s）" % where,
                "do": "本体プラグインのフォルダではない（.claude-plugin/plugin.json が読めない）。渡したフォルダを確かめる"}
    # The version string can stay the same while a file changes, so the
    # scripts the pack depends on are compared by content.
    for name, want in bt["files"].items():
        try:
            if file_digest(os.path.join(where, *name.split("/"))) != want:
                changed.append(name)
        except OSError:
            missing.append(name)
    detail = "今は %s" % now
    if changed:
        detail += "、中身が変わったファイル: " + "、".join(changed)
    if missing:
        detail += "、なくなったファイル: " + "、".join(missing)
    same = now == tested and not changed and not missing
    return {"level": "OK" if same else "注意", "item": "%s（%s。比べた先: %s）" % (item, detail, where),
            "do": "本体が変わっている。数字は、確かめたときと違う本体で出ることになる。"
                  "人がいる回は続ける前に知らせる。人がいない回は続けて、報告の先頭に書く。パックの記録（reference/base-tested.json）は書き換えない。"
                  "確かめ直すには、パックのフォルダを開いた会話で python -I \"%s\" --base \"%s\" を実行する" % (REGRESSION, where)}


def check(cfg_path, cfg, exports, out, profile, base_dir=None):
    """One line per precondition. Levels: OK, NG (do not convert), 注意 (go on and
    say so in the report), 未確認 (not compared; say so in the report)."""
    lines = []

    def line(ok, item, todo="", soft=False):
        lines.append({"level": "OK" if ok else ("注意" if soft else "NG"), "item": item, "do": todo})

    line(sys.version_info >= (3, 9), "Python %s" % sys.version.split()[0], "Python 3.9 以上を入れる")
    tz = (cfg or {}).get("time_zone") or "Asia/Tokyo"
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
        line(True, "時刻帯のデータ（%s）" % tz)
    except Exception:   # ZoneInfoNotFoundError, or a malformed key
        line(False, "時刻帯のデータ（%s）" % tz, "python -m pip install tzdata を実行する。time_zone の綴りも確かめる")
    line(cfg is not None, "設定ファイル %s" % cfg_path, PROBLEMS["P01"][1])
    if cfg is None:
        return lines
    line(confirmed(cfg), "対応表の確認（答えた人、日付、答え）", PROBLEMS["P02"][1])
    if confirmed(cfg):
        drift = mapping_drift(cfg)
        line(not drift, "対応表が確認のときのまま" + ("（%s）" % drift if drift else ""), PROBLEMS["P24"][1], soft=True)
    line(os.path.isdir(exports), "書き出しフォルダ %s" % exports, PROBLEMS["P03"][1])
    line(safe_to_rebuild(out, exports), "変換後のフォルダ %s を作り直せる" % out, PROBLEMS["P11"][1])
    repo = under_git(exports) if os.path.isdir(exports) else None
    line(not repo, "書き出しフォルダが git の記録の対象でない",
         "実在の工場のデータなら、git の管理下でないフォルダへ移す（架空データなら問題ない）", soft=True)
    csvs = [f for f in export_names(exports) if f.lower().endswith(".csv")] if os.path.isdir(exports) else []
    for rule in cfg["files"]:
        chosen, _left, prob = pick_files(rule, csvs)
        line(bool(chosen) and not prob, "規則「%s」→ %s" % (rule["match"], "、".join(chosen) or "一致なし"),
             (prob or problem("P04"))["do"], soft=True)
        for o in rule.get("outputs", []):
            if bad_output_name(o["file"]):
                line(False, "出力ファイル名 %s" % o["file"], PROBLEMS["P15"][1])
    if profile:
        lines.append(check_profile(profile, tz))
    else:
        lines.append({"level": "未確認", "item": "本体の設定ファイルの時刻帯の行（比べていない）",
                      "do": "本体の設定ファイルがあるなら --profile に渡す。まだ初期設定をしていなければこのままでよい"})
    lines.append(check_base(base_dir, cfg))
    return lines


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")   # Windows consoles default to cp932 under python -I
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", help="jp-pack.json in the plant's working folder")
    ap.add_argument("--fingerprint", action="store_true",
                    help="with --base: print the base plugin's version and the digests the pack compares; convert nothing")
    ap.add_argument("--exports", help="override the config's exports folder (tests)")
    ap.add_argument("--out", help="override the config's prepared folder (tests)")
    ap.add_argument("--check", action="store_true", help="check the preconditions; convert nothing")
    ap.add_argument("--seal", action="store_true",
                    help="after the plant confirmed the mapping: record its fingerprint in jp-pack.json; convert nothing")
    ap.add_argument("--profile", help="with --check: the base plugin's plant-context.md, to check its time zone line")
    ap.add_argument("--base", help="with --check: the base plugin's folder, to compare it with reference/base-tested.json")
    a = ap.parse_args(argv)
    if a.fingerprint:
        try:
            print(json.dumps(fingerprint(a.base or ""), ensure_ascii=False, indent=1))
            return 0
        except (OSError, ValueError) as e:
            print(json.dumps({"error": "本体プラグインのフォルダとして読めません（%s）: %s。--base に .claude-plugin と skills のあるフォルダを渡す"
                              % (type(e).__name__, a.base)}, ensure_ascii=False))
            return 2
    if not a.config:
        ap.error("--config が要ります")
    base = os.path.dirname(os.path.abspath(a.config))
    try:
        cfg, first = load_config(a.config), None
    except Stop as e:
        cfg, first = None, problem(e.code, e.detail)

    def rel(p):
        return p if os.path.isabs(p) else os.path.join(base, p)

    if a.seal:
        if first or not confirmed(cfg):
            prob = first or problem("P02")
            print(json.dumps({"status": "failed", "problems": [prob]}, ensure_ascii=False, indent=1))
            return 2
        try:
            digest = seal(a.config, cfg)
        except OSError as e:
            print(json.dumps({"status": "failed", "problems": [problem("P01", "%s に書けません（%s）" % (a.config, e.strerror or e))]},
                             ensure_ascii=False, indent=1))
            return 2
        print(json.dumps({"status": "ok", "mapping_digest": digest,
                          "note": "対応表の指紋を confirmed に記録した。以後、対応表を変えると P24 が出る"}, ensure_ascii=False, indent=1))
        return 0
    exports = a.exports or rel((cfg or {}).get("exports", "exports"))
    out = a.out or rel((cfg or {}).get("prepared", "exports-prep"))
    if a.check:
        lines = check(a.config, cfg, exports, out, a.profile, a.base)
        for x in lines:
            print("%s  %s%s" % (x["level"], x["item"], "" if x["level"] == "OK" else "  → " + x["do"]))
        levels = {x["level"] for x in lines}
        # 2: do not convert. 1: go on, and carry the 注意 and 未確認 lines into the report. 0: clean.
        return 2 if "NG" in levels else (1 if levels - {"OK"} else 0)
    plant_zone = zone(cfg.get("time_zone")) if isinstance(cfg, dict) else zone(None)
    if first:
        record_failure(out, exports, first, plant_zone)
        print(json.dumps({"status": "failed", "problems": [first]}, ensure_ascii=False, indent=1))
        return 2
    try:
        report = convert(cfg, exports, out)
    except Stop as e:
        prob = problem(e.code, e.detail)
        record_failure(out, exports, prob, plant_zone)
        print(json.dumps({"status": "failed", "problems": [prob]}, ensure_ascii=False, indent=1))
        return 2
    except OSError as e:
        # e.g. a prepared CSV left open in Excel: say so in words, not as a traceback,
        # and mark the night failed so last night's files are not read as tonight's
        prob = problem("P11", "%s（変換後のフォルダのファイルを Excel などで開いたままにしていないか）" % e)
        prob = record_failure(out, exports, prob, plant_zone)
        print(json.dumps({"status": "failed", "problems": [prob]}, ensure_ascii=False, indent=1))
        return 2
    except Exception as e:      # an input nobody foresaw: report it in words and mark the night failed
        where = traceback.extract_tb(e.__traceback__)[-1]     # so the author can find it from the report alone
        prob = problem("P20", "%s: %s（%s %d 行目、%s）" % (type(e).__name__, e, os.path.basename(where.filename),
                                                          where.lineno, where.name))
        prob = record_failure(out, exports, prob, plant_zone)
        print(json.dumps({"status": "failed", "problems": [prob]}, ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return {"ok": 0, "partial": 1, "failed": 2}[report["status"]]


def run_main():
    try:
        return main()
    except SystemExit:
        raise
    except Exception as e:      # e.g. in --check: never end on a traceback
        print("NG  想定外の誤りで止まりました（P20）: %s: %s。直らなければ、この表示を添えて GitHub の Issues（skova-digital/mfg-japan-pack）で知らせてください（工場のデータの値は架空の値に置き換える）" % (type(e).__name__, e))
        return 2


if __name__ == "__main__":
    sys.exit(run_main())
