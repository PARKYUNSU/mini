"""core.llm.qtype 질문 유형 분류기 · gate_types 연결 (docs/experiments/qtype_1102)."""
import csv
from pathlib import Path

from core.llm.presence_judge import gate_types
from core.llm.qtype import _TRAIN, predict


def test_flag_off_keeps_regex(monkeypatch):
    monkeypatch.delenv("RAG_QTYPE_CLF", raising=False)
    monkeypatch.delenv("RAG_CMP_GATE_STRICT", raising=False)  # .env 를 읽은 앞 테스트가 켜 둔다(옛 게이트 확인용)
    assert gate_types("RAG 문서 청킹 전략(고정 길이, 의미 단위 등)을 비교한 연구 있어?") == ["cmp"]


def test_cmp_gate_strict(monkeypatch):
    """12-02: 옛 게이트에서 오작동만 뺀다 — 새로 걸리는 질문은 없다."""
    monkeypatch.delenv("RAG_QTYPE_CLF", raising=False)
    monkeypatch.setenv("RAG_CMP_GATE_STRICT", "1")
    for q in ("엔티티 매칭에서 비교할 후보 쌍을 줄이는 블로킹 단계에 임베딩이나 LLM을 쓴 연구 추천해줘",
              "텍스트에서 LLM으로 온톨로지를 자동 생성하고, 사람이 만든 온톨로지와 비교해 평가한 연구가 있어?",
              "RAG 문서 청킹 전략(고정 길이, 의미 단위 등)을 비교한 연구 있어?"):
        assert "cmp" not in gate_types(q), q
    for q in ("수백 쪽짜리 기준 문서에서 질문에 맞는 조항을 찾는 검색 방법 비교해줘", "LightKV랑 CommVQ 차이가 뭐야?",
              "ESG 점수를 LLM이 매기는 것과 애널리스트 평가 중 어느 쪽이 더 일관적이야?"):
        assert gate_types(q) == ["cmp"], q
    # 옛 게이트에 안 걸리던 질문은 새로 걸리지 않는다
    assert "cmp" not in gate_types("공시기준 항목을 보고서 목차에 자동으로 매핑하는 연구 있어? 임베딩 유사도랑 LLM 분류 중 뭐가 나아?")


def test_flag_on(monkeypatch):
    monkeypatch.setenv("RAG_QTYPE_CLF", "1")
    assert gate_types("LightKV랑 CommVQ 차이가 뭐야?") == ["cmp"]
    assert gate_types("MXNorm이 RMSNorm보다 커널 속도가 최대 몇 배 빨라?") == ["num"]
    assert "list" in gate_types("KV 캐시 압축 관련 논문 5개 찾아서 설명해줘")
    # 실사용 job 116 · 136: 정규식은 비교로 잡거나(판정 건너뜀) 목록을 놓쳤다
    assert gate_types("RAG 문서 청킹 전략(고정 길이, 의미 단위 등)을 비교한 연구 있어?") == []
    assert "list" in gate_types("RAG검색을 했을시에, 두개의 DB에서(각 DB는 엄청난 양의 문서를 가지고 있음) "
                                "서로 비슷하거나 같은 내용을 찾는 연구에 대해서 조사해줘")
    assert predict("RoPE 주파수를 잘라서 컨텍스트 길이를 늘리는 방법 알려줘") == frozenset()


def test_train_has_no_heldout():
    held = Path("docs/experiments/foundation_1031")
    hq = {r[-1].strip() for f in ("heldout.tsv", "heldout_followup.tsv") for r in csv.reader(open(held / f), delimiter="\t") if r}
    train = {line.rstrip("\n").split("\t", 1)[1] for line in _TRAIN.open(encoding="utf-8")}
    assert not (hq & train)
