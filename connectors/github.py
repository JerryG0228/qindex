"""GitHub REST: 이슈·PR 스레드(본문+댓글+리뷰 댓글) 1문서, README 1문서. 증분 = since(ISO 8601).

https://docs.github.com/en/rest/issues/issues#list-repository-issues
https://docs.github.com/en/rest/issues/comments#list-issue-comments-for-a-repository
https://docs.github.com/en/rest/pulls/comments#list-review-comments-in-a-repository
https://docs.github.com/en/rest/repos/contents#get-a-repository-readme
https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
"""
import base64, time
from collections import defaultdict
from datetime import datetime, timezone

import httpx

from .base import Connector, Document, iso, need_env


class GitHub(Connector):
    name = "github"
    base_url = "https://api.github.com"

    def __init__(self, repos: list[str] | None = None, token: str | None = None, transport: httpx.BaseTransport | None = None):
        self.repos = repos or []
        # 토큰은 부르는 쪽이 준다. gh 로그인 경로(connect)는 동기화할 때만 `gh auth token` 으로 읽어 넘기고 저장하지 않는다
        super().__init__({"Authorization": f"Bearer {need_env('GITHUB_TOKEN', token)}", "Accept": "application/vnd.github+json",
                          "X-GitHub-Api-Version": "2022-11-28"}, transport)

    scope_word = "저장소"
    skip_hint = "조직 저장소면 조직 관리자가 GitHub 조직 설정 Third-party access 에서 Composio 를 승인해야 받아요."

    def list_sources(self) -> list[str]:
        if not self.repos:  # 조직 전체(수천 건)를 기본으로 받지 않는다
            raise RuntimeError("GitHub 은 범위에 저장소(owner/name)를 1개 이상 넣어야 동기화합니다.")
        return self.repos

    def my_repos(self, limit: int = 300) -> list[dict]:
        """저장소 고르기 화면: 최근 push 순. 조직 저장소도 보이지만 고른 것만 받는다."""
        out = []
        for r in self.pages("/user/repos", sort="pushed", affiliation="owner,collaborator,organization_member", per_page=100):
            out.append({"name": r["full_name"], "private": r["private"], "pushed_at": r.get("pushed_at"),
                        "org": (r.get("owner") or {}).get("type") == "Organization"})
            if len(out) >= limit:
                break
        return out

    def retry_after(self, r: httpx.Response) -> float | None:
        if r.status_code in (403, 429) and "retry-after" in r.headers:  # 보조 레이트리밋
            return float(r.headers["retry-after"])
        if r.headers.get("x-ratelimit-remaining") == "0":
            wait = max(0.0, int(r.headers["x-ratelimit-reset"]) - time.time()) + 1
            if r.status_code in (403, 429):
                return wait
            print(f"  github: 남은 요청 0 → {wait:.0f}s 대기")
            time.sleep(wait)  # 이번 응답은 성공, 다음 요청부터 막히므로 미리 쉰다
        return None

    def pages(self, path: str, **params):
        url = path
        while url:
            r = self.request("GET", url, params=params)
            yield from r.json()
            url, params = r.links.get("next", {}).get("url"), None  # next URL 에 쿼리가 이미 들어 있다

    def fetch(self, repo: str, since: str | None):
        q = {"since": since} if since else {}
        issues = {i["number"]: i for i in self.pages(f"/repos/{repo}/issues", state="all", per_page=100, **q)}
        comments, reviews = defaultdict(list), defaultdict(list)
        if since is None:
            # 전량: 레포 단위 목록 몇 페이지로 모든 댓글을 받는다
            for c in self.pages(f"/repos/{repo}/issues/comments", per_page=100):
                comments[int(c["issue_url"].rsplit("/", 1)[1])].append(c)
            for c in self.pages(f"/repos/{repo}/pulls/comments", per_page=100):
                reviews[int(c["pull_request_url"].rsplit("/", 1)[1])].append(c)
        else:
            # 증분: since 로 받은 댓글은 바뀐 것뿐이라 스레드 본문을 다시 만들 수 없다 → 바뀐 이슈만 전체 댓글 재조회.
            # 댓글 수정만으로는 이슈 updated_at 이 안 바뀔 수 있어 since 목록에서 이슈 번호를 더 모은다.
            touched = set(issues)
            touched |= {int(c["issue_url"].rsplit("/", 1)[1]) for c in self.pages(f"/repos/{repo}/issues/comments", per_page=100, since=since)}
            touched |= {int(c["pull_request_url"].rsplit("/", 1)[1]) for c in self.pages(f"/repos/{repo}/pulls/comments", per_page=100, since=since)}
            for n in sorted(touched):
                issue = issues.get(n) or self.request("GET", f"/repos/{repo}/issues/{n}").json()
                issues[n] = issue
                if issue["comments"]:
                    comments[n] = list(self.pages(f"/repos/{repo}/issues/{n}/comments", per_page=100))
                if "pull_request" in issue:
                    reviews[n] = list(self.pages(f"/repos/{repo}/pulls/{n}/comments", per_page=100))
        for n, issue in sorted(issues.items()):
            yield self._thread(repo, issue, comments[n], reviews[n])
        readme = self._readme(repo, since)
        if readme:
            yield readme

    def _thread(self, repo: str, issue: dict, comments: list, reviews: list) -> tuple[Document, str]:
        kind = "PR" if "pull_request" in issue else "Issue"
        parts = [f"# {issue['title']}", f"{kind} #{issue['number']} · @{issue['user']['login']} · {issue['created_at']}",
                 issue.get("body") or ""]
        posts = [(c["created_at"], c["user"]["login"], c.get("body") or "") for c in comments]
        posts += [(c["created_at"], c["user"]["login"], f"({c['path']}) {c.get('body') or ''}") for c in reviews]
        for at, who, text in sorted(posts):
            parts.append(f"@{who} · {at}\n{text}")
        pos = max([issue["updated_at"]] + [c["updated_at"] for c in comments + reviews])
        return Document(
            source=f"github/{repo}", source_id=f"{repo}#{issue['number']}", url=issue["html_url"], title=issue["title"],
            body="\n\n".join(p for p in parts if p), author=issue["user"]["login"],
            created_at=iso(issue["created_at"]), updated_at=iso(pos), reactions=issue["reactions"]["total_count"],
            metadata={"repo": repo, "number": issue["number"], "kind": kind, "state": issue["state"],
                      "labels": [l["name"] for l in issue["labels"]], "comments": len(posts)},
        ), pos

    def _readme(self, repo: str, since: str | None) -> tuple[Document, str] | None:
        try:
            r = self.request("GET", f"/repos/{repo}/readme").json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise
        q = {"since": since} if since else {}
        commits = self.request("GET", f"/repos/{repo}/commits", params={"path": r["path"], "per_page": 1, **q}).json()
        if since and not commits:
            return None  # since 이후 README 안 바뀜
        at = commits[0]["commit"]["committer"]["date"] if commits else datetime.now(timezone.utc).isoformat()
        author = commits[0]["author"]["login"] if commits and commits[0].get("author") else None
        return Document(
            source=f"github/{repo}", source_id=f"{repo}:{r['path']}", url=r["html_url"], title=f"{repo} {r['path']}",
            body=base64.b64decode(r["content"]).decode("utf-8", "replace"), author=author, created_at=None,
            updated_at=iso(at), metadata={"repo": repo, "kind": "README", "sha": r["sha"]},
        ), at
