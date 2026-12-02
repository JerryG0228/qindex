import { useCallback, useEffect, useRef, useState } from "react"
import { Toaster } from "@/components/ui/sonner"
import { toast } from "sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import { api, streamChat, type ChatEvent, type ConversationSummary, type ModelOption, type Provider } from "@/api"
import { AssistantMessage, type Turn } from "@/components/chat/AssistantMessage"
import { AccountLogin, VoyageKey } from "@/components/chat/AccountLogin"
import { Composer } from "@/components/chat/Composer"
import { ConnectionsPanel } from "@/components/chat/ConnectionsPanel"
import { DocumentPanel } from "@/components/chat/DocumentPanel"
import { Sidebar } from "@/components/chat/Sidebar"
import type { Step } from "@/components/chat/Steps"

const WAIT = "생각 중"
const EXAMPLES = [
  "저번주에 팀에서 무슨 일 있었어?",
  "최근 세일즈 미팅에서 고객사가 요청한 것들 정리해줘",
  "지금 어떤 데이터가 연결돼 있어?",
]

export default function App() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [busy, setBusy] = useState(false)
  const [docId, setDocId] = useState<number | null>(null)
  // Composio 승인을 마치면 /?connect=<서비스> 로 돌아온다 → 패널을 연 채로 시작
  const [showConnections, setShowConnections] = useState(() => new URLSearchParams(location.search).has("connect"))
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"))
  const [models, setModels] = useState<ModelOption[]>([])
  const [linked, setLinked] = useState<Provider[] | null>(null)  // 연결했거나 문서가 있는 서비스. null = 아직 모름
  const loadLinked = useCallback(() => api.connections().then((c) => setLinked(c.providers.filter((p) => (p.connected || (p.searchable ?? p.documents) > 0)))).catch(() => {}), [])
  useEffect(() => { loadLinked() }, [loadLinked])
  const [model, setModel] = useState(() => { try { return localStorage.getItem("qindex-model") ?? "" } catch { return "" } })
  const abort = useRef<AbortController | null>(null)
  const thread = useRef<HTMLDivElement>(null)
  const stick = useRef(true) // 사용자가 위로 스크롤하면 자동 스크롤을 멈춘다

  const refresh = useCallback(() => api.conversations().then(setConversations).catch(() => toast.error("대화 목록을 못 불러왔어요")), [])
  useEffect(() => { refresh() }, [refresh])
  useEffect(() => {
    api.models().then((r) => {
      setModels(r.models)
      setModel((m) => (r.models.some((x) => x.id === m) ? m : r.default))  // 저장된 모델이 없어졌으면 기본값
    }).catch(() => toast.error("모델 목록을 못 불러왔어요"))
  }, [])
  const pickModel = (id: string) => {
    setModel(id)
    try { localStorage.setItem("qindex-model", id) } catch { /* 이번 창에서만 유지 */ }
  }

  useEffect(() => {
    // 성공·실패는 연결 패널이 알린다(Composio 승인 뒤 계정 확인·첫 동기화까지)
    if (new URLSearchParams(location.search).has("connect")) history.replaceState(null, "", "/")
  }, [])

  // 보던 대화를 주소(?c=)에 남겨 새로고침해도 그 대화로 돌아온다. 여는 쪽이 먼저 돌아야 주소를 지우기 전에 읽는다(effect 는 선언 순서로 돈다)
  useEffect(() => {
    const c = new URLSearchParams(location.search).get("c")
    if (c) open(c)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 처음 한 번만
  }, [])
  useEffect(() => {
    if (new URLSearchParams(location.search).has("connect")) return
    const url = activeId ? `/?c=${activeId}` : "/"
    if (location.pathname + location.search !== url) history.replaceState(null, "", url)
  }, [activeId])

  // 단축키: Esc = 답변 멈추기(열린 패널은 패널이 먼저 닫는다), ⌘/Ctrl+K = 새 대화
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && busy && !showConnections && docId === null) abort.current?.abort()
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        reset()
      }
    }
    addEventListener("keydown", onKey)
    return () => removeEventListener("keydown", onKey)
  })

  const openDoc = (id: number) => {
    setShowConnections(false)
    setDocId(id)
  }

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark)
    try { localStorage.setItem("qindex-theme", dark ? "dark" : "light") } catch { /* 저장 못 해도 화면은 바뀐다 */ }
  }, [dark])

  useEffect(() => {
    const el = thread.current
    if (el && stick.current) el.scrollTop = el.scrollHeight
  }, [turns])

  const open = async (id: string) => {
    abort.current?.abort()
    setDocId(null)
    setActiveId(id)
    stick.current = true
    try {
      const c = await api.conversation(id)
      setTurns(c.messages)
    } catch (e) {
      toast.error(`대화를 못 불러왔어요: ${(e as Error).message}`)
    }
  }

  const reset = () => {
    abort.current?.abort()
    setActiveId(null)
    setTurns([])
    setDocId(null)
  }

  const remove = async (id: string) => {
    const c = conversations.find((x) => x.id === id)
    if (!confirm(`"${c?.title ?? "이 대화"}" 대화를 삭제할까요? 되돌릴 수 없어요.`)) return
    try {
      await api.remove(id)
      if (id === activeId) reset()
      refresh()
    } catch (e) {
      toast.error(`삭제 실패: ${(e as Error).message}`)
    }
  }

  // 진행 중인 답변(마지막 턴)만 고친다
  const patchLast = (f: (t: Turn) => Turn) => setTurns((ts) => [...ts.slice(0, -1), f(ts[ts.length - 1])])
  // 앞 단계를 끝난 것으로 바꾸고 다음 단계를 붙인다. 자리표시 "준비 중" 은 첫 실제 단계가 오면 뺀다
  const step = (t: Turn, add?: Step): Turn => ({
    ...t,
    steps: [...(t.steps ?? []).filter((s) => s.label !== WAIT).map((s) => ({ ...s, done: true })), ...(add ? [add] : [])],
  })

  const send = async (text: string, retry = false) => {
    const ctrl = new AbortController()
    abort.current = ctrl
    stick.current = true
    setBusy(true)
    setTurns((ts) => [
      ...ts,
      { id: `local-${Date.now()}`, role: "user", content: text, sources: [], cited: [], liked: false },
      { id: "", role: "assistant", content: "", sources: [], cited: [], liked: false, status: "streaming", steps: [{ label: WAIT, done: false }] },
    ])
    const onEvent = (e: ChatEvent) => {
      switch (e.event) {
        case "meta":
          setActiveId(e.data.conversation_id)
          break
        case "step":
          patchLast((t) => step(t, { label: e.data.label, detail: e.data.detail, done: false }))
          break
        case "step_done":  // 도구 결과가 오면 그 단계를 끝내고 결과 요약을 붙인다
          patchLast((t) => ({ ...t, steps: (t.steps ?? []).map((s, i, a) => (i === a.length - 1 ? { ...s, result: e.data.detail, done: true } : s)) }))
          break
        case "sources":
          patchLast((t) => ({ ...t, sources: e.data.sources }))
          break
        case "clear":  // 도구를 부르기 전에 쓴 글은 답이 아니다
          patchLast((t) => ({ ...t, content: "" }))
          break
        case "delta":
          patchLast((t) => ({ ...t, content: t.content + e.data.text, steps: (t.steps ?? []).filter((s) => s.label !== WAIT) }))
          break
        case "done":
          patchLast((t) => ({ ...step(t), id: e.data.message_id, cited: e.data.cited, likeable: e.data.likeable, model: e.data.usage.model, status: "done" }))
          break
        case "error":
          patchLast((t) => ({ ...step(t), status: "error", error: e.data.error }))
          break
      }
    }
    try {
      await streamChat({ message: text, conversation_id: activeId, model, retry }, onEvent, ctrl.signal)
    } catch (e) {
      const stopped = (e as Error).name === "AbortError"
      patchLast((t) => (t.status === "streaming"
        ? { ...step(t), status: "error", error: stopped ? "멈췄어요. 이 답변은 저장되지 않았어요." : `연결 오류: ${(e as Error).message}` }
        : t))
    } finally {
      setBusy(false)
      refresh()
    }
  }

  const like = async (t: Turn) => {
    try {
      const r = await api.like(t.id)
      setTurns((ts) => ts.map((x) => (x.id === t.id ? { ...x, liked: true } : x)))
      toast.success(`인용한 문서 ${t.cited.length}개에 이 질문을 예상 질문으로 추가했어요`, {
        description: `새로 추가 ${r.added} · 비슷한 질문이 있어 합침 ${r.merged}`,
      })
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  const title = conversations.find((c) => c.id === activeId)?.title

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex h-dvh overflow-hidden">
        <Sidebar conversations={conversations} activeId={activeId} onSelect={open} onNew={reset} onDelete={remove} dark={dark} onTheme={setDark}
          linked={linked} onConnections={() => { setDocId(null); setShowConnections(true) }} />

        <main className="flex min-w-0 flex-1 flex-col bg-canvas/60">
          <header className="flex h-12 shrink-0 items-center gap-3 border-b border-line bg-page/80 px-6 backdrop-blur">
            <p className="min-w-0 flex-1 truncate text-[13.5px] font-medium text-ink">{title ?? "새 대화"}</p>
            <button
              type="button"
              aria-expanded={showConnections}
              onClick={() => { setDocId(null); setShowConnections((v) => !v) }}
              className="flex h-7 shrink-0 items-center gap-1.5 rounded-[7px] px-2.5 text-[12.5px] font-medium text-ink-2 hover:bg-hover hover:text-ink"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                <path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" /><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" />
              </svg>
              서비스 연결
            </button>
            <AccountLogin name="composio" onChange={loadLinked} />
            <AccountLogin name="claude" />
            <VoyageKey />
          </header>

          <div
            ref={thread}
            onScroll={(e) => {
              const el = e.currentTarget
              stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80
            }}
            className="min-h-0 flex-1 overflow-y-auto"
          >
            <div className="mx-auto flex w-full max-w-[760px] flex-col gap-7 px-6 pt-8 pb-10">
              {turns.length === 0 ? (
                <Empty onPick={send} disabled={busy} linked={linked} onConnect={() => { setDocId(null); setShowConnections(true) }} />
              ) : (
                turns.map((t, i) =>
                  t.role === "user" ? (
                    <div key={t.id || i} className="flex justify-end pl-16" style={{ animation: "fade-up 350ms cubic-bezier(0.23,1,0.32,1) both" }}>
                      <div className="rounded-[16px] rounded-br-[6px] bg-bubble px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap text-white shadow-sm">{t.content}</div>
                    </div>
                  ) : (
                    <AssistantMessage key={t.id || i} turn={t} modelLabel={models.find((m) => m.id === t.model)?.label ?? t.model ?? undefined} onOpen={openDoc} onLike={like}
                      onRetry={t.status === "error" && i === turns.length - 1 && !busy && turns[i - 1]?.role === "user"
                        ? () => { const q = turns[i - 1].content; setTurns((ts) => ts.slice(0, -2)); send(q, true) } : undefined} />
                  ),
                )
              )}
            </div>
          </div>

          <div className="mx-auto w-full max-w-[760px] shrink-0 px-6 pb-5">
            <Composer busy={busy} onSend={send} onStop={() => abort.current?.abort()} autoFocusKey={activeId ?? "new"} models={models} model={model} onModel={pickModel} />
            <p className="mt-2 text-center text-[11.5px] text-ink-3">연결한 데이터를 찾아 읽고 답해요. 인용 번호를 누르면 원문이 열려요.</p>
          </div>
        </main>

        {showConnections ? (
          <ConnectionsPanel onClose={() => { setShowConnections(false); loadLinked() }} />
        ) : (
          docId !== null && <DocumentPanel key={docId} documentId={docId} onClose={() => setDocId(null)} />
        )}
      </div>
      <Toaster theme={dark ? "dark" : "light"} position="bottom-right" />
    </TooltipProvider>
  )
}

function Empty({ onPick, disabled, linked, onConnect }: {
  onPick: (q: string) => void; disabled: boolean; linked: Provider[] | null; onConnect: () => void
}) {
  const none = linked !== null && linked.length === 0
  return (
    <div className="flex flex-col items-start gap-6 pt-[12vh]" style={{ animation: "fade-up 450ms cubic-bezier(0.23,1,0.32,1) both" }}>
      <div>
        <h1 className="text-[26px] leading-tight font-semibold tracking-[-0.02em] text-ink">무엇을 찾아볼까요?</h1>
        <p className="mt-2 text-[14.5px] leading-relaxed text-ink-2">
          {none ? "아직 연결한 서비스가 없어요. 버튼 하나로 Slack·Notion·GitHub 를 연결하면 그 내용을 찾아 답해요."
            : `${linked?.map((p) => p.label).join(" · ") ?? "연결한 서비스"}에서 찾아 읽고 근거와 함께 답해요. 일반 질문도 그냥 물어보세요.`}
          <br />
          답이 도움이 됐다면 👍 를 눌러 주세요. 그 질문이 인용한 문서의 예상 질문으로 추가돼 다음 검색이 좋아져요.
        </p>
        {none && (
          <button type="button" onClick={onConnect}
            className="mt-4 h-9 rounded-control bg-ink px-4 text-[13.5px] font-medium text-page shadow-sm transition-opacity hover:opacity-90">
            서비스 연결하기
          </button>
        )}
      </div>
      <div className="flex w-full flex-col">
        {EXAMPLES.map((q, i) => (
          <button
            key={q}
            type="button"
            disabled={disabled}
            onClick={() => onPick(q)}
            className="-mx-2 flex items-center gap-2.5 rounded-[8px] border-b border-line px-2 py-2.5 text-left text-[14px] text-ink transition-colors duration-100 hover:bg-hover-2"
            style={{ animation: `fade-up 350ms cubic-bezier(0.23,1,0.32,1) ${150 + i * 80}ms both` }}
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--ink-3)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="shrink-0" aria-hidden>
              <path d="M9 10l-5 5 5 5" /><path d="M20 4v7a4 4 0 0 1-4 4H4" />
            </svg>
            {q}
          </button>
        ))}
      </div>
    </div>
  )
}
