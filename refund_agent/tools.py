"""The four tools. The model can only ask for one. This code runs it, and checks everything the model says."""

import json
from datetime import UTC, datetime

from refund_agent.orders import OrderStore, to_json
from refund_agent.policy import PROBLEMS, Order, decide

ORDER_ID = {"type": "string", "description": "For example ORD-1001"}
PROBLEM = {"type": "string", "enum": list(PROBLEMS), "description": "What went wrong, in the customer's own view"}


def _describe(name: str, description: str, **parameters: dict) -> dict:
    """A tool in the OpenAI format. This is what the model reads."""
    schema = {"type": "object", "properties": parameters, "required": list(parameters)}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": schema}}


TOOLS = [
    _describe("get_order", "Look up one order: items, price, status and time.", order_id=ORDER_ID),
    _describe(
        "check_policy",
        "Ask if a refund is allowed. The answer is approve, reject or escalate, with the reason.",
        order_id=ORDER_ID,
        problem=PROBLEM,
    ),
    _describe(
        "issue_refund",
        "Refund the whole order. Use it only after check_policy says approve.",
        order_id=ORDER_ID,
        problem=PROBLEM,
    ),
    _describe(
        "escalate",
        "Hand the case to a person. Use it only after check_policy says escalate.",
        order_id=ORDER_ID,
        summary={"type": "string", "description": "What the person needs to know, in one or two sentences"},
    ),
]


class Toolbox:
    """The tools for one customer."""

    def __init__(self, store: OrderStore, customer_id: str):
        self._store = store
        self._customer_id = customer_id
        self._tools = {
            "get_order": self._get_order,
            "check_policy": self._check_policy,
            "issue_refund": self._issue_refund,
            "escalate": self._escalate,
        }

    async def run(self, name: str, arguments: str) -> dict:
        """Returns the result for the model. A mistake is also a result, so that the model can correct itself."""
        try:
            values = json.loads(arguments or "{}")
        except ValueError:
            return {"error": "the arguments are not valid JSON"}
        if name not in self._tools or not isinstance(values, dict):
            return {"error": f"there is no tool '{name}' with these arguments"}
        order = await self._store.find_order(self._customer_id, str(values.get("order_id")).strip().upper())
        if order is None:
            return {"error": "this customer has no order with this ID"}
        return await self._tools[name](order, values)

    async def _get_order(self, order: Order, _: dict) -> dict:
        return to_json(order)

    async def _check_policy(self, order: Order, values: dict) -> dict:
        decision = decide(order, values.get("problem"), datetime.now(UTC))
        return {"decision": decision.decision, "reason": decision.reason}

    async def _issue_refund(self, order: Order, values: dict) -> dict:
        # The model may have skipped check_policy, or a customer may have tricked it. So check again.
        decision = decide(order, values.get("problem"), datetime.now(UTC))
        if decision.decision != "approve":
            return {"refunded": False, "decision": decision.decision, "reason": decision.reason}
        if not await self._store.refund(order, values["problem"]):
            return {"refunded": False, "decision": "reject", "reason": "this order was already refunded"}
        return {"refunded": True, "amount_inr": float(order.amount_inr)}  # our price, never one from the model

    async def _escalate(self, order: Order, values: dict) -> dict:
        await self._store.escalate(order, str(values.get("summary"))[:1000])
        return {"escalated": True, "answer_within": "24 hours"}
