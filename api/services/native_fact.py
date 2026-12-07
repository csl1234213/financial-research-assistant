"""One schema turn, one read-only call, one evidence-checked final turn."""

import asyncio
import json
import time
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from agent.tools.tool_context import ToolContext
from agent.tools.tool_engine import ToolEngine
from agent.tools.tool_enums import ToolStatus
from config.llm import LLM_TOTAL_DEADLINE
from core.intent_analyzer import IntentAnalyzer
from llm.providers.provider_exceptions import ProviderError
from llm.providers.provider_models import ChatRequest
from llm.usage import collect_usage, record_failed_usage, record_usage, summarize_usage
from observability.tracer import add_span, finish_trace, start_trace

TOOL_TIMEOUT = 5


class FactIntent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    company: str = Field(min_length=1, max_length=128)
    fiscal_year: int = Field(ge=1900, le=2100)
    metric: str = Field(min_length=1, max_length=96)
    query_type: Literal["FINANCIAL_FACT_QUERY"]


async def research(provider, question, tenant, user, language):
    authority = IntentAnalyzer().analyze(question)
    if (
        authority.get("intent") != "FINANCIAL_FACT_QUERY"
        or len(authority.get("companies", [])) != 1
        or not authority.get("canonical_metric")
        or not authority.get("fiscal_year")
        or not str(authority["fiscal_year"]).isdigit()
        or not 1900 <= int(authority["fiscal_year"]) <= 2100
    ):
        raise HTTPException(422, "UNSUPPORTED_FACT_INTENT")
    expected = FactIntent(
        company=authority["companies"][0],
        metric=authority["canonical_metric"],
        fiscal_year=int(authority["fiscal_year"]),
        query_type=authority["intent"],
    )
    trace = start_trace(tenant_id=tenant, user_id=user)
    end = time.monotonic() + LLM_TOTAL_DEADLINE
    messages = [{"role": "user", "content": question}]
    schema = FactIntent.model_json_schema()
    tool = {
        "type": "function",
        "function": {"name": "verified_fact", "description": "Look up the verified fact", "parameters": schema},
    }
    retries = 0
    status = "failed"
    failure = None

    async def turn(stage, history, prompt, **kwargs):
        nonlocal retries
        started = time.monotonic()
        for attempt in range(2):
            try:
                response = await provider.native_turn(
                    ChatRequest(history, system_prompt=prompt, deadline=end), **kwargs
                )
                record_usage(response)
                add_span(trace, stage, status="success", duration_ms=(time.monotonic() - started) * 1000)
                return response
            except httpx.ConnectError:
                record_failed_usage(provider.provider_name, provider.model)
                if attempt or retries:
                    raise
                retries += 1
                await asyncio.sleep(0.05)
            except Exception:
                record_failed_usage(provider.provider_name, provider.model)
                raise

    try:
        async with asyncio.timeout(LLM_TOTAL_DEADLINE):
            with collect_usage() as calls:
                data = await turn(
                    "schema", messages, "Extract the explicit financial query, not an answer.", response_schema=schema
                )
                if data.tool_calls or FactIntent.model_validate(data.structured_result) != expected:
                    raise HTTPException(422, "INTENT_MISMATCH")
                history = messages + [
                    {
                        "role": "user",
                        "content": "Use verified_fact for this validated intent: " + expected.model_dump_json(),
                    }
                ]
                choice = await turn("tool_choice", history, "Request exactly one verified_fact lookup.", tools=[tool])
                if len(choice.tool_calls) != 1:
                    raise HTTPException(422, "ONE_TOOL_CALL_REQUIRED")
                fn = choice.tool_calls[0].get("function")
                if not isinstance(fn, dict) or fn.get("name") != "verified_fact":
                    raise HTTPException(403, "TOOL_NOT_ALLOWED")
                if FactIntent.model_validate(fn.get("arguments")) != expected:
                    raise HTTPException(422, "TOOL_ARGUMENT_MISMATCH")
                ctx = ToolContext(
                    tenant_id=tenant,
                    user_id=user,
                    parameters=dict(
                        query=question,
                        company=expected.company,
                        canonical_metric=expected.metric,
                        fiscal_year=str(expected.fiscal_year),
                        period_semantics=authority["period_semantics"],
                        response_language=language,
                    ),
                )
                engine = ToolEngine(lambda name, c: name == "verified_fact" and c is ctx and tenant > 0 and user > 0)
                start = time.monotonic()
                try:
                    result = await asyncio.wait_for(
                        asyncio.to_thread(engine.execute, ctx, "verified_fact"), TOOL_TIMEOUT
                    )
                except TimeoutError:
                    add_span(trace, "verified_fact", status="timeout", duration_ms=(time.monotonic() - start) * 1000)
                    raise
                add_span(
                    trace, "verified_fact", status=result.status.value, duration_ms=(time.monotonic() - start) * 1000
                )
                if result.status != ToolStatus.SUCCESS:
                    raise HTTPException(409, "NO_VERIFIED_OWNED_FACT")
                # Ollama correlates by tool_name; no synthetic OpenAI call ID.
                history += [
                    {"role": "assistant", "content": choice.content, "tool_calls": list(choice.tool_calls)},
                    {
                        "role": "tool",
                        "tool_name": "verified_fact",
                        "content": json.dumps(result.output, ensure_ascii=False),
                    },
                ]
                final = await turn("final", history, "Return only the verified answer string, verbatim.")
                if final.tool_calls or final.content != result.output["answer"]:
                    raise HTTPException(409, "UNVERIFIED_FINAL_RESPONSE")
                status = "success"
                return {
                    "report": final.content,
                    "citations": result.output["citations"],
                    "usage": summarize_usage(calls),
                }
    except ValidationError as exc:
        failure = "STRUCTURED_OUTPUT_ERROR"
        raise HTTPException(422, failure) from exc
    except (TimeoutError, httpx.TimeoutException) as exc:
        failure = "NATIVE_DEADLINE"
        raise HTTPException(504, failure) from exc
    except httpx.HTTPStatusError as exc:
        failure = "UPSTREAM_RATE_LIMIT" if exc.response.status_code == 429 else "UPSTREAM_HTTP_ERROR"
        raise HTTPException(429 if exc.response.status_code == 429 else 502, failure) from exc
    except (ProviderError, httpx.HTTPError, ValueError, NotImplementedError) as exc:
        failure = type(exc).__name__
        raise HTTPException(502, "NATIVE_PROTOCOL_UNAVAILABLE") from exc
    except HTTPException as exc:
        failure = exc.detail
        raise
    finally:
        await run_in_threadpool(finish_trace, trace, status, {"retry_count": retries, "failure": failure,
                                                              "usage": summarize_usage(calls)})
