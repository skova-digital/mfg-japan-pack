"""Total rows on the fictional plant's own mapping, and arrival judged only on dated outputs.

Called from run_regression.py. The fictional plant builds its work order by joining
date, machine and part (its export has no order number), which is the mapping the
suggestion script writes for such exports. Total rows are tried on that mapping
itself, and the figures are compared with the expected values: a total row kept as
a line would add its quantities to the day.
"""
import io
import json
import os

PROD = "生産実績_20261120.csv"
MAINT = "保全作業指示.csv"
OEE = "oee.2026-11-20.oee"
PLAN = "plan.2026-11-20.qty"


def _append(path, line, enc):
    with io.open(path, encoding=enc, newline="") as f:
        text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    with io.open(path, "w", encoding=enc, newline="") as f:
        f.write(text.rstrip("\r\n") + nl + line + nl)


def _set_run_day(work, day):
    path = os.path.join(work, "exports-prep.run.json")
    with io.open(path, encoding="utf-8") as f:
        rec = json.load(f)
    rec["run_at"] = day + "T06:30:00+09:00"
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)


def scenario_totals_on_plant(tmp, new_work, prep, check, pulse, figures, expected):
    print("\n[合計行と架空の工場の対応表] 作業指示番号を連結で作る対応表のまま、合計の行を足す")
    want = expected["demo"]["figures"][OEE]
    for name, line, what in (
        ("total-machine", "2026-11-20,第1ライン,合計,SK-1042,,960,883,9,900,50,52",
         "設備の欄が「合計」の行（境界の確認で使った入力そのもの）"),
        ("total-line", "2026-11-20,合計,,,,960,883,9,900,50,52",
         "ラインの欄が「合計」で、設備と品番が空の行"),
    ):
        work = new_work(tmp, name, "demo")
        _append(os.path.join(work, "exports", PROD), line, "cp932")
        report, codes = prep(work, None)
        check("%sを合計の行として除く（P18）" % what, "P18" in codes, codes)
        check("%sを足しても、明細として残した行に数えない" % what,
              not (report.get("kept_total_rows") or {}).get(PROD), report.get("kept_total_rows"))
        fig = figures(pulse(work))
        check("%sを足しても、OEE は %s のまま" % (what, want), fig.get(OEE) == want, fig.get(OEE))

    work = new_work(tmp, "total-kept-line", "demo")
    _append(os.path.join(work, "exports", PROD), "2026-11-20,第1ライン,NC旋盤-09,SK-9999,小計,10,10,0,60,0,52", "cp932")
    report, codes = prep(work, None)
    check("品名だけが「小計」で、設備と品番のある行は明細として残す（P18 を出さない）", "P18" not in codes, codes)
    check("合計の語を含んで残した行を、変換の結果の kept_total_rows に出す（報告の最初の段落に書く材料）",
          (report.get("kept_total_rows") or {}).get(PROD) == 1, report.get("kept_total_rows"))

    work = new_work(tmp, "total-maint", "demo")
    _append(os.path.join(work, "exports", MAINT), "WO-26-0399,MC-05,2026-11-20,事後保全,合計,未着手,保全課 保全担当E", "utf-8")
    report, codes = prep(work, None)
    with io.open(os.path.join(work, "exports", MAINT), encoding="utf-8") as f:
        want_rows = sum(1 for line in f if line.strip()) - 1
    with io.open(os.path.join(work, "exports-prep", "maintenance.csv"), encoding="utf-8") as f:
        rows = sum(1 for _ in f) - 1
    check("作業指示番号も日付も読まない書き出し（保全の一覧）では、合計の語がある行を除かない",
          "P18" not in codes and rows == want_rows, (codes, rows, want_rows))
    check("その行も kept_total_rows に出す", (report.get("kept_total_rows") or {}).get(MAINT) == 1,
          report.get("kept_total_rows"))


def scenario_arrival_dated_only(tmp, new_work, prep, check):
    print("\n[日付のない一覧] 保全の一覧のように、変わらない日がふつうにある書き出しを「届いていない」と言わない")
    work = new_work(tmp, "arrival-dated", "demo")
    prep(work, 0)
    _set_run_day(work, "2026-11-20")
    report, _ = prep(work, 0)
    unchanged = report.get("unchanged_outputs") or []
    check("前の日と同じ書き出しでも、日付の列を持たない出力（maintenance.csv）は挙げない",
          "maintenance.csv" not in unchanged, unchanged)
    check("日付の列を持つ出力（output.csv と downtime.csv）は挙げる",
          "output.csv" in unchanged and "downtime.csv" in unchanged, unchanged)


def scenario_totals_by_spec(tmp, prep, check):
    print("\n[合計行と作業指示番号の書き方] 連結、引き算、出力が2つある規則")
    from scenarios_hardening import mini, write_cfg, output_rows
    jcols = {"work_order": {"join": ["日付", "設備", "品番"], "sep": "-"}, "production_day": "日付",
             "asset_id": "設備", "part_number": "品番", "qty_good": "良品"}
    work = mini(tmp, "tot-join-blank", ["日付", "設備", "品番", "良品", "備考"],
                ["2026/11/20,MC-01,SK-1,10,", "2026/11/20,MC-09,,4,小計"], jcols)
    _r, codes = prep(work, None)
    rows = output_rows(work) or []
    check("連結の元の列が1つでも空で、合計の語がある行は除く（その行は作業指示番号を持たない）",
          [r[2] for r in rows] == ["MC-01"] and "P18" in codes, (codes, rows))

    scols = {"work_order": {"sub": ["番号", "枝番"]}, "production_day": "日付", "qty_good": "良品"}
    work = mini(tmp, "tot-sub", ["番号", "枝番", "日付", "良品", "備考"],
                ["100,1,2026/11/20,10,", "100,,2026/11/20,99,合計"], scols)
    _r, codes = prep(work, None)
    check("引き算で作る作業指示番号も、片方が空なら空として見る（合計の語がある行を除く）",
          len(output_rows(work) or []) == 1 and "P18" in codes, (codes, output_rows(work)))

    work = mini(tmp, "tot-two-outputs", ["指示", "日付", "設備", "良品", "備考"],
                ["WO-1,2026/11/20,,10,TOTAL"],
                {"work_order": "指示", "production_day": "日付", "qty_good": "良品"})

    def two(cfg):
        cfg["files"][0]["outputs"].append({"file": "plan.csv", "columns": {
            "work_order": {"join": ["日付", "設備"], "sep": "-"}, "plan_date": "日付", "planned_qty": "良品"}})
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, two)
    report, codes = prep(work, None)
    check("出力が2つある規則で、片方の出力に作業指示番号があれば明細として残す",
          "P18" not in codes and len(output_rows(work) or []) == 1, (codes, output_rows(work)))
    check("その行は kept_total_rows に数える", (report.get("kept_total_rows") or {}).get("実績_20261120.csv") == 1,
          report.get("kept_total_rows"))


def all_scenarios(tmp, new_work, prep, check, pulse, figures, expected):
    scenario_totals_on_plant(tmp, new_work, prep, check, pulse, figures, expected)
    scenario_totals_by_spec(tmp, prep, check)
    scenario_arrival_dated_only(tmp, new_work, prep, check)
