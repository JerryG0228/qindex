import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { api, type Action, type AutoSync, type ComposioChoice, type ComposioService, type Connections, type Provider, type Repo, type ToolkitHit } from "@/api"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Spinner } from "@/components/ui/spinner"
import { AccountLogin } from "./AccountLogin"
import { SourceBadge } from "./source"

const BTN = "inline-flex h-7 items-center rounded-[7px] px-2.5 text-[12.5px] font-medium transition-colors disabled:pointer-events-none disabled:opacity-45"
const PRIMARY = `${BTN} bg-ink text-surface hover:opacity-90`
const SECONDARY = `${BTN} border border-line text-ink-2 hover:bg-hover hover:text-ink`
const INPUT = "h-7 min-w-0 flex-1 rounded-[7px] border border-line bg-page px-2 text-[12.5px] text-ink outline-none focus-visible:border-accent"
const HINT = "text-[11.5px] leading-relaxed text-ink-3"

type Act = (p: Provider, action: Action, body?: Record<string, unknown>) => Promise<Connections | null>

const at = (x: string) => new Date(x).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })

/** 서비스 연결 패널: 맨 위 Composio 계정 · 서비스마다 주 버튼 하나(연결/동기화/다시 연결) · "모두 동기화".
 * 연결 = Composio 에 이미 있는 계정 고르기, 또는 Composio 승인 화면에서 새 계정. 연결되면 바로 첫 동기화를 한다 */
export function ConnectionsPanel({ onClose }: { onClose: () => void }) {
  const [data, setData] = useState<Connections | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [services, setServices] = useState<ComposioService[] | null>(null)  // Composio 에 연결된 서비스 전부
  const [servicesError, setServicesError] = useState<string | null>(null)
  const wasSyncing = useRef(new Set<string>())
  const wasLoggingIn = useRef(new Set<string>())

  // 동기화·연결이 끝난 서비스는 토스트로 알린다(sonner 가 스크린리더에도 읽어 준다)
  const apply = useCallback(function apply(c: Connections) {
    for (const p of c.providers) {
      if (wasSyncing.current.has(p.name) && !p.syncing) {
        const s = p.last_sync
        if (s?.error) toast.error(`${p.label} 동기화 실패`, { description: s.error })
        else toast.success(`${p.label} 동기화 완료`, {
          description: [`새로 받거나 바뀐 문서 ${s?.documents ?? 0}개`, s?.warning].filter(Boolean).join(" · "),
        })
      }
      if (wasLoggingIn.current.has(p.name) && !p.login?.running) {
        if (p.login?.error) toast.error(`${p.label} 연결 실패`, { description: p.login.error })
        else if (p.connected) {
          toast.success(`${p.label} 연결했어요. 바로 받아 올게요`)  // 첫 동기화는 서버가 시작한다
        }
      }
    }
    wasSyncing.current = new Set(c.providers.filter((p) => p.syncing).map((p) => p.name))
    wasLoggingIn.current = new Set(c.providers.filter((p) => p.login?.running).map((p) => p.name))
    setData(c)
  }, [])

  const load = useCallback(() => api.connections().then(apply).catch((e) => setError(String(e.message ?? e))), [apply])
  useEffect(() => {
    load()
    // 패널을 열 때 한 번: Composio 에서 만료·삭제된 연결을 "다시 연결 필요"로 바꾼다(네트워크라 몇 초 걸린다)
    api.connection("all", "check").then(apply).catch(() => {})
  }, [load, apply])

  const loggedIn = data?.composio === true
  useEffect(() => {
    if (loggedIn) api.services().then(setServices).catch((e) => setServicesError(String(e.message ?? e)))
  }, [loggedIn])

  const syncing = data?.providers.some((p) => p.syncing) ?? false
  const loggingIn = data?.providers.some((p) => p.login?.running) ?? false
  useEffect(() => {
    // 동기화·승인 중이면 1초마다, 아니면 30초마다 읽어 백그라운드 자동 동기화가 시작한 것을 본다
    const t = setInterval(load, syncing || loggingIn ? 1000 : 30000)
    return () => clearInterval(t)
  }, [syncing, loggingIn, load])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose()
    addEventListener("keydown", onKey)
    return () => removeEventListener("keydown", onKey)
  }, [onClose])

  const act: Act = async (p, action, body) => {
    if (action === "disconnect" && !confirm(`${p.label} 연결을 끊을까요? 받은 문서는 남아요.\n\n이 화면에서 새로 승인한 계정이면 Composio 에서도 지우고, 이미 있던 Composio 계정을 고른 것이면 Composio 에는 그대로 둬요.`)) return null
    try {
      const c = await api.connection(p.name, action, body)
      apply(c)
      if (action === "scope") toast.success(`${p.label} 범위를 저장했어요`)
      return c
    } catch (e) {
      toast.error((e as Error).message)
      load()  // 실패해도 서버 상태가 바뀌었을 수 있다(끊기: 기록은 지웠는데 Composio 삭제 실패)
      return null
    }
  }

  const connected = data?.providers.filter((p) => p.connected && !p.reauth) ?? []  // 서버의 "모두 동기화" 대상과 같다
  const syncAll = async () => {
    try {
      apply(await api.connection("all", "sync"))
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  return (
    <aside
      aria-label="서비스 연결"
      className="flex h-full w-[min(460px,40vw)] shrink-0 flex-col border-l border-line bg-surface"
      style={{ animation: "fade-in 200ms ease-out both" }}
    >
      <div className="border-b border-line px-5 pt-4 pb-3">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="text-[15px] leading-snug font-semibold text-ink">서비스 연결</h2>
            <p className="mt-0.5 text-[12px] text-ink-3">내 Composio 계정으로 연결해요. 연결을 누르고 계정을 고르면 끝이고, 받은 내용은 바로 답변에 쓰여요.</p>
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
        <div className="relative mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <button
            type="button"
            onClick={syncAll}
            disabled={!connected.length || syncing || loggingIn || !data?.can_sync}
            className={`${PRIMARY} shrink-0`}
          >
            모두 동기화
          </button>
          {loggedIn && <AddService services={services} />}
          <span className="flex items-center gap-1.5 text-[12px] text-ink-3">
            Composio 계정 <AccountLogin name="composio" onChange={load} />
          </span>
        </div>
        {data?.auto && <AutoStatus auto={data.auto} />}
      </div>
      <ScrollArea className="min-h-0 flex-1">
        <div className="flex flex-col gap-3 px-5 py-4">
          {error && <p className="text-[13px] text-red">{error}</p>}
          {!data && !error && <Spinner className="text-ink-3" />}
          {data && data.composio === false && (
            <p className="rounded-[8px] bg-inset px-3 py-2 text-[12.5px] leading-relaxed text-ink-2">
              먼저 위의 <b className="font-medium">Composio 로그인</b>을 눌러 내 Composio 계정에 로그인해 주세요(없으면 그 화면에서 무료로 가입). 로그인하면 서비스마다 연결을 누를 수 있어요.
            </p>
          )}
          {data && !data.can_sync && (
            <p className="rounded-[8px] bg-inset px-3 py-2 text-[12.5px] text-ink-2">
              동기화는 운영 DB <code>{data.live_db}</code> 에만 써요. 지금 DB 는 <code>{data.db ?? "연결 안 됨"}</code> 이라 동기화 버튼을 껐어요.
            </p>
          )}
          {data?.providers.map((p) => (
            <ProviderCard key={`${p.name}:${p.scope.join(",")}`} p={p} data={data} busy={syncing} onAct={act} />
          ))}
          {loggedIn && <ComposioServices list={services} error={servicesError} />}
        </div>
      </ScrollArea>
    </aside>
  )
}

function ProviderCard({ p, data, busy, onAct }: { p: Provider; data: Connections; busy: boolean; onAct: Act }) {
  const id = useId()
  const [scope, setScope] = useState(p.scope.join(", "))
  const [pending, setPending] = useState(false)
  const [choices, setChoices] = useState<ComposioChoice[] | null>(null)  // 연결을 누르면 고를 Composio 계정. null = 고르는 중 아님
  const loggingIn = Boolean(p.login?.running)
  const state = loggingIn ? "승인 기다리는 중" : p.reauth ? "다시 연결 필요" : p.connected ? "연결됨" : "연결 안 됨"
  const tone = state === "연결됨" ? "bg-green-tint text-green" : state === "다시 연결 필요" ? "bg-red-tint text-red" : "bg-inset text-ink-3"
  const who = [p.workspace, p.account].filter(Boolean).join(" · ")
  const last = p.last_sync
  const ready = p.connected && !p.reauth
  const canConnect = data.composio !== false && !busy && !pending

  /** 연결: Composio 에 그 서비스 계정이 있으면 고르게 하고, 없으면 바로 Composio 승인 화면으로 간다 */
  const startConnect = async () => {
    setPending(true)
    try {
      const list = await api.choices(p.name)
      if (list.length) setChoices(list)
      else await connectNew()
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setPending(false)
    }
  }

  /** 새 계정: 서버가 Composio 연결 주소를 만들어 주면 이 탭에서 그 화면으로 간다. 승인하면 이 웹으로 돌아와 패널이 연결을 마친다 */
  const connectNew = async () => {
    setChoices(null)
    const c = await onAct(p, "connect")
    const url = c?.providers.find((x) => x.name === p.name)?.login?.url
    if (url) location.assign(url)
  }

  const pickChoice = async (ca: string) => {
    setPending(true)
    const c = await onAct(p, "use", { account: ca })
    setPending(false)
    if (!c) return
    setChoices(null)
    toast.success(`${p.label} 연결했어요. 바로 받아 올게요`)  // 첫 동기화는 서버가 시작한다
  }

  let main
  if (loggingIn) {
    main = <button type="button" onClick={() => onAct(p, "cancel")} className={SECONDARY} aria-label={`${p.label} 승인 취소`}>취소</button>
  } else if (ready) {
    main = (
      <button type="button" disabled={busy || !data.can_sync} onClick={() => onAct(p, "sync")} className={PRIMARY}
        aria-label={`${p.label} 동기화`}>동기화</button>
    )
  } else {
    main = (
      <button type="button" disabled={!canConnect} onClick={startConnect} className={PRIMARY} aria-label={`${p.label} 연결`}
        title={data.composio === false ? "Composio 에 먼저 로그인해 주세요" : undefined}>
        {pending ? "여는 중…" : p.reauth || last ? "다시 연결" : "연결"}
      </button>
    )
  }

  // 한 줄 요약: 문서 수와 마지막 동기화. 자세한 계정·범위는 "설정" 안에 접어 둔다
  const summary = p.syncing ? "받는 중…"
    : last?.error ? `동기화 실패: ${last.error}`
    : [(p.searchable ?? p.documents) ? `문서 ${(p.searchable ?? p.documents).toLocaleString("ko-KR")}개` : null, last ? `${at(last.at)} 동기화` : ready ? "아직 동기화 전" : null]
      .filter(Boolean).join(" · ") || "연결하면 내용을 받아 와 답변에 써요"

  return (
    <section aria-labelledby={`${id}-name`} className="rounded-[10px] border border-line px-3.5 py-3">
      <div className="flex items-center gap-2">
        <SourceBadge source={p.name} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 id={`${id}-name`} className="text-[14px] font-semibold text-ink">{p.label}</h3>
            <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${tone}`}>{state}</span>
            {p.syncing && <Spinner className="size-3.5 text-ink-3" />}
          </div>
          <p className={`truncate text-[12px] ${last?.error && !p.syncing ? "text-red" : "text-ink-3"}`} title={summary}>
            {ready && who ? `${who} · ` : ""}{summary}
          </p>
        </div>
        <div className="shrink-0">{main}</div>
      </div>

      {p.reauth && !loggingIn && <p className="mt-2 text-[12px] leading-relaxed text-red">{p.reauth}</p>}
      {p.login && !p.login.running && p.login.error && <p className="mt-2 text-[12px] leading-relaxed text-red">{p.login.error}</p>}
      {loggingIn && (
        <p className="mt-2.5 rounded-[8px] bg-inset px-3 py-2.5 text-[12px] leading-relaxed text-ink-2">
          {p.login?.url && <><a href={p.login.url} className="font-medium underline underline-offset-2">Composio 승인 화면</a>에서 </>}
          {p.label} 계정을 고르고 허용해 주세요. 끝나면 여기서 자동으로 연결되고 바로 받아 와요(10분 안에).
        </p>
      )}
      {choices && (
        <div role="group" aria-label={`${p.label} 계정 고르기`} className="mt-2.5 rounded-[8px] bg-inset px-3 py-2.5">
          <p className="text-[12px] font-medium text-ink-2">Composio 에 연결해 둔 {p.label} 계정이 있어요. 쓸 계정을 골라 주세요.</p>
          {p.note && <p className={`mt-0.5 ${HINT}`}>{p.note}</p>}
          <ul className="mt-1.5 flex flex-col gap-1">
            {choices.map((x) => (
              <li key={x.id}>
                <button type="button" disabled={pending} onClick={() => pickChoice(x.id)}
                  className={`${SECONDARY} w-full justify-between bg-page`}>
                  <span className="truncate">{x.label}</span><span className="shrink-0 text-ink-3">이 계정 쓰기</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="mt-1.5 flex gap-1.5">
            <button type="button" disabled={pending} onClick={() => connectNew()} className={PRIMARY}>새 계정 연결</button>
            <button type="button" onClick={() => setChoices(null)} className={SECONDARY}>닫기</button>
          </div>
        </div>
      )}

      <details className="group mt-2 text-[12.5px]">
        <summary className="cursor-pointer list-none text-[12px] text-ink-3 hover:text-ink-2">
          <span className="inline-block transition-transform group-open:rotate-90">›</span> 설정
        </summary>
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
          {who && <><dt className="text-ink-3">계정</dt><dd className="truncate text-ink-2">{who} (Composio)</dd></>}
          <dt className="text-ink-3">문서</dt><dd className="text-ink-2">{(p.searchable ?? p.documents).toLocaleString("ko-KR")}개{p.searchable !== undefined && p.searchable !== p.documents && ` (연결로 받은 것 ${p.documents.toLocaleString("ko-KR")}개)`}</dd>
          <dt className="text-ink-3">마지막 동기화</dt>
          <dd className={last?.error ? "text-red" : "text-ink-2"}>
            {p.syncing ? "동기화 중" : last ? `${new Date(last.at).toLocaleString("ko-KR")} · ${last.error ?? `받은 문서 ${last.documents ?? 0}개`}` : "아직 없음"}
            {last?.calls != null && !last.error && <span className="text-ink-3">{` · API 호출 ${last.calls.toLocaleString("ko-KR")}회`}</span>}
            {last?.warning && !last.error && <span className="block text-ink-3">{last.warning}</span>}
          </dd>
        </dl>
        {p.note && <p className={`mt-2 ${HINT}`}>{p.note}</p>}
        {!loggingIn && p.connected && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {ready && <button type="button" disabled={!canConnect} onClick={startConnect} className={SECONDARY} aria-label={`${p.label} 다른 계정으로 연결`}>다른 계정으로 연결</button>}
            <button type="button" aria-label={`${p.label} 끊기`} onClick={() => onAct(p, "disconnect")} className={SECONDARY}>끊기</button>
          </div>
        )}
        {p.name === "github" && ready && <RepoPicker p={p} onAct={onAct} />}
        {p.scope_hint && p.name !== "github" && (
          <form className="mt-2.5" onSubmit={(e) => { e.preventDefault(); onAct(p, "scope", { scope }) }}>
            <label htmlFor={`${id}-scope`} className="text-[12px] font-medium text-ink-2">범위</label>
            <p id={`${id}-scope-hint`} className={HINT}>{p.scope_hint}</p>
            <div className="mt-1 flex gap-1.5">
              <input id={`${id}-scope`} aria-describedby={`${id}-scope-hint`} value={scope} onChange={(e) => setScope(e.target.value)}
                autoComplete="off" spellCheck={false} className={INPUT} />
              <button type="submit" aria-label={`${p.label} 범위 저장`} className={SECONDARY}>저장</button>
            </div>
          </form>
        )}
      </details>
    </section>
  )
}

/** Composio 에서 연결 화면 주소를 받아 이 탭이 그리로 간다. 승인하면 /?connect=<서비스> 로 돌아와 패널이 목록을 다시 읽는다 */
async function linkToolkit(toolkit: string) {
  try {
    location.assign((await api.linkToolkit(toolkit)).url)
    return true
  } catch (e) {
    toast.error((e as Error).message)
    return false
  }
}

/** Composio 에 연결된 서비스 전부(Composio 화면과 같은 목록). 위 카드 넷은 받아서 검색하고,
 * 나머지는 답변을 만들 때 필요하면 그때그때 읽어 온다(읽기 전용 도구만, agent.py app_run) */
function ComposioServices({ list, error }: { list: ComposioService[] | null; error: string | null }) {
  const id = useId()
  const [going, setGoing] = useState<string | null>(null)
  const relink = async (toolkit: string) => {
    setGoing(toolkit)
    if (!(await linkToolkit(toolkit))) setGoing(null)
  }
  return (
    <section aria-labelledby={`${id}-h`} className="mt-2">
      <h3 id={`${id}-h`} className="text-[13px] font-semibold text-ink">Composio 에 연결된 서비스</h3>
      <p className={HINT}>답변을 만들 때 필요하면 그때그때 읽어 와요(읽기만, 보내기·고치기는 안 해요). 위 넷은 미리 받아 두고 검색해요.</p>
      {error && <p className="mt-1 text-[12px] text-red">{error}</p>}
      {!list && !error && <Spinner className="mt-1 size-3.5 text-ink-3" />}
      <ul className="mt-1.5 flex flex-col gap-1">
        {list?.map((x) => (
          <li key={x.toolkit} className="flex items-center gap-2 rounded-[8px] border border-line px-2.5 py-1.5">
            <Logo src={x.logo} />
            <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink">{x.name}</span>
            {x.status === "ACTIVE"
              ? <span className="shrink-0 text-[11.5px] text-green">{x.sync ? "답변에 활용 · 받아 두기는 위 카드" : "답변에 활용"}{x.accounts > 1 ? ` · 계정 ${x.accounts}개` : ""}</span>
              : <button type="button" disabled={going !== null} onClick={() => relink(x.toolkit)} className={SECONDARY}
                  title={`Composio 상태 ${x.status}`} aria-label={`${x.name} 다시 연결`}>{going === x.toolkit ? "여는 중…" : "다시 연결"}</button>}
          </li>
        ))}
        {list && !list.length && <li className={HINT}>아직 없어요. 위의 서비스 추가로 연결해 주세요.</li>}
      </ul>
    </section>
  )
}

/** 패널 위 "서비스 추가": 누르면 아래로 검색창이 떠서 Composio 서비스를 찾아 바로 연결한다(앱 등록 없이 되는 것만) */
function AddService({ services }: { services: ComposioService[] | null }) {
  const id = useId()
  const box = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState("")
  const [hits, setHits] = useState<ToolkitHit[] | null>(null)
  const [going, setGoing] = useState<string | null>(null)
  useEffect(() => {  // 입력이 멈추면 찾는다
    const q = query.trim()
    if (!q) return
    const t = setTimeout(() => api.toolkits(q).then(setHits).catch((e) => toast.error(String(e.message ?? e))), 300)
    return () => clearTimeout(t)
  }, [query])
  useEffect(() => {  // 밖을 누르거나 Esc 면 닫는다(패널의 Esc 닫기보다 먼저)
    if (!open) return
    const out = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopImmediatePropagation(); setOpen(false) } }
    addEventListener("mousedown", out)
    addEventListener("keydown", esc, true)
    return () => { removeEventListener("mousedown", out); removeEventListener("keydown", esc, true) }
  }, [open])
  const connected = new Set(services?.filter((x) => x.status === "ACTIVE").map((x) => x.toolkit))
  const add = async (toolkit: string) => {
    setGoing(toolkit)
    if (!(await linkToolkit(toolkit))) setGoing(null)
  }

  return (
    <div ref={box} className="shrink-0">  {/* 팝오버는 위 줄(relative) 너비에 맞춘다: 패널 오른쪽 밖으로 나가지 않게 */}
      <button type="button" aria-expanded={open} aria-controls={`${id}-pop`} onClick={() => setOpen((v) => !v)} className={SECONDARY}>
        + 서비스 추가
      </button>
      {open && (
        <div id={`${id}-pop`} role="dialog" aria-label="서비스 추가"
          className="absolute inset-x-0 top-9 z-20 rounded-[10px] border border-line bg-page p-2 shadow-lg">
          <label htmlFor={`${id}-q`} className="sr-only">서비스 검색</label>
          <input id={`${id}-q`} type="search" autoFocus placeholder="서비스 검색 (예: Linear, Jira, Discord Bot)" value={query}
            onChange={(e) => { setQuery(e.target.value); if (!e.target.value.trim()) setHits(null) }}
            autoComplete="off" spellCheck={false} className={`${INPUT} w-full`} />
          <p className={`mt-1 px-0.5 ${HINT}`}>연결을 누르면 Composio 승인 화면을 거쳐 여기로 돌아와요. 답변이 필요할 때 읽어 써요.</p>
          {hits && (
            <ul className="mt-1 max-h-72 overflow-y-auto">
              {hits.map((x) => (
                <li key={x.toolkit} className="flex items-center gap-2 rounded-[6px] px-1.5 py-1.5 hover:bg-hover">
                  <Logo src={x.logo} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12.5px] text-ink">{x.name}</span>
                    {x.description && <span className="block truncate text-[11.5px] text-ink-3" title={x.description}>{x.description}</span>}
                  </span>
                  {connected.has(x.toolkit)
                    ? <span className="shrink-0 text-[11.5px] text-ink-3">연결됨</span>
                    : <button type="button" disabled={going !== null} onClick={() => add(x.toolkit)} className={SECONDARY}
                        aria-label={`${x.name} 연결`}>{going === x.toolkit ? "여는 중…" : "연결"}</button>}
                </li>
              ))}
              {!hits.length && <li className={`px-1.5 py-1 ${HINT}`}>앱 등록 없이 바로 연결되는 서비스 중에는 없어요.</li>}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

function Logo({ src }: { src: string | null }) {
  return src ? <img src={src} alt="" className="size-4 shrink-0 rounded-[3px]" loading="lazy" /> : <span className="size-4 shrink-0 rounded-[3px] bg-inset" aria-hidden />
}

/** 자동 동기화 상태: 마지막·다음 차례, 지난 차례에 못 한 이유, 서버가 켜져 있어야 돈다는 것 */
function AutoStatus({ auto }: { auto: AutoSync }) {
  const hours = Math.round(auto.interval / 3600)
  const rule = `호출마다 Composio 사용량(무료 요금제는 한 달 1만~2만 회)이 들어 ${hours}시간 간격으로 받아요. 직접 누르는 동기화는 따로예요. 이 웹 서버가 켜져 있는 동안만 돌아요.`
  return (
    <p className={`mt-1.5 ${HINT}`} title={rule}>
      {`${hours ? `${hours}시간` : `${Math.round(auto.interval / 60)}분`}마다 새 내용을 알아서 받아요. 마지막 ${auto.last_at ? at(auto.last_at) : "아직 없음"}${auto.next_at ? ` · 다음 ${at(auto.next_at)}` : ""}`}
      {auto.last_at && auto.skipped.length > 0 && <span className="block">지난 차례: {auto.skipped.join(" ")}</span>}
    </p>
  )
}

/** GitHub 저장소 고르기: 최근 push 순 목록 + 검색 + 체크박스. 기본은 연결할 때 고른 최근 5개 */
function RepoPicker({ p, onAct }: { p: Provider; onAct: Act }) {
  const id = useId()
  const [repos, setRepos] = useState<Repo[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState("")
  const [picked, setPicked] = useState(() => new Set(p.scope))
  useEffect(() => { api.repos().then(setRepos).catch((e) => setError(String(e.message ?? e))) }, [])
  const shown = useMemo(() => {
    const all = [...p.scope.filter((n) => !repos?.some((r) => r.name === n)).map((name) => ({ name, private: false, pushed_at: null, org: false })),
      ...(repos ?? [])]
    const q = query.trim().toLowerCase()
    return q ? all.filter((r) => r.name.toLowerCase().includes(q)) : all
  }, [repos, query, p.scope])
  const changed = picked.size !== p.scope.length || p.scope.some((n) => !picked.has(n))

  return (
    <form className="mt-2.5" onSubmit={(e) => { e.preventDefault(); onAct(p, "scope", { scope: [...picked].join(", ") }) }}>
      <fieldset>
        <legend className="text-[12px] font-medium text-ink-2">받을 저장소 <span className="font-normal text-ink-3">({picked.size}개 선택)</span></legend>
        <p className={HINT}>고른 저장소의 이슈·PR·README 만 받아요. 조직 저장소는 회사 데이터라 꼭 필요한 것만 골라 주세요.</p>
        <label htmlFor={`${id}-q`} className="sr-only">저장소 검색</label>
        <input id={`${id}-q`} type="search" placeholder="저장소 검색" value={query} onChange={(e) => setQuery(e.target.value)}
          autoComplete="off" spellCheck={false} className={`${INPUT} mt-1 w-full`} />
        {error && <p className="mt-1 text-[12px] text-red">{error}</p>}
        {!repos && !error && <Spinner className="mt-1 size-3.5 text-ink-3" />}
        <ul className="mt-1 max-h-48 overflow-y-auto rounded-[7px] border border-line">
          {shown.map((r) => (
            <li key={r.name} className="border-b border-line last:border-b-0">
              <label className="flex cursor-pointer items-center gap-2 px-2 py-1 text-[12.5px] text-ink-2 hover:bg-hover">
                <input type="checkbox" checked={picked.has(r.name)} onChange={(e) => setPicked((s) => {
                  const n = new Set(s)
                  if (e.target.checked) n.add(r.name)
                  else n.delete(r.name)
                  return n
                })} />
                <span className="min-w-0 flex-1 truncate">{r.name}</span>
                {r.org && <span className="shrink-0 text-[11px] text-ink-3">조직</span>}
                {r.private && <span className="shrink-0 text-[11px] text-ink-3">비공개</span>}
              </label>
            </li>
          ))}
          {repos && !shown.length && <li className="px-2 py-1.5 text-[12px] text-ink-3">맞는 저장소가 없어요</li>}
        </ul>
      </fieldset>
      <button type="submit" disabled={!changed} className={`${SECONDARY} mt-1.5`}>선택 저장</button>
    </form>
  )
}
