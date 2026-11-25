#!/usr/bin/env python3
"""Regression test for the Japan pack against the bundled base plugin.

    python -I tests/run_regression.py
    python -I tests/run_regression.py --base <folder of a newer base plugin>

Runs the fictional plant (〇〇工業) and a second set of exports with different
headers through the whole chain (prepare -> the base plugin's pulse engine ->
Japanese short page) in a temporary folder, then checks the numbers against the
values recorded when this version was verified. It also replays the operating
accidents the pack is meant to stop: two nights of exports in the folder, a
night where one export fails, and a mapping nobody confirmed.

Run it before changing the pack and before moving to a newer base plugin.
Standard library only. Exit 0 when every check passes.
"""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACK = os.path.join(ROOT, "plugins", "mfg-japan-pack", "skills", "jp-export-prep", "scripts")
PINNED = os.path.join(ROOT, "base-pinned", "claude-for-manufacturing")   # the base version the pack was verified against
BASE = os.path.join(PINNED, "skills", "morning-plant-pulse", "scripts")
FIX = os.path.join(ROOT, "tests", "fixtures")
RUN_TIME = "2026-11-21T06:30"      # the morning after the newest production day in the fixtures
RESULTS = []


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def check(name, ok, got=""):
    RESULTS.append(ok)
    print("%s  %s%s" % ("OK" if ok else "NG", name, "" if ok else "  （実際: %s）" % (got,)))


def figures(folder):
    with io.open(os.path.join(folder, "figures.csv"), encoding="utf-8") as f:
        return {r["id"]: r["value"] for r in csv.DictReader(f)}


def model(folder):
    with io.open(os.path.join(folder, "pulse_model.json"), encoding="utf-8") as f:
        return json.load(f)


def prep(work, expect_exit):
    code, out, err = run(os.path.join(PACK, "jp_export_prep.py"), "--config", os.path.join(work, "jp-pack.json"))
    try:
        report = json.loads(out)
    except ValueError:
        report = {"status": "crash", "problems": [], "stderr": err[-300:]}
    codes = sorted({p["code"] for p in report.get("problems", [])})
    if expect_exit is not None:
        check("変換の終了コード %d" % expect_exit, code == expect_exit, "%d %s" % (code, codes or report.get("stderr", "")))
    return report, codes


def pulse(work, day="2026-11-20", run_time=RUN_TIME):
    args = ["--exports", os.path.join(work, "exports-prep"), "--out", os.path.join(work, "pulse-output"),
            "--tz", "Asia/Tokyo", "--run-time", run_time] + (["--day", day] if day else [])
    profile = os.path.join(work, "plant-setup", "plant-context.md")
    if os.path.exists(profile):       # the fictional plant has been set up; the variant has not
        args += ["--profile", profile]
    code, _out, err = run(os.path.join(BASE, "pulse_compute.py"), *args)
    check("集計が正常に終わる", code == 0, err[-300:])
    return os.path.join(work, "pulse-output")


def new_work(tmp, name, fixture):
    work = os.path.join(tmp, name)
    shutil.copytree(os.path.join(FIX, fixture, "exports"), os.path.join(work, "exports"))
    shutil.copy(os.path.join(FIX, fixture, "jp-pack.json"), work)
    setup = os.path.join(FIX, fixture, "plant-setup")
    if os.path.isdir(setup):
        shutil.copytree(setup, os.path.join(work, "plant-setup"))
    return work


def scenario_normal(tmp, name, fixture, expected):
    print("\n[%s] 通しの確認" % name)
    work = new_work(tmp, name, fixture)
    report, _ = prep(work, 0)
    check("問題なしで変換できる", report.get("status") == "ok", report.get("problems"))
    out = pulse(work)
    fig, mod = figures(out), model(out)
    for key, want in expected["figures"].items():
        check("%s = %s" % (key, want), fig.get(key) == want, fig.get(key))
    checks = mod.get("checks", {})
    ran, failed = checks.get("run"), checks.get("failed")
    check("自己検査 %d 件、失敗 0" % expected["checks"], ran == expected["checks"] and not failed,
          "%s 件、失敗 %s" % (ran, failed))
    code, _o, err = run(os.path.join(BASE, "render_short.py"), "--out", out, "--day", "2026-11-20")
    check("要約ページを描ける", code == 0, err[-300:])
    page = next(os.path.join(out, f) for f in os.listdir(out) if f.startswith("operations-short-") and f.endswith(".html"))
    code, o, err = run(os.path.join(PACK, "jp_localize_page.py"), page)
    left = [x for x in o.splitlines()[1:] if x.strip() and "Plant" not in x]
    check("要約ページの日本語化で、英語の表示が残らない（工場名の既定値を除く）", code == 0 and not left, left or err[-300:])
    with io.open(page, encoding="utf-8") as f:
        a = f.read()
    with io.open(page[:-5] + ".ja.html", encoding="utf-8") as f:
        b = f.read()
    figs = lambda t: re.findall(r'data-fig="[^"]+"', t)
    check("日本語化の前後で、数値への参照が同じ（%d 個）" % len(figs(a)), figs(a) == figs(b))
    check("日本語化したページに制御文字がない", not any(ord(ch) < 32 and ch not in "\n\r\t" for ch in b))
    check("日本語化したページの末尾に、非公式の追加による置き換えである旨の表示がある",
          "非公式の追加プラグイン（日本向けパック）による置き換え" in b and b.rfind("日本向けパック") > b.rfind("data-fig="))
    check("月の数字を「今月の」や「1日から」と、月の全部に読める訳にしない",
          "今月の停止時間" not in b and not re.search(r"\d+月（1〜\d+日・月途中）", b),
          re.findall(r"今月の停止時間|\d+月（1〜\d+日・月途中）", b))
    return work


def scenario_money_yen(tmp):
    print("\n[金額] 品目の標準原価（円）を置いた工場の要約ページで、金額をドルの記号のまま出さない")
    work = new_work(tmp, "money-yen", "demo")
    prep(work, 0)
    with io.open(os.path.join(work, "exports-prep", "output.csv"), encoding="utf-8") as f:
        parts = sorted({r["part_number"] for r in csv.DictReader(f) if r.get("part_number")})
    # 本体は通貨を換算せず、標準原価の数をそのまま掛ける。日本の工場の品目マスタなら円
    with io.open(os.path.join(work, "exports-prep", "items.csv"), "w", encoding="utf-8", newline="") as f:
        f.write("part_number,std_cost\r\n" + "".join("%s,1250.5\r\n" % p for p in parts))
    out = pulse(work)
    code, _o, err = run(os.path.join(BASE, "render_short.py"), "--out", out, "--day", "2026-11-20")
    check("標準原価つきで要約ページを描ける", code == 0, err[-300:])
    page = next(os.path.join(out, f) for f in os.listdir(out) if f.startswith("operations-short-") and f.endswith(".html"))
    with io.open(page, encoding="utf-8") as f:
        a = f.read()
    money = re.findall(r">\$(-?[\d,]+\.\d{2})<", a)
    check("前提：本体の要約ページは、金額をドルの記号で描く", bool(money), money)
    code, o, err = run(os.path.join(PACK, "jp_localize_page.py"), page)
    left = [x for x in o.splitlines()[1:] if x.strip() and "Plant" not in x]
    check("標準原価で出る欄（不良金額など）にも、英語の表示が残らない（工場名の既定値を除く）", code == 0 and not left, left or err[-300:])
    with io.open(page[:-5] + ".ja.html", encoding="utf-8") as f:
        b = f.read()
    check("日本語化したページに、ドルの記号の金額が残らない", code == 0 and not re.search(r">\$-?[\d,]", b),
          re.findall(r">\$[^<]{0,20}<", b) or err[-300:])
    check("金額は数字を変えずに「円」を付ける（%s）" % ", ".join(money),
          all(">%s円<" % m in b for m in money), [m for m in money if ">%s円<" % m not in b])
    check("標準原価で出る「最も大きい品番」の文を日本語にする",
          "不良金額が最も大きい品番は" in b and "Top part" not in b, re.findall(r".{0,40}Top part.{0,40}", b))
    small = os.path.join(out, "money-data.html")
    with io.open(small, "w", encoding="utf-8") as f:
        f.write('<html lang="en"><body><p>Part <code class="id">PN-$5</code> part <code class="id">$5</code>'
                ' reason <span>paid $5, then</span>'
                ' <span class="n" data-fig="a">$-12.00</span></p></body></html>')
    run(os.path.join(PACK, "jp_localize_page.py"), small)
    with io.open(small[:-5] + ".ja.html", encoding="utf-8") as f:
        c = f.read()
    check("品番や理由の文の中の「$」は書き換えない（金額の欄だけを円にする）。負の金額も数字はそのまま",
          ">PN-$5<" in c and '<code class="id">$5</code>' in c and "paid $5, then" in c and ">-12.00円<" in c, c[:300])


def scenario_two_nights(tmp):
    print("\n[2晩分] 書き出しが2晩分たまったとき")
    work = new_work(tmp, "two-nights", "demo")
    ex = os.path.join(work, "exports")
    for base in ("生産実績", "設備停止記録"):
        shutil.copy(os.path.join(ex, base + "_20261120.csv"), os.path.join(ex, base + "_20261121.csv"))
    report, codes = prep(work, 0)
    check("最新の1本だけを使う（pick: latest）", any("古い書き出しのため使っていない" in x for x in report.get("log", [])))
    fig = figures(pulse(work))
    check("11/20 の停止時間が倍にならない（132 分）", fig.get("dt.2026-11-20.minutes") == "132", fig.get("dt.2026-11-20.minutes"))
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    for rule in cfg["files"]:
        rule["pick"] = "all"
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _report, codes = prep(work, 1)
    check("すべて連結する設定（pick: all）では、同じ日付の重なりを問題として出す（P08）", "P08" in codes, codes)


def scenario_failed_night(tmp):
    print("\n[失敗した晩] 実績の書き出しが届かなかった晩")
    work = new_work(tmp, "failed-night", "demo")
    prep(work, 0)
    os.remove(os.path.join(work, "exports", "生産実績_20261120.csv"))
    _report, codes = prep(work, 1)
    check("届かなかった書き出しを問題として出す（P04）", "P04" in codes, codes)
    left = sorted(f for f in os.listdir(os.path.join(work, "exports-prep")) if f.endswith(".csv"))
    check("前の晩の実績と計画が残らない", left == ["downtime.csv", "maintenance.csv"], left)


def scenario_guards(tmp):
    print("\n[歯止め] 確認していない対応表と、壊れた設定")
    work = new_work(tmp, "unconfirmed", "demo")
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    del cfg["confirmed"]
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, 2)
    check("確認の記録がない対応表では変換しない（P02）", codes == ["P02"], codes)
    check("変換後のフォルダを作らない", not os.path.exists(os.path.join(work, "exports-prep")))
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        f.write("{ これは JSON ではない")
    _r, codes = prep(work, 2)
    check("壊れた設定を、エラー画面ではなく問題として返す（P01）", codes == ["P01"], codes)
    work = new_work(tmp, "others", "demo")
    with io.open(os.path.join(work, "exports", "保全台帳.xlsx"), "wb") as f:
        f.write(b"PK")
    with io.open(os.path.join(work, "exports", "メモ.txt"), "w", encoding="utf-8") as f:
        f.write("x")
    report, _ = prep(work, 0)
    log = "\n".join(report.get("log", []))
    check("Excel のファイルをそのまま写し、記録に出す", os.path.exists(os.path.join(work, "exports-prep", "保全台帳.xlsx"))
          and "保全台帳.xlsx → 変換せずにそのまま写した" in log)
    check("ほかのファイルも、使っていないことを記録に出す", "メモ.txt → 対応表にないため変換していない" in log)


def check_lines(work, *extra):
    code, out, err = run(os.path.join(PACK, "jp_export_prep.py"), "--config", os.path.join(work, "jp-pack.json"), "--check", *extra)
    return code, [x for x in out.splitlines() if x.strip()], err


def base_line(lines):
    return next((x for x in lines if "本体プラグインが" in x), "")


def scenario_stale_export(tmp):
    print("\n[古い書き出し] 実績が届かず、前の晩の書き出しが残っている晩")
    work = new_work(tmp, "stale", "demo")
    ex = os.path.join(work, "exports")
    os.rename(os.path.join(ex, "設備停止記録_20261120.csv"), os.path.join(ex, "設備停止記録_20261121.csv"))
    report, codes = prep(work, 1)
    check("ファイル名の日付がそろっていないことを問題として出す（P16）", "P16" in codes, codes)


def scenario_failed_run(tmp):
    print("\n[全部失敗した晩] 設定が壊れた晩に、前の晩の結果を残さない")
    work = new_work(tmp, "failed-run", "demo")
    prep(work, 0)
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        good = f.read()
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        f.write("{ これは JSON ではない")
    prep(work, 2)
    check("前の晩の変換結果を消す", not os.path.exists(os.path.join(work, "exports-prep")))
    with io.open(os.path.join(work, "exports-prep.run.json"), encoding="utf-8") as f:
        rec = json.load(f)
    check("記録を failed に書き換える", rec.get("status") == "failed", rec.get("status"))
    cfg = json.loads(good)
    cfg["files"][0].pop("match")
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, 2)
    check("規則の書き忘れを、エラー画面ではなく問題として返す（P01）", codes == ["P01"], codes)


def scenario_rebuild_guard(tmp):
    print("\n[作り直しの歯止め] パックが作っていないフォルダを消さない")
    work = new_work(tmp, "guard", "demo")
    other = os.path.join(work, "exports-prep")
    os.makedirs(other)
    with io.open(os.path.join(other, "大事なファイル.txt"), "w", encoding="utf-8") as f:
        f.write("x")
    _r, codes = prep(work, 2)
    check("中身のある知らないフォルダは作り直さない（P11）", codes == ["P11"], codes)
    check("そのフォルダの中身が残っている", os.path.exists(os.path.join(other, "大事なファイル.txt")))
    work = new_work(tmp, "nested", "demo")
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["prepared"] = "."            # the exports folder would sit inside the folder that is replaced
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, 2)
    check("書き出しフォルダを含むフォルダは作り直さない（P11）", codes == ["P11"], codes)
    check("元の書き出しが残っている", len(os.listdir(os.path.join(work, "exports"))) == 3)


def scenario_two_lines(tmp):
    print("\n[ライン別] 2つの規則が同じ出力に向かう工場")
    work = new_work(tmp, "two-lines", "demo")
    ex = os.path.join(work, "exports")
    shutil.copy(os.path.join(ex, "設備停止記録_20261120.csv"), os.path.join(ex, "第2ライン停止_20261120.csv"))
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    rule = next(r for r in cfg["files"] if r["match"].startswith("設備停止"))
    cfg["files"].append(dict(rule, match="第2ライン停止*.csv"))
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    seal(work)      # the plant confirmed the second line's rule
    _r, codes = prep(work, 0)
    check("別の規則から同じ日の行が来ても、重なりとして出さない", "P08" not in codes, codes)


def scenario_precheck(tmp):
    print("\n[事前確認] 本体の版と中身、時刻帯の行")
    work = new_work(tmp, "precheck", "demo")
    profile = os.path.join(work, "plant-setup", "plant-context.md")
    base = os.path.join(tmp, "installed-base")
    shutil.copytree(PINNED, base)
    code, lines, err = check_lines(work, "--base", base, "--profile", profile)
    check("導入済みの本体と同じなら OK で、比べた先を表示する", base_line(lines).startswith("OK") and base in base_line(lines),
          base_line(lines) or err[-200:])
    check("すべて OK なら終了コード 0", code == 0, "%d %s" % (code, [x for x in lines if not x.startswith("OK")]))
    code, lines, _ = check_lines(work)
    check("--base がない回は「比べていない」と出す", base_line(lines).startswith("未確認") and "比べていない" in base_line(lines), base_line(lines))
    check("未確認があれば終了コード 1（変換は続けられる）", code == 1, code)
    _c, lines, _ = check_lines(work, "--base", PINNED)
    check("パックの中の写しを渡したら、導入済みの本体ではないと出す", base_line(lines).startswith("未確認") and "写し" in base_line(lines), base_line(lines))
    script = os.path.join(base, "skills", "morning-plant-pulse", "scripts", "pulse_compute.py")
    with io.open(script, "rb") as f:
        body = f.read()
    with io.open(script, "wb") as f:
        f.write(body.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    _c, lines, _ = check_lines(work, "--base", base)
    check("改行コードだけが違う本体は OK", base_line(lines).startswith("OK"), base_line(lines))
    with io.open(script, "ab") as f:
        f.write(b"# changed\n")
    code, lines, _ = check_lines(work, "--base", base)
    check("中身が変わった本体は注意で、ファイル名を出す", base_line(lines).startswith("注意") and "pulse_compute.py" in base_line(lines), base_line(lines))
    check("注意の案内に、試験の場所が絶対の場所で出る", os.path.join(ROOT, "tests", "run_regression.py") in base_line(lines), base_line(lines))
    os.remove(os.path.join(base, "skills", "morning-plant-pulse", "scripts", "render_short.py"))
    _c, lines, _ = check_lines(work, "--base", base)
    check("ファイルがなくなった本体は、なくなったファイルとして出す", "なくなったファイル" in base_line(lines) and "render_short.py" in base_line(lines), base_line(lines))
    manifest = os.path.join(base, ".claude-plugin", "plugin.json")
    with io.open(manifest, encoding="utf-8") as f:
        m = json.load(f)
    m["version"] = "1.0.1"
    with io.open(manifest, "w", encoding="utf-8") as f:
        json.dump(m, f)
    _c, lines, _ = check_lines(work, "--base", base)
    check("版が違う本体は注意", base_line(lines).startswith("注意") and "1.0.1" in base_line(lines), base_line(lines))
    with io.open(profile, encoding="utf-8") as f:
        text = f.read()
    with io.open(profile, "w", encoding="utf-8") as f:
        f.write("\n".join(x + " (JST, no DST)" if "zone:**" in x else x for x in text.split("\n")))
    _c, lines, _ = check_lines(work, "--profile", profile)
    tz_line = next((x for x in lines if "時刻帯の行" in x), "")
    check("時刻帯の行に注記が付いた設定は注意", tz_line.startswith("注意"), tz_line)
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    del cfg["confirmed"]
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    code, lines, _ = check_lines(work)
    check("確認の記録がない設定は NG で、終了コード 2（変換しない）", code == 2 and any(x.startswith("NG") for x in lines), code)


BASE_TESTED = os.path.join(ROOT, "plugins", "mfg-japan-pack", "skills", "jp-export-prep", "reference", "base-tested.json")


def seal(work):
    return run(os.path.join(PACK, "jp_export_prep.py"), "--config", os.path.join(work, "jp-pack.json"), "--seal")


def scenario_no_day(tmp, expected):
    print("\n[--day なし] 毎日の一文で Claude が日付を渡さないとき（本体が対象日を選ぶ道）")
    oee_keys = [k for k in expected["figures"] if k.startswith(("oee.", "dt."))]
    for label, run_time in (("翌朝（土曜 06:30）", RUN_TIME), ("休み明け（月曜 06:30）", "2026-11-23T06:30")):
        work = new_work(tmp, "noday-" + run_time[:10], "demo")
        prep(work, 0)
        fig = figures(pulse(work, day=None, run_time=run_time))
        got = {k: fig.get(k) for k in oee_keys}
        want = {k: expected["figures"][k] for k in oee_keys}
        check("%s: 本体が 11/20 を選び、OEE と停止の数字が --day を渡した回と同じ" % label, got == want, got)
        if run_time != RUN_TIME:
            check("%s: データの古さが 1 日より大きく出る（休み明けの一行を添える場面）" % label,
                  fig.get("fresh.days_old") not in (None, "", "0", "1"), fig.get("fresh.days_old"))


def scenario_target_day(tmp):
    print("\n[対象日] 前日に停止が1件もない晩でも、実績の最新の日を対象日として渡せる")
    work = new_work(tmp, "target-day", "demo")
    path = os.path.join(work, "exports", "設備停止記録_20261120.csv")
    with io.open(path, encoding="cp932", newline="") as f:
        lines = f.read().splitlines()
    with io.open(path, "w", encoding="cp932", newline="") as f:
        f.write("\r\n".join([lines[0]] + [x for x in lines[1:] if not x.startswith("2026-11-20")]) + "\r\n")
    report, _codes = prep(work, None)
    day = report.get("latest_production_day")
    check("変換の結果に、実績の最新の生産日（2026-11-20）が出る", day == "2026-11-20", day)
    last = report.get("last_day_by_output") or {}
    check("出力ごとの最後の日も出る（停止記録は 11/19 まで。停止なしの日か未着かを報告で見分ける材料）",
          last.get("downtime.csv") == "2026-11-19" and last.get("output.csv") == "2026-11-20", last)
    fig = figures(pulse(work, day=day or "2026-11-19"))
    check("その日を --day に渡すと、本体が 11/20 の OEE を出す（停止がなく 11/19 に戻らない）",
          fig.get("oee.2026-11-20.oee") not in (None, "") and "oee.2026-11-19.oee" not in fig,
          sorted(k for k in fig if k.startswith("oee.")))


def scenario_arrival_time(tmp):
    print("\n[届いた日時] 変換後の CSV の更新時刻は、元の書き出しの時刻（本体はこれを「届いた日時」に使う）")
    work = new_work(tmp, "arrival", "demo")
    ex = os.path.join(work, "exports")
    stamps = {}
    for i, fn in enumerate(sorted(os.listdir(ex))):
        t = 1795700000 + i * 600        # 2026-11-20 夜の数本、本ごとに10分ずらす
        os.utime(os.path.join(ex, fn), (t, t))
        stamps[fn] = t
    report, _codes = prep(work, 0)
    out = os.path.join(work, "exports-prep")
    bad = []
    for name, info in report.get("written", {}).items():
        want = max(stamps[f] for f in info["from"])
        got = int(os.path.getmtime(os.path.join(out, name)))
        if got != want:
            bad.append((name, got, want))
    check("変換後の CSV ごとに、使った書き出しのうち最も新しい時刻が付く", report.get("written") and not bad, bad or report.get("written"))


def scenario_mapping_seal(tmp):
    print("\n[確認と対応表] 確かめた後で対応表が変わったら、毎回の報告に出す")
    work = new_work(tmp, "seal", "demo")
    cfg_path = os.path.join(work, "jp-pack.json")
    _r, codes = prep(work, 0)
    check("確かめたときのままの対応表では、問題を出さない", "P24" not in codes, codes)
    with io.open(cfg_path, encoding="utf-8") as f:
        original = f.read()
    cfg = json.loads(original)
    cfg["files"][0]["pick"] = "all" if cfg["files"][0].get("pick", "latest") != "all" else "latest"
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, None)
    check("確かめた後で対応表を変えると、P24 を出す", "P24" in codes, codes)
    code, lines, _ = check_lines(work)
    line = next((x for x in lines if "対応表が確認のときのまま" in x), "")
    check("事前確認でも、対応表が変わったことを注意として出す", line.startswith("注意"), line or lines)
    cfg = json.loads(original)
    cfg["files"] = json.loads(json.dumps(cfg["files"]), object_pairs_hook=lambda kv: dict(reversed(kv)))
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=4)
    _r, codes = prep(work, 0)
    check("元に戻せば、キーの順や字下げが違っても問題は出ない（指紋は対応表の中身だけで決まる）", "P24" not in codes, codes)
    del cfg["confirmed"]["mapping_digest"]
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _r, codes = prep(work, 1)
    check("確認の記録に対応表の指紋がないときも、P24 を出す", "P24" in codes, codes)
    code, out_s, _ = seal(work)
    _r, codes = prep(work, 0)
    check("--seal で記録し直すと、問題は消える", code == 0 and "P24" not in codes, (code, out_s[-200:], codes))
    del cfg["confirmed"]
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    code, out_s, _ = seal(work)
    check("確認の記録がない設定は --seal しない（P02、終了コード 2）", code == 2 and "P02" in out_s, (code, out_s[-200:]))


def fingerprint(base_root):
    code, out, err = run(os.path.join(PACK, "jp_export_prep.py"), "--fingerprint", "--base", base_root)
    try:
        return code, json.loads(out)
    except ValueError:
        return code, {"error": (out + err)[-300:]}


def scenario_fingerprint(tmp):
    print("\n[本体の指紋] 期待値はパックの1ファイルにあり、試験が試した本体の指紋を出す")
    with io.open(BASE_TESTED, encoding="utf-8") as f:
        want = json.load(f)
    code, got = fingerprint(PINNED)
    check("写し（base-pinned）の指紋が base-tested.json と一致する（本体を確かめ直して記録を書き換えたときは、写しも同じ本体に置き換える）",
          code == 0 and got.get("version") == want["version"] and got.get("files") == want["files"], got)
    work = new_work(tmp, "no-basetested", "demo")
    cfg_path = os.path.join(work, "jp-pack.json")
    with io.open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.pop("base_tested", None)
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    base = os.path.join(tmp, "installed-base-2")
    shutil.copytree(PINNED, base)
    _c, lines, err = check_lines(work, "--base", base)
    check("工場の設定に base_tested がなくても、パックの期待値で比べて OK", base_line(lines).startswith("OK"), base_line(lines) or err[-200:])
    cfg["base_tested"] = {"version": "9.9.9", "files": {}}
    with io.open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    _c, lines, _ = check_lines(work, "--base", base)
    check("工場の設定に古い base_tested が残っていても、比べるのはパックの期待値", base_line(lines).startswith("OK"), base_line(lines))
    code, got = fingerprint(os.path.join(tmp, "no-such-folder"))
    check("本体でないフォルダの指紋は、言葉で返して終了コード 2", code == 2 and "error" in got, got)


def report_fingerprint(base_root):
    """Say whether the base this run tested is the one the pack records, and print it when not."""
    with io.open(BASE_TESTED, encoding="utf-8") as f:
        want = json.load(f)
    code, got = fingerprint(base_root)
    print("\n[試した本体の指紋]")
    if code != 0:
        print("取れませんでした: %s" % got.get("error"))
        return
    if got.get("version") == want["version"] and got.get("files") == want["files"]:
        print("パックの記録（reference/base-tested.json）と同じ本体です。")
        return
    print("パックの記録と違う本体です。全件通ったときに限り、人の確認の後で reference/base-tested.json の version と files を次の値に書き換えます。")
    print(json.dumps({"version": got.get("version"), "files": got.get("files")}, ensure_ascii=False, indent=1))


def main():
    global BASE
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if args:
        if len(args) != 2 or args[0] != "--base" or not os.path.isdir(os.path.join(args[1], "skills", "morning-plant-pulse", "scripts")):
            print("使い方: python -I run_regression.py [--base <本体プラグインのフォルダ>]\n"
                  "--base のフォルダに skills/morning-plant-pulse/scripts がありません: %s" % " ".join(args))
            return 2
        BASE = os.path.join(args[1], "skills", "morning-plant-pulse", "scripts")
    print("本体: %s" % os.path.dirname(os.path.dirname(os.path.dirname(BASE))))
    with io.open(os.path.join(ROOT, "tests", "expected.json"), encoding="utf-8") as f:
        expected = json.load(f)
    tmp = tempfile.mkdtemp(prefix="jp-pack-test-")
    try:
        scenario_normal(tmp, "〇〇工業", "demo", expected["demo"])
        scenario_normal(tmp, "見出し違い", "variant", expected["variant"])
        scenario_money_yen(tmp)
        scenario_two_nights(tmp)
        scenario_failed_night(tmp)
        scenario_guards(tmp)
        scenario_stale_export(tmp)
        scenario_failed_run(tmp)
        scenario_rebuild_guard(tmp)
        scenario_two_lines(tmp)
        scenario_precheck(tmp)
        scenario_fingerprint(tmp)
        scenario_mapping_seal(tmp)
        scenario_arrival_time(tmp)
        scenario_no_day(tmp, expected["demo"])
        scenario_target_day(tmp)
        sys.path.insert(0, os.path.join(ROOT, "tests"))   # python -I leaves the script's folder off the path
        import scenarios_hardening
        scenarios_hardening.all_scenarios(tmp, prep, check, run, check_lines)
        import scenarios_arrival
        scenarios_arrival.all_scenarios(tmp, new_work, prep, check)
        import scenarios_totals_arrival
        scenarios_totals_arrival.all_scenarios(tmp, new_work, prep, check, pulse, figures, expected)
        import scenarios_arrival_edges2
        scenarios_arrival_edges2.all_scenarios(tmp, new_work, prep, check)
        import scenarios_forms
        scenarios_forms.all_scenarios(ROOT, check)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    report_fingerprint(os.path.dirname(os.path.dirname(os.path.dirname(BASE))))
    bad = RESULTS.count(False)
    print("\n%d 件を確認、失敗 %d 件" % (len(RESULTS), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
