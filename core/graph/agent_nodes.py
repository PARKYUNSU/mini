"""LangGraph 노드·조건부 엣지 (Router → Direct / Tool / Planner / Executor / Monitor)."""

from __future__ import annotations

import contextlib
import itertools
import logging
import os
import re
import traceback
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from pathlib import Path
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from core.rag.agent_chroma_rag import context_abstract_chars, get_chroma_rag_tool
from core.config.agent_config import (
    RAG_ANSWER_MODEL,
    RAG_JUDGE_MODEL,
    AGENT_TOOLS_DIR,
    CODE_TIMEOUT_SEC,
    DIRECT_ANSWER_TIMEOUT_SEC,
    RAG_OLLAMA_TIMEOUT_SEC,
    ERROR_LOG_MAX_CHARS,
    RAG_TOP_K,
    TOOL_RAG_TOP_K,
    resolve_agent_tool_py,
)
from core.llm.code_extract import extract_python_code
from core.llm.esg_alias import esg_alias_active, expand_esg_aliases
from core.llm.cond_keep import (
    add_missing_to_intro,
    cond_keep_active,
    cond_kind_active,
    demote_by_kind,
    judge_conditions,
    judge_docs_and_conditions,
    keep_terms_note,
    missing_conditions,
    missing_sentence,
    restore_cond_terms,
)
from core.llm.doc_judge import (
    is_recommend,
    cond_promote_active,
    promote_by_conditions,
    agg_slots_active,
    agg_slots_template,
    aggregate,
    judge_agg_active,
    ext_list_judge_active,
    ext_promote_a_active,
    ext_promote_active,
    judge_docs,
    judge_pool_order,
    is_rec_or_method,
    rec_pool_n,
    promote_external,
    strip_no_doc_ids,
)
from core.llm.format_fix import (
    fix_item_titles,
    fix_terms,
    format_fix_active,
    partial_wording,
    strip_hanzi,
    term_fix_active,
)
from core.llm.lang_guard import (
    hanzi_count,
    KOREAN_RETRY_NUDGE,
    needs_korean_retry,
    strip_english_meta_sections,
)
from core.llm.agent_llm import (
    get_coding_groq_llm,
    get_executor_llm,
    get_planner_llm,
    get_planner_plan_llm,
    get_rag_query_rewrite_llm,
    get_router_llm,
    normalize_ai_message_content,
    get_rag_answer_llm,
)
from core.collapse_llm_repetition import sanitize_llm_news_like_blob
from core.llm.conclusion_rewrite import brief_findings, mark_combo_claims, rewrite_conclusion
from core.llm.concl_ground import (
    NO_REC_BASIS,
    cite_conclusion,
    concl_ground_active,
    drop_ungrounded,
    ensure_number,
    ground_model_kw,
    replace_concl_keep_ext,
    restore_cited_conclusion,
    split_ext,
)
from core.llm.item_rewrite import rewrite_items
from core.llm.metric_check import drop_bare_scores, metric_check_active, metric_check_mode
from core.llm.slot_fill import (
    dedupe_repeated_heads,
    concl_body_check_active,
    drop_n_active,
    drop_n_cited,
    drop_offbody_conclusion,
    fill_missing_slots,
    missing_ids,
    slot_fill_active,
)
from core.llm.conclusion_swap import swap_conclusion
from core.llm.relevance_filter import filter_relevant
from core.llm.query_reform import fill_slots
from core.llm.question_conditions import count_notice, filter_by_year, year_condition
from core.llm.body_numbers import check_body_numbers
from core.llm.answer_fix import (align_conclusion_numbers, clean_internal_refs, drop_contradicted_no_doc, mark_related_items,
                                  merge_same_paper_items, normalize_fullwidth_punct, renumber_body_items)
from core.rag.external_search import ExternalSearch, external_search_active, format_section, rec_query, record_candidates
from core.graph import rag_trace
from core.llm.presence_judge import (
    NO_DOC_HINT,
    PARTIAL_HINT,
    item_docs_note,
    judge_presence_shared_v2,
    judge_items,
    gate_types,
    judge_presence,
    judge_presence_shared,
    shared_prefix_active,
    should_judge,
)
from core.llm.citation_fix import fix_citations, number_context_papers
from core.llm.agent_prompts import (
    DIRECT_ANSWER_DAILY_CHAT_SYSTEM,
    DIRECT_ANSWER_PYTHON_EXAMPLE_SYSTEM,
    DIRECT_ANSWER_RAG_SYSTEM_BASE,
    RAG_OUTPUT_TEMPLATE_MULTI_STRICT,
    doc_slots_template,
    list_slots_template,
    EXECUTOR_INTENTIONAL_SYNTAX_BLOCK,
    EXECUTOR_SYSTEM_CODE_RUN,
    EXECUTOR_SYSTEM_FULL,
    EXECUTOR_USER_FOOTER_CODE_RUN,
    EXECUTOR_USER_FOOTER_FULL,
    PLANNER_DEBATE_CRITIC_SYSTEM,
    PLANNER_DEBATE_REVISE_SYSTEM,
    PLANNER_LEARNINGS_BLOCK,
    PLANNER_SYSTEM_BASE,
    PLANNER_URL_SUFFIX,
    direct_answer_daily_user,
    direct_answer_python_example_user,
    direct_answer_rag_user,
    executor_error_append,
    executor_rag_append,
    executor_tools_append,
    executor_user_prompt_code_run,
    executor_user_prompt_full,
    monitor_content_irrelevant_retry_human,
    monitor_error_analysis_human,
    monitor_irrelevance_check_human,
    planner_debate_critic_user,
    planner_debate_revise_user,
    planner_user_prompt,
    router_step3_system_prompt,
    router_step3_user_prompt,
    TAVILY_SUMMARY_SYSTEM_KO,
    tavily_summarize_human,
    use_existing_tool_prompt_form_fill,
    use_existing_tool_prompt_generic,
)
from core.graph.agent_router_rules import (
    _is_followup_vague_query,
    is_explicit_python_coding_request,
    is_factual_lookup,
    is_meta_bot_availability_query,
    is_trivial_unit_conversion_query,
    router_step2_build_features as _router_step2_build_features,
    skip_planner_debate_for_fast_path as _skip_planner_debate_for_fast_path,
    user_wants_intentional_exec_error as _user_wants_intentional_exec_error,
)
from core.execution.agent_sandbox import run_code_sandbox as _run_code_sandbox
from core.session.agent_session import (
    AgentSkillLibrary,
    _plan_cache,
    extract_chat_id_from_thread,
    get_paper_mode,
    get_search_intent_local,
    get_session,
    is_rag_allowed,
    load_learnings,
    remember_tool,
    router_step1_hard_rules,
    with_chat_lock,
)
from core.rag.agent_tool_rag import get_tool_rag_store
from core.graph.agent_types import AgentState
from apps.telegram_bot.agent_telegram import (
    notify_chat_error as _notify_chat_error,
    rag_structured_lines_to_html as _rag_structured_lines_to_html,
    safe_telegram_send as _safe_telegram_send,
    strip_thinking_tags as _strip_thinking_tags,
)
from core.llm.agent_vision import build_message_content as _build_message_content

_MINI_ROOT = Path(__file__).resolve().parent

_log = logging.getLogger(__name__)

_RAG_HIT_SEP = "\n\n---\n\n"

# LLM이 예전 템플릿의 괄호 안내를 그대로 출력한 경우 치환·로그 (검색 로직과 무관)
_RAG_PLACEHOLDER_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (r"\(논문 제목\)", "제목 정보 없음", "literal_(논문 제목)"),
    (r"\(여기에 논문 제목 작성\)", "제목 정보 없음", "literal_(여기에 논문 제목 작성)"),
    (r"\(여기에 발행일 작성[^)]*\)", "미상", "literal_(여기에 발행일…)"),
    (r"\(여기에 출처[^)]*\)", "미상", "literal_(여기에 출처…)"),
    (r"\(날짜\)", "미상", "literal_(날짜)"),
    (r"\(출처\)", "미상", "literal_(출처)"),
    (r"\[문서 근거 요약\]", "문서에 해당 정보 없음", "bracket_[문서 근거 요약]"),
    (r"\[참고 문서의 제목 또는: 제목 정보 없음\]", "제목 정보 없음", "bracket_title_hint"),
)


def _sanitize_rag_answer_placeholders(text: str) -> str:
    """RAG 답변에 남은 플레이스홀더를 치환하고, 조치 사유를 로그로 남김."""
    if not (text or "").strip():
        return text
    out = text
    notes: list[str] = []
    for pat, repl, tag in _RAG_PLACEHOLDER_PATTERNS:
        if re.search(pat, out):
            out = re.sub(pat, repl, out)
            notes.append(tag)
    # 구 템플릿: 불릿 뒤 괄호만 있는 안내 문장 한 줄
    _bad_bullet = re.compile(
        r"^(\s*-\s*)\((?:기존의 어떤|어떤 아키텍처|성능이 얼마나|이 논문이)[^)]{8,220}\)\s*$",
        re.MULTILINE,
    )
    if _bad_bullet.search(out):
        out = _bad_bullet.sub(r"\1문서에 해당 정보 없음", out)
        notes.append("paren_instruction_bullet")
    if notes:
        msg = "[RAG output] placeholder_sanitized: " + ", ".join(dict.fromkeys(notes))
        _log.warning(msg)
        print(msg, flush=True)
    return out


def _prefer_single_hit_rag_context(user_request: str, *, wants_depth: bool) -> bool:
    """단일 문서 요약 의도일 때 Chroma 컨텍스트를 Top-1로 제한 (논문 짬뽕 완화)."""
    u = (user_request or "").strip()
    vague_markers = (
        "아무거나",
        "하나만",
        "한 편만",
        "한편만",
        "랜덤",
        "상관없",
        "아무 논문",
        "아무것이나",
        "뭐든",
        "아무나",
        "아무거나 하나",
        "하나 요약",
        "한 개만",
        "한개만",
        "편 하나",
    )
    if any(k in u for k in vague_markers):
        return True
    multi_markers = ("비교", "차이", "여러", "두 편", "두편", "세 편", "목록", "서베이", "survey",
                     "어느 쪽", "어느 게", "어느게", "어느 것", "중 어느", "중에 어느")
    if any(x in u for x in multi_markers):
        return False
    # 고유 이름이 둘 이상이면 두 논문을 함께 봐야 한다 — "A랑 B 중 더 좋은 건?" 의 "더" 가 깊이 키워드로 잡혀
    # 한 편만 남겼다 (cross_metric_1113 N02 · N05 · N07 · N13 · N15 · N17)
    from core.llm.relevance_filter import names as _q_names
    if len(_q_names(u)) >= 2 or re.search(r"\S(?:랑|이랑|하고|와|과)\s+\S+\s+중(?:에)?\s", u):  # "A랑 B 중 …"
        return False
    if wants_depth:
        return True
    # 짧은 요약·설명 요청을 Top-1 로 묶던 규칙은 지웠다 — 끝단 평가에서 RAG 경로 141문항 중 53문항이
    # 그 규칙으로 1편만 받아 정답을 놓쳤다 (docs/experiments/single_hit_1009). 막연한 요청
    # ("아무거나 하나") 과 심층 모드는 위에서 여전히 1편으로 묶는다.
    return False


def _rag_context_first_hit_only(rag_context: str, *, max_chars: int = 5500) -> str:
    """Chroma `_format_chroma_hits` 구분선 기준 가장 상위(관련도 1위) 블록만 잘라 LLM에 전달."""
    s = (rag_context or "").strip()
    if not s or s == "관련 문서 없음":
        return rag_context
    if _RAG_HIT_SEP not in s:
        return s[:max_chars] + ("...(이하 잘림)" if len(s) > max_chars else "")
    first = s.split(_RAG_HIT_SEP, 1)[0].strip()
    if len(first) > max_chars:
        first = first[:max_chars].rstrip() + "\n\n...(이하 잘림)"
    return first


def _first_paper_id_from_rag_block(block: str) -> str:
    """
    `_format_chroma_hits` 블록은 `[Distance:…]`, `[발행일:…]` 다음에 `[paper_id] 제목` 줄이 올 수 있다.
    블록 첫 줄만 보면 Distance로 오인하므로, `[태그] 제목` 형태에서 paper_id 줄만 고른다.
    """
    for line in (block or "").splitlines():
        line = line.strip()
        m = re.match(r"^\[([^\]]+)\]\s+(.+)", line)
        if not m:
            continue
        inner = m.group(1).strip()
        if inner.startswith("Distance") or inner.startswith("발행일"):
            continue
        return inner
    return ""


def _rag_context_same_paper_all_chunks(rag_context: str, *, max_chars: int = 8000) -> str:
    """첫 번째(최고 관련도) 논문의 paper_id와 동일한 모든 청크를 병합.

    wants_depth=True일 때 단일 청크 대신 같은 논문의 여러 청크를 합쳐서
    LLM이 방법론·결론·수치 등 더 풍부한 정보를 추출하도록 한다.
    """
    s = (rag_context or "").strip()
    if not s or s == "관련 문서 없음":
        return rag_context
    if _RAG_HIT_SEP not in s:
        return s[:max_chars] + ("...(이하 잘림)" if len(s) > max_chars else "")
    blocks = [b.strip() for b in s.split(_RAG_HIT_SEP) if b.strip()]
    if not blocks:
        return rag_context

    first_pid = _first_paper_id_from_rag_block(blocks[0])

    if not first_pid:
        merged = blocks[0][:max_chars]
        if len(blocks[0]) > max_chars:
            merged += "\n\n...(이하 잘림)"
        return merged

    same = [b for b in blocks if f"[{first_pid}]" in b]
    merged = _RAG_HIT_SEP.join(same)
    if len(merged) > max_chars:
        merged = merged[:max_chars].rstrip() + "\n\n...(이하 잘림)"
    return merged


def _rag_context_top_n_hits(rag_context: str, *, n: int = 5) -> str:
    """
    Chroma `_format_chroma_hits` 구분선 기준 상위 N개 블록만 잘라 LLM에 전달.
    (Chroma query 결과가 relevance 정렬 순서라는 전제)
    """
    s = (rag_context or "").strip()
    if not s or s == "관련 문서 없음":
        return rag_context
    if _RAG_HIT_SEP not in s:
        return s
    blocks = [b.strip() for b in s.split(_RAG_HIT_SEP) if b.strip()]
    blocks = blocks[:n]
    return _RAG_HIT_SEP.join(blocks)


# 이어지는 질문에만 대화 기록을 쓴다 (docs/experiments/history_gate_1019). 실제 사용에서 새 질문이 앞 대화의
# 답을 베끼고(직전 답 복사) 검색어가 앞 주제로 끌려갔다. 애매하면 이어지는 질문으로 본다(= 지금과 같음).
_FOLLOWUP_RE = re.compile(
    r"(^|[\s,.(])(그|이|저|위|앞|해당)\s*(거|것|게|건|걸|중|논문|연구|방법|내용|답|모델|기법|결과|부분|항목|얘기|이야기|에서|에|분야)"
    r"|(^|[\s,.(])(그거|그게|그건|그걸|그중|이거|이게|이건|저거|그러면|그럼)"
    r"|방금|아까|위에서|앞에서|앞서"
    r"|다른\s*(논문|연구|것|거|방법|예시|사례|건)"
    r"|(더|좀\s*더)\s*(자세히|쉽게|알려|설명|찾아|추천|보여|있어)"
    r"|(첫|두|세|네|다섯|마지막)\s*번째|\d+\s*번\s*(째|논문|연구|항목)?"
    r"|이어서|계속해|추가로"
)


def is_followup(user_request: str) -> bool:
    q = (user_request or "").strip()
    return len(re.sub(r"\s", "", q)) <= 8 or bool(_FOLLOWUP_RE.search(q))


def query_hist_turns() -> int:
    """검색어 재작성에 넣는 직전 대화 턴 수 (기본 2)."""
    try:
        return max(1, int(os.getenv("RAG_QUERY_HIST_TURNS", "2") or 2))
    except ValueError:
        return 2


def rag_history_allowed(user_request: str) -> bool:
    """논문 질문에서 대화 기록(검색어 재작성 · 답변 프롬프트)을 쓸지. 게이트가 꺼져 있으면 항상 쓴다."""
    if os.getenv("RAG_HISTORY_GATE", "0").strip() != "1":
        return True
    return is_followup(user_request)


# 이어지는 질문이 직전 답의 논문을 가리키면 새로 검색하지 않고 직전 컨텍스트를 다시 쓴다
# (RAG_FOLLOWUP_REUSE, docs/experiments/followup_reuse_1021). 새로 검색하면 직전 논문을 못 찾았다(0/10).
_NEW_PAPERS_RE = re.compile(r"다른\s*(논문|연구)|비슷한|최신|동향|추천|더\s*(찾아|있어)")
_ORDINAL_RE = re.compile(r"(첫|두|세|네|다섯)\s*번째|(\d+)\s*번")
_ORDINALS = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_REUSE_MAX_CHARS = 25  # 공백 뺀 길이
_CITE_RE = re.compile(r"\[\s*(\d{4}\.\d{4,5})(?:v\d+)?\s*\]")


def body_item_ids(answer: str) -> list[str | None]:
    """본론 항목마다 처음 인용한 논문 ID(판 없이). 인용이 없는 항목은 None — 번호가 밀리지 않게."""
    body = (answer or "").split("본론", 1)[-1].split("결론", 1)[0]
    items = re.split(r"\n\s*\d+\.\s", "\n" + body)[1:]
    return [(_CITE_RE.findall(it) or [None])[0] for it in items]


def followup_reuse_context(session, user_request: str) -> str:
    """직전 답의 컨텍스트(서수가 있으면 그 번째 항목 논문 블록만). 다시 쓰지 않으면 ""."""
    if os.getenv("RAG_FOLLOWUP_REUSE", "0").strip() != "1" or not getattr(session, "last_rag", None):
        return ""
    prev_q, ctx, item_ids = session.last_rag
    # 직전 턴이 그 RAG 답일 때만 — 잡담·도구 뒤의 "그거"가 오래된 논문을 끌어오지 않게
    if not session.recent_messages or session.recent_messages[-1][0] != f"User: {prev_q}":
        return ""
    # 지시어가 있어야 한다 — is_followup 의 "8자 이하" 규칙은 기록 게이트용(애매하면 기록)이라, 재사용에 쓰면
    # 논문 답 뒤의 "요즘 날씨 어때?" · "고마워" 도 직전 논문으로 답했다 (2026-10-23 실사용 job 128)
    if not _FOLLOWUP_RE.search(user_request) or _NEW_PAPERS_RE.search(user_request):
        return ""
    # 긴 질문은 자기 주제를 가진 새 질문이다 — "…뭐가 다른 거야?"(45자) 등 3개 오발동 (followup_reuse_1021 §5)
    if len(re.sub(r"\s", "", user_request)) > _REUSE_MAX_CHARS:
        return ""
    m = _ORDINAL_RE.search(user_request)
    if not m:
        return ctx
    n = _ORDINALS[m.group(1)] if m.group(1) else int(m.group(2))
    blocks = [b for b in ctx.split(_RAG_HIT_SEP) if b.strip()]
    pid = item_ids[n - 1] if 0 < n <= len(item_ids) else None
    hit = [b for b in blocks if pid and pid in b]
    if hit:
        return hit[0]
    return blocks[n - 1] if 0 < n <= len(blocks) else ctx


def list_mode_active(user_request: str, *, prefer_single_hit: bool = False) -> bool:
    """목록·동향 질문 모드 (RAG_LIST_MODE, docs/experiments/list_mode_1016) — list 게이트 질문만."""
    if os.getenv("RAG_LIST_MODE", "0").strip() != "1" or prefer_single_hit:
        return False
    return "list" in gate_types(user_request)


LIST_MODE_TOP_K = 10
LIST_MODE_ABS_CHARS = 500


def _compact_list_blocks(rag_context: str, *, abs_chars: int | None = None) -> str:
    """블록마다 머리(`[ID] 제목` 등) + 초록 앞 ``abs_chars`` 자만 남기고 본문 청크는 뺀다.

    목록 질문은 논문 수가 중요하고 답변 모델 n_ctx 가 4,096 토큰이라 블록을 짧게 한다.
    초록이 없는 블록은 본문 앞 ``abs_chars`` 자를 남긴다.
    """
    if abs_chars is None:  # docs/experiments/list_findings_v2_1026
        abs_chars = int(os.getenv("RAG_LIST_ABS_CHARS", str(LIST_MODE_ABS_CHARS)))
    s = (rag_context or "").strip()
    if not s or s == "관련 문서 없음":
        return rag_context
    out = []
    for b in [x.strip() for x in s.split(_RAG_HIT_SEP) if x.strip()]:
        if "[초록] " in b:
            head, rest = b.split("[초록] ", 1)
            abstract = rest.split("\n\n", 1)[0]
            # 앞 500자는 배경 문장뿐이라 제안 · 결과 · 대상 문장을 고른다 (RAG_LIST_FINDINGS, docs/experiments/list_findings_1023)
            if os.getenv("RAG_LIST_FINDINGS", "0").strip() == "1":
                abstract = brief_findings(abstract, abs_chars)
            out.append(f"{head}[초록] {abstract[:abs_chars]}".strip())
        else:
            lines = b.split("\n")
            k = next((i for i, l in enumerate(lines) if re.match(r"^\[\d{4}\.\d{4,5}", l)), -1)
            head = "\n".join(lines[: k + 1]) if k >= 0 else ""
            body = "\n".join(lines[k + 1 :]) if k >= 0 else b
            out.append(f"{head}\n{body[:abs_chars]}".strip())
    return _RAG_HIT_SEP.join(out)


_PID_IN_BLOCK = re.compile(r"\b(\d{4}\.\d{4,5})(?:v\d+)?\b")


def _extract_comparison_targets(user_request: str) -> list[str]:
    """비교 질문의 두 대상을 영어 검색어 두 줄로 뽑는다 (docs/experiments/compare_split_1015).

    실패하거나 형식이 맞지 않으면 빈 목록 — 호출 쪽은 기존 검색만 쓴다.
    """
    prompt = f"""The user asks to compare two research methods, models, or papers.
Return the two things being compared as two short English search queries for academic retrieval.
Write both queries in English: translate Korean words into English, and keep Latin-script names exactly as written. Never add names that are not in the question.
If a side has no name, describe it in 4-8 English words using only the question's content.
Return exactly two lines and nothing else:
A: <query>
B: <query>

User question:
{user_request}
"""
    # repeat_penalty 1.18 이면 A · B 를 한 줄에 붙여 45% 가 형식 실패 → Gemini 폴백이 429 로 수백 초 멈췄다.
    # 로컬만 쓰고(1.0), 실패하면 기존 검색만 (docs/experiments/cmp_targets_1114)
    try:
        raw = (normalize_ai_message_content(
            get_rag_query_rewrite_llm(repeat_penalty=1.0).invoke([HumanMessage(content=prompt)])) or "").strip()
    except Exception:
        return []
    raw = re.sub(r"\s+(B\s*[:：])", r"\n\1", raw)  # "A: … B: …" 한 줄도 읽는다
    got = re.findall(r"^\s*[AB]\s*[:：]\s*(.+?)\s*$", raw, re.M)
    got = [re.sub(r"[^A-Za-z0-9 .,+\-_/()]", " ", g).strip() for g in got][:2]
    got = [re.sub(r"\s+", " ", g) for g in got if len(g) >= 3]
    return got if len(got) == 2 else []


def query_merge_active() -> bool:
    return os.getenv("RAG_QUERY_MERGE", "0").strip() == "1"


def query_merge_head() -> int:
    """원래 검색 상위 몇 편을 앞에 고정할지 (RAG_QUERY_MERGE_HEAD). 0 이면 순수 RRF — 12-01 측정에서 새 논문이
    상위 5 자리를 밀어 golden 누락 4→8 이라, 5 면 새 논문은 원래 상위 5 뒤에만 붙는다."""
    try:
        return max(0, int(os.getenv("RAG_QUERY_MERGE_HEAD", "0")))
    except ValueError:
        return 0


def _rrf_merge_blocks(primary: str, extra: str, *, cap: int = 20, k: int = 60, head: int = 0) -> tuple[str, list[str]]:
    """원래 검색 블록과 표준 용어 검색 블록을 순위 융합(RRF)으로 합친다 (RAG_QUERY_MERGE, 12-01 P3).

    점수가 같으면 원래 검색이 앞. 두 검색이 다 찾은 논문이 올라간다. ``head`` 편은 원래 순서대로 맨 앞에 고정.
    ``(합친 컨텍스트, 새로 들어온 논문 ID)``.
    """
    def blocks(ctx: str) -> list[str]:
        ctx = (ctx or "").strip()
        if not ctx or ctx.startswith(("관련 문서 없음", "검색 오류")):
            return []
        return [b.strip() for b in ctx.split(_RAG_HIT_SEP) if b.strip()]

    def key(b: str) -> str:
        m = _PID_IN_BLOCK.search(b)
        return m.group(1) if m else b[:80]

    score: dict[str, float] = {}
    first: dict[str, tuple[int, int, str]] = {}
    for src, bl in ((0, blocks(primary)), (1, blocks(extra))):
        for r, b in enumerate(bl):
            kk = key(b)
            if (src, kk) in first:
                continue
            first[(src, kk)] = (src, r, b)
            score[kk] = score.get(kk, 0.0) + 1.0 / (k + r + 1)
    best: dict[str, tuple[int, int, str]] = {}
    for (src, kk), v in first.items():
        if kk not in best or v[:2] < best[kk][:2]:
            best[kk] = v
    fixed = list(dict.fromkeys(key(b) for b in blocks(primary)))[:head]
    order = (fixed + [kk for kk in sorted(score, key=lambda kk: (-score[kk], best[kk][0], best[kk][1])) if kk not in fixed])[:cap]
    orig = {key(b) for b in blocks(primary)}
    if not order:
        return primary, []
    return _RAG_HIT_SEP.join(best[kk][2] for kk in order), [kk for kk in order if kk not in orig]


def query_fill_active() -> bool:
    return os.getenv("RAG_QUERY_MERGE_FILL", "0").strip() == "1"


def _fill_empty_slots(question: str, rag_query: str, pool: str, kept: str, search, model: str,
                      session_ctx: str = "", want: int = 5) -> tuple[str, dict]:
    """빈자리 채우기 (RAG_QUERY_MERGE_FILL, 12-01 P3 3차). 원래 15편 → 9B 거르기 결과가 ``want`` 편 미만일 때만
    표준 용어 검색어(+ESG 별칭)로 다시 찾아, 원래 15편에 없던 새 후보만 따로 거르고 27B 로 판정해 D · P 를 빈자리 수만큼 뒤에 붙인다.
    합치기 1 · 2차는 5편이 찬 문항에서 원래 논문을 밀어냈다(golden 4→8 · 7) — 찬 문항은 아무것도 안 바꾼다."""
    from core.llm.citation_fix import number_context_papers
    from core.llm.doc_judge import judge_docs
    from core.llm.relevance_filter import filter_relevant

    def blocks(ctx: str) -> list[str]:
        ctx = (ctx or "").strip()
        if not ctx or ctx.startswith(("관련 문서 없음", "검색 오류")):
            return []
        return [b.strip() for b in ctx.split(_RAG_HIT_SEP) if b.strip()]

    def key(b: str) -> str:
        m = _PID_IN_BLOCK.search(b)
        return m.group(1) if m else b[:80]

    have = blocks(kept)
    info: dict = {"n": len(have)}
    if len(have) >= want:
        return kept, info
    std_q = expand_esg_aliases(question, _extract_english_rag_query_base(question, session_ctx, std=True))
    info["query"] = std_q
    if not std_q or std_q == rag_query:
        return kept, info
    seen = {key(b) for b in blocks(pool)} | {key(b) for b in have}
    new = [b for b in blocks(search(std_q)) if key(b) not in seen]
    info["new"] = [key(b) for b in new]
    if not new:
        return kept, info
    ctx, st = filter_relevant(question, _RAG_HIT_SEP.join(new), model)
    info["filter"] = st
    cand = [] if st == "없음" else blocks(ctx)
    if not cand:
        return kept, info
    numbered, ids = number_context_papers(_RAG_HIT_SEP.join(cand))
    labels = judge_docs(question, numbered)
    info["labels"] = {ids.get(n, str(n)): v for n, v in (labels or {}).items()}
    if not labels:
        return kept, info
    add = [cand[n - 1] for n in sorted(labels) if labels[n] in ("D", "P") and 1 <= n <= len(cand)][:want - len(have)]
    info["added"] = [key(b) for b in add]
    return (_RAG_HIT_SEP.join(have + add) if add else kept), info


def _judge_without_fill(judge, question: str, rag_context: str, doc_ids: dict[int, str], fill: dict | None):
    """빈자리 채우기로 붙은 문서를 빼고 판정한다 — 판정 입력을 채우기 끈 때와 같게(12-02 W02: 붙은 3편과 함께 보면
    27B 가 원래 DD 를 PPPPP 로 내림). 붙은 문서 라벨은 채우기 단계의 판정을 쓴다.
    ``judge(question, ctx)`` 는 라벨 dict 또는 ``(라벨, 조건)`` 을 돌려준다. 붙은 문서가 없으면 그대로 부른다."""
    from core.llm.citation_fix import _bare

    added = {_bare(p) for p in (fill or {}).get("added") or []}
    if not added:
        return judge(question, rag_context)
    blocks = [b for b in rag_context.split(_RAG_HIT_SEP) if b.strip()]
    keep = [(n, b) for n, b in enumerate(blocks, 1) if _bare(doc_ids.get(n, "")) not in added]
    sub = _RAG_HIT_SEP.join(re.sub(r"^\s*\[문서 \d+\]", f"[문서 {k}]", b, count=1) for k, (_, b) in enumerate(keep, 1))
    got = judge(question, sub)
    labels, rest = (got[0], got[1:]) if isinstance(got, tuple) else (got, None)
    if labels is None:
        return got
    full = {keep[k - 1][0]: v for k, v in labels.items() if 1 <= k <= len(keep)}
    fl = {_bare(p): v for p, v in ((fill or {}).get("labels") or {}).items()}
    for n, pid in doc_ids.items():
        if _bare(pid) in added and _bare(pid) in fl:
            full[n] = fl[_bare(pid)]
    return (full, *rest) if rest is not None else full


def _merge_rag_blocks(primary: str, extras: list[str], *, per_extra: int = 2) -> str:
    """각 대상 검색 상위 ``per_extra`` 블록을 앞에, 원래 검색 블록을 뒤에 — 같은 논문은 한 번만."""
    seen: set[str] = set()
    out: list[str] = []

    def add(block: str) -> None:
        m = _PID_IN_BLOCK.search(block)
        key = m.group(1) if m else block[:80]
        if key in seen:
            return
        seen.add(key)
        out.append(block)

    for ex in extras:
        ex = (ex or "").strip()
        if not ex or ex.startswith(("관련 문서 없음", "검색 오류")):
            continue
        for b in [x.strip() for x in ex.split(_RAG_HIT_SEP) if x.strip()][:per_extra]:
            add(b)
    for b in [x.strip() for x in (primary or "").split(_RAG_HIT_SEP) if x.strip()]:
        add(b)
    return _RAG_HIT_SEP.join(out) if out else primary


# 여러 주제를 한 번에 묻는 질문은 주제마다 검색해 번갈아 앞에 놓는다 (RAG_TOPIC_SPLIT, docs/experiments/topic_split_1103).
# 한 줄 검색어(12단어)가 셋째 주제를 빠뜨렸다(실사용 job 140). 번호 항목은 지시문일 수도 있어 주제인지는 LLM 이 가린다.
_ENUM_ITEM_RE = re.compile(r"(?:^|[\s:：])\(?([1-9])[.)](?!\d)|([①-⑨])")
_QUOTED_ITEM_RE = re.compile(r"['‘\"“]([^'’\"”\n]{2,80})['’\"”]")
# 쉼표 목록 뒤가 "… 관련 논문" · "…을 다룬 연구" 처럼 일반 꼬리일 때만 주제 목록이다 — "…를 합친 RAG 연구" · "…에서도 통하는지 비교한 연구" 는 한 주제
_LIST_TAIL_RE = re.compile(r"^[^,]{0,40}?(?:관련|다룬|다루는|쪽|대한|관한|분야|각각)|^\s*\S+(?:\s\S+)?(?<!한)\s*(?:논문|연구)")
# 마지막 항목 뒤에 붙은 요청 — "메타 학습에 대한 논문을 알려줘" · "임베딩 압축 쪽으로 찾아줘"
_ITEM_TAIL_CUT_RE = re.compile(r"(?:을|를|의|에)?\s*(?:관련|다룬|다루는|쪽으로|쪽|에?\s*대한|에?\s*관한|분야|각각|논문|연구).*$")
# 지시문("표로 정리해줘") · 조건("서베이 제외" · "2024년 이후" · "다섯 편")은 주제 항목이 아니다
_ITEM_REQUEST_RE = re.compile(r"(?:주세요|줘|[아어여빼하]라|시오|세요|할 것|합니다)[.!?\s]*$|\?\s*$|논문(?:별|마다)|정리해|순으로|제외|이후|이전|\d+\s*편|[두세네]\s*편|다섯\s*편")
_SUBTOPIC_NOTE_RE = re.compile(r"^\W*(?:note|no separate|shared context|there is only)\b|[:：]\s*$", re.I)
# "RAG를" 처럼 조사가 붙고, 줄에는 소문자로 나온다 — \b 는 한글 앞에서 안 끊긴다. "storage" · "FRAGMENT" 는 아니다
_RAG_WORD_RE = re.compile(r"(?<![A-Z])RAG(?![a-z])|(?<![A-Za-z])rag(?![A-Za-z])|검색\s*증강|[Rr]etrieval[- ][Aa]ugmented(?:\s[Gg]eneration)?")
TOPIC_SPLIT_MAX = 4
TOPIC_SPLIT_PER_TOPIC = 3
TOPIC_ITEMS_MAX = 6


def _enum_items(user_request: str) -> list[int]:
    return [int(a) if a else ord(b) - ord("①") + 1 for a, b in _ENUM_ITEM_RE.findall(user_request or "")]


def topic_split_candidate(user_request: str) -> bool:
    """번호 항목이 1 · 2 순서로 있거나 한 줄에 항목 셋 이상을 쉼표로 적었으면(영어 키워드 · 따옴표 · 일반 꼬리) 하위 주제를 뽑아 본다."""
    q = user_request or ""
    nums = _enum_items(q)
    if 1 in nums and 2 in nums[nums.index(1) + 1:]:
        return True
    # 괄호 안 쉼표는 예시다 — "디코딩 전략(greedy, beam, sampling)"
    q = re.sub(r"\([^()]*\)|（[^（）]*）", "", q)
    for line in q.split("\n"):
        if line.count(",") + line.count("、") < 2:
            continue
        if not re.search(r"[가-힣]", line) or len(_QUOTED_ITEM_RE.findall(line)) >= 3:
            return True
        if _LIST_TAIL_RE.search(re.split(r"[,、]", line)[-1]):
            return True
    return False


def _explicit_subtopics(user_request: str) -> list[str]:
    """질문이 직접 적은 항목 — 영어 키워드 줄 · 따옴표 키워드 · 번호 항목(지시문 아닌 것). 없으면 빈 목록(LLM 이 뽑는다)."""
    q = user_request or ""
    for line in q.split("\n"):
        items = [x.strip() for x in line.split(",") if x.strip()]
        if len(items) >= 3 and not re.search(r"[가-힣?]", line) and all(len(x.split()) <= 8 for x in items):
            return items
        quoted = _QUOTED_ITEM_RE.findall(line)
        if len(quoted) >= 3:
            return quoted
    hits = list(_ENUM_ITEM_RE.finditer(q))
    runs: list[list[str]] = []
    for k, m in enumerate(hits):
        num = int(m.group(1)) if m.group(1) else ord(m.group(2)) - ord("①") + 1
        end = hits[k + 1].start() if k + 1 < len(hits) else len(q)
        item = re.split(r"\s+[—–-]+\s+", q[m.end():end].split("\n")[0])[0].strip()
        if num == 1:
            runs.append([item])
        elif runs and num == len(runs[-1]) + 1:
            runs[-1].append(item)
    for run in runs:
        run[-1] = _ITEM_TAIL_CUT_RE.sub("", run[-1]).strip() or run[-1]
        # 지시문이 하나라도 끼면 항목을 믿지 않는다 — "1) 배경 2) 방법 3) 결과 순으로 정리해줘"
        if len(run) >= 2 and all(x and not _ITEM_REQUEST_RE.search(x) for x in run):
            return run
    return []


def topic_answer_items(user_request: str) -> list[str]:
    """답 틀에 쓸 질문의 항목(LLM 없음). 직접 적은 항목, 아니면 일반 꼬리 쉼표 목록. 후보가 아니거나 못 읽으면 빈 목록 — 지금 경로로 답한다."""
    q = user_request or ""
    if not topic_split_candidate(q):
        return []
    items = _explicit_subtopics(q)
    if items:
        return items[:TOPIC_ITEMS_MAX]
    for line in q.split("\n"):
        parts = [x.strip() for x in re.split(r"[,、]\s*(?![^()（）]*[)）])", line) if x.strip()]
        if len(parts) >= 3 and _LIST_TAIL_RE.search(parts[-1]):
            parts[-1] = _ITEM_TAIL_CUT_RE.sub("", parts[-1]).strip() or parts[-1]
            return parts[:TOPIC_ITEMS_MAX]
    return []


def _extract_subtopics(user_request: str) -> list[str]:
    """하위 주제마다 영어 검색어 한 줄. 주제가 하나뿐이거나 실패하면 빈 목록 — 호출 쪽은 기존 검색만 쓴다."""
    explicit = _explicit_subtopics(user_request)
    if explicit:
        return _clean_subtopics(explicit, user_request, min_words=1)
    prompt = f"""The user asks for research papers. List the separate research sub-topics the question asks papers for.
- Numbered items, quoted keywords, or "A, B, C" that name different techniques or problems are separate sub-topics, one line each.
- Instructions about the answer (number of papers, summary style, format, excluding surveys, research gaps) are not sub-topics.
- One method that combines several parts, one comparison, or one survey of a subject is a single sub-topic: write one line.
Each line has 3-6 English keywords naming only that sub-topic (translate Korean). No sentences, no extra techniques.
If the sub-topics share a subject stated in the question, repeat it in each line.
At most {TOPIC_SPLIT_MAX} lines, nothing else:
1: <keywords>
2: <keywords>

User question:
{user_request}
"""
    try:
        raw = (normalize_ai_message_content(get_rag_query_rewrite_llm(num_predict=320).invoke([HumanMessage(content=prompt)])) or "").strip()
    except Exception:
        return []
    return _parse_subtopics(raw, user_request)


def _parse_subtopics(raw: str, user_request: str) -> list[str]:
    # 9B 가 번호 없이 줄만 쓰기도 한다 — 번호 줄만 읽어 맞게 나눈 질문을 '한 주제'로 버렸다(topic_split2_1104)
    lines = [re.sub(r"^\s*(?:\d\s*[:：.)]|[-*•])\s*", "", l).strip() for l in raw.splitlines()]
    lines = [l for l in lines if not _SUBTOPIC_NOTE_RE.search(l)]
    # 빈 줄 뒤에 같은 목록을 번호 붙여 한 번 더 쓴다(HT17 · HT22) — 줄이 둘 이상인 첫 덩어리만
    head = list(itertools.takewhile(bool, lines))
    return _clean_subtopics(head if len(head) >= 2 else [l for l in lines if l], user_request, min_words=2)


def _subtopic_keywords(item: str, user_request: str) -> str:
    """한국어 항목 → 영어 키워드. 맥락이 없으면 '가지치기(pruning)' 가 정원 가지치기가 되고(HT11), 맥락에 다른 항목이 들어가면 그것까지 옮긴다(HT09)
    — 번호 항목 앞 글만 준다. 쉼표 목록은 항목이 맥락에 섞이니 맥락 없이."""
    first = _ENUM_ITEM_RE.search(user_request or "")
    context = (user_request[:first.start()].strip()[:120] if first else "") or "(none)"
    prompt = f"""Write 3-6 English search keywords for this research topic. Use the context only to interpret the topic. One line, no explanations.

Context: {context}
Topic: {item}
Keywords:"""
    try:
        return (normalize_ai_message_content(get_rag_query_rewrite_llm().invoke([HumanMessage(content=prompt)])) or "").strip().split("\n")[0]
    except Exception:
        return ""


def _clean_subtopics(lines: list[str], user_request: str, min_words: int) -> list[str]:
    has_rag = bool(_RAG_WORD_RE.search(user_request or ""))
    got: dict[str, str] = {}
    for line in lines:
        if len(got) >= TOPIC_SPLIT_MAX:
            break
        # 번호 항목 · 9B 가 한국어로 적은 줄(job 140) — 영어 키워드로 바꾼다
        if re.search(r"[가-힣]", line):
            line = _subtopic_keywords(line, user_request)
        # 질문에 없는 RAG 는 프롬프트에서 새어 든 것이다(HT11 · HT25 — 경량화 질문 검색어에 RAG)
        if not has_rag:
            line = _RAG_WORD_RE.sub(" ", line)
        # 9B 가 질문에 없는 세부 기법을 덧붙여 길게 쓴다(dev v1) — 앞 10단어만
        q = " ".join(re.sub(r"[^A-Za-z0-9 .,+\-_/()]", " ", line).split()[:10])
        q = re.sub(r"(?:\s*,)+", ",", q).strip(" ,.-")
        if len(re.findall(r"[A-Za-z]{2,}", q)) < min_words:
            continue
        # 질문의 RAG 맥락을 줄마다 지키라 해도 9B 가 빼 RAG 와 무관한 청크 논문이 걸렸다(dev D_77) — 없으면 붙인다
        if has_rag and not _RAG_WORD_RE.search(q):
            q = f"{q} RAG"
        got.setdefault(re.sub(r"[^a-z0-9]", "", q.lower()), q)  # 9B 가 같은 목록을 번호 붙여 한 번 더 쓴다(HT17)
    return list(got.values()) if len(got) >= 2 else []


def _interleave_topic_blocks(primary: str, per_topic: list[str]) -> str:
    """주제별 검색 상위 블록을 번갈아(1주제 1위, 2주제 1위, …, 1주제 2위 …) 앞에, 원래 검색 블록을 뒤에 —
    같은 논문은 한 번만. 이후 목록 모드 상위 10 자르기가 주제를 고루 남긴다."""
    bad = ("관련 문서 없음", "검색 오류")
    rows = [[b.strip() for b in r.split(_RAG_HIT_SEP) if b.strip()][:TOPIC_SPLIT_PER_TOPIC]
            for r in per_topic if (r or "").strip() and not r.strip().startswith(bad)]
    order = [b for rank in itertools.zip_longest(*rows) for b in rank if b]
    if not order:
        return primary
    base = "" if (primary or "").strip().startswith(bad) else primary
    return _merge_rag_blocks(base, [_RAG_HIT_SEP.join(order)], per_extra=len(order))


def _da_trace(step: str, detail: str = "") -> None:
    """DirectAnswer 세그폴트 위치 추적: logger.debug + print(bot.log에 항상 남김)."""
    line = f"DirectAnswer TRACE | {step}"
    if detail:
        line = f"{line} | {detail}"
    _log.debug("%s", line)
    print(f"[DEBUG] {line}", flush=True)


def _llm_invoke_trace(step: str, detail: str = "") -> None:
    line = f"invoke_llm_fallback TRACE | {step}"
    if detail:
        line = f"{line} | {detail}"
    _log.debug("%s", line)
    print(f"[DEBUG] {line}", flush=True)


def _llm_model_label(llm) -> str:
    return str(getattr(llm, "model", None) or getattr(llm, "model_name", None) or type(llm).__name__)


def _extract_english_rag_query(user_request: str, session_context: str = "") -> str:
    return _extract_english_rag_query_base(user_request, session_context)


def _extract_english_rag_query_base(user_request: str, session_context: str = "", std: bool | None = None) -> str:
    """
    Chroma 검색 직전: 질문을 3~5개 영어 핵심 키워드로 압축.
    LLM 출력이 비정상이면 원문을 그대로 반환(안전 폴백).
    """
    req = (user_request or "").strip()
    if not req:
        return req
    # "RAG" 가 프롬프트에 있으면 질문에 없어도 검색어에 rag retrieval 이 붙는다 — 빼 봤지만 기각 (docs/experiments/query_norag_1027)
    if std is None:  # 12-01 P3: 일상어 → 분야 표준 학술 용어 + 동의어. 합치기(RAG_QUERY_MERGE)는 std=True 로 따로 부른다
        std = os.getenv("RAG_QUERY_STD_TERMS", "0").strip() == "1"
    std_rule = ("Use the standard technical terms researchers put in paper titles for this problem "
                "(e.g. 'taxonomy expansion' rather than 'adding a concept to an ontology'), and add 1-2 common synonyms.\n") if std else ""
    prompt = f"""Extract 3-5 core English search keywords for academic RAG retrieval.
{std_rule}Return ONLY one comma-separated line in English.
No Korean, no explanations, no numbering.

User question:
{req}

Recent context:
{session_context[:500] if session_context else "(none)"}
"""
    raw = ""
    for llm_getter in (get_rag_query_rewrite_llm, get_executor_llm):
        try:
            resp = llm_getter().invoke([HumanMessage(content=prompt)])
            raw = (normalize_ai_message_content(resp) or "").strip()
            if raw:
                break
        except Exception:
            continue
    if not raw:
        return req
    cleaned = re.sub(r"[^A-Za-z0-9,\-\s]", " ", raw)
    tokens = re.split(r"[,/\n]+", cleaned)
    out: list[str] = []
    for t in tokens:
        k = re.sub(r"\s+", " ", t).strip().lower()
        if not k:
            continue
        if len(k) < 3:
            continue
        if len(k.split()) > 5:
            continue
        if k not in out:
            out.append(k)
        if len(out) >= (7 if std else 5):
            break
    if len(out) < 3:
        # 로컬 모델은 쉼표 없이 공백으로만 이어 쓰는 경우가 많다 (2026-10-08 재현 6/6). 그 한 덩어리는
        # 위에서 '5단어 초과'로 버려져 한국어 원문으로 떨어지고, 영어 전용 임베딩·BM25 검색이 정답을
        # 놓쳤다. 영어 단어가 충분하면 그 줄을 그대로 검색어로 쓴다.
        words = re.sub(r"[,/\n]+", " ", cleaned).split()
        if len(words) >= 3:
            return " ".join(words[:_RAG_QUERY_MAX_WORDS]).lower()
        return req
    return ", ".join(out[:7 if std else 5])


_RAG_QUERY_MAX_WORDS = 12


def _paper_knowledge_heuristic(user_request: str, req_lower: str) -> bool:
    """논문 모드에서 일상(A)으로 오분류되기 쉬운 지식·설명형 질문."""
    r = user_request or ""
    markers = (
        "요약",
        "설명",
        "정리",
        "비교",
        "차이",
        "정의",
        "무엇",
        "뭐야",
        "란 ",
        "이란",
        "what is",
        "how does",
    )
    if any(m in r for m in markers):
        code_hits = ("파이썬", "python", "코드", "실행", "크롤", "스크립트", "api 호출")
        if not any(c in req_lower for c in code_hits):
            return True
    return False


def _apply_paper_mode_router_bias(chat_id: str, user_request: str, result: dict) -> dict:
    """
    /paper ON: 라우터를 대체하지 않고 RAG(B)·문서(D) 선호 bias.
    명백한 코드/실행 요청은 C(planner) 허용.
    """
    if not get_paper_mode(chat_id):
        return result
    req_lower = (user_request or "").lower().strip()
    if is_trivial_unit_conversion_query(user_request, req_lower):
        return result
    if is_meta_bot_availability_query(user_request, req_lower):
        return result
    if is_explicit_python_coding_request(user_request, req_lower):
        if result.get("route_type") == "direct_answer" and result.get("router_choice") == "A":
            return {"route_type": "planner", "router_choice": "C"}
        return result
    if result.get("route_type") == "direct_answer" and result.get("router_choice") == "A":
        if is_factual_lookup(user_request) or _paper_knowledge_heuristic(user_request, req_lower):
            return {"route_type": "direct_answer", "router_choice": "B"}
    return result


def _revert_academic_misroute(user_request: str, req_lower: str, result: dict) -> dict:
    """3단계 LLM 이 학술 질문을 잡담(A)·계획(C)으로 보낸 경우 RAG(B)로 되돌린다.

    끝단 평가에서 학술 질문 6개가 이렇게 샜다 (docs/experiments/topic_gate_llm_1010). 판정은 비용 0 인
    어휘 게이트만 쓴다 — 잡담·계획 오탐 0/61. 명시적 코딩 요청은 계획 경로를 그대로 둔다.
    분야 용어 없이 DB 논문 이름만 있는 비교 질문("A랑 B 성능 비교해줘")도 계획(C)으로 샜다
    (cross_metric_1113 5/20) → DB 논문 이름(RAG_NAME_LOOKUP)도 학술 근거로 본다.
    도구 이름 없는 기존 도구(B)도 되돌린다 — W06 이 라우터 검색에 끼어든 'regression' 동음이의 논문 탓에
    도구로 샜다(11-24~, 5차 피드백 evidence_5th).
    어휘 규칙만 보면 "KPI 숫자 검증 방법" · "표 뽑는 도구 추천" 같은 실무형 학술 질문이 계획(C)으로 샜다
    (6차 H13 · H17) → 운영 진입점과 같은 LLM 판정까지 본다. 이 경로(3단계가 A · C · 이름 없는 B)에서만 부른다.
    """
    from core.rag.topic_gate import is_academic_query_full

    if not (
        (result.get("route_type") == "direct_answer" and result.get("router_choice") == "A")
        or result.get("route_type") == "planner"
        or (result.get("route_type") == "use_existing_tool" and not result.get("used_tool_name"))
    ):
        return result
    if is_explicit_python_coding_request(user_request, req_lower):
        return result
    # "아까 만든 arXiv 도구 실행해줘" 처럼 도구를 직접 부르는 학술 질문은 도구 경로를 그대로 둔다
    if result.get("route_type") == "use_existing_tool" and re.search(r"도구|툴|\btool\b", req_lower):
        return result
    if not is_academic_query_full(user_request):
        return result
    print("[DEBUG] Router: 학술 질문 오분류 되돌림 → RAG(B)", flush=True)
    return {"route_type": "direct_answer", "router_choice": "B"}


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = (item or "").strip()
        if not key:
            continue
        norm = re.sub(r"\s+", " ", key).lower()
        if norm in seen:
            continue
        seen.add(norm)
        out.append(key)
    return out


def _extract_bullets(text: str) -> list[str]:
    lines = []
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        s = re.sub(r"^[-*]\s*", "", s)
        s = re.sub(r"^\d+[.)]\s*", "", s)
        if len(s) >= 6:
            lines.append(s)
    return _dedupe_preserve_order(lines)


def _enforce_rag_structure_markdown(answer: str) -> str:
    """
    RAG 답변의 최소 구조를 강제.
    - 3개 섹션(핵심 주제/주요 방법론/결론 및 의의) 보장
    - 중복 문장 억제
    """
    text = (answer or "").strip()
    if not text:
        return (
            "1. 핵심 주제\n- 문서에서 핵심 주제를 확인할 수 없습니다.\n\n"
            "2. 주요 방법론\n- 문서에서 방법론을 확인할 수 없습니다.\n\n"
            "3. 결론 및 의의\n- 문서에서 결론/의의를 확인할 수 없습니다."
        )

    bullets = _extract_bullets(text)
    if not bullets:
        # bullet이 전혀 없는 장문이면 문장 단위로 분해
        parts = re.split(r"(?<=[.!?다요])\s+", re.sub(r"\s+", " ", text))
        bullets = _dedupe_preserve_order([p.strip() for p in parts if len(p.strip()) >= 8])
    if not bullets:
        bullets = [text[:180]]

    b = _dedupe_preserve_order(bullets)
    topic: list[str] = []
    method: list[str] = []
    concl: list[str] = []
    i = 0
    while i < len(b) and len(topic) < 2:
        topic.append(b[i])
        i += 1
    while i < len(b) and len(method) < 2:
        method.append(b[i])
        i += 1
    while i < len(b) and len(concl) < 2:
        concl.append(b[i])
        i += 1

    topic = topic or ["핵심 내용을 추출하지 못했습니다."]
    method = method or ["문서에서 방법론을 추가로 확인할 수 없습니다."]
    concl = concl or ["문서에서 결론·의의를 추가로 확인할 수 없습니다."]

    return (
        "1. 핵심 주제\n"
        + "\n".join(f"- {x}" for x in topic)
        + "\n\n2. 주요 방법론\n"
        + "\n".join(f"- {x}" for x in method)
        + "\n\n3. 결론 및 의의\n"
        + "\n".join(f"- {x}" for x in concl)
    )


def _markdown_struct_to_plain(md: str) -> str:
    """Markdown/HTML 실패 시 폴백: 줄바꿈·섹션 구분 유지."""
    plain = (md or "").replace("### ", "").replace("**", "")
    plain = re.sub(r"^\s*-\s*", "• ", plain, flags=re.M)
    # 연속 빈 줄 정리(과도한 공백만), 단일 \n은 유지
    plain = re.sub(r"\n{3,}", "\n\n", plain)
    return plain.strip()


def _is_execution_failure(result: str) -> bool:
    """
    실행 결과가 실패인지 판정. 문자열 부분 매칭 대신 명시적 실패 지표만 사용.
    """
    if not result or not isinstance(result, str):
        return False
    r = result.strip()
    if r.startswith("실행 오류") or r.startswith("도구 실행 오류") or r.startswith("도구 '"):
        return True
    if r == "승인되지 않음":
        return True
    if "실행할 기존 도구가 없습니다" in r:
        return True
    if "적합한 도구를 선택하지 못했습니다" in r or "적합한 기존 도구를 찾지 못했습니다" in r:
        return True
    if "검색 요청 오류" in r or "검색 처리 오류" in r:
        return True
    if r.startswith("Error:"):
        return True
    return False

def _router_step3_llm_classify(
    user_request: str,
    session_context: str,
    rag_context: str,
    tools_context: str,
    tools_list_str: str,
    chat_id: str,
) -> dict:
    """3단계: LLM 분류. 하드룰에 걸리지 않은 경우만 호출. Ollama 실패 시 Gemini 폴백."""
    system_prompt = router_step3_system_prompt(tools_list_str, TOOL_RAG_TOP_K)
    paper_hint = ""
    if get_paper_mode(chat_id):
        paper_hint = (
            "논문 모드(/paper)가 켜져 있음. 지식·문서 설명은 D(또는 B 기존 도구), "
            "명백한 파이썬 코드 실행·크롤링 등은 C. 순수 잡담만 A."
        )
    prompt = router_step3_user_prompt(
        user_request,
        session_context,
        tools_context,
        rag_context,
        TOOL_RAG_TOP_K,
        paper_mode_hint=paper_hint,
    )

    raw = "D"
    for llm_getter in (get_router_llm, get_executor_llm):
        try:
            resp = llm_getter().invoke([SystemMessage(content=system_prompt), HumanMessage(content=prompt)])
            raw = (resp.content or "D").strip().upper()
            break
        except Exception as e:
            print(f"[DEBUG] Router LLM 실패 ({llm_getter.__name__}), 다음 시도: {e}")
    if raw.startswith("A") or raw == "A":
        route, choice = "direct_answer", "A"
    elif raw.startswith("B") or raw == "B":
        route, choice = "use_existing_tool", "B"
    elif raw.startswith("D") or raw == "D":
        route, choice = "direct_answer", "B"
    else:
        route, choice = "planner", "C"
    return {"route_type": route, "router_choice": choice}


def _maybe_override_rag_route(chat_id: str, user_request: str, result: dict) -> dict:
    """
    RAG 경로(direct_answer B)인데 논문 모드 OFF + 논문 키워드 없음 → 오버라이드.
    사실 조회(X 알아?)면 Tavily, 아니면 일상(A)으로.
    단, 후속 질의(그거/더 자세히)는 이전 대화 맥락에서 논문을 참조하므로 오버라이드하지 않음.
    """
    if result.get("route_type") != "direct_answer" or result.get("router_choice") != "B":
        return result
    if is_rag_allowed(chat_id, user_request):
        return result
    if _is_followup_vague_query(user_request):
        print("[DEBUG] Router: 후속 질의 → RAG(B) 유지 (오버라이드 스킵)")
        return result
    # RAG 불가: 사실 조회면 Tavily, 아니면 일상
    if is_factual_lookup(user_request) and (AGENT_TOOLS_DIR / "tavily_search_tool.py").exists():
        print("[DEBUG] Router: RAG 불가 → Tavily로 오버라이드 (사실 조회)")
        return {"route_type": "use_existing_tool", "router_choice": "B", "used_tool_name": "tavily_search_tool"}
    print("[DEBUG] Router: RAG 불가 → 일상(A)으로 오버라이드")
    return {"route_type": "direct_answer", "router_choice": "A"}


def router_node(state: AgentState, *, config: RunnableConfig) -> dict:
    """Router: 1단계 하드룰 → 2단계 feature → 3단계 LLM 분류"""
    try:
        print("[DEBUG] Router: 진입")
        conf = config.get("configurable", {})
        chat_id = str(conf.get("chat_id", ""))
        is_scheduled = conf.get("is_scheduled", False)
        user_request = str(state.get("user_request") or "").strip()
        req_lower = user_request.lower().strip()
        print(f"[DEBUG] Router: user_request={user_request[:80]}...")
        if followup_reuse_context(get_session(chat_id), user_request):
            print("[DEBUG] Router: 직전 답 논문을 가리키는 이어지는 질문 → RAG(B)")
            return {"route_type": "direct_answer", "router_choice": "B"}

        # 1단계: 명백한 하드룰
        result = router_step1_hard_rules(user_request, req_lower, chat_id, is_scheduled=is_scheduled)
        if result:
            rule_name = result.get("route_type", "")
            choice = result.get("router_choice", "")
            print(f"[DEBUG] Router: 1단계 하드룰 → {rule_name} ({choice})")
            rag_trace.mark(chat_id, "router", step=1, route=f"{rule_name}/{choice}")
            if is_scheduled and rule_name in ("planner", "code_run"):
                result = {"route_type": "direct_answer", "router_choice": "B"}
                print("[DEBUG] Router: 스케줄 작업 → planner/code_run 차단, direct_answer로 우회")
            result = _maybe_override_rag_route(chat_id, user_request, result)
            return result

        # 2단계: feature dict (LLM 분류용 컨텍스트)
        features = _router_step2_build_features(user_request, req_lower)

        # 3단계: LLM 분류
        session = get_session(chat_id)
        session_context = session.get_recent_context(max_turns=2)
        rag = get_chroma_rag_tool()
        _rag_hist = session_context if rag_history_allowed(user_request) else ""
        rag_query = _extract_english_rag_query(user_request, session_context=_rag_hist)
        # 답변 노드가 이 컨텍스트에서 5칸을 쓴다 — 논문 단위면 5편을 가져온다 (RAG_PAPER_BLOCKS, docs/experiments/paper_blocks_1022)
        _rtk = 5 if os.getenv("RAG_PAPER_BLOCKS", "0").strip() == "1" else RAG_TOP_K
        rag_context = rag.search(rag_query, top_k=_rtk, session_context=_rag_hist)
        _trs = get_tool_rag_store()
        tools_context = _trs.format_topk_block(user_request, k=TOOL_RAG_TOP_K)
        tools_list_str = _trs.format_router_tools_tag(user_request, k=TOOL_RAG_TOP_K)

        result = _router_step3_llm_classify(
            user_request, session_context, rag_context, tools_context, tools_list_str, chat_id
        )
        result = _apply_paper_mode_router_bias(chat_id, user_request, result)
        result = _revert_academic_misroute(user_request, req_lower, result)
        print(f"[DEBUG] Router: 3단계 LLM 분류 → {result.get('route_type')} (features={features})")
        # 스케줄 작업: planner는 승인 대기로 멈추므로, direct_answer로 강제 우회
        if is_scheduled and result.get("route_type") in ("planner", "code_run"):
            result = {"route_type": "direct_answer", "router_choice": "B"}
            print("[DEBUG] Router: 스케줄 작업 → planner/code_run 차단, direct_answer로 우회")
        result = _maybe_override_rag_route(chat_id, user_request, result)
        result["rag_context"] = rag_context
        rag_trace.mark(chat_id, "router", step=3, route=f"{result.get('route_type')}/{result.get('router_choice')}",
                       query=rag_query, ids=rag_trace.paper_ids(rag_context))
        return result
    except Exception as e:
        print(f"❌ Router 노드 오류: {e}\n{traceback.format_exc()}")
        return {
            "route_type": "direct_answer",
            "router_choice": "A",
            "agent_fatal_error": f"Router: {type(e).__name__}: {e}",
        }


def _invoke_llm_with_fallback(
    messages,
    fallback_msg: str = "죄송해요, 답변을 생성하지 못했어요. 잠시 후 다시 질문해 주세요.",
    timeout_sec: float | None = None,
    getters=None,
    adopted_out: dict | None = None,
) -> str:
    """Ollama 우선, 실패 시 Gemini 폴백. 타임아웃 시 executor는 wait=False로 블로킹 없이 정리.

    ``getters`` 로 1차 로컬 LLM 을 바꿀 수 있다 (RAG 답변은 get_rag_answer_llm,
    코딩은 get_coding_groq_llm → get_planner_llm).

    ``adopted_out`` 에 dict 를 주면 실제로 답한 getter 를 기록한다
    (``getter``·``label``·``index``·``fallback_used``). 전부 실패하면 비어 있다."""
    _llm_invoke_trace("entry", f"timeout_sec={timeout_sec!r} n_msg={len(messages) if messages else 0}")
    getters = tuple(getters) if getters else (get_planner_llm, get_executor_llm)
    n = len(getters)
    for i, llm_getter in enumerate(getters):
        pool = None
        try:
            _llm_invoke_trace(f"loop i={i}", f"getter={llm_getter.__name__}")
            llm = llm_getter()
            label = _llm_model_label(llm)
            _llm_invoke_trace("after llm_getter()", f"label={label!r}")
            t0 = time.perf_counter()
            if timeout_sec and timeout_sec > 0:
                pool = ThreadPoolExecutor(max_workers=1)
                # submit(fn, *args)는 args를 먼저 평가해 llm.invoke 조회가 일어남 → lambda로 지연(타임아웃·테스트 목)
                _llm_invoke_trace("before pool.submit(lambda: llm.invoke)", f"timeout={timeout_sec}")
                fut = pool.submit(lambda: llm.invoke(messages))
                try:
                    _llm_invoke_trace("before fut.result(timeout)", "")
                    resp = fut.result(timeout=timeout_sec)
                    _llm_invoke_trace("after fut.result(timeout)", "ok")
                except FuturesTimeout:
                    elapsed = time.perf_counter() - t0
                    _llm_invoke_trace("FuturesTimeout", f"getter={llm_getter.__name__} elapsed={elapsed:.3f}s")
                    _log.debug(
                        "LLM timeout model=%s getter=%s elapsed=%.3fs next_fallback=%s",
                        label,
                        llm_getter.__name__,
                        elapsed,
                        i + 1 < n,
                    )
                    continue
                except Exception as e:
                    elapsed = time.perf_counter() - t0
                    _llm_invoke_trace("invoke thread Exception", f"{type(e).__name__}: {e}")
                    _log.debug(
                        "LLM invoke failed model=%s getter=%s elapsed=%.3fs err=%s next_fallback=%s",
                        label,
                        llm_getter.__name__,
                        elapsed,
                        e,
                        i + 1 < n,
                    )
                    continue
            else:
                _llm_invoke_trace("before llm.invoke (no thread timeout)", "")
                resp = llm.invoke(messages)
                _llm_invoke_trace("after llm.invoke (no thread timeout)", "ok")
            elapsed = time.perf_counter() - t0
            _log.debug(
                "LLM adopted model=%s getter=%s elapsed=%.3fs",
                label,
                llm_getter.__name__,
                elapsed,
            )
            # 어느 LLM 이 답했는지는 bot.log 에 항상 남긴다 (폴백 발동 여부 추적).
            _llm_invoke_trace(
                "adopted",
                f"getter={llm_getter.__name__} label={label!r} i={i}/{n - 1} fallback_used={i > 0}",
            )
            if adopted_out is not None:
                adopted_out.update(
                    {
                        "getter": llm_getter.__name__,
                        "label": label,
                        "index": i,
                        "fallback_used": i > 0,
                    }
                )
            try:
                text_out = normalize_ai_message_content(resp)
            except Exception as norm_exc:
                raw_c = getattr(resp, "content", None)
                _llm_invoke_trace(
                    "normalize_ai_message_content failed",
                    f"type(content)={type(raw_c).__name__} err={norm_exc!r}",
                )
                _log.warning(
                    "normalize_ai_message_content failed getter=%s content_type=%s: %s",
                    llm_getter.__name__,
                    type(raw_c).__name__,
                    norm_exc,
                )
                text_out = fallback_msg
            if not text_out.strip():
                text_out = fallback_msg
            else:
                raw_c = getattr(resp, "content", None)
                if isinstance(raw_c, list):
                    _llm_invoke_trace(
                        "normalized list content",
                        f"getter={llm_getter.__name__} blocks={len(raw_c)}",
                    )
            _llm_invoke_trace("returning content", f"elapsed={elapsed:.3f}s len={len(text_out.strip())}")
            return text_out.strip()
        except Exception as e:
            _llm_invoke_trace("outer loop Exception", f"getter={llm_getter.__name__} {type(e).__name__}: {e}")
            _log.debug(
                "LLM getter/invoke failed getter=%s err=%s next_fallback=%s",
                llm_getter.__name__,
                e,
                i + 1 < n,
            )
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
    _llm_invoke_trace("all getters exhausted", "returning fallback_msg")
    _log.debug("LLM all getters exhausted; returning fallback_msg")
    return fallback_msg


def direct_answer_node(state: AgentState, *, config: RunnableConfig) -> dict:
    """Direct Answer: A(일상 대화) 또는 B(RAG 검색)로 즉시 답변 (승인 불필요)"""
    conf = config.get("configurable", {})
    chat_id = str(conf.get("chat_id", ""))
    user_request = (state.get("user_request") or "").strip()
    image_base64 = state.get("image_base64")  # 직전 턴 이미지(문맥용)
    session = get_session(chat_id)
    router_choice = state.get("router_choice", "B")
    _da_trace(
        "entry",
        f"chat_id={chat_id!r} router_choice={router_choice!r} ulen={len(user_request)}",
    )

    if (state.get("agent_fatal_error") or "").strip():
        _da_trace("early_return", "agent_fatal_error set")
        return {}

    _da_timeout = DIRECT_ANSWER_TIMEOUT_SEC if DIRECT_ANSWER_TIMEOUT_SEC > 0 else None
    _ext = None  # DB 밖 외부 검색 (RAG_EXTERNAL_SEARCH, docs/experiments/external_search_1020)
    _ext_years = None
    try:
        answer = ""
        if router_choice == "A":
            req_lower = user_request.lower()
            _da_trace("branch", "A daily/python_example")
            if state.get("python_example_direct"):
                session_ctx = session.get_recent_context(max_turns=2)
                sys_pe = DIRECT_ANSWER_PYTHON_EXAMPLE_SYSTEM
                prompt = direct_answer_python_example_user(session_ctx, user_request)
                content = _build_message_content(prompt, image_base64)
                _da_trace("before _invoke_llm_with_fallback", "A python_example")
                answer = _invoke_llm_with_fallback(
                    [SystemMessage(content=sys_pe), HumanMessage(content=content)],
                    timeout_sec=_da_timeout,
                )
                _da_trace("after _invoke_llm_with_fallback", "A python_example")
            elif any(x in req_lower for x in ("안녕", "hello", "hi", "반가", "좋은 아침")):
                answer = "안녕하세요. 윤수르입니다."
            elif any(x in user_request for x in ("누구야", "누구니", "누구세요", "자기소개", "정체", "이름이 뭐야")):
                answer = "윤수르입니다."
            elif any(x in user_request for x in ("기분이 어때", "기분은 어때", "기분이 어떠니", "기분은 어떠니", "기분이 어떠냐고")) or re.search(r"(너|넌|너는).*(어때|어떠니|어떠냐)", user_request):
                answer = "감정을 느끼지는 않지만, 지금처럼 편하게 대화 도와드릴 준비는 되어 있습니다."
            elif any(x in user_request for x in ("할 줄 아는 게 뭐야", "할 수 있어")):
                answer = "대화, 요약, 코드 작성, 도구 실행, 논문 검색과 정리 같은 작업을 도와드릴 수 있습니다."
            elif any(x in user_request for x in ("어디 서버",)):
                answer = "로컬 환경에서 실행 중인 텔레그램 봇입니다."
            elif any(x in user_request for x in ("위로", "힘들어", "피곤", "지쳤어", "격려", "응원")):
                answer = "많이 지치셨겠네요. 잠깐 쉬어 가셔도 괜찮고, 필요하시면 제가 바로 옆에서 하나씩 도와드릴게요."
            elif any(x in user_request for x in ("배고프", "출출")):
                answer = "배고프시겠네요. 간단하게라도 드시고 오시면 훨씬 낫습니다."
            elif any(x in user_request for x in ("졸려", "졸리")):
                answer = "많이 피곤하신가 봐요. 가능하면 잠깐이라도 쉬는 게 좋겠습니다."
            elif any(x in user_request for x in ("심심해", "심심하")):
                answer = "그러시군요. 가볍게 이야기 나누거나 바로 해볼 일 하나를 같이 정해볼까요?"
            else:
                # A: 일상 대화 - Chroma 절대 호출 금지, RAG/문서 관련 표현 0바이트
                system_prompt = DIRECT_ANSWER_DAILY_CHAT_SYSTEM
                session_ctx = session.get_recent_context(max_turns=2)
                prompt = direct_answer_daily_user(session_ctx, user_request)
                content = _build_message_content(prompt, image_base64)
                _da_trace("before _invoke_llm_with_fallback", "A daily_chat")
                answer = _invoke_llm_with_fallback(
                    [SystemMessage(content=system_prompt), HumanMessage(content=content)],
                    timeout_sec=_da_timeout,
                )
                _da_trace("after _invoke_llm_with_fallback", "A daily_chat")
                # 로컬 9B가 '### Reasoning' 류 영어 메타 섹션을 붙이거나 답 전체를 영어로 쓰는 경우(평가 v2: 잡담 실패 6건 중 5건).
                # 메타 섹션은 잘라내고, 그래도 영어가 지배적이면 한국어로 한 번만 재생성.
                answer = strip_english_meta_sections(answer)
                if needs_korean_retry(answer):
                    print("[DEBUG] DirectAnswer: 영어 답변 감지 → 한국어 재생성 1회", flush=True)
                    retry_msgs = [
                        SystemMessage(content=system_prompt),
                        HumanMessage(content=content),
                        AIMessage(content=answer),
                        HumanMessage(content=KOREAN_RETRY_NUDGE),
                    ]
                    retried = _invoke_llm_with_fallback(retry_msgs, timeout_sec=_da_timeout)
                    retried = strip_english_meta_sections(retried)
                    if retried and not needs_korean_retry(retried):
                        answer = retried
        else:
            # B: RAG — rag.search()는 agent_chroma_rag에서 owner 스레드로 직렬화되며,
            # ChromaRAGTool 내부에서 collection.query는 _db_lock으로 동시 진입을 막는다(async 미사용).
            _da_trace("branch", "B RAG chroma+llm")
            req_lower = user_request.lower()

            depth_keywords = ("자세히", "더", "길게", "상세하게", "구체적으로")
            wants_depth = any(k in user_request for k in depth_keywords)
            prefer_single_hit = _prefer_single_hit_rag_context(user_request, wants_depth=wants_depth)
            # 단일은 Top-1, 다중은 Top-5로 LLM 컨텍스트를 제한하기 때문에
            # Chroma query는 넉넉히 가져와도 되고, 최종 전달은 뒤에서 잘라냄
            _hist_ok = rag_history_allowed(user_request)
            # 검색어 재작성에 넣는 대화 턴 수 (RAG_QUERY_HIST_TURNS, docs/experiments/query_hist_1115) — 2턴이면 9B 가
            # 두 턴 전 주제로 검색어를 만들었다(followup_v2_1115 dev 5/5)
            _recent_ctx = session.get_recent_context(max_turns=query_hist_turns()) if _hist_ok else ""
            rag_query = _extract_english_rag_query(user_request, session_context=_recent_ctx)
            if esg_alias_active():  # ISSB ↔ IFRS S1·S2 등 기준 별칭을 검색어에 (RAG_ESG_ALIAS, 12-01 P3)
                rag_query = expand_esg_aliases(user_request, rag_query)
            rag_trace.mark(chat_id, "query", query=rag_query, history=bool(_recent_ctx))
            if prefer_single_hit:
                top_k = max(RAG_TOP_K * 4, 10) if wants_depth else RAG_TOP_K
            else:
                top_k = 15

            _da_trace(
                "before get_chroma_rag_tool()",
                f"top_k={top_k} wants_depth={wants_depth} prefer_single_hit={prefer_single_hit}",
            )
            rag = get_chroma_rag_tool()
            _da_trace("after get_chroma_rag_tool()", "ok")
            # 관련 문서 거르기를 상위 5 자르기 앞(15편)에서 한다 (RAG_FILTER_BEFORE_CUT, docs/experiments/filter_before_cut_1028)
            _fill = None  # 빈자리 채우기 결과 — 판정이 붙은 문서를 빼고 보려고 쓴다
            _filter_first = (
                os.getenv("RAG_RELEVANCE_FILTER", "0").strip() == "1"
                and os.getenv("RAG_FILTER_BEFORE_CUT", "0").strip() == "1"
            )
            _rf_pre = ""
            _rf = ""
            _src = "search"
            _topics: list[str] = []
            _list_on = list_mode_active(user_request, prefer_single_hit=prefer_single_hit)

            if (
                prefer_single_hit
                and ("chromadb" in req_lower or "논문" in user_request)
                and any(w in user_request for w in ("목록", "알려줘", "뭐 있어", "조회", "검색"))
            ):
                _da_trace("before rag.list_papers()", "sync jsonl, no chroma query")
                rag_context = rag.list_papers()
                _da_trace("after rag.list_papers()", f"len={len(rag_context)}")
                _src = "list_papers"
            else:
                cached_rag = (state.get("rag_context") or "").strip()
                _reuse = followup_reuse_context(session, user_request)
                # 여러 주제 질문: 주제마다 검색해 번갈아 앞에 놓고 목록 모드(10편)로 답한다 — 나뉘면 비교 분리 검색 ·
                # 정답 유무 판정은 하지 않는다 (RAG_TOPIC_SPLIT, docs/experiments/topic_split_1103). 상위 5 경로에서는
                # 자르기 앞 거르기가 하위 주제 문서를 빼 2편까지 줄었다(dev D_140 19→2).
                if (
                    not _reuse
                    and not prefer_single_hit
                    and os.getenv("RAG_TOPIC_SPLIT", "0").strip() == "1"
                    and topic_split_candidate(user_request)
                ):
                    _topics = _extract_subtopics(user_request)
                    _da_trace("topic split", repr(_topics))
                    _list_on = _list_on or bool(_topics)
                if _reuse:
                    rag_context = _reuse
                    _src = "followup_reuse"
                    _da_trace("rag_context reused from previous answer", f"len={len(rag_context)}")
                elif _list_on:
                    # 목록 질문: 라우터 컨텍스트(3편)를 쓰지 않고 10편 다시 검색 (docs/experiments/list_mode_1016)
                    rag_context = rag.search(
                        rag_query, top_k=LIST_MODE_TOP_K, session_context=_recent_ctx, wants_depth=False,
                        name_query=user_request,
                    )
                    _src = "list"
                    _da_trace("list mode search", f"len={len(rag_context)}")
                # 라우터 5편 대신 15편 다시 검색해 거르기 (RAG_ROUTER_RESEARCH, docs/experiments/router_research_1028)
                elif cached_rag and cached_rag != "관련 문서 없음" and not (
                    _filter_first and os.getenv("RAG_ROUTER_RESEARCH", "0").strip() == "1"
                ):
                    rag_context = cached_rag
                    _src = "router"
                    _da_trace("rag_context reused from router", f"len={len(rag_context)}")
                else:
                    session_ctx = _recent_ctx
                    _da_trace("before rag.search()", f"top_k={top_k} wants_depth={wants_depth} (sync collection.query)")
                    rag_context = rag.search(
                        rag_query, top_k=top_k, session_context=session_ctx, wants_depth=wants_depth,
                        name_query=user_request,
                    )
                    _da_trace("after rag.search()", f"len={len(rag_context)}")
                    if query_merge_active() and not prefer_single_hit:
                        # 원래 검색 결과는 두고 표준 용어 검색어(+ESG 별칭)로 찾은 후보를 합쳐 거르기에 넣는다 (RAG_QUERY_MERGE, 12-01 P3)
                        _std_q = expand_esg_aliases(user_request, _extract_english_rag_query_base(user_request, session_ctx, std=True))
                        _new: list[str] = []
                        if _std_q and _std_q != rag_query:
                            _std_ctx = rag.search(_std_q, top_k=top_k, session_context=session_ctx, wants_depth=wants_depth,
                                                  name_query=user_request)
                            rag_context, _new = _rrf_merge_blocks(rag_context, _std_ctx, head=query_merge_head())
                        rag_trace.mark(chat_id, "query_merge", query=_std_q, added=_new)
                if _topics:  # 위 RAG_TOPIC_SPLIT
                    _per_topic = [
                        rag.search(t, top_k=top_k, session_context="", wants_depth=False, name_query=t)
                        for t in _topics
                    ]
                    rag_context = _interleave_topic_blocks(rag_context, _per_topic)
                # 비교 질문: 두 대상을 각각 검색해 앞에 합친다 — 라우터가 넘긴 컨텍스트에도 적용
                # (RAG_COMPARE_SPLIT, docs/experiments/compare_split_1015)
                if not _topics and not _reuse and os.getenv("RAG_COMPARE_SPLIT", "0").strip() == "1" and "cmp" in gate_types(user_request):
                    _targets = _extract_comparison_targets(user_request)
                    _da_trace("compare split targets", repr(_targets))
                    if _targets:
                        def _search_target(t: str) -> str:
                            return rag.search(t, top_k=top_k, session_context="", wants_depth=False, light_rerank=False,
                                              name_query=t)

                        _extras = [_search_target(t) for t in _targets]
                        rag_context = _merge_rag_blocks(rag_context, _extras)
                rag_trace.mark(chat_id, "search", src=_src, ids=rag_trace.paper_ids(rag_context),
                               **({"topics": _topics} if _topics else {}))
                if _reuse:
                    pass  # 직전 답에서 이미 걸러진 컨텍스트
                elif prefer_single_hit and wants_depth:
                    rag_context = _rag_context_same_paper_all_chunks(rag_context)
                    _da_trace("rag_context same-paper merged (depth)", f"len={len(rag_context)}")
                elif prefer_single_hit:
                    rag_context = _rag_context_first_hit_only(rag_context)
                    _da_trace("rag_context top-1 only", f"len={len(rag_context)}")
                elif _list_on:
                    rag_context = _compact_list_blocks(_rag_context_top_n_hits(rag_context, n=LIST_MODE_TOP_K))
                    _da_trace("rag_context list mode (compact top-10)", f"len={len(rag_context)}")
                else:
                    if _filter_first:
                        _pool = rag_context
                        rag_context, _rf_pre = filter_relevant(user_request, rag_context, RAG_ANSWER_MODEL)
                        print(f"[DEBUG] DirectAnswer: 관련 문서 거르기(자르기 앞) = {_rf_pre}")
                        if query_fill_active():  # 5편 이상이면 아무 호출 없이 그대로 돌아온다
                            # 거른 결과가 5편 미만일 때만 표준 용어 검색 후보로 빈자리를 채운다 (RAG_QUERY_MERGE_FILL, 12-01 P3 3차)
                            rag_context, _fill = _fill_empty_slots(
                                user_request, rag_query, _pool, rag_context,
                                lambda q: rag.search(q, top_k=top_k, session_context=_recent_ctx, wants_depth=wants_depth,
                                                     name_query=user_request),
                                RAG_ANSWER_MODEL, session_ctx=_recent_ctx)
                            rag_trace.mark(chat_id, "query_fill", **_fill)
                        # 5편이 안 되면 찾은 문서로 검색어를 다시 써 빈 칸을 채운다 (RAG_QUERY_REFORM, docs/experiments/query_reform_1105)
                        if os.getenv("RAG_QUERY_REFORM", "0").strip() == "1":
                            rag_trace.mark(chat_id, "select_first", filter=_rf_pre, ids=rag_trace.paper_ids(rag_context))
                            rag_context, _reform = fill_slots(
                                user_request, rag_query, _pool, rag_context, model=RAG_ANSWER_MODEL,
                                search=lambda q: rag.search(q, top_k=top_k, session_context=_recent_ctx, wants_depth=wants_depth),
                            )
                            rag_trace.mark(chat_id, "reform", **_reform)
                    _pool_n = rec_pool_n()
                    _ordered = None
                    if _pool_n > 5 and judge_agg_active() and is_rec_or_method(user_request) and _RAG_HIT_SEP in rag_context:
                        # 추천 · 방법 질문: 상위 N 편을 27B 로 먼저 판정해 5편 고르기 (RAG_REC_POOL, 7차 회신 §4)
                        _pb = [b.strip() for b in rag_context.split(_RAG_HIT_SEP) if b.strip()][:_pool_n]
                        _ordered = judge_pool_order(user_request, _pb, number_context_papers(_RAG_HIT_SEP.join(_pb))[0])
                        rag_trace.mark(chat_id, "rec_pool", n=len(_pb), ok=_ordered is not None)
                    rag_context = _RAG_HIT_SEP.join(_ordered[:5]) if _ordered else _rag_context_top_n_hits(rag_context, n=5)
                    _da_trace("rag_context top-5 only", f"len={len(rag_context)}")

            rag_trace.mark(chat_id, "select", filter=_rf_pre, ids=rag_trace.paper_ids(rag_context))
            _da_trace("before session.get_last_assistant_response()", "")
            # 새 질문이면 직전 답·대화 맥락을 답변 프롬프트에 넣지 않는다 (RAG_HISTORY_GATE, docs/experiments/history_gate_1019)
            last_ai = session.get_last_assistant_response() if _hist_ok else ""
            _answer_session_ctx = session.get_context() if _hist_ok else "[최근 대화]\n"
            _da_trace("after session.get_last_assistant_response()", f"last_ai_len={len(last_ai)} history={'on' if _hist_ok else 'off'}")

            system_prompt = DIRECT_ANSWER_RAG_SYSTEM_BASE
            # 심층 모드에 **프롬프트 지시를 붙이지 않는다** (2026-10-07). 길이 지시는
            # 짝지은 36시행에서 효과가 없었다 — 컨텍스트가 1.8배(527→952)로 늘어도
            # 답변이 길어진 쌍은 3/6, p=1.000. 재료가 없어서가 아니라 모델이 길이
            # 지시를 듣지 않는다 (docs/experiments/template_collapse_1006/08_depth_paired/).
            # `wants_depth` 는 **검색 쪽에서만** 쓴다 — 아래 same-paper merge 와 rag_max_chars.

            # 단일/다중 모두 같은 에세이 템플릿을 쓴다. 운영 20시행에서 v9 은 SINGLE
            # 템플릿 뼈대를 **0/20** 으로 무시하고(심층 분석 섹션도 0/20) 그 템플릿의
            # 단어만 주워 `1. 핵심 주제:` 같은 상투어 항목 이름을 만들었다
            # (docs/experiments/template_collapse_1006/07_single_path/). 문서 수에 따른
            # 항목 수 상한은 direct_answer_rag_user(doc_count=…) 가 넣는다.
            output_template = RAG_OUTPUT_TEMPLATE_MULTI_STRICT
            rag_max_chars = 8000 if (prefer_single_hit and wants_depth) else (5000 if prefer_single_hit else 8000)
            # 초록을 800자보다 길게 붙이면 그만큼 상한도 늘린다 — 다른 논문 내용이 밀려 잘리지 않게
            # (논문 5편 기준, docs/experiments/abstract_full_1016).
            rag_max_chars += 5 * max(0, context_abstract_chars() - 800)

            # 번호 라벨은 **필터가 끝난 뒤** 붙인다 — 위 _rag_context_* 변환이 블록을
            # 걸러내므로 조립 시점에 매기면 [1],[3],[7] 처럼 구멍이 생긴다 (protocol §5.4).
            if os.getenv("RAG_RELEVANCE_FILTER", "0").strip() == "1" and not _rf_pre:  # docs/experiments/relevance_filter_1022
                rag_context, _rf = filter_relevant(user_request, rag_context, RAG_ANSWER_MODEL)
                print(f"[DEBUG] DirectAnswer: 관련 문서 거르기 = {_rf}")
            _yf = ""
            if os.getenv("RAG_COND_CHECK", "0").strip() == "1":  # docs/experiments/qcond_rule_1025
                rag_context, _yf = filter_by_year(user_request, rag_context)
                print(f"[DEBUG] DirectAnswer: 기간 거르기 = {_yf}")
            _ctx_plain = rag_context
            rag_context, _doc_ids = number_context_papers(rag_context)
            # 목록 질문: 문서마다 번호 칸 하나인 템플릿 (docs/experiments/list_slots_1016)
            if (
                os.getenv("RAG_LIST_SLOTS", "0").strip() == "1"
                and len(_doc_ids) > 1
                and _list_on
            ):
                output_template = list_slots_template(len(_doc_ids))
            _da_trace("rag_context numbered", f"docs={len(_doc_ids)}")
            rag_trace.mark(chat_id, "filter", filter=_rf, year=_yf, docs=[_doc_ids[k] for k in sorted(_doc_ids)])
            # 정답 유무를 따로 묻고, '없음'이면 v13 의 정답 없음 형식을 지시한다 (docs/experiments/presence_integration_1012).
            prompt = direct_answer_rag_user(
                _answer_session_ctx,
                rag_context,
                last_ai,
                user_request,
                output_template_strict=output_template,
                rag_max_chars=rag_max_chars,
                doc_count=len(_doc_ids),
                list_mode=_list_on,
            )
            _pick = None
            _agg = _doc_labels = None  # 문서별 판정 집계 (RAG_JUDGE_AGG)
            _agg_slots = False  # 판정대로 답 칸 (RAG_AGG_SLOTS)
            _conds = None  # 질문 조건 (RAG_COND_KEEP)
            _v2 = None  # 판정 v2 결과 (RAG_JUDGE_V2)
            # 여러 주제 질문은 한 편을 찾는 판정이 '없음'으로 기운다 — 항목마다 문서를 묻고, 없는 항목은 답 앞에 밝힌다
            # (RAG_TOPIC_ANSWER, docs/experiments/topic_answer_1104). 항목을 못 읽거나 판정이 실패하면 기존 판정으로 간다.
            _items = (
                topic_answer_items(user_request)
                if os.getenv("RAG_TOPIC_ANSWER", "0").strip() == "1" and _doc_ids and not prefer_single_hit and not _topics
                else []
            )
            _item_docs = judge_items(system_prompt, prompt, _items, RAG_ANSWER_MODEL) if _items and not image_base64 else None
            _missing = [x for k, x in enumerate(_items, 1) if not _item_docs[k]] if _item_docs else []
            _rewrite_q = user_request
            if _item_docs and len(_missing) == len(_items):
                _pick = "없음"
                system_prompt = system_prompt + NO_DOC_HINT
            elif _item_docs:
                prompt = direct_answer_rag_user(
                    _answer_session_ctx,
                    rag_context,
                    last_ai,
                    user_request,
                    output_template_strict=output_template,
                    rag_max_chars=rag_max_chars,
                    doc_count=len(_doc_ids),
                    list_mode=_list_on,
                    extra_note=item_docs_note(_items, _item_docs),
                )
                if _missing:
                    _rewrite_q = f"{user_request}\n(문서에 없는 항목: {', '.join(_missing)} — 결론에서 다루지 마라)"
            if os.getenv("RAG_PRESENCE_JUDGE", "0").strip() == "1" and _doc_ids and should_judge(user_request) and not _topics and not _item_docs:
                # 답변과 같은 앞부분으로 판정하면 답변 호출이 컨텍스트를 다시 읽지 않는다 (docs/experiments/judge_cache_1017)
                # 문서별 직접/부분/무관 집계로 '없음' 여부를 정한다 (RAG_JUDGE_AGG, docs/experiments/judge_agg_1117). 실패하면 아래 기존 판정.
                _doc_labels = None
                _ext_pref = None  # 판정 (a) 에도 외부 승격 — OpenAlex 검색은 27B 판정과 동시에 미리 (RAG_EXT_PROMOTE_A, ext_promote_a_1124)
                if judge_agg_active() and not image_base64 and ext_promote_a_active() and ext_promote_active() and external_search_active() \
                        and agg_slots_active() and not _list_on and not _item_docs:
                    _ext_pref = ExternalSearch(rec_query(rag_query) if is_recommend(user_request) else rag_query, {str(p) for p in _doc_ids.values()},
                                               exclude_titles=set(re.findall(r"\[\d{4}\.\d{4,5}(?:v\d+)?\]\s*([^\[\n]+)", rag_context or "")),
                                               years=year_condition(user_request) if os.getenv("RAG_COND_CHECK", "0").strip() == "1" else None)
                if judge_agg_active() and not image_base64:
                    if cond_keep_active():  # 조건 판정을 같은 27B 호출에 합친다 (cond_keep_1118 §5)
                        _doc_labels, _conds = _judge_without_fill(judge_docs_and_conditions, user_request, rag_context, _doc_ids, _fill)
                        if cond_promote_active() and _doc_labels:  # 운영 N 을 조건부로 P 로 (RAG_COND_PROMOTE, .cron/work_1127e)
                            _doc_labels, _up = promote_by_conditions(user_request, rag_context, _doc_labels, _conds)
                            rag_trace.mark(chat_id, "cond_promote", promoted=_up)
                        if cond_kind_active() and _doc_labels:  # 대상 범위 · 찾는 종류를 안 다룬 D 는 P 로 (RAG_COND_KIND, 12-01 P3)
                            _doc_labels, _dn_kind = demote_by_kind(_doc_labels, _conds)
                            rag_trace.mark(chat_id, "cond_kind", demoted=_dn_kind)
                    if _doc_labels is None:
                        _doc_labels = _judge_without_fill(judge_docs, user_request, rag_context, _doc_ids, _fill)
                if _doc_labels:
                    _agg, _pick = aggregate(_doc_labels)
                    _agg_slots = agg_slots_active() and not _list_on and not _item_docs
                    # 직접 연구가 없으면 DB 밖(OpenAlex) 후보를 판정해 본문으로 올린다 (RAG_EXT_PROMOTE, ext_promote_1117)
                    if _agg_slots and (_agg in ("b", "c") or _ext_pref is not None) and ext_promote_active() and external_search_active():
                        _py = year_condition(user_request) if os.getenv("RAG_COND_CHECK", "0").strip() == "1" else None
                        _ext_items = _ext_pref.result()[0] if _ext_pref is not None else None
                        rag_context, _doc_ids, _doc_labels, _promoted = promote_external(
                            user_request, rag_query, rag_context, _doc_ids, _doc_labels, years=_py, items=_ext_items)
                        if _promoted:
                            _agg, _pick = aggregate(_doc_labels)
                            _conds = None  # 올린 문서까지 보고 조건을 다시 본다
                        # 미리 찾은 OpenAlex 결과 수 — 0 이면 시간 초과 · 빈 응답(12-02 P05 흔들림 원인)
                        rag_trace.mark(chat_id, "ext_promote", promoted=_promoted,
                                       prefetched=None if _ext_items is None else len(_ext_items))
                elif os.getenv("RAG_JUDGE_V2", "0").strip() == "1" and not image_base64:
                    # 질문 꼴(특정 연구 · 주제 추천)을 먼저 가리고 있음 · 부분 · 없음 (docs/experiments/judge_v2_1113)
                    _v2 = judge_presence_shared_v2(system_prompt, prompt, user_request, RAG_JUDGE_MODEL)
                    _pick = _v2 if _v2 is None or _v2 == "없음" else _v2[1]
                elif shared_prefix_active() and not image_base64:
                    _pick = judge_presence_shared(system_prompt, prompt, user_request, RAG_ANSWER_MODEL)
                else:
                    _pick = judge_presence(user_request, rag_context, RAG_ANSWER_MODEL)
                print(f"[DEBUG] DirectAnswer: 정답 유무 판정 = {_v2 if _v2 is not None else _pick}")
                if _pick == "없음" and not _agg_slots:  # 칸 틀이 '없음' 형식을 직접 가진다
                    system_prompt = system_prompt + NO_DOC_HINT
                elif _v2 is not None and _v2 != "없음" and _v2[0] == "부분":
                    system_prompt = system_prompt + PARTIAL_HINT
            # 질문 조건(언어 · 문서 유형 · 분야 · 비교 대상)을 다룬 문서가 없으면 서론에 밝히고, 질문 표현을 지키게 한다
            # (RAG_COND_KEEP, cond_keep_1118). 판정이 안 도는 비교 질문(W04)도 대상이라 판정 밖에서 부른다.
            if cond_keep_active() and _doc_ids and not _list_on and not _item_docs and not image_base64:
                _merged = _conds is not None
                if not _merged:  # 판정이 안 돈 질문(비교 질문 등) · 외부 문서를 올린 질문만 따로 부른다
                    _conds = judge_conditions(user_request, rag_context)
                rag_trace.mark(chat_id, "cond_keep", conds=_conds, merged=_merged)
                if keep_terms_note(_conds) and not _agg_slots:
                    prompt = direct_answer_rag_user(
                        _answer_session_ctx,
                        rag_context,
                        last_ai,
                        user_request,
                        output_template_strict=output_template,
                        rag_max_chars=rag_max_chars,
                        doc_count=len(_doc_ids),
                        list_mode=_list_on,
                        extra_note=keep_terms_note(_conds),
                    )
            # 일반 질문도 문서마다 한 칸 (RAG_DOC_SLOTS, docs/experiments/doc_slots_1111) — v13 은 일반 템플릿에서 거의 늘 2개만 채운다.
            # 판정 뒤에 바꾼다: 판정 호출의 프롬프트는 그대로이고, '없음' 판정은 v13 의 정답 없음 형식(최대 2개)을 그대로 둔다.
            _doc_slots = (
                os.getenv("RAG_DOC_SLOTS", "0").strip() == "1"
                and len(_doc_ids) >= 3 and not _list_on and _pick != "없음" and not _item_docs
            )
            if _doc_slots:
                prompt = direct_answer_rag_user(
                    _answer_session_ctx,
                    rag_context,
                    last_ai,
                    user_request,
                    output_template_strict=doc_slots_template(len(_doc_ids)),
                    rag_max_chars=rag_max_chars,
                    doc_count=len(_doc_ids),
                )
            if _agg_slots:  # docs/experiments/agg_slots_1117
                prompt = direct_answer_rag_user(
                    _answer_session_ctx,
                    rag_context,
                    last_ai,
                    user_request,
                    output_template_strict=agg_slots_template(_doc_labels, _agg, rec=is_recommend(user_request)),
                    rag_max_chars=rag_max_chars,
                    doc_count=len(_doc_ids),
                    extra_note=keep_terms_note(_conds),
                )
            rag_trace.mark(chat_id, "judge", gates=gate_types(user_request), pick=_pick,
                           **({"v2": list(_v2) if isinstance(_v2, tuple) else _v2, "judge_model": RAG_JUDGE_MODEL} if os.getenv("RAG_JUDGE_V2", "0").strip() == "1" else {}),
                           **({"items": _items, "item_docs": _item_docs} if _items else {}),
                           **({"doc_slots": True} if _doc_slots else {}),
                           **({"agg": _agg, "doc_labels": _doc_labels, "agg_slots": _agg_slots} if _agg else {}))
            # DB 에 없다고 판정됐거나 목록 질문이면 외부(OpenAlex)를 답변 생성과 동시에 찾아본다
            if external_search_active() and (
                _pick == "없음" or _list_on or _item_docs or is_recommend(user_request)  # 추천형은 (a) 여도 (RAG_REC_MODE, 6차 H19)
            ):
                # 학회판(arXiv ID 없음)은 제목으로 거른다 — job 129 · 130 에서 본론 2406.01549 의 ACL 판이 다시 실렸다
                _titles = set(re.findall(r"\[\d{4}\.\d{4,5}(?:v\d+)?\]\s*([^\[\n]+)", rag_context))
                # 기간 질문이면 DB 밖 목록도 그 기간만 (RAG_COND_CHECK, answer_issues_1113)
                _ext_years = year_condition(user_request) if os.getenv("RAG_COND_CHECK", "0").strip() == "1" else None
                _ext = ExternalSearch(rec_query(rag_query) if is_recommend(user_request) else rag_query, {str(p) for p in _doc_ids.values()}, exclude_titles=_titles, years=_ext_years,
                                      judge_question=user_request if ext_list_judge_active() else None)  # _doc_ids 는 {번호: 논문 ID}
            content = _build_message_content(prompt, image_base64)
            # 로컬 9B + Top-5 RAG는 90초 초과가 흔함 — Ollama 1차 전용 하한(기본 300초, RAG_OLLAMA_TIMEOUT_SEC).
            if _da_timeout is None:
                rag_timeout = None
            else:
                rag_timeout = max(_da_timeout, RAG_OLLAMA_TIMEOUT_SEC)
            _da_trace("before _invoke_llm_with_fallback", f"B RAG answer timeout={rag_timeout}")
            _rag_msgs = [SystemMessage(content=system_prompt), HumanMessage(content=content)]
            answer = _invoke_llm_with_fallback(
                _rag_msgs,
                timeout_sec=rag_timeout,
                getters=(get_rag_answer_llm, get_executor_llm),
            )
            _da_trace("after _invoke_llm_with_fallback", "B RAG answer")
            # 중국어가 섞이면 한 번 다시 생성하고 덜 섞인 쪽을 쓴다 (docs/experiments/hanzi_retry_1012).
            if os.getenv("RAG_HANZI_RETRY", "0").strip() == "1" and hanzi_count(answer):
                retry = _invoke_llm_with_fallback(
                    _rag_msgs, timeout_sec=rag_timeout, getters=(get_rag_answer_llm, get_executor_llm)
                )
                print(f"[DEBUG] DirectAnswer: 중국어 섞임 재생성 {hanzi_count(answer)} → {hanzi_count(retry)}")
                if retry and hanzi_count(retry) < hanzi_count(answer):
                    answer = retry
            rag_trace.mark(chat_id, "answer", raw=answer[:4000])

        _da_trace("before telegram / structure", f"answer_len={len(answer)}")
        print(f"[DEBUG] DirectAnswer: 답변 생성 완료 ({len(answer)}자), 텔레그램 전송 시도")
        bot = conf.get("bot")
        chat_id = str(conf.get("chat_id", ""))
        if router_choice == "B":
            answer = _strip_thinking_tags(answer)
            answer = _sanitize_rag_answer_placeholders(answer)
            # arXiv ID 인용을 **이 답변에 쓰인 컨텍스트**와 대조해 고친다 (protocol.md §5.4).
            # 모델이 ID 를 옮겨 적다가 자릿수를 흘려 20~36% 가 없는 ID 였다 — 사용자가
            # 그 ID 로 논문을 찾으면 없으므로 출처로 쓸 수 없다. 애매하면 고치지 않고 지운다.
            answer, _cit = fix_citations(answer, rag_context, doc_ids=_doc_ids)
            if _doc_ids:  # 다음 이어지는 질문이 다시 쓸 수 있게 (RAG_FOLLOWUP_REUSE)
                session.last_rag = (user_request, _ctx_plain, body_item_ids(answer))
            if _cit.get("fixed") or _cit.get("dropped") or _cit.get("bad_refs"):
                print(
                    f"[DEBUG] DirectAnswer: 인용 교정 kept={_cit['kept']} "
                    f"expanded={_cit['expanded']} fixed={_cit['fixed']} "
                    f"dropped={_cit['dropped']} unknown={_cit['unknown_ids']} "
                    f"bad_refs={_cit['bad_refs']}"
                )
            # 서론의 "문서에 없다"가 결론과 모순되면 지운다 — v12 가 정답을 받고도 31% 에서
            # 그렇게 쓴 뒤 본론·결론에서는 찾았다고 했다 (docs/experiments/yunsur_v12/README.md §4.5).
            answer, _nd = drop_contradicted_no_doc(answer)
            if _nd:
                print("[DEBUG] DirectAnswer: 서론의 모순된 '문서에 없다' 문장 제거")
            if os.getenv("RAG_MERGE_SAME_PAPER", "0").strip() == "1":  # docs/experiments/merge_same_paper_1021
                answer, _mg = merge_same_paper_items(answer)
                if _mg:
                    print("[DEBUG] DirectAnswer: 같은 논문 본론 항목 합침")
            answer, _rn = renumber_body_items(answer)
            if _rn:
                print("[DEBUG] DirectAnswer: 본론 번호 다시 매김")
            _slot_on = slot_fill_active() and _agg_slots and _agg in ("a", "b") and bool(_doc_labels)
            if _slot_on:  # 한 항목 안 같은 이름 머리 반복 지우기 (RAG_SLOT_FILL, slot_fill_1124)
                answer, _dh = dedupe_repeated_heads(answer)
                if _dh:
                    print(f"[DEBUG] DirectAnswer: 같은 이름 머리 반복 {_dh}곳 지움")
            # 본론 항목을 논문마다 따로 다시 쓴다 (RAG_ITEM_REWRITE, docs/experiments/item_rewrite_1114)
            if os.getenv("RAG_ITEM_REWRITE", "0").strip() == "1" and not _list_on:
                answer, _ir = rewrite_items(answer, _rewrite_q, rag_context, _doc_ids, RAG_ANSWER_MODEL)
                print(f"[DEBUG] DirectAnswer: 항목 다시 쓰기 = {_ir}")
                rag_trace.mark(chat_id, "item_rewrite", result=_ir)
            if _slot_on:  # 칸 받은 논문 중 본론에 없는 논문을 항목으로 채운다 (RAG_SLOT_FILL, slot_fill_1124)
                _miss = missing_ids(answer, _doc_labels, _doc_ids)
                answer, _sf = fill_missing_slots(answer, _rewrite_q, rag_context, _doc_labels, _doc_ids, RAG_ANSWER_MODEL)
                if _sf.get("채움"):
                    answer, _ = renumber_body_items(answer)
                print(f"[DEBUG] DirectAnswer: 칸 검사 빠짐 {len(_miss)} = {_sf}")
                rag_trace.mark(chat_id, "slot_fill", missing=[p for p, _ in _miss], dedupe=_dh, result=_sf)
            if os.getenv("RAG_BODY_NUM_CHECK", "0").strip() == "1":  # docs/experiments/list_findings_v2_1026
                answer, _bn = check_body_numbers(answer, rag_context, _doc_ids)
                if _bn:
                    print(f"[DEBUG] DirectAnswer: 본론 숫자 대조 = {_bn}문장 뺌")
            # '없음' 판정이면 "찾을 수 없습니다" 결론을 덮어쓰지 않는다 (RAG_NODOC_KEEP_CONCLUSION, docs/experiments/nodoc_conclusion_1029)
            _keep_nodoc = _pick == "없음" and os.getenv("RAG_NODOC_KEEP_CONCLUSION", "0").strip() == "1"
            rag_trace.mark(chat_id, "post", cit={k: _cit.get(k) for k in ("fixed", "dropped", "bad_refs")})
            if os.getenv("RAG_CONCLUSION_REWRITE", "0").strip() == "1" and not _keep_nodoc:  # docs/experiments/conclusion_rewrite_1021
                _before = answer
                answer, _cr = rewrite_conclusion(answer, _rewrite_q, rag_context, _doc_ids, RAG_ANSWER_MODEL)
                print(f"[DEBUG] DirectAnswer: 결론 다시 쓰기 = {_cr}")
                rag_trace.mark(chat_id, "rewrite", result=_cr, before=_before[:4000])
            if os.getenv("RAG_CITE_CLEANUP", "0").strip() == "1":  # docs/experiments/cite_cleanup_1022
                answer, _cc = clean_internal_refs(answer, _doc_ids)
                if _cc:
                    print("[DEBUG] DirectAnswer: 내부 문서 번호 · 중복 인용 정리")
            if os.getenv("RAG_COND_CHECK", "0").strip() == "1":
                answer, _cn = count_notice(user_request, answer, _yf, list_q=_list_on or "list" in gate_types(user_request))
                if _cn:
                    print(f"[DEBUG] DirectAnswer: 조건 고지 = {_cn}")
            if _missing and _pick != "없음":  # 위 RAG_TOPIC_ANSWER — 결론 다시 쓰기가 지우지 못하게 코드가 붙인다
                answer = f"※ 제공된 문서에서 찾지 못한 항목: {', '.join(_missing)}\n\n{answer}"
            # 결론의 인용 문장을 그 논문 원문 문장(번역)으로 (RAG_CONCLUSION_SWAP, docs/experiments/conclusion_struct_1102)
            if os.getenv("RAG_CONCLUSION_SWAP", "0").strip() == "1" and not _keep_nodoc:
                answer, _sw, _ = swap_conclusion(answer, rag_context, _doc_ids, RAG_ANSWER_MODEL)
                print(f"[DEBUG] DirectAnswer: 결론 인용 문장 바꿔 끼우기 = {_sw}")
                rag_trace.mark(chat_id, "swap", result=_sw)
            if _ext is not None:
                _ext_items, _ext_wait = _ext.result()
                print(f"[DEBUG] DirectAnswer: 외부 검색 {len(_ext_items)}편 (답변 뒤 대기 {_ext_wait:.1f}s)")
                if _ext_items:
                    answer = answer.rstrip() + format_section(_ext_items)
                    record_candidates(user_request, _ext_items, years=_ext_years)
                rag_trace.mark(chat_id, "external", n=len(_ext_items), wait=round(_ext_wait, 1), dropped=_ext.dropped)
            # '없음' 판정 답에서 모델이 결론을 '없음' 으로 썼으면 본론 항목에 (관련 연구) 표시 (answer_issues_1113 ①)
            if _pick == "없음":
                answer, _rm = mark_related_items(answer)
                if _rm:
                    print(f"[DEBUG] DirectAnswer: 관련 연구 표시 {_rm}항목")
            # '없음' 문장을 "직접 다룬 연구는 없고 가장 가까운 연구는" 꼴로 · 남은 한자 지우기 (RAG_FORMAT_FIX, format_fix_1117)
            if format_fix_active():
                # 전부 무관(c)이면 "가장 가까운 연구" 로 바꾸지 않는다 (judge_agg_1117)
                answer, _pw = partial_wording(answer) if _pick == "없음" and _agg != "c" else (answer, 0)
                answer, _hz = strip_hanzi(answer)
                rag_trace.mark(chat_id, "format_fix", partial=_pw, hanzi=_hz)
            if _agg_slots and _agg in ("a", "b") and _doc_labels and drop_n_active():  # 무관 판정 논문만 인용한 항목 · 문장 (6차 W03)
                answer, _dn = drop_n_cited(answer, _doc_labels, _doc_ids)
                if _dn:
                    answer, _ = renumber_body_items(answer)
                    rag_trace.mark(chat_id, "drop_n", n=_dn)
            if concl_body_check_active() and _agg_slots and _agg in ("a", "b"):  # 본론에 없는 문서 이름을 말하는 결론 문장 (12-01 P3 D03)
                answer, _cd = drop_offbody_conclusion(answer, rag_context, user_request)
                if _cd:
                    rag_trace.mark(chat_id, "concl_body", dropped=len(_cd))
            _cg = {}
            if concl_ground_active() and not _keep_nodoc:  # 권고 문장 근거 · 수치 질문 숫자 (12-02 held-out 수정 1)
                answer, _cg = drop_ungrounded(answer, user_request, ground_model_kw())
                if _cg.get("전부 근거 없음"):  # 추천형 결론을 버리고 추천 규칙 없이 일반 결론 v2 로 → 탈락하면 고정 문장 (12-02 P01)
                    _body, _ext_tail = split_ext(answer)
                    _gen, _gst = rewrite_conclusion(_body, _rewrite_q, rag_context, _doc_ids, RAG_ANSWER_MODEL, rec=False)
                    if _gst == "바꿈":
                        answer, _cg["되돌림"] = _gen.rstrip() + "\n" + _ext_tail, "일반 결론"
                    else:
                        answer, _cg["되돌림"] = replace_concl_keep_ext(answer, NO_REC_BASIS), f"고정 문장({_gst})"
                answer, _cgn = ensure_number(answer, user_request)
                rag_trace.mark(chat_id, "concl_ground", **{k: v for k, v in _cg.items() if k != "raw"}, num=_cgn)
            if concl_ground_active() and not str(_cg.get("되돌림", "")).startswith("고정"):  # '없음' 결론도 — 본론 인용 2+ 인데 결론 인용 0 → 다시 쓰기 전 결론 · 줄머리표 후보마다 [ID] (12-02 P01 · P05)
                _rw_on = os.getenv("RAG_CONCLUSION_REWRITE", "0").strip() == "1" and not _keep_nodoc
                answer, _cgr = restore_cited_conclusion(answer, _before if _rw_on else "")
                answer, _cgb = cite_conclusion(answer)
                rag_trace.mark(chat_id, "concl_cite", restore=_cgr, cite=_cgb)
            if _agg_slots and _agg == "c":
                answer, _ = strip_no_doc_ids(answer)
            if _conds:
                answer, _cm = add_missing_to_intro(answer, missing_sentence(missing_conditions(_conds)))
                answer, _ct = restore_cond_terms(answer, _conds)  # 5차 피드백 U3 (W04 '법적 텍스트')
                if _ct:
                    rag_trace.mark(chat_id, "cond_terms", n=_ct)
            # 알려진 잘못된 음차 · 항목 제목 (RAG_TERM_FIX, term_fix_1118)
            if term_fix_active():
                answer, _tf = fix_terms(answer, rag_context)
                answer, _it = fix_item_titles(answer, rag_context)
                rag_trace.mark(chat_id, "term_fix", terms=_tf, titles=_it)
            if metric_check_active():  # 지표명 없는 성능 숫자 빼기 (P4 12-02 D) · log = 기록만
                _mfix, _mc = drop_bare_scores(answer)
                if metric_check_mode() == "1":
                    answer = _mfix
                rag_trace.mark(chat_id, "metric_check", mode=metric_check_mode(), **_mc)
            if os.getenv("RAG_COMBO_NOTE", "0").strip() == "1":  # 결론의 결합 · 병행 효과 주장 표시 (concl_check_1125 §6, 5차 피드백 U2)
                answer, _cb = mark_combo_claims(answer)
                if _cb:
                    rag_trace.mark(chat_id, "combo_note", n=_cb)
            # 결론 수치를 같은 논문의 본론 값에 맞추고 · 전각 문장부호를 반각으로 (cross_metric_1113)
            answer, _al = align_conclusion_numbers(answer)
            answer, _fw = normalize_fullwidth_punct(answer)
            if _al or _fw:
                print(f"[DEBUG] DirectAnswer: 결론 수치 맞춤 {_al} · 전각 부호 {_fw}")
            rag_trace.mark(chat_id, "final", answer=answer[:4000])
            # RAG는 agent_prompts.RAG_OUTPUT_TEMPLATE_MULTI_STRICT로 형식 고정; 후처리 재구성 시 제목 누락·섹션 중복이 남
        if router_choice == "B" and get_paper_mode(chat_id):
            answer = f"[논문 모드]\n\n{answer}"

        # B(RAG): 브리지(ai_worker) 큐에도 전송과 동일한 Telegram HTML 문자열을 넣어 parse_mode=HTML과 맞춘다.
        direct_response_out = (
            _rag_structured_lines_to_html(answer) if router_choice == "B" else answer
        )

        if bot and chat_id:
            if router_choice == "B":
                # HTML: 제목/불릿 이스케이프로 파싱 실패·벽돌 텍스트 폴백 최소화, \n 유지
                if _safe_telegram_send(bot, chat_id, direct_response_out[:4000], parse_mode="HTML"):
                    print("[DEBUG] DirectAnswer: 텔레그램 HTML 전송 성공")
                else:
                    plain_answer = _markdown_struct_to_plain(answer)
                    if _safe_telegram_send(bot, chat_id, plain_answer[:4000], parse_mode=None):
                        print("[DEBUG] DirectAnswer: 텔레그램 평문 전송 성공 (HTML 실패 후, 줄바꿈 유지)")
                    else:
                        print("[DEBUG] DirectAnswer: 텔레그램 전송 실패 (일시 오류)")
                        _notify_chat_error(
                            bot,
                            chat_id,
                            headline="⚠️ 답변 전송 실패",
                            detail="텔레그램으로 답변을 보내지 못했습니다. 네트워크·봇 토큰을 확인 후 다시 시도해 주세요.",
                            status_message_id=None,
                        )
            else:
                if _safe_telegram_send(bot, chat_id, answer[:4000], parse_mode="Markdown"):
                    print("[DEBUG] DirectAnswer: 텔레그램 전송 성공")
                else:
                    if _safe_telegram_send(bot, chat_id, answer[:4000], parse_mode=None):
                        print("[DEBUG] DirectAnswer: 텔레그램 평문 전송 성공 (Markdown 실패 후)")
                    else:
                        print("[DEBUG] DirectAnswer: 텔레그램 전송 실패 (일시 오류)")
                        _notify_chat_error(
                            bot,
                            chat_id,
                            headline="⚠️ 답변 전송 실패",
                            detail="텔레그램으로 답변을 보내지 못했습니다. 네트워크·봇 토큰을 확인 후 다시 시도해 주세요.",
                            status_message_id=None,
                        )

        return {"direct_response": direct_response_out}
    except Exception as e:
        print(f"❌ DirectAnswer 노드 오류: {e}\n{traceback.format_exc()}")
        err_text = f"Error: DirectAnswer: {type(e).__name__}: {e}"
        bot = conf.get("bot")
        chat_id = str(conf.get("chat_id", ""))
        if bot and chat_id:
            _safe_telegram_send(bot, chat_id, err_text[:4000])
        return {"direct_response": err_text, "execution_result": err_text}


def _run_tool_on_host(tool_name: str, user_request: str, chat_id: str = "") -> str:
    """
    agent_tools/ 도구를 맥 미니 본체(Host)에서 직접 실행. E2B 샌드박스 절대 사용 안 함.
    - run(user_request) 함수가 있으면 호출
    - 없으면 스크립트로 subprocess 실행 후 stdout 캡처
    - schedule_* 도구는 chat_id를 SCHEDULE_CHAT_ID 환경변수로 전달
    """
    import importlib.util
    import subprocess
    import sys

    if tool_name and tool_name.startswith("schedule_") and chat_id:
        os.environ["SCHEDULE_CHAT_ID"] = chat_id

    tools_dir = AGENT_TOOLS_DIR
    tool_path = resolve_agent_tool_py(tool_name, tools_dir)
    if tool_path is None:
        return f"도구 '{tool_name}'을 찾을 수 없습니다."

    try:
        parent_dir = str(tools_dir.parent)
        if parent_dir not in sys.path:
            sys.path.insert(0, parent_dir)
        spec = importlib.util.spec_from_file_location(f"tool_{tool_name}", tool_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        if hasattr(mod, "run") and callable(getattr(mod, "run")):
            return str(mod.run(user_request))

        # run() 없음 → 스크립트로 실행 (print 출력 캡처)
        result = subprocess.run(
            [sys.executable, str(tool_path)],
            cwd=str(_MINI_ROOT),
            capture_output=True,
            text=True,
            timeout=CODE_TIMEOUT_SEC,
            env={**os.environ, "USER_REQUEST": user_request},
        )
        out = (result.stdout or "").strip()
        err = (result.stderr or "").strip()
        if result.returncode != 0 and err:
            return f"실행 오류: {err[:ERROR_LOG_MAX_CHARS]}"
        return out or "실행 완료 (출력 없음)"
    except subprocess.TimeoutExpired:
        return "실행 오류: 타임아웃"
    except Exception as e:
        return f"도구 실행 오류: {str(e)[:ERROR_LOG_MAX_CHARS]}"


def _tools_prompt_lines_for_llm(user_request: str, tools: list[tuple[str, str]]) -> list[str]:
    """도구 선택용 Gemini 프롬프트: Tool RAG Top-K 우선, 인덱스 비었을 때만 짧은 폴백."""
    hits = get_tool_rag_store().search(user_request, k=TOOL_RAG_TOP_K)
    if hits:
        return [f"- {h['name']}: {(h.get('doc') or '')[:180]}" for h in hits]
    if tools:
        return [f"- {name}" for name, _ in tools[:12]]
    return ["(저장된 도구 없음)"]


def use_existing_tool_node(state: AgentState, *, config: RunnableConfig) -> dict:
    """Use Existing Tool: agent_tools/ 도구를 맥 미니 본체에서 직접 실행 (E2B 샌드박스 절대 사용 안 함)"""
    print("[DEBUG] UseExistingTool: 진입 (Host 실행)")
    conf = config.get("configurable", {})
    chat_id = str(conf.get("chat_id", ""))
    user_request = (state.get("user_request") or "").strip()
    image_base64 = state.get("image_base64")
    used_tool_name = ""
    try:
        skill_lib = AgentSkillLibrary()
        tools = skill_lib.list_tools()
        selected_tool_name = state.get("used_tool_name", "")

        if not tools:
            result = "실행할 기존 도구가 없습니다."
        elif selected_tool_name and selected_tool_name in [n for n, _ in tools]:
            used_tool_name = selected_tool_name
            result = _run_tool_on_host(used_tool_name, user_request, chat_id)
        else:
            tools_list = _tools_prompt_lines_for_llm(user_request, tools)
            llm = get_executor_llm()
            form_write_keywords = ("입력해", "기입해", "입력해 줘", "기입해 줘", "기입해 봐", "입력해 봐", "써 봐", "넣어")
            if "http" in user_request and any(kw in user_request for kw in form_write_keywords):
                if "fill_google_form" in [n for n, _ in tools]:
                    used_tool_name = "fill_google_form"
                    result = _run_tool_on_host(used_tool_name, user_request, chat_id)
                else:
                    prompt = use_existing_tool_prompt_form_fill(
                        TOOL_RAG_TOP_K, chr(10).join(tools_list), user_request
                    )
                    content = _build_message_content(prompt, image_base64)
                    resp = llm.invoke([HumanMessage(content=content)])
                    raw = (resp.content or "").strip().replace(".py", "").strip().lower()
                    tool_names = [n for n, _ in tools]
                    tool_name = "fill_google_form" if "fill_google_form" in tool_names and "fill" in raw else None
                    if not tool_name:
                        tool_name = next((n for n in tool_names if n.lower() in raw or raw in n.lower()), None)
                    used_tool_name = tool_name or ""
                    result = _run_tool_on_host(tool_name, user_request, chat_id) if tool_name else "적합한 도구를 선택하지 못했습니다. fill_google_form을 사용하세요."
            else:
                search_intent = get_search_intent_local(user_request, user_request.lower())
                if search_intent == "web" and "tavily_search_tool" in [n for n, _ in tools]:
                    used_tool_name = "tavily_search_tool"
                    result = _run_tool_on_host(used_tool_name, user_request, chat_id)
                else:
                    prompt = use_existing_tool_prompt_generic(
                        TOOL_RAG_TOP_K, chr(10).join(tools_list), user_request
                    )
                    content = _build_message_content(prompt, image_base64)
                    resp = llm.invoke([HumanMessage(content=content)])
                    raw = (resp.content or "").strip().replace(".py", "").strip().lower()
                    tool_names = [n for n, _ in tools]
                    tool_name = next((n for n in tool_names if n.lower() in raw or raw in n.lower()), None)
                    used_tool_name = tool_name or ""
                    result = _run_tool_on_host(tool_name, user_request, chat_id) if tool_name else "적합한 기존 도구를 찾지 못했습니다. 요청 목적이나 도구명을 더 구체적으로 말씀해 주세요."

            if chat_id and used_tool_name:
                remember_tool(chat_id, used_tool_name, user_request)

        is_summarized = False
        if used_tool_name == "tavily_search_tool" and result and not result.startswith(("실행 오류", "도구 실행 오류", "TAVILY_API_KEY", "검색어를 입력")):
            try:
                print("[DEBUG] Tavily 요약: get_executor_llm(Gemini) 호출")
                is_scheduled = bool(conf.get("is_scheduled"))
                human_summ = tavily_summarize_human(result[:6000], scheduled_delivery=is_scheduled)
                resp = get_executor_llm().invoke(
                    [
                        SystemMessage(content=TAVILY_SUMMARY_SYSTEM_KO),
                        HumanMessage(content=human_summ),
                    ]
                )
                summary = sanitize_llm_news_like_blob(
                    normalize_ai_message_content(resp).strip()
                )
                if summary and len(summary) > 50:
                    result = summary
                    is_summarized = True
                    # 영어 편향 시 한 번 더 정제 (크론·긴 답변에서 특히)
                    hangul_n = sum(1 for c in result if "\uac00" <= c <= "\ud7a3")
                    latin_letters = sum(1 for c in result if c.isalpha() and ord(c) < 128)
                    if hangul_n < 50 and latin_letters > 180 and len(result) > 200:
                        try:
                            resp2 = get_executor_llm().invoke(
                                [
                                    SystemMessage(content=TAVILY_SUMMARY_SYSTEM_KO),
                                    HumanMessage(
                                        content=(
                                            "아래 텍스트는 영어 비중이 너무 높습니다. 사실은 유지하고 "
                                            "**표현만 전부 한국어**로 바꾼 최종 브리핑만 출력하세요.\n\n---\n"
                                            f"{result[:6500]}"
                                        )
                                    ),
                                ]
                            )
                            summary2 = sanitize_llm_news_like_blob(
                                normalize_ai_message_content(resp2).strip()
                            )
                            if summary2 and sum(1 for c in summary2 if "\uac00" <= c <= "\ud7a3") >= hangul_n:
                                result = summary2
                        except Exception as ex2:
                            print(f"[DEBUG] Tavily 한글 재정제 스킵: {ex2}")
            except Exception as ex:
                print(f"[DEBUG] Tavily 요약 실패, 원문 전달: {ex}")

        bot = conf.get("bot")
        if bot and chat_id:
            if is_summarized:
                header = "📰 IT 뉴스 요약" if any(k in (user_request or "") for k in ("뉴스", "news", "최신", "오늘")) else "🔍 웹 검색 결과"
                _safe_telegram_send(bot, chat_id, f"{header}\n\n{result[:4000]}")
            else:
                header = "🔍 웹 검색 결과" if used_tool_name == "tavily_search_tool" else "🔧 기존 도구 실행 결과"
                if used_tool_name == "tavily_search_tool":
                    _safe_telegram_send(bot, chat_id, f"{header}\n\n{result[:4000]}")
                else:
                    msg = f"{header}\n\n```\n{result[:3500]}\n```"
                    if not _safe_telegram_send(bot, chat_id, msg, parse_mode="Markdown"):
                        _safe_telegram_send(bot, chat_id, f"{header}\n\n{result[:4000]}")

        return {"execution_result": result, "used_tool_name": used_tool_name}
    except Exception as e:
        print(f"❌ UseExistingTool 노드 오류: {e}\n{traceback.format_exc()}")
        err_text = f"Error: UseExistingTool: {type(e).__name__}: {e}"
        bot = conf.get("bot")
        if bot and chat_id:
            _safe_telegram_send(bot, chat_id, err_text[:4000])
        return {"execution_result": err_text, "used_tool_name": used_tool_name}


def route_after_router(state: AgentState) -> Literal["direct_answer", "use_existing_tool", "planner", "executor"]:
    """Router 분기: code_run→executor(승인 생략), A/B→direct_answer, 기본 planner"""
    if (state.get("agent_fatal_error") or "").strip():
        return "direct_answer"
    r = state.get("route_type", "planner")
    if r == "direct_answer":
        return "direct_answer"
    if r == "use_existing_tool":
        return "use_existing_tool"
    if r == "code_run":
        return "executor"
    return "planner"


# Planner: LLM 거부·비규격 응답 시에도 결재 단계까지 진행하기 위한 폴백 계획
PLANNER_FALLBACK_PLAN_STEPS = [
    "1단계: 사용자의 특별한 요청에 따른 코드 작성",
    "2단계: 샌드박스 실행 및 결과 확인",
]


def _parse_planner_llm_lines(plan_text: str) -> list[str]:
    """LLM 계획 텍스트에서 단계 줄만 안전하게 추출 (한 줄씩 예외 방지)."""
    out: list[str] = []
    text = plan_text if isinstance(plan_text, str) else str(plan_text or "")
    for raw in text.split("\n"):
        ln = raw.strip()
        if not ln:
            continue
        try:
            first = ln[0]
            head_digit = first.isdigit()
            if "단계" in ln and (head_digit or ln.startswith("•") or ln.startswith("-")):
                out.append(ln)
            elif head_digit or ln.startswith("•") or ln.startswith("-"):
                out.append(ln)
        except (IndexError, TypeError):
            continue
    return out


def planner_node(state: AgentState, *, config: RunnableConfig) -> dict:
    """Planner: Qwen으로 계획 수립 → HITL interrupt"""
    print("[DEBUG] Planner: 진입")
    conf = config.get("configurable", {})
    bot = conf.get("bot")
    chat_id = str(conf.get("chat_id", ""))
    thread_id = str(conf.get("thread_id", ""))

    # 재개(Resume) 시: 캐시 또는 state에 계획이 있으면 LLM·메시지 생략 (중복 방지)
    plan_cid = extract_chat_id_from_thread(thread_id)
    with with_chat_lock(plan_cid) if plan_cid else contextlib.nullcontext():
        existing_plan = state.get("plan") or (_plan_cache.get(thread_id) if plan_cid else None)
        if existing_plan:
            if thread_id in _plan_cache:
                del _plan_cache[thread_id]
    if existing_plan:
        approval = interrupt({"plan": existing_plan, "status": "pending"})
        approval_str = str(approval).strip().lower() if approval else ""
        if "승인" in approval_str or approval_str == "승인":
            return {"plan": existing_plan, "approval_status": "approved"}
        return {"approval_status": "rejected"}

    try:
        print("[DEBUG] Planner: RAG(논문·도구) 검색 시작...")
        rag = get_chroma_rag_tool()
        session = get_session(chat_id)
        planner_session_ctx = session.get_recent_context(max_turns=2)
        rag_query = _extract_english_rag_query(state["user_request"], session_context=planner_session_ctx)
        rag_context = rag.search(rag_query, session_context=planner_session_ctx)
        tools_context = get_tool_rag_store().format_topk_block(state["user_request"], k=TOOL_RAG_TOP_K)
        print("[DEBUG] Planner: 로컬 Ollama 계획 생성 호출 (timeout≈120s)...")

        llm = get_planner_plan_llm()

        system_prompt = PLANNER_SYSTEM_BASE
        learnings = load_learnings()
        if learnings:
            system_prompt += PLANNER_LEARNINGS_BLOCK.format(
                learnings=learnings[:3000],
                trunc_note="...(이하 생략)" if len(learnings) > 3000 else "",
            )
        if "http" in (state.get("user_request") or "").lower():
            system_prompt += PLANNER_URL_SUFFIX

        prompt = planner_user_prompt(
            TOOL_RAG_TOP_K,
            tools_context,
            rag_context,
            session.get_context(),
            state["user_request"],
        )

        image_base64 = state.get("image_base64")
        content = _build_message_content(prompt, image_base64)

        plan_lines: list[str] = []
        plan_text = ""
        try:
            resp = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=content)])
            raw_content = getattr(resp, "content", None) if resp is not None else None
            plan_text = (raw_content if isinstance(raw_content, str) else str(raw_content or "")).strip()
            plan_lines = _parse_planner_llm_lines(strip_english_meta_sections(plan_text))
            # 영어 추론만 쓰고 단계 형식이 안 나왔거나, 단계가 영어면 한국어로 한 번만 재생성 (평가 v2 planner 실패 원인)
            if len(plan_lines) < 2 or needs_korean_retry("\n".join(plan_lines)):
                print("[DEBUG] Planner: 영어/비규격 계획 감지 → 한국어 재생성 1회", flush=True)
                retry_resp = llm.invoke(
                    [
                        SystemMessage(content=system_prompt),
                        HumanMessage(content=content),
                        AIMessage(content=plan_text or "(빈 응답)"),
                        HumanMessage(content=KOREAN_RETRY_NUDGE + " 형식: '1단계: …' 줄부터 시작."),
                    ]
                )
                rc = getattr(retry_resp, "content", None) if retry_resp is not None else None
                retry_text = (rc if isinstance(rc, str) else str(rc or "")).strip()
                retry_lines = _parse_planner_llm_lines(strip_english_meta_sections(retry_text))
                if len(retry_lines) >= 2 and not needs_korean_retry("\n".join(retry_lines)):
                    plan_text, plan_lines = retry_text, retry_lines
            if len(plan_lines) > 5:
                print(f"[WARN] Planner: 단계 {len(plan_lines)}개 → 상한 5개로 절단 (토큰/형식 방어)")
                plan_lines = plan_lines[:5]
        except Exception as parse_ex:
            print(
                f"[WARN] Planner LLM 호출 또는 응답 처리 중 예외 — 폴백 계획 사용: {parse_ex}\n{traceback.format_exc()}"
            )
            plan_lines = list(PLANNER_FALLBACK_PLAN_STEPS)

        if not plan_lines:
            # 규격 없는 장문 응답(거부·설명만 등)으로 단계 줄이 0개인 경우
            if plan_text:
                print("[WARN] Planner: 단계 형식 파싱 결과 없음(거부/비규격 응답 가능) — 폴백 계획 사용")
                plan_lines = list(PLANNER_FALLBACK_PLAN_STEPS)
            else:
                has_url = "http" in (state.get("user_request") or "").lower()
                plan_lines = (
                    ["1단계: URL 접근 파이썬 코드 작성 (requests, BeautifulSoup 등)", "2단계: 결과 확인 및 출력"]
                    if has_url
                    else ["1단계: 요청에 맞는 파이썬 코드 작성", "2단계: 실행 및 결과 확인"]
                )

        plan_display = "\n".join(f"• {p}" for p in plan_lines)
        msg = (
            f"📋 **계획을 세웠습니다.**\n\n{plan_display}\n\n"
            "실행할까요? **승인** 또는 **거절** 로 답장해 주세요."
        )

        sink = conf.get("bridge_plan_sink")
        if isinstance(sink, dict) and not bot:
            sink["last_plan_markdown"] = msg

        print(f"[DEBUG] Planner: 계획 {len(plan_lines)}단계 생성 완료, 텔레그램 전송 시도")
        if bot and chat_id:
            if _safe_telegram_send(bot, chat_id, msg, parse_mode="Markdown"):
                print("[DEBUG] Planner: 텔레그램 전송 성공")
            else:
                # Markdown 파싱 오류 등으로 본문이 아예 안 가는 경우 평문 재시도
                plain = msg.replace("**", "").replace("`", "")
                if _safe_telegram_send(bot, chat_id, plain, parse_mode=None):
                    print("[DEBUG] Planner: 텔레그램 평문 전송 성공 (Markdown 실패 후)")
                else:
                    print("[DEBUG] Planner: 텔레그램 전송 실패 (일시 오류)")

        with with_chat_lock(plan_cid) if plan_cid else contextlib.nullcontext():
            _plan_cache[thread_id] = plan_lines
    except Exception as e:
        print(f"❌ Planner 노드 오류: {e}\n{traceback.format_exc()}")
        err = f"Error: Planner: {type(e).__name__}: {e}"
        return {
            "agent_fatal_error": f"Planner: {type(e).__name__}: {e}",
            "approval_status": "rejected",
            "execution_result": err,
        }

    approval = interrupt({"plan": plan_lines, "status": "pending"})
    approval_str = str(approval).strip().lower() if approval else ""

    if "승인" in approval_str or approval_str == "승인":
        return {"plan": plan_lines, "approval_status": "approved"}
    return {"approval_status": "rejected"}


def planner_debate_node(state: AgentState) -> dict:
    """Planner Debate: 승인된 계획을 내부적으로 한 번 더 검토/보정.
    사용자에게는 토론 내용을 노출하지 않고, 개선된 plan만 다음 단계로 전달."""
    t0 = time.perf_counter()
    print("[DEBUG] PlannerDebate: 진입")
    if state.get("approval_status") != "approved":
        return {}

    original_plan = state.get("plan") or []
    user_request = (state.get("user_request") or "").strip()
    if not original_plan or not user_request:
        return {}

    try:
        llm = get_planner_plan_llm()
        plan_text = "\n".join(original_plan)

        critique_resp = llm.invoke(
            [
                SystemMessage(content=PLANNER_DEBATE_CRITIC_SYSTEM),
                HumanMessage(content=planner_debate_critic_user(user_request, plan_text)),
            ]
        )
        critique = (critique_resp.content or "").strip()

        revised_resp = llm.invoke(
            [
                SystemMessage(content=PLANNER_DEBATE_REVISE_SYSTEM),
                HumanMessage(
                    content=planner_debate_revise_user(user_request, plan_text, critique)
                ),
            ]
        )
        revised_text = (revised_resp.content or "").strip()

        revised_lines = []
        if revised_text:
            for ln in revised_text.split("\n"):
                ln = ln.strip()
                if not ln:
                    continue
                if "단계" in ln and (ln[0].isdigit() or ln.startswith("•") or ln.startswith("-")):
                    revised_lines.append(ln)
                elif ln[0].isdigit() or ln.startswith("•") or ln.startswith("-"):
                    revised_lines.append(ln)

        if not revised_lines:
            elapsed = time.perf_counter() - t0
            print(f"[DEBUG] PlannerDebate: 보정 없음 (소요 {elapsed:.2f}s)")
            return {"plan": original_plan}

        elapsed = time.perf_counter() - t0
        print(f"[DEBUG] PlannerDebate: 계획 보정 완료 ({len(revised_lines)}단계, 소요 {elapsed:.2f}s)")
        return {"plan": revised_lines}
    except Exception as e:
        print(f"❌ PlannerDebate 노드 오류: {e}\n{traceback.format_exc()}")
        err = f"Error: PlannerDebate: {type(e).__name__}: {e}"
        return {
            "plan": original_plan,
            "agent_fatal_error": f"PlannerDebate: {type(e).__name__}: {e}",
            "execution_result": err,
        }


def executor_node(state: AgentState) -> dict:
    """Executor: Groq(ChatGroq)로 코드 작성 및 exec/eval 실행. Groq 실패 시 로컬 base 폴백."""
    if state.get("approval_status") != "approved":
        return {"generated_code": "", "execution_result": "승인되지 않음"}
    fe = (state.get("agent_fatal_error") or "").strip()
    if fe:
        return {"generated_code": "", "execution_result": f"Error: {fe}"}

    try:
        is_code_run = state.get("route_type") == "code_run"
        if is_code_run:
            tools_context = ""
            rag_context = ""
        else:
            tools_context = get_tool_rag_store().format_topk_block(
                state.get("user_request") or "", k=TOOL_RAG_TOP_K
            )
            rag = get_chroma_rag_tool()
            if state.get("user_request"):
                rag_query = _extract_english_rag_query(state["user_request"], session_context="")
                rag_context = rag.search(rag_query, session_context="")[:500]
            else:
                rag_context = ""

        plan_str = "\n".join(f"{i+1}. {p}" for i, p in enumerate(state.get("plan", [])))
        error_hint = state.get("error_hint", "")
        user_request = state.get("user_request", "")
        image_base64 = state.get("image_base64")

        if is_code_run:
            prompt = executor_user_prompt_code_run(plan_str, user_request)
        else:
            prompt = executor_user_prompt_full(plan_str, user_request)

        if tools_context:
            prompt += executor_tools_append(TOOL_RAG_TOP_K, tools_context)
        if rag_context:
            prompt += executor_rag_append(rag_context)
        if error_hint:
            prompt += executor_error_append(error_hint)
        if _user_wants_intentional_exec_error(user_request):
            prompt += EXECUTOR_INTENTIONAL_SYNTAX_BLOCK
        prompt += EXECUTOR_USER_FOOTER_CODE_RUN if is_code_run else EXECUTOR_USER_FOOTER_FULL

        content = _build_message_content(prompt, image_base64)
        executor_system_prompt = EXECUTOR_SYSTEM_CODE_RUN if is_code_run else EXECUTOR_SYSTEM_FULL

        # Groq(코딩) → 로컬 base(get_planner_llm) 폴백. Groq 이 429·장애를 내면
        # 답변 실패 대신 base 가 받는다 (docs/experiments/prior_work.md §6: base 는
        # Groq 보다 나쁘지만 — 15.6% vs 0% 실패 — 아무 답도 못 주는 것보다는 낫다).
        # 파인튜닝(v6·v9)은 base 보다 나쁘므로 폴백에 쓰지 않는다.
        adopted: dict = {}
        raw = _invoke_llm_with_fallback(
            [SystemMessage(content=executor_system_prompt), HumanMessage(content=content)],
            fallback_msg="",  # 실패를 빈 문자열로 받아 사과문이 코드로 실행되지 않게 한다
            getters=(get_coding_groq_llm, get_planner_llm),
            adopted_out=adopted,
        )
        if not raw:
            raise RuntimeError("코딩 LLM 전부 실패 (Groq → 로컬 base)")
        print(
            f"[DEBUG] Executor: LLM={adopted.get('label')} getter={adopted.get('getter')} "
            f"fallback={adopted.get('fallback_used')}",
            flush=True,
        )
        # 펜스 변형·JSON {"code": ...} 래핑·<think> 잔여까지 벗김 (code_extract 참고)
        code, how = extract_python_code(raw)
        if how not in ("plain", "fence"):
            print(f"[DEBUG] Executor: 코드 추출 방식={how} (원문 {len(raw)}자 → {len(code)}자)")

        result = _run_code_sandbox(code)

        return {"generated_code": code, "execution_result": result}
    except Exception as e:
        print(f"❌ Executor 노드 오류: {e}\n{traceback.format_exc()}")
        err = f"Error: Executor: {type(e).__name__}: {e}"
        return {"generated_code": "", "execution_result": err}


def _truncate_error(log: str, max_chars: int = ERROR_LOG_MAX_CHARS) -> str:
    """에러 로그 압축: 마지막 N자만 전달"""
    if len(log) <= max_chars:
        return log
    return f"...(생략)...\n{log[-max_chars:]}"


def _is_result_irrelevant(user_request: str, execution_result: str) -> bool:
    """실행 결과가 사용자 요청과 무관한지 LLM으로 판단. (예: 구글 폼 요청했는데 매출 데이터 나옴)"""
    if not user_request.strip() or not execution_result.strip():
        return False
    try:
        llm = get_coding_groq_llm()
        resp = llm.invoke(
            [HumanMessage(content=monitor_irrelevance_check_human(user_request, execution_result))]
        )
        ans = (resp.content or "").strip().upper()
        return "FAIL" in ans
    except Exception:
        return False


def monitor_node(state: AgentState) -> dict:
    """Monitor(Groq): 실행 결과 감시 → 에러 시 error_hint와 함께 Executor로 (로그 압축).
    문법 에러 없어도, 실행 결과가 user_request와 무관하면 반려(Retry)."""
    result = state.get("execution_result", "")
    retry = state.get("retry_count", 0)
    max_retry = 1 if state.get("light_monitor") else 2
    user_request = state.get("user_request", "")

    is_error = _is_execution_failure(result)

    # 의도적 SyntaxError/오타 실행 요청: 에러 출력이 곧 성공이므로 재시도하지 않음
    if is_error and _user_wants_intentional_exec_error(user_request):
        print("[DEBUG] Monitor: 의도적 오류 실행 요청 → 재시도 생략")
        return {"content_irrelevant": False}

    # 1) 문법/런타임 에러 → 기존 로직: 에러 분석 후 재시도
    if is_error and retry < max_retry:
        truncated = _truncate_error(result)
        try:
            llm = get_coding_groq_llm()
            resp = llm.invoke(
                [
                    HumanMessage(
                        content=monitor_error_analysis_human(
                            truncated, state.get("generated_code", "") or ""
                        )
                    )
                ]
            )
            hint = resp.content.strip() if resp.content else "재시도"
        except Exception as ex:
            print(f"❌ Monitor(LLM 분석) 오류: {ex}\n{traceback.format_exc()}")
            hint = f"Monitor LLM 오류: {ex}. 코드를 점검해 재시도하세요."
        return {"retry_count": retry + 1, "error_hint": hint}

    # 2) 에러 없음 → 실행 결과가 user_request와 관련 있는지 검수 (code_run 경로는 생략)
    if (
        not is_error
        and retry < max_retry
        and not state.get("light_monitor")
        and _is_result_irrelevant(user_request, result)
    ):
        try:
            llm = get_coding_groq_llm()
            resp = llm.invoke(
                [HumanMessage(content=monitor_content_irrelevant_retry_human(user_request, result))]
            )
            hint = (resp.content or "요청과 무관한 결과. 올바른 주제로 다시 코딩하라.").strip()
        except Exception as ex:
            print(f"❌ Monitor(관련성 검수) 오류: {ex}\n{traceback.format_exc()}")
            hint = f"Monitor 검수 LLM 오류: {ex}"
        return {"retry_count": retry + 1, "error_hint": hint, "content_irrelevant": True}

    return {"content_irrelevant": False}  # 성공 시 플래그 초기화


def route_after_monitor(state: AgentState) -> Literal["executor", "__end__"]:
    user_request = state.get("user_request", "")
    result = state.get("execution_result", "")
    retry = state.get("retry_count", 0)
    is_error = _is_execution_failure(result)
    content_irrelevant = state.get("content_irrelevant", False)
    # 의도적 SyntaxError 시나리오: Monitor가 재시도를 막아도 retry 카운트는 0이라
    # 아래 분기만 보면 다시 executor로 가버림 → 한 번 더 돌며 '고쳐진' 성공 출력이 나올 수 있음.
    if is_error and _user_wants_intentional_exec_error(user_request):
        return "__end__"
    if (is_error or content_irrelevant) and retry < 2:
        return "executor"
    return "__end__"


def route_after_planner(state: AgentState) -> Literal["planner_debate", "executor", "__end__"]:
    """승인 후: 의도적 오류·트리비얼 코딩은 planner_debate(Ollama 2회) 생략 → 바로 executor."""
    if state.get("approval_status") != "approved":
        return "__end__"
    user_request = state.get("user_request", "")
    if _user_wants_intentional_exec_error(user_request):
        print("[DEBUG] route_after_planner: 의도적 오류 실행 요청 → planner_debate 생략, executor로")
        return "executor"
    if _skip_planner_debate_for_fast_path(user_request):
        print("[DEBUG] route_after_planner: 트리비얼 코딩 요청 → planner_debate 생략, executor로")
        return "executor"
    return "planner_debate"
