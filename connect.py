"""서비스 연결 + 커넥터 동기화. 웹(web.py)과 CLI(ingest.py --connector)가 같은 함수를 쓴다.
설계: docs/14-composio.md (docs/09·10 의 연결 방식을 대체했고, 그 코드는 2026-11-28 지웠다. Tiro·Discord 연결도 함께 지웠다).

Slack·Notion·GitHub·Google Drive 는 학습자 본인의 Composio 계정으로 연결한다(kind "composio"):
  계정     이 Mac 의 `composio login`(웹 오른쪽 위 버튼이 띄운다). 키는 ~/.composio/user_data.json 에만, 이 앱은 저장하지 않는다
  연결     Composio 에 이미 연결해 둔 계정을 고르거나, Composio 연결 화면(connect.composio.dev)에서 새 계정을 승인한다
  동기화   예전 REST 커넥터 그대로, HTTP 만 Composio proxy 로 돈다(connectors/composio.py Transport). 토큰은 Composio 가 쥔다
연결 기록은 kind "composio" 만 쓴다. 옛 방식(claude-code·dcr·gh-device·claude-ai 등)의 기록은 status() 가 지운다(받은 문서는 남는다).

설정 폴더 QI_CONFIG_DIR(기본 ~/.config/qindex), 모두 권한 600:
  connections.json  서비스별 kind·Composio 계정 id·계정·워크스페이스·범위·마지막 동기화·reauth. 서버가 쓴다.
                    서비스가 아닌 키 auto_sync 하나: 자동 동기화 다음 차례·마지막 차례·건너뛴 이유(docs/11)
토큰은 DB·API 응답·로그·오류 메시지에 넣지 않는다(status 는 허용 목록 필드만, 오류 문자열은 safe()).

동기화 = 받기 → upsert → 청크 → IDF → 임베딩 → novelty. 예상 질문 생성(generate.py)은 넣지 않는다.
자동 동기화(docs/11): 웹 서버 안 스레드 하나(auto_loop)가 3시간마다 "모두 동기화"(start_sync_all) 를 부른다.
커넥터는 qi_live 에만 쓴다(qi_company 는 보고서 평가 고정본). 한 번에 하나: DB advisory lock.
"""
import fcntl, json, os, re, shutil, subprocess, sys, tempfile, threading, time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx
from psycopg.types.json import Jsonb

import common, export, ingest
from connectors import Composio, Drive, GitHub, Notion, NotLoggedIn, Slack, Transport, Unauthorized
from connectors import composio as composio_api

LIVE_DB = "qi_live"
ORIGIN = os.environ.get("QI_ORIGIN", "https://localhost:8002")
LOCK_KEY = 0x71690901  # pg_advisory_lock 키: 웹 스레드와 CLI 동기화가 동시에 돌지 않게
CURSORS_DDL = ("CREATE TABLE IF NOT EXISTS cursors (source text PRIMARY KEY, cursor jsonb NOT NULL, "
               "updated_at timestamptz NOT NULL DEFAULT now())")  # qi_live 는 qi_company 복제라 처음엔 이 표가 없다
# Composio 로 처음 받을 때 이어 받을 예전 경로의 커서(문서 단위·ID 가 같거나, 같은 메시지를 두 번 받지 않게 끝난 자리부터)
SEED = {"slack": "slack:claude-code", "notion": "notion:dcr", "gdrive": "gdrive:claude-ai"}
LOGIN_TIMEOUT = 600  # 초. Composio·Claude 로그인과 새 계정 승인을 기다리는 시간(10분, Composio 연결 주소의 유효 시간과 같다)
SLACK_AUTH = {"invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive"}  # Slack API 의 재로그인 오류
AUTO = "auto_sync"  # connections.json 의 자동 동기화 설정 키(서비스 이름이 아니다. 값은 dict)
# 초. 자동 동기화 간격. 모든 호출이 Composio 사용량(무료 요금제는 한 달 1만~2만 회)에 들어가 15분에서 늘렸다. 한 차례 수십 회
AUTO_INTERVAL = int(os.environ.get("QI_AUTO_INTERVAL", 3 * 3600))
AUTO_FIRST = 60  # 초. 서버를 켜고 첫 자동 차례까지(켜자마자 누른 동기화·시험과 겹치지 않게). 놓친 차례는 이때 한 번 돈다
AUTO_POLL = 30  # 초. 스케줄러가 설정 파일을 다시 읽는 간격(켜고 끄기를 이만큼 안에 안다)


class ConnectError(Exception):
    """화면에 그대로 보여 줄 문구. 토큰을 담지 않는다."""


class Busy(ConnectError):
    pass


class AuthError(ConnectError):
    """다시 로그인해야 풀린다(401, invalid_auth, 토큰 취소·만료, gh 로그인 없음, Claude Code Slack 미연결). 패널에 "다시 연결 필요"."""


# ---- 설정 파일 ----

def config_dir() -> Path:
    return common.config_dir()


def read_json(name: str) -> dict:
    p = config_dir() / name
    if not p.exists():
        return {}
    if p.stat().st_mode & 0o077:
        print(f"경고: {p} 권한이 넓습니다. chmod 600 {p}", file=sys.stderr)
    return json.loads(p.read_text(encoding="utf-8") or "{}")


def write_json(name: str, data: dict):
    d = config_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = d / f".{name}.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o600)  # 전에 남은 tmp 의 권한이 넓었을 수 있다
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, d / name)


@contextmanager
def connections():
    """connections.json 읽고-고치고-쓰기. 웹 스레드와 CLI 가 같이 써도 서로 덮어쓰지 않게 파일 잠금."""
    d = config_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(d / ".connections.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read_json("connections.json")
        yield data
        write_json("connections.json", data)


def safe(msg: str, *extra) -> str:
    """오류 문구에서 알고 있는 비밀값을 지우고 키·토큰처럼 보이는 문자열을 가린다(export.scrub)."""
    found = [*extra]
    for v in found:
        if isinstance(v, str) and len(v) >= 6:
            msg = msg.replace(v, "[가림]")
    return export.scrub(msg)[0][:300]


def plain_env() -> dict:
    return {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # 있으면 claude 가 API 과금으로 바뀐다


def set_reauth(p: str, why: str | None):
    """"다시 연결 필요" 표시(이유)를 남기거나 지운다. status() 가 외부 명령 없이 읽는다. 다시 연결하면 save_connection 이 지운다."""
    with connections() as data:
        rec = data.setdefault(p, {})
        if why:
            rec["reauth"] = why
        else:
            rec.pop("reauth", None)


# ---- 바깥 명령(claude, composio) ----

def claude_cmd() -> str:
    return os.environ.get("QI_CLAUDE") or export.CMD[0]


def composio_cmd() -> str:
    return os.environ.get("QI_COMPOSIO") or "composio"  # 시험은 가짜 명령


# ---- 로그인 명령(composio login, claude auth login) ----

@dataclass
class Login:
    """진행 중인 로그인 하나(서비스마다 많아야 하나). 끝나면 done. 성공하면 LOGINS 에서 빠지고, 실패·취소·시간 초과면 error 를 남긴다."""
    url: str | None = None   # 로그인·승인 주소
    error: str | None = None
    done: bool = False
    proc: subprocess.Popen | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def stop(self, why: str):
        with self.lock:
            self.error = self.error or why
            if self.proc and self.proc.poll() is None:
                self.proc.kill()

    def run(self, cmd: list[str], env: dict, label: str, url_file: Path | None = None):
        """명령이 끝날 때까지 기다리며 출력에서 로그인 주소를 읽는다. 실패·중지면 ConnectError.
        url_file: 출력 대신 이 파일(BROWSER 가 받은 주소)에서 주소를 읽는다."""
        with self.lock:
            if self.error:
                raise ConnectError(self.error)
            try:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, text=True, env=env, cwd="/tmp")
            except OSError:
                raise ConnectError(f"{label} 로그인 명령({Path(cmd[0]).name})을 찾지 못했습니다.") from None
            p = self.proc
        if url_file:
            def watch():
                while p.poll() is None and not self.url:
                    if url_file.exists() and (u := url_file.read_text().strip()):
                        self.url = u
                    time.sleep(0.2)
            threading.Thread(target=watch, daemon=True).start()
        last = ""
        for line in self.proc.stdout:
            line = ANSI.sub("", line).strip()
            last = line or last
            if not url_file and not self.url and (m := re.search(r"https://\S+", line)):
                self.url = m[0]
        rc = self.proc.wait()
        with self.lock:
            self.proc = None
            if self.error:
                raise ConnectError(self.error)
        if rc:
            raise ConnectError(safe(f"{label} 로그인 실패: {last or f'종료 코드 {rc}'}"))


LOGINS: dict[str, Login] = {}  # 서비스 → 로그인. 서버 메모리만(PENDING 과 같다)
ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]")  # 색·터미널 링크(OSC 8, claude 가 주소에 씌운다)


def login_running(p: str) -> bool:
    return (lg := LOGINS.get(p)) is not None and not lg.done


# ---- Composio 연결(docs/14) ----

def composio() -> Composio:
    try:
        return Composio()
    except NotLoggedIn:
        raise AuthError("Composio 로그인이 필요해요. 오른쪽 위 Composio 로그인을 눌러 주세요.") from None
    except (Unauthorized, RuntimeError) as e:
        raise AuthError(f"Composio 계정을 확인하지 못했어요({e}). 다시 로그인해 주세요.") from None


def who(p: str, c: Composio, ca: str) -> dict:
    """그 Composio 계정이 어느 계정·워크스페이스인지(서비스 API 한 번). 화면에서 고를 때와 연결 기록에 쓴다."""
    method, url, headers, pick = provider(p)["who"]
    j = c.proxy(ca, method, url, None, headers)
    d = j.get("data") if isinstance(j.get("data"), dict) else {}
    if int(j.get("status") or 0) >= 400 or d.get("ok") is False:
        raise AuthError(f"{provider(p)['label']} 이 Composio 연결을 거절했어요(HTTP {j.get('status')}). 다시 연결해 주세요.")
    account, workspace = pick(d)
    return {"account": account, "workspace": workspace}


def composio_record(p: str, c: Composio, ca: str, created: bool) -> dict:
    """연결 기록. 범위를 고른 적이 없으면 바로 받을 수 있게 기본 범위를 넣는다: GitHub 은 최근 push 한 저장소 5개(조직 전체는 받지 않는다),
    Google Drive 는 내 드라이브 전체(root)."""
    rec = {"kind": "composio", "account_id": ca, "created_here": created} | who(p, c, ca)
    if not (read_json("connections.json").get(p) or {}).get("scope"):
        if p == "github":
            try:
                rec["scope"] = [r["name"] for r in GitHub(token="composio", transport=Transport(c, ca)).my_repos(limit=5)]
            except Exception as e:
                raise ConnectError(safe(f"GitHub 저장소 목록 실패: {type(e).__name__} {e}")) from None
        elif p == "gdrive":
            rec["scope"] = ["root"]
    return rec


def composio_accounts(p: str) -> list[dict]:
    """연결 버튼을 누르면 보일 선택지: Composio 에 이미 연결해 둔 그 서비스 계정(쓸 수 있는 것만, 이름 포함)."""
    prov, c = provider(p), composio()
    out = []
    try:
        for x in c.accounts(prov["toolkit"]):
            if x.get("status") != "ACTIVE":
                continue
            try:
                w = who(p, c, x["id"])
            except (AuthError, RuntimeError, Unauthorized):
                continue  # 서비스가 거절하는 계정은 고를 수 없다
            out.append({"id": x["id"], "label": " · ".join(v for v in (w["workspace"], w["account"]) if v) or x["id"]})
    except (RuntimeError, Unauthorized) as e:
        raise ConnectError(safe(str(e))) from None
    return out


def use_account(p: str, ca):
    """이미 Composio 에 있는 계정으로 바로 연결(승인 화면 없음). 끊을 때 Composio 쪽 연결은 남긴다(다른 곳도 쓴다)."""
    prov = provider(p)
    if not isinstance(ca, str) or not re.fullmatch(r"ca_[\w-]{4,60}", ca):
        raise ConnectError("계정 id 형식이 아닙니다.")
    c = composio()
    try:
        x = c.account(ca)
    except (RuntimeError, Unauthorized) as e:
        raise ConnectError(safe(str(e))) from None
    if (x.get("toolkit") or {}).get("slug") != prov["toolkit"] or x.get("status") != "ACTIVE":
        raise ConnectError(f"쓸 수 있는 {prov['label']} 계정이 아닙니다(상태 {x.get('status')}).")
    save_connection(p, composio_record(p, c, ca, False))
    first_sync(p)


def composio_wait(p: str, c: Composio, ca: str):
    """login 함수: 새로 만든 Composio 계정이 ACTIVE 가 될 때까지 3초마다 본다(승인은 브라우저의 Composio 연결 화면에서).
    승인하면 Composio 가 이 웹(/?connect=<서비스>)으로 돌려보낸다. 취소·실패·10분 초과면 만들다 만 계정을 지운다."""
    def run(lg: Login) -> dict:
        label = provider(p)["label"]
        try:
            while not lg.error:
                st = c.account(ca).get("status")
                if st == "ACTIVE":
                    return composio_record(p, c, ca, True)
                if st in ("FAILED", "EXPIRED", "INACTIVE"):
                    raise ConnectError(f"{label} 승인이 끝나지 않았어요({st}). 다시 연결해 주세요.")
                time.sleep(3)
            raise ConnectError(lg.error)
        except BaseException:
            try:
                c.delete(ca)
            except Exception:
                pass
            raise
    return run


# ---- Composio 에 연결된 서비스 전부(2026-11-28): 패널 목록은 Composio 와 같고, 답변이 읽기 전용 도구로 실시간 조회한다 ----
# 동기화(받아서 검색)는 PROVIDERS 넷만. 나머지는 답변 중에 agent.py 의 app_tools·app_run 이 그때그때 부른다.

TOOLKITS: dict[str, dict] = {}  # 서비스 slug → {name, logo}. 서버 메모리 캐시(이름·로고는 잘 안 바뀐다)
SLUG = re.compile(r"[a-z0-9_]{1,60}")


def toolkit_info(c: Composio, slug: str) -> dict:
    if slug not in TOOLKITS:
        try:
            t = c.toolkit(slug)
            TOOLKITS[slug] = {"name": t.get("name") or slug, "logo": (t.get("meta") or {}).get("logo")}
        except (RuntimeError, Unauthorized):
            return {"name": slug, "logo": None}
    return TOOLKITS[slug]


def composio_services() -> list[dict]:
    """패널의 "Composio 에 연결된 서비스": Composio 에 연결해 둔 서비스 전부(Composio 화면과 같은 목록).
    서비스마다 쓸 수 있는(ACTIVE) 계정 수, 없으면 가장 최근 계정의 상태(EXPIRED 등 → 다시 연결). 시작만 하고 끝내지 않은 연결은 뺀다."""
    c = composio()
    try:
        items = c.accounts()
    except (RuntimeError, Unauthorized) as e:
        raise ConnectError(safe(str(e))) from None
    by: dict[str, list[dict]] = {}
    for x in items:
        if x.get("status") not in ("INITIATED", "INITIALIZING"):
            by.setdefault((x.get("toolkit") or {}).get("slug") or "?", []).append(x)
    synced = {prov["toolkit"]: p for p, prov in PROVIDERS.items()}
    out = []
    for slug, xs in by.items():
        active = [x for x in xs if x.get("status") == "ACTIVE"]
        out.append({"toolkit": slug, **toolkit_info(c, slug), "status": "ACTIVE" if active else xs[0].get("status"),
                    "accounts": len(active), "sync": synced.get(slug)})
    return sorted(out, key=lambda x: (x["status"] != "ACTIVE", x["name"].lower()))


def toolkit_search(q) -> list[dict]:
    """"서비스 추가" 검색: Composio 가 OAuth 앱을 관리해 주는(앱 등록 없이 연결되는) 서비스만."""
    if not isinstance(q, str) or not q.strip() or len(q) > 60:
        return []
    try:
        items = composio().toolkits(q.strip())
    except (RuntimeError, Unauthorized) as e:
        raise ConnectError(safe(str(e))) from None
    return [{"toolkit": t["slug"], "name": t.get("name") or t["slug"], "logo": (t.get("meta") or {}).get("logo"),
             "description": ((t.get("meta") or {}).get("description") or "")[:120]}
            for t in items if t.get("composio_managed_auth_schemes")]  # deprecated 는 참/거짓이 아니라 객체라(실측) 보지 않는다


def link_toolkit(slug) -> str:
    """Composio 연결 화면 주소(10분 유효). 승인하면 이 웹(/?connect=<서비스>)으로 돌아오고 패널이 Composio 목록을 다시 읽는다.
    동기화하는 서비스(PROVIDERS)는 이 길이 아니라 카드의 연결(start_login)로 간다(계정 확인·첫 동기화)."""
    if not isinstance(slug, str) or not SLUG.fullmatch(slug):
        raise ConnectError("서비스 이름 형식이 아닙니다.")
    try:
        return composio().link(slug, f"{ORIGIN}/?connect={slug}")[0]
    except (RuntimeError, Unauthorized) as e:
        raise ConnectError(safe(f"Composio 연결 주소를 만들지 못했어요: {e}")) from None


def live_accounts() -> dict[str, str]:
    """답변이 부를 계정: 서비스 slug → Composio 계정 id. 동기화 서비스는 패널에서 고른 계정, 나머지는 가장 최근의 쓸 수 있는 계정."""
    conns = read_json("connections.json")
    out = {}
    for x in composio().accounts():  # 최근 것 먼저
        slug = (x.get("toolkit") or {}).get("slug")
        if x.get("status") == "ACTIVE" and slug:
            out.setdefault(slug, x["id"])
    for p, prov in PROVIDERS.items():
        rec = conns.get(p) or {}
        if rec.get("kind") == "composio" and rec.get("account_id"):
            out[prov["toolkit"]] = rec["account_id"]
    return out


# ---- 서비스 등록표 ----

def via(rec: dict) -> Transport:
    """Composio 로 연결한 서비스의 HTTP 길. 커넥터의 토큰 자리에는 아무 글자나 넣는다(Transport 가 인증 헤더를 버린다)."""
    return Transport(composio(), rec["account_id"])


NOTION_VERSION = {"Notion-Version": "2026-03-11"}

# PROVIDERS[p]: label, toolkit(Composio 서비스 이름), who(계정 확인 요청: 방식, 주소, 헤더, 응답 → (계정, 워크스페이스)),
# connector(연결 기록 → 커넥터), scope_hint(None 이면 범위 칸 없음), snapshot(스냅샷이 가진 범위: 커서를 FREEZE 에서), note(패널 한 줄 설명).
PROVIDERS = {
    "slack": {
        "label": "Slack",
        "toolkit": "slack",
        "who": ("GET", "https://slack.com/api/auth.test", {}, lambda d: (d.get("user"), d.get("team"))),
        "connector": lambda rec: Slack(
            channels=[*export.CHANNELS, *rec.get("scope", [])], names=export.CHANNELS, noise=export.NOISE, pii=export.PII,
            token="composio", transport=via(rec)),
        "note": "회사 워크스페이스 계정으로 연결해야 동의한 26개 채널을 받아요. 계정을 고를 때 워크스페이스 이름을 확인해 주세요.",
        "scope_hint": "더할 채널 ID 나 이름 (쉼표, 예 C0123ABCD). 비우면 동의한 26개 채널만",
        "snapshot": set(export.CHANNELS),
    },
    "notion": {
        "label": "Notion",
        "toolkit": "notion",
        "who": ("GET", "https://api.notion.com/v1/users/me", NOTION_VERSION,
                lambda d: ((((d.get("bot") or {}).get("owner") or {}).get("user") or {}).get("name"), (d.get("bot") or {}).get("workspace_name"))),
        # 소스 이름 notion/<워크스페이스 이름>: 예전 MCP 경로와 같아 같은 페이지를 덮어쓴다(새로 쌓이지 않는다)
        "connector": lambda rec: Notion(token="composio", workspace=rec.get("workspace") or "workspace", transport=via(rec)),
        "note": "Notion 승인 화면에서 고른 페이지만 받아요.",
        "scope_hint": None,
    },
    "github": {
        "label": "GitHub",
        "toolkit": "github",
        "who": ("GET", "https://api.github.com/user", {"Accept": "application/vnd.github+json"}, lambda d: (d.get("login"), None)),
        "connector": lambda rec: GitHub(repos=rec.get("scope"), token="composio", transport=via(rec)),
        "scope_hint": "저장소 owner/name (쉼표). 비어 있으면 동기화하지 않는다",
    },
    "gdrive": {
        "label": "Google Drive",
        "toolkit": "googledrive",
        "who": ("GET", "https://www.googleapis.com/drive/v3/about?fields=user", {},
                lambda d: ((d.get("user") or {}).get("emailAddress"), None)),
        "connector": lambda rec: Drive(folders=rec.get("scope", []), token="composio", transport=via(rec)),
        "note": "범위의 폴더(하위 폴더 포함)에서 Google 문서·시트·슬라이드와 텍스트 파일만 읽어요. PDF·Office 파일은 건너뛰어요.",
        "scope_hint": "폴더 주소나 ID (쉼표). 내 드라이브 전체는 root. 비우면 받지 않아요",
    },
}


def provider(p: str) -> dict:
    if p not in PROVIDERS:
        raise ConnectError(f"모르는 서비스: {p[:40]}")
    return PROVIDERS[p]


def reauth(p: str, rec: dict) -> str | None:
    """다시 연결해야 하는 이유(동기화·연결 확인이 남긴 표시)."""
    return rec.get("reauth")


def drop_retired() -> dict:
    """옛 연결 방식(Claude Code 경유 Slack·Drive, gh 로그인, Notion·Tiro OAuth 등)의 기록을 지우고 지금 기록을 돌려준다.
    범위는 남긴다(끊기와 같다). 받은 문서·커서는 DB 에 남아 Composio 로 다시 연결하면 이어 받는다(SEED)."""
    conns = read_json("connections.json")
    if any(p in PROVIDERS and r.get("connected_at") and r.get("kind") != "composio" for p, r in conns.items()):
        with connections() as conns:
            for p, r in list(conns.items()):
                if p in PROVIDERS and r.get("connected_at") and r.get("kind") != "composio":
                    conns[p] = {"scope": r.get("scope", [])}
    return conns


# ---- 연결 ----

def start_login(p: str):
    """"새 계정 연결"(Composio 승인 화면): 기다리는 일을 백그라운드로 띄운다. 화면은 status() 의 login(주소·오류)을 폴링해
    주소로 간다. 서비스마다 하나만 돈다(취소는 cancel_login)."""
    prov = provider(p)
    with _running:
        if p in RUNNING:
            raise Busy(f"{prov['label']} 동기화가 끝난 뒤 다시 연결해 주세요.")
        if login_running(p):
            raise Busy("로그인이 이미 진행 중입니다. 마치거나 취소한 뒤 다시 눌러 주세요.")
        lg = LOGINS[p] = Login()
    try:  # 승인 주소를 바로 만들어 응답(status 의 login.url)에 싣는다. 화면이 그 주소로 간다
        c = composio()
        lg.url, ca = c.link(prov["toolkit"], f"{ORIGIN}/?connect={p}")
    except (RuntimeError, Unauthorized) as e:
        LOGINS.pop(p, None)
        raise ConnectError(safe(f"Composio 연결 주소를 만들지 못했어요: {e}")) from None
    except ConnectError:
        LOGINS.pop(p, None)
        raise
    threading.Thread(target=_login, args=(p, lg, composio_wait(p, c, ca)), daemon=True).start()


def _login(p: str, lg: Login, wait):
    label = provider(p)["label"]
    timer = threading.Timer(LOGIN_TIMEOUT, lg.stop, ("로그인을 10분 안에 마치지 않아 멈췄습니다. 다시 연결해 주세요.",))
    timer.daemon = True  # 로그인 중에 서버를 꺼도 10분을 기다리지 않게
    timer.start()
    try:
        rec = wait(lg)
        if lg.error:
            raise ConnectError(lg.error)
        save_connection(p, rec)  # reauth 표시도 여기서 지워진다
        LOGINS.pop(p, None)
        first_sync(p)
    except ConnectError as e:
        lg.error = lg.error or str(e)
    except Exception as e:
        lg.error = lg.error or safe(f"{label} 연결 실패: {type(e).__name__} {e}")
    finally:
        timer.cancel()
        lg.done = True
        if lg.error:
            print(f"  연결 실패 {p}: {lg.error}", file=sys.stderr, flush=True)


def cancel_login(p: str):
    provider(p)
    if login_running(p):
        LOGINS[p].stop("로그인을 취소했습니다.")


# ---- Claude Code 로그인(웹 답변이 쓰는 각자의 구독) ----
# 수정하지 않은 `claude auth login` 을 띄우기만 한다. 로그인은 claude.ai 화면에서 끝나고, 이 앱은 코드·토큰을 보거나 넘기지 않는다
# (code.claude.com/docs/en/legal-and-compliance: 로그인은 Anthropic 흐름으로 끝나야 하고 자격 증명을 저장·중계하지 않는다).
# 코드 붙여넣기가 필요한 경우는 화면이 터미널에서 `claude auth login` 을 하라고 안내한다.
# 로그아웃(`claude auth logout`)은 이 PC 의 Claude Code 전체가 풀린다(터미널도). 화면이 그 점을 묻고 누른다(학습자 요청 2026-11-26).

def claude_env() -> dict:
    import agent  # agent 가 connect 를 쓰므로 여기서. 답변과 같은 환경이어야 답변이 실제로 쓰는 로그인을 본다
    return agent.env("")


def claude_account() -> dict:
    """로그인 여부와 간단한 계정 정보(이메일·조직·요금제·만료). 토큰·ID 는 내보내지 않는다. installed False = claude 명령이 없거나 응답이 없다."""
    try:
        d = json.loads(subprocess.run([claude_cmd(), "auth", "status", "--json"], capture_output=True, text=True, timeout=20,
                                      env=claude_env(), cwd="/tmp", stdin=subprocess.DEVNULL).stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        d = None
    lg = LOGINS.get("claude")
    ok = isinstance(d, dict) and bool(d.get("loggedIn"))
    get = lambda k: d.get(k) if ok else None
    return {"installed": isinstance(d, dict), "logged_in": ok, "plan": get("subscriptionType"), "email": get("email"),
            "org": get("orgName"), "method": get("authMethod"), "expires_at": get("loginExpiresAt"),
            "login": lg and {"running": not lg.done, "url": lg.url, "error": lg.error}}


def start_account_login(name: str):
    """오른쪽 위 계정 버튼(claude·composio)의 로그인. 수정하지 않은 CLI 로그인을 백그라운드로 띄우고 화면은 상태를 폴링한다."""
    with _running:
        if login_running(name):
            raise Busy("로그인이 이미 진행 중입니다. 마치거나 취소한 뒤 다시 눌러 주세요.")
        if name == "composio" and composio_api.creds():  # 이미 로그인돼 있으면 composio login 이 아무것도 안 한다
            raise ConnectError("이미 Composio 에 로그인돼 있어요. 다른 계정으로 바꾸려면 로그아웃한 뒤 다시 로그인해 주세요.")
        lg = LOGINS[name] = Login()
    threading.Thread(target=_account_login, args=(name, lg), daemon=True).start()


def _account_login(name: str, lg: Login):
    timer = threading.Timer(LOGIN_TIMEOUT, lg.stop, ("로그인을 10분 안에 마치지 않아 멈췄습니다. 다시 눌러 주세요.",))
    timer.daemon = True
    timer.start()
    try:
        if name == "claude":
            # claude 2.1.334 는 localhost 콜백 주소(승인하면 바로 끝남)를 BROWSER 로 열고, 출력에는 코드 붙여넣기용 수동 주소만 찍는다.
            # stdin 이 없어 코드를 붙일 수 없으니 BROWSER 가 받은 주소를 가로채 화면 링크로 쓴다
            tmp = Path(tempfile.mkdtemp(prefix="qi-claude-login-"))
            opener = tmp / "open-url"
            opener.write_text('#!/bin/sh\nprintf %s "$1" > "$(dirname "$0")/url"\n')
            opener.chmod(0o700)
            try:
                lg.run([claude_cmd(), "auth", "login"], claude_env() | {"BROWSER": str(opener)}, "Claude", tmp / "url")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        else:
            # composio 0.6.4: --no-wait 가 로그인 주소를 내고 끝나고, --poll 이 승인될 때까지 기다린다. 이미 로그인돼 있으면 둘 다 조용히 끝난다.
            # 회사(org)가 여럿이면 지금 회사를 쓴다(-y). Claude Code 에 composio 스킬을 깔지 않는다
            lg.run([composio_cmd(), "login", "--no-wait", "--no-skill-install"], plain_env(), "Composio")
            lg.run([composio_cmd(), "login", "--poll", "--timeout", str(LOGIN_TIMEOUT), "-y", "--no-skill-install"], plain_env(), "Composio")
            if not composio_api.creds():
                raise ConnectError("Composio 로그인이 끝나지 않았어요. 다시 눌러 주세요.")
        LOGINS.pop(name, None)
    except ConnectError as e:
        lg.error = lg.error or str(e)
    finally:
        timer.cancel()
        lg.done = True


def account_logout(name: str):
    """claude auth logout / composio logout. 이 PC 의 CLI 로그인 전체가 풀린다(터미널도). 화면이 그 점을 묻고 누른다."""
    if login_running(name):
        raise Busy("로그인이 진행 중입니다. 취소한 뒤 로그아웃해 주세요.")
    cmd, env = ([claude_cmd(), "auth", "logout"], claude_env()) if name == "claude" else ([composio_cmd(), "logout", "-y"], plain_env())
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env, cwd="/tmp", stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise ConnectError(f"{Path(cmd[0]).name} 명령을 찾지 못했거나 응답이 없습니다.") from None
    if r.returncode:
        raise ConnectError(safe(f"로그아웃 실패: {(r.stdout + r.stderr).strip()[-200:] or r.returncode}"))
    LOGINS.pop(name, None)  # 지난 로그인 실패 문구를 지운다


def cancel_account_login(name: str):
    if login_running(name):
        LOGINS[name].stop("로그인을 취소했습니다.")


def composio_account() -> dict:
    """Composio 로그인 여부와 이메일·회사. 키는 내보내지 않는다. installed False = composio 명령이 없다."""
    try:
        r = subprocess.run([composio_cmd(), "whoami"], capture_output=True, text=True, timeout=20, env=plain_env(), cwd="/tmp",
                           stdin=subprocess.DEVNULL)
        installed = True
        d = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        installed, d = False, None
    except ValueError:
        installed, d = True, None
    lg = LOGINS.get("composio")
    ok = isinstance(d, dict) and bool(d.get("email")) and composio_api.creds() is not None
    return {"installed": installed, "logged_in": ok, "email": d.get("email") if ok else None,
            "org": d.get("current_org_name") if ok else None,
            "login": lg and {"running": not lg.done, "url": lg.url, "error": lg.error}}


def save_connection(p: str, rec: dict):
    with connections() as data:
        old = data.get(p) or {}
        last = old.get("last_sync")
        # 새로 연결했으니 예전 연결의 동기화 오류("다시 연결해 주세요" 등)는 더 맞지 않다. 성공 기록만 잇는다
        data[p] = {"scope": old.get("scope", []), "last_sync": None if last and last.get("error") else last} | \
                  {k: v for k, v in rec.items() if k != "scope" or not old.get("scope")} | \
                  {"connected_at": datetime.now(timezone.utc).isoformat()}


def disconnect(p: str):
    """연결 기록을 지운다(범위 설정은 남긴다). 이미 받은 문서는 DB 에 남는다.
    Composio: 이 화면에서 새로 승인한 계정은 Composio 에서도 지우고, 이미 있던 계정을 고른 것은 Composio 에 남긴다(다른 곳도 쓴다)."""
    provider(p)
    with connections() as data:
        rec = data.get(p) or {}
        data[p] = {"scope": rec.get("scope", [])}
    if rec.get("kind") == "composio" and rec.get("created_here") and rec.get("account_id"):
        try:
            composio().delete(rec["account_id"])
        except (ConnectError, RuntimeError, Unauthorized) as e:
            raise ConnectError(f"이 화면의 연결은 지웠지만 Composio 쪽 계정 삭제가 실패했어요({e}). Composio 대시보드에서 지워 주세요.") from None


def set_scope(p: str, text):
    prov = provider(p)
    if prov["scope_hint"] is None:
        raise ConnectError(f"{prov['label']} 는 범위 설정이 없습니다.")
    if not isinstance(text, str) or len(text) > 4000:
        raise ConnectError("범위는 쉼표로 구분한 문자열입니다.")
    items = list(dict.fromkeys(x.strip() for x in text.split(",") if x.strip()))
    if p == "gdrive":  # 폴더 주소(…/folders/<ID>)에서 ID 만
        items = list(dict.fromkeys(m[1] if (m := re.search(r"/folders/([\w-]+)", x)) else x for x in items))
        if not all(x == "root" or re.fullmatch(r"[\w-]{10,}", x) for x in items):
            raise ConnectError("Google Drive 범위는 폴더 주소, 폴더 ID 나 root 입니다.")
    if p == "github" and not all(re.fullmatch(r"[\w.-]+/[\w.-]+", x) for x in items):
        raise ConnectError("GitHub 범위는 owner/name 형식입니다.")
    with connections() as data:
        data.setdefault(p, {})["scope"] = items


def github_repos() -> list[dict]:
    """저장소 고르기 화면. Composio 로 연결한 계정의 /user/repos(최근 push 순)를 읽는다."""
    rec = read_json("connections.json").get("github") or {}
    if not rec.get("connected_at"):
        raise ConnectError("GitHub 이 연결되지 않았습니다.")
    c = make("github", rec)
    try:
        return c.my_repos()
    except Exception as e:
        raise ConnectError(safe(f"GitHub 저장소 목록 실패: {type(e).__name__} {e}")) from None


# ---- 화면 상태 ----

def login_view(p: str) -> dict | None:
    lg = LOGINS.get(p)
    return {"running": not lg.done, "url": lg.url, "error": lg.error} if lg else None


def check_all():
    """패널을 열 때 한 번: 연결된 서비스마다 로그인이 아직 살아 있는지 본다(status() 는 1초마다 불려 외부 명령을 부르지 않는다).
    Composio 에서 그 계정의 상태(ACTIVE 인지)를 보고, 다시 로그인해야 하면 reauth 를 남기고, 살아 있으면 지운다.
    동기화·로그인 중인 서비스는 건너뛴다(그쪽이 곧 확인한다)."""
    for p in [p for p, lg in LOGINS.items() if lg.done]:  # 지난번에 실패한 로그인 문구는 패널을 다시 열면 지운다
        LOGINS.pop(p, None)
    for p, rec in drop_retired().items():
        if p not in PROVIDERS or not rec.get("connected_at") or p in RUNNING or login_running(p):
            continue
        try:
            composio_ready(p, rec)
        except AuthError as e:
            set_reauth(p, str(e))
            continue
        except ConnectError as e:
            print(f"  연결 확인 {p}: {e}", file=sys.stderr)
            continue
        if rec.get("reauth"):
            set_reauth(p, None)


def composio_ready(p: str, rec: dict):
    """Composio 에서 그 계정이 아직 쓸 수 있는지(만료·삭제되면 다시 연결)."""
    try:
        st = composio().account(rec["account_id"]).get("status")
    except Unauthorized:
        raise AuthError("Composio 로그인이 풀렸어요. 오른쪽 위에서 다시 로그인해 주세요.") from None
    except RuntimeError as e:
        if "not found" in str(e).lower():
            raise AuthError(f"Composio 에서 {provider(p)['label']} 연결이 지워졌어요. 다시 연결해 주세요.") from None
        raise ConnectError(str(e)) from None
    if st != "ACTIVE":
        raise AuthError(f"Composio 의 {provider(p)['label']} 연결이 {st} 상태예요. 다시 연결해 주세요.")


def status() -> dict:
    """연결 패널. 허용 목록 필드만 내보낸다(토큰이 응답에 실릴 길을 만들지 않는다). 1초마다 불리므로 외부 명령을 부르지 않는다."""
    db, counts, searchable = None, {}, {}
    try:
        with common.connect() as conn:
            db = conn.execute("SELECT current_database()").fetchone()[0]
            counts = dict(conn.execute("SELECT metadata->>'connector', count(*) FROM documents WHERE metadata ? 'connector' "
                                       "GROUP BY 1").fetchall())
            # 화면에 보일 수: 그 서비스의 검색되는 문서 전부(커넥터 이전 스냅샷 적재분 포함). counts 는 커넥터가 받은 것만
            searchable = dict(conn.execute("SELECT split_part(source, '/', 1), count(*) FROM documents GROUP BY 1").fetchall())
    except Exception as e:
        print(f"  연결 패널: DB 확인 실패 {type(e).__name__}", file=sys.stderr)
    conns = drop_retired()
    out = []
    for p, prov in PROVIDERS.items():
        rec = conns.get(p) or {}
        out.append({"name": p, "label": prov["label"], "connected": bool(rec.get("connected_at")),
                    "kind": rec.get("kind"), "account": rec.get("account"), "workspace": rec.get("workspace"),
                    "scope": rec.get("scope", []), "scope_hint": prov["scope_hint"],
                    "documents": counts.get(p, 0), "searchable": searchable.get(p, 0), "syncing": p in RUNNING,
                    "last_sync": {k: (rec.get("last_sync") or {}).get(k) for k in ("at", "documents", "skipped", "error", "warning", "calls")}
                    if rec.get("last_sync") else None,
                    "note": prov.get("note"), "reauth": reauth(p, rec), "login": login_view(p)})
    a = conns.get(AUTO) or {}
    auto = {"interval": AUTO_INTERVAL, "last_at": a.get("last_at"), "skipped": a.get("skipped") or [],
            "next_at": datetime.fromtimestamp(a["next_at"], timezone.utc).isoformat() if a.get("next_at") else None}
    return {"can_sync": db == LIVE_DB, "db": db, "live_db": LIVE_DB,
            "config_dir": str(config_dir()), "providers": out, "auto": auto, "composio": composio_api.creds() is not None}


# ---- 동기화 ----

def make(p: str, rec: dict):
    if rec.get("kind") != "composio":
        raise AuthError(f"{provider(p)['label']} 연결 방식이 바뀌었어요. Composio 로 다시 연결해 주세요. 받은 문서는 그대로예요.")
    return provider(p)["connector"](rec)


def start_cursor(c, prov: dict, cursor: dict) -> dict:
    """스냅샷이 가진 채널·워크스페이스는 FREEZE 이후만 받는다."""
    start = dict(cursor)
    for s in c.list_sources():
        if s in prov.get("snapshot", ()) and s not in start:
            start[s] = c.pos_of(export.FREEZE)
    return start


def to_row(p: str, d) -> dict:
    """커넥터 Document → ingest.upsert 행. 모든 커넥터 문서에 비밀값·전화번호 가리기(export.scrub)와 connector 표시."""
    row = asdict(d)
    row["body"] = export.scrub(row["body"])[0]
    row["title"] = export.scrub(row["title"] or "")[0]
    row["metadata"] = row["metadata"] | {"connector": p}
    return row


def unauthorized(e: Exception) -> bool:
    return isinstance(e, Unauthorized) or isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 401


def _sync(conn, p: str, embed: bool) -> dict:
    db = conn.execute("SELECT current_database()").fetchone()[0]
    if db != LIVE_DB:
        raise ConnectError(f"커넥터는 {LIVE_DB} 에만 씁니다(지금 {db}). QI_DSN 을 확인하세요.")
    prov = provider(p)
    rec = read_json("connections.json").get(p) or {}
    if not rec.get("connected_at"):
        raise ConnectError(f"{prov['label']} 가 연결되지 않았습니다.")
    conn.execute(CURSORS_DDL)
    key = p  # 예전 REST 경로(GitHub)와 같은 커서 키
    row = conn.execute("SELECT cursor FROM cursors WHERE source=%s", (key,)).fetchone()
    if not row and p in SEED:  # 예전 경로가 끝낸 자리부터(Slack 은 못 끝낸 채널 표시 pending 을 버린다)
        row = conn.execute("SELECT cursor - 'pending' FROM cursors WHERE source=%s", (SEED[p],)).fetchone()
    cursor = dict(row[0]) if row else {}

    c = make(p, rec)
    docs, new = c.incremental(start_cursor(c, prov, cursor))
    docs, notes = list(docs), getattr(c, "notes", {}) | {"calls": c.calls}
    ids, skipped = [], 0
    for d in docs:
        r = to_row(p, d)
        # 스냅샷(qi_company 에서 복제한) 문서는 덮어쓰지 않는다: 같은 Tiro 노트를 다시 받아도 생성 질문이 지워지지 않게
        if conn.execute("SELECT 1 FROM documents WHERE source_id=%s AND split_part(source, '/', 1)=%s "
                        "AND NOT metadata ? 'connector'", (r["source_id"], p)).fetchone():
            skipped += 1
            continue
        ids.append(ingest.upsert(conn, r))
    rewritten = sum(ingest.write_chunks(conn, i) for i in ids)
    if rewritten:
        ingest.rebuild_idf(conn)
    if embed and conn.execute("SELECT 1 FROM chunks WHERE embedding IS NULL LIMIT 1").fetchone():
        ingest.embed_chunks(conn)
        ingest.rebuild_novelty(conn)
    if new is not None:
        conn.execute("INSERT INTO cursors(source, cursor, updated_at) VALUES (%s, %s, now()) "
                     "ON CONFLICT (source) DO UPDATE SET cursor=EXCLUDED.cursor, updated_at=now()", (key, Jsonb(new)))
    return {"documents": len(ids), "skipped": skipped, "rewritten": rewritten} | notes


def sync(p: str, embed: bool = True) -> dict:
    """한 서비스 동기화. 결과(성공·오류·API 호출 수)를 connections.json last_sync 에 남긴다. 다른 동기화가 돌면 Busy."""
    provider(p)
    at, out, err = datetime.now(timezone.utc).isoformat(), None, None
    conn = common.connect()
    try:
        if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
            err = Busy("다른 동기화가 진행 중입니다.")
        else:
            try:
                out = _sync(conn, p, embed)
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    except (Exception, SystemExit) as e:  # common.embed 는 8번 실패하면 sys.exit 한다: 스레드가 조용히 죽지 않게
        err = e if isinstance(e, ConnectError) else auth_error(p, e) or forbidden(p, e) or ConnectError(safe(f"{type(e).__name__}: {e}"))
    finally:
        conn.close()
    with connections() as data:
        rec = data.setdefault(p, {})
        rec["last_sync"] = {"at": at, "error": str(err) if err else None} | (out or {})
        if isinstance(err, AuthError):
            rec["reauth"] = str(err)
        elif not err:
            rec.pop("reauth", None)
    if err:
        raise err
    return out


def auth_error(p: str, e: BaseException) -> AuthError | None:
    """동기화 중 서비스가 토큰을 거절한 것(401 은 이미 한 번 갱신해 다시 받은 뒤, Slack API 는 invalid_auth 등)."""
    if isinstance(e, Unauthorized) and str(e).startswith("Composio"):
        return AuthError(f"{e}. Composio 로그인이나 {provider(p)['label']} 연결을 다시 해 주세요.")
    if unauthorized(e):
        return AuthError(f"{provider(p)['label']} 가 토큰을 거절했습니다(401). 다시 연결해 주세요.")
    code = str(e).rsplit(": ", 1)[-1]
    if isinstance(e, RuntimeError) and str(e).startswith("Slack ") and code in SLACK_AUTH:  # connectors/slack.py 의 오류 모양
        return AuthError(f"Slack 이 토큰을 거절했습니다({code}). 다시 연결해 주세요.")
    return None


def forbidden(p: str, e: BaseException) -> ConnectError | None:
    """403: 계정은 맞는데 그 자료를 볼 권한이 없다(다시 연결로는 안 풀린다). GitHub 조직이 OAuth 앱을 막아 둔 경우가 흔하다."""
    if p == "slack" and isinstance(e, RuntimeError) and str(e).endswith(("channel_not_found", "not_in_channel")):
        ws = (read_json("connections.json").get("slack") or {}).get("workspace") or "이 워크스페이스"
        return ConnectError(f"{ws} 에는 받을 채널이 없어요. 동의한 회사 채널은 회사 워크스페이스에만 있어요. "
                            "회사 워크스페이스 계정으로 다시 연결하거나, 설정의 범위에 이 워크스페이스 채널을 넣어 주세요.")
    if not (isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 403):
        return None
    try:
        msg = str(e.response.json().get("message") or "")
    except ValueError:
        msg = ""
    what = e.request.url.path[:80]
    if "OAuth App access restrictions" in msg:
        return ConnectError(f"GitHub 조직이 외부 앱 접근을 막아 둬서 {what} 를 못 읽었어요. 조직 관리자가 GitHub 조직 설정 "
                            "Third-party access 에서 Composio 를 승인하면 받아져요. 그 저장소를 범위에서 빼면 나머지는 받아요.")
    return ConnectError(safe(f"{provider(p)['label']} 가 {what} 접근을 거절했어요(403). {msg[:120]}"))


RUNNING: set[str] = set()
_running = threading.Lock()


def first_sync(p: str):
    """연결하면 바로 받는다(화면이 승인 화면에 가 있어도 서버가 시작한다). 다른 동기화가 돌면 그것이 끝난 뒤 사용자가 누른다."""
    try:
        start_sync(p)
    except ConnectError as e:
        print(f"  첫 동기화 {p}: {e}", file=sys.stderr)


def start_sync(p: str):
    """웹 버튼: 백그라운드 스레드로 돌리고 화면은 status() 를 폴링한다."""
    provider(p)
    _start([p])


# 학습자가 뺀 서비스(Discord 2026-11-20, Tiro 2026-11-22. 연결 코드는 2026-11-28 지웠다). 받아 둔 문서는 DB 에 남고
# 답변·MCP 검색에서만 뺀다(agent.py·server.py)
HIDDEN = ("discord", "tiro")


def start_sync_all():
    """"모두 동기화"·자동 동기화: 연결됐고 다시 연결할 필요가 없는 것만, 등록표 순서대로, 한 번에 하나."""
    conns = read_json("connections.json")
    todo = [p for p in PROVIDERS if (conns.get(p) or {}).get("connected_at") and not reauth(p, conns[p])]
    if not todo:
        raise ConnectError("동기화할 연결이 없습니다(다시 연결이 필요한 서비스는 빼요).")
    _start(todo)


def _start(todo: list[str]):
    with _running:
        if RUNNING:
            raise Busy("다른 동기화가 진행 중입니다.")
        if any(login_running(x) for x in todo):
            raise Busy("로그인이 끝난 뒤 동기화해 주세요.")
        RUNNING.update(todo)

    def work():
        try:
            for x in todo:
                try:
                    sync(x)
                except Busy as e:  # 다른 프로세스(CLI)가 동기화 중: 나머지도 같은 이유로 막혀 last_sync 를 덮지 않게 멈춘다
                    print(f"  동기화 {x}: {e}", file=sys.stderr)
                    break
                except ConnectError as e:  # 한 서비스가 실패해도 다음 서비스는 계속
                    print(f"  동기화 {x}: {e}", file=sys.stderr)
                finally:
                    RUNNING.discard(x)
        finally:
            RUNNING.difference_update(todo)

    threading.Thread(target=work, daemon=True).start()


# ---- 자동 동기화 (docs/11, 간격은 AUTO_INTERVAL) ----

def auto_turn():
    """자동 동기화 한 차례: "모두 동기화"와 같은 경로(start_sync_all)를 부르고 건너뛴 이유를 남긴다.
    잠금 안에서 다음 차례를 먼저 정해 차례를 가져간다. 서버 둘이 같은 설정을 읽어도 한 번만 돌고, 도중에 죽어도 한 간격 뒤 다시 돈다.
    서버가 꺼져 있던 동안 놓친 차례는 다시 켤 때 한 번으로 친다."""
    now = time.time()
    with connections() as data:
        a = data.setdefault(AUTO, {})
        if a.get("next_at", 0) > now:
            return
        a["next_at"] = now + AUTO_INTERVAL
    try:  # 연결만 하면 따로 할 일이 없게 늘 돈다(켜고 끄는 스위치는 Slack 이 사용량을 쓰던 때의 것이라 없앴다)
        start_sync_all()
        skipped = []
    except Busy as e:
        skipped = [f"{e} 이번 차례는 건너뛰었어요."]
    except ConnectError as e:
        skipped = [str(e)]
    with connections() as data:
        data.setdefault(AUTO, {}).update(last_at=datetime.fromtimestamp(now, timezone.utc).isoformat(), skipped=skipped)


def auto_loop(stop: threading.Event):
    """웹 서버 프로세스 안의 스케줄러 스레드 하나. 차례가 되면 auto_turn. 차례는 설정 파일을 다시 읽어 안다."""
    while not stop.is_set():
        try:
            a = read_json("connections.json").get(AUTO) or {}
            left = a.get("next_at", 0) - time.time()
            if left <= 0:
                auto_turn()
                continue
        except Exception as e:  # 스케줄러가 조용히 죽지 않게. 다음 차례는 auto_turn 이 이미 미뤘다(safe() 는 깨진 설정 파일에서 또 실패한다)
            print(f"  자동 동기화 실패: {type(e).__name__}", file=sys.stderr)
            left = AUTO_POLL
        stop.wait(min(left, AUTO_POLL, AUTO_INTERVAL))


def start_auto() -> threading.Event:
    """web.py 의 lifespan 이 부른다(서버가 켜져 있는 동안만 돈다). 돌려준 Event 를 set 하면 멈춘다."""
    stop = threading.Event()
    with connections() as data:
        a = data.setdefault(AUTO, {})
        a["next_at"] = max(a.get("next_at") or 0, time.time() + AUTO_FIRST)
    threading.Thread(target=auto_loop, args=(stop,), daemon=True, name="auto-sync").start()
    return stop


# ---- Voyage 키(웹 오른쪽 위) ----
# 검색 임베딩·재순위에 쓴다. 웹에서 저장하면 QI_CONFIG_DIR/voyage.json(600)에 두고 이 프로세스에 바로 적용한다.
# 키 자체는 응답·로그에 내보내지 않는다(저장 여부와 출처만).

def voyage_account() -> dict:
    saved = bool(read_json(common.VOYAGE_FILE).get("key"))
    return {"set": bool(os.environ.get("VOYAGE_API_KEY")), "source": "web" if saved else "env" if os.environ.get("VOYAGE_API_KEY") else None}


def voyage_save(key) -> dict:
    """키를 Voyage 에 한 번 시험(임베딩 1건)하고 맞으면 저장한다. 틀리면 저장하지 않는다."""
    if not isinstance(key, str) or not re.fullmatch(r"\S{20,200}", key.strip()):
        raise ConnectError("Voyage API 키 형식이 아니에요. dash.voyageai.com 의 API Keys 에서 복사해 붙여 주세요")
    key = key.strip()
    import voyageai
    try:
        voyageai.Client(api_key=key, timeout=15).embed(["ping"], model=common.EMBED_MODEL, input_type="query")
    except Exception as e:
        raise ConnectError(f"키를 확인하지 못했어요: {safe(str(e), key)[:200]}")
    write_json(common.VOYAGE_FILE, {"key": key})
    os.environ["VOYAGE_API_KEY"] = key
    return voyage_account()


def voyage_remove() -> dict:
    """웹에서 저장한 키만 지운다(셸의 VOYAGE_API_KEY 는 이 서버를 다시 켜면 다시 쓰인다)."""
    p = config_dir() / common.VOYAGE_FILE
    if p.exists():
        if os.environ.get("VOYAGE_API_KEY") == read_json(common.VOYAGE_FILE).get("key"):
            os.environ.pop("VOYAGE_API_KEY", None)
        p.unlink()
    return voyage_account()
