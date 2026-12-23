"""12-01 P3 — 종류 조건으로 D→P · 승격 근거에서 빼기 · ESG 별칭."""
from core.llm.cond_keep import demote_by_kind
from core.llm.esg_alias import expand_esg_aliases


def test_demote_by_kind():
    labels = {1: "D", 2: "D", 3: "N"}
    conds = [{"종류": "찾는 종류", "값": "데이터셋", "다룬 논문": [2]}, {"종류": "언어", "값": "한국어", "다룬 논문": []}]
    new, down = demote_by_kind(labels, conds)
    assert new == {1: "P", 2: "D", 3: "N"} and down == [1]
    assert demote_by_kind(labels, [{"종류": "대상 범위", "값": "데이터", "다룬 논문": []}])[1] == []  # 일반 명사는 안 씀


def test_esg_alias():
    q = expand_esg_aliases("GRI·ISSB 항목을 연결한 사례", "ontology, gri, issb")
    assert q == "ontology, gri, issb, IFRS S1, IFRS S2"
    assert expand_esg_aliases("CSRD 공시", "csrd, esrs") == "csrd, esrs"
    assert expand_esg_aliases("한국 지속가능성 공시기준", "kssb").endswith("Korean sustainability disclosure standards")
    assert expand_esg_aliases("RAG 평가", "rag") == "rag"


def test_rrf_merge_blocks():
    from core.graph.agent_nodes import _RAG_HIT_SEP, _rrf_merge_blocks
    blk = lambda p: f"[논문 ID: {p}]\nTitle: t{p}\n본문"
    a = _RAG_HIT_SEP.join(blk(p) for p in ("2401.00001", "2401.00002", "2401.00003"))
    b = _RAG_HIT_SEP.join(blk(p) for p in ("2401.00003", "2401.00009"))
    out, new = _rrf_merge_blocks(a, b, cap=3)
    ids = [x for x in ("2401.00001", "2401.00002", "2401.00003", "2401.00009") if x in out]
    assert out.index("2401.00003") < out.index("2401.00002")  # 둘 다 찾은 논문이 올라감
    assert "2401.00001" in out and len(ids) == 3 and new == []  # cap 3 → 새 논문은 밀림
    assert _rrf_merge_blocks(a, "관련 문서 없음") == (a.strip(), [])


def test_refine_kind_conds():
    from core.llm.cond_keep import refine_kind_conds
    c = lambda t, v: {"종류": t, "값": v, "다룬 논문": [1]}
    d01 = "온톨로지 기반 지식 그래프로 공시 기준(GRI·ISSB) 간 항목을 연결해 RAG에 쓴 사례 있어?"
    assert refine_kind_conds(d01, [c("비교 대상", "GRI·ISSB"), c("찾는 종류", "사례"), c("문서 유형", "공시 기준")]) == [c("문서 유형", "공시 기준")]
    w01 = "공시기준 항목을 보고서 목차에 자동으로 매핑하는 연구 있어? 임베딩 유사도랑 LLM 분류 중 뭐가 나아?"
    assert refine_kind_conds(w01, [c("비교 대상", "임베딩 유사도랑 LLM 분류")]) == [c("비교 대상", "임베딩 유사도랑 LLM 분류")]
    assert refine_kind_conds("평가 프레임워크 추천해줘", [c("찾는 종류", "평가 프레임워크")]) == [c("찾는 종류", "프레임워크")]
    assert refine_kind_conds("x", [c("찾는 종류", "논문"), c("찾는 종류", "방법")]) == []
    assert refine_kind_conds("x", None) is None


def test_rrf_merge_head_keeps_original_top():
    from core.graph.agent_nodes import _RAG_HIT_SEP, _rrf_merge_blocks
    blk = lambda p: f"[논문 ID: {p}]\nTitle: t{p}\n본문"
    a = _RAG_HIT_SEP.join(blk(p) for p in ("2401.00001", "2401.00002", "2401.00003"))
    b = _RAG_HIT_SEP.join(blk(p) for p in ("2401.00009", "2401.00003"))
    out, new = _rrf_merge_blocks(a, b, head=2)
    pos = [out.index(p) for p in ("2401.00001", "2401.00002", "2401.00003", "2401.00009")]
    assert pos[0] < pos[1] < min(pos[2], pos[3]) and new == ["2401.00009"]


def test_fill_empty_slots(monkeypatch):
    import core.graph.agent_nodes as an
    import core.llm.doc_judge as dj
    import core.llm.relevance_filter as rf
    S = an._RAG_HIT_SEP
    blk = lambda p: f"[논문 ID: {p}]\n[{p}] t{p}\n[초록] x"
    monkeypatch.setattr(an, "_extract_english_rag_query_base", lambda q, c="", std=None: "std query")
    monkeypatch.setattr(rf, "filter_relevant", lambda q, ctx, m: (ctx, "3→3"))
    seen = []
    # 기준 2편 + 새 후보 3편을 한 묶음으로 판정 — 기준 문서 라벨(1 · 2)은 버리고 새 후보(3~5)만 쓴다
    monkeypatch.setattr(dj, "judge_docs", lambda q, ctx: seen.append(ctx) or {1: "D", 2: "D", 3: "N", 4: "P", 5: "D"})
    pool = S.join(blk(p) for p in ("2401.00001", "2401.00002", "2401.00003"))
    kept = S.join(blk(p) for p in ("2401.00001", "2401.00002"))
    search = lambda q: S.join(blk(p) for p in ("2401.00003", "2401.00007", "2401.00008", "2401.00009"))
    out, info = an._fill_empty_slots("q", "orig", pool, kept, search, "m", want=3)
    assert info["new"] == ["2401.00007", "2401.00008", "2401.00009"] and info["added"] == ["2401.00008"]  # N 빼고 빈자리 1
    assert out.startswith(kept) and "2401.00007" not in out
    assert all(p in seen[0] for p in ("2401.00001", "2401.00002", "2401.00009"))
    assert set(info["labels"]) == {"2401.00007", "2401.00008", "2401.00009"} and info["labels"]["2401.00007"] == "N"
    full = S.join(blk(p) for p in ("2401.00001", "2401.00002", "2401.00003"))
    assert an._fill_empty_slots("q", "orig", pool, full, search, "m", want=3) == (full, {"n": 3})  # 찬 문항은 그대로
