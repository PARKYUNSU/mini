"""
ChromaDB 인벤토리 조회. DB에 저장된 논문 목록을 확인하는 전용 도구.
사용자가 "DB에 뭐 있어?", "어떤 논문이 저장되어 있어?", "목록 보여줘"라고 질문할 때 사용.
검색 색인(BM25)의 논문 목록으로 센다 — Chroma 는 청크 단위라 논문을 세는 데 몇 분 걸리고,
두 목록은 같다(12-24 확인: 9,415편, 차이 0).
"""


def run(user_request: str) -> str:
    """저장된 논문 수와 최신 논문 10편 반환."""
    try:
        from core.rag.bm25_index import get_bm25_searcher

        papers = get_bm25_searcher().list_papers()
        if not papers:
            return "현재 데이터베이스가 비어 있습니다."
        latest = sorted(papers, key=lambda p: p["paper_id"], reverse=True)[:10]
        lines = [f"✅ 현재 DB에 총 {len(papers):,}편의 논문이 있습니다.", "", f"[최신 논문 {len(latest)}편]"]
        lines += [f"{i}. {p['title'] or '(제목 없음)'} [{p['paper_id']}]" for i, p in enumerate(latest, 1)]
        if len(papers) > len(latest):
            lines += ["", f"... (외 {len(papers) - len(latest):,}편 더 있음)"]
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001 — 조회 실패를 '비어 있음'으로 말하면 안 된다
        return f"DB 목록 조회 중 에러 발생: {e}"
