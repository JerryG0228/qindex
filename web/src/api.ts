// web.py 와 주고받는 형태. 필드 이름은 서버 JSON 그대로 둔다
export type Source = {
  n: number
  document_id: number
  title: string
  source: string
  url: string | null
  updated_at: string
  excerpt: string
}

/** 질문에서 해석한 기간(KST 날짜, 끝 포함). docs = 그 기간 문서 수, 0 이면 기간 없이 찾았다 */
export type Period = { start: string; end: string; docs: number }

export type Message = {
  id: string
  role: "user" | "assistant"
  content: string
  search_query?: string | null
  sources: Source[]
  cited: number[]
  liked: boolean
  likeable?: boolean  // 👍 로 반영할 검색이 있나(목록 훑기만 한 답은 없다). 옛 백엔드에는 없다
  model?: string | null
  period?: Period | null  // 2026-11-20 밤 백엔드부터. 옛 백엔드(재시작 전 8002)와 옛 답변에는 없다
  steps?: SavedStep[] | null  // 2026-11-22 답변 루프부터(도구 호출 순서). 그 전 답변은 없다
  created_at?: string
}

/** 답변 루프의 한 단계: label = 검색·문서 훑기·문서 읽기, detail = 질의나 문서, result = 결과 요약 */
export type SavedStep = { label: string; detail?: string | null; result?: string | null; done: boolean }
export type ModelOption = { id: string; label: string }

export type ConversationSummary = { id: string; title: string; updated_at: string }
export type Conversation = { id: string; title: string; messages: Message[] }
export type Doc = { id: number; source: string; title: string; url: string | null; body: string; created_at: string | null; updated_at: string }

// connect.status() 그대로. 토큰은 서버가 내보내지 않는다
export type Provider = {
  name: string
  label: string
  connected: boolean
  kind: Kind | null
  account: string | null
  workspace: string | null
  scope: string[]
  scope_hint: string | null
  documents: number  // 커넥터가 받은 문서
  searchable?: number  // 그 서비스의 검색되는 문서 전부(스냅샷 적재분 포함). 2026-11-22 백엔드부터
  syncing: boolean
  // calls = 그 동기화가 부른 서비스 API 수(Composio 사용량). 2026-11-27 백엔드부터
  last_sync: { at: string; documents: number | null; skipped: number | null; error: string | null; warning: string | null; calls?: number | null } | null
  note: string | null
  reauth?: string | null  // 다시 연결해야 하는 이유
  login?: { running: boolean; url: string | null; error: string | null } | null  // Composio 새 계정 승인 진행
}
/** 연결 방식: 학습자 Composio 계정뿐이다(옛 방식의 기록은 서버가 지운다, 2026-11-28) */
export type Kind = "composio"
export type Repo = { name: string; private: boolean; pushed_at: string | null; org: boolean }
/** connect = Composio 새 계정 승인, use = Composio 에 이미 있는 계정({account}) */
export type Action = "sync" | "disconnect" | "scope" | "connect" | "use" | "cancel" | "check"
/** Composio 에 이미 연결해 둔 그 서비스 계정. label = 워크스페이스·계정 이름 */
export type ComposioChoice = { id: string; label: string }
/** Composio 에 연결된 서비스(패널 목록 = Composio 화면). sync = 받아서 검색하는 서비스면 그 카드 이름 */
export type ComposioService = { toolkit: string; name: string; logo: string | null; status: string; accounts: number; sync: string | null }
/** "서비스 추가" 검색 결과(Composio 가 OAuth 앱을 관리해 주는 서비스만) */
export type ToolkitHit = { toolkit: string; name: string; logo: string | null; description: string }
/** 자동 동기화(connections.json 의 auto_sync). 시각은 ISO, interval 은 초. skipped = 지난 차례에 못 한 이유 */
export type AutoSync = { interval: number; last_at: string | null; next_at: string | null; skipped: string[] }
export type Connections = {
  can_sync: boolean; db: string | null; live_db: string; config_dir: string; providers: Provider[]
  auto?: AutoSync
  composio?: boolean  // Composio 에 로그인돼 있나(이 Mac 의 composio login)
}

/** GET /api/claude·/api/composio: 오른쪽 위 계정 버튼(토큰·키는 서버가 내보내지 않는다). plan·method·expires_at 은 Claude 만 */
export type Account = {
  installed: boolean; logged_in: boolean; plan?: string | null
  email: string | null; org: string | null; method?: string | null; expires_at?: string | null
  login: { running: boolean; url: string | null; error: string | null } | null
}
export type AccountName = "claude" | "composio"
/** GET /api/voyage: 검색 임베딩·재순위 키. source web = 웹에서 저장, env = 셸의 VOYAGE_API_KEY. 키는 서버가 내보내지 않는다 */
export type Voyage = { set: boolean; source: "web" | "env" | null }

export type ChatEvent =
  | { event: "meta"; data: { conversation_id: string } }
  | { event: "step"; data: { label: string; detail?: string } }
  | { event: "step_done"; data: { detail: string } }
  | { event: "sources"; data: { sources: Source[] } }
  | { event: "clear"; data: Record<string, never> }
  | { event: "delta"; data: { text: string } }
  | { event: "done"; data: { message_id: string; cited: number[]; likeable?: boolean; usage: { model: string } } }
  | { event: "error"; data: { error: string } }

async function json<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`)
  return body as T
}

const JSON_HEADERS = { "content-type": "application/json" }

export const api = {
  models: () => fetch("/api/models").then((r) => json<{ default: string; models: ModelOption[] }>(r)),
  conversations: () => fetch("/api/conversations").then((r) => json<ConversationSummary[]>(r)),
  conversation: (id: string) => fetch(`/api/conversations/${id}`).then((r) => json<Conversation>(r)),
  remove: (id: string) => fetch(`/api/conversations/${id}`, { method: "DELETE" }).then((r) => json<{ deleted: number }>(r)),
  document: (id: number) => fetch(`/api/documents/${id}`).then((r) => json<Doc>(r)),
  connections: () => fetch("/api/connections").then((r) => json<Connections>(r)),
  // 다른 사이트가 못 보내는 JSON 본문이어야 서버가 받는다. name "all" + "sync" = 모두 동기화, "all" + "check" = 연결 확인
  connection: (name: string, action: Action, body: Record<string, unknown> = {}) =>
    fetch(`/api/connections/${name}/${action}`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) }).then((r) =>
      json<Connections>(r),
    ),
  account: (name: AccountName) => fetch(`/api/${name}`).then((r) => json<Account>(r)),
  accountAction: (name: AccountName, action: "login" | "cancel" | "logout") =>
    fetch(`/api/${name}/${action}`, { method: "POST", headers: JSON_HEADERS, body: "{}" }).then((r) => json<Account>(r)),
  voyage: () => fetch("/api/voyage").then((r) => json<Voyage>(r)),
  saveVoyage: (key: string) =>
    fetch("/api/voyage", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ key }) }).then((r) => json<Voyage>(r)),
  removeVoyage: () => fetch("/api/voyage", { method: "DELETE" }).then((r) => json<Voyage>(r)),
  choices: (name: string) => fetch(`/api/connections/${name}/accounts`).then((r) => json<ComposioChoice[]>(r)),
  repos: () => fetch("/api/connections/github/repos").then((r) => json<Repo[]>(r)),
  services: () => fetch("/api/composio/services").then((r) => json<ComposioService[]>(r)),
  toolkits: (q: string) => fetch(`/api/composio/toolkits?q=${encodeURIComponent(q)}`).then((r) => json<ToolkitHit[]>(r)),
  linkToolkit: (toolkit: string) =>
    fetch("/api/composio/link", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ toolkit }) }).then((r) => json<{ url: string }>(r)),
  like: (messageId: string) =>
    fetch(`/api/messages/${messageId}/feedback`, { method: "POST", headers: JSON_HEADERS, body: "{}" }).then((r) =>
      json<{ added: number; merged: number }>(r),
    ),
}

/** POST /api/chat 의 SSE 를 읽어 이벤트마다 onEvent 를 부른다. EventSource 는 POST 를 못 해서 직접 읽는다 */
export async function streamChat(
  body: { message: string; conversation_id?: string | null; model: string; retry?: boolean },
  onEvent: (e: ChatEvent) => void,
  signal: AbortSignal,
) {
  const res = await fetch("/api/chat", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body), signal })
  if (!res.ok || !res.body) await json(res)
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buf = ""
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += value.replace(/\r\n/g, "\n")
    let cut
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, cut)
      buf = buf.slice(cut + 2)
      let event = "message"
      const data: string[] = []
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim()
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""))
      }
      if (data.length) onEvent({ event, data: JSON.parse(data.join("\n")) } as ChatEvent)
    }
  }
}
