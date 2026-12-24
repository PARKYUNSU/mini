"""실행 진입점.

  python -m apps.church_lyrics rename              # 수요일: '2026-00-00 주일' 제목을 날짜로
  python -m apps.church_lyrics lyrics [--date YYYY-MM-DD] [--dry-run]   # 토요일: 가사 게시
  python -m apps.church_lyrics harvest             # '확인 완료' 체크된 가사를 가사 DB에 저장
  python -m apps.church_lyrics pp-sync             # 교회 ProPresenter 찬양 라이브러리 사본 받기(GET 만)
  python -m apps.church_lyrics roster-open         # 마지막 주일: 다음 달 '사역 일정' 줄 만들고 알림
  python -m apps.church_lyrics roster-make [--month YYYY-MM] [--dry-run]  # 그 주 목요일: 빈 자리 배정
  python -m apps.church_lyrics church-chats       # 교회 봇이 들어간 텔레그램 그룹 id 찾기
  python -m apps.church_lyrics bulletin           # 주보: 광고 신청(마감까지) · 빈 칸 채우기 · 복사용 글 · 썸네일 (매시 harvest 에 포함)
  python -m apps.church_lyrics sermon 본문_자막.hwp [--preacher 이름]  # 설교 본문 자막 슬라이드 글자 출력

종료 코드: 0 정상 · 1 주일 페이지/'02 찬양' 제목 없음 · 2 콘티가 아직 비어 있음(스케줄러가 2시간 뒤 재시도)
"""
from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import bulletin, special, compare, hwp, notion, propresenter, roster, sermon, setlist, sources

PROJECT_ROOT = Path(__file__).resolve().parents[2]
KST = timezone(timedelta(hours=9))
DATE_PROPERTY = "실제 주일 날짜"
CHECKED_PROPERTY = "확인일"
SECTION = "02찬양"
MARK = "[자동 가사] "
TYPO_LIMIT = 3   # 오탈자 의심이 전체 줄의 1/3 을 넘으면 그 가사는 버립니다
MAX_ISSUES = 10  # 콜아웃에 보여 줄 '확인할 줄' 최대 개수
TODO_TEXT = "확인 완료 (악보와 대조하고, 틀린 곳은 위 가사를 고친 뒤 체크)"


def skip_titles() -> set[str]:
    """가사를 만들지 않을 곡(당분간 고정인 헌금·파송 찬양 등). .env 의 CHURCH_LYRICS_SKIP=곡1,곡2"""
    return {setlist.norm(t) for t in (os.getenv("CHURCH_LYRICS_SKIP") or "").split(",") if t.strip()}


def _env(name):
    return os.environ[name].split("?")[0].strip()


# ── 주일 페이지 ────────────────────────────────────────────────────────────
def sunday_of(page) -> str:
    prop = page["properties"].get(DATE_PROPERTY, {})
    date = prop.get("date") or (prop.get("formula") or {}).get("date")
    if date and date.get("start"):
        return date["start"][:10]
    created = datetime.fromisoformat(page["created_time"].replace("Z", "+00:00"))
    return (created.astimezone(KST) + timedelta(days=4)).strftime("%Y-%m-%d")


def target_sunday(today=None) -> str:
    today = today or datetime.now(KST).date()
    return (today + timedelta(days=(6 - today.weekday()) % 7)).isoformat()


def recent_pages(limit=8):
    return notion.query(
        _env("NOTION_SUNDAY_DB_ID"),
        {"sorts": [{"timestamp": "created_time", "direction": "descending"}]},
        limit=limit,
    )


def rename_job() -> int:
    pages = notion.query(
        _env("NOTION_SUNDAY_DB_ID"),
        {"filter": {"property": "title", "title": {"contains": "-00-00"}}},
    )
    for page in pages:
        title = sunday_of(page) + " 주일"
        notion.call("PATCH", f"/pages/{page['id']}",
                    {"properties": {"title": {"title": notion.text(title)}}})
        print("제목 변경:", title)
    if not pages:
        print("고칠 페이지가 없습니다.")
    return 0


# ── 02 찬양 구역 읽기 ──────────────────────────────────────────────────────
def section_of(blocks):
    """'02 찬양' 제목 다음부터 다음 제목·구분선 전까지의 블록과, 그 마지막 블록 id."""
    start = next(
        (i for i, b in enumerate(blocks)
         if b["type"].startswith("heading_") and SECTION in notion.block_text(b).replace(" ", "")),
        None,
    )
    if start is None:
        return None, None
    section = []
    for block in blocks[start + 1:]:
        if block["type"].startswith("heading_") or block["type"] == "divider":
            break
        section.append(block)
    # 콘티 뒤에 남은 빈 줄 뒤가 아니라 마지막 내용 블록 바로 뒤에 붙입니다.
    filled = [b for b in section if b["type"] != "paragraph" or notion.block_text(b).strip()]
    return section, (filled[-1]["id"] if filled else blocks[start]["id"])


def to_items(section):
    kinds = {"numbered_list_item": "numbered", "bulleted_list_item": "bulleted"}
    items = []
    for block in section:
        if block["type"] in ("callout", "code", "image", "to_do"):
            continue
        rich = list(notion.rich_of(block))
        if block.get("has_children") and block["type"] in kinds:
            for child in notion.children(block["id"]):  # 곡명 아래에 들여쓴 링크
                rich += [{"plain_text": "\n"}] + list(notion.rich_of(child))
        if rich:
            items.append((kinds.get(block["type"], "other"), notion.plain(rich), notion.links(rich)))
    return items


def auto_callouts(blocks):
    for block in blocks:
        if block["type"] == "callout" and notion.block_text(block).startswith(MARK):
            yield block, notion.block_text(block)[len(MARK):].split(" · ")[0].strip()


# ── 가사 DB ────────────────────────────────────────────────────────────────
def lyrics_index() -> dict[str, str]:
    return {setlist.norm(notion.page_title(p)): p["id"]
            for p in notion.query(_env("NOTION_LYRICS_DB_ID"))}


def lyrics_read(page_id) -> str:
    blocks = notion.children(page_id)
    code = [notion.block_text(b) for b in blocks if b["type"] == "code"]
    return "\n\n".join(code or [notion.block_text(b) for b in blocks]).strip()


def lyrics_save(title, lyrics) -> str:
    body = {
        "parent": {"database_id": _env("NOTION_LYRICS_DB_ID")},
        "properties": {
            "title": {"title": notion.text(title)},
            CHECKED_PROPERTY: {"date": {"start": datetime.now(KST).date().isoformat()}},
        },
        "children": [code_block(lyrics)],
    }
    try:
        return notion.call("POST", "/pages", body)["id"]
    except notion.NotionError:  # '확인일' 속성이 없거나 이름이 다른 경우
        del body["properties"][CHECKED_PROPERTY]
        return notion.call("POST", "/pages", body)["id"]


def harvest(page_id, index, dry_run=False) -> int:
    """작업자가 '확인 완료'에 체크한 가사를 가사 DB에 저장합니다."""
    saved = 0
    for block, title in auto_callouts(notion.children(page_id)):
        if setlist.norm(title) in index:
            continue
        kids = notion.children(block["id"])
        checked = any(k["type"] == "to_do" and k["to_do"]["checked"] for k in kids)
        lyrics = compare.tidy("\n\n".join(notion.block_text(k) for k in kids if k["type"] == "code"))
        if checked and lyrics:
            print("가사 DB 저장:", title)
            index[setlist.norm(title)] = "dry-run" if dry_run else lyrics_save(title, lyrics)
            saved += 1
    return saved


# ── 게시할 블록 만들기 ─────────────────────────────────────────────────────
def paragraph(rich):
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": rich}}


def code_block(lyrics):
    return {"object": "block", "type": "code",
            "code": {"rich_text": notion.text(lyrics), "language": "plain text"}}


def callout(song, icon, color, status, lyrics, notes=(), todo=True):
    memo = [notion.text(f"콘티 메모: {song.note}")] if song.note else []
    kids = [paragraph(rich) for rich in memo + list(notes)] + [code_block(compare.slides(lyrics))]
    if todo:
        kids.append({"object": "block", "type": "to_do",
                     "to_do": {"rich_text": notion.text(TODO_TEXT), "checked": False}})
    return {"object": "block", "type": "callout", "callout": {
        "rich_text": notion.text(f"{MARK}{song.title} · {song.role} — {status}"),
        "icon": {"type": "emoji", "emoji": icon},
        "color": color,
        "children": kids,
    }}


PP_STATUS = "사용 후 체크하면 가사 DB에 저장"


def build(song, index, log=None, pp=()):
    """곡 하나의 콜아웃. log 에는 어느 단계에서 끝났는지(stage)와 단계별 수를 남깁니다.
    순서: 가사 DB(📗) → ProPresenter 곡 이름·첫 줄(📘) → 웹 검색 → 웹 가사와 겹치는 ProPresenter 곡(📘) → 웹 가사."""
    log = {} if log is None else log
    saved = index.get(setlist.norm(song.title))
    if saved and saved != "dry-run":
        log["stage"] = "db"
        return callout(song, "📗", "gray_background", "가사 DB에서 가져옴 (확인된 가사)",
                       lyrics_read(saved), todo=False)
    known = propresenter.by_title(song.title, pp)
    if known:
        log["stage"], log["pp"] = "pp_title", known["name"]
        return callout(song, "📘", "blue_background",
                       f"ProPresenter 찬양 라이브러리에서 가져옴 ({known['name']}). {PP_STATUS}", "\n".join(known["lines"]))
    try:
        found = sources.candidates(song.title, song.url, trace=log)
    except Exception as e:  # 검색·모델 오류로 한 곡이 실패해도 나머지 곡은 계속
        log["stage"], log["error"] = "error", type(e).__name__
        return callout(song, "❌", "red_background",
                       f"가사를 가져오지 못함 ({type(e).__name__}). 직접 붙여넣고 체크", "")
    if not found:
        log["stage"] = "no_search" if not log.get("search") else "no_page" if not log.get("pages") else "not_located"
        return callout(song, "❌", "red_background", "가사를 찾지 못함. 직접 붙여넣고 체크", "")
    log["stage"] = "posted"
    log["sources"] = len(found)

    result = compare.compare([c.lyrics for c in found], song.title,
                             tuple(i for i, c in enumerate(found) if c.verify_only))
    known = propresenter.by_lyrics(result.lyrics, pp)
    if known:  # 웹 가사로 찾은 같은 곡의 실제 예배용 가사
        log["stage"], log["pp"], log["sources"] = "pp_lyrics", known["name"], len(found)
        return callout(song, "📘", "blue_background",
                       f"웹 가사와 일치하는 ProPresenter 곡 ({known['name']}). {PP_STATUS}", "\n".join(known["lines"]),
                       [notion.text("웹 출처: ") + [r for i in result.used for r in notion.text(f"[{i + 1}] ", found[i].url)]])
    try:
        spacing, typos = sources.proofread(result.lyrics, song.title)
    except Exception:  # 검증이 실패해도 가사 게시는 계속
        spacing, typos = [], []
    result.lyrics = sources.apply_respace(result.lyrics, spacing)  # 띄어쓰기는 메모 없이 바로 고칩니다
    lines = len([ln for ln in result.lyrics.splitlines() if ln.strip()])
    log["typos"] = len(typos)
    if lines >= compare.MIN_LINES and len(typos) * TYPO_LIMIT > lines:  # 실황 받아쓰기·자동 자막처럼 쓸 수 없는 가사
        log["stage"] = "typo_drop"
        return callout(song, "❌", "red_background",
                       f"가사를 찾지 못함 (찾은 가사에 오탈자 의심 {len(typos)}/{lines}줄이라 버림). 직접 붙여넣고 체크", "",
                       [notion.text("버린 출처: ") + [r for i in result.used for r in notion.text(f"[{i + 1}] ", found[i].url)]])
    notes = [notion.text("출처: ") + [r for i in result.used for r in notion.text(f"[{i + 1}] ", found[i].url)]]
    if result.excluded:
        notes.append(notion.text("다른 곡으로 보여 뺀 출처: ")
                     + [r for i in result.excluded for r in notion.text(f"[{i + 1}] ", found[i].url)])
    for line, suggest in typos[:MAX_ISSUES]:
        notes.append(notion.text(f"오탈자 의심: {line}\n제안: {suggest}"))
    for line, other in result.issues[:MAX_ISSUES]:
        notes.append(notion.text(f"확인할 줄: {line}\n다른 출처: {other or '(해당 줄 없음)'}"))
    if len(result.issues) > MAX_ISSUES:
        notes.append(notion.text(f"외 {len(result.issues) - MAX_ISSUES}줄"))
    if lines < compare.MIN_LINES:
        status = "확인 필요: 출처에 줄바꿈이 없어 줄을 직접 나눠야 함"
    elif typos:
        status = f"확인 필요: 오탈자 의심 {len(typos)}줄" + (
            f", {len(result.issues)}줄이 출처마다 다름" if result.issues else "")
    elif result.status == "differ" and len(result.issues) * 2 > lines:
        status = f"확인 필요: 출처끼리 가사가 대부분 달라 다른 곡일 수 있음 ({len(result.issues)}/{lines}줄)"
    elif result.status == "differ":
        status = f"확인 필요: {len(result.issues)}줄이 출처마다 다름"
    elif result.status == "single":
        status = "확인 필요: 출처가 1곳뿐" + (
            f" (다른 곡으로 보이는 출처 {len(result.excluded)}곳 제외)" if result.excluded else "")
    elif not song.url:
        status = "확인 필요: 링크 없는 곡이라 같은 제목의 다른 곡일 수 있음"
    else:
        return callout(song, "✅", "green_background",
                       f"출처 {len(result.used)}곳 일치. 사용 후 체크하면 가사 DB에 저장", result.lyrics, notes)
    return callout(song, "⚠️", "yellow_background", status, result.lyrics, notes)


def record(logs):
    """곡별 결과를 .cron/job_runs.jsonl 에 남깁니다(실패 단계 집계용). 가사 글자는 남기지 않습니다."""
    from tools.cron_engine.lib.storage import append_job_run

    stamp = datetime.now(KST).strftime("%Y-%m-%dT%H:%M:%S")
    for log in logs:
        append_job_run({"started_at": stamp, **log})


# ── 토요일 작업 ────────────────────────────────────────────────────────────
def lyrics_job(date=None, dry_run=False) -> int:
    pages = recent_pages()
    index = lyrics_index()
    for page in pages[:4]:  # 지난 주일들에서 체크된 가사를 먼저 반영
        harvest(page["id"], index, dry_run)

    date = date or target_sunday()
    page = next((p for p in pages if sunday_of(p) == date), None)
    if not page:
        print(f"{date} 주일 페이지가 없습니다.")
        return 1
    section, anchor = section_of(notion.children(page["id"]))
    if section is None:
        print("'02 찬양' 제목을 찾지 못했습니다.")
        return 1
    songs = setlist.parse(to_items(section))
    if not songs:
        print(f"{date}: 콘티가 아직 없습니다.")
        return 2

    done = {setlist.norm(title) for _, title in auto_callouts(section)} | skip_titles()
    blocks, logs, pp_songs = [], [], propresenter.load()
    for song in songs:
        if setlist.norm(song.title) in done:
            continue
        log = {}
        block = build(song, index, log, pp_songs)
        header = notion.plain([{"plain_text": t["text"]["content"]} for t in block["callout"]["rich_text"]])
        print(header)
        blocks.append(block)
        logs.append({"event": "church_lyrics_song", "sunday": date, "title": song.title, "role": song.role,
                     "has_url": bool(song.url), "icon": block["callout"]["icon"]["emoji"],
                     "status": header.split(" — ", 1)[-1][:80], **log})
    if blocks and not dry_run:
        notion.append(page["id"], blocks, after=anchor)
        record(logs)
    print(f"{date}: {len(songs)}곡 중 {len(blocks)}곡 {'확인(dry-run)' if dry_run else '게시'}")
    return 0


def harvest_job() -> int:
    index = lyrics_index()
    pages = recent_pages()
    print("저장:", sum(harvest(p["id"], index) for p in pages), "곡")
    rc = 0
    if os.getenv("NOTION_ROSTER_DB_ID"):  # 사역 일정 → 허브 표 · 주일 페이지 표와 담당 칸
        rc = show_roster(pages)
    return bulletin_job(pages) or rc


def bulletin_job(pages=None) -> int:
    """다가오는 주일 주보 줄 · [자동 주보] 상자 · 허브 광고 상자 · 마감 알림."""
    if not (os.getenv("NOTION_BULLETIN_DB_ID") and os.getenv("NOTION_NOTICE_DB_ID")):
        return 0
    day_s = target_sunday()
    page = next((p for p in (pages or recent_pages()) if sunday_of(p) == day_s), None)
    songs = []
    try:
        if page:
            section, _ = section_of(notion.children(page["id"]))
            songs = setlist.parse(to_items(section)) if section is not None else []
        day = datetime.fromisoformat(day_s).date()
        if bulletin.sync(day, page and page["id"], songs):
            print("주보 반영:", day_s)
        hub = notion.call("GET", f"/databases/{_env('NOTION_SUNDAY_DB_ID')}")["parent"]["page_id"]
        bulletin.show_hub(hub, day)
        bulletin.alert_due(day)
        bulletin.alert_new()
        if bulletin.ensure_thumb(day):  # 맨 끝: 그림이 실패해도 위 일은 끝난 상태로
            print("썸네일 반영:", day_s)
    except (notion.NotionError, OSError, ImportError) as e:  # OSError: 파일 올리기 · 글꼴, ImportError: Pillow 없음
        print("주보 실패:", str(e)[:200])
        return 1
    return 0


def show_roster(pages=None) -> int:
    try:
        url = roster.db_url()
        hub = notion.call("GET", f"/databases/{_env('NOTION_SUNDAY_DB_ID')}")["parent"]["page_id"]
        roster.show_hub(hub, datetime.now(KST).date(), url)
        if os.getenv("NOTION_SPECIAL_DB_ID"):
            special.show_hub(hub, datetime.now(KST).date())
        for db in (roster._db(), _env("NOTION_SUNDAY_DB_ID")):
            roster.paint_options(db)
        for page in (pages or recent_pages())[:2]:
            day = datetime.fromisoformat(sunday_of(page)).date()
            roster.show_sunday(page["id"], day, url)
            if os.getenv("NOTION_SPECIAL_DB_ID") and special.show_sunday(page["id"], day):
                print("특송 반영:", day)
            if roster.sync_week(page, day):
                print("담당 반영:", day)
    except notion.NotionError as e:  # 일정 표가 실패해도 가사 저장은 끝난 상태로
        print("사역 일정 표 실패:", str(e)[:200])
        return 1
    return 0


ROSTER_STAMP = PROJECT_ROOT / ".cron" / "church_roster_stamp.txt"


def roster_sync_job(now=None) -> int:
    """2분마다: 사역 일정 DB 가 바뀌었을 때만 표를 다시 그립니다. 안 바뀌면 아무것도 찍지 않습니다."""
    if not os.getenv("NOTION_ROSTER_DB_ID"):
        return 0
    stamps = []
    for db in (roster._db(), os.getenv("NOTION_SPECIAL_DB_ID")):  # 사역 일정 · 특송 신청 중 하나라도 바뀌면
        if db:
            top = notion.query(db, {"sorts": [{"timestamp": "last_edited_time", "direction": "descending"}]}, limit=1)
            stamps.append(top[0]["last_edited_time"] if top else "")
    stamp = max(stamps) if stamps else ""
    old = ROSTER_STAMP.read_text().strip() if ROSTER_STAMP.is_file() else ""
    now = now or datetime.now(timezone.utc)
    # 노션 수정 시각은 분 단위라 같은 분에 또 고치면 시각이 그대로 → 최근 3분 안 수정이면 늘 다시 그림
    fresh = bool(stamp) and now - datetime.fromisoformat(stamp.replace("Z", "+00:00")) < timedelta(minutes=3)
    if stamp == old and not fresh:
        return 0
    print("사역 일정 바뀜:", stamp)
    rc = show_roster()
    if rc == 0:
        ROSTER_STAMP.parent.mkdir(parents=True, exist_ok=True)
        ROSTER_STAMP.write_text(stamp + "\n")
        alert_issues()
        if os.getenv("NOTION_SPECIAL_DB_ID"):
            special.alert_new()
    return rc


ROSTER_ALERTED = PROJECT_ROOT / ".cron" / "church_roster_alerted.txt"


def alert_issues(today=None) -> list[str]:
    """이번 달 · 다음 달에서 불가인데 배정됐거나 같은 날 두 칸인 곳을 텔레그램으로. 같은 문제는 한 번만 알립니다."""
    today = today or datetime.now(KST).date()
    months = {(today.year, today.month)} | ({roster.target_month(today)} if roster.target_month(today) else set())
    # 다음 달 줄이 이미 있으면(첫 세팅처럼 미리 만든 달) 그 달도 봅니다
    nxt = (today.replace(day=1) + timedelta(days=32))
    months.add((nxt.year, nxt.month))
    found = []
    for y, m in sorted(months):
        for (d, r), why in sorted(roster.issues(roster.rows(y, m)).items()):
            if d >= today:
                found.append(f"{d.month}/{d.day} {r}: {why}")
    old = set(ROSTER_ALERTED.read_text().splitlines()) if ROSTER_ALERTED.is_file() else set()
    new = [f for f in found if f not in old]
    if new:
        roster.telegram("⚠️ 사역 일정 확인 필요 (노션 표에 빨간 ⚠️)\n" + "\n".join(new) + "\n" + roster.db_url())
        print("알림:", new)
    ROSTER_ALERTED.parent.mkdir(parents=True, exist_ok=True)
    ROSTER_ALERTED.write_text("\n".join(found) + "\n")  # 고쳐진 문제는 빠져서 다시 생기면 또 알림
    return new


def roster_job(cmd, month=None, dry_run=False) -> int:
    if not os.getenv("NOTION_ROSTER_DB_ID"):
        print("NOTION_ROSTER_DB_ID 없음 — 건너뜀")
        return 0
    target = tuple(map(int, month.split("-"))) if month else roster.target_month(datetime.now(KST).date())
    if not target:
        print("마지막 주일 다음 주가 아님 — 건너뜀")
        return 0
    year, mon = target
    if cmd == "roster-open":
        if dry_run:
            print(f"{year}-{mon:02d}: 만들 주일", [d.isoformat() for d in roster.sundays(year, mon)])
            return 0
        made = roster.open_month(year, mon)
        print(f"{year}-{mon:02d}: 주일 {made}줄 만듦")
        url = roster.db_url()
        roster.telegram(f"📅 {mon}월 사역 일정 줄 열림({made}줄 새로). 아래 글을 단톡방에 붙여 넣어 주세요 ↓")
        roster.telegram(f"📢 {mon}월 사역 불가 날짜를 받습니다!\n목요일 오전 9시 전까지 노션에서 날짜 줄의 '사역 불가 인원' 칸에 "
                        f"본인 이름을 추가해 주세요. 9시에 자동 배정됩니다 🙏\n{url}")
        return 0
    if cmd == "roster-remind":
        have = roster.rows(year, mon)
        marked = sum(bool(roster._select(p, roster.UNAVAILABLE)) for p in have.values())
        print(f"{year}-{mon:02d}: 불가 체크 {marked}/{len(have)}줄")
        if not dry_run and have:
            roster.telegram(f"⏰ 내일 오전 9시 {mon}월 사역 자동 배정. 지금까지 불가 체크된 날짜 {marked}/{len(have)}줄.\n"
                            "필요하면 아래 글을 단톡방에 ↓")
            roster.telegram(f"⏰ {mon}월 사역 불가 날짜 체크 내일 오전 9시 마감입니다! 아직이면 노션에서 체크해 주세요\n"
                            + roster.db_url())
        return 0
    text, filled = roster.make_month(year, mon, dry_run)
    print(text, f"\n새로 채운 칸: {filled}")
    if filled and not dry_run:
        roster.telegram(f"📅 {mon}월 사역 배정안 (노션에서 고칠 곳 고치고, 아래 글이나 표 캡처를 단톡방에)\n\n{text}\n\n"
                        + roster.db_url())
        roster.telegram(roster.kakao(year, mon))
    return 0


def sermon_job(path, preacher="") -> int:
    s = sermon.parse(hwp.text(path))
    for w in s.warnings:
        print("⚠️", w)
    for label, text in sermon.slides(s, preacher):
        print(f"\n── {label} ──\n{text.replace(chr(13), chr(10))}")
    return 0


def main(argv=None) -> int:
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env", override=True)
    parser = argparse.ArgumentParser(prog="apps.church_lyrics")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rename")
    sub.add_parser("harvest")
    sub.add_parser("roster-sync", help="사역 일정 DB 가 바뀌었으면 표를 다시 그림(2분마다)")
    sub.add_parser("pp-sync", help="교회 ProPresenter 찬양 라이브러리 사본 받기(GET 만)")
    for name in ("roster-open", "roster-remind", "roster-make"):
        r = sub.add_parser(name)
        r.add_argument("--month", help="YYYY-MM (기본: 마지막 주일 다음 주면 다음 달)")
        r.add_argument("--dry-run", action="store_true", help="노션에 쓰지 않고 결과만 출력")
    p = sub.add_parser("lyrics")
    p.add_argument("--date", help="YYYY-MM-DD (기본: 다가오는 주일)")
    p.add_argument("--dry-run", action="store_true", help="노션에 쓰지 않고 결과만 출력")
    sub.add_parser("church-chats", help="교회 봇이 들어간 그룹 id 찾기(CHURCH_TELEGRAM_CHAT_ID 넣을 값)")
    sub.add_parser("bulletin", help="다가오는 주일 주보 줄 · 복사용 글 · 허브 광고 상자")
    p = sub.add_parser("sermon", help="설교 본문 자막 원고(HWP) → 슬라이드 글자 출력")
    p.add_argument("file")
    p.add_argument("--preacher", default="", help="설교 표지에 넣을 설교자")
    args = parser.parse_args(argv)
    if args.cmd == "church-chats":
        for chat in roster.church_chats():
            print(*chat)
        return 0
    if args.cmd == "bulletin":
        return bulletin_job()
    if args.cmd == "sermon":
        return sermon_job(args.file, args.preacher)
    if args.cmd == "rename":
        return rename_job()
    if args.cmd == "harvest":
        return harvest_job()
    if args.cmd == "pp-sync":
        print("ProPresenter 사본:", propresenter.sync(), "곡")
        return 0
    if args.cmd == "roster-sync":
        return roster_sync_job()
    if args.cmd.startswith("roster-"):
        return roster_job(args.cmd, args.month, args.dry_run)
    return lyrics_job(args.date, args.dry_run)
