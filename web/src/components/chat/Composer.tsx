import { useEffect, useRef, useState } from "react"
import type { ModelOption } from "@/api"
import { Kbd } from "@/components/ui/kbd"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

// 메뉴에 붙이는 한 줄 설명(web.py MODELS 의 설정과 맞춘다)
const HINTS: Record<string, string> = {
  "claude-haiku-5-5": "빠르고 가벼움",
  "claude-sonnet-5-5": "더 꼼꼼한 정리",
  "claude-opus-5-5": "가장 깊게, 조금 느림",
}

/** Beautiful UI Chat 의 입력창. Enter 보내기, Shift+Enter 줄바꿈, 답변 중에는 멈추기 버튼, Prompt Bar 처럼 모델 선택 */
export function Composer({ busy, onSend, onStop, autoFocusKey, models, model, onModel }: {
  busy: boolean
  onSend: (text: string) => void
  onStop: () => void
  autoFocusKey: string
  models: ModelOption[]
  model: string
  onModel: (id: string) => void
}) {
  const [draft, setDraft] = useState("")
  const ref = useRef<HTMLTextAreaElement>(null)
  const canSend = draft.trim().length > 0 && !busy

  useEffect(() => ref.current?.focus(), [autoFocusKey])
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = "auto"
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [draft])

  const send = () => {
    if (!canSend) return
    onSend(draft.trim())
    setDraft("")
  }

  return (
    <div
      role="presentation"
      onClick={() => ref.current?.focus()}
      className="flex cursor-text flex-col gap-2 rounded-[14px] border border-line bg-surface p-3 shadow-raised transition-[border-color] duration-150 focus-within:border-line-strong"
    >
      <textarea
        ref={ref}
        rows={1}
        value={draft}
        maxLength={4000}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            send()
          }
        }}
        placeholder="무엇이든 물어보세요"
        aria-label="질문 입력"
        className="max-h-[200px] min-h-6 resize-none bg-transparent px-1 text-[15px] leading-normal text-ink outline-none placeholder:text-ink-3"
      />
      <div className="flex items-center gap-2">
        <span className="flex items-center gap-1.5 px-1 text-[12px] text-ink-3">
          {busy ? <><Kbd>Esc</Kbd> 멈추기</> : <><Kbd>Enter</Kbd> 보내기 <Kbd>Shift</Kbd>+<Kbd>Enter</Kbd> 줄바꿈 <Kbd>⌘K</Kbd> 새 대화</>}
        </span>
        <DropdownMenu>
          <DropdownMenuTrigger
            disabled={busy || models.length === 0}
            onClick={(e) => e.stopPropagation()}
            className="ml-auto flex h-7 items-center gap-1 rounded-[7px] px-2 text-[12.5px] font-medium text-ink-2 outline-none transition-colors hover:bg-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-line-strong disabled:opacity-50"
            aria-label="답변 모델 선택"
          >
            {models.find((m) => m.id === model)?.label ?? "모델"}
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M6 9l6 6 6-6" /></svg>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" side="top" className="w-56 rounded-card border-line bg-surface p-1 shadow-overlay">
            <DropdownMenuLabel className="px-2 py-1 text-[11.5px] font-medium text-ink-3">답변 모델</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={model} onValueChange={onModel}>
              {models.map((m) => (
                <DropdownMenuRadioItem key={m.id} value={m.id} className="rounded-[6px] text-ink focus:bg-hover-2 focus:text-ink">
                  <span className="flex flex-col">
                    <span className="text-[13px] font-medium">{m.label}</span>
                    <span className="text-[11.5px] text-ink-3">{HINTS[m.id]}</span>
                  </span>
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        {busy ? (
          <button
            type="button"
            aria-label="멈추기"
            onClick={(e) => { e.stopPropagation(); onStop() }}
            className="flex size-8 items-center justify-center rounded-[9px] bg-ink text-surface transition-transform duration-150 active:scale-[0.96]"
          >
            <span className="size-2.5 rounded-[2px] bg-current" />
          </button>
        ) : (
          <button
            type="button"
            aria-label="보내기"
            disabled={!canSend}
            onClick={(e) => { e.stopPropagation(); send() }}
            className="flex size-8 items-center justify-center rounded-[9px] transition-[background-color,color,transform] duration-200 enabled:active:scale-[0.96]"
            style={{ background: canSend ? "var(--ink)" : "var(--line-strong)", color: canSend ? "var(--surface)" : "var(--ink-2)" }}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <path d="M12 19V5M5 12l7-7 7 7" />
            </svg>
          </button>
        )}
      </div>
    </div>
  )
}
