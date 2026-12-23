"""The agent: ask the model, run the tool it asks for, show it the result, and repeat until it answers."""

import json
import logging
from dataclasses import dataclass, field

import httpx

from refund_agent.orders import CUSTOMER_NAME
from refund_agent.tools import TOOLS, Toolbox

log = logging.getLogger("refund_agent")

MAX_MODEL_CALLS = 8  # for one message of the customer, so that it can never go on forever
SORRY = "Sorry, I have a technical problem. Please try again in a minute."


@dataclass
class Step:
    """One tool that the agent ran."""

    tool: str
    arguments: str
    result: dict


@dataclass
class Turn:
    """What happened after one message of the customer."""

    reply: str = SORRY
    steps: list[Step] = field(default_factory=list)


class RefundAgent:
    def __init__(self, client: httpx.AsyncClient, gateway_url: str, team_key: str):
        self._client = client
        self._url = f"{gateway_url}/v1/chat/completions"
        self._team_key = team_key

    async def answer(self, messages: list[dict], toolbox: Toolbox, conversation_id: str) -> Turn:
        """Adds everything that happens to 'messages', so the next turn can continue from there."""
        turn = Turn()
        for _ in range(MAX_MODEL_CALLS):
            try:
                message = await self._ask_model(messages, conversation_id)
            except (httpx.HTTPError, ValueError, LookupError) as error:
                log.warning("the gateway did not answer: %r", error)
                break
            messages.append(message)
            if not message.get("tool_calls"):
                turn.reply = message.get("content") or SORRY
                return turn
            for call in message["tool_calls"]:
                name, arguments = call["function"]["name"], call["function"]["arguments"]
                result = await toolbox.run(name, arguments)
                turn.steps.append(Step(name, arguments, result))
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
        return turn

    async def _ask_model(self, messages: list[dict], conversation_id: str) -> dict:
        """The gateway picks the model, adds our saved prompt, and records a trace."""
        response = await self._client.post(
            self._url,
            headers={"Authorization": f"Bearer {self._team_key}", "X-Conversation-Id": conversation_id},
            json={
                "model": "auto",
                "prompt": {"name": "refund-agent", "variables": {"customer_name": CUSTOMER_NAME}},
                "messages": messages,
                "tools": TOOLS,
            },
        )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
        # Models add fields of their own, and another model may refuse them after a fallback. Keep the common ones.
        kept = {"role": "assistant", "content": message.get("content")}
        return {**kept, "tool_calls": message["tool_calls"]} if message.get("tool_calls") else kept
