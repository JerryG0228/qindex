"""문서 → 청크 → IDF·선별 입력 → 전체 청크 임베딩.

로컬 폴더(data/<소스>/*.txt) 또는 --snapshot(export.py 가 얼린 회사 Slack·Tiro 원본)을 읽는다.
회사 데이터는 대리 코퍼스와 섞이지 않게 다른 DB 에 넣는다: QI_DSN=postgresql://qi:qi@127.0.0.1:5435/qi_company
--connector <서비스>: 웹에서 연결한 서비스를 동기화한다(connect.sync, 웹 "동기화" 버튼과 같은 함수). qi_live 에만 쓴다.
  Slack(Claude Code 경로)만: --budget USD(한 번 상한), --channel C…·--day YYYY-MM-DD(시험 실행: 그 채널·그 KST 하루만, 커서 안 옮김)
"""
import argparse, hashlib, sys, time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from psycopg.types.json import Jsonb

import common

CHUNK_CHARS = 500
# 스냅샷이 전체 진실: 이번에 안 나온 Slack·Tiro 문서(새로 뺀 봇 등)는 지운다. 청크·질문도 CASCADE.
# 커넥터가 넣은 문서(metadata.connector)는 스냅샷에 없어도 남긴다(docs/09-connect-oauth.md 결정 2)
SNAPSHOT_DELETE = ("DELETE FROM documents WHERE (source LIKE 'slack/%%' OR source LIKE 'tiro/%%') "
                   "AND NOT metadata ? 'connector' AND NOT (id = ANY(%s)) RETURNING id")


def local_documents(root: Path, source: str | None, limit: int):
    """data/<소스>/*.txt 1개 = 문서 1개. 첫 줄이 제목."""
    n = 0
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and source in (None, p.name)):
        for f in sorted(folder.glob("*.txt")):
            if n >= limit:
                return
            n += 1
            body = f.read_text(encoding="utf-8", errors="replace")
            yield dict(source=folder.name, source_id=f.name, url=f"file://{f.resolve()}",
                       title=body.lstrip().split("\n", 1)[0].replace("#", "").strip() or f.stem, body=body,
                       updated_at=datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc))


def upsert(conn, d: dict) -> int:
    return conn.execute(
        "INSERT INTO documents(source, source_id, url, title, body, updated_at, author, created_at, parent_id, reactions, "
        "metadata) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (source, source_id) DO UPDATE SET url=EXCLUDED.url, title=EXCLUDED.title, body=EXCLUDED.body, "
        "updated_at=EXCLUDED.updated_at, author=EXCLUDED.author, created_at=EXCLUDED.created_at, "
        "parent_id=EXCLUDED.parent_id, reactions=EXCLUDED.reactions, metadata=EXCLUDED.metadata RETURNING id",
        (d["source"], d["source_id"], d["url"], d["title"], d["body"], d["updated_at"], d.get("author"),
         d.get("created_at"), d.get("parent_id"), d.get("reactions", 0), Jsonb(d.get("metadata", {})))).fetchone()[0]


def chunk_text(body: str) -> list[str]:
    """빈 줄 기준 문단을 모아 약 CHUNK_CHARS 자. 문단 하나가 넘치면 자른다 (naive 와 같음)."""
    chunks, buf = [], ""
    for para in (p.strip() for p in body.split("\n\n")):
        if not para:
            continue
        while len(para) > CHUNK_CHARS:
            if buf:
                chunks.append(buf); buf = ""
            chunks.append(para[:CHUNK_CHARS]); para = para[CHUNK_CHARS:]
        if buf and len(buf) + 1 + len(para) > CHUNK_CHARS:
            chunks.append(buf); buf = para
        else:
            buf = f"{buf}\n{para}" if buf else para
    if buf:
        chunks.append(buf)
    return chunks


def write_chunks(conn, doc_id: int) -> bool:
    """본문이 바뀐 문서만 청크를 다시 쓴다. 반환: 다시 썼는지."""
    body = conn.execute("SELECT body FROM documents WHERE id=%s", (doc_id,)).fetchone()[0]
    new = [(c, hashlib.sha256(c.encode()).hexdigest()) for c in chunk_text(body)]
    old = [h for (h,) in conn.execute("SELECT content_hash FROM chunks WHERE document_id=%s ORDER BY ord", (doc_id,))]
    if old == [h for _, h in new]:
        return False
    # ponytail: 바뀐 문서는 청크를 통째로 갈아서 그 문서의 예상 질문·write-back 도 함께 지워진다(CASCADE).
    # 증분 소스(Slack 스레드 갱신)에서 손실이 문제되면 content_hash 로 청크를 이어 붙인다
    conn.execute("DELETE FROM chunks WHERE document_id=%s", (doc_id,))
    for ord_, (c, h) in enumerate(new):
        conn.execute("INSERT INTO chunks(document_id, ord, body, content_hash, n_chars) VALUES (%s,%s,%s,%s,%s)",
                     (doc_id, ord_, c, h, len(c)))
    return True


def rebuild_idf(conn):
    """코퍼스 IDF 를 다시 계산하고 청크마다 max_idf(선별 입력)를 채운다."""
    rows = conn.execute("SELECT id, body FROM chunks").fetchall()
    toks = {cid: set(common.tokenize(body)) for cid, body in rows}
    df = Counter(t for ts in toks.values() for t in ts)
    idf = {t: common.idf_value(len(rows), d) for t, d in df.items()}
    conn.execute("TRUNCATE idf")
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO idf(term, df, idf) VALUES (%s,%s,%s)", [(t, df[t], idf[t]) for t in idf])
        cur.executemany("UPDATE chunks SET max_idf=%s WHERE id=%s",
                        [(max((idf[t] for t in ts), default=0.0), cid) for cid, ts in toks.items()])
    return len(idf)


def embed_chunks(conn) -> tuple[int, int]:
    """embedding IS NULL 인 청크 전부. content_hash 캐시 히트는 API 를 부르지 않는다. (임베딩한 수, 캐시 히트)"""
    todo = conn.execute("SELECT id, content_hash, body FROM chunks WHERE embedding IS NULL").fetchall()
    pending, hits = [], 0
    for cid, h, body in todo:
        cached = conn.execute("SELECT embedding FROM embedding_cache WHERE content_hash=%s", (h,)).fetchone()
        if cached:
            conn.execute("UPDATE chunks SET embedding=%s WHERE id=%s", (cached[0], cid)); hits += 1
        else:
            pending.append((cid, h, body))
    vecs, _ = common.embed(conn, [b for _, _, b in pending], "document", "chunk_embed")
    for (cid, h, _), v in zip(pending, vecs):
        conn.execute("INSERT INTO embedding_cache(content_hash, embedding) VALUES (%s,%s) ON CONFLICT DO NOTHING", (h, v))
        conn.execute("UPDATE chunks SET embedding=%s WHERE id=%s", (v, cid))
    return len(pending), hits


def rebuild_novelty(conn) -> int:
    """청크마다 novelty = 1 - (가장 비슷한 다른 청크와의 코사인). 코퍼스 전체에 기대므로 적재 때마다 다시 잰다."""
    import numpy as np
    rows = conn.execute("SELECT id, embedding FROM chunks WHERE embedding IS NOT NULL ORDER BY id").fetchall()
    if len(rows) < 2:
        return 0
    e = np.stack([np.asarray(v.to_numpy() if hasattr(v, "to_numpy") else v, dtype=np.float32) for _, v in rows])
    e /= np.linalg.norm(e, axis=1, keepdims=True)
    nov = np.empty(len(rows), dtype=np.float32)
    for i in range(0, len(rows), 512):  # ponytail: O(N²) 블록 곱. 10만 청크를 넘으면 ANN 으로 근사
        s = e[i:i + 512] @ e.T
        s[np.arange(s.shape[0]), np.arange(i, i + s.shape[0])] = -1
        nov[i:i + 512] = 1 - s.max(1)
    with conn.cursor() as cur:
        cur.executemany("UPDATE chunks SET novelty=%s WHERE id=%s", [(float(x), cid) for (cid, _), x in zip(rows, nov)])
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent / "data"))
    ap.add_argument("--source", help="폴더 하나만")
    ap.add_argument("--limit", type=int, default=10_000, help="최대 파일 수")
    ap.add_argument("--snapshot", action="store_true", help="data/ 대신 snapshot/raw 의 회사 Slack·Tiro")
    ap.add_argument("--no-embed", action="store_true")
    ap.add_argument("--connector", metavar="서비스", help="slack·notion·github·gdrive. 웹에서 연결한 서비스 동기화(qi_live)")
    a = ap.parse_args()

    if a.connector:
        import connect
        try:
            print(connect.sync(a.connector, embed=not a.no_embed))
        except connect.ConnectError as e:
            sys.exit(str(e))
        return
    conn = common.connect()
    t0 = time.monotonic()
    if a.snapshot:
        import export
        docs = export.documents()
    else:
        docs = local_documents(Path(a.root), a.source, a.limit)
    ids = [upsert(conn, d) for d in docs]
    if a.snapshot:
        gone = conn.execute(SNAPSHOT_DELETE, (ids,)).fetchall()
        print(f"removed: {len(gone)}")
    rewritten = sum(write_chunks(conn, i) for i in ids)
    print(f"documents: {len(ids)}  rewritten: {rewritten}")
    print(f"idf terms: {rebuild_idf(conn)}")
    print("chunks: {} (embedded {})".format(*conn.execute(
        "SELECT count(*), count(embedding) FROM chunks").fetchone()))
    if not a.no_embed:
        n, hits = embed_chunks(conn)
        print(f"embed: new={n} cache_hits={hits}")
        print(f"novelty: {rebuild_novelty(conn)} chunks")
    print(f"elapsed: {time.monotonic() - t0:.1f}s  counters: {dict(conn.execute('SELECT name, value FROM counters').fetchall())}")


if __name__ == "__main__":
    main()
