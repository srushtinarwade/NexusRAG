from app.retrieval.fusion import reciprocal_rank_fusion
from app.retrieval.service import plan_search


def test_rrf_rewards_documents_ranked_by_both_retrievers():
    fused = reciprocal_rank_fusion(
        [
            ["dense-a", "shared", "dense-b"],
            ["shared", "sparse-a", "sparse-b"],
        ]
    )

    assert fused[0][0] == "shared"
    assert fused[0][1] == (1 / 62) + (1 / 61)


def test_rrf_is_deterministic_for_equal_scores():
    first = reciprocal_rank_fusion([["a", "b"], ["c", "d"]])
    second = reciprocal_rank_fusion([["a", "b"], ["c", "d"]])

    assert first == second


def test_rrf_rejects_non_positive_rank_constant():
    try:
        reciprocal_rank_fusion([["a"]], rank_constant=0)
    except ValueError as exc:
        assert "rank_constant" in str(exc)
    else:
        raise AssertionError("Expected ValueError")


def test_rrf_does_not_count_duplicate_ids_in_one_list():
    assert reciprocal_rank_fusion([["a", "a", "b"]]) == [
        ("a", 1 / 61), ("b", 1 / 62)
    ]


def test_planner_respects_request_and_collection_settings():
    assert plan_search("VPN issue", "dense", {"strategy": "bm25"}) == ("dense", "request")
    assert plan_search("VPN issue", "auto", {"strategy": "bm25"}) == ("bm25", "collection configuration")
    assert plan_search("Error ERR-1234", "auto", {})[0] == "hybrid"
    assert plan_search("ERR-1234", "auto", {}) == ("bm25", "query is a technical identifier")
