import { useState } from "react"
import { toast } from "sonner"
import type { Message, Source } from "@/api"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { Spinner } from "@/components/ui/spinner"
import { Answer } from "./Answer"
import { Steps, type Step } from "./Steps"
import { SourceBadge, formatDate, periodLabel, sourceLabel } from "./source"

export type Turn = Message & { steps?: Step[] | null; status?: "streaming" | "done" | "error"; error?: string }

export function AssistantMessage({ turn, modelLabel, onOpen, onLike, onRetry }: {
  turn: Turn
  modelLabel?: string
  onOpen: (documentId: number) => void
  onLike: (turn: Turn) => Promise<void>
  onRetry?: () => void  // 마지막 답이 오류로 끝났을 때만: 같은 질문을 다시 보낸다
}) {
  const working = turn.status === "streaming"
  const [showSources, setShowSources] = useState(false)
  const [liking, setLiking] = useState(false)
  const steps = turn.steps ?? savedSteps(turn)
  const cited = new Set(turn.cited)
  const likeable = turn.likeable ?? turn.cited.length > 0  // 옛 백엔드는 likeable 을 안 준다

  const copy = async () => {
    await navigator.clipboard.writeText(turn.content)
    toast.success("답변을 복사했어요")
  }
  const like = async () => {
    setLiking(true)
    try { await onLike(turn) } finally { setLiking(false) }
  }

  return (
    <div className="flex flex-col gap-2" style={{ animation: "fade-up 400ms cubic-bezier(0.23,1,0.32,1) both" }}>
      {steps.length > 0 && <Steps steps={steps} working={working && !turn.content} note={turn.period ? periodLabel(turn.period) : undefined} />}

      {turn.content && <Answer text={turn.content} sources={turn.sources} streaming={working} onOpen={onOpen} />}

      {turn.status === "error" && (
        <div className="flex items-center gap-3 rounded-control bg-red-tint px-3 py-2 text-[13px] text-red shadow-hairline">
          <span className="min-w-0 flex-1">{turn.error}</span>
          {onRetry && (
            <button type="button" onClick={onRetry}
              className="shrink-0 rounded-[6px] bg-surface px-2 py-0.5 text-[12.5px] font-medium text-ink shadow-hairline hover:bg-hover">
              다시 시도
            </button>
          )}
        </div>
      )}

      {!working && turn.content && (
        <div className="flex items-center gap-0.5" style={{ animation: "fade-in 300ms ease-out both" }}>
          <IconButton label="복사" onClick={copy}>
            <rect x="9" y="9" width="12" height="12" rx="2.5" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
          </IconButton>
          <IconButton
            label={turn.liked ? "반영됨: 인용한 문서에 이 질문을 예상 질문으로 추가했어요"
              : likeable ? "좋아요: 인용한 문서에 이 질문을 예상 질문으로 추가 (write-back)"
              : "검색 결과를 인용한 답이 아니어서 👍 로 반영할 질문이 없어요"}
            onClick={like}
            disabled={turn.liked || liking || !turn.id || !likeable}
            active={turn.liked}
          >
            {liking ? null : <path d="M7 10v12M15 5.88L14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88z" />}
          </IconButton>
          {liking && <Spinner className="size-3.5 text-ink-3" />}
          {modelLabel && <span className="ml-1 text-[12px] text-ink-3">{modelLabel}</span>}
          {turn.sources.length > 0 && (
            <button
              type="button"
              aria-expanded={showSources}
              onClick={() => setShowSources((v) => !v)}
              className="ml-1.5 flex items-center gap-1.5 rounded-[6px] px-1.5 py-0.5 transition-colors duration-150 hover:bg-hover"
            >
              <span className="flex -space-x-1">
                {uniqueKinds(turn.sources).map((s) => (
                  <span key={s} className="rounded-[5px] shadow-[0_0_0_1.5px_var(--page)]"><SourceBadge source={s} size="sm" /></span>
                ))}
              </span>
              <span className="text-[12.5px] text-ink-2">
                근거 {turn.sources.length}개{turn.cited.length > 0 && ` · 인용 ${turn.cited.length}`}
              </span>
            </button>
          )}
        </div>
      )}

      <div
        className="grid transition-[grid-template-rows,opacity] duration-300"
        style={{ gridTemplateRows: showSources ? "1fr" : "0fr", opacity: showSources ? 1 : 0, transitionTimingFunction: "cubic-bezier(0.23,1,0.32,1)" }}
      >
        <div className="overflow-hidden">
          <div className="grid gap-2 pt-1 sm:grid-cols-2">
            {turn.sources.map((s, i) => (
              <SourceCard key={s.n} source={s} cited={cited.has(s.document_id)} index={i} onOpen={onOpen} />
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

/** Beautiful UI Context Cards 모양의 근거 카드 */
function SourceCard({ source, cited, index, onOpen }: { source: Source; cited: boolean; index: number; onOpen: (id: number) => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen(source.document_id)}
      className="flex flex-col overflow-hidden rounded-card bg-surface text-left shadow-card transition-shadow duration-150 hover:shadow-raised"
      style={{ animation: `fade-up 400ms cubic-bezier(0.23,1,0.32,1) ${index * 50}ms both` }}
    >
      <div className="primitive-card-bar flex items-center gap-2 border-b border-line">
        <span className="flex size-5 shrink-0 items-center justify-center rounded-[5px] bg-inset text-[11px] font-semibold text-ink-2 tabular-nums shadow-hairline">{source.n}</span>
        <span className="min-w-0 truncate text-[13px] font-medium text-ink">{source.title}</span>
        {cited && <span className="ml-auto shrink-0 rounded-full bg-accent-tint px-1.5 text-[11px] font-medium text-accent-ink">인용</span>}
      </div>
      <p className="line-clamp-3 px-3 pt-2 text-[12.5px] leading-relaxed text-ink-2">{source.excerpt}</p>
      <div className="flex items-center gap-1.5 px-3 pt-2 pb-2.5 text-[12px] text-ink-3">
        <SourceBadge source={source.source} size="sm" />
        <span className="truncate">{sourceLabel(source.source)}</span>
        <span className="ml-auto shrink-0 tabular-nums">{formatDate(source.updated_at)}</span>
      </div>
    </button>
  )
}

function IconButton({ label, onClick, disabled, active, children }: {
  label: string; onClick: () => void; disabled?: boolean; active?: boolean; children: React.ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span>
          <button
            type="button"
            aria-label={label}
            onClick={onClick}
            disabled={disabled}
            className={`flex size-7 items-center justify-center rounded-[7px] transition-colors duration-100 ${
              active ? "text-accent" : "text-ink-3 enabled:hover:bg-hover-2 enabled:hover:text-ink-2 disabled:opacity-40"
            }`}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill={active ? "currentColor" : "none"} fillOpacity={active ? 0.15 : 0} stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              {children}
            </svg>
          </button>
        </span>
      </TooltipTrigger>
      <TooltipContent side="bottom">{label}</TooltipContent>
    </Tooltip>
  )
}

function uniqueKinds(sources: Source[]) {
  return [...new Map(sources.map((s) => [s.source.split("/")[0], s.source])).values()]
}

function savedSteps(turn: Turn): Step[] {
  if (!turn.search_query) return []
  return [
    { label: "검색", detail: turn.search_query, done: true },
    { label: `근거 ${turn.sources.length}개`, detail: turn.cited.length ? `${turn.cited.length}개 인용` : undefined, done: true },
  ]
}
