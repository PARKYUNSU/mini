"""/papers 명령: 저장 논문 수 · 최신 10편을 메시지로, 전체 목록을 파일로 보낸다 (chromadb 미사용)."""

from __future__ import annotations

import io
import json

from core.rag.bm25_index import _jsonl_files, _normalize_pid


def stored_papers() -> list[tuple[str, str]]:
    """(paper_id, 제목) 최신순. 검색 색인과 같은 파일(processed/ 포함)을 읽고 버전만 다른 논문은 하나로 센다."""
    titles: dict[str, str] = {}
    for path in _jsonl_files():
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                pid = _normalize_pid(d.get("paper_id") or "")
                if pid:
                    titles.setdefault(pid, " ".join((d.get("title") or "(제목 없음)").split()))
    return sorted(titles.items(), reverse=True)


def send_paper_list(bot, message) -> None:
    """메시지로 다 보내면 200통이 넘어 전체 목록은 텍스트 파일 하나로 보낸다."""
    papers = stored_papers()
    if not papers:
        bot.reply_to(message, "저장된 논문이 없습니다.")
        return
    lines = [f"📚 저장된 논문 {len(papers):,}편 (전체 목록은 파일로 보냅니다)", "", f"최신 {min(10, len(papers))}편"]
    lines += [f"{i}. {title} [{pid}]" for i, (pid, title) in enumerate(papers[:10], 1)]
    bot.reply_to(message, "\n".join(lines)[:4000])
    doc = io.BytesIO("".join(f"{pid}\t{title}\n" for pid, title in papers).encode("utf-8"))
    doc.name = "papers.txt"
    bot.send_document(message.chat.id, doc)
