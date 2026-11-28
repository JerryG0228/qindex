"""예상 질문 생성: 청크마다 LLM 이 질문 N개 → 질문 임베딩(input_type=query) → questions(provenance='generated').

운영: --scope selected 로 선별 통과 청크(--select 점수 상위 --pass-rate)만 생성한다(C5: 선별은 질문 생성에 건다).
실험: --scope all 로 전체를 한 번 생성해 두고, 격자 점마다 search.s_select 로 거른다(재생성 없음).
gen_tokens IS NULL 인 청크만 처리하므로 중간에 끊겨도 다시 돌리면 이어서 한다.

LLM: ANTHROPIC_API_KEY 가 있으면 API, 없으면 이 Mac 의 `claude -p`(Claude Code 구독, 같은 모델, 도구·훅·MCP 없이).
"""
import argparse, json, os, re, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor

import common
from search import SELECTED_CHUNKS, est_tokens

MODEL = "claude-haiku-4-5"
N = 10                         # QuOTE §5.3: 10~15개 이후 이득이 줄어든다
PRICE_IN, PRICE_OUT = 1.0, 5.0  # USD / 1M 토큰, Haiku 4.5 공개 가격. 바뀌면 고친다
WORKERS = 8
PROMPT = """문서 제목: {title}

문서 조각:
{body}

위 조각의 내용만으로 답할 수 있는 질문을 사내 동료가 실제로 물을 법한 한국어 문장으로 {n}개 만들어라.
질문마다 서로 다른 내용을 묻게 하라. 한 줄에 질문 하나씩, 번호나 설명 없이 질문만 출력하라."""

CLI = ["claude", "-p", "--model", MODEL, "--output-format", "json", "--system-prompt", "지시받은 형식대로만 출력한다.",
       "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence"]

_LEAD = re.compile(r"^\s*(?:[-*•]|\d+[.)]|Q\d*[.:)])\s*")


def parse(text: str, n: int = N) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        q = _LEAD.sub("", line).strip().strip('"')
        if q and q not in out:
            out.append(q)
    return out[:n]


def targets(conn, a) -> list[tuple]:
    sel = "" if a.scope == "all" else f"AND ch.id IN ({SELECTED_CHUNKS})"
    return conn.execute(
        "SELECT ch.id, coalesce(d.title, ''), ch.body FROM chunks ch JOIN documents d ON d.id = ch.document_id "
        f"WHERE ch.gen_tokens IS NULL {sel} ORDER BY ch.id LIMIT %(limit)s",
        {"select": a.select, "pass_rate": a.pass_rate, "seed": 0, "limit": a.limit}).fetchall()


def complete(client, prompt: str) -> tuple[str, int]:
    """(응답 텍스트, 입력+출력 토큰). client=None 이면 claude CLI."""
    if client:
        m = client.messages.create(model=MODEL, max_tokens=1024, messages=[{"role": "user", "content": prompt}])
        return m.content[0].text, m.usage.input_tokens + m.usage.output_tokens
    # cwd 를 임시 폴더로: 프로젝트 CLAUDE.md·설정이 프롬프트에 섞이지 않게
    r = subprocess.run(CLI, input=prompt, capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir(),
                       env=os.environ | {"MAX_THINKING_TOKENS": "0"})
    d = json.loads(r.stdout)
    if d.get("is_error"):
        raise RuntimeError(str(d.get("result"))[:200])
    return d["result"], d["usage"]["input_tokens"] + d["usage"]["output_tokens"]


def ask(client, title: str, body: str) -> tuple[list[str], int] | None:
    for attempt in range(5):
        try:
            text, tokens = complete(client, PROMPT.format(title=title, body=body, n=N))
            return parse(text), tokens
        except Exception as e:  # ponytail: 429·529·네트워크를 가리지 않고 재시도
            print(f"  LLM 실패 ({type(e).__name__}: {str(e)[:80]}) 재시도 {attempt + 1}/5")
            time.sleep(min(2 ** (attempt + 1), 30))
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", choices=["selected", "all"], default="selected")
    ap.add_argument("--select", choices=["length", "novelty", "random"], default="novelty")
    ap.add_argument("--pass-rate", type=float, default=0.5)
    ap.add_argument("--limit", type=int, default=1_000_000)
    ap.add_argument("--dry-run", action="store_true", help="API 호출 없이 대상 청크 수와 비용만 추정")
    a = ap.parse_args()

    conn = common.connect()
    todo = targets(conn, a)
    t_in = sum(est_tokens(PROMPT.format(title=t, body=b, n=N)) for _, t, b in todo)
    t_out = len(todo) * N * 30  # 질문 하나 약 30 토큰 가정
    print(f"대상 청크 {len(todo)}개, 추정 입력 {t_in:,} + 출력 {t_out:,} 토큰 ≈ ${(t_in * PRICE_IN + t_out * PRICE_OUT) / 1e6:.2f} "
          f"(cl100k 근사, Claude 토크나이저는 한국어에서 더 셀 수 있다)")
    if a.dry_run or not todo:
        return
    if os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic
        client = anthropic.Anthropic()
    else:
        client = None
        print("ANTHROPIC_API_KEY 없음 → claude CLI(구독)로 생성")
    failed = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), 32):
            group = todo[i:i + 32]
            answers = list(pool.map(lambda r: ask(client, r[1], r[2]), group))
            rows = [(cid, q) for (cid, _, _), ans in zip(group, answers) if ans for q in ans[0]]
            vecs, toks = common.embed(conn, [q for _, q in rows], "query", "question_embed")
            with conn.transaction():  # 질문 삽입과 gen_tokens 기록을 함께 — 끊겨도 반쯤 된 청크가 없다
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO questions(chunk_id, text, embedding, provenance, embed_tokens) "
                                    "VALUES (%s,%s,%s,'generated',%s)",
                                    [(cid, q, v, t) for (cid, q), v, t in zip(rows, vecs, toks)])
                    cur.executemany("UPDATE chunks SET gen_tokens=%s WHERE id=%s",
                                    [(ans[1], cid) for (cid, _, _), ans in zip(group, answers) if ans])
            failed += sum(ans is None for ans in answers)
            common.bump(conn, "gen_tokens", sum(ans[1] for ans in answers if ans))
            print(f"  {min(i + 32, len(todo))}/{len(todo)} 청크, 질문 {len(rows)}개")
    print(f"완료. 실패 {failed}개(다시 실행하면 재시도)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__" and sys.argv[1:] == ["--self-check"]:
    assert parse("1. 첫 질문?\n2) 둘째?\n- 셋째?\n\n첫 질문?\n\"넷째?\"") == ["첫 질문?", "둘째?", "셋째?", "넷째?"]
    assert len(parse("\n".join(f"{i}. q{i}?" for i in range(20)))) == N
    print("self-check ok")
elif __name__ == "__main__":
    main()
