import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { api, type Account, type AccountName, type Voyage } from "@/api"

const BTN = "flex h-7 shrink-0 items-center gap-1.5 rounded-[7px] px-2.5 text-[12.5px] font-medium text-ink-2 hover:bg-hover hover:text-ink"
const ITEM = "w-full rounded-[6px] px-2 py-1.5 text-left text-[12.5px] text-ink-2 hover:bg-hover hover:text-ink"
const PLAN: Record<string, string> = { max: "Max", pro: "Pro", team: "Team", enterprise: "Enterprise", free: "Free" }

/** 계정마다 다른 글: 버튼 이름, 로그인 안내, 로그아웃 확인 */
const TEXT: Record<AccountName, { label: string; cli: string; why: string; logout: string; noCli: string }> = {
  claude: {
    label: "Claude", cli: "claude auth login", why: "답변은 이 PC 에 로그인한 Claude Code 구독으로 만들어요",
    logout: "Claude 에서 로그아웃할까요?\n\n이 PC 의 Claude Code 전체가 로그아웃돼요(터미널 포함). 다시 로그인하기 전까지 답변을 만들 수 없어요.",
    noCli: "Claude Code 없음",
  },
  composio: {
    label: "Composio", cli: "composio login", why: "Slack·Notion·GitHub·Google Drive 는 이 Composio 계정으로 연결해요",
    logout: "Composio 에서 로그아웃할까요?\n\n이 PC 의 composio 명령 전체가 로그아웃돼요(터미널 포함). 다시 로그인하기 전까지 서비스 동기화가 멈춰요. 받은 문서는 남아요.",
    noCli: "Composio CLI 없음",
  },
}

/** 계정 버튼: 서버가 수정하지 않은 CLI 로그인(`claude auth login`·`composio login`)·로그아웃을 띄우고, 로그인은 그 회사 화면에서 끝난다.
 * onChange: 로그인·로그아웃이 끝나면 부른다(연결 패널이 다시 읽게) */
export function AccountLogin({ name, onChange }: { name: AccountName; onChange?: () => void }) {
  const t = TEXT[name]
  const [acc, setAcc] = useState<Account | null>(null)
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const was = useRef<boolean | null>(null)
  const load = useCallback(() => api.account(name).then(setAcc).catch(() => setAcc(null)), [name])
  useEffect(() => { load() }, [load])
  const running = acc?.login?.running ?? false
  useEffect(() => {  // 로그인 중에만 2초마다 확인
    if (!running) return
    const id = setInterval(load, 2000)
    return () => clearInterval(id)
  }, [running, load])
  useEffect(() => {
    if (acc?.login?.error && !running) toast.error(`${acc.login.error}\n터미널에서 ${t.cli} 로도 로그인할 수 있어요.`)
  }, [acc?.login?.error, running, t.cli])
  useEffect(() => {  // 로그인 여부가 바뀌면 알린다(처음 읽은 값은 빼고)
    if (!acc) return
    if (was.current !== null && was.current !== acc.logged_in) {
      if (acc.logged_in) toast.success(`${t.label} 에 로그인했어요`)
      onChange?.()
    }
    was.current = acc.logged_in
  }, [acc, onChange, t.label])
  useEffect(() => {  // 메뉴 밖을 누르거나 Esc 면 닫는다
    if (!open) return
    const out = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false)
    addEventListener("mousedown", out)
    addEventListener("keydown", esc)
    return () => { removeEventListener("mousedown", out); removeEventListener("keydown", esc) }
  }, [open])

  const act = (action: "login" | "cancel" | "logout") => {
    setOpen(false)
    if (action === "logout" && !confirm(t.logout)) return
    api.accountAction(name, action).then((a) => {
      setAcc(a)
      if (action === "logout") toast.success(`${t.label} 에서 로그아웃했어요`)
    }).catch((e) => toast.error(String(e.message ?? e)))
  }

  if (!acc) return null
  if (!acc.installed)
    return <span className="shrink-0 text-[12px] text-ink-3" title={`${t.label} CLI 를 설치한 뒤 새로고침해 주세요`}>{t.noCli}</span>
  if (running)
    return (
      <span className="flex shrink-0 items-center gap-2 text-[12.5px] text-ink-2">
        {acc.login?.url
          ? <a href={acc.login.url} target="_blank" rel="noreferrer" className="font-medium underline hover:text-ink">{t.label} 로그인 화면 열기</a>
          : "브라우저에서 로그인을 마쳐 주세요"}
        <button type="button" onClick={() => act("cancel")} className={BTN}>취소</button>
      </span>
    )
  if (!acc.logged_in) return <button type="button" onClick={() => act("login")} className={BTN}>{t.label} 로그인</button>

  const plan = acc.plan ? PLAN[acc.plan] ?? acc.plan : null
  return (
    <div ref={box} className="relative shrink-0">
      <button type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)} className={BTN} title={t.why}>
        <span className="h-1.5 w-1.5 rounded-full bg-green" aria-hidden />
        {t.label}{plan ? ` · ${plan}` : ""}
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-8 z-20 w-64 rounded-[10px] border border-line bg-page p-1.5 shadow-lg">
          <dl className="px-2 pb-2 pt-1 text-[12px] leading-relaxed">
            {acc.email && <dd className="truncate font-medium text-ink" title={acc.email}>{acc.email}</dd>}
            {acc.org && <dd className="truncate text-ink-3" title={acc.org}>{acc.org}</dd>}
            <dd className="text-ink-3">
              {plan ? `${plan} 요금제` : acc.method === "console" ? "API 키(Console)" : "로그인됨"}
              {acc.expires_at && ` · ${new Date(acc.expires_at).toLocaleDateString("ko-KR", { month: "numeric", day: "numeric" })}까지`}
            </dd>
            <dd className="mt-1 text-ink-3">{t.why}</dd>
          </dl>
          <div className="border-t border-line pt-1">
            {/* composio login 은 로그인돼 있으면 아무것도 안 해서, 계정을 바꾸려면 로그아웃 → 로그인 */}
            {name === "claude" && <button type="button" role="menuitem" onClick={() => act("login")} className={ITEM}>다른 계정으로 로그인</button>}
            <button type="button" role="menuitem" onClick={() => act("logout")} className={`${ITEM} text-red hover:text-red`}>로그아웃</button>
          </div>
        </div>
      )}
    </div>
  )
}

/** Voyage 키 버튼: 붙여 넣으면 서버가 한 번 시험하고 저장한다(검색 임베딩·재순위). 다시 켤 필요 없이 바로 쓰인다 */
export function VoyageKey() {
  const [v, setV] = useState<Voyage | null>(null)
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState("")
  const [saving, setSaving] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { api.voyage().then(setV).catch(() => setV(null)) }, [])
  useEffect(() => {  // 밖을 누르거나 Esc 면 닫는다
    if (!open) return
    const out = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false)
    addEventListener("mousedown", out)
    addEventListener("keydown", esc)
    return () => { removeEventListener("mousedown", out); removeEventListener("keydown", esc) }
  }, [open])

  const save = (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    api.saveVoyage(key).then((x) => { setV(x); setKey(""); setOpen(false); toast.success("Voyage 키를 저장했어요. 바로 검색에 쓰여요") })
      .catch((err) => toast.error(String(err.message ?? err))).finally(() => setSaving(false))
  }
  const remove = () => {
    if (!confirm("웹에서 저장한 Voyage 키를 지울까요?\n\n지우면 검색·동기화의 임베딩이 멈춰요.")) return
    api.removeVoyage().then((x) => { setV(x); setOpen(false); toast.success("Voyage 키를 지웠어요") })
      .catch((err) => toast.error(String(err.message ?? err)))
  }

  if (!v) return null
  return (
    <div ref={box} className="relative shrink-0">
      <button type="button" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen((o) => !o)} className={BTN}
        title="검색 임베딩·재순위에 쓰는 Voyage API 키">
        {v.set && <span className="h-1.5 w-1.5 rounded-full bg-green" aria-hidden />}
        {v.set ? "Voyage" : "Voyage 키 등록"}
      </button>
      {open && (
        <div role="dialog" aria-label="Voyage API 키" className="absolute right-0 top-8 z-20 w-72 rounded-[10px] border border-line bg-page p-2.5 shadow-lg">
          <p className="text-[12px] leading-relaxed text-ink-3">
            {v.source === "web" ? "웹에서 저장한 키를 쓰고 있어요." : v.source === "env" ? "터미널의 VOYAGE_API_KEY 를 쓰고 있어요." : "검색하려면 Voyage API 키가 필요해요."}
            {" "}<a href="https://dash.voyageai.com/api-keys" target="_blank" rel="noreferrer" className="underline hover:text-ink">키 발급받기</a>
          </p>
          <form onSubmit={save} className="mt-2 flex gap-1.5">
            <label htmlFor="voyage-key" className="sr-only">Voyage API 키</label>
            <input id="voyage-key" type="password" autoFocus autoComplete="off" spellCheck={false} placeholder="pa-…" value={key}
              onChange={(e) => setKey(e.target.value)}
              className="h-7 min-w-0 flex-1 rounded-[7px] border border-line bg-page px-2 text-[12.5px] text-ink outline-none focus:border-ink-3" />
            <button type="submit" disabled={!key.trim() || saving} className={`${BTN} border border-line disabled:opacity-50`}>
              {saving ? "확인 중…" : v.set ? "바꾸기" : "저장"}
            </button>
          </form>
          {v.source === "web" && <button type="button" onClick={remove} className={`${ITEM} mt-1 text-red hover:text-red`}>저장한 키 지우기</button>}
        </div>
      )}
    </div>
  )
}
