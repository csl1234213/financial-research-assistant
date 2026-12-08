"""Mock only the Ollama wire, API identity/billing and isolated DB binding."""

import json
from functools import partial

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import chat
from api.services import native_fact
from core import structured_financial_query as verified_fact
from core.intent_analyzer import IntentAnalyzer
from llm.adapters.ollama_provider import OllamaProvider
from llm.providers.provider_config import ProviderConfig
from models.user import User
from tests.test_structured_financial_query import moutai_rows, persisted_moutai  # noqa: F401

Q = "贵州茅台2025年总资产是多少？"


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("ok", 200),
        ("retry", 200),
        ("unavailable", 502),
        ("rate_limit", 429),
        ("rate_limit_budget", 429),
        ("rate_limit_recover", 200),
        ("service_recover", 200),
        ("service_down", 502),
        ("forbidden", 502),
        ("invalid_json", 422),
        ("missing", 422),
        ("type", 422),
        ("year", 422),
        ("extra", 422),
        ("refusal", 502),
        ("truncated", 502),
        ("unknown", 403),
        ("scope_mismatch", 422),
        ("injected_tenant", 422),
        ("duplicate", 422),
        ("repeat_final", 409),
        ("invented", 409),
        ("wrong_owner", 409),
        ("wrong_tenant", 409),
        ("timeout", 504),
        ("unsupported", 503),
    ],
)
def test_native_fact_endpoint(case, expected, request, monkeypatch):
    fixture = request.getfixturevalue("persisted_moutai")
    db = fixture["session"]
    owner = User(tenant_id=fixture["tenant_id"], email="owner@example.test", password_hash="fixture")
    db.add(owner)
    db.flush()
    fixture["document"].uploaded_by_user_id = owner.id
    db.commit()
    from types import SimpleNamespace

    principal = SimpleNamespace(
        id=owner.id + int(case == "wrong_owner"), tenant_id=owner.tenant_id + int(case == "wrong_tenant")
    )
    provider = OllamaProvider(ProviderConfig("ollama", "protocol-fixture", "", base_url="http://localhost:11434"))
    app = FastAPI()
    app.include_router(chat.router, prefix="/api/v1")
    app.dependency_overrides[chat.get_current_user] = lambda: principal
    app.dependency_overrides[chat.get_db] = lambda: None
    monkeypatch.setattr(chat, "configured_provider", lambda *_: None if case == "unsupported" else provider)
    monkeypatch.setattr(chat, "can_chat", lambda *_: True)
    monkeypatch.setattr(chat, "record_usage", lambda **kw: True)
    traces = []
    monkeypatch.setattr(native_fact, "finish_trace", lambda *args: traces.append(args))
    original = verified_fact.lookup_persisted_financial_fact
    seen = []

    def lookup(**kwargs):
        seen.append(kwargs)
        return original(session_factory=fixture["session_factory"], **kwargs)

    monkeypatch.setattr(verified_fact, "lookup_persisted_financial_fact", lookup)
    if case == "timeout":
        monkeypatch.setattr(native_fact, "TOOL_TIMEOUT", 0)
    fields = dict(
        company=IntentAnalyzer().analyze(Q)["companies"][0],
        metric="total_assets",
        fiscal_year=2025,
        query_type="FINANCIAL_FACT_QUERY",
    )
    requests = []

    def wire(req):
        body = json.loads(req.content)
        requests.append(body)
        assert req.url.path == "/api/chat" and body["stream"] is False
        message = {"role": "assistant", "content": ""}
        if "format" in body:
            if case == "rate_limit_budget":
                return httpx.Response(429, headers={"Retry-After": "99999"})
            if case == "rate_limit_recover" and len(requests) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            if case == "service_down" or (case == "service_recover" and len(requests) == 1):
                return httpx.Response(503)
            if case == "forbidden":
                return httpx.Response(403)
            if case == "rate_limit":
                return httpx.Response(429)
            if case == "unavailable" or (case == "retry" and len(requests) == 1):
                raise httpx.ConnectError("fixture")
            assert body["format"]["additionalProperties"] is False
            values = fields.copy()
            if case == "missing":
                del values["company"]
            if case == "extra":
                values["amount"] = 42
            if case in ("year", "type"):
                values["fiscal_year"] = 123 if case == "year" else "2025"
            if case == "refusal":
                message["refusal"] = "fixture"
            message["content"] = "{" if case == "invalid_json" else json.dumps(values)
        elif "tools" in body:
            assert [t["function"]["name"] for t in body["tools"]] == ["verified_fact"]
            args = fields if case != "injected_tenant" else {**fields, "tenant_id": 7}
            if case == "scope_mismatch":
                args = {**fields, "company": "Other issuer"}
            message["tool_calls"] = [
                {"function": {"name": "sql" if case == "unknown" else "verified_fact", "arguments": args}}
            ] * (2 if case == "duplicate" else 1)
        else:
            result = body["messages"][-1]
            assert result["role"] == "tool" and result["tool_name"] == "verified_fact"
            assert body["messages"][-2]["tool_calls"][0]["function"]["arguments"] == fields
            output = json.loads(result["content"])
            assert output["citations"][0]["document_version"] == fixture["document"].content_sha256
            message["content"] = output["answer"] if case != "invented" else "invented"
            if case == "repeat_final":
                message["tool_calls"] = body["messages"][-2]["tool_calls"]
        return httpx.Response(
            200, json={"done": True, "done_reason": "length" if case == "truncated" else "stop", "message": message}
        )

    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", partial(client_class, transport=httpx.MockTransport(wire)))
    response = TestClient(app).post("/api/v1/chat/native-fact", json={"question": Q})
    assert response.status_code == expected, response.text
    assert len(seen) <= 1 and len(requests) <= 4
    if case in {"rate_limit_budget", "forbidden"}:
        assert len(requests) == 1 and seen == []
    if case == "service_down":
        assert len(requests) == 2 and seen == []
    if case in {"rate_limit_recover", "service_recover"}:
        assert len(requests) == 4 and len(seen) == 1
    if case != "unsupported":
        trace, status, meta = traces[0]
        path = [span.node_name for span in trace.spans]
        assert path[-1] == ("fact_finalize" if expected == 200 else "safe_failure")
        assert meta["model_count"] == len(requests) == len(meta["usage"]["calls"])
        assert meta["tool_count"] == path.count("tool_execution")
        if case == "unavailable":
            assert path == ["fact_plan", "structured_intent", "structured_intent", "safe_failure"]
            assert meta["retry_count"] == 1 and seen == []
        if case in {"ok", "retry"}:
            assert path == ["fact_plan"] + ["structured_intent"] * (1 + int(case == "retry")) + [
                "tool_selection", "tool_validation", "tool_execution", "answer_generation",
                "evidence_validation", "fact_finalize"]
        if case == "ok":
            # Same compiled graph, different owner in same tenant: no stale tool result.
            principal.id += 1
            other = TestClient(app).post("/api/v1/chat/native-fact", json={"question": Q})
            assert other.status_code == 409 and "citations" not in other.json()
            assert traces[-1][2]["model_count"] == 2
            assert traces[-1][2]["tool_count"] == 1
            assert all(m["role"] != "tool" for req in requests[3:] for m in req["messages"])
            assert seen.pop()["owner_user_id"] == principal.id
    if case in {"rate_limit", "invalid_json", "missing", "type", "year", "extra", "refusal", "truncated",
                "unknown", "scope_mismatch", "injected_tenant", "duplicate", "unsupported"}:
        assert seen == []
    if expected == 200:
        assert len(seen) == 1 and seen[0]["owner_user_id"] == owner.id
        assert response.json()["usage"]["total_tokens"] is None
        assert response.json()["citations"][0]["page"] > 0
    else:
        assert "report" not in response.json()
