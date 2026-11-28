"""공용: DB 연결, 토크나이저, IDF, 카운터, Voyage 임베딩(배치·재시도·카운터)."""
import hashlib, math, os, re, sys, time
import psycopg
from pgvector.psycopg import register_vector

DSN = os.environ.get("QI_DSN", "postgresql://qi:qi@127.0.0.1:5435/qi")
EMBED_MODEL = "voyage-4-lite"
EMBED_DIM = 1024

# ponytail: 공백·구두점 기준 토큰(naive 와 같음). 한국어 조사가 붙은 채 남는다. IDF·선별에만 쓰인다
_TOKEN = re.compile(r"[가-힣]+|[a-zA-Z][a-zA-Z0-9_.\-]*|[0-9]+")


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


def idf_value(n_docs: int, df: int) -> float:
    return math.log((n_docs + 1) / (df + 1)) + 1.0


def connect():
    conn = psycopg.connect(DSN, autocommit=True)
    register_vector(conn)
    return conn


def bump(conn, name: str, delta: int):
    conn.execute(
        "INSERT INTO counters(name, value) VALUES (%s, %s) "
        "ON CONFLICT (name) DO UPDATE SET value = counters.value + EXCLUDED.value",
        (name, delta),
    )


def embed(conn, texts: list[str], input_type: str, counter: str) -> tuple[list, list[int]]:
    """Voyage 임베딩. (벡터, 항목별 토큰). 항목별 토큰은 배치 토큰을 글자 수 비율로 나눈 근사값."""
    import voyageai
    vo = voyageai.Client()
    vecs, toks = [], []
    for i in range(0, len(texts), 64):
        batch = texts[i:i + 64]
        for attempt in range(8):
            try:
                res = vo.embed(batch, model=EMBED_MODEL, input_type=input_type)
                break
            except Exception as e:  # ponytail: SDK 예외 종류가 흔들려서 전부 재시도 (naive 와 같음)
                wait = min(2 ** (attempt + 1), 60)
                print(f"  embed 실패 ({type(e).__name__}: {str(e)[:80]}) → {wait}s 후 재시도 {attempt + 1}/8")
                time.sleep(wait)
        else:
            sys.exit("임베딩 8회 실패, 중단")
        bump(conn, f"{counter}_calls", 1); bump(conn, f"{counter}_tokens", res.total_tokens)
        total_chars = sum(len(t) for t in batch) or 1
        vecs += res.embeddings
        toks += [round(res.total_tokens * len(t) / total_chars) for t in batch]
    return vecs, toks


def query_embedding(conn, query: str) -> list[float]:
    """질의 임베딩(input_type=query). 같은 질의는 embedding_cache 에서 꺼낸다(실험 재실행 시 재호출 방지)."""
    h = "query:" + hashlib.sha256(f"{EMBED_MODEL}\0{query}".encode()).hexdigest()
    row = conn.execute("SELECT embedding FROM embedding_cache WHERE content_hash=%s", (h,)).fetchone()
    if row:
        return row[0]
    vecs, _ = embed(conn, [query], "query", "query_embed")
    conn.execute("INSERT INTO embedding_cache(content_hash, embedding) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                 (h, vecs[0]))
    return vecs[0]
