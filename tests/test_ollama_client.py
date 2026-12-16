import json

from albo.llm.client import OllamaClient
from albo.core.schema import EXTRACTION_TOOL


def test_ollama_client_returns_structured_json(monkeypatch):
    payload = {
        "message": {
            "content": json.dumps({"doc_type": "OTHER"}, ensure_ascii=False),
        },
        "prompt_eval_count": 12,
        "eval_count": 7,
        "total_duration": 2_500_000,
    }
    request = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    def post(url, *, json, timeout):
        request.update(url=url, body=json, timeout=timeout)
        return Response()

    monkeypatch.setattr("albo.llm.client.requests.post", post)
    client = OllamaClient("qwen3:4b", "http://localhost:11434/", num_ctx=4096)

    result = client.extract("system prompt", "user message", EXTRACTION_TOOL)

    assert request["url"] == "http://localhost:11434/api/chat"
    assert request["body"]["format"] == EXTRACTION_TOOL["input_schema"]
    assert request["body"]["options"] == {"temperature": 0, "num_ctx": 4096}
    assert result.data == {"doc_type": "OTHER"}
    assert result.usage == {"input_tokens": 12, "output_tokens": 7}
    assert result.latency_ms == 2


def test_ollama_client_drops_half_emoji_from_the_answer(monkeypatch):
    # The model wrote the JSON escape of half an emoji: json.loads turns it into a lone surrogate,
    # which used to crash the run when the answer was written to the database or the console.
    content = '{"doc_type": "DELIBERATION", "type_evidence": "DELIBERAZIONE \\ud83c DI GIUNTA \\ud83c\\udfdb"}'

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": content}}

    monkeypatch.setattr("albo.llm.client.requests.post", lambda url, *, json, timeout: Response())
    result = OllamaClient("llama3.1:latest").extract("system prompt", "user message", EXTRACTION_TOOL)

    assert result.data["type_evidence"] == "DELIBERAZIONE  DI GIUNTA \U0001f3db"
    result.data["type_evidence"].encode("utf-8")
