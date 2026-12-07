
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.agent_runtime import AgentRuntime
from api.routers import chat
from core import core_engine
from core.intent_analyzer import IntentAnalyzer
from core.structured_financial_query import lookup_persisted_financial_fact
from models.user import User
from services.agent_runtime import runtime
from tests.test_structured_financial_query import moutai_rows, persisted_moutai  # noqa: F401


def test_main_chat_resolves_three_turns_from_stored_user_messages(request, monkeypatch):
    data = request.getfixturevalue("persisted_moutai")
    db = data["session"]
    user = User(email="multi@example.test", tenant_id=data["tenant_id"], password_hash="fixture")
    db.add(user)
    db.commit()
    factory = data["session_factory"]
    monkeypatch.setattr(runtime, "SessionLocal", factory)
    monkeypatch.setattr(runtime, "_load_runtime_llm_settings", lambda *_: None)
    from observability import tracer

    monkeypatch.setattr(tracer, "SessionLocal", factory)
    queries = []

    def lookup(**kw):
        queries.append((kw["fiscal_year"], kw["canonical_metric"]))
        return lookup_persisted_financial_fact(session_factory=factory, **kw)

    engine = AgentRuntime(
        planner=None,
        executor=None,
        reasoner=None,
        retriever=None,
        intent_analyzer=IntentAnalyzer(),
        structured_fact_lookup=lookup,
    )
    monkeypatch.setattr(core_engine, "_get_runtime", lambda: engine)
    app = FastAPI()
    app.include_router(chat.router)
    app.dependency_overrides[chat.get_optional_user] = lambda: user
    app.dependency_overrides[chat.get_db] = lambda: None
    monkeypatch.setattr(chat, "can_chat", lambda *_: True)
    monkeypatch.setattr(chat, "record_usage", lambda **kw: True)
    from time import perf_counter
    client = TestClient(app)
    for q, year, metric in [
        ("贵州茅台2025年总资产是多少？", "2025", "total_assets"),
        ("那上一年呢？", "2024", "total_assets"),
        ("净利润呢？", "2024", "net_income"),
    ]:
        started = perf_counter()
        response = client.post("/chat", json={"question": q, "answer_language": "zh-CN", "thread_id": "multi"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["execution"]["provider_calls"] == 0
        print("observed",year,metric,round((perf_counter()-started)*1000,1),"ms", "calls=0")
        assert queries[-1] == (year, metric)
        assert len(body["citations"]) == 1, body
        cite = body["citations"][0]
        assert cite["canonical_metric"] == metric and str(cite["fiscal_year"]) == year
        assert cite["page"] and cite["document_version"] == data["document"].content_sha256
        assert (
            body["report"]
            == body["planning"]["structured_financial_query"]["financial_presentation"]["rendered"]["zh-CN"]
        )
    assert len(queries) == 3
    ambiguous = client.post("/chat",json={"question":"那上一年呢？","answer_language":"zh-CN","thread_id":"other"})
    assert ambiguous.status_code == 200
    assert ambiguous.json()["reasoning"]["intent"] == "CLARIFICATION"
    assert ambiguous.json()["citations"] == [] and len(queries) == 3
