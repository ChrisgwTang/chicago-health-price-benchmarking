"""MCP server: lets Claude explore the SERVE layer with five narrow, read-only tools.

Run (stdio, for Claude Desktop):   .venv/bin/python mcp_server/server.py
The folder is mcp_server/, not mcp/, so it cannot shadow the `mcp` SDK package.

Connects with the read-only role from warehouse/serve_role.sql (SNOWFLAKE_SERVE_ROLE),
which can only SELECT from HEALTH_PRICE.SERVE. Every tool returns the scope caveat with
its rows, and the server instructions ask Claude to repeat it. Nothing is written to
stdout except MCP protocol messages.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:          # so `python mcp_server/server.py` finds serving/
    sys.path.insert(0, str(REPO_ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from serving import queries  # noqa: E402
from serving.db import ServeDB  # noqa: E402

log = logging.getLogger("chicago-health-prices")

INSTRUCTIONS = f"""\
You can query published negotiated prices for five outpatient services, built from
UnitedHealthcare/UMR and Blue Cross and Blue Shield of Illinois Transparency in Coverage files.

Services (CPT): {", ".join(f"{c} = {label}" for c, label in queries.SERVICES.items())}.

Every price has a price_component and a setting, and comparisons are only valid within
the same billing_class, price_component and setting:
- price_component: global (whole service; for imaging read + scan), professional_component
  (physician's read only), technical_component (scan only), facility_fee (institutional claim).
- setting: office, facility (hospital / ASC), independent_lab, other.
Insurers label imaging components differently: UHC/UMR uses modifiers 26/TC, BCBSIL uses
the place of service (facility = professional component, office = global). The tools already
align them, so never compare a professional_component price with a global price.

How to answer well:
- Start with list_services if you are unsure what is loaded.
- "Is network X competitive?" -> benchmark_service (all networks) and compare_payers
  (same providers, two insurers). Prefer compare_payers for insurer-vs-insurer claims,
  because it only compares NPIs that both insurers price, and quote median_of_ratios.
  Rows with small_sample = true (< 30 shared providers) are anecdotal, not findings.
  Prices at setting 'other' are never compared across insurers.
- For imaging (70553, 73721) report global (office) and professional_component (facility)
  separately. For office visits compare office with office and facility with facility.
- "Cheapest providers near ZIP" -> lookup_provider_rates (defaults to global prices).
- Never mix professional and institutional prices; say which one you are quoting.
- If a result has a "note", tell the user (for example when Chicago data is not loaded
  and national rates are shown instead).
- Always end with the caveat returned by the tool: {queries.CAVEAT}
"""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                            idempotent_hint=True, open_world_hint=False)

mcp = MCPServer(name="chicago-health-prices", instructions=INSTRUCTIONS)

_db: ServeDB | None = None


def get_db() -> ServeDB:
    global _db
    if _db is None:
        _db = ServeDB()
    return _db


def _call(fn, *args, **kwargs) -> dict:
    try:
        return fn(get_db(), *args, **kwargs)
    except queries.InvalidArgument as exc:
        raise ToolError(str(exc)) from exc
    except RuntimeError as exc:             # missing .env settings
        raise ToolError(f"Server is not configured: {exc}") from exc
    except Exception as exc:                # Snowflake down, role missing, ...
        # Full detail goes to stderr (Claude Desktop's MCP log), not to the model:
        # driver messages can contain account identifiers.
        log.exception("tool %s failed", getattr(fn, "__name__", fn))
        raise ToolError(f"Could not query the SERVE layer ({type(exc).__name__}). "
                        "Check the MCP server log.") from exc


@mcp.tool(annotations=READ_ONLY)
def list_services() -> dict:
    """List the services (CPT codes) and billing classes that have benchmark prices,
    with how many plans and payers cover each, and whether Chicago data is loaded."""
    return _call(queries.list_services)


@mcp.tool(annotations=READ_ONLY)
def benchmark_service(code: str, chicago_only: bool = True, billing_class: str | None = None,
                      price_component: str | None = None, setting: str | None = None) -> dict:
    """Price distribution (p10, p25, median, p75, p90) of one service for every loaded
    network/plan, from the latest release of each plan, one row per billing class x
    price component x setting.

    Args:
        code: CPT code, one of 70553, 73721, 45378, 80053, 99213.
        chicago_only: True = providers with a Chicago practice location (falls back to
            national, with a note, if Chicago locations are not loaded yet).
        billing_class: "professional" or "institutional"; omit for both (never mixed).
        price_component: "global", "professional_component", "technical_component" or
            "facility_fee"; omit for all (never mixed).
        setting: "office", "facility", "independent_lab" or "other"; omit for all.
    """
    return _call(queries.benchmark_service, code, chicago_only=chicago_only,
                 billing_class=billing_class, price_component=price_component, setting=setting)


@mcp.tool(annotations=READ_ONLY)
def lookup_provider_rates(code: str, zip_prefix: str, billing_class: str = "professional",
                          plan_name: str | None = None, limit: int = 20,
                          price_component: str = "global", setting: str | None = None) -> dict:
    """Chicago providers (NPIs) near a ZIP code with the lowest published price for one
    service, with each provider's rank in its ZIP and position vs the Chicago median.

    Args:
        code: CPT code, one of 70553, 73721, 45378, 80053, 99213.
        zip_prefix: 3-5 digits, e.g. "60611" or "606".
        billing_class: "professional" (physician) or "institutional" (facility).
        plan_name: optional, limit to one plan, e.g. "Choice-Plus_8".
        limit: rows to return, 1-50.
        price_component: "global" (default: the whole service), "professional_component",
            "technical_component" or "facility_fee".
        setting: optional, "office", "facility", "independent_lab" or "other".
    """
    return _call(queries.lookup_provider_rates, code, zip_prefix, billing_class=billing_class,
                 plan_name=plan_name, limit=limit, price_component=price_component,
                 setting=setting)


@mcp.tool(annotations=READ_ONLY)
def compare_payers(code: str, chicago_only: bool = True, billing_class: str | None = None,
                   price_component: str | None = None, setting: str | None = None) -> dict:
    """Compare two insurers on the SAME providers for one service, like for like (same
    billing class, price component and setting): how many NPIs both price, each insurer's
    median over those NPIs, the ratio (a_over_b, plan A / plan B), the median of per-NPI
    ratios, and how often each is cheaper. Plan A is BCBSIL when BCBSIL is one of the pair.

    Args:
        code: CPT code, one of 70553, 73721, 45378, 80053, 99213.
        chicago_only: True = Chicago NPIs only (falls back to national, with a note).
        billing_class: "professional" or "institutional"; omit for both (never mixed).
        price_component: "global", "professional_component", "technical_component" or
            "facility_fee"; omit for all (each row is one component).
        setting: "office", "facility" or "independent_lab"; omit for all. "other" is
            never compared across insurers (returns no rows and a note).
    """
    return _call(queries.compare_payers, code, chicago_only=chicago_only,
                 billing_class=billing_class, price_component=price_component, setting=setting)


@mcp.tool(annotations=READ_ONLY)
def data_coverage() -> dict:
    """How much of the loaded data supports a valid comparison: per plan and release,
    fact rows, share comparable (dollar-valued), share with conflicting published rates,
    provider counts, Chicago providers, and release-date mismatches."""
    return _call(queries.data_coverage)


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
