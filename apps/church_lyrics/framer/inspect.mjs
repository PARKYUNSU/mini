// Framer 프로젝트의 CMS 모음 · 칸 · 항목 수를 봅니다(읽기 전용).
import { connect } from "framer-api"

const framer = await connect(process.env.FRAMER_PROJECT_URL, process.env.FRAMER_API_KEY)
try {
  for (const c of await framer.getCollections()) {
    const fields = await c.getFields()
    const items = await c.getItems()
    console.log(`[${c.name}] id=${c.id} managedBy=${c.managedBy ?? "-"} items=${items.length}`)
    for (const f of fields) console.log(`   ${f.id}  ${f.type}  ${f.name}`)
    if (items[0]) console.log("   예시 slug:", items[0].slug)
  }
} finally {
  await framer.disconnect()
}
