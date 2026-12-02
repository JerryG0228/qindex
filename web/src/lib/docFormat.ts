// 원문 패널: 저장된 문서 본문(소스마다 다른 평문)을 읽기 좋은 마크다운·메시지 목록으로 바꾼다. 화면 밖 의존 없음(docFormat.check.ts 가 node 로 확인)

export type SlackMessage = { name: string; time: string | null; text: string; meta: string[] }

const META = /^(Thread: |Reactions: |Files: |\[파일\] )/

/** 본문 첫 줄이 제목과 같으면 뺀다(Slack "#채널 날짜", Notion "# 제목", Tiro 제목 줄) */
export function dropTitleLine(body: string, title: string): string {
  const [first, ...rest] = body.split("\n")
  const t = title.trim()
  return first.trim() === t || first.replace(/^#+\s+/, "").trim() === t ? rest.join("\n").replace(/^\s*\n/, "") : body
}

/** Slack mrkdwn → 마크다운: *굵게* · _기울임_ · ~취소~ · • 목록 */
export function slackToMarkdown(text: string): string {
  return text
    .split("\n")
    .map((l) => l.replace(/^\s*[•●▪]\s+/, "- ").replace(/^\s*[◦○]\s+/, "  - "))
    .join("\n")
    .replace(/(^|[\s(])\*([^*\n]+?)\*(?=[\s).,!?:]|$)/gm, "$1**$2**")
    .replace(/(^|[\s(])_([^_\n]+?)_(?=[\s).,!?:]|$)/gm, "$1*$2*")
    .replace(/(^|[\s(])~([^~\n]+?)~(?=[\s).,!?:]|$)/gm, "$1~~$2~~")
    .split("\n")
    // 목록과 글이 바뀌는 자리에 빈 줄: 없으면 마크다운이 목록을 앞 단락에 붙이거나 뒤 글을 목록에 붙인다
    .flatMap((l, i, a) => i && l.trim() && a[i - 1].trim() && /^\s*- /.test(l) !== /^\s*- /.test(a[i - 1]) ? ["", l] : [l])
    .join("\n")
}

/** Slack 문서 본문 → 메시지들. 내보내기 형식("이름:  글", 이어지는 줄은 한 칸 들여씀)과 커넥터 형식("@id · ISO 시각\n글") 둘 다 */
export function parseSlack(body: string): SlackMessage[] {
  return body.split(/\n{2,}(?=\S)/).filter((p) => p.trim()).map((p) => {
    let name = "", time: string | null = null, rest = p
    const conn = p.match(/^@(\S+) · (\S+)\n?([\s\S]*)$/)
    const exp = p.match(/^([^\n:]{1,40}):[ \t]+([\s\S]*)$/)
    if (conn) [, name, time, rest] = conn
    else if (exp) [, name, rest] = exp
    const lines = rest.split("\n").map((l) => l.replace(/^ /, ""))
    return { name, time, text: slackToMarkdown(lines.filter((l) => !META.test(l)).join("\n").trim()), meta: lines.filter((l) => META.test(l)) }
  })
}

/** Notion·Drive·Tiro 평문: 들여쓴 줄이 마크다운 코드 블록으로 보이지 않게 들여쓰기를 걷는다(코드 펜스 안은 그대로) */
export function dedentPlain(body: string): string {
  let fence = false
  return body.split("\n").map((l) => {
    if (/^\s*```/.test(l)) { fence = !fence; return l.trimStart() }
    return fence ? l : l.replace(/^[ \t]{4,}/, "")
  }).join("\n").replace(/\n{3,}/g, "\n\n")
}
