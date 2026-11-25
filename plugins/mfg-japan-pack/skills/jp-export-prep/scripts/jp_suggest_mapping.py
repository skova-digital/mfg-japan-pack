#!/usr/bin/env python3
"""Propose a jp-pack.json from the headers of a Japanese plant's exports.

    python3 -I jp_suggest_mapping.py --exports exports/ --out jp-pack.proposed.json

Reads only the header row of each CSV (UTF-8 or Shift_JIS), recognises common
Japanese column names, guesses which role each file plays (output and plan in
one file, downtime, maintenance) and writes a settings proposal for
jp_export_prep.py. It never decides what a column means where Japanese plants
differ: those choices are written into the proposal with the most common
reading and listed under "_confirm" so a person at the plant answers them. The
proposal has no "confirmed" block, and jp_export_prep.py refuses to convert
until someone writes one (who answered, on what date, what they said) and saves
the file as jp-pack.json. Standard library only.
"""
import argparse
import csv
import io
import json
import os
import re
import sys

ENCODINGS = ("utf-8-sig", "cp932")

# canonical name -> Japanese header spellings seen in production-management exports
JP = {
    "date": ["日付", "生産日", "実績日", "作業日", "稼働日", "計画日", "年月日"],
    "part_number": ["品番", "品目コード", "品目番号", "部品番号", "製品コード", "製品番号", "図番"],
    "part_name": ["品名", "品目名", "部品名", "製品名"],
    "asset_id": ["設備", "設備名", "設備コード", "設備番号", "機械", "機械名", "号機", "マシン"],
    "cell": ["ライン", "ライン名", "職場", "工程名", "工程", "課"],
    "planned_qty": ["計画数", "計画数量", "予定数", "生産計画数", "指示数"],
    "gross_qty": ["実績数", "生産数", "加工数", "完成数", "出来高", "生産実績数"],
    "good_qty": ["良品数", "合格数", "良品"],
    "scrap_qty": ["不良数", "不良", "NG数", "不適合数", "廃却数"],
    "rework_qty": ["手直し数", "手直し", "再加工数"],
    "planned_time": ["計画稼働時間", "稼働時間", "負荷時間", "計画時間", "就業時間"],
    "stop_minutes": ["停止時間", "停止分", "ロス時間"],
    "cycle_time": ["サイクルタイム", "CT", "標準時間", "タクトタイム", "標準CT"],
    "work_order": ["作業指示番号", "製造指示番号", "指図番号", "指示番号", "製造番号", "オーダー番号", "ロット番号"],
    "maintenance_wo": ["作業指示番号", "保全指示番号", "依頼番号", "WO番号", "保全番号"],
    "start": ["停止開始", "開始時刻", "停止開始時刻", "開始", "発生時刻"],
    "end": ["停止終了", "終了時刻", "停止終了時刻", "終了", "復旧時刻"],
    "reason_code": ["停止区分", "区分", "停止分類", "分類", "ロス区分"],
    "reason_text": ["停止理由", "理由", "内容", "現象", "備考"],
    "opened_date": ["発行日", "依頼日", "受付日", "発生日"],
    "status": ["状態", "ステータス", "進捗", "対応状況"],
    "type": ["保全区分", "区分", "種別"],
    "description": ["内容", "作業内容", "依頼内容"],
}

UNIT = re.compile(r"[（(]\s*(秒|分|時間|h|min|sec|s)\s*[)）]", re.I)


def norm(h):
    return re.sub(r"[\s　]", "", UNIT.sub("", h))


def unit_of(h):
    m = UNIT.search(h)
    if not m:
        return None
    u = m.group(1).lower()
    return {"秒": "sec", "sec": "sec", "s": "sec", "分": "min", "min": "min", "時間": "h", "h": "h"}[u]


def header(path):
    """The first line only: a damaged row further down must not hide the headers."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536).replace(b"\r\n", b"\n").replace(b"\r", b"\n")   # CR-only files too
            first = head.split(b"\n", 1)[0]
    except OSError:
        return None, None
    for enc in ENCODINGS:
        try:
            text = first.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return None, None
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:          # e.g. a NUL byte: reported as unreadable, not as a traceback
        return None, None
    return enc, ([h.strip() for h in rows[0]] if rows else [])


def find(hdr, key, taken=()):
    by_norm = {norm(h): h for h in hdr if h not in taken}
    for sp in JP[key]:
        if sp in by_norm:
            return by_norm[sp]
    return None


def pattern(fn):
    return re.sub(r"(19|20)\d{6}", "*", fn)


def to_minutes(col, unit):
    return {"div": [col, 60]} if unit == "sec" else col if unit in (None, "min") else {"value": "要確認"}


def suggest_file(fn, hdr):
    f = lambda k, taken=(): find(hdr, k, taken)
    outs, confirm = [], []
    date, part, asset, cell = f("date"), f("part_number"), f("asset_id"), f("cell")
    planned, gross, good, scrap = f("planned_qty"), f("gross_qty"), f("good_qty"), f("scrap_qty")
    start = f("start")
    quantities = planned or gross or good

    # A stop record has a start time and a machine but no quantities. A
    # production export may also carry the job's start and end times, so the
    # quantity columns decide: with them it is production, not downtime.
    if start and asset and not quantities:                 # downtime events
        end = f("end")
        cols = {"asset_id": asset}
        start_has_date = date is None
        cols["started_at"] = start if start_has_date else {"join": [date, start], "sep": " "}
        if end:
            cols["ended_at"] = end if start_has_date else {"join": [date, end], "sep": " "}
        rc, rt = f("reason_code"), f("reason_text", (f("reason_code"),))
        if rc:
            cols["reason_code"] = rc
        if rt:
            cols["reason_text"] = rt
        outs.append({"file": "downtime.csv", "columns": cols})
        confirm.append("%s: 設備と「%s」の列があり、数量の列がないため、設備の停止の記録と判定した。停止の記録でなければ手で直す" % (fn, start))
        if not start_has_date:
            confirm.append("%s: 「%s」に日付が含まれていない前提で「%s」と連結した。日付つきの時刻なら連結を外す" % (fn, start, date))
            confirm.append("%s: 「%s」は停止が起きた日ですか、生産日ですか。夜勤や交替勤務で0時をまたぐ工場で生産日なら、"
                           "0時以降の停止は1日前の時刻として読まれる。生産日なら、この版の対応表では直せない。停止記録を、起きた日付つきの時刻か"
                           "「25:30」の形（翌日の 1:30 として読む）で出してもらい、それまで0時以降の停止に関わる数字は使わない" % (fn, date))
        return outs, confirm

    mwo = f("maintenance_wo")
    if mwo and asset and (f("opened_date") or f("status")) and not (planned or gross):
        cols = {"maintenance_wo": mwo, "asset_id": asset}
        for canon, key in (("opened_date", "opened_date"), ("status", "status"), ("type", "type"), ("description", "description")):
            c = f(key, tuple(cols.values()))
            if c:
                cols[canon] = c
        outs.append({"file": "maintenance.csv", "columns": cols})
        return outs, confirm

    if part and quantities:                              # production: output and/or plan
        if start:
            confirm.append("%s: 数量の列があるため生産の書き出しと判定した。「%s」の列（作業の開始時刻とみなした）は使っていない" % (fn, start))
        if gross or good:
            wo = f("work_order")
            cols = {}
            if wo:
                cols["work_order"] = wo
            else:
                keys = [c for c in (date, asset, part) if c]
                cols["work_order"] = {"join": keys, "sep": "-"}
                confirm.append("%s: 作業指示番号の列がないため、%s の連結で1行を特定した。同じ日・設備・品番の行が複数あるなら別の列を足す" % (fn, "・".join(keys)))
            if date:
                cols["production_day"] = date
            if asset:
                cols["asset_id"] = asset
            if cell:
                cols["cell"] = cell
            cols["part_number"] = part
            if good:
                cols["qty_good"] = good
            elif gross and scrap:
                cols["qty_good"] = {"sub": [gross, scrap]}
                confirm.append("%s: 「%s」は不良を含む加工数と読み、良品＝%s−%s とした。「%s」が良品だけの数なら \"qty_good\": \"%s\" に直す" % (fn, gross, gross, scrap, gross, gross))
            else:
                cols["qty_good"] = gross
                confirm.append("%s: 不良数の列がないため「%s」を良品数とした" % (fn, gross))
            if scrap:
                cols["qty_scrap"] = scrap
            rw = f("rework_qty")
            if rw:
                cols["qty_rework"] = rw
            cols["uom"] = {"value": "個"}
            confirm.append("%s: 数量の単位を「個」とした。重量や長さで数える品番があれば分ける" % fn)
            outs.append({"file": "output.csv", "columns": cols})
        if planned:
            cols = {"part_number": part, "planned_qty": planned}
            if date:
                cols["plan_date"] = date
            if asset:
                cols["asset_id"] = asset
                cols["work_center"] = asset
            if cell:
                cols["cell"] = cell
            pt = f("planned_time")
            if pt:
                u = unit_of(pt)
                cols["planned_hours"] = {"div": [pt, 60]} if u in (None, "min") else pt if u == "h" else {"div": [pt, 3600]}
                if u is None:
                    confirm.append("%s: 「%s」の単位が見出しにないため分とみなした" % (fn, pt))
            outs.append({"file": "plan.csv", "columns": cols})
        ct = f("cycle_time")
        if ct:
            u = unit_of(ct)
            per_unit = {"div": [ct, 60]} if u in (None, "sec") else ct if u == "min" else {"value": "要確認"}
            outs.append({"file": "routings.csv", "dedupe": True,
                         "columns": {"part_number": part, "op_seq": {"value": "10"},
                                     "work_center": asset or {"value": "要確認"}, "run_min_per_unit": per_unit}})
            confirm.append("%s: 「%s」を1個あたりの標準時間（%s）として工程表にした。実測の平均なら OEE の性能が実態とずれる" % (fn, ct, "秒" if u in (None, "sec") else u))
            if u == "h":
                confirm.append("%s: 「%s」の単位が時間で、対応表の書き方に掛け算がないため分に直せない。run_min_per_unit が「要確認」のままでは使えないので、書き出しを秒か分で出してもらう" % (fn, ct))
            if not (asset):
                confirm.append("%s: 設備の列がないため work_center に「要確認」を入れた" % fn)
            if u is None:
                confirm.append("%s: 「%s」の単位が見出しにないため秒とみなした" % (fn, ct))
        return outs, confirm

    return [], ["%s: 見出しから役割を判断できなかった（%s）。対応表を手で書く" % (fn, "、".join(hdr))]


ALWAYS_ASK = [
    "書き出しの1行目は見出しですか（表題や出力日時の行が先にありませんか）",
    "書き出しの最後に、合計や小計の行がありますか（あれば、書き出しの設定で外してもらう）",
]


def exports_entry(exports, out):
    """The exports folder as jp_export_prep resolves it: relative to the config's folder, else absolute.

    A bare folder name would point inside the working folder even when the
    plant's exports sit elsewhere (a shared drive), and the conversion would
    then report P04 for exports that did arrive."""
    target = os.path.abspath(exports)
    try:
        rel = os.path.relpath(target, os.path.dirname(os.path.abspath(out)))
    except ValueError:          # another drive on Windows
        return target
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return target
    return rel


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")   # Windows consoles default to cp932 under python -I
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--exports", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prepared", default="exports-prep")
    ap.add_argument("--time-zone", default="Asia/Tokyo")
    ap.add_argument("--force", action="store_true", help="overwrite --out even if it exists")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.exports):
        print(json.dumps({"error": "書き出しフォルダがありません: %s" % a.exports}, ensure_ascii=False))
        return 2
    if os.path.isdir(a.out):
        print(json.dumps({"error": "%s はフォルダです。--out にはファイル名（例: jp-pack.proposed.json）を渡す" % a.out},
                         ensure_ascii=False))
        return 2
    if os.path.exists(a.out) and not a.force:
        # a confirmed jp-pack.json holds the plant's answers; a proposal must never replace it
        print(json.dumps({"error": "%s は既にあります。上書きしません（確認済みの設定を消さないため）。別の名前を --out に渡す" % a.out},
                         ensure_ascii=False))
        return 2
    files, confirm, read, unread = [], [], [], []
    for fn in sorted(os.listdir(a.exports)):
        if not fn.lower().endswith(".csv"):
            if os.path.isfile(os.path.join(a.exports, fn)):
                unread.append(fn)
            continue
        enc, hdr = header(os.path.join(a.exports, fn))
        if hdr is None:
            confirm.append("%s: UTF-8 でも Shift_JIS でも読めない" % fn)
            continue
        read.append("%s（%s）: %s" % (fn, enc, "、".join(hdr)))
        outs, c = suggest_file(fn, hdr)
        rule = {"match": pattern(fn), "pick": "latest", "outputs": outs}
        if outs and rule in files:
            continue          # another day's file of the same export: one rule covers both
        confirm += c
        if outs:
            files.append(rule)
            if "*" in rule["match"]:
                confirm.append("%s: この書き出しは1ファイルに何日分入りますか。前日分も入る（複数日）なら pick は latest のまま、"
                               "その日の分だけなら \"pick\": \"all\" に直す" % fn)
    confirm += ALWAYS_ASK
    if unread:
        confirm.append("CSV 以外のファイルは対応表の対象外です（%s）。.xlsx はそのまま本体に渡り、ほかは使われません" % "、".join(unread))
    exports = exports_entry(a.exports, a.out)
    proposal = {"pack_config_version": 1, "time_zone": a.time_zone,
                "exports": exports, "prepared": a.prepared,
                "_status": "提案（未確認）。_confirm の各項目に工場の担当者が答えてから、confirmed を書き、"
                           "_status と _confirm を消して jp-pack.json として保存する",
                "_confirm": confirm, "files": files}
    try:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(proposal, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(json.dumps({"error": "%s に書けません（%s）。書き込めるフォルダのファイル名を --out に渡す"
                                   % (a.out, e.strerror or type(e).__name__)}, ensure_ascii=False))
        return 2
    print(json.dumps({"read": read, "confirm": confirm, "out": a.out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
