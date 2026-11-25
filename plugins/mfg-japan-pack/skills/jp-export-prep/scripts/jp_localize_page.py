#!/usr/bin/env python3
"""Japanese labels for the short Operations page of Claude for Manufacturing.

The translation table below uses, as its keys, short English display strings
that the base plugin 1.0.0 (Apache License, Version 2.0) writes on that page.

    python3 -I jp_localize_page.py pulse-output/operations-short-<site>-<day>.html

render_short.py writes the page in English (lang="en", fixed labels). This
rewrites only the visible text of that page into Japanese and saves it next to
the original as <name>.ja.html. It does not touch the figures' attributes, so
every figure keeps its figures-row id and the numbers stay exactly as computed.
The period line that the page's script writes when a tab is chosen (曜日、週、
月) is translated in the script's label table. A phrase it does not know stays
in English and is listed on stdout, so a later plugin version that adds a label
shows up instead of silently half-translating.
Standard library only.
"""
import html
import io
import json
import re
import sys

# Whole sentences and labels first, then fragments that sit between numbers.
# Order matters: longer entries are applied before shorter ones.
PHRASES = [
    # header and freshness
    ("short Operations page", "生産レポート（要約）"),
    ("Generated from the morning-plant-pulse run of", "朝の生産レポートの集計（実行日"),
    ("Read-only, nothing written to any system.", "）から作成。読み取りのみで、どのシステムにも書き込んでいません。"),
    ("production day", "生産日"),
    ("· generated", "· 作成"),
    ("(plant local)", "（工場現地時刻）"),
    ("Last night's export landed, but holds nothing after", "昨夜の書き出しは届いていますが、次の日付より後のデータがありません："),
    ("Last night’s export landed, but holds nothing after", "昨夜の書き出しは届いていますが、次の日付より後のデータがありません："),
    ("Last night's export landed.", "昨夜の書き出しは届いています。"),
    ("Last night’s export landed.", "昨夜の書き出しは届いています。"),
    ("day old. This page covers", "日前。このページの対象期間："),
    ("Sources last landed", "最後に書き出しが届いた日時"),
    ("Newest production day", "最新の生産日"),
    ("days old. This page covers", "日前。このページの対象期間："),
    ("days old). Restart the export, then re-run the pulse; a re-run rewrites this page rather than adding a second one.",
     "日前）。書き出しをやり直してから、集計をもう一度実行してください。再実行するとこのページが上書きされ、別のページは増えません。"),
    ("Last night’s drop holds nothing after", "昨夜の書き出しには、次の日付より後のデータがありません："),
    ("Last night's drop holds nothing after", "昨夜の書き出しには、次の日付より後のデータがありません："),
    (" to ", "〜"),
    # decisions
    ("Today’s decisions", "今日の判断事項"),
    ("Today's decisions", "今日の判断事項"),
    ("Export.", "書き出し。"),
    ("Machine:", "設備："),
    ("Safety status: not assessed.", "安全面の評価：未実施。"),
    ("Confirm whether", "次を確認してください："),
    ("is still down, then run a breakdown diagnosis.", "が今も停止しているか。そのうえで故障診断を実行してください。"),
    (") carries", ") が占める割合"),
    # "month to date" sums only the days in the exports, not the whole month so far
    ("of downtime minutes month to date (", "（月初から対象日までのうち、書き出しにある日の停止時間に対する割合。"),
    ("min); MES reason text", "分）。停止理由の記録："),
    ("Nothing else is waiting on a decision. Details on the full Operations page (in this run's reply).",
     "ほかに判断を待っている事項はありません。詳細は完全版の生産レポート（この実行の返答）にあります。"),
    # exceptions
    ("Exceptions", "例外"),
    ("Covers the whole data window.", "データの全期間が対象です。"),
    ("No exceptions in the data window.", "対象期間に例外はありません。"),
    # periods
    ("Partial month", "月途中"),
    ("Day by day", "日別"),
    ("Days under plan", "計画未達の日数"),
    ("Day", "日"),
    ("Week", "週"),
    ("Month", "月"),
    # output vs plan
    ("Output against plan", "計画に対する実績"),
    ("Comparable parts within", "比較できる品番の実績は計画の"),
    ("of plan (all under), under plan on", "以内（すべて未達）。計画未達の日数："),
    ("of plan (all under).", "以内（すべて未達）。"),
    ("Output by part (table)", "品番別の実績（表）"),
    ("Under plan", "計画未達"),
    ("Exact match", "完全一致"),
    ("Variance", "差異"),
    ("Part", "品番"),
    ("Plan", "計画"),
    ("Good", "良品"),
    ("· MES:", "・実績："),
    ("plan:", "計画："),
    ("yes", "はい"),
    ("days.", "日。"),
    # downtime
    ("Downtime is unpriced: set MFG_DOWNTIME_COST_PER_HOUR or a plant profile rate.",
     "停止の損失額は未算出です。MFG_DOWNTIME_COST_PER_HOUR か工場設定の料率を設定してください。"),
    ("Downtime", "設備停止"),
    ("events (incl.", "件（うち"),
    ("ongoing),", "件は継続中）、"),
    ("min recorded.", "分を記録。"),
    ("carry no usable reason code (Other or blank).", "は使える停止理由の区分がありません（その他または空欄）。"),
    ("Machine (cell)", "設備（ライン）"),
    ("Start", "開始"),
    ("Minutes", "分"),
    ("Code", "区分"),
    ("Reason text", "停止理由"),
    ("Asset or code", "設備または区分"),
    ("Rank by minutes", "時間順"),
    ("Rank by events", "件数順"),
    ("Assets", "設備"),
    ("Named reason codes", "区分あり"),
    ("Recorded min", "記録した分"),
    ("Ongoing", "継続中"),
    ("Other or blank", "その他・空欄"),
    ("Events", "件数"),
    ("events (", "件（"),
    (") and", "）と"),
    ("min (", "分（"),
    ("min,", "分、"),
    ("events", "件"),
    # scrap and quality
    ("Scrap at standard cost, an estimate: nothing priced.", "不良の標準原価による概算：金額換算できる品番なし。"),
    ("Scrap at standard cost, an estimate:", "不良の標準原価による概算："),
    ("Scrap, cost and quality", "不良・損失・品質"),
    ("Share of priced $", "金額換算分に占める割合"),
    ("Priced $", "金額換算分"),
    ("Scrap $", "不良金額"),
    ("unpriced (no standard cost on file)", "金額換算なし（標準原価が未登録）"),
    ("not priced", "金額換算なし"),
    ("none priced", "金額換算なし"),
    ("quality = good ÷ (good + scrap); no rework column, so first-pass yield could not be applied.",
     "良品率＝良品÷（良品＋不良）。手直しの列がないため、直行率は出せません。"),
    ("Scrap", "不良"),
    ("Quality", "良品率"),
    ("OEE,", "設備総合効率（OEE）"),
    (": Availability", "：時間稼働率"),
    (", performance", "、性能稼働率"),
    (", composite OEE", "、OEE"),
    # what the report cannot show
    ("What this report can’t show yet", "このレポートでまだ分からないこと"),
    ("What this report can't show yet", "このレポートでまだ分からないこと"),
    ("is down now: the data stops at", "が今も停止しているか：データは次の日付で終わっています："),
    ("Whether ", ""),
    ("Which orders depend on", "どの受注が次に依存しているか："),
    (": the ERP holds no work order to sales order link.", "（生産指示と受注を結ぶデータがありません）"),
    ("Whether any customer received parts from a suspect lot: no shipment records in this drop.",
     "疑わしいロットの部品が客先に渡ったか：今回の書き出しに出荷記録がありません。"),
    ("any customer received parts from a suspect lot: no shipment records in this drop.",
     "疑わしいロットの部品が客先に渡ったか：今回の書き出しに出荷記録がありません。"),
    # data problems and gaps
    ("Data problems", "データの問題"),
    ("Waiting on a decision", "判断待ち"),
    ("Nothing waiting.", "判断待ちはありません。"),
    ("Other gaps in this run", "今回の実行で出せなかったもの"),
    ("OEE components: see the full Operations page.", "OEE の内訳：完全版の生産レポートを参照。"),
    ("All downtime: no downtime cost rate (MFG_DOWNTIME_COST_PER_HOUR not set, none in the plant's rates).",
     "停止全体：停止の時間単価がありません（MFG_DOWNTIME_COST_PER_HOUR も工場の料率も未設定）。"),
    ("scrap: no standard cost on file.", "の不良：標準原価が未登録。"),
    ("First-pass yield: the export has no rework column.", "直行率：書き出しに手直しの列がありません。"),
    ("Output by cell, week-over-week movers and reschedule proposals: on the full Operations page.",
     "ライン別の実績、前週からの変化、計画の組み替え案：完全版の生産レポートを参照。"),
    ("Material shortages: no BOM or inventory in this drop.", "材料の欠品：今回の書き出しに部品表と在庫がありません。"),
    ("Run assumptions", "この実行で置いた前提"),
    ("Production-day rule: calendar day, plant local (assumed; no plant profile and no MES shift labels).",
     "生産日の区切り：暦日・工場現地時刻（仮定。工場の設定も勤務区分の記録もありません）。"),
    ("Production-day rule: calendar day, plant local (assumed; the plant profile sets no day start and no MES shift labels).",
     "生産日の区切り：暦日・工場現地時刻（仮定。工場の設定に日の始まりがなく、勤務区分の記録もありません）。"),
    ("Every source is an export file; no system was queried live.", "すべて書き出しのファイルから集計しました。システムへの直接の問い合わせはしていません。"),
    ("Part-number normalizations", "品番の表記ゆれの統一"),
    ("None awaiting approval.", "承認待ちはありません。"),
    ("Mismatched records ·", "突き合わない記録・"),
    ("Integrity flags", "整合性の注意"),
    ("Not in the count above.", "上の件数には含めていません。"),
    ("Checked, nothing wrong", "確認済み・問題なし"),
    ("Not problems, and in no count.", "問題ではなく、件数にも含めていません。"),
    ("None.", "なし。"),
    ("Class", "分類"),
    ("Key", "キー"),
    ("What", "内容"),
    # footer and period suffixes
    ("Every number on this page is in the figures tab: figures.csv (", "このページの数値はすべて数値表にあります：figures.csv（"),
    (" rows) and figures-short-page.csv (", " 行）と figures-short-page.csv（"),
    (" rows), in the run's output folder, each with its filter.", " 行）。どちらも実行結果のフォルダにあり、行ごとに抽出条件がついています。"),
    ("This is the short Operations page for production day", "このページは次の生産日の生産レポート（要約）です："),
    ("The full Operations page is separate; keep both.", "完全版の生産レポートは別にあります。両方を保管してください。"),
    (" · day", "（日）"),
    (" · week", "（週）"),
    (" · month", "（月）"),
]
PHRASES.sort(key=lambda p: -len(p[0]))
# A one-word label ("Part", "Plan", "Scrap") is a column head or a tab, and the
# same word can sit inside data: a part number "Plan-7", a reason "Scrap bin
# full". One-word labels are therefore replaced only when they are the whole
# text node. Longer phrases may sit inside a node, but never inside a longer
# token ("Plan" in "Plant", "Day" in "Day_shift").
EXACT = {en: ja for en, ja in PHRASES if re.fullmatch(r"[A-Za-z]+", en)}
# Short connectives that also occur in plain English data (a reason text "worn
# to limit", "3 events logged"). In a node that carries no label they are
# rewritten only right after a figure ("6 events", "132 min,").
FRAGMENTS = {" to ", "events (", ") and", "min (", "min,", "events", "days.", "plan:", "· MES:"}


def _pattern(en):
    return re.compile((r"(?<![\w-])" if en[0].isalnum() else "") + re.escape(en)
                      + (r"(?![\w-])" if en[-1].isalnum() else ""))


PATTERNS = [(_pattern(en), ja) for en, ja in PHRASES if en not in EXACT and en not in FRAGMENTS]
FRAG_EXACT = {en.strip(): ja for en, ja in PHRASES if en in FRAGMENTS and en.strip() != "to"}
FRAG_PATTERNS = [(_pattern(en), ja) for en, ja in PHRASES if en in FRAGMENTS]
FRAG_AFTER_FIGURE = [(re.compile(r"(?<=\d)( ?)" + re.escape(en.strip()) + (r"(?![\w-])" if en.strip()[-1].isalnum() else "")),
                      ja) for en, ja in PHRASES if en in FRAGMENTS and en.strip() and en.strip()[0].isalpha()]
# Sentences that carry a value from the plant's settings.
VALUED = [(re.compile(r"Production-day rule: day starts (\d{1,2}:\d{2})[.]"), r"生産日の区切り：\1 に始まる。")]
# "95 of 153", "2026-11-19 to 2026-11-20": only between two figures.
BETWEEN = [(re.compile(r"(?<=\d) of (?=\d)"), "／"), (re.compile(r"(?<=\d) to (?=\d)"), "〜")]
JA = r"[　-ヿ一-鿿＀-￯]"


def translate(text):
    key = text.strip()
    if key in EXACT:
        return text.replace(key, EXACT[key])
    if key in FRAG_EXACT:                # a connective alone in its node sits between two figures
        return text.replace(key, FRAG_EXACT[key])
    if key in ("of", "to"):              # standing alone between two figures
        return text.replace(key, "／" if key == "of" else "〜")
    m = re.fullmatch(r"([A-Za-z]+) · (day|week|month)", key)
    if m and m.group(1) in EXACT:        # a section heading: "Downtime · day"
        return text.replace(key, EXACT[m.group(1)] + {"day": "（日）", "week": "（週）", "month": "（月）"}[m.group(2)])
    out = text
    for pat, ja in VALUED:
        out = pat.sub(ja, out)
    for pat, ja in PATTERNS:
        out = pat.sub(lambda _m, ja=ja: ja, out)
    if out != text:                      # a label node: its connectives are labels too
        for pat, ja in FRAG_PATTERNS:
            out = pat.sub(lambda _m, ja=ja: ja, out)
    else:                                # maybe data: touch connectives only after a figure
        for pat, ja in FRAG_AFTER_FIGURE:
            out = pat.sub(lambda m, ja=ja: m.group(1) + ja, out)
    for pat, ja in BETWEEN:
        out = pat.sub(lambda _m, ja=ja: ja, out)
    if out == text:
        # No label in this node: it is data (a part number, a reason text) or a
        # stop between two figures. Data is returned untouched.
        return out.replace(".", "。").replace(",", "、") if key in (".", ",") else out
    # English stops and commas the table left next to the Japanese it wrote.
    # Only a stop after a figure, a closing bracket or Japanese is rewritten, so
    # "No. 3" and "Rev. 2" stay; a decimal point has no space after it, so
    # "79.6" and "1,920" stay.
    out = re.sub(r"\.\s*(?=[）」])", "", out)
    out = re.sub(r"(?:^|(?<=[\d%）”\"]))\s*\.(?=\s|$)", "。", out)
    out = re.sub(r"(?<=%s)\.(?=\s|$)" % JA, "。", out)
    out = re.sub(r"(?<=[\d%）]),\s+(?=[\d" + JA[1:-1] + "]|$)", "、", out)
    return out


WEEKDAYS = {"Monday": "月", "Tuesday": "火", "Wednesday": "水", "Thursday": "木",
            "Friday": "金", "Saturday": "土", "Sunday": "日"}
MONTHS = {m: i + 1 for i, m in enumerate(
    "January February March April May June July August September October November December".split())}
D = r"\d{4}-\d{2}-\d{2}"


def period_label(text):
    """The period line the page's script writes when a Day/Week/Month tab is chosen."""
    m = re.fullmatch(r"(%s), (%s)" % ("|".join(WEEKDAYS), D), text)
    if m:
        return "%s（%s）" % (m.group(2), WEEKDAYS[m.group(1)])
    m = re.fullmatch(r"Week of (%s) to (%s)(?:\. Partial: data for (\d+) of (\d+) days \(([^)]*)\)"
                     r"(?:; the export has nothing for (.*))?)?" % (D, D), text)
    if m:
        out = "%s〜%s の週" % (m.group(1), m.group(2))
        if m.group(3):
            out += "。週の途中：%s 日のうち %s 日分のデータ（%s）" % (m.group(4), m.group(3), m.group(5).replace(", ", "、"))
        if m.group(6):
            out += "。書き出しにデータがない日：%s" % m.group(6).replace(", ", "、")
        return out
    m = re.fullmatch(r"(%s) to date: (\d+)-(\d+)" % "|".join(MONTHS), text)
    if m:
        # the engine labels the month from day 1, but sums only the days the exports hold
        return "%d月（月途中。%s〜%s日のうち書き出しにある日だけ）" % (MONTHS[m.group(1)], m.group(2), m.group(3))
    m = re.fullmatch(r"(%s)(?: (\d{4}))?" % "|".join(MONTHS), text)
    if m:
        return ("%s年" % m.group(2) if m.group(2) else "") + "%d月" % MONTHS[m.group(1)]
    return None


def localize_script(script, left):
    """The page's script holds the period labels (LABELS) and two strings it
    builds itself. Labels are rewritten one by one; the month-to-date test that
    reads the English label is pointed at the Japanese one."""
    def label(m):
        key = m.group(1)
        try:
            val = json.loads('"%s"' % m.group(2))
        except ValueError:      # an escape this table cannot read: leave the label in English and list it
            left.append(m.group(2))
            return m.group(0)
        ja = period_label(val)
        if ja is None:
            left.append(val)
            return m.group(0)
        return '"%s": %s' % (key, json.dumps(ja, ensure_ascii=False))

    def labels(m):
        return re.sub(r'"([^"]+)": "((?:[^"\\]|\\.)*)"', label, m.group(0))

    script = re.sub(r"LABELS=\{.*?\}(?=, state=)", labels, script, flags=re.S)
    script = script.replace(r"/ to date: 1-/", r"/月途中/")
    script = script.replace('back.textContent="Back to "+LATEST', 'back.textContent=LATEST+" に戻る"')
    script = script.replace('?". "+note:""', '?"。"+note:""')
    if r"/ to date: 1-/" in script or '"Back to "' in script:
        left.append("script: 月途中の判定か戻るボタンの文言を置き換えられなかった")
    return script


# The engine writes every amount as "$1,234.50" but converts no currency: it multiplies the
# plant's own standard cost and downtime rate, which a Japanese plant keeps in yen. The digits
# stay as they are; only the sign is put the Japanese way. Only a figure the engine drew as an
# amount (its own <span class="n" data-fig=...>) is rewritten: a "$" in a part number, a machine
# name or a reason text ("$5", "PN-$5", "paid $5, then") is data and stays as it is.
MONEY = re.compile(r'(<span class="n" data-fig="[^"]*">)\$(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(</span>)')
# "Top part SK-1 is 56.2% of it." spans three text nodes around the part and the share, and
# " is " alone also sits between two values elsewhere; the sentence is rewritten whole.
TOP_PART = re.compile(r'\. Top part (<code class="id">[^<]*</code>) is (<span class="n"[^>]*>[^<]*</span>) of it\.')

# The page leaves the PC (printed, mailed): it must not pass for an official Japanese edition.
NOTICE = ('<p style="margin:2em 0 1em;font-size:12px;color:#666">'
          "表示の日本語は、非公式の追加プラグイン（日本向けパック）による置き換えです。"
          "Anthropic の公式の日本語版ではありません。数値は元のページのままです。"
          "金額は、元のページのドルの記号を「円」に置き換えただけで、通貨の換算はしていません"
          "（品目の標準原価と停止の時間単価を円で入れた工場のための表示です）。</p>\n")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print(__doc__)
        return 2
    path = args[0]
    try:
        with io.open(path, encoding="utf-8") as f:
            page = f.read()
    except (OSError, UnicodeDecodeError) as e:
        print("要約ページを読めません: %s（%s）。集計の出力フォルダにある operations-short-*.html を渡す" % (path, e))
        return 2
    page = page.replace('<html lang="en"', '<html lang="ja"', 1)
    page = TOP_PART.sub(r"。不良金額が最も大きい品番は \1 で、全体の \2 を占める。", page)
    page = MONEY.sub(r"\1\2円\3", page)
    left = []

    def repl(m):
        raw = m.group(1)
        if not raw.strip():
            return m.group(0)
        text = html.unescape(raw)
        ja = translate(text)
        # Site name, machine names and part numbers are data, not labels.
        if re.search(r"[A-Za-z]{3,}|\b(?:of|to|by|in|on|at|or)\b", re.sub(r"\b(OEE|MES|ERP|BOM|MFG_[A-Z_]+|[\w-]+\.csv|[A-Z]{1,4}-?\d+[A-Za-z0-9-]*)\b", "", ja)):
            left.append(ja.strip())
        return ">" + html.escape(ja, quote=False) + "<"

    # Translate text between tags only; skip <style> and <script> bodies.
    parts = re.split(r"(<style.*?</style>|<script.*?</script>)", page, flags=re.S)
    for i, part in enumerate(parts):
        if part.startswith("<script"):
            parts[i] = localize_script(part, left)
        elif not part.startswith("<style"):
            part = part.replace('aria-label="Period"', 'aria-label="期間"')
            parts[i] = re.sub(r">([^<>]+)<", repl, part)
    out = path[:-5] + ".ja.html" if path.endswith(".html") else path + ".ja.html"
    text = "".join(parts)
    at = text.rfind("</body>")
    text = text[:at] + NOTICE + text[at:] if at >= 0 else text + NOTICE
    try:
        with io.open(out, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:       # e.g. the .ja.html is open elsewhere and locked
        print("日本語化したページを書けません: %s（%s）。開いているなら閉じてから、もう一度実行する" % (out, e.strerror or e))
        return 2
    uniq = []
    for x in left:
        if x not in uniq:
            uniq.append(x)
    print("written: %s | untranslated text nodes: %d" % (out, len(uniq)))
    for x in uniq:
        print("  " + x[:120])
    return 0


if __name__ == "__main__":
    sys.exit(main())
