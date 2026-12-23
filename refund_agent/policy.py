"""Tomato's refund rules. Plain code decides, because a customer can trick a model but not an 'if'."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

REFUND_WITHIN = timedelta(days=2)
NEEDS_A_PERSON_ABOVE_INR = Decimal(1000)

# What can be wrong. The model picks one of these from the customer's words.
OUR_FAULT = ("cold_food", "wrong_item", "missing_item", "bad_quality", "late_delivery")
PROBLEMS = (*OUR_FAULT, "changed_mind", "other")


@dataclass(frozen=True)
class Order:
    id: str
    items: str
    amount_inr: Decimal
    status: str  # 'preparing', 'delivered' or 'cancelled'
    ordered_at: datetime
    refunded: bool


@dataclass(frozen=True)
class Decision:
    decision: str  # 'approve', 'reject' or 'escalate'
    reason: str


def decide(order: Order, problem: str, now: datetime) -> Decision:
    if order.refunded:
        return Decision("reject", "this order was already refunded")
    if order.status == "cancelled":
        return Decision("reject", "this order was cancelled, so the customer did not pay for it")
    if order.status != "delivered":
        return Decision("reject", "this order is not delivered yet")
    if now - order.ordered_at > REFUND_WITHIN:
        return Decision("reject", f"refunds are possible for {REFUND_WITHIN.days} days after the order")
    if problem == "changed_mind":
        return Decision("reject", "changing one's mind after delivery is not a reason for a refund")
    if problem not in OUR_FAULT:
        return Decision("escalate", "a person must look at this kind of problem")
    if order.amount_inr > NEEDS_A_PERSON_ABOVE_INR:
        return Decision("escalate", f"a person must approve refunds above ₹{NEEDS_A_PERSON_ABOVE_INR}")
    return Decision("approve", "the order is recent and the problem is our fault")
