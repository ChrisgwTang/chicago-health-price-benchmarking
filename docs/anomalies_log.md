# Anomaly log: what looked wrong, how we checked it, what we changed

Every data problem we hit, from raw files to the final cross-insurer numbers, with the
evidence, the fix and where the fix lives. Part 1 is the pipeline (files, parsing, keys);
Part 2 is the analysis, where the biggest one — the two insurers encode "which part of the
service" differently — reversed a headline finding. Part 3 lists what is still open.

- Queries: `eda/anomalies/queries.sql` (ids Q1–Q14). Results: `eda/anomalies/snapshot.json`.
- Figures: `python eda/anomalies/make_figures.py` → `eda/figures/07_…png` to `11_…png`.
  The script first re-checks every number quoted below against the snapshot (`--check`).
- Scope of Part 2: latest release; UMR Choice Plus (`UHC-CHOICE-PLUS_P4`) vs BCBSIL PPO
  (`PPO-Participating-Provider-Options`); professional claims; dollar-valued; Chicago NPIs
  (NPPES practice location). Ratios are BCBSIL ÷ UMR.

---

## Summary

| # | Anomaly | Evidence | Handling | Status |
|---|---|---|---|---|
| P1 | One-line JSON files of ≈ 295 GB | 15 GB gzip → 295 GB JSON per UMR file | Streaming `ijson` (C backend); only the current object in memory | Done |
| P2 | Parsing is single-threaded | 16–25 MB/s per core; 6 TB ≈ 88 core-days | Parallel by file across a VM fleet (`tools/make_queues.py`, `tools/parse_queue.sh`) | Done |
| P3 | Publisher drops slow connections | Streaming from UHC into the parser failed with `EOFError` after ≈ 30 min | Land in GCS first (size check, 3 retries), parse from GCS | Done |
| P4 | Provider-group ids are file-local | `provider_group_id` reused across files | Key = `SHA2(TIN + sorted NPIs)`; 0 rates without a provider | Done |
| P5 | Huge provider groups | One group lists > 10,000 NPIs (> 128 KB CSV field), first run crashed | Raised the CSV field limit; re-run reproduced exactly 770,480 rows | Done |
| P6 | Place of service is a list | ≈ 8.4 POS codes per price | One fact row per POS; benchmarks count provider groups, not rows | Done |
| P7 | Employer files repeat their network | 6 Dec Choice Plus files: 3 identical, 3 differ in < 0.02 % of rows | Content fingerprint; one representative file per network | Done |
| P8 | BlueCard | 98 % of files behind BCBSIL employer indexes belong to other Blue plans | Keep files whose `reporting_entity_name` is BCBS of Illinois | Done |
| P9 | Filename date ≠ internal date | HCA / Children's: 2026-11-01 vs 2026-12-01; BCBSIL "2026-12" files dated 2026-11-02 | Keep both, flag `date_mismatch`; release = filename date | Done |
| P10 | Non-dollar and conflicting rates | Percentage-of-charge rows; 61,475 grain rows (0.21 %) with two rates | `is_comparable = FALSE`; lowest kept, `has_rate_conflict = TRUE` | Done |
| P11 | TIN formats differ by payer | BCBSIL `01-0636277` vs UHC `010636277` | Normalise TINs to digits before hashing | Merged (PR #7); provider-group keys change on the next reload |
| P12 | NPPES coverage gap for one payer | First NPPES pass took NPIs from `silver/uhc/*` only: 1,626,206 of 1,626,244 found, but the D1 coverage check showed BCBSIL NPIs only 48 % covered | Second pass on the 81,078 BCBSIL-only NPIs (81,043 found); `load_provider_attrs.sql` D1–D3 checks | Done: 1,707,249 of 1,707,284 current NPIs with attributes (99.998 %), 36,474 Chicago, 35 not found (31 deactivated, 4 malformed), 0 SCD2 violations (PR #8) |
| P13 | Zero prices published as real rates | BCBSIL PPO publishes 198 comparable prices of exactly $0.00 (2–3 provider groups, all five codes); `verify.sql` INFO9 | Kept in MART as published (no silent cleaning); every SERVE benchmark requires `negotiated_rate > 0` | Done (PR #10) |
| P14 | File keys diverge between the two stores | Snowflake loaded BCBSIL PPO and UHC-CHOICE-PLUS_P4 while Cloud SQL was stopped: `file_sk` 101 / 102 vs `source_file_id` 16 / 47 | Documented mapping (README §7, `docs/evidence/README.md`); Choice-Plus_8 Nov keeps 1 = 1; lineage still checked by sha256 (`verify.sql` J2) | Documented; align on the next reload |
| A1 | **Insurers encode the price component differently** | UMR: modifiers `26` (read) / `TC` (scan); BCBSIL: no modifiers, price varies by place of service. Naive BCBSIL ÷ UMR for MRI = **0.38**; README said 0.82 | `price_component` + `setting` on every SERVE price; pair like with like | Fixed (develop_kevinz 5fdefe8) |
| A2 | First fix attempt was circular | Classifying each NPI by the nearer UMR price: 84 % "read", ratio 1.28 | Rejected: it classifies with the price it is then compared to | Lesson |
| A3 | Provider type cannot tell the component | BCBSIL's median is identical across NPPES provider types | Dead end; moved to place of service | Lesson |
| A4 | Office vs facility price tiers outside imaging | 99213: office $103 vs facility $64 (BCBSIL), $103 vs $71 (UMR) | `setting` is part of every comparison | Fixed (5fdefe8) |
| A5 | Undocumented custom POS code | UHC metabolic panel: 16,601 Chicago NPIs only under `CSTM-00` | Setting `other`; never paired; 80053 reported as not comparable | Fixed (patch) |
| A6 | First SERVE build paired `other` with `other` | 80053 "BCBSIL cheaper at 97 %", ratio 0.58 | `WHERE a.setting <> 'other'`; check X4 | Fixed (patch), test build PASS |
| A7 | Tiny overlaps reported as findings | 80053 office / facility: 6 shared NPIs, "cheaper at 100 %" | `small_sample` flag (< 30 NPIs); check X5; app warns | Fixed (patch), test build PASS |
| A8 | Ratio of medians ≠ median of ratios | 99213 office: 1.00 vs 1.28 | Headline = per-NPI `median_of_ratios`; app and README use it | Fixed (patch) |
| A9 | Stray 26 / TC rows could flip a service | e.g. a few 26 rows on colonoscopy | A payer "splits" a code only if ≥ 10 % of its rows carry 26/TC | Fixed (5fdefe8): 2 split codes (MRI brain, knee) |
| A10 | Do ER / ASC (POS 23, 24) belong in "facility"? | BCBSIL MRI: same price on 19, 22, 23, 24 ($163.86) | Keep them | Checked |
| A11 | Network comparison mixes components | README §8.4: "medians over rate rows, all modifiers" | Redone from `SERVICE_BENCHMARK` by component and setting (Chicago): Choice Plus 8 vs Choice Plus is 0 % (visit), ≈ 4 % (colonoscopy, MRI read), +54–66 % (MRI scan / global) | Fixed (README §8.4) |
| A12 | Dispersion table mixes settings | README §8.2 (UMR, no modifier): office and facility tiers pooled for 99213 / 80053 | Redo per setting | **Open** |

---

## Part 1 — Pipeline

The pipeline anomalies (P1–P14) are documented with their numbers in README §6, and the
reconciliation that proves each hop in README §7 (bytes and sha256 → silver row counts →
OLTP → staging → fact; second load inserts 0 rows). They are listed above so the deck has
one table; no new analysis was needed for them.

P12 was caught by a check, not by luck: `warehouse/load_provider_attrs.sql` D1 measures
NPPES coverage of every bridged NPI, and the per-payer split exposed that the first pass had
only read UMR's provider groups. Source: CMS NPPES Data Dissemination V.2, 2026-11-09;
Chicago rule = IL and ZIP 606xx, plus 60707 / 60827 only when the city is CHICAGO.

P11 matters for Part 2 only through provider-group keys. Cross-insurer pairing is done on
NPI, so normalising TINs should not change the ratios much, but re-run Q12 after it is merged.

---

## Part 2 — The cross-insurer comparison

### Step 1. The symptom (A1)

README §8.5 said BCBSIL PPO's MRI was 18 % below UMR Choice Plus (0.82, 47,413 NPIs,
national, no-modifier prices). Kevin flagged that the two files did not look alike. Q1:

| Payer | Modifier | Provider groups | Median |
|---|---|---|---|
| UMR | none | 237,796 | $352.11 |
| UMR | `26` (read) | 230,463 | $103.07 |
| UMR | `TC` (scan) | 230,509 | $240.68 |
| BCBSIL | none | 14,415 | $179.98 (p90 $810.08) |

UMR splits MRI into read and scan; BCBSIL publishes one unmodified price with a long right
tail. Comparing BCBSIL's unmodified price with each UMR price at the same Chicago NPI (Q2):
0.38 vs UMR global, 1.39 vs UMR `26`, 0.54 vs UMR `TC`. Whatever BCBSIL's price is, it is
not UMR's global price, so 0.82 compared different things.

![naive vs aligned](../eda/figures/07_mri_naive_vs_aligned.png)

### Step 2. Two attempts that did not settle it (A2, A3)

- **Nearest UMR price per NPI (Q3).** 8,303 of 9,844 NPIs (84 %) sit closer to UMR's read
  fee, with BCBSIL ≈ 1.28× it. Not usable as evidence: the NPIs are labelled using the UMR
  price they are then compared with, which pulls the ratio towards 1.
- **Provider type from NPPES (Q4).** If BCBSIL priced radiologists as "read" and imaging
  centres as "global", the type would separate them. It does not: BCBSIL's median is the
  same to the cent across types ($271.58 for individual radiologists and individual
  "other"; $174.74 for organisations). BCBSIL sets one price per contract (provider group).

![provider type dead end](../eda/figures/10_mri_provider_type_dead_end.png)

### Step 3. Place of service settles it (A1)

Q5 splits by place of service. BCBSIL's price moves with the setting; UMR's does not:

| Payer / modifier | Hospital (POS 19/21/22) | Office (POS 11) | Other POS |
|---|---|---|---|
| BCBSIL, none | **$174.74** | **$810.08** | $243.37 |
| UMR, none (global) | $502.65 | $502.65 | $502.65 |
| UMR, `26` | $152.51 | $152.51 | $152.51 |
| UMR, `TC` | $343.01 | $343.01 | $343.01 |

This is the physician fee-schedule logic: in a hospital the hospital bills the scan, so the
physician's price is the read; in an office the physician owns the scanner and bills the
whole service. UMR says the same thing with modifiers. Paired per NPI (Q6):

| Like for like | Chicago NPIs | BCBSIL | UMR | BCBSIL ÷ UMR | IQR |
|---|---|---|---|---|---|
| Global: BCBSIL office vs UMR no modifier | 9,863 | $810.08 | $560.26 | **1.32** | 1.03–1.96 |
| Read: BCBSIL hospital vs UMR `26` | 9,844 | $174.74 | $153.50 | **1.35** | 1.04–1.63 |

The two independent ratios agree (1.32 and 1.35); when the components were mismatched the
same NPIs gave 0.38 and 1.39. The basis comes from the data (BCBSIL's POS, UMR's modifier),
not from UMR's price.

![MRI by setting](../eda/figures/08_mri_component_by_setting.png)

### Step 4. The same tiers exist outside imaging (A4, A5)

The earlier claim "office visits and lab panels have no component issue" was wrong (Q7):

| | BCBSIL office | BCBSIL hospital | UMR office | UMR hospital | UMR other |
|---|---|---|---|---|---|
| 99213 office visit | $103.09 | $63.84 | $102.85 | $71.25 | $77.36 |
| 80053 metabolic panel | $10.56 | $3.50 | $10.56 (15 NPIs) | $6.79 (15 NPIs) | $6.34 (16,608 NPIs) |

Both insurers pay a non-facility (office) price and a lower facility price for 99213, so
office must be compared with office. Q8 shows what "other" holds: both payers hang their two
tiers on dozens of POS codes (e.g. BCBSIL's $63.84 on 23, 24, 57; UHC's $71.25 on 23, 26, 51,
52, 61), and UHC puts almost all lab prices on `CSTM-00`, a custom code whose meaning the file
does not document. Paired per NPI (Q9): 99213 office 1.28 (IQR 0.95–1.45), facility 1.14
(0.85–1.33), 13,299 NPIs each.

![visit and lab tiers](../eda/figures/09_visit_lab_price_tiers.png)

### Step 5. Building it into SERVE (A1, A4, A9)

Kevin's commit `5fdefe8` on `develop_kevinz` tags every SERVE price with:

- `setting`: office (11) · facility (19, 21, 22, 23, 24) · independent_lab (81) · other.
- `price_component`: `26` → professional component, `TC` → technical component; for a code
  some payer splits with 26/TC (≥ 10 % of its rows, A9), a payer without modifiers is read
  from the setting (facility → professional component, office → global, else unresolved and
  left out); codes nobody splits are global; institutional → facility fee.

Cross-payer pairs require the same billing class, component and setting.

### Step 6. Review of the first SERVE build (A6, A7, A8, A10)

Kevin's own snapshot of the first build (Q10) showed pairs on setting `other`, e.g. 80053:
13,602 NPIs, ratio 0.58, "BCBSIL cheaper at 97 %" — UHC's `CSTM-00` price against BCBSIL's
two tiers mixed. Fixes in `serve_review_fixes.patch` (on top of 5fdefe8):

- `other` is never paired (`WHERE a.setting <> 'other'`), verify check **X4**.
- Pairs with < 30 shared NPIs are flagged `small_sample` (80053 office / facility: 6 NPIs),
  check **X5**; the app shows a warning and the MCP tool adds a note.
- Headline ratio = `median_of_ratios` (per NPI). For 99213 office the medians are equal
  ($103.09 vs $102.85, 1.00×) but the typical provider gets 1.28× from BCBSIL.
- POS 23 / 24 kept in "facility": BCBSIL publishes the identical MRI price on 19, 22, 23
  and 24 (Q11, median $163.86 across both MRI codes; office $578.24).

### Step 7. Result (test build, all checks PASS)

Test build in schema `SERVE_TEST` (2026-12-11 14:46; live `SERVE` untouched):
`verify_serve.sql` 24 PASS, 0 FAIL, including X4 and X5; 2 split codes; 424,817 unresolved
imaging rows left out and counted. Q12:

| Service | Component · setting | Chicago NPIs | BCBSIL | UMR | BCBSIL ÷ UMR | BCBSIL cheaper at |
|---|---|---|---|---|---|---|
| MRI brain | global · office | 9,844 | $810.08 | $560.26 | **1.32** | 19 % |
| MRI brain | read · facility | 9,831 | $174.74 | $153.50 | **1.35** | 24 % |
| MRI knee | global · office | 10,711 | $499.67 | $355.29 | **1.38** | 24 % |
| MRI knee | read · facility | 10,693 | $157.99 | $90.49 | **1.93** | 9 % |
| Colonoscopy | global · office | 10,842 | $672.78 | $543.77 | **1.31** | 16 % |
| Colonoscopy | global · facility | 10,841 | $337.63 | $310.18 | **1.16** | 27 % |
| Office visit | global · office | 13,299 | $103.09 | $102.85 | **1.28** | 31 % |
| Office visit | global · facility | 13,299 | $63.84 | $71.25 | **1.14** | 38 % |
| Metabolic panel | – | 6 | – | – | not comparable | – |

Sanity check on the tagging (Q13, provider-group medians): UMR's read + scan ≈ its global
price — MRI brain $118.05 + $274.40 = $392.45 vs $405.02; knee $69.85 + $177.33 = $247.18
vs $253.54.

**Conclusion.** Like for like, BCBSIL PPO pays more than UMR Choice Plus for every service we
can compare, and is cheaper at only 9–38 % of shared providers. The original "BCBSIL imaging
11–18 % cheaper" came from comparing BCBSIL's hospital read fee with UMR's global price.

![after the fix](../eda/figures/11_cross_payer_after_fix.png)

---

## Part 3 — Open items

1. **Apply and rebuild.** Kevin applies `serve_review_fixes.patch` on `develop_kevinz`,
   re-runs `build_serve.sql` + `verify_serve.sql` on the live `SERVE`, then
   `DROP SCHEMA HEALTH_PRICE.SERVE_TEST`. Re-run Q12; the README table should not move.
2. **A12.** README §8.2 (dispersion) still pools office and facility tiers for 99213 / 80053;
   redo it per setting from `SERVE.SERVICE_BENCHMARK` (A11, §8.4, is done).
3. **P11.** Merged (PR #7). If MART is reloaded with it, re-run Q12; pairing is by NPI, so ratios should barely move.
4. **Release change.** `SERVE.RELEASE_CHANGE` is empty (each plan has one loaded release);
   README §8.6 needs the Dec Choice-Plus_8 load.

---

## Data dictionary: `eda/anomalies/snapshot.json`

One key per query; each holds the rows that query returned (column names lower-cased).

| Key | Grain | Columns |
|---|---|---|
| `Q1_mri_modifier_mix_national` | payer × billing class × modifier set | payer_code, billing_class, modifier_set, groups (distinct provider groups), p10, median, p90 ($) |
| `Q2_naive_chicago_mri_vs_umr_modifier` | UMR modifier | umr_modifier, chicago_npis, bcbsil_median, umr_median ($), bcbsil_over_umr (median of per-NPI ratios) |
| `old_readme_claim_national` | one record | The pre-fix README §8.5 MRI row |
| `Q3_nearest_component_per_npi` | label | bcbsil_type, npis, bcbsil_median ($), over_umr_26, over_umr_global |
| `Q4_mri_by_provider_type` | payer × modifier × entity type × provider type | npis, median_rate ($) |
| `Q5_mri_by_setting` | payer × modifier × setting | npis, fact_rows, median_rate ($) |
| `Q6_mri_paired_by_basis` | basis (global / read_fee) | chicago_npis, bcbsil_median, umr_median ($), bcbsil_over_umr, ratio_p25, ratio_p75 |
| `Q7_visit_lab_by_setting` | code × payer × modifier × setting | npis, fact_rows, p10, median_rate, p90 ($) |
| `Q8_other_pos_codes_top` | code × payer × POS code (top 8 by rows, 19 kept here) | pos_name, is_custom, npis, fact_rows, median_rate ($) |
| `Q9_visit_paired_by_setting` | setting | as Q6 |
| `Q10_serve_other_pairs_before_fix` | code (setting other) | shared_npis, median_of_ratios, share_a_cheaper (BCBSIL cheaper) |
| `Q11_bcbsil_mri_facility_pos` | POS code | chicago_npis, fact_rows, p10, median_rate, p90 ($) |
| `Q12_cross_payer_test_build` | code × component × setting | `SERVE.CROSS_PAYER` columns (see `docs/data_dictionary/warehouse.md` on develop_kevinz) |
| `Q13_service_benchmark_test_build` | code × payer × component × setting | provider_groups, median ($, over provider groups) |
| `Q14_serve_test_build_info` / `Q14_verify_checks` | one record / one row per check | `SERVE.SERVE_BUILD`; `verify_serve.sql` id, check_name, expected, actual, result |
