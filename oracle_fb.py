"""피드백 오라클 실험. 설계는 eval/oracle/PLAN.md (실행 전에 고정).

QI_DSN=postgresql://qi:qi@127.0.0.1:5435/qi_company uv run python oracle_fb.py [--budget 80]
"""
import argparse, json, os, random, statistics, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import common, generate, search
import eval as ev

assert os.environ.get("QI_DSN", "").endswith("/qi_company"), "QI_DSN 을 qi_company 로 명시한다"
OUT = ev.OUT / "oracle"
CFG = {"F": search.CONDITIONS["F"] | {"w_q": 0.25, "floor_q": 0.5}, "PROD": search.CONDITIONS["F"] | search.PROD}
RUN_AFTER, RUN_BASE = "eval-F@oracle", "eval-F@oracle-base"
N_CONTROL = 50


def top_docs(conn, text, cfg, run):
    ranked, _, _ = search.rank(conn, text, cfg | {"run": run})
    return ranked


def pos(docs, d):
    return docs.index(d) + 1 if d in docs else 99


def boot(diffs, n=2000, seed=0):
    rng = np.random.default_rng(seed)
    a = np.array(diffs, float)
    m = [a[rng.integers(0, len(a), len(a))].mean() for _ in range(n)]
    return float(a.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=ev.spent() + 15)
    a = ap.parse_args()
    conn = common.connect()
    for run in (RUN_AFTER, RUN_BASE):
        n = conn.execute("SELECT (SELECT count(*) FROM questions WHERE run=%s) + (SELECT count(*) FROM searches WHERE run=%s)", (run, run)).fetchone()[0]
        assert n == 0, f"{run} 에 이미 행이 있다. 이전 실행 잔여면 이 run 만 지우고 다시"
    log = ev.read_jsonl(ev.OUT / "log.jsonl")
    labels = {x["qid"]: x["labels"] for x in ev.read_jsonl(ev.OUT / "labels.jsonl")}
    rel = {q: [int(d) for d, g in l.items() if g == 2] for q, l in labels.items()}
    cards = {p["uid"]: p["card"] for p in ev.read_jsonl(ev.OUT / "personas.jsonl")}

    # 1. 피드백 없는 순위로 처리군·대조군 고르기
    base_orig = {r["id"]: [d for d, *_ in top_docs(conn, r["text"], CFG["F"], RUN_BASE)[:20]] for r in log}
    treat, control_pool = [], []
    for r in log:
        R = rel.get(r["id"]) or []
        if not R:
            continue
        ranks = sorted(pos(base_orig[r["id"]], d) for d in R)
        if ranks[0] > 5 and ranks[0] <= 20:
            target = base_orig[r["id"]][ranks[0] - 1]
            treat.append(r | {"target": target, "base_rank": ranks[0]})
        elif ranks[0] <= 5:
            control_pool.append(r | {"target": base_orig[r["id"]][ranks[0] - 1], "base_rank": ranks[0]})
    control = random.Random(0).sample(control_pool, min(N_CONTROL, len(control_pool)))
    print(f"처리군 {len(treat)} (test {sum(r['split'] == 'test' for r in treat)}), 대조군 {len(control)}")

    # 2. 바꿔 쓴 질의 (캐시)
    para_p = OUT / "paraphrases.jsonl"
    para = {x["id"]: x for x in ev.read_jsonl(para_p)}
    todo = [r for r in treat + control if r["id"] not in para]

    def one(r):
        cands = generate.parse(ev.llm(ev.HAIKU, ev.REASK.format(card=cards[r["uid"]], q=r["text"]), "oracle-reask", a.budget), 3)
        ov = ev.vec(conn, r["text"])
        for c in cands:
            cv = ev.vec(conn, c)
            sim = float(ov @ cv)
            gen = conn.execute("SELECT max(1 - (embedding <=> %s::vector)) FROM questions WHERE provenance='generated'",
                               (cv.tolist(),)).fetchone()[0]
            if ev.PROBE_SIM[0] <= sim < ev.PROBE_SIM[1] and gen < ev.DUP_SIM:
                return {"id": r["id"], "text": c, "orig_sim": round(sim, 4)}
        return {"id": r["id"], "text": None}

    with ThreadPoolExecutor(ev.WORKERS) as pool:
        for x in pool.map(one, todo):
            para[x["id"]] = x
    ev.write_jsonl(para_p, list(para.values()))

    # 3. 바꿔 쓴 질의 순위: 전(write-back 없음)
    def ranks_for(rows, cfg_name, run):
        return {r["id"]: [d for d, *_ in top_docs(conn, para[r["id"]]["text"], CFG[cfg_name], run)[:20]]
                for r in rows if para[r["id"]]["text"]}
    before = {k: ranks_for(rows, c, RUN_BASE) for k, rows, c in (("treat", treat, "F"), ("control", control, "F"), ("treat_prod", treat, "PROD"))}

    # 4. 처리군 원 질의를 대상 문서에 write-back (오라클 좋아요)
    wb = {}
    for r in treat:
        ranked = top_docs(conn, r["text"], CFG["F"], RUN_AFTER)[:20]
        sid = search.record(conn, r["text"], RUN_AFTER, [{"document_id": d, "chunk_id": c} for d, c, *_ in ranked])
        wb[r["id"]] = search.write_back(conn, sid, [r["target"]])
    print("write-back:", sum(x["added"] for x in wb.values()), "추가,", sum(x["merged"] for x in wb.values()), "병합")

    # 5. 후
    after = {k: ranks_for(rows, c, RUN_AFTER) for k, rows, c in (("treat", treat, "F"), ("control", control, "F"), ("treat_prod", treat, "PROD"))}
    others = [r for r in log if r["id"] not in {t["id"] for t in treat} and rel.get(r["id"])]
    harm = {}
    for run in (RUN_BASE, RUN_AFTER):
        harm[run] = {r["id"]: [d for d, *_ in top_docs(conn, r["text"], CFG["F"], run)[:5]] for r in others}

    # 6. 지표
    rows_out, res = [], {}
    tgt = {r["id"]: r for r in treat + control}
    for k in before:
        ids = [i for i in before[k] if i in after[k]]
        for split in ("all", "test"):
            sel = [i for i in ids if split == "all" or tgt[i]["split"] == "test"]
            if not sel:
                continue
            hb = [pos(before[k][i], tgt[i]["target"]) <= 5 for i in sel]
            ha = [pos(after[k][i], tgt[i]["target"]) <= 5 for i in sel]
            mb = [1 / pos(before[k][i], tgt[i]["target"]) if pos(before[k][i], tgt[i]["target"]) <= 20 else 0 for i in sel]
            ma = [1 / pos(after[k][i], tgt[i]["target"]) if pos(after[k][i], tgt[i]["target"]) <= 20 else 0 for i in sel]
            d, lo, hi = boot([int(y) - int(x) for x, y in zip(hb, ha)])
            res[f"{k}/{split}"] = {"n": len(sel), "top5_before": sum(hb), "top5_after": sum(ha), "diff": round(d, 3),
                                    "ci": [round(lo, 3), round(hi, 3)], "mrr_before": round(sum(mb) / len(sel), 3),
                                    "mrr_after": round(sum(ma) / len(sel), 3)}
        rows_out += [{"set": k, "id": i, "split": tgt[i]["split"], "orig": tgt[i]["text"], "para": para[i]["text"],
                      "target": tgt[i]["target"], "orig_base_rank": tgt[i]["base_rank"],
                      "before": pos(before[k][i], tgt[i]["target"]), "after": pos(after[k][i], tgt[i]["target"])} for i in ids]
    rb = [len(set(harm[RUN_BASE][q]) & set(rel[q])) / len(rel[q]) for q in harm[RUN_BASE]]
    ra = [len(set(harm[RUN_AFTER][q]) & set(rel[q])) / len(rel[q]) for q in harm[RUN_BASE]]
    d, lo, hi = boot([y - x for x, y in zip(rb, ra)])
    res["harm_other_orig_R@5"] = {"n": len(rb), "before": round(statistics.mean(rb), 4), "after": round(statistics.mean(ra), 4),
                                  "diff": round(d, 4), "ci": [round(lo, 4), round(hi, 4)]}
    res["skipped_no_paraphrase"] = sum(1 for r in treat + control if not para[r["id"]]["text"])
    ev.write_jsonl(OUT / "rows.jsonl", rows_out)
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps(res, ensure_ascii=False, indent=1))

    # 7. 정리: 이 실험 run 의 행만 지운다
    for run in (RUN_AFTER, RUN_BASE):
        conn.execute("DELETE FROM questions WHERE run=%s", (run,))
        conn.execute("DELETE FROM searches WHERE run=%s", (run,))
    print(f"정리 끝, 누적 ${ev.spent():.2f}")


if __name__ == "__main__":
    main()
