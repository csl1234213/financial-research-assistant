# P0-06 — When rank fusion makes a good candidate worse

Baseline: 46a565c3995dff723a18dc178e90101a3e623776. Before changing retrieval:

- `python -m evaluation.retrieval_gate --report <path>`: 5/5, Recall/MRR/nDCG/citation-source all 100%, zero tenant leaks. Dataset financial-rag-retrieval-v1, SHA256 bff10d3e339ecb21cbd0fa07e9253ef2bfa088fc77d21f4b4135de7028b82593.
- `python -m evaluation.offline --report <path>`: 6/6, planning contract 100%. Golden file SHA256 c6f443c840294a8a8d365c5e61b848cebdb7ceef72084d6d961cb38a138529bc. This second gate does not run retrieval or an LLM.

Production composition: core_engine._get_retriever constructs HybridRetriever; _get_retrieval_tool_executor wires the tenant-aware tool executor. HybridRetriever enriches queries, scopes vector and lexical candidates, applies metadata/document filters, fuses ranks and allocates rule-based coverage. READY has separate manifest-bound adapters (ingestion_ready_hybrid); structured Fact lookup is separate and is not counted here. Tree shadow/adaptive benchmarks are separate paths. Coverage-aware sorting is not a Cross-Encoder.

## Fixed experiment

`python -m evaluation.rag_ablation` replays [the synthetic dataset](../evaluation/datasets/rag_failure_cases_v1.json) and emits stages and timings. The checked-in [before/after receipt](rag-ablation-results.json) was generated on each implementation. Document IDs, relevance labels and artificial passages are fixed in JSON; these are not real filings. All stages use the same tenant-only view, seeded hash model (seed 733), in-memory cosine, fixed pre-chunked rows, candidate limit 8 and Top-1. BM25Okapi uses package defaults (k1=1.5, b=0.75); RRF k=60 and equal weights. A vector; B BM25; C fusion; D C with company/year filter; E D with existing coverage rules. Stages are isolated components, not a claim that the live retriever applies them in that order.

| Case | Metric | A | B | C before → after | D | E |
|---|---|---:|---:|---:|---:|---:|
| duplicate-fusion | Recall@1 | 1 | 1 | 0 → 1 | 1 | 1 |
| split-row | Recall@1 | .5 | .5 | .5 → .5 | .5 | .5 |

The first failure is ranking, not recall: both branches put target first, but multiple identical prior-year chunks from the same document voted repeatedly for one evidence key. The patch preserves the first occurrence and counts each existing evidence identity once per channel. It does not deduplicate across distinct document identity keys or alter authorization. This does not improve the D/E result in this sample because year filtering already rescued it. The second failure is evidence completeness: Top-1 cannot return both fragments; reranking cannot reassemble the statement. No F strategy or model reranker promoted.

The hash fixture has 512 dimensions. Duplicate-fusion C P50/P95: 0.442/0.530 ms baseline, 0.415/0.556 ms candidate. These opposing changes on a tiny fixture do not establish a speedup. Deduplication adds one pass over each candidate list with memory proportional to unique keys.

Recall = relevant IDs returned / labeled relevant IDs; precision = relevant IDs / K; MRR = reciprocal first relevant rank, zero if absent. Wrong period and unauthorized counts refer to final Top-K (authorization also asserted across all retained candidates). P50/P95 are 20 in-process timings per case/strategy, excluding corpus setup, not service latency. No no-evidence refusals in retrieval denominators. Multi-issuer coverage, wrong-indicator rate beyond these labeled cases, model answers, factual citations, injection resilience, real embedding, Chroma persistence, and full document-to-answer integration are NOT_EXECUTED in this experiment. Original gate uses real HybridRetriever + governed tool with adversarial cross-tenant fixture; it does not claim real storage or model validation.

CI baseline run 47793214919: lint, frontend, unit, integration, evaluation and MCP passed; coverage job failed despite 88.06% (threshold 85%); Docker build skipped. Existing independent PG, timeout expectations, environment templates, external PDF and unavailable historical Git object remain open. No thresholds or original labels changed.

Candidate: `python -m pytest -q tests/evaluation/test_rag_ablation.py tests/test_hybrid_retrieval.py tests/evaluation/test_retrieval_gate.py tests/integration/test_multi_turn_fact_chat.py tests/integration/test_native_fact_protocol.py tests/integration/test_chat_api.py tests/test_ready_hybrid_admission.py --disable-warnings --tb=short` — 97 passed, including the unchanged retrieval gate at its original threshold. `python -m pytest -q tests/test_conversation_budget.py --disable-warnings` — 4 passed, including scope switching and oversized Chinese input rejection.

面试要点：先看正确 ID 是否进候选；进了但掉到 Top-K 之外才查排序。重复片段让 RRF 把同一来源误当成多票，是可复现的排序缺陷。切块把数字和表头拆开则是另一个问题，不能拿排序指标冒充答案正确率。
