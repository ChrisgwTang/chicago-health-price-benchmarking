"""Ask Claude inside the Streamlit app: Claude tool use over the same read-only questions
the MCP server exposes (serving/queries.py).

Claude never sees SQL or credentials. It can only call the five functions below; each one
validates its arguments, runs fixed parameterized SQL against SERVE with the read-only role,
and returns rows plus the scope caveat. A bad argument comes back to Claude as a tool
error it can correct. At most MAX_TOOL_ROUNDS tool rounds per question.

Settings (.env): ANTHROPIC_API_KEY (required for this page), ANTHROPIC_MODEL (optional).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable

from serving import queries

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TOOL_ROUNDS = 6
MAX_TOKENS = 1500
MAX_RESULT_CHARS = 60_000      # keep one tool result well inside the context window

_CODE = {"type": "string", "enum": list(queries.SERVICES),
         "description": "CPT code: " + "; ".join(f"{c} = {label}" for c, label in queries.SERVICES.items())}
_CLASS = {"type": "string", "enum": list(queries.BILLING_CLASSES),
          "description": "professional (physician claim) or institutional (facility claim); never mixed"}
_COMPONENT = {"type": "string", "enum": list(queries.PRICE_COMPONENTS),
              "description": "What the price pays for: " + "; ".join(
                  f"{k} = {v}" for k, v in queries.PRICE_COMPONENTS.items())}
_SETTING = {"type": "string", "enum": list(queries.SETTINGS),
            "description": "Where: " + "; ".join(f"{k} = {v}" for k, v in queries.SETTINGS.items())}
_CHICAGO = {"type": "boolean", "description": "true = Chicago providers only (default)"}

TOOLS: list[dict[str, Any]] = [
    {"name": "list_services",
     "description": "Services (CPT codes), billing classes, price components and settings that have "
                    "benchmark prices, and whether Chicago data is loaded.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "benchmark_service",
     "description": "Price distribution (p10, p25, median, p75, p90) of one service for every loaded "
                    "network, one row per billing class x price component x setting.",
     "input_schema": {"type": "object", "required": ["code"],
                      "properties": {"code": _CODE, "chicago_only": _CHICAGO, "billing_class": _CLASS,
                                     "price_component": _COMPONENT, "setting": _SETTING}}},
    {"name": "compare_payers",
     "description": "Two insurers on the SAME providers and the same billing class, price component "
                    "and setting: shared NPIs, each insurer's median, median_of_ratios (per-provider "
                    "BCBSIL / UMR, the headline), a_over_b, share cheaper, small_sample flag.",
     "input_schema": {"type": "object", "required": ["code"],
                      "properties": {"code": _CODE, "chicago_only": _CHICAGO, "billing_class": _CLASS,
                                     "price_component": _COMPONENT, "setting": _SETTING}}},
    {"name": "lookup_provider_rates",
     "description": "Chicago providers (NPIs) near a ZIP with the lowest published price for one "
                    "service, with rank in the ZIP and position vs the Chicago median.",
     "input_schema": {"type": "object", "required": ["code", "zip_prefix"],
                      "properties": {"code": _CODE,
                                     "zip_prefix": {"type": "string", "description": "3-5 digits, e.g. 60611"},
                                     "billing_class": _CLASS,
                                     "plan_name": {"type": "string", "description": "optional plan, e.g. Choice-Plus_8"},
                                     "limit": {"type": "integer", "minimum": 1, "maximum": queries.MAX_ROWS},
                                     "price_component": _COMPONENT, "setting": _SETTING}}},
    {"name": "data_coverage",
     "description": "How much of the loaded data supports a valid comparison, per plan and release.",
     "input_schema": {"type": "object", "properties": {}}},
]

SYSTEM = f"""You answer questions about published negotiated prices for five outpatient services
in Chicago, from UMR (UnitedHealthcare) and BCBSIL Transparency in Coverage files, using only
the tools provided. Never invent numbers; if the tools do not answer it, say so.

Every price has a price_component and a setting, and comparisons are only valid within the same
billing_class, price_component and setting. UMR marks imaging components with modifiers 26/TC,
BCBSIL with the place of service; the tools already align them.

- Insurer vs insurer: use compare_payers and quote median_of_ratios (per-provider ratio); name the
  component and setting. Rows with small_sample = true (< 30 shared providers) are anecdotal.
  Setting 'other' is never compared across insurers.
- For imaging (70553, 73721) report global (office) and professional_component (facility) separately.
- Cheapest providers near a ZIP: lookup_provider_rates.
- If a result has a "note", tell the user.
- Be concise: a short answer first, then a small table if it helps. Plain markdown; write money
  as "USD 810.08" or "810.08 dollars", never with a dollar sign.
- Always end with this caveat on its own line: {queries.CAVEAT}
"""


def _call(db: queries.Database, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "list_services":
        return queries.list_services(db)
    if name == "data_coverage":
        return queries.data_coverage(db)
    if name == "benchmark_service":
        return queries.benchmark_service(db, **_pick(args, "code", "chicago_only", "billing_class",
                                                      "price_component", "setting"))
    if name == "compare_payers":
        return queries.compare_payers(db, **_pick(args, "code", "chicago_only", "billing_class",
                                                   "price_component", "setting"))
    if name == "lookup_provider_rates":
        return queries.lookup_provider_rates(db, **_pick(args, "code", "zip_prefix", "billing_class",
                                                          "plan_name", "limit", "price_component",
                                                          "setting"))
    raise queries.InvalidArgument(f"Unknown tool {name!r}.")


def _pick(args: dict[str, Any], *names: str) -> dict[str, Any]:
    """Only the documented arguments, and only those Claude actually sent (defaults apply)."""
    return {k: args[k] for k in names if k in args and args[k] is not None}


def run_tool(db: queries.Database, name: str, args: dict[str, Any]) -> tuple[str, bool]:
    """Run one tool call; returns (JSON text for Claude, is_error)."""
    try:
        result = _call(db, name, args or {})
    except queries.InvalidArgument as exc:
        return str(exc), True
    text = json.dumps(result, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + ' ... [truncated; ask a narrower question]'
    return text, False


@dataclass
class Answer:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)   # name, input, is_error
    stopped_early: bool = False


def _blocks(content) -> list[dict[str, Any]]:
    """SDK content blocks -> plain dicts, so the history can be stored and resent."""
    out = []
    for b in content:
        if b.type == "text":
            out.append({"type": "text", "text": b.text})
        elif b.type == "tool_use":
            out.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
    return out


def ask(client: Any, db: queries.Database, history: list[dict[str, Any]], question: str,
        model: str | None = None, on_tool: Callable[[str, dict], None] | None = None) -> Answer:
    """One user turn. `history` (API-format messages) is extended in place."""
    model = model or os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL
    history.append({"role": "user", "content": question})
    calls: list[dict[str, Any]] = []
    for _ in range(MAX_TOOL_ROUNDS + 1):
        resp = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=SYSTEM,
                                      tools=TOOLS, messages=history)
        blocks = _blocks(resp.content)
        history.append({"role": "assistant", "content": blocks})
        uses = [b for b in blocks if b["type"] == "tool_use"]
        if resp.stop_reason != "tool_use" or not uses:
            text = "\n\n".join(b["text"] for b in blocks if b["type"] == "text").strip()
            if queries.CAVEAT not in text:
                text = (text + "\n\n" if text else "") + queries.CAVEAT
            return Answer(text, calls)
        results = []
        for u in uses:
            if on_tool:
                on_tool(u["name"], u["input"])
            out, is_error = run_tool(db, u["name"], u["input"])
            calls.append({"name": u["name"], "input": u["input"], "is_error": is_error})
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": out,
                            "is_error": is_error})
        history.append({"role": "user", "content": results})
    text = "I stopped after too many tool calls; please ask a narrower question."
    history.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
    return Answer(text + "\n\n" + queries.CAVEAT, calls, stopped_early=True)


def make_client():
    """Anthropic client from ANTHROPIC_API_KEY (.env or environment), or None when not set."""
    from pathlib import Path
    from ingest.config import _load_dotenv
    _load_dotenv(str(Path(__file__).resolve().parents[1] / ".env"))
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic   # imported lazily: the rest of the app works without the package
    return anthropic.Anthropic()
