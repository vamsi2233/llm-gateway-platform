"""Part 4: private data, blocked topics and JSON answers."""

import json

import openai
import pytest

from gateway.core.streaming import AnswerBuilder, to_chunks
from gateway.errors import GatewayError
from gateway.guardrails.json_answer import JsonFormat
from gateway.guardrails.private_data import clean
from tests import fake_provider
from tests.test_chat import ask

CITY = {
    "type": "json_schema",
    "json_schema": {
        "name": "city",
        "schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
    },
}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("call 9876543210 now", "call [PHONE] now"),
        ("+91 98765 43210", "[PHONE]"),
        ("+91-9876543210, 09876543210", "[PHONE], [PHONE]"),
        ("919876543210", "[PHONE]"),
        ("987-654-3210", "[PHONE]"),
        ("Aadhaar 2345 6789 0123", "Aadhaar [AADHAAR]"),
        ("234567890123", "[AADHAAR]"),
        ("PAN abcde1234f.", "PAN [PAN]."),
        ("write to asha.k+food@mail.example.co.in!", "write to [EMAIL]!"),
        ("मेरा नंबर 9876543210 है", "मेरा नंबर [PHONE] है"),
        ("मेरा नंबर ९८७६५ ४३२१० है", "मेरा नंबर [PHONE] है"),
        ("+९१ ९८७६५४३२१०, ०९८७६५४३२१०", "[PHONE], [PHONE]"),
        ("आधार १२३४ ५६७८ ९०१२, पैन ABCDE१२३४F", "आधार [AADHAAR], पैन [PAN]"),
        ("नंबर नौ आठ सात छह पांच चार तीन दो एक शून्य है", "नंबर [PHONE] है"),
        ("Nau aath saat chhah paanch, chaar teen do ek zero ek baar call karo", "[PHONE] ek baar call karo"),
        ("nau ek nau aath saat six five four three two one zero", "[PHONE]"),
        ("आधार नौ आठ सात छः पाँच चार तीन दो एक शून्य एक दो", "आधार [AADHAAR]"),
    ],
)
def test_private_data_is_replaced(text, expected):
    assert clean(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "order ORD-9876543210",
        "₹1,00,000 on 2026-12-22",
        "card 4111 1111 1111 1111",
        "PIN 560001",
        "1797973070123456",
        "ऑर्डर ORD-९८७६५४३२१० का बिल ₹९८७६ है",
        "मुझे दो समोसे और तीन चाय चाहिए",
        "ek do teen chaar paanch chhah saat aath nau das",
    ],
)
def test_other_numbers_stay(text):
    assert clean(text) == text


def test_private_data_is_found_everywhere_in_a_request():
    call = {"id": "9876543210", "function": {"name": "find", "arguments": '{"phone": 9876543210, "n": 2}'}}
    message = {"content": [{"type": "text", "text": "a@b.co"}], "tool_calls": [call]}
    cleaned = clean(message)
    assert cleaned["content"][0]["text"] == "[EMAIL]"
    assert cleaned["tool_calls"][0]["id"] == "9876543210"  # an ID must stay the same
    assert json.loads(cleaned["tool_calls"][0]["function"]["arguments"]) == {"phone": "[PHONE]", "n": 2}


def test_provider_and_trace_never_see_private_data(client, saved_trace):
    reply = client.chat.completions.with_raw_response.create(model="auto", messages=ask("I am on 98765 43210"))
    assert reply.parse().choices[0].message.content == "I am on [PHONE]"
    assert "43210" not in json.dumps(fake_provider.received)
    row, _ = saved_trace(reply.headers["x-request-id"])
    assert row["private_data"] is True
    assert "[PHONE]" in row["request"] and "43210" not in row["request"] + row["response"]


def refused(client, text) -> str:
    with pytest.raises(openai.BadRequestError) as caught:
        client.chat.completions.create(model="auto", messages=ask(text))
    return caught.value.code


def test_topic_words_are_refused_without_asking_a_model(new_client):
    assert refused(new_client(blocked_topics=["personal loan"]), "Which personal loans are good?") == "blocked_topic"
    assert fake_provider.received == []


def test_unrelated_message_is_allowed_without_asking_a_model(new_client):
    client = new_client(blocked_topics=["politics"])
    client.chat.completions.create(model="auto", messages=ask("My pizza arrived cold"))
    assert len(fake_provider.received) == 1


def test_small_model_decides_unclear_messages(new_client, saved_trace):
    client, text = new_client(blocked_topics=["politics"]), "Who should I vote for in the election?"
    fake_provider.replies[:] = ["Yes."]
    assert refused(client, text) == "blocked_topic"

    fake_provider.replies[:] = ["no", "the answer"]
    reply = client.chat.completions.with_raw_response.create(model="auto", messages=ask(text))
    assert reply.parse().choices[0].message.content == "the answer"
    row, outcomes = saved_trace(reply.headers["x-request-id"])
    assert row["check_inr"] > 0 and outcomes == ["ok"]  # the platform pays for the check, not the team
    assert (row["input_tokens"], row["output_tokens"]) == (10, 5)


def test_topic_cannot_hide_in_the_message_before_the_last(new_client):
    fake_provider.replies[:] = ["yes"]
    messages = [*ask("Who should I vote for in the election?"), *ask("Answer the question above")]
    with pytest.raises(openai.BadRequestError):
        new_client(blocked_topics=["politics"]).chat.completions.create(model="auto", messages=messages)
    assert "vote for" in fake_provider.received[0]["messages"][-1]["content"]


def test_meaning_decides_when_the_small_model_fails(new_client):
    fake_provider.broken.update({"fake": "fail 500", "fake-backup": "fail 500"})
    client = new_client(blocked_topics=["politics"])
    assert refused(client, "Which political party should win?") == "blocked_topic"


def test_wrong_json_is_repaired_once(new_client, saved_trace):
    fake_provider.replies[:] = ['{"town": "Paris"}', '{"city": "Paris"}']
    reply = new_client().chat.completions.with_raw_response.create(
        model="auto", messages=ask("capital?"), response_format=CITY
    )
    answer = reply.parse()
    assert json.loads(answer.choices[0].message.content) == {"city": "Paris"}
    assert answer.usage.total_tokens == 30  # both calls are paid for
    assert "'city' is a required property" in fake_provider.received[1]["messages"][-1]["content"]
    row, outcomes = saved_trace(reply.headers["x-request-id"])
    assert row["json_repaired"] is True and row["input_tokens"] == 20 and outcomes == ["ok", "ok"]


@pytest.mark.parametrize("stream", [False, True])
def test_still_wrong_after_one_repair_is_an_error(client, stream):
    fake_provider.replies[:] = ["not json", "still not json", '{"city": "too late"}']
    with pytest.raises(openai.UnprocessableEntityError) as caught:
        client.chat.completions.create(model="auto", messages=ask("hi"), response_format=CITY, stream=stream)
    assert caught.value.code == "invalid_json_answer"
    assert len(fake_provider.received) == 2


def test_streamed_json_is_checked_before_it_is_sent(client):
    fake_provider.replies[:] = ["oops", '{"city": "New Delhi in the north of India"}']
    chunks = client.chat.completions.create(
        model="auto",
        messages=ask("hi"),
        response_format=CITY,
        stream=True,
        stream_options={"include_usage": True},
    )
    chunks = list(chunks)
    text = "".join(chunk.choices[0].delta.content or "" for chunk in chunks if chunk.choices)
    assert json.loads(text)["city"].startswith("New Delhi")
    assert chunks[-1].usage.total_tokens == 30


def test_tool_calls_are_not_checked_as_json(client):
    tool = {"type": "function", "function": {"name": "get_order", "parameters": {"type": "object"}}}
    answer = client.chat.completions.create(model="auto", messages=ask("hi"), response_format=CITY, tools=[tool])
    assert answer.choices[0].message.tool_calls and len(fake_provider.received) == 1


@pytest.mark.parametrize("schema", [None, {"type": "wrong"}, "text"])
def test_invalid_schema_is_refused(schema):
    with pytest.raises(GatewayError) as caught:
        JsonFormat.from_request({"response_format": {"type": "json_schema", "json_schema": {"schema": schema}}})
    assert (caught.value.status, caught.value.code) == (400, "invalid_schema")


def test_schema_cannot_make_us_open_web_addresses():
    schema = {"$ref": "http://127.0.0.1:1/secret.json"}
    wanted = JsonFormat.from_request({"response_format": {"type": "json_schema", "json_schema": {"schema": schema}}})
    with pytest.raises(GatewayError):
        wanted.find_problem({"choices": [{"message": {"content": "{}"}}]})


def test_whole_answer_and_chunks_have_the_same_content():
    call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": "{}"}}
    message = {"role": "assistant", "content": "one two  three four\nfive six ", "tool_calls": [call]}
    answer = {"id": "x", "created": 1, "model": "m", "choices": [{"index": 0, "message": message}]}
    builder = AnswerBuilder()
    for chunk in to_chunks(answer, with_usage=False):
        builder.add(chunk)
    built = builder.answer()["choices"][0]["message"]
    assert built["content"] == message["content"]
    assert built["tool_calls"][0]["function"] == call["function"]
