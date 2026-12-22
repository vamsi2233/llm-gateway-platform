"""Prompt templates such as "Reply to {{name}}". The control API saves them, and the gateway fills them."""

import re

VARIABLE = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def find_variables(template: str) -> list[str]:
    return sorted(set(VARIABLE.findall(template)))


def fill(template: str, variables: dict) -> str:
    """Every variable is replaced once. A value that itself contains '{{...}}' stays as it is."""
    return VARIABLE.sub(lambda match: str(variables[match[1]]), template)
