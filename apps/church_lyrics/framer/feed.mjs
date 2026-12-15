// 휴대폰 화면용 목록(유튜브 채널 꼴)을 Framer 코드 파일 'DreamFeed.tsx' 로 만듭니다.
// 글 목록은 'Posts' 모음에서 읽어 코드 안에 넣습니다 → 글을 넣거나 고칠 때마다 다시 만들어야 합니다(push.mjs 가 부름).
// 따로 실행: node --env-file=../../../.env feed.mjs
import { connect } from "framer-api"
import { fileURLToPath } from "node:url"

export const FEED_FILE = "DreamFeed.tsx"

export async function syncFeed(framer, col) {
  const fields = Object.fromEntries((await col.getFields()).map(f => [f.name, f.id]))
  const v = (i, f) => i.fieldData[fields[f]]?.value
  const posts = (await col.getItems()).map(i => ({
    slug: i.slug,
    title: v(i, "Title") ?? i.slug,
    desc: v(i, "Description") ?? "",
    kind: v(i, "Category") === "나눔지" ? "나눔지" : "주보",
    date: String(v(i, "Published On") ?? "").slice(0, 10),
    img: v(i, "Image")?.url ?? "",
  })).sort((a, b) => b.date.localeCompare(a.date))
  const tokens = (await framer.getColorStyles()).filter(c => c.dark).map(c => [c.id, c.light, c.dark])
  const code = SOURCE.replace("__POSTS__", JSON.stringify(posts)).replace("__TOKENS__", JSON.stringify(tokens))
  const old = (await framer.getCodeFiles()).find(f => f.name === FEED_FILE)
  const file = old ? await old.setFileContent(code) : await framer.createCodeFile(FEED_FILE, code)
  return { file, count: posts.length }
}

const SOURCE = String.raw`// 자동 생성: apps/church_lyrics/framer/feed.mjs — 여기서 고치지 말 것
import * as React from "react"

const POSTS: { slug: string; title: string; desc: string; kind: string; date: string; img: string }[] = __POSTS__

const CSS = ${"`"}
.df{--bg:#fff;--ink:#0f0f0f;--sub:#606060;--chip:#f2f2f2;--line:#e5e5e5;--red:#e5483b;
 width:100%;container-type:inline-size;color:var(--ink);font-family:"Noto Sans KR",system-ui,sans-serif;background:var(--bg);border-radius:24px;overflow:hidden;padding-bottom:24px}
@media (prefers-color-scheme: dark){.df{--bg:#0f0f0f;--ink:#f1f1f1;--sub:#aaa;--chip:#272727;--line:#303030}}
.df *{box-sizing:border-box}.df a{color:inherit;text-decoration:none}
.df .ch{display:flex;align-items:center;gap:12px;padding:16px 14px 6px}
.df .av{flex:none;width:36px;height:36px;border-radius:50%;background:var(--red);color:#fff;display:grid;place-items:center;font-weight:700;font-size:15px}
.df .ch .av{width:48px;height:48px;font-size:19px}
.df .ch{justify-content:space-between}
.df .mode{flex:none;width:40px;height:40px;border-radius:50%;border:0;background:var(--chip);color:var(--ink);display:grid;place-items:center;cursor:pointer}.df .mode svg{width:22px;height:22px}
.df .ch b{font-size:20px;display:block;color:var(--ink)}.df .ch span{font-size:13px;color:var(--sub)}
.df .tabs{display:flex;border-bottom:1px solid var(--line);margin-top:6px}
.df .tabs button{flex:1;height:50px;font-family:inherit;font-weight:700;font-size:18px;color:var(--sub);background:none;border:0;border-bottom:3px solid transparent;cursor:pointer}
.df .tabs a{flex:1;height:50px;display:grid;place-items:center;font-weight:700;font-size:18px;color:var(--sub);border-bottom:3px solid transparent}
.df .tabs a[aria-pressed=true]{color:var(--ink);border-color:var(--ink)}
.df.top{padding-bottom:12px}
.df .pn{display:flex;justify-content:space-between;gap:8px;padding:12px 14px 0}
.df .pn a{height:34px;padding:0 14px;border-radius:17px;background:var(--chip);display:flex;align-items:center;font-size:14px;font-weight:500}
.df .tabs button[aria-pressed=true]{color:var(--ink);border-color:var(--ink)}
.df .th{display:block;width:100%;aspect-ratio:16/9;object-fit:cover;background:#202124}
.df .tile{aspect-ratio:16/9;display:flex;align-items:flex-end;padding:12px;background:#2f4a22;color:#f4efe6;font-weight:700;font-size:15px;line-height:1.3}
.df .meta{display:flex;gap:12px;padding:12px 14px 4px}
.df h3{margin:0;font-size:16px;font-weight:500;line-height:1.35}
.df p{margin:3px 0 0;font-size:13px;color:var(--sub)}
.df .sec{display:flex;align-items:center;gap:6px;margin:24px 14px 10px;font-size:20px;font-weight:700;background:none;border:0;color:var(--ink);font-family:inherit;padding:0;cursor:pointer}
.df .sec::after{content:"›";font-size:26px;font-weight:400;line-height:1}
.df .rows{display:grid;gap:14px;padding-top:12px}.df .sec+.rows{padding-top:0}
.df .row{display:flex;gap:12px;padding:0 14px}
.df .row .pic{flex:none;width:45%}.df .row .th,.df .row .tile{border-radius:10px}
.df .hero{display:block;margin-top:12px}
@container (min-width:700px){
 .df .ch{padding:24px 24px 8px}.df .tabs{padding:0 12px}.df .tabs button,.df .tabs a{flex:0 0 auto;padding:0 24px}
 .df .hero{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:20px;padding:20px 24px 0;align-items:start}
 .df .hero .th,.df .hero .tile{border-radius:14px}.df .hero .meta{padding:4px 0}.df .hero h3{font-size:22px}
 .df .sec{margin:32px 24px 12px}
 .df .rows{grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:24px 16px;padding:16px 24px 0}.df .sec+.rows{padding-top:0}
 .df .row{flex-direction:column;gap:8px;padding:0}.df .row .pic{width:100%}
}
.df .empty{padding:24px 14px;color:var(--sub)}
${"`"}

// 라이트/다크 직접 고르기: Framer 색 토큰(--token-*)과 목록 색을 html[data-dream] 으로 덮어씀. 고른 값은 이 기기 localStorage 에만.
const TOKENS: [string, string, string][] = __TOKENS__
const KEY = "dream-theme"
const LIGHT = "--bg:#fff;--ink:#0f0f0f;--sub:#606060;--chip:#f2f2f2;--line:#e5e5e5"
const DARK = "--bg:#0f0f0f;--ink:#f1f1f1;--sub:#aaa;--chip:#272727;--line:#303030"
const THEME_CSS = (["light", "dark"] as const).map((m) =>
  "html[data-dream=" + m + "]{color-scheme:" + m + "}" +
  "html[data-dream=" + m + "] body{" + TOKENS.map(([id, l, d]) => "--token-" + id + ":" + (m === "dark" ? d : l)).join(";") + "}" +
  "html[data-dream=" + m + "] .df{" + (m === "dark" ? DARK : LIGHT) + "}").join("\n")
  // 무료 framer.app 주소는 방문자에게도 편집 버튼이 보여 숨김(편집은 Framer 편집기에서)
  + "\n#__framer-editorbar-container{display:none!important}"
const load = () => { try { const v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : null } catch { return null } }
function applyTheme(t: string | null) {
  const h = document.documentElement
  if (!document.getElementById(KEY)) { const st = document.createElement("style"); st.id = KEY; st.textContent = THEME_CSS; document.head.appendChild(st) }
  if (t) h.setAttribute("data-dream", t); else h.removeAttribute("data-dream")
}

const TABS: [string, string][] = [["home", "홈"], ["jubo", "주보"], ["share", "나눔지"]]
const fmt = (d: string) => (d ? d.slice(0, 4) + ". " + Number(d.slice(5, 7)) + ". " + Number(d.slice(8, 10)) + "." : "")

function Pic({ p }: { p: (typeof POSTS)[number] }) {
  return p.img ? <img className="th" src={p.img} alt="" /> : <div className="tile">{p.title}</div>
}

function useDark() {
  const [dark, setDark] = React.useState(false)
  React.useEffect(() => {
    const t = load(); applyTheme(t)
    setDark(t ? t === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches)
  }, [])
  const flip = () => { const t = dark ? "light" : "dark"; try { localStorage.setItem(KEY, t) } catch {} ; applyTheme(t); setDark(!dark) }
  return [dark, flip] as const
}

function Head({ dark, flip }: { dark: boolean; flip: () => void }) {
  return (
    <div className="ch"><b>지구촌교회 청년2부 DREAM</b>
      <button className="mode" onClick={flip} aria-label={dark ? "라이트 모드로" : "다크 모드로"}>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round">
          {dark ? <><circle cx="12" cy="12" r="4.5" /><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" /></>
            : <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />}
        </svg>
      </button>
    </div>
  )
}

/**
 * 글 화면 맨 위: 채널명 · 라이트/다크 · 탭(누르면 홈 목록으로)
 * @framerSupportedLayoutWidth any-prefer-fixed
 * @framerSupportedLayoutHeight auto
 */
export function DreamTop() {
  const [dark, flip] = useDark()
  const [slug, setSlug] = React.useState("")
  React.useEffect(() => setSlug(location.pathname.split("/").pop() ?? ""), [])
  const me = POSTS.find((p) => p.slug === slug)
  const cur = me?.kind === "주보" ? "jubo" : me?.kind === "나눔지" ? "share" : ""
  // 주보끼리만 앞뒤(POSTS 는 최신 순): 전 주 = 다음 칸, 다음 주 = 앞 칸. 나눔지는 없음.
  const jubo = POSTS.filter((p) => p.kind === "주보"), at = jubo.findIndex((p) => p.slug === slug)
  const older = at >= 0 ? jubo[at + 1] : undefined, newer = at > 0 ? jubo[at - 1] : undefined
  return (
    <div className="df top">
      <style>{CSS}</style>
      <Head dark={dark} flip={flip} />
      <div className="tabs">{TABS.map(([k, l]) => <a key={k} aria-pressed={cur === k} href={k === "home" ? "/" : "/?tab=" + k}>{l}</a>)}</div>
      {(older || newer) && (
        <div className="pn">
          {older ? <a href={"/posts/" + older.slug}>‹ {older.title}</a> : <span />}
          {newer ? <a href={"/posts/" + newer.slug}>{newer.title} ›</a> : <span />}
        </div>
      )}
    </div>
  )
}

/**
 * @framerSupportedLayoutWidth any-prefer-fixed
 * @framerSupportedLayoutHeight auto
 */
export default function DreamFeed() {
  const [tab, setTab] = React.useState("home")
  const [dark, flip] = useDark()
  React.useEffect(() => {
    const t = new URLSearchParams(window.location.search).get("tab")
    if (t && TABS.some(([k]) => k === t)) setTab(t)
  }, [])
  const go = (t: string) => {
    setTab(t)
    try { history.replaceState(null, "", t === "home" ? location.pathname : "?tab=" + t) } catch {}
    window.scrollTo({ top: 0 })
  }
  const of = (k: string) => POSTS.filter((p) => p.kind === k)
  const row = (p: (typeof POSTS)[number]) => (
    <a className="row" key={p.slug} href={"/posts/" + p.slug}>
      <span className="pic"><Pic p={p} /></span>
      <span><h3>{p.title}</h3><p>{p.kind} · {fmt(p.date)}</p></span>
    </a>
  )
  const list = (k: string) => { const l = of(k); return l.length ? <div className="rows">{l.map(row)}</div> : <p className="empty">아직 글이 없습니다.</p> }
  const hero = of("주보")[0]
  return (
    <div className="df">
      <style>{CSS}</style>
      <Head dark={dark} flip={flip} />
      <div className="tabs">{TABS.map(([k, l]) => <button key={k} aria-pressed={tab === k} onClick={() => go(k)}>{l}</button>)}</div>
      {tab === "home" ? (
        <>
          {hero && (
            <a className="hero" href={"/posts/" + hero.slug}>
              <Pic p={hero} />
              <span className="meta"><span className="av">D</span><span><h3>{hero.title}</h3><p>드림공동체 · {fmt(hero.date)}</p></span></span>
            </a>
          )}
          <button className="sec" onClick={() => go("jubo")}>주보</button>{list("주보")}
          <button className="sec" onClick={() => go("share")}>나눔지</button>{list("나눔지")}
        </>
      ) : list(tab === "jubo" ? "주보" : "나눔지")}
    </div>
  )
}
`

if (fileURLToPath(import.meta.url) === process.argv[1]) {
  const framer = await connect(process.env.FRAMER_PROJECT_URL, process.env.FRAMER_API_KEY)
  try {
    const col = (await framer.getCollections()).find(c => c.name === (process.env.FRAMER_COLLECTION || "Posts"))
    const { file, count } = await syncFeed(framer, col)
    console.log("목록 코드:", file.name, "글", count, "exports", JSON.stringify(file.exports?.map(e => [e.name, e.type, e.insertURL])))
  } finally {
    await framer.disconnect()
  }
}
