"""회사 Slack·Tiro 스냅샷: 헤드리스 `claude -p`(Haiku, Slack·Tiro MCP 만, 훅 없음)로 원본을 snapshot/raw 에 얼린다.

LLM 은 인자를 고르지 않는다. 호출마다 스크립트가 인자를 정하고, 돌아온 tool_use 입력이 요청과 다르면 버린다.
cursor 와 스레드·노트 목록도 스크립트가 원본에서 뽑는다(큰 결과는 Claude Code 가 디스크에 저장하고 미리보기만 넘기므로 LLM 은 cursor 를 못 본다).
Slack 은 oldest·latest, Tiro 는 createdAtTo 를 FREEZE 로 고정해 언제 돌려도 같은 창을 받는다. 다시 돌리면 받은 호출(인자 해시)은 건너뛴다.

uv run python export.py --dry-run               # 다음 호출 수와 채널·워크스페이스별 현황만
uv run python export.py --channel C0AMCDC2AVD   # 한 Slack 채널만(파일럿)
uv run python export.py --only tiro --max-calls 4
uv run python export.py --budget 35             # 전체. 누적 구독 사용량(total_cost_usd 합)이 넘으면 멈춘다
"""
import argparse, hashlib, html, json, os, re, shutil, subprocess, sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent / "snapshot"
RAW, LOG = ROOT / "raw", ROOT / "export.log"

FREEZE = datetime(2026, 10, 17, tzinfo=timezone.utc)
OLDEST = f"{int((FREEZE - timedelta(days=90)).timestamp())}.000000"
LATEST = f"{int(FREEZE.timestamp())}.000000"

CHANNELS = {  # 26개. noti·알림·봇·재무·인증·점심 채널은 처음부터 뺐다
    "C0AMCDC2AVD": "jocodingax-전체", "C0ANT37LXMZ": "random-잡담방", "C0APYU189V4": "dev-ax-hub",
    "C0AQMGPPW9L": "pj-내부-ax인재전쟁", "C0ASDN1CAC8": "issue-ax-hub", "C0AU1FT670F": "edu-내부-농협",
    "C0B4TL4R50Q": "pj-내부-ax역량평가", "C0B5HHFTKG8": "dev-ax-edu", "C0B7BEXFLN5": "edu-내부-아머스포츠",
    "C0B8520LWPP": "edu-내부-아이랩미디어", "C0BA2B6HATZ": "edu-내부-ax아카데미", "C0BCWNZGNP3": "pj-내부-사우스케이프-자동화",
    "C0BHPG3TP6U": "edu-내부-jb금융지주", "C0BJHKDNE1F": "rand-교육운영팀", "C0BP4NL7UE9": "pj-내부-카페인중독",
    "C0BR1TTMJTV": "edu-내부-디상연", "C0BRBBAEYSH": "dev-ax-lms", "C0BRKJNA1QB": "daily-교육운영팀",
    "C0C3ZUNCGDN": "tf-서울대-캡스톤행사", "C0C54V1N0B0": "dev-ax인재전쟁-온라인", "C0C8FMM1Q72": "tf-쇼츠젠-웹드라마",
    # 외부·고객·비공개(2026-10-17 사용자가 넣기로 함). 아이랩미디어·아머스포츠-ai-응용-과정은 비공개 채널
    "C0BCSD4QHS6": "pj-외부-사우스케이프-자동화", "C0BJ93HBM96": "edu-외부-아머스포츠",
    "C0BMSF7259B": "edu-외부-아이랩미디어", "C0BP1BNG1KQ": "edu-아머스포츠-ai-응용-과정",
    "C0CAM4GCTRN": "edu-외부-프라이머-모창-강의",
}
WORKSPACES = {"KGgjSamhkgRZz": "조코딩AX세일즈팀", "4NFFxykxkejWL": "개인"}  # Tiro. list_workspaces 로 확인한 전부
FREEZE_ISO = FREEZE.isoformat().replace("+00:00", "Z")

TOOLS = {"read_channel": "mcp__plugin_slack_slack__slack_read_channel",
         "read_thread": "mcp__plugin_slack_slack__slack_read_thread",
         "list_notes": "mcp__tiro-mcp__list_notes", "get_note": "mcp__tiro-mcp__get_note"}
SHORT = {v: k for k, v in TOOLS.items()}
CHECK = {  # 도구별 "제대로 받았다" 조건. 요청한 include 가 빠진 get_note 는 받은 것으로 치지 않는다
    "read_channel": lambda r, a: "messages" in r, "read_thread": lambda r, a: "messages" in r,
    "list_notes": lambda r, a: "notes" in r,
    "get_note": lambda r, a: r.get("noteGuid") == a["noteGuid"] and all(x in r for x in a["include"])}
CMD = ["claude", "-p", "--model", "claude-haiku-4-5", "--output-format", "stream-json", "--verbose", "--tools", "",
       "--allowedTools", ",".join(TOOLS.values()), "--disable-slash-commands",
       "--setting-sources", "user",
       "--settings", json.dumps({"disableAllHooks": True, "allowedMcpServers": [
           {"serverUrl": "https://mcp.slack.com/*"}, {"serverUrl": "https://mcp.tiro.ooo/*"}]}),
       "--system-prompt", "You run a data export. Make exactly the listed tool calls with exactly the given arguments. "
                          "Do not add, skip, or change any call. After all calls return, reply only: DONE"]
ENV = {"ENABLE_CLAUDEAI_MCP_SERVERS": "false", "MAX_MCP_OUTPUT_TOKENS": "200000"}  # 세션마다 os.environ 에 얹는다
BATCH, WORKERS, MAX_FAILS = 10, 3, 3


def key(tool: str, args: dict) -> str:
    return hashlib.sha1(f"{tool} {json.dumps(args, sort_keys=True)}".encode()).hexdigest()[:16]


def canon(x):
    """대조용 정규화: Haiku 가 숫자를 문자열로 주거나 목록 순서를 바꿔도 같은 호출로 본다. 저장은 요청한 인자 그대로."""
    if isinstance(x, dict):
        return {k: canon(v) for k, v in x.items()}
    if isinstance(x, list):
        return sorted((canon(v) for v in x), key=json.dumps)
    return int(x) if isinstance(x, str) and x.isdigit() else x


def load(raw: Path = RAW) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text()) for p in raw.glob("*.json")}


def cursor(result: dict) -> str | None:
    if "notes" in result:  # Tiro list_notes
        return result.get("nextCursor") or None
    m = re.search(r"cursor: `([^`]+)`", result.get("pagination_info") or "")
    return m.group(1) if m else None


def with_cursor(args: dict, c: str) -> dict:
    if "pagination" in args:  # Tiro 는 pagination 안에 cursor
        return {**args, "pagination": {**args["pagination"], "cursor": c}}
    return {**args, "cursor": c}


def blocks(text: str) -> list[str]:
    return text.split("=== Message from ")[1:]


def threads(text: str) -> list[tuple[str, int]]:
    """채널 페이지에서 (부모 ts, 답글 수)."""
    out = []
    for b in blocks(text):
        ts, n = re.search(r"Message TS: (\d+\.\d+)", b), re.findall(r"^Thread: (\d+) repl", b, re.M)
        if ts and n:
            out.append((ts.group(1), int(n[-1])))
    return out


def walk(done, tool, args) -> tuple[list[dict], dict | None]:
    """cursor 사슬을 따라가며 (받은 기록들, 아직 안 받은 첫 인자)."""
    recs = []
    while (rec := done.get(key(tool, args))) is not None:
        recs.append(rec)
        if not (c := cursor(rec["result"])):
            return recs, None
        args = with_cursor(args, c)
    return recs, args


def page_args(ch, oldest=OLDEST, latest=LATEST):
    return {"channel_id": ch, "limit": 100, "oldest": oldest, "latest": latest}


def thread_args(ch, ts):
    # latest 를 걸지 않는다: 답글 수 대조를 위해 전부 받고, FREEZE 이후 답글은 문서로 만들 때 거른다
    return {"channel_id": ch, "message_ts": ts, "limit": 1000}


def notes_args(w):
    return {"workspaceGuid": w, "pagination": {"size": 100}, "filter": {"createdAtTo": FREEZE_ISO}, "include": ["folders"]}


def note_args(g):
    # transcript 는 문서 본문에 쓰지 않지만 페르소나용으로 원본에 남긴다
    return {"noteGuid": g, "include": ["documents", "summary", "transcript"]}


def listed_notes(recs) -> dict[str, dict]:
    """list_notes 페이지들 → {noteGuid: 메타}. 응답에 content·notes 가 같은 목록으로 두 번 온다."""
    return {n["noteGuid"]: n for r in recs for n in (r["result"].get("notes") or []) + (r["result"].get("content") or [])}


def plan(done, channels, workspaces) -> list[tuple[str, dict]]:
    pages, thr = [], []
    for w in workspaces:
        recs, nxt = walk(done, "list_notes", notes_args(w))
        if nxt:
            pages.append(("list_notes", nxt))
        thr += [("get_note", note_args(g)) for g in listed_notes(recs) if key("get_note", note_args(g)) not in done]
    for ch in channels:
        recs, nxt = walk(done, "read_channel", page_args(ch))
        if nxt:
            pages.append(("read_channel", nxt))
        for rec in recs:
            for ts, _ in threads(rec["result"]["messages"]):
                if (t := walk(done, "read_thread", thread_args(ch, ts))[1]):
                    thr.append(("read_thread", t))
    return pages + thr  # 목록 페이지 먼저: 페이지 사슬이 라운드마다 한 칸씩만 나아가므로


def tool_text(content) -> str:
    """tool_result 내용 → 원본 텍스트. 큰 결과는 <persisted-output> 미리보기라 저장된 파일을 읽는다."""
    s = content if isinstance(content, str) else "".join(x.get("text", "") for x in content if isinstance(x, dict))
    if s.startswith("<persisted-output>"):
        path = Path(re.search(r"saved to: (\S+)", s).group(1))
        raw = json.loads(path.read_text())
        s = raw if isinstance(raw, str) else "".join(x.get("text", "") for x in raw) if isinstance(raw, list) else json.dumps(raw)
        path.unlink()  # 회사 데이터 사본을 ~/.claude 에 남기지 않는다. 원본은 RAW 에 저장한다
    return s


def session(calls: list[tuple[str, dict]], raw: Path = RAW, log: Path | None = LOG, cmd: list[str] = CMD,
            env_add: dict = ENV) -> tuple[list[str], list[tuple[str, str]], float]:
    """호출 묶음 하나를 새 claude -p 세션으로. (받은 키, (실패 키, 이유), 비용). QI_CLAUDE 로 claude 명령을 바꾼다(시험용 가짜).
    cmd·env_add: 다른 MCP 를 쓰는 세션(Google Drive 는 claude.ai 커넥터라 켜야 한다)."""
    want = {key(t, a): (t, a) for t, a in calls}
    match = {key(t, canon(a)): key(t, a) for t, a in calls}
    prompt = ("Make these tool calls in order, with the arguments exactly as given:\n"
              + "\n".join(f"{i + 1}. {TOOLS[t]} {json.dumps(a, ensure_ascii=False)}" for i, (t, a) in enumerate(calls))
              + "\nAfter all calls return, reply only: DONE")
    try:
        # ANTHROPIC_API_KEY 가 있으면 claude -p 가 구독 대신 API 과금으로 바뀐다
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"} | env_add
        out = subprocess.run([os.environ.get("QI_CLAUDE") or cmd[0], *cmd[1:]], input=prompt, capture_output=True, text=True,
                             env=env, cwd="/tmp", timeout=1200).stdout
    except subprocess.TimeoutExpired:
        return [], [(k, "session timeout") for k in want], 0.0  # ponytail: 타임아웃 세션 비용은 못 세서 예산에서 빠진다
    uses, cost, got, bad, sids = {}, 0.0, [], [], set()
    try:
        _parse(out, want, match, raw, uses, got, bad, sids)
        cost = next((json.loads(l).get("total_cost_usd") or 0.0 for l in out.splitlines()
                     if l.startswith("{") and json.loads(l).get("type") == "result"), 0.0)
    finally:
        _forget(sids)
    bad += [(k, "not called") for k in want if k not in got and k not in dict(bad)]
    if log:
        with log.open("a") as f:
            f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "asked": len(want), "got": len(got),
                                "cost": cost, "fails": bad[:5]}, ensure_ascii=False) + "\n")
    return got, bad, cost


def _forget(sids):
    """세션 기록과 큰 결과 파일을 지운다. --no-session-persistence 를 쓰면 claude 가 끝날 때 큰 도구 결과 파일
    (<persisted-output> 가 가리키는 파일)까지 지워 읽을 수 없게 된다(2026-11-20 실측). 그래서 기록은 남기게 두고 여기서 지운다."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    for sid in sids:
        for f in base.glob(f"*/{sid}.jsonl"):
            f.unlink(missing_ok=True)
        for d in base.glob(f"*/{sid}"):
            shutil.rmtree(d, ignore_errors=True)


def _parse(out, want, match, raw, uses, got, bad, sids):
    for line in out.splitlines():
        d = json.loads(line)
        if d.get("session_id"):
            sids.add(d["session_id"])
        if d.get("type") == "assistant":
            for b in d["message"]["content"]:
                if b["type"] == "tool_use":
                    uses[b["id"]] = (SHORT.get(b["name"], b["name"]), b["input"])
        elif d.get("type") == "user":
            for b in d["message"]["content"]:
                if not (isinstance(b, dict) and b.get("type") == "tool_result" and b["tool_use_id"] in uses):
                    continue
                t, a = uses[b["tool_use_id"]]
                k = match.get(key(t, canon(a)))
                if k is None:  # LLM 이 인자를 바꿨다 → 버린다
                    bad.append((key(t, a), f"unrequested call {(t, a)}"[:200])); continue
                t, a = want[k]
                try:
                    text = tool_text(b["content"])
                    result = json.loads(text)  # MCP 출력 상한에 잘리면 JSON 이 깨져 여기서 걸린다
                    assert not b.get("is_error") and isinstance(result, dict) and CHECK[t](result, a), text[:200]
                except Exception as e:
                    bad.append((k, f"{type(e).__name__}: {e}"[:200])); continue
                (raw / f"{k}.json").write_text(json.dumps(
                    {"tool": t, "args": a, "fetched_at": datetime.now(timezone.utc).isoformat(), "result": result},
                    ensure_ascii=False))
                got.append(k)


def spent() -> float:
    return sum(json.loads(l)["cost"] for l in LOG.read_text().splitlines()) if LOG.exists() else 0.0


def report(done, channels, workspaces):
    for w in workspaces:
        recs, nxt = walk(done, "list_notes", notes_args(w))
        notes = listed_notes(recs)
        got = sum(key("get_note", note_args(g)) in done for g in notes)
        print(f"tiro {workspaces[w]}: pages {len(recs)} complete {not nxt and bool(recs)} notes {len(notes)} got {got}")
    print(f"{'channel':32} pages msgs  newest(KST)        complete threads got  reply≠")
    kst = timezone(timedelta(hours=9))
    for ch in channels:
        recs, nxt = walk(done, "read_channel", page_args(ch))
        ts = [float(t) for r in recs for t in re.findall(r"Message TS: (\d+\.\d+)", r["result"]["messages"])]
        thr = [(t, n) for r in recs for t, n in threads(r["result"]["messages"])]
        got = mism = 0
        for t, n in thr:
            trecs, tnxt = walk(done, "read_thread", thread_args(ch, t))
            if trecs and not tnxt:
                got += 1
                mism += sum(len(re.findall(r"^--- Reply \d+ of", r["result"]["messages"], re.M)) for r in trecs) < n
        newest = datetime.fromtimestamp(max(ts), kst).strftime("%m-%d %H:%M") if ts else "-"
        print(f"{channels[ch][:30]:32} {len(recs):5} {len(ts):5} {newest:18} {str(not nxt and bool(recs)):8} "
              f"{len(thr):7} {got:4} {mism:6}")
    print(f"누적 사용량 ${spent():.2f}")


# --- 원본 → 문서. 스레드 1개 = 문서 1개(부모+답글), 스레드 아닌 메시지는 채널·날짜(KST)마다 1개 ---

SECRETS = [re.compile(p) for p in (
    r"xox[abposr]-[A-Za-z0-9-]{10,}", r"\bsk-[A-Za-z0-9_-]{20,}", r"\bAKIA[0-9A-Z]{16}\b", r"\bAIza[0-9A-Za-z_-]{35}\b",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}", r"\bgithub_pat_[A-Za-z0-9_]{20,}", r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}",
    r"(?i)\bbearer\s+[\w.~+/-]{20,}=*", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")]
PHONE = re.compile(r"\b01[016789][-. ]?\d{3,4}[-. ]?\d{4}\b")
SECRET_KV = re.compile(  # `_` 앞도 잡는다: AX_API_KEY=… 같은 환경 변수 덤프
    r"(?i)((?:\b|_)(?:password|passwd|pwd|pw|비밀번호|비번|api[_-]?key|secret(?:[_-]?key)?|token))(\s*[:=]\s*)\S+")
DSN_CRED = re.compile(r"(://)[^/\s:@]+:[^/\s@]+@")


def scrub(text: str) -> tuple[str, int]:
    """LLM·Voyage 로 보내기 전에 키·토큰·비밀번호처럼 보이는 문자열을 가린다. (가린 텍스트, 가린 수)"""
    n = 0
    for p in SECRETS:
        text, k = p.subn("[REDACTED]", text); n += k
    text, k = SECRET_KV.subn(lambda m: f"{m[1]}{m[2]}[REDACTED]", text); n += k
    text, k = DSN_CRED.subn(r"\1[REDACTED]@", text); n += k
    text, k = PHONE.subn("[PHONE]", text)
    return text, n + k


META = ("Thread: ", "Reactions: ", "Files: ")


def message(head: str, rest: str) -> dict:
    """한 메시지. head 는 '이름 <메일> (U…)' 꼴, rest 는 본문 + 끝의 Thread/Reactions/Files 줄."""
    m = re.match(r"(.*?) ?(?:<([^>]*)>)? ?(?:\((\w+)(?:, external: [^)]*)?\))?$", head.strip())  # Slack Connect 외부인
    lines = rest.strip("\n").split("\n")
    meta = []
    while lines and (not lines[-1].strip() or lines[-1].startswith(META)):
        meta.append(lines.pop())
    reactions = sum(int(x) for l in meta if l.startswith("Reactions: ") for x in re.findall(r"\((\d+)\)", l))
    files = [re.sub(r" \(ID: .*", "", f) for l in meta if l.startswith("Files: ") for f in re.split(r"\), ", l[7:])]
    return {"name": m[1] or m[3], "uid": m[3], "email": m[2], "text": "\n".join(lines).strip(), "reactions": reactions, "files": files}


def channel_messages(text: str) -> list[dict]:
    out = []
    for b in blocks(text):
        m = re.match(r"(.*?) at [\d-]+ [\d:]+ KST === ?\nMessage TS: (\d+\.\d+)\n?(.*)", b, re.S)
        if m:
            out.append(message(m[1], m[3]) | {"ts": m[2], "thread": bool(re.search(r"^Thread: \d+ repl", m[3], re.M))})
    return out


def thread_messages(text: str) -> list[dict]:
    parts = re.split(r"^(?:=== THREAD PARENT MESSAGE ===|--- Reply \d+ of \d+ ---)$", text, flags=re.M)[1:]
    out = []
    for p in parts:
        p = re.sub(r"^=== THREAD REPLIES \(\d+ total\) ===$", "", p, flags=re.M)
        m = re.match(r"\s*From: (.*)\nTime: .*\nMessage TS: (\d+\.\d+)\n?(.*)", p, re.S)
        if m:
            out.append(message(m[1], m[3]) | {"ts": m[2]})
    return out


def slack_text(text: str, names: dict[str, str]) -> str:
    text = re.sub(r"<@(\w+)>", lambda m: "@" + names.get(m[1], m[1]), text)
    text = re.sub(r"<!(channel|here|everyone)>", r"@\1", text)
    text = re.sub(r"<([^<>|]+)\|([^<>]+)>", r"\2", text).replace("<", "").replace(">", "")
    return html.unescape(text)


NOISE = {"U0BGBV3QC75", "U0C8QC1PRHC", "U0ARSAHP88Y"}  # 알림 폭주(Sentinel·Sentry·Riido): 사람이 답한 스레드만 남긴다
PII = {"B0BAMEEMT8C", "B0BGRT2K7M3", "B0BB08QBZ4G", "U0BM2GTSAU8"}  # 외부인 신청서·고객사 진단 응답·고객 채팅·Tally 폼 봇: 스레드째 뺀다


def documents(channels=CHANNELS):
    """snapshot/raw → ingest 가 받는 문서 dict. 비밀처럼 보이는 문자열은 여기서 가린다."""
    done = load()
    yield from slack_documents(*fetched(done, channels, page_args, thread_args), channels, float(LATEST))
    yield from tiro_documents(done)


def fetched(done, channels, pargs, targs):
    """받은 원본 → ({채널: 메시지}, {(채널, 부모 ts): 스레드 메시지}). pargs(ch)·targs(ch, ts) 는 받을 때 쓴 인자."""
    pages = {ch: list({m["ts"]: m for r in walk(done, "read_channel", pargs(ch))[0]  # 페이지 경계 메시지가 두 페이지에 겹친다
                       for m in channel_messages(r["result"]["messages"])}.values()) for ch in channels}
    thr = {(ch, m["ts"]): [x for r in walk(done, "read_thread", targs(ch, m["ts"]))[0]
                           for x in thread_messages(r["result"]["messages"])]
           for ch, ms in pages.items() for m in ms if m["thread"]}
    return pages, thr


def slack_documents(pages, thr, channels, latest: float):
    """스레드 1개 = 문서 1개(부모+답글), 스레드 아닌 메시지는 채널·날짜(KST)마다 1개. latest 뒤 답글은 뺀다.
    NOISE·PII 봇 필터와 scrub 을 여기서 건다. 스냅샷(documents)이 쓴다."""
    kst = timezone(timedelta(hours=9))
    names = {m["uid"]: m["name"] for ms in [*pages.values(), *thr.values()] for m in ms if m["uid"]}
    redacted, dropped = 0, Counter()

    def doc(ch, sid, title, ms, url):
        nonlocal redacted
        paras = [f"{m['name']}: {slack_text(m['text'], names)}" + (f"\n[파일] {', '.join(m['files'])}" if m["files"] else "")
                 for m in ms if m["text"] or m["files"]]
        body, n = scrub(f"#{channels[ch]} {title}\n\n" + "\n\n".join(paras))
        redacted += n
        t = [datetime.fromtimestamp(float(m["ts"]), timezone.utc) for m in ms]
        # 소스 = 채널: 운영 소스 상한이 Slack 전체에 걸리지 않게
        return dict(source=f"slack/{channels[ch]}", source_id=sid, url=url, title=f"#{channels[ch]} {title}", body=body,
                    author=ms[0]["name"], created_at=min(t), updated_at=max(t),
                    reactions=max(m["reactions"] for m in ms),
                    metadata={"channel_id": ch, "channel": channels[ch], "ts": ms[0]["ts"], "n_messages": len(ms),
                              "participants": sorted({m["uid"] for m in ms if m["uid"]})})

    for ch, ms in pages.items():
        days: dict[str, list] = {}
        for m in ms:
            if m["uid"] in PII:
                dropped["pii"] += 1; continue
            if m["thread"]:
                t = thr.get((ch, m["ts"])) or [m]  # 스레드를 못 받았으면 부모만이라도
                t = [x for x in t if float(x["ts"]) <= latest]  # 스냅샷: FREEZE 이후 답글은 뺀다
                if m["uid"] in NOISE and all(x["uid"] in NOISE for x in t[1:]):
                    dropped["noise"] += 1; continue
                head = scrub(slack_text(t[0]["text"], names))[0].split("\n", 1)[0][:60] or "(첨부)"
                yield doc(ch, f"{ch}:{m['ts']}", head, t, f"https://slack.com/archives/{ch}/p{m['ts'].replace('.', '')}")
            elif m["uid"] in NOISE:
                dropped["noise"] += 1
            elif m["text"] or m["files"]:
                days.setdefault(datetime.fromtimestamp(float(m["ts"]), kst).strftime("%Y-%m-%d"), []).append(m)
        for day, dm in days.items():
            dm.sort(key=lambda m: float(m["ts"]))  # 채널 페이지는 최신순
            yield doc(ch, f"{ch}:{day}", day, dm, f"https://slack.com/archives/{ch}/p{dm[0]['ts'].replace('.', '')}")
    print(f"slack: 가린 비밀·전화번호 후보 {redacted}개, 뺀 봇 메시지 {dict(dropped)}")


def tiro_documents(done, workspaces=WORKSPACES):
    """노트 1개 = 문서 1개: 요약 + 생성 문서. 둘 다 없으면 전사로 대신한다. 전사는 원본에만 두고 페르소나에 쓴다."""
    redacted, n_transcript = 0, 0
    for w, wname in workspaces.items():
        for g, meta in listed_notes(walk(done, "list_notes", notes_args(w))[0]).items():
            rec = done.get(key("get_note", note_args(g)))
            if rec and (d := tiro_document(rec["result"], meta, wname)):
                redacted += d.pop("redacted")
                n_transcript += d["metadata"]["body_from"] == "transcript"
                yield d
    print(f"tiro: 가린 비밀·전화번호 후보 {redacted}개, 요약 없어 전사로 대신한 노트 {n_transcript}개")


def tiro_document(r: dict, meta: dict, wname: str) -> dict | None:
    """get_note 결과 + list_notes 메타 → 문서 dict(가린 수 "redacted" 포함). 본문이 없으면 None.
    스냅샷(tiro_documents)이 쓴다."""
    kst = timezone(timedelta(hours=9))
    docs = [f"## {d.get('templateTitle') or ''}\n" + "\n".join((x.get("content") or "").strip() for x in d.get("sections") or [])
            for d in r.get("documents") or []]  # 생성 문서 = 템플릿 제목 + 섹션 본문(markdown)
    parts = [x for x in [((r.get("summary") or {}).get("content") or "").strip(), *docs] if x.strip()]
    from_transcript = not parts and bool((r.get("transcript") or "").strip())
    if from_transcript:
        parts = [r["transcript"].strip()]
    if not parts:
        return None
    people = [x.get("name") for x in r.get("participants") or [] if x.get("name")]
    created = datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00"))
    folders = sorted(f["name"] for f in meta.get("folders") or [])
    head = f"{r['title']}\n{created.astimezone(kst):%Y-%m-%d} · 참석: {', '.join(people) or '-'}"
    body, k = scrub(head + "\n\n" + "\n\n".join(parts))
    # 소스 = 폴더(없으면 워크스페이스): 운영 소스 상한이 Tiro 전체에 걸리지 않게
    return dict(source=f"tiro/{folders[0] if folders else wname}", source_id=r.get("noteGuid") or meta["noteGuid"],
                url=r.get("webUrl"), title=r["title"], body=body, author=people[0] if people else None, created_at=created,
                updated_at=datetime.fromisoformat(r["updatedAt"].replace("Z", "+00:00")), redacted=k,
                metadata={"workspace": wname, "folders": folders, "participants": people,
                          "duration_s": r.get("recordingDurationSeconds"), "source_type": r.get("sourceType"),
                          "body_from": "transcript" if from_transcript else "summary"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", action="append", help="이 채널만(여러 번 가능). 기본: CHANNELS 전체")
    ap.add_argument("--budget", type=float, default=35.0, help="누적 total_cost_usd 상한(USD)")
    ap.add_argument("--only", choices=["slack", "tiro"])
    ap.add_argument("--max-calls", type=int, default=10**9, help="이번 실행에서 시도할 최대 호출 수(파일럿)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    channels = {} if a.only == "tiro" else {c: CHANNELS.get(c, c) for c in a.channel} if a.channel else CHANNELS
    workspaces = {} if a.only == "slack" or a.channel else WORKSPACES
    RAW.mkdir(parents=True, exist_ok=True)
    done, fails, tried = load(), Counter(), 0
    with ThreadPoolExecutor(WORKERS) as pool:
        while True:
            todo = [(t, x) for t, x in plan(done, channels, workspaces) if fails[key(t, x)] < MAX_FAILS]
            print(f"다음 호출 {len(todo)}개 (받은 것 {len(done)}개, 누적 ${spent():.2f})", flush=True)
            todo = todo[:a.max_calls - tried]
            tried += len(todo)
            if not todo or a.dry_run:
                break
            groups = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
            for w in range(0, len(groups), WORKERS):
                if spent() >= a.budget:
                    print(f"예산 ${a.budget} 도달 → 멈춤. 다시 돌리면 이어서 받는다"); report(done, channels, workspaces); sys.exit(2)
                for got, bad, _ in pool.map(session, groups[w:w + WORKERS]):
                    done |= {k: json.loads((RAW / f"{k}.json").read_text()) for k in got}
                    for k, why in bad:
                        fails[k] += 1
                        print(f"  실패 {k}: {why}", flush=True)
    report(done, channels, workspaces)
    if gave_up := [k for k, n in fails.items() if n >= MAX_FAILS]:
        print(f"{len(gave_up)}개 호출은 {MAX_FAILS}번 실패해 건너뜀(export.log 참고)")


def self_check():
    page = ("Channel: #x (C1)\n\n=== Message from Ed <ed@a.ai> (U1) at 2026-09-04 16:33:56 KST === \nMessage TS: 1.5\n"
            "안녕 <@U2> <https://a.io|a.io>\n\nThread: 2 replies (latest: x)\nReactions: +1 (5), eyes (2)\n"
            "Files: a.png (ID: F1, image/png, 1 KB), b.pdf (ID: F2, application/pdf, 2 KB)\n\n"
            "=== Message from bot (B9) at 2026-09-04 16:00:00 KST === \nMessage TS: 1.2\n일정 공유\n")
    a, b = channel_messages(page)
    assert (a["name"], a["uid"], a["ts"], a["thread"], a["reactions"], a["files"]) == ("Ed", "U1", "1.5", True, 7, ["a.png", "b.pdf"])
    assert (a["email"], b["email"]) == ("ed@a.ai", None)
    assert a["text"] == "안녕 <@U2> <https://a.io|a.io>" and (b["name"], b["thread"], b["text"]) == ("bot", False, "일정 공유")
    assert threads(page) == [("1.5", 2)]
    assert message("유현지 <y@s.co.kr> (U0B, external: SOUTHCAPE MKT)", "안녕")["name"] == "유현지"
    assert message("유현지 <y@s.co.kr> (U0B, external: SOUTHCAPE MKT)", "안녕")["uid"] == "U0B"
    assert slack_text(a["text"], {"U2": "Liam"}) == "안녕 @Liam a.io"
    thr = ("=== THREAD PARENT MESSAGE ===\nFrom: Ed <ed@a.ai> (U1)\nTime: t KST\nMessage TS: 1.5\n부모\nReactions: x (1)\n\n"
           "=== THREAD REPLIES (1 total) ===\n\n--- Reply 1 of 1 ---\nFrom: Liam <l@a.ai> (U2)\nTime: t KST\nMessage TS: 1.6\n답")
    assert [(m["name"], m["ts"], m["text"], m["reactions"]) for m in thread_messages(thr)] == [("Ed", "1.5", "부모", 1), ("Liam", "1.6", "답", 0)]
    assert cursor({"pagination_info": "use cursor: `abc=`\n"}) == "abc=" and cursor({"pagination_info": "no more"}) is None
    assert cursor({"notes": [], "nextCursor": "x"}) == "x" and cursor({"notes": []}) is None
    assert with_cursor(notes_args("W"), "x")["pagination"] == {"size": 100, "cursor": "x"}
    assert canon({"noteGuid": "g", "include": ["transcript", "summary"], "pagination": {"size": "100"}}) == \
        canon({"pagination": {"size": 100}, "include": ["summary", "transcript"], "noteGuid": "g"})
    assert canon({"message_ts": "1.5", "limit": "1000"}) == {"message_ts": "1.5", "limit": 1000}
    assert set(listed_notes([{"result": {"notes": [{"noteGuid": "a"}], "content": [{"noteGuid": "a"}, {"noteGuid": "b"}]}}])) == {"a", "b"}
    assert scrub("키 sk-ant-api03-" + "x" * 30 + " 와 password: hunter2 끝") == ("키 [REDACTED] 와 password: [REDACTED] 끝", 2)
    assert scrub("토큰 비용 정리") == ("토큰 비용 정리", 0)
    assert scrub("연락처 010-5570-1234 로") == ("연락처 [PHONE] 로", 1)
    assert scrub("X_SIGNING_SECRET=d49x\nX_API_KEY=UXK\nX_USER_ID=U1") == ("X_SIGNING_SECRET=[REDACTED]\nX_API_KEY=[REDACTED]\nX_USER_ID=U1", 2)
    assert scrub("postgresql://qi:pw1@h:5432/db") == ("postgresql://[REDACTED]@h:5432/db", 1)
    assert slack_text("a &amp; b <https://x.io?a=1&amp;b=2|링크>", {}) == "a & b 링크"
    print("self-check ok")


if __name__ == "__main__" and sys.argv[1:] == ["--self-check"]:
    self_check()
elif __name__ == "__main__":
    main()
