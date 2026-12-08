"""방송팀 월간 사역 일정(DP 카메라 · CP 자막 · AD 음향 · TD 서브).

흐름: 매월 마지막 주일 오후 ``roster-open`` 이 다음 달 주일 줄을 '사역 일정' DB 에 만들고 텔레그램으로 알림
→ 팀원이 노션 표에서 ``사역 불가 인원`` 에 자기 이름 체크 → 그 주 목요일 ``roster-make`` 가 빈 자리만 채움
→ 매시 ``harvest`` 때 ``roster-sync`` 가 이번 주·다음 주 주일 페이지의 담당 칸에 옮겨 적음.

팀원 이름은 공개 저장소에 두지 않고 .env 에서 읽습니다(CHURCH_ROSTER_DP 등, 쉼표로 구분).
"""
from __future__ import annotations

import os
import urllib.parse
import urllib.request
from datetime import date, timedelta

from . import notion

ROLES = {"DP": "DP 카메라", "CP": "CP 자막", "AD": "AD 음향", "TD": "TD 서브"}
UNAVAILABLE = "사역 불가 인원"
DATE_PROP = "날짜"


def eligible() -> dict[str, list[str]]:
    return {r: [n.strip() for n in os.getenv(f"CHURCH_ROSTER_{r}", "").split(",") if n.strip()] for r in ROLES}


def members(elig) -> list[str]:
    return list(dict.fromkeys(n for names in elig.values() for n in names))


def sundays(year: int, month: int) -> list[date]:
    d = date(year, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    out = []
    while d.month == month:
        out.append(d)
        d += timedelta(days=7)
    return out


def target_month(today: date):
    """가장 최근 주일(오늘 포함)이 그 달 마지막 주일이면 다음 달 (year, month), 아니면 None."""
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    nxt = sunday + timedelta(days=7)
    return (nxt.year, nxt.month) if nxt.month != sunday.month else None


def assign(days, unavailable, elig, fixed=None, history=None):
    """빈 자리를 채웁니다. 이미 적힌 자리(fixed)는 그대로 둡니다.

    days: 주일 날짜 목록 · unavailable: {날짜: 이름 집합} · fixed: {날짜: {역할: 이름}}
    history: 지난달 횟수 {이름: n}. 고르는 순서: 횟수 적은 사람 → 지난주에 안 한 사람 → 명단 순서.
    """
    fixed = fixed or {}
    count = dict(history or {})
    for slots in fixed.values():
        for name in slots.values():
            if name:
                count[name] = count.get(name, 0) + 1
    out, last_week = {}, set()
    for d in days:
        slots = {r: (fixed.get(d) or {}).get(r) for r in ROLES}
        busy = {n for n in slots.values() if n} | set(unavailable.get(d, ()))
        for role in sorted(ROLES, key=lambda r: len(elig[r])):  # 사람 적은 역할부터
            if slots[role]:
                continue
            pool = [n for n in elig[role] if n not in busy]
            if pool:
                pick = min(pool, key=lambda n: (count.get(n, 0), n in last_week, elig[role].index(n)))
                slots[role] = pick
                busy.add(pick)
                count[pick] = count.get(pick, 0) + 1
        out[d] = slots
        last_week = {n for n in slots.values() if n}
    return out


# ── 노션 ────────────────────────────────────────────────────────────────────
def _db() -> str:
    return os.environ["NOTION_ROSTER_DB_ID"]


def _select(page, prop):
    p = page["properties"].get(prop) or {}
    if p.get("type") == "select":
        return (p.get("select") or {}).get("name")
    if p.get("type") == "multi_select":
        return [o["name"] for o in p.get("multi_select") or []]
    return None


def rows(year: int, month: int) -> dict[date, dict]:
    first = date(year, month, 1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    pages = notion.query(_db(), {"filter": {"and": [
        {"property": DATE_PROP, "date": {"on_or_after": first.isoformat()}},
        {"property": DATE_PROP, "date": {"on_or_before": last.isoformat()}},
    ]}})
    return {date.fromisoformat(p["properties"][DATE_PROP]["date"]["start"][:10]): p for p in pages}


def create_db(parent_page_id: str, elig) -> dict:
    """처음 한 번: '사역 일정' DB 를 만듭니다."""
    opts = {"options": [{"name": n} for n in members(elig)]}
    props = {"주일": {"title": {}}, DATE_PROP: {"date": {}}, UNAVAILABLE: {"multi_select": opts}}
    props.update({name: {"select": opts} for name in ROLES.values()})
    return notion.call("POST", "/databases", {
        "parent": {"type": "page_id", "page_id": parent_page_id},
        "title": notion.text("사역 일정"),
        "properties": props,
    })


def open_month(year: int, month: int) -> int:
    have = rows(year, month)
    made = 0
    for d in sundays(year, month):
        if d in have:
            continue
        notion.call("POST", "/pages", {"parent": {"database_id": _db()}, "properties": {
            "주일": {"title": notion.text(f"{d.month}/{d.day:02d}")},
            DATE_PROP: {"date": {"start": d.isoformat()}},
        }})
        made += 1
    return made


def table(days, slots) -> str:
    """단톡방 표와 같은 꼴. 이름은 성을 빼고 적습니다(박윤수 → 윤수)."""
    def short(n):
        return n[-2:] if n else "⚠️빈칸"
    lines = ["날짜    " + "  ".join(ROLES)]
    lines += [f"{d.month:02d}/{d.day:02d}  " + "  ".join(short(slots[d].get(r)) for r in ROLES) for d in days]
    return "\n".join(lines)


def make_month(year: int, month: int, dry_run=False) -> tuple[str, int]:
    """빈 자리를 채우고 (표 글, 새로 채운 칸 수)를 돌려줍니다."""
    elig = eligible()
    have = rows(year, month)
    days = sorted(have)
    unavailable = {d: set(_select(p, UNAVAILABLE) or []) for d, p in have.items()}
    fixed = {d: {r: _select(p, prop) for r, prop in ROLES.items()} for d, p in have.items()}
    prev = date(year, month, 1) - timedelta(days=1)
    history: dict[str, int] = {}
    for p in rows(prev.year, prev.month).values():
        for prop in ROLES.values():
            if n := _select(p, prop):
                history[n] = history.get(n, 0) + 1
    slots = assign(days, unavailable, elig, fixed, history)
    filled = 0
    for d in days:
        new = {ROLES[r]: {"select": {"name": n}} for r, n in slots[d].items() if n and n != fixed[d].get(r)}
        filled += len(new)
        if new and not dry_run:
            notion.call("PATCH", f"/pages/{have[d]['id']}", {"properties": new})
    clash = [f"{d.month}/{d.day} {n}" for d in days for n in slots[d].values() if n in unavailable[d]]
    text = table(days, slots)
    if clash:
        text += "\n\n⚠️ 불가로 체크했는데 배정된 사람: " + ", ".join(clash)
    return text, filled


def sync_week(sunday_page, day: date) -> bool:
    """사역 일정의 그 주 담당을 주일 페이지 칸에 옮겨 적습니다. 바뀐 게 있을 때만 씁니다."""
    row = rows(day.year, day.month).get(day)
    if not row:
        return False
    new = {}
    for prop in ROLES.values():
        want, now = _select(row, prop), _select(sunday_page, prop)
        if prop in sunday_page["properties"] and want != now:
            new[prop] = {"select": {"name": want} if want else None}
    if new:
        notion.call("PATCH", f"/pages/{sunday_page['id']}", {"properties": new})
    return bool(new)


def church_chats() -> list[tuple[str, str, str]]:
    """교회 봇이 최근 받은 메시지의 (chat id, 종류, 그룹 이름). 그룹 id 를 찾을 때 한 번 씁니다(토큰은 출력 안 함)."""
    import json

    token = os.environ["CHURCH_TELEGRAM_TOKEN"].strip()
    res = json.load(urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15))
    seen = {}
    for u in res.get("result", []):
        chat = (u.get("message") or u.get("my_chat_member") or {}).get("chat") or {}
        if chat:
            seen[str(chat["id"])] = (chat.get("type", ""), chat.get("title") or "(개인 대화)")
    return [(k, *v) for k, v in seen.items()]


def notify(text: str) -> None:
    """담당자 그룹 알림(새 특송 · 새 광고 · 광고 마감). 교회 봇이 없으면 관리자에게."""
    telegram(text, group=True)


def telegram(text: str, group: bool = False) -> None:
    """관리자(나)에게. group=True 면 교회 봇(CHURCH_TELEGRAM_TOKEN)으로 담당자 그룹(CHURCH_TELEGRAM_CHAT_ID)에,
    교회 봇이 아직 없으면 관리자에게."""
    if group and os.getenv("CHURCH_TELEGRAM_TOKEN") and os.getenv("CHURCH_TELEGRAM_CHAT_ID"):
        token, chat = os.environ["CHURCH_TELEGRAM_TOKEN"].strip(), os.environ["CHURCH_TELEGRAM_CHAT_ID"].strip()
    else:
        token = (os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
        chat = (os.getenv("TELEGRAM_ADMIN_ID") or os.getenv("ALLOWED_CHAT_ID") or "").split(",")[0].strip()
    if not token or not chat:
        print("텔레그램 설정 없음 — 보내지 않음")
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=15).read()


def db_url() -> str:
    return notion.call("GET", f"/databases/{_db()}").get("url", "")


# ── 노션에 보이는 표(허브 · 주일 페이지) ─────────────────────────────────────
MARK = "[자동 일정] "


WARN = " ⚠️"


def issues(have) -> dict:
    """{(날짜, 역할): 이유}. 불가로 체크했는데 배정됐거나, 같은 날 한 사람이 두 칸."""
    out = {}
    for d, page in have.items():
        names = {r: _select(page, prop) for r, prop in ROLES.items()}
        off = set(_select(page, UNAVAILABLE) or [])
        real = [n for n in names.values() if n and n != "-"]
        for r, n in names.items():
            if not n or n == "-":
                continue
            if n in off:
                out[(d, r)] = f"{n} 불가 체크됨"
            elif real.count(n) > 1:
                out[(d, r)] = f"{n} 같은 날 두 칸"
    return out


def grid(year: int, month: int) -> list[list[str]]:
    """단톡방 표 꼴: 머리줄 + 주일마다 한 줄. 이름은 성을 뺍니다, 빈 칸은 '', 문제 칸은 뒤에 ⚠️."""
    have = rows(year, month)
    bad = issues(have)
    out = [["Schedule", *ROLES]]
    for d in sorted(have):
        out.append([f"{d.month:02d}/{d.day:02d}", *[(n or "")[-2:] + (WARN if (d, r) in bad else "")
                                                     for r, n in ((r, _select(have[d], p)) for r, p in ROLES.items())]])
    return out


def kakao(year: int, month: int, rows_=None) -> str:
    """단톡방에 그대로 붙여 넣을 글. rows_ 는 grid() 결과(없으면 노션에서 읽음)."""
    g = rows_ or grid(year, month)
    lines = [f"📅 {month}월 사역 일정"]
    for r in g[1:]:
        lines.append(f"{r[0]}  " + " · ".join(f"{h} {c or '없음'}" for h, c in zip(g[0][1:], r[1:])))
    return "\n".join(lines)


# 파트마다 열 배경색(팀원이 자기 열을 색으로 찾게), '-' 칸은 회색 글자. 열 배경색은 블록 API 에 없어
# 마크다운 API(Notion-Version 2026-12-01)의 <colgroup> 으로 넣습니다. 칸 글자를 고쳐도 열 색은 남습니다(12-02 확인)
COL_COLORS = ["", "blue_bg", "green_bg", "orange_bg", "purple_bg"]
MD_VERSION = "2026-12-01"


def _ann(i, j, text):
    if i == 0:
        return {"bold": True}
    if text.endswith(WARN):
        return {"color": "red"}
    return {"color": "gray"} if text == "-" else {}


def _cell(text, ann):
    return [{"type": "text", "text": {"content": text}, "annotations": ann}] if text else []


def _row(i, r):
    return {"type": "table_row", "table_row": {"cells": [_cell(c, _ann(i, j, c)) for j, c in enumerate(r)]}}


def _same(cells, i, r):
    """글자·색·굵기가 모두 같은지. 꾸밈만 바뀌어도 다시 씁니다."""
    def look(c):
        a = c[0]["annotations"] if c else {}
        return a.get("color", "default"), a.get("bold", False)
    got = [(notion.plain(c), *look(c)) for c in cells]
    return got == [(t, *look(_cell(t, _ann(i, j, t)))) for j, t in enumerate(r)]


def show(parent_id, year, month, after=None, url="", note=""):
    """parent 안에 '[자동 일정] Y년 M월 사역 일정' 표를 두거나 바뀐 줄만 고칩니다. (콜아웃 id, 바뀜) 반환."""
    want = grid(year, month)
    if len(want) == 1:
        return None, False
    title = f"{MARK}{year}년 {month}월 사역 일정"
    box = next((b for b in notion.children(parent_id)
                if b["type"] == "callout" and notion.block_text(b).startswith(title)), None)
    if box is None:
        rich = notion.text(title + (f" — {note}" if note else "") + " · ")
        rich.append({"type": "text", "text": {"content": "불가 날짜 입력하기", "link": {"url": url}}})
        table = {"type": "table", "table": {"table_width": len(want[0]), "has_column_header": True,
                                            "has_row_header": False,
                                            "children": [_row(i, r) for i, r in enumerate(want)]}}
        notion.append(parent_id, [{"type": "callout", "callout": {
            "rich_text": rich, "icon": {"emoji": "📅"}, "color": "gray_background", "children": [table]}}], after=after)
        box = next(b for b in notion.children(parent_id)
                   if b["type"] == "callout" and notion.block_text(b).startswith(title))
        _paint(parent_id, title, want)
        return box["id"], True
    table = next(b for b in notion.children(box["id"]) if b["type"] == "table")
    have = notion.children(table["id"])
    changed = False
    for i, r in enumerate(want):
        if i >= len(have):
            notion.append(table["id"], [_row(i, r)])
            changed = True
        elif not _same(have[i]["table_row"]["cells"], i, r):
            notion.call("PATCH", f"/blocks/{have[i]['id']}", {"table_row": _row(i, r)["table_row"]})
            changed = True
    _paint(parent_id, title, want)
    return box["id"], changed


ROLE_COLORS = dict(zip(ROLES.values(), ("blue", "green", "orange", "purple")))  # 표 열 색과 같게


def paint_options(db_id) -> None:
    """DB 담당 칸(select)의 이름표를 파트 색으로 맞춥니다. 새로 생긴 이름도 다음 실행에 칠해집니다."""
    props = notion.call("GET", f"/databases/{db_id}")["properties"]
    body = {}
    for name, color in ROLE_COLORS.items():
        opts = (props.get(name) or {}).get("select", {}).get("options", [])
        if any(o["color"] != color for o in opts):
            body[name] = {"select": {"options": [{"id": o["id"], "name": o["name"], "color": color} for o in opts]}}
    if body:
        notion.call("PATCH", f"/databases/{db_id}", {"properties": body})


def table_md(want) -> str:
    """열 배경색을 넣은 노션 마크다운 표."""
    cols = "".join(f'<col color="{c}" />' if c else "<col />" for c in COL_COLORS[:len(want[0])])
    out = ['<table header-row="true">', f"<colgroup>{cols}</colgroup>"]
    for i, r in enumerate(want):
        cell = (lambda t: f"<b>{t}</b>") if i == 0 else (
            lambda t: '<span color="gray">-</span>' if t == "-" else f'<span color="red">{t}</span>' if t.endswith(WARN) else t)
        out.append("<tr>" + "".join(f"<td>{cell(t) if t else ''}</td>" for t in r) + "</tr>")
    return "\n".join(out + ["</table>"])


def _paint(page_id, title, want) -> None:
    """콜아웃 안 표에 열 색이 없으면(새로 만든 표) 열 색을 넣은 표로 바꿉니다."""
    path = f"/pages/{page_id}/markdown"
    md = notion.call("GET", path, version=MD_VERSION)["markdown"]
    at = md.find(title.replace("[", "\\[").replace("]", "\\]"))
    end = md.find("</callout>", at)
    if at < 0 or end < 0 or "<colgroup>" in md[at:end]:
        return
    start = md.find("\n|", at, end)
    if start < 0:
        return
    old = "\n".join(ln for ln in md[start + 1:end].split("\n") if ln.startswith("|"))
    notion.call("PATCH", path, {"type": "update_content", "markdown_version": "v2", "update_content": {
        "content_updates": [{"old_str": old, "new_str": table_md(want)}]}}, version=MD_VERSION)


def show_hub(hub_id, today: date, url: str) -> None:
    """허브: 이번 달 표, 마지막 주일 다음 주에는 다음 달 표도. 지난 달 표는 휴지통으로.
    자리는 사람이 옮겨 둔 기존 표 자리(바로 앞 블록 뒤), 없으면 파란 '매주 수요일' 안내 아래."""
    blocks = notion.children(hub_id)
    anchor = next((blocks[i - 1]["id"] for i, b in enumerate(blocks) if i and b["type"] == "callout"
                   and notion.block_text(b).startswith(MARK)), None) or \
        next((b["id"] for b in blocks if b["type"] == "callout" and "매주 수요일" in notion.block_text(b)), None)
    months = [(today.year, today.month)]
    nxt = target_month(today)
    if nxt and nxt not in months:
        months.append(nxt)
    for b in blocks:  # 지난 달 표 정리(우리가 만든 블록만)
        t = notion.block_text(b)
        if b["type"] == "callout" and t.startswith(MARK) and not any(t.startswith(f"{MARK}{y}년 {m}월 ") for y, m in months):
            notion.call("PATCH", f"/blocks/{b['id']}", {"archived": True})
    after = anchor
    for y, m in months:
        note = "불가 날짜를 목요일 오전 9시 전까지 체크해 주세요" if (y, m) == nxt and (y, m) != months[0] else ""
        box, _ = show(hub_id, y, m, after, url, note)
        after = box or after


def show_sunday(page_id, day: date, url: str) -> None:
    """주일 페이지: 첫 제목 바로 앞에 그 달 표."""
    blocks = notion.children(page_id)
    first = next((i for i, b in enumerate(blocks) if b["type"].startswith("heading_")), None)
    after = blocks[first - 1]["id"] if first else (blocks[0]["id"] if first == 0 else None)  # 첫 블록이 제목이면 그 뒤
    show(page_id, day.year, day.month, after, url)
