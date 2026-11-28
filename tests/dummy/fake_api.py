"""SYNTHETIC DUMMY — 가짜 Slack·Notion·Tiro·Discord·GitHub API. dummy/data/*.json 을 공식 응답 모양 그대로 내보낸다.

실제 서비스가 아니다. 커넥터 코드 경로(요청 모양·페이지네이션·인증 헤더·증분)를 로컬에서 끝까지 돌려 보기 위한 것.

    uv run python dummy/fake_api.py            # 127.0.0.1:8099
    SLACK_API_BASE=http://127.0.0.1:8099/slack/api   NOTION_API_BASE=http://127.0.0.1:8099/notion
    TIRO_API_BASE=http://127.0.0.1:8099/tiro         DISCORD_API_BASE=http://127.0.0.1:8099/discord/api/v10
    GITHUB_API_BASE=http://127.0.0.1:8099/github
    curl -X POST 127.0.0.1:8099/_dummy/append     # data/increment.json 을 합친다(증분 검증)
    curl -X POST 127.0.0.1:8099/_dummy/reset      # 처음 상태로

OAuth(qindex/connect.py 종단 간 시험): /oauth/<서비스>/<실제 경로> 에 authorize·token 이 있다. <NAME>_OAUTH_BASE=…/oauth/<서비스>.
authorize 는 승인 화면 없이 바로 redirect_uri?code=…&state=… 로 302. 엄격하게 검사한다: client_id, 등록한 redirect_uri 와
정확히 같은지, 서비스별 필수 인자, PKCE(S256), 토큰 요청의 클라이언트 인증 방식(Basic/본문), code 한 번만, 같은 redirect_uri,
code_verifier. 발급한 access_token 만 API 가 받는다(refresh 하면 옛 토큰은 무효).
동적 클라이언트 등록(DCR, docs/10): Notion·Tiro 는 같은 승인 서버에 register 가 있고, 등록한 공개 클라이언트(비밀값 없음)는
PKCE S256 과 resource(= MCP 주소)가 반드시 있어야 한다. 그 토큰은 가짜 MCP 서버(fake_mcp.py)만 받는다(valid["<서비스>-mcp"]).

모양 출처는 connectors/*.py 머리의 공식 문서 URL. 의도적으로 다른 점 하나: 커서형 API(Slack·Notion·Tiro·GitHub)는
요청한 page_size/limit 과 PAGE_CAP(기본 5) 중 작은 값만큼만 준다. 작은 더미 데이터로 페이지네이션을 타게 하려는 것이고,
Slack 문서는 "요청 수보다 적게 올 수 있다"고 명시한다. Discord 는 커넥터가 `len < 100` 으로 끝을 판단하므로 limit 을 그대로 지킨다.
"""
import base64, copy, hashlib, json, os, re, secrets, sys, threading, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

DATA = Path(__file__).parent / "data"
PAGE_CAP = int(os.environ.get("FAKE_PAGE_CAP", "5"))
TOKENS = {  # 더미 토큰. 커넥터가 보내는 헤더 모양 그대로 검사한다
    "slack": "Bearer xoxb-dummy-ganada",
    "notion": "Bearer ntn_dummy_ganada",
    "tiro": "Bearer dummyid.dummysecret",
    "discord": "Bot dummy-discord-token",
    "github": "Bearer ghp_dummy_ganada",
}
# OAuth 앱(가짜). qindex 시험이 oauth.json 에 그대로 쓴다. redirect_uri 는 "등록한" 주소: 정확히 같아야 한다
APPS = {svc: {"client_id": f"fake-{svc}-client", "client_secret": f"fake-{svc}-secret-7Qz",
              "redirect_uri": f"https://localhost:8002/oauth/{svc}/callback"} for svc in ("slack", "notion", "discord", "github", "tiro")}
APPS["discord"]["bot_token"] = "dummy-discord-token"
OAUTH = {  # 서비스: (authorize 경로, token 경로, 토큰 요청 인증, 본문 형식, PKCE 필수, authorize 필수 인자)
    "slack": ("oauth/v2/authorize", "api/oauth.v2.access", "basic", "form", False, {"user_scope": "channels:history"}),
    "notion": ("v1/oauth/authorize", "v1/oauth/token", "basic", "json", False, {"response_type": "code", "owner": "user"}),
    "discord": ("oauth2/authorize", "api/oauth2/token", "basic", "form", False,
                {"response_type": "code", "scope": "bot", "permissions": str(1024 | 65536)}),
    "github": ("login/oauth/authorize", "login/oauth/access_token", "body", "form", False, {"scope": "repo"}),
    "tiro": ("v1/oauth/authorize", "v1/oauth/token", "basic", "form", True, {"response_type": "code", "resource": "https://api.tiro.ooo"}),
}
DCR = {  # 서비스: (authorize, token, register, revoke, resource)
    "notion": ("authorize", "token", "register", None, "https://mcp.notion.com/mcp"),
    "tiro": ("v1/oauth/authorize", "v1/oauth/token", "v1/oauth/register", "v1/oauth/revoke", "https://mcp.tiro.ooo/mcp"),
}
PRE_DCR = {"fake-tiro-dcr-client": {"svc": "tiro", "redirect_uris": ["https://localhost:8002/oauth/tiro/callback"]}}  # dcr-probe.json 재사용 시험
REPOS = [  # GET /user/repos (최근 push 순으로 정렬해서 준다)
    {"full_name": "ganada-tech/billing-api", "private": True, "pushed_at": "2026-11-18T09:00:00Z", "owner": {"type": "Organization"}},
    *({"full_name": f"ganada-dev/sandbox-{i}", "private": i % 2 == 0, "pushed_at": f"2026-0{9 - i}-01T00:00:00Z",
       "owner": {"type": "User"}} for i in range(6))]
GUILDS = {"1100000000000000001": "가나다 개발자 커뮤니티"}
FOLDERS = {"note-gnd-0001": [{"id": 31, "title": "주간 회의", "workspaceGuid": "ws_ganada01", "isTeamFolder": True}]}
ENV = {  # 커넥터에 줄 환경변수 (base 는 서버 주소로 채운다)
    "SLACK_BOT_TOKEN": "xoxb-dummy-ganada", "NOTION_TOKEN": "ntn_dummy_ganada", "TIRO_API_KEY": "dummyid.dummysecret",
    "DISCORD_BOT_TOKEN": "dummy-discord-token", "GITHUB_TOKEN": "ghp_dummy_ganada",
}


def env_for(base: str) -> dict:
    return ENV | {"SLACK_API_BASE": f"{base}/slack/api", "NOTION_API_BASE": f"{base}/notion", "TIRO_API_BASE": f"{base}/tiro",
                  "DISCORD_API_BASE": f"{base}/discord/api/v10", "GITHUB_API_BASE": f"{base}/github"}


def iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.d = {k: json.loads((DATA / f"{k}.json").read_text(encoding="utf-8"))
                      for k in ("slack", "notion", "tiro", "discord", "github")}
            self.appended = False
            self.valid = {svc: {v} for svc, v in TOKENS.items()}  # API 가 받는 Authorization 헤더 값
            self.valid["slack"].add("Bearer xoxp-dummy-ganada")
            self.codes, self.refresh, self.issued = {}, {}, 0  # code → 기록, refresh_token → 서비스
            self.valid |= {"notion-mcp": set(), "tiro-mcp": set()}
            self.dcr, self.registered = copy.deepcopy(PRE_DCR), 0  # client_id → {svc, redirect_uris}, 등록 횟수
            self.refreshes, self.refresh_delay = [], 0.0  # 받은 refresh 요청(거절된 것도, 서비스 이름), 응답 전 지연(경합 시험)

    def append(self) -> dict:
        """increment.json 을 합친다. 두 번 불러도 한 번만 들어간다."""
        with self.lock:
            if self.appended:
                return {"ok": True, "already": True}
            inc = json.loads((DATA / "increment.json").read_text(encoding="utf-8"))
            d = self.d
            for ch, ms in inc["slack"]["messages"].items():
                d["slack"]["messages"][ch] += ms
            for ch, ms in inc["slack"]["late_replies"].items():  # 예전 스레드에 달린 새 답글: 부모 reply_count·latest_reply 갱신
                for m in ms:
                    p = next(x for x in d["slack"]["messages"][ch] if x["ts"] == m["thread_ts"])
                    p["reply_count"] += 1; p["latest_reply"] = m["ts"]
                    d["slack"]["messages"][ch].append(m)
            pages = {p["id"]: p for p in d["notion"]["pages"]}
            pages.update({p["id"]: p for p in inc["notion"]["pages"]})
            d["notion"]["pages"] = list(pages.values())
            for bid, bs in inc["notion"]["blocks"].items():
                d["notion"]["blocks"].setdefault(bid, []).extend(bs)
            for ws, ns in inc["tiro"]["notes"].items():
                d["tiro"]["notes"][ws] += ns
            d["tiro"]["paragraphs"].update(inc["tiro"]["paragraphs"])
            for ch, ms in inc["discord"]["messages"].items():
                d["discord"]["messages"][ch] += ms
            issues = {i["number"]: i for i in d["github"]["issues"]}
            issues.update({i["number"]: i for i in inc["github"]["issues"]})
            d["github"]["issues"] = list(issues.values())
            d["github"]["comments"] += inc["github"]["comments"]
            self.appended = True
            return {"ok": True, "already": False}


def cap(n) -> int:
    return max(1, min(int(n), PAGE_CAP))


def offset_page(items, cursor, size):
    """(이번 페이지, 다음 커서 or None). 커서 = base64('offset:N') — 호출자에게는 불투명한 문자열."""
    off = int(base64.b64decode(cursor).decode().split(":")[1]) if cursor else 0
    nxt = off + size
    return items[off:nxt], (base64.b64encode(f"offset:{nxt}".encode()).decode() if nxt < len(items) else None)


class Handler(BaseHTTPRequestHandler):
    state: State = None  # make_server 가 채운다
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        if os.environ.get("FAKE_API_LOG"):
            super().log_message(*a)

    # ---- 공통
    def send(self, status, body, headers=None):
        raw = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, method):
        u = urlsplit(self.path)
        self.q = dict(parse_qsl(u.query))
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n) if n else b""
        form = self.headers.get("content-type", "").startswith("application/x-www-form-urlencoded")
        self.body = dict(parse_qsl(raw.decode())) if form else (json.loads(raw or b"{}") if raw else {})
        self.form = form
        path = u.path
        if path == "/_dummy/reset" and method == "POST":
            self.state.reset(); return self.send(200, {"ok": True})
        if path == "/_dummy/append" and method == "POST":
            return self.send(200, self.state.append())
        if path == "/_dummy/expire" and method == "POST":  # 그 서비스의 access_token 을 모두 무효로(401 → refresh 시험)
            with self.state.lock:
                self.state.valid[self.q["svc"]] = set()
            return self.send(200, {"ok": True})
        if path.startswith("/oauth/"):
            with self.state.lock:
                return self.oauth(method, path[len("/oauth/"):])
        for prefix, fn in (("/slack/api/", self.slack), ("/notion/v1/", self.notion), ("/tiro/v1/external/", self.tiro),
                           ("/discord/api/v10/", self.discord), ("/github/", self.github)):
            if path.startswith(prefix):
                with self.state.lock:
                    return fn(method, path[len(prefix):])
        self.send(404, {"error": "unknown fake route", "path": path})

    def auth(self, svc) -> bool:
        return self.headers.get("authorization") in self.state.valid[svc]

    # ---- OAuth (가짜 승인 서버)
    def oauth(self, method, rest):
        svc, _, sub = rest.partition("/")
        if svc not in OAUTH:
            return self.send(404, {"error": "unknown_service"})
        if svc in DCR and (sub == DCR[svc][2] or (self.q if method == "GET" else self.body).get("client_id") in self.state.dcr) \
                and not self.headers.get("authorization", "").startswith("Basic "):
            return self.dcr_oauth(method, svc, sub)
        authz, token, how, body, pkce, required = OAUTH[svc]
        app = APPS[svc]
        if method == "GET" and sub == authz:
            q = self.q
            bad = [k for k, v in required.items() if v not in q.get(k, "").replace(",", " ").split(" ")]
            if q.get("client_id") != app["client_id"] or q.get("redirect_uri") != app["redirect_uri"] or not q.get("state") or bad:
                return self.send(400, {"error": "invalid_request", "missing": bad})  # 등록 안 된 redirect_uri 로는 보내지 않는다
            if (pkce or "code_challenge" in q) and (q.get("code_challenge_method") != "S256" or not q.get("code_challenge")):
                return self.send(400, {"error": "invalid_request", "error_description": "PKCE S256 required"})
            code = secrets.token_urlsafe(16)
            self.state.codes[code] = {"svc": svc, "redirect_uri": q["redirect_uri"], "challenge": q.get("code_challenge")}
            extra = {"guild_id": next(iter(GUILDS)), "permissions": q["permissions"]} if svc == "discord" else {}
            self.send_response(302)
            self.send_header("location", f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state']} | extra)}")
            self.send_header("content-length", "0")
            return self.end_headers()
        revoke = svc == "tiro" and sub == "v1/oauth/revoke"
        if method != "POST" or (sub != token and not revoke):
            return self.send(404, {"error": "unknown_path"})
        b, basic = self.body, self.headers.get("authorization", "")
        creds = base64.b64decode(basic[6:]).decode().split(":", 1) if basic.startswith("Basic ") else [b.get("client_id"), b.get("client_secret")]
        if (how == "basic") != basic.startswith("Basic ") or creds != [app["client_id"], app["client_secret"]] or self.form != (body == "form"):
            return self.send(401, {"error": "invalid_client"})
        if revoke:
            self.state.refresh.pop(b.get("token"), None)
            return self.send(200, {})
        if b.get("grant_type") == "authorization_code":
            if svc == "tiro" and b.get("resource") != "https://api.tiro.ooo":  # code 교환에만(문서의 refresh 예시에는 없다)
                return self.send(400, {"error": "invalid_target"})
            c = self.state.codes.pop(b.get("code"), None)  # 한 번만
            if not c or c["svc"] != svc or b.get("redirect_uri") != c["redirect_uri"]:
                return self.send(400, {"error": "invalid_grant"})
            if c["challenge"]:
                v = b.get("code_verifier") or ""
                if base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() != c["challenge"]:
                    return self.send(400, {"error": "invalid_grant", "error_description": "code_verifier"})
            return self.send(200, self.issue(svc))
        if b.get("grant_type") == "refresh_token":
            self.state.refreshes.append(svc)
            time.sleep(self.state.refresh_delay)
            if self.state.refresh.pop(b.get("refresh_token"), None) != svc:  # 일회용(Tiro 방식)
                return self.send(400, {"error": "invalid_grant"})
            return self.send(200, self.issue(svc, rotate=True))
        return self.send(400, {"error": "unsupported_grant_type"})

    def dcr_oauth(self, method, svc, sub):
        """동적 등록한 공개 클라이언트: 등록, authorize(PKCE·resource 필수), token(비밀값 없이 client_id 만), revoke."""
        authz, token, register, revoke, resource = DCR[svc]
        st, q, b = self.state, self.q, self.body
        if method == "POST" and sub == register:
            if b.get("token_endpoint_auth_method") != "none" or not b.get("redirect_uris"):
                return self.send(400, {"error": "invalid_client_metadata"})
            cid = f"fake-{svc}-dcr-{secrets.token_hex(4)}"
            st.dcr[cid] = {"svc": svc, "redirect_uris": list(b["redirect_uris"])}
            st.registered += 1
            return self.send(201, {"client_id": cid, "redirect_uris": b["redirect_uris"], "token_endpoint_auth_method": "none",
                                   "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
        if method == "GET" and sub == authz:
            c = st.dcr.get(q.get("client_id"))
            if (not c or c["svc"] != svc or q.get("redirect_uri") not in c["redirect_uris"] or not q.get("state")
                    or q.get("response_type") != "code" or q.get("resource") != resource):
                return self.send(400, {"error": "invalid_request"})
            if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
                return self.send(400, {"error": "invalid_request", "error_description": "PKCE S256 required"})
            code = secrets.token_urlsafe(16)
            st.codes[code] = {"svc": svc, "redirect_uri": q["redirect_uri"], "challenge": q["code_challenge"], "client": q["client_id"]}
            self.send_response(302)
            self.send_header("location", f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state']})}")
            self.send_header("content-length", "0")
            return self.end_headers()
        c = st.dcr.get(b.get("client_id"))
        if method != "POST" or not c or c["svc"] != svc or b.get("client_secret") or not self.form:
            return self.send(401, {"error": "invalid_client"})
        if sub == revoke:
            st.refresh.pop(b.get("token"), None)
            return self.send(200, {})
        if sub != token:
            return self.send(404, {"error": "unknown_path"})
        if b.get("resource") != resource:
            return self.send(400, {"error": "invalid_target"})
        if b.get("grant_type") == "authorization_code":
            code = st.codes.pop(b.get("code"), None)
            v = b.get("code_verifier") or ""
            if (not code or code.get("client") != b["client_id"] or b.get("redirect_uri") != code["redirect_uri"]
                    or base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() != code["challenge"]):
                return self.send(400, {"error": "invalid_grant"})
        elif b.get("grant_type") == "refresh_token":
            st.refreshes.append(f"{svc}-mcp")
            time.sleep(st.refresh_delay)
            if st.refresh.pop(b.get("refresh_token"), None) != f"{svc}-mcp":
                return self.send(400, {"error": "invalid_grant"})
        else:
            return self.send(400, {"error": "unsupported_grant_type"})
        st.issued += 1
        access, refresh = f"fake-{svc}-mcp-access-{st.issued}", f"fake-{svc}-mcp-refresh-{st.issued}"
        st.valid[f"{svc}-mcp"] = {f"Bearer {access}"}  # 새로 받으면 옛 토큰은 무효
        st.refresh[refresh] = f"{svc}-mcp"
        return self.send(200, {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "refresh_token": refresh})

    def issue(self, svc, rotate=False) -> dict:
        """서비스별 토큰 응답 모양(공식 문서 예시). rotate: 옛 access_token 을 무효로."""
        st = self.state
        st.issued += 1
        n = st.issued
        refresh = f"fake-{svc}-refresh-{n}"
        st.refresh[refresh] = svc
        if svc == "slack":
            return {"ok": True, "app_id": "A0FAKE", "team": {"id": "T0GANADA", "name": "가나다테크"}, "enterprise": None,
                    "is_enterprise_install": False, "authed_user": {"id": "U0GNDUSR", "scope": "channels:history,channels:read",
                                                                     "access_token": "xoxp-dummy-ganada", "token_type": "user"}}
        if svc == "discord":  # 사용자 토큰은 쓰지 않는다(읽기는 봇 토큰). guild 는 Require OAuth2 Code Grant 일 때 온다
            return {"access_token": f"fake-discord-user-{n}", "token_type": "Bearer", "expires_in": 604800, "refresh_token": refresh,
                    "scope": "bot", "guild": {"id": next(iter(GUILDS)), "name": next(iter(GUILDS.values()))}}
        access = f"fake-{svc}-access-{n}" if rotate else {"notion": "ntn_dummy_ganada", "github": "ghp_dummy_ganada"}.get(svc) or f"fake-tiro-access-{n}"
        if rotate:
            st.valid[svc] = {v for v in st.valid[svc] if not v.startswith("Bearer fake-")}
        st.valid[svc].add(f"Bearer {access}")
        if svc == "notion":
            return {"access_token": access, "token_type": "bearer", "refresh_token": refresh, "bot_id": "b-1",
                    "workspace_id": "w-1", "workspace_name": "가나다 위키", "workspace_icon": None, "duplicated_template_id": None,
                    "owner": {"type": "user", "user": {"object": "user", "id": "u-1", "name": "정하늘"}}, "request_id": "r-1"}
        if svc == "github":
            return {"access_token": access, "token_type": "bearer", "scope": "repo,read:org", "expires_in": 28800,
                    "refresh_token": refresh, "refresh_token_expires_in": 15897600}
        return {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "scope": "note:read folder:read",
                "refresh_token": refresh}

    # ---- Slack  https://docs.slack.dev/reference/methods/conversations.history 등
    def slack(self, method, name):
        if not self.headers.get("authorization"):
            return self.send(200, {"ok": False, "error": "not_authed"})
        if not self.auth("slack"):
            return self.send(200, {"ok": False, "error": "invalid_auth"})
        s = self.state.d["slack"]
        q = self.q
        if name == "auth.test":
            return self.send(200, s["auth"])
        if name == "conversations.list":
            chans = [c for c in s["channels"] if not (q.get("exclude_archived") == "true" and c["is_archived"])]
            page, nxt = offset_page(chans, q.get("cursor"), cap(q.get("limit", 100)))
            return self.send(200, {"ok": True, "channels": page, "response_metadata": {"next_cursor": nxt or ""}})
        ch = next((c for c in s["channels"] if c["id"] == q.get("channel")), None)
        if name in ("conversations.history", "conversations.replies"):
            if ch is None:
                return self.send(200, {"ok": False, "error": "channel_not_found"})
            if not ch["is_member"]:
                return self.send(200, {"ok": False, "error": "not_in_channel"})
            msgs = s["messages"][ch["id"]]
        if name == "conversations.history":
            # 최상위 메시지 + "채널에도 보내기" 답글만, 최신→과거. oldest/latest 는 기본 exclusive
            top = [m for m in msgs if m.get("thread_ts", m["ts"]) == m["ts"] or m.get("subtype") == "thread_broadcast"]
            if q.get("oldest"):
                top = [m for m in top if float(m["ts"]) > float(q["oldest"])]
            if q.get("latest"):
                top = [m for m in top if float(m["ts"]) < float(q["latest"])]
            top.sort(key=lambda m: -float(m["ts"]))
            page, nxt = offset_page(top, q.get("cursor"), cap(q.get("limit", 100)))
            return self.send(200, {"ok": True, "messages": page, "has_more": nxt is not None, "pin_count": 0,
                                   "response_metadata": {"next_cursor": nxt or ""}})
        if name == "conversations.replies":
            th = sorted([m for m in msgs if m["ts"] == q.get("ts") or m.get("thread_ts") == q.get("ts")], key=lambda m: float(m["ts"]))
            if not th:
                return self.send(200, {"ok": False, "error": "thread_not_found"})
            page, nxt = offset_page(th, q.get("cursor"), cap(q.get("limit", 1000)))
            return self.send(200, {"ok": True, "messages": page, "has_more": nxt is not None,
                                   "response_metadata": {"next_cursor": nxt or ""}})
        self.send(200, {"ok": False, "error": "unknown_method"})

    # ---- Notion  https://developers.notion.com/reference/post-search , get-block-children
    def notion(self, method, rest):
        if not self.auth("notion"):
            return self.send(401, {"object": "error", "status": 401, "code": "unauthorized", "message": "API token is invalid."})
        if not self.headers.get("notion-version"):
            return self.send(400, {"object": "error", "status": 400, "code": "missing_version",
                                   "message": "Notion-Version header failed validation"})
        n = self.state.d["notion"]
        if rest == "search" and method == "POST":
            b = self.body
            res = [p for p in n["pages"] if not p["in_trash"]]
            if (b.get("filter") or {}).get("value") not in (None, "page"):
                res = []  # data_source 필터: 더미에는 데이터소스가 없다
            srt = b.get("sort") or {"timestamp": "last_edited_time", "direction": "descending"}
            res.sort(key=lambda p: iso(p["last_edited_time"]), reverse=srt["direction"] == "descending")
            return self.send(200, self.notion_list(res, b.get("start_cursor"), b.get("page_size", 100), "page_or_data_source"))
        m = re.fullmatch(r"blocks/([0-9a-f-]+)/children", rest)
        if m and method == "GET":
            if m[1] not in n["blocks"] and m[1] not in {p["id"] for p in n["pages"]}:
                return self.send(404, {"object": "error", "status": 404, "code": "object_not_found",
                                       "message": f"Could not find block with ID: {m[1]}."})
            q = self.q
            return self.send(200, self.notion_list(n["blocks"].get(m[1], []), q.get("start_cursor"), q.get("page_size", 100), "block"))
        self.send(400, {"object": "error", "status": 400, "code": "invalid_request_url", "message": "Invalid request URL."})

    @staticmethod
    def notion_list(items, start, size, typ):
        ids = [x["id"] for x in items]
        off = ids.index(start) if start else 0  # Notion 커서는 다음 항목 id 모양의 불투명 문자열
        page = items[off:off + cap(size)]
        nxt = ids[off + len(page)] if off + len(page) < len(ids) else None
        return {"object": "list", "results": page, "next_cursor": nxt, "has_more": nxt is not None, "type": typ, typ: {}}

    # ---- Tiro  https://docs.tiro.ooo/api-reference/note/list-workspace-notes , list-note-paragraphs
    def tiro(self, method, rest):
        if not self.auth("tiro"):
            return self.send(401, {"code": "UNAUTHORIZED", "message": "Invalid API key"})
        t = self.state.d["tiro"]
        if rest == "workspaces":
            return self.send(200, {"workspaces": t["workspaces"]})
        m = re.fullmatch(r"workspaces/([^/]+)/notes", rest)
        if m:
            if m[1] not in t["notes"]:
                return self.send(404, {"code": "NOT_FOUND", "message": "workspace not found"})
            notes = sorted(t["notes"][m[1]], key=lambda x: x["createdAt"], reverse=True)
            page, nxt = offset_page(notes, self.q.get("cursor"), cap(self.q.get("size", 20)))
            return self.send(200, {"content": page, "nextCursor": nxt})
        m = re.fullmatch(r"notes/([^/]+)/folders", rest)
        if m:
            return self.send(200, {"content": FOLDERS.get(m[1], [])})
        m = re.fullmatch(r"notes/([^/]+)/paragraphs", rest)
        if m:
            if m[1] not in t["paragraphs"]:
                return self.send(404, {"code": "NOT_FOUND", "message": "note not found"})
            page, nxt = offset_page(t["paragraphs"][m[1]], self.q.get("cursor"), cap(self.q.get("size", 100)))
            return self.send(200, {"content": page, "nextCursor": nxt})
        self.send(404, {"code": "NOT_FOUND", "message": "unknown path"})

    # ---- Discord  https://docs.discord.com/developers/resources/message#get-channel-messages
    def discord(self, method, rest):
        if not self.auth("discord"):
            return self.send(401, {"message": "401: Unauthorized", "code": 0})
        dd = self.state.d["discord"]
        if rest == "users/@me":  # 봇 토큰 확인(패널에 붙여 넣은 값)
            return self.send(200, {"id": "1200000000000000009", "username": "가나다봇", "bot": True})
        m = re.fullmatch(r"guilds/(\d+)(/channels)?", rest)
        if m:
            if m[1] not in GUILDS:
                return self.send(404, {"message": "Unknown Guild", "code": 10004})
            if not m[2]:
                return self.send(200, {"id": m[1], "name": GUILDS[m[1]]})
            # 스레드는 빠진다(공식 문서)
            return self.send(200, [c for c in dd["channels"].values() if c["guild_id"] == m[1] and c["type"] not in (10, 11, 12)])
        m = re.fullmatch(r"channels/(\d+)(/messages)?", rest)
        if not m or m[1] not in dd["channels"]:
            return self.send(404, {"message": "Unknown Channel", "code": 10003})
        if not m[2]:
            return self.send(200, dd["channels"][m[1]])
        q = self.q
        limit = max(1, min(int(q.get("limit", 50)), 100))
        msgs = sorted(dd["messages"].get(m[1], []), key=lambda x: int(x["id"]))
        if "after" in q:  # after: 그 id 바로 뒤부터 limit 개
            msgs = [x for x in msgs if int(x["id"]) > int(q["after"])][:limit]
        else:  # before 또는 없음: 가장 최근 limit 개
            if "before" in q:
                msgs = [x for x in msgs if int(x["id"]) < int(q["before"])]
            msgs = msgs[-limit:]
        self.send(200, list(reversed(msgs)))  # 응답은 최신→과거

    # ---- GitHub  https://docs.github.com/en/rest/issues/issues#list-repository-issues 등
    def github(self, method, rest):
        g = self.state.d["github"]
        rl = {"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "4999", "x-ratelimit-used": "1",
              "x-ratelimit-reset": str(int(datetime.now().timestamp()) + 3600), "x-ratelimit-resource": "core"}
        if not self.auth("github"):
            return self.send(401, {"message": "Bad credentials", "documentation_url": "https://docs.github.com/rest", "status": "401"}, rl)
        if rest == "user":
            return self.send(200, {"login": "ganada-dev", "id": 1, "type": "User"}, rl)
        if rest == "user/repos":
            return self.gh_page(sorted(REPOS, key=lambda r: r["pushed_at"], reverse=True), rl)
        m = re.fullmatch(r"repos/([^/]+/[^/]+)/(.+)", rest)
        if not m or m[1] != g["repo"]:
            return self.send(404, {"message": "Not Found", "documentation_url": "https://docs.github.com/rest", "status": "404"}, rl)
        sub, q = m[2], self.q
        since = iso(q["since"]) if q.get("since") else None
        num = lambda url: int(url.rsplit("/", 1)[1])
        by_n = {i["number"]: i for i in g["issues"]}
        if sub == "issues":
            items = [i for i in g["issues"] if q.get("state", "open") in ("all", i["state"])]
            if since:  # 실측(docs/02-connectors.md): since 와 같은 시각도 돌려준다
                items = [i for i in items if iso(i["updated_at"]) >= since]
            items.sort(key=lambda i: i["created_at"], reverse=q.get("direction", "desc") == "desc")
            return self.gh_page(items, rl)
        if sub in ("issues/comments", "pulls/comments"):
            items = g["comments"] if sub == "issues/comments" else g["review_comments"]
            if since:
                items = [c for c in items if iso(c["updated_at"]) >= since]
            return self.gh_page(sorted(items, key=lambda c: c["id"]), rl)
        m2 = re.fullmatch(r"(issues|pulls)/(\d+)(/comments)?", sub)
        if m2:
            n = int(m2[2])
            if n not in by_n or (m2[1] == "pulls" and "pull_request" not in by_n[n]):
                return self.send(404, {"message": "Not Found", "status": "404"}, rl)
            if not m2[3]:
                return self.send(200, by_n[n], rl)
            if m2[1] == "issues":
                return self.gh_page(sorted([c for c in g["comments"] if num(c["issue_url"]) == n], key=lambda c: c["id"]), rl)
            return self.gh_page(sorted([c for c in g["review_comments"] if num(c["pull_request_url"]) == n], key=lambda c: c["id"]), rl)
        if sub == "readme":
            return self.send(200, g["readme"], rl)
        if sub == "commits":
            items = [c for c in g["commits"] if not q.get("path") or q["path"] in c["files_touched"]]
            if since:
                items = [c for c in items if iso(c["commit"]["committer"]["date"]) >= since]
            items = sorted(items, key=lambda c: c["commit"]["committer"]["date"], reverse=True)
            out = [{k: v for k, v in c.items() if k != "files_touched"} for c in items]
            return self.gh_page(out, rl)
        self.send(404, {"message": "Not Found", "status": "404"}, rl)

    def gh_page(self, items, rl):
        """per_page/page + Link 헤더. next URL 은 이 서버 주소의 절대 URL (커넥터가 그대로 따라간다)."""
        per, page = cap(self.q.get("per_page", 30)), int(self.q.get("page", 1))
        chunk = items[(page - 1) * per: page * per]
        last = max(1, -(-len(items) // per))
        h = dict(rl)
        if page < last:
            base = f"http://{self.headers['host']}{urlsplit(self.path).path}"
            link = lambda p: f"<{base}?{urlencode(self.q | {'page': p})}>"
            h["link"] = f'{link(page + 1)}; rel="next", {link(last)}; rel="last"'
        self.send(200, chunk, h)


def make_server(port=8099, host="127.0.0.1") -> ThreadingHTTPServer:
    handler = type("H", (Handler,), {"state": State()})
    return ThreadingHTTPServer((host, port), handler)


if __name__ == "__main__":
    srv = make_server(int(sys.argv[1]) if len(sys.argv) > 1 else 8099)
    print(f"fake API on http://127.0.0.1:{srv.server_address[1]}  (SYNTHETIC DUMMY, PAGE_CAP={PAGE_CAP})", flush=True)
    srv.serve_forever()
