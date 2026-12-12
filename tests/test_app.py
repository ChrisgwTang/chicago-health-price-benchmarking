"""Streamlit app smoke tests: every page renders against a fake SERVE layer, with no
Snowflake, no network and no API key (streamlit.testing AppTest, headless)."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "app" / "app.py")


def _bench(payer, plan, network, component, setting, median):
    return {"geography": "chicago", "payer_code": payer, "payer_name": payer.upper(),
            "plan_name": plan, "network_name": network, "release_date": "2026-12-01",
            "date_mismatch": False, "billing_code": "70553", "service_label": "MRI brain",
            "billing_class": "professional", "price_component": component, "setting": setting,
            "component_source": "modifier", "provider_groups": 100,
            "rate_min": median * .5, "p10": median * .7, "p25": median * .85, "median": median,
            "p75": median * 1.2, "p90": median * 1.5, "rate_max": median * 2, "p90_over_p10": 2.1}


TABLES = {
    "SERVE_BUILD": [{"chicago_available": True, "cross_payer_available": True, "plans": 3,
                     "chicago_npis": 36474, "split_services": 2, "built_at": "2026-12-11"}],
    "SERVICE_BENCHMARK": [
        _bench("uhc", "UHC-CHOICE-PLUS_P4", "Choice Plus", "global", "office", 409.08),
        _bench("uhc", "Choice-Plus_8", "Choice Plus 8", "global", "office", 649.69),
        _bench("bcbsil", "PPO-Participating-Provider-Options", "BCBSIL PPO", "global", "office", 810.08),
        _bench("bcbsil", "PPO-Participating-Provider-Options", "BCBSIL PPO",
               "professional_component", "facility", 174.74),
    ],
    "CROSS_PAYER": [{"geography": "chicago", "billing_code": "70553", "service_label": "MRI brain",
                     "billing_class": "professional", "price_component": "global", "setting": "office",
                     "payer_a_name": "BCBSIL", "plan_a_name": "PPO-Participating-Provider-Options",
                     "network_a": "BCBSIL PPO", "payer_b_name": "UMR", "plan_b_name": "UHC-CHOICE-PLUS_P4",
                     "network_b": "Choice Plus", "shared_npis": 9844, "npis_a": 14524, "npis_b": 16573,
                     "share_of_a_shared": .678, "median_a": 810.08, "median_b": 560.26, "a_over_b": 1.446,
                     "median_of_ratios": 1.323, "share_a_cheaper": .188, "share_b_cheaper": .812,
                     "share_same_price": 0.0, "small_sample": False}],
    "PROVIDER_LOOKUP": [{"payer_name": "UMR", "plan_name": "UHC-CHOICE-PLUS_P4", "network_name": "Choice Plus",
                         "release_date": "2026-12-01", "billing_code": "70553", "service_label": "MRI brain",
                         "billing_class": "professional", "price_component": "global", "setting": "office",
                         "npi": "1234567890", "provider_name": "Example Imaging", "entity_type": "organization",
                         "primary_taxonomy": "261QR0200X", "practice_city": "CHICAGO", "practice_zip": "60611",
                         "rate": 237.73, "chicago_npi_median": 556.33, "pct_vs_chicago_median": -0.573,
                         "chicago_percentile": 0.001, "rank_in_zip": 1, "providers_in_zip": 3}],
    "COVERAGE": [{"payer_code": "uhc", "plan_name": "UHC-CHOICE-PLUS_P4", "fact_rows": 100,
                  "comparable_rows": 100, "global_comparable_rows": 60, "conflict_rows": 0,
                  "unresolved_component_rows": 0, "date_mismatch": False,
                  "share_comparable": 1.0, "share_global_comparable": .6, "share_conflict": 0.0}],
    "RELEASE_CHANGE": [],
}


class FakeDB:
    def __init__(self, *args, **kwargs):
        pass

    def query(self, sql, params=None):
        for name in sorted(TABLES, key=len, reverse=True):
            if f"FROM {name}" in sql:
                rows = [dict(r) for r in TABLES[name]]
                if name == "SERVICE_BENCHMARK" and "DISTINCT" in sql:          # list_plans
                    return [{k: r[k] for k in ("payer_code", "payer_name", "plan_name", "network_name",
                                               "release_date")} for r in rows]
                return rows
        raise AssertionError(f"unexpected SQL: {sql[:80]}")


PAGES = ["Overview", "Employer benchmark", "Employee lookup", "Data coverage"]


@pytest.fixture
def app(monkeypatch):
    import streamlit as st

    import serving.db
    import serving.mcp_chat

    monkeypatch.setattr(serving.db, "ServeDB", FakeDB)
    monkeypatch.setattr(serving.mcp_chat, "make_client", lambda: None)    # no API key in CI

    def open_page(title: str) -> AppTest:
        st.cache_resource.clear()            # get_claude() result must not leak between tests
        real_page = st.Page

        def page(fn, title_=None, **kw):     # make the requested page the default one
            name = kw.pop("title", title_)
            kw["default"] = name == title
            return real_page(fn, title=name, **kw)

        monkeypatch.setattr(st, "Page", page)
        return AppTest.from_file(APP, default_timeout=60).run()

    return open_page


def _markdown(at) -> str:
    return " ".join(m.value for m in at.markdown)


@pytest.mark.parametrize("title", PAGES)
def test_every_page_renders(app, title):
    at = app(title)
    assert not at.exception, at.exception
    text = _markdown(at)
    header = {"Overview": "Chicago health price benchmarking"}.get(title, title)
    assert f">{header}<" in text                                          # page header band
    assert "not a patient&#x27;s bill" in text or "not a patient's bill" in text   # caveat footer


@pytest.mark.parametrize("title", PAGES)
def test_no_bare_dollar_in_html(app, title):
    """Two bare "$" in st.markdown render the text between them as LaTeX."""
    at = app(title)
    html_blocks = [m.value for m in at.markdown if m.value.lstrip().startswith("<")]
    assert html_blocks and all("$" not in b for b in html_blocks)


def test_employer_page_shows_like_for_like_headline(app):
    at = app("Employer benchmark")
    text = _markdown(at)
    assert "1.32×" in text and "BCBSIL PPO" in text
    assert "&#36;649.69" in text                  # my plan's median, "$" kept out of LaTeX


def test_every_control_has_help(app):
    for title in ("Employer benchmark", "Employee lookup"):
        at = app(title)
        widgets = list(at.selectbox) + list(at.text_input) + list(at.toggle)
        assert widgets and all(w.help for w in widgets), title


def test_chat_panel_without_key_explains_how_to_enable(app):
    at = app("Overview")
    assert any("ANTHROPIC_API_KEY" in i.value for i in at.info)
    assert any("Ask Claude" in m.value for m in at.markdown)


def test_chat_panel_can_be_hidden(app):
    at = app("Overview")
    at.toggle(key="show_chat").set_value(False).run()
    assert not at.exception
    assert not any("ANTHROPIC_API_KEY" in i.value for i in at.info)


def test_chat_panel_with_key_offers_examples(app, monkeypatch):
    import serving.mcp_chat
    monkeypatch.setattr(serving.mcp_chat, "make_client", lambda: object())
    at = app("Employer benchmark")
    assert not at.exception
    labels = [b.label for b in at.button]
    assert any("brain MRI" in label for label in labels)
    assert len(at.chat_input) == 1
