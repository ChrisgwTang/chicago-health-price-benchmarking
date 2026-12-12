"""Streamlit app over the Snowflake SERVE layer (white-and-blue redesign).

Run from the repo root:  streamlit run app/app.py   (theme: .streamlit/config.toml)

Design: each page starts with the decision it supports and the answer, then the evidence
(after the "outcome first" approach of Sajjad Ahmadi's Power BI Design Files, MIT):
a header band, a strip of KPI cards, one main chart, and details tucked into expanders.

Pages
- Overview: the headline finding. BCBSIL vs UHC on the same Chicago providers, like for
  like (same price component and setting), for every comparable service.
- Employer benchmark: price distribution per plan for one service, "my plan vs the
  others", the same-provider insurer comparison, and "save this comparison" (Cloud SQL).
- Employee lookup: lowest and highest published prices at Chicago providers near a ZIP.
- Data coverage: how much of the loaded data supports a valid comparison.

Ask Claude panel (right-hand side, every page): plain-English questions answered by Claude,
whose only tools are the five read-only tools of our MCP server, called over MCP
(serving/mcp_chat.py). Needs ANTHROPIC_API_KEY; hide it with the toggle at the top.

Reads only HEALTH_PRICE.SERVE with the read-only role (warehouse/serve_role.sql).
"""
from __future__ import annotations

import html
import sys
from pathlib import Path
from statistics import median

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent
for _p in (REPO_ROOT, APP_DIR):            # serving/ and app/charts.py
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from serving import queries  # noqa: E402

import charts  # noqa: E402  (app/charts.py)
from serving.db import ServeDB  # noqa: E402

st.set_page_config(page_title="Chicago Health Price Benchmarking",
                   page_icon=":material/local_hospital:", layout="wide")

# --------------------------------------------------------------------------- palette
NAVY, BLUE, MID, LIGHT = "#0B2545", "#1F5FBF", "#4A86D9", "#9CC2F0"
PALE, BORDER, MUTED = "#EAF2FC", "#D9E3F0", "#5B6B82"
PAYER_COLOR = {"bcbsil": BLUE, "uhc": LIGHT}

MONEY = st.column_config.NumberColumn(format="$%.2f")
PCT = st.column_config.NumberColumn(format="%.1f%%")
SERVICE_CODES = list(queries.SERVICES)
SHORT_SERVICE = {"70553": "MRI brain", "73721": "MRI knee", "45378": "Colonoscopy",
                 "80053": "Metabolic panel", "99213": "Office visit"}
SHORT_COMPONENT = {"global": "whole service", "professional_component": "read only",
                   "technical_component": "scan only", "facility_fee": "facility fee"}
SHORT_SETTING = {"office": "office", "facility": "hospital", "independent_lab": "lab",
                 "other": "other"}
COMPONENT_LABEL = {"global": "Whole service (global)",
                   "professional_component": "Read only (professional component)",
                   "technical_component": "Scan only (technical component)",
                   "facility_fee": "Facility fee"}

HELP = {
    "service": "The outpatient service to price, by its CPT code: MRI brain (70553), MRI knee "
               "(73721), diagnostic colonoscopy (45378), comprehensive metabolic panel (80053) "
               "or an established-patient office visit (99213).",
    "claim": "Who sends the bill. Professional = the doctor's own bill (the exam, procedure or "
             "reading the scan). Institutional = the hospital or facility's bill (room, equipment, "
             "staff). A visit can produce both; they are never mixed. Almost all comparable "
             "prices in the files are professional.",
    "chicago": "On: only providers whose NPPES practice address is in Chicago (IL, ZIP "
               "60601-60699, plus 60707 / 60827 when the city is Chicago). Off: every provider "
               "the plan prices, nationwide.",
    "component": "What part of the service the price pays for. Whole service = everything "
                 "(for imaging: the scan and the radiologist's read). Read only = the "
                 "radiologist's interpretation. Scan only = equipment and staff. Facility fee = "
                 "the hospital's own bill. UHC labels these with modifiers 26 / TC, BCBSIL by "
                 "place of service, so only the same part is ever compared.",
    "setting": "Where the service is done. Office = POS 11; hospital / facility = POS 19, 21, "
               "22, 23, 24 (outpatient hospital, ER, surgery centre); lab = POS 81. Both "
               "insurers price office visits and procedures lower in a hospital, because the "
               "hospital bills the room separately.",
    "my_plan": "The plan you want to benchmark. It is highlighted in dark blue and compared "
               "with the median of the other loaded plans for the same service, claim type, "
               "price part and setting.",
    "zip": "First 3 to 5 digits of a Chicago ZIP code. 606 searches all of central Chicago; "
           "60611 searches only Streeterville / River North.",
    "plan": "Limit the search to one insurer plan, or keep all plans. With all plans, a "
            "provider can appear once per plan.",
    "save_name": "A label for this comparison in the Cloud SQL saved_comparison table.",
    "save_who": "Who is saving it; stored with the comparison for the audit trail.",
    "save": "Writes the service and the filters above to Cloud SQL (one row in "
            "saved_comparison). Nothing is written to Snowflake.",
    "show_chat": "Show or hide the Ask Claude panel on the right. Claude answers only through "
                 "the five read-only tools of our MCP server (the same ones Claude Desktop uses).",
    "chat_clear": "Start a new conversation; Claude forgets the earlier questions.",
    "chat_example": "Ask this example question.",
}

CSS = f"""
<style>
.block-container {{padding-top: 4.75rem; max-width: 1560px;}}
.hp-toolbar {{height: 0;}}
div[data-testid="stHorizontalBlock"]:has(.hp-toolbar) {{margin-bottom: -0.4rem;}}
div[data-testid="stHorizontalBlock"]:has(.hp-chat-anchor) {{align-items: flex-start;}}
div[data-testid="stColumn"]:has(.hp-chat-anchor) {{position: sticky; top: 5.25rem;
  align-self: flex-start;}}
.hp-chat-head {{display: flex; align-items: center; gap: 10px; margin: 0 0 0.2rem;}}
.hp-chat-icon {{width: 30px; height: 30px; border-radius: 8px; background: {BLUE}; color: #fff;
  display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 0.85rem;}}
.hp-chat-head p {{margin: 0;}}
.hp-chat-title {{font-weight: 600; color: {NAVY}; font-size: 1.02rem;}}
.hp-chat-sub {{font-size: 0.76rem; color: {MUTED};}}
div[data-testid="stChatMessage"] {{background: {PALE}; border-radius: 10px; padding: 0.55rem 0.7rem;}}
div[data-testid="stChatMessage"] p {{font-size: 0.9rem;}}
h1, h2, h3 {{color: {NAVY}; font-weight: 600; letter-spacing: -0.01em;}}
.hp-hero {{background: {PALE}; border: 1px solid {BORDER}; border-radius: 14px;
  padding: 1.1rem 1.4rem; margin-bottom: 1rem;}}
.hp-hero .eyebrow {{font-size: 0.78rem; color: {BLUE}; font-weight: 600;
  letter-spacing: 0.04em; margin: 0;}}
.hp-hero h1 {{font-size: 1.7rem; margin: 0.15rem 0 0.2rem; padding: 0;}}
.hp-hero p {{color: {MUTED}; margin: 0; font-size: 0.95rem;}}
.hp-kpis {{display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px; margin: 0.4rem 0 1.1rem;}}
.hp-kpi {{background: #fff; border: 1px solid {BORDER}; border-top: 3px solid {BLUE};
  border-radius: 0 0 10px 10px; padding: 0.75rem 1rem;}}
.hp-kpi .label {{font-size: 0.78rem; color: {MUTED}; margin: 0;}}
.hp-kpi .value {{font-size: 1.55rem; font-weight: 600; color: {NAVY}; margin: 0.1rem 0 0;}}
.hp-kpi .sub {{font-size: 0.78rem; color: {MUTED}; margin: 0;}}
.hp-section {{font-size: 1.05rem; font-weight: 600; color: {NAVY}; margin: 1.2rem 0 0.1rem;}}
.hp-caption {{font-size: 0.82rem; color: {MUTED}; margin: 0 0 0.5rem;}}
.hp-headline {{font-size: 1.35rem; line-height: 1.45; color: {NAVY}; font-weight: 500;
  margin: 0.2rem 0 0.3rem;}}
.hp-big {{font-size: 2.6rem; font-weight: 700; color: {BLUE}; line-height: 1.1; margin: 0;}}
.hp-badge {{display: inline-block; font-size: 0.75rem; padding: 2px 9px; border-radius: 999px;
  font-weight: 500;}}
.hp-badge.low {{background: {PALE}; color: {BLUE}; border: 1px solid {LIGHT};}}
.hp-badge.high {{background: #F4F5F7; color: {MUTED}; border: 1px solid {BORDER};}}
.hp-prov {{display: flex; align-items: center; gap: 12px; padding: 0.6rem 0;
  border-bottom: 1px solid {BORDER};}}
.hp-prov:last-child {{border-bottom: none;}}
.hp-rank {{width: 28px; height: 28px; border-radius: 50%; background: {PALE}; color: {BLUE};
  display: flex; align-items: center; justify-content: center; font-size: 0.8rem;
  font-weight: 600; flex: none;}}
.hp-prov .name {{font-weight: 600; color: {NAVY}; margin: 0; font-size: 0.92rem;}}
.hp-prov .meta {{color: {MUTED}; margin: 0; font-size: 0.78rem;}}
.hp-prov .price {{margin-left: auto; text-align: right; flex: none;}}
.hp-prov .price b {{font-size: 1.1rem; color: {NAVY};}}
.hp-bar {{display: flex; height: 10px; border-radius: 6px; overflow: hidden; margin: 0.5rem 0 0.3rem;}}
.hp-foot {{font-size: 0.75rem; color: {MUTED}; border-top: 1px solid {BORDER};
  margin-top: 1.5rem; padding-top: 0.6rem;}}
header[data-testid="stHeader"] {{background: #FFFFFF; border-bottom: 1px solid {BORDER};}}
</style>
"""


# --------------------------------------------------------------------------- data access
@st.cache_resource(show_spinner=False)
def get_db() -> ServeDB:
    return ServeDB()


@st.cache_data(ttl=600, show_spinner="Querying Snowflake…")
def ask(question: str, **kwargs):
    """Run one serving.queries function; cached for 10 minutes per argument set."""
    if question == "list_plans":
        return queries.list_plans(get_db())
    return getattr(queries, question)(get_db(), **kwargs)


def safe_ask(question: str, **kwargs):
    try:
        return ask(question, **kwargs)
    except queries.InvalidArgument as exc:
        st.error(str(exc))
    except Exception as exc:  # connection, role, missing table
        st.error(f"Could not read the SERVE layer ({type(exc).__name__}). Check `.env`, the "
                 "Snowflake role, and that `warehouse/build_serve.sql` has been run.")
        with st.expander("Details"):
            st.exception(exc)
    st.stop()


# --------------------------------------------------------------------------- UI helpers
def esc(value) -> str:
    """Escape anything that came from the database before it goes into HTML."""
    return html.escape("" if value is None else str(value))


def raw_html(markup: str) -> None:
    # "&#36;" instead of "$": two bare "$" in st.markdown render the text between as LaTeX
    st.markdown(markup.replace("$", "&#36;"), unsafe_allow_html=True)


def hero(eyebrow: str, title: str, question: str) -> None:
    raw_html(f'<div class="hp-hero"><p class="eyebrow">{esc(eyebrow)}</p>'
             f'<h1>{esc(title)}</h1><p>{esc(question)}</p></div>')


def kpis(items: list[tuple[str, str, str]]) -> None:
    cards = "".join(f'<div class="hp-kpi"><p class="label">{esc(label)}</p>'
                    f'<p class="value">{esc(value)}</p><p class="sub">{esc(sub)}</p></div>'
                    for label, value, sub in items)
    raw_html(f'<div class="hp-kpis">{cards}</div>')


def section(title: str, caption: str = "") -> None:
    raw_html(f'<p class="hp-section">{esc(title)}</p>'
             + (f'<p class="hp-caption">{esc(caption)}</p>' if caption else ""))


def footer() -> None:
    raw_html(f'<div class="hp-foot">{esc(queries.CAVEAT)}<br>Chicago Health Price Benchmarking · '
             f'Team SELECT * FROM Winners · ADSP 31011</div>')


def show_note(result: dict) -> None:
    if result.get("note"):
        st.info(result["note"], icon=":material/info:")


def money(x) -> str:
    return f"${float(x):,.2f}" if x is not None and pd.notna(x) else "–"


def service_label(code: str) -> str:
    return f"{SHORT_SERVICE[code]} · {code}"


def pick(container, label: str, options: list[str], preferred: list[str], fmt, help_text=None):
    """Selectbox over the options present in the data, defaulting to the first preferred one."""
    default = next((options.index(p) for p in preferred if p in options), 0)
    return container.selectbox(label, options, index=default, format_func=fmt, help=help_text)


def as_pct(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    df = df.copy()
    for c in cols:
        if c in df:
            df[c] = df[c].astype(float) * 100
    return df


# --------------------------------------------------------------------------- charts
def show(chart, stretch: bool = True) -> None:
    st.altair_chart(chart, theme=None, width="stretch" if stretch else "content")


def headline_pairs(chicago_only: bool) -> pd.DataFrame:
    """One like-for-like insurer comparison per service x component x setting: the plan pair
    with the most shared NPIs, small samples left out."""
    frames = []
    for code in SERVICE_CODES:
        rows = pd.DataFrame(safe_ask("compare_payers", code=code, chicago_only=chicago_only,
                                     billing_class="professional")["rows"])
        if rows.empty:
            continue
        if "small_sample" in rows:
            rows = rows[~rows["small_sample"].fillna(False).astype(bool)]
        frames.append(rows.sort_values("shared_npis", ascending=False)
                          .drop_duplicates(["price_component", "setting"]))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def ladder_rows(chicago_only: bool) -> pd.DataFrame:
    """Whole-service office median per plan for every service (one row per plan)."""
    frames = []
    for code in SERVICE_CODES:
        rows = pd.DataFrame(safe_ask("benchmark_service", code=code, chicago_only=chicago_only,
                                     billing_class="professional", price_component="global",
                                     setting="office")["rows"])
        if not rows.empty:
            frames.append(rows)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def names(row) -> tuple[str, str]:
    return (row["network_a"] or row["payer_a_name"], row["network_b"] or row["payer_b_name"])


# --------------------------------------------------------------------------- overview
def overview_page() -> None:
    services = safe_ask("list_services")
    coverage = safe_ask("data_coverage")
    chicago = bool(services["scope"]["chicago_available"])
    t = coverage["totals"]
    hero("Chicago health price benchmarking",
         "Is a network's price competitive at the same providers?",
         "Published negotiated rates for five routine outpatient services, compared across "
         "insurers provider by provider and like for like.")
    payers = {r["payer_code"] for r in coverage["rows"]}
    plans = {r["plan_name"] for r in coverage["rows"]}
    kpis([("Chicago providers", f"{t['chicago_npis']:,}" if chicago else "not loaded", "NPIs with a Chicago address"),
          ("Prices analysed", f"{t['fact_rows'] / 1e6:,.1f} M", "fact rows after reconciliation"),
          ("Insurers · plans", f"{len(payers)} · {len(plans)}", "UMR / UHC and BCBSIL"),
          ("Services", f"{len(SERVICE_CODES)}", "MRI, colonoscopy, lab, office visit")])

    pairs = headline_pairs(chicago)
    if pairs.empty:
        st.info("No like-for-like insurer comparisons yet: load a second payer and rebuild SERVE.")
        footer()
        return
    a, b = names(pairs.iloc[0])
    higher = int((pairs["median_of_ratios"] > 1).sum())
    lo, hi = pairs["median_of_ratios"].min(), pairs["median_of_ratios"].max()
    where = "the same Chicago providers" if chicago else "the same providers (national)"
    raw_html(f'<p class="hp-headline">At {esc(where)}, {esc(a)} pays more than {esc(b)} in '
             f'{higher} of {len(pairs)} like-for-like comparisons: from {lo:.2f}× to {hi:.2f}× '
             f'for the typical provider.</p>')

    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            section(f"How much more {a} pays than {b} for the same provider",
                    "Typical provider (median of the per-provider differences), same service, "
                    "same part of the service and same setting. 0% = both insurers pay the same.")
            show(charts.premium_bars(pairs, a, b))
    with right:
        with st.container(border=True):
            section("Who is cheaper, provider by provider",
                    "Share of the shared providers where each insurer's price is lower.")
            show(charts.cheaper_share(pairs, a, b))

    ladders = ladder_rows(chicago)
    if not ladders.empty:
        with st.container(border=True):
            section("Median price by plan, every service",
                    "Whole service at the office, each service on its own dollar scale.")
            raw_html(f'<p class="hp-caption"><span style="color:{BLUE}">●</span> BCBSIL &nbsp; '
                     f'<span style="color:{charts.SKY}">●</span> UHC / UMR</p>')
            ladders["service"] = ladders["billing_code"].map(SHORT_SERVICE)
            services_present = [s for s in SHORT_SERVICE.values() if s in set(ladders["service"])]
            for start in range(0, len(services_present), 3):          # responsive 3-column grid
                cols = st.columns(3, gap="medium")
                for col, name in zip(cols, services_present[start:start + 3]):
                    with col:
                        show(charts.service_ladder(ladders[ladders["service"] == name], name))

    missing = sorted(set(SHORT_SERVICE[c] for c in SERVICE_CODES)
                     - set(SHORT_SERVICE.get(c, c) for c in pairs["billing_code"]))
    if missing:
        st.caption("Not compared across insurers: " + ", ".join(missing)
                   + " (too few shared providers in the same setting).")
    with st.expander("All comparisons as a table"):
        show_df = charts.with_labels(pairs)
        st.dataframe(as_pct(show_df, ["share_a_cheaper"])[
            ["label", "plan_b_name", "shared_npis", "median_of_ratios", "median_a",
             "median_b", "share_a_cheaper"]], hide_index=True, width="stretch",
            column_config={"median_a": MONEY, "median_b": MONEY,
                           "share_a_cheaper": st.column_config.NumberColumn(
                               f"{a} cheaper at", format="%.0f%%")})
    footer()


# --------------------------------------------------------------------------- employer
def employer_page() -> None:
    hero("Employer benchmark", "Is my network competitive?",
         "Published rates for one service across every loaded plan, then the same providers "
         "under two insurers.")
    services = safe_ask("list_services")
    chicago_available = services["scope"]["chicago_available"]

    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 1.3, 1])
        code = c1.selectbox("Service", SERVICE_CODES, format_func=service_label,
                            help=HELP["service"])
        billing_class = c2.segmented_control("Claim", list(queries.BILLING_CLASSES),
                                             default="professional", format_func=str.capitalize,
                                             help=HELP["claim"]) or "professional"
        chicago_only = c3.toggle("Chicago only", value=chicago_available,
                                 disabled=not chicago_available,
                                 help=HELP["chicago"] if chicago_available else queries.NO_CHICAGO_NOTE)
        result = safe_ask("benchmark_service", code=code, chicago_only=chicago_only,
                          billing_class=billing_class)
        df = pd.DataFrame(result["rows"])
        if df.empty:
            st.info("No comparable prices for this service and claim type yet.")
            return
        c4, c5, c6 = st.columns([2, 1.3, 1])
        component = pick(c4, "What the price pays for", sorted(df["price_component"].unique()),
                         ["global", "facility_fee"], lambda v: COMPONENT_LABEL.get(v, v),
                         HELP["component"])
        df = df[df["price_component"] == component]
        setting = pick(c5, "Setting", sorted(df["setting"].unique()),
                       ["office", "facility"], lambda v: queries.SETTINGS.get(v, v), HELP["setting"])
        df = df[df["setting"] == setting].reset_index(drop=True)
        plans = df["plan_name"].tolist()
        mine = c6.selectbox("My plan", plans,
                            index=plans.index("Choice-Plus_8") if "Choice-Plus_8" in plans else 0,
                            help=HELP["my_plan"])
    show_note(result)

    my = df[df["plan_name"] == mine].iloc[0]
    others = df[df["plan_name"] != mine]
    other_med = median(others["median"].astype(float)) if not others.empty else None
    ratio = float(my["median"]) / other_med if other_med else None
    rank = int((df["median"].astype(float) < float(my["median"])).sum()) + 1
    kpis([("My median", money(my["median"]), f"{int(my['provider_groups']):,} provider groups"),
          ("Other plans' median", money(other_med), f"{len(others)} other plan(s)"),
          ("Mine ÷ others", f"{ratio:.2f}×" if ratio else "–",
           "below the others" if ratio and ratio < 1 else "above the others" if ratio else ""),
          ("Rank", f"{rank} of {len(df)}", "1 = lowest median")])

    cmp_result = safe_ask("compare_payers", code=code, chicago_only=chicago_only,
                          billing_class=billing_class, price_component=component, setting=setting)
    cmp = pd.DataFrame(cmp_result["rows"])
    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True):
            section("Price range by plan",
                    "Pale band = p10 to p90, solid band = p25 to p75, dot = median; my plan in dark blue.")
            show(charts.price_ranges(df, mine))
    with right:
        with st.container(border=True):
            section("Same providers, two insurers")
            if cmp.empty:
                st.caption(cmp_result.get("note") or "No cross-insurer pairs for this selection.")
            else:
                top = cmp.iloc[0]
                a, b = names(top)
                share_a = float(top["share_a_cheaper"])
                raw_html(f'<p class="hp-big">{float(top["median_of_ratios"]):.2f}×</p>'
                         f'<p class="hp-caption">{esc(a)} ÷ {esc(b)} for the typical provider, '
                         f'{int(top["shared_npis"]):,} shared providers</p>'
                         f'<div class="hp-bar"><div style="width:{share_a * 100:.0f}%;background:{BLUE}">'
                         f'</div><div style="flex:1;background:{LIGHT}"></div></div>'
                         f'<p class="hp-caption">{esc(a)} cheaper at {share_a * 100:.0f}% · '
                         f'{esc(b)} cheaper at {float(top["share_b_cheaper"]) * 100:.0f}%</p>')
                show(charts.dumbbell(cmp, a, b))
                if bool(top.get("small_sample")):
                    st.warning(queries.SMALL_SAMPLE_NOTE, icon=":material/warning:")

    all_cmp = pd.DataFrame(safe_ask("compare_payers", code=code, chicago_only=chicago_only,
                                    billing_class=billing_class)["rows"])
    if "small_sample" in all_cmp:
        all_cmp = all_cmp[~all_cmp["small_sample"].fillna(False).astype(bool)]
    if not all_cmp.empty:
        a, b = names(all_cmp.iloc[0])
        with st.container(border=True):
            section(f"Every like-for-like view of {SHORT_SERVICE[code]}",
                    "Each insurer's median over the providers both price, per price component "
                    "and setting; the number is the median per-provider ratio.")
            show(charts.combo_dumbbell(all_cmp, a, b))

    with st.expander("Plan details as a table"):
        st.dataframe(df[["payer_name", "network_name", "plan_name", "release_date",
                         "component_source", "provider_groups", "p10", "p25", "median", "p75",
                         "p90", "p90_over_p10", "median_vs_all_plans"]],
                     hide_index=True, width="stretch",
                     column_config={c: MONEY for c in ("p10", "p25", "median", "p75", "p90")})
    with st.expander("Save this comparison", icon=":material/bookmark_add:"):
        with st.form("save"):
            name = st.text_input("Name", value=f"{mine} vs others · {code} · {billing_class} · "
                                               f"{component} · {setting}", help=HELP["save_name"])
            who = st.text_input("Saved by", placeholder="your name", help=HELP["save_who"])
            if st.form_submit_button("Save to Cloud SQL", type="primary", help=HELP["save"]):
                save(name, code, who, {"plan_name": mine, "billing_class": billing_class,
                                       "price_component": component, "setting": setting,
                                       "geography": result["scope"]["geography"]})
    footer()


def save(name: str, code: str, who: str, filters: dict) -> None:
    from ops_sql.db import connect as cloudsql_connect
    from serving.saved import save_comparison

    try:
        conn = cloudsql_connect()
    except BaseException as exc:  # ops_sql raises SystemExit when .env is incomplete
        st.error(f"Cloud SQL is not reachable ({type(exc).__name__}). Is the instance running "
                 "and are the CLOUDSQL_* settings in .env?")
        return
    try:
        new_id = save_comparison(conn, name, code, filters, who)
        st.success(f"Saved as comparison #{new_id}.")
    except queries.InvalidArgument as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(f"Save failed and was rolled back ({type(exc).__name__}).")
    finally:
        conn.close()


# --------------------------------------------------------------------------- employee
def employee_page() -> None:
    hero("Employee lookup", "What do providers near me charge?",
         "Published rates at Chicago providers in your ZIP, lowest and highest side by side.")
    plans = pd.DataFrame(safe_ask("list_plans"))
    with st.container(border=True):
        c1, c2, c3 = st.columns([2, 1, 1.5])
        code = c1.selectbox("Service", SERVICE_CODES, format_func=service_label,
                            help=HELP["service"])
        zip_prefix = c2.text_input("ZIP (3–5 digits)", value="60611", max_chars=5, help=HELP["zip"])
        plan_options = ["All plans"] + (sorted(plans["plan_name"].unique()) if not plans.empty else [])
        plan = c3.selectbox("Plan", plan_options, help=HELP["plan"])
        c4, c5, c6 = st.columns([2, 1, 1.5])
        component = c4.selectbox("What the price pays for", list(queries.PRICE_COMPONENTS),
                                 format_func=lambda v: COMPONENT_LABEL.get(v, v),
                                 help=HELP["component"])
        setting_choice = c5.selectbox("Setting", ["any"] + list(queries.SETTINGS),
                                      format_func=lambda v: "Any setting" if v == "any"
                                      else SHORT_SETTING.get(v, v).capitalize(),
                                      help=HELP["setting"])
        billing_class = c6.segmented_control("Claim", list(queries.BILLING_CLASSES),
                                             default="professional", format_func=str.capitalize,
                                             help=HELP["claim"]) or "professional"
    args = dict(code=code, zip_prefix=zip_prefix, billing_class=billing_class,
                plan_name=None if plan == "All plans" else plan, price_component=component,
                setting=None if setting_choice == "any" else setting_choice)
    low = safe_ask("lookup_provider_rates", limit=queries.MAX_ROWS, sort="lowest", **args)
    show_note(low)
    df = pd.DataFrame(low["rows"])
    if df.empty:
        footer()
        return
    high = pd.DataFrame(safe_ask("lookup_provider_rates", limit=30, sort="highest", **args)["rows"])
    chicago_median = float(df.iloc[0]["chicago_npi_median"]) if pd.notna(df.iloc[0]["chicago_npi_median"]) else None

    spread = float(high.iloc[0]["rate"]) / float(df.iloc[0]["rate"]) if not high.empty else None
    below = float((df["pct_vs_chicago_median"] < 0).mean()) if "pct_vs_chicago_median" in df else None
    kpis([("Lowest price", money(df.iloc[0]["rate"]), df.iloc[0]["provider_name"] or ""),
          ("Chicago median", money(chicago_median), "same plan and setting"),
          ("Highest price", money(high.iloc[0]["rate"]) if not high.empty else "–",
           (high.iloc[0]["provider_name"] or "") if not high.empty else ""),
          ("Highest ÷ lowest", f"{spread:.1f}×" if spread else "–", f"ZIP {zip_prefix}*")])

    left, right = st.columns(2, gap="large")
    with left:
        with st.container(border=True):
            section("Lowest published prices", "Darker = further below the Chicago median.")
            show(charts.provider_bars(df, chicago_median, top=8))
    with right:
        with st.container(border=True):
            section("Highest published prices", "Same scale of shading; dashed line = Chicago median.")
            show(charts.provider_bars(high, chicago_median, highest=True, top=8))

    with st.container(border=True):
        section("Where the providers in this search sit",
                f"Each dot is a provider among the {len(df)} lowest-priced; "
                + (f"{below * 100:.0f}% are below the Chicago median." if below is not None else ""))
        show(charts.vs_median_strip(df))

    with st.expander(f"All {len(df)} lowest-priced providers as a table"):
        show_tbl = as_pct(df, ["pct_vs_chicago_median", "chicago_percentile"])
        st.dataframe(show_tbl[["provider_name", "practice_zip", "primary_taxonomy", "plan_name",
                               "setting", "rate", "chicago_npi_median", "pct_vs_chicago_median",
                               "chicago_percentile", "rank_in_zip", "providers_in_zip", "npi"]],
                     hide_index=True, width="stretch",
                     column_config={"rate": MONEY, "chicago_npi_median": MONEY,
                                    "pct_vs_chicago_median": st.column_config.NumberColumn(
                                        "vs Chicago median", format="%+.1f%%"),
                                    "chicago_percentile": st.column_config.ProgressColumn(
                                        "Chicago percentile", min_value=0, max_value=100,
                                        format="%.0f")})
        st.caption(low["scope"]["rank_note"])
    footer()


# --------------------------------------------------------------------------- coverage
def coverage_page() -> None:
    hero("Data coverage", "Can the numbers be trusted?",
         "How much of the loaded data supports a valid comparison, and what changed between "
         "monthly releases.")
    result = safe_ask("data_coverage")
    t = result["totals"]
    rows = pd.DataFrame(result["rows"])
    kpis([("Fact rows", f"{t['fact_rows']:,}", "all plans and releases"),
          ("Comparable", f"{t['share_comparable'] * 100:.1f}%" if t["share_comparable"] is not None else "–",
           "dollar-valued prices"),
          ("Conflicting rates", f"{t['share_conflict'] * 100:.2f}%" if t["share_conflict"] is not None else "–",
           "same price published twice"),
          ("Chicago providers", f"{t['chicago_npis']:,}" if t["chicago_available"] else "not loaded",
           "NPIs with a Chicago address")])

    if not rows.empty:
        for col, default in (("is_latest_release", True), ("benchmark_rows", 0),
                             ("chicago_fact_rows", 0), ("network_name", None)):
            if col not in rows:
                rows[col] = default
        latest = rows[rows["is_latest_release"].fillna(False).astype(bool)]
        left, right = st.columns([1, 2], gap="large")
        with left:
            with st.container(border=True):
                section("Dollar-valued prices", "Share of fact rows that can be compared at all.")
                if t["share_comparable"] is not None:
                    show(charts.donut(float(t["share_comparable"]), "comparable"), stretch=False)
        with right:
            with st.container(border=True):
                section("From published rows to Chicago benchmarks", "Latest release of each plan.")
                steps = [("Fact rows", float(latest["fact_rows"].sum())),
                         ("Dollar-valued", float(latest["comparable_rows"].sum())),
                         ("Used in benchmarks", float(latest["benchmark_rows"].fillna(0).sum())),
                         ("Rows at Chicago providers", float(latest["chicago_fact_rows"].sum()))]
                show(charts.coverage_funnel(steps))
        with st.container(border=True):
            section("What each plan's rows are used for",
                    "Imaging part unknown = no modifier and a place of service that does not say "
                    "whether the price is the read, the scan, or both; left out of every benchmark.")
            show(charts.plan_composition(rows))

    with st.expander("By plan and release as a table"):
        df = as_pct(rows, ["share_comparable", "share_global_comparable", "share_conflict"])
        st.dataframe(df, hide_index=True, width="stretch",
                     column_config={c: PCT for c in ("share_comparable", "share_global_comparable",
                                                     "share_conflict")})
    if t["releases_with_date_mismatch"]:
        st.caption(f"{t['releases_with_date_mismatch']} release(s) have a file-name date that "
                   "differs from the date inside the file; both are kept and the release is "
                   "defined by the file-name date.")

    change = safe_ask("release_changes")
    cdf = pd.DataFrame(change["rows"])
    with st.expander("What changed between releases"):
        if cdf.empty:
            st.caption(change.get("note"))
        else:
            cdf = as_pct(cdf, ["share_unchanged", "median_change_when_changed"])
            st.dataframe(cdf, hide_index=True, width="stretch",
                         column_config={"share_unchanged": PCT, "median_change_when_changed": PCT,
                                        "prev_median": MONEY, "cur_median": MONEY})
    st.caption(f"SERVE layer built at {t.get('built_at') or '–'}.")
    footer()


# --------------------------------------------------------------------------- ask Claude panel
CHAT_EXAMPLES = [
    "Is BCBSIL PPO more expensive than Choice Plus for a brain MRI in Chicago?",
    "Which providers in ZIP 60611 have the lowest office-visit price?",
    "How much of the data can be compared across insurers?",
]


@st.cache_resource(show_spinner=False)
def get_claude():
    from serving.mcp_chat import make_client
    return make_client()


def md_safe(text: str) -> str:
    """Two bare "$" in st.markdown render as LaTeX; escape them."""
    return text.replace("$", "\\$")


def _tool_summary(calls: list[dict]) -> str:
    return ", ".join(f"`{c['tool']}`" + (" (error)" if c.get("is_error") else "") for c in calls)


def assistant_panel() -> None:
    raw_html('<div class="hp-chat-anchor"></div>')
    with st.container(border=True):
        head, clear = st.columns([4, 1.3], vertical_alignment="center")
        head.markdown(
            '<div class="hp-chat-head"><div class="hp-chat-icon">AI</div><div>'
            '<p class="hp-chat-title">Ask Claude</p>'
            '<p class="hp-chat-sub">Answers through our MCP server, read-only</p></div></div>',
            unsafe_allow_html=True)
        st.session_state.setdefault("mcp_chat", [])      # shown: role, text, tool calls
        st.session_state.setdefault("mcp_history", [])   # sent back to Claude
        clear.button("Clear", key="chat_clear", help=HELP["chat_clear"], width="stretch",
                     on_click=lambda: (st.session_state["mcp_chat"].clear(),
                                       st.session_state["mcp_history"].clear()))
        client = get_claude()
        if client is None:
            st.info("Set ANTHROPIC_API_KEY in .env and restart the app to turn on this panel. "
                    "The same five tools also work in Claude Desktop over MCP (README §9).",
                    icon=":material/key:")
            return

        box = st.container(height=360, border=False)    # panel stays shorter than the screen
        picked = None
        with box:
            if not st.session_state["mcp_chat"]:
                st.caption("Ask about published prices for the five services. Try:")
                for i, q in enumerate(CHAT_EXAMPLES):
                    if st.button(q, key=f"chat_ex_{i}", help=HELP["chat_example"], width="stretch"):
                        picked = q
            for turn in st.session_state["mcp_chat"]:
                with st.chat_message(turn["role"]):
                    st.markdown(md_safe(turn["text"]))
                    if turn.get("calls"):
                        st.caption("Tools: " + _tool_summary(turn["calls"]))

        question = st.chat_input("Ask about Chicago prices…", key="chat_input") or picked
        if not question:
            return
        from serving import mcp_chat

        st.session_state["mcp_chat"].append({"role": "user", "text": question})
        with box:
            with st.chat_message("user"):
                st.markdown(md_safe(question))
            with st.chat_message("assistant"):
                with st.status("Asking the MCP server…", expanded=False) as status:
                    try:
                        answer = mcp_chat.ask(client, st.session_state["mcp_history"], question,
                                              on_tool=lambda name, args: status.write(f"`{name}` {args}"))
                        status.update(label=f"Done · {len(answer.tool_calls)} tool call(s)",
                                      state="complete")
                    except Exception as exc:  # API key, network, MCP server, Snowflake
                        status.update(label="Failed", state="error")
                        st.error(f"Could not answer ({type(exc).__name__}). Check ANTHROPIC_API_KEY, "
                                 "the network and the Snowflake settings in .env.")
                        st.session_state["mcp_history"].clear()
                        st.session_state["mcp_chat"].pop()
                        return
                st.markdown(md_safe(answer.text))
                if answer.tool_calls:
                    st.caption("Tools: " + _tool_summary(answer.tool_calls))
        st.session_state["mcp_chat"].append({"role": "assistant", "text": answer.text,
                                             "calls": answer.tool_calls})


# --------------------------------------------------------------------------- navigation
raw_html(CSS)
pg = st.navigation([
    st.Page(overview_page, title="Overview", icon=":material/insights:", default=True),
    st.Page(employer_page, title="Employer benchmark", icon=":material/business:"),
    st.Page(employee_page, title="Employee lookup", icon=":material/person_search:"),
    st.Page(coverage_page, title="Data coverage", icon=":material/fact_check:"),
], position="top")   # page links in the top bar; no left sidebar

# slim toolbar row under the top bar, right-aligned: show / hide the assistant panel
marker_col, toggle_col = st.columns([5, 1], vertical_alignment="center")
marker_col.markdown('<div class="hp-toolbar"></div>', unsafe_allow_html=True)
show_chat = toggle_col.toggle("Ask Claude panel", value=True, key="show_chat",
                              help=HELP["show_chat"])
if show_chat:
    page_col, chat_col = st.columns([0.68, 0.32], gap="large")
    with page_col:
        pg.run()
    with chat_col:
        assistant_panel()
else:
    pg.run()
