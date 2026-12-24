"""주보: 광고는 '광고 신청' 폼으로 받고 마감까지 들어온 것만 그 주 주보에, 나머지 칸은 이미 있는 자료로 채웁니다.

- 광고 DB ``NOTION_NOTICE_DB_ID``: 제목 · 내용 · 종류(광고/공동체 일정) · 시작 주일 · 끝 주일 · 매주 · 순서 · 주보 제외.
  마감(주일 0시에서 ``CHURCH_BULLETIN_DEADLINE_HOURS`` 시간 전, 기본 24 = 금요일 23:59 까지) 뒤에 들어온 신청은 다음 주로 밀립니다.
- 주보 DB ``NOTION_BULLETIN_DB_ID``: 주일마다 한 줄을 만들고 빈 칸만 채웁니다(사람이 쓴 칸은 덮지 않음).
  헌금 ← 특송 DB 팀 · 성경 · 설교 제목 ← '자막 원고' 칸에 올린 HWP.
- 썸네일: '설교 제목' · '성경' 이 차면 그려서 '썸네일' 칸에(노란 글자는 '강조어' 칸, 비면 마지막 단어). 제목이 바뀌면 다시 만듭니다.
- 주보 페이지 맨 위 ``[자동 주보]`` 상자: 마감 · 건수 · HWP 칸 순서대로 붙여 넣을 복사용 글. 바뀌었을 때만 다시 만듭니다.
"""
from __future__ import annotations

import html
import os
import re
import tempfile
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from . import hwp, notion, roster, sermon, special, thumb

KST = timezone(timedelta(hours=9))
MARK = "[자동 주보] "
FAR = date(9999, 12, 31)
ORDER = ["찬양", "기도", "헌금", "나눔", "광고", "성경", "설교 제목", "설교", "설교 후 찬양", "축도"]  # HWP 왼쪽 칸 순서
LABEL = {"설교 제목": "제목", "설교 후 찬양": "찬양"}
SAME_AS_LAST = ("찬양", "광고", "설교", "설교 후 찬양", "축도")  # 매주 거의 같은 칸: 비어 있으면 지난 주보에서


def _notice_db() -> str:
    return os.environ["NOTION_NOTICE_DB_ID"]


def _bulletin_db() -> str:
    return os.environ["NOTION_BULLETIN_DB_ID"]


def deadline(day: date) -> datetime:
    hours = float(os.getenv("CHURCH_BULLETIN_DEADLINE_HOURS") or 24)
    return datetime(day.year, day.month, day.day, tzinfo=KST) - timedelta(hours=hours)


def _title(page) -> str:
    """제목 칸. 폼에서 질문 이름을 바꾸면 칸 이름도 바뀌어서(12-08 '제목' → '광고 제목') 이름 대신 종류로 찾습니다."""
    return notion.page_title(page).strip()


def due_text(day: date) -> str:
    """사람이 읽는 마감: '토 00:00' 은 금요일인지 토요일인지 헷갈려(12-08 회장님 질문) 1분 앞 '12/11(금) 23:59' 로."""
    d = deadline(day) - timedelta(minutes=1)
    ampm = "오전" if d.hour < 12 else "오후"
    return f"{d.month}/{d.day}({'월화수목금토일'[d.weekday()]}) {ampm} {(d.hour - 1) % 12 + 1}:{d:%M}"


def _d(s: str) -> date | None:
    return date.fromisoformat(s) if s else None


def _created(page) -> datetime:
    return datetime.fromisoformat(page["created_time"].replace("Z", "+00:00")).astimezone(KST)


def window(page) -> tuple[date, date]:
    """이 신청이 실리는 첫 주일과 마지막 주일. 시작 주일 마감 뒤에 들어왔으면 다음 주부터."""
    t = lambda k: special._txt(page, k)  # noqa: E731
    created = _created(page)
    start = _d(t("시작 주일"))
    if not start:
        c = created.date()
        start = c + timedelta(days=(6 - c.weekday()) % 7)
    while created > deadline(start):
        start += timedelta(days=7)
    if (page["properties"].get("매주") or {}).get("checkbox"):
        end = FAR
    else:
        end = max(_d(t("끝 주일")) or start, start)
    return start, end


def notices(day: date, pages=None) -> tuple[list[dict], list[dict]]:
    """(광고, 공동체 일정): 이 주일에 실을 신청. 순서 칸 → 들어온 순."""
    if pages is None:
        pages = notion.query(_notice_db(), {"sorts": [{"timestamp": "created_time", "direction": "ascending"}]})
    on = []
    for p in pages:
        if not _title(p) or (p["properties"].get("주보 제외") or {}).get("checkbox"):
            continue
        start, end = window(p)
        if start <= day <= end:
            on.append(p)
    num = lambda p: (p["properties"].get("순서") or {}).get("number")  # noqa: E731
    on.sort(key=lambda p: (num(p) if num(p) is not None else 50, p["created_time"]))
    events = sorted((p for p in on if special._txt(p, "종류") == "공동체 일정"), key=lambda p: window(p)[1])
    return [p for p in on if p not in events], events


_LABEL = re.compile(r"(?<=[^\s\-•*])\s+(?=(?:[-•*]\s*)?[가-힣A-Za-z]{1,8}\s*[:：](?!//))")


def body_lines(text: str) -> list[str]:
    """광고 내용 줄. 노션 폼 답칸은 엔터가 안 먹어 한 줄로 오므로(12-08), 한 줄이면 '날짜 :' · '장소 :' 같은 항목 앞에서 나눕니다."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) == 1:
        lines = [x.strip().rstrip("/·,").strip() for x in _LABEL.split(lines[0]) if x.strip()]
    return lines


def copy_text(row, songs, ads, events) -> str:
    """HWP 주보 틀 순서의 붙여 넣기용 글."""
    t = lambda k: special._txt(row, k) if row else ""  # noqa: E731
    out = ["[예배 순서]"] + [f"{LABEL.get(k, k)}\t{t(k)}" for k in ORDER]
    main = [s for s in songs if s.role == "찬양"]
    after = [s for s in songs if s.role != "찬양"]
    out += ["", "[찬양]"] + [f"{i}. {s.title}" for i, s in enumerate(main, 1)]
    out += [f"* {s.role} – {s.title}" for s in after]
    out += ["", "[공동체 일정]"] + [f"{_title(p)}" + (f" - {special._txt(p, '내용')}" if special._txt(p, "내용") else "")
                                 for p in events]
    out += ["", "[광고]"]
    for i, p in enumerate(ads, 1):
        out.append(f"{i}. {_title(p)}")
        out += body_lines(special._txt(p, "내용"))
        link = special._txt(p, "링크")
        if link and link not in special._txt(p, "내용"):
            out.append(f"- 링크: {link}")
    return "\n".join(out)


_URL_IN = re.compile(r"https?://[^\s<>\"')]+")


def _html_line(text: str) -> str:
    """한 줄을 HTML 로(주소는 누를 수 있게)."""
    out, last = [], 0
    for m in _URL_IN.finditer(text):
        out += [html.escape(text[last:m.start()]), f'<a href="{html.escape(m.group())}">{html.escape(m.group())}</a>']
        last = m.end()
    return "".join(out + [html.escape(text[last:])])


def web_item(day: date, ads, events, row=None) -> dict:
    """온라인 주보(Framer 'Posts' 한 칸) 내용. slug 는 날짜라 같은 주는 고쳐 씁니다(12-15)."""
    t = lambda k: special._txt(row, k) if row else ""  # noqa: E731
    h = []
    if t("설교 제목") or t("성경"):
        h += ["<h3>말씀</h3>", "<p>" + "<br>".join(_html_line(x) for x in (t("설교 제목"), t("성경"), t("설교")) if x) + "</p>"]
    if events:
        h += ["<h3>공동체 일정</h3>", "<ul>"] + [f"<li>{_html_line(_title(p))}</li>" for p in events] + ["</ul>"]
    h.append("<h3>광고</h3>")
    for i, p in enumerate(ads, 1):
        # 광고가 10개 넘어도 짧게: 제목은 굵은 글, 내용 줄은 한 문단 안에서 줄바꿈(12-15)
        lines = [f"<strong>{i}. {html.escape(_title(p))}</strong>"] + [_html_line(x) for x in body_lines(special._txt(p, "내용"))]
        h.append("<p>" + "<br>".join(lines) + "</p>")
        link = special._txt(p, "링크")
        if link and link not in special._txt(p, "내용"):
            h.append(f'<p><a href="{html.escape(link)}">바로가기</a></p>')
    return {"slug": day.isoformat(), "title": f"{day.month}/{day.day} 주보",
            "description": t("설교 제목") or f"광고 {len(ads)}건 · 일정 {len(events)}건",
            "category": "주보", "readTime": f"광고 {len(ads)}건", "date": day.isoformat(), "html": "\n".join(h)}


# ── 주보 DB 한 줄 ───────────────────────────────────────────────────────────
def row(day: date, sunday_page_id: str | None = None) -> dict:
    """그 주일 주보 줄(없으면 만듦)."""
    found = notion.query(_bulletin_db(), {"filter": {"property": "주일 날짜", "date": {"equals": day.isoformat()}}})
    if found:
        return found[0]
    props = {"주보 제목": {"title": notion.text(f"{day.isoformat()} 주보")},
             "주일 날짜": {"date": {"start": day.isoformat()}},
             "상태": {"select": {"name": "작성중"}}}
    if sunday_page_id:
        props["주일 페이지"] = {"relation": [{"id": sunday_page_id}]}
    return notion.call("POST", "/pages", {"parent": {"database_id": _bulletin_db()}, "properties": props})


def _sermon_from_files(page) -> sermon.Sermon | None:
    """'자막 원고' 칸의 첫 HWP(파일 앞 8바이트가 OLE 서명인 것). 노션 화면에서 올린 파일만 됩니다(API 는 .hwp 업로드 거부)."""
    for f in (page["properties"].get("자막 원고") or {}).get("files") or []:
        url = (f.get("file") or f.get("external") or {}).get("url")
        if not url:
            continue
        data = urllib.request.urlopen(url, timeout=30).read()
        if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            continue
        with tempfile.NamedTemporaryFile(suffix=".hwp") as tmp:
            tmp.write(data)
            tmp.flush()
            return sermon.parse(hwp.text(tmp.name))
    return None


def prefill(page, day: date) -> dict:
    """빈 칸만 채울 값. 사람이 쓴 칸은 그대로."""
    want = {}
    last = notion.query(_bulletin_db(), {"filter": {"property": "주일 날짜", "date": {"before": day.isoformat()}},
                                         "sorts": [{"property": "주일 날짜", "direction": "descending"}]}, limit=1)
    for k in SAME_AS_LAST:
        if last and special._txt(last[0], k):
            want[k] = special._txt(last[0], k)
    teams = [special._txt(p, "팀") for p in special.rows(day)] if os.getenv("NOTION_SPECIAL_DB_ID") else []
    teams = list(dict.fromkeys(x for x in teams if x))
    if teams:
        want["헌금"] = ", ".join(teams)
    s = _sermon_from_files(page)
    if s and s.groups:
        want["성경"] = sermon.ref(s.groups[0])
    if s and s.title:
        want["설교 제목"] = s.title
    return {k: {"rich_text": notion.text(v)} for k, v in want.items() if not special._txt(page, k)}


def _media(p) -> bool:
    props = p["properties"]
    return bool((props.get("이미지") or {}).get("files") or (props.get("QR") or {}).get("files"))


def _box(day, ads, events, text, form) -> dict:
    head = notion.text(f"{MARK}광고 마감 {due_text(day)} · 광고 {len(ads)}건 · 일정 {len(events)}건 · ")
    head += [{"type": "text", "text": {"content": "광고 신청하기", "link": {"url": form}}}]
    kids = [{"type": "paragraph", "paragraph": {"rich_text": notion.text(
                "아래 글을 복사해 HWP 주보 틀에 붙여 넣으세요. 광고는 '광고 신청'에서 고치면 1시간 안에 다시 만들어집니다.")}},
            {"type": "code", "code": {"rich_text": notion.text(text), "language": "plain text"}}]
    for i, p in enumerate(ads, 1):  # 그림은 복사용 글에 못 넣어 광고 페이지 링크로(노션 파일 주소는 1시간 뒤 만료)
        if _media(p):
            kids.append({"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": notion.text(f"🖼 {i}. {_title(p)} — ")
                         + [{"type": "text", "text": {"content": "이미지·QR 내려받기", "link": {"url": p["url"]}}}]}})
    return {"type": "callout", "callout": {"rich_text": head, "icon": {"emoji": "📰"},
                                           "color": "gray_background", "children": kids}}


def _upload_png(name: str, data: bytes) -> str:
    up = notion.call("POST", "/file_uploads", {"filename": name, "content_type": "image/png"})
    boundary = "----qr" + os.urandom(8).hex()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: image/png\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(up["upload_url"], data=body, method="POST", headers={
        "Authorization": "Bearer " + os.environ["NOTION_TOKEN"], "Notion-Version": notion.VERSION,
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    urllib.request.urlopen(req, timeout=30).read()
    return up["id"]


def qr_name(link: str) -> str:
    import hashlib
    return f"QR-{hashlib.sha1(link.encode()).hexdigest()[:8]}.png"  # 링크가 바뀌면 이름이 달라져 다시 만듦


_URL = re.compile(r"https?://[^\s)\]>\"']+")


def qr_link(page) -> str:
    """QR 로 만들 주소: '링크' 칸, 없으면 내용의 첫 URL. shortcut: 내용에 URL 이 여럿이면 첫 것만, 필요해지면 링크 칸을 쓰게 안내."""
    link = special._txt(page, "링크") or next(iter(_URL.findall(special._txt(page, "내용"))), "")
    # 한글 주소(bit.ly/엎드림…)는 퍼센트 인코딩해야 어느 폰 카메라로도 같은 곳으로 열림
    return urllib.parse.quote(link, safe=":/?#[]@!$&'()*+,;=%~") if link else ""


def ensure_qr(page) -> bool:
    """'링크' 칸이 있으면 QR 그림을 만들어 'QR' 칸에 붙입니다. 이미 같은 링크의 QR 이면 그대로. 만들었으면 True."""
    import io

    import segno

    link = qr_link(page)
    if not link or "QR" not in page["properties"]:
        return False
    name = qr_name(link)
    if any(f.get("name") == name for f in page["properties"]["QR"]["files"]):
        return False
    buf = io.BytesIO()
    segno.make(link, error="m").save(buf, kind="png", scale=12, border=2)
    fid = _upload_png(name, buf.getvalue())
    notion.call("PATCH", f"/pages/{page['id']}", {"properties": {"QR": {"files": [
        {"type": "file_upload", "file_upload": {"id": fid}, "name": name}]}}})
    return True


def ensure_thumb(day: date) -> bool:
    """그 주 주보의 '썸네일' 칸에 설교 썸네일. 사람이 직접 올린 그림이 있으면 두고, 만들었으면 True."""
    page = row(day)
    t = lambda k: special._txt(page, k)  # noqa: E731
    if "썸네일" not in page["properties"] or not (t("설교 제목") and t("성경")):
        return False
    args = (day, t("설교 제목"), t("성경"), t("설교"), t("강조어"))
    name = thumb.name(*args)
    old = [f.get("name") or "" for f in page["properties"]["썸네일"]["files"]]
    if name in old or any(not x.startswith("썸네일-") for x in old):
        return False
    fid = _upload_png(name, thumb.render(*args))
    notion.call("PATCH", f"/pages/{page['id']}", {"properties": {"썸네일": {"files": [
        {"type": "file_upload", "file_upload": {"id": fid}, "name": name}]}}})
    return True


def form_url() -> str:
    """공개 폼 링크(``CHURCH_NOTICE_FORM_URL``, 노션 '양식 공유'의 notion.site 주소)가 있으면 그것, 없으면 노션 안 폼 보기."""
    if os.getenv("CHURCH_NOTICE_FORM_URL"):
        return os.environ["CHURCH_NOTICE_FORM_URL"].strip()
    db = _notice_db()
    for v in notion.call("GET", f"/views?database_id={db}", version=roster.MD_VERSION)["results"]:
        full = notion.call("GET", f"/views/{v['id']}", version=roster.MD_VERSION)
        if full.get("type") == "form":
            return full["url"]
    return notion.call("GET", f"/databases/{db}").get("url", "")


def sync(day: date, sunday_page_id: str | None, songs) -> bool:
    """그 주일 주보 줄을 만들고 빈 칸을 채우고 [자동 주보] 상자를 고칩니다. 상자가 바뀌었으면 True."""
    page = row(day, sunday_page_id)
    fill = prefill(page, day)
    if sunday_page_id and not (page["properties"].get("주일 페이지") or {}).get("relation"):
        fill["주일 페이지"] = {"relation": [{"id": sunday_page_id}]}  # 수요일 주일 페이지가 생기기 전에 만든 줄
    if fill:
        page = notion.call("PATCH", f"/pages/{page['id']}", {"properties": fill})
    pages = notion.query(_notice_db(), {"sorts": [{"timestamp": "created_time", "direction": "ascending"}]})
    if any([ensure_qr(p) for p in pages if qr_link(p)]):  # 리스트로: 하나 만들고 멈추지 않게
        pages = notion.query(_notice_db(), {"sorts": [{"timestamp": "created_time", "direction": "ascending"}]})
    ads, events = notices(day, pages)
    want = _box(day, ads, events, copy_text(page, songs, ads, events), form_url())
    blocks = notion.children(page["id"])
    old = next((b for b in blocks if b["type"] == "callout" and notion.block_text(b).startswith(MARK)), None)
    if old:
        same = notion.block_text(old) == special._local(want["callout"]["rich_text"]) and \
            [notion.block_text(k) for k in notion.children(old["id"])] == \
            [special._local(special.rich_of_new(k)) for k in want["callout"]["children"]]
        if same:
            return False
        notion.call("PATCH", f"/blocks/{old['id']}", {"archived": True})
    rest = [b for b in blocks if not old or b["id"] != old["id"]]
    # API 에 '맨 앞' 삽입이 없어 첫 블록(작성 안내) 바로 뒤에 둡니다
    notion.append(page["id"], [want], after=rest[0]["id"] if rest else None)
    return True


DUE_SEEN = os.path.join(os.path.dirname(__file__), "..", "..", ".cron", "church_bulletin_due.txt")


def alert_due(day: date, now: datetime | None = None) -> bool:
    """마감이 지나면 한 번 텔레그램: 실을 광고 목록과 마감 뒤 신청 수."""
    now = now or datetime.now(KST)
    if now < deadline(day):
        return False
    try:
        if open(DUE_SEEN).read().strip() == day.isoformat():
            return False
    except FileNotFoundError:
        pass
    pages = notion.query(_notice_db())
    ads, events = notices(day, pages)
    late = [p for p in pages if _title(p) and _created(p) > deadline(day)]
    roster.notify(f"📰 {day.month}/{day.day} 주보 광고 마감\n광고 {len(ads)}건 · 일정 {len(events)}건"
                    + "".join(f"\n- {_title(p)}" for p in ads)
                    + (f"\n마감 뒤 신청 {len(late)}건은 다음 주로" if late else ""))
    with open(DUE_SEEN, "w") as f:
        f.write(day.isoformat())
    return True


EXAMPLE_TITLE = "광고 신청 작성 예시"  # 허브 아래 예시 그림 페이지(12-08). 제목으로 찾습니다
GUIDE = "광고는 '광고 신청하기'에 적어 주세요. 마감까지 들어온 광고만 그 주 주보에 실리고, 늦으면 다음 주에 실립니다. 아래는 이번 주 실릴 광고입니다."


def show_hub(hub_id, day: date) -> bool:
    """허브에 광고 신청 링크 · 이번 주 마감 · 실릴 광고 목록(처음엔 특송 상자 아래). 바뀌었을 때만 고칩니다."""
    ads, events = notices(day)
    head = notion.text(f"{MARK}{day.month}/{day.day} 주보 광고 · 마감 {due_text(day)} · ")
    head += [{"type": "text", "text": {"content": "광고 신청하기", "link": {"url": form_url()}}}]
    blocks = notion.children(hub_id)
    ex = next((b["id"] for b in blocks if b["type"] == "child_page" and b["child_page"]["title"] == EXAMPLE_TITLE), "")
    if ex:
        head += notion.text(" · ") + [{"type": "text", "text": {"content": "작성 예시",
                                                                 "link": {"url": f"https://www.notion.so/{ex.replace('-', '')}"}}}]
    who = lambda p: f" ({special._txt(p, '담당자')})" if special._txt(p, "담당자") else ""  # noqa: E731
    items = [GUIDE] + ([f"{_title(p)}{who(p)}" for p in events + ads] or ["아직 신청 없음"])
    want = {"type": "callout", "callout": {"rich_text": head, "icon": {"emoji": "📢"}, "color": "blue_background",
                                           "children": [{"type": "paragraph", "paragraph": {"rich_text": notion.text(GUIDE)}}]
                                           + [{"type": "bulleted_list_item",
                                               "bulleted_list_item": {"rich_text": notion.text(x)}} for x in items[1:]]}}
    old = next((b for b in blocks if b["type"] == "callout" and notion.block_text(b).startswith(MARK)), None)
    if old:
        links = lambda rt: [(t.get("text") or {}).get("link") for t in rt]  # noqa: E731  링크만 바뀐 것도 고침(짧은 주소 12-09)
        if notion.block_text(old) == special._local(head) and links(old["callout"]["rich_text"]) == links(head) and \
                [notion.block_text(k) for k in notion.children(old["id"])] == items:
            return False
        # 자리를 지키려고 상자는 그대로 두고 글과 안쪽만 바꿈(사람이 상자를 맨 위로 옮겨도 유지)
        notion.call("PATCH", f"/blocks/{old['id']}", {"callout": {"rich_text": head}})
        for k in notion.children(old["id"]):
            notion.call("PATCH", f"/blocks/{k['id']}", {"archived": True})
        notion.append(old["id"], want["callout"]["children"])
        return True
    else:  # 처음 한 번: 특송 상자 뒤(없으면 마지막 [자동 일정] 표 뒤)
        marks = [i for i, b in enumerate(blocks) if b["type"] == "callout"
                 and notion.block_text(b).startswith((special.MARK, roster.MARK))]
        after = blocks[marks[-1]]["id"] if marks else None
    notion.append(hub_id, [want], after=after)
    return True


NOTICE_SEEN = os.path.join(os.path.dirname(__file__), "..", "..", ".cron", "church_notice_seen.txt")


def alert_new(pages=None) -> list[str]:
    """새 광고 신청을 텔레그램으로(엉뚱한 신청은 '주보 제외' 체크로 뺌). 처음 실행 때는 기억만 합니다."""
    pages = notion.query(_notice_db()) if pages is None else pages
    pages = [p for p in pages if _title(p)]
    try:
        seen, first = set(open(NOTICE_SEEN).read().split()), False
    except FileNotFoundError:
        seen, first = set(), True
    new = [p for p in pages if p["id"] not in seen]
    if new and not first:
        lines = []
        for p in new:
            start, end = window(p)
            when = f"{start.month}/{start.day}" + ("부터 매주" if end == FAR else f"~{end.month}/{end.day}" if end != start else "")
            lines.append(f"- {_title(p)} ({special._txt(p, '담당자') or '이름 없음'}) · {when} 주보")
        roster.notify("📢 새 광고 신청\n" + "\n".join(lines) + "\n이상하면 '광고 신청'에서 '주보 제외' 체크\n"
                        + notion.call("GET", f"/databases/{_notice_db()}").get("url", ""))
    with open(NOTICE_SEEN, "w") as f:
        f.write("\n".join(sorted(seen | {p["id"] for p in pages})) + "\n")
    return [] if first else [p["id"] for p in new]
