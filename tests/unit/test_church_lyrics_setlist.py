import pytest

from apps.church_lyrics.setlist import Song, clean_title, parse, titles

pytestmark = pytest.mark.unit


def test_clean_title_strips_only_key_parens():
    assert clean_title("우리 주 하나님 (B -> C)") == "우리 주 하나님"
    assert clean_title("사랑의 계절은 (G)") == "사랑의 계절은"
    assert clean_title("새 노래 (F#m→A)") == "새 노래"
    assert clean_title("주 은혜임을 (Live)") == "주 은혜임을 (Live)"
    assert clean_title("곡명 https://youtu.be/abc") == "곡명"


def test_parse_real_page_shape():
    items = [
        ("other", "<10월4일_드림 주일 예배 찬양 콘티>", []),
        ("numbered", "첫째 곡 (B -> C)\nhttps://youtu.be/aaa?si=1", ["https://youtu.be/aaa?si=1"]),
        ("numbered", "둘째 곡 (G)\nhttps://youtu.be/bbb", []),
        ("bulleted", "인트로 참고\nhttps://youtu.be/ccc", []),
        ("bulleted", "말씀 후 찬양: 셋째 곡", []),
        ("bulleted", "헌금찬양: 넷째 곡\n*파송찬양: 다섯째 곡", []),
    ]
    assert parse(items) == [
        Song("첫째 곡", "https://youtu.be/aaa?si=1"),
        Song("둘째 곡", "https://youtu.be/bbb"),
        Song("셋째 곡", None, "말씀 후 찬양"),
        Song("넷째 곡", None, "헌금찬양"),
        Song("다섯째 곡", None, "파송찬양"),
    ]


def test_parse_typed_numbers_and_duplicates():
    items = [("other", "1. 첫째 곡 (A)\n2) 둘째 곡", []), ("bulleted", "파송찬양: 첫째곡", [])]
    assert [s.title for s in parse(items)] == ["첫째 곡", "둘째 곡"]


def test_empty_setlist():
    assert parse([("other", "여기 아래에 찬양 자료를 그냥 드래그해서 올려 주세요.", [])]) == []


def test_parse_leader_names_medley_and_bulleted_songs():
    """10-11 페이지 모양: 키 뒤 인도자 이름, 이어 부르는 두 곡(+)과 메모, 미정 자리, 글머리 목록의 곡."""
    items = [
        ("other", "<10월 11일_ 드림 주일 예배_ 셀브 앗싸!>", []),
        ("numbered", "입례(E->F) + 날 향한 계획 (F, 후렴만): 인화\nhttps://youtu.be/a", []),
        ("numbered", "자유를 선포해 (B): 인화\nhttps://youtu.be/b", []),
        ("numbered", "주님을 바라보는 자 ( G ): 찬영\nhttps://youtu.be/c", []),
        ("numbered", "비전 ( G -> A ): 찬영\nhttps://youtu.be/d", []),
        ("bulleted", "헌금찬양: 내 영혼은 안전합니다\n*말씀 후 찬양: 미정\n*파송찬양", []),
        ("bulleted", "내 아버지 집에는 기쁨이 넘쳐나네 (F): 인화\n*인터2: 건반 솔로 X, 일렉솔로8마디만\nhttps://youtu.be/e", []),
        ("bulleted", "인트로 참고\nhttps://youtu.be/f", []),
    ]
    assert parse(items) == [
        Song("입례", "https://youtu.be/a"),
        Song("날 향한 계획", "https://youtu.be/a", note="후렴만"),
        Song("자유를 선포해", "https://youtu.be/b"),
        Song("주님을 바라보는 자", "https://youtu.be/c"),
        Song("비전", "https://youtu.be/d"),
        Song("내 영혼은 안전합니다", None, "헌금찬양"),
        Song("내 아버지 집에는 기쁨이 넘쳐나네", "https://youtu.be/e"),
    ]


def test_plus_inside_parens_and_star_memo():
    """11-01 페이지 모양: 괄호 안 + 는 한 곡의 메모, (*메모) 는 곡명이 아님."""
    items = [
        ("numbered", "겸손의 왕 (E) (*뉴송?)\nhttps://youtu.be/a", []),
        ("numbered", "빛 되신 주 (E) + 예수 예수 예수 (E, 브릿지+후렴만)\nhttps://youtu.be/b", []),
    ]
    assert parse(items) == [
        Song("겸손의 왕", "https://youtu.be/a", note="뉴송?"),
        Song("빛 되신 주", "https://youtu.be/b"),
        Song("예수 예수 예수", "https://youtu.be/b", note="브릿지+후렴만"),
    ]


def test_bare_keys_and_tail_memo():
    """11-15 페이지 모양: 괄호 없는 키, 끝의 (연주 메모)키."""
    assert clean_title("주 하나님 지으신 모든 세계 Bb") == "주 하나님 지으신 모든 세계"
    assert clean_title("감사로 주님께 나가세 D->E") == "감사로 주님께 나가세"
    assert clean_title("감사 위에 감사(후렴,카피x)Bb") == "감사 위에 감사"
    assert clean_title("은혜") == "은혜"
    assert clean_title("주 은혜임을 (Live)") == "주 은혜임을 (Live)"
    assert clean_title("Way Maker") == "Way Maker"            # 영어 곡명 끝 낱말은 키가 아님
    songs = parse([("numbered", "감사 위에 감사(후렴,카피x)Bb\nhttps://youtu.be/a", [])])
    assert songs == [Song("감사 위에 감사", "https://youtu.be/a", note="후렴,카피x")]


def test_parse_1122_page_shape():
    """11-22 페이지 모양: 날짜 머리 줄, 키 뒤 (원곡 X), '설교 후 찬양 – 곡'."""
    items = [
        ("other", "2026. 11. 22 드림공동체 주일 찬양", []),
        ("numbered", "사랑하는 나의 아버지 Bb -> Cb (원곡C)\nhttps://youtu.be/a", []),
        ("numbered", "주를 찾는 모든 자들이 F->G (원곡 G)\nhttps://youtu.be/b", []),
        ("numbered", "주의 손이 E\nhttps://youtu.be/c", []),
        ("other", "설교 후 찬양 – 그 사랑 얼마나 F", []),
    ]
    assert parse(items) == [
        Song("사랑하는 나의 아버지", "https://youtu.be/a", note="원곡C"),
        Song("주를 찾는 모든 자들이", "https://youtu.be/b", note="원곡 G"),
        Song("주의 손이", "https://youtu.be/c"),
        Song("그 사랑 얼마나", None, "설교 후 찬양"),
    ]


def test_slash_medley_and_glued_key():
    # 12-06 콘티: '나의 약함은 나의 자랑이요 F->G / 밤이나 낮이나G' 가 한 곡으로 남아 검색 실패
    assert [t for t, _ in titles("나의 약함은 나의 자랑이요 F->G / 밤이나 낮이나G")] == ["나의 약함은 나의 자랑이요", "밤이나 낮이나"]
    assert [t for t, _ in titles("주의 사랑 (E, 브릿지/후렴만)")] == ["주의 사랑"]
