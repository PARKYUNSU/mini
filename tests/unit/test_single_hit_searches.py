"""한 편만 묻는 논문 질문도 검색한다 (12-24: 검색 대신 저장 목록 앞 5,500자를 근거로 줘 DB 에 있는 LightRAG 를 없다고 답했다)."""
from __future__ import annotations

import pytest

import core.graph.agent_nodes as agent_nodes
from core.graph.agent_router_rules import asks_any_paper


class _Searched(BaseException):
    """검색까지 왔으면 멈춘다 (노드의 except Exception 에 안 잡히게)."""


@pytest.mark.parametrize("msg", [
    "그래프 신경망 논문 하나만 알려줘",
    "LightRAG 논문 자세히 알려줘",
])
def test_single_paper_request_is_searched(monkeypatch, msg):
    class Rag:
        def search(self, query, **_kw):
            raise _Searched(query)

    monkeypatch.setattr(agent_nodes, "get_chroma_rag_tool", lambda: Rag())
    monkeypatch.setattr(agent_nodes, "_extract_english_rag_query", lambda *_a, **_kw: "english query")
    with pytest.raises(_Searched):
        agent_nodes.direct_answer_node(
            {"user_request": msg, "router_choice": "B", "route_type": "direct_answer"},
            config={"configurable": {"chat_id": "single_hit_test", "bot": None}},
        )


ANY = [
    "논문 아무거나 하나 알려줘",
    "논문 아무거나 재밌는거 하나 알려줘",
    "랜덤으로 논문 하나 검색해줘",
    "아무 논문이나 하나 요약해 줘",
    "우리 DB에 저장된 논문 중에 한 편만 골라줘",
]


@pytest.mark.parametrize("msg", ANY)
def test_any_paper_picks_one_from_db(monkeypatch, msg):
    asked = []

    class Bm25:
        def list_papers(self):
            return [{"paper_id": "2410.05779", "title": "LightRAG: Simple and Fast"}]

    def extract(question, **_kw):
        asked.append(question)
        raise _Searched

    monkeypatch.setattr(agent_nodes, "get_bm25_searcher", lambda: Bm25())
    monkeypatch.setattr(agent_nodes, "_extract_english_rag_query", extract)
    config = {"configurable": {"chat_id": "single_hit_test", "bot": None}}
    route = agent_nodes.router_node({"user_request": msg}, config=config)
    assert (route["route_type"], route["router_choice"]) == ("direct_answer", "B")
    with pytest.raises(_Searched):
        agent_nodes.direct_answer_node({"user_request": msg, **route}, config=config)
    assert asked == ["LightRAG: Simple and Fast 논문 설명해줘"]


@pytest.mark.parametrize("msg", [
    "그래프 신경망 논문 하나만 알려줘",
    "추천 시스템 논문 하나만 알려줘",
    "검색 논문 한 편만 소개해줘",
    "랜덤 포레스트 논문 하나 알려줘",
    "그 중 아무 논문이나 하나 설명해줘",
    "매일 9시에 논문 아무거나 하나 알려줘",
    "저장된 논문 목록 보여줘",
    "논문 알려줘",
])
def test_topic_followup_schedule_and_list_are_not_any_paper(msg):
    assert not asks_any_paper(msg)
