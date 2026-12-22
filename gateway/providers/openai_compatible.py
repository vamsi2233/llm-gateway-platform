"""Calls any provider that follows the OpenAI format, such as Modal or Google."""

import asyncio
import json
from collections.abc import AsyncIterator

import httpx

from gateway.providers.base import Provider, ProviderAnswer, ProviderError, Usage
from shared.config import Config


class OpenAICompatibleProvider(Provider):
    def __init__(self, name: str, base_url: str, api_key: str, client: httpx.AsyncClient, config: Config):
        self.name = name
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client
        self._config = config

    async def complete(self, body: dict) -> ProviderAnswer:
        try:
            async with asyncio.timeout(self._config.full_answer_seconds):
                response = await self._client.post(self._url, json=self._adapt(body), headers=self._headers)
        except TimeoutError:
            raise ProviderError("timeout", f"{self.name} took too long to answer") from None
        except httpx.TransportError as error:
            raise ProviderError("connection", f"could not reach {self.name}") from error

        if response.status_code != 200:
            raise self._error_from_status(response)
        answer = self._parse(response.text)
        if not answer.get("choices"):
            raise ProviderError("bad_answer", f"{self.name} sent an answer with no choices")
        return ProviderAnswer(answer, _read_usage(answer))

    async def stream(self, body: dict) -> AsyncIterator[ProviderAnswer]:
        # Always ask for token counts, because budgets depend on them.
        body = {**self._adapt(body), "stream": True, "stream_options": {"include_usage": True}}
        request = self._client.build_request("POST", self._url, json=body, headers=self._headers)

        clock = asyncio.get_running_loop()
        deadline = clock.time() + self._config.first_text_seconds
        response = None
        started = False  # has the model written anything yet?
        finished = False  # did the model say it was done?
        held_back = []  # pieces that arrived before any real output

        try:
            async with asyncio.timeout_at(deadline):
                response = await self._client.send(request, stream=True)
            if response.status_code != 200:
                async with asyncio.timeout_at(deadline):
                    await response.aread()
                raise self._error_from_status(response)

            lines = response.aiter_lines()
            while True:
                async with asyncio.timeout_at(deadline):
                    line = await anext(lines, None)
                if line is None or line == "data: [DONE]":
                    break
                if not line.startswith("data:"):
                    continue  # an empty line, or a comment that only keeps the connection open

                chunk = self._parse(line.removeprefix("data:"))
                started = started or _has_output(chunk)
                finished = finished or _is_finished(chunk)
                held_back.append(ProviderAnswer(chunk, _read_usage(chunk), _has_text(chunk)))
                if started:
                    for piece in held_back:
                        yield piece
                    held_back.clear()
                    deadline = clock.time() + self._config.next_text_seconds

            if not finished:
                raise ProviderError("cut_off", f"{self.name} stopped in the middle of an answer")
        except TimeoutError:
            raise ProviderError("timeout", f"{self.name} stopped responding") from None
        except httpx.TransportError as error:
            raise ProviderError("connection", f"lost the connection to {self.name}") from error
        finally:
            # Also runs when the client leaves early, so the provider stops writing.
            if response is not None:
                await response.aclose()

    def _adapt(self, body: dict) -> dict:
        """Change the request if this provider needs something special. Most do not."""
        return body

    def _parse(self, text: str) -> dict:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise ProviderError("bad_answer", f"{self.name} sent something that is not JSON") from None
        if not isinstance(data, dict):
            raise ProviderError("bad_answer", f"{self.name} sent an unexpected answer")
        # A provider can report a failure even though the status was 200.
        if data.get("error"):
            raise ProviderError("server_error", f"{self.name} failed while answering")
        return data

    def _error_from_status(self, response: httpx.Response) -> ProviderError:
        status = response.status_code
        if status in (400, 413, 422):
            return ProviderError("bad_request", _error_message(response), status)
        if status == 429:
            return ProviderError("rate_limited", f"{self.name} is limiting our requests", status)
        if status >= 500:
            return ProviderError("server_error", f"{self.name} had a server error", status)
        # 401, 402, 403, 404: our key, credit or model name is wrong at this provider.
        return ProviderError("refused", f"{self.name} refused the call with status {status}", status)


def _has_output(chunk: dict) -> bool:
    """True once the model has written or thought something, asked for a tool, or finished."""
    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        if choice.get("finish_reason") or any(value for key, value in delta.items() if key != "role"):
            return True
    return False


def _has_text(chunk: dict) -> bool:
    """True if the user can see something in this piece. Thinking does not count."""
    deltas = [choice.get("delta") or {} for choice in chunk.get("choices") or []]
    return any(delta.get("content") or delta.get("tool_calls") for delta in deltas)


def _is_finished(chunk: dict) -> bool:
    return any(choice.get("finish_reason") for choice in chunk.get("choices") or [])


def _read_usage(body: dict) -> Usage | None:
    usage = body.get("usage")
    if not usage:
        return None
    input_tokens = usage.get("prompt_tokens") or 0
    output_tokens = usage.get("completion_tokens") or 0
    # Some providers leave thinking tokens out of completion_tokens, but the total includes them.
    total = usage.get("total_tokens") or 0
    return Usage(input_tokens, max(output_tokens, total - input_tokens))


def _error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, list):  # Google puts the error inside a list
            data = data[0]
        return str(data["error"]["message"])
    except (ValueError, LookupError, TypeError):
        return "the provider said the request is not valid"
