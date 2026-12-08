from evaluation.rag_ablation import run
from evaluation.retrieval_gate import run_retrieval_evaluation


def test_duplicate_chunks_do_not_outvote_current_year():
    duplicate, split = run()["results"]
    assert duplicate["strategies"]["A"]["final"] == ["target"]
    assert duplicate["strategies"]["B"]["final"] == ["target"]
    assert duplicate["strategies"]["C"]["final"] == ["target"]
    # Ranking cannot restore a missing value when top_k is one.
    assert split["strategies"]["E"]["recall"] == 0.5
    assert all(s["unauthorized"] == 0 for case in (duplicate, split) for s in case["strategies"].values())


def test_governed_pipeline_preserves_frozen_retrieval_gate():
    assert run_retrieval_evaluation()["summary"]["threshold_passed"]
