"""Native fact branch of the shared graph. Only serializable updates enter state."""

import asyncio
import json
import math
import random
import time
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx
from fastapi import HTTPException
from langgraph.graph import END
from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent.tools.tool_context import ToolContext
from agent.tools.tool_engine import ToolEngine
from agent.tools.tool_enums import ToolStatus
from core.intent_analyzer import IntentAnalyzer
from llm.providers.provider_models import ChatRequest
from llm.usage import record_failed_usage, record_usage
from observability.tracer import add_span
from services.agent_runtime.graph import AgentGraphContext


class FactIntent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    company: str = Field(min_length=1, max_length=128)
    fiscal_year: int = Field(ge=1900, le=2100)
    metric: str = Field(min_length=1, max_length=96)
    query_type: Literal["FINANCIAL_FACT_QUERY"]


async def plan(s, r):
    a = IntentAnalyzer().analyze(s["question"])
    year = str(a.get("fiscal_year", ""))
    if (
        a.get("intent") != "FINANCIAL_FACT_QUERY"
        or len(a.get("companies") or []) != 1
        or not a.get("canonical_metric")
        or not year.isdigit()
        or not 1900 <= int(year) <= 2100
    ):
        raise HTTPException(422, "UNSUPPORTED_FACT_INTENT")
    return {
        "expected": FactIntent(
            company=a["companies"][0], fiscal_year=int(year), metric=a["canonical_metric"], query_type=a["intent"]
        ).model_dump(),
        "semantics": a["period_semantics"],
    }


async def turn(s, r, history, prompt, **kwargs):
    provider = r["provider"]
    try:
        result = await provider.native_turn(
            ChatRequest(history, system_prompt=prompt, deadline=r["deadline"]), **kwargs
        )
    except (Exception, asyncio.CancelledError):
        record_failed_usage(provider.provider_name, provider.model)
        raise
    record_usage(result)
    return result


async def schema(s, r):
    history = [{"role": "user", "content": s["question"]}]
    result = await turn(
        s,
        r,
        history,
        "Extract the explicit financial query, not an answer.",
        response_schema=FactIntent.model_json_schema(),
    )
    if result.tool_calls or FactIntent.model_validate(result.structured_result).model_dump() != s["expected"]:
        raise HTTPException(422, "INTENT_MISMATCH")
    return {
        "history": history
        + [
            {
                "role": "user",
                "content": "Use verified_fact for this validated intent: "
                + json.dumps(s["expected"], ensure_ascii=False),
            }
        ]
    }


async def choose(s, r):
    definition = {
        "type": "function",
        "function": {
            "name": "verified_fact",
            "description": "Look up the verified fact",
            "parameters": FactIntent.model_json_schema(),
        },
    }
    result = await turn(s, r, s["history"], "Request exactly one verified_fact lookup.", tools=[definition])
    return {"choice": {"role": "assistant", "content": result.content, "tool_calls": list(result.tool_calls)}}


async def validate(s, r):
    calls = s["choice"]["tool_calls"]
    if len(calls) != 1 or s["tool_count"]:
        raise HTTPException(422, "ONE_TOOL_CALL_REQUIRED")
    fn = calls[0].get("function")
    if not isinstance(fn, dict) or fn.get("name") != "verified_fact":
        raise HTTPException(403, "TOOL_NOT_ALLOWED")
    if FactIntent.model_validate(fn.get("arguments")).model_dump() != s["expected"]:
        raise HTTPException(422, "TOOL_ARGUMENT_MISMATCH")
    return {"authorized": True}


async def execute(s, r):
    if not s.get("authorized") or s["tool_count"] != 1:
        raise HTTPException(403, "TOOL_NOT_ALLOWED")
    intent = s["expected"]
    ctx = ToolContext(
        tenant_id=r["tenant"],
        user_id=r["user"],
        parameters=dict(
            query=s["question"],
            company=intent["company"],
            canonical_metric=intent["metric"],
            fiscal_year=str(intent["fiscal_year"]),
            period_semantics=s["semantics"],
            response_language=r["language"],
        ),
    )
    engine = ToolEngine(lambda name, c: name == "verified_fact" and c is ctx and r["tenant"] > 0 and r["user"] > 0)
    result = await asyncio.wait_for(asyncio.to_thread(engine.execute, ctx, "verified_fact"), r["tool_timeout"])
    if result.status != ToolStatus.SUCCESS or not result.output.get("citations"):
        raise HTTPException(409, "NO_VERIFIED_OWNED_FACT")
    return {"fact": result.output}


async def generate(s, r):
    history = s["history"] + [
        s["choice"],
        {"role": "tool", "tool_name": "verified_fact", "content": json.dumps(s["fact"], ensure_ascii=False)},
    ]
    final = await turn(s, r, history, "Return only the verified answer string, verbatim.")
    return {"candidate": final.content, "extra_call": bool(final.tool_calls)}


async def evidence(s, r):
    if s["extra_call"] or s["candidate"] != s["fact"]["answer"]:
        raise HTTPException(409, "UNVERIFIED_FINAL_RESPONSE")
    return {"verified": True}


async def publish(s, r):
    if not s.get("verified"):
        raise HTTPException(409, "UNVERIFIED_FINAL_RESPONSE")
    return {"published": True}


async def refuse(s, r):
    return {"published": False}


STEPS = {
    "fact_plan": plan,
    "structured_intent": schema,
    "tool_selection": choose,
    "tool_validation": validate,
    "tool_execution": execute,
    "answer_generation": generate,
    "evidence_validation": evidence,
    "fact_finalize": publish,
    "safe_failure": refuse,
}
MODEL_NODES = {"structured_intent", "tool_selection", "answer_generation"}


def retry_delay(error, retries):
    if retries:
        return None
    delay = min(0.05 * 2**retries, 1.0) + random.uniform(0, 0.025)
    if isinstance(error, httpx.ConnectError):
        return delay
    if error.response.status_code not in {429, 502, 503, 504}:
        return None
    value = error.response.headers.get("Retry-After")
    # Preserve immediate 429 unless upstream supplies an explicit retry policy.
    if value is None:
        return None if error.response.status_code == 429 else delay
    try:
        try:
            wait = float(value)
        except ValueError:
            wait = parsedate_to_datetime(value).timestamp() - time.time()
        return max(delay, wait) if math.isfinite(wait) else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None
NEXT = {
    "fact_plan": "structured_intent",
    "structured_intent": "tool_selection",
    "tool_selection": "tool_validation",
    "tool_validation": "tool_execution",
    "tool_execution": "answer_generation",
    "answer_generation": "evidence_validation",
    "evidence_validation": "fact_finalize",
}


def wrapped(name, action):
    async def node(state, runtime: Runtime[AgentGraphContext]):
        r = runtime.context["native_runtime"]
        s = dict(state["native"])
        start = time.monotonic()
        s["retry"] = False
        backoff = None
        if name in MODEL_NODES:
            s["model_count"] += 1
        if name == "tool_execution":
            s["tool_count"] += 1
        try:
            if name == "safe_failure":
                s.update(await action(s, r))
            else:
                async with asyncio.timeout(max(0, r["deadline"] - start)):
                    if start >= r["deadline"]:
                        raise TimeoutError()
                    s.update(await action(s, r))
        except (httpx.ConnectError, httpx.HTTPStatusError) as exc:
            delay = retry_delay(exc, s["retries"]) if name in MODEL_NODES else None
            if delay is not None and r["deadline"] - time.monotonic() > delay:
                s.update(retries=1, retry=True)
                backoff = delay
                await asyncio.sleep(delay)
            else:
                limited = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429
                s["error"] = (429, "UPSTREAM_RATE_LIMIT") if limited else (502, "NATIVE_PROTOCOL_UNAVAILABLE")
        except (TimeoutError, httpx.TimeoutException):
            s["error"] = (504, "NATIVE_DEADLINE")
        except ValidationError:
            s["error"] = (422, "STRUCTURED_OUTPUT_ERROR")
        except HTTPException as exc:
            s["error"] = (exc.status_code, exc.detail)
        except Exception:
            s["error"] = (502, "NATIVE_PROTOCOL_UNAVAILABLE")
        add_span(
            runtime.context["trace"],
            name,
            status="retry" if s["retry"] else "failed" if s.get("error") else "success",
            duration_ms=(time.monotonic() - start) * 1000,
            metadata={
                "error": (s.get("error") or [None, None])[1],
                "tool_count": s["tool_count"],
                "model_count": s["model_count"],
                "backoff_seconds": backoff,
            },
        )
        return {"native": s}

    return node


def attach_native_nodes(graph):
    for name, action in STEPS.items():
        graph.add_node(name, wrapped(name, action))
        if name == "safe_failure":
            graph.add_edge(name, END)
        elif name == "fact_finalize":
            graph.add_conditional_edges(name, route, {"advance": END, "reject": "safe_failure"})
        else:
            targets = {"reject": "safe_failure", "advance": NEXT[name]}
            if name in MODEL_NODES:
                targets["retry"] = name
            graph.add_conditional_edges(name, route, targets)


def route(state):
    s = state["native"]
    return "reject" if s.get("error") else "retry" if s["retry"] else "advance"
