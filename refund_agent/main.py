"""The refund agent's chat page and API. The agent reaches models only through the gateway."""

from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from refund_agent.agent import RefundAgent
from refund_agent.orders import CUSTOMER_NAME, OrderStore, to_json
from refund_agent.tools import Toolbox
from shared.config import load_config
from shared.db import connect

PAGE = Path(__file__).parent / "page.html"
MAX_MESSAGES = 100  # in one conversation, including tool results


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_config()
    pool = await connect(config.database_url)
    client = httpx.AsyncClient(timeout=90)  # longer than the gateway needs to try two providers
    app.state.store = OrderStore(pool)
    app.state.agent = RefundAgent(client, config.gateway_url, config.refund_agent_key)
    yield
    await client.aclose()
    await pool.close()


app = FastAPI(title="Tomato Refund Agent", lifespan=lifespan)


class CustomerMessage(BaseModel):
    customer_id: UUID
    text: str = Field(min_length=1, max_length=2000)


@app.get("/agent")
async def page() -> FileResponse:
    return FileResponse(PAGE)


@app.post("/agent/start")
async def start(request: Request) -> dict:
    """A new customer with their own demo orders. The ID also connects the traces of the conversation."""
    store: OrderStore = request.app.state.store
    customer_id = await store.new_customer()
    return {"customer_id": customer_id, "name": CUSTOMER_NAME, "orders": await _orders(store, customer_id)}


@app.post("/agent/chat")
async def chat(request: Request, message: CustomerMessage) -> dict:
    store: OrderStore = request.app.state.store
    customer_id = str(message.customer_id)
    messages = await store.load_messages(customer_id)
    if messages is None:
        raise HTTPException(404, "there is no such customer; start a new chat")
    if len(messages) >= MAX_MESSAGES:
        raise HTTPException(409, "this chat is too long; start a new one")

    messages.append({"role": "user", "content": message.text})
    turn = await request.app.state.agent.answer(messages, Toolbox(store, customer_id), customer_id)
    await store.save_messages(customer_id, messages)
    return {**asdict(turn), "orders": await _orders(store, customer_id)}


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


async def _orders(store: OrderStore, customer_id: str) -> list[dict]:
    return [to_json(order) for order in await store.list_orders(customer_id)]
