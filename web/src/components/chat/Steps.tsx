import { useState } from "react"
import { Shimmer } from "@/components/atoms/Shimmer"

import type { SavedStep } from "@/api"

export type Step = SavedStep

/** 답변 전 단계(질의 다시 쓰기 → 검색 → 근거 → 답변). Beautiful UI 의 Thinking(Steps) 모양을 실제 진행 상태로 움직인다 */
export function Steps({ steps, working, note }: { steps: Step[]; working: boolean; note?: string }) {
  const [open, setOpen] = useState<boolean | null>(null)
  const expanded = open ?? working
  const current = steps.findLast((s) => !s.done) ?? steps.at(-1)
  return (
    <div className="flex flex-col">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setOpen(!expanded)}
        className="-mx-1.5 flex w-fit items-center gap-2 rounded-control px-1.5 py-1 transition-colors duration-100 hover:bg-hover-2"
      >
        <svg width="15" height="15" viewBox="0 0 24 24" fill={working ? "var(--ink-2)" : "var(--ink-3)"} aria-hidden>
          <path d="M12 2l2.4 7.2L22 12l-7.6 2.8L12 22l-2.4-7.2L2 12l7.6-2.8z" />
        </svg>
        <span role="status" className="text-[13px] font-medium whitespace-nowrap">
          {working ? <Shimmer>{current?.label ?? "준비 중"}</Shimmer> : <span className="text-ink-2">{summary(steps)}</span>}
        </span>
        {note && <span className="text-[12px] whitespace-nowrap text-ink-3 tabular-nums">{note}</span>}
        <svg
          width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="var(--ink-3)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"
          className="transition-transform duration-300" style={{ transform: expanded ? "rotate(180deg)" : "none" }} aria-hidden
        >
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>
      <div
        className="grid transition-[grid-template-rows,opacity] duration-300"
        style={{ gridTemplateRows: expanded ? "1fr" : "0fr", opacity: expanded ? 1 : 0, transitionTimingFunction: "cubic-bezier(0.23,1,0.32,1)" }}
      >
        <div className="overflow-hidden">
          <div className="relative mt-0.5 ml-[6px] border-l border-line pl-3.5">
            {steps.map((s, i) => (
              <div key={i} className="flex min-h-7 items-center gap-2 py-0.5" style={{ animation: "fade-up 320ms cubic-bezier(0.23,1,0.32,1) both" }}>
                {s.done ? (
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="var(--ink-3)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" className="shrink-0" aria-hidden>
                    <path d="M20 6L9 17l-5-5" />
                  </svg>
                ) : (
                  <span className="size-3 shrink-0 rounded-full border-[1.5px] border-line-strong border-t-ink-2" style={{ animation: "spin 700ms linear infinite" }} />
                )}
                <span className="text-[13px] font-medium text-ink">{s.label}</span>
                {s.detail && <span className="min-w-0 truncate text-[12.5px] text-ink-2">{s.detail}</span>}
                {s.result && <span className="shrink-0 text-[12px] whitespace-nowrap text-ink-3 tabular-nums">{s.result}</span>}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

function summary(steps: Step[]) {
  // 옛 답변(한 번 검색)은 "근거 N개" 단계가 있다. 답변 루프는 도구별로 센다
  const old = steps.find((s) => s.label.startsWith("근거"))
  if (old) return `${old.label}${old.detail ? ` · ${old.detail}` : ""}`
  const n = (label: string) => steps.filter((s) => s.label === label).length
  const parts = [["검색", "번 검색"], ["문서 훑기", "번 훑음"], ["문서 읽기", "개 문서 읽음"]].filter(([l]) => n(l)).map(([l, w]) => `${n(l)}${w}`)
  return parts.join(" · ") || "완료"
}
