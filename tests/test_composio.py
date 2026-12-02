"""SYNTHETIC DUMMY 종단 간: Composio 로 연결하는 Slack·Notion·GitHub·Google Drive(docs/14). 실제 Composio·서비스가 아니다.

가짜 Composio 서버(이 파일의 FakeComposio, 실제 HTTP): 프로젝트 찾기·계정 목록·연결 주소·계정 상태·삭제·auth config·proxy.
proxy 는 Composio 처럼 서비스 토큰을 붙여 가짜 서비스 API(tests/dummy/fake_api.py)로 보낸다(Drive 는 이 파일의 가짜). 화면 쪽은 토큰을 모른다.
가짜 composio 명령(이 파일이 만드는 스크립트): login --no-wait·--poll·whoami·logout. DB 는 schema.sql 로 새로 만든 qi_test_connect.
오른쪽 위 Claude 로그인 버튼도 여기서 본다(가짜 claude 명령 tests/dummy/fake_claude.py).
"""
import json, os, re, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from conftest import ADMIN, ORIGIN, QINDEX, TEST_DB, fake_embed

sys.path.insert(0, str(QINDEX / "tests" / "dummy"))
import fake_api  # noqa: E402

import common, connect, export, search  # noqa: E402
from connectors import Notion, composio as composio_api  # noqa: E402

KEY = "uak_fake_secret_ganada_123"  # 가짜 composio login 이 쓰는 user API key. 응답·로그·DB 어디에도 나오면 안 된다
TOKENS = {"slack": "xoxp-dummy-ganada", "notion": "ntn_dummy_ganada", "github": "ghp_dummy_ganada", "googledrive": "ya29-dummy-drive"}
SECRETS = [KEY, *TOKENS.values()]
DOC = "application/vnd.google-apps.document"
DRIVE = [  # 가짜 내 드라이브: 최근에 바뀐 Google 문서 하나, 글로 못 읽는 PDF 하나
    {"id": "gdoc-ganada-0001", "name": "온보딩 가이드", "mimeType": DOC, "modifiedTime": "2099-01-01T00:00:00Z",
     "createdTime": "2026-11-01T00:00:00Z", "webViewLink": "https://docs.google.com/document/d/gdoc-ganada-0001", "owners": [{"displayName": "가나다"}]},
    {"id": "pdf-ganada-0001", "name": "계약서.pdf", "mimeType": "application/pdf", "modifiedTime": "2099-01-01T00:00:00Z"}]


LINEAR_TOOLS = {  # 가짜 Linear 도구: 읽기 하나, 쓰기 하나(답변은 쓰기를 못 불러야 한다)
    "LINEAR_LIST_ISSUES": {"slug": "LINEAR_LIST_ISSUES", "toolkit": {"slug": "linear"}, "tags": ["readOnlyHint"], "description": "List issues",
                           "input_parameters": {"properties": {"first": {"type": "integer"}}, "required": []}},
    "LINEAR_CREATE_ISSUE": {"slug": "LINEAR_CREATE_ISSUE", "toolkit": {"slug": "linear"}, "tags": ["createHint"], "description": "Create issue",
                            "input_parameters": {"properties": {"title": {"type": "string"}}, "required": ["title"]}},
}


class FakeComposio:
    """가짜 Composio 백엔드의 상태. accounts: id → {toolkit, status}. calls: 받은 (방식, 경로). proxied: proxy 로 보낸 요청."""

    def __init__(self, base: str):
        self.base, self.lock, self.n = base, threading.Lock(), 0
        self.accounts = {"ca_slack_korin": {"toolkit": "slack", "status": "ACTIVE", "team": "KORIN"},
                         "ca_slack_ganada": {"toolkit": "slack", "status": "ACTIVE", "team": "가나다테크"},
                         "ca_slack_old": {"toolkit": "slack", "status": "EXPIRED"},
                         "ca_notion": {"toolkit": "notion", "status": "ACTIVE"},
                         "ca_github": {"toolkit": "github", "status": "ACTIVE"},
                         "ca_linear": {"toolkit": "linear", "status": "ACTIVE"},  # 동기화하지 않고 답변이 실시간으로 읽는 서비스
                         "ca_figma_old": {"toolkit": "figma", "status": "EXPIRED"}}
        self.executed = []
        self.auth_configs = [{"id": "ac_slack", "toolkit": {"slug": "slack"}, "is_composio_managed": True, "status": "ENABLED"}]
        self.calls, self.proxied, self.created_configs = [], [], []

    def item(self, ca):
        a = self.accounts[ca]
        return {"id": ca, "status": a["status"], "toolkit": {"slug": a["toolkit"]}, "created_at": ca, "is_disabled": False}

    def upstream(self, method, url, headers, body):
        """Composio 가 연결한 계정의 토큰을 붙여 서비스로 보낸다. 실제 주소(slack.com 등)는 가짜 서버로 바꾼다."""
        for real, fake in (("https://slack.com/api", "/slack/api"), ("https://api.notion.com", "/notion"),
                           ("https://api.github.com", "/github")):
            url = url.replace(real, self.base + fake)
        if url.startswith(self.base + "/notion/v1/users/me"):
            return 200, {"bot": {"workspace_name": "가나다 위키", "owner": {"user": {"name": "가나다"}}}}, {}
        if "github" in url and "ganada-tech/locked" in url:
            return 403, {"message": "Although you appear to have the correct authorization credentials, the `ganada-tech` "
                                    "organization has enabled OAuth App access restrictions"}, {}
        if url.startswith("https://www.googleapis.com/drive/v3/"):
            return self.drive(url)
        r = httpx.request(method, url, headers=headers, json=body, timeout=30)
        try:
            data = r.json()
        except ValueError:
            data = r.text
        return r.status_code, data, dict(r.headers)

    def drive(self, url):
        u = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/drive/v3/about":
            return 200, {"user": {"emailAddress": "dev@ganada.io"}}, {}
        if u.path == "/drive/v3/files":
            assert "'me' in owners" in q["q"], q  # 내 드라이브 전체(root)는 폴더를 걷지 않고 한 번에 찾는다
            since = re.search(r"modifiedTime > '([^']+)'", q["q"])[1]
            return 200, {"files": [f for f in DRIVE if f["modifiedTime"] > since]}, {}
        if u.path.endswith("/export"):
            return 200, "온보딩 첫 주에는 VPN 신청과 사내 위키 권한 요청을 먼저 한다.", {"content-type": "text/plain"}
        return 404, {"error": {"message": "File not found"}}, {}


def make_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.fake = None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_DELETE(self):
        self.handle_any("DELETE")

    def handle_any(self, method):
        f: FakeComposio = self.server.fake
        u = urlsplit(self.path)
        path, q = u.path.removeprefix("/api/v3.1"), {k: v[0] for k, v in parse_qs(u.query).items()}
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        f.calls.append((method, path))
        if self.headers.get("x-user-api-key") != KEY or self.headers.get("x-org-id") != "ok_ganada":
            return self.send(401, {"error": {"message": "Invalid API key", "status": 401}})
        if path == "/org/consumer/project/resolve":
            return self.send(200, {"project_nano_id": "pr_ganada", "consumer_user_id": "consumer-ganada"})
        if self.headers.get("x-project-id") != "pr_ganada":
            return self.send(400, {"error": {"message": "project required"}})
        with f.lock:
            if path == "/connected_accounts" and method == "GET":
                assert q["user_ids"] == "consumer-ganada"
                return self.send(200, {"items": [f.item(ca) for ca, a in f.accounts.items()
                                                 if q.get("toolkit_slugs") in (None, a["toolkit"])]})
            m = re.fullmatch(r"/toolkits/(\w+)", path)
            if m:
                return self.send(200, {"slug": m[1], "name": m[1].title(), "meta": {"logo": f"https://logos.composio.test/{m[1]}"}})
            if path == "/toolkits":  # 서비스 추가 검색: jira 는 Composio 관리 OAuth 가 없어 화면에 안 나와야 한다
                return self.send(200, {"items": [{"slug": t, "name": t.title(), "composio_managed_auth_schemes": m, "meta": {"description": f"{t} 설명"},
                                                   "deprecated": {"toolkitId": "x"}}
                                                 for t, m in (("linear", ["OAUTH2"]), ("jira", [])) if q["search"] in t]})
            if path == "/tools":
                return self.send(200, {"items": [x for x in LINEAR_TOOLS.values() if x["toolkit"]["slug"] == q["toolkit_slug"]
                                                 and q.get("tags", "") in x["tags"]]})
            m = re.fullmatch(r"/tools/(\w+)", path)
            if m and method == "GET":
                return self.send(200, LINEAR_TOOLS[m[1]]) if m[1] in LINEAR_TOOLS else self.send(404, {"error": {"message": "Tool not found"}})
            m = re.fullmatch(r"/connected_accounts/(ca_\w+)", path)
            if m:
                if m[1] not in f.accounts:
                    return self.send(404, {"error": {"message": "Connected account not found"}})
                if method == "DELETE":
                    del f.accounts[m[1]]
                    return self.send(200, {"success": True})
                return self.send(200, f.item(m[1]))
            if path == "/auth_configs" and method == "GET":
                return self.send(200, {"items": [x for x in f.auth_configs if x["toolkit"]["slug"] == q.get("toolkit_slug")]})
            if path == "/auth_configs" and method == "POST":
                ac = {"id": f"ac_{body['toolkit']['slug']}", "toolkit": body["toolkit"], "is_composio_managed": True, "status": "ENABLED"}
                f.auth_configs.append(ac)
                f.created_configs.append(body)
                return self.send(201, {"auth_config": {"id": ac["id"]}})
            if path == "/connected_accounts/link":
                ac = next(x for x in f.auth_configs if x["id"] == body["auth_config_id"])
                f.n += 1
                ca = f"ca_new{f.n}"
                f.accounts[ca] = {"toolkit": ac["toolkit"]["slug"], "status": "INITIALIZING", "team": "가나다테크",
                                  "callback": body["callback_url"]}
                return self.send(201, {"redirect_url": f"https://connect.composio.test/link/lk_{f.n}", "connected_account_id": ca})
        m = re.fullmatch(r"/tools/execute/(\w+)", path)
        if m and m[1] != "proxy":
            f.executed.append((m[1], body["connected_account_id"], body["arguments"]))
            return self.send(200, {"successful": True, "error": None, "data": {"issues": [{"title": "온보딩 개선", "state": "Todo"}]}})
        if path == "/tools/execute/proxy":
            a = f.accounts.get(body["connected_account_id"])
            if not a or a["status"] != "ACTIVE" or body["user_id"] != "consumer-ganada":
                return self.send(400, {"error": {"message": "Connected account is not active"}})
            headers = {x["name"]: x["value"] for x in body.get("parameters") or [] if x["type"] == "header"}
            assert not any(k.lower() == "authorization" for k in headers), headers  # 커넥터의 가짜 토큰을 보내지 않는다
            f.proxied.append((body["method"], body["endpoint"]))
            team = a.get("team")
            status, data, h = f.upstream(body["method"], body["endpoint"], headers | {"Authorization": f"Bearer {TOKENS[a['toolkit']]}"},
                                         body.get("body"))
            if body["endpoint"].endswith("auth.test") and team:
                data = data | {"team": team}  # 계정마다 다른 워크스페이스(고르는 화면 이름)
            return self.send(200, {"data": data, "status": status, "headers": h | {"content-encoding": "gzip"}})
        self.send(404, {"error": {"message": f"unknown fake route {path}"}})


CLI = '''#!{py}
import json, os, sys
d = os.environ["QI_COMPOSIO_DIR"]
f, gate = os.path.join(d, "user_data.json"), os.path.join(d, "gate")
a = sys.argv[1:]
if a[:1] == ["whoami"]:
    if not os.path.exists(f):
        print("Not logged in", file=sys.stderr); sys.exit(1)
    print(json.dumps({{"account_type": "human", "email": "dev@ganada.io", "current_org_name": "ganada_workspace"}}))
elif a[:2] == ["login", "--no-wait"]:
    if not os.path.exists(f):
        print("Open this URL in your browser to log in:\\n\\n  https://dashboard.composio.dev/?cliKey=fake-cli-key\\n")
elif a[:2] == ["login", "--poll"]:
    import time
    while not os.path.exists(gate):
        time.sleep(0.05)
    ans = open(gate).read(); os.remove(gate)
    if ans != "ok":
        print("Login failed", file=sys.stderr); sys.exit(2)
    open(f, "w").write(json.dumps({{"api_key": "{key}", "org_id": "ok_ganada"}}))
elif a[:1] == ["logout"]:
    assert "-y" in a
    if os.path.exists(f): os.remove(f)
'''


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    try:
        admin = psycopg.connect(ADMIN, autocommit=True, connect_timeout=2)
    except Exception as e:
        pytest.skip(f"qindex DB(5435)에 닿지 않음: {type(e).__name__}")
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {TEST_DB}")
    with psycopg.connect(common.DSN, autocommit=True) as c:
        c.execute((QINDEX / "schema.sql").read_text())
    tmp = tmp_path_factory.mktemp("composio")
    cfg = Path(os.environ["QI_CONFIG_DIR"])
    (cfg / "connections.json").unlink(missing_ok=True)
    api = fake_api.make_server(0)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{api.server_address[1]}"
    srv = make_server()
    srv.fake = fake = FakeComposio(base)
    home = tmp / "composio-home"
    home.mkdir()
    cli = tmp / "composio"
    cli.write_text(CLI.format(py=sys.executable, key=KEY))
    cli.chmod(0o700)
    mp = pytest.MonkeyPatch()
    mp.setenv("QI_COMPOSIO_DIR", str(home))
    mp.setenv("QI_COMPOSIO", str(cli))
    mp.setattr(composio_api, "BASE", f"http://127.0.0.1:{srv.server_address[1]}")
    composio_api._PROJECT.clear()
    for k, v in fake_api.env_for(base).items():  # 커넥터가 부르는 주소는 가짜 서비스(가짜 Composio 가 토큰을 붙여 보낸다)
        if k.endswith("_API_BASE"):
            mp.setenv(k, v)
    mp.setattr(connect, "LIVE_DB", TEST_DB)
    mp.setattr(common, "embed", fake_embed)
    mp.setattr(search, "voyage_rerank", lambda *a, **k: None)
    mp.setattr(export, "CHANNELS", {"C0GND0DEV": "dev-backend", "C0GND0INC": "incident"})
    mp.setitem(connect.PROVIDERS["slack"], "snapshot", {"C0GND0INC"})
    mp.setattr(Notion, "min_interval", 0)
    import web
    from starlette.testclient import TestClient
    seen = []
    client = TestClient(web.app, base_url=ORIGIN, follow_redirects=False)
    client.event_hooks = {"response": [lambda r: (r.read(), seen.append(r))]}
    yield {"client": client, "fake": fake, "home": home, "cfg": cfg, "seen": seen, "tmp": tmp}
    mp.undo()
    composio_api._PROJECT.clear()
    (cfg / "connections.json").unlink(missing_ok=True)
    srv.shutdown()
    api.shutdown()
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.close()


def db():
    return psycopg.connect(common.DSN, autocommit=True)


def st(env, p) -> dict:
    return next(x for x in env["client"].get("/api/connections").json()["providers"] if x["name"] == p)


def post(env, p, action, body=None) -> httpx.Response:
    return env["client"].post(f"/api/connections/{p}/{action}", json=body or {})


def until(get, ok, what="조건"):
    for _ in range(600):
        if ok(x := get()):
            return x
        time.sleep(0.05)
    raise AssertionError(f"30초 안에 {what} 이 안 됨: {x}")


def idle(env, p) -> dict:
    return until(lambda: st(env, p), lambda s: not connect.RUNNING, "동기화 끝")


def sync(env, p) -> dict:
    idle(env, p)
    r = post(env, p, "sync")
    assert r.status_code == 200, r.text
    return until(lambda: st(env, p), lambda s: not s["syncing"], "동기화 끝")


def hit(query, source, title) -> bool:
    return any(h["source"] == source and h["title"].startswith(title) for h in search.search(query, k=5, cfg=search.PROD)["results"])


def test_composio_login_logout(env):
    """오른쪽 위 Composio 버튼: 로그인 전에는 서비스 연결이 막히고, 수정하지 않은 composio login 을 띄워 승인되면 로그인된다."""
    c = env["client"]
    a = c.get("/api/composio").json()
    assert a == {"installed": True, "logged_in": False, "email": None, "org": None, "login": None}
    assert c.get("/api/connections").json()["composio"] is False
    r = post(env, "slack", "connect")
    assert r.status_code == 400 and "Composio 로그인" in r.json()["error"]
    assert c.get("/api/connections/slack/accounts").status_code == 400

    gate = env["home"] / "gate"
    assert c.post("/api/composio/login", json={}).status_code == 200
    a = until(lambda: c.get("/api/composio").json(), lambda a: (a["login"] or {}).get("url"), "로그인 주소")
    assert a["login"]["running"] and a["login"]["url"] == "https://dashboard.composio.dev/?cliKey=fake-cli-key"
    assert c.post("/api/composio/login", json={}).status_code == 409  # 하나만
    gate.write_text("no")
    a = until(lambda: c.get("/api/composio").json(), lambda a: not a["login"]["running"], "실패")
    assert "로그인 실패" in a["login"]["error"] and not a["logged_in"]
    assert c.post("/api/composio/login", json={}).status_code == 200
    until(lambda: c.get("/api/composio").json(), lambda a: (a["login"] or {}).get("url"), "로그인 주소")
    assert c.post("/api/composio/cancel", json={}).status_code == 200
    a = until(lambda: c.get("/api/composio").json(), lambda a: not a["login"]["running"], "취소")
    assert "취소" in a["login"]["error"]
    assert c.post("/api/composio/login", json={}).status_code == 200
    until(lambda: c.get("/api/composio").json(), lambda a: (a["login"] or {}).get("url"), "로그인 주소")
    gate.write_text("ok")
    a = until(lambda: c.get("/api/composio").json(), lambda a: a["logged_in"] and not a["login"], "로그인")
    assert a == {"installed": True, "logged_in": True, "email": "dev@ganada.io", "org": "ganada_workspace", "login": None}
    r = c.post("/api/composio/login", json={})
    assert r.status_code == 400 and "로그아웃" in r.json()["error"]  # 계정을 바꾸려면 로그아웃 → 로그인
    assert c.post("/api/composio/logout", json={}).json()["logged_in"] is False
    assert not (env["home"] / "user_data.json").exists()
    (env["home"] / "user_data.json").write_text(json.dumps({"api_key": KEY, "org_id": "ok_ganada"}))  # 다음 시험은 로그인된 채로
    assert c.get("/api/connections").json()["composio"] is True


CASES = {  # 서비스: (고를 계정, 범위, 질의, 기대 소스, 기대 제목 앞부분)
    "slack": ("ca_slack_ganada", "general", "PG_CONN_TIMEOUT pool exhausted", "slack/dev-backend", "settlement-worker 에서 `PG_CONN_TIMEOUT"),
    "notion": ("ca_notion", None, "배포 롤백 절차", "notion/가나다 위키", "배포 런북 (Deploy Runbook)"),
    "github": ("ca_github", "ganada-tech/billing-api", "ERR-5031", "github/ganada-tech/billing-api", "ganada-tech/billing-api README"),
}


@pytest.mark.parametrize("p", list(CASES))
def test_pick_existing_account_sync_search(env, p):
    """연결 → Composio 에 있는 계정 고르기(승인 화면 없음) → 동기화(REST 커넥터가 proxy 로) → 검색."""
    ca, scope, query, source, title = CASES[p]
    choices = env["client"].get(f"/api/connections/{p}/accounts").json()
    assert ca in [x["id"] for x in choices]
    if p == "slack":  # 쓸 수 없는(EXPIRED) 계정은 빼고, 워크스페이스 이름으로 고르게 한다
        assert [x["label"] for x in choices] == ["KORIN", "가나다테크"] or sorted(x["label"].split(" · ")[0] for x in choices) == ["KORIN", "가나다테크"]
        assert "ca_slack_old" not in [x["id"] for x in choices]
    assert post(env, p, "use", {"account": "ca_slack_old" if p == "slack" else "nope"}).status_code == 400
    r = post(env, p, "use", {"account": ca})
    assert r.status_code == 200, r.text
    s = st(env, p)
    assert s["connected"] and s["kind"] == "composio" and s["reauth"] is None and (s["account"] or s["workspace"])
    rec = connect.read_json("connections.json")[p]
    assert rec["account_id"] == ca and rec["created_here"] is False and "access_token" not in rec
    first = idle(env, p)["last_sync"]  # 연결하면 서버가 바로 첫 동기화를 한다(누르지 않아도)
    assert first and first["at"] > rec["connected_at"], first
    if p == "github":  # 범위를 고른 적이 없으면 최근 push 한 저장소 5개
        assert len(rec["scope"]) == 5 and rec["scope"][0] == "ganada-tech/billing-api"
    if scope:
        assert post(env, p, "scope", {"scope": scope}).status_code == 200
    s = sync(env, p)
    assert s["last_sync"]["error"] is None and s["last_sync"]["calls"] > 0, s["last_sync"]
    assert (first["documents"] or 0) + s["last_sync"]["documents"] > 0, (first, s["last_sync"])  # 첫 동기화가 먼저 받았을 수 있다
    assert hit(query, source, title), [(h["source"], h["title"]) for h in search.search(query, k=5, cfg=search.PROD)["results"]]
    with db() as c:
        assert c.execute("SELECT count(*) FROM chunks ch JOIN documents d ON d.id = ch.document_id "
                         "WHERE d.metadata->>'connector' = %s AND ch.embedding IS NULL", (p,)).fetchone()[0] == 0


def test_cursor_handoff_from_old_routes(env):
    """예전 경로(Claude Code Slack·Notion MCP)의 커서를 이어 받는다: 같은 메시지를 두 번 받지 않고, 끝내지 못한 표시(pending)는 버린다."""
    assert post(env, "slack", "scope", {"scope": ""}).status_code == 200  # 앞 시험이 더한 general 은 예전 커서에 없다
    with db() as c:
        c.execute("DELETE FROM cursors WHERE source IN ('slack', 'notion')")
        c.execute("INSERT INTO cursors(source, cursor) VALUES ('slack:claude-code', %s), ('notion:dcr', %s)",
                  (Jsonb({"C0GND0DEV": "4102444800.000000", "pending": {"C0GND0DEV": "1"}}), Jsonb({"workspace": "2099-01-01T00:00:00+00:00"})))
        before = c.execute("SELECT count(*) FROM documents").fetchone()[0]
    s = sync(env, "slack")
    assert s["last_sync"]["error"] is None and s["last_sync"]["documents"] == 0, s["last_sync"]  # DEV 는 2100년 이후만, INC 는 FREEZE 이후만
    assert sync(env, "notion")["last_sync"]["documents"] == 0
    with db() as c:
        cur = c.execute("SELECT cursor FROM cursors WHERE source='slack'").fetchone()[0]
        assert "pending" not in cur and cur["C0GND0DEV"] == "4102444800.000000"
        assert cur["C0GND0INC"] == f"{export.FREEZE.timestamp():.6f}"  # 스냅샷 채널은 FREEZE 이후만
        assert c.execute("SELECT count(*) FROM documents").fetchone()[0] == before


def test_new_account_link_cancel_disconnect(env, monkeypatch):
    """새 계정: 연결 주소를 바로 돌려주고(화면이 그리로 간다), 승인되면 연결된다. 취소·시간 초과면 만들다 만 계정을 지운다.
    이 화면에서 만든 계정은 끊을 때 Composio 에서도 지우고, 고른 계정은 남긴다."""
    f = env["fake"]
    f.accounts = {k: v for k, v in f.accounts.items() if v["toolkit"] != "googledrive"}
    assert env["client"].get("/api/connections/gdrive/accounts").json() == []
    r = post(env, "gdrive", "connect")
    assert r.status_code == 200, r.text
    lg = next(x for x in r.json()["providers"] if x["name"] == "gdrive")["login"]
    assert lg["running"] and lg["url"].startswith("https://connect.composio.test/link/")
    assert f.created_configs == [{"toolkit": {"slug": "googledrive"}, "auth_config": {"type": "use_composio_managed_auth", "name": "qindex"}}]
    ca = next(k for k, v in f.accounts.items() if v["toolkit"] == "googledrive")
    assert f.accounts[ca]["callback"] == f"{ORIGIN}/?connect=gdrive"
    assert post(env, "gdrive", "connect").status_code == 409  # 하나만
    assert post(env, "gdrive", "cancel").status_code == 200
    s = until(lambda: st(env, "gdrive"), lambda s: not s["login"]["running"], "취소")
    assert "취소" in s["login"]["error"] and not s["connected"] and ca not in f.accounts

    monkeypatch.setattr(connect, "LOGIN_TIMEOUT", 0.3)
    post(env, "gdrive", "connect")
    s = until(lambda: st(env, "gdrive"), lambda s: not s["login"]["running"], "시간 초과")
    assert "10분" in s["login"]["error"] and not any(v["toolkit"] == "googledrive" for v in f.accounts.values())
    monkeypatch.setattr(connect, "LOGIN_TIMEOUT", 600)

    post(env, "gdrive", "connect")
    ca = next(k for k, v in f.accounts.items() if v["toolkit"] == "googledrive")
    f.accounts[ca]["status"] = "ACTIVE"  # 사용자가 Composio 연결 화면에서 승인했다
    s = until(lambda: st(env, "gdrive"), lambda s: s["connected"] and not (s["login"] or {}).get("running"), "연결")
    assert s["account"] == "dev@ganada.io" and s["scope"] == ["root"]  # 범위가 없으면 내 드라이브 전체
    s = idle(env, "gdrive")  # 승인되면 서버가 바로 받는다(화면이 다른 곳에 가 있어도)
    assert s["last_sync"]["documents"] == 1 and "PDF" in s["last_sync"]["warning"] and s["last_sync"]["calls"] == 2, s["last_sync"]
    assert hit("VPN 신청 사내 위키 권한", "gdrive", "온보딩 가이드")
    assert connect.read_json("connections.json")["gdrive"]["created_here"] is True
    assert post(env, "gdrive", "disconnect").status_code == 200
    assert ca not in f.accounts and connect.read_json("connections.json")["gdrive"] == {"scope": ["root"]}
    assert post(env, "notion", "disconnect").status_code == 200  # 고른 계정: Composio 에는 남는다
    assert "ca_notion" in f.accounts
    assert post(env, "notion", "use", {"account": "ca_notion"}).status_code == 200
    idle(env, "notion")


def test_check_reauth_and_errors(env):
    """패널을 열 때 확인: Composio 에서 만료·삭제된 연결은 "다시 연결 필요"가 되고 모두 동기화에서 빠진다. 403 은 알아볼 문구로."""
    f, c = env["fake"], env["client"]
    n = len(f.calls)
    for _ in range(3):
        c.get("/api/connections")
    assert len(f.calls) == n  # status() 는 1초마다 불려 Composio 를 부르지 않는다
    f.accounts["ca_github"]["status"] = "EXPIRED"
    post(env, "all", "check")
    assert "EXPIRED" in st(env, "github")["reauth"] and st(env, "slack")["reauth"] is None
    f.accounts["ca_github"]["status"] = "ACTIVE"
    post(env, "all", "check")
    assert st(env, "github")["reauth"] is None
    gone = f.accounts.pop("ca_notion")
    post(env, "all", "check")
    assert "지워졌어요" in st(env, "notion")["reauth"]
    s = sync(env, "notion")
    assert "다시 연결" in s["reauth"]  # proxy 가 거절해도 같은 표시
    f.accounts["ca_notion"] = gone
    post(env, "all", "check")
    assert st(env, "notion")["reauth"] is None

    assert post(env, "github", "scope", {"scope": "ganada-tech/locked"}).status_code == 200
    s = sync(env, "github")
    assert "Third-party access" in s["last_sync"]["error"] and s["reauth"] is None  # 다시 연결로는 안 풀린다
    # 막힌 저장소가 하나 섞여 있으면 그것만 건너뛰고 나머지는 받는다(동기화 성공 + 경고)
    assert post(env, "github", "scope", {"scope": "ganada-tech/billing-api, ganada-tech/locked"}).status_code == 200
    s = sync(env, "github")
    w = s["last_sync"]["warning"] or ""
    assert s["last_sync"]["error"] is None and "건너뛰었어요: ganada-tech/locked" in w and "Third-party access" in w
    assert post(env, "github", "scope", {"scope": "ganada-tech/billing-api"}).status_code == 200

    data = json.loads((env["home"] / "user_data.json").read_text())
    composio_api._PROJECT.clear()
    (env["home"] / "user_data.json").write_text(json.dumps(data | {"api_key": "uak_revoked"}))
    try:
        s = sync(env, "github")
        assert "Composio" in s["reauth"], s
    finally:
        (env["home"] / "user_data.json").write_text(json.dumps(data))
        composio_api._PROJECT.clear()
    post(env, "all", "check")
    assert st(env, "github")["reauth"] is None


def test_retired_records_are_dropped(env):
    """예전 연결 방식(Claude Code Slack, gh 기기 로그인 등)의 기록은 지워져 "연결 안 됨"으로 보인다(범위는 남는다). 받은 문서는 그대로다."""
    idle(env, "slack")  # 앞 시험의 백그라운드 동기화가 끝나며 last_sync 를 쓰지 않게
    with connect.connections() as d:
        saved = d["slack"]
        d["slack"] = {"kind": "claude-code", "connected_at": "2026-11-20T00:00:00+00:00", "scope": ["C0EXTRA"], "account": "옛 계정"}
    try:
        s = st(env, "slack")
        assert not s["connected"] and s["reauth"] is None and s["account"] is None and s["scope"] == ["C0EXTRA"]
        assert connect.read_json("connections.json")["slack"] == {"scope": ["C0EXTRA"]}
        assert s["searchable"] > 0
    finally:
        with connect.connections() as d:
            d["slack"] = saved


def test_auto_turn_all(env):
    """자동 동기화 한 차례 = 모두 동기화(연결됐고 다시 연결할 필요가 없는 것). 다른 동기화 중이면 건너뛴다."""
    def stamps():
        return {p: (st(env, p)["last_sync"] or {}).get("at") for p in ("slack", "notion", "github")}

    def turn(wait=True):
        with connect.connections() as d:
            d[connect.AUTO] = (d.get(connect.AUTO) or {}) | {"next_at": 0}
        connect.auto_turn()
        if wait:
            until(lambda: connect.RUNNING, lambda r: not r, "자동 동기화 끝")
        return env["client"].get("/api/connections").json()["auto"]

    before = stamps()
    a = turn()
    assert a["skipped"] == [] and a["interval"] == connect.AUTO_INTERVAL
    assert all(stamps()[p] != before[p] for p in before)
    connect.RUNNING.add("busy")
    try:
        a = turn(wait=False)
    finally:
        connect.RUNNING.discard("busy")
    assert "진행 중" in a["skipped"][0]


def test_composio_services_mirror_and_add(env):
    """패널 아래 목록 = Composio 에 연결된 서비스 전부(동기화 안 하는 Linear 포함, 만료된 Figma 는 다시 연결). 서비스 추가는 관리 OAuth 가 있는 것만."""
    c = env["client"]
    by = {x["toolkit"]: x for x in c.get("/api/composio/services").json()}
    assert by["linear"] == {"toolkit": "linear", "name": "Linear", "logo": "https://logos.composio.test/linear", "status": "ACTIVE",
                            "accounts": 1, "sync": None}
    assert by["slack"]["sync"] == "slack" and by["slack"]["accounts"] >= 2
    assert by["figma"]["status"] == "EXPIRED"
    assert not any(x["status"] == "INITIALIZING" for x in by.values())
    assert [h["toolkit"] for h in c.get("/api/composio/toolkits?q=i").json()] == ["linear"]
    r = c.post("/api/composio/link", json={"toolkit": "figma"})
    assert r.status_code == 200 and r.json()["url"].startswith("https://connect.composio.test/link/")
    ca = next(k for k, a in env["fake"].accounts.items() if a["toolkit"] == "figma" and a["status"] == "INITIALIZING")
    assert env["fake"].accounts[ca]["callback"] == f"{ORIGIN}/?connect=figma"
    env["fake"].accounts.pop(ca)
    assert c.post("/api/composio/link", json={"toolkit": "../x"}).status_code == 400
    assert c.post("/api/composio/link", content="{}").status_code == 415


def test_answer_reads_live_services_read_only(env):
    """답변 도구 app_tools·app_run: Composio 에 연결된 서비스를 그때그때 읽는다. 쓰기 도구는 이름을 알아도 막는다."""
    import agent
    from datetime import date
    live, names = agent.live_services(connect)
    assert live["linear"] == "ca_linear" and names["linear"] == "Linear" and "figma" not in live
    assert "LINEAR" not in agent.APPS.format(names="")  # 서비스 목록은 실행 때 채운다
    with db() as conn:
        t = agent.Turn(conn, date.today())
        t.live, t.live_names = live, names
        out, err = t.call("app_tools", {"service": "linear"})
        assert not err and "LINEAR_LIST_ISSUES" in out and "CREATE" not in out and "first(integer)" in out
        out, err = t.call("app_run", {"tool": "LINEAR_LIST_ISSUES", "arguments": {"first": 5}})
        assert not err and "온보딩 개선" in out
        out, err = t.call("app_run", {"tool": "LINEAR_CREATE_ISSUE", "arguments": {"title": "x"}})
        assert err and "읽기 전용" in out
        out, err = t.call("app_tools", {"service": "jira"})
        assert err and "linear" in out
        assert t.call("app_run", {"tool": "lower_case", "arguments": {}})[1]
    assert env["fake"].executed == [("LINEAR_LIST_ISSUES", "ca_linear", {"first": 5})]


def test_claude_login_button(env, monkeypatch):
    """상단 'Claude 로그인': 수정하지 않은 claude auth login·logout 을 띄운다. 계정 정보는 간단히(조직 ID 같은 값은 내보내지 않는다)."""
    c, auth = env["client"], env["tmp"] / "claude-auth.json"
    cli = env["tmp"] / "claude"
    cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{QINDEX / "tests" / "dummy" / "fake_claude.py"}" "$@"\n')
    cli.chmod(0o700)
    monkeypatch.setenv("QI_CLAUDE", str(cli))
    auth.write_text(json.dumps({"loggedIn": False}))
    monkeypatch.setenv("FAKE_CLAUDE_AUTH", str(auth))
    gate = auth.with_name(auth.name + ".gate")
    wait = lambda ok: next((a for _ in range(600) if ok(a := c.get("/api/claude").json()) or time.sleep(0.05)), None)
    a = c.get("/api/claude").json()
    out = {"installed": True, "logged_in": False, "plan": None, "email": None, "org": None, "method": None, "expires_at": None, "login": None}
    assert a == out
    assert c.post("/api/claude/login", content="{}").status_code == 415  # JSON 본문만
    assert c.post("/api/claude/login", json={}).status_code == 200
    a = wait(lambda a: (a["login"] or {}).get("url"))
    # 출력의 수동 주소(코드 붙여넣기)가 아니라 BROWSER 로 연 localhost 콜백 주소: 승인하면 바로 로그인된다
    assert a["login"]["running"] and a["login"]["url"] == "https://claude.com/cai/oauth/authorize?redirect_uri=http%3A%2F%2Flocalhost%3A1%2Fcallback&fake"
    assert c.post("/api/claude/login", json={}).status_code == 409  # 하나만
    gate.write_text("no")
    a = wait(lambda a: not a["login"]["running"])
    assert "로그인 실패" in a["login"]["error"] and not a["logged_in"]
    assert c.post("/api/claude/login", json={}).status_code == 200
    wait(lambda a: (a["login"] or {}).get("url"))
    assert c.post("/api/claude/cancel", json={}).status_code == 200
    a = wait(lambda a: not a["login"]["running"])
    assert "취소" in a["login"]["error"]
    assert c.post("/api/claude/login", json={}).status_code == 200
    wait(lambda a: (a["login"] or {}).get("url"))
    gate.write_text("ok")
    a = wait(lambda a: a["logged_in"] and not a["login"])
    assert a == out | {"logged_in": True, "plan": "max", "email": "dev@ganada.io", "org": "가나다", "method": "claude.ai",
                       "expires_at": "2026-12-11T00:00:00Z"}
    assert "org-secret-id" not in c.get("/api/claude").text
    assert c.post("/api/claude/login", json={}).status_code == 200  # 다른 계정으로 로그인 중에는 로그아웃을 막는다
    wait(lambda a: (a["login"] or {}).get("url"))
    assert c.post("/api/claude/logout", json={}).status_code == 409
    assert c.post("/api/claude/cancel", json={}).status_code == 200
    wait(lambda a: not a["login"]["running"])
    assert c.post("/api/claude/logout", json={}).json() == out  # 로그아웃하면 지난 실패 문구도 지운다
    assert c.post("/api/claude/nope", json={}).status_code == 404
    monkeypatch.setenv("QI_CLAUDE", "/nonexistent/qi-test-claude")  # 이 시험 안에서만(env 는 모듈 공용)
    assert c.get("/api/claude").json()["installed"] is False


def test_no_secrets(env, capfd):
    out, err = capfd.readouterr()
    texts = [out, err] + [r.text + json.dumps(dict(r.headers)) for r in env["seen"]]
    texts.append((env["cfg"] / "connections.json").read_text())  # 이 앱은 Composio 키·서비스 토큰을 저장하지 않는다
    with db() as c:
        texts += [b for (b,) in c.execute("SELECT body || title || metadata::text FROM documents")]
    leaked = [s for s in SECRETS for t in texts if s in t]
    assert not leaked, leaked
