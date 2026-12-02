"""특송 신청: 노션 폼으로 받은 '특송 신청' DB 를 그 주일 페이지 위쪽에 보여 주고, 새 신청을 텔레그램으로 알립니다.

DB id 는 ``NOTION_SPECIAL_DB_ID``. 주일 페이지 블록은 ``[자동 특송]`` 콜아웃 하나만 만들고, 내용이 바뀌면
그 콜아웃만 지우고 같은 자리에 다시 만듭니다(사람이 쓴 블록은 건드리지 않음).
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from . import notion, roster

MARK = "[자동 특송] "


def _db() -> str:
    return os.environ["NOTION_SPECIAL_DB_ID"]


def _txt(page, prop) -> str:
    p = page["properties"].get(prop) or {}
    kind = p.get("type")
    if kind in ("title", "rich_text"):
        return notion.plain(p[kind]).strip()
    if kind == "number":
        return "" if p["number"] is None else f"{p['number']:g}"
    if kind == "select":
        return (p["select"] or {}).get("name", "")
    if kind == "date":
        return ((p["date"] or {}).get("start") or "")[:10]
    if kind == "url":
        return p["url"] or ""
    if kind == "files":
        return f"{len(p['files'])}개" if p["files"] else ""
    return ""


def rows(day: date) -> list[dict]:
    return notion.query(_db(), {"filter": {"property": "날짜", "date": {"equals": day.isoformat()}},
                                "sorts": [{"timestamp": "created_time", "direction": "ascending"}]})


def lines(page) -> list[str]:
    """특송 한 건을 사람이 읽는 줄로. 빈 칸은 뺍니다."""
    t = lambda k: _txt(page, k)  # noqa: E731
    head = f"🎤 {t('곡 제목') or '(곡 제목 없음)'}" + (f" — {t('팀')}" if t("팀") else "") + (f" ({t('담당자')})" if t("담당자") else "")
    info = " · ".join(f"{k} {v}" for k, v in (("인원", t("인원") and t("인원") + "명"), ("마이크", t("마이크 수") and t("마이크 수") + "개"),
                                               ("반주", t("반주")), ("연습", t("연습 시간")), ("유튜브", t("유튜브 송출"))) if v)
    out = [head] + ([info] if info else [])
    out += [f"{k}: {t(k)}" for k in ("키", "송폼", "카메라 요청", "기타 요청") if t(k)]
    if t("음원·악보") or t("링크"):
        out.append("음원·악보: " + " · ".join(x for x in (t("음원·악보") and "파일 " + t("음원·악보"), t("링크")) if x))
    out.append("✅ 방송팀 확인" if page["properties"].get("방송팀 확인", {}).get("checkbox") else "⬜ 방송팀 확인 전")
    return out


def _block(day, pages) -> dict:
    kids = []
    for p in pages:
        ls = lines(p)
        kids.append({"type": "paragraph", "paragraph": {"rich_text": [
            {"type": "text", "text": {"content": ls[0], "link": {"url": p["url"]}}, "annotations": {"bold": True}}]}})
        kids += [{"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": notion.text(x)}} for x in ls[1:]]
        lyric = _txt(p, "가사")
        if lyric:
            kids.append({"type": "toggle", "toggle": {"rich_text": notion.text("가사 보기"), "children": [
                {"type": "paragraph", "paragraph": {"rich_text": notion.text(x)}} for x in lyric.split("\n") if x.strip()][:90]}})
    return {"type": "callout", "callout": {"rich_text": notion.text(f"{MARK}{day.month}/{day.day} 특송 {len(pages)}건"),
                                           "icon": {"emoji": "🎤"}, "color": "yellow_background", "children": kids}}


def _sig(block_children) -> list[str]:
    """비교용: 콜아웃 안 블록 글.
    shortcut: 토글은 제목만 봐서 가사만 고치면 안 바뀜, 가사 수정이 잦으면 토글 안까지 비교."""
    return [notion.block_text(b) for b in block_children]


def show_sunday(page_id, day: date) -> bool:
    """주일 페이지에 그 날 특송을 보이거나 고칩니다. 바뀌었으면 True."""
    pages = rows(day)
    blocks = notion.children(page_id)
    idx = next((i for i, b in enumerate(blocks) if b["type"] == "callout" and notion.block_text(b).startswith(MARK)), None)
    want = _block(day, pages) if pages else None
    if idx is not None:
        old = blocks[idx]
        same = want and notion.block_text(old) == _local(want["callout"]["rich_text"]) and \
            _sig(notion.children(old["id"])) == [_local(rich_of_new(k)) for k in want["callout"]["children"]]
        if same:
            return False
        notion.call("PATCH", f"/blocks/{old['id']}", {"archived": True})
        after = blocks[idx - 1]["id"] if idx else None
    else:
        if not want:
            return False
        # 사역 일정 표 바로 뒤, 없으면 첫 제목 바로 앞
        sched = next((i for i, b in enumerate(blocks) if b["type"] == "callout" and notion.block_text(b).startswith(roster.MARK)), None)
        first = next((i for i, b in enumerate(blocks) if b["type"].startswith("heading_")), None)
        after = blocks[sched]["id"] if sched is not None else (blocks[first - 1]["id"] if first else None)
    if want:
        notion.append(page_id, [want], after=after)
    return True


def _local(rich) -> str:
    """우리가 만든 rich_text 의 글(노션이 돌려주는 plain_text 가 아직 없음)."""
    return "".join(r["text"]["content"] for r in rich)


def rich_of_new(block) -> list:
    return block[block["type"]]["rich_text"]


SEEN = Path(__file__).resolve().parents[2] / ".cron" / "church_special_seen.txt"


def alert_new() -> list[str]:
    """처음 보는 신청을 텔레그램으로. 처음 실행 때는 알리지 않고 기억만 합니다."""
    pages = notion.query(_db(), {"sorts": [{"timestamp": "created_time", "direction": "descending"}]}, limit=50)
    first_run = not SEEN.is_file()
    seen = set() if first_run else set(SEEN.read_text().split())
    new = [p for p in pages if p["id"] not in seen and _txt(p, "곡 제목")]
    if new and not first_run:
        roster.telegram("🎤 새 특송 신청\n" + "\n\n".join(
            f"{_txt(p, '날짜') or '날짜 없음'}\n" + "\n".join(lines(p)[:-1])
            for p in new) + "\n" + notion.call("GET", f"/databases/{_db()}").get("url", ""))
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    SEEN.write_text("\n".join(sorted(seen | {p["id"] for p in pages if _txt(p, "곡 제목")})) + "\n")
    return [p["id"] for p in new] if not first_run else []


GUIDE = [  # 허브 목록 상자 안 '신청 방법' 토글. 특송팀이 카톡으로 묻지 않고 바로 내게
    "특송 날짜가 정해지면 '특송 신청하기'를 눌러 아래처럼 적어 주세요. 단톡이나 개인톡으로 따로 보내지 않아도 됩니다.",
    "곡 제목: 내 몸은 구주의 성전이니 · 날짜: 12/6 · 팀: 제자반 · 담당자: 이름",
    "키: Eb → F (D 다음 key up)",
    "송폼: intro(4) - A - B - C - inter(4) - A - B - C×2 - D - key up(F) - D - C - 엔딩",
    "인원 · 마이크 수: 예) 6명 · 마이크 6개(스탠드 1)",
    "반주: MR(파일 첨부) 또는 찬양팀 밴드 · 연습 시간: 예) 13:00~13:20",
    "유튜브 송출: 송출함 / 송출 안 함 · 카메라 요청: 예) 풀샷, 마지막 C 부분 목사님 원샷",
    "가사 · 악보 · MR: 파일로 올리거나 링크(5MB 넘으면 구글 드라이브 링크). MR 이 아직이면 '기타 요청'에 '편집 중'이라고 적고 나중에 고쳐도 돼요.",
]


# ── 허브: '🎤 특송' 제목 + 이번 달(마지막 주일 다음 주엔 다음 달까지) 신청 목록 ─────────────
HUB_HEAD = "🎤 특송"


def form_url() -> str:
    """'특송 신청' DB 의 폼 보기 주소(없으면 DB 주소)."""
    db = _db()
    for v in notion.call("GET", f"/views?database_id={db}", version=roster.MD_VERSION)["results"]:
        full = notion.call("GET", f"/views/{v['id']}", version=roster.MD_VERSION)
        if full.get("type") == "form":
            return full["url"]
    return notion.call("GET", f"/databases/{db}").get("url", "")


def month_rows(year: int, month: int) -> list[dict]:
    first = date(year, month, 1)
    last = date(year + month // 12, month % 12 + 1, 1)
    return notion.query(_db(), {"filter": {"and": [
        {"property": "날짜", "date": {"on_or_after": first.isoformat()}},
        {"property": "날짜", "date": {"before": last.isoformat()}}]},
        "sorts": [{"property": "날짜", "direction": "ascending"}]})


def _hub_line(p) -> str:
    d = _txt(p, "날짜")
    when = f"{int(d[5:7])}/{int(d[8:10])}" if d else "날짜 없음"
    bits = [f"{when} · {_txt(p, '곡 제목')}" + (f" — {_txt(p, '팀')}" if _txt(p, "팀") else "")]
    bits += [x for x in (_txt(p, "마이크 수") and f"마이크 {_txt(p, '마이크 수')}", _txt(p, "반주")) if x]
    ok = (p["properties"].get("방송팀 확인") or {}).get("checkbox")
    return " · ".join(bits) + (" ✅" if ok else " ⬜")


def _hub_block(months, url) -> dict:
    title = f"{MARK}" + " · ".join(f"{m}월" for _, m in months) + " 특송 · "
    rich = notion.text(title) + [{"type": "text", "text": {"content": "특송 신청하기", "link": {"url": url}}}]
    kids = []
    for y, m in months:
        ps = [p for p in month_rows(y, m) if _txt(p, "곡 제목")]
        items = [_hub_line(p) for p in ps] or [f"{m}월 신청 없음"]
        kids += [{"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": notion.text(x)}} for x in items]
    kids.append({"type": "toggle", "toggle": {"rich_text": notion.text("📝 신청 방법 · 예시"), "children": [
        {"type": "paragraph", "paragraph": {"rich_text": notion.text(x)}} for x in GUIDE]}})
    return {"type": "callout", "callout": {"rich_text": rich, "icon": {"emoji": "🎤"},
                                           "color": "yellow_background", "children": kids}}


def show_hub(hub_id, today: date) -> bool:
    """허브 사역 일정 표 아래에 '🎤 특송' 제목과 신청 목록. 바뀌었을 때만 목록 상자를 다시 만듭니다."""
    months = [(today.year, today.month)]
    nxt = roster.target_month(today)
    if nxt and nxt not in months:
        months.append(nxt)
    want = _hub_block(months, form_url())
    blocks = notion.children(hub_id)
    head = next((i for i, b in enumerate(blocks) if b["type"].startswith("heading_") and notion.block_text(b).strip() == HUB_HEAD), None)
    if head is None:  # 처음 한 번: 마지막 [자동 일정] 표 뒤(없으면 맨 위 제목 뒤)
        sched = [i for i, b in enumerate(blocks) if b["type"] == "callout" and notion.block_text(b).startswith(roster.MARK)]
        after = blocks[sched[-1]]["id"] if sched else (blocks[0]["id"] if blocks else None)
        notion.append(hub_id, [{"type": "heading_2", "heading_2": {"rich_text": notion.text(HUB_HEAD)}}], after=after)
        blocks = notion.children(hub_id)
        head = next(i for i, b in enumerate(blocks) if b["type"].startswith("heading_") and notion.block_text(b).strip() == HUB_HEAD)
    box = blocks[head + 1] if head + 1 < len(blocks) else None
    if box and box["type"] == "callout" and notion.block_text(box).startswith(MARK):
        if notion.block_text(box) == _local(want["callout"]["rich_text"]) and \
                _sig(notion.children(box["id"])) == [_local(rich_of_new(k)) for k in want["callout"]["children"]]:
            return False
        notion.call("PATCH", f"/blocks/{box['id']}", {"archived": True})
    notion.append(hub_id, [want], after=blocks[head]["id"])
    return True
