"""Turns every error into the shape that OpenAI clients expect."""

import math

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from gateway.errors import GatewayError


def error_body(error: GatewayError) -> dict:
    return {"error": {"message": error.message, "type": error.kind, "param": None, "code": error.code}}


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(GatewayError)
    async def on_gateway_error(_: Request, error: GatewayError):
        headers = {}
        if error.request_id:
            headers["X-Request-Id"] = error.request_id
        if error.retry_after is not None:
            headers["Retry-After"] = str(math.ceil(error.retry_after))
        return JSONResponse(error_body(error), status_code=error.status, headers=headers)

    @app.exception_handler(Exception)
    async def on_bug(_: Request, __: Exception):
        # Say nothing about the cause. The details are in our own log.
        bug = GatewayError(500, "internal_error", "something went wrong in the gateway", "server_error")
        return JSONResponse(error_body(bug), status_code=500)
