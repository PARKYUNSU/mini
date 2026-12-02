"""지표명 없는 성능 숫자 빼기 (RAG_METRIC_NAME_CHECK, P4 12-02 D).

P4 진단: "다중 홉 QA 에서 GraphRAG 가 평균 +27.23 의 성능 향상" — 원문 문장에도 지표(F-1 · Contain EM)가 없었다.
본론 · 결론 문장에서 성능 숫자(부호 · % · 소수)가 같은 문장이나 바로 앞 문장에 지표명 없이 나오면
숫자 구만 지우고 정성 서술을 남긴다. 안내 문구는 붙이지 않는다.
지우면 조사가 홀로 남는 꼴("27.23을 기록")은 문장이 깨지므로 그대로 두고 '못 뺌'으로 센다.
"""
from __future__ import annotations

import os
import re

__all__ = ["metric_check_active", "metric_check_mode", "drop_bare_scores"]

_METRIC = re.compile(
    r"F[-‑ ]?1|F[-‑ ]?(?:measure|score)|\bEM\b|exact\s*match|정확\s*일치|accuracy|정확도|precision|정밀도|recall|재현율|"
    r"BLEU|ROUGE|METEOR|BERTScore|nDCG|NDCG|MRR|\bMAP\b|mAP|AUC|ROC|Hits?@|Recall@|P@|pass@|Top-?\d|"
    r"승률|win\s*rate|오류율|error\s*rate|perplexity|당혹도|latency|지연|비용|cost|처리량|throughput|속도|메모리|토큰|"
    r"faithfulness|충실도|일치율|agreement|kappa|카파|상관|correlation|Spearman|Pearson|성공률|success\s*rate|정답률|"
    r"커버리지|coverage|패스\s?레이트|패스율|통과율|레이트|\brate\b|환각\s*(?:률|비율)|점수|score|MAE|RMSE|손실|loss|EER|WER|CER|IoU|유창성|fluency",
    re.I,
)
_CITE = re.compile(r"\[[^\]\n]{1,40}\]")
# 성능 숫자: 부호 붙은 수 · % · %p · 포인트 · 소수. 앞이 글자 · 숫자 · '-' · '.' 이면 모델 · 버전 이름(GPT-3.5, Qwen3)
_NUM = r"(?<![A-Za-z0-9_.\-‑])(?<![A-Za-z] )[+＋−]?\d+(?:\.\d+)?"
_SCORE = re.compile(
    rf"(?:(?:평균|약|최대|최소|각각)\s*)?\(?(?:{_NUM}\s*(?:%p|%|퍼센트|포인트|pp)|[+＋−]\d+(?:\.\d+)?|(?<![A-Za-z0-9_.\-‑])(?<![A-Za-z] )\d+\.\d+)(?![A-Za-z0-9_.%])\)?"
    r"(?:\s*(?:의|만큼|가량|정도))?\s*"
)
_COUNT_AFTER = re.compile(r"^\s*(?:개|편|회|번|명|종|건|가지|년|월|일|배|차|단계|층|B\b|M\b|K\b|억|만|천|쪽|장|차원|문항|쌍|시간|초|분|GB|MB)")
_PARTICLE_AFTER = re.compile(r"^(?:을|를|이|가|은|는|에|로|으로|와|과|보다|까지)(?![가-힣])")
_SENT = re.compile(r"(?<=[.!?])\s+(?=\S)")


def metric_check_mode() -> str:
    """'1' = 지운다 · 'log' = 지우지 않고 지웠을 숫자만 기록(12-02 사용자 결정, held-out 사람 판정용) · 그 밖 = 끔."""
    v = os.getenv("RAG_METRIC_NAME_CHECK", "0").strip().lower()
    return v if v in ("1", "log") else ""


def metric_check_active() -> bool:
    return bool(metric_check_mode())


def _fix_sentence(sent: str, prev: str, found: list | None = None) -> tuple[str, int, int]:
    """``(문장, 뺀 수, 못 뺀 수)``. ``found`` 에 지운(또는 못 지운) 숫자와 문장을 적는다."""
    plain = _CITE.sub(" ", sent)
    if _METRIC.search(plain) or _METRIC.search(_CITE.sub(" ", prev)):
        return sent, 0, 0
    out, last, dropped, kept = [], 0, 0, 0
    for m in _SCORE.finditer(sent):
        # 인용 괄호 안 숫자(…v3] 같은)는 건드리지 않는다
        if any(c.start() <= m.start() < c.end() for c in _CITE.finditer(sent)):
            continue
        rest = sent[m.end():]
        if _COUNT_AFTER.match(rest) or re.match(r"(?:19|20)\d{2}$", m.group(0).strip(" ()의")):
            continue
        core = m.group(0).rstrip()
        if not re.search(r"(?:의|만큼|가량|정도)$", core) and _PARTICLE_AFTER.match(rest):
            kept += 1
            if found is not None:
                found.append({"숫자": core, "지움": False, "문장": re.sub(r"<[^>]+>", "", sent)[:200]})
            continue
        if found is not None:
            found.append({"숫자": core, "지움": True, "문장": re.sub(r"<[^>]+>", "", sent)[:200]})
        out.append(sent[last:m.start()])
        last = m.end()
        dropped += 1
    if not dropped:
        return sent, 0, kept
    out.append(sent[last:])
    fixed = re.sub(r"\(\s*\)", "", "".join(out))
    fixed = re.sub(r"\s+([,.])", r"\1", re.sub(r"[ \t]{2,}", " ", fixed))
    return fixed, dropped, kept


def drop_bare_scores(answer: str) -> tuple[str, dict]:
    """본론 · 결론의 지표명 없는 성능 숫자를 지운다. 서론과 📎 외부 목록은 그대로.
    ``(답, {"뺌": n, "못 뺌": m, "숫자": [{숫자, 지움, 문장}]})`` — 기록 모드는 이 답을 버리고 "숫자" 만 남긴다."""
    stats: dict = {"뺌": 0, "못 뺌": 0, "숫자": []}
    m = re.search(r"<b>본론</b>|^###\s*본론\s*$", answer or "", re.M)
    if not m:
        return answer, stats
    head, body = answer[:m.end()], answer[m.end():]
    tail = ""
    k = body.find("📎")
    if k >= 0:
        body, tail = body[:k], body[k:]
    lines = body.split("\n")
    prev = ""
    for i, ln in enumerate(lines):
        if not ln.strip():
            continue
        sents = _SENT.split(ln)
        for j, s in enumerate(sents):
            sents[j], d, kp = _fix_sentence(s, prev, stats["숫자"])
            stats["뺌"] += d
            stats["못 뺌"] += kp
            prev = s
        lines[i] = " ".join(sents)
    return head + "\n".join(lines) + tail, stats
