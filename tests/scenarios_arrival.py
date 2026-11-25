"""Whether tonight's exports arrived, judged by their content rather than their names.

Called from run_regression.py. A plant whose system overwrites the same file name
every night has no date in the name, so the date in the name cannot tell a new
export from last night's. The conversion record keeps a digest of every export it
used and compares it with the last run on an earlier day.
"""
import io
import json
import os

RECORD = "exports-prep.run.json"


def _set_run_day(work, day):
    """Make the last run look as if it ran on another morning."""
    path = os.path.join(work, RECORD)
    with io.open(path, encoding="utf-8") as f:
        rec = json.load(f)
    rec["run_at"] = day + "T06:30:00+09:00"
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)


def _undated(work):
    """The plant's system overwrites the same names every night."""
    ex = os.path.join(work, "exports")
    for old, new in (("生産実績_20261120.csv", "生産実績_毎晩.csv"), ("設備停止記録_20261120.csv", "設備停止記録_毎晩.csv")):
        os.rename(os.path.join(ex, old), os.path.join(ex, new))
    return ex


def _warned(report):
    return any("と中身が同じ書き出しから作った" in x for x in report.get("log", []))


def _drop_last_stop(path):
    with io.open(path, encoding="cp932", newline="") as f:
        lines = f.read().splitlines()
    with io.open(path, "w", encoding="cp932", newline="") as f:
        f.write("\r\n".join(lines[:-1]) + "\r\n")


def scenario_undated_names(tmp, new_work, prep, check):
    print("\n[名前に日付のない書き出し] 毎晩同じ名前で上書きされる書き出しが、届いたかどうか")
    work = new_work(tmp, "undated", "demo")
    ex = _undated(work)
    report, _ = prep(work, 0)
    check("初めての変換では、比べる相手がないことを記録に残す（届いたかを決めない）",
          report.get("unchanged_outputs") == [] and report.get("compared_with") is None, report.get("compared_with"))
    _set_run_day(work, "2026-11-20")
    report, _ = prep(work, 0)
    check("前の日と中身が同じ書き出しは、名前に日付がなくても記録に注意を残す", _warned(report), report.get("log"))
    check("中身が同じだった出力の名前を、変換の結果に出す（downtime.csv を含む）",
          "downtime.csv" in (report.get("unchanged_outputs") or []), report.get("unchanged_outputs"))
    check("比べた相手の実行日を、変換の結果に出す", (report.get("compared_with") or {}).get("run_on") == "2026-11-20",
          report.get("compared_with"))
    report, _ = prep(work, 0)
    check("同じ朝にもう一度変換しても、前の日との比べを引き継ぐ",
          "downtime.csv" in (report.get("unchanged_outputs") or []) and _warned(report), report.get("unchanged_outputs"))

    work = new_work(tmp, "undated-new", "demo")
    ex = _undated(work)
    prep(work, 0)
    _set_run_day(work, "2026-11-20")
    _drop_last_stop(os.path.join(ex, "設備停止記録_毎晩.csv"))
    report, _ = prep(work, 0)
    check("中身が変わった停止記録は、届いたものとして扱う（downtime.csv を出さない）",
          "downtime.csv" not in (report.get("unchanged_outputs") or []), report.get("unchanged_outputs"))
    check("中身が変わっていない実績は、名前を出す（output.csv）",
          "output.csv" in (report.get("unchanged_outputs") or []), report.get("unchanged_outputs"))


def scenario_same_morning(tmp, new_work, prep, check):
    print("\n[同じ朝の2回目] 朝のレポートのあとに別の依頼で変換し直しても、誤報を出さない")
    work = new_work(tmp, "same-morning", "demo")
    prep(work, 0)
    report, _ = prep(work, 0)
    check("同じ日の2回目では「前回と同じ書き出し」を出さない", not _warned(report), report.get("log"))
    check("同じ日の2回目では、中身が同じだった出力を挙げない", report.get("unchanged_outputs") == [], report.get("unchanged_outputs"))
    _set_run_day(work, "2026-11-20")
    report, _ = prep(work, 0)
    check("前の日と同じ書き出しなら、名前に日付があっても注意を残す", _warned(report), report.get("log"))


def scenario_failed_between(tmp, new_work, prep, check):
    print("\n[失敗をはさんだ晩] 失敗した晩のあとでも、最後に変換できた日と比べる")
    work = new_work(tmp, "failed-between", "demo")
    _undated(work)
    prep(work, 0)
    _set_run_day(work, "2026-11-19")
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        good = f.read()
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        f.write("{ これは JSON ではない")
    prep(work, 2)
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        f.write(good)
    report, _ = prep(work, 0)
    check("失敗の記録をはさんでも、最後に変換できた日（11/19）と比べる",
          (report.get("compared_with") or {}).get("run_on") == "2026-11-19"
          and "downtime.csv" in (report.get("unchanged_outputs") or []), report.get("compared_with"))


def scenario_own_schedule(tmp, new_work, prep, check):
    print("\n[周期の違う書き出し] 週1回の書き出しを、毎晩の書き出しと日付で比べない")
    work = new_work(tmp, "own-schedule", "demo")
    ex = os.path.join(work, "exports")
    os.rename(os.path.join(ex, "設備停止記録_20261120.csv"), os.path.join(ex, "設備停止記録_20261113.csv"))
    _r, codes = prep(work, None)
    check("周期の指定がなければ、名前の日付のずれを出す（P16）", "P16" in codes, codes)
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    next(r for r in cfg["files"] if r["match"].startswith("設備停止"))["own_schedule"] = True
    cfg["confirmed"].pop("mapping_digest", None)
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, None)
    check("own_schedule を付けた規則は、名前の日付の比べから外す（P16 を出さない）", "P16" not in codes, codes)
    cfg["files"][0]["own_schedule"] = "yes"
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, 2)
    check("own_schedule が true か false でなければ、設定の誤りとして止める（P01）", codes == ["P01"], codes)


def _shift_record(work, day):
    """Move every date of today in the record to another day (the runs of that morning)."""
    import datetime
    path = os.path.join(work, RECORD)
    with io.open(path, encoding="utf-8") as f:
        text = f.read()
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text.replace(datetime.date.today().isoformat(), day))


def _write_record(work, rec):
    with io.open(os.path.join(work, RECORD), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)


def scenario_arrival_edges(tmp, new_work, prep, check):
    print("\n[到着の見分けの続き] 週1回の書き出し、同じ日の失敗、壊れた記録")
    work = new_work(tmp, "own-schedule-unchanged", "demo")
    _undated(work)
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    next(r for r in cfg["files"] if r["match"].startswith("設備停止"))["own_schedule"] = True
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    prep(work, None)
    _set_run_day(work, "2026-11-20")
    report, _ = prep(work, None)
    got = report.get("unchanged_outputs") or []
    check("own_schedule の規則の出力は、前の日と中身が同じでも挙げない（ほかの出力は挙げる）",
          "downtime.csv" not in got and "output.csv" in got, got)

    work = new_work(tmp, "failed-same-day", "demo")
    _undated(work)
    prep(work, 0)
    with io.open(cfg_path.replace("own-schedule-unchanged", "failed-same-day"), encoding="utf-8") as f:
        good = f.read()
    cfg2 = os.path.join(work, "jp-pack.json")
    with io.open(cfg2, "w", encoding="utf-8") as f:
        f.write("{ これは JSON ではない")
    prep(work, 2)
    with io.open(cfg2, "w", encoding="utf-8") as f:
        f.write(good)
    _shift_record(work, "2026-11-20")       # the good run and the failed run were both on 11/20
    report, _ = prep(work, 0)
    check("同じ日に成功と失敗があった翌日も、その日の成功した回と比べる",
          (report.get("compared_with") or {}).get("run_on") == "2026-11-20"
          and "downtime.csv" in (report.get("unchanged_outputs") or []), report.get("compared_with"))

    for label, rec in (("written が一覧", {"status": "ok", "run_at": "2026-11-20T06:30:00+09:00", "written": ["x"]}),
                       ("compared_with が文字", {"status": "failed", "run_at": "2026-11-20T06:30:00+09:00",
                                                 "written": {}, "compared_with": "x"}),
                       ("digests のない compared_with", {"status": "failed", "run_at": "2026-11-20T06:30:00+09:00",
                                                       "written": {}, "compared_with": {"run_on": "2026-11-19"}}),
                       ("run_at が日付でない", {"status": "ok", "run_at": "昨日",
                                             "written": {"downtime.csv": {"digests": ["x"]}}})):
        work = new_work(tmp, "bad-record-%d" % len(label), "demo")
        prep(work, 0)
        _write_record(work, rec)
        report, codes = prep(work, 0)
        check("前回の記録の形が壊れていても（%s）、比べずに変換を続ける" % label,
              report.get("status") == "ok" and report.get("compared_with") is None, (report.get("status"), codes))


def all_scenarios(tmp, new_work, prep, check):
    scenario_undated_names(tmp, new_work, prep, check)
    scenario_same_morning(tmp, new_work, prep, check)
    scenario_failed_between(tmp, new_work, prep, check)
    scenario_own_schedule(tmp, new_work, prep, check)
    scenario_arrival_edges(tmp, new_work, prep, check)
