"""Authenticated composition root for the native lane of the shared StateGraph."""

import time

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from config.llm import LLM_TOTAL_DEADLINE
from llm.usage import collect_usage, summarize_usage
from observability.tracer import finish_trace, start_trace
from services.agent_runtime.graph import build_agent_graph

TOOL_TIMEOUT = 5


async def research(provider, question, tenant, user, language):
    trace = start_trace(tenant_id=tenant, user_id=user)
    runtime = dict(
        provider=provider,
        tenant=tenant,
        user=user,
        language=language,
        deadline=time.monotonic() + LLM_TOTAL_DEADLINE,
        tool_timeout=TOOL_TIMEOUT,
    )
    initial = dict(question=question, tool_count=0, model_count=0, retries=0, published=False)
    s = initial
    with collect_usage() as calls:
        try:
            state = await build_agent_graph().ainvoke(
                {"native": initial}, config={"recursion_limit": 16}, context={"native_runtime": runtime, "trace": trace}
            )
            s = state["native"]
            if not s["published"]:
                raise HTTPException(*s.get("error", (409, "UNVERIFIED_FINAL_RESPONSE")))
            return {"report": s["fact"]["answer"], "citations": s["fact"]["citations"], "usage": summarize_usage(calls)}
        finally:
            await run_in_threadpool(
                finish_trace,
                trace,
                "success" if s["published"] else "failed",
                {
                    "failure": (s.get("error") or (None, None))[1],
                    "retry_count": s["retries"],
                    "tool_count": s["tool_count"],
                    "model_count": s["model_count"],
                    "usage": summarize_usage(calls),
                },
            )
