"""Ask Claude over MCP (serving/mcp_chat.py): the tool loop with a fake Claude and a fake
MCP session, plus the real MCP server's tool list over stdio (no Snowflake, no network)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("mcp")

from serving import mcp_chat  # noqa: E402


def text(t):
    return NS(type="text", text=t)


def tool_use(id_, name, args):
    return NS(type="tool_use", id=id_, name=name, input=args)


class FakeClaude:
    """Returns scripted responses and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append({k: (list(v) if k == "messages" else v) for k, v in kwargs.items()})
        return NS(content=self.responses.pop(0))


class FakeSession:
    def __init__(self, error_for=()):
        self.called = []
        self.error_for = set(error_for)

    async def list_tools(self):
        return NS(tools=[NS(name="compare_payers", description="Compare insurers",
                            input_schema={"type": "object", "properties": {"code": {"type": "string"}}})])

    async def call_tool(self, name, args):
        self.called.append((name, args))
        if name in self.error_for:
            return NS(content=[NS(text="Unknown service code")], is_error=True)
        return NS(content=[NS(text='{"rows": [{"median_of_ratios": 1.32}]}')], is_error=False)


def factory(session, instructions="Use the tools."):
    @asynccontextmanager
    async def make():
        yield session, instructions
    return make


def run(coro):
    return asyncio.run(coro)


def test_tool_loop_calls_mcp_and_returns_answer():
    claude = FakeClaude([tool_use("t1", "compare_payers", {"code": "70553"})],
                        [text("BCBSIL pays 32% more.")])
    session = FakeSession()
    history = []
    seen = []
    ans = run(mcp_chat.ask_async(claude, history, "Compare MRI brain", model="m",
                                 session_factory=factory(session),
                                 on_tool=lambda n, a: seen.append(n)))
    assert ans.text == "BCBSIL pays 32% more."
    assert ans.tool_calls == [{"tool": "compare_payers", "arguments": {"code": "70553"}, "is_error": False}]
    assert session.called == [("compare_payers", {"code": "70553"})] and seen == ["compare_payers"]
    first = claude.requests[0]
    assert first["tools"][0]["name"] == "compare_payers" and "input_schema" in first["tools"][0]
    assert first["system"].startswith("Use the tools.")
    # the tool result goes back to Claude with the right id
    second_msgs = claude.requests[1]["messages"]
    assert second_msgs[-1]["content"][0] == {"type": "tool_result", "tool_use_id": "t1",
                                              "content": '{"rows": [{"median_of_ratios": 1.32}]}',
                                              "is_error": False}
    # history keeps the conversation and ends on an assistant turn
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]


def test_tool_error_is_passed_back_to_claude():
    claude = FakeClaude([tool_use("t1", "compare_payers", {"code": "x"})], [text("Use 70553.")])
    ans = run(mcp_chat.ask_async(claude, [], "q", model="m",
                                 session_factory=factory(FakeSession(error_for={"compare_payers"}))))
    assert ans.tool_calls[0]["is_error"] is True
    assert claude.requests[1]["messages"][-1]["content"][0]["is_error"] is True


def test_round_limit_forces_a_final_answer_without_tools():
    loops = [[tool_use(f"t{i}", "compare_payers", {"code": "70553"})] for i in range(2)]
    claude = FakeClaude(*loops, [text("Here is what I found.")])
    history = []
    ans = run(mcp_chat.ask_async(claude, history, "q", model="m", max_rounds=2,
                                 session_factory=factory(FakeSession())))
    assert ans.text == "Here is what I found."
    assert claude.requests[-1]["tool_choice"] == {"type": "none"}
    assert history[-1]["role"] == "assistant"


def test_make_client_without_key_returns_none(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(mcp_chat, "REPO_ROOT", tmp_path)        # no .env there
    assert mcp_chat.make_client() is None


def test_real_mcp_server_tools_over_stdio():
    """Spawns mcp_server/server.py; listing tools needs no database."""
    async def go():
        async with mcp_chat.mcp_session() as (session, instructions):
            return mcp_chat.to_anthropic_tools((await session.list_tools()).tools), instructions
    tools, instructions = run(go())
    assert sorted(t["name"] for t in tools) == sorted(
        ["list_services", "benchmark_service", "lookup_provider_rates", "compare_payers", "data_coverage"])
    assert all(t["input_schema"]["type"] == "object" for t in tools)
    assert "caveat" in instructions
