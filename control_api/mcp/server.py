"""The MCP server: lets an AI tool, such as Claude Code or Cursor, ask about the platform.

MCP is a standard way for an AI tool to find and call functions of another program. The AI reads the name and the
docstring of each function below, and decides from them which one to call. So these docstrings are part of the product.

All tools only read, and none of them returns the text of a request or an answer.
"""

from typing import Any

from fastapi import FastAPI
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.types import ASGIApp

from control_api.api.dashboard import Range
from control_api.evals.runs import compare, list_runs
from control_api.stats.spend import Period, spend_by_team
from control_api.stats.summary import summarize
from control_api.teams.manage import list_teams
from control_api.traces.browse import list_failed

Answer = dict[str, Any]  # with this type, the client gets data and not only text
READ_ONLY = ToolAnnotations(read_only_hint=True)


def create_mcp_server(app: FastAPI) -> MCPServer:
    server = MCPServer(
        "tomato-ai-platform",
        instructions="Answers questions about Tomato's LLM gateway: spend, budgets, speed, errors and evals. "
        "Money is in Indian rupees (₹), and days start at midnight in India.",
    )

    @server.tool(annotations=READ_ONLY)
    async def get_spend_by_team(period: Period) -> Answer:
        """What each team spent on LLM calls, the biggest spender first. Also requests, tokens and what the cache saved.

        Use it for questions such as "which team spent the most yesterday?".
        """
        return await spend_by_team(app.state.pool, period)

    @server.tool(annotations=READ_ONLY)
    async def get_budgets() -> Answer:
        """The teams that have a monthly budget, and how much of it they used. The fullest budget comes first."""
        teams = [
            {
                "team": team["name"],
                "budget_inr": team["monthly_inr"],
                "used_inr": team["used_inr"],
                "budget_tokens": team["monthly_tokens"],
                "used_tokens": team["used_tokens"],
                "used_percent": _used_percent(team),
            }
            for team in await list_teams(app.state.pool)
            if team["monthly_inr"] is not None or team["monthly_tokens"] is not None
        ]
        return {"teams": sorted(teams, key=lambda team: team["used_percent"], reverse=True)[:50]}

    @server.tool(annotations=READ_ONLY)
    async def get_health(range: Range = "24h") -> Answer:
        """How well the gateway works: requests, p50 and p95 latency, error rate, refused calls and cache hit rate."""
        return (await summarize(app.state.pool, range))["total"]

    @server.tool(annotations=READ_ONLY)
    async def get_failed_calls(range: Range = "24h") -> Answer:
        """The latest 20 calls that got no answer, with the reason. A 4xx is a limit or a rule. A 5xx is our failure."""
        shown = ("created_at", "team", "status_code", "error_code", "provider", "model", "latency_ms", "request_id")
        return {"calls": [{name: call[name] for name in shown} for call in await list_failed(app.state.pool, range)]}

    @server.tool(annotations=READ_ONLY)
    async def get_latest_eval() -> Answer:
        """The newest comparison of prompt versions and models: accuracy, latency and cost of each pair."""
        runs = await list_runs(app.state.pool)
        return {"run": runs[0], "results": await compare(app.state.pool, runs[0]["id"])} if runs else {"run": None}

    return server


def to_web_app(server: MCPServer) -> ASGIApp:
    """The web app that answers on /mcp. Every request stands alone, so there are no sessions to keep in memory."""
    return server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        # Any host name is fine, because every request needs the password. Calls from web pages are still refused.
        transport_security=TransportSecuritySettings(validate_host=False),
    )


def _used_percent(team: dict) -> float:
    """The budget that is closest to its end decides. A budget of 0 is always used up."""
    pairs = [(team["used_inr"], team["monthly_inr"]), (team["used_tokens"], team["monthly_tokens"])]
    return max(round(100 * used / limit, 1) if limit else 100.0 for used, limit in pairs if limit is not None)
