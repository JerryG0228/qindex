"""사람 라벨 화면: eval/human/tasks.jsonl 을 한 건씩 보여 주고 0/1/2 판정을 eval/human/labels.jsonl 에 바로 붙인다.

uv run python label.py   →  http://127.0.0.1:8790
키: ← 관련 있음(2) · ↓ 주제만(1) · → 무관(0), 숫자 2/1/0 도 됨. 판정하면 다음으로. ↑ 이전, s 건너뜀. 끊겨도 다시 띄우면 첫 미판정부터. 같은 쌍을 다시 판정하면 마지막 것이 이긴다.
회사 데이터라 127.0.0.1 에만 연다. Sonnet 점수와 조건은 보여 주지 않는다(블라인드).
"""
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DIR = Path(__file__).parent / "eval" / "human"
TASKS = [json.loads(l) for l in (DIR / "tasks.jsonl").read_text().splitlines()]
KEYS = {t["key"] for t in TASKS}
LABELS = DIR / "labels.jsonl"
PORT = 8790


def labels() -> dict[str, int]:
    return {x["key"]: x["grade"] for x in map(json.loads, LABELS.read_text().splitlines())} if LABELS.exists() else {}


PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>사람 라벨</title>
<style>
:root{--bg:#f4f5f7;--card:#fff;--fg:#1c2127;--muted:#6a737d;--line:#dde1e6;--q:#eef4ff;--qline:#3b6fd8;
--g2:#1f8a4c;--g1:#b7791f;--g0:#6b7280;--ok:#1f8a4c}
@media (prefers-color-scheme:dark){:root{--bg:#14171b;--card:#1d2127;--fg:#e6e9ed;--muted:#9aa3ad;--line:#2e343c;--q:#1b2536;--qline:#6f9cf0;
--g2:#3fbf75;--g1:#e0a43c;--g0:#9aa3ad;--ok:#3fbf75}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.75 -apple-system,"Apple SD Gothic Neo","Pretendard",sans-serif;word-break:keep-all}
main{max-width:860px;margin:0 auto;padding:20px 16px 150px}
.top{display:flex;align-items:center;gap:14px;font-size:14px;color:var(--muted)}
.track{flex:1;height:8px;background:var(--line);border-radius:4px;overflow:hidden}
.fill{height:100%;background:var(--ok);width:0;transition:width .2s}
.q{margin-top:18px;background:var(--q);border-left:5px solid var(--qline);border-radius:8px;padding:16px 20px}
.lab{font-size:13px;font-weight:600;letter-spacing:.04em;color:var(--muted)}
.qt{font-size:23px;font-weight:700;line-height:1.5;margin:4px 0 6px}
.chips{display:flex;gap:8px;flex-wrap:wrap;font-size:14px}
.chip{background:var(--card);border:1px solid var(--line);border-radius:999px;padding:2px 12px}
.doc{margin-top:16px;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:18px 22px}
.dt{font-size:18px;font-weight:700;margin:4px 0 12px;overflow-wrap:anywhere}
.body{white-space:pre-wrap;overflow-wrap:anywhere;max-width:70ch}
.keys{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--line);padding:12px 16px}
.row{max-width:860px;margin:0 auto;display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
button{font:inherit;cursor:pointer;border-radius:10px;padding:10px 8px;border:2px solid var(--line);background:var(--card);color:var(--fg);display:grid;gap:2px;text-align:center}
button b{font-size:18px}
button small{font-size:13px;color:var(--muted)}
button[data-g="2"] b{color:var(--g2)}button[data-g="1"] b{color:var(--g1)}button[data-g="0"] b{color:var(--g0)}
button.on[data-g="2"]{border-color:var(--g2);background:color-mix(in srgb,var(--g2) 14%,var(--card))}
button.on[data-g="1"]{border-color:var(--g1);background:color-mix(in srgb,var(--g1) 14%,var(--card))}
button.on[data-g="0"]{border-color:var(--g0);background:color-mix(in srgb,var(--g0) 14%,var(--card))}
.nav{max-width:860px;margin:8px auto 0;font-size:13px;color:var(--muted);text-align:center}
.flash{position:fixed;top:14px;left:50%;transform:translateX(-50%);background:var(--ok);color:#fff;padding:4px 14px;border-radius:999px;font-size:14px;opacity:0;transition:opacity .25s}
.flash.show{opacity:1}
</style></head><body>
<div class="flash" id="flash">저장됨</div>
<main>
  <div class="top"><span id="pos"></span><div class="track"><div class="fill" id="fill"></div></div><span id="done"></span></div>
  <section class="q">
    <div class="lab">질문</div>
    <div class="qt" id="q"></div>
    <div class="chips"><span class="chip" id="when"></span></div>
  </section>
  <section class="doc">
    <div class="lab">후보 문서</div>
    <div class="dt" id="title"></div>
    <div class="chips"><span class="chip" id="date"></span></div>
    <div class="body" id="text" style="margin-top:12px"></div>
  </section>
</main>
<div class="keys">
  <div class="row">
    <button data-g="2"><b>← 관련 있음</b><small>답에 필요한 정보가 있다 (2)</small></button>
    <button data-g="1"><b>↓ 주제만</b><small>주제는 맞지만 답은 없다 (1)</small></button>
    <button data-g="0"><b>→ 무관</b><small>질문과 관계없다 (0)</small></button>
  </div>
  <div class="nav">↑ 이전 · s 건너뜀 · 숫자 2/1/0 도 됨 · 판정하면 바로 저장되고 다음으로</div>
</div>
<script>
let cur;
const $ = id => document.getElementById(id);
async function load(i) {
  cur = await (await fetch('/task/' + i)).json();
  $('pos').textContent = (cur.i + 1) + ' / ' + cur.n;
  $('done').textContent = '판정 ' + cur.done + (cur.done === cur.n ? ' · 전부 완료' : '');
  $('fill').style.width = (100 * cur.done / cur.n) + '%';
  $('q').textContent = cur.q;
  $('when').textContent = '질문 시점 ' + cur.when;
  $('title').textContent = cur.title;
  $('date').textContent = '문서 작성 ' + cur.date;
  $('text').textContent = cur.text;
  document.querySelectorAll('button').forEach(b => b.classList.toggle('on', +b.dataset.g === cur.grade));
  scrollTo(0, 0);
}
async function label(g) {
  const r = await fetch('/label', {method: 'POST', body: JSON.stringify({key: cur.key, grade: g})});
  if (!r.ok) { alert('저장 실패: ' + r.status); return; }
  $('flash').classList.add('show'); setTimeout(() => $('flash').classList.remove('show'), 500);
  load(Math.min(cur.i + 1, cur.n - 1));
}
document.querySelectorAll('button').forEach(b => b.onclick = () => label(+b.dataset.g));
const KEY = {ArrowLeft: 2, ArrowDown: 1, ArrowRight: 0, '2': 2, '1': 1, '0': 0};
addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
  if (e.key in KEY) { e.preventDefault(); label(KEY[e.key]); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); load(Math.max(cur.i - 1, 0)); }
  else if (e.key === 's') load(Math.min(cur.i + 1, cur.n - 1));
});
load(-1);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def reply(self, body: str, ctype: str = "application/json", code: int = 200):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/":
            return self.reply(PAGE, "text/html; charset=utf-8")
        if not self.path.startswith("/task/"):
            return self.reply("{}", code=404)
        lab = labels()
        i = int(self.path[6:])
        if i < 0:  # 첫 미판정. 다 했으면 마지막
            i = next((j for j, t in enumerate(TASKS) if t["key"] not in lab), len(TASKS) - 1)
        t = TASKS[i]
        self.reply(json.dumps({"i": i, "n": len(TASKS), "done": sum(k in lab for k in KEYS), "grade": lab.get(t["key"]),
                               **{k: t[k] for k in ("key", "q", "when", "title", "date", "text")}}, ensure_ascii=False))

    def do_POST(self):
        try:
            x = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/label" and x["key"] in KEYS and x["grade"] in (0, 1, 2)
        except Exception:
            return self.reply("{}", code=400)
        with LABELS.open("a") as f:
            f.write(json.dumps({"key": x["key"], "grade": x["grade"], "at": datetime.now(timezone.utc).isoformat()}) + "\n")
        self.reply("{}")

    def log_message(self, *args):  # 요청마다 찍히는 접근 로그는 끈다
        pass


if __name__ == "__main__":
    print(f"표본 {len(TASKS)}쌍, 판정 {sum(k in labels() for k in KEYS)}개 → http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
