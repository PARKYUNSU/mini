"""P4 (12-02): 결과 문장 초록 한정 · 청크 정리 · 다시 쓰기 프롬프트 · 지표명 없는 숫자."""
from core.llm.conclusion_rewrite import extract_findings
from core.llm.item_rewrite import rewrite_prompt
from core.llm.metric_check import drop_bare_scores
from core.rag.chunk_clean import clean_chunk

BLOCK = """[문서 3]
[2607.24688v1] Beyond Scale
[초록] Entity matching identifies records. We study matchers. Our results show that model variant is critical for bi-encoders. Cross-encoders retain a consistent advantage over bi-encoders. Generative matchers do not universally outperform cross-encoders.

- [59] Jiannan Wang, Guoliang Li. 2011. Entity matching: How similar is similar. _Proceedings of the VLDB Endowment_ 4, 10 (2011), 622–633.
- [60] Jin Wang. 2021. Machamp: A Generalized Entity Matching Benchmark. In _CIKM_ ."""


def test_findings_abstract_only(monkeypatch):
    monkeypatch.setenv("RAG_FINDINGS_ABS_ONLY", "0")
    old, _ = extract_findings(BLOCK)
    assert any("2011" in s or "VLDB" in s or "Machamp" in s for s in old)  # 진단한 버그 재현
    monkeypatch.setenv("RAG_FINDINGS_ABS_ONLY", "1")
    new, _ = extract_findings(BLOCK)
    assert new and all("2011" not in s and "Machamp" not in s for s in new)
    assert any("Cross-encoders" in s for s in new)


def test_clean_chunk():
    txt = "## **Keywords**\nOntology Alignment, GPT\n\n## **1. Introduction**\nOntology alignment is to identify correspondences.\n- [59] A. Wang, B. Li. 2011. Title. In _VLDB_."
    out = clean_chunk(txt)
    assert "Keywords" not in out and "GPT" not in out and "[59]" not in out
    assert "Ontology alignment is to identify" in out
    assert clean_chunk("- [59] Jiannan Wang, Guoliang Li. 2011. Entity matching.\n- [60] Jin Wang. 2021. Machamp.") == ""
    assert clean_chunk("Intro text here.\n## References\n[1] X. 2020. Y.") == "Intro text here."


def test_rewrite_prompt(monkeypatch):
    monkeypatch.setenv("RAG_ITEM_REWRITE_FRESH", "0")
    assert "옛 항목" in rewrite_prompt("q", "b", "옛 항목")
    monkeypatch.setenv("RAG_ITEM_REWRITE_FRESH", "1")
    q = "지속가능경영보고서 같은 공시 문서를 NLP로 분석한 연구 있어?"
    p = rewrite_prompt(q, "b", "옛 항목")
    assert "옛 항목" not in p and "(아직 없음)" in p and "질문이 묻는 요소" in p
    assert "지속가능경영보고서" not in p  # 질문 원문을 주지 않는다 (12-02 W08)
    from core.llm.item_rewrite import ask_elements
    assert ask_elements("임베딩 유사도랑 LLM 판정 중 뭐가 나아?") == "(질문이 묻는 요소: 비교 결과)"
    assert "지표" in ask_elements("GraphRAG 답변 품질은 어떤 벤치마크나 지표로 평가해?")


def test_drop_bare_scores():
    a = ("<b>서론</b>\n평균 +3.5 향상.\n\n<b>본론</b>\n"
         "1. <b>RAGSearch</b>: 다중 홉 질문 답변에서 GraphRAG가 평균 +27.23의 성능 향상을 보였다. [2604.09666v1]\n"
         "2. <b>X</b>: 비교 전략이 평균 10.7% F1 점수를 향상시켰다. GPT-3.5와 Qwen3를 9개 데이터셋, 1,215회 실험했다. [2405.16884v3]\n"
         "3. <b>Y</b>: 정확도가 높다. 선택 전략은 5.32% 더 높았다. [2405.16884v3]\n"
         "4. <b>Z</b>: 0.75를 기록했다. [2309.07172v1]\n\n"
         "<b>결론</b>\nOAEI 2022 결과처럼 2023년에 나왔다.\n\n📎 외부 +9.9 향상")
    out, st = drop_bare_scores(a)
    assert "GraphRAG가 성능 향상을 보였다." in out and "27.23" not in out
    assert "10.7% F1" in out and "GPT-3.5" in out and "9개" in out and "1,215회" in out
    assert "5.32%" in out  # 앞 문장에 지표명(정확도)
    assert "0.75를" in out and st["못 뺌"] == 1  # 조사가 홀로 남는 꼴은 둔다
    assert "OAEI 2022" in out and "+3.5" in out and "+9.9" in out  # 연도 · 서론 · 📎 그대로
    assert st["뺌"] == 1


def test_drop_bare_scores_false_positives():
    a = ("<b>본론</b>\n1. <b>A</b>: Llama 3.1·Qwen 2.5 등 다양한 모델을 비교합니다. "
         "최대 72.7%의 패스 레이트를 달성했습니다. 구성을 찾습니다. 평균 +3.8%의 성능 향상을 보여줍니다. [2501.00001]\n")
    out, st = drop_bare_scores(a)
    assert "Llama 3.1" in out and "Qwen 2.5" in out and "72.7%" in out
    assert "+3.8%" not in out and st["뺌"] == 1


def test_clean_chunk_unnumbered_refs():
    txt = ("Body sentence about taxonomy expansion results.\n"
           "Xie, Yu Meng, and Jiawei Han. 2020. Corel: Seed-guided taxonomy. In _Proceedings of the 26th ACM SIGKDD_ , pages 1928–1938.\n"
           "- Sneha Kola, Pankaj Kumar Sharma, and Mayur Datar. SAJA: judge alignment. In _Proceedings of the 64th Annual Meeting_")
    assert clean_chunk(txt) == "Body sentence about taxonomy expansion results."


def test_metric_log_mode(monkeypatch):
    from core.llm.metric_check import metric_check_mode
    monkeypatch.setenv("RAG_METRIC_NAME_CHECK", "log")
    assert metric_check_mode() == "log"
    monkeypatch.setenv("RAG_METRIC_NAME_CHECK", "0")
    assert metric_check_mode() == ""
    a = "<b>본론</b>\n1. <b>R</b>: GraphRAG가 평균 +27.23의 성능 향상을 보였다. [2604.09666v1]\n"
    _, st = drop_bare_scores(a)
    assert st["숫자"] and st["숫자"][0]["지움"] and "27.23" in st["숫자"][0]["숫자"]


def test_check_item_kana():
    from core.llm.item_rewrite import check_item
    txt = "이 연구는 생성형 대형 언어 모델을 오ント로지 정렬에 적용하여 개념 동등성 매핑을 식별하는 것을 조사하고, OAEI Bio-ML 트랙의 어려운 하위 집합에서 제로샷 성능을 평가했다."
    assert check_item(txt, "", "src") == "가나"
