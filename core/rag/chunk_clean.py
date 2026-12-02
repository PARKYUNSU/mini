"""컨텍스트 본문 청크에서 참고문헌 · Keywords 구간을 뺀다 (RAG_CHUNK_CLEAN, P4 12-02).

P4 진단: 초록 뒤에 붙는 본문 청크가 참고문헌 목록(D02) · Keywords(W02)라 답 · 결론이 쓸 내용이 없었다.
검색은 그대로 두고, 청크 글에서 그 구간만 지운다. 다 지워지면 빈 문자열(초록만 남는다).
"""
from __future__ import annotations

import os
import re

__all__ = ["chunk_clean_active", "clean_chunk"]

# 참고문헌 항목 한 줄: "- [59] Jiannan Wang, …" · "[12] A. Author. 2020. Title." · "Proceedings of …" · "arXiv preprint arXiv:…"
_REF_LINE = re.compile(
    r"^\s*(?:[-*]\s*)?\[\d{1,3}\]\s+\S"
    r"|arXiv preprint|^\s*(?:[-*]\s*)?_?Proceedings of\b|\bIn\s+_?Proceedings\b|\(eds?\.\)|_Proceedings of the \d+"
    r"|^\s*(?:[-*]\s*)?[A-Z][\w'’\-]+,\s+(?:[A-Z]\.\s*)+.*\b(?:19|20)\d{2}\b",
)
_REF_HEAD = re.compile(r"^\s*#*\s*\**\s*(?:\d+\.?\s*)?(?:References|Bibliography|참고\s*문헌)\s*\**\s*$", re.I)
_KW_HEAD = re.compile(r"^\s*#*\s*\**\s*(?:Keywords|Key\s*words|Index\s+Terms|CCS\s+Concepts)\b", re.I)
_HEAD = re.compile(r"^\s*#{1,6}\s|^\s*\*\*\s*\d+(?:\.\d+)*\s*\*\*")


def chunk_clean_active() -> bool:
    return os.getenv("RAG_CHUNK_CLEAN", "0").strip() == "1"


def clean_chunk(text: str) -> str:
    """참고문헌 머리 뒤 전부 · 참고문헌 항목 줄 · Keywords 구간(다음 머리까지)을 지운다."""
    out: list[str] = []
    skip_kw = False
    for ln in (text or "").split("\n"):
        if _REF_HEAD.match(ln):
            break
        if _KW_HEAD.match(ln):
            skip_kw = True
            # "Keywords: a, b" 한 줄 꼴이면 그 줄만, "## **Keywords**" 머리면 다음 머리까지
            if re.search(r"keywords?\s*\**\s*[:—–-]\s*\S", ln, re.I):
                skip_kw = False
            continue
        if skip_kw:
            if _HEAD.match(ln):
                skip_kw = False
            else:
                continue
        if _REF_LINE.search(ln):
            continue
        out.append(ln)
    cleaned = "\n".join(out).strip()
    return cleaned if re.search(r"[A-Za-z가-힣]{3}", cleaned) else ""
