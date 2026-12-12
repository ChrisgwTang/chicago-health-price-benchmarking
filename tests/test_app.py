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


PAGES = ["Employer benchmark", "Employee lookup", "Data coverage", "Ask Claude"]


@pytest.fixture
def app(monkeypatch):
    import streamlit as st

    import serving.assistant
    import serving.db

    monkeypatch.setattr(serving.db, "ServeDB", FakeDB)
    monkeypatch.setattr(serving.assistant, "make_client", lambda: None)   # no API key in CI

    def open_page(title: str) -> AppTest:
        real_page = st.Page

        def page(fn, title_=None, **kw):     # make the requested page the default one
            name = kw.pop("title", title_)
            kw["default"] = name == title
            return real_page(fn, title=name, **kw)

        monkeypatch.setattr(st, "Page", page)
        return AppTest.from_file(APP, default_timeout=60).run()

    return open_page


@pytest.mark.parametrize("title", PAGES)
def test_every_page_renders(app, title):
    at = app(title)
    assert not at.exception, at.exception
    assert [t.value for t in at.title] == [title]
    assert any("not a patient's bill" in i.value for i in at.info)       # caveat on every page


def test_employer_page_shows_like_for_like_headline(app):
    at = app("Employer benchmark")
    text = " ".join(m.value for m in at.markdown)
    assert "1.32×" in text and "BCBSIL PPO" in text
    assert "\\$810.08" in text                    # escaped, so st.markdown does not render LaTeX


def test_ask_page_without_key_explains_how_to_enable(app):
    at = app("Ask Claude")
    assert any("ANTHROPIC_API_KEY" in w.value for w in at.warning)
