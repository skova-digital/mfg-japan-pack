"""Scenarios for inputs a real plant can hand the pack: hand-written settings,
odd cells, folder names, and files that cannot be read or replaced.

Each scenario states what must happen in words and fails when the pack crashes,
deletes something it should not, or lets a wrong number through silently.
Called from run_regression.py, which owns the check() counter.
"""
import csv
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "plugins", "mfg-japan-pack", "skills", "jp-export-prep", "scripts")
CONFIRMED = {"by": "試験", "on": "2026-11-24", "answers": {"実績数": "良品だけの数"}}


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mini(tmp, name, header, rows, columns, extra=None, prepared="exports-prep", exports="exports", encoding="utf-8"):
    """A working folder with one export and one rule that maps it to output.csv."""
    work = os.path.join(tmp, name)
    ex = os.path.join(work, exports)
    os.makedirs(ex)
    with io.open(os.path.join(ex, "実績_20261120.csv"), "w", encoding=encoding, newline="") as f:
        f.write("\r\n".join([",".join(header)] + rows) + "\r\n")
    cfg = {"pack_config_version": 1, "time_zone": "Asia/Tokyo", "exports": exports, "prepared": prepared,
           "confirmed": CONFIRMED,
           "files": [{"match": "実績_*.csv", "pick": "latest", "outputs": [{"file": "output.csv", "columns": columns}]}]}
    if extra:
        cfg.update(extra)
    with io.open(os.path.join(work, "jp-pack.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    if isinstance(cfg.get("files"), list) and cfg["files"]:   # the plant confirmed this mapping: record it as confirmed
        subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "jp_export_prep.py"),
                        "--config", os.path.join(work, "jp-pack.json"), "--seal"], capture_output=True)
    return work


def write_cfg(work, mutate):
    path = os.path.join(work, "jp-pack.json")
    with io.open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    mutate(cfg)
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)


def output_rows(work):
    path = os.path.join(work, "exports-prep", "output.csv")
    if not os.path.exists(path):
        return None
    with io.open(path, encoding="utf-8") as f:
        return [line.rstrip("\r\n").split(",") for line in f][1:]


COLS = {"work_order": "指示", "production_day": "日付", "part_number": "品番", "qty_good": "良品"}
HDR = ["指示", "日付", "品番", "良品"]


def scenario_cells(tmp, prep, check):
    print("\n[セルの値] 列のずれ、カンマ、全角、負の表記、8桁の日付")
    work = mini(tmp, "overflow", HDR, ["A1,2026/11/20,SK-1,1,920", "A2,2026/11/20,SK-2,30"], COLS)
    report, codes = prep(work, 2)
    check("引用符のないカンマで列が多い行を、問題として出す（P17）", "P17" in codes, codes)
    rows = output_rows(work) or []
    check("列がずれた行の数字を出力に入れない（1 や 920 が良品数にならない）",
          not any(r[3] in ("1", "920") for r in rows), rows)

    work = mini(tmp, "comma", HDR, ['A1,2026/11/20,SK-1,"1,5"'], COLS)
    _r, codes = prep(work, 2)
    check("「1,5」を 15 と読まず、数として読めない値として出す（P07）", "P07" in codes, codes)

    work = mini(tmp, "thousands", HDR, ['A1,2026/11/20,SK-1,"1,920"', "A2,2026/11/20,SK-2,１２３"], COLS)
    prep(work, 0)
    got = [r[3] for r in (output_rows(work) or [])]
    check("桁区切りの「1,920」と全角の「１２３」を 1920 と 123 にする", got == ["1920", "123"], got)

    work = mini(tmp, "negative", HDR, ["A1,2026/11/20,SK-1,▲5", "A2,2026/11/20,SK-2,−3", "A3,2026/11/20,SK-3,(4)"], COLS)
    _r, codes = prep(work, 1)
    got = [r[3] for r in (output_rows(work) or [])]
    check("「▲5」「−3」「(4)」を負の数として読み、良品数が負の行として出す（P09）",
          "P09" in codes and got == ["-5", "-3", "-4"], (codes, got))

    work = mini(tmp, "yyyymmdd", HDR, ["A1,20261120,SK-1,10"], COLS)
    prep(work, 0)
    got = [r[1] for r in (output_rows(work) or [])]
    check("区切りのない8桁の日付「20261120」を 2026-11-20 にする", got == ["2026-11-20"], got)

    cols = dict(COLS, run_min_per_unit={"div": ["秒", 60]})
    work = mini(tmp, "precision", HDR + ["秒"], ["A1,2026/11/20,SK-1,10,52"], cols)
    prep(work, 0)
    got = [r[4] for r in (output_rows(work) or [])]
    check("割り算の結果を小数4桁で切らない（52 秒 ÷ 60 が 0.8667 にならない）",
          got and abs(float(got[0]) - 52 / 60) < 1e-6, got)


def scenario_settings(tmp, prep, check, run_check):
    print("\n[手で書いた設定] 形の誤りをエラー画面にしない")
    cases = [
        ("div0", lambda c: c["files"][0]["outputs"][0]["columns"].__setitem__("qty_good", {"div": ["良品", 0]}), "P01"),
        ("notstr", lambda c: c["files"][0]["outputs"][0]["columns"].__setitem__("qty_good", 5), "P01"),
        ("sub1", lambda c: c["files"][0]["outputs"][0]["columns"].__setitem__("qty_good", {"sub": ["良品"]}), "P01"),
        ("exnull", lambda c: c.__setitem__("exports", None), "P01"),
        ("pick", lambda c: c["files"][0].__setitem__("pick", "All"), "P01"),
        ("dupname", lambda c: c["files"][0]["outputs"].append({"file": "Output.csv", "columns": COLS}), "P15"),
        ("reserved", lambda c: c["files"][0]["outputs"][0].__setitem__("file", "con.csv"), "P15"),
    ]
    for name, mutate, want in cases:
        work = mini(tmp, "cfg-" + name, HDR, ["A1,2026/11/20,SK-1,10"], COLS)
        write_cfg(work, mutate)
        report, codes = prep(work, None)
        check("設定の誤り「%s」をエラー画面にせず %s として返す" % (name, want),
              report.get("status") != "crash" and want in codes, (report.get("status"), codes, report.get("stderr", "")[-200:]))
    work = mini(tmp, "cfg-basetested", HDR, ["A1,2026/11/20,SK-1,10"], COLS, extra={"base_tested": "1.0.0"})
    code, lines, err = run_check(work)
    check("base_tested の形が違っても、事前確認がエラー画面にならない", "Traceback" not in err and lines, err[-200:])


def scenario_folders(tmp, prep, check):
    print("\n[フォルダ] 作り直しで元の書き出しを消さない、読めない書き出し")
    work = mini(tmp, "case", HDR, ["A1,2026/11/20,SK-1,10"], COLS, prepared="Prep", exports=os.path.join("prep", "in"))
    with io.open(os.path.join(work, "Prep.run.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    _r, codes = prep(work, 2)
    check("変換後のフォルダの中に書き出しがある設定（大文字小文字だけ違う名前）を P11 で止める", codes == ["P11"], codes)
    check("元の書き出しが残っている", os.path.exists(os.path.join(work, "prep", "in", "実績_20261120.csv")))

    mod = load("jp_export_prep")
    try:
        mod.read_rows(os.path.join(tmp, "case"))       # a folder: open() fails with an OSError
        got = "例外なし"
    except mod.Stop as e:
        got = e.code
    except OSError as e:
        got = "OSError " + type(e).__name__
    check("開けない書き出しを、P05（読めない）として返す", got == "P05", got)

    if os.name == "nt":
        work = mini(tmp, "locked", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
        prep(work, 0)
        held = io.open(os.path.join(work, "exports-prep", "output.csv"), "rb")   # Excel holds a file like this
        try:
            report, codes = prep(work, 2)
        finally:
            held.close()
        with io.open(os.path.join(work, "exports-prep.run.json"), encoding="utf-8") as f:
            rec = json.load(f)
        check("変換後のフォルダを作り直せなかった晩は、記録を failed にする", rec.get("status") == "failed", rec.get("status"))
        left = [d for d in os.listdir(work) if ".tmp-" in d]
        check("作りかけの一時フォルダを残さない", not left, left)


def scenario_suggest(tmp, check, run):
    print("\n[対応表の提案] 役割の判定と、確認済みの設定を守ること")
    script = os.path.join(SCRIPTS, "jp_suggest_mapping.py")
    work = os.path.join(tmp, "suggest")
    ex = os.path.join(work, "exports")
    os.makedirs(ex)
    with io.open(os.path.join(ex, "作業実績_20261120.csv"), "w", encoding="cp932", newline="") as f:
        f.write("日付,設備,品番,開始時刻,終了時刻,実績数,不良数\r\n2026/11/20,MC-01,SK-1,8:30,17:00,100,2\r\n")
    out = os.path.join(work, "jp-pack.proposed.json")
    code, _o, err = run(script, "--exports", ex, "--out", out)
    with io.open(out, encoding="utf-8") as f:
        files = [o["file"] for rule in json.load(f)["files"] for o in rule["outputs"]]
    check("開始時刻の列がある生産実績を、停止の記録と判定しない", "output.csv" in files and "downtime.csv" not in files, files)

    with io.open(os.path.join(ex, "設備停止_20261120.csv"), "w", encoding="cp932", newline="") as f:
        f.write("日付,設備,開始時刻,終了時刻,停止理由\r\n2026/11/20,MC-01,23:40,0:20,刃具交換\r\n")
    code, out_s, err = run(script, "--exports", ex, "--out", out + "3")
    try:
        asked = json.loads(out_s).get("confirm", [])
    except ValueError:
        asked = [err[-200:]]
    check("停止記録の日付と時刻を連結したとき、その日付が起きた日か生産日か（夜勤の工場）を確認事項に出す",
          any("起きた日" in x and "生産日" in x for x in asked), asked)

    confirmed = os.path.join(work, "jp-pack.json")
    with io.open(confirmed, "w", encoding="utf-8") as f:
        f.write('{"confirmed": {"by": "製造課長"}}')
    code, _o, err = run(script, "--exports", ex, "--out", confirmed)
    with io.open(confirmed, encoding="utf-8") as f:
        kept = "製造課長" in f.read()
    check("既にある設定ファイルを上書きしない", code != 0 and kept, (code, kept))
    code, _o, err = run(script, "--exports", os.path.join(work, "ない"), "--out", out + "2")
    check("書き出しフォルダがないとき、エラー画面ではなく言葉で返す", code != 0 and "Traceback" not in err, err[-200:])


def scenario_localize(tmp, check, run):
    print("\n[要約ページの日本語化] データの文字列を訳さない、読めないファイル")
    script = os.path.join(SCRIPTS, "jp_localize_page.py")
    code, _o, err = run(script, os.path.join(tmp, "ない.html"))
    check("ないファイルを渡したとき、エラー画面ではなく言葉で返す", code != 0 and "Traceback" not in err, err[-200:])
    page = os.path.join(tmp, "page.html")
    with io.open(page, "w", encoding="utf-8") as f:
        f.write('<html lang="en"><body><h2>Downtime</h2><td>Belt worn down to limit</td>'
                '<td>events logged by night shift</td><p>6 events</p></body></html>')
    run(script, page)
    with io.open(os.path.join(tmp, "page.ja.html"), encoding="utf-8") as f:
        ja = f.read()
    check("英語の停止理由（データ）の中の to や events を訳さない",
          "Belt worn down to limit" in ja and "events logged by night shift" in ja, ja)
    check("数字の直後の events は訳す（6 件）", "6 件" in ja and ">設備停止<" in ja, ja)


def scenario_export_contents(tmp, prep, check, run):
    """Inputs a real export can carry: total rows, dates and times, compatibility characters, quotes, line breaks."""
    print("\n[書き出しの中身] 合計行、日付と時刻、互換文字、引用符、改行、巨大な欄、欠けた値")
    work = mini(tmp, "edge-total", HDR, ["A1,2026/11/20,SK-1,10", "A2,2026/11/20,SK-2,20", ",2026/11/20,合計,30"], COLS)
    _r, codes = prep(work, 1)
    rows = output_rows(work) or []
    check("合計の行を問題として出し（P18）、出力に入れない", "P18" in codes and [r[3] for r in rows] == ["10", "20"], (codes, rows))

    work = mini(tmp, "edge-dates", HDR, ["A1,２０２６／１１／２０,SK-1,10", "A2,,SK-2,20", "A3,26/11/20,SK-3,5"], COLS)
    _r, codes = prep(work, 1)
    rows = output_rows(work) or []
    check("全角の日付を直し、空や2桁年の日付を問題として出す（P19）",
          "P19" in codes and rows and rows[0][1] == "2026-11-20", (codes, rows))

    dcols = {"asset_id": "設備", "started_at": {"join": ["日付", "開始"], "sep": " "}, "ended_at": {"join": ["日付", "終了"], "sep": " "}}
    work = mini(tmp, "edge-times", ["設備", "日付", "開始", "終了"],
                ["MC-01,2026/11/20,１０：１２,10:35", "MC-02,2026/11/20,午後1:10,午後1:34", "MC-03,2026/11/20,0830,09:00"], dcols)
    _r, codes = prep(work, 1)
    rows = output_rows(work) or []
    got = [r[1] for r in rows]
    check("全角と午後の時刻を直し、読めない時刻を問題として出す（P19）",
          "P19" in codes and got[:2] == ["2026-11-20 10:12", "2026-11-20 13:10"], (codes, got))

    work = mini(tmp, "edge-compat", HDR, ["A1,2026/11/20,SK-1,431²", "A2,2026/11/20,SK-2,⑩", "A3,2026/11/20,SK-3,1e3"], COLS)
    _r, codes = prep(work, 2)
    check("上付き、丸数字、指数の表記を数として読まない（P07）", "P07" in codes and output_rows(work) is None, codes)

    work = mini(tmp, "edge-quote", HDR, ["A1,2026/11/20,SK-1,10", 'A2,2026/11/20,"特注,20', "A3,2026/11/20,SK-3,30"], COLS)
    _r, codes = prep(work, 2)
    check("閉じない引用符を問題として出し、後ろの行を飲み込んだまま出力しない（P05）", "P05" in codes, codes)

    work = mini(tmp, "edge-cr", HDR, [], COLS)
    io.open(os.path.join(work, "exports", "実績_20261120.csv"), "w", encoding="utf-8", newline="").write(
        ",".join(HDR) + "\rA1,2026/11/20,SK-1,10\rA2,2026/11/20,SK-2,20\r")
    report, codes = prep(work, 0)
    check("改行が CR だけの書き出しを読める", report.get("status") == "ok" and len(output_rows(work) or []) == 2,
          (report.get("status"), codes, report.get("stderr", "")[-150:]))

    work = mini(tmp, "edge-huge", HDR + ["備考"], ['A1,2026/11/20,SK-1,10,"%s"' % ("x" * 200000)], COLS)
    report, codes = prep(work, 0)
    check("20万文字の欄でエラー画面にならない", report.get("status") == "ok", (report.get("status"), report.get("stderr", "")[-150:]))

    work = mini(tmp, "edge-crash", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    prep(work, 0)
    mod_src = os.path.join(SCRIPTS, "jp_export_prep.py")
    code, out, err = run(mod_src, "--config", os.path.join(work, "jp-pack.json"), "--exports", os.path.join(work, "jp-pack.json"))
    check("想定外の誤りでも、エラー画面にせず終了コード 2", code == 2 and "Traceback" not in err, (code, err[-200:]))

    work = mini(tmp, "edge-trailhdr", HDR + ["", ""], ["A1,2026/11/20,SK-1,10,,"], COLS)
    report, codes = prep(work, 0)
    check("Excel が付ける見出し末尾の空の列を無視する", report.get("status") == "ok", codes)

    work = mini(tmp, "edge-short", HDR, ["A1,2026/11/20,SK-1,10", "A2,2026/11/20,SK"], COLS)
    _r, codes = prep(work, 1)
    check("途中で切れた行（列が足りない行）を問題として出す（P21）", "P21" in codes, codes)

    work = mini(tmp, "edge-empty", HDR, [], COLS)
    _r, codes = prep(work, 1)
    check("見出しだけでデータのない書き出しを問題として出す（P22）", "P22" in codes, codes)

    work = mini(tmp, "edge-dupkey", HDR, ["A1,2026/11/20,SK-1,10", "A1,2026/11/20,SK-1,12"], COLS)
    _r, codes = prep(work, 1)
    check("同じ作業指示番号の行が2つあるとき問題として出す（P23）", "P23" in codes, codes)

    work = mini(tmp, "edge-sameday", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    shutil.copy(os.path.join(work, "exports", "実績_20261120.csv"), os.path.join(work, "exports", "実績_20261120 (1).csv"))
    _r, codes = prep(work, None)
    check("同じ日付の書き出しが2本あるとき、どちらかを黙って捨てない（P12）", "P12" in codes, codes)

    work = mini(tmp, "edge-bom", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    path = os.path.join(work, "jp-pack.json")
    raw = io.open(path, encoding="utf-8").read()
    io.open(path, "w", encoding="utf-8-sig").write(raw)
    report, codes = prep(work, 0)
    check("BOM つきで保存した設定ファイルを読める", report.get("status") == "ok", codes)

    work = mini(tmp, "edge-nofiles", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    write_cfg(work, lambda c: c.__setitem__("files", []))
    _r, codes = prep(work, 2)
    check("規則が1つもない設定を P01 で返す", codes == ["P01"], codes)

    out = os.path.join(tmp, "edge-dirout")
    os.makedirs(out)
    code, _o, err = run(os.path.join(SCRIPTS, "jp_suggest_mapping.py"), "--exports", os.path.join(work, "exports"),
                        "--out", out, "--force")
    check("提案の --out にフォルダを渡しても、エラー画面にならない", code != 0 and "Traceback" not in err, err[-150:])


def scenario_dates_and_files(tmp, prep, check, run):
    """Dates that do not exist, read-only files, Excel lock files, other total words, the plant time zone."""
    print("\n[日付とファイル] 存在しない日付、読み取り専用、Excel の一時ファイル、合計行の別名、設定の時刻帯")
    work = mini(tmp, "r2-baddate", HDR, ["A1,2026-02-30,SK-1,10", "A2,2026-13-01,SK-2,10", "A3,2026/11/20,SK-3,10"], COLS)
    _r, codes = prep(work, 1)
    check("ISO の形でも存在しない日付（2026-02-30、2026-13-01）を P19 で出す", "P19" in codes, codes)

    dcols = {"asset_id": "設備", "started_at": {"join": ["日付", "開始"], "sep": " "}, "ended_at": {"join": ["日付", "終了"], "sep": " "}}
    work = mini(tmp, "r2-badtime", ["設備", "日付", "開始", "終了"],
                ["MC-01,2026-11-20,24:60,09:00", "MC-02,2026-11-20,09:75,10:00", "MC-03,9999/12/31,25:00,26:00"], dcols)
    report, codes = prep(work, 1)
    check("存在しない時刻（24:60、09:75）と年をまたげない時刻を、止めずに P19 で出す", "P19" in codes and "P20" not in codes,
          (codes, report.get("stderr", "")[-150:]))

    work = mini(tmp, "r2-dateonly", ["設備", "開始", "終了"], ["MC-01,2026/11/20,2026/11/20 10:00"],
                {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"})
    _r, codes = prep(work, 1)
    check("停止の開始が日付だけ（時刻なし）なら P19 で出す", "P19" in codes, codes)

    work = mini(tmp, "r2-lockfile", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    io.open(os.path.join(work, "exports", "~$実績_20261120.csv"), "w", encoding="utf-8").write("lock")
    write_cfg(work, lambda c: c["files"][0].__setitem__("match", "*_2026*.csv"))
    subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "jp_export_prep.py"),
                    "--config", os.path.join(work, "jp-pack.json"), "--seal"], capture_output=True)
    report, codes = prep(work, 0)
    check("Excel の一時ファイル（~$ で始まる）を書き出しとして数えない", "P12" not in codes and report.get("status") == "ok", codes)

    work = mini(tmp, "r2-totals", HDR, ["A1,2026/11/20,SK-1,10", ",2026/11/20,累計,10", ",2026/11/20,【合計】,10",
                                        ",2026/11/20,合計:,10", ",2026/11/20,月計,10"], COLS)
    _r, codes = prep(work, 1)
    rows = output_rows(work) or []
    check("累計、【合計】、合計:、月計の行も合計行として除く（P18）", "P18" in codes and [r[3] for r in rows] == ["10"], (codes, rows))

    work = mini(tmp, "r2-tz", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    write_cfg(work, lambda c: c.__setitem__("time_zone", "UTC"))
    _r, codes = prep(work, 1)
    check("確かめた後で時刻帯を変えても P24 を出す（日の区切りが動くため）", "P24" in codes, codes)

    work = mini(tmp, "r2-readonly", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    src = os.path.join(work, "exports", "計画表.xlsx")
    io.open(src, "wb").write(b"PK")
    os.chmod(src, 0o444)
    prep(work, 0)
    report, codes = prep(work, 0)
    os.chmod(src, 0o666)
    check("読み取り専用の .xlsx を写した翌晩も、作り直せる", report.get("status") == "ok", (codes, report.get("stderr", "")[-150:]))

    work = mini(tmp, "r2-badname", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    write_cfg(work, lambda c: c["files"][0]["outputs"][0].__setitem__("file", "out?.csv"))
    _r, codes = prep(work, None)
    check("Windows で使えない文字を含む出力名を P15 で止める", "P15" in codes, codes)


def scenario_profile_and_proposal(tmp, prep, check, run):
    """A broken base profile and where the mapping proposal looks for the exports."""
    print("\n[本体の設定と提案] 壊れた本体の設定、提案の書き出しフォルダの場所")
    script = os.path.join(SCRIPTS, "jp_export_prep.py")
    work = mini(tmp, "low-base", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    fake = os.path.join(tmp, "low-fake-base", ".claude-plugin")
    os.makedirs(fake)
    io.open(os.path.join(fake, "plugin.json"), "w", encoding="utf-8").write("[]")
    code, out, err = run(script, "--config", os.path.join(work, "jp-pack.json"), "--check",
                         "--base", os.path.dirname(fake))
    check("本体の plugin.json が辞書でなくても、エラー画面にせず「未確認」と出す",
          "Traceback" not in err and "未確認" in out, (code, err[-150:]))

    sug = os.path.join(SCRIPTS, "jp_suggest_mapping.py")
    nightly = os.path.join(tmp, "low-share", "nightly")
    os.makedirs(nightly)
    with io.open(os.path.join(nightly, "作業実績_20261120.csv"), "w", encoding="cp932", newline="") as f:
        f.write("日付,設備,品番,実績数\r\n2026/11/20,MC-01,SK-1,100\r\n")
    plant = os.path.join(tmp, "low-plant")
    os.makedirs(plant)
    out = os.path.join(plant, "jp-pack.proposed.json")
    run(sug, "--exports", nightly, "--out", out)
    with io.open(out, encoding="utf-8") as f:
        exports = json.load(f)["exports"]
    resolved = exports if os.path.isabs(exports) else os.path.join(plant, exports)
    check("書き出しフォルダが作業フォルダの外でも、提案の exports が同じフォルダを指す",
          os.path.normcase(os.path.abspath(resolved)) == os.path.normcase(os.path.abspath(nightly)), exports)


def scenario_value_formats(tmp, prep, check, run):
    """Total rows, 12-hour clocks, number formats, duplicate keys, long values, ISO times, the check list."""
    print("\n[値の書き方] 合計行の見分け、12時間表記、数値の書き方、重複の単位、長い値、ISO の日時、事前確認の一覧")
    script = os.path.join(SCRIPTS, "jp_export_prep.py")
    hdr = HDR + ["品名"]
    work = mini(tmp, "cx-total", hdr, ["A1,2026/11/20,SK-1,10,TOTAL", "A2,2026/11/20,SUM,5,ボルト",
                                       ",2026/11/20,合計,15,"], COLS)
    _r, codes = prep(work, 1)
    rows = output_rows(work) or []
    check("指示番号のある明細は、品名が TOTAL でも品番が SUM でも残し、合計の行だけを除く",
          [r[0] for r in rows] == ["A1", "A2"] and "P18" in codes, (codes, rows))

    dcols = {"asset_id": "設備", "started_at": {"join": ["日付", "開始"], "sep": " "}, "ended_at": {"join": ["日付", "終了"], "sep": " "}}
    work = mini(tmp, "cx-ampm", ["設備", "日付", "開始", "終了"],
                ["MC-01,2026/11/20,午前13:10,午後1:30", "MC-02,2026/11/20,13:10 AM,1:30 PM",
                 "MC-03,2026/11/20,午前0:30,午前1:00"], dcols)
    _r, codes = prep(work, 1)
    rows = output_rows(work) or []
    check("午前13:10 や 13:10 AM を別の時刻に丸めず、読めない値（P19）として残す",
          "P19" in codes and rows[:2] and all("13:10" in r[1] for r in rows[:2]), (codes, rows))
    check("午前0:30 は 00:30 として読む", len(rows) == 3 and rows[2][1] == "2026-11-20 00:30", rows)

    work = mini(tmp, "cx-number", HDR, ["A1,2026/11/20,SK-1,+10", "A2,2026/11/20,SK-2,＋10",
                                        "A3,2026/11/20,SK-3,.5", "A4,2026/11/20,SK-4,1."], COLS)
    _r, codes = prep(work, 0)
    rows = output_rows(work) or []
    check("+10、＋10、.5、1. を数値として読む（P07 にしない）",
          "P07" not in codes and [r[3] for r in rows] == ["10", "10", "0.5", "1"], (codes, rows))

    work = mini(tmp, "cx-wo-days", HDR, ["A1,2026/11/19,SK-1,10", "A1,2026/11/20,SK-1,12"], COLS)
    _r, codes = prep(work, None)
    check("同じ作業指示を2日に分けて流した書き出しを、重複（P23）にしない", "P23" not in codes, codes)
    work = mini(tmp, "cx-wo-shift", HDR + ["直"], ["A1,2026/11/20,SK-1,10,1", "A1,2026/11/20,SK-1,12,2"],
                dict(COLS, shift="直"))
    _r, codes = prep(work, None)
    check("同じ作業指示を同じ日の別の直で流した書き出しを、重複（P23）にしない", "P23" not in codes, codes)
    work = mini(tmp, "cx-wo-dup", HDR, ["A1,2026/11/20,SK-1,10", "A1,2026/11/20,SK-1,12"], COLS)
    _r, codes = prep(work, None)
    check("同じ日、同じ直、同じ作業指示の2行は重複（P23）として出す", "P23" in codes, codes)

    long_reason = "あ" * 140000
    work = mini(tmp, "cx-long", ["設備", "開始", "終了", "理由"],
                ["MC-01,2026/11/20 9:00,2026/11/20 9:30," + long_reason],
                {"asset_id": "設備", "started_at": "開始", "ended_at": "終了", "reason_text": "理由"})
    report, codes = prep(work, None)
    check("本体が読めない長さの値（131072 文字超）を出力に入れず、問題（P25）として出す",
          "P25" in codes and not os.path.exists(os.path.join(work, "exports-prep", "output.csv")), codes)

    work = mini(tmp, "cx-iso", ["設備", "開始", "終了"],
                ["MC-01,2026-11-20T09:00:00+09:00,2026-11-20T09:30:00+09:00"],
                {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"})
    _r, codes = prep(work, 0)
    check("本体が読める ISO の日時（T 区切り、時差つき）を P19 にしない", "P19" not in codes, codes)

    report, codes = prep(mini(tmp, "cx-p19", ["設備", "開始", "終了"], ["MC-01,2026/11/20,2026/11/20 10:00"],
                              {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"}), 1)
    what = next((p["what"] for p in report.get("problems", []) if p["code"] == "P19"), "")
    check("P19 の説明が「集計から落ちる」と言い切らない（0時や継続中として読まれる場合がある）",
          what and "落ちます）" not in what and "読み違え" in what, what)

    work = mini(tmp, "cx-check-lock", HDR, ["A1,2026/11/20,SK-1,10"], COLS)
    io.open(os.path.join(work, "exports", "~$実績_20261120.csv"), "w", encoding="utf-8").write("lock")
    write_cfg(work, lambda c: c["files"][0].__setitem__("match", "*_2026*.csv"))
    subprocess.run([sys.executable, "-I", script, "--config", os.path.join(work, "jp-pack.json"), "--seal"], capture_output=True)
    code, out, err = run(script, "--config", os.path.join(work, "jp-pack.json"), "--check")
    check("事前確認も Excel の一時ファイルを書き出しとして数えない", "pick を all" not in out and "P12" not in out, out[-300:])


def scenario_keys_and_days(tmp, prep, check, run):
    """Duplicate keys, total-row markers, days after today, mixed time offsets."""
    print("\n[重複と日付] 重複の単位、合計行の目印、未来の日付、時差の混在")
    work = mini(tmp, "r3-empty-wo", HDR, [",2026/11/20,SK-1,10", ",2026/11/20,SK-2,7"], COLS)
    _r, codes = prep(work, None)
    check("作業指示番号が空の行どうしも、本体と同じく重複（P23）として出す", "P23" in codes, codes)
    work = mini(tmp, "r3-time-day", HDR, ["A3,2026/11/20 06:00,SK-1,5", "A3,2026/11/20 14:00,SK-1,6"], COLS)
    _r, codes = prep(work, None)
    check("生産日に時刻が付いていても、日付で重複（P23）を見る", "P23" in codes, codes)
    work = mini(tmp, "r3-dt-wo", ["指示", "設備", "開始", "終了"],
                ["A1,MC-01,2026/11/20 9:00,2026/11/20 9:30", "A1,MC-01,2026/11/20 10:00,2026/11/20 10:20"],
                {"work_order": "指示", "asset_id": "設備", "started_at": "開始", "ended_at": "終了"})
    _r, codes = prep(work, 0)
    check("停止記録で同じ作業指示の停止が2回あっても、重複（P23）にしない", "P23" not in codes, codes)

    hdr = HDR + ["区分"]
    work = mini(tmp, "r3-total-unmapped", hdr, ["A1,2026/11/20,SK-1,10,", ",,,10,合計", "-,2026/11/20,合計,10,"], COLS)
    report, codes = prep(work, None)
    rows = output_rows(work) or []
    check("合計の語が対応表で読まない列にあっても、作業指示番号が空（または -）の行は合計の行として除く",
          [r[0] for r in rows] == ["A1"] and "P18" in codes, (codes, rows))
    work = mini(tmp, "r3-total-kept", hdr, ["A1,2026/11/20,SK-1,10,TOTAL"], COLS)
    report, codes = prep(work, 0)
    check("合計の語があっても作業指示番号のある行は残し、そのことを記録に書く",
          len(output_rows(work) or []) == 1 and any("合計の語" in x for x in report.get("log", [])), report.get("log"))

    jcols = {"work_order": {"join": ["日付", "設備", "品番"], "sep": "-"}, "production_day": "日付",
             "asset_id": "設備", "part_number": "品番", "qty_good": "良品"}
    work = mini(tmp, "r3-join-total", ["日付", "設備", "品番", "良品", "品名"],
                ["2026/11/20,MC-01,SK-1,10,シャフト", "2026/11/20,合計,SK-1,10,", "2026/11/20,MC-02,SK-2,5,TOTAL"], jcols)
    _r, codes = prep(work, None)
    rows = output_rows(work) or []
    check("作業指示番号を日付と設備と品番から作る対応表でも、設備の欄が「合計」の小計行を除く（品名が TOTAL の明細は残す）",
          [r[2] for r in rows] == ["MC-01", "MC-02"] and "P18" in codes, (codes, rows))

    dcols = {"asset_id": "設備", "started_at": "開始", "ended_at": "終了"}
    work = mini(tmp, "r3-dt-total", ["設備", "開始", "終了"],
                ["SUM,2026/11/20 9:00,2026/11/20 9:30", "合計,,"], dcols)
    _r, codes = prep(work, None)
    rows = output_rows(work) or []
    check("作業指示番号のない停止記録では、開始が空の行だけを合計の行とみなす（設備名 SUM の停止は残す）",
          [r[0] for r in rows] == ["SUM"] and "P18" in codes, (codes, rows))

    work = mini(tmp, "r3-future", HDR, ["A1,2026/11/20,SK-1,10", "A2,2062/11/20,SK-2,5"], COLS)
    report, codes = prep(work, None)
    check("実行日より先の生産日（誤入力）を、対象日の候補にしない",
          report.get("latest_production_day") == "2026-11-20" and any("先の日付" in x for x in report.get("log", [])),
          (report.get("latest_production_day"), report.get("log")))

    work = mini(tmp, "r3-tz-mix", ["設備", "開始", "終了"], ["MC-01,2026-11-20T10:00:00+09:00,2026/11/20 9:00"], dcols)
    _r, codes = prep(work, None)
    check("時差つきの開始と時差なしの終了でも、終了が先なら P10 を出す（時差なしは設定の時刻帯で読む）", "P10" in codes, codes)


def scenario_yen_cost(tmp, prep, check):
    print("\n[円の標準原価] 品目マスタの標準原価を、円記号や全角のままでも数字として渡す")
    work = mini(tmp, "yen-cost", ["品番", "標準原価"],
                ['SK-1,"￥1,250"', "SK-2,1250円", "SK-3,¥980", "SK-4,１，２５０"],
                {"part_number": "品番", "std_cost": "標準原価"})

    def to_items(cfg):
        cfg["files"][0]["outputs"][0]["file"] = "items.csv"
        cfg["confirmed"].pop("mapping_digest", None)
    write_cfg(work, to_items)
    _r, codes = prep(work, None)
    path = os.path.join(work, "exports-prep", "items.csv")
    rows = []
    if os.path.exists(path):
        with io.open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))[1:]
    got = {r[0]: r[1] for r in rows if len(r) > 1}
    check("「￥1,250」「1250円」「¥980」「１，２５０」を 1250、1250、980、1250 にする（本体はこの書き方を読めず金額なしにする）",
          got == {"SK-1": "1250", "SK-2": "1250", "SK-3": "980", "SK-4": "1250"}, (got, codes))
    work = mini(tmp, "yen-cost-bad", ["品番", "標準原価"], ["SK-1,1250ドル"],
                {"part_number": "品番", "std_cost": "標準原価"})
    write_cfg(work, to_items)
    _r, codes = prep(work, None)
    check("円以外の単位が付いた標準原価は、数字に直さない（P07 は出さず、その品番だけ標準原価なしにする）",
          "P07" not in codes, codes)
    work = mini(tmp, "yen-cost-placeholder", ["品番", "標準原価"], ["SK-1,1250", "SK-2,未設定", "SK-3,-", "SK-4,要見積"],
                {"part_number": "品番", "std_cost": "標準原価"})
    write_cfg(work, to_items)
    _r, codes = prep(work, None)
    path = os.path.join(work, "exports-prep", "items.csv")
    rows = []
    if os.path.exists(path):
        with io.open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))[1:]
    got = {r[0]: r[1] for r in rows if len(r) > 1}
    check("標準原価に「未設定」「-」「要見積」がある品番は空欄（本体は標準原価なしとして扱う）。ほかの品番の金額は残す",
          got == {"SK-1": "1250", "SK-2": "", "SK-3": "", "SK-4": ""} and "P07" not in codes, (got, codes))


def all_scenarios(tmp, prep, check, run, run_check):
    scenario_yen_cost(tmp, prep, check)
    scenario_keys_and_days(tmp, prep, check, run)
    scenario_value_formats(tmp, prep, check, run)
    scenario_profile_and_proposal(tmp, prep, check, run)
    scenario_dates_and_files(tmp, prep, check, run)
    scenario_export_contents(tmp, prep, check, run)
    scenario_cells(tmp, prep, check)
    scenario_settings(tmp, prep, check, run_check)
    scenario_folders(tmp, prep, check)
    scenario_suggest(tmp, check, run)
    scenario_localize(tmp, check, run)
