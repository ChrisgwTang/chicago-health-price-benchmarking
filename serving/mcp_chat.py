"""Ask Claude over MCP, for the assistant panel in the Streamlit app.

The app does not re-implement the tools: for every question it starts our MCP server
(mcp_server/server.py) over stdio, lists its five read-only tools, hands them to Claude,
and forwards each tool call Claude makes to the server with MCP `call_tool`. So the panel,
Claude Desktop and any other MCP client use exactly the same tools, argument validation,
read-only Snowflake role and scope caveat.

Settings (.env): ANTHROPIC_API_KEY (required for the panel), ANTHROPIC_MODEL (optional),
plus the SNOWFLAKE_* settings the MCP server already reads.
"""
from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER = REPO_ROOT / "mcp_server" / "server.py"
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TOOL_ROUNDS = 6
MAX_TOKENS = 1200
MAX_RESULT_CHARS = 60_000          # one tool result stays well inside the context window

STYLE = ("\n\nYou are answering inside a narrow side panel of a dashboard. Keep answers short: "
         "lead with the answer in one or two sentences, then at most five bullet points with "
         "the key numbers. Name the price component and setting you are quoting. End with the "
         "caveat in one line.")


@dataclass
class ChatAnswer:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def model_name() -> str:
    return os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL


def make_client():
    """Anthropic client from ANTHROPIC_API_KEY (.env or environment), or None when not set."""
    from ingest.config import _load_dotenv

    _load_dotenv(str(REPO_ROOT / ".env"))
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic   # imported lazily: the rest of the app works without the package

    return anthropic.Anthropic()


@asynccontextmanager
async def mcp_session() -> AsyncIterator[tuple[Any, str]]:
    """Start mcp_server/server.py over stdio; yield (session, server instructions)."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)],
                                   env=dict(os.environ), cwd=str(REPO_ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            yield session, (getattr(init, "instructions", None) or "")


def to_anthropic_tools(tools) -> list[dict[str, Any]]:
    """MCP tool definitions -> Anthropic Messages API tool definitions."""
    return [{"name": t.name, "description": t.description or "",
             "input_schema": t.input_schema or {"type": "object", "properties": {}}}
            for t in tools]


def _content_dicts(content) -> list[dict[str, Any]]:
    """Assistant content blocks -> plain dicts to send back on the next turn."""
    out = []
    for b in content:
        if b.type == "text":
            out.append({"type": "text", "text": b.text})
        elif b.type == "tool_use":
            out.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)})
    return out


def _tool_text(result) -> tuple[str, bool]:
    text = "".join(getattr(c, "text", "") for c in (result.content or []))
    return text[:MAX_RESULT_CHARS], bool(getattr(result, "is_error", False))


def _text_of(response) -> str:
    return "\n".join(b.text for b in response.content if b.type == "text").strip()


async def ask_async(client, history: list[dict[str, Any]], question: str, *,
                    model: str | None = None,
                    session_factory: Callable[[], Any] = mcp_session,
                    on_tool: Callable[[str, dict], None] | None = None,
                    max_rounds: int = MAX_TOOL_ROUNDS) -> ChatAnswer:
    """One question, with Claude calling MCP tools until it can answer.

    `history` (Anthropic message dicts) is extended in place, so the next question keeps the
    conversation; it always ends on an assistant turn.
    """
    model = model or model_name()
    messages = list(history) + [{"role": "user", "content": question}]
    calls: list[dict[str, Any]] = []
    async with session_factory() as (session, instructions):
        tools = to_anthropic_tools((await session.list_tools()).tools)
        system = (instructions or "") + STYLE
        response = None
        for _ in range(max_rounds):
            response = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=system,
                                              tools=tools, messages=messages)
            messages.append({"role": "assistant", "content": _content_dicts(response.content)})
            uses = [b for b in response.content if b.type == "tool_use"]
            if not uses:
                break
            results = []
            for use in uses:
                if on_tool:
                    on_tool(use.name, dict(use.input))
                text, is_error = _tool_text(await session.call_tool(use.name, dict(use.input)))
                calls.append({"tool": use.name, "arguments": dict(use.input), "is_error": is_error})
                results.append({"type": "tool_result", "tool_use_id": use.id, "content": text,
                                "is_error": is_error})
            messages.append({"role": "user", "content": results})
        else:
            # Out of tool rounds: answer from what has been gathered, with no more tool calls.
            response = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=system,
                                              tools=tools, tool_choice={"type": "none"},
                                              messages=messages)
            messages.append({"role": "assistant", "content": _content_dicts(response.content)})
    history[:] = messages
    return ChatAnswer(_text_of(response) or "No answer came back; try rephrasing the question.",
                      calls)


def ask(client, history: list[dict[str, Any]], question: str, **kwargs) -> ChatAnswer:
    """Synchronous wrapper for Streamlit."""
    return asyncio.run(ask_async(client, history, question, **kwargs))
