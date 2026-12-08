"""설교 본문 자막 원고(목사님 HWP) → ProPresenter 에 붙여 넣을 슬라이드 글자.

원고 형식(2026-12-06 기준):
  2026년 12월 6일 청년2부 주일 본문
  말씀제목: 꿈꾸던 어른이 되었나요?
  (막 2:13) 본문…        ← 첫 묶음은 함께 읽는 본문
  //                      ← 슬라이드 묶음 구분
  (롬 15:1 쉬운) 본문…   ← 역본 표기가 있으면 제목 뒤에 붙임
  말씀 찬양: 낮은 곳으로

슬라이드 형식은 자막팀이 만든 12/6 '예배' 프레젠테이션을 따릅니다.
네트워크를 쓰지 않는 순수 함수입니다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

BOOKS = {
    "창": "창세기", "출": "출애굽기", "레": "레위기", "민": "민수기", "신": "신명기", "수": "여호수아",
    "삿": "사사기", "룻": "룻기", "삼상": "사무엘상", "삼하": "사무엘하", "왕상": "열왕기상", "왕하": "열왕기하",
    "대상": "역대상", "대하": "역대하", "스": "에스라", "느": "느헤미야", "에": "에스더", "욥": "욥기",
    "시": "시편", "잠": "잠언", "전": "전도서", "아": "아가", "사": "이사야", "렘": "예레미야",
    "애": "예레미야애가", "겔": "에스겔", "단": "다니엘", "호": "호세아", "욜": "요엘", "암": "아모스",
    "옵": "오바댜", "욘": "요나", "미": "미가", "나": "나훔", "합": "하박국", "습": "스바냐", "학": "학개",
    "슥": "스가랴", "말": "말라기",
    "마": "마태복음", "막": "마가복음", "눅": "누가복음", "요": "요한복음", "행": "사도행전", "롬": "로마서",
    "고전": "고린도전서", "고후": "고린도후서", "갈": "갈라디아서", "엡": "에베소서", "빌": "빌립보서",
    "골": "골로새서", "살전": "데살로니가전서", "살후": "데살로니가후서", "딤전": "디모데전서",
    "딤후": "디모데후서", "딛": "디도서", "몬": "빌레몬서", "히": "히브리서", "약": "야고보서",
    "벧전": "베드로전서", "벧후": "베드로후서", "요일": "요한일서", "요이": "요한이서", "요삼": "요한삼서",
    "유": "유다서", "계": "요한계시록",
}
_FULL = set(BOOKS.values())
VERSE = re.compile(r"^\(\s*([가-힣]+)\s*(\d+)\s*:\s*(\d+)(?:\s+([^)\s]+))?\s*\)\s*(.+)$")
TITLE = re.compile(r"^말씀\s*제목\s*[:：]\s*(.+)$")
DATE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
ANNOUNCE = re.compile(r"([가-힣]+)\s*(\d+)\s*장\s*(\d+)\s*(?:[~\-–]\s*(\d+))?\s*절")
PER_SLIDE = 2  # 함께 읽는 본문은 슬라이드 하나에 두 절씩


@dataclass
class Verse:
    book: str
    chapter: int
    verse: int
    version: str
    text: str


@dataclass
class Sermon:
    date: str = ""            # YYYY-MM-DD
    title: str = ""
    groups: list[list[Verse]] = field(default_factory=list)
    song: str = ""            # 말씀 찬양
    warnings: list[str] = field(default_factory=list)


def book_name(abbr: str) -> str | None:
    return BOOKS.get(abbr) or (abbr if abbr in _FULL else None)


def parse(raw: str) -> Sermon:
    s = Sermon()
    group: list[Verse] = []
    announce = None
    for line in (ln.strip() for ln in raw.splitlines()):
        if not line:
            continue
        if line.startswith("//"):
            if group:
                s.groups.append(group)
            group = []
            continue
        m = VERSE.match(line)
        if m:
            abbr, ch, vs, ver, txt = m.groups()
            book = book_name(abbr)
            if not book:
                s.warnings.append(f"모르는 성경 약어 '{abbr}': {line[:30]}")
                book = abbr
            group.append(Verse(book, int(ch), int(vs), ver or "", txt.strip()))
            continue
        if m := TITLE.match(line):
            s.title = m.group(1).strip()
        elif line.startswith("말씀 찬양") or line.startswith("말씀찬양"):
            s.song = line.split(":", 1)[-1].strip()
        elif (m := DATE.search(line)) and not s.date:
            s.date = f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}"
        elif m := ANNOUNCE.search(line):
            announce = m.groups()
    if group:
        s.groups.append(group)
    s.warnings += _check(s, announce)
    return s


def _check(s: Sermon, announce) -> list[str]:
    out = []
    for g in s.groups:
        head = g[0]
        if any((v.book, v.chapter, v.version) != (head.book, head.chapter, head.version) for v in g):
            out.append(f"한 묶음에 다른 책·장·역본이 섞임: {ref(g)}")
        elif [v.verse for v in g] != list(range(head.verse, head.verse + len(g))):
            out.append(f"절 번호가 이어지지 않음: {ref(g)} ({', '.join(str(v.verse) for v in g)}절)")
    if announce and s.groups:
        book, ch, a, b = announce
        g = s.groups[0]
        want = (book_name(book) or book, int(ch), int(a), int(b or a))
        got = (g[0].book, g[0].chapter, g[0].verse, g[-1].verse)
        if want != got:
            out.append(f"안내 문구({book} {ch}장 {a}~{b or a}절)와 본문({ref(g)})이 다름")
    if not s.title:
        out.append("'말씀제목:' 줄이 없음")
    return out


def ref(group: list[Verse]) -> str:
    a, b = group[0], group[-1]
    r = f"{a.book} {a.chapter}:{a.verse}" + (f"-{b.verse}" if b.verse != a.verse else "")
    return r + (f" {a.version}" if a.version else "")


def _block(group: list[Verse], header: str) -> str:
    return header + "\n\n" + "\n\n".join(f"{v.verse}) {v.text}" for v in group)


def slides(s: Sermon, preacher: str = "", church: str = "지구촌교회") -> list[tuple[str, str]]:
    """(설명, 슬라이드 글자) 목록. 자막팀 '예배' 프레젠테이션 순서와 같습니다."""
    if not s.groups:
        return []
    main, rest = s.groups[0], s.groups[1:]
    main_ref = ref(main)
    out = [("본문 제목", main_ref)]
    for i in range(0, len(main), PER_SLIDE):
        out.append((f"본문 {i // PER_SLIDE + 1}", _block(main[i:i + PER_SLIDE], main_ref)))
    out.append(("설교 표지", "\r".join(["주일 예배", s.title, f"({main_ref})", f"{church}      {preacher}"])))
    for g in rest:
        r = ref(g)
        if len(g) == 1:
            out.append((r, f"{r}\n{g[0].text}"))
        else:
            out.append((r, _block(g, r)))
    out.append(("마침 표지", "\r".join([main_ref, preacher, s.date.replace("-", "."), s.title])))
    return out
