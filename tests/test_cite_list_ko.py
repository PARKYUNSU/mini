"""인용 '[문서 a]와 b' · '문서 a와 b' 펴기 (12-01 P2 D03 — "[2406.19614v1]와 3에서")."""
from core.llm.answer_fix import clean_internal_refs
from core.llm.citation_fix import _split_doc_lists

D = {1: "2406.19256v2", 2: "2406.19614v1", 3: "1907.08138"}


def test_doc_tail_ko():
    assert _split_doc_lists("[문서 2]와 3에서 보였다") == "[문서 2][문서 3]에서 보였다"
    assert _split_doc_lists("[문서 1]과 2편") == "[문서 1]과 2편"
    assert _split_doc_lists("[문서 1], 3배") == "[문서 1], 3배"


def test_bare_doc_list_ko():
    assert clean_internal_refs("필요하다면 문서 2와 3에서 제시된", D)[0] == "필요하다면 [2406.19614v1][1907.08138]에서 제시된"
    assert clean_internal_refs("문서 1과 2편", D)[0] == "[2406.19256v2]과 2편"
