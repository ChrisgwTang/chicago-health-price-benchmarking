"""Altair charts for the Streamlit app: one white-and-blue theme, one function per chart.

Every function takes plain DataFrames (rows from serving.queries) and returns an Altair
chart, so charts can be previewed or tested without Streamlit or Snowflake.
"""
from __future__ import annotations

import altair as alt
import pandas as pd

NAVY, BLUE, MID, SKY, LIGHT = "#0B2545", "#1F5FBF", "#4A86D9", "#7FB0EA", "#B7D3F5"
PALE, BORDER, MUTED, GRID = "#EAF2FC", "#D9E3F0", "#5B6B82", "#EEF3FA"
BLUES = [NAVY, BLUE, MID, SKY, LIGHT]
PAYER_COLORS = {"bcbsil": BLUE, "uhc": SKY}
FONT = "Inter, 'Source Sans Pro', 'Helvetica Neue', Arial, sans-serif"

SHORT_SERVICE = {"70553": "MRI brain", "73721": "MRI knee", "45378": "Colonoscopy",
                 "80053": "Metabolic panel", "99213": "Office visit"}
SHORT_COMPONENT = {"global": "Whole service", "professional_component": "Read only",
                   "technical_component": "Scan only", "facility_fee": "Facility fee"}
SHORT_SETTING = {"office": "Office", "facility": "Hospital", "independent_lab": "Lab",
                 "other": "Other"}


@alt.theme.register("hp_blue", enable=True)
def hp_blue() -> alt.theme.ThemeConfig:
    return {
        "config": {
            "font": FONT,
            "background": "transparent",
            "view": {"stroke": None},
            "axis": {"labelColor": MUTED, "titleColor": MUTED, "labelFontSize": 12,
                     "titleFontSize": 12, "titleFontWeight": 500, "domainColor": BORDER,
                     "tickColor": BORDER, "gridColor": GRID, "grid": False, "labelPadding": 6},
            "axisY": {"grid": False, "domain": False, "ticks": False},
            "legend": {"orient": "top", "labelColor": MUTED, "titleColor": MUTED,
                       "labelFontSize": 12, "titleFontSize": 12, "symbolType": "circle"},
            "header": {"labelColor": NAVY, "labelFontSize": 13, "labelFontWeight": 600,
                       "titleFontSize": 0},
            "range": {"category": BLUES},
            "text": {"color": NAVY, "fontSize": 12},
            "title": {"color": NAVY, "fontSize": 14, "fontWeight": 600, "anchor": "start"},
        }
    }


def _label(row) -> str:
    return (f"{SHORT_SERVICE.get(row['billing_code'], row['billing_code'])} · "
            f"{SHORT_COMPONENT.get(row['price_component'], row['price_component']).lower()} · "
            f"{SHORT_SETTING.get(row['setting'], row['setting']).lower()}")


def with_labels(pairs: pd.DataFrame) -> pd.DataFrame:
    out = pairs.copy()
    out["label"] = out.apply(_label, axis=1)
    out["service"] = out["billing_code"].map(SHORT_SERVICE).fillna(out["billing_code"])
    return out


# --------------------------------------------------------------------------- overview
PLAIN_PART = {"global": "whole service", "professional_component": "radiologist's read",
              "technical_component": "scan only", "facility_fee": "facility fee"}


def plain_label(row) -> str:
    """'MRI knee: radiologist's read, hospital' style label for one comparison."""
    return (f"{SHORT_SERVICE.get(row['billing_code'], row['billing_code'])}: "
            f"{PLAIN_PART.get(row['price_component'], row['price_component'])}, "
            f"{SHORT_SETTING.get(row['setting'], row['setting']).lower()}")


def premium_bars(pairs: pd.DataFrame, a: str, b: str) -> alt.Chart:
    """How much more (or less) insurer a pays than b for the same provider, in percent.

    One bar per like-for-like comparison, from 0 % (= same price) to the median per-provider
    difference; the number of shared providers is printed next to each bar.
    """
    d = pairs.copy()
    d["label"] = d.apply(plain_label, axis=1)
    d["pct"] = d["median_of_ratios"].astype(float) - 1
    d["txt"] = d["pct"].map(lambda v: f"{v:+.0%}")
    d["n"] = d["shared_npis"].map(lambda v: f"{int(v):,} providers")
    d["sign"] = d["pct"].map(lambda v: "more" if v >= 0 else "less")
    hi = max(0.25, float(d["pct"].max())) * 1.32
    lo = min(0.0, float(d["pct"].min())) * 1.32
    order = d.sort_values("pct", ascending=False)["label"].tolist()
    y = alt.Y("label:N", sort=order, title=None,
              axis=alt.Axis(labelLimit=300, labelColor=NAVY, labelFontSize=13, labelPadding=10))
    x = alt.X("pct:Q", title=None, scale=alt.Scale(domain=[lo, hi], nice=False),
              axis=alt.Axis(format="+.0%", tickCount=5, grid=True, gridColor=GRID))
    base = alt.Chart(d).encode(y=y)
    bars = base.mark_bar(height=22, cornerRadiusEnd=6).encode(
        x=x, x2=alt.datum(0),
        color=alt.Color("sign:N", legend=None,
                        scale=alt.Scale(domain=["more", "less"], range=[BLUE, SKY])),
        tooltip=[alt.Tooltip("label:N", title="comparison"),
                 alt.Tooltip("txt:N", title=f"{a} vs {b}"),
                 alt.Tooltip("median_of_ratios:Q", format=".2f", title="ratio"),
                 alt.Tooltip("shared_npis:Q", format=",", title="shared providers"),
                 alt.Tooltip("median_a:Q", format="$,.2f", title=f"{a} median"),
                 alt.Tooltip("median_b:Q", format="$,.2f", title=f"{b} median")])
    value = base.mark_text(align="left", dx=8, fontSize=15, fontWeight=700, color=NAVY).encode(
        x="pct:Q", text="txt:N")
    count = base.mark_text(align="left", dx=62, fontSize=11.5, color=MUTED).encode(
        x="pct:Q", text="n:N")
    zero = alt.Chart(pd.DataFrame({"x": [0.0]})).mark_rule(color=NAVY, strokeWidth=1.5).encode(
        x=alt.X("x:Q", scale=alt.Scale(domain=[lo, hi], nice=False)))
    return (bars + zero + value + count).properties(height=40 * len(d) + 30)


def cheaper_share(pairs: pd.DataFrame, a: str, b: str) -> alt.Chart:
    """100 % bars: share of shared providers where each insurer is cheaper."""
    df = with_labels(pairs)
    long = pd.concat([
        df.assign(who=f"{a} cheaper", share=df["share_a_cheaper"], order=1),
        df.assign(who="same price", share=df.get("share_same_price", 0), order=2),
        df.assign(who=f"{b} cheaper", share=df["share_b_cheaper"], order=3),
    ])
    long["pct"] = (long["share"].astype(float) * 100).round(0)
    order = df.sort_values("median_of_ratios", ascending=False)["label"].tolist()
    color = alt.Color("who:N", title=None, sort=[f"{a} cheaper", "same price", f"{b} cheaper"],
                      scale=alt.Scale(domain=[f"{a} cheaper", "same price", f"{b} cheaper"],
                                      range=[BLUE, "#E6EAF0", LIGHT]))
    bars = alt.Chart(long).mark_bar(height=18, cornerRadius=4).encode(
        y=alt.Y("label:N", sort=order, title=None, axis=alt.Axis(labels=False)),
        x=alt.X("share:Q", stack="normalize", title="share of shared providers",
                axis=alt.Axis(format="%", tickCount=5)),
        color=color, order="order:Q",
        tooltip=["label:N", "who:N", alt.Tooltip("share:Q", format=".0%")])
    return bars.properties(height=40 * len(df) + 30)


def service_ladders(bench: pd.DataFrame) -> alt.Chart:
    """Small multiples: median price by plan for each service, its own dollar scale."""
    df = bench.copy()
    df["service"] = df["billing_code"].map(SHORT_SERVICE)
    df["plan"] = df["network_name"].fillna(df["plan_name"])
    df["txt"] = df["median"].map(lambda v: f"${v:,.0f}" if v >= 20 else f"${v:,.2f}")
    base = alt.Chart().encode(
        y=alt.Y("plan:N", title=None, sort="-x", axis=alt.Axis(labelLimit=120, labelColor=NAVY)),
        x=alt.X("median:Q", title=None, axis=None))
    bars = base.mark_bar(height=16, cornerRadiusEnd=5).encode(
        color=alt.Color("payer_code:N", title=None,
                        scale=alt.Scale(domain=list(PAYER_COLORS), range=list(PAYER_COLORS.values())),
                        legend=alt.Legend(labelExpr="datum.label == 'bcbsil' ? 'BCBSIL' : 'UHC / UMR'")),
        tooltip=["service:N", "plan_name:N", alt.Tooltip("median:Q", format="$,.2f"),
                 alt.Tooltip("provider_groups:Q", format=",")])
    text = base.mark_text(align="left", dx=5, fontSize=11.5, fontWeight=600, color=NAVY).encode(text="txt:N")
    return alt.layer(bars, text, data=df).properties(width=190, height=alt.Step(26)).facet(
        facet=alt.Facet("service:N", title=None, sort=list(SHORT_SERVICE.values())), columns=3,
        spacing={"row": 18, "column": 28}).resolve_scale(x="independent", y="independent")


# --------------------------------------------------------------------------- employer
def price_ranges(df: pd.DataFrame, mine: str) -> alt.Chart:
    """p10-p90 and p25-p75 bands with a median dot per plan; my plan in navy."""
    d = df.assign(mine=df["plan_name"] == mine,
                  plan=df["network_name"].fillna(df["plan_name"]),
                  txt=df["median"].map("${:,.0f}".format))
    y = alt.Y("plan:N", sort=alt.EncodingSortField("median"), title=None,
              axis=alt.Axis(labelLimit=280, labelColor=NAVY, labelFontSize=12.5))
    base = alt.Chart(d).encode(y=y)
    outer = base.mark_bar(height=26, cornerRadius=13, color=PALE).encode(
        x=alt.X("p10:Q", title="published rate ($), p10 to p90", axis=alt.Axis(format="$,.0f")),
        x2="p90:Q")
    inner = base.mark_bar(height=26, cornerRadius=13).encode(
        x="p25:Q", x2="p75:Q",
        color=alt.condition(alt.datum.mine, alt.value(BLUE), alt.value(LIGHT)))
    dot = base.mark_circle(size=230, opacity=1, stroke="white", strokeWidth=3).encode(
        x="median:Q", color=alt.condition(alt.datum.mine, alt.value(NAVY), alt.value(MID)),
        tooltip=["plan_name:N", "payer_name:N", alt.Tooltip("p10:Q", format="$,.2f"),
                 alt.Tooltip("p25:Q", format="$,.2f"), alt.Tooltip("median:Q", format="$,.2f"),
                 alt.Tooltip("p75:Q", format="$,.2f"), alt.Tooltip("p90:Q", format="$,.2f"),
                 alt.Tooltip("provider_groups:Q", format=",")])
    text = base.mark_text(dy=-22, fontWeight=600, fontSize=12, color=NAVY).encode(x="median:Q", text="txt:N")
    return (outer + inner + dot + text).properties(height=max(150, 70 * len(d)))


def combo_dumbbell(cmp_all: pd.DataFrame, a: str, b: str) -> alt.Chart:
    """For one service: each insurer's median over the shared providers, for every price
    component x setting that can be paired (largest UHC plan pair), with the ratio."""
    d = (cmp_all.sort_values("shared_npis", ascending=False)
                .drop_duplicates(["price_component", "setting"]).copy())
    d["combo"] = (d["price_component"].map(SHORT_COMPONENT) + " · "
                  + d["setting"].map(SHORT_SETTING).str.lower())
    d["txt"] = d["median_of_ratios"].map("{:.2f}×".format)
    d["right"] = d[["median_a", "median_b"]].max(axis=1)
    long = pd.concat([d.assign(who=a, price=d["median_a"]), d.assign(who=b, price=d["median_b"])])
    y = alt.Y("combo:N", title=None, sort=alt.EncodingSortField("right", order="descending"),
              axis=alt.Axis(labelColor=NAVY, labelFontSize=12.5, labelLimit=220))
    line = alt.Chart(d).mark_rule(strokeWidth=6, color=PALE).encode(y=y, x="median_a:Q", x2="median_b:Q")
    pts = alt.Chart(long).mark_circle(size=300, opacity=1, stroke="white", strokeWidth=2).encode(
        y=y, x=alt.X("price:Q", title="median over shared providers", axis=alt.Axis(format="$,.0f")),
        color=alt.Color("who:N", title=None, scale=alt.Scale(domain=[a, b], range=[BLUE, SKY])),
        tooltip=["combo:N", "who:N", alt.Tooltip("price:Q", format="$,.2f"),
                 alt.Tooltip("shared_npis:Q", format=",", title="shared providers")])
    txt = alt.Chart(d).mark_text(align="left", dx=16, fontWeight=700, fontSize=13, color=NAVY).encode(
        y=y, x="right:Q", text="txt:N")
    return (line + pts + txt).properties(height=max(110, 62 * len(d)))


def dumbbell(cmp: pd.DataFrame, a: str, b: str) -> alt.Chart:
    """Each insurer's median over the shared providers, joined by a line, per UHC plan."""
    d = cmp.copy()
    d["pair"] = d["plan_b_name"]
    long = pd.concat([d.assign(who=a, price=d["median_a"]), d.assign(who=b, price=d["median_b"])])
    y = alt.Y("pair:N", title=None, axis=alt.Axis(labelColor=NAVY, labelLimit=200))
    line = alt.Chart(d).mark_rule(strokeWidth=5, color=PALE).encode(y=y, x="median_a:Q", x2="median_b:Q")
    pts = alt.Chart(long).mark_circle(size=260, opacity=1, stroke="white", strokeWidth=2).encode(
        y=y, x=alt.X("price:Q", title="median over shared providers", axis=alt.Axis(format="$,.0f"),
                     scale=alt.Scale(zero=False, padding=20)),
        color=alt.Color("who:N", title=None, scale=alt.Scale(domain=[a, b], range=[BLUE, SKY])),
        tooltip=["pair:N", "who:N", alt.Tooltip("price:Q", format="$,.2f")])
    return (line + pts).properties(height=max(90, 55 * len(d)))


# --------------------------------------------------------------------------- employee
def provider_bars(df: pd.DataFrame, chicago_median: float | None, highest: bool = False,
                  top: int = 8) -> alt.Chart:
    """Horizontal bars, one per provider (its lowest, or highest, price across plans and
    settings), shaded by distance from the Chicago median."""
    d = (df.sort_values("rate", ascending=not highest)
           .drop_duplicates("npi").head(top).copy())
    d["who"] = d["provider_name"].fillna("NPI " + d["npi"].astype(str)).str.slice(0, 34)
    d["who"] = d["who"] + " · " + d["practice_zip"].astype(str)
    d["txt"] = d["rate"].map("${:,.0f}".format)
    sort = "-x" if highest else "x"
    base = alt.Chart(d).encode(y=alt.Y("who:N", sort=sort, title=None,
                                       axis=alt.Axis(labelLimit=260, labelColor=NAVY)))
    bars = base.mark_bar(height=18, cornerRadiusEnd=6).encode(
        x=alt.X("rate:Q", title="published rate ($)", axis=alt.Axis(format="$,.0f"), stack=None),
        color=alt.Color("pct_vs_chicago_median:Q", legend=None,
                        scale=alt.Scale(domain=[-0.5, 0, 0.5], range=[NAVY, MID, SKY], clamp=True)),
        tooltip=["provider_name:N", "practice_zip:N", "plan_name:N", "setting:N",
                 alt.Tooltip("rate:Q", format="$,.2f"),
                 alt.Tooltip("pct_vs_chicago_median:Q", format="+.0%", title="vs Chicago median")])
    text = base.mark_text(align="left", dx=5, fontWeight=600, fontSize=11.5, color=NAVY).encode(
        x="rate:Q", text="txt:N")
    layers = [bars, text]
    if chicago_median:
        m = alt.Chart(pd.DataFrame({"x": [chicago_median], "t": [f"Chicago median ${chicago_median:,.0f}"]}))
        layers += [m.mark_rule(color=NAVY, strokeDash=[4, 4]).encode(x="x:Q"),
                   m.mark_text(align="left", dx=4, dy=-6, color=MUTED, fontSize=11).encode(
                       x="x:Q", y=alt.value(0), text="t:N")]
    return alt.layer(*layers).properties(height=30 * len(d) + 20)


def vs_median_strip(df: pd.DataFrame) -> alt.Chart:
    """Where each provider sits against the Chicago median (left = cheaper)."""
    d = df.dropna(subset=["pct_vs_chicago_median"]).copy()
    d["jitter"] = (pd.Series(range(len(d))) % 7).values
    zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color=NAVY, strokeDash=[4, 4]).encode(x="x:Q")
    pts = alt.Chart(d).mark_circle(size=90, opacity=0.85).encode(
        x=alt.X("pct_vs_chicago_median:Q", title="vs Chicago median (left = cheaper)",
                axis=alt.Axis(format="+.0%")),
        y=alt.Y("jitter:Q", axis=None, title=None),
        color=alt.Color("pct_vs_chicago_median:Q", legend=None,
                        scale=alt.Scale(domain=[-0.5, 0, 0.5], range=[NAVY, MID, SKY], clamp=True)),
        tooltip=["provider_name:N", alt.Tooltip("rate:Q", format="$,.2f"),
                 alt.Tooltip("pct_vs_chicago_median:Q", format="+.0%")])
    return (zero + pts).properties(height=110)


# --------------------------------------------------------------------------- coverage
def donut(share: float, label: str) -> alt.Chart:
    d = pd.DataFrame({"part": [label, "rest"], "v": [share, max(0.0, 1 - share)]})
    ring = alt.Chart(d).mark_arc(innerRadius=58, outerRadius=78, cornerRadius=6).encode(
        theta="v:Q", color=alt.Color("part:N", legend=None,
                                     scale=alt.Scale(domain=[label, "rest"], range=[BLUE, PALE])))
    txt = alt.Chart(pd.DataFrame({"t": [f"{share * 100:.1f}%"]})).mark_text(
        fontSize=24, fontWeight=700, color=NAVY).encode(text="t:N")
    return (ring + txt).properties(width=180, height=180)


def coverage_funnel(steps: list[tuple[str, float]]) -> alt.Chart:
    d = pd.DataFrame(steps, columns=["step", "rows"])
    d["txt"] = d["rows"].map(lambda v: f"{v / 1e6:,.1f} M" if v >= 1e6 else f"{v:,.0f}")
    d["order"] = range(len(d))
    base = alt.Chart(d).encode(y=alt.Y("step:N", sort=alt.EncodingSortField("order"), title=None,
                                       axis=alt.Axis(labelColor=NAVY, labelFontSize=12.5, labelLimit=260)))
    bars = base.mark_bar(height=26, cornerRadiusEnd=8).encode(
        x=alt.X("rows:Q", axis=None, title=None),
        color=alt.Color("order:O", legend=None, scale=alt.Scale(range=[NAVY, BLUE, MID, SKY, LIGHT])))
    text = base.mark_text(align="left", dx=6, fontWeight=600, fontSize=12.5, color=NAVY).encode(
        x="rows:Q", text="txt:N")
    return (bars + text).properties(height=44 * len(d))


def plan_composition(rows: pd.DataFrame) -> alt.Chart:
    """Latest release of each plan: what share of its rows feeds the benchmarks."""
    d = rows.copy()
    if "is_latest_release" in d:
        d = d[d["is_latest_release"].fillna(False).astype(bool)]
    parts = []
    for _, r in d.iterrows():
        total = float(r["fact_rows"] or 0)
        bench = float(r.get("benchmark_rows") or 0)
        unres = float(r.get("unresolved_component_rows") or 0)
        rest = max(0.0, total - bench - unres)
        plan = r.get("network_name") or r["plan_name"]
        parts += [(plan, "used in benchmarks", bench, 1), (plan, "imaging part unknown", unres, 2),
                  (plan, "other (modifiers, non-dollar)", rest, 3)]
    long = pd.DataFrame(parts, columns=["plan", "part", "rows", "order"])
    return alt.Chart(long).mark_bar(height=22, cornerRadius=4).encode(
        y=alt.Y("plan:N", title=None, axis=alt.Axis(labelColor=NAVY)),
        x=alt.X("rows:Q", stack="normalize", title=None, axis=alt.Axis(format="%")),
        color=alt.Color("part:N", title=None,
                        scale=alt.Scale(domain=["used in benchmarks", "imaging part unknown",
                                                "other (modifiers, non-dollar)"],
                                        range=[BLUE, SKY, "#E6EAF0"])),
        order="order:Q",
        tooltip=["plan:N", "part:N", alt.Tooltip("rows:Q", format=",")]).properties(
        height=alt.Step(40))
