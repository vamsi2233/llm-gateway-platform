"""The traces of one conversation, for the refund agent's page.

It needs no login: the ID is random, so only the person in the conversation knows it, and the answer has no text.
"""

from uuid import UUID

from fastapi import APIRouter, Request

from control_api.traces.conversation import list_calls

router = APIRouter()


@router.get("/api/conversations/{conversation_id}/calls")
async def calls(request: Request, conversation_id: UUID) -> dict:
    return {"calls": await list_calls(request.app.state.pool, str(conversation_id))}
