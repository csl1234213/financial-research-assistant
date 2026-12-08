# P0-07 — bounded recovery, not hidden success

Base b409895; CI 48035813727: lint, frontend, unit, integration, evaluation and MCP passed; coverage failed, Docker build skipped. Real PostgreSQL, deployment templates, qualified external PDF, missing historical Git object and timeout expectation conflict remain unresolved. No gate was weakened.

| Execution path | What actually handles failures |
|---|---|
| Chat → ChatService → shared graph → RAG | Provider adapter owns its retry policy. Query and evidence validation remain unchanged. No new global breaker. |
| native-fact → async graph → Ollama native_turn / ToolEngine | At most three logical model turns plus one retry across the request. HTTPX has no configured retries; retry edges only for connect errors and selected HTTP failures, never the tool node. |
| Social stream → Ollama NDJSON → SSE | Cancellation closes upstream transport; no replay after partial output. Financial SSE remains verified-first. |
| ReliabilityEngine | Mechanisms tested separately; not assumed to wrap any of the above. Its one-thread timeout executor does not cancel running callables. A fail-fast admission candidate regressed six existing tests and was discarded. |
| Worker → broker / DB polling | Existing worker suite and Redis seam exercised, not real crash/ACK recovery. No queue changes. |

## HTTP fault matrix

Run `python -m pytest -q tests/integration/test_native_fact_protocol.py tests/integration/test_native_chat_transport.py`. ASGI plus isolated SQLite/tool execution; mocked model transport, no paid/provider calls.

| Fault | Native API result | Wire attempts / tool executions |
|---|---|---|
| First 503 then healthy | 200 (baseline 502), verified result only | 4 / 1 |
| Persistent 503 | 502, no answer published | 2 / 0 |
| 429 with short Retry-After, then healthy | 200 | 4 / 1 |
| Retry-After beyond deadline | 429 | 1 / 0 |
| 403 provider refusal | 502 without upstream private details | 1 / 0 |

Retry-After accepts seconds or HTTP date. Malformed values stop rather than retry early. Delay has exponential form and jitter, but the single-retry budget means only the first step is exercised. Read timeout is terminal; auth, invalid schema, unknown tools, evidence conflicts and answer tampering do not retry or switch to ordinary chat. Existing protocol tests also exercise state isolation, exact usage/request counts, duplicate tool requests, and cancellation/EOF at streaming transport. 504 stopping a database wait does not prove SQL cancellation. Real PostgreSQL statement timeout, bounded admission under load, distributed quotas and concurrent half-open behavior in product traffic are NOT_EXECUTED. P50/P95 were not measured.

Run `python -m evaluation.failure_drill --output <path>`: baseline command failed before transport because the guard rejected client construction, then cleanup called close on None. The repaired offline harness uses an actual SDK with MockTransport and SDK retry disabled; [receipt](reliability-drill-results.json) distinguishes adapter tests from Chroma/Redis seam probes. Those probes cannot establish full HTTP degradation or real infrastructure recovery. Raw provider credentials and response error bodies are not exported.

Local regression: 356 passed (native protocol, SSE, Chat, multi-turn, LangGraph, reliability, provider budget and worker suites). RRF: 59 passed in the identity, ablation and hybrid suites; different documents and differing provenance/period/unit retain separate IDs. No claim of better real-model answers.

面试说明：重试要有唯一负责人。上游暂时故障可以在预算内再试，但不能重放已执行的工具，也不能把拒绝发布变成普通聊天成功。超时是调用方的判定，资源是否释放需要独立证据。
