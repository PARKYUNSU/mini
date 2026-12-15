// 온라인 주보: stdin 의 JSON 한 건을 Framer 'Posts' 모음에 slug 로 넣거나 고치고, 게시합니다.
// 입력: {"slug","title","description","category","readTime","date","html","image"?}
// --clear-samples : 템플릿 예시 글(slug 가 날짜 꼴이 아니고 분류가 '나눔지'도 아닌 것)을 지웁니다(처음 한 번).
// --no-publish    : 넣기만 하고 게시하지 않습니다.
// 실행: node --env-file=../../../.env push.mjs < item.json
import { connect } from "framer-api"
import { syncFeed } from "./feed.mjs"

const COLLECTION = process.env.FRAMER_COLLECTION || "Posts"
const args = new Set(process.argv.slice(2))
const input = JSON.parse(await new Promise(r => { let s = ""; process.stdin.on("data", d => s += d).on("end", () => r(s)) }))

const framer = await connect(process.env.FRAMER_PROJECT_URL, process.env.FRAMER_API_KEY)
try {
  const col = (await framer.getCollections()).find(c => c.name === COLLECTION)
  if (!col) throw new Error(`모음 없음: ${COLLECTION}`)
  const fields = Object.fromEntries((await col.getFields()).map(f => [f.name, f]))
  const items = await col.getItems()
  if (args.has("--clear-samples")) {
    const cat = fields.Category?.id
    const samples = items.filter(i => !/^\d{4}-\d{2}-\d{2}$/.test(i.slug) && i.fieldData[cat]?.value !== "나눔지").map(i => i.id)
    if (samples.length) await col.removeItems(samples)
    console.log("예시 글 지움:", samples.length)
  }
  const set = (name, value) => (fields[name] && value != null && value !== ""
    ? { [fields[name].id]: { type: fields[name].type, value } } : {})
  const fieldData = {
    ...set("Title", input.title),
    ...set("Description", input.description),
    ...set("Category", input.category),
    ...set("Read Time", input.readTime),
    ...set("Published On", input.date),
    ...set("Content", input.html),
    ...set("Image", input.image),
  }
  const old = items.find(i => i.slug === input.slug)
  await col.addItems([{ ...(old ? { id: old.id } : {}), slug: input.slug, fieldData }])
  console.log(old ? "고침:" : "넣음:", input.slug)
  // 글 페이지의 이전/다음은 모음 순서를 따름: 나눔지 먼저, 그 뒤 주보를 오래된 순 → 주보의 '이전' = 전 주 주보
  const now = await col.getItems(), v = (i, f) => i.fieldData[fields[f]?.id]?.value ?? ""
  const byDate = (a, b) => String(v(a, "Published On")).localeCompare(String(v(b, "Published On")))
  const share = now.filter(i => v(i, "Category") === "나눔지").sort(byDate)
  await col.setItemOrder([...share, ...now.filter(i => !share.includes(i)).sort(byDate)].map(i => i.id))
  // 휴대폰 목록(DreamFeed.tsx)은 글 목록을 코드에 담으므로 다시 만듦
  console.log("휴대폰 목록 글:", (await syncFeed(framer, col)).count)
  if (!args.has("--no-publish")) {
    const result = await framer.publish()
    await framer.deploy(result.deployment.id)
    console.log("게시:", JSON.stringify(result.hostnames ?? ""))
  }
} finally {
  await framer.disconnect()
}
