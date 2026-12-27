from app.retrieval.fusion import reciprocal_rank_fusion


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
