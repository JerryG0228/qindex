import type { Period, Source } from "@/api"

// 문서의 source 는 "slack/<채널>", "tiro/<폴더>"(qindex export.documents) 와 커넥터의 "notion/<워크스페이스>",
// "discord/<서버>/<채널>", "github/<owner/repo>", "gdrive" (connect.py)
const KINDS: Record<string, { badge: string; tone: string; name: string }> = {
  slack: { badge: "S", tone: "bg-[oklch(0.55_0.17_320)]", name: "Slack" },
  tiro: { badge: "T", tone: "bg-green", name: "Tiro" },
  notion: { badge: "N", tone: "bg-[oklch(0.3_0_0)]", name: "Notion" },
  discord: { badge: "D", tone: "bg-[oklch(0.55_0.2_275)]", name: "Discord" },
  github: { badge: "G", tone: "bg-[oklch(0.42_0.01_260)]", name: "GitHub" },
  gdrive: { badge: "D", tone: "bg-[oklch(0.55_0.15_150)]", name: "Google Drive" },
}

export function sourceKind(source: string) {
  return KINDS[source.split("/")[0]] ?? { badge: "D", tone: "bg-ink-3", name: "문서" }
}

export function sourceLabel(source: string) {
  const [kind, ...rest] = source.split("/")
  const k = KINDS[kind]
  return rest.length ? (k?.name === "Slack" ? `#${rest.join("/")}` : rest.join("/")) : (k?.name ?? source)
}

export function SourceBadge({ source, size = "md" }: { source: string; size?: "sm" | "md" }) {
  const k = sourceKind(source)
  return (
    <span
      aria-label={k.name}
      className={`flex shrink-0 items-center justify-center rounded-[4px] font-bold text-white ${k.tone} ${
        size === "sm" ? "size-3.5 text-[7.5px]" : "size-4 text-[8.5px]"
      }`}
    >
      {k.badge}
    </span>
  )
}

export function formatDate(iso: string) {
  return new Date(iso).toLocaleDateString("ko-KR", { year: "numeric", month: "short", day: "numeric" })
}

/** "기간 11/9~11/15". 올해가 아니면 연도를 붙인다 */
export function periodLabel(p: Period) {
  const day = (iso: string) => {
    const [y, m, d] = iso.split("-").map(Number)
    return `${y === new Date().getFullYear() ? "" : `${y}.`}${m}/${d}`
  }
  return `기간 ${day(p.start)}${p.end === p.start ? "" : `~${day(p.end)}`}${p.docs ? "" : " · 그 기간 문서 없음"}`
}

export function sourceByN(sources: Source[], n: number) {
  return sources.find((s) => s.n === n)
}
