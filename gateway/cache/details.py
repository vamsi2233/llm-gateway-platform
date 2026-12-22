"""Finds small differences that change the meaning of a question.

"Convert 5 USD to INR" and "Convert 5 INR to USD" get almost the same embedding, but need different answers.
"""

import re

NEGATIONS = {"not", "no", "never", "cannot", "without", "non"}
# If one question has one of these words and the other does not, they probably ask for different things.
OPPOSITES = set(
    """
    on off add remove enable disable increase decrease buy sell open close opened closed before after first last
    minimum maximum min max start stop in out up down with cancelled delivered cheapest expensive highest lowest
    most least more less include exclude import export accept reject win lose upgrade downgrade
    today tomorrow yesterday
    """.split()  # noqa: SIM905 - one word per line would be hard to read
)


def same_details(a: str, b: str) -> bool:
    words_a, words_b = _words(a), _words(b)
    if _details(words_a) != _details(words_b):
        return False
    lower_a, lower_b = [word.lower() for word in words_a], [word.lower() for word in words_b]
    # The same words in another order: "from Delhi to Pune" and "from Pune to Delhi".
    return lower_a == lower_b or sorted(lower_a) != sorted(lower_b)


def _words(text: str) -> list[str]:
    return re.findall(r"[\w'-]+", text.replace("’", "'"))


def _details(words: list[str]) -> set[str]:
    """Numbers and IDs, negations, opposites, and names."""
    found = set()
    for position, word in enumerate(words):
        lower = word.lower()
        is_negation = lower in NEGATIONS or lower.endswith("n't") or lower.startswith("non-")
        is_name = position > 0 and word[0].isupper() and word != "I"
        if is_negation or is_name or lower in OPPOSITES or any(character.isdigit() for character in word):
            found.add(lower)
    return found
