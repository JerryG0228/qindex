import { useEffect, useState } from "react"
import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { api, type Doc } from "@/api"
import { Spinner } from "@/components/ui/spinner"
import { ScrollArea } from "@/components/ui/scroll-area"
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
            <div className="answer doc-body">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{doc.body}</ReactMarkdown>
            </div>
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
