from app.retrieval import RetrievedChunk, rerank_chunks_by_primary_dimension


def _chunk(bid: int, desc: str, sim: float) -> RetrievedChunk:
    return RetrievedChunk(
        citation_index=1,
        boq_line_id=bid,
        project_name="P",
        source_file="f.xlsx",
        ref_code=None,
        inferred_section_code=None,
        description=desc,
        unit="nr",
        quantity=1,
        unit_rate=0,
        amount=0,
        similarity=sim,
    )


def test_rerank_prefers_matching_wxh():
    chunks = [
        _chunk(1, "Other grille 600 x 100 mm", 0.99),
        _chunk(2, "Return air grille, 600 x 600 mm, white", 0.70),
    ]
    out = rerank_chunks_by_primary_dimension(chunks, "quantity 600 × 600 return grille")
    assert out[0].boq_line_id == 2
    assert out[1].boq_line_id == 1
