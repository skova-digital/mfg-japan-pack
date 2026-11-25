#!/usr/bin/env python3
"""Make a working folder for the fictional plant (〇〇工業), for a demo or a dry run.

    python -I tests/make_demo_folder.py C:/work/demo

Copies the fictional exports, documents, inbox files and the confirmed
jp-pack.json into the folder. Refuses a folder that already has files in it,
and warns when the folder is under git (a real plant's data must never be).
"""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "tests", "fixtures", "demo")
WORK_RULES = os.path.join(ROOT, "plugins", "mfg-japan-pack", "skills", "jp-export-prep", "reference", "work-folder-CLAUDE.md")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    dest = os.path.abspath(sys.argv[1])
    if os.path.exists(dest) and os.listdir(dest):
        print("NG  %s には既にファイルがあります。空のフォルダか、まだないフォルダを指定してください" % dest)
        return 1
    shutil.copytree(SRC, dest, dirs_exist_ok=True)
    shutil.copy(WORK_RULES, os.path.join(dest, "CLAUDE.md"))   # what Claude keeps to in this folder, whatever is asked
    p = dest
    while os.path.dirname(p) != p:
        if os.path.exists(os.path.join(p, ".git")):
            print("注意：%s は git の記録の対象です。架空データなので問題ありませんが、実在の工場のデータは置かないでください" % p)
            break
        p = os.path.dirname(p)
    print("OK  作業フォルダを作りました: %s" % dest)
    print("    中身: exports（書き出し3本）、docs（会社概要、認定仕入先一覧、様式5本）、inbox、jp-pack.json、plant-setup（本体の設定）、CLAUDE.md（このフォルダで Claude が守ること）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
