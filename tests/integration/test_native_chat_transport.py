"""Drive ASGI send/receive live; real loopback HTTP to an Ollama protocol fixture."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from api.routers import chat
from api.services import social_stream
from llm.adapters.ollama_provider import OllamaProvider
from llm.providers.provider_config import ProviderConfig


@pytest.mark.parametrize("scenario", ["ok", "cancel", "timeout", "429", "partial_eof", "unsafe", "unknown_usage"])
def test_native_asgi(scenario, monkeypatch):
    async def exercise():
        release, disconnected = asyncio.Event(), asyncio.Event()
        calls, records, events = [], [], []
        receive_queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        async def upstream(reader, writer):
            try:
                header = await reader.readuntil(b"\r\n\r\n")
                length = int(
                    next(x.split(b":")[1] for x in header.lower().splitlines() if x.startswith(b"content-length:"))
                )
                calls.append(json.loads(await reader.readexactly(length)))
                if scenario == "429":
                    writer.write(b"HTTP/1.1 429 Limited\r\nContent-Length: 0\r\n\r\n")
                    return
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nConnection: close\r\n\r\n")
                if scenario == "timeout":
                    await reader.read()
                    return

                def chunk(content, done, **kw):
                    writer.write(json.dumps(dict(message={"content": content}, done=done, **kw)).encode() + b"\n")

                chunk("He", False)
                await writer.drain()
                if scenario == "cancel":
                    await reader.read()
                    return
                await asyncio.wait_for(release.wait(), 3)  # only ASGI delta receipt unblocks generation
                await asyncio.sleep(0.05)
                if scenario != "partial_eof":
                    chunk(
                        " unverified amount" if scenario == "unsafe" else "llo!",
                        True,
                        **({} if scenario == "unknown_usage" else {"prompt_eval_count": 9, "eval_count": 3}),
                    )
            finally:
                writer.close()
                await writer.wait_closed()
                disconnected.set()

        server = await asyncio.start_server(upstream, "127.0.0.1", 0)
        async with server:
            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            provider = OllamaProvider(
                ProviderConfig("ollama", "fixture", "", base_url=url, read_timeout=0.15 if scenario == "timeout" else 3)
            )
            app = FastAPI()
            app.include_router(chat.router)
            app.dependency_overrides[chat.get_db] = lambda: None
            app.dependency_overrides[chat.get_optional_user] = lambda: SimpleNamespace(tenant_id=17, id=81)
            monkeypatch.setattr(chat, "can_chat", lambda db, tenant: tenant == 17)
            monkeypatch.setattr(chat, "configured_provider", lambda db, user: provider)
            monkeypatch.setattr(social_stream, "record_usage", lambda **kw: records.append(kw) or True)
            monkeypatch.setattr(social_stream, "_record_message", lambda *a, **kw: None)
            await receive_queue.put({"type": "http.request", "body": b'{"question":"hello","stream":true}'})
            started = loop.time()

            async def send(msg):
                if msg["type"] == "http.response.start":
                    assert msg["status"] == 200
                elif msg.get("body"):
                    name, data = msg["body"].decode().strip().splitlines()
                    events.append((name[7:], json.loads(data[6:]), loop.time() - started))
                    if name == "event: delta":
                        if scenario == "cancel":
                            await receive_queue.put({"type": "http.disconnect"})
                        release.set()

            scope = dict(
                type="http",
                asgi={"version": "3.0", "spec_version": "2.4"},
                http_version="1.1",
                method="POST",
                scheme="http",
                path="/chat",
                raw_path=b"/chat",
                query_string=b"",
                headers=[(b"content-type", b"application/json")],
                server=("test", 80),
                client=("test", 1),
            )
            await asyncio.wait_for(app(scope, receive_queue.get, send), 5)
            await asyncio.wait_for(disconnected.wait(), 2)
            assert len(calls) == 1 and calls[0]["stream"] is True
            names = [e[0] for e in events]
            assert names[0] == "status"
            if scenario in {"ok", "unknown_usage"}:
                assert names == ["status", "delta", "delta", "complete"]
                assert events[-1][1]["report"] == "Hello!"
                assert records[0]["tenant_id"] == 17 and records[0]["user_id"] == 81
                assert records[0]["metadata"]["input_tokens"] == (9 if scenario == "ok" else None)
                print(scenario, "status/first-content/complete seconds:", *(round(events[i][2], 4) for i in (0, 1, -1)))
            elif scenario == "cancel":
                assert names == ["status", "delta"]
            else:
                assert names == (
                    ["status", "delta", "error"] if scenario in {"partial_eof", "unsafe"} else ["status", "error"]
                )
                assert events[-1][1]["status"] == {"429": 429, "timeout": 504}.get(scenario, 502)
            assert "unverified amount" not in str(events)

    asyncio.run(exercise())


def test_safe_lane_is_closed_to_ambiguous_or_scoped_requests():
    from api.schemas.request import ChatRequest

    for question, company in [("Hello! What was revenue?", None), ("thanks", "Example"), ("and last year?", None)]:
        assert not social_stream.social_choices(ChatRequest(question=question, company=company))


def test_unsupported_provider_falls_back_without_changing_owner(monkeypatch):
    from fastapi.testclient import TestClient

    seen = []

    def settings(db, *, tenant_id, user_id):
        seen.append((tenant_id, user_id))
        return SimpleNamespace(default_provider="unsupported")

    monkeypatch.setattr(social_stream, "get_runtime_llm_settings", settings)
    monkeypatch.setattr(chat, "can_chat", lambda *_: True)
    monkeypatch.setattr(chat.chat_service, "chat", lambda **kw: (_ for _ in ()).throw(RuntimeError("offline")))
    app = FastAPI()
    app.include_router(chat.router)
    app.dependency_overrides[chat.get_db] = lambda: None
    app.dependency_overrides[chat.get_optional_user] = lambda: SimpleNamespace(tenant_id=13, id=42)
    result = TestClient(app).post("/chat", json={"question": "Hello", "stream": True})
    assert seen == [(13, 42)]
    assert "verified_fallback" in result.text and "event: error" in result.text and "event: delta" not in result.text
