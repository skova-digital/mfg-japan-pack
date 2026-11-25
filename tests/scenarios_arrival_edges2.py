"""Arrival and target-day edges found by the second review from another model family.

Called from run_regression.py. Each scenario is a case where the conversion record
said more than it knew: an output that was never compared, a failed morning that
dropped the last good run, a stop time with an offset read on the wrong day, and a
production day taken from a file that was then refused.
"""
import io
import json
import os

RECORD = "exports-prep.run.json"


def _record(work):
    with io.open(os.path.join(work, RECORD), encoding="utf-8") as f:
        return json.load(f)


def _set_run_day(work, day):
    rec = _record(work)
    rec["run_at"] = day + "T06:30:00+09:00"
    with io.open(os.path.join(work, RECORD), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)


def scenario_compared_outputs(tmp, new_work, prep, check):
    print("\n[比べた出力] 前の日と比べられた出力だけを、届いたかどうかの判断に使う")
    work = new_work(tmp, "cmp-first", "demo")
    report, _ = prep(work, 0)
    check("初めての変換では、比べた出力がない（compared_outputs が空）", report.get("compared_outputs") == [],
          report.get("compared_outputs"))
    _set_run_day(work, "2026-11-20")
    report, _ = prep(work, 0)
    got = report.get("compared_outputs") or []
    check("前の日の変換があれば、日付の列を持つ出力を比べた出力に挙げる（output.csv、downtime.csv）",
          "output.csv" in got and "downtime.csv" in got, got)
    check("日付の列を持たない出力（maintenance.csv）は比べた出力に入れない", "maintenance.csv" not in got, got)

    work = new_work(tmp, "cmp-own", "demo")
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    next(r for r in cfg["files"] if r["match"].startswith("設備停止"))["own_schedule"] = True
    cfg["confirmed"].pop("mapping_digest", None)
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    prep(work, None)
    _set_run_day(work, "2026-11-20")
    report, _ = prep(work, None)
    got = report.get("compared_outputs") or []
    check("own_schedule の停止記録は比べた出力に入れない（届いたとも届かないとも言えない）。同じ回で実績は比べている",
          "downtime.csv" not in got and "downtime.csv" not in (report.get("unchanged_outputs") or [])
          and "output.csv" in got, got)
    check("中身が同じだった出力は、比べた出力の一部である",
          set(report.get("unchanged_outputs") or []) <= set(got), (report.get("unchanged_outputs"), got))


def _plant_yesterday():
    import datetime
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo("Asia/Tokyo"))
    except Exception:
        now = datetime.datetime.now()
    return (now.date() - datetime.timedelta(days=1)).isoformat()


def scenario_fresh_outputs(tmp, new_work, prep, check):
    print("\n[昨夜の書き出し] 前日の変換から変わった出力だけを、昨夜届いたものとする")
    from scenarios_arrival import _drop_last_stop
    work = new_work(tmp, "fresh-yesterday", "demo")
    prep(work, 0)
    _set_run_day(work, _plant_yesterday())
    _drop_last_stop(os.path.join(work, "exports", "設備停止記録_20261120.csv"))
    report, _ = prep(work, 0)
    check("前日の変換から中身が変わった停止記録は fresh_outputs に挙げる",
          "downtime.csv" in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))
    check("前日から変わっていない実績は fresh_outputs に挙げない",
          "output.csv" not in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))
    check("fresh_outputs と unchanged_outputs は重ならず、どちらも compared_outputs の一部である",
          not set(report.get("fresh_outputs") or []) & set(report.get("unchanged_outputs") or [])
          and set(report.get("fresh_outputs") or []) | set(report.get("unchanged_outputs") or [])
          <= set(report.get("compared_outputs") or []), report)

    work = new_work(tmp, "fresh-older", "demo")
    prep(work, 0)
    _set_run_day(work, "2026-11-01")
    _drop_last_stop(os.path.join(work, "exports", "設備停止記録_20261120.csv"))
    report, _ = prep(work, 0)
    check("何日も前の変換から変わっただけでは、昨夜届いたとはしない（fresh_outputs が空）",
          report.get("fresh_outputs") == [] and "downtime.csv" in (report.get("compared_outputs") or []),
          (report.get("fresh_outputs"), report.get("compared_outputs")))


def scenario_failed_same_morning(tmp, new_work, prep, check):
    print("\n[同じ朝の失敗] 変換できた朝のあと、すべての書き出しが読めなかった回でも、その朝の変換を引き継ぐ")
    work = new_work(tmp, "fail-after-good", "demo")
    prep(work, 0)
    ex = os.path.join(work, "exports")
    for name in os.listdir(ex):
        with io.open(os.path.join(ex, name), "w", encoding="utf-8") as f:
            f.write("見出し違い,列\r\n1,2\r\n")
    report, _ = prep(work, None)
    rec = _record(work)
    check("すべての書き出しが読めない回は failed として記録する", rec.get("status") == "failed", rec.get("status"))
    good = rec.get("last_good") or {}
    check("その記録に、同じ朝に変換できた回（last_good）を残す",
          bool(good.get("digests")) and good.get("digests", {}).get("output.csv") is not None, good)


def scenario_local_days(tmp, prep, check):
    print("\n[時差つきの時刻] 停止の時刻に時差が付いていても、工場の時刻帯の日で数える")
    from scenarios_hardening import mini
    work = mini(tmp, "tz-stop", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19T23:30:00Z,2026-11-19T23:50:00Z"],
                {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"})
    report, _ = prep(work, None)
    check("UTC の 11/19 23:30 の停止は、日本時間の 11/20 の停止として数える",
          (report.get("last_day_by_output") or {}).get("output.csv") == "2026-11-20", report.get("last_day_by_output"))
    work = mini(tmp, "tz-stop-hhmm", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19T23:30:00+0000,2026-11-19T23:50:00+0000"],
                {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"})
    report, _ = prep(work, None)
    check("時差が +0000 の形（コロンなし）でも、日本時間の 11/20 として数える",
          (report.get("last_day_by_output") or {}).get("output.csv") == "2026-11-20", report.get("last_day_by_output"))
    work = mini(tmp, "tz-prodday", ["指示", "日付", "品番", "良品"], ["A1,2026-11-19T23:30:00Z,SK-1,10"],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})
    report, _ = prep(work, None)
    check("生産日は本体と同じく先頭の日付で読む（時差つきでも latest_production_day は 11/19）",
          report.get("latest_production_day") == "2026-11-19", report.get("latest_production_day"))


def scenario_refused_days(tmp, prep, check):
    print("\n[断られた書き出しの日付] 列の並びが違って使わなかった書き出しの日を、対象日の候補にしない")
    from scenarios_hardening import mini, write_cfg
    work = mini(tmp, "p14-day", ["指示", "日付", "品番", "良品"], ["A1,2026/11/19,SK-1,10"],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})
    with io.open(os.path.join(work, "exports", "別ライン_20261120.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("指示,日付,品番,良品\r\nB1,2026/11/20,SK-2,5\r\n")

    def second_rule(cfg):
        cfg["files"].append({"match": "別ライン_*.csv", "pick": "latest", "outputs": [{"file": "output.csv", "columns": {
            "production_day": "日付", "work_order": "指示", "part_number": "品番", "qty_good": "良品"}}]})
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, second_rule)
    report, codes = prep(work, None)
    check("同じ出力に向けた2本目の書き出しの列の並びが違うと P14 で断る", "P14" in codes, codes)
    check("断った書き出しの日（11/20）を latest_production_day にしない",
          report.get("latest_production_day") == "2026-11-19", report.get("latest_production_day"))


def scenario_review3(tmp, prep, check):
    print("\n[3回目の指摘] 古い書き出しを外しただけの朝、出力ごとの作業指示番号、時刻の桁")
    from scenarios_hardening import mini, write_cfg, output_rows
    cols = {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"}
    work = mini(tmp, "archive-old", ["指示", "日付", "品番", "良品"], ["A1,2026/11/20,SK-1,10"], cols)
    with io.open(os.path.join(work, "exports", "実績_20261121.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("指示,日付,品番,良品\r\nA2,2026/11/21,SK-2,5\r\n")
    write_cfg(work, lambda c: (c["files"][0].__setitem__("pick", "all"), c["confirmed"].pop("mapping_digest", None)))
    prep(work, None)
    _set_run_day(work, _plant_yesterday())
    os.remove(os.path.join(work, "exports", "実績_20261120.csv"))
    report, _ = prep(work, None)
    check("古い書き出しを外しただけで新しい中身がない朝は、昨夜届いたとしない（fresh_outputs に出さない）",
          "output.csv" not in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))
    check("その出力は、中身が前回と同じもの（unchanged_outputs）として挙げる",
          "output.csv" in (report.get("unchanged_outputs") or []), report.get("unchanged_outputs"))

    work = mini(tmp, "sum-two-specs", ["指示", "日付", "品番", "良品"], ["WO-1,2026/11/20,SUM,10"],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})

    def plan(cfg):
        cfg["files"][0]["outputs"].append({"file": "plan.csv", "columns": {
            "work_order": {"join": ["日付", "品番"], "sep": "-"}, "plan_date": "日付", "planned_qty": "良品"}})
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, plan)
    _r, codes = prep(work, None)
    check("ある出力が作業指示番号 WO-1 を持つ行は、別の出力の連結に品番 SUM があっても除かない",
          "P18" not in codes and len(output_rows(work) or []) == 1, (codes, output_rows(work)))

    work = mini(tmp, "ampm-digits", ["設備", "開始", "終了"],
                ["MC-01,2026/11/20 100:30 AM,2026/11/20 10:45 AM"],
                {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"})
    _r, codes = prep(work, None)
    check("「100:30 AM」のような桁の多い時刻を 10:30 に変えず、読めない値（P19）として出す", "P19" in codes, codes)


def scenario_review4(tmp, prep, check):
    print("\n[4回目の指摘] 合流する2ラインの停止記録、当日の途中実績、全角かっこの負数")
    import datetime
    from scenarios_hardening import mini, write_cfg, output_rows
    dcols = {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"}
    yday = _plant_yesterday()
    work = mini(tmp, "two-lines-fresh", ["設備", "開始", "終了"],
                ["MC-01,%s 09:00,%s 09:10" % (yday, yday)], dcols)
    ex = os.path.join(work, "exports")
    with io.open(os.path.join(ex, "別ライン_20261120.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("設備,開始,終了\r\nMC-02,%s 10:00,%s 10:20\r\n" % (yday, yday))

    def two_rules(cfg):
        cfg["files"][0]["outputs"][0]["file"] = "downtime.csv"
        cfg["files"].append({"match": "別ライン_*.csv", "pick": "latest",
                             "outputs": [{"file": "downtime.csv", "columns": dict(dcols)}]})
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, two_rules)
    prep(work, None)
    _set_run_day(work, yday)
    with io.open(os.path.join(ex, "実績_20261120.csv"), "a", encoding="utf-8", newline="") as f:
        f.write("MC-01,%s 11:00,%s 11:05\r\n" % (yday, yday))      # only line 1's export changed
    report, _ = prep(work, None)
    check("2ラインの停止記録が合流する出力で、片方だけ変わった朝は fresh_outputs に挙げない（もう片方が届いたか分からない）",
          "downtime.csv" not in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))

    work = mini(tmp, "pick-all-fresh", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19 09:00,2026-11-19 09:10"], dcols)
    ex = os.path.join(work, "exports")
    os.rename(os.path.join(ex, "実績_20261120.csv"), os.path.join(ex, "実績_20261119.csv"))
    with io.open(os.path.join(ex, "実績_20261120.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("設備,開始,終了\r\nMC-02,2026-11-20 10:00,2026-11-20 10:20\r\n")

    def pick_all(cfg):
        cfg["files"][0]["outputs"][0]["file"] = "downtime.csv"
        cfg["files"][0]["pick"] = "all"
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, pick_all)
    prep(work, None)
    _set_run_day(work, yday)
    with io.open(os.path.join(ex, "実績_20261120.csv"), "a", encoding="utf-8", newline="") as f:
        f.write("MC-02,2026-11-20 11:00,2026-11-20 11:05\r\n")      # only one of the two exports changed
    report, _ = prep(work, None)
    check("1つの規則が複数の書き出しをまとめる出力（pick: all）も、どれが届いたか分からないので fresh_outputs に挙げない",
          "downtime.csv" not in (report.get("fresh_outputs") or []) and "downtime.csv" in (report.get("compared_outputs") or []),
          (report.get("fresh_outputs"), report.get("compared_outputs")))

    today = (datetime.date.fromisoformat(yday) + datetime.timedelta(days=1)).isoformat()
    work = mini(tmp, "partial-today", ["指示", "日付", "品番", "良品"],
                ["A1,%s,SK-1,10" % yday.replace("-", "/"), "A2,%s,SK-1,3" % today.replace("-", "/")],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})
    report, _ = prep(work, None)
    check("朝の書き出しに当日の途中までの実績があっても、latest_production_day は前日にする",
          report.get("latest_production_day") == yday, report.get("latest_production_day"))

    work = mini(tmp, "fw-paren", ["指示", "日付", "品番", "良品"],
                ["A1,2026/11/20,SK-1,（５）", "A2,2026/11/20,SK-2,10"],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})
    _r, codes = prep(work, None)
    rows = output_rows(work) or []
    check("全角かっこの負数「（５）」を -5 として読み、行を残して P09 で知らせる（出力ごと止めない）",
          "P07" not in codes and "P09" in codes and any(r[-1] == "-5" for r in rows), (codes, rows))


def scenario_review5(tmp, prep, check):
    print("\n[5回目の指摘] 小数点以下7桁の時刻がついた生産日")
    from scenarios_hardening import mini
    work = mini(tmp, "frac7-day", ["指示", "日付", "品番", "良品"],
                ["A1,2026-11-19T00:00:00.0000000,SK-1,10", "A2,2026-11-20T00:00:00.0000000,SK-1,12"],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})
    report, codes = prep(work, None)
    check("生産日「2026-11-20T00:00:00.0000000」は本体と同じく先頭10文字で読む（P19 を出さず、対象日の候補は 11/20）",
          "P19" not in codes and report.get("latest_production_day") == "2026-11-20",
          (codes, report.get("latest_production_day")))


def scenario_review6(tmp, prep, check):
    print("\n[6回目の指摘] 1本が消えた pick: all の朝、小数点以下7桁の停止時刻")
    from scenarios_hardening import mini, write_cfg, output_rows
    dcols = {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"}
    yday = _plant_yesterday()
    work = mini(tmp, "pick-all-one-gone", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19 09:00,2026-11-19 09:10"], dcols)
    ex = os.path.join(work, "exports")
    os.rename(os.path.join(ex, "実績_20261120.csv"), os.path.join(ex, "実績_20261119.csv"))
    with io.open(os.path.join(ex, "実績_20261120.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("設備,開始,終了\r\nMC-02,2026-11-20 10:00,2026-11-20 10:20\r\n")

    def pick_all(cfg):
        cfg["files"][0]["outputs"][0]["file"] = "downtime.csv"
        cfg["files"][0]["pick"] = "all"
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, pick_all)
    prep(work, None)
    _set_run_day(work, yday)
    os.remove(os.path.join(ex, "実績_20261119.csv"))        # one line's export is gone
    with io.open(os.path.join(ex, "実績_20261120.csv"), "a", encoding="utf-8", newline="") as f:
        f.write("MC-02,2026-11-20 11:00,2026-11-20 11:05\r\n")      # the other one changed
    report, _ = prep(work, None)
    check("pick: all で前日2本の書き出しのうち1本が消え、もう1本だけ変わった朝も fresh_outputs に挙げない",
          "downtime.csv" not in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))

    work = mini(tmp, "frac7-stop", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19T23:30:00.0000000Z,2026-11-19T23:45:00.1234567Z"], dcols)
    report, codes = prep(work, None)
    check("停止の開始「2026-11-19T23:30:00.0000000Z」を読めない値（P19）にせず、日本時間の 11/20 の停止として数える",
          "P19" not in codes and (report.get("last_day_by_output") or {}).get("output.csv") == "2026-11-20",
          (codes, report.get("last_day_by_output")))
    rows = output_rows(work) or []
    check("7桁の小数秒は6桁に切って書き出す（Python 3.10 以前の本体でも読める形）",
          rows[:1] == [["MC-01", "2026-11-19T23:30:00.000000Z", "2026-11-19T23:45:00.123456Z"]], rows)


def scenario_review7(tmp, prep, check):
    print("\n[7回目の指摘] 古い書き出しに戻った朝、Excel のシリアル値の日付、重複除去する出力の P23")
    from scenarios_hardening import mini, write_cfg, output_rows
    dcols = {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"}
    yday = _plant_yesterday()

    def two_nights(name):
        work = mini(tmp, name, ["設備", "開始", "終了"], ["MC-01,2026-11-19 09:00,2026-11-19 09:10"], dcols)
        ex = os.path.join(work, "exports")
        os.rename(os.path.join(ex, "実績_20261120.csv"), os.path.join(ex, "実績_20261119.csv"))
        with io.open(os.path.join(ex, "実績_20261118.csv"), "w", encoding="utf-8", newline="") as f:
            f.write("設備,開始,終了\r\nMC-01,2026-11-18 09:00,2026-11-18 09:30\r\n")
        prep(work, None)               # reads 実績_20261119 (pick: latest)
        _set_run_day(work, yday)
        return work, ex

    work, ex = two_nights("fallback-older")
    os.remove(os.path.join(ex, "実績_20261119.csv"))      # last night's file gone: the older one is picked
    report, _ = prep(work, None)
    check("前日に読んだ書き出しが消え、それより古い書き出しに戻った朝は fresh_outputs に挙げない",
          "output.csv" not in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))

    work, ex = two_nights("forward-newer")
    with io.open(os.path.join(ex, "実績_20261120.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("設備,開始,終了\r\nMC-01,2026-11-20 09:00,2026-11-20 09:05\r\n")
    report, _ = prep(work, None)
    check("前日より新しい日付の書き出しが届いた朝は、これまでどおり fresh_outputs に挙げる",
          "output.csv" in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))

    work = mini(tmp, "excel-serial-day", ["指示", "日付", "品番", "良品"],
                ["A1,2026-11-19,SK-1,10", "A2,46346,SK-1,12"],
                {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"})
    report, codes = prep(work, None)
    rows = output_rows(work) or []
    check("生産日の Excel のシリアル値「46346」を本体と同じく 2026-11-20 と読む（P19 を出さず、対象日の候補は 11/20）",
          "P19" not in codes and report.get("latest_production_day") == "2026-11-20"
          and [r[1] for r in rows] == ["2026-11-19", "2026-11-20"],
          (codes, report.get("latest_production_day"), rows))
    work = mini(tmp, "excel-serial-stop", ["設備", "開始", "終了"], ["MC-01,46345.9375,46345.9479166667"], dcols)
    _r, codes = prep(work, None)
    rows = output_rows(work) or []
    check("停止の時刻の Excel のシリアル値も、本体と同じ時刻（2026-11-19 22:30:00）で書き出す",
          "P19" not in codes and rows[:1] == [["MC-01", "2026-11-19 22:30:00", "2026-11-19 22:45:00"]], (codes, rows))

    pcols = {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"}
    work = mini(tmp, "dedupe-p23", ["指示", "日付", "品番", "良品"],
                ["A1,2026/11/20,SK-1,10", "A1,2026/11/20,SK-1,10", "A2,2026/11/20,SK-2,5"], pcols)
    write_cfg(work, lambda c: (c["files"][0]["outputs"][0].__setitem__("dedupe", True),
                               c["confirmed"].pop("mapping_digest", None)))
    _r, codes = prep(work, None)
    check("重複除去（dedupe）する出力で、まったく同じ行の重なりには P23 を出さない（書き出すと1行になる）",
          "P23" not in codes and len(output_rows(work) or []) == 2, (codes, output_rows(work)))
    work = mini(tmp, "dedupe-p23-diff", ["指示", "日付", "品番", "良品"],
                ["A1,2026/11/20,SK-1,10", "A1,2026/11/20,SK-1,7"], pcols)
    write_cfg(work, lambda c: (c["files"][0]["outputs"][0].__setitem__("dedupe", True),
                               c["confirmed"].pop("mapping_digest", None)))
    _r, codes = prep(work, None)
    check("重複除去する出力でも、数が違う行どうしの重なりには P23 を出す", "P23" in codes, codes)


def scenario_review_claude3(tmp, prep, check):
    print("\n[記録の形と時刻の形] 手で書き換えた記録の from、ラインが入れ替わった pick: all、本体が古い Python でも読める時刻の形")
    from scenarios_hardening import mini, write_cfg, output_rows
    dcols = {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"}
    yday = _plant_yesterday()
    work = mini(tmp, "hand-edited-from", ["設備", "開始", "終了"], ["MC-01,2026-11-19 09:00,2026-11-19 09:10"], dcols)
    prep(work, None)
    rec = _record(work)
    good = {"run_on": yday, "digests": {k: v["digests"] for k, v in rec["written"].items()}, "from": ["x"]}
    rec.update({"status": "failed", "run_at": yday + "T06:30:00+09:00", "last_good": good})
    with io.open(os.path.join(work, RECORD), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    with io.open(os.path.join(work, "exports", "実績_20261120.csv"), "a", encoding="utf-8", newline="") as f:
        f.write("MC-01,2026-11-19 11:00,2026-11-19 11:05\r\n")
    report, _ = prep(work, None)
    check("記録の from を手で書き換えて形が崩れていても、変換は止まらず、届いたとも言わない",
          isinstance(report, dict) and report.get("status") in ("ok", "partial")
          and "output.csv" not in (report.get("fresh_outputs") or []),
          (report or {}).get("status") if isinstance(report, dict) else report)

    work = mini(tmp, "pick-all-line-swap", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19 09:00,2026-11-19 09:10"], dcols)
    ex = os.path.join(work, "exports")
    os.rename(os.path.join(ex, "実績_20261120.csv"), os.path.join(ex, "実績_A_20261119.csv"))

    def pick_all(cfg):
        cfg["files"][0]["outputs"][0]["file"] = "downtime.csv"
        cfg["files"][0]["pick"] = "all"
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, pick_all)
    prep(work, None)                     # yesterday: line A's export only
    _set_run_day(work, yday)
    os.remove(os.path.join(ex, "実績_A_20261119.csv"))
    with io.open(os.path.join(ex, "実績_B_20261120.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("設備,開始,終了\r\nMC-02,2026-11-20 10:00,2026-11-20 10:20\r\n")
    report, _ = prep(work, None)         # today: line B's export only, with a later date
    check("pick: all で前日はラインA、今朝はラインBの書き出しが1本ずつのとき、日付が新しくても fresh_outputs に挙げない",
          "downtime.csv" not in (report.get("fresh_outputs") or []), report.get("fresh_outputs"))

    work = mini(tmp, "py310-forms", ["設備", "開始", "終了"],
                ["MC-01,2026-11-19T23:30:00.5+0900,2026-11-19T23:45:00.12345+0900"], dcols)
    _r, codes = prep(work, None)
    rows = output_rows(work) or []
    check("小数秒が1〜5桁の時刻と、コロンのない時差は、Python 3.10 以前の本体も読める形（6桁・+09:00）で書き出す",
          "P19" not in codes and rows[:1] == [["MC-01", "2026-11-19T23:30:00.500000+09:00", "2026-11-19T23:45:00.123450+09:00"]],
          (codes, rows))


def all_scenarios(tmp, new_work, prep, check):
    scenario_review_claude3(tmp, prep, check)
    scenario_review7(tmp, prep, check)
    scenario_review6(tmp, prep, check)
    scenario_review5(tmp, prep, check)
    scenario_review4(tmp, prep, check)
    scenario_review3(tmp, prep, check)
    scenario_compared_outputs(tmp, new_work, prep, check)
    scenario_fresh_outputs(tmp, new_work, prep, check)
    scenario_failed_same_morning(tmp, new_work, prep, check)
    scenario_local_days(tmp, prep, check)
    scenario_refused_days(tmp, prep, check)
