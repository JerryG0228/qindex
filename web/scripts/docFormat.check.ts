// node web/scripts/docFormat.check.ts — docFormat 자체 점검(테스트 러너 없이)
import assert from "node:assert/strict"
import { dedentPlain, dropTitleLine, parseSlack, slackToMarkdown } from "../src/lib/docFormat.ts"

assert.equal(dropTitleLine("#dev 2026-11-27\n\n조아: 안녕", "#dev 2026-11-27"), "조아: 안녕")
assert.equal(dropTitleLine("# 회의\n본문", "회의"), "본문")
assert.equal(dropTitleLine("다른 줄\n본문", "회의"), "다른 줄\n본문")

const md = slackToMarkdown("요약\n*버그 수정 (4)*\n• 하나 (a#1)\n• 둘\n상세: x\n_기울임_ 과 ~취소~ 그리고 a*b*c")
assert.equal(md, "요약\n**버그 수정 (4)**\n\n- 하나 (a#1)\n- 둘\n\n상세: x\n*기울임* 과 ~~취소~~ 그리고 a*b*c")

const m = parseSlack("조아:  데일리\n 머지 4건\n *굵게*\n\nLogan:  질문\n Thread: 5 replies (latest: x)\n Reactions: +1 (2)")
assert.deepEqual(m.map((x) => [x.name, x.text, x.meta]), [
  ["조아", "데일리\n머지 4건\n**굵게**", []],
  ["Logan", "질문", ["Thread: 5 replies (latest: x)", "Reactions: +1 (2)"]],
])
const c = parseSlack("@B0BG · 2026-12-02T00:00:33+00:00\n리포트\n\n@U1 · 2026-12-02T01:00:00+00:00\n답")
assert.deepEqual(c.map((x) => [x.name, x.time, x.text]), [["B0BG", "2026-12-02T00:00:33+00:00", "리포트"], ["U1", "2026-12-02T01:00:00+00:00", "답"]])
assert.equal(parseSlack("시각: 10시에 봐요")[0].name, "시각")  // shortcut: 첫 줄이 "말:"로 시작하면 이름으로 읽힌다(내보내기 형식과 구분 불가)

assert.equal(dedentPlain("목록\n      username: 이름\n\n\n\n```\n    code\n```"), "목록\nusername: 이름\n\n```\n    code\n```")
console.log("docFormat ok")
