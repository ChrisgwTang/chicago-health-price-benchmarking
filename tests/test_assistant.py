"""Ask Claude page logic (serving/assistant.py) against a scripted fake Claude client and a
fake SERVE database: no network, no API key, no Snowflake."""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from serving import assistant, queries


class FakeDB:
    def __init__(self):
        self.calls = []

    def query(self, sql, params=None):
        self.calls.append((sql, dict(params or {})))
        if "FROM SERVE_BUILD" in sql:
            return [{"chicago_available": True, "plans": 3}]
        if "FROM CROSS_PAYER" in sql:
            return [{"price_component": "global", "setting": "office", "shared_npis": 9844,
                     "median_of_ratios": 1.323, "small_sample": False}]
        return []


def text(t):
    return NS(type="text", text=t)


def tool(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


class FakeClient:
    """Returns the scripted responses in order and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        return self.responses.pop(0)


def test_tool_round_then_answer_keeps_history_and_caveat():
    client = FakeClient(
        NS(stop_reason="tool_use", content=[text("Checking."), tool("t1", "compare_payers",
                                                                   {"code": "70553", "setting": "office"})]),
        NS(stop_reason="end_turn", content=[text("BCBSIL pays 1.32x UMR (global, office).")]),
    )
    db, history = FakeDB(), []
    ans = assistant.ask(client, db, history, "Compare MRI", model="test-model")

    assert ans.text.startswith("BCBSIL pays 1.32x") and ans.text.endswith(queries.CAVEAT)
    assert ans.tool_calls == [{"name": "compare_payers", "input": {"code": "70553", "setting": "office"},
                               "is_error": False}]
    # the SERVE query got the validated, bound arguments
    sql, params = db.calls[-1]
    assert "FROM CROSS_PAYER" in sql and params["code"] == "70553" and params["setting"] == "office"
    # second request carried the tool result back to Claude
    second = client.requests[1]
    assert second["model"] == "test-model" and second["tools"] == assistant.TOOLS
    result_msg = second["messages"][-1]
    assert result_msg["role"] == "user" and result_msg["content"][0]["tool_use_id"] == "t1"
    assert "1.323" in result_msg["content"][0]["content"]
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]


def test_bad_argument_goes_back_to_claude_as_tool_error():
    client = FakeClient(
        NS(stop_reason="tool_use", content=[tool("t1", "compare_payers", {"code": "12345"})]),
        NS(stop_reason="end_turn", content=[text("That code is not loaded. " + queries.CAVEAT)]),
    )
    ans = assistant.ask(client, FakeDB(), [], "q", model="m")
    assert ans.tool_calls[0]["is_error"] is True
    err = client.requests[1]["messages"][-1]["content"][0]
    assert err["is_error"] is True and "Unknown service code" in err["content"]
    assert ans.text.count(queries.CAVEAT) == 1          # not appended twice


def test_unknown_tool_and_undocumented_arguments_are_refused():
    out, is_error = assistant.run_tool(FakeDB(), "drop_table", {})
    assert is_error and "Unknown tool" in out
    db = FakeDB()
    assistant.run_tool(db, "compare_payers", {"code": "70553", "sql": "DELETE FROM X"})
    assert all("DELETE" not in sql for sql, _ in db.calls)


def test_tool_round_limit_stops_the_loop():
    loop = NS(stop_reason="tool_use", content=[tool("t", "list_services", {})])
    client = FakeClient(*[loop] * (assistant.MAX_TOOL_ROUNDS + 1))
    history = []
    ans = assistant.ask(client, FakeDB(), history, "q", model="m")
    assert ans.stopped_early and ans.text.endswith(queries.CAVEAT)
    assert len(client.requests) == assistant.MAX_TOOL_ROUNDS + 1
    assert history[-1]["role"] == "assistant"            # next question keeps roles alternating


def test_tools_match_the_query_layer():
    names = {t["name"] for t in assistant.TOOLS}
    assert names == {"list_services", "benchmark_service", "compare_payers", "lookup_provider_rates",
                     "data_coverage"}
    by_name = {t["name"]: t for t in assistant.TOOLS}
    assert by_name["compare_payers"]["input_schema"]["properties"]["code"]["enum"] == list(queries.SERVICES)
    assert queries.CAVEAT in assistant.SYSTEM


def test_no_api_key_means_no_client(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("ingest.config._load_dotenv", lambda path: None)
    assert assistant.make_client() is None
