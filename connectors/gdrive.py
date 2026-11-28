"""Google Drive REST v3: 범위 폴더(하위 폴더 포함)의 파일 1개 = 문서 1개. 증분 = 폴더별 마지막 modifiedTime.
Google 문서·시트·슬라이드는 글로 내보내고(export), 텍스트 파일은 그대로 받는다. PDF·Office·이미지는 건너뛴다(글로 바꿔 주는 API 가 없다).
소스·ID 는 예전 Claude Code 경로와 같다: source="gdrive", source_id=파일 ID.

https://developers.google.com/workspace/drive/api/reference/rest/v3/files/list
https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export
"""
from datetime import datetime, timedelta, timezone

import httpx

from .base import Connector, Document, iso, need_env

FOLDER = "application/vnd.google-apps.folder"
EXPORT = {"application/vnd.google-apps.document": "text/plain", "application/vnd.google-apps.spreadsheet": "text/csv",
          "application/vnd.google-apps.presentation": "text/plain"}
PLAIN = {"text/plain", "text/markdown", "text/csv"}
FIRST_DAYS = 90  # 첫 동기화는 최근 90일에 바뀐 파일만(예전 Claude Code 경로와 같다)
FIELDS = "nextPageToken,files(id,name,mimeType,modifiedTime,createdTime,webViewLink,owners(displayName))"


class Drive(Connector):
    name = "gdrive"
    scope_word = "폴더"
    base_url = "https://www.googleapis.com"

    def __init__(self, folders: list[str], token: str | None = None, transport: httpx.BaseTransport | None = None):
        self.folders = list(folders)
        self.notes: dict = {}
        super().__init__({"Authorization": f"Bearer {need_env('GDRIVE_TOKEN', token)}"}, transport)

    def list_sources(self) -> list[str]:
        return self.folders

    def fetch(self, root: str, pos: str | None):
        since = pos or (datetime.now(timezone.utc) - timedelta(days=FIRST_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        todo, seen, skipped = [root], set(), 0
        while todo:
            folder = todo.pop()
            if folder in seen:
                continue
            seen.add(folder)
            # 내 드라이브 전체(root)는 폴더를 걷지 않고 바뀐 내 파일만 한 번에 찾는다. 폴더마다 호출하면 Composio 사용량이 커진다
            where = f"'me' in owners and mimeType != '{FOLDER}' and modifiedTime > '{since}'" if folder == "root" else \
                f"'{folder}' in parents and (mimeType = '{FOLDER}' or modifiedTime > '{since}')"
            q = {"q": f"{where} and trashed = false",
                 "fields": FIELDS, "pageSize": 100, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            while True:
                j = self.request("GET", "/drive/v3/files", params=q).json()
                for f in j.get("files", []):
                    if f["mimeType"] == FOLDER:
                        todo.append(f["id"])
                    elif f["mimeType"] in EXPORT or f["mimeType"] in PLAIN:
                        if body := self.text(f).strip():
                            yield self._doc(f, folder, body), f["modifiedTime"]
                    else:
                        skipped += 1
                if not j.get("nextPageToken"):
                    break
                q["pageToken"] = j["nextPageToken"]
        if skipped:
            self.notes["warning"] = f"글로 읽을 수 없는 파일(PDF·Office·이미지 등) {skipped}개는 건너뛰었어요."

    def text(self, f: dict) -> str:
        if f["mimeType"] in EXPORT:
            return self.request("GET", f"/drive/v3/files/{f['id']}/export", params={"mimeType": EXPORT[f["mimeType"]]}).text
        return self.request("GET", f"/drive/v3/files/{f['id']}", params={"alt": "media"}).text

    def _doc(self, f: dict, parent: str, body: str) -> Document:
        return Document(source="gdrive", source_id=f["id"], url=f.get("webViewLink"), title=f.get("name") or f["id"], body=body,
                        author=((f.get("owners") or [{}])[0]).get("displayName"),
                        created_at=iso(f["createdTime"]) if f.get("createdTime") else None, updated_at=iso(f["modifiedTime"]),
                        parent_id=parent, metadata={"mime": f["mimeType"], "via": "composio"})
