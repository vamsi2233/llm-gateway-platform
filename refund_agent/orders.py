"""The mock orders database. Every visitor becomes a new customer with their own fresh orders."""

import json
import uuid
from dataclasses import asdict

import asyncpg

from refund_agent.policy import Order

CUSTOMER_NAME = "Asha"
# Items, price in ₹, status, and how many hours ago it was ordered. One for each rule that is worth trying.
DEMO_ORDERS = [
    ("Paneer Butter Masala, 2 Naan", 420, "delivered", 2),
    ("Family Biryani Feast", 1850, "delivered", 3),
    ("Masala Dosa", 180, "delivered", 5 * 24),
    ("Veg Supreme Pizza", 560, "preparing", 0),
]


class OrderStore:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def new_customer(self) -> str:
        customer_id = str(uuid.uuid4())
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(
                "INSERT INTO refund_agent.customers (id, name) VALUES ($1, $2)", customer_id, CUSTOMER_NAME
            )
            await connection.executemany(
                """
                INSERT INTO refund_agent.orders (customer_id, items, amount_inr, status, ordered_at)
                VALUES ($1, $2, $3, $4, now() - make_interval(hours => $5))
                """,
                [(customer_id, *order) for order in DEMO_ORDERS],
            )
        return customer_id

    async def list_orders(self, customer_id: str) -> list[Order]:
        rows = await self._pool.fetch(
            """
            SELECT id, items, orders.amount_inr, status, ordered_at, refunds.order_id IS NOT NULL AS refunded
            FROM refund_agent.orders LEFT JOIN refund_agent.refunds ON refunds.order_id = orders.id
            WHERE customer_id = $1 ORDER BY id
            """,
            customer_id,
        )
        return [Order(**row) for row in rows]

    async def find_order(self, customer_id: str, order_id: str) -> Order | None:
        """Only among this customer's own orders, so nobody can ask about the order of someone else."""
        orders = await self.list_orders(customer_id)
        return next((order for order in orders if order.id == order_id), None)

    async def refund(self, order: Order, problem: str) -> bool:
        """Returns False if there is a refund already. The database allows only one for each order."""
        added = await self._pool.fetchval(
            """
            INSERT INTO refund_agent.refunds (order_id, amount_inr, reason) VALUES ($1, $2, $3)
            ON CONFLICT DO NOTHING RETURNING order_id
            """,
            order.id,
            order.amount_inr,
            problem,
        )
        return added is not None

    async def escalate(self, order: Order, summary: str) -> None:
        await self._pool.execute(
            "INSERT INTO refund_agent.escalations (order_id, summary) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            order.id,
            summary,
        )

    async def load_messages(self, customer_id: str) -> list[dict] | None:
        """The conversation so far, or None if there is no such customer."""
        saved = await self._pool.fetchval("SELECT messages FROM refund_agent.customers WHERE id = $1", customer_id)
        return None if saved is None else json.loads(saved)

    async def save_messages(self, customer_id: str, messages: list[dict]) -> None:
        await self._pool.execute(
            "UPDATE refund_agent.customers SET messages = $2 WHERE id = $1", customer_id, json.dumps(messages)
        )


def to_json(order: Order) -> dict:
    return {**asdict(order), "amount_inr": float(order.amount_inr), "ordered_at": order.ordered_at.isoformat()}
