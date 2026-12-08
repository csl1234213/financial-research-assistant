"""Fail-closed streaming lane for self-contained social turns only."""

import asyncio
import time
from contextlib import aclosing

import anyio
import httpx
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from api.schemas.response import ChatResponse
from config.llm import LLM_CONNECT_TIMEOUT, LLM_READ_TIMEOUT, LLM_TIMEOUT, LLM_TOTAL_DEADLINE
from core.usage_events import ResourceType, UsageEvent
from llm.adapters.ollama_provider import OllamaProvider
from llm.providers.provider_config import ProviderConfig
from llm.providers.provider_models import ChatRequest
from services.agent_runtime.runtime import _record_message
from services.llm_settings_service import get_runtime_llm_settings
from services.usage_service import record_usage


class NativeStreamResponse(StreamingResponse):
    """Also observe disconnect while awaiting upstream (including ASGI 2.4)."""

    async def __call__(self, scope, receive, send):
        async with aclosing(self.body_iterator):
            async with anyio.create_task_group() as group:

                async def watch_disconnect():
                    await self.listen_for_disconnect(receive)
                    group.cancel_scope.cancel()

                group.start_soon(watch_disconnect)
                try:
                    await self.stream_response(send)
                except OSError:
                    pass  # disconnected between provider delta and downstream send
                finally:
                    group.cancel_scope.cancel()


def social_choices(request):
    # Exact whole utterances only. No document, history, substring classifier
    # or client-supplied mode can turn a research question into social chat.
    if request.company is not None:
        return ()
    q = request.question.strip().casefold().rstrip("!！。.").strip()
    chinese = request.answer_language == "zh-CN" or (request.answer_language is None and q in {"你好", "谢谢"})
    if q in {"hi", "hello", "你好"}:
        return ("你好！", "你好！有什么可以帮你？") if chinese else ("Hello!", "Hi! How can I help?")
    if q in {"thanks", "thank you", "谢谢"}:
        return ("不客气！", "很高兴能帮到你。") if chinese else ("You're welcome!", "Happy to help!")
    return ()


def configured_provider(db, user):
    settings = get_runtime_llm_settings(db, tenant_id=user.tenant_id, user_id=user.id)
    if settings.default_provider != "ollama" or not settings.provider_models.get("ollama"):
        return None
    options = settings.provider_configs.get("ollama")
    if options is None:
        return None
    return OllamaProvider(
        ProviderConfig(
            provider="ollama",
            model=settings.provider_models["ollama"],
            api_key="",
            base_url=options.get("base_url"),
            timeout=LLM_TIMEOUT,
            read_timeout=LLM_READ_TIMEOUT,
            connect_timeout=LLM_CONNECT_TIMEOUT,
            total_deadline=LLM_TOTAL_DEADLINE,
        )
    )


async def social_events(provider, request, choices, tenant_id, user_id, sse):
    started = time.monotonic()
    yield sse("status", {"state": "processing", "mode": "native"})
    text = ""
    call = ChatRequest(
        messages=[{"role": "user", "content": request.question}],
        system_prompt="Respond with exactly one of these social replies: " + " | ".join(choices),
        max_tokens=48,
        deadline=started + LLM_TOTAL_DEADLINE,
    )
    try:
        async with asyncio.timeout_at(asyncio.get_running_loop().time() + max(0, call.deadline - time.monotonic())):
            async with aclosing(provider.stream_chat(call)) as stream:
                async for kind, value in stream:
                    if kind == "done":
                        usage = value
                        break
                    # Validate BEFORE each release. Even a misbehaving model
                    # cannot leak financial claims into this ungrounded lane.
                    text += value
                    if not any(reply.startswith(text) for reply in choices):
                        raise ValueError("Invalid social reply")
                    yield sse("delta", {"text": value})
                else:
                    raise ValueError("Incomplete stream")
        if text not in choices:
            raise ValueError("Incomplete social reply")
        saved = await run_in_threadpool(
            record_usage,
            tenant_id=tenant_id,
            user_id=user_id,
            event_type=UsageEvent.CHAT_REQUEST,
            resource_type=ResourceType.CHAT,
            quantity=1,
            metadata={"endpoint": "/api/v1/chat", "stream": True, "provider": "ollama", **usage},
        )
        if saved is None:
            raise RuntimeError("Usage not recorded")
        for role, content in (("user", request.question), ("assistant", text)):
            await run_in_threadpool(
                _record_message, tenant_id, user_id, request.thread_id or "default", role=role, content=content
            )
        result = ChatResponse(
            report=text,
            citations=[],
            plan={},
            usage=usage,
            reasoning={"intent": "social", "companies": [], "research_mode": "social", "evidence_count": 0},
            execution_time=time.monotonic() - started,
        )
        yield sse("complete", result.model_dump(mode="json"))
    except (TimeoutError, httpx.TimeoutException):
        yield sse("error", {"status": 504, "detail": "Local model stream timed out."})
    except httpx.HTTPStatusError as exc:
        status = 429 if exc.response.status_code == 429 else 502
        yield sse("error", {"status": status, "detail": "Local model stream unavailable."})
    except Exception:
        yield sse("error", {"status": 502, "detail": "Chat stream could not complete."})
