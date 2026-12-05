"""The local model through Ollama, with httpx answering in its place: no Ollama needs to be running."""

import json

import httpx
import pytest

from craig_transcriber.llm.base import LLMUnavailable
from craig_transcriber.llm.ollama import OllamaProvider, json_schema

URL = "http://localhost:11434/api/chat"


def test_geminis_schema_becomes_json_schema():
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["id"],
                                         "properties": {"id": {"type": "INTEGER"}, "text": {"type": "STRING"}}}}
    assert json_schema(schema) == {"type": "array", "items": {"type": "object", "required": ["id"],
                                                              "properties": {"id": {"type": "integer"}, "text": {"type": "string"}}}}


def test_an_answer_and_what_was_asked(monkeypatch):
    sent = {}

    def post(url, timeout, json):
        sent.update(url=url, body=json)
        return httpx.Response(200, json={"message": {"content": '{"id": 1}'}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    llm = OllamaProvider("qwen3:4b", "http://localhost:11434/", think=False)
    assert llm.complete("be brief", "Who is Valthoraak?", schema={"type": "OBJECT"}, temperature=0.1) == '{"id": 1}'
    body = sent["body"]
    assert sent["url"] == URL and body["model"] == "qwen3:4b" and body["stream"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"] and body["messages"][1]["content"] == "Who is Valthoraak?"
    assert body["format"] == {"type": "object"} and body["think"] is False and body["options"] == {"temperature": 0.1}
    assert llm.describe() == "qwen3:4b (local)"
    with pytest.raises(LLMUnavailable, match="pictures"):
        llm.complete("s", "p", images=[(b"png", "image/png")])


def test_the_answer_streams_in_pieces(monkeypatch):
    lines = [json.dumps({"message": {"content": piece}}) for piece in ("Valth", "", "oraak")] + ["", json.dumps({"done": True})]
    answering(monkeypatch, httpx.Response(200, text="\n".join(lines)))
    assert list(OllamaProvider().stream("s", "p")) == ["Valth", "oraak"]


def answering(monkeypatch, response):
    """httpx.stream answered by `response` instead of a running Ollama."""
    client = httpx.Client(transport=httpx.MockTransport(lambda request: response))
    monkeypatch.setattr(httpx, "stream", lambda method, url, **kw: client.stream(method, url, json=kw.get("json")))


@pytest.mark.parametrize("answer, said", [
    (httpx.ConnectError("refused"), "Ollama is not running at http://localhost:11434"),
    (httpx.Response(404, text="model not found"), "ollama pull qwen3:4b"),
    (httpx.Response(500, text="out of memory"), "Ollama error 500: out of memory"),
])
def test_what_goes_wrong_is_said_plainly(monkeypatch, answer, said):
    def post(url, timeout, json):
        if isinstance(answer, Exception):
            raise answer
        answer.request = httpx.Request("POST", url)
        return answer

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(LLMUnavailable, match=said.replace("(", r"\(")):
        OllamaProvider().complete("s", "p")


def test_a_refused_stream_says_why(monkeypatch):
    answering(monkeypatch, httpx.Response(404, text="model not found"))
    with pytest.raises(LLMUnavailable, match="ollama pull"):
        list(OllamaProvider().stream("s", "p"))
