"""Streamlit app over the Snowflake SERVE layer.

Run from the repo root:  streamlit run app/app.py

Pages
- Employer benchmark: price distribution per network for one service, "my network vs
  the others", the same-provider insurer comparison, and "save this comparison"
  (written to Cloud SQL saved_comparison).
- Employee lookup: Chicago providers near a ZIP, ranked by published price.
- Data coverage: how much of the loaded data supports a valid comparison, and what
  changed between releases.
- Ask Claude: plain-English questions answered by Claude through the same read-only tools
  as the MCP server (serving/assistant.py); needs ANTHROPIC_API_KEY.

Reads only HEALTH_PRICE.SERVE with the read-only role (warehouse/serve_role.sql).
"""
from __future__ import annotations

import sys
from pathlib import Path
from statistics import median

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from serving import queries  # noqa: E402
from serving.db import ServeDB  # noqa: E402

st.set_page_config(page_title="Chicago Health Price Benchmarking", page_icon=":material/local_hospital:",
                   layout="wide")

MONEY = st.column_config.NumberColumn(format="$%.2f")
PCT = st.column_config.NumberColumn(format="%.1f%%")
SERVICE_CODES = list(queries.SERVICES)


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


def service_label(code: str) -> str:
    return f"{code} · {queries.SERVICES[code]}"


COMPONENT_SHORT = {"global": "Global (whole service)",
                   "professional_component": "Professional component (read only)",
                   "technical_component": "Technical component (scan only)",
                   "facility_fee": "Facility fee"}


def component_label(value: str) -> str:
    return COMPONENT_SHORT.get(value, value)


def setting_label(value: str) -> str:
    return queries.SETTINGS.get(value, value)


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


def show_note(result: dict) -> None:
    if result.get("note"):
        st.warning(result["note"], icon=":material/info:")


def header(title: str, subtitle: str) -> None:
    st.title(title)
    st.caption(subtitle)
    st.info(queries.CAVEAT, icon=":material/gavel:")


# --------------------------------------------------------------------------- pages
def employer_page() -> None:
    header("Employer benchmark",
           "Is my network's published rate for a routine service competitive with other "
           "networks and insurers?")
    services = safe_ask("list_services")
    chicago_available = services["scope"]["chicago_available"]

    c1, c2, c3 = st.columns([2, 1, 1])
    code = c1.selectbox("Service", SERVICE_CODES, format_func=service_label)
    billing_class = c2.radio("Billing class", queries.BILLING_CLASSES, horizontal=True,
                             help="Professional = physician claim; institutional = facility "
                                  "claim. They are never mixed.")
    chicago_only = c3.toggle("Chicago providers only", value=chicago_available,
                             disabled=not chicago_available,
                             help=None if chicago_available else queries.NO_CHICAGO_NOTE)
    if not chicago_available:
        c3.caption("Chicago filter off: NPPES locations not loaded yet; showing national.")

    result = safe_ask("benchmark_service", code=code, chicago_only=chicago_only,
                      billing_class=billing_class)
    show_note(result)
    df = pd.DataFrame(result["rows"])
    if df.empty:
        st.info("No comparable prices for this service and billing class yet.")
        return

    c4, c5 = st.columns(2)
    component = pick(c4, "Price component", sorted(df["price_component"].unique()),
                     ["global", "facility_fee"], component_label,
                     "What the price pays for. UHC marks imaging components with modifiers "
                     "26/TC, BCBSIL by place of service; only like-for-like prices are compared.")
    df = df[df["price_component"] == component]
    setting = pick(c5, "Setting", sorted(df["setting"].unique()),
                   ["office", "facility", "other"], setting_label)
    df = df[df["setting"] == setting].reset_index(drop=True)

    plans = df["plan_name"].tolist()
    default = plans.index("Choice-Plus_8") if "Choice-Plus_8" in plans else 0
    mine = st.selectbox("My network / plan", plans, index=default)
    my = df[df["plan_name"] == mine].iloc[0]
    others = df[df["plan_name"] != mine]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("My median", f"${my['median']:,.2f}", help=f"{int(my['provider_groups']):,} provider groups")
    if not others.empty:
        other_med = median(others["median"].astype(float))
        ratio = float(my["median"]) / other_med if other_med else None
        m2.metric("Median of other plans", f"${other_med:,.2f}")
        m3.metric("Mine ÷ others", f"{ratio:.2f}×" if ratio else "–",
                  delta=f"{(ratio - 1) * 100:+.1f}%" if ratio else None, delta_color="inverse")
        rank = int((df["median"].astype(float) < float(my["median"])).sum()) + 1
        m4.metric("Rank (1 = lowest median)", f"{rank} of {len(df)}")
    else:
        m2.metric("Other plans loaded", "0")

    # p10–p90 range, p25–p75 box, median tick; my plan highlighted
    chart_df = df.assign(mine=df["plan_name"] == mine,
                         label=df["network_name"].fillna("") + " · " + df["plan_name"])
    y = alt.Y("label:N", sort=alt.EncodingSortField("median"), title=None)
    color = alt.condition(alt.datum.mine, alt.value("#d1495b"), alt.value("#2e86ab"))
    base = alt.Chart(chart_df).encode(y=y)
    chart = (base.mark_rule(strokeWidth=2).encode(x=alt.X("p10:Q", title="Published rate ($)"),
                                                  x2="p90:Q", color=color)
             + base.mark_bar(size=14).encode(x="p25:Q", x2="p75:Q", color=color)
             + base.mark_tick(color="black", thickness=2, size=18).encode(
                 x="median:Q", tooltip=["plan_name", "network_name", "payer_name",
                                        alt.Tooltip("median:Q", format="$,.2f"),
                                        alt.Tooltip("p10:Q", format="$,.2f"),
                                        alt.Tooltip("p90:Q", format="$,.2f"),
                                        alt.Tooltip("provider_groups:Q", format=",")]))
    st.altair_chart(chart.properties(height=max(120, 42 * len(df))), width="stretch")
    st.caption("Line = p10–p90, bar = p25–p75, tick = median. " + queries.PRICE_DEFINITION)

    st.dataframe(
        df[["payer_name", "network_name", "plan_name", "release_date", "component_source",
            "provider_groups", "p10", "p25", "median", "p75", "p90", "p90_over_p10",
            "median_vs_all_plans"]],
        hide_index=True, width="stretch",
        column_config={c: MONEY for c in ("p10", "p25", "median", "p75", "p90")})

    st.subheader("Same providers, two insurers")
    cmp_result = safe_ask("compare_payers", code=code, chicago_only=chicago_only,
                          billing_class=billing_class, price_component=component, setting=setting)
    cmp = pd.DataFrame(cmp_result["rows"])
    if cmp.empty:
        st.info(cmp_result.get("note") or "No cross-insurer pairs yet.")
    else:
        top = cmp.iloc[0]   # largest pair; small samples sort last
        st.markdown(
            f"At the **{int(top['shared_npis']):,} providers** that both price this service, "
            f"provider by provider **{top['network_a'] or top['plan_a_name']}** "
            f"({top['payer_a_name']}) pays **{top['median_of_ratios']:.2f}×** what "
            f"**{top['network_b'] or top['plan_b_name']}** ({top['payer_b_name']}) pays "
            f"(median of per-provider ratios) and is cheaper at "
            f"**{top['share_a_cheaper'] * 100:.0f}%** of them. Medians over those providers: "
            # "\\$": two bare "$" in st.markdown would render the text between them as LaTeX
            f"\\${top['median_a']:,.2f} vs \\${top['median_b']:,.2f} ({top['a_over_b']:.2f}×). "
            f"Like for like: {component_label(component).lower()}, {setting_label(setting).lower()}.")
        if bool(top.get("small_sample")):
            st.warning(queries.SMALL_SAMPLE_NOTE, icon=":material/warning:")
        st.dataframe(
            as_pct(cmp, ["share_of_a_shared", "share_a_cheaper", "share_b_cheaper", "share_same_price"])[
                ["plan_a_name", "plan_b_name", "shared_npis", "share_of_a_shared", "median_of_ratios",
                 "median_a", "median_b", "a_over_b", "share_a_cheaper", "share_b_cheaper",
                 "small_sample"]],
            hide_index=True, width="stretch",
            column_config={"median_a": MONEY, "median_b": MONEY, "share_of_a_shared": PCT,
                           "share_a_cheaper": PCT, "share_b_cheaper": PCT})

    with st.expander("Save this comparison", icon=":material/bookmark_add:"):
        with st.form("save"):
            name = st.text_input("Name", value=f"{mine} vs others · {code} · {billing_class} · "
                                               f"{component} · {setting}")
            who = st.text_input("Saved by", placeholder="your name")
            if st.form_submit_button("Save to Cloud SQL"):
                save(name, code, who, {"plan_name": mine, "billing_class": billing_class,
                                       "price_component": component, "setting": setting,
                                       "geography": result["scope"]["geography"]})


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


def employee_page() -> None:
    header("Employee lookup",
           "What are the published rates for this service at Chicago providers near me?")
    plans = pd.DataFrame(safe_ask("list_plans"))
    c1, c2, c3, c4 = st.columns([2, 1, 1, 2])
    code = c1.selectbox("Service", SERVICE_CODES, format_func=service_label)
    zip_prefix = c2.text_input("ZIP (3–5 digits)", value="60611", max_chars=5)
    billing_class = c3.radio("Billing class", queries.BILLING_CLASSES, horizontal=True)
    plan_options = ["All plans"] + (sorted(plans["plan_name"].unique()) if not plans.empty else [])
    plan = c4.selectbox("Plan", plan_options)
    c5, c6 = st.columns(2)
    component = c5.selectbox("Price component", list(queries.PRICE_COMPONENTS),
                             format_func=component_label,
                             help="Global = the whole service. For imaging, a hospital physician "
                                  "price is usually the professional component (read only).")
    setting_choice = c6.selectbox("Setting", ["any"] + list(queries.SETTINGS),
                                  format_func=lambda v: "Any setting" if v == "any" else setting_label(v))

    result = safe_ask("lookup_provider_rates", code=code, zip_prefix=zip_prefix,
                      billing_class=billing_class,
                      plan_name=None if plan == "All plans" else plan, limit=queries.MAX_ROWS,
                      price_component=component,
                      setting=None if setting_choice == "any" else setting_choice)
    show_note(result)
    df = pd.DataFrame(result["rows"])
    if df.empty:
        return

    best = df.iloc[0]
    m1, m2, m3 = st.columns(3)
    m1.metric("Lowest published rate", f"${best['rate']:,.2f}", help=best["provider_name"])
    m2.metric("Chicago median (same plan)", f"${best['chicago_npi_median']:,.2f}")
    m3.metric("Providers shown", f"{len(df)}")

    df = as_pct(df, ["pct_vs_chicago_median", "chicago_percentile"])
    st.dataframe(
        df[["provider_name", "practice_zip", "primary_taxonomy", "plan_name", "setting", "rate",
            "chicago_npi_median", "pct_vs_chicago_median", "chicago_percentile",
            "rank_in_zip", "providers_in_zip", "npi"]],
        hide_index=True, width="stretch",
        column_config={"rate": MONEY, "chicago_npi_median": MONEY,
                       "pct_vs_chicago_median": st.column_config.NumberColumn(
                           "vs Chicago median", format="%+.1f%%"),
                       "chicago_percentile": st.column_config.ProgressColumn(
                           "Chicago percentile", min_value=0, max_value=100, format="%.0f")})
    st.caption(result["scope"]["rank_note"] + " " + queries.PRICE_DEFINITION)


def coverage_page() -> None:
    header("Data coverage", "How much of the data supports a valid comparison, and what changed "
                            "between monthly releases?")
    result = safe_ask("data_coverage")
    t = result["totals"]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Fact rows (all releases)", f"{t['fact_rows']:,}")
    m2.metric("Comparable (dollar-valued)",
              f"{t['share_comparable'] * 100:.1f}%" if t["share_comparable"] is not None else "–")
    m3.metric("Conflicting published rates",
              f"{t['share_conflict'] * 100:.2f}%" if t["share_conflict"] is not None else "–")
    m4.metric("Chicago NPIs", f"{t['chicago_npis']:,}" if t["chicago_available"] else "not loaded")

    df = as_pct(pd.DataFrame(result["rows"]),
                ["share_comparable", "share_global_comparable", "share_conflict"])
    if not df.empty:
        st.dataframe(df, hide_index=True, width="stretch",
                     column_config={c: PCT for c in ("share_comparable", "share_global_comparable",
                                                     "share_conflict")})
    if t.get("unresolved_component_rows"):
        st.caption(f"{t['unresolved_component_rows']:,} imaging rows are left out of every benchmark: "
                   "the file gives no modifier and a place of service other than office or facility, "
                   "so it is not possible to tell whether the price is the read, the scan, or both.")
    if t["releases_with_date_mismatch"]:
        st.caption(f"{t['releases_with_date_mismatch']} release(s) have a file-name date that differs "
                   "from the date inside the file; both are kept and the release is defined by the "
                   "file-name date.")

    st.subheader("What changed between releases")
    change = safe_ask("release_changes")
    cdf = pd.DataFrame(change["rows"])
    if cdf.empty:
        st.info(change.get("note"))
    else:
        cdf = as_pct(cdf, ["share_unchanged", "median_change_when_changed"])
        st.dataframe(cdf, hide_index=True, width="stretch",
                     column_config={"share_unchanged": PCT, "median_change_when_changed": PCT,
                                    "prev_median": MONEY, "cur_median": MONEY})
    st.caption(f"SERVE layer built at {t.get('built_at') or '–'}.")


# --------------------------------------------------------------------------- ask Claude
EXAMPLES = [
    "Compare BCBSIL and UMR for brain MRI (70553) at Chicago providers, like for like.",
    "Which providers in ZIP 60611 publish the lowest office-visit (99213) price?",
    "Is Choice Plus 8 competitive with the other networks for a diagnostic colonoscopy?",
]


@st.cache_resource(show_spinner=False)
def get_claude():
    from serving.assistant import make_client
    return make_client()


def md_safe(text: str) -> str:
    """Two bare "$" in st.markdown render as LaTeX; escape them."""
    return text.replace("$", "\\$")


def ask_page() -> None:
    from serving import assistant

    header("Ask Claude", "Ask in plain English. Claude answers only from the SERVE tables, through "
                         "the same five read-only questions as the MCP server.")
    client = get_claude()
    if client is None:
        st.warning("Set ANTHROPIC_API_KEY in .env (and restart the app) to enable this page. "
                   "Claude Desktop, Claude Code and Cursor can use the same tools over MCP (README §9).",
                   icon=":material/key:")
        return

    st.session_state.setdefault("chat", [])          # what is shown: role, text, tool calls
    st.session_state.setdefault("api_history", [])   # what is sent back to Claude
    c1, c2 = st.columns([4, 1])
    c2.button("Clear conversation", on_click=lambda: (st.session_state["chat"].clear(),
                                                     st.session_state["api_history"].clear()))
    picked = None
    if not st.session_state["chat"]:
        c1.caption("Try one of these:")
        for q in EXAMPLES:
            if st.button(q, key=f"ex_{q}"):
                picked = q

    for turn in st.session_state["chat"]:
        with st.chat_message(turn["role"]):
            st.markdown(md_safe(turn["text"]))
            if turn.get("calls"):
                with st.expander(f"Tool calls ({len(turn['calls'])})"):
                    st.json(turn["calls"])

    question = st.chat_input("Ask about prices for the five services in Chicago") or picked
    if not question:
        return
    st.session_state["chat"].append({"role": "user", "text": question})
    with st.chat_message("user"):
        st.markdown(md_safe(question))
    with st.chat_message("assistant"):
        with st.status("Querying the SERVE layer…", expanded=False) as status:
            try:
                answer = assistant.ask(client, get_db(), st.session_state["api_history"], question,
                                       on_tool=lambda name, args: status.write(f"`{name}` {args}"))
                status.update(label=f"Done ({len(answer.tool_calls)} tool calls)", state="complete")
            except Exception as exc:  # API key, network, Snowflake
                status.update(label="Failed", state="error")
                st.error(f"Could not answer ({type(exc).__name__}). Check ANTHROPIC_API_KEY, the "
                         "network, and the Snowflake settings in .env.")
                st.session_state["api_history"].clear()
                return
        st.markdown(md_safe(answer.text))
        if answer.tool_calls:
            with st.expander(f"Tool calls ({len(answer.tool_calls)})"):
                st.json(answer.tool_calls)
    st.session_state["chat"].append({"role": "assistant", "text": answer.text,
                                     "calls": answer.tool_calls})


# --------------------------------------------------------------------------- navigation
pg = st.navigation([
    st.Page(employer_page, title="Employer benchmark", icon=":material/business:", default=True),
    st.Page(employee_page, title="Employee lookup", icon=":material/person_search:"),
    st.Page(coverage_page, title="Data coverage", icon=":material/fact_check:"),
    st.Page(ask_page, title="Ask Claude", icon=":material/chat:"),
])
st.sidebar.caption("Chicago Health Price Benchmarking · Team SELECT * FROM Winners · ADSP 31011")
pg.run()
