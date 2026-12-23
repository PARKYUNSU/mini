"""
arXiv 번호나 링크로 논문이 우리 DB(Chroma)에 있는지 확인.
사용자가 "https://arxiv.org/pdf/2612.25603 이거 우리 db에 있어?"라고 질문할 때 사용.
"""

import re


def run(user_request: str) -> str:
    """질문 속 arXiv 번호마다 있음/없음과 제목을 반환."""
    from core.config.agent_config import CHROMA_DB_DIR, COLLECTION_NAME
    from core.config.chroma_client import make_chroma_client
    from core.graph.agent_router_rules import _ARXIV_ID
    from core.rag.agent_chroma_rag import _paper_id_version_candidates

    ids = list(dict.fromkeys(_ARXIV_ID.findall(user_request)))
    if not ids:
        return "arXiv 번호를 찾지 못했습니다. 2612.25603 같은 번호나 링크를 보내 주세요."
    try:
        col = make_chroma_client(CHROMA_DB_DIR).get_collection(COLLECTION_NAME)
        lines = []
        for pid in ids:
            got = col.get(where={"paper_id": {"$in": _paper_id_version_candidates(pid)}}, limit=1, include=["metadatas"])
            metas = got.get("metadatas") or []
            lines.append(f"✅ {pid}: DB에 있습니다. {metas[0].get('title') or ''}".rstrip() if metas else f"❌ {pid}: DB에 없습니다.")
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001 — 조회 실패를 '없음'으로 말하면 안 된다
        return f"DB 확인 중 오류가 나서 있는지 알 수 없습니다: {type(e).__name__}: {e}"
