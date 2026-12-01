"""ESG 공시 기준 별칭을 검색어에 붙인다 (RAG_ESG_ALIAS, 12-01 P3).

질문은 'ISSB' 라 쓰고 논문은 'IFRS S2' 라 쓰는 식으로 같은 기준을 다른 이름으로 부른다(D01 GRI·ISSB).
질문에 나온 기준의 다른 이름을 영어 검색어 끝에 붙인다. 이미 검색어에 있으면 붙이지 않는다.
"""
from __future__ import annotations

import os
import re

# (질문에서 찾을 패턴, 붙일 별칭)
ALIASES: list[tuple[str, list[str]]] = [
    (r"ISSB", ["IFRS S1", "IFRS S2"]),
    (r"IFRS\s*S[12]", ["ISSB"]),
    (r"CSRD", ["ESRS"]),
    (r"ESRS", ["CSRD"]),
    (r"TCFD", ["IFRS S2", "climate-related disclosure"]),
    (r"KSSB|한국\s*지속가능성\s*공시\s*기준", ["KSSB", "Korean sustainability disclosure standards"]),
]


def esg_alias_active() -> bool:
    return os.getenv("RAG_ESG_ALIAS", "0").strip() == "1"


def expand_esg_aliases(question: str, query: str) -> str:
    add: list[str] = []
    for pat, names in ALIASES:
        if re.search(pat, question or "", re.I):
            add += [n for n in names if n.lower() not in (query or "").lower() and n not in add]
    return ", ".join([query, *add]) if add and query else query
