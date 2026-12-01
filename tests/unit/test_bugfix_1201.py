"""12-01 P3 사람 판정 버그 4개 — 결론 틀 문구 · 머리 접속어 · 지운 항목의 하위 줄 · bencher."""
from core.llm.body_numbers import check_body_numbers
from core.llm.doc_judge import REC_CONCL_RULE, agg_slots_template
from core.llm.format_fix import fix_terms
from core.llm.slot_fill import drop_n_cited


def test_rec_conclusion_has_no_placeholder():
    t = agg_slots_template({1: "D", 2: "P"}, "a", rec=True) + agg_slots_template({1: "P"}, "b", rec=True) + REC_CONCL_RULE
    assert "이면 A" not in t and "이면 B" not in t and "…이" not in t


def test_drop_leading_contrast_connective():
    ctx = "[문서 1]\n[2406.12624] Judging the Judges\n[초록] Still lower than inter-human agreement."
    ans = ("### 본론\n2. **Judging the Judges**: 13개 모델을 비교했다. 그러나 여전히 인간 간 동의보다 낮다. [2406.12624]\n### 결론\n끝.")
    out, n = check_body_numbers(ans, ctx, {1: "2406.12624"})
    assert n == 1 and "**Judging the Judges**: 여전히" in out and "그러나" not in out


def test_connective_needs_word_boundary():
    ctx = "[문서 1]\n[2406.12624] X\n[초록] y"
    ans = "### 본론\n1. **X**: 99개를 봤다. 즉시 적용된다. [2406.12624]\n### 결론\n끝."
    out, _ = check_body_numbers(ans, ctx, {1: "2406.12624"})
    assert "즉시 적용된다" in out


def test_drop_n_item_takes_sub_lines():
    a = ("### 본론\n1. **A** (관련 연구): a [2501.00001]  \n   - 한계: 마스터 데이터에는 안 맞는다.\n"
         "2. **B** (관련 연구): b [2506.00281]\n   - 한계: b 쪽 한계.\n\n### 결론\n끝.")
    out, n = drop_n_cited(a, {1: "N", 2: "P"}, {1: "2501.00001", 2: "2506.00281"})
    assert n == 2 and "마스터 데이터에는" not in out and "b 쪽 한계" in out and "**B**" in out


def test_bencher_term():
    assert fix_terms("벤처러의 성능이 급격히")[0] == "벤치마크 도구의 성능이 급격히"
    assert fix_terms("an LLM bencher")[0] == "an LLM 벤치마크 도구"
    assert fix_terms("Automatic LLM Bencher")[1] == 0
