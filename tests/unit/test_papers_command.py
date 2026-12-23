"""/papers 명령 (12-24: 파일 하나만 읽어 9,415편 중 4,490편만 107통으로 나눠 보냈다)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import core.rag.bm25_index as bm
from apps.telegram_bot.paper_list_light import send_paper_list


class _Bot:
    def __init__(self):
        self.texts, self.docs = [], []

    def reply_to(self, _message, text):
        self.texts.append(text)

    def send_document(self, _chat_id, doc):
        self.docs.append((doc.name, doc.read().decode("utf-8")))


_MSG = SimpleNamespace(chat=SimpleNamespace(id=1))


def _write(path, rows):
    path.parent.mkdir(exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "\n{broken\n")


def test_sends_count_latest_and_full_list_file(tmp_path, monkeypatch):
    monkeypatch.setattr(bm, "RAW_DATA_QUEUE_DIR", tmp_path)
    _write(tmp_path / "processed" / "crawled_papers_1.jsonl",
           [{"paper_id": f"2501.{n:05d}v1", "title": f"Old\n {n}"} for n in range(1, 12)])
    _write(tmp_path / "crawled_papers.jsonl", [{"paper_id": "2501.00001v2", "title": "dup"}, {"paper_id": "2612.00001v1", "title": "New"}])
    bot = _Bot()
    send_paper_list(bot, _MSG)
    assert len(bot.texts) == 1 and "12편" in bot.texts[0] and "1. New [2612.00001]" in bot.texts[0]
    name, body = bot.docs[0]
    assert name == "papers.txt" and len(body.splitlines()) == 12 and "2501.00001\tOld 1\n" in body


def test_empty_db_sends_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(bm, "RAW_DATA_QUEUE_DIR", tmp_path)
    bot = _Bot()
    send_paper_list(bot, _MSG)
    assert bot.texts == ["저장된 논문이 없습니다."] and not bot.docs
