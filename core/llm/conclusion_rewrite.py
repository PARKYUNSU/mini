"""RAG 답의 결론만 "상황 → 권고 + 근거 결과 [인용]" 으로 다시 쓴다 (docs/experiments/conclusion_rewrite_1021).

왜 따로 쓰나: 본론이 논문의 방법만 설명하고 결론이 상투어로 끝났다. 근거(초록의 결과)는 컨텍스트에
있는데 결과를 뽑아 권고로 묶지 않는다. 답변 프롬프트의 형식 지시는 이 모델이 무시해 왔다
(template_collapse_1006) → 답을 낸 뒤 결론만 따로 묻고, 숫자를 문서와 대조해 통과할 때만 바꾼다.
"""

from __future__ import annotations

import os
import re

from core.llm.format_fix import term_rule

from core.llm.answer_fix import _CITED, _find
from core.llm.citation_fix import RAG_HIT_SEP, fix_citations
from core.llm.lang_guard import hanzi_count

__all__ = ["brief_findings", "concl_check_active", "mark_combo_claims", "must_cover", "reversed_change", "cited_blocks", "extract_findings", "ids_to_doc_refs", "check_conclusion", "replace_conclusion", "rewrite_conclusion"]

SYSTEM = "너는 논문 검색 답변의 결론을 고쳐 쓰는 편집자다. 참고 문서에 적힌 내용만 쓴다."

PROMPT = """[질문]
{question}

[참고 문서]
{blocks}

[지금 답의 본론]
{body}

[할 일]
위 본론과 참고 문서를 바탕으로 **결론만** 2~4문장으로 새로 써라.
- 문장마다: 어떤 상황·조건이면 → 무엇이 낫다/어떻다 + 그 근거가 된 결과 + 인용 [문서 N].
- 결과는 참고 문서에 적힌 것만 쓴다. 수치는 문서에 적힌 숫자를 그대로 옮기고 계산하지 마라(예: "62-64%에서 72%로").
- 근거가 약하면(평가 규모가 작거나 정성 평가뿐이면) 그렇다고 쓴다.
- 본론을 되풀이하지 말고, 질문한 사람이 무엇을 고르면 되는지 알 수 있게 쓴다.
- 한국어로. 머리말·제목·번호 없이 결론 문장만 출력한다."""

# v2 (§8): 본론을 빼고 논문별 결과 · 대상 문장을 규칙으로 뽑아 준다 — v1 은 본론을 되풀이했다.
PROMPT_V2 = """[질문]
{question}

[논문별 핵심 — 초록에서 뽑은 원문 문장]
{findings}

[할 일]
위 논문들의 **결과**를 비교해 질문에 대한 결론을 2~4문장으로 써라.
- 논문 간 결과가 문서 유형·데이터·조건에 따라 같은지, 갈리는지 짚고, 질문에 대한 판단을 내린다.
- 문장마다 근거 논문을 [문서 N] 으로 인용한다.
- 수치는 원문 숫자를 그대로 옮기고 계산하지 마라(예: "62-64%에서 72%로").
- 대상이 좁으면(특정 도메인·비공개 데이터·소규모·정성 평가) 그 점을 밝힌다.
- 각 논문의 방법을 다시 설명하지 마라.
{term_rule}- 한국어로. 머리말·제목·번호 없이 결론 문장만 출력한다."""

_RESULT_RE = re.compile(
    r"outperform|improv|reduc|increas|achiev|surpass|benefit|cost-effective|limit|degrad|drop|cliff|"
    r"match|better|worse|gain|lower|higher|faster|slower|show|find|found|reveal|demonstrat",
    re.I,
)
_RESULT_NUM = re.compile(r"\d+(?:\.\d+)?\s*(?:%|x|×|times|배|points?)|from \d|\(\d|\d+\s*(?:vs\.?|→)", re.I)
# 대상 문장: 평가 데이터를 말하는 문장을 먼저, 없으면 도메인을 말하는 문장
_DOMAIN_RES = (
    re.compile(r"dataset|corpus|corpora|benchmark|evaluat\w* on|we evaluate|experiments? on", re.I),
    re.compile(r"domain|documents|industr|enterprise|proprietary|real-world", re.I),
)

_DOC_N = re.compile(r"\[\s*문서\s*(\d{1,2})\s*\]")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_BLOCK_MAX = 2500


def _bare(pid: str) -> str:
    return re.sub(r"v\d+$", "", pid)


def cited_blocks(answer: str, numbered_context: str, doc_ids: dict[int, str]) -> dict[int, str]:
    """본론이 인용한 논문의 ``{문서 번호: 블록}``. 블록은 ``[문서 N]`` 라벨을 단 그대로."""
    b, c = _find("본론", answer), _find("결론", answer)
    body = answer[b.end():c.start()] if b and c and c.start() > b.end() else ""
    ids = set(_CITED.findall(body))
    blocks = {}
    for blk in numbered_context.split(RAG_HIT_SEP):
        m = _DOC_N.match(blk.strip())
        if m and _bare(doc_ids.get(int(m.group(1)), "")) in ids:
            blocks[int(m.group(1))] = blk.strip()[:_BLOCK_MAX]
    return blocks


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\[초록\]|#+\s*\**abstract\**", " ", text, flags=re.I)
    return [x.strip() for x in re.split(r"(?<!vs\.)(?<!al\.)(?<!e\.g\.)(?<=[.!?])\s+", re.sub(r"\s+", " ", text)) if len(x.strip()) > 20]


_ACCOUNT = re.compile(r"\baccounts? for\b", re.I)
_PROPOSE = re.compile(r"\b(we|this (paper|work|study))\b[^.]{0,60}\b(propose|present|introduce|develop|build|design)", re.I)


def brief_findings(text: str, max_chars: int) -> str:
    """초록을 ``max_chars`` 안에서 제안 · 결과 · 대상 문장으로 줄인다(원래 순서). 목록 모드 블록용
    (docs/experiments/list_findings_1023) — 앞 500자 자르기는 배경 문장만 남겼다. 고를 문장이 없으면 앞부분."""
    sents = _sentences(text.replace("\\%", "%"))  # LaTeX "40.1\%" 도 수치로
    # "accounts for most of …" 같은 결론 문장도 결과로 본다(결론 v2 의 extract_findings 는 그대로 둔다)
    score = {i: 2 * bool(_RESULT_NUM.search(x)) + bool(_RESULT_RE.search(x) or _ACCOUNT.search(x)) for i, x in enumerate(sents) if i}
    want = [i for i, x in enumerate(sents) if _PROPOSE.search(x)][:1]
    want += sorted((i for i in score if score[i]), key=lambda i: (-score[i], -i))[:3]
    want += [next((i for r in _DOMAIN_RES for i, x in enumerate(sents) if r.search(x)), -1)]
    keep, used = {}, 0
    for i in dict.fromkeys(i for i in want if i >= 0):
        room = max_chars - used - 1
        if len(sents[i]) <= room:
            keep[i] = sents[i]
        elif i in score and score[i] and room >= 120:  # 긴 결과 문장은 버리지 말고 남은 칸만큼
            keep[i] = sents[i][: room - 1].rstrip() + "…"
        else:
            continue
        used += len(keep[i]) + 1
    return " ".join(keep[i] for i in sorted(keep)) if keep else re.sub(r"\s+", " ", text).strip()[:max_chars]


def findings_abs_only_active() -> bool:
    return os.getenv("RAG_FINDINGS_ABS_ONLY", "0").strip() == "1"


# 참고문헌 꼴 — "(2011)" · "VLDB Endowment 4, 10 (2011), 622–633." · "[59] Wang …" (P4 진단 12-02: D02 결과 문장이 참고문헌 3줄)
_REF_YEAR = re.compile(r"\((?:19|20)\d{2}[a-z]?\)")
_REF_LIKE = re.compile(r"^\s*(?:-\s*)?\[\d{1,3}\]\s|\b(?:Proceedings|In\s+_?[A-Z]{2,}|arXiv preprint|Endowment|pp\.)\b|\d+\s*,\s*\d+\s*\((?:19|20)\d{2}\)|\d{2,4}\s*[–-]\s*\d{2,4}\.?$")


_RELEASE = re.compile(r"https?://|github\.com|\b(?:we|our)\s+(?:release|make|open-source)|(?:code|data)\s+(?:is|are)\s+(?:publicly\s+)?available", re.I)
_FUTURE = re.compile(r"future (?:work|research|directions?)|\bmotivat", re.I)
_MATCHER = re.compile(r"match(?:er|ers|ing)\b", re.I)
_COMPARE = re.compile(r"outperform|advantage|superior|surpass|better|worse|than\b", re.I)
# 초록 결과 문장인데 기존 동사 목록에 없던 꼴 — "retain a consistent advantage" (P4 D02)
_RESULT_RE_EXTRA = re.compile(r"advantage|superior|critical|effective|robust|consistent(?:ly)?\b", re.I)


def extract_findings(block: str) -> tuple[list[str], str]:
    """블록에서 ``(결과 문장 ≤3, 대상 문장)``. 머리(번호 · 거리 · 날짜 · ID 제목) 뒤 본문만 본다.

    RAG_FINDINGS_ABS_ONLY=1: ``[초록]`` 이 있으면 초록 안에서만 고르고, 참고문헌 꼴 문장은 빼고 연도 괄호는 수치로 안 본다
    (P4 진단 12-02 — 같은 점수면 뒤쪽을 고르는 규칙 때문에 초록 뒤 본문 청크 · 참고문헌이 이겼다)."""
    lines = block.split("\n")
    k = next((i for i, l in enumerate(lines) if re.match(r"\[\d{4}\.\d{4,5}", l)), -1)
    body = "\n".join(lines[k + 1:])
    fix = findings_abs_only_active()
    if fix and "[초록] " in body:
        body = body.split("[초록] ", 1)[1].split("\n\n", 1)[0]
    sents = _sentences(body)
    # 첫 문장은 배경이라 뺀다. 결과 수치가 있는 문장 > 결과 동사 문장, 같은 점수면 뒤쪽(초록 끝에 결과가 많다)
    if fix:
        sents = [x for x in sents if not _REF_LIKE.search(x) and not _RELEASE.search(x)] or sents
        # 'matcher' 가 match 에 걸리지 않게 · 비교 결과(outperform · advantage · than) 문장에 +1 (P4 D02)
        score = {i: 2 * bool(_RESULT_NUM.search(_REF_YEAR.sub(" ", x)))
                 + bool(_RESULT_RE.search(_MATCHER.sub(" ", x)) or _RESULT_RE_EXTRA.search(x))
                 + bool(_COMPARE.search(x)) - bool(_FUTURE.search(x)) for i, x in enumerate(sents) if i}
    else:
        score = {i: 2 * bool(_RESULT_NUM.search(x)) + bool(_RESULT_RE.search(x)) for i, x in enumerate(sents) if i}
    # 초록만 볼 때는 결과 문장이 여럿 동점이라 4개까지 (P4 D02: 3개면 cross-encoder 문장이 밀렸다)
    top = sorted((i for i in score if score[i] > 0), key=lambda i: (-score[i], -i))[:4 if fix else 3]
    res = [sents[i] for i in sorted(top)] or sents[-2:]
    dom = next((x for r in _DOMAIN_RES for x in sents if r.search(x)), "")
    return res, dom


def _findings_text(blocks: dict[int, str]) -> str:
    out = []
    for n, blk in blocks.items():
        title = next((l for l in blk.split("\n") if re.match(r"\[\d{4}\.\d{4,5}", l)), "")
        res, dom = extract_findings(blk)
        out.append(f"[문서 {n}] {title}\n대상: {dom or '(초록에 없음)'}\n결과: " + " / ".join(res))
    return "\n\n".join(out)


def ids_to_doc_refs(text: str, blocks: dict[int, str]) -> str:
    """본론 인용 형식을 따라 쓴 ``[2605.15100v1]`` 을 ``[문서 N]`` 으로 — 1차에서 탈락의 대부분이었다 (§5)."""
    first = {}
    for n, blk in sorted(blocks.items()):
        for pid in _CITED.findall(blk[:300]):
            first.setdefault(pid, n)
    return _CITED.sub(lambda m: f"[문서 {first[m.group(1)]}]" if m.group(1) in first else m.group(0), text)


def cut_sentences(text: str, limit: int = 700) -> str:
    """앞 문장부터 ``limit`` 자 안까지 남긴다(일반 결론 대체의 길이 탈락, 12-02 H18)."""
    out = ""
    for s in re.split(r"(?<=[.!?])\s+", text.strip()):
        if len(out) + len(s) + 1 > limit:
            break
        out = f"{out} {s}".strip()
    return out


_NUM_WORDS = dict(zip(map(str, range(2, 21)), "two three four five six seven eight nine ten eleven twelve thirteen "
                       "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()))


def check_conclusion(text: str, blocks: dict[int, str]) -> str:
    """통과면 "", 아니면 탈락 사유. 숫자는 그 결론이 인용한 블록에 그대로 있어야 한다(계산한 값 금지)."""
    refs = {int(n) for n in _DOC_N.findall(text)}
    if not refs:
        return "인용 없음"
    if not 40 <= len(text) <= 700:
        return "길이"
    if hanzi_count(text):
        return "한자"
    if refs - blocks.keys():
        return "본론 밖 문서 인용"
    src = "\n".join(blocks[n] for n in refs)
    for tok in _NUM.findall(_DOC_N.sub("", text)):
        if not re.search(rf"(?<![\d.,]){re.escape(tok)}(?![\d])", src) and \
                not (tok in _NUM_WORDS and re.search(rf"\b{_NUM_WORDS[tok]}\b", src, re.I)):  # 초록은 'nine' 꼴(12-02 H18)
            return f"문서 밖 숫자 {tok}"
    return ""


# --- 결론 검사기 (RAG_CONCL_CHECK, docs/experiments/concl_check_1125 — 5차 피드백 U2) ---
_CHANGE = re.compile(r"(\d+(?:\.\d+)?)\s*%?\s*에서\s*(\d+(?:\.\d+)?)\s*%?\s*(?:으로|로)\s*([가-힣]{1,6})")
_UP = re.compile(r"(높|향상|증가|개선|올)")
_DOWN = re.compile(r"(낮|감소|줄|떨어|하락)")
# 권고 꼴("…를 결합하는 것이 효과적/바람직") 만 — "결합한 시스템이 효과적임을 보여준다" 는 논문 자체의 결과라 둔다
_COMBO = re.compile(r"(결합|병행|조합|함께 (?:사용|활용|적용))[^.\n]{0,15}것이[^.\n]{0,10}(효과적|바람직|유리|좋)")
COMBO_NOTE = " (이 조합 자체는 논문에서 검증되지 않았습니다)"


def concl_check_active() -> bool:
    """1: 프롬프트 규칙 + 재시도(1차, 기각) · 2: 누락일 때만 재시도(§4)."""
    return os.getenv("RAG_CONCL_CHECK", "0").strip() in ("1", "2")


def reversed_change(text: str) -> str:
    """"0.621에서 0.347으로 높이고" 처럼 숫자 방향과 동사가 어긋난 첫 구절. 없으면 "" (N14)."""
    for m in _CHANGE.finditer(text):
        x, y, verb = float(m.group(1)), float(m.group(2)), m.group(3)
        if (_UP.match(verb) and y < x) or (_DOWN.match(verb) and y > x):
            return m.group(0)
    return ""


def must_cover(answer: str, blocks: dict[int, str]) -> set[int]:
    """결론이 인용해야 할 문서 번호 — 본론 항목 중 "(관련 연구)" 표시가 없는 논문."""
    b, c = _find("본론", answer), _find("결론", answer)
    body = answer[b.end():c.start()] if b and c and c.start() > b.end() else ""
    related = {pid for line in body.split("\n") if "관련 연구" in line for pid in _CITED.findall(line)}
    out = set()
    for n, blk in blocks.items():
        ids = set(_CITED.findall(blk[:300]))
        if ids and not ids & related:
            out.add(n)
    return out


def mark_combo_claims(answer: str) -> tuple[str, int]:
    """결론의 결합 · 병행 효과 문장에 '논문에서 검증되지 않음' 을 붙인다 (W05 · W09)."""
    c = _find("결론", answer)
    if not c:
        return answer, 0
    head, parts = answer[:c.end()], re.split(r"((?<!\d)\.(?!\d)|\n)", answer[c.end():])
    n = 0
    for k in range(0, len(parts), 2):  # 짝수 자리가 문장, 홀수 자리가 끝 부호
        if _COMBO.search(parts[k]) and "검증되지 않" not in parts[k]:
            parts[k] = parts[k].rstrip() + COMBO_NOTE
            n += 1
    return head + "".join(parts), n


def replace_conclusion(answer: str, text: str) -> str:
    c = _find("결론", answer)
    return answer[:c.end()] + "\n" + text.strip() + "\n" if c else answer


from core.llm.doc_judge import REC_CONCL_RULE, is_recommend  # noqa: E402
from core.llm.concl_ground import GROUND_RULE, NUM_RULE, asks_number, body_number_sentences, concl_ground_active  # noqa: E402


def rewrite_conclusion(
    answer: str, question: str, numbered_context: str, doc_ids: dict[int, str], model: str, rec: bool = True
) -> tuple[str, str]:
    """``(답, 상태)``. 상태: "바꿈" · "대상 아님" · 탈락 사유 · "호출 실패". 바꾸지 않으면 답 그대로.
    ``rec=False`` 면 추천 규칙 없이 일반 결론으로 쓴다(권고 짝이 전부 근거 없을 때, 12-02 P01)."""
    blocks = cited_blocks(answer, numbered_context, doc_ids)
    if len(blocks) < (2 if rec else 1) or not _find("결론", answer):  # 일반 결론 대체는 1편이어도 쓴다(12-02 P01)
        return answer, "대상 아님"
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_ollama import ChatOllama

    from core.config.agent_config import ollama_kwargs

    b, c = _find("본론", answer), _find("결론", answer)
    mode = os.getenv("RAG_CONCLUSION_PROMPT", "v1").strip()
    check_on = concl_check_active() and mode == "v2"
    must = must_cover(answer, blocks) if check_on else set()
    if mode == "v2":
        rule = term_rule()
        if rec and is_recommend(question):  # 추천형은 결론을 상황별 권고로 (RAG_REC_MODE, 6차 피드백 P3)
            rule += REC_CONCL_RULE
            if concl_ground_active():  # 상황은 그 후보 논문에 적힌 것만 (12-02 held-out P01 · P09)
                rule += GROUND_RULE
        if not rec:  # 일반 결론 대체 — 다섯 편 다 풀어 쓰면 400토큰에서 잘린다(12-02 H18)
            rule += "- 결론은 4문장 이내로 짧게 쓴다.\n"
        nums = body_number_sentences(answer) if concl_ground_active() and asks_number(question) else []
        if nums:  # 수치를 묻는 질문 — 본론의 숫자 문장을 넘긴다 (12-02 held-out P02)
            rule += NUM_RULE
        if must and os.getenv("RAG_CONCL_CHECK", "0").strip() == "1":
            rule += "- 다음 논문은 모두 한 번 이상 인용한다: " + ", ".join(f"[문서 {n}]" for n in sorted(must)) + "\n"
        findings = _findings_text(blocks) + ("\n\n[본론의 수치 문장]\n" + "\n".join(nums) if nums else "")
        prompt = PROMPT_V2.format(question=question, findings=findings, term_rule=rule)
    else:
        prompt = PROMPT.format(
            question=question, blocks=RAG_HIT_SEP.join(blocks.values()), body=answer[b.end():c.start()].strip()
        )
    llm = ChatOllama(**ollama_kwargs(model=model, temperature=0.0, seed=0, reasoning=False, num_predict=400))
    try:
        text = str(llm.invoke([SystemMessage(content=SYSTEM), HumanMessage(content=prompt)]).content or "").strip()
    except Exception as exc:  # 결론을 못 바꿔도 답은 낸다
        print(f"[DEBUG] conclusion_rewrite 실패: {type(exc).__name__}: {str(exc)[:120]}")
        return answer, "호출 실패"
    text = ids_to_doc_refs(text, blocks)
    why = check_conclusion(text, blocks)
    if check_on and not why:
        miss = must - {int(n) for n in _DOC_N.findall(text)}
        if miss:  # 빠진 논문을 알려 주고 한 번 더 — 통과하고 더 많이 다루면 그쪽을 쓴다
            retry = prompt + f"\n\n[이전 결론]\n{text}\n\n이전 결론은 " + ", ".join(f"[문서 {n}]" for n in sorted(miss)) + \
                " 의 결과를 빠뜨렸다. 그 논문들의 결과를 넣어 결론 전체를 다시 써라."
            try:
                t2 = str(llm.invoke([SystemMessage(content=SYSTEM), HumanMessage(content=retry)]).content or "").strip()
                t2 = ids_to_doc_refs(t2, blocks)
                if not check_conclusion(t2, blocks) and not reversed_change(t2) and \
                        len(must - {int(n) for n in _DOC_N.findall(t2)}) < len(miss):
                    text = t2
            except Exception as exc:  # noqa: BLE001 — 첫 결론으로 간다
                print(f"[DEBUG] conclusion_rewrite 재시도 실패: {type(exc).__name__}")
    if why.startswith("문서 밖 숫자") and concl_ground_active():  # 한 번 더 — 빠지면 인용 없는 원래 결론이 남는다(12-02 P01 · P05)
        tok = why.split()[-1]
        retry = prompt + f"\n\n[이전 결론]\n{text}\n\n이전 결론의 숫자 {tok} 는 논문 문장에 없다. 숫자는 논문 문장에 적힌 것만 그대로 옮겨 결론 전체를 다시 써라."
        try:
            t2 = ids_to_doc_refs(str(llm.invoke([SystemMessage(content=SYSTEM), HumanMessage(content=retry)]).content or "").strip(), blocks)
            if not check_conclusion(t2, blocks):
                text, why = t2, ""
        except Exception as exc:  # noqa: BLE001 — 원래 결론으로 간다
            print(f"[DEBUG] conclusion_rewrite 숫자 재시도 실패: {type(exc).__name__}")
    if why == "길이" and not rec:  # 일반 결론 대체만 — 길면 문장 단위로 700자 안까지 자르고 다시 검사(12-02 H18)
        cut = cut_sentences(text)
        why = check_conclusion(cut, blocks) and f"길이 {len(text)}"
        text = text if why else cut
    if check_on and not why and reversed_change(text):
        why = "숫자 방향"
    if why:
        return answer, why
    text, _ = fix_citations(text, numbered_context, doc_ids=doc_ids)
    return replace_conclusion(answer, text), "바꿈"
