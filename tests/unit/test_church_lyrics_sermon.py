import struct

import pytest

from apps.church_lyrics import hwp, sermon

pytestmark = pytest.mark.unit

RAW = """2026년 12월 6일 청년2부 주일 본문
말씀제목: 꿈꾸던 어른이 되었나요?
하나님의 말씀
마가복음 2장 13~15절 말씀입니다. 공동체 성경읽기로 함께 읽겠습니다.
(막 2:13) 십삼
(막 2:14) 십사
(막 2:15) 십오
//
(롬 15:1 쉬운) 일
(롬 15:2 쉬운) 이
//
(마 9:13) 마태
//
말씀 찬양: 낮은 곳으로
"""


def test_parse_reads_header_groups_and_song():
    s = sermon.parse(RAW)
    assert (s.date, s.title, s.song) == ("2026-12-06", "꿈꾸던 어른이 되었나요?", "낮은 곳으로")
    assert [sermon.ref(g) for g in s.groups] == ["마가복음 2:13-15", "로마서 15:1-2 쉬운", "마태복음 9:13"]
    assert s.warnings == []


def test_slides_match_caption_team_format():
    out = dict(sermon.slides(sermon.parse(RAW), preacher="유성현 목사"))
    assert out["본문 제목"] == "마가복음 2:13-15"
    assert out["본문 1"] == "마가복음 2:13-15\n\n13) 십삼\n\n14) 십사"
    assert out["본문 2"] == "마가복음 2:13-15\n\n15) 십오"
    assert out["설교 표지"] == "주일 예배\r꿈꾸던 어른이 되었나요?\r(마가복음 2:13-15)\r지구촌교회      유성현 목사"
    assert out["로마서 15:1-2 쉬운"] == "로마서 15:1-2 쉬운\n\n1) 일\n\n2) 이"
    assert out["마태복음 9:13"] == "마태복음 9:13\n마태"
    assert out["마침 표지"] == "마가복음 2:13-15\r유성현 목사\r2026.12.06\r꿈꾸던 어른이 되었나요?"


def test_warnings_for_bad_abbr_gap_and_announce_mismatch():
    raw = "말씀제목: 제목\n마가복음 2장 13~17절\n(막 2:13) 가\n(막 2:15) 나\n//\n(갈갈 1:1) 다\n"
    w = sermon.parse(raw).warnings
    assert any("모르는 성경 약어 '갈갈'" in x for x in w)
    assert any("절 번호가 이어지지 않음" in x for x in w)
    assert any("안내 문구" in x for x in w)


def test_full_book_name_is_accepted():
    s = sermon.parse("말씀제목: 제목\n(요한복음 3:16) 가\n")
    assert sermon.ref(s.groups[0]) == "요한복음 3:16" and s.warnings == []


def test_hwp_para_skips_inline_controls_and_keeps_tab():
    def w(*cs):
        return b"".join(struct.pack("<H", c) for c in cs)
    raw = w(ord("가")) + w(21, *[0x6463] * 7) + w(9, *[0] * 7) + w(ord("나"), 13)
    assert hwp._para(raw) == "가\t나"
