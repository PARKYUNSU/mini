"""가사 후보를 웹에서 가져옵니다.

원칙: 모델은 가사를 쓰지 않습니다. 검색으로 받은 본문에 줄 번호를 붙여 보내고,
모델에게는 "가사가 몇 번째 줄부터 몇 번째 줄까지인가"만 묻습니다. 가사 글자는
항상 원문에서 코드가 잘라냅니다.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .compare import OTHER_SONG, agreement, key, tidy

# 유튜브 페이지 본문은 자동 생성 자막(음성 인식)이라 '잔치→친트' 같은 오타가 섞입니다. 출처로 쓰지 않습니다.
EXCLUDED_DOMAINS = ("youtube.com", "youtu.be")
BUGS = "https://music.bugs.co.kr"
MAX_BUGS_TRACKS = 8
SAME_SONG = 0.5  # 트랙끼리 줄이 이만큼 겹치면 같은 곡을 다른 팀이 부른 것으로 봅니다
MAX_LINES = 500
MAX_CHARS = 20000


@dataclass
class Candidate:
    url: str
    lyrics: str
    verify_only: bool = False   # 다른 출처가 있으면 대조에만 씁니다(벅스)


def _tavily_key() -> str:
    """저장소의 다른 Tavily 사용처와 같은 키·보정(vly- → tvly-)."""
    raw = (os.getenv("TAVILY_API_KEY") or "").strip()
    if raw.startswith("vly-"):
        return "t" + raw
    return raw


def gemini_keys() -> list[str]:
    """이 작업용 키: GEMINI_API_KEY_2 ~ _20 중 값이 있는 것(1번 키는 다른 작업용으로 남김)."""
    keys = [(os.getenv(f"GEMINI_API_KEY_{i}") or "").strip() for i in range(2, 21)]
    return list(dict.fromkeys(k for k in keys if k))


def youtube_title(url: str) -> str | None:
    """콘티의 유튜브 링크에서 영상 제목을 읽습니다(같은 제목의 다른 곡 구분용)."""
    try:
        q = urllib.parse.urlencode({"url": url, "format": "json"})
        with urllib.request.urlopen("https://www.youtube.com/oembed?" + q, timeout=15) as res:
            return json.load(res).get("title")
    except Exception:
        return None


def site(url: str) -> str:
    """같은 출처인지 가리는 이름. 네이버 블로그·다음 카페는 주소 앞부분이 같아도 주인(블로그·카페)마다 다른 출처입니다."""
    u = urllib.parse.urlparse(url)
    host = u.netloc.removeprefix("m.")
    first = u.path.strip("/").split("/")[0]
    if host == "blog.naver.com":
        owner = urllib.parse.parse_qs(u.query).get("blogId", [""])[0]
        return f"{host}/{owner or first}"
    if host == "cafe.daum.net":
        return f"{host}/{first}"
    return host


def search(query: str, max_results: int = 10) -> list[dict]:
    from tavily import TavilyClient

    res = TavilyClient(api_key=_tavily_key()).search(
        query=query,
        search_depth="advanced",
        include_raw_content=True,
        max_results=max_results,
    )
    return [r for r in res.get("results", []) if r.get("raw_content")]


def locate(title: str, hint: str | None, docs: list[list[str]]) -> list[tuple[int, int] | None]:
    """문서마다 가사 구간의 (시작 줄, 끝 줄)을 모델에게 묻습니다. 무료 키 하루 호출 수가 적어서 곡당 한 번만 부릅니다."""
    body = "\n\n".join(
        f"=== 문서 {d} ===\n" + "\n".join(f"{i}| {ln}" for i, ln in enumerate(lines))
        for d, lines in enumerate(docs)
    )
    prompt = (
        f"아래는 웹페이지 {len(docs)}개의 본문에 줄 번호를 붙인 것이다. 문서마다 찬양 '{title}'의 가사가 "
        "시작하는 줄과 끝나는 줄의 번호를 찾아라.\n"
        + (f"참고: 이 곡의 유튜브 영상 제목은 '{hint}'이다.\n" if hint else "")
        + "- 가사를 직접 쓰지 말고 줄 번호만 답한다.\n"
        "- 제목, 가수 소개, 광고, 댓글, 다른 곡의 가사는 구간에서 제외한다.\n"
        "- 그 문서에 이 곡의 가사가 없거나 다른 곡이면 found를 false로 한다.\n"
        'JSON으로만 답한다: {"spans": [{"doc": 문서 번호, "found": true 또는 false, "start": 정수, "end": 정수}, ...]}\n\n'
        + body
    )
    # 저장소 공용 호출: 429 면 다음 키로 넘기고, 모든 키가 막히면 쿨다운 후 재시도.
    from core.config.agent_config import GEMINI_MODEL
    from core.llm.agent_gemini import gemini_sdk_generate_json

    raw = gemini_sdk_generate_json(gemini_keys(), GEMINI_MODEL, prompt)
    out: list[tuple[int, int] | None] = [None] * len(docs)
    try:
        spans = json.loads(raw)["spans"]
    except (KeyError, TypeError, ValueError):
        return out
    for span in spans if isinstance(spans, list) else []:
        try:
            d, start, end = int(span["doc"]), int(span["start"]), int(span["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if span.get("found") and 0 <= d < len(docs) and 0 <= start <= end < len(docs[d]):
            out[d] = (start, end)
    return out


def _bugs_get(url: str) -> str:
    time.sleep(0.5)  # 곡당 여러 번 받으므로 간격을 둡니다
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read().decode("utf-8", "replace")


def bugs_tracks(title: str) -> list[tuple[str, str, str]]:
    """벅스 곡 검색 결과 (트랙 번호, 곡명, 가수). 검색 페이지 HTML 을 읽습니다."""
    page = _bugs_get(f"{BUGS}/search/track?q=" + urllib.parse.quote(title))
    out = []
    for m in re.finditer(r'<tr[^>]*trackId="(\d+)"[^>]*>(.*?)</tr>', page, re.S):
        name = re.search(r'<p class="title"[^>]*>.*?title="([^"]*)"', m.group(2), re.S)
        artist = re.search(r'<p class="artist"[^>]*>.*?title="([^"]*)"', m.group(2), re.S)
        if name:
            out.append((m.group(1), html.unescape(name.group(1)), html.unescape(artist.group(1)) if artist else ""))
    return out


def bugs_lyrics(track_id: str) -> str:
    """벅스 곡 페이지의 가사. Tavily 를 거치면 사라지는 줄바꿈이 직접 받으면 남아 있습니다."""
    m = re.search(r"<xmp>(.*?)</xmp>", _bugs_get(f"{BUGS}/track/{track_id}"), re.S)
    return tidy(html.unescape(m.group(1))) if m else ""


def _artist_in(artist: str, hint: str | None) -> bool:
    """'어노인팅(Anointing)' 의 어느 이름이든 유튜브 영상 제목에 있으면 같은 가수로 봅니다."""
    from .setlist import norm

    return bool(hint) and any(len(norm(n)) >= 2 and norm(n) in norm(hint) for n in re.split(r"[()（）,&/]", artist))


def _majority_track(tracks: list[tuple[str, str, str]]) -> tuple[str, str] | None:
    """가사가 있는 트랙의 과반이 같은 가사면 그 트랙. 같은 곡을 여러 팀이 부른 경우입니다."""
    texts = {t[0]: lyrics for t in tracks if (lyrics := bugs_lyrics(t[0]))}
    for track_id, lyrics in texts.items():
        same = sum(agreement(lyrics, other) >= SAME_SONG for other in texts.values())  # 자기 자신 포함
        if same * 2 > len(texts):
            return track_id, lyrics
    return None


def bugs_candidate(title: str, hint: str | None, others: list[Candidate]) -> Candidate | None:
    """같은 제목의 다른 곡이 많아 트랙을 가려 고릅니다. 다른 출처가 있으면 가장 많이 겹치는 트랙,
    없으면 유튜브 제목의 가수와 같은 트랙, 제목이 같은 트랙이 하나뿐이면 그 트랙,
    그것도 아니면 과반이 같은 가사인 트랙. 못 가리면 쓰지 않습니다."""
    from .setlist import norm

    tracks = [t for t in bugs_tracks(title) if norm(t[1]) == norm(title)]
    found = None
    if others:
        best = OTHER_SONG
        for track_id, _, _ in tracks[:MAX_BUGS_TRACKS]:
            lyrics = bugs_lyrics(track_id)
            score = max((agreement(lyrics, c.lyrics) for c in others), default=0.0) if lyrics else 0.0
            if score >= best:
                best, found = score, (track_id, lyrics)
    else:
        picks = [t for t in tracks if _artist_in(t[2], hint)] or (tracks if len(tracks) == 1 else [])
        for track_id, _, _ in picks[:MAX_BUGS_TRACKS]:
            lyrics = bugs_lyrics(track_id)
            if lyrics:
                found = (track_id, lyrics)
                break
        if not picks:
            found = _majority_track(tracks[:MAX_BUGS_TRACKS])
    return Candidate(f"{BUGS}/track/{found[0]}", found[1], verify_only=True) if found else None


def youtube_song_title(hint: str | None, title: str) -> str | None:
    """영상 제목에서 콘티 곡명과 앞뒤로 포함 관계인 한글 조각. 콘티 곡명이 실제 곡명과 조금 다를 때 다시 찾는 데 씁니다:
    'F.I.A LIVE WORSHIP - 주 예수 내 맘에 들어와 (찬송가 289장) / WHAT A...' + '주 예수 내 맘에 들어와 계시니' → '주 예수 내 맘에 들어와'."""
    from .setlist import norm

    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", hint or "")
    for piece in re.split(r"\s[-–—|/·I]\s|[|/]", text):
        piece = " ".join(re.sub(r"[A-Za-z]+", " ", piece).split()).strip(" -·")
        short, whole = norm(piece), norm(title)
        if len(short) >= 4 and short != whole and (short in whole or whole in short):
            return piece
    return None


def _collect(title: str, hint: str | None, want: int, max_docs: int, trace: dict) -> list[Candidate]:
    from .setlist import norm

    domains, out = set(), []
    # '찬양 CCM' 을 붙이면 찬송가·옛 곡은 곡명 없는 페이지만 나올 때가 있어(12-05 '내 영혼이 은총입어'),
    # 가사를 못 찾으면 '곡명 가사'로 한 번 더(이미 본 사이트는 빼고)
    for query in (f"{title} 가사 찬양 CCM", f"{title} 가사"):
        hits = []
        results = search(query)
        trace["search"] = trace.get("search", 0) + len(results)
        for hit in results:
            domain = urllib.parse.urlparse(hit["url"]).netloc
            text = hit["raw_content"][:MAX_CHARS]
            if domain.endswith(EXCLUDED_DOMAINS) or domain.endswith("bugs.co.kr"):  # 벅스는 아래에서 직접 받습니다
                continue
            if site(hit["url"]) in domains or norm(title) not in norm(text):  # 곡명이 없는 페이지는 모델에 보내지 않음
                continue
            domains.add(site(hit["url"]))
            hits.append((hit["url"], [ln.rstrip() for ln in text.splitlines()][:MAX_LINES]))
            if len(hits) >= max_docs:
                break
        trace["pages"] = trace.get("pages", 0) + len(hits)
        if hits:
            for (page_url, lines), span in zip(hits, locate(title, hint, [lines for _, lines in hits])):
                if not span:
                    continue
                lyrics = tidy("\n".join(lines[span[0]:span[1] + 1]))
                # 줄바꿈 없이 한 줄로 붙은 가사도 대조용으로 받습니다(너무 짧은 조각만 버림)
                if len(key(lyrics)) >= 15 and len(lyrics.splitlines()) <= 150:
                    out.append(Candidate(page_url, lyrics))
        if out:
            break
    out = out[:want]
    trace["located"] = trace.get("located", 0) + len(out)
    # 벅스 robots.txt 가 자동 수집을 막고 있어 기본은 끕니다
    if os.getenv("CHURCH_LYRICS_BUGS") != "1":
        return out
    try:
        bugs = bugs_candidate(title, hint, out)
    except Exception:  # 벅스 페이지가 바뀌거나 막혀도 웹 검색 결과로 계속
        bugs = None
    return out + [bugs] if bugs else out


def candidates(title: str, url: str | None = None, want: int = 3, max_docs: int = 4,
               trace: dict | None = None) -> list[Candidate]:
    """서로 다른 사이트에서 가사 후보를 최대 want개 모읍니다. 없으면 영상 제목의 곡명으로 한 번 더 찾습니다.
    trace 에는 단계별 수(검색 결과 search · 곡명 있는 페이지 pages · 가사 위치 찾은 출처 located · 재검색 retry)를 남깁니다."""
    trace = {} if trace is None else trace
    hint = youtube_title(url) if url else None
    out = _collect(title, hint, want, max_docs, trace)
    if not out and (other := youtube_song_title(hint, title)):
        trace["retry"] = other
        out = _collect(other, hint, want, max_docs, trace)
    return out


def proofread(lyrics: str, title: str = "") -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """오탈자 검증. (띄어쓰기 교정, 오탈자 의심)을 돌려줍니다.

    - 띄어쓰기 교정 (전, 후): 공백을 뺀 글자가 원래 줄과 완전히 같은 제안만 받습니다. 바로 반영해도 글자는 그대로입니다.
    - 오탈자 의심 (줄, 제안): 글자가 틀려 보이는 줄. 가사에 반영하지 않고 작업자에게 보여 주기만 합니다.
    """
    lines = lyrics.splitlines()
    numbered = "\n".join(f"{i}| {ln}" for i, ln in enumerate(lines) if ln.strip())
    if not numbered:
        return [], []
    prompt = (
        f"아래는 찬양 '{title}'의 가사에 줄 번호를 붙인 것이다. 자막에 쓰기 전에 두 가지를 검사하라.\n"
        "1. spacing: 표준 맞춤법의 띄어쓰기에 어긋난 줄. 글자는 하나도 바꾸지 말고 공백만 고친 줄을 준다.\n"
        "   같은 가사가 반복되면 모두 같게 고친다. 성경·찬양에서 한 단어로 쓰는 말(어린양 등)은 붙여 쓴다.\n"
        "2. typos: 사전에 없는 낱말이나 소리만 비슷하게 잘못 받아 적은 낱말이 있는 줄(예: 잔치→친트, 수치→주치,\n"
        "   새 옷을 입히시고→태옷들이 피시고). 맞을 것 같은 줄을 제안한다.\n"
        "- 가사는 시적 표현이다. 어미·조사·어순·표현을 다듬는 제안은 하지 않는다(살다가 보면, 찬양하며, 변함이 없는 은 그대로 맞다).\n"
        "- 박자에 맞춘 줄임말(잔칠, 날 위해 등)과 영어 가사는 오탈자가 아니다.\n"
        "- 맞는 줄은 답에 넣지 않는다. 확실하지 않으면 넣지 않는다.\n"
        'JSON으로만 답한다: {"spacing": [{"line": 줄 번호, "text": "고친 줄"}], '
        '"typos": [{"line": 줄 번호, "suggest": "맞을 것 같은 줄"}]}\n\n' + numbered
    )
    from core.config.agent_config import GEMINI_MODEL
    from core.llm.agent_gemini import gemini_sdk_generate_json

    try:
        answer = json.loads(gemini_sdk_generate_json(gemini_keys(), GEMINI_MODEL, prompt))
        spacing_raw, typos_raw = answer.get("spacing") or [], answer.get("typos") or []
    except (AttributeError, TypeError, ValueError):
        return [], []

    def pick(items, field):
        for item in items if isinstance(items, list) else []:
            try:
                old, new = lines[int(item["line"])].strip(), " ".join(str(item[field]).split())
            except (KeyError, TypeError, ValueError, IndexError):
                continue
            if old and new and new != old:
                yield old, new

    spacing = list(dict.fromkeys((o, n) for o, n in pick(spacing_raw, "text") if n.replace(" ", "") == o.replace(" ", "")))
    typos = list(dict.fromkeys((o, n) for o, n in pick(typos_raw, "suggest") if n.replace(" ", "") != o.replace(" ", "")))
    return spacing, typos


def apply_respace(lyrics: str, fixes: list[tuple[str, str]]) -> str:
    """같은 줄은 반복돼도 모두 같게 고칩니다."""
    table = dict(fixes)
    return "\n".join(table.get(ln.strip(), ln) for ln in lyrics.splitlines())
