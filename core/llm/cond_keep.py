"""질문 조건 보존 (RAG_COND_KEEP, docs/experiments/cond_keep_1118 — 사용자 3차 피드백 S2).

27B 한 번으로 ① 질문의 조건(언어 · 문서 유형 · 분야 · 비교 대상)을 뽑고 ② 각 조건을 직접 다룬 문서 번호를 고른다.
어느 문서도 다루지 않은 조건은 서론 첫 문장에 "…를 직접 다룬 연구는 찾지 못했다" 로 밝힌다.
"""
from __future__ import annotations

import json
import os
import re

PROMPT = """사용자 질문과 검색된 논문 목록이 있다.
1) 질문이 연구에 거는 조건을 뽑아라. 조건 종류는 "언어"(예: 한국어), "문서 유형"(예: 지속가능경영보고서, 기준 문서, 회의록), "분야"(예: 금융, 의료), "비교 대상"(질문이 둘 이상을 비교하라고 할 때 그 대상들, 예: "BM25 · 밀집 검색") 뿐이다. 질문에 명시된 것만, 질문에 쓰인 말 그대로 적는다. 일반적인 주제(RAG, LLM 평가 등)는 조건이 아니다. 조건이 없으면 빈 목록.
2) 조건마다 그 조건을 직접 다룬 논문 번호를 고른다. 언어 조건이면 그 언어를 실험에 포함한 논문, 비교 대상이면 그 대상들을 직접 비교한 논문, 문서 유형이면 바로 그 유형의 문서를 다룬 논문이다(비슷한 다른 유형은 아니다 — 예: 법령 · 판례 문서는 기업의 기준 문서가 아니고, 뉴스는 공시 문서가 아니다). 초록에 근거가 없으면 고르지 않는다. 없으면 빈 목록.

질문: {q}

논문:
{docs}

JSON 으로만 답하라: {{"조건": [{{"종류": "언어", "값": "한국어", "다룬 논문": [2]}}]}}"""
SCHEMA = {"type": "object", "properties": {"조건": {"type": "array", "items": {"type": "object", "properties": {
    "종류": {"type": "string", "enum": ["언어", "문서 유형", "분야", "비교 대상"]}, "값": {"type": "string"},
    "다룬 논문": {"type": "array", "items": {"type": "integer"}}}, "required": ["종류", "값", "다룬 논문"]}}},
    "required": ["조건"]}


# --- 대상 범위 · 찾는 종류 (RAG_COND_KIND, 12-01 P3) ---
# 추천형 👎 공통 원인이 "질문이 찾는 종류 ≠ 후보 종류"(D03 마스터 데이터 ↔ ML 데이터 품질 · G06 데이터셋 ↔ 프레임워크 ·
# H18 평가 프레임워크 ↔ 파이프라인 탐색 도구). 두 종류를 조건으로 뽑고, 다루지 않은 D 문서는 P 로 내린다.
KIND_TYPES = ("대상 범위", "찾는 종류")
_KIND_RULE = """
추가 조건 종류 두 가지도 뽑는다.
- "대상 범위": 질문이 다루는 데이터 · 대상이 일반 주제보다 좁게 정해져 있을 때 그 말(예: 마스터 데이터, 공시 기준 항목). 질문에 쓰인 말 그대로.
- "찾는 종류": 질문이 추천 · 방법을 물을 때 찾는 산출물의 종류 — 데이터셋 · 모델 · 지표 · 도구 · 프레임워크 · 벤치마크 중 질문에 쓰인 말 하나.
"대상 범위" 를 다룬 논문은 바로 그 대상을 연구한 논문이다(비슷한 다른 대상은 아니다 — 예: 머신러닝 학습 데이터는 마스터 데이터가 아니다).
"찾는 종류" 를 다룬 논문은 그 종류의 산출물을 내놓거나 평가한 논문이다(예: 데이터셋을 찾는데 프레임워크 · 시스템을 낸 논문은 아니고, 평가 프레임워크를 찾는데 파이프라인 탐색 · 최적화 도구는 아니다)."""


# 12-01 P3 사람 판정 보완: '찾는 종류' 는 이 목록만(27B 가 사례 · 방법 · 논문 · 연구 같은 값도 뽑았다),
# '비교 대상' 은 질문에 비교 표현이 있을 때만(D01 'GRI·ISSB 간 항목을 연결' 을 비교로 뽑았다 · W10 '사람 라벨과 일치율')
SEEK_KINDS = ("데이터셋", "모델", "지표", "도구", "프레임워크", "벤치마크")
_CMP_HINT = re.compile(r"비교|차이|달라|다른\s*(?:점|거)|vs\.?|어느\s*(?:쪽|게|것)|중(?:에)?\s*(?:뭐|어떤|어느)|더\s*(?:나아|낫|좋)")


def refine_kind_conds(question: str, conds: list[dict] | None) -> list[dict] | None:
    """RAG_COND_KIND 일 때만 부른다. 찾는 종류는 SEEK_KINDS 낱말로 줄이고 없으면 버림, 비교 표현 없는 질문의 비교 대상은 버림."""
    if conds is None:
        return None
    out = []
    for c in conds:
        t, v = c.get("종류"), (c.get("값") or "").strip()
        if t == "찾는 종류":
            hit = next((k for k in SEEK_KINDS if k in v), None)
            if not hit:
                continue
            c = {**c, "값": hit}
        elif t == "비교 대상" and not _CMP_HINT.search(question or ""):
            continue
        out.append(c)
    return out


def cond_kind_active() -> bool:
    return os.getenv("RAG_COND_KIND", "0").strip() == "1"


def _schema() -> dict:
    if not cond_kind_active():
        return SCHEMA
    s = json.loads(json.dumps(SCHEMA))
    s["properties"]["조건"]["items"]["properties"]["종류"]["enum"] += list(KIND_TYPES)
    return s


def demote_by_kind(labels: dict[int, str], conds: list[dict] | None) -> tuple[dict[int, str], list[int]]:
    """대상 범위 · 찾는 종류 조건을 다루지 않은 D 문서를 P 로. 반환: (라벨, 내린 문서 번호)."""
    kinds = [c for c in conds or [] if c.get("종류") in KIND_TYPES and c.get("값", "").strip() not in _GENERIC]
    if not labels or not kinds:
        return labels, []
    down = [n for n, lab in labels.items() if lab == "D" and any(n not in (c.get("다룬 논문") or []) for c in kinds)]
    return {n: ("P" if n in down else lab) for n, lab in labels.items()}, down


def cond_keep_active() -> bool:
    return os.getenv("RAG_COND_KEEP", "0").strip() == "1"


def judge_conditions(question: str, rag_context: str) -> list[dict] | None:
    """[{종류, 값, 다룬 논문: [문서 번호]}]. 실패하면 None."""
    import requests

    from core.config.agent_config import ollama_kwargs
    from core.llm.doc_judge import doc_blocks

    blocks = doc_blocks(rag_context, limit=2000)  # 언어 · 문서 유형은 초록 뒤쪽에 나오기도 한다(K13 QTT-RAG)
    if not blocks:
        return None
    kw = ollama_kwargs()
    docs = "\n\n".join(f"[{n}] {text}" for n, text in blocks)
    try:
        r = requests.post(f"{kw['base_url']}/api/chat", json={
            "model": os.getenv("RAG_DOC_JUDGE_MODEL", "qwen3.6:27b-q4_K_M"), "stream": False, "think": False,
            "format": _schema(), "keep_alive": kw["keep_alive"], "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "user", "content": PROMPT.format(q=question, docs=docs) + (_KIND_RULE if cond_kind_active() else "")}]}, timeout=120)
        conds = json.loads(r.json()["message"]["content"])["조건"]
    except Exception as e:  # noqa: BLE001 — 실패하면 조건 처리 없이 간다
        print(f"[WARN] cond_keep 실패: {e}")
        return None
    nums = {n for n, _ in blocks}
    # 질문에 그대로 있는 값만 (지어낸 조건 막기)
    out = [{**c, "다룬 논문": [k for k in c["다룬 논문"] if k in nums]} for c in conds
           if c.get("값") and all(w in question for w in re.split(r"\s*[·,/]\s*|\s+", c["값"].strip()) if w)]
    return refine_kind_conds(question, out) if cond_kind_active() else out


_GENERIC = {"보고서", "문서", "논문", "데이터", "텍스트", "자료", "글", "연구", "기업"}  # 혼자서는 한정 조건이 아님(W01 '보고서' · G08 '기업')


def missing_conditions(conds: list[dict] | None) -> list[dict]:
    return [c for c in conds or [] if not c["다룬 논문"] and c["값"].strip() not in _GENERIC]


def missing_sentence(missing: list[dict]) -> str:
    if not missing:
        return ""
    parts = []
    for c in missing:
        v = c["값"].strip()
        parts.append(f"'{v}' 비교를 직접 다룬 연구" if c["종류"] == "비교 대상" else f"'{v}' 조건을 직접 다룬 연구")
    return " · ".join(parts) + "는 제공된 문서에서 찾지 못했고, 아래는 그 조건을 벗어나 관련된 연구입니다."


_LEAD_PARTIAL = "질문을 직접 다룬 연구는 찾지 못했고, 가장 가까운 연구는 아래와 같습니다."
_LEAD_NONE = "제공된 문서에는 질문이 찾는 연구가 없습니다."


def add_missing_to_intro(answer: str, sentence: str) -> tuple[str, int]:
    """서론 머리에 조건 문장을 넣는다. 판정 안내 문장이 이미 있으면 한 문장으로 합친다(4차 피드백 T3)."""
    if not sentence:
        return answer, 0
    cond = sentence.split("는 제공된 문서에서 찾지 못했고")[0]  # "'한국어' 조건을 직접 다룬 연구 · …"
    if _LEAD_PARTIAL in (answer or ""):
        return answer.replace(_LEAD_PARTIAL, f"{cond}는 찾지 못했고, 가장 가까운 연구는 아래와 같습니다.", 1), 1
    if _LEAD_NONE in (answer or ""):
        return answer.replace(_LEAD_NONE, f"{cond}를 포함해 질문이 찾는 연구는 제공된 문서에 없습니다.", 1), 1
    m = re.search(r"^[ \t#*]*서론[ \t*]*$\n?", answer or "", re.M)
    if not m:
        return sentence + "\n" + (answer or ""), 1
    return answer[:m.end()] + sentence + "\n" + answer[m.end():], 1


def keep_terms_note(conds: list[dict] | None) -> str:
    """질문의 문서 유형 · 분야 표현을 답에서 바꾸지 말라는 한 줄 (W04 '기준 문서' → '법령 문서')."""
    vals = [c["값"].strip() for c in conds or [] if c["종류"] in ("문서 유형", "분야")]
    if not vals:
        return ""
    q = ", ".join(f"'{v}'" for v in vals)
    return f"\n- 질문의 표현 {q} 은(는) 답에서도 그대로 쓴다. 문서가 다른 유형(예: 법령 · 판례)을 다뤘으면 그 유형 이름은 그 논문 설명에만 쓰고, 질문의 표현을 그것으로 바꾸지 않는다.\n"


_OTHER_TYPE = re.compile(
    r"(이러한|이런|그러한|이와 같은)((?:\s+[가-힣]*[한운은는긴])*)\s+"
    r"(법적|법률|법령|판례|규제|공시|계약|의료|금융|뉴스|학술|기술)\s*(텍스트|문서|자료)")


def restore_cond_terms(answer: str, conds: list[dict] | None) -> tuple[str, int]:
    """서론 · 결론이 지시어로 질문의 문서 유형을 받으면서 다른 유형 이름을 붙이면 질문 표현으로 되돌린다 (5차 피드백 U3).

    W04: 질문 '기준 문서' → 서론 "이러한 긴 법적 텍스트". 본론 항목(번호 줄)은 논문 설명이라 건드리지 않는다.
    문서 유형 조건이 하나일 때만 (둘 이상이면 어느 쪽인지 모름).
    shortcut: 지시어 + 아는 유형 낱말만 잡는다 — 다른 꼴의 바꿔 부르기가 실사용에서 보이면 넓힌다.
    """
    vals = [c["값"].strip() for c in conds or [] if c.get("종류") == "문서 유형" and c.get("값")]
    if len(vals) != 1 or not answer:
        return answer, 0
    v, flat = vals[0], vals[0].replace(" ", "")
    n = 0

    def sub(m):
        nonlocal n
        if m.group(3) in flat:
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)} {v}"

    lines = [ln if re.match(r"\s*\d+\.", ln) else _OTHER_TYPE.sub(sub, ln) for ln in answer.split("\n")]
    return "\n".join(lines), n


_COND_TAIL = """

위 판정은 이미 받았다. 이번에는 판정 대신, 질문이 연구에 거는 조건을 뽑아라. 조건 종류는 "언어"(예: 한국어), "문서 유형"(예: 지속가능경영보고서, 기준 문서, 회의록), "분야"(예: 금융, 의료), "비교 대상"(질문이 둘 이상을 비교하라고 할 때 그 대상들) 뿐이다. 질문에 명시된 것만, 질문에 쓰인 말 그대로 적는다. 일반적인 주제(RAG, LLM 평가 등)는 조건이 아니다. 조건이 없으면 빈 목록.
조건마다 그 조건을 직접 다룬 논문 번호를 고른다. 언어 조건이면 그 언어를 실험에 포함한 논문, 비교 대상이면 그 대상들을 직접 비교한 논문, 문서 유형이면 바로 그 유형의 문서를 다룬 논문이다(비슷한 다른 유형은 아니다 — 예: 법령 · 판례 문서는 기업의 기준 문서가 아니고, 뉴스는 공시 문서가 아니다). 초록에 근거가 없으면 고르지 않는다.

JSON 으로만 답하라: {"조건": [{"종류": "언어", "값": "한국어", "다룬 논문": [2]}]}"""


def judge_docs_and_conditions(question: str, rag_context: str):
    """문서 판정과 조건 판정을 27B 두 번에 나눠 부른다 (cond_keep_1118 §8, 5차 피드백).

    한 호출로 합쳤더니(§5) 같은 문서의 판정 라벨이 바뀌었다(W02 · W05 · W08). 이제 ① 문서 판정은 `judge_docs`
    그대로(라벨이 단독 판정과 같음), ② 조건 판정은 ①의 프롬프트를 글자 그대로 앞에 두고 조건 지시만 덧붙여
    Ollama 프롬프트 캐시가 문서 부분을 다시 읽지 않게 한다.
    반환: (labels | None, conds | None).
    """
    import requests

    from core.config.agent_config import ollama_kwargs
    from core.llm.doc_judge import PROMPT as DOC_PROMPT, combine_struct, doc_blocks, judge_docs, judge_task, struct_active

    struct = struct_active()  # 구조 판정(RAG_JUDGE_STRUCT): 과제 판정 + 아래 조건 판정을 규칙으로 합친다
    labels = None if struct else judge_docs(question, rag_context)
    if labels is None and not struct:
        return None, None
    blocks = doc_blocks(rag_context)
    docs = "\n\n".join(f"[{i}] {text}" for i, (_, text) in enumerate(blocks, 1))
    kw = ollama_kwargs()
    try:
        r = requests.post(f"{kw['base_url']}/api/chat", json={
            "model": os.getenv("RAG_DOC_JUDGE_MODEL", "qwen3.6:27b-q4_K_M"), "stream": False, "think": False,
            "format": _schema(), "keep_alive": kw["keep_alive"], "options": {"temperature": 0, "num_ctx": 8192},
            "messages": [{"role": "user", "content": DOC_PROMPT.format(q=question, docs=docs) + _COND_TAIL
                          + (_KIND_RULE if cond_kind_active() else "")}]},
            timeout=150)
        conds = json.loads(r.json()["message"]["content"])["조건"]
    except Exception as e:  # noqa: BLE001
        print(f"[WARN] cond 판정 실패: {e}")
        return (judge_docs(question, rag_context) if struct else labels), None
    idx2num = {i: n for i, (n, _) in enumerate(blocks, 1)}
    conds = [{**c, "다룬 논문": [idx2num[k] for k in c.get("다룬 논문", []) if k in idx2num]} for c in conds
             if c.get("값") and all(w in question for w in re.split(r"\s*[·,/]\s*|\s+", c["값"].strip()) if w)]
    if cond_kind_active():
        conds = refine_kind_conds(question, conds)
    if struct:
        task = judge_task(question, rag_context)
        labels = combine_struct(task, conds) if task else judge_docs(question, rag_context)
    return labels, conds
