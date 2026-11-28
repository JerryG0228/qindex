"""Notion API (2026-03-11): 통합에 연결된 페이지 1개 = 문서 1개. 본문은 블록 트리를 재귀로 읽은 plain_text.
증분 = last_edited_time 내림차순 검색 후 커서 이하가 나오면 중단.

https://developers.notion.com/reference/post-search
https://developers.notion.com/reference/get-block-children
https://developers.notion.com/reference/request-limits  (평균 3 req/s, 429 + Retry-After)
"""
import httpx

from .base import Connector, Document, iso, need_env

VERSION = "2026-03-11"


def _plain(rich: list) -> str:
    return "".join(x.get("plain_text", "") for x in rich)


class Notion(Connector):
    name = "notion"
    base_url = "https://api.notion.com"
    min_interval = 1 / 3

    def __init__(self, token: str | None = None, transport: httpx.BaseTransport | None = None, workspace: str = "workspace"):
        self.workspace = workspace  # 소스 이름 notion/<워크스페이스 이름>. OAuth 토큰 응답의 workspace_name
        super().__init__({"Authorization": f"Bearer {need_env('NOTION_TOKEN', token)}", "Notion-Version": VERSION}, transport)

    def list_sources(self) -> list[str]:
        return ["workspace"]  # search 는 통합에 공유된 전체가 범위

    def fetch(self, scope: str, pos: str | None):
        body = {"filter": {"property": "object", "value": "page"},
                "sort": {"timestamp": "last_edited_time", "direction": "descending"}, "page_size": 100}
        while True:
            j = self.request("POST", "/v1/search", json=body).json()
            for p in j["results"]:
                if pos and iso(p["last_edited_time"]) <= iso(pos):
                    return
                if "properties" in p:  # partial page 객체는 건너뜀
                    yield self._doc(p), p["last_edited_time"]
            if not j.get("has_more"):
                return
            body["start_cursor"] = j["next_cursor"]

    def blocks(self, block_id: str, depth: int = 0):
        params = {"page_size": 100}
        while True:
            j = self.request("GET", f"/v1/blocks/{block_id}/children", params=params).json()
            for b in j["results"]:
                t = b["type"]
                data = b.get(t) or {}
                # ponytail: rich_text·표 셀만 뽑는다. 수식·임베드·파일은 버림
                text = _plain(data.get("rich_text", [])) or " | ".join(_plain(c) for c in data.get("cells", []))
                if text:
                    yield "  " * depth + text
                if b.get("has_children") and t not in ("child_page", "child_database"):  # 하위 페이지는 search 가 따로 준다
                    yield from self.blocks(b["id"], depth + 1)
            if not j.get("has_more"):
                return
            params["start_cursor"] = j["next_cursor"]

    def _doc(self, p: dict) -> Document:
        title = next((_plain(v["title"]) for v in p["properties"].values() if v.get("type") == "title"), "") or p["id"]
        parent = p.get("parent") or {}
        return Document(
            source=f"notion/{self.workspace}", source_id=p["id"], url=p.get("url"), title=title,
            body="\n\n".join([f"# {title}", *self.blocks(p["id"])]), author=(p.get("created_by") or {}).get("id"),
            created_at=iso(p["created_time"]), updated_at=iso(p["last_edited_time"]),
            parent_id=parent.get(parent.get("type")) if parent.get("type") != "workspace" else None,
            metadata={"parent_type": parent.get("type")},
        )
