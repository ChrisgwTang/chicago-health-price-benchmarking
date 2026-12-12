"""The questions the app and Claude can ask, as fixed, parameterized SQL over SERVE.

Every function validates its arguments, binds them as parameters (no string
formatting of user input into SQL) and returns a dict with the rows plus the scope
caveat, so the caller (Streamlit or Claude) always has the caveat next to the numbers.
`db` is anything with .query(sql, params) -> list[dict], normally serving.db.ServeDB.

Every price carries a price_component (what it pays for) and a setting (where), set
in warehouse/build_serve.sql, and comparisons only ever pair the same component and
setting: UHC/UMR marks imaging components with modifiers 26/TC, BCBSIL by place of
service, so comparing "no modifier" prices would compare different things.
"""
from __future__ import annotations

import re
from statistics import median
from typing import Any, Protocol

CAVEAT = ("Published negotiated rates from UMR and BCBSIL Transparency in Coverage files "
          "only; not a patient's bill and not the whole Chicago market.")

SERVICES = {
    "70553": "MRI brain without then with contrast",
    "73721": "MRI lower-extremity joint (e.g. knee) without contrast",
    "45378": "Colonoscopy, diagnostic",
    "80053": "Comprehensive metabolic panel",
    "99213": "Office visit, established patient, low complexity",
}
BILLING_CLASSES = ("professional", "institutional")
PRICE_COMPONENTS = {
    "global": "Global: the whole service (for imaging: read + scan)",
    "professional_component": "Professional component: the physician's read and report only",
    "technical_component": "Technical component: the scan only (equipment, staff)",
    "facility_fee": "Facility fee: the hospital / facility claim (institutional)",
}
SETTINGS = {
    "office": "Office (POS 11)",
    "facility": "Hospital / facility (POS 19, 21, 22, 23, 24)",
    "independent_lab": "Independent laboratory (POS 81)",
    "other": "Other or unspecified place of service",
}
MAX_ROWS = 50
MIN_SHARED_NPIS = 30   # CROSS_PAYER.small_sample = shared_npis below this (build_serve.sql)
NOT_COMPARED_SETTINGS = ("other",)
OTHER_SETTING_NOTE = ("Prices at 'other' places of service are not compared across insurers: the "
                      "setting mixes payer-specific codes (e.g. UHC CSTM-00) whose price tier "
                      "cannot be matched. Use office, facility or independent_lab.")
SMALL_SAMPLE_NOTE = (f"Rows with small_sample = true have fewer than {MIN_SHARED_NPIS} shared "
                     "providers; treat their ratios as anecdotal, not as a finding.")

PRICE_DEFINITION = (
    "Fee-for-service, dollar-valued prices from the latest release of each plan; one price per "
    "provider group (TIN + NPI set) per price component and setting. Professional and "
    "institutional claims, price components (global / professional component / technical "
    "component / facility fee) and settings (office / facility / independent lab / other) are "
    "never mixed. UHC marks imaging components with modifiers 26/TC; BCBSIL by place of "
    "service (facility = professional component, office = global).")
NO_CHICAGO_NOTE = ("Chicago filter not available yet: NPPES provider locations are not loaded, "
                   "so these are national rates for the same plans.")


class Database(Protocol):
    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]: ...


class InvalidArgument(ValueError):
    """Bad input from the user or from Claude; the message says what is allowed."""


# --------------------------------------------------------------------------- validation
def validate_code(code: Any) -> str:
    value = str(code).strip()
    if value not in SERVICES:
        allowed = ", ".join(f"{c} ({label})" for c, label in SERVICES.items())
        raise InvalidArgument(f"Unknown service code {code!r}. Use one of: {allowed}.")
    return value


def _validate_choice(value: Any, choices, name: str, allow_none: bool) -> str | None:
    if value is None or str(value).strip() == "":
        if allow_none:
            return None
        raise InvalidArgument(f"{name} is required: one of {', '.join(choices)}.")
    out = str(value).strip().lower()
    if out not in choices:
        raise InvalidArgument(f"{name} must be one of {', '.join(choices)}.")
    return out


def validate_billing_class(billing_class: Any, allow_none: bool = True) -> str | None:
    return _validate_choice(billing_class, BILLING_CLASSES, "billing_class", allow_none)


def validate_component(price_component: Any, allow_none: bool = True) -> str | None:
    return _validate_choice(price_component, tuple(PRICE_COMPONENTS), "price_component", allow_none)


def validate_setting(setting: Any, allow_none: bool = True) -> str | None:
    return _validate_choice(setting, tuple(SETTINGS), "setting", allow_none)


def validate_zip_prefix(zip_prefix: Any) -> str:
    value = str(zip_prefix).strip()
    if not re.fullmatch(r"\d{3,5}", value):
        raise InvalidArgument("zip_prefix must be 3 to 5 digits, e.g. 606 or 60611.")
    return value


def validate_limit(limit: Any) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        raise InvalidArgument(f"limit must be a whole number from 1 to {MAX_ROWS}.") from None
    if not 1 <= value <= MAX_ROWS:
        raise InvalidArgument(f"limit must be from 1 to {MAX_ROWS}.")
    return value


def validate_plan(plan_name: Any) -> str | None:
    if plan_name is None or str(plan_name).strip() == "":
        return None
    value = str(plan_name).strip()
    if not re.fullmatch(r"[\w .()&/+-]{1,120}", value):
        raise InvalidArgument("plan_name has unexpected characters.")
    return value


# --------------------------------------------------------------------------- SQL
SQL_BUILD = "SELECT * FROM SERVE_BUILD"

SQL_SERVICES = """
SELECT billing_code, service_label, billing_class,
       LISTAGG(DISTINCT price_component, ', ') WITHIN GROUP (ORDER BY price_component)
         AS price_components,
       LISTAGG(DISTINCT setting, ', ') WITHIN GROUP (ORDER BY setting) AS settings,
       COUNT(DISTINCT plan_sk) AS plans,
       COUNT(DISTINCT payer_code) AS payers,
       MAX(release_date) AS latest_release
FROM SERVICE_BENCHMARK
WHERE geography = 'national'
GROUP BY billing_code, service_label, billing_class
ORDER BY billing_code, billing_class
"""

SQL_PLANS = """
SELECT DISTINCT payer_code, payer_name, plan_name, network_name, administrator, release_date
FROM SERVICE_BENCHMARK
ORDER BY payer_code, plan_name
"""

SQL_BENCHMARK = """
SELECT geography, payer_code, payer_name, plan_name, network_name, release_date, date_mismatch,
       billing_code, service_label, billing_class, price_component, setting, component_source,
       provider_groups, rate_min, p10, p25, median, p75, p90, rate_max, p90_over_p10
FROM SERVICE_BENCHMARK
WHERE billing_code = %(code)s
  AND geography = %(geography)s
  AND (%(billing_class)s IS NULL OR billing_class = %(billing_class)s)
  AND (%(price_component)s IS NULL OR price_component = %(price_component)s)
  AND (%(setting)s IS NULL OR setting = %(setting)s)
ORDER BY billing_class, price_component, setting, median
"""

SQL_LOOKUP = """
SELECT payer_name, plan_name, network_name, release_date, billing_code, service_label, billing_class,
       price_component, setting,
       npi, provider_name, entity_type, primary_taxonomy, practice_city, practice_zip,
       rate, chicago_npi_median, pct_vs_chicago_median, chicago_percentile,
       rank_in_zip, providers_in_zip
FROM PROVIDER_LOOKUP
WHERE billing_code = %(code)s
  AND billing_class = %(billing_class)s
  AND practice_zip LIKE %(zip_like)s
  AND (%(price_component)s IS NULL OR price_component = %(price_component)s)
  AND (%(setting)s IS NULL OR setting = %(setting)s)
  AND (%(plan_name)s IS NULL OR plan_name = %(plan_name)s)
ORDER BY rate, provider_name, plan_name
LIMIT %(limit)s
"""
# Same query, highest prices first (sort direction cannot be a bound parameter)
SQL_LOOKUP_DESC = SQL_LOOKUP.replace("ORDER BY rate, provider_name", "ORDER BY rate DESC, provider_name")

SQL_COMPARE = """
SELECT geography, billing_code, service_label, billing_class, price_component, setting,
       payer_a_name, plan_a_name, network_a, payer_b_name, plan_b_name, network_b,
       shared_npis, npis_a, npis_b, share_of_a_shared,
       median_a, median_b, a_over_b, median_of_ratios,
       share_a_cheaper, share_b_cheaper, share_same_price, small_sample
FROM CROSS_PAYER
WHERE billing_code = %(code)s
  AND geography = %(geography)s
  AND (%(billing_class)s IS NULL OR billing_class = %(billing_class)s)
  AND (%(price_component)s IS NULL OR price_component = %(price_component)s)
  AND (%(setting)s IS NULL OR setting = %(setting)s)
ORDER BY billing_class, price_component, setting, small_sample, shared_npis DESC
"""

SQL_COVERAGE = """
SELECT payer_code, payer_name, plan_name, network_name, release_date, last_updated_on,
       date_mismatch, is_latest_release, source_files, fact_rows, source_rows,
       comparable_rows, global_comparable_rows, conflict_rows,
       share_comparable, share_global_comparable, share_conflict,
       benchmark_rows, unresolved_component_rows, other_modifier_rows,
       provider_groups, npis, npis_with_attrs, chicago_npis, chicago_fact_rows
FROM COVERAGE
ORDER BY payer_code, plan_name, release_date
"""

SQL_RELEASE_CHANGE = """
SELECT payer_code, plan_name, network_name, prev_release_date, cur_release_date,
       billing_code, service_label, billing_class, prev_rows, cur_rows, matched_rows,
       unchanged_rows, increased_rows, decreased_rows, added_rows, dropped_rows,
       share_unchanged, median_change_when_changed, prev_median, cur_median
FROM RELEASE_CHANGE
WHERE (%(code)s IS NULL OR billing_code = %(code)s)
ORDER BY plan_name, billing_code, billing_class
"""


# --------------------------------------------------------------------------- helpers
def _result(rows: list[dict[str, Any]], scope: dict[str, Any], note: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"caveat": CAVEAT, "scope": scope, "row_count": len(rows), "rows": rows}
    if note:
        out["note"] = note
    return out


def build_info(db: Database) -> dict[str, Any]:
    rows = db.query(SQL_BUILD)
    return rows[0] if rows else {}


def resolve_geography(db: Database, chicago_only: bool) -> tuple[str, str | None]:
    """'chicago' when asked for and available, else 'national' plus a note saying why."""
    if not chicago_only:
        return "national", None
    if build_info(db).get("chicago_available"):
        return "chicago", None
    return "national", NO_CHICAGO_NOTE


def _join_notes(*notes: str | None) -> str | None:
    kept = [n for n in notes if n]
    return " ".join(kept) if kept else None


# --------------------------------------------------------------------------- questions
def list_services(db: Database) -> dict[str, Any]:
    rows = db.query(SQL_SERVICES)
    info = build_info(db)
    scope = {"price_definition": PRICE_DEFINITION,
             "price_components": PRICE_COMPONENTS, "settings": SETTINGS,
             "chicago_available": bool(info.get("chicago_available")),
             "plans_loaded": info.get("plans"), "built_at": info.get("built_at")}
    return _result(rows, scope)


def list_plans(db: Database) -> list[dict[str, Any]]:
    return db.query(SQL_PLANS)


def benchmark_service(db: Database, code: Any, chicago_only: bool = True,
                      billing_class: Any = None, price_component: Any = None,
                      setting: Any = None) -> dict[str, Any]:
    code = validate_code(code)
    billing_class = validate_billing_class(billing_class)
    price_component = validate_component(price_component)
    setting = validate_setting(setting)
    geography, note = resolve_geography(db, bool(chicago_only))
    rows = db.query(SQL_BENCHMARK, {"code": code, "geography": geography,
                                    "billing_class": billing_class,
                                    "price_component": price_component, "setting": setting})
    # Each plan's median relative to the median of all plans' medians, like for like
    groups: dict[tuple, list[float]] = {}
    key = lambda r: (r.get("billing_class"), r.get("price_component"), r.get("setting"))  # noqa: E731
    for r in rows:
        if r.get("median") is not None:
            groups.setdefault(key(r), []).append(float(r["median"]))
    for r in rows:
        meds = groups.get(key(r))
        if meds and r.get("median") is not None:
            mid = median(meds)
            r["median_vs_all_plans"] = round(float(r["median"]) / mid, 3) if mid else None
    scope = {"service": SERVICES[code], "billing_code": code, "geography": geography,
             "billing_class": billing_class or "all", "price_component": price_component or "all",
             "setting": setting or "all", "price_definition": PRICE_DEFINITION,
             "compare_note": "Compare plans only within the same billing_class, "
                             "price_component and setting."}
    return _result(rows, scope, note)


def lookup_provider_rates(db: Database, code: Any, zip_prefix: Any,
                          billing_class: Any = "professional", plan_name: Any = None,
                          limit: Any = 20, price_component: Any = "global",
                          setting: Any = None, sort: Any = "lowest") -> dict[str, Any]:
    code = validate_code(code)
    zip_prefix = validate_zip_prefix(zip_prefix)
    sort = _validate_choice(sort, ("lowest", "highest"), "sort", allow_none=False)
    billing_class = validate_billing_class(billing_class, allow_none=False)
    price_component = validate_component(price_component)
    setting = validate_setting(setting)
    plan_name = validate_plan(plan_name)
    limit = validate_limit(limit)
    note = None
    if not build_info(db).get("chicago_available"):
        note = ("No Chicago provider locations loaded yet (NPPES pending), so there are no "
                "provider-level results to show.")
    rows = db.query(SQL_LOOKUP if sort == "lowest" else SQL_LOOKUP_DESC,
                    {"code": code, "billing_class": billing_class,
                                 "zip_like": zip_prefix + "%", "plan_name": plan_name,
                                 "price_component": price_component, "setting": setting,
                                 "limit": limit})
    if not rows and note is None:
        note = (f"No Chicago providers with a published {billing_class} "
                f"{price_component or ''} price in ZIP {zip_prefix}*.").replace("  ", " ")
    scope = {"service": SERVICES[code], "billing_code": code, "zip_prefix": zip_prefix,
             "billing_class": billing_class, "price_component": price_component or "all",
             "setting": setting or "all", "plan_name": plan_name or "all plans",
             "sort": sort, "geography": "chicago", "price_definition": PRICE_DEFINITION,
             "rank_note": "rank_in_zip and chicago_percentile are within the same plan, "
                          "service, billing class, price component and setting; 1 = lowest price."}
    return _result(rows, scope, note)


def compare_payers(db: Database, code: Any, chicago_only: bool = True,
                   billing_class: Any = None, price_component: Any = None,
                   setting: Any = None) -> dict[str, Any]:
    code = validate_code(code)
    billing_class = validate_billing_class(billing_class)
    price_component = validate_component(price_component)
    setting = validate_setting(setting)
    geography, geo_note = resolve_geography(db, bool(chicago_only))
    if setting in NOT_COMPARED_SETTINGS:
        rows: list[dict[str, Any]] = []
        empty_note = OTHER_SETTING_NOTE
    else:
        rows = db.query(SQL_COMPARE, {"code": code, "geography": geography,
                                      "billing_class": billing_class,
                                      "price_component": price_component, "setting": setting})
        empty_note = None if rows else ("No plan pairs from two different payers price the same "
                                        "providers with the same price component and setting.")
    small_note = SMALL_SAMPLE_NOTE if any(r.get("small_sample") for r in rows) else None
    scope = {"service": SERVICES[code], "billing_code": code, "geography": geography,
             "billing_class": billing_class or "all", "price_component": price_component or "all",
             "setting": setting or "all", "price_definition": PRICE_DEFINITION,
             "method": "Matched providers: only NPIs priced by both plans for the same price "
                       "component and setting. a_over_b is the plan A median / plan B median over "
                       "those NPIs; median_of_ratios is the median of each NPI's A/B ratio "
                       "(prefer it); share_a_cheaper is the share of shared NPIs where plan A's "
                       "price is lower. Setting 'other' is never compared; small_sample marks "
                       f"pairs with fewer than {MIN_SHARED_NPIS} shared NPIs."}
    return _result(rows, scope, _join_notes(geo_note, empty_note, small_note))


def data_coverage(db: Database) -> dict[str, Any]:
    rows = db.query(SQL_COVERAGE)
    info = build_info(db)
    fact = sum(r.get("fact_rows") or 0 for r in rows)
    comparable = sum(r.get("comparable_rows") or 0 for r in rows)
    global_comp = sum(r.get("global_comparable_rows") or 0 for r in rows)
    conflicts = sum(r.get("conflict_rows") or 0 for r in rows)
    totals = {
        "plan_releases": len(rows),
        "fact_rows": fact,
        "share_comparable": round(comparable / fact, 4) if fact else None,
        "share_global_comparable": round(global_comp / fact, 4) if fact else None,
        "share_conflict": round(conflicts / fact, 4) if fact else None,
        "unresolved_component_rows": sum(r.get("unresolved_component_rows") or 0 for r in rows),
        "releases_with_date_mismatch": sum(1 for r in rows if r.get("date_mismatch")),
        "split_services": info.get("split_services"),
        "chicago_available": bool(info.get("chicago_available")),
        "chicago_npis": info.get("chicago_npis"),
        "built_at": info.get("built_at"),
    }
    scope = {"what": "One row per loaded plan x release (MART fact rows, all releases). "
                     "unresolved_component_rows are imaging prices whose component cannot be "
                     "told from the file (no modifier, place of service other than office or "
                     "facility); they are left out of every benchmark."}
    out = _result(rows, scope)
    out["totals"] = totals
    return out


def release_changes(db: Database, code: Any = None) -> dict[str, Any]:
    code = validate_code(code) if code not in (None, "") else None
    rows = db.query(SQL_RELEASE_CHANGE, {"code": code})
    note = None if rows else "No plan has two loaded releases yet."
    scope = {"billing_code": code or "all",
             "method": "Comparable fact rows matched on provider group, service, class, place of "
                       "service, negotiated type and modifiers between consecutive releases."}
    return _result(rows, scope, note)
