"""EDA: do the three non-imaging services need prices split by place of service?

Question: SERVE splits every price by setting (office / facility / independent lab /
other). For 99213 (office visit), 45378 (colonoscopy) and 80053 (metabolic panel) the
price component is always "global", so is the setting split needed, or could these
three be pooled across settings as the first SERVE build did?

Evidence used (Chicago, professional claims, global prices, latest release per plan):
  A. Within one payer, does the price change with the setting? (office / facility median)
  B. Between payers, on the same NPIs, does the BCBSIL / UHC ratio change with the setting,
     and how does the old pooled ratio compare?

Data: SERVE.SERVICE_BENCHMARK and SERVE.CROSS_PAYER through serving.queries.
  python eda/setting_split.py            # uses eda/figures/setting_split_snapshot.json
  python eda/setting_split.py --refresh  # re-pulls the snapshot from Snowflake (.env)
Writes eda/figures/06_setting_split.png and prints the tables.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIG = ROOT / "eda" / "figures"
SNAPSHOT = FIG / "setting_split_snapshot.json"
CODES = {"99213": "Office visit 99213", "45378": "Colonoscopy 45378", "80053": "Metabolic panel 80053"}
SETTINGS = ["office", "facility", "other"]
UHC_PLAN = "UHC-CHOICE-PLUS_P4"          # Dec 2026 Choice Plus representative
BCBS_PLAN = "PPO-Participating-Provider-Options"

# Old SERVE (pooled across settings), matched BCBSIL / UHC P4, Chicago, professional:
# median_of_ratios and shared NPIs, as returned by compare_payers before the split.
OLD_POOLED = {"99213": (1.052, 15471), "45378": (1.245, 10890), "80053": (0.583, 13602)}


def refresh() -> dict:
    sys.path.insert(0, str(ROOT))
    from serving import queries
    from serving.db import ServeDB

    db = ServeDB()
    out = {"benchmark": [], "cross_payer": []}
    for code in CODES:
        b = queries.benchmark_service(db, code, chicago_only=True, billing_class="professional",
                                      price_component="global")
        c = queries.compare_payers(db, code, chicago_only=True, billing_class="professional",
                                   price_component="global")
        keep_b = ("billing_code", "plan_name", "payer_code", "setting", "provider_groups", "median")
        keep_c = ("billing_code", "plan_b_name", "setting", "shared_npis", "median_of_ratios",
                  "share_a_cheaper")
        out["benchmark"] += [{k: r[k] for k in keep_b} for r in b["rows"]]
        out["cross_payer"] += [{k: r[k] for k in keep_c} for r in c["rows"]]
    out["caveat"] = queries.CAVEAT
    return out


def tables(snap: dict):
    bench = {(r["billing_code"], r["plan_name"], r["setting"]): r for r in snap["benchmark"]}
    cross = {(r["billing_code"], r["plan_b_name"], r["setting"]): r for r in snap["cross_payer"]}

    print("A. Within-payer setting effect: median price by setting (Chicago, professional, global)")
    print(f"{'service':24}{'payer':8}" + "".join(f"{s:>21}" for s in SETTINGS) + f"{'office/facility':>18}")
    gaps = {}
    for code, label in CODES.items():
        for payer, plan in (("BCBSIL", BCBS_PLAN), ("UHC", UHC_PLAN)):
            cells, med = [], {}
            for s in SETTINGS:
                r = bench.get((code, plan, s))
                med[s] = r["median"] if r else None
                cells.append(f"${r['median']:,.2f} (n={r['provider_groups']:,}) " if r else "- ")
            gap = med["office"] / med["facility"] if med["office"] and med["facility"] else None
            gaps[(code, payer)] = gap
            print(f"{label:24}{payer:8}" + "".join(f"{c:>21}" for c in cells)
                  + f"{(f'{gap:.2f}x' if gap else '-'):>18}")

    print("\nB. BCBSIL / UHC P4 on the same NPIs (median of per-NPI ratios)")
    print(f"{'service':24}{'old pooled':>16}" + "".join(f"{s:>18}" for s in SETTINGS))
    for code, label in CODES.items():
        old = OLD_POOLED[code]
        cells = []
        for s in SETTINGS:
            r = cross.get((code, UHC_PLAN, s))
            cells.append(f"{r['median_of_ratios']:.2f} (n={r['shared_npis']:,})" if r else "-")
        print(f"{label:24}{f'{old[0]:.2f} (n={old[1]:,})':>16}" + "".join(f"{c:>18}" for c in cells))
    return bench, cross, gaps


def figure(bench, cross, gaps, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (a, b) = plt.subplots(1, 2, figsize=(12, 4.6))
    labels = list(CODES.values())
    x = range(len(labels))
    w = 0.36
    for i, (payer, color) in enumerate((("BCBSIL", "#2e86ab"), ("UHC", "#d1495b"))):
        vals = [gaps[(c, payer)] or 0 for c in CODES]
        bars = a.bar([p + (i - 0.5) * w for p in x], vals, w, label=payer, color=color)
        for bar, code in zip(bars, CODES):
            n = bench.get((code, UHC_PLAN if payer == "UHC" else BCBS_PLAN, "office"))
            note = f"{bar.get_height():.2f}x" + ("\n(n=8)" if n and n["provider_groups"] < 30 else "")
            a.annotate(note, (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                       ha="center", va="bottom", fontsize=8)
    a.axhline(1, color="grey", lw=1, ls="--")
    a.set_xticks(list(x), labels)
    a.set_ylabel("office median / facility median")
    a.set_title("A. Same payer: office prices are 1.4-3x facility prices")
    a.legend(frameon=False)

    groups = ["old pooled"] + SETTINGS
    colors = {"old pooled": "#999999", "office": "#3b8b5a", "facility": "#7b5ea7", "other": "#e0a030"}
    w = 0.2
    for j, g in enumerate(groups):
        vals, ns = [], []
        for code in CODES:
            if g == "old pooled":
                v, n = OLD_POOLED[code]
            else:
                r = cross.get((code, UHC_PLAN, g))
                v, n = (r["median_of_ratios"], r["shared_npis"]) if r else (0, 0)
            vals.append(v)
            ns.append(n)
        bars = b.bar([p + (j - 1.5) * w for p in x], vals, w, label=g, color=colors[g])
        for bar, n in zip(bars, ns):
            if n and n < 100:
                b.annotate(f"n={n}", (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                           ha="center", va="bottom", fontsize=7, color="#b00")
    b.axhline(1, color="grey", lw=1, ls="--")
    b.set_xticks(list(x), labels)
    b.set_ylabel("BCBSIL / UHC, median of per-NPI ratios")
    b.set_title("B. The insurer gap depends on the setting")
    b.set_ylim(0, 1.6)
    b.legend(frameon=False, ncol=4, fontsize=8, loc="upper center")
    fig.suptitle("Chicago, professional claims, global prices, BCBSIL PPO vs UHC Choice Plus (Dec 2026)",
                 fontsize=10)
    fig.text(0.01, 0.01, "Published negotiated rates from UMR and BCBSIL TiC files only; not a patient's "
             "bill and not the whole Chicago market.", fontsize=7, color="#555")
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    fig.savefig(path, dpi=150)
    print(f"\nwrote {path.relative_to(ROOT)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--refresh", action="store_true", help="re-pull the snapshot from SERVE")
    args = ap.parse_args()
    if args.refresh:
        SNAPSHOT.write_text(json.dumps(refresh(), indent=1))
    snap = json.loads(SNAPSHOT.read_text())
    bench, cross, gaps = tables(snap)
    figure(bench, cross, gaps, FIG / "06_setting_split.png")


if __name__ == "__main__":
    main()
