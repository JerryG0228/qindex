"""커넥터 공통: Document 스키마(계획서 §4.3), 인터페이스, HTTP 헬퍼(호출 수·레이트리밋)."""
import os, time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterator

import httpx


@dataclass
class Document:
    source: str
    source_id: str
    url: str | None
    title: str
    body: str
    author: str | None
    created_at: datetime | None
    updated_at: datetime
    parent_id: str | None = None
    reactions: int = 0
    metadata: dict = field(default_factory=dict)


def iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def need_env(name: str, value: str | None = None) -> str:
    v = value or os.environ.get(name)
    if not v:
        raise RuntimeError(f"{name} 환경변수가 없습니다. 토큰을 설정한 뒤 다시 실행하세요.")
    return v


class Connector:
    """구현할 것: list_sources(), fetch(scope, pos). backfill/incremental 은 여기서 조립한다.

    커서는 {범위: 위치} dict. 범위 = 레포·채널·워크스페이스, 위치 = 그 범위에서 본 마지막 시각/ts/snowflake 문자열.
    """
    name = ""
    base_url = ""
    min_interval = 0.0  # 요청 간 최소 간격(초). Notion 3 req/s
    max_retries = 8
    scope_word = "범위"   # 건너뛴 범위를 알릴 때 이름(채널·저장소·폴더)
    skip_hint = ""        # 건너뛴 까닭이 흔한 경우의 안내

    def __init__(self, headers: dict, transport: httpx.BaseTransport | None = None):
        # <NAME>_API_BASE (SLACK_API_BASE 등) 로 가짜 서버(dummy/fake_api.py)를 가리킬 수 있다. 없으면 실제 URL
        base = os.environ.get(f"{self.name.upper()}_API_BASE") or self.base_url
        self.http = httpx.Client(base_url=base, headers=headers, timeout=30, transport=transport)
        self.calls = 0
        self._last = 0.0

    def list_sources(self) -> list[str]:
        raise NotImplementedError

    def fetch(self, scope: str, pos: str | None) -> Iterator[tuple[Document, str]]:
        """pos 이후 바뀐 문서를 (문서, 그 문서의 위치) 로 낸다. pos=None 이면 전량."""
        raise NotImplementedError

    def pos_of(self, since: datetime) -> str:
        return since.isoformat()

    def pos_key(self, pos: str):
        return iso(pos)

    def backfill(self, since: datetime | None = None) -> Iterator[Document]:
        cursor = {s: self.pos_of(since) for s in self.list_sources()} if since else {}
        return self.incremental(cursor)[0]

    def skippable(self, e: Exception) -> bool:
        """그 범위 하나만 읽을 수 없다(권한 없음·없는 채널·저장소). 나머지 범위는 계속 받는다."""
        if isinstance(e, httpx.HTTPStatusError):
            return e.response.status_code in (403, 404)
        return isinstance(e, RuntimeError) and str(e).rsplit(": ", 1)[-1] in ("channel_not_found", "not_in_channel")

    def label(self, scope: str) -> str:
        return scope

    def incremental(self, cursor: dict[str, str]) -> tuple[Iterator[Document], dict[str, str]]:
        # ponytail: 새 커서를 알려면 끝까지 받아야 해서 리스트로 모은다. 소스당 수만 건을 넘으면 콜백/배치 저장으로
        new, docs, skipped = dict(cursor), [], []
        scopes = self.list_sources()
        for scope in scopes:
            got, last = [], new.get(scope)
            try:
                for doc, pos in self.fetch(scope, cursor.get(scope)):
                    if last is None or self.pos_key(pos) > self.pos_key(last):
                        last = pos
                    got.append(doc)
            except Exception as e:
                if not self.skippable(e):
                    raise
                skipped.append((scope, e))  # 그 범위는 커서도 그대로(다음 동기화에 다시 해 본다)
                continue
            docs += got
            if last is not None:
                new[scope] = last
        if skipped:
            if len(skipped) == len(scopes):
                raise skipped[0][1]  # 하나도 못 읽었다: 실패로 보인다
            names = [self.label(s) for s, _ in skipped]
            shown = ", ".join(names[:5]) + (f" 외 {len(names) - 5}개" if len(names) > 5 else "")
            msg = f"권한이 없거나 없는 {self.scope_word} {len(names)}개는 건너뛰었어요: {shown}.{' ' + self.skip_hint if self.skip_hint else ''}"
            self.notes = getattr(self, "notes", None) or {}
            self.notes["warning"] = " ".join(filter(None, [self.notes.get("warning"), msg]))
        return iter(docs), new

    def retry_after(self, r: httpx.Response) -> float | None:
        """다시 보내기 전 쉴 초. None 이면 재시도하지 않는다."""
        if r.status_code == 429:
            return float(r.headers.get("retry-after", 5))
        return None

    def request(self, method: str, url: str, **kw) -> httpx.Response:
        for _ in range(self.max_retries):
            gap = self.min_interval - (time.monotonic() - self._last)
            if gap > 0:
                time.sleep(gap)
            self._last = time.monotonic()
            r = self.http.request(method, url, **kw)
            self.calls += 1
            wait = self.retry_after(r)
            if wait is None:
                break
            print(f"  {self.name}: {r.status_code} 레이트리밋 → {wait:.0f}s 대기")
            time.sleep(wait)
        r.raise_for_status()
        return r
