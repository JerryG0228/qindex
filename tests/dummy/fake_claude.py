"""SYNTHETIC DUMMY — 가짜 `claude` 명령. qindex 의 Slack(Claude Code) 경로 시험용(QI_CLAUDE 가 이것을 부르는 스크립트를 가리킨다).

  fake_claude.py mcp get|logout|login plugin:slack:slack
                                      → Claude Code 의 Slack 연결. 상태는 FAKE_CLAUDE_MCP(JSON: status connected|auth|down,
                                        calls = 부른 순서). logout → auth. login 은 FAKE_CLAUDE_MCP.gate 가 생길 때까지 기다린다
                                        (ok = 승인 → connected, 그 밖 = 거절). 출력 문구·stdin 터미널 요구·주소의 터미널 링크(OSC 8)는
                                        claude 2.1.329 의 mcpLoginHandler·mcpLogoutHandler 와 mcp get 의 Status 문구를 따랐다
  fake_claude.py auth status|login      → 웹 답변의 Claude Code 로그인(FAKE_CLAUDE_AUTH)
  fake_claude.py -p … (stdin 프롬프트) → 프롬프트의 "N. <도구> {인자}" 줄마다 tool_use·tool_result 를 stream-json 으로 내고
                                         마지막에 result(total_cost_usd = 호출 수 × cost_per_call)
도구 결과 글은 Slack MCP 의 실제 출력 모양(qindex/export.py self_check 와 snapshot/raw 기준)으로 FAKE_CLAUDE_DATA(JSON)에서 만든다.
oldest·latest 는 실제처럼 경계 미포함. 채널 페이지는 최신→과거, page_cap 개씩 cursor 로 나눈다.
부른 인자는 FAKE_CLAUDE_LOG 에 한 줄씩 남긴다(시험이 다시 받았는지 센다).
"""
import base64, json, os, re, sys, time
from pathlib import Path
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def when(ts: str) -> str:
    return datetime.fromtimestamp(float(ts), KST).strftime("%Y-%m-%d %H:%M:%S")


def head(m) -> str:
    return f"{m['name']} <{m['name'].lower()}@ganada.io> ({m['user']})"


def in_window(ts, a):
    return (not a.get("oldest") or float(ts) > float(a["oldest"])) and (not a.get("latest") or float(ts) < float(a["latest"]))


def read_channel(data, a):
    ch = data["channels"][a["channel_id"]]
    ms = sorted((m for m in ch["messages"] if in_window(m["ts"], a)), key=lambda m: -float(m["ts"]))
    off = int(base64.b64decode(a["cursor"]).decode()) if a.get("cursor") else 0
    cap = min(int(a.get("limit", 100)), data.get("page_cap", 100))
    page, nxt = ms[off:off + cap], off + cap if off + cap < len(ms) else None
    blocks = []
    for m in page:
        rs = [r for r in m.get("replies", []) if in_window(r["ts"], {"latest": a.get("latest")})]
        tail = f"\n\nThread: {len(rs)} replies (latest: x)" if rs else ""
        blocks.append(f"=== Message from {head(m)} at {when(m['ts'])} KST === \nMessage TS: {m['ts']}\n{m['text']}{tail}\n")
    info = (f"There are more messages available. To view the next page, use cursor: `{base64.b64encode(str(nxt).encode()).decode()}`\n"
            if nxt else "")
    return {"messages": f"Channel: #{ch['name']} ({a['channel_id']})\n\n" + "\n".join(blocks), "pagination_info": info}


def read_thread(data, a):
    m = next(x for x in data["channels"][a["channel_id"]]["messages"] if x["ts"] == a["message_ts"])
    rs = [r for r in m.get("replies", []) if in_window(r["ts"], {"latest": a.get("latest")})]
    out = f"=== THREAD PARENT MESSAGE ===\nFrom: {head(m)}\nTime: {when(m['ts'])} KST\nMessage TS: {m['ts']}\n{m['text']}\n\n"
    out += f"=== THREAD REPLIES ({len(rs)} total) ===\n"
    for i, r in enumerate(rs, 1):
        out += f"\n--- Reply {i} of {len(rs)} ---\nFrom: {head(r)}\nTime: {when(r['ts'])} KST\nMessage TS: {r['ts']}\n{r['text']}\n"
    return {"messages": out}


STATUS = {"connected": "✔ Connected", "auth": "! Needs authentication", "down": "✗ Failed to connect"}


def mcp(cmd, *rest):
    name = rest[-1]  # 앞은 --no-browser 같은 옵션
    path = Path(os.environ["FAKE_CLAUDE_MCP"])
    load = lambda: json.loads(path.read_text())
    st = load()
    st["calls"].append(cmd)
    path.write_text(json.dumps(st))
    if name == "claude.ai Google Drive":  # claude.ai 커넥터: login 은 승인 주소만 내고 끝난다(2.1.332). 승인은 시험이 drive 를 바꾼다
        assert cmd == "login" and sys.stdin.isatty(), (cmd, name)
        print("Visit this URL to authorize:\n  https://claude.ai/api/organizations/fake/mcp/start-auth/mcpsrv_fake?product_surface=sdk-cli\n\n"
              "Once authorized on claude.ai, the connector will be available the next time you start Claude Code.")
        return
    assert name == "plugin:slack:slack", name
    if cmd == "get":
        print(f"{name}:\n  Scope: Dynamic config (from command line)\n  Status: {STATUS[st['status']]}\n  Type: http\n"
              "  URL: https://mcp.slack.com/mcp\n  OAuth: client_id configured, callback_port 3118")
    elif cmd == "logout":
        path.write_text(json.dumps(st | {"status": "auth"}))
        print(f'Signed out of "{name}". Run `claude mcp login {name}` to authenticate again.')
    elif cmd == "login":
        path.write_text(json.dumps(st | {"status": "auth"}))  # 실제도 시작할 때 저장한 토큰을 지운다(revokeServerTokens)
        print(f'Starting authentication for "{name}"…', flush=True)
        if not sys.stdin.isatty():
            sys.exit(f'Couldn\'t complete authentication for "{name}": this isn\'t an interactive terminal. '
                     "Re-run in one — e.g. `ssh -t` — and paste the redirect URL when prompted.")
        url = "https://slack.com/oauth/v2_user/authorize?client_id=fake-claude&state=fake"
        print(f"If the browser didn't open, visit:\n  \x1b]8;;{url}\x07{url}\x1b]8;;\x07\nWaiting for authorization… (^C to cancel)", flush=True)
        gate = path.with_name(path.name + ".gate")
        while not gate.exists():
            time.sleep(0.05)
        answer = gate.read_text().strip()
        gate.unlink()
        if answer != "ok":
            sys.exit(f'Couldn\'t complete authentication for "{name}": OAuth error: access_denied')
        path.write_text(json.dumps(load() | {"status": "connected"}))
        print(f'Authenticated with "{name}". Its tools are now available in Claude Code.')
    else:
        sys.exit(f"fake claude: 모르는 mcp 명령 {cmd}")


def auth(cmd, *_):
    """claude auth status --json | login | logout. 상태는 FAKE_CLAUDE_AUTH(JSON: loggedIn). login 은 .gate 가 생길 때까지 기다린다
    (ok = 승인). 출력 문구·주소의 터미널 링크는 claude 2.1.332 auth login 을 따랐다"""
    path = Path(os.environ["FAKE_CLAUDE_AUTH"])
    st = json.loads(path.read_text())
    if cmd == "status":
        print(json.dumps({"loggedIn": st["loggedIn"]} | ({"authMethod": "claude.ai", "email": "dev@ganada.io", "orgId": "org-secret-id",
                          "orgName": "가나다", "subscriptionType": "max", "loginExpiresAt": "2026-12-11T00:00:00Z"} if st["loggedIn"] else {})))
    elif cmd == "logout":
        path.write_text(json.dumps({"loggedIn": False}))
        print("Successfully logged out from your Anthropic account.")
    elif cmd == "login":
        if os.environ.get("BROWSER"):  # 실제처럼 localhost 콜백 주소는 BROWSER 로 열고, 출력에는 수동(코드 붙여넣기) 주소만 찍는다
            import subprocess
            subprocess.run([os.environ["BROWSER"], "https://claude.com/cai/oauth/authorize?redirect_uri=http%3A%2F%2Flocalhost%3A1%2Fcallback&fake"])
        url = "https://claude.ai/oauth/authorize?fake"
        print(f"Opening browser to sign in…\nIf the browser didn't open, visit:\n\x1b]8;;{url}\x07{url}\x1b]8;;\x07\n"
              "Paste code here if prompted > ", end="", flush=True)
        gate = path.with_name(path.name + ".gate")
        while not gate.exists():
            time.sleep(0.05)
        answer = gate.read_text().strip()
        gate.unlink()
        if answer != "ok":
            sys.exit("\nLogin failed: access_denied")
        path.write_text(json.dumps({"loggedIn": True}))
        print("\nLogin successful.")
    else:
        sys.exit(f"fake claude: 모르는 auth 명령 {cmd}")


def search_files(data, a):
    """Drive search_files: 시험이 쓰는 모양의 질의(parentId = 'X' and (mimeType = folder or modifiedTime > 'T'))만 푼다."""
    m = re.fullmatch(r"parentId = '([\w-]+)' and \(mimeType = '([^']+)' or modifiedTime > '([^']+)'\)", a["query"])
    assert m, a["query"]
    hit = [f for f in data["drive"]["files"] if f["parentId"] == m[1] and (f["mimeType"] == m[2] or f["modifiedTime"] > m[3])]
    off, cap = int(a.get("pageToken") or 0), data["drive"].get("page_cap", 100)
    out = {"files": hit[off:off + cap]}
    if off + cap < len(hit):
        out["nextPageToken"] = str(off + cap)
    return out


def read_file(data, a):
    f = next(f for f in data["drive"]["files"] if f["id"] == a["fileId"])
    return {"fileContent": f.get("content", ""), "textFormattingNotSupported": not f.get("content")}


def main():
    if sys.argv[1:2] == ["mcp"]:
        return mcp(*sys.argv[2:])
    if sys.argv[1:2] == ["auth"]:
        return auth(*sys.argv[2:])
    assert "-p" in sys.argv and "stream-json" in sys.argv, sys.argv
    st = json.loads(Path(os.environ["FAKE_CLAUDE_MCP"]).read_text()) if os.environ.get("FAKE_CLAUDE_MCP") else {}
    drive = st.get("drive", "needs-auth")
    print(json.dumps({"type": "system", "subtype": "init", "mcp_servers": [{"name": "claude.ai Google Drive", "status": drive}]}), flush=True)
    data = json.loads(open(os.environ["FAKE_CLAUDE_DATA"]).read())
    calls = re.findall(r"^\d+\. (\S+) (\{.*\})$", sys.stdin.read(), re.M)
    log = open(os.environ["FAKE_CLAUDE_LOG"], "a") if os.environ.get("FAKE_CLAUDE_LOG") else None
    for i, (tool, args) in enumerate(calls):
        a = json.loads(args)
        short = tool.rsplit("__", 1)[1]
        if short in ("search_files", "read_file_content"):
            assert drive == "connected" and os.environ.get("ENABLE_CLAUDEAI_MCP_SERVERS") == "true", "Drive 는 승인·claude.ai 커넥터가 켜져야"
        result = {"slack_read_channel": read_channel, "slack_read_thread": read_thread,
                  "search_files": search_files, "read_file_content": read_file}[short](data, a)
        if log:
            log.write(json.dumps({"tool": short, "args": a}, ensure_ascii=False) + "\n")
        print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{i}", "name": tool, "input": a}]}}))
        print(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{i}", "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}]}},
            ensure_ascii=False))
    print(json.dumps({"type": "result", "total_cost_usd": data.get("cost_per_call", 0.01) * len(calls)}))


if __name__ == "__main__":
    main()
