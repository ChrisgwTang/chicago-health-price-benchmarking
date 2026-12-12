"""Final versions of the two week-8 EDA figures used in README §8.1 and §8.2, rebuilt from the
final evidence files instead of the week-8 pilot numbers:

  eda/figures/12_volume_funnel.png      (replaces 01_size_funnel: the 6 TB was the planned
                                          selection; this uses what was actually processed)
  eda/figures/13_dispersion_chicago.png (replaces 03_rate_dispersion: Chicago providers, like
                                          for like -- whole service at the office -- per plan)

Inputs (all in docs/evidence/, see docs/evidence/README.md):
  tally_silver.csv, compressed_bytes.tsv, service_benchmark_chicago_national.csv

    python eda/final_figures.py        # writes the two PNGs and prints the §8.2 table
"""
from __future__ import annotations

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
EV = REPO / "docs" / "evidence"
FIG = REPO / "eda" / "figures"
plt.rcParams.update({"figure.dpi": 150, "font.size": 9, "axes.spines.top": False,
                     "axes.spines.right": False})

UMR_CHOICE_PLUS_PUBLISHED_TB = 10.96   # README §2: 727 UMR Choice Plus files, Dec-2026 inventory
CP8_COMPRESSED = 9_378_765_784         # README §7: Choice-Plus_8 (Nov) bytes, sha256-checked
CP8_DECODED = 187_216_781_327          # silver/uhc/cp8/summary.json bytes_read_decoded
CP8_KEPT_CSV = 73e6                    # rates.csv for the 5 codes (README §8.1)
NOV_FILES_WITHOUT_SOURCE_JSON = {"uhc/childrens_mn", "uhc/hca_richmond"}   # estimated, README §7


def volumes() -> dict[str, float]:
    tally = list(csv.DictReader(open(EV / "tally_silver.csv")))
    decoded = sum(float(r["decoded_gb"]) for r in tally if r["status"] == "complete") * 1e9
    rows = sum(int(r["rows_kept"] or 0) for r in tally if r["status"] == "complete")
    measured, missing = 0.0, []
    for line in open(EV / "compressed_bytes.tsv"):
        folder, value = line.rstrip("\n").split("\t")
        if value == "MISSING":
            missing.append(folder)
        else:
            measured += float(value)
    ratio = 19.8                                         # measured decoded : compressed
    extra = sum(CP8_COMPRESSED if f == "uhc/cp8" else 295.4e9 / ratio for f in missing)
    return {"files": len(tally), "rows": rows, "decoded": decoded,
            "compressed": measured + extra, "estimated_files": len(missing)}


def fig_volume() -> None:
    v = volumes()
    fig, (a, b) = plt.subplots(1, 2, figsize=(9.6, 3.0), gridspec_kw={"width_ratios": [1.15, 1]})
    bars = [(f"{UMR_CHOICE_PLUS_PUBLISHED_TB:.2f} TB  UMR Choice Plus files published\n(727 files, compressed)",
             UMR_CHOICE_PLUS_PUBLISHED_TB * 1e12, "#9aa5b1"),
            (f"{v['compressed'] / 1e12:.2f} TB  downloaded: {v['files']} files\n(37 UMR + 11 BCBSIL)",
             v["compressed"], "#2e86ab"),
            (f"{v['decoded'] / 1e12:.1f} TB  same files decoded,\nstreamed and parsed", v["decoded"], "#1f4e79")]
    for i, (label, val, c) in enumerate(bars):
        a.barh(len(bars) - 1 - i, val, color=c, height=0.6)
    a.set_yticks(range(len(bars)), [x[0] for x in bars][::-1], fontsize=8)
    a.set_xscale("log"); a.set_xlim(1e11, 3e13)
    a.set_xlabel("bytes (log scale)")
    a.set_title(f"All files: {v['rows'] / 1e6:.1f} M rate rows kept", loc="left", fontsize=10)
    one = [("9.38 GB  one file, compressed", CP8_COMPRESSED, "#2e86ab"),
           ("187 GB  decoded (18,008 codes scanned)", CP8_DECODED, "#1f4e79"),
           ("73 MB  kept: 5 codes, 489,566 rows", CP8_KEPT_CSV, "#2a9d8f")]
    for i, (label, val, c) in enumerate(one):
        b.barh(len(one) - 1 - i, val, color=c, height=0.6)
    b.set_yticks(range(len(one)), [x[0] for x in one][::-1], fontsize=8)
    b.set_xscale("log"); b.set_xlim(1e7, 1e12)
    b.set_xlabel("bytes (log scale)")
    b.set_title("One file (Choice-Plus_8, Nov 2026)", loc="left", fontsize=10)
    fig.suptitle("Volume is not information: 10.7 TB parsed to keep 5 billing codes", x=0.01,
                 ha="left", fontsize=11, fontweight="bold")
    note = (f"Compressed total: {v['estimated_files']} Nov files landed before byte logging; "
            "Choice-Plus_8 measured, two estimated at 19.8 : 1 (README §7).")
    fig.text(0.01, -0.04, note, fontsize=7, color="#555555")
    fig.tight_layout()
    fig.savefig(FIG / "12_volume_funnel.png", bbox_inches="tight")
    plt.close(fig)
    print(f"wrote eda/figures/12_volume_funnel.png  ({v})")


SERVICES = [("70553", "MRI brain"), ("73721", "MRI knee"), ("45378", "Colonoscopy"),
            ("99213", "Office visit"), ("80053", "Metabolic panel")]
PLANS = [("Choice-Plus_8", "Choice Plus 8", "#2e86ab"), ("UHC-CHOICE-PLUS_P4", "Choice Plus", "#7fb3d5"),
         ("PPO-Participating-Provider-Options", "BCBSIL PPO", "#d1495b")]
MIN_GROUPS = 30


def benchmark() -> dict[tuple[str, str], dict]:
    rows = csv.DictReader(open(EV / "service_benchmark_chicago_national.csv"))
    out = {}
    for r in rows:
        if r["GEOGRAPHY"] == "chicago" and r["PRICE_COMPONENT"] == "global" and r["SETTING"] == "office":
            out[(r["BILLING_CODE"], r["PLAN_NAME"])] = {k: float(r[k]) for k in ("P10", "MEDIAN", "P90")} | {
                "groups": int(r["PROVIDER_GROUPS"])}
    return out


def fig_dispersion() -> None:
    data = benchmark()
    fig, ax = plt.subplots(figsize=(8.6, 4.0))
    y, ticks = 0, []
    for code, name in SERVICES[::-1]:
        for k, (plan, label, color) in enumerate(PLANS[::-1]):
            d = data.get((code, plan))
            pos = y + k * 0.28
            if d and d["groups"] >= MIN_GROUPS:
                ax.plot([d["P10"], d["P90"]], [pos, pos], color=color, lw=5, solid_capstyle="round", alpha=.85)
                ax.plot(d["MEDIAN"], pos, "o", color="white", mec="black", ms=5)
                ax.text(d["P90"] * 1.06, pos, f"{d['P90'] / d['P10']:.1f}×", va="center", fontsize=7)
        ticks.append((y + 0.28, name))
        y += 1.2
    ax.set_xscale("log")
    ax.set_yticks([t for t, _ in ticks], [n for _, n in ticks])
    ax.set_xlabel("published rate, USD (log scale): line = p10 to p90 over provider groups, dot = median;"
                  " label = p90 ÷ p10")
    for plan, label, color in PLANS:
        ax.plot([], [], color=color, lw=5, label=label)
    ax.legend(frameon=False, fontsize=8, loc="lower right")
    ax.set_title("Same plan, same service: UMR prices vary 2.4–3.4× across providers; "
                 "BCBSIL PPO's mostly do not\n(Chicago provider groups, whole service at the office)",
                 loc="left", fontsize=10)
    fig.tight_layout()
    fig.savefig(FIG / "13_dispersion_chicago.png", bbox_inches="tight")
    plt.close(fig)
    print("wrote eda/figures/13_dispersion_chicago.png")


def table() -> None:
    data = benchmark()
    print("| Service | " + " | ".join(f"{label}: p10 · median · p90 (p90 ÷ p10)" for _, label, _ in PLANS) + " |")
    print("|---|" + "---|" * len(PLANS))
    for code, name in SERVICES:
        cells = []
        for plan, label, _ in PLANS:
            d = data.get((code, plan))
            if not d or d["groups"] < MIN_GROUPS:
                cells.append(f"– ({d['groups'] if d else 0} groups)")
            else:
                fmt = (lambda x: f"${x:,.2f}") if d["MEDIAN"] < 20 else (lambda x: f"${x:,.0f}")
                cells.append(f"{fmt(d['P10'])} · {fmt(d['MEDIAN'])} · {fmt(d['P90'])} "
                             f"(**{d['P90'] / d['P10']:.1f}×**)")
        print(f"| {name} ({code}) | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    fig_volume()
    fig_dispersion()
    table()
