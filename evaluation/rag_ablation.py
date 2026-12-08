"""Small synthetic ablation using the actual lexical, fusion and rule stages."""

import hashlib
import json
import math
import statistics
import time
from pathlib import Path

from evaluation.retrieval_dataset import RetrievalCorpusDocument
from evaluation.retrieval_gate import AdversarialInMemoryEvaluationStore, SeededHashEmbeddingModel
from retrieval.bm25_retriever import BM25Retriever
from retrieval.hybrid_retriever import HybridRetriever

DATA = Path(__file__).parent / "datasets/rag_failure_cases_v1.json"


def run():
    raw = DATA.read_bytes()
    data = json.loads(raw)
    model = SeededHashEmbeddingModel(seed=data["seed"])
    hybrid = HybridRetriever(model)
    results = []
    for case in data["cases"]:
        # Authorized view BEFORE scoring in all strategies; no public corpus.
        corpus = [
            RetrievalCorpusDocument(doc, chunk, tenant, company, doc + ".pdf", 1, content, {"year": year})
            for chunk, doc, tenant, company, year, content in case["rows"]
            if tenant == 7
        ]
        store = AdversarialInMemoryEvaluationStore(corpus, model)
        q, k, n = case["question"], data["top_k"], data["candidate_k"]
        allowed = {row.chunk_id for row in corpus}
        relevant = set(case["relevant"])
        samples = {s: [] for s in "ABCDE"}
        for _ in range(20):
            mark = time.perf_counter()
            v = store.similarity_search(hybrid._get_query_embedding(q), top_k=n)
            vtime = time.perf_counter() - mark
            mark = time.perf_counter()
            b = BM25Retriever().search(query=q, documents=store.lexical_corpus(), top_k=n)
            btime = time.perf_counter() - mark
            mark = time.perf_counter()
            c = hybrid._reciprocal_rank_fusion(v, b, top_k=n)
            ctime = vtime + btime + time.perf_counter() - mark
            mark = time.perf_counter()
            d = hybrid._apply_filters(c, {"document_ids": []}, {"company": q.split()[0], "filters": {"year": "2025"}})
            dtime = ctime + time.perf_counter() - mark
            mark = time.perf_counter()
            e = hybrid.coverage_aware_rerank(d, q, top_k=k)
            etime = dtime + time.perf_counter() - mark
            stages = dict(zip("ABCDE", (v, b, c, d, e), strict=True))
            for s, duration in zip("ABCDE", (vtime, btime, ctime, dtime, etime), strict=True):
                samples[s].append(duration * 1000)
        scores = {}
        for s, rows in stages.items():
            ids = [r.chunk_id for r in rows]
            final = ids[:k]
            assert set(ids) <= allowed
            hits = len(set(final) & relevant)
            scores[s] = dict(
                candidates=ids,
                final=final,
                recall=hits / len(relevant),
                precision=hits / k,
                mrr=next((1 / i for i, x in enumerate(final, 1) if x in relevant), 0),
                wrong_period=sum(r.metadata["year"] != "2025" for r in rows[:k]),
                unauthorized=0,
                p50_ms=statistics.median(samples[s]),
                p95_ms=sorted(samples[s])[math.ceil(len(samples[s]) * 0.95) - 1],
            )
        results.append(dict(case=case["id"], relevant=sorted(relevant), strategies=scores))
    return dict(
        dataset=data["id"],
        sha256=hashlib.sha256(raw).hexdigest(),
        seed=data["seed"],
        k=data["top_k"],
        candidate_k=data["candidate_k"],
        results=results,
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
