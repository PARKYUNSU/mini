"""한글(HWP 5) 파일의 본문 글자만 꺼냅니다. 서식·표 구조는 보지 않습니다."""
from __future__ import annotations

import struct
import zlib

import olefile

PARA_TEXT = 67  # HWPTAG_PARA_TEXT
# 글자 하나짜리 제어 문자. 나머지 제어 문자(0~31)는 8글자(16바이트)를 차지하는 인라인·확장 제어입니다.
_CHAR_CTRL = {0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31}


def _para(raw: bytes) -> str:
    out, i = [], 0
    while i + 1 < len(raw):
        c = struct.unpack_from("<H", raw, i)[0]
        if c >= 32:
            out.append(chr(c))
            i += 2
        elif c in _CHAR_CTRL:
            if c == 10:
                out.append("\n")
            i += 2
        else:
            if c == 9:
                out.append("\t")
            i += 16
    return "".join(out)


def paragraphs(path) -> list[str]:
    """문단 글자를 문서 순서대로 돌려줍니다(빈 문단 포함)."""
    with olefile.OleFileIO(str(path)) as ole:
        compressed = ole.openstream("FileHeader").read()[36] & 1
        sections = sorted((e for e in ole.listdir() if e[0] == "BodyText"), key=lambda e: int(e[1][7:]))
        out = []
        for entry in sections:
            data = ole.openstream("/".join(entry)).read()
            if compressed:
                data = zlib.decompress(data, -15)
            i = 0
            while i < len(data):
                head = struct.unpack_from("<I", data, i)[0]
                tag, size = head & 0x3FF, head >> 20
                i += 4
                if size == 0xFFF:
                    size = struct.unpack_from("<I", data, i)[0]
                    i += 4
                if tag == PARA_TEXT:
                    out.append(_para(data[i:i + size]))
                i += size
        return out


def text(path) -> str:
    return "\n".join(p.rstrip() for p in paragraphs(path))
