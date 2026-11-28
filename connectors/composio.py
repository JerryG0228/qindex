"""Composio: 학습자 본인의 Composio 계정(이 Mac 의 `composio login`)으로 서비스 API 를 부른다. docs/14-composio.md
서비스 연결(OAuth)은 Composio 가 맡고, 이 앱은 토큰을 보지 않는다. REST 커넥터(Slack·Notion·GitHub·Drive)는 그대로 두고
HTTP 만 Transport 가 Composio proxy(/tools/execute/proxy)로 돌린다. 계정 키는 `composio login` 이 쓴 user_data.json 에서 읽는다.
"""
import json, os
from pathlib import Path

import httpx


BASE = os.environ.get("COMPOSIO_BASE") or "https://backend.composio.dev"
DROP = {"host", "authorization", "accept-encoding", "connection", "user-agent", "content-length", "content-type"}
_PROJECT: dict[str, tuple[str, str]] = {}  # 키 → (프로젝트, 사용자). 프로세스 메모리만


class Unauthorized(Exception):
    """Composio 가 키를 거절했다(401·403): 다시 로그인해야 한다."""


class NotLoggedIn(Exception):
    pass


def home() -> Path:
    return Path(os.environ.get("QI_COMPOSIO_DIR") or Path.home() / ".composio")


def creds() -> dict | None:
    """`composio login` 이 저장한 user API key 와 조직. 없으면 None."""
    try:
        d = json.loads((home() / "user_data.json").read_text())
    except (OSError, ValueError):
        return None
    return d if d.get("api_key") and d.get("org_id") else None


class Composio:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        c = creds()
        if not c:
            raise NotLoggedIn("Composio 로그인이 필요해요.")
        self.key = c["api_key"]
        self.http = httpx.Client(base_url=f"{BASE}/api/v3.1", timeout=60, transport=transport,
                                 headers={"x-user-api-key": c["api_key"], "x-org-id": c["org_id"]})
        if self.key not in _PROJECT:
            # shortcut: CLI 가 쓰는 "나로 연결" 프로젝트를 찾는 API 라 공개 문서에 없다(CLI 0.6.4 에서 확인). 바뀌면 여기만 고친다
            j = self.call("POST", "/org/consumer/project/resolve", json={})
            _PROJECT[self.key] = (j["project_nano_id"], j["consumer_user_id"])
        project, self.user = _PROJECT[self.key]
        self.http.headers["x-project-id"] = project

    def call(self, method: str, path: str, **kw) -> dict:
        try:
            r = self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise RuntimeError(f"Composio 에 닿지 못했어요({type(e).__name__}).") from None
        try:
            j = r.json()
        except ValueError:
            j = {}
        if r.status_code >= 400:
            msg = ((j.get("error") or {}).get("message") or f"HTTP {r.status_code}")[:200]
            if r.status_code in (401, 403):
                raise Unauthorized(f"Composio: {msg}")
            raise RuntimeError(f"Composio: {msg}")
        return j

    def accounts(self, toolkit: str | None = None) -> list[dict]:
        """그 서비스(없으면 모든 서비스)에 연결해 둔 계정(최근 것 먼저)."""
        q = {"user_ids": self.user, "limit": 200} | ({"toolkit_slugs": toolkit} if toolkit else {})
        j = self.call("GET", "/connected_accounts", params=q)
        items = [x for x in j.get("items") or [] if not x.get("is_disabled")]
        return sorted(items, key=lambda x: x.get("created_at") or "", reverse=True)

    def account(self, ca: str) -> dict:
        return self.call("GET", f"/connected_accounts/{ca}")

    def auth_config(self, toolkit: str) -> str:
        """Composio 가 관리하는 OAuth 앱 설정. 없으면 만든다(앱 등록 없이 연결)."""
        j = self.call("GET", "/auth_configs", params={"toolkit_slug": toolkit, "limit": 50})
        for x in j.get("items") or []:
            if x.get("is_composio_managed") and x.get("status") == "ENABLED" and (x.get("toolkit") or {}).get("slug") == toolkit:
                return x["id"]
        return self.call("POST", "/auth_configs", json={"toolkit": {"slug": toolkit},
                                                        "auth_config": {"type": "use_composio_managed_auth", "name": "qindex"}})["auth_config"]["id"]

    def link(self, toolkit: str, callback: str) -> tuple[str, str]:
        """새 계정 연결 주소(10분 유효)와 만들어질 계정 id."""
        j = self.call("POST", "/connected_accounts/link",
                      json={"auth_config_id": self.auth_config(toolkit), "user_id": self.user, "callback_url": callback})
        return j["redirect_url"], j["connected_account_id"]

    def toolkit(self, slug: str) -> dict:
        return self.call("GET", f"/toolkits/{slug}")

    def toolkits(self, query: str) -> list[dict]:
        return self.call("GET", "/toolkits", params={"search": query, "limit": 12}).get("items") or []

    def tools(self, toolkit: str, query: str | None, limit: int) -> list[dict]:
        """그 서비스의 읽기 전용 도구(readOnlyHint). query 가 있으면 Composio 검색 순."""
        q = {"toolkit_slug": toolkit, "tags": "readOnlyHint", "limit": limit} | ({"search": query} if query else {})
        return self.call("GET", "/tools", params=q).get("items") or []

    def tool(self, slug: str) -> dict:
        return self.call("GET", f"/tools/{slug}")

    def execute(self, ca: str, slug: str, arguments: dict) -> dict:
        return self.call("POST", f"/tools/execute/{slug}", json={"connected_account_id": ca, "user_id": self.user, "arguments": arguments})

    def delete(self, ca: str):
        self.call("DELETE", f"/connected_accounts/{ca}")

    def proxy(self, ca: str, method: str, endpoint: str, body=None, headers: dict | None = None) -> dict:
        b = {"connected_account_id": ca, "user_id": self.user, "endpoint": endpoint, "method": method,
             "parameters": [{"name": k, "value": v, "type": "header"} for k, v in (headers or {}).items()]}
        if body is not None:
            b["body"] = body
        return self.call("POST", "/tools/execute/proxy", json=b)


class Transport(httpx.BaseTransport):
    """커넥터의 httpx 요청 하나 → Composio proxy 호출 하나. 응답의 상태·헤더(GitHub Link 등)·본문을 되살린다.
    인증 헤더는 버린다(Composio 가 연결한 계정의 토큰을 붙인다)."""

    def __init__(self, client: Composio, ca: str):
        self.client, self.ca = client, ca

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        content = request.read()
        body = json.loads(content) if content else None
        headers = {k: v for k, v in request.headers.items() if k.lower() not in DROP}
        j = self.client.proxy(self.ca, request.method, str(request.url), body, headers)
        data = j.get("data")
        out = data.encode() if isinstance(data, str) else b"" if data is None else json.dumps(data).encode()
        # 본문은 이미 풀린 채로 온다. 길이·압축 헤더를 그대로 두면 httpx 가 다시 풀려다 깨진다
        keep = {k: v for k, v in (j.get("headers") or {}).items() if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}
        return httpx.Response(int(j.get("status") or 502), headers=keep, content=out, request=request)


if __name__ == "__main__":
    import tempfile
    seen = []

    def fake(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, json.loads(req.content or b"{}")))
        if req.url.path.endswith("/project/resolve"):
            return httpx.Response(200, json={"project_nano_id": "pr_x", "consumer_user_id": "u1"})
        return httpx.Response(200, json={"status": 200, "data": [{"n": 1}], "headers": {
            "link": '<https://api.github.com/x?page=2>; rel="next"', "content-encoding": "gzip"}})

    d = tempfile.mkdtemp()
    os.environ["QI_COMPOSIO_DIR"] = d
    Path(d, "user_data.json").write_text(json.dumps({"api_key": "uak_t", "org_id": "ok_t"}))
    c = Composio(httpx.MockTransport(fake))
    r = httpx.Client(transport=Transport(c, "ca_1"), headers={"Authorization": "Bearer x", "Notion-Version": "v"}).get(
        "https://api.github.com/x", params={"a": "1"})
    assert r.json() == [{"n": 1}] and r.links["next"]["url"].endswith("page=2"), r.headers
    path, b = seen[-1]
    assert path.endswith("/tools/execute/proxy") and b["endpoint"] == "https://api.github.com/x?a=1" and b["user_id"] == "u1"
    assert {"name": "notion-version", "value": "v", "type": "header"} in b["parameters"]
    assert not any(p["name"] == "authorization" for p in b["parameters"])
    print("self-check ok")
