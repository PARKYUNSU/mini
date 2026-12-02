"""결론의 근거 검사 (RAG_CONCL_GROUND, 12-02 held-out 피드백 수정 1).

1. 권고 문장("…이면/경우 X 를 선택")의 조건은 X 항목 본문에 있는 대상 · 조건 · 결과여야 한다.
   9B 한 번으로 문장마다 통과/버림을 받고, 버림 문장을 지운다.
   - P01: 블로킹 근거가 없는데 "블로킹 단계에 … 크로스-인코더 선택".
   - P09: "추가 토큰 없이 선형 확장 · 경제적 인덱싱" 항목(LinearRAG)을 "성능 향상이 우선이면" 에 짝지음.
2. 질문이 수치(얼마나 · 어느 정도)를 묻는데 결론에 성능 숫자가 없으면 본론의 숫자 문장 하나를 붙인다.
   - P02: "정확도는 어느 정도야?" 결론에서 HR@1 +2.9 가 빠짐.
"""
from __future__ import annotations

import os
import re

from core.llm.answer_fix import _CITED, _find
from core.llm.metric_check import _SCORE

__all__ = [
    "concl_ground_active", "asks_number", "GROUND_RULE", "NUM_RULE", "body_number_sentences",
    "rec_sentences", "ground_model_kw", "ground_prompt", "parse_verdicts", "drop_ungrounded", "ensure_number",
]

GROUND_RULE = ("- '…이면 · …경우 · …때 X' 처럼 상황과 후보를 짝지을 때, 그 상황(대상 · 조건 · 목적)은 X 논문 문장에 적힌 것만 쓴다. "
               "적힌 상황이 없으면 그 권고 문장을 쓰지 않는다.\n")
NUM_RULE = "- 질문이 수치를 묻는다. 아래 [본론의 수치 문장]에 있는 숫자를 하나 이상 원문 그대로 결론에 남긴다.\n"

_NUM_Q = re.compile(r"얼마나|어느\s*정도(?:야|인|일|예요|에요|나|\?|$)|몇\s*(?:%|퍼센트|배|점|포인트)|수치(?:는|가|로)")
_COND = re.compile(r"(?:이|라|다|하)?면\s|경우(?:에는|에|라면)?|때(?:는|에는)?\s|상황(?:에서는|이라면|에서|이면)|목적(?:이라면|이면)")
_ADVISE = re.compile(r"(?:선택|사용|적용|고려|활용|도입)(?:하는 것이|하는 게|하면|하고|하길|할 것|해야)|권장|추천|적합|적절|바람직")
_SENT = re.compile(r"(?<=[.!?。\]])\s+(?=\S)")
_ITEM = re.compile(r"^\s*(\d{1,2})\.\s+(.*)$")
_NO_NUM = re.compile(r"수치[^.]{0,30}(?:명시|제시|보고|나와|적혀|밝히)[^.]{0,12}(?:않|없)|수치(?:는|가)\s*(?:없|나와 있지)")


def concl_ground_active() -> bool:
    return os.getenv("RAG_CONCL_GROUND", "0").strip() == "1"


def asks_number(question: str) -> bool:
    return bool(_NUM_Q.search(question or ""))


def _has_score(text: str) -> bool:
    return bool(_SCORE.search(re.sub(r"\[[^\]\n]{1,40}\]", " ", text or "")))


def _split(answer: str):
    """``(본론 앞까지, 본론, 결론 머리까지, 결론, 📎 꼬리)`` — 결론이 없으면 None."""
    b, c = _find("본론", answer), _find("결론", answer)
    if not b or not c or c.start() < b.end():
        return None
    concl, tail = answer[c.end():], ""
    k = concl.find("📎")
    if k >= 0:
        concl, tail = concl[:k], concl[k:]
    return answer[:b.end()], answer[b.end():c.start()], answer[c.start():c.end()], concl, tail


def _items(body: str) -> list[str]:
    return [re.sub(r"<[^>]+>", "", m.group(2)).strip() for m in map(_ITEM.match, body.split("\n")) if m]


def body_number_sentences(answer: str, limit: int = 3) -> list[str]:
    """본론 항목 중 성능 숫자가 든 문장(인용 붙임)."""
    p = _split(answer)
    if not p:
        return []
    out = []
    for it in _items(p[1]):
        cite = " ".join(dict.fromkeys(f"[{c}]" for c in _CITED.findall(it)))
        name = re.match(r"([^:：]{1,60})[:：]", it)
        for s in _SENT.split(_CITED.sub("", it)):
            if _has_score(s):
                s = s.strip()
                out.append((f"{name.group(1).strip()}: " if name and name.group(1) not in s else "") + s + (f" {cite}" if cite else ""))
                break
        if len(out) >= limit:
            break
    return out


def rec_sentences(concl: str) -> list[str]:
    return [s for s in _SENT.split(concl.strip()) if _COND.search(s) and _ADVISE.search(s)]


def ground_prompt(question: str, items: list[str], sents: list[str]) -> str:
    its = "\n".join(f"- {it[:600]}" for it in items)
    ss = "\n".join(f"{k}. {s}" for k, s in enumerate(sents, 1))
    return f"""[질문]
{question}

[본론 항목 — 논문마다 적힌 내용]
{its}

[결론의 권고 문장]
{ss}

[할 일]
권고 문장 속 '상황 → 후보' 짝마다 아래 네 줄을 쓴다. 한 문장에 짝이 여럿이면 짝마다 따로 쓴다.
문장: 그 짝이 든 권고 문장 번호
후보: 그때 쓰라는 후보 이름
상황: 문장의 '…이면 · …경우 · …때' 부분
판정: 근거 있음 또는 근거 없음
판정 규칙:
- 상황에 든 대상 · 조건 · 목적이 그 후보의 본론 항목에 적혀 있어야 '근거 있음'이다.
- 질문의 주제를 상황으로 썼으면, 그 주제도 후보 항목에 적혀 있어야 한다.
- 후보 항목이 말하는 장점이 상황과 다르면(예: 항목은 비용 절감, 상황은 성능 우선) '근거 없음'이다.
다른 말은 쓰지 않는다."""


def parse_verdicts(raw: str, n: int) -> list[bool]:
    """문장마다 버릴지 — 짝 하나라도 '근거 없음' 이면 그 문장을 버린다. 형식 밖이면 지우지 않는다."""
    drop = [False] * n
    for m in re.finditer(r"문장\s*[:：]?\s*(\d{1,2})(.*?)(?=문장\s*[:：]?\s*\d|\Z)", raw or "", re.S):
        k = int(m.group(1)) - 1
        v = re.search(r"판정\s*[:：]\s*근거\s*(있음|없음)", m.group(2))
        if 0 <= k < n and v and v.group(1) == "없음":
            drop[k] = True
    return drop


def ground_model_kw() -> dict:
    """검사 모델 — 기본은 판정에 쓰는 27B(이미 상주). 9B 는 12-02 저장 결론에서 나쁜 권고를 모두 통과시켰다."""
    return {"model": os.getenv("RAG_CONCL_GROUND_MODEL", "").strip() or os.getenv("RAG_DOC_JUDGE_MODEL", "qwen3.6:27b-q4_K_M")}


def drop_ungrounded(answer: str, question: str, model_kw: dict) -> tuple[str, dict]:
    """권고 문장을 9B 로 검사해 버림 문장을 지운다. 결론이 다 지워지면 그대로 둔다."""
    p = _split(answer)
    if not p:
        return answer, {}
    sents = rec_sentences(p[3])
    if not sents:
        return answer, {"권고": 0}
    from langchain_core.messages import HumanMessage
    from langchain_ollama import ChatOllama

    from core.config.agent_config import ollama_kwargs

    llm = ChatOllama(**ollama_kwargs(**model_kw, temperature=0.0, seed=0, reasoning=False, num_predict=80 * len(sents) + 40))
    try:
        raw = str(llm.invoke([HumanMessage(content=ground_prompt(question, _items(p[1]), sents))]).content or "")
    except Exception as exc:  # 검사를 못 해도 답은 낸다
        print(f"[DEBUG] concl_ground 실패: {type(exc).__name__}")
        return answer, {"권고": len(sents), "오류": True}
    bad = [s for s, d in zip(sents, parse_verdicts(raw, len(sents))) if d]
    info = {"권고": len(sents), "버림": bad, "raw": raw[:600]}
    if not bad:
        return answer, info
    concl = p[3]
    for s in bad:  # 제자리에서 지워 줄머리표(•) 줄바꿈을 지킨다
        concl = concl.replace(s, "", 1)
    concl = re.sub(r"[ \t]{2,}", " ", re.sub(r"\n\s*(?:[•\-*]\s*)?\n", "\n", concl)).strip()
    if not re.search(r"[가-힣A-Za-z]{2}", concl):
        return answer, {**info, "버림": [], "다 지워짐": True}
    return p[0] + p[1] + p[2] + "\n" + concl + ("\n\n" + p[4].lstrip() if p[4] else "\n"), info


def ensure_number(answer: str, question: str) -> tuple[str, str]:
    """수치 질문인데 결론에 성능 숫자가 없으면 본론의 숫자 문장 하나를 결론 끝에 붙인다. ``(답, 붙인 문장)``."""
    if not asks_number(question):
        return answer, ""
    p = _split(answer)
    if not p or _has_score(p[3]):
        return answer, ""
    nums = body_number_sentences(answer, limit=1)
    if not nums:
        return answer, ""
    add = "수치로는 " + nums[0]
    # "구체적인 수치는 명시되어 있지 않습니다" 꼴은 붙이는 숫자와 모순이라 뺀다 (12-02 P02)
    keep = [s for s in _SENT.split(p[3].strip()) if not _NO_NUM.search(s)]
    return p[0] + p[1] + p[2] + "\n" + " ".join(keep + [add]) + ("\n\n" + p[4].lstrip() if p[4] else "\n"), add
