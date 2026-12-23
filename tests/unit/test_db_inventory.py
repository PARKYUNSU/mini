"""DB 목록 도구 (12-24: 없는 폴더를 봐서 늘 '비어 있습니다' 라고 답했다)."""
from __future__ import annotations

import json

import pytest

import core.rag.bm25_index as bm
from core.graph.agent_nodes import _run_tool_on_host


@pytest.fixture
def queue(tmp_path, monkeypatch):
    monkeypatch.setattr(bm, "RAW_DATA_QUEUE_DIR", tmp_path)
    bm.invalidate_bm25_searcher()
    yield tmp_path
    bm.invalidate_bm25_searcher()


def _write(path, ids):
    path.parent.mkdir(exist_ok=True)
    path.write_text("".join(json.dumps({"paper_id": i, "title": f"Paper {i}", "abstract": "text"}) + "\n" for i in ids))


def test_counts_processed_and_current_files_without_duplicate_versions(queue):
    _write(queue / "processed" / "crawled_papers_1.jsonl", [f"2501.{n:05d}v1" for n in range(1, 11)])
    _write(queue / "crawled_papers.jsonl", ["2501.00001v2", "2612.00001v1"])
    out = _run_tool_on_host("chromadb_db_inventory", "DB 목록 보여줘")
    assert "총 11편" in out and "1. Paper 2612.00001v1 [2612.00001]" in out and "외 1편" in out


def test_empty_db(queue):
    assert _run_tool_on_host("chromadb_db_inventory", "DB 목록 보여줘") == "현재 데이터베이스가 비어 있습니다."


def test_failure_is_not_reported_as_empty(monkeypatch):
    def boom():
        raise OSError("disk")

    monkeypatch.setattr(bm, "get_bm25_searcher", boom)
    out = _run_tool_on_host("chromadb_db_inventory", "DB 목록 보여줘")
    assert "에러" in out and "비어" not in out
