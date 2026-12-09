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
            # 짝이 섞임 → 짝 빼기 호출도 같은 답을 받아 검사 탈락 → 문장째 지움
            return type("R", (), {"content": "문장: 1\n후보: LEGO\n판정: 근거 있음\n\n문장: 1\n후보: LinearRAG\n상황: 성능 향상이 우선인 경우\n판정: 근거 없음"})()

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


def test_parse_pairs_and_trim_ok():
    raw = "문장: 1\n후보: EmeraldMind\n판정: 근거 있음\n\n문장: 1\n후보: ESG-Activities\n판정: 근거 없음"
    assert cg.parse_pairs(raw, 1) == [[("EmeraldMind", True), ("ESG-Activities", False)]]
    old = "따라서 그린워싱 탐지에는 EmeraldMind를, 금융 텍스트 분석이 필요하다면 ESG-Activities를 고려하는 것이 적절하다."
    assert cg.trim_ok("따라서 그린워싱 탐지에는 EmeraldMind를 고려하는 것이 적절하다.", old, ["ESG-Activities"])
    assert not cg.trim_ok("따라서 그린워싱 탐지에는 EmeraldMind와 ESG-Activities를 고려하는 것이 적절하다.", old, ["ESG-Activities"])
    assert not cg.trim_ok("따라서 기후 공시 분석에는 완전히 새로운 ClimateBERT 모델을 써야 한다.", old, ["ESG-Activities"])


NOCITE = """<b>본론</b>
1. <b>Pre-trained Embeddings</b>: fastText 와 BERT 변형 12개 언어 모델을 평가했다. [2304.12329v1]
2. <b>Bi‑encoder Matcher (Qwen3 family)</b>: bi-encoder 와 cross-encoder 를 비교했다. [2607.24688v1]

<b>결론</b>
• 빠른 벡터화를 원할 때는 <b>fastText</b>를 선택하는 것이 좋습니다.
• 표현 품질이 중요한 경우 <b>bi‑encoder</b> 기반 Qwen3 모델을 활용하면 됩니다.
"""


def test_cite_conclusion_bullets():
    out, n = cg.cite_conclusion(NOCITE)
    assert n == 2 and "좋습니다[2304.12329]." in out and "됩니다[2607.24688]." in out


def test_restore_cited_conclusion():
    before = "### 본론\n1. **A**: x [2304.12329v1]\n\n### 결론\n- **fastText**가 낫다[2304.12329v1].\n"
    out, how = cg.restore_cited_conclusion(NOCITE, before)
    assert how == "되돌림" and "• <b>fastText</b>가 낫다[2304.12329v1]." in out
    out, how = cg.restore_cited_conclusion(NOCITE, "")
    assert how == "ID 붙임 2"


def test_judge_without_fill():
    from core.graph.agent_nodes import _RAG_HIT_SEP, _judge_without_fill

    ctx = _RAG_HIT_SEP.join(["[문서 1]\n[2409.14038v6] A", "[문서 2]\n[2308.09217v1] B", "[문서 3]\n[2309.07172v1] C"])
    ids = {1: "2409.14038v6", 2: "2308.09217v1", 3: "2309.07172v1"}
    seen = []

    def judge(q, c):
        seen.append(c)
        return {1: "D", 2: "D"}

    got = _judge_without_fill(judge, "q", ctx, ids, {"added": ["2309.07172"], "labels": {"2309.07172v1": "P"}})
    assert got == {1: "D", 2: "D", 3: "P"} and "2309.07172" not in seen[0]
    # 조건을 같이 돌려주는 판정
    got = _judge_without_fill(lambda q, c: ({1: "D", 2: "N"}, ["cond"]), "q", ctx, ids, {"added": ["2309.07172"], "labels": {"2309.07172v1": "D"}})
    assert got == ({1: "D", 2: "N", 3: "D"}, ["cond"])
    assert _judge_without_fill(judge, "q", ctx, ids, None) == {1: "D", 2: "D"}


def test_drop_n_keeps_bullet_lines():
    from core.llm.slot_fill import drop_n_cited

    ans = ("### 본론\n1. **A**: x [2304.12329v1]\n2. **B**: y [2412.08194v1]\n\n### 결론\n"
           "- 빠른 벡터화면 fastText를 고른다.  \n- 품질이 중요하면 Qwen3를 쓴다.\nB는 무관하다[2412.08194v1].\n")
    out, n = drop_n_cited(ans, {1: "D", 2: "N"}, {1: "2304.12329v1", 2: "2412.08194v1"})
    assert n == 2 and "고른다.  \n- 품질이" in out and "무관하다" not in out


def test_all_ungrounded_flag(monkeypatch):
    class Fake:
        def __init__(self, **kw):
            pass

        def invoke(self, msgs):
            return type("R", (), {"content": "문장: 1\n후보: LinearRAG\n판정: 근거 없음"})()

    import langchain_ollama
    monkeypatch.setattr(langchain_ollama, "ChatOllama", Fake)
    out, info = cg.drop_ungrounded(ANS, "q 추천해줘", {"model": "x"})
    assert out == ANS and info.get("전부 근거 없음")
    fixed = cg.replace_concl_keep_ext(ANS, cg.NO_REC_BASIS)
    assert cg.NO_REC_BASIS in fixed and "LinearRAG를 고려" not in fixed and fixed.count("📎") == 1


def test_cut_sentences_under_limit():
    from core.llm.conclusion_rewrite import cut_sentences
    t = "가나다 [문서 1]. " * 60
    c = cut_sentences(t)
    assert 0 < len(c) <= 700 and c.endswith(".") and c.startswith("가나다")
    assert cut_sentences("짧다.") == "짧다."


def test_check_conclusion_number_word():
    from core.llm.conclusion_rewrite import check_conclusion
    blocks = {1: "spanning nine knowledge fields with 72.7% pass rate " * 2}
    assert check_conclusion("OmniBench 는 9개 분야와 72.7% 를 보였다[문서 1]. 그래서 넓다.", blocks) == ""
    assert check_conclusion("OmniBench 는 8개 분야를 다뤘다고 보고했다[문서 1]. 그래서 넓다.", blocks).startswith("문서 밖 숫자")


def test_rec_sentences_wide_only_for_rec():
    s = "• 충돌 증거가 있는 상황에서는 ConflictScore를 사용하여 과신된 주장을 감지할 수 있습니다."
    assert not cg.rec_sentences(s)
    assert cg.rec_sentences(s, wide=True) == [s]


def test_rec_sentences_flat_advice():  # 조건 없는 단정 권고도 검사 (12-05 E2 P01)
    s = "따라서 전체 매칭 과정에서는 크로스-인코더 기반 언어 모델을 선택하는 것이 권장된다."
    assert cg.rec_sentences(s) == [s]
    assert cg.rec_sentences("X 를 쓰는 것이 바람직하다.") and cg.rec_sentences("Y 를 추천합니다.")
    assert not cg.rec_sentences("이 연구는 권장 사항 목록을 정리했다.")
    assert cg._rec_old("만약 비용이 중요하다면 X 를 선택하는 것이 좋습니다.", False)
    assert not cg._rec_old(s, False)  # flat 으로만 잡힘 → 주간 집계 'flat'


def test_strip_rec():  # 일반 결론 재검사 · '없음' 경로 지우기 (12-09 job 172 · 173)
    ans = ANS.replace("구체적인 수치는 문서에 명시되어 있지 않습니다.", "블로킹에는 크로스-인코더를 선택하는 것이 권장됩니다.")
    out, info = cg.strip_rec(ans, wide=False)
    assert "권장됩니다" not in out and "LinearRAG를 고려" not in out and "두 연구가 있다" in out
    assert len(info["지움"]) == 2 and not info.get("고정") and out.count("📎") == 1
    out, info = cg.strip_rec(ans.replace("두 연구가 있다[2510.10114v4].", "두 연구가 있다."), wide=False)
    assert info.get("고정") and cg.NO_REC_BASIS in out  # 남은 결론에 인용 0 → 고정 문장
    out, info = cg.strip_rec(ans.replace("두 연구가 있다[2510.10114v4].", "두 연구가 있다."), wide=False, need_cite=False)
    assert not info.get("고정") and "두 연구가 있다." in out  # '없음' 경로: 비었을 때만 고정
    assert cg.strip_rec(ANS.replace("성능 향상이 우선인 경우 LinearRAG를 고려하는 것이 적절하다.", ""), False)[1] == {"지움": []}


def test_ground_conclusion_paths(monkeypatch):
    class Fake:
        def __init__(self, **kw):
            pass

        def invoke(self, msgs):
            return type("R", (), {"content": "문장: 1\n후보: LinearRAG\n판정: 근거 없음"})()

    import langchain_ollama
    import core.llm.conclusion_rewrite as cr
    monkeypatch.setattr(langchain_ollama, "ChatOllama", Fake)
    gen = ANS.split("<b>결론</b>")[0] + "<b>결론</b>\n두 연구가 있다[2510.10114v4]. 따라서 LinearRAG를 선택하는 것이 권장됩니다.\n"
    monkeypatch.setattr(cr, "rewrite_conclusion", lambda *a, **k: (gen, "바꿈"))
    out, info = cg.ground_conclusion(ANS, "q 추천해줘", "q", "", {}, "m")
    assert info["되돌림"] == "일반 결론" and "권장됩니다" not in out and "두 연구가 있다" in out and out.count("📎") == 1
    assert info["검사 전"].startswith("두 연구가 있다") and info["짝"] == ["LinearRAG:X"]
    out, info = cg.ground_conclusion(ANS, "q 추천해줘", "q", "", {}, "m", keep_nodoc=True)  # 다시 쓰기 없이 지우기만
    assert "LinearRAG를 고려" not in out and "되돌림" not in info and "num" not in info
