import pytest

from retrieval.hybrid_retriever import HybridRetriever
from storage.vector_models import SearchResult


@pytest.mark.parametrize("field", ["document", "year", "unit", "page", "source_locator", "document_version"])
def test_distinct_sources_keep_independent_chunk_labels(field):
    retriever = HybridRetriever()
    a = SearchResult(document_id="report", chunk_id="a", score=1, content="Revenue 42", metadata={})
    b = SearchResult(document_id="other" if field == "document" else "report", chunk_id="b",
                     score=1, content=a.content, metadata={} if field == "document" else {field: "alternate"})
    duplicate = SearchResult(document_id="report", chunk_id="repeat", score=1, content=a.content, metadata={})
    output = retriever._reciprocal_rank_fusion([a, duplicate, b], [b], top_k=2)
    assert [r.chunk_id for r in output] == ["b", "a"]
    assert output[0].metadata["vector_rank"] == 2
