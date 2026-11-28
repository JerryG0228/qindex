"""커넥터 모의 테스트(naive/tests 에서 옮김): httpx.MockTransport 로 공식 문서 예시와 같은 모양의 응답을 돌려준다.

GitHub 은 naive 시절 실 API 로도 검증했다(docs/02-connectors.md). 실제 운영은 Composio proxy 로 같은 커넥터를 부른다(test_composio).
qindex 에서 바꾼 것: 소스 이름(slack/<채널> 등), Slack 봇 필터(export.NOISE·PII), GitHub 범위 필수.
응답 모양 출처:
- GitHub  https://docs.github.com/en/rest/issues/issues#list-repository-issues
          https://docs.github.com/en/rest/issues/comments#list-issue-comments-for-a-repository
          https://docs.github.com/en/rest/pulls/comments#list-review-comments-in-a-repository
          https://docs.github.com/en/rest/repos/contents#get-a-repository-readme
          https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
- Slack   https://docs.slack.dev/reference/methods/conversations.list
          https://docs.slack.dev/reference/methods/conversations.history
          https://docs.slack.dev/reference/methods/conversations.replies
          https://docs.slack.dev/reference/methods/reactions.get  (reactions 배열 모양)
- Notion  https://developers.notion.com/reference/post-search
          https://developers.notion.com/reference/get-block-children
"""
import base64, json
from datetime import datetime, timezone

import httpx
import pytest

from connectors import GitHub, Notion, Slack


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """레이트리밋·스로틀 대기를 건너뛰고 몇 초 쉬려 했는지 모은다."""
    slept = []
    monkeypatch.setattr("time.sleep", slept.append)
    return slept


def mock(routes):
    """routes(request) -> (status, json, headers) 또는 json. 호출된 요청을 기록한다."""
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        out = routes(request)
        status, body, headers = out if isinstance(out, tuple) else (200, out, {})
        return httpx.Response(status, json=body, headers=headers)

    return httpx.MockTransport(handler), seen


# ---------- GitHub ----------

def gh_user(login):
    return {"login": login, "id": 1, "type": "User"}


def gh_issue(n, title, updated, pr=False, reactions=0, comments=0):
    i = {"id": 1000 + n, "number": n, "title": title, "body": f"{title} 본문", "state": "open",
         "html_url": f"https://github.com/o/r/{'pull' if pr else 'issues'}/{n}", "user": gh_user("alice"),
         "labels": [{"id": 1, "name": "bug"}], "comments": comments, "created_at": "2026-01-01T00:00:00Z",
         "updated_at": updated, "reactions": {"url": "", "total_count": reactions, "+1": reactions}}
    if pr:
        i["pull_request"] = {"url": f"https://api.github.com/repos/o/r/pulls/{n}"}
    return i


def gh_comment(n, who, at, body):
    return {"id": hash((n, at)) & 0xffff, "issue_url": f"https://api.github.com/repos/o/r/issues/{n}",
            "html_url": "", "body": body, "user": gh_user(who), "created_at": at, "updated_at": at,
            "reactions": {"total_count": 0}}


def gh_review(n, who, at, body):
    return {"id": 7, "pull_request_url": f"https://api.github.com/repos/o/r/pulls/{n}", "path": "src/a.py",
            "diff_hunk": "@@", "body": body, "user": gh_user(who), "created_at": at, "updated_at": at, "html_url": ""}


README = {"type": "file", "encoding": "base64", "path": "README.md", "sha": "abc", "name": "README.md",
          "html_url": "https://github.com/o/r/blob/main/README.md",
          "content": base64.b64encode("# 형태소 분석기\n\n설치 방법".encode()).decode()}
COMMITS = [{"sha": "c1", "commit": {"committer": {"date": "2026-02-01T00:00:00Z"}}, "author": gh_user("bob")}]


def github_routes(req):
    p, q = req.url.path, req.url.params
    since = q.get("since")
    if p == "/repos/o/r/issues":
        if since:
            return [gh_issue(1, "버그 리포트", "2026-03-01T00:00:00Z", reactions=3, comments=2)]
        if q.get("page") == "2":
            return [gh_issue(2, "기능 PR", "2026-02-10T00:00:00Z", pr=True)]
        return (200, [gh_issue(1, "버그 리포트", "2026-02-05T00:00:00Z", reactions=3, comments=1)],
                {"link": '<https://api.github.com/repos/o/r/issues?state=all&per_page=100&page=2>; rel="next", '
                         '<https://api.github.com/repos/o/r/issues?state=all&per_page=100&page=2>; rel="last"'})
    if p == "/repos/o/r/issues/comments":
        return [] if since else [gh_comment(1, "bob", "2026-01-02T00:00:00Z", "재현됩니다"),
                                 gh_comment(2, "carol", "2026-02-10T00:00:00Z", "LGTM")]
    if p == "/repos/o/r/pulls/comments":
        return [] if since else [gh_review(2, "dave", "2026-02-09T00:00:00Z", "여기 오타")]
    if p == "/repos/o/r/issues/1/comments":  # 증분: 스레드 전체 재조회
        return [gh_comment(1, "bob", "2026-01-02T00:00:00Z", "재현됩니다"),
                gh_comment(1, "alice", "2026-03-01T00:00:00Z", "고쳤습니다")]
    if p == "/repos/o/r/readme":
        return README
    if p == "/repos/o/r/commits":
        return [] if since else COMMITS
    raise AssertionError(f"예상 못한 요청 {req.url}")


def test_github_backfill_threads_pagination_readme():
    t, seen = mock(github_routes)
    gh = GitHub(["o/r"], token="x", transport=t)
    docs, cur = gh.incremental({})
    docs = {d.source_id: d for d in docs}
    assert set(docs) == {"o/r#1", "o/r#2", "o/r:README.md"}  # Link rel=next 로 2페이지째 PR 까지
    assert {d.source for d in docs.values()} == {"github/o/r"}
    i1, pr = docs["o/r#1"], docs["o/r#2"]
    assert i1.reactions == 3 and i1.title == "버그 리포트" and i1.author == "alice"
    assert "@bob" in i1.body and "재현됩니다" in i1.body
    assert pr.metadata["kind"] == "PR" and "(src/a.py) 여기 오타" in pr.body and "LGTM" in pr.body
    assert pr.body.index("여기 오타") < pr.body.index("LGTM")  # 시간순 조립
    assert docs["o/r:README.md"].body.startswith("# 형태소 분석기") and docs["o/r:README.md"].author == "bob"
    assert cur == {"o/r": "2026-02-10T00:00:00Z"}  # 본 것 중 최대 updated_at
    assert seen[0].headers["authorization"] == "Bearer x"
    assert gh.calls == len(seen) == 6


def test_github_incremental_rebuilds_whole_thread():
    t, seen = mock(github_routes)
    gh = GitHub(["o/r"], token="x", transport=t)
    docs, cur = gh.incremental({"o/r": "2026-02-20T00:00:00Z"})
    docs = list(docs)
    assert [d.source_id for d in docs] == ["o/r#1"]  # README 는 since 이후 커밋 없음 → 건너뜀
    assert "재현됩니다" in docs[0].body and "고쳤습니다" in docs[0].body  # 예전 댓글도 유지
    assert all(r.url.params.get("since") == "2026-02-20T00:00:00Z" for r in seen
               if r.url.path in ("/repos/o/r/issues", "/repos/o/r/issues/comments", "/repos/o/r/pulls/comments"))
    assert cur == {"o/r": "2026-03-01T00:00:00Z"}


def test_github_rate_limit_sleeps_until_reset(no_sleep):
    reset = int(datetime.now(timezone.utc).timestamp()) + 30
    state = {"n": 0}

    def routes(req):
        state["n"] += 1
        if state["n"] == 1:
            return 403, {"message": "API rate limit exceeded"}, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}
        return README

    gh = GitHub(["o/r"], token="x", transport=mock(routes)[0])
    assert gh.request("GET", "/repos/o/r/readme").json()["path"] == "README.md"
    assert gh.calls == 2 and 25 <= no_sleep[0] <= 32


# ---------- Slack ----------

def slack_routes(req):
    p, q = req.url.path, req.url.params
    if p == "/api/auth.test":
        return {"ok": True, "url": "https://acme.slack.com/", "team": "Acme", "user": "bot"}
    if p == "/api/conversations.list":
        if not q.get("cursor"):
            return {"ok": True, "channels": [{"id": "C1", "name": "general", "is_member": True, "is_private": False, "is_archived": False},
                                             {"id": "C9", "name": "random", "is_member": False, "is_private": False, "is_archived": False}],
                    "response_metadata": {"next_cursor": "dGVhbTpDMDYxRkE1UEI="}}
        return {"ok": True, "channels": [{"id": "C2", "name": "dev", "is_member": True, "is_private": True, "is_archived": False}],
                "response_metadata": {"next_cursor": ""}}
    if p == "/api/conversations.history":
        oldest = q.get("oldest")
        msgs = [
            {"type": "message", "user": "U061F7AUR", "text": "배포 절차 질문\n자세히", "thread_ts": "1482960137.003543",
             "reply_count": 2, "ts": "1482960137.003543", "reactions": [{"name": "eyes", "users": ["W1"], "count": 1}]},
            {"type": "message", "subtype": "thread_broadcast", "user": "U2", "text": "채널에도 보냄",
             "thread_ts": "1482960137.003543", "ts": "1483037603.017503"},
            {"type": "message", "user": "U123ABC456", "text": "공지: 점검", "ts": "1512085950.000216",
             "reactions": [{"name": "grinning", "users": ["W222222"], "count": 1}, {"name": "question", "users": ["W333333"], "count": 2}]},
        ]
        if oldest:
            msgs = [m for m in msgs if float(m["ts"]) > float(oldest)]
            return {"ok": True, "messages": msgs, "has_more": False, "response_metadata": {"next_cursor": ""}}
        if not q.get("cursor"):
            return {"ok": True, "messages": msgs[2:], "has_more": True, "pin_count": 0,
                    "response_metadata": {"next_cursor": "bmV4dF90czoxNTEyMDg1ODYxMDAwNTQz"}}
        return {"ok": True, "messages": msgs[:2], "has_more": False, "pin_count": 0, "response_metadata": {"next_cursor": ""}}
    if p == "/api/conversations.replies":
        assert q["ts"] == "1482960137.003543"
        return {"ok": True, "has_more": False, "response_metadata": {"next_cursor": ""}, "messages": [
            {"type": "message", "user": "U061F7AUR", "text": "배포 절차 질문\n자세히", "thread_ts": "1482960137.003543",
             "reply_count": 2, "ts": "1482960137.003543", "reactions": [{"name": "eyes", "users": ["W1"], "count": 1}]},
            {"type": "message", "user": "U2", "text": "make deploy 입니다", "thread_ts": "1482960137.003543", "ts": "1483037603.017503",
             "reactions": [{"name": "+1", "users": ["W1", "W2"], "count": 3}]},
            {"type": "message", "user": "U3", "text": "감사합니다", "thread_ts": "1482960137.003543", "ts": "1483037700.000100"},
        ]}
    raise AssertionError(f"예상 못한 요청 {req.url}")


def test_slack_list_sources_skips_non_member_and_paginates():
    s = Slack(token="xoxb-1", transport=mock(slack_routes)[0])
    assert s.list_sources() == ["C1", "C2"]


def test_slack_threads_reactions_cursor():
    t, seen = mock(slack_routes)
    s = Slack(channels=["C1"], token="xoxb-1", transport=t)
    docs, cur = s.incremental({})
    docs = {d.source_id: d for d in docs}
    assert set(docs) == {"C1/1482960137.003543", "C1/1512085950.000216"}  # broadcast 답글은 따로 문서가 아니다
    th = docs["C1/1482960137.003543"]
    assert th.metadata["replies"] == 2 and "make deploy" in th.body and "감사합니다" in th.body
    assert th.reactions == 1 + 3 and th.title == "배포 절차 질문"
    assert th.url == "https://acme.slack.com/archives/C1/p1482960137003543"
    assert th.source == "slack/general"  # 채널 이름은 conversations.list 에서
    assert th.updated_at == datetime.fromtimestamp(1483037700.0001, tz=timezone.utc)
    assert docs["C1/1512085950.000216"].reactions == 3
    assert cur == {"C1": "1512085950.000216"}
    assert seen[0].headers["authorization"] == "Bearer xoxb-1"
    # 증분: oldest=커서 → 새 메시지 없음
    docs2, cur2 = s.incremental(cur)
    assert list(docs2) == [] and cur2 == cur
    assert seen[-1].url.params["oldest"] == "1512085950.000216"


def test_slack_api_error_raises():
    s = Slack(channels=["C1"], token="xoxb-1", transport=mock(lambda r: {"ok": False, "error": "not_in_channel"})[0])
    with pytest.raises(RuntimeError, match="not_in_channel"):
        s.incremental({})


# ---------- Notion ----------

def n_rich(text):
    return [{"type": "text", "text": {"content": text, "link": None}, "annotations": {}, "plain_text": text, "href": None}]


def n_page(pid, title, edited, parent=None):
    return {"object": "page", "id": pid, "created_time": "2026-01-01T00:00:00.000Z", "last_edited_time": edited,
            "in_trash": False, "is_archived": False, "is_locked": False, "url": f"https://www.notion.so/{pid}",
            "public_url": None, "parent": parent or {"type": "workspace", "workspace": True},
            "properties": {"title": {"id": "title", "type": "title", "title": n_rich(title)}},
            "icon": None, "cover": None, "created_by": {"object": "user", "id": "user-1"},
            "last_edited_by": {"object": "user", "id": "user-1"}}


def n_block(bid, typ, text=None, has_children=False, **extra):
    b = {"object": "block", "id": bid, "type": typ, "has_children": has_children, "in_trash": False,
         "created_time": "2026-01-01T00:00:00.000Z", "last_edited_time": "2026-01-01T00:00:00.000Z",
         "parent": {"type": "page_id", "page_id": "p1"}}
    b[typ] = extra or {"rich_text": n_rich(text), "color": "default"}
    return b


def notion_routes(req):
    p = req.url.path
    assert req.headers["notion-version"] == "2026-03-11"
    if p == "/v1/search":
        body = json.loads(req.content)
        assert body["sort"] == {"timestamp": "last_edited_time", "direction": "descending"}
        if "start_cursor" not in body:
            return {"object": "list", "type": "page_or_data_source", "page_or_data_source": {}, "has_more": True,
                    "next_cursor": "c-2", "results": [n_page("p1", "온보딩 가이드", "2026-03-02T00:00:00.000Z")]}
        return {"object": "list", "type": "page_or_data_source", "page_or_data_source": {}, "has_more": False,
                "next_cursor": None, "results": [
                    n_page("p2", "하위 문서", "2026-02-01T00:00:00.000Z", {"type": "page_id", "page_id": "p1"})]}
    if p == "/v1/blocks/p1/children":
        if not req.url.params.get("start_cursor"):
            return {"object": "list", "type": "block", "block": {}, "has_more": True, "next_cursor": "b-2", "results": [
                n_block("b1", "heading_2", "설치"), n_block("b2", "bulleted_list_item", "uv sync", has_children=True)]}
        return {"object": "list", "type": "block", "block": {}, "has_more": False, "next_cursor": None, "results": [
            n_block("b3", "child_page", has_children=True, title="하위 문서"),
            n_block("b4", "table_row", cells=[n_rich("키"), n_rich("값")])]}
    if p == "/v1/blocks/b2/children":
        return {"object": "list", "type": "block", "block": {}, "has_more": False, "next_cursor": None,
                "results": [n_block("b5", "paragraph", "docker compose up")]}
    if p == "/v1/blocks/p2/children":
        return {"object": "list", "type": "block", "block": {}, "has_more": False, "next_cursor": None,
                "results": [n_block("b6", "paragraph", "하위 본문")]}
    raise AssertionError(f"예상 못한 요청 {req.url}")


def test_notion_search_blocks_recursion_throttle(no_sleep):
    t, seen = mock(notion_routes)
    n = Notion(token="secret", transport=t)
    docs, cur = n.incremental({})
    docs = {d.source_id: d for d in docs}
    p1 = docs["p1"]
    assert p1.title == "온보딩 가이드" and p1.parent_id is None and p1.source == "notion/workspace"
    assert p1.body.split("\n\n") == ["# 온보딩 가이드", "설치", "uv sync", "  docker compose up", "키 | 값"]
    assert not any(r.url.path == "/v1/blocks/b3/children" for r in seen)  # child_page 는 재귀 안 함
    assert docs["p2"].parent_id == "p1"
    assert cur == {"workspace": "2026-03-02T00:00:00.000Z"}
    assert len(no_sleep) >= len(seen) - 2  # 3 req/s 스로틀


def test_notion_incremental_stops_at_cursor():
    t, seen = mock(notion_routes)
    n = Notion(token="secret", transport=t)
    docs, cur = n.incremental({"workspace": "2026-03-02T00:00:00.000Z"})
    assert list(docs) == [] and len(seen) == 1  # 첫 결과가 커서 이하 → 더 안 부름


# ---------- 공통 ----------

@pytest.mark.parametrize("cls,env,kw", [(Slack, "SLACK_BOT_TOKEN", {}), (Notion, "NOTION_TOKEN", {}),
                                        (GitHub, "GITHUB_TOKEN", {"repos": ["o/r"]})])
def test_missing_token_is_clear_error(monkeypatch, cls, env, kw):
    monkeypatch.delenv(env, raising=False)
    with pytest.raises(RuntimeError, match=env):
        cls(**kw)


# ---------- qindex 에서 더한 동작 ----------

def slack_bot_routes(req):
    p, q = req.url.path, req.url.params
    if p == "/api/auth.test":
        return {"ok": True, "url": "https://acme.slack.com/"}
    if p == "/api/conversations.list":
        return {"ok": True, "channels": [{"id": "C1", "name": "general", "is_member": True}], "response_metadata": {"next_cursor": ""}}
    if p == "/api/conversations.history":
        return {"ok": True, "has_more": False, "response_metadata": {"next_cursor": ""}, "messages": [
            {"user": "UALERT", "text": "알림만 있는 스레드", "ts": "1.000001", "thread_ts": "1.000001", "reply_count": 1},
            {"user": "UALERT", "text": "사람이 답한 알림", "ts": "2.000001", "thread_ts": "2.000001", "reply_count": 1},
            {"user": "UALERT", "bot_id": "BALERT", "text": "단독 알림", "ts": "3.000001"},
            {"bot_id": "BFORM", "text": "신청서: 홍길동", "ts": "4.000001"},
            {"user": "U1", "text": "사람 질문", "ts": "5.000001", "thread_ts": "5.000001", "reply_count": 1},
        ]}
    if p == "/api/conversations.replies":
        replies = {"1.000001": [{"user": "UALERT", "text": "재알림", "ts": "1.000002"}],
                   "2.000001": [{"user": "U1", "text": "확인했습니다", "ts": "2.000002"}],
                   "5.000001": [{"bot_id": "BFORM", "text": "신청서 첨부", "ts": "5.000002"}]}[q["ts"]]
        parent = {"user": "UALERT", "ts": q["ts"], "text": "부모"} if q["ts"] != "5.000001" else {"user": "U1", "ts": q["ts"], "text": "사람 질문"}
        return {"ok": True, "has_more": False, "response_metadata": {"next_cursor": ""}, "messages": [parent, *replies]}
    raise AssertionError(f"예상 못한 요청 {req.url}")


def test_slack_drops_noise_and_pii_threads():
    t, seen = mock(slack_bot_routes)
    s = Slack(channels=["C1"], token="xoxp-1", transport=t, names={"C1": "general"}, noise={"UALERT"}, pii={"BFORM"})
    docs = {d.source_id: d for d in s.incremental({})[0]}
    # 알림 봇은 사람이 답한 스레드만, 외부인 정보 봇은 답글로 끼어도 스레드째 뺀다
    assert set(docs) == {"C1/2.000001"} and docs["C1/2.000001"].source == "slack/general"
    assert not any(r.url.path == "/api/conversations.list" for r in seen)  # 이름을 아는 채널은 목록을 안 부른다


def test_slack_channel_by_name_and_unknown_channel():
    s = Slack(channels=["#general"], token="xoxp-1", transport=mock(slack_routes)[0])
    assert s.list_sources() == ["C1"]
    with pytest.raises(RuntimeError, match="없는채널"):
        Slack(channels=["없는채널"], token="xoxp-1", transport=mock(slack_routes)[0]).list_sources()


def test_github_needs_repo_scope():
    t, seen = mock(github_routes)
    with pytest.raises(RuntimeError, match="저장소"):
        GitHub(token="x", transport=t).incremental({})
    assert seen == []  # 범위 없이 조직 전체를 훑지 않는다


def test_unreadable_channel_is_skipped_not_fatal():
    """채널 하나가 channel_not_found 면 그 채널만 건너뛰고(커서도 그대로) 나머지는 받는다. 전부 못 읽으면 실패."""
    def routes(req):
        if req.url.path == "/api/conversations.history" and req.url.params["channel"] == "CGONE":
            return {"ok": False, "error": "channel_not_found"}
        return slack_routes(req)
    s = Slack(channels=["C1", "CGONE"], token="x", transport=mock(routes)[0], names={"C1": "general", "CGONE": "gone"})
    docs, cur = s.incremental({})
    assert list(docs) and "CGONE" not in cur and "C1" in cur
    assert "#gone" in s.notes["warning"] and "회사 워크스페이스" in s.notes["warning"]
    with pytest.raises(RuntimeError, match="channel_not_found"):
        Slack(channels=["CGONE"], token="x", transport=mock(routes)[0], names={"CGONE": "gone"}).incremental({})
