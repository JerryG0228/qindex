"""Slack Web API: 채널의 최상위 메시지 1개 = 문서 1개 (스레드면 부모+답글을 합친다). 증분 = 채널별 마지막 ts → oldest.

https://docs.slack.dev/reference/methods/conversations.list
https://docs.slack.dev/reference/methods/conversations.history
https://docs.slack.dev/reference/methods/conversations.replies
https://docs.slack.dev/reference/methods/reactions.get  (reactions: [{name, users, count}])
"""
from datetime import datetime, timezone

import httpx

from .base import Connector, Document, need_env


def _dt(ts: str) -> datetime:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc)


class Slack(Connector):
    name = "slack"
    base_url = "https://slack.com/api"

    def __init__(self, channels: list[str] | None = None, token: str | None = None,
                 transport: httpx.BaseTransport | None = None, names: dict[str, str] | None = None,
                 noise: set[str] = frozenset(), pii: set[str] = frozenset()):
        """channels: 채널 ID 또는 이름. names: 이미 아는 {ID: 이름}(소스 이름이 스냅샷과 같게). noise·pii: export.NOISE·PII"""
        self.channels, self.names, self.noise, self.pii = channels, dict(names or {}), noise, pii
        self._team_url = None
        self._sources = None
        super().__init__({"Authorization": f"Bearer {need_env('SLACK_BOT_TOKEN', token)}"}, transport)

    scope_word = "채널"
    skip_hint = "회사 채널은 회사 워크스페이스 계정으로 연결해야 받아요."

    def label(self, scope: str) -> str:
        return f"#{self.names[scope]}" if scope in self.names else scope

    def api(self, method: str, **params) -> dict:
        j = self.request("GET", f"/{method}", params=params).json()
        if not j.get("ok"):
            raise RuntimeError(f"Slack {method}: {j.get('error')}")
        return j

    def paged(self, method: str, key: str, **params):
        while True:
            j = self.api(method, **params)
            yield from j[key]
            cur = (j.get("response_metadata") or {}).get("next_cursor")
            if not cur:
                return
            params["cursor"] = cur

    def list_sources(self) -> list[str]:
        if self._sources is not None:
            return self._sources
        listed = {}
        if not self.channels or any(c not in self.names for c in self.channels):
            listed = {c["id"]: c for c in self.paged("conversations.list", "channels", types="public_channel,private_channel",
                                                     exclude_archived="true", limit=200)}
            self.names |= {i: c["name"] for i, c in listed.items() if i not in self.names}
        if not self.channels:
            # 토큰 주인이 들어가 있지 않은 채널은 history 가 not_in_channel 로 실패한다
            self._sources = [i for i, c in listed.items() if c.get("is_member")]
            return self._sources
        by_name = {n: i for i, n in self.names.items()}
        self._sources = []
        for c in self.channels:
            cid = c if c in self.names else by_name.get(c.lstrip("#"))
            if cid is None:
                raise RuntimeError(f"Slack 채널을 찾지 못했습니다: {c}")
            self._sources.append(cid)
        self._sources = list(dict.fromkeys(self._sources))  # 기본 채널을 범위에 또 적어도 한 번만
        return self._sources

    def pos_of(self, since: datetime) -> str:
        return f"{since.timestamp():.6f}"

    def pos_key(self, pos: str):
        return float(pos)

    def fetch(self, channel: str, oldest: str | None):
        if self._team_url is None:
            self._team_url = self.api("auth.test").get("url", "")  # 퍼머링크 조립용 https://<ws>.slack.com/
        q = {"oldest": oldest} if oldest else {}
        for m in self.paged("conversations.history", "messages", channel=channel, limit=200, **q):
            if m.get("thread_ts", m["ts"]) != m["ts"]:
                continue  # "채널에도 보내기" 답글. 부모 스레드 문서에 들어간다
            thread = list(self.paged("conversations.replies", "messages", channel=channel, ts=m["ts"], limit=200)) \
                if m.get("reply_count") else [m]
            ids = [{x.get("user"), x.get("bot_id")} - {None} for x in thread]
            if any(i & self.pii for i in ids):
                continue  # 외부인 정보를 올리는 봇이 낀 스레드는 통째로 뺀다
            if ids[0] & self.noise and all(i & self.noise for i in ids[1:]):
                continue  # 알림 봇: 사람이 답한 스레드만 남긴다
            yield self._doc(channel, thread), m["ts"]

    def _doc(self, channel: str, thread: list[dict]) -> Document:
        parent = thread[0]
        # ponytail: 작성자는 user ID 그대로. 이름이 필요하면 users.info(users:read) 캐시
        body = "\n\n".join(f"@{m.get('user') or m.get('bot_id')} · {_dt(m['ts']).isoformat()}\n{m.get('text', '')}"
                           for m in thread)
        first_line = (parent.get("text") or "").strip().split("\n", 1)[0]
        return Document(
            source=f"slack/{self.names.get(channel, channel)}", source_id=f"{channel}/{parent['ts']}",
            url=f"{self._team_url.rstrip('/')}/archives/{channel}/p{parent['ts'].replace('.', '')}" if self._team_url else None,
            title=first_line[:80] or parent["ts"], body=body, author=parent.get("user"),
            created_at=_dt(parent["ts"]), updated_at=_dt(max((m["ts"] for m in thread), key=float)),
            reactions=sum(r.get("count", 0) for m in thread for r in m.get("reactions", [])),
            metadata={"channel": channel, "replies": len(thread) - 1},
        )
