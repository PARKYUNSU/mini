"""운영 반영(12-02 held-out 수정) 뒤 1주 trace 집계 — 주간 요약에 넣는 숫자.

세는 것: _ADVISE_FLAT 로만 새로 잡힌 권고 문장(12-08 뒤 trace 의 flat) · 외부 승격 · OpenAlex 미리 찾기 0건(시간 초과 · 빈 응답) · CONCL_GROUND 짝 뺌 · 문장 버림 · 일반 결론 되돌림 · 고정 문장 · FILL 발동 · 결론 인용 0 되돌림 · 문항당 시간 p50.
쓰기: ``.venv/bin/python scripts/concl_week_count.py --since "2026-12-03 00:00" [--until ...] [--log .bridge/rag_trace.jsonl]``
"""
import argparse
import json
import statistics
from pathlib import Path


def count(lines, since="", until="9999"):
    c = {"RAG 답": 0, "권고 결론 검사": 0, "짝 뺌": 0, "문장 버림": 0, "전부 근거 없음": 0,
         "일반 결론 되돌림": 0, "고정 문장": 0, "다 지워짐(그대로 둠)": 0, "수치 보충": 0,
         "FILL 발동": 0, "FILL 추가 편수": 0, "결론 인용 0 되돌림": 0, "결론 ID 붙임": 0,
         "외부 승격": 0, "외부 미리 찾기 0건": 0, "_ADVISE_FLAT 새 권고 문장": 0}
    secs = []
    for t in lines:
        if not (since <= t.get("ts", "") < until):
            continue
        st = t.get("stages") or []
        if not any(s.get("stage") == "judge" for s in st):  # RAG 답 경로만
            continue
        c["RAG 답"] += 1
        if t.get("total_s"):
            secs.append(t["total_s"])
        for s in st:
            n = s.get("stage")
            if n == "concl_ground":
                c["권고 결론 검사"] += bool(s.get("권고"))
                c["짝 뺌"] += len(s.get("짝 뺌") or [])
                c["문장 버림"] += len(s.get("버림") or [])
                c["전부 근거 없음"] += bool(s.get("전부 근거 없음"))
                c["다 지워짐(그대로 둠)"] += bool(s.get("다 지워짐"))
                c["수치 보충"] += bool(s.get("num"))
                c["_ADVISE_FLAT 새 권고 문장"] += int(s.get("flat") or 0)
                r = str(s.get("되돌림") or "")
                c["일반 결론 되돌림"] += r == "일반 결론"
                c["고정 문장"] += r.startswith("고정")
            elif n == "query_fill" and s.get("added"):
                c["FILL 발동"] += 1
                c["FILL 추가 편수"] += len(s["added"])
            elif n == "ext_promote":
                c["외부 승격"] += bool(s.get("promoted"))
                c["외부 미리 찾기 0건"] += s.get("prefetched") == 0
            elif n == "concl_cite":
                c["결론 인용 0 되돌림"] += s.get("restore") == "되돌림"
                c["결론 ID 붙임"] += bool(s.get("cite")) or str(s.get("restore", "")).startswith("ID 붙임")
    c["문항당 시간 p50(s)"] = round(statistics.median(secs), 1) if secs else None
    return c


def _self_check():
    rows = [{"ts": "2026-12-04 10:00:00", "total_s": 60, "stages": [
        {"stage": "judge"}, {"stage": "query_fill", "added": ["a", "b"]},
        {"stage": "concl_ground", "권고": 2, "flat": 1, "버림": ["x"], "짝 뺌": ["y"], "num": ""},
        {"stage": "concl_cite", "restore": "되돌림", "cite": 0}]},
        {"ts": "2026-12-04 11:00:00", "total_s": 80, "stages": [
            {"stage": "judge"}, {"stage": "concl_ground", "권고": 1, "전부 근거 없음": True, "되돌림": "고정 문장(탈락)"}]},
        {"ts": "2026-12-01 11:00:00", "total_s": 999, "stages": [{"stage": "judge"}]},
        {"ts": "2026-12-04 12:00:00", "total_s": 5, "stages": [{"stage": "router"}]}]
    c = count(rows, "2026-12-03")
    assert (c["RAG 답"], c["짝 뺌"], c["문장 버림"], c["고정 문장"], c["FILL 발동"], c["결론 인용 0 되돌림"]) == (2, 1, 1, 1, 1, 1), c
    assert c["문항당 시간 p50(s)"] == 70 and c["_ADVISE_FLAT 새 권고 문장"] == 1


if __name__ == "__main__":
    _self_check()
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", default="9999")
    ap.add_argument("--log", default=".bridge/rag_trace.jsonl")
    a = ap.parse_args()
    rows = (json.loads(l) for l in Path(a.log).open(encoding="utf-8") if l.strip())
    for k, v in count(rows, a.since, a.until).items():
        print(f"| {k} | {v} |")
