"""Turns every error into the shape that OpenAI clients expect."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from gateway.providers.base import ProviderError
from gateway.providers.catalog import NoModelAvailable


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, kind: str = "invalid_request_error"):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.kind = kind


def error_body(error: ApiError) -> dict:
    return {"error": {"message": error.message, "type": error.kind, "param": None, "code": error.code}}


def from_provider_error(error: ProviderError) -> ApiError:
    if not error.can_fallback:
        return ApiError(error.status_code or 400, "invalid_request", error.message)
    return ApiError(503, "provider_unavailable", error.message, "server_error")


def add_error_handlers(app: FastAPI) -> None:
    def reply(error: ApiError) -> JSONResponse:
        return JSONResponse(error_body(error), status_code=error.status)

    @app.exception_handler(ApiError)
    async def on_api_error(_: Request, error: ApiError):
        return reply(error)

    @app.exception_handler(ProviderError)
    async def on_provider_error(_: Request, error: ProviderError):
        return reply(from_provider_error(error))

    @app.exception_handler(NoModelAvailable)
    async def on_no_model(_: Request, __: NoModelAvailable):
        return reply(ApiError(503, "no_model_available", "no model can handle this request", "server_error"))

    @app.exception_handler(Exception)
    async def on_bug(_: Request, __: Exception):
        # Say nothing about the cause. The details are in our own log.
        return reply(ApiError(500, "internal_error", "something went wrong in the gateway", "server_error"))
