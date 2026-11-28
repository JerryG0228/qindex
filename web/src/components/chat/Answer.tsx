import ReactMarkdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { toast } from "sonner"
import type { Source } from "@/api"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { SourceBadge, formatDate, sourceByN, sourceLabel } from "./source"

/** 답변 마크다운. 본문의 [n] 은 Beautiful UI Streaming Text 의 인라인 출처 칩으로 바꾼다 */
export function Answer({ text, sources, streaming, onOpen }: {
  text: string
  sources: Source[]
  streaming: boolean
  onOpen: (documentId: number) => void
}) {
  const md = linkCites(text, sources.length > 0)
  return (
    <div className="answer">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          table({ children }) {
            return <div className="table-wrap"><table>{children}</table></div>
          },
          pre({ children, node }) {
            // 코드 블록 원문(언어 표시 줄 제외)을 복사한다
            const raw = node?.children?.[0] && "children" in node.children[0]
              ? node.children[0].children.map((c) => ("value" in c ? c.value : "")).join("") : ""
            return (
              <div className="code-block group">
                <pre>{children}</pre>
                <button type="button" aria-label="코드 복사"
                  onClick={async () => { await navigator.clipboard.writeText(raw); toast.success("코드를 복사했어요") }}
                  className="absolute top-1.5 right-1.5 rounded-[6px] bg-surface px-2 py-0.5 text-[11.5px] text-ink-3 opacity-0 shadow-hairline transition-opacity group-hover:opacity-100 hover:text-ink focus-visible:opacity-100">
                  복사
                </button>
              </div>
            )
          },
          a({ href, children }) {
            const n = href?.startsWith("#cite-") ? Number(href.slice(6)) : null
            if (n === null) return <a href={href} target="_blank" rel="noreferrer">{children}</a>
            const s = sourceByN(sources, n)
            if (!s) return <span className="text-ink-3">[{n}]</span>
            return <Cite source={s} onOpen={onOpen} />
          },
        }}
      >
        {md}
      </ReactMarkdown>
      {streaming && (
        <span className="ml-0.5 inline-block h-[1.05em] w-0.5 translate-y-[3px] rounded-full bg-ink" style={{ animation: "caret 1s steps(1) infinite" }} />
      )}
    </div>
  )
}

function Cite({ source, onOpen }: { source: Source; onOpen: (id: number) => void }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={() => onOpen(source.document_id)}
          className="cite mx-0.5 inline-flex h-[19px] translate-y-[-1px] items-center gap-1 rounded-[5px] bg-inset pr-1.5 pl-[3px] align-middle text-[11px] font-medium text-ink-2 shadow-hairline transition-colors duration-150 hover:bg-hover hover:text-ink"
          style={{ animation: "pop-in 250ms cubic-bezier(0.23,1,0.32,1) both" }}
        >
          <SourceBadge source={source.source} size="sm" />
          <span className="tabular-nums">{source.n}</span>
        </button>
      </TooltipTrigger>
      <TooltipContent side="top" className="max-w-80">
        <p className="font-medium">{source.title}</p>
        <p className="opacity-70">{sourceLabel(source.source)} · {formatDate(source.updated_at)}</p>
      </TooltipContent>
    </Tooltip>
  )
}

/** [3] → [3](#cite-3). 이미 링크인 [글](주소) 와 코드(``` 블록·`인라인`) 안의 x[1] 은 건드리지 않는다. 근거가 없는 답(일반 질문)은 그대로 */
export function linkCites(text: string, hasSources: boolean) {
  if (!hasSources) return text
  // 나눈 조각의 홀수 번째가 코드다. 스트리밍 중 아직 안 닫힌 ``` 도 끝까지 코드로 본다
  return text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((part, i) => (i % 2 ? part : part.replace(/\[(\d+)\](?!\()/g, "[$1](#cite-$1)")))
    .join("")
}
