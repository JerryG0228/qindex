"""DB 종단 점검: 피드백 검증·write-back 격리·근접 중복. 적재된 DB + VOYAGE_API_KEY 필요. 실행 후 흔적을 지운다."""
import common
from search import CONDITIONS, DEFAULTS, SELECTED_CHUNKS, feedback, question_leg, s_select, search, write_back

Q = "토스 백엔드 개발자 자격 요건"
RUNS = ("check-B", "check-C", "check-D")


def cleanup(conn):
    conn.execute("DELETE FROM questions WHERE run = ANY(%s)", (list(RUNS),))
    conn.execute("DELETE FROM searches WHERE run = ANY(%s)", (list(RUNS),))


def main():
    conn = common.connect()
    cleanup(conn)
    made: list[str] = []
    t0 = conn.execute("SELECT now()").fetchone()[0]
    try:
        s = search(Q, cfg={"run": "check-D"}, conn=conn)
        docs = [r["document_id"] for r in s["results"]]
        assert docs, "검색 결과 없음 — 먼저 ingest.py"
        used = docs[0]

        # 반환 문서 밖이면 거부하고 feedback 기록도 남기지 않는다
        try:
            feedback(conn, s["search_id"], [used, -1]); raise AssertionError("반환 밖 문서를 받아들임")
        except ValueError as e:
            assert "-1" in str(e), e
        assert not conn.execute("SELECT 1 FROM feedback WHERE search_id=%s", (s["search_id"],)).fetchone()

        assert feedback(conn, s["search_id"], [used]) == {"added": 1, "merged": 0}
        try:
            feedback(conn, s["search_id"], [used]); raise AssertionError("같은 검색에 피드백 두 번")
        except ValueError:
            pass

        # write-back 행은 질의 자체라 유사도 1. 생성 질문이 있어도 이 값으로 write-back 행만 가려낸다
        chunk = s["results"][0]["chunk_id"]
        qv = common.query_embedding(conn, Q)
        def sees(cfg):
            return any(c == chunk and sim >= 0.999 for c, sim in question_leg(conn, qv, DEFAULTS | cfg))
        assert sees({"run": "check-D"}), "write-back 이 같은 run 에서 안 보임"
        assert not sees({"run": "check-C"}), "check-D write-back 이 check-C 에 보임"
        assert not sees({}), "실험 write-back 이 운영에 보임"

        # 운영 write-back(run=None)은 운영에선 보이고 실험 조건에선 안 보인다
        s3 = search(Q, conn=conn); made.append(s3["search_id"])  # run=None 검색 기록은 cleanup 의 run 조건에 안 걸려서 따로 지운다
        assert write_back(conn, s3["search_id"], [used]) == {"added": 1, "merged": 0}
        assert sees({}), "운영 write-back 이 운영에서 안 보임"
        assert not sees({"run": "check-B"}), "운영 write-back 이 실험 조건에 보임"

        # 같은 질의를 다시 write-back: 새 행 없이 dup_count 만 오른다
        s2 = search(Q, cfg={"run": "check-D"}, conn=conn)
        assert write_back(conn, s2["search_id"], [used]) == {"added": 0, "merged": 1}
        n, dup = conn.execute("SELECT count(*), max(dup_count) FROM questions WHERE run='check-D'").fetchone()
        assert (n, dup) == (1, 1), (n, dup)
        # C5 선별: 통과율만큼 청크를 고르고, 100% 는 B 와 같고, 무작위는 seed 마다 다르다
        def picked(score, rate, seed=0):
            return {r[0] for r in conn.execute(SELECTED_CHUNKS, {"select": score, "pass_rate": rate, "seed": seed})}
        n_chunks = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        for score in ("length", "novelty", "random"):
            assert len(picked(score, 0.5)) == -(-n_chunks // 2), score
            assert len(picked(score, 1.0)) == n_chunks
        assert picked("random", 0.5, 1) != picked("random", 0.5, 2)
        assert picked("length", 0.25) <= picked("length", 0.5)
        assert question_leg(conn, qv, DEFAULTS | s_select("novelty", 1.0)) == question_leg(conn, qv, DEFAULTS | CONDITIONS["B"])
        assert len(question_leg(conn, qv, DEFAULTS | s_select("novelty", 0.25))) > 0
        print("check ok")
    finally:
        cleanup(conn)
        conn.execute("DELETE FROM questions WHERE run IS NULL AND provenance = 'user_feedback' AND text = %s "
                     "AND created_at >= %s", (Q, t0))
        conn.execute("DELETE FROM searches WHERE id = ANY(%s::uuid[])", (made,))


if __name__ == "__main__":
    main()
