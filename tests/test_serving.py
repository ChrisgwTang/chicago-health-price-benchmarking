"""SERVE query layer and MCP server, against a fake database (no Snowflake)."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from decimal import Decimal

import pytest

from serving import queries
from serving.db import ServeDB, connection_params, to_jsonable


class FakeDB:
    """Records every query; answers by matching the FROM table."""

    def __init__(self, chicago_available=True, tables=None):
        self.calls: list[tuple[str, dict]] = []
        self.tables = {
            "SERVE_BUILD": [{"chicago_available": chicago_available, "plans": 2,
                             "chicago_npis": 10 if chicago_available else 0,
                             "built_at": "2026-12-11T01:00:00"}],
            "SERVICE_BENCHMARK": [
                {"plan_name": "Choice-Plus_8", "billing_class": "professional", "median": 486.14},
                {"plan_name": "BCBSIL PPO", "billing_class": "professional", "median": 400.0},
                {"plan_name": "Choice-Plus_8", "billing_class": "institutional", "median": 900.0},
            ],
            "PROVIDER_LOOKUP": [{"npi": "1234567890", "rate": 99.5}],
            "CROSS_PAYER": [{"a_over_b": 0.82}],
            "COVERAGE": [
                {"fact_rows": 100, "comparable_rows": 90, "global_comparable_rows": 50,
                 "conflict_rows": 1, "date_mismatch": False},
                {"fact_rows": 100, "comparable_rows": 100, "global_comparable_rows": 60,
                 "conflict_rows": 0, "date_mismatch": True},
            ],
            "RELEASE_CHANGE": [],
        }
        if tables:
            self.tables.update(tables)

    def query(self, sql, params=None):
        self.calls.append((sql, dict(params or {})))
        for name in sorted(self.tables, key=len, reverse=True):
            if f"FROM {name}" in sql:
                return [dict(r) for r in self.tables[name]]
        raise AssertionError(f"unexpected SQL: {sql[:80]}")


# ----------------------------------------------------------------------------- validation
@pytest.mark.parametrize("code", ["70553", " 99213 ", 45378])
def test_validate_code_accepts_known(code):
    assert queries.validate_code(code) in queries.SERVICES


@pytest.mark.parametrize("code", ["12345", "70553; DROP TABLE x", "", None])
def test_validate_code_rejects_unknown(code):
    with pytest.raises(queries.InvalidArgument):
        queries.validate_code(code)


@pytest.mark.parametrize("z", ["606", "6061", "60611"])
def test_zip_prefix_ok(z):
    assert queries.validate_zip_prefix(z) == z


@pytest.mark.parametrize("z", ["60", "606111", "60a11", "60611%", "' OR 1=1"])
def test_zip_prefix_rejected(z):
    with pytest.raises(queries.InvalidArgument):
        queries.validate_zip_prefix(z)


def test_billing_class_and_limit():
    assert queries.validate_billing_class("Professional") == "professional"
    assert queries.validate_billing_class(None) is None
    with pytest.raises(queries.InvalidArgument):
        queries.validate_billing_class("facility")
    with pytest.raises(queries.InvalidArgument):
        queries.validate_billing_class(None, allow_none=False)
    assert queries.validate_limit("10") == 10
    for bad in (0, 51, "x"):
        with pytest.raises(queries.InvalidArgument):
            queries.validate_limit(bad)


def test_component_and_setting_validation():
    assert queries.validate_component("Professional_Component") == "professional_component"
    assert queries.validate_component(None) is None
    assert queries.validate_setting("OFFICE") == "office"
    for bad in ("pc", "26", "global; drop"):
        with pytest.raises(queries.InvalidArgument):
            queries.validate_component(bad)
    with pytest.raises(queries.InvalidArgument):
        queries.validate_setting("hospital")


# ----------------------------------------------------------------------------- queries
def test_every_result_carries_caveat_and_is_json():
    db = FakeDB()
    results = [
        queries.list_services(db),
        queries.benchmark_service(db, "70553"),
        queries.lookup_provider_rates(db, "45378", "60611"),
        queries.compare_payers(db, "70553"),
        queries.data_coverage(db),
        queries.release_changes(db),
    ]
    for r in results:
        assert r["caveat"] == queries.CAVEAT
        assert r["row_count"] == len(r["rows"])
        json.dumps(r)


def test_user_input_is_bound_not_formatted():
    db = FakeDB()
    queries.lookup_provider_rates(db, "45378", "60611", plan_name="Choice-Plus_8", limit=5)
    sql, params = db.calls[-1]
    assert "60611" not in sql and "Choice-Plus_8" not in sql
    assert params == {"code": "45378", "billing_class": "professional", "zip_like": "60611%",
                      "plan_name": "Choice-Plus_8", "price_component": "global", "setting": None,
                      "limit": 5}


def test_chicago_used_when_available():
    db = FakeDB(chicago_available=True)
    r = queries.benchmark_service(db, "70553", chicago_only=True)
    assert r["scope"]["geography"] == "chicago"
    assert db.calls[-1][1]["geography"] == "chicago"
    assert "note" not in r


def test_chicago_falls_back_to_national_with_note():
    db = FakeDB(chicago_available=False)
    for fn in (queries.benchmark_service, queries.compare_payers):
        r = fn(db, "70553", chicago_only=True)
        assert r["scope"]["geography"] == "national"
        assert db.calls[-1][1]["geography"] == "national"
        assert r["note"] == queries.NO_CHICAGO_NOTE


def test_compare_binds_component_and_setting():
    db = FakeDB()
    r = queries.compare_payers(db, "70553", billing_class="professional",
                               price_component="professional_component", setting="facility")
    sql, params = db.calls[-1]
    assert "price_component = %(price_component)s" in sql and "setting = %(setting)s" in sql
    assert params["price_component"] == "professional_component" and params["setting"] == "facility"
    assert r["scope"]["price_component"] == "professional_component"
    assert r["scope"]["setting"] == "facility"


def test_other_setting_is_never_compared():
    db = FakeDB()
    n_calls = len(db.calls)
    r = queries.compare_payers(db, "80053", setting="other")
    assert r["rows"] == [] and r["note"].endswith(queries.OTHER_SETTING_NOTE)
    assert not any("FROM CROSS_PAYER" in sql for sql, _ in db.calls[n_calls:])


def test_small_sample_rows_get_a_note():
    db = FakeDB(tables={"CROSS_PAYER": [
        {"setting": "office", "shared_npis": 13299, "small_sample": False},
        {"setting": "facility", "shared_npis": 6, "small_sample": True}]})
    r = queries.compare_payers(db, "80053")
    assert queries.SMALL_SAMPLE_NOTE in r["note"]
    sql = db.calls[-1][0]
    assert "small_sample" in sql and "small_sample, shared_npis DESC" in sql
    r = queries.compare_payers(FakeDB(tables={"CROSS_PAYER": [{"small_sample": False}]}), "99213")
    assert "note" not in r


def test_cross_payer_sql_skips_other_and_flags_small_samples():
    from pathlib import Path
    repo = Path(__file__).resolve().parents[1]
    build = " ".join((repo / "warehouse/build_serve.sql").read_text().split())
    cross = build[build.index("CREATE OR REPLACE TABLE CROSS_PAYER"):
                  build.index("CREATE OR REPLACE TABLE COVERAGE")]
    assert "WHERE a.setting <> 'other'" in cross
    assert "g.shared_npis < 30 AS small_sample" in cross
    assert queries.MIN_SHARED_NPIS == 30
    verify = " ".join((repo / "warehouse/verify_serve.sql").read_text().split())
    assert "'X4'" in verify and "setting = 'other'" in verify and "'X5'" in verify


def test_benchmark_ratio_never_mixes_components():
    rows = [
        {"plan_name": "A", "billing_class": "professional", "price_component": "global",
         "setting": "office", "median": 500.0},
        {"plan_name": "B", "billing_class": "professional", "price_component": "global",
         "setting": "office", "median": 800.0},
        {"plan_name": "B", "billing_class": "professional",
         "price_component": "professional_component", "setting": "facility", "median": 175.0},
    ]
    r = queries.benchmark_service(FakeDB(tables={"SERVICE_BENCHMARK": rows}), "70553")
    by = {(x["plan_name"], x["price_component"]): x["median_vs_all_plans"] for x in r["rows"]}
    assert by[("A", "global")] == round(500 / 650, 3)
    assert by[("B", "global")] == round(800 / 650, 3)
    assert by[("B", "professional_component")] == 1.0   # alone in its component


def test_benchmark_ratio_within_billing_class():
    r = queries.benchmark_service(FakeDB(), "70553", chicago_only=False)
    prof = [x for x in r["rows"] if x["billing_class"] == "professional"]
    inst = [x for x in r["rows"] if x["billing_class"] == "institutional"]
    # professional medians 486.14 and 400 -> middle 443.07; institutional alone -> 1.0
    assert {x["plan_name"]: x["median_vs_all_plans"] for x in prof} == \
        {"Choice-Plus_8": round(486.14 / 443.07, 3), "BCBSIL PPO": round(400 / 443.07, 3)}
    assert inst[0]["median_vs_all_plans"] == 1.0


def test_lookup_note_when_no_chicago():
    r = queries.lookup_provider_rates(FakeDB(chicago_available=False,
                                             tables={"PROVIDER_LOOKUP": []}), "99213", "606")
    assert "NPPES" in r["note"]


def test_coverage_totals():
    r = queries.data_coverage(FakeDB())
    t = r["totals"]
    assert t["fact_rows"] == 200
    assert t["share_comparable"] == 0.95
    assert t["share_global_comparable"] == 0.55
    assert t["share_conflict"] == 0.005
    assert t["releases_with_date_mismatch"] == 1


def test_release_changes_empty_note():
    r = queries.release_changes(FakeDB(), "70553")
    assert r["rows"] == [] and "two loaded releases" in r["note"]


def test_lookup_sort_highest_uses_descending_sql():
    db = FakeDB()
    queries.lookup_provider_rates(db, "99213", "606", sort="highest", limit=5)
    sql, params = db.calls[-1]
    assert "ORDER BY rate DESC" in sql and params["limit"] == 5
    queries.lookup_provider_rates(db, "99213", "606")
    assert "ORDER BY rate DESC" not in db.calls[-1][0]
    with pytest.raises(queries.InvalidArgument):
        queries.lookup_provider_rates(db, "99213", "606", sort="random")


# ----------------------------------------------------------------------------- db layer
def test_to_jsonable():
    assert to_jsonable(Decimal("42")) == 42 and isinstance(to_jsonable(Decimal("42")), int)
    assert to_jsonable(Decimal("486.14")) == 486.14
    assert to_jsonable(Decimal("486.00")) == 486.0
    assert to_jsonable(dt.date(2026, 12, 1)) == "2026-12-01"
    assert to_jsonable(True) is True and to_jsonable(None) is None


def test_connection_params_prefers_serve_role_and_never_leaks_schema():
    env = {"SNOWFLAKE_ACCOUNT": "acct", "SNOWFLAKE_USER": "u", "SNOWFLAKE_PASSWORD": "pw",
           "SNOWFLAKE_ROLE": "SYSADMIN", "SNOWFLAKE_SERVE_ROLE": "HP_SERVE_READER",
           "SNOWFLAKE_SCHEMA": "MART"}
    p = connection_params(env)
    assert p["role"] == "HP_SERVE_READER"
    assert p["schema"] == "SERVE"
    assert p["warehouse"] == "HP_XS" and p["database"] == "HEALTH_PRICE"


def test_connection_params_auth_modes():
    base = {"SNOWFLAKE_ACCOUNT": "a", "SNOWFLAKE_USER": "u"}
    with pytest.raises(RuntimeError):
        connection_params(base)
    with pytest.raises(RuntimeError):
        connection_params({"SNOWFLAKE_USER": "u", "SNOWFLAKE_PASSWORD": "x"})
    assert connection_params({**base, "SNOWFLAKE_AUTHENTICATOR": "externalbrowser"})[
        "authenticator"] == "externalbrowser"
    kp = connection_params({**base, "SNOWFLAKE_PRIVATE_KEY_FILE": "/k.p8", "SNOWFLAKE_PASSWORD": "x"})
    assert kp["private_key_file"] == "/k.p8" and "password" not in kp


class _Cursor:
    def __init__(self, fail):
        self.fail = fail
        self.description = [("BILLING_CODE",), ("MEDIAN",)]

    def execute(self, sql, params):
        if self.fail:
            raise ConnectionError("session expired")

    def fetchall(self):
        return [("70553", Decimal("486.14"))]

    def close(self):
        pass


class _Conn:
    def __init__(self, fail):
        self.fail = fail

    def cursor(self):
        return _Cursor(self.fail)

    def close(self):
        pass


def test_servedb_rows_reconnect_and_read_only():
    conns = iter([_Conn(fail=True), _Conn(fail=False)])
    db = ServeDB(connect_fn=lambda: next(conns))
    assert db.query("SELECT 1") == [{"billing_code": "70553", "median": 486.14}]
    with pytest.raises(ValueError):
        db.query("DELETE FROM SERVICE_BENCHMARK")
    with pytest.raises(ValueError):
        db.query("  create table x (a int)")


# ----------------------------------------------------------------------------- saved comparison
class _PgCursor:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params):
        if self.conn.fail:
            raise RuntimeError("insert failed")
        self.conn.executed.append((sql, params))

    def fetchone(self):
        return (7,)


class _PgConn:
    def __init__(self, fail=False):
        self.fail, self.executed, self.committed, self.rolled_back = fail, [], False, False

    def cursor(self):
        return _PgCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def test_save_comparison_commits_with_bound_params():
    from serving.saved import save_comparison
    conn = _PgConn()
    assert save_comparison(conn, " CP8 vs others ", "70553", {"plan_name": "Choice-Plus_8"}, "kevin") == 7
    sql, params = conn.executed[0]
    assert "INSERT INTO saved_comparison" in sql and "%s" in sql
    assert params == ("CP8 vs others", "70553", '{"plan_name": "Choice-Plus_8"}', "kevin")
    assert conn.committed and not conn.rolled_back


def test_save_comparison_validates_and_rolls_back():
    from serving.saved import save_comparison
    with pytest.raises(queries.InvalidArgument):
        save_comparison(_PgConn(), "", "70553", {}, "kevin")
    with pytest.raises(queries.InvalidArgument):
        save_comparison(_PgConn(), "x", "70553", {}, " ")
    with pytest.raises(queries.InvalidArgument):
        save_comparison(_PgConn(), "x", "11111", {}, "kevin")
    conn = _PgConn(fail=True)
    with pytest.raises(RuntimeError):
        save_comparison(conn, "x", "70553", {}, "kevin")
    assert conn.rolled_back and not conn.committed


# ----------------------------------------------------------------------------- MCP server
mcp_sdk = pytest.importorskip("mcp")


@pytest.fixture
def server(monkeypatch):
    import mcp_server.server as srv
    monkeypatch.setattr(srv, "_db", FakeDB())
    return srv


def test_mcp_lists_the_five_read_only_tools(server):
    tools = asyncio.run(server.mcp.list_tools())
    assert sorted(t.name for t in tools) == sorted(
        ["list_services", "benchmark_service", "lookup_provider_rates", "compare_payers",
         "data_coverage"])
    assert all(t.annotations.read_only_hint for t in tools)


def test_mcp_tool_returns_caveat(server):
    out = server.benchmark_service("70553", chicago_only=True)
    assert out["caveat"] == queries.CAVEAT
    assert queries.CAVEAT in server.INSTRUCTIONS


def test_mcp_bad_argument_becomes_tool_error(server):
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="Unknown service code"):
        server.benchmark_service("00000")
    with pytest.raises(ToolError, match="zip_prefix"):
        server.lookup_provider_rates("45378", "abc")
