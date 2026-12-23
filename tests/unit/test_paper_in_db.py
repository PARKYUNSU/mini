"""arXiv 번호로 DB 에 있는지 묻는 질문 (12-23 J176: 링크 규칙이 planner 로 보내 코드 생성이 실패)."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.graph.agent_nodes import _run_tool_on_host
from core.graph.agent_router_rules import RouterStep1Deps, router_step1_hard_rules

_ROOT = Path(__file__).resolve().parents[2]
_DEPS = RouterStep1Deps(
    agent_tools_dir=_ROOT / "tools" / "runtime" / "agent_tools" / "agent_tools",
    get_paper_mode=lambda _cid: False,
    resolve_recent_tool=lambda _a, _b: None,
)


def _tool(msg: str) -> str | None:
    return (router_step1_hard_rules(msg, msg.lower(), "x", _DEPS) or {}).get("used_tool_name")


@pytest.mark.parametrize("msg", [
    "https://arxiv.org/pdf/2612.25603\n\n이거 논문 우리 db에 있는지 확인해줘",
    "https://arxiv.org/abs/2612.25603v2 DB에 있어? 확인해 줘",
    "2511.05991 우리 디비에 들어 있나?",
    "우리db에 2511.05991v2 있어?",
    "2511.05991 이 논문 저장돼 있어?",
    "2511.05991 db에 수집됐는지 확인해줘",
    "2511.05991 DB에 논문이 존재하는지 봐줘",
])
def test_routes_to_paper_in_db(msg):
    assert _tool(msg) == "paper_in_db"


@pytest.mark.parametrize("msg", [
    "https://arxiv.org/pdf/2612.25603 요약해줘",
    "db에 있는 2511.05991 논문 요약해줘",
    "https://example.com/db 이 페이지에 뭐가 있는지 확인해줘",
    "https://example.com/arxiv-db/2612.25603 이거 읽을 수 있어?",
    "우리 db에 RAG 논문 있어?",
    # 내용 질문 (12-24 검토: '수집' · '데이터베이스' 낱말만으로 가로챘다)
    "2511.05991 저자가 데이터를 어떻게 수집했는지 확인해줘",
    "2511.05991 의 데이터 수집 방법에 한계가 있어?",
    "2511.05991 에서 쓴 데이터베이스는 뭐가 있어?",
    "2511.05991 에서 데이터가 어디에 저장돼 있어?",
    "db에 있는 2511.05991 논문 한계가 뭐야?",
    "edit JOB-AB12 prompt 2511.05991 db에 있는지 확인해줘",
])
def test_other_requests_keep_their_route(msg):
    assert _tool(msg) != "paper_in_db"


def test_schedule_request_is_registered_not_answered_once():
    msg = "매일 9시에 2511.05991 db에 있는지 확인해줘"
    assert _tool(msg) == "schedule_add_job"
    out = router_step1_hard_rules(msg, msg.lower(), "x", _DEPS, is_scheduled=True) or {}
    assert out.get("used_tool_name") == "paper_in_db"


class _Col:
    def get(self, where, limit, include):
        hit = "2511.05991v1" in where["paper_id"]["$in"]
        return {"metadatas": [{"title": "Ontology KG"}] if hit else []}


def test_reports_found_and_missing(monkeypatch):
    import core.config.chroma_client as cc

    monkeypatch.setattr(cc, "make_chroma_client", lambda _p: type("C", (), {"get_collection": lambda self, _n: _Col()})())
    out = _run_tool_on_host("paper_in_db", "2511.05991 이랑 2612.25603v1 db에 있어?")
    assert out == "✅ 2511.05991: DB에 있습니다. Ontology KG\n❌ 2612.25603: DB에 없습니다."


def test_lookup_failure_is_not_reported_as_missing(monkeypatch):
    import core.config.chroma_client as cc

    def boom(_p):
        raise ConnectionError("refused")

    monkeypatch.setattr(cc, "make_chroma_client", boom)
    out = _run_tool_on_host("paper_in_db", "2612.25603 db에 있어?")
    assert "알 수 없습니다" in out and "없습니다." not in out
