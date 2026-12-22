"""Replaces phone numbers, emails, Aadhaar and PAN numbers with labels such as [PHONE].

This runs before the cache, the provider and the trace, so none of them ever sees the real value.
"""

import json
import re

from gateway.guardrails.base import Guardrail
from gateway.routing.yes_no import SideCalls
from gateway.settings.team_settings import Team

# An Indian mobile number: 10 digits, the first one from 6 to 9. It may have a country code, spaces or dashes.
# "(?<!\d)" and "(?!\d)" mean: not in the middle of a longer number.
PHONE = r"""
    (?<!\d) (?<!ORD-)
    (?: (?:\+|00)? \(? 91 \)? [ .-]? | 0 )?
    (?: [6-9]\d{9} | [6-9]\d{4}[ .-]\d{5} | [6-9]\d{2}[ .-]\d{3}[ .-]\d{4} | [6-9]\d{3}[ .-]\d{3}[ .-]\d{3} )
    (?!\d)
"""
PATTERNS = [
    ("[EMAIL]", re.compile(r"[\w.%+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("[PHONE]", re.compile(PHONE, re.VERBOSE | re.IGNORECASE)),
    # 12 digits, but not a part of a 16-digit card number.
    ("[AADHAAR]", re.compile(r"(?<!\d)(?<!\d{4}[ -])\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)(?![ -]\d{4}(?!\d))")),
    ("[PAN]", re.compile(r"(?<![A-Z0-9])[A-Z]{5}\d{4}[A-Z](?![A-Z0-9])", re.IGNORECASE)),
]
# Not text from a person: IDs, image data and signatures. Changing them would break the request.
SKIP_FIELDS = {"id", "tool_call_id", "image_url", "extra_content"}


class PrivateDataGuardrail(Guardrail):
    async def apply(self, team: Team, body: dict, side_calls: SideCalls) -> dict:
        # The tool definitions and the answer format describe data. They do not contain any.
        return {
            key: value if key in ("model", "tools", "response_format") else clean(value) for key, value in body.items()
        }


def clean(value):
    """Clean every text inside a value, however deep it is. The original is not changed."""
    if isinstance(value, str):
        for label, pattern in PATTERNS:
            value = pattern.sub(label, value)
        return value
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _clean_arguments(item) if key == "arguments" else item if key in SKIP_FIELDS else clean(item)
            for key, item in value.items()
        }
    return value


def _clean_arguments(text):
    """The arguments of a tool call are JSON inside a text. A phone number in it can be a number, not a text."""
    if clean(text) == text:
        return text
    try:
        return json.dumps(_clean_json(json.loads(text)), ensure_ascii=False)
    except ValueError:
        return clean(text)


def _clean_json(value):
    if isinstance(value, dict):
        return {key: _clean_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean_json(item) for item in value]
    cleaned = clean(str(value))
    return value if cleaned == str(value) else cleaned
