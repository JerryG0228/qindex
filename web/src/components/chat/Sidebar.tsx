import type { ConversationSummary, Provider } from "@/api"
import { RaisedButton } from "@/components/ui/raised-button"
import { ScrollArea } from "@/components/ui/scroll-area"

export function Sidebar({ conversations, activeId, onSelect, onNew, onDelete, dark, onTheme, linked, onConnections }: {
  conversations: ConversationSummary[]
  activeId: string | null
  onSelect: (id: string) => void
  onNew: () => void
  onDelete: (id: string) => void
  dark: boolean
  onTheme: (dark: boolean) => void
  linked: Provider[] | null
  onConnections: () => void
}) {
  const groups = group(conversations)
  return (
    <aside className="flex h-full w-[264px] shrink-0 flex-col border-r border-line bg-page">
      <div className="flex items-center gap-2.5 px-4 pt-5 pb-4">
        <span className="flex size-8 items-center justify-center rounded-[9px] bg-ink text-surface shadow-btn">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden>
            <circle cx="10.5" cy="10.5" r="6" /><path d="M15 15l5.5 5.5" stroke="var(--accent)" />
          </svg>
        </span>
        <div className="leading-tight">
          <p className="text-[15px] font-semibold text-ink">qindex</p>
          <p className="text-[12px] text-ink-3">사내 지식 검색</p>
        </div>
      </div>

      <div className="px-3 pb-3">
        <RaisedButton onClick={onNew} size="sm" className="w-full justify-start gap-2 rounded-[10px] dark:bg-ink dark:text-surface">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden><path d="M12 5v14M5 12h14" /></svg>
          새 대화
        </RaisedButton>
      </div>

      <ScrollArea className="min-h-0 flex-1 px-2">
        {conversations.length === 0 && <p className="px-3 py-2 text-[12.5px] text-ink-3">아직 대화가 없어요</p>}
        {groups.map(([label, items]) => (
          <div key={label} className="pb-3">
            <p className="px-2.5 pb-1 text-[11.5px] font-medium text-ink-3">{label}</p>
            {items.map((c) => (
              <div
                key={c.id}
                className={`group flex items-center rounded-control transition-colors duration-100 ${c.id === activeId ? "bg-hover-2" : "hover:bg-hover"}`}
              >
                <button
                  type="button"
                  onClick={() => onSelect(c.id)}
                  aria-current={c.id === activeId}
                  className={`min-w-0 flex-1 truncate px-2.5 py-[7px] text-left text-[13.5px] ${c.id === activeId ? "font-medium text-ink" : "text-ink-2"}`}
                >
                  {c.title}
                </button>
                <button
                  type="button"
                  aria-label={`"${c.title}" 대화 삭제`}
                  onClick={() => onDelete(c.id)}
                  className="mr-1 flex size-6 shrink-0 items-center justify-center rounded-[6px] text-ink-3 opacity-0 transition-opacity group-hover:opacity-100 hover:bg-hover-2 hover:text-red focus-visible:opacity-100"
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                    <path d="M4 7h16M10 11v6M14 11v6M5 7l1 12a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
                  </svg>
                </button>
              </div>
            ))}
          </div>
        ))}
      </ScrollArea>

      <div className="flex items-center justify-between border-t border-line px-4 py-3">
        <button type="button" onClick={onConnections} title="서비스 연결 열기"
          className="-ml-1.5 flex min-w-0 items-center gap-1.5 rounded-[6px] px-1.5 py-0.5 text-[12px] text-ink-3 hover:bg-hover hover:text-ink-2">
          <span className={`size-1.5 shrink-0 rounded-full ${linked?.length ? "bg-green" : "bg-line-strong"}`} />
          <span className="truncate">{linked === null ? "연결 확인 중" : linked.length ? linked.map((p) => p.label).join(" · ") : "연결된 서비스 없음"}</span>
        </button>
        <div role="radiogroup" aria-label="테마" className="flex items-center gap-0.5 rounded-full bg-inset p-0.5 shadow-hairline">
          {[false, true].map((d) => (
            <button
              key={String(d)}
              type="button"
              role="radio"
              aria-checked={dark === d}
              aria-label={d ? "어두운 테마" : "밝은 테마"}
              onClick={() => onTheme(d)}
              className={`flex size-6 items-center justify-center rounded-full transition-colors ${dark === d ? "bg-surface text-ink shadow-btn" : "text-ink-3 hover:text-ink-2"}`}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill={d ? "currentColor" : "none"} stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
                {d ? <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /> : <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>}
              </svg>
            </button>
          ))}
        </div>
      </div>
    </aside>
  )
}

function group(items: ConversationSummary[]): [string, ConversationSummary[]][] {
  const today = new Date().toDateString()
  const week = Date.now() - 7 * 864e5
  const out: Record<string, ConversationSummary[]> = {}
  for (const c of items) {
    const d = new Date(c.updated_at)
    const key = d.toDateString() === today ? "오늘" : d.getTime() > week ? "최근 7일" : "이전"
    ;(out[key] ??= []).push(c)
  }
  return ["오늘", "최근 7일", "이전"].filter((k) => out[k]).map((k) => [k, out[k]])
}
