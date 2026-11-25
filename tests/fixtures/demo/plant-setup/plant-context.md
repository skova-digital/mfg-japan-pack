## Plant context

- **Profile version:** 2
- **Configured:** 2026-11-23 - approved by 品質課長〔架空〕, 2026-11-23
- **Company:** 〇〇工業株式会社
- **Sites:** 〇〇工業 本社工場 (default)
- **Connectors live:** none
- **Connectors not live:** Microsoft 365 (used by the plant, not enabled in this session) - Autodesk Fusion (not used)
- **Export folder:** exports/ (converted copies go to exports-prep/ per jp-pack.json)
- **Export refresh:** nightly (会社概要); landing time not set
- **Standards certified to:** ISO 9001 (会社概要; certificate details not seen)
- **Templates on file:** 不適合報告書 QF-07, 是正処置報告書 QF-08, 御見積書 SF-02, 見積内訳書(社内用) SF-03, 見積依頼書 PF-01 - all adopted 2026-11-23 by 品質課長
- **Templates missing:** 8D 報告書 (customer's format when requested), trade study memo
- **Report depth:** full
- **Rates:** see Commercial rates - state per rate, values shown only on internal artifacts
- **Gaps open:** 10 (see gaps list given at setup)

### Systems

- **ERP:** 生産管理 (市販パッケージ・オンプレ、製品名未確認) + 市販の会計ソフト - file - connector options not reviewed
- **CAD:** none
- **CMMS:** Excel (保全管理) - file - connector options not reviewed
- **Documents:** Microsoft 365 + 社内ファイルサーバー - Microsoft 365 is a supported connector, not live

### ERP scope

- **Plant parts and locations:** not set
- **Part revision:** not set
- **Cost fields:** not set
- **Work order source:** 生産実績 has no work order column; one row = 日付-設備-品番 (jp-pack.json). Maintenance: WO-26-nnnn in 保全作業指示.csv
- **RFQ stale after:** not set (default 5 business days, labelled default)

#### Approved normalizations

(none yet)

### Documents read at setup

| File | Identified as | Fed | Status |
|---|---|---|---|
| docs/会社概要_〇〇工業.md | Company overview | Steps 1, 4-8, 10 | inferred; questions deferred |
| docs/認定仕入先一覧_〇〇工業.md | Approved supplier list | Step 8 | inferred; questions deferred |
| docs/様式/不適合報告書_〇〇工業.md | NCR form QF-07 | Step 9 | adopted by 品質課長 |
| docs/様式/是正処置報告書_〇〇工業.md | Corrective action form QF-08 | Step 9 | adopted by 品質課長 |
| docs/様式/御見積書_〇〇工業.md | Customer quote SF-02 | Step 9 | adopted by 品質課長 |
| docs/様式/見積内訳書_社内用_〇〇工業.md | Internal cost breakdown SF-03 | Steps 9, 10 | adopted by 品質課長 |
| docs/様式/見積依頼書_調達先宛_〇〇工業.md | Supplier RFQ PF-01 | Step 9 | adopted by 品質課長 |
| jp-pack.json | Japan pack column map | Steps 3, 4 | read |
| inbox/引合い_××産業_20261121.txt | Customer RFQ | - | not setup data; for customer-inquiry-intake |
| inbox/検査記録_SK-2210_20261120.md | Inspection record | - | not setup data; for ncr-writeup |

### Export files

| File pattern | What it is | System | Cadence | Covers |
|---|---|---|---|---|
| 生産実績_*.csv (Shift_JIS) | 計画・実績・不良・サイクルタイム per machine per day | 生産管理 | nightly | 当日+前日 |
| 設備停止記録_*.csv (Shift_JIS) | 停止の開始・終了・区分・理由 | 生産管理 | nightly | 当日+前日 |
| 保全作業指示.csv (UTF-8) | 保全作業指示 | 保全管理 (Excel) | not set | snapshot, 3 rows |

Status: identities **unconfirmed** (inferred from headers and jp-pack.json); on the gaps list.

### Machining data

| Machine class | Work centers | Cell | Setup hours | Tool change min | Basis |
|---|---|---|---|---|---|
| NC旋盤 | NC旋盤-01, NC旋盤-02 | 第1ライン | not set | not set | - |
| マシニングセンタ | MC-03, MC-04 | 第2ライン | not set | not set | - |
| 三次元測定機 | 名称未確認 | 検査 | not set | - | - |

- **Cycle time (生産実績, 秒/個):** SK-1042 52 - SK-2210 110 - SK-2215 118 (actual export, 2 days)
- **Machine charge (チャージ):** see Commercial rates
- **Cutting data:** not set - **Fusion tool library:** not used
- **Variance flag threshold:** 15% - default, not plant-set
- **Stale interval:** not set

### Approved suppliers

| Commodity | Approved | Notes |
|---|---|---|
| SS400 丸棒・板 | △△鋼材 | single source; ミルシート可; 認定 2025-04-01 |
| SUS304 丸棒 | △△鋼材, ◇◇金属販売 | ミルシート可 |
| SUS304 板 | △△鋼材 | single source |
| SUS316 丸棒 | ◇◇金属販売 | single source; 認定 2025-10-01 |
| 無電解ニッケル・脱脂洗浄 (外注) | □□メッキ工業 | single source; 認定 2024-06-01 |

- **Quality clauses and commercial terms:** not set

### Source clocks

| Source | Timezone | Zone-aware | Observed skew | Checked |
|---|---|---|---|---|
| 生産実績 export | Asia/Tokyo | no, naive (date only) | not checked | - |
| 設備停止記録 export | Asia/Tokyo | no, naive (HH:MM, date in own column) | not checked | - |
| 保全作業指示 export | Asia/Tokyo | no, naive (date only) | not checked | - |
| 市販の会計ソフト | Asia/Tokyo | not exported | not checked | - |
| Microsoft 365 | Asia/Tokyo | not live | not checked | - |
| 検査記録 (inbox, manual) | Asia/Tokyo | no, naive (date only) | not checked | - |

Offset self-check: unverified (no event carries a time of day in two systems). Date-level check: 停止時間(分) in 生産実績 equals the 設備停止記録 total for all four machines on 2026-11-20 and for MC-03 on 2026-11-19; NC旋盤-01 (9 min), NC旋盤-02 (14 min) and MC-04 (15 min) on 2026-11-19 have stop minutes but no stop record.

### Site: 〇〇工業 本社工場 (default)

- **Timezone:** Asia/Tokyo
- **Shift pattern:** 日勤のみ 8:00-17:00, 休憩 60 分, 稼働 450 分/日, 土日祝休み
- **Production day starts:** 00:00 - calendar date (no shift past midnight); not yet confirmed
- **Cross-midnight shift belongs to:** not applicable
- **Planned production time:** 450 分/日 as in 生産実績; derivation from 8:00-17:00 less 60 分 not set
- **Vocabulary:** チョコ停 = 数分以内の小停止 - 段取り = 刃具交換・品番切替 - 材料待ち = 材料未着の停止 - ライン = cell - 設備 = asset - 作業指示 = work order
- **Capability:** not set

### Commercial rates

- **Labor rate:** not set
- **Burden rate:** not set
- **Machine charge (チャージ):** confirmed - on the rates page - given by 品質課長〔架空〕, 2026-11-23 (source 会社概要)
- **Margin rules:** confirmed - on the rates page - given by 品質課長〔架空〕, 2026-11-23; 管理費 base not set
- **Downtime cost per hour:** not set - see gaps
- **Scrap costing basis:** not set
