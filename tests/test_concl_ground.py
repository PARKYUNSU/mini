"""결론 근거 검사 (RAG_CONCL_GROUND, 12-02 held-out 수정 1)."""
from core.llm import concl_ground as cg

ANS = """<b>서론</b>
서론 문장.

<b>본론</b>
1. <b>LinearRAG</b>: 추가 토큰 소비 없이 경제적으로 인덱싱한다. [2510.10114v4]
2. <b>Context Tuning</b>: 기본 설정 대비 HR@1이 +2.9점 증가하거나 비용을 32% 절감했다. [2611.31864]

<b>결론</b>
두 연구가 있다[2510.10114v4]. 성능 향상이 우선인 경우 LinearRAG를 고려하는 것이 적절하다. 구체적인 수치는 문서에 명시되어 있지 않습니다.

📎 <b>DB 밖에서 찾은 관련 논문</b>
• X (2024) [2409.16410]
"""


def test_rec_sentences():
    s = cg.rec_sentences(cg._split(ANS)[3])
    assert s == ["성능 향상이 우선인 경우 LinearRAG를 고려하는 것이 적절하다."]
    # 논문 결과 서술은 권고가 아니다
    assert not cg.rec_sentences("생성형 매처는 분포 이동 상황에서만 유리함을 나타냈습니다[2607.24688v1].")


def test_parse_verdicts_by_sentence():
    raw = "문장: 1\n후보: A\n상황: x\n판정: 근거 있음\n\n문장: 1\n후보: B\n상황: y\n판정: 근거 없음\n\n문장: 2\n후보: C\n상황: z\n판정: 근거 있음"
    assert cg.parse_verdicts(raw, 2) == [True, False]
    assert cg.parse_verdicts("형식 밖", 1) == [False]


def test_drop_ungrounded(monkeypatch):
    class Fake:
        def __init__(self, **kw):
            pass

        def invoke(self, msgs):
            return type("R", (), {"content": "문장: 1\n후보: LinearRAG\n상황: 성능 향상이 우선인 경우\n판정: 근거 없음"})()

    import langchain_ollama
    monkeypatch.setattr(langchain_ollama, "ChatOllama", Fake)
    out, info = cg.drop_ungrounded(ANS, "인덱싱 비용 줄이는 연구 추천해줘", {"model": "x"})
    assert "LinearRAG를 고려" not in out and "두 연구가 있다" in out
    assert out.count("📎") == 1 and info["버림"]


def test_ensure_number():
    assert cg.asks_number("정확도는 어느 정도야?") and not cg.asks_number("정확도는 어떻게 평가해?")
    out, add = cg.ensure_number(ANS, "스키마 매칭 연구 있어? 정확도는 어느 정도야?")
    assert "+2.9" in add and "명시되어 있지 않습니다" not in out and out.count("📎") == 1
    assert cg.ensure_number(ANS, "추천해줘") == (ANS, "")
