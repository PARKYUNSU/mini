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
    "rec_sentences", "ground_model_kw", "ground_prompt", "parse_verdicts", "parse_pairs", "cite_conclusion", "restore_cited_conclusion", "drop_ungrounded", "ensure_number", "NO_REC_BASIS", "split_ext", "replace_concl_keep_ext", "strip_rec", "ground_conclusion",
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


# 추천 질문에서만 — 줄머리표 권고 꼴 '…상황에서는 X 를 사용하여' · '적용하되' · '좋습니다' (12-02 W05)
_ADVISE_REC = re.compile(r"(?:선택|사용|적용|고려|활용|도입)(?:하여|하되|해\s|할 수)|좋습니다|좋다")


# 조건 없이 단정하는 권고 '…를 선택하는 것이 권장된다' (12-05 E2 P01 — _COND 가 없어 검사를 비켜 갔다)
_ADVISE_FLAT = re.compile(r"(?:하는|할)\s*것이\s*(?:권장|바람직|추천|좋)|권장(?:된다|한다|됩니다|합니다|드립니다)"
                          r"|바람직(?:하다|합니다)|추천(?:한다|된다|합니다|됩니다|드립니다)")


def _rec_old(s: str, wide: bool) -> bool:  # 12-08 전 규칙(조건 + 권고)
    return bool(_COND.search(s) and (_ADVISE.search(s) or (wide and _ADVISE_REC.search(s))))


def rec_sentences(concl: str, wide: bool = False) -> list[str]:
    return [s for s in _SENT.split(concl.strip()) if _rec_old(s, wide) or _ADVISE_FLAT.search(s)]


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


def parse_pairs(raw: str, n: int) -> list[list[tuple[str, bool]]]:
    """문장마다 ``[(후보, 근거 있음?)]``. 형식 밖 짝은 건너뛴다."""
    out: list[list[tuple[str, bool]]] = [[] for _ in range(n)]
    for m in re.finditer(r"문장\s*[:：]?\s*(\d{1,2})(.*?)(?=문장\s*[:：]?\s*\d|\Z)", raw or "", re.S):
        k = int(m.group(1)) - 1
        v = re.search(r"판정\s*[:：]\s*근거\s*(있음|없음)", m.group(2))
        c = re.search(r"후보\s*[:：]\s*([^\n]+)", m.group(2))
        if 0 <= k < n and v:
            out[k].append(((c.group(1).strip() if c else "?"), v.group(1) == "있음"))
    return out


def parse_verdicts(raw: str, n: int) -> list[bool]:
    """문장마다 근거 없는 짝이 있는지(형식 밖이면 False)."""
    return [any(not ok for _, ok in ps) for ps in parse_pairs(raw, n)]


_WORD = re.compile(r"[A-Za-z][\w\-‑.]{2,}|[가-힣]{2,}")


def trim_prompt(sent: str, drop: list[str], keep: list[str]) -> str:
    return f"""[문장]
{sent}

[할 일]
위 문장에서 다음 후보의 짝(상황 → 후보)만 빼고 한 문장으로 다시 이어라: {", ".join(drop)}
남길 후보: {", ".join(keep)}
- 남길 짝의 상황과 후보 이름은 원문 낱말 그대로 둔다. 새 내용을 더하지 않는다.
- 고친 문장 한 줄만 출력한다."""


def trim_ok(new: str, old: str, drop: list[str]) -> bool:
    """고친 문장이 원문보다 짧고, 원문에 없는 낱말이 2개 이하이고, 뺀 후보 이름이 없어야 한다."""
    if not new or len(new) >= len(old) or len(new) < 15:
        return False
    stem = lambda w: re.sub(r"(?:을|를|이|가|은|는|의|에|와|과|로|으로|이면|라면|하면|에는|에서는|에서)$", "", w)
    olds = {stem(w) for w in _WORD.findall(old)}
    if sum(stem(w) not in olds for w in _WORD.findall(new)) > 2:
        return False
    return not any(d and d.lower() in new.lower() for d in drop)


def ground_model_kw() -> dict:
    """검사 모델 — 기본은 판정에 쓰는 27B(이미 상주). 9B 는 12-02 저장 결론에서 나쁜 권고를 모두 통과시켰다."""
    return {"model": os.getenv("RAG_CONCL_GROUND_MODEL", "").strip() or os.getenv("RAG_DOC_JUDGE_MODEL", "qwen3.6:27b-q4_K_M")}


def drop_ungrounded(answer: str, question: str, model_kw: dict) -> tuple[str, dict]:
    """권고 문장을 27B 로 짝마다 검사한다. 근거 없는 짝만 있는 문장은 지우고, 섞인 문장은 그 짝만 빼고 다시 잇는다(검사 통과 못 하면 문장째 지움). 결론이 다 지워지면 그대로 둔다."""
    p = _split(answer)
    if not p:
        return answer, {}
    from core.llm.doc_judge import is_recommend

    wide = is_recommend(question)
    sents = rec_sentences(p[3], wide=wide)
    if not sents:
        return answer, {"권고": 0}
    nflat = sum(not _rec_old(s, wide) for s in sents)  # _ADVISE_FLAT 로만 잡힌 문장 — 주간 집계용
    from langchain_core.messages import HumanMessage
    from langchain_ollama import ChatOllama

    from core.config.agent_config import ollama_kwargs

    llm = ChatOllama(**ollama_kwargs(**model_kw, temperature=0.0, seed=0, reasoning=False, num_predict=80 * len(sents) + 40))
    try:
        raw = str(llm.invoke([HumanMessage(content=ground_prompt(question, _items(p[1]), sents))]).content or "")
    except Exception as exc:  # 검사를 못 해도 답은 낸다
        print(f"[DEBUG] concl_ground 실패: {type(exc).__name__}")
        return answer, {"권고": len(sents), "flat": nflat, "오류": True}
    pairs = parse_pairs(raw, len(sents))
    bad, trimmed = [], {}
    for sent, ps in zip(sents, pairs):
        no = [c for c, ok in ps if not ok]
        yes = [c for c, ok in ps if ok]
        if not no:
            continue
        if yes:  # 짝이 섞였으면 근거 없는 짝만 빼고 다시 잇는다(12-02 G06 — 맞는 3짝까지 지우지 않게)
            try:
                t = str(llm.invoke([HumanMessage(content=trim_prompt(sent, no, yes))]).content or "").strip().split("\n")[0]
            except Exception:  # noqa: BLE001 — 문장째 지운다
                t = ""
            if trim_ok(t, sent, no):
                trimmed[sent] = t
                continue
        bad.append(sent)
    info = {"권고": len(sents), "flat": nflat, "버림": bad, "짝 뺌": list(trimmed.values()), "raw": raw[:600],
            "검사 전": p[3].strip(), "짝": [" · ".join(f"{c}:{'O' if ok else 'X'}" for c, ok in ps) for ps in pairs]}
    flat = [ok for ps in pairs for _, ok in ps]
    if flat and not any(flat):  # 권고 짝이 전부 근거 없음 — 지우지 않고 알린다(일반 결론으로 다시 쓰기는 호출한 쪽)
        return answer, {**info, "버림": [], "짝 뺌": [], "전부 근거 없음": True}
    if not bad and not trimmed:
        return answer, info
    concl = p[3]
    for old_s, new_s in trimmed.items():
        concl = concl.replace(old_s, new_s, 1)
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


def _cite_count(text: str) -> int:
    return len(_CITED.findall(text or ""))


def _item_ids(body: str) -> list[tuple[str, str, str]]:
    """본론 항목마다 ``(이름, 본문, 첫 인용 ID)``."""
    out = []
    for it in _items(body):
        ids = _CITED.findall(it)
        if ids:
            name = re.match(r"([^:：]{1,80})[:：]", it)
            out.append(((name.group(1).strip() if name else ""), it, ids[0]))
    return out


def _best_item(text: str, items) -> str | None:
    """문장 속 영어 낱말 · 항목 이름이 가장 많이 겹치는 항목의 ID. 겹침이 없으면 None."""
    words = {w.lower().strip(".-‑") for w in re.findall(r"[A-Za-z][\w\-‑]{2,}", text)} - {"llm", "llms", "rag", "and", "the", "for"}
    best, score = None, 0
    for name, it, pid in items:
        sc = (3 if name and name.lower() in text.lower() else 0) + sum(w in it.lower() for w in words)
        if sc > score:
            best, score = pid, sc
    return best


def cite_conclusion(answer: str) -> tuple[str, int]:
    """결론의 줄머리표마다 · (결론에 인용이 하나도 없으면) 문장마다 맞는 본론 항목의 [ID] 를 붙인다. ``(답, 붙인 수)``."""
    p = _split(answer)
    if not p:
        return answer, 0
    items = _item_ids(p[1])
    if not items:
        return answer, 0
    all_sents = _cite_count(p[3]) == 0
    n, lines = 0, []
    for ln in p[3].split("\n"):
        bullet = bool(re.match(r"\s*(?:[•\-*]|\d+\.)\s", ln))
        if ln.strip() and (bullet or all_sents):
            parts = _SENT.split(ln) if not bullet else [ln]
            for k, sent in enumerate(parts):
                if _CITED.search(sent):
                    continue
                pid = _best_item(sent, items)
                if pid:
                    m = re.search(r"([.!?。])\s*$", sent)
                    parts[k] = (sent[:m.start()] + f"[{pid}]" + m.group(1)) if m else sent.rstrip() + f" [{pid}]"
                    n += 1
            ln = " ".join(parts)
        lines.append(ln)
    if not n:
        return answer, 0
    return p[0] + p[1] + p[2] + "\n".join(lines) + p[4], n


def restore_cited_conclusion(answer: str, before: str) -> tuple[str, str]:
    """본론 인용이 2개 이상인데 결론 인용이 0개면, 인용 있는 다시 쓰기 전 결론으로 되돌린다.
    그것도 없으면 이름이 맞는 항목 [ID] 를 붙인다. ``(답, 한 일)``."""
    p = _split(answer)
    if not p or _cite_count(p[1]) < 2 or _cite_count(p[3]) > 0:
        return answer, ""
    q = _split(before or "")
    if q and _cite_count(q[3]) > 0:
        c = q[3].rstrip()
        if "<b>" in p[2]:  # 다시 쓰기 전 답은 마크다운 — 지금 답의 HTML 꼴에 맞춘다
            c = re.sub(r"^(\s*)[-*]\s+", r"\1• ", re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", c), flags=re.M)
        return p[0] + p[1] + p[2] + c + ("\n\n" + p[4].lstrip() if p[4] else "\n"), "되돌림"
    out, k = cite_conclusion(answer)
    return out, (f"ID 붙임 {k}" if k else "")


NO_REC_BASIS = "어떤 후보를 고를지 권고할 근거는 문서에 없습니다."


def split_ext(answer: str) -> tuple[str, str]:
    """📎 DB 밖 목록을 떼어 낸다 — 결론 바꾸기가 꼬리를 지우지 않게."""
    k = (answer or "").find("📎")
    return (answer, "") if k < 0 else (answer[:k].rstrip() + "\n", "\n" + answer[k:])


def replace_concl_keep_ext(answer: str, text: str) -> str:
    body, ext = split_ext(answer)
    c = _find("결론", body)
    return (body[:c.end()] + "\n" + text.strip() + "\n" + ext) if c else answer


def _join(p, concl: str) -> str:
    return p[0] + p[1] + p[2] + "\n" + concl + ("\n\n" + p[4].lstrip() if p[4] else "\n")


def strip_rec(answer: str, wide: bool, need_cite: bool = True) -> tuple[str, dict]:
    """짝이 전부 근거 없음으로 판정된 뒤 남은 권고 꼴 문장을 27B 없이 지운다. 결론이 비거나 (need_cite 면) 인용이 0 이면 NO_REC_BASIS.
    '없음' 결론은 검사 때 인용이 없다(뒤의 concl_cite 가 붙임) — 비었을 때만 고정 (12-09 J173)."""
    p = _split(answer)
    sents = rec_sentences(p[3], wide=wide) if p else []
    if not sents:
        return answer, {"지움": []}
    concl = p[3]
    for s in sents:
        concl = concl.replace(s, "", 1)
    concl = re.sub(r"[ \t]{2,}", " ", re.sub(r"\n\s*(?:[•\-*]\s*)?\n", "\n", concl)).strip()
    if not re.search(r"[가-힣A-Za-z]{2}", concl) or (need_cite and _cite_count(concl) == 0):
        return replace_concl_keep_ext(answer, NO_REC_BASIS), {"지움": sents, "고정": True}
    return _join(p, concl), {"지움": sents}


def ground_conclusion(answer: str, question: str, rewrite_q: str, rag_context: str, doc_ids: dict, model: str,
                      keep_nodoc: bool = False) -> tuple[str, dict]:
    """RAG_CONCL_GROUND 단계. ``(답, trace 칸)``.

    keep_nodoc('없음' 결론 유지): 다시 쓰기 없이 짝 검사 · 짝 지우기만, 전부 근거 없으면 권고 문장을 지운다(12-09 job 173).
    그 밖: 전부 근거 없으면 일반 결론 v2 로 다시 쓰고, 그 결과에 남은 권고 꼴도 지운다(12-09 job 172).
    """
    from core.llm.conclusion_rewrite import rewrite_conclusion
    from core.llm.doc_judge import is_recommend

    answer, cg = drop_ungrounded(answer, question, ground_model_kw())
    if cg.get("전부 근거 없음"):
        if not keep_nodoc:
            body, ext = split_ext(answer)
            gen, gst = rewrite_conclusion(body, rewrite_q, rag_context, doc_ids, model, rec=False)
            if gst == "바꿈":
                answer, cg["되돌림"] = gen.rstrip() + "\n" + ext, "일반 결론"
            else:
                answer, cg["되돌림"] = replace_concl_keep_ext(answer, NO_REC_BASIS), f"고정 문장({gst})"
        if not str(cg.get("되돌림", "")).startswith("고정"):
            answer, cg["재검사"] = strip_rec(answer, is_recommend(question), need_cite=not keep_nodoc)
            if cg["재검사"].get("고정"):
                cg["되돌림"] = "고정 문장(재검사)"
    if not keep_nodoc:  # '없음' 결론에는 숫자를 붙이지 않는다(12-09 전과 같게)
        answer, cg["num"] = ensure_number(answer, question)
    return answer, cg
