from datetime import date, datetime

import pytest

from apps.church_lyrics import bulletin
from apps.church_lyrics.setlist import Song

pytestmark = pytest.mark.unit
SUN = date(2026, 12, 13)


def page(title, created, start=None, end=None, kind="광고", weekly=False, order=None, body="", off=False):
    rt = lambda s: {"type": "rich_text", "rich_text": [{"plain_text": s, "text": {"content": s}}] if s else []}  # noqa: E731
    dt = lambda s: {"type": "date", "date": {"start": s} if s else None}  # noqa: E731
    return {"created_time": created, "properties": {
        "제목": {"type": "title", "title": [{"plain_text": title, "text": {"content": title}}]},
        "내용": rt(body), "종류": {"type": "select", "select": {"name": kind}},
        "시작 주일": dt(start), "끝 주일": dt(end), "매주": {"type": "checkbox", "checkbox": weekly},
        "순서": {"type": "number", "number": order}, "주보 제외": {"type": "checkbox", "checkbox": off}}}


def test_deadline_default_is_saturday_midnight(monkeypatch):
    monkeypatch.delenv("CHURCH_BULLETIN_DEADLINE_HOURS", raising=False)
    assert bulletin.deadline(SUN).isoformat() == "2026-12-12T00:00:00+09:00"


def test_window_pushes_late_requests_to_next_week(monkeypatch):
    monkeypatch.delenv("CHURCH_BULLETIN_DEADLINE_HOURS", raising=False)
    # 금 23:00(KST) 신청 → 이번 주, 토 01:00(KST) 신청 → 다음 주
    assert bulletin.window(page("a", "2026-12-11T14:00:00.000Z", "2026-12-13"))[0] == SUN
    assert bulletin.window(page("b", "2026-12-11T16:00:00.000Z", "2026-12-13"))[0] == date(2026, 12, 20)
    # 시작 주일 없으면 다음 주일, 끝 없으면 한 주, 매주면 끝없음
    assert bulletin.window(page("c", "2026-12-08T01:00:00.000Z")) == (SUN, SUN)
    assert bulletin.window(page("d", "2026-12-01T01:00:00.000Z", weekly=True))[1] == bulletin.FAR


def test_notices_order_split_and_exclude(monkeypatch):
    monkeypatch.delenv("CHURCH_BULLETIN_DEADLINE_HOURS", raising=False)
    old = "2026-12-01T01:00:00.000Z"
    pages = [page("헌금", old, weekly=True, order=99), page("새 광고", "2026-12-08T01:00:00.000Z"),
             page("환영", old, weekly=True, order=1), page("지난 광고", old, "2026-12-06"),
             page("뺀 광고", old, weekly=True, off=True), page("12월 20일 연합예배", old, end="2026-12-20", kind="공동체 일정")]
    ads, events = bulletin.notices(SUN, pages)
    assert [bulletin.special._txt(p, "제목") for p in ads] == ["환영", "새 광고", "헌금"]
    assert [bulletin.special._txt(p, "제목") for p in events] == ["12월 20일 연합예배"]


def test_copy_text_follows_hwp_order():
    ads = [page("엎드림 기도회", "2026-12-01T01:00:00.000Z", body="- 일시: 금 8시 30분\n- 장소: 벤처룸")]
    songs = [Song("예수 우리 왕이여"), Song("낮은 곳으로", role="설교 후 찬양")]
    text = bulletin.copy_text(None, songs, ads, [])
    assert "[예배 순서]\n찬양\t\n기도\t" in text
    assert "1. 예수 우리 왕이여\n* 설교 후 찬양 – 낮은 곳으로" in text
    assert text.endswith("[광고]\n1. 엎드림 기도회\n- 일시: 금 8시 30분\n- 장소: 벤처룸")


def test_events_sorted_by_last_sunday(monkeypatch):
    monkeypatch.delenv("CHURCH_BULLETIN_DEADLINE_HOURS", raising=False)
    old = "2026-12-01T01:00:00.000Z"
    pages = [page("25일", old, end="2026-12-20", kind="공동체 일정"), page("13일", old, end="2026-12-13", kind="공동체 일정")]
    assert [bulletin.special._txt(p, "제목") for p in bulletin.notices(SUN, pages)[1]] == ["13일", "25일"]


def test_prefill_copies_repeating_cells_from_last_week(monkeypatch):
    rt = lambda v: {"type": "rich_text", "rich_text": [{"plain_text": v, "text": {"content": v}}] if v else []}  # noqa: E731
    last = {"properties": {"찬양": rt("레브워십"), "설교": rt("유성현 목사"), "기도": rt("안수진 자매"), "축도": rt("")}}
    now = {"properties": {"찬양": rt(""), "설교": rt("손님 목사"), "자막 원고": {"files": []}}}
    monkeypatch.setattr(bulletin.notion, "query", lambda db, body=None, limit=None: [last])
    monkeypatch.setattr(bulletin, "_bulletin_db", lambda: "db")
    monkeypatch.delenv("NOTION_SPECIAL_DB_ID", raising=False)
    got = {k: v["rich_text"][0]["text"]["content"] for k, v in bulletin.prefill(now, SUN).items()}
    assert got == {"찬양": "레브워십"}  # 기도는 매주 바뀌는 칸이라 안 가져오고, 사람이 쓴 설교는 그대로


def test_alert_new_seeds_then_alerts(monkeypatch, tmp_path):
    monkeypatch.setattr(bulletin, "NOTICE_SEEN", str(tmp_path / "seen.txt"))
    sent = []
    monkeypatch.setattr(bulletin.roster, "notify", sent.append)
    monkeypatch.setattr(bulletin.notion, "call", lambda *a, **k: {"url": "u"})
    monkeypatch.setattr(bulletin, "_notice_db", lambda: "db")
    a = page("헌금", "2026-12-01T01:00:00.000Z", weekly=True); a["id"] = "a"
    b = page("새 모임", "2026-12-08T01:00:00.000Z"); b["id"] = "b"
    assert bulletin.alert_new([a]) == [] and sent == []          # 처음엔 기억만
    assert bulletin.alert_new([a, b]) == ["b"]
    assert "새 모임 (이름 없음) · 12/13 주보" in sent[0]
    assert bulletin.alert_new([a, b]) == []


def test_copy_text_adds_link_only_when_not_in_body():
    a = page("모임", "2026-12-01T01:00:00.000Z", body="신청: https://x.y/1")
    a["properties"]["링크"] = {"type": "url", "url": "https://x.y/1"}
    b = page("콘서트", "2026-12-01T01:00:00.000Z", body="오후 5시")
    b["properties"]["링크"] = {"type": "url", "url": "https://x.y/2"}
    text = bulletin.copy_text(None, [], [a, b], [])
    assert text.count("https://x.y/1") == 1 and "- 링크: https://x.y/2" in text


def test_qr_name_changes_with_link():
    assert bulletin.qr_name("https://a") != bulletin.qr_name("https://b")
    assert bulletin.qr_name("https://a").endswith(".png")


def test_qr_link_from_field_or_first_url_in_body():
    a = page("기도회", "2026-12-01T01:00:00.000Z", body="- 신청: https://bit.ly/엎드림기도회기도신청서\n- 장소: 벤처룸")
    assert bulletin.qr_link(a) == "https://bit.ly/" + bulletin.urllib.parse.quote("엎드림기도회기도신청서")
    a["properties"]["링크"] = {"type": "url", "url": "https://x.y/form"}
    assert bulletin.qr_link(a) == "https://x.y/form"
    assert bulletin.qr_link(page("환영", "2026-12-01T01:00:00.000Z", body="B2 입구")) == ""


def test_body_lines_splits_one_line_form_answer():
    assert bulletin.body_lines("날짜 : 27년 1월 11일 장소 : 드림홀 3층 대상 : 00또래 누구나") == [
        "날짜 : 27년 1월 11일", "장소 : 드림홀 3층", "대상 : 00또래 누구나"]
    assert bulletin.body_lines("- 일시: 금 8시 - 장소: 벤처룸 - 신청: https://bit.ly/x") == [
        "- 일시: 금 8시", "- 장소: 벤처룸", "- 신청: https://bit.ly/x"]
    assert bulletin.body_lines("한 줄\n두 줄") == ["한 줄", "두 줄"]          # 줄이 있으면 그대로
    assert bulletin.body_lines("예배 후 B2 입구에서 만나요") == ["예배 후 B2 입구에서 만나요"]
    assert bulletin.body_lines("계좌번호: 하나 168-22 / 예금주: 교회") == ["계좌번호: 하나 168-22", "예금주: 교회"]


def test_due_text_reads_friday_2359(monkeypatch):
    monkeypatch.delenv("CHURCH_BULLETIN_DEADLINE_HOURS", raising=False)
    assert bulletin.due_text(SUN) == "12/11(금) 오후 11:59"
    monkeypatch.setenv("CHURCH_BULLETIN_DEADLINE_HOURS", "12")   # 12-08 운영 값: 토 오전 11:59 까지
    assert bulletin.due_text(SUN) == "12/12(토) 오전 11:59"
    assert bulletin.deadline(SUN).isoformat() == "2026-12-12T12:00:00+09:00"


def test_web_item_html_escapes_and_links():
    from apps.church_lyrics import bulletin
    ad = {"properties": {"광고 제목": {"type": "title", "title": [{"plain_text": "A<B"}]},
                         "내용": {"type": "rich_text", "rich_text": [{"plain_text": "신청: https://bit.ly/x"}]}}}
    item = bulletin.web_item(date(2026, 12, 20), [ad], [])
    assert item["slug"] == "2026-12-20" and item["title"] == "12/20 주보"
    assert "<strong>1. A&lt;B</strong>" in item["html"]
    assert '<a href="https://bit.ly/x">https://bit.ly/x</a>' in item["html"]


def test_thumb_split_and_accent():
    from apps.church_lyrics import thumb
    assert thumb.split("꿈꾸던 어른이 되었나요?") == ["꿈꾸던 어른이", "되었나요?"]
    assert thumb.split("새로운\n한 해") == ["새로운", "한 해"] and thumb.split("은혜") == ["은혜"]
    cut = lambda t, a="": t[slice(*thumb.accent_span(t, a))]  # noqa: E731
    assert cut("꿈꾸던 어른이 되었나요?") == "되었나요"
    assert cut("사람들의 새로운 한 해", "한 해") == "한 해"
    assert cut("사람들의 새로운 한 해", "없는 말") == "해"


def test_ensure_thumb_only_when_needed(monkeypatch):
    rt = lambda v: {"type": "rich_text", "rich_text": [{"plain_text": v}] if v else []}  # noqa: E731
    files = {"type": "files", "files": []}
    props = {"설교 제목": rt("은혜"), "성경": rt(""), "설교": rt("유성현 목사"), "강조어": rt(""), "썸네일": files}
    sent = []
    monkeypatch.setattr(bulletin, "row", lambda day: {"id": "p", "properties": props})
    monkeypatch.setattr(bulletin, "_upload_png", lambda name, data: "fid")
    monkeypatch.setattr(bulletin.thumb, "render", lambda *a: b"png")
    monkeypatch.setattr(bulletin.notion, "call", lambda m, p, body: sent.append(body["properties"]["썸네일"]["files"][0]["name"]))
    assert not bulletin.ensure_thumb(SUN)            # 성경이 비면 안 만듦
    props["성경"] = rt("시편 23:1-6")
    assert bulletin.ensure_thumb(SUN)
    files["files"] = [{"name": sent[-1]}]
    assert not bulletin.ensure_thumb(SUN)            # 같은 내용이면 그대로
    props["강조어"] = rt("은")
    assert bulletin.ensure_thumb(SUN) and sent[-1] != sent[0]  # 바뀌면 다시
    files["files"] = [{"name": "직접 만든 것.png"}]
    assert not bulletin.ensure_thumb(SUN) and len(sent) == 2   # 사람이 올린 그림은 안 덮음


def test_thumb_render_fits_notion_limit():
    pytest.importorskip("PIL")
    from apps.church_lyrics import thumb
    png = thumb.render(SUN, "하나님 나라를 먼저 구하는 사람들의 아주 길고 긴 새로운 한 해", "시편 23:1-6", "유성현 목사", "한 해")
    assert png[:4] == b"\x89PNG" and len(png) < 5 * 1024 * 1024
