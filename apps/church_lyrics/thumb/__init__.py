"""설교 썸네일(DREAM 1안, 1920×1080 PNG). 자리 · 색 · 글꼴은 1안 텍스트 가이드 값이고, y 는 Pillow 기준으로 완성예시에 맞춘 값입니다."""
from __future__ import annotations

import hashlib
import io
import unicodedata
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
GRAY, CREAM, ACCENT = "#8F857B", "#EFE9DF", "#E8C46A"
MAX_WIDTH = 1700  # 제목 한 줄이 이보다 길면 글씨를 줄임
DESIGN = "1"      # 디자인을 고치면 올림: 이름이 달라져 다시 만듦


def _flat(s: str) -> str:
    return " ".join(unicodedata.normalize("NFC", s).split())  # 맥에서 온 한글은 자모가 풀려 있을 수 있음


def split(title: str) -> list[str]:
    """제목을 두 줄까지: 칸에 줄바꿈이 있으면 그 자리, 없으면 길이가 비슷해지는 띄어쓰기에서."""
    if "\n" in title.strip():
        head, rest = title.strip().split("\n", 1)
        return [_flat(head), _flat(rest)]
    words = _flat(title).split()
    if len(words) < 2:
        return words
    k = min(range(1, len(words)), key=lambda i: (max(len(" ".join(words[:i])), len(" ".join(words[i:]))), -i))
    return [" ".join(words[:k]), " ".join(words[k:])]


def accent_span(flat: str, accent: str = "") -> tuple[int, int]:
    """노란색으로 칠할 자리: '강조어'가 제목에 있으면 그 말, 비었거나 없는 말이면 마지막 단어(문장부호 빼고)."""
    word = _flat(accent)
    if word and word in flat:
        start = flat.index(word)
        return start, start + len(word)
    start = flat.rfind(" ") + 1
    return start, start + len(flat[start:].rstrip("?!.,…"))


def name(day: date, title: str, ref: str, who: str, accent: str) -> str:
    """내용이 바뀌면 달라지는 파일 이름(같으면 다시 안 만듦)."""
    key = "\0".join([DESIGN, title, ref, who, accent])
    return f"썸네일-{day.isoformat()}-{hashlib.sha1(key.encode()).hexdigest()[:8]}.png"


def render(day: date, title: str, ref: str, who: str, accent: str = "") -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    font = lambda weight, size: ImageFont.truetype(str(HERE / f"Pretendard-{weight}.otf"), size)  # noqa: E731
    img = Image.open(HERE / "bg.png").convert("RGB")
    draw = ImageDraw.Draw(img)

    def run(x, y, text, f, track, color):
        """자간을 주며 한 글자씩(Pillow 에 자간 설정이 없음). color(i) 는 i 번째 글자 색."""
        for i, ch in enumerate(text):
            draw.text((x, y), ch, font=f, fill=color(i))
            nxt = text[i + 1:i + 2]
            x += f.getlength(ch + nxt) - f.getlength(nxt) + track if nxt else f.getlength(ch)
        return x

    # shortcut: 윗줄은 늘 '청년2부 주일예배', 성탄 같은 특별 예배 이름이 필요해지면 칸을 하나 더
    run(110, 90, f"청년2부 주일예배 · {day:%Y.%m.%d}", font("SemiBold", 46), -.8, lambda i: GRAY)

    lines, size = split(title), 158
    while size > 40 and max(sum(font("Black", size).getlength(c) - size * .04 for c in ln) for ln in lines) > MAX_WIDTH:
        size -= 2
    start, end = accent_span(" ".join(lines), accent)
    y, at = 195 + (90 if len(lines) == 1 else 0), 0
    for ln in lines:
        run(104, y, ln, font("Black", size), -size * .04, lambda i, at=at: ACCENT if start <= at + i < end else CREAM)
        y += 180 * size / 158
        at += len(ln) + 1

    f, track = font("Bold", 60), -1.2
    gap = f.getlength("  ") + 3 * track - 7.5
    x = run(110, 629, _flat(ref), f, track, lambda i: CREAM)
    if who:
        x = run(x + gap, 629, "·", f, track, lambda i: GRAY)
        run(x + gap, 629, _flat(who), f, track, lambda i: CREAM)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
