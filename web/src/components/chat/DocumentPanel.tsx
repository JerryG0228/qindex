import { useEffect, useState } from "react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { api, type Doc } from "@/api"
import { Spinner } from "@/components/ui/spinner"
import { ScrollArea } from "@/components/ui/scroll-area"
import { dedentPlain, dropTitleLine, parseSlack, type SlackMessage } from "@/lib/docFormat"
import { SourceBadge, formatDate, sourceLabel } from "./source"

/** 인용·근거 카드를 누르면 오른쪽에 원문 전체를 연다 */
export function DocumentPanel({ documentId, onClose }: { documentId: number; onClose: () => void }) {
  const [doc, setDoc] = useState<Doc | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true  // 문서가 바뀌면 App 이 key 로 패널을 새로 그린다
    api.document(documentId).then((d) => alive && setDoc(d)).catch((e) => alive && setError(String(e.message ?? e)))
    return () => { alive = false }
  }, [documentId])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose()
    addEventListener("keydown", onKey)
    return () => removeEventListener("keydown", onKey)
  }, [onClose])

  return (
    <aside
      aria-label="원문"
      className="flex h-full w-[min(460px,40vw)] shrink-0 flex-col border-l border-line bg-surface"
      style={{ animation: "fade-in 200ms ease-out both" }}
    >
      <div className="flex items-start gap-2 border-b border-line px-5 pt-4 pb-3">
        <div className="min-w-0 flex-1">
          {doc && (
            <p className="mb-1 flex items-center gap-1.5 text-[12px] text-ink-3">
              <SourceBadge source={doc.source} size="sm" />
              {sourceLabel(doc.source)} · {formatDate(doc.created_at ?? doc.updated_at)}
            </p>
          )}
          <h2 className="text-[15px] leading-snug font-semibold text-ink">{doc?.title ?? "불러오는 중"}</h2>
        </div>
        <button
          type="button"
          aria-label="닫기 (Esc)"
          onClick={onClose}
          className="flex size-7 shrink-0 items-center justify-center rounded-[7px] text-ink-3 hover:bg-hover hover:text-ink"
        >
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden><path d="M6 6l12 12M18 6L6 18" /></svg>
        </button>
      </div>
      <ScrollArea className="min-h-0 flex-1">
        <div className="px-5 py-4">
          {error && <p className="text-[13px] text-red">{error}</p>}
          {!doc && !error && <Spinner className="text-ink-3" />}
          {doc && (
            !dropTitleLine(doc.body, doc.title).trim()
              ? <p className="text-[13px] text-ink-3">제목만 있고 본문이 없는 문서예요. 원본에서 확인해 주세요.</p>
              : doc.source.startsWith("slack")
              ? <SlackThread messages={parseSlack(dropTitleLine(doc.body, doc.title))} />
              : <Markdown text={doc.source.startsWith("github") ? dropTitleLine(doc.body, doc.title) : dedentPlain(dropTitleLine(doc.body, doc.title))} />
          )}
        </div>
      </ScrollArea>
      {doc?.url && (
        <div className="border-t border-line px-5 py-3">
          <a href={doc.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-[13px] font-medium text-accent-ink hover:underline">
            원본 열기
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M7 17L17 7M7 7h10v10" /></svg>
          </a>
        </div>
      )}
    </aside>
  )
}

function Markdown({ text }: { text: string }) {
  return (
    <div className="answer doc-body">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ a: (p) => <a {...p} target="_blank" rel="noreferrer" /> }}>{text}</ReactMarkdown>
    </div>
  )
}

const KST = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })

/** "Thread: 5 replies (latest: …)" 같은 내보내기 꼬리 줄을 짧은 한국어 표시로 */
function metaLabel(line: string) {
  const n = line.match(/^Thread: (\d+) repl/)
  if (n) return `답글 ${n[1]}개`
  return line.replace(/^Reactions: /, "반응 ").replace(/^(Files: |\[파일\] )/, "파일 ")
}

/** Slack 원문: 메시지마다 이름·시각·본문(마크다운)·답글/반응 표시 */
function SlackThread({ messages }: { messages: SlackMessage[] }) {
  return (
    <ol className="flex flex-col">
      {messages.map((m, i) => (
        <li key={i} className="flex gap-2.5 border-b border-line py-3 first:pt-0 last:border-b-0">
          <span aria-hidden className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-inset text-[12px] font-semibold text-ink-2 shadow-[var(--shadow-hairline)]">
            {(m.name || "?").replace(/^@/, "").slice(0, 1).toUpperCase()}
          </span>
          <div className="min-w-0 flex-1">
            {(m.name || m.time) && (
              <p className="flex items-baseline gap-1.5 text-[13px] leading-5">
                <span className="truncate font-semibold text-ink">{m.name}</span>
                {m.time && !Number.isNaN(Date.parse(m.time)) && <time dateTime={m.time} className="shrink-0 text-[11.5px] text-ink-3">{KST.format(new Date(m.time))}</time>}
              </p>
            )}
            {m.text && <Markdown text={m.text} />}
            {m.meta.length > 0 && (
              <p className="mt-1.5 flex flex-wrap gap-1">
                {m.meta.map((x) => <span key={x} className="rounded-full bg-inset px-2 py-0.5 text-[11.5px] text-ink-3 shadow-[var(--shadow-hairline)]">{metaLabel(x)}</span>)}
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  )
}
