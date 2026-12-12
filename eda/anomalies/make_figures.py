"""Figures for docs/anomalies_log.md: how the cross-insurer comparison went wrong and how
it was fixed. Reads eda/anomalies/snapshot.json (results of eda/anomalies/queries.sql), so
it runs without Snowflake.

    python eda/anomalies/make_figures.py          # writes eda/figures/07_*.png ... 11_*.png
    python eda/anomalies/make_figures.py --check  # only re-checks the numbers quoted in the log

Every number printed or drawn comes from the snapshot; --check fails loudly if a number
quoted in docs/anomalies_log.md no longer matches it.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIG = REPO / "eda" / "figures"
SNAP = json.loads((HERE / "snapshot.json").read_text())

BCBS, UMR = "#2e86ab", "#d1495b"
GOOD, BAD, GREY = "#2a9d8f", "#e76f51", "#9aa5b1"
plt.rcParams.update({"figure.dpi": 150, "font.size": 9, "axes.spines.top": False,
                     "axes.spines.right": False})


def save(fig, name: str) -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(FIG / name, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote eda/figures/{name}")


def by(rows, **match):
    out = [r for r in rows if all(r.get(k) == v for k, v in match.items())]
    if len(out) != 1:
        raise KeyError(f"expected one row for {match}, got {len(out)}")
    return out[0]


# ----------------------------------------------------------------------------- 07
def fig_naive_vs_aligned() -> None:
    old = SNAP["old_readme_claim_national"]
    naive = by(SNAP["Q2_naive_chicago_mri_vs_umr_modifier"], umr_modifier="")
    glob = by(SNAP["Q6_mri_paired_by_basis"], basis="global")
    read = by(SNAP["Q6_mri_paired_by_basis"], basis="read_fee")
    items = [
        ("Old README: no-modifier prices,\nall places of service (national)", old["bcbsil_over_umr"], None, BAD),
        ("Naive: BCBSIL no modifier vs\nUMR no modifier (Chicago)", naive["bcbsil_over_umr"], None, BAD),
        ("Aligned global: BCBSIL office (POS 11)\nvs UMR no modifier", glob["bcbsil_over_umr"],
         (glob["ratio_p25"], glob["ratio_p75"]), GOOD),
        ("Aligned read: BCBSIL hospital (POS 19/21/22)\nvs UMR modifier 26", read["bcbsil_over_umr"],
         (read["ratio_p25"], read["ratio_p75"]), GOOD),
    ]
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    for i, (label, v, iqr, c) in enumerate(items):
        y = len(items) - 1 - i
        ax.barh(y, v, color=c, height=0.55)
        if iqr:
            ax.errorbar(v, y, xerr=[[v - iqr[0]], [iqr[1] - v]], fmt="none", ecolor="black",
                        capsize=3, lw=1)
        ax.text(v + 0.03, y + 0.18, f"{v:.2f}×", va="center", fontweight="bold")
    ax.set_yticks(range(len(items)), [x[0] for x in items][::-1])
    ax.axvline(1, color="black", lw=0.8, ls="--")
    ax.set_xlabel("BCBSIL ÷ UMR, MRI brain (70553), professional; whisker = IQR of per-NPI ratios")
    ax.set_title("Same providers, same MRI: the answer flips once components are aligned",
                 loc="left", fontsize=10)
    ax.set_xlim(0, 2.1)
    save(fig, "07_mri_naive_vs_aligned.png")


# ----------------------------------------------------------------------------- 08
def fig_mri_by_setting() -> None:
    rows = SNAP["Q5_mri_by_setting"]
    settings = ["hospital", "office", "other"]
    series = [("BCBSIL, no modifier", "bcbsil", "", BCBS, None),
              ("UMR, no modifier (global)", "uhc", "", UMR, None),
              ("UMR, 26 (read)", "uhc", "26", UMR, "//"),
              ("UMR, TC (scan)", "uhc", "TC", UMR, "..")]
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    w = 0.2
    for j, (label, payer, mod, color, hatch) in enumerate(series):
        vals = [by(rows, payer_code=payer, modifier_set=mod, setting=s)["median_rate"] for s in settings]
        xs = [i + (j - 1.5) * w for i in range(len(settings))]
        bars = ax.bar(xs, vals, w, label=label, color=color if hatch is None else "white",
                      edgecolor=color, hatch=hatch, lw=1.2)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 12, f"${v:,.0f}", ha="center", fontsize=7)
    ax.set_xticks(range(len(settings)),
                  ["Hospital (POS 19/21/22)", "Office (POS 11)", "Other POS codes"])
    ax.set_ylabel("Median published rate ($), Chicago NPIs")
    ax.set_title("MRI brain: UMR encodes the component with a modifier, BCBSIL with the place of service",
                 loc="left", fontsize=10)
    ax.legend(frameon=False, ncol=2, fontsize=8)
    ax.set_ylim(0, 950)
    save(fig, "08_mri_component_by_setting.png")


# ----------------------------------------------------------------------------- 09
def fig_visit_lab_tiers() -> None:
    rows = SNAP["Q7_visit_lab_by_setting"]
    settings = ["office", "hospital", "other"]
    fig, axes = plt.subplots(1, 2, figsize=(9.6, 3.4))
    for ax, code, title in [(axes[0], "99213", "Office visit (99213)"),
                            (axes[1], "80053", "Metabolic panel (80053)")]:
        for j, (payer, color, name) in enumerate([("bcbsil", BCBS, "BCBSIL"), ("uhc", UMR, "UMR")]):
            sel = [by(rows, billing_code=code, payer_code=payer, modifier_set="", setting=s) for s in settings]
            xs = [i + (j - 0.5) * 0.4 for i in range(len(settings))]
            bars = ax.bar(xs, [r["median_rate"] for r in sel], 0.4, color=color, label=name)
            for b, r in zip(bars, sel):
                small = r["npis"] < 30
                ax.text(b.get_x() + b.get_width() / 2, r["median_rate"] * 1.02,
                        f"${r['median_rate']:.2f}", ha="center", fontsize=7,
                        color=BAD if small else "black", fontweight="bold" if small else None)
                ax.text(b.get_x() + b.get_width() / 2, r["median_rate"] * 0.5,
                        f"n={r['npis']:,}", ha="center", va="center", rotation=90, fontsize=6.5,
                        color="white", fontweight="bold")
        ax.set_xticks(range(len(settings)), ["Office", "Hospital", "Other"])
        ax.set_title(title, loc="left", fontsize=9.5)
        ax.margins(y=0.25)
    axes[0].set_ylabel("Median published rate ($), Chicago")
    axes[0].legend(frameon=False, fontsize=8)
    fig.suptitle("Both insurers pay an office price and a lower facility price; UMR's lab prices sit "
                 "almost entirely in 'other' (CSTM-00)", x=0.01, ha="left", fontsize=9.5)
    save(fig, "09_visit_lab_price_tiers.png")


# ----------------------------------------------------------------------------- 10
def fig_provider_type() -> None:
    rows = SNAP["Q4_mri_by_provider_type"]
    cats = [("individual", "radiologist"), ("individual", "other"), ("organization", "radiologist"),
            ("organization", "imaging_center"), ("organization", "other")]
    labels = ["Indiv.\nradiologist", "Indiv.\nother", "Org.\nradiology", "Org.\nimaging ctr", "Org.\nother"]
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    for j, (payer, mod, color, name) in enumerate([("bcbsil", "", BCBS, "BCBSIL, no modifier"),
                                                   ("uhc", "", UMR, "UMR, no modifier (global)"),
                                                   ("uhc", "26", "#f4a3ae", "UMR, 26 (read)")]):
        sel = [by(rows, payer_code=payer, modifier_set=mod, entity_type=e, provider_type=t) for e, t in cats]
        xs = [i + (j - 1) * 0.27 for i in range(len(cats))]
        ax.bar(xs, [r["median_rate"] for r in sel], 0.27, color=color, label=name)
    ax.set_xticks(range(len(cats)), labels)
    ax.set_ylabel("Median rate ($), Chicago")
    ax.set_title("Dead end: BCBSIL's price does not follow provider type (one contract price per\n"
                 "group), so the NPPES type cannot tell which component it is", loc="left", fontsize=9)
    ax.legend(frameon=False, fontsize=8)
    save(fig, "10_mri_provider_type_dead_end.png")


# ----------------------------------------------------------------------------- 11
LABEL = {"70553": "MRI brain", "73721": "MRI knee", "45378": "Colonoscopy", "99213": "Office visit",
         "80053": "Metabolic panel"}
COMP = {"global": "global", "professional_component": "read"}


def fig_final_cross_payer() -> None:
    rows = [r for r in SNAP["Q12_cross_payer_test_build"] if not r["small_sample"]]
    removed = SNAP["Q10_serve_other_pairs_before_fix"]["rows"]
    small = [r for r in SNAP["Q12_cross_payer_test_build"] if r["small_sample"]]
    order = ["70553", "73721", "45378", "99213"]
    rows.sort(key=lambda r: (order.index(r["billing_code"]), r["setting"] != "office"))
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(8.6, 3.8), gridspec_kw={"width_ratios": [2.3, 1]})
    for i, r in enumerate(rows):
        y = len(rows) - 1 - i
        ax.plot([r["a_over_b"]], [y], marker="o", mfc="white", mec=GREY, ms=6)
        ax.plot([r["median_of_ratios"]], [y], marker="o", color=GOOD, ms=7)
        ax.text(2.02, y, f"{r2(r['median_of_ratios']):.2f}×  ·  BCBSIL cheaper at "
                         f"{r['share_a_cheaper'] * 100:.0f}%  ·  {r['shared_npis']:,} NPIs",
                va="center", fontsize=7)
    ax.set_yticks(range(len(rows)),
                  [f"{LABEL[r['billing_code']]} · {COMP[r['price_component']]} · {r['setting']}"
                   for r in rows][::-1])
    ax.axvline(1, color="black", lw=0.8, ls="--")
    ax.set_xlim(0.6, 2.0)
    ax.set_xlabel("BCBSIL ÷ UMR at the same Chicago NPI (● median of ratios, ○ ratio of medians)")
    ax.set_title("After the fix: like for like, BCBSIL pays more for every comparable service",
                 loc="left", fontsize=9.5)
    # removed pairs
    lab = ([f"{LABEL[r['billing_code']]} · other\n({r['shared_npis']:,} NPIs)" for r in removed]
           + [f"{LABEL[r['billing_code']]} · {r['setting']}\n({r['shared_npis']} NPIs)" for r in small])
    vals = [r["median_of_ratios"] for r in removed] + [r["median_of_ratios"] for r in small]
    cols = [BAD] * len(removed) + [GREY] * len(small)
    ax2.barh(range(len(vals))[::-1], vals, color=cols, height=0.55)
    for y, v in zip(range(len(vals))[::-1], vals):
        ax2.text(v + 0.02, y, f"{r2(v):.2f}×", va="center", fontsize=7)
    ax2.set_yticks(range(len(vals))[::-1], lab, fontsize=7)
    ax2.axvline(1, color="black", lw=0.8, ls="--")
    ax2.set_xlim(0, 1.6)
    ax2.set_title("Removed / flagged", loc="left", fontsize=9)
    ax2.text(0, -1.25, "red = setting 'other' (no longer paired)\ngrey = small_sample (< 30 NPIs)",
             fontsize=6.5, transform=ax2.get_yaxis_transform())
    save(fig, "11_cross_payer_after_fix.png")


# ----------------------------------------------------------------------------- checks
def r2(x: float) -> float:
    """Round half up to 2 decimals, as the numbers are quoted (1.345 -> 1.35)."""
    from decimal import ROUND_HALF_UP, Decimal
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def check() -> None:
    """Numbers quoted in docs/anomalies_log.md, re-derived from the snapshot."""
    s = SNAP
    q2 = {r["umr_modifier"]: r for r in s["Q2_naive_chicago_mri_vs_umr_modifier"]}
    assert r2(q2[""]["bcbsil_over_umr"]) == 0.38
    assert r2(q2["26"]["bcbsil_over_umr"]) == 1.39
    q3 = s["Q3_nearest_component_per_npi"]
    share26 = q3[0]["npis"] / (q3[0]["npis"] + q3[1]["npis"])
    assert r2(share26) == 0.84, share26
    q5 = s["Q5_mri_by_setting"]
    assert by(q5, payer_code="bcbsil", modifier_set="", setting="office")["median_rate"] == 810.08
    assert by(q5, payer_code="bcbsil", modifier_set="", setting="hospital")["median_rate"] == 174.74
    assert len({r["median_rate"] for r in q5 if r["payer_code"] == "uhc" and r["modifier_set"] == ""}) == 1
    q12 = {(r["billing_code"], r["price_component"], r["setting"]): r for r in s["Q12_cross_payer_test_build"]}
    expect = {("70553", "global", "office"): 1.32, ("70553", "professional_component", "facility"): 1.35,
              ("73721", "global", "office"): 1.38, ("73721", "professional_component", "facility"): 1.93,
              ("45378", "global", "office"): 1.31, ("45378", "global", "facility"): 1.16,
              ("99213", "global", "office"): 1.28, ("99213", "global", "facility"): 1.14}
    for k, v in expect.items():
        assert r2(q12[k]["median_of_ratios"]) == v, (k, q12[k]["median_of_ratios"])
        assert not q12[k]["small_sample"]
    assert all(r["small_sample"] for r in s["Q12_cross_payer_test_build"] if r["billing_code"] == "80053")
    assert not any(r["setting"] == "other" for r in s["Q12_cross_payer_test_build"])
    q11 = {r["pos_code"]: r["median_rate"] for r in s["Q11_bcbsil_mri_facility_pos"]}
    assert q11["19"] == q11["22"] == q11["23"] == q11["24"]
    fails = [c for c in s["Q14_verify_checks"] if c["result"] == "FAIL"]
    assert not fails, fails
    print("all quoted numbers match the snapshot; verify_serve: "
          f"{sum(c['result'] == 'PASS' for c in s['Q14_verify_checks'])} PASS, 0 FAIL")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only verify the quoted numbers")
    args = ap.parse_args()
    check()
    if args.check:
        return
    fig_naive_vs_aligned()
    fig_mri_by_setting()
    fig_visit_lab_tiers()
    fig_provider_type()
    fig_final_cross_payer()


if __name__ == "__main__":
    main()
