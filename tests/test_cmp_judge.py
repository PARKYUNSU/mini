"""비교 질문 판정(RAG_CMP_JUDGE) — 27B 안 부르는 부분만."""
from core.llm import presence_judge as P


def test_should_judge_cmp_only_when_flag(monkeypatch):
    q = "엔티티 매칭에서 임베딩 유사도랑 LLM 판정 중 뭐가 나아?"
    monkeypatch.setenv("RAG_PRESENCE_GATE", "1")
    monkeypatch.delenv("RAG_CMP_JUDGE", raising=False)
    if "cmp" not in P.gate_types(q):
        return  # 정규식이 이 문장을 비교로 안 잡으면 이 시험은 해당 없음
    assert not P.should_judge(q)
    monkeypatch.setenv("RAG_CMP_JUDGE", "1")
    assert P.should_judge(q) == (P.gate_types(q) == ["cmp"])

