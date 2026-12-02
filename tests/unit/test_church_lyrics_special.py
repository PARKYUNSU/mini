import pytest

from apps.church_lyrics import special

pytestmark = pytest.mark.unit


def _rt(s):
    return [{"plain_text": s, "text": {"content": s}}] if s else []


def _page(**kw):
    p = {"곡 제목": {"type": "title", "title": _rt(kw.get("title", ""))},
         "팀": {"type": "rich_text", "rich_text": _rt(kw.get("team", ""))},
         "담당자": {"type": "rich_text", "rich_text": []},
         "인원": {"type": "number", "number": kw.get("n")}, "마이크 수": {"type": "number", "number": kw.get("mic")},
         "반주": {"type": "select", "select": {"name": kw["acc"]} if kw.get("acc") else None},
         "연습 시간": {"type": "rich_text", "rich_text": []},
         "유튜브 송출": {"type": "select", "select": {"name": "송출 안 함"}},
         "카메라 요청": {"type": "rich_text", "rich_text": _rt(kw.get("cam", ""))},
         "기타 요청": {"type": "rich_text", "rich_text": []},
         "음원·악보": {"type": "files", "files": [{}]}, "링크": {"type": "url", "url": None},
         "날짜": {"type": "date", "date": {"start": "2026-12-13"}},
         "방송팀 확인": {"type": "checkbox", "checkbox": False}}
    return {"id": "x", "url": "u", "properties": p}


def test_lines_skip_empty_and_show_status():
    out = special.lines(_page(title="우린 주를 만나고", team="카라르", n=12, mic=12, acc="MR", cam="풀샷"))
    assert out == ["🎤 우린 주를 만나고 — 카라르", "인원 12명 · 마이크 12개 · 반주 MR · 유튜브 송출 안 함",
                   "카메라 요청: 풀샷", "음원·악보: 파일 1개", "⬜ 방송팀 확인 전"]
    assert special._txt(_page(), "날짜") == "2026-12-13"


def test_block_text_matches_local_compare():
    blk = special._block(__import__("datetime").date(2026, 12, 13), [_page(title="곡", team="팀")])
    assert special._local(blk["callout"]["rich_text"]) == "[자동 특송] 12/13 특송 1건"
    assert special._local(blk["callout"]["children"][0]["paragraph"]["rich_text"]) == "🎤 곡 — 팀"


def test_hub_line_short():
    p = _page(title="우린 주를 만나고", team="카라르", mic=12, acc="MR")
    assert special._hub_line(p) == "12/13 · 우린 주를 만나고 — 카라르 · 마이크 12 · MR ⬜"
