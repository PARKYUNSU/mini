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


def test_terms_p3_round2():
    assert fix_terms("하이퍼니미/하이니미 관계")[0] == "상위어/하위어 관계"
    assert fix_terms("하이퍼니 /하이니 관계 · 하이퍼니 엔티티")[0] == "상위어/하위어 관계 · 상위어 엔티티"
    assert fix_terms("최적의 하이라드를 선택")[0] == "최적의 하이퍼엣지를 선택"
    assert fix_terms("GPT-4 Turbo, Llama‑3.1;70B, Llama-3;70B")[0] == "GPT-4 Turbo, Llama‑3.1 70B, Llama-3 70B"
    assert fix_terms("자동 LLM 벤처는", "Automatic LLM Bencher")[0] == "자동 LLM 벤치마크 도구는"
    assert fix_terms("벤처 기업 투자", "Automatic LLM Bencher")[0] == "벤처 기업 투자"
    assert fix_terms("자동 LLM 벤처는")[0] == "자동 LLM 벤처는"  # 컨텍스트에 Bencher 없으면 그대로


def test_drop_offbody_conclusion():
    from core.llm.slot_fill import drop_offbody_conclusion
    ctx = ("[문서 1]\n[2403.00526] Data Quality Assessment: Challenges\n[초록] x\n"
           "[문서 2]\n[2108.05935] Data Quality Toolkit: Automatic assessment\n[초록] y")
    a = ("<b>서론</b>\nx\n\n<b>본론</b>\n1. Data Quality Assessment (관련 연구): 다섯 측면. [2403.00526]\n\n<b>결론</b>\n"
         "따라서 직접 연구는 없지만, 위 관련 연구가 가장 가깝습니다. IBM Data Quality Toolkit이 품질을 평가한다. 📎 DB 밖")
    out, d = drop_offbody_conclusion(a, ctx, "마스터 데이터 품질 지표")
    assert len(d) == 1 and "Toolkit" not in out and "가장 가깝습니다." in out and "📎 DB 밖" in out
    ok = a.replace("IBM Data Quality Toolkit이", "Data Quality Assessment 가")
    assert drop_offbody_conclusion(ok, ctx)[1] == []


def test_terms_p3_round3():
    assert fix_terms("퓨어샷 프롬프팅으로")[0] == "퓨샷 프롬프팅으로"
    src = "applies sanitization and disclosure controls. we introduce a semantic mechanism"
    assert fix_terms("공개를 제어하는 세미틱 메커니즘", src)[0] == "공개를 제어하는 의미 메커니즘"
    assert fix_terms("세미틱 단계", "data sanitization step")[0] == "정제 단계"
    assert fix_terms("세미틱 단계", src)[0] == "세미틱 단계"  # 둘 다 있고 뒤 낱말로 못 가리면 둔다


def test_drop_n_keeps_blank_line_before_ext():
    a = ("<b>본론</b>\n1. **A** (관련 연구): a [2501.00001]\n2. **B**: b [2506.00281]\n\n<b>결론</b>\n"
         "따라서 없다. 나는 틀렸다 [2506.00281]. 끝이다.\n\n📎 <b>DB 밖에서 찾은 관련 논문</b>")
    out, n = drop_n_cited(a, {1: "P", 2: "N"}, {1: "2501.00001", 2: "2506.00281"})
    assert "끝이다.\n\n📎" in out and "틀렸다" not in out
