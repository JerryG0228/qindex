"""검색: 문서 벡터 · 예상 질문 · BM25 세 경로 → 경로별 하한 → 가중 RRF → 문서 집계(max) → 소스 상한 → 토큰 예산.
피드백 write-back: 사용자가 좋다고 한 답변에서 LLM 이 실제로 쓴 문서에만 질의를 예상 질문으로 붙인다.

실험 조건(A/B/S-θ/C/D/E)은 cfg 로 고른다. 랭킹 상수는 DEFAULTS 한 곳에 있다.
"""
import json, sys
from psycopg.types.json import Jsonb
import psycopg

import common

DEFAULTS = {
    "top_n": 50,          # 경로별 후보 청크 수
    "q_fetch_mult": 10,   # 질문 경로는 top_n × 이 값만큼 질문을 가져와 청크별 max 로 줄인다. QuOTE 의 M = 청크당 질문 수(generate.N)
    "rrf_k": 60,
    "w_doc": 1.0,
    "w_q": 1.0,
    "w_lex": 0.5,         # naive 09-15 실측: 약한 lexical 레그를 동등 가중하면 강한 레그를 끌어내림
    "use_doc": True,
    "use_q": True,
    "use_lex": True,
    # 경로별 유사도 하한(합치기 전). 0 = 끔. 값은 개발 분할에서 정하고 시험 분할로 보고한다.
    # 질문 경로(질의↔질문)와 문서 경로(질의↔문서)는 유사도 분포가 달라 따로 둔다. BM25 는 점수 척도가 질의마다 달라 하한 없음
    "floor_doc": 0.0,
    "floor_q": 0.0,
    # 선별(C5): 생성 질문은 점수 상위 pass_rate 청크 것만 쓴다. select=None 이면 전부. write-back 질문은 선별과 무관
    "select": None,       # "length" | "novelty" | "random"
    "pass_rate": 1.0,
    "seed": 0,            # 동점·무작위 순서를 정하는 seed
    "run": None,          # write-back 격리. None = 운영. 실험 조건 이름이면 그 조건의 write-back 만 보인다
    "per_source_cap": 5,
    "per_doc": True,      # False = 문서당 대표 청크 1개 제한을 풀고 청크 순위 그대로(2026-11-11 근거 범위 실험, 웹 근거)
    # 재순위(w1): 융합 상위 rerank_n 문서의 후보 청크를 Voyage rerank 로 다시 매긴다. 0 = 끔(기준선)
    "rerank_n": 0,
    "rerank_model": "rerank-2.5",
    "rerank_mix": 1.0,    # 1 = 재순위 순서 그대로. 0<x<1 = x/(k+재순위 순위) + (1-x)/(k+융합 순위)
    "rerank_text": "body",  # 재순위 입력: "body" = 청크 본문, "meta" = 제목·작성일 + 청크 본문, "window" = 제목·작성일 + 이웃 청크 포함 1200자
    "rerank_agg": "max",    # 문서 점수: "max" = 최고 청크, "top2" = 상위 2청크 합
    # 문서 id 허용 목록(웹 챗봇의 기간 검색). None = 제한 없음이고 그때 SQL 은 예전과 글자까지 같다. 세 경로 모두 LIMIT 전에 거른다
    "doc_ids": None,
}
# 운영(MCP·웹) 설정: F@tuned(평가 2026-10-21 test R@5 최고) + 검색 대결 우승 A-rerank3-meta(2026-11-18 test R@5 0.742 → 0.864).
# DEFAULTS 를 안 바꾸는 건 기본값으로 돌린 실험 조건의 재현성 때문
PROD = {"w_q": 0.25, "floor_q": 0.5, "rerank_n": 50, "rerank_model": "rerank-3", "rerank_text": "meta"}
# 실험 조건(2026-10-16 확정 골격). 조건마다 run 을 따로 둬서 운영 write-back(run=None)과 다른 조건의 write-back 이 안 보인다.
# 평가는 전체 순위를 보므로 소스 상한을 끈다(상한이 있으면 소스 수 × 상한에서 순위가 잘려 Recall@k·풀이 굶는다).
# C·D 의 write-back 은 평가 하네스가 한다: C 는 매 검색 뒤 write_back(반환 문서 전부), D 는 판정자가 좋다고 하면 feedback(쓴 문서).
_EVAL = {"per_source_cap": 0}
CONDITIONS = {
    "A": _EVAL | {"run": "A", "use_q": False, "use_lex": False},   # 문서 임베딩만
    "B": _EVAL | {"run": "B", "use_lex": False},                   # A + 예상 질문(전체)
    "C": _EVAL | {"run": "C", "use_lex": False},                   # B + 무조건 write-back
    "D": _EVAL | {"run": "D", "use_lex": False},                   # B + 피드백 write-back
    "E": _EVAL | {"run": "E", "use_doc": False, "use_q": False},   # BM25 만(풀 보강)
    "F": _EVAL | {"run": "F"},                                     # 운영 구성: 문서 + 질문 + BM25
    "G": _EVAL | {"run": "G", "use_q": False},                     # F 에서 질문 경로만 뺌(3경로에서 질문 기여)
}


def s_select(score: str, pass_rate: float, seed: int = 0) -> dict:
    """C5: B 에서 생성 질문을 점수 상위 pass_rate 청크 것만 쓴다. 통과율로 격자를 짜서 점수끼리 비용을 맞춘다."""
    assert score in ("length", "novelty", "random") and 0 < pass_rate <= 1
    return CONDITIONS["B"] | {"run": f"S-{score}-{pass_rate}-{seed}", "select": score, "pass_rate": pass_rate, "seed": seed}


# 선별 통과 청크: 점수 내림차순, 동점은 seed 해시로. random 은 점수가 모두 0 이라 seed 해시 순서가 곧 무작위 표본
SELECTED_CHUNKS = (
    "SELECT id FROM chunks ORDER BY CASE %(select)s WHEN 'length' THEN n_chars::real WHEN 'novelty' THEN novelty "
    "ELSE 0 END DESC NULLS LAST, md5(id::text || ':' || %(seed)s::text) "
    "LIMIT (SELECT ceil(count(*) * %(pass_rate)s::real) FROM chunks)")


EXCERPT_CHARS = 400
DUP_SIM = 0.95  # write-back 시 같은 청크에 이만큼 비슷한 질문이 있으면 새로 넣지 않고 dup_count 만 올린다

_ENC = None


def est_tokens(text: str) -> int:
    """근거 패킷 토큰. tiktoken cl100k_base 근사 (클라이언트 LLM 토크나이저와 다를 수 있다)."""
    global _ENC
    if _ENC is None:
        import tiktoken
        _ENC = tiktoken.get_encoding("cl100k_base")
    return len(_ENC.encode(text))


# ---- 순수 함수 ----

def floor_rank(hits: list[tuple[int, float]], floor: float, n: int) -> list[int]:
    """[(청크, 유사도)] → 청크 순위. 같은 청크가 여러 번 나오면 최고 유사도 하나(max). 하한 미만은 버린다."""
    best: dict[int, float] = {}
    for cid, sim in hits:
        if sim >= floor and sim > best.get(cid, -1.0):
            best[cid] = sim
    return sorted(best, key=lambda c: -best[c])[:n]


def fuse(legs: dict[str, tuple[list[int], float]], chunk_doc: dict[int, int], rrf_k: int = 60, per_doc: bool = True):
    """legs = {이름: (청크 순위, 가중치)}. 반환 [(문서, 대표 청크, 점수, 걸린 경로)] 점수 내림차순. 청크→문서는 max.
    per_doc=False 면 문서로 묶지 않고 청크마다 한 줄(같은 문서가 여러 번 나온다)."""
    score: dict[int, float] = {}
    hit: dict[int, set] = {}
    for name, (ids, w) in legs.items():
        for r, cid in enumerate(ids, 1):
            score[cid] = score.get(cid, 0.0) + w / (rrf_k + r)
            hit.setdefault(cid, set()).add(name)
    if not per_doc:
        return sorted(((chunk_doc[c], c, s, sorted(hit[c])) for c, s in score.items()), key=lambda x: -x[2])
    best: dict[int, tuple[int, float]] = {}
    for cid, s in score.items():
        d = chunk_doc[cid]
        if d not in best or s > best[d][1]:
            best[d] = (cid, s)
    return sorted(((d, c, s, sorted(hit[c])) for d, (c, s) in best.items()), key=lambda x: -x[2])


def cap_by_source(ranked, doc_source: dict[int, str], cap: int):
    """소스마다 문서 cap 개까지. per_doc=False 면 한 문서가 청크 행 여러 개라 행이 아니라 문서를 센다."""
    docs: dict[str, set[int]] = {}
    out = []
    for row in ranked:
        seen = docs.setdefault(doc_source[row[0]], set())
        if row[0] in seen or len(seen) < cap:
            seen.add(row[0]); out.append(row)
    return out


def rerank_order(top: list, rr: dict[int, float], chunk_doc: dict[int, int], mix: float, k: int = 60,
                 agg: str = "max") -> list:
    """top = 융합 상위 [(문서, 대표 청크, 점수, 경로)], rr = {청크: 재순위 점수}. 문서 점수 = 청크 max, 대표 청크 = 그 argmax.
    mix 로 재순위 순위와 융합 순위를 RRF 처럼 섞는다. 재순위 점수가 없는 문서는 융합 대표 청크를 그대로 둔다."""
    best: dict[int, tuple[int, float]] = {}
    for cid, s in rr.items():
        d = chunk_doc[cid]
        if d not in best or s > best[d][1]:
            best[d] = (cid, s)
    dscore = {d: s for d, (_, s) in best.items()}
    if agg == "top2":
        per: dict[int, list[float]] = {}
        for cid, s in rr.items():
            per.setdefault(chunk_doc[cid], []).append(s)
        dscore = {d: sum(sorted(v)[-2:]) for d, v in per.items()}
    by_rr = sorted(top, key=lambda x: -dscore.get(x[0], -1.0))  # 안정 정렬: 동점이면 융합 순서
    r_rr = {x[0]: i for i, x in enumerate(by_rr, 1)}
    out = [(d, best.get(d, (c,))[0], mix / (k + r_rr[d]) + (1 - mix) / (k + r0), legs)
           for r0, (d, c, _, legs) in enumerate(top, 1)]
    return sorted(out, key=lambda x: -x[2])


RERANK_TOKENS = 0  # 이 프로세스의 Voyage rerank 토큰 누계
RERANK_FAILS = 0   # 운영에서 재순위가 실패해 융합 순서로 낸 질의 수
RERANK_PATIENCE = 360  # 초. 평가(run 있음)는 이만큼 재시도하고 그래도 실패하면 예외


def voyage_rerank(query: str, docs: list[str], model: str, patience: float) -> list[float] | None:
    """Voyage rerank 점수(입력 순서). 실패(429·타임아웃 포함)는 patience 초까지 backoff 재시도.
    patience=0(운영)은 한 번만 부르고, 실패하면 stderr 경고 뒤 None(호출자는 융합 순서). 평가는 끝내 실패하면 예외를 그대로 던진다."""
    import random, time, voyageai
    global RERANK_TOKENS, RERANK_FAILS
    t0, attempt = time.monotonic(), 0
    while True:
        try:
            # timeout: SDK 기본값은 무한 대기라 연결이 멈추면 예외 없이 선다. 운영은 한 번만 부르니 채팅이 이 이상 서지 않는다
            res = voyageai.Client(timeout=10).rerank(query, docs, model=model, truncation=True)
            break
        except Exception as e:  # ponytail: SDK 예외 종류가 흔들려서 전부 재시도 (common.embed 와 같음)
            auth = "Authentication" in type(e).__name__ or "API key" in str(e)  # 키 없음·틀림은 기다려도 안 풀린다
            if auth or time.monotonic() - t0 > patience:
                if patience:
                    raise  # 평가: 융합 순서가 조용히 섞이면 측정이 틀린다
                print(f"  경고: rerank 실패({type(e).__name__}: {str(e)[:80]}), 이 질의는 융합 순서(재순위 없음)",
                      file=sys.stderr)
                RERANK_FAILS += 1
                return None
            wait = min(2 ** attempt, 30) + random.random()  # 지터: 같은 키를 쓰는 다른 재생과 동시에 깨지 않게
            attempt += 1
            print(f"  rerank 실패 ({type(e).__name__}: {str(e)[:80]}) → {wait:.0f}s 후 재시도 {attempt}", file=sys.stderr)
            time.sleep(wait)
    RERANK_TOKENS += res.total_tokens
    out = [0.0] * len(docs)
    for r in res.results:
        out[r.index] = r.relevance_score
    return out


# ---- 경로 ----

def doc_leg(conn, qv, c) -> list[tuple[int, float]]:
    only, arg = ("", ()) if c["doc_ids"] is None else ("AND document_id = ANY(%s) ", (c["doc_ids"],))
    return conn.execute(
        f"SELECT id, 1 - (embedding <=> %s::vector) FROM chunks WHERE embedding IS NOT NULL {only}"
        "ORDER BY embedding <=> %s::vector LIMIT %s", (qv, *arg, qv, c["top_n"])).fetchall()


def question_leg(conn, qv, c) -> list[tuple[int, float]]:
    """보이는 질문 = 생성 질문(선별 통과 청크만) + 이 run 의 write-back. 다른 run 의 write-back 은 안 보인다."""
    only = "" if c["doc_ids"] is None else "AND q.chunk_id IN (SELECT id FROM chunks WHERE document_id = ANY(%(doc_ids)s)) "
    return conn.execute(
        "SELECT q.chunk_id, 1 - (q.embedding <=> %(qv)s::vector) FROM questions q "
        "WHERE (q.provenance = 'generated' OR q.run IS NOT DISTINCT FROM %(run)s) "
        f"AND (q.provenance <> 'generated' OR %(select)s::text IS NULL OR q.chunk_id IN ({SELECTED_CHUNKS})) {only}"
        "ORDER BY q.embedding <=> %(qv)s::vector LIMIT %(n)s",
        {"qv": qv, "run": c["run"], "select": c["select"], "pass_rate": c["pass_rate"], "seed": c["seed"],
         "n": c["top_n"] * c["q_fetch_mult"], "doc_ids": c["doc_ids"]}).fetchall()


def bm25_leg(conn, query: str, c) -> list[int]:
    """형태소 필드와 bigram 필드 BM25 의 should 합 (naive 와 같음)."""
    match = "body ||| %s OR body::pdb.alias('body_bigram') ||| %s"
    where, arg = (match, ()) if c["doc_ids"] is None else (f"({match}) AND document_id = ANY(%s)", (c["doc_ids"],))
    sql = f"SELECT id FROM chunks WHERE {where} ORDER BY pdb.score(id) DESC, id LIMIT %s"
    for attempt in (0, 1):
        try:
            return [r[0] for r in conn.execute(sql, (query, query, *arg, c["top_n"])).fetchall()]
        except psycopg.errors.InternalError:
            # pg_search 0.25 가 가끔 "bitmap intersection stream ... claimed twice" 를 낸다(2026-11-23 평가 중 한 번, 같은 질의로 재현 안 됨).
            # 읽기라 다시 해도 안전하다. 두 번째도 실패하면 그대로 올린다(autocommit 이라 연결은 계속 쓸 수 있다)
            if attempt:
                raise


def rank(conn, query: str, cfg: dict | None = None) -> tuple[list, dict, dict]:
    """(문서 순위, 청크 행, stats). k·예산으로 자르기 전 전체 순위 — 평가는 이걸 쓴다."""
    c = DEFAULTS | (cfg or {})
    stats: dict = {}
    legs: dict[str, tuple[list[int], float]] = {}
    if c["use_doc"] or c["use_q"]:
        qv = common.query_embedding(conn, query)
        if c["use_doc"]:
            legs["doc"] = (floor_rank(doc_leg(conn, qv, c), c["floor_doc"], c["top_n"]), c["w_doc"])
        if c["use_q"]:
            hits = question_leg(conn, qv, c)
            stats["question_rows"] = len(hits)  # 질문 행 수. 고유 청크 수(question_candidates)가 이보다 훨씬 적으면 쏠림
            legs["question"] = (floor_rank(hits, c["floor_q"], c["top_n"]), c["w_q"])
    if c["use_lex"]:
        legs["bm25"] = (bm25_leg(conn, query, c), c["w_lex"])
    for name, (ids, _) in legs.items():
        stats[f"{name}_candidates"] = len(ids)
    cids = list(dict.fromkeys(cid for ids, _ in legs.values() for cid in ids))
    if not cids:
        return [], {}, stats
    rows = conn.execute(
        "SELECT ch.id, ch.document_id, ch.body, d.source, d.title, d.url, d.updated_at, d.created_at "
        "FROM chunks ch JOIN documents d ON d.id = ch.document_id WHERE ch.id = ANY(%s)", (cids,)).fetchall()
    chunk = {r[0]: r for r in rows}
    chunk_doc = {cid: r[1] for cid, r in chunk.items()}
    ranked = fuse(legs, chunk_doc, c["rrf_k"], c["per_doc"])
    if c["rerank_n"]:
        assert c["per_doc"] or (c["rerank_mix"] == 1 and c["rerank_agg"] == "max"), "청크 순위 재순위는 재순위 점수 그대로만"
        # 후보는 청크 순위(per_doc=False, 웹 근거)여도 문서 단위 융합 상위 rerank_n 문서의 청크라 MCP·평가와 같은 호출이다
        top = fuse(legs, chunk_doc, c["rrf_k"])[:c["rerank_n"]]
        docs = {x[0] for x in top}
        cand = [cid for cid, r in chunk.items() if r[1] in docs]
        # 대리 코퍼스(qi)는 created_at 이 비어 있어 updated_at 으로 쓴다
        text = {"body": lambda cid, r: r[2], "meta": lambda cid, r: f"{r[4]} ({r[7] or r[6]:%Y-%m-%d})\n{r[2]}",
                "window": lambda cid, r: f"{r[4]} ({r[7] or r[6]:%Y-%m-%d})\n{window(conn, cid, 2, 1200)}"}[c["rerank_text"]]
        # 운영(run None)은 채팅·MCP 가 서지 않게 한 번만 부르고 실패하면 융합 순서, 평가는 기다렸다가 끝내 실패하면 예외
        sc = voyage_rerank(query, [text(cid, chunk[cid]) for cid in cand], c["rerank_model"],
                           RERANK_PATIENCE if c["run"] else 0)
        stats["rerank_chunks"] = len(cand)
        if sc is not None:
            rr = dict(zip(cand, sc))
            if c["per_doc"]:
                ranked = rerank_order(top, rr, chunk_doc, c["rerank_mix"], c["rrf_k"], c["rerank_agg"]) + ranked[c["rerank_n"]:]
            else:  # 청크 행은 재순위 점수 순(문서 순서는 문서 단위 재순위와 같다), 후보 밖 청크는 그 뒤에 융합 순서로
                ranked = sorted([(d, cid, rr[cid], legs_) for d, cid, _, legs_ in ranked if cid in rr], key=lambda x: -x[2]) + \
                         [x for x in ranked if x[1] not in rr]
    if c["per_source_cap"]:
        ranked = cap_by_source(ranked, {r[1]: r[3] for r in rows}, c["per_source_cap"])
    return ranked, chunk, stats


def window(conn, cid: int, radius: int, cap_chars: int) -> str:
    """대표 청크에 같은 문서의 앞뒤 청크를 한 칸씩 번갈아 붙인다(최대 radius 칸, 합쳐 cap_chars 자 이하, 문서 순서 유지)."""
    doc, o = conn.execute("SELECT document_id, ord FROM chunks WHERE id=%s", (cid,)).fetchone()
    rows = dict(conn.execute("SELECT ord, body FROM chunks WHERE document_id=%s AND ord BETWEEN %s AND %s",
                             (doc, o - radius, o + radius)).fetchall())
    lo = hi = o
    n, grew = len(rows[o]), True
    while grew:
        grew = False
        for x in (lo - 1, hi + 1):
            if x in rows and n + len(rows[x]) <= cap_chars:
                n += len(rows[x]); lo, hi = min(lo, x), max(hi, x); grew = True
    return "\n".join(rows[x] for x in range(lo, hi + 1))


def pack(ranked, chunk, k: int = 10, budget_tokens: int = 1500, scope: tuple[int, int] | None = None,
         conn=None) -> tuple[list[dict], int]:
    """전체 순위 → 상위 k 문서를 토큰 예산 안에서 근거 패킷으로. (결과, 쓴 토큰).
    scope=None 이면 대표 청크 앞 EXCERPT_CHARS 자(운영). (radius, cap_chars) 면 window() 로 넓힌다(conn 필요)."""
    results, used = [], 0
    for doc_id, cid, s, legs in ranked[:k]:
        r = chunk[cid]
        excerpt = window(conn, cid, *scope) if scope else r[2][:EXCERPT_CHARS]
        t = est_tokens(excerpt)
        if used + t > budget_tokens:
            break
        used += t
        results.append({"document_id": doc_id, "chunk_id": cid, "source": r[3], "title": r[4], "url": r[5],
                        "updated_at": r[6].isoformat(), "score": round(s, 6), "legs": legs, "excerpt": excerpt})
    return results, used


def record(conn, query: str, run: str | None, results: list[dict]) -> str:
    """검색을 기록하고 search_id 를 돌려준다. feedback·write_back 은 이 기록에 있는 문서만 받는다."""
    return str(conn.execute(
        "INSERT INTO searches(query, run, results) VALUES (%s,%s,%s) RETURNING id",
        (query, run, Jsonb([{"document_id": r["document_id"], "chunk_id": r["chunk_id"]} for r in results]))).fetchone()[0])


def search(query: str, k: int = 10, budget_tokens: int = 1500, cfg: dict | None = None, conn=None) -> dict:
    """상위 k 문서를 토큰 예산 안에서 반환하고 검색을 기록한다. 반환한 search_id 로 feedback 을 받는다."""
    conn = conn or common.connect()
    ranked, chunk, stats = rank(conn, query, cfg)
    results, used = pack(ranked, chunk, k, budget_tokens)
    stats |= {"budget_tokens": budget_tokens, "packet_tokens": used}
    search_id = record(conn, query, (cfg or {}).get("run"), results)
    return {"search_id": search_id, "query": query, "results": results, "stats": stats}


# ---- write-back ----

def write_back(conn, search_id: str, doc_ids: list[int]) -> dict:
    """검색 질의를 doc_ids 문서(그 검색에서 반환된 청크)의 예상 질문으로 붙인다. 반환 문서 밖이면 거부.

    실험 C(무조건)는 반환 문서 전부로, 운영·실험 D 는 feedback() 을 거쳐 부른다.
    """
    row = conn.execute("SELECT query, run, results FROM searches WHERE id=%s", (search_id,)).fetchone()
    if not row:
        raise ValueError(f"없는 search_id: {search_id}")
    query, run, results = row
    # 같은 문서의 청크가 여럿 기록됐으면(웹 근거) 순위가 가장 높은 청크에 붙인다
    chunk_of = {r["document_id"]: r["chunk_id"] for r in reversed(results)}
    outside = sorted(set(doc_ids) - chunk_of.keys())
    if outside:
        raise ValueError(f"이 검색 결과에 없는 문서: {outside}")
    qv = common.query_embedding(conn, query)  # 검색 때 캐시됨. 추가 API 호출 없음
    added = merged = 0
    for d in dict.fromkeys(doc_ids):
        near = conn.execute(
            "SELECT id, run, 1 - (embedding <=> %(qv)s::vector) FROM questions "
            "WHERE chunk_id = %(c)s AND (provenance = 'generated' OR run IS NOT DISTINCT FROM %(run)s) "
            "ORDER BY embedding <=> %(qv)s::vector LIMIT 1", {"qv": qv, "c": chunk_of[d], "run": run}).fetchone()
        if near and near[2] >= DUP_SIM:
            if near[1] == run:  # 다른 run 의 행(실험 중 생성 질문)은 건드리지 않는다 — 조건 간 격리
                conn.execute("UPDATE questions SET dup_count = dup_count + 1 WHERE id=%s", (near[0],))
            merged += 1
            continue
        conn.execute("INSERT INTO questions(chunk_id, text, embedding, provenance, run) VALUES (%s,%s,%s,'user_feedback',%s)",
                     (chunk_of[d], query, qv, run))
        added += 1
    return {"added": added, "merged": merged}


def feedback(conn, search_id: str, used_doc_ids: list[int]) -> dict:
    """사용자가 답변을 좋다고 표시했을 때. used_doc_ids = LLM 이 답변에 실제로 쓴 문서. 검색당 한 번만."""
    with conn.transaction():  # 반환 문서 밖이면 write_back 이 던지고 feedback 기록도 되돌린다
        if not conn.execute("INSERT INTO feedback(search_id, used_document_ids) VALUES (%s,%s) "
                            "ON CONFLICT DO NOTHING RETURNING search_id", (search_id, used_doc_ids)).fetchone():
            raise ValueError(f"이미 피드백이 등록된 검색: {search_id}")
        return write_back(conn, search_id, used_doc_ids)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(search(" ".join(sys.argv[1:])), ensure_ascii=False, indent=1)); sys.exit()
    # (a) max: 약한 질문 5개가 걸린 청크 1 이 강한 질문 1개가 걸린 청크 2 를 못 이긴다
    assert floor_rank([(1, 0.5)] * 5 + [(2, 0.9)], 0.0, 10) == [2, 1]
    # (b) 하한: 0.3 은 하한 0.4 에서 합치기 전에 빠진다
    assert floor_rank([(1, 0.3), (2, 0.6)], 0.4, 10) == [2]
    # (c) 세 경로 모두에 걸린 청크가 맨 앞, 청크→문서 max
    r = fuse({"doc": ([1, 2], 1.0), "question": ([3, 1], 1.0), "bm25": ([1], 0.5)}, {1: 10, 2: 20, 3: 10})
    assert r[0][:2] == (10, 1) and r[0][3] == ["bm25", "doc", "question"], r
    assert [x[0] for x in r] == [10, 20], r
    r = fuse({"doc": ([1, 2], 1.0), "question": ([3, 1], 1.0)}, {1: 10, 2: 20, 3: 10}, per_doc=False)
    assert [x[:2] for x in r] == [(10, 1), (10, 3), (20, 2)], r
    # (d) 소스 상한
    r = cap_by_source(fuse({"doc": (list(range(1, 9)), 1.0)}, {i: i for i in range(1, 9)}),
                      {i: "a" if i <= 7 else "b" for i in range(1, 9)}, cap=2)
    assert [x[0] for x in r] == [1, 2, 8], r
    # (e) 청크 행(per_doc=False)도 문서 수로 센다: 문서 10 의 청크 1·2 는 문서 하나
    r = cap_by_source(fuse({"doc": ([1, 2, 3, 4], 1.0)}, {1: 10, 2: 10, 3: 20, 4: 30}, per_doc=False),
                      {10: "a", 20: "a", 30: "a"}, cap=2)
    assert [x[1] for x in r] == [1, 2, 3], r
    # (f) 재순위: 문서 20 의 청크 3 이 최고점 → 맨 앞, 대표 청크 3. mix=0 이면 융합 순서 그대로
    top = [(10, 1, 0.3, ["doc"]), (20, 2, 0.2, ["doc"])]
    r = rerank_order(top, {1: 0.1, 2: 0.5, 3: 0.9}, {1: 10, 2: 20, 3: 20}, 1.0)
    assert [x[:2] for x in r] == [(20, 3), (10, 1)], r
    assert [x[:2] for x in rerank_order(top, {1: 0.1, 2: 0.5, 3: 0.9}, {1: 10, 2: 20, 3: 20}, 0.0)] == [(10, 1), (20, 3)]
    # (g) top2: 문서 10 은 청크 두 개 합 1.2 > 문서 20 의 0.9
    r = rerank_order(top, {1: 0.6, 4: 0.6, 2: 0.5, 3: 0.9}, {1: 10, 4: 10, 2: 20, 3: 20}, 1.0, agg="top2")
    assert [x[:2] for x in r] == [(20, 3), (10, 1)], r  # 20: 0.9+0.5=1.4 > 10: 1.2
    print("self-check ok")
