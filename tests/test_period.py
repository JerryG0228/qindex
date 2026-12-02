"""웹 챗봇의 기간 검색: 한국어 기간 표현 → KST 구간 → 그 기간 문서 안에서만 search.PROD 순위.
DB 는 schema.sql 로 새로 만든 qi_test_connect 만 쓴다. 임베딩·재순위·답변 모델(claude -p)은 가짜라 유료 API·구독에 닿지 않는다."""
import json, os, uuid
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import psycopg
import pytest

from conftest import QINDEX, TEST_DB
from conftest import ADMIN, ORIGIN, fake_embed

import common, search, web  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
TODAY = date(2026, 11, 20)  # 금요일
D = date


@pytest.mark.parametrize("text, start, end, rest", [
    ("오늘 회의", D(2026, 11, 20), D(2026, 11, 20), "회의"),
    ("어제 회의", D(2026, 11, 19), D(2026, 11, 19), "회의"),
    ("그저께 회의", D(2026, 11, 18), D(2026, 11, 18), "회의"),
    ("그제 회의", D(2026, 11, 18), D(2026, 11, 18), "회의"),
    ("내일 일정", D(2026, 11, 21), D(2026, 11, 21), "일정"),
    ("이번주 일정", D(2026, 11, 16), D(2026, 11, 22), "일정"),
    ("이번 주 일정", D(2026, 11, 16), D(2026, 11, 22), "일정"),
    ("저번주에 있었던 이벤트들 정리해서 알려줘", D(2026, 11, 9), D(2026, 11, 15), "있었던 이벤트들 정리해서 알려줘"),
    ("지난주 회의", D(2026, 11, 9), D(2026, 11, 15), "회의"),
    ("지난 주 회의", D(2026, 11, 9), D(2026, 11, 15), "회의"),
    ("저저번주 회의", D(2026, 11, 2), D(2026, 11, 8), "회의"),
    ("지지난주 회의", D(2026, 11, 2), D(2026, 11, 8), "회의"),
    ("이번달 매출", D(2026, 11, 1), D(2026, 11, 30), "매출"),
    ("이번 달 매출", D(2026, 11, 1), D(2026, 11, 30), "매출"),
    ("지난달 매출", D(2026, 10, 1), D(2026, 10, 31), "매출"),
    ("저번달 매출", D(2026, 10, 1), D(2026, 10, 31), "매출"),
    ("지난 달 매출", D(2026, 10, 1), D(2026, 10, 31), "매출"),
    ("올해 채용", D(2026, 1, 1), D(2026, 12, 31), "채용"),
    ("작년 채용", D(2025, 1, 1), D(2025, 12, 31), "채용"),
    ("지난해 채용", D(2025, 1, 1), D(2025, 12, 31), "채용"),
    ("최근 7일 장애", D(2026, 11, 14), D(2026, 11, 20), "장애"),
    ("지난 2주 장애", D(2026, 11, 7), D(2026, 11, 20), "장애"),
    ("최근 3개월 장애", D(2026, 8, 21), D(2026, 11, 20), "장애"),
    ("2026-11-09 회의록", D(2026, 11, 9), D(2026, 11, 9), "회의록"),
    ("2026.11.09 회의록", D(2026, 11, 9), D(2026, 11, 9), "회의록"),
    ("11월 9일 회의록", D(2026, 11, 9), D(2026, 11, 9), "회의록"),
    ("12월 25일 행사", D(2025, 12, 25), D(2025, 12, 25), "행사"),  # 연도 없으면 가장 가까운 과거
    ("11월 행사", D(2026, 11, 1), D(2026, 11, 30), "행사"),  # 이번 달은 과거로 친다
    ("12월 행사", D(2025, 12, 1), D(2025, 12, 31), "행사"),
    ("11/9 회의", D(2026, 11, 9), D(2026, 11, 9), "회의"),
    ("11월 9일부터 11월 15일까지 회의", D(2026, 11, 9), D(2026, 11, 15), "회의"),  # 여럿이면 모두 덮는 구간
    ("11/9~11/15 회의", D(2026, 11, 9), D(2026, 11, 15), "회의"),
])
def test_parse_period_table(text, start, end, rest):
    assert web.parse_period(text, TODAY) == (start, end, rest)


@pytest.mark.parametrize("text", ["최근 세일즈 미팅에서 정한 후속 조치", "이번 주제 정리", "내일정 알려줘", "오늘날 트렌드",
                                  "13/40 비율", "3개 월요일", "교육 견적 커리큘럼"])
def test_no_period(text):
    assert web.parse_period(text, TODAY) is None


def kst(*a) -> datetime:
    return datetime(*a, tzinfo=KST)


# (source_id, 작성, 수정, 본문). 지난주 = KST 2026-11-09 ~ 11-15
DOCS = [
    ("lw-mon", kst(2026, 11, 10, 10), kst(2026, 11, 10, 10), "지난주 화요일 사내 해커톤 이벤트 접수 시작 공지"),
    ("lw-sun-late", kst(2026, 11, 15, 23, 30), kst(2026, 11, 15, 23, 30), "일요일 밤 고객 감사 이벤트 경품 발송 완료"),
    ("lw-updated", kst(2026, 11, 5, 9), kst(2026, 11, 12, 9), "세미나 이벤트 준비 스레드 장소 확정 답글"),
    ("lw-no-created", None, kst(2026, 11, 11, 15), "오프라인 밋업 이벤트 참가자 명단 정리"),
    ("tw-mon-early", kst(2026, 11, 16, 0, 30), kst(2026, 11, 16, 0, 30), "월요일 새벽 이벤트 배너 교체 요청"),  # UTC 로는 11-15
    ("lw-before", kst(2026, 11, 8, 23, 59), kst(2026, 11, 8, 23, 59), "토요일 밤 이벤트 페이지 오타 수정"),
    ("old", kst(2025, 6, 1, 12), kst(2025, 6, 1, 12), "이벤트 이벤트 있었던 이벤트들 정리 앱 API 이벤트 문서"),
]
IN_WEEK = {"lw-mon", "lw-sun-late", "lw-updated", "lw-no-created"}


@pytest.fixture(scope="module")
def conn():
    try:
        admin = psycopg.connect(ADMIN, autocommit=True, connect_timeout=2)
    except Exception as e:
        pytest.skip(f"qindex DB(5435)에 닿지 않음: {type(e).__name__}")
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {TEST_DB}")
    with psycopg.connect(common.DSN, autocommit=True) as c:
        c.execute((QINDEX / "schema.sql").read_text())
    mp = pytest.MonkeyPatch()
    mp.setattr(common, "embed", fake_embed)
    reranked = []  # 재순위에 들어간 입력(제목 줄로 어느 문서인지 본다)

    def fake_rerank(query, docs, model, patience):
        reranked.append(docs)
        q = set(common.tokenize(query))
        return [len(q & set(common.tokenize(d))) + 1 / (1 + len(d)) for d in docs]

    mp.setattr(search, "voyage_rerank", fake_rerank)
    c = common.connect()
    for sid, created, updated, body in DOCS:
        did = c.execute("INSERT INTO documents(source, source_id, title, body, created_at, updated_at) VALUES ('slack/test', %s, %s, %s, %s, %s) "
                        "RETURNING id", (sid, sid, body, created, updated)).fetchone()[0]
        (v,), _ = fake_embed(c, [body], "document", "t")
        cid = c.execute("INSERT INTO chunks(document_id, ord, body, content_hash, n_chars, embedding) VALUES (%s, 0, %s, %s, %s, %s) RETURNING id",
                        (did, body, sid, len(body), v)).fetchone()[0]
        (qv,), _ = fake_embed(c, [f"{body} 언제였지?"], "query", "t")
        c.execute("INSERT INTO questions(chunk_id, text, embedding, provenance) VALUES (%s, %s, %s, 'generated')", (cid, f"{body} 언제였지?", qv))
    c.reranked = reranked
    yield c
    c.close()
    mp.undo()
    admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    admin.close()


def sid_of(conn, ids) -> set[str]:
    return {s for (s,) in conn.execute("SELECT source_id FROM documents WHERE id = ANY(%s)", (list(ids),)).fetchall()}


def test_period_docs_kst_bounds(conn):
    assert sid_of(conn, web.period_docs(conn, D(2026, 11, 9), D(2026, 11, 15))) == IN_WEEK


def test_find_stays_inside_period(conn):
    q = "있었던 이벤트들 정리해서 알려줘"
    ids = web.period_docs(conn, D(2026, 11, 9), D(2026, 11, 15))
    conn.reranked.clear()
    found = web.find(conn, q, ids)
    assert found and sid_of(conn, {x["document_id"] for x in found}) <= IN_WEEK
    assert conn.reranked and all(d.split(" (")[0] in IN_WEEK for d in conn.reranked[-1]), "재순위 입력도 기간 문서만"
    assert "old" in sid_of(conn, {x["document_id"] for x in web.find(conn, q)}), "제한이 없으면 구간 밖 문서가 오른다(시험이 의미 있다)"
    # 구간 밖 문서의 예상 질문 그대로: 세 경로(질문 경로는 하한 0.5 를 넘는다) 모두 구간 밖 문서를 맨 위로 올리려 한다
    chunk_sid = lambda hits: sid_of(conn, {d for (d,) in conn.execute(
        "SELECT document_id FROM chunks WHERE id = ANY(%s)", ([c for c, _ in hits],)).fetchall()})
    for sid, _, _, body in DOCS:
        if sid not in IN_WEEK:
            q = f"{body} 언제였지?"
            ranked, _, _ = search.rank(conn, q, web.MULTI | {"doc_ids": ids})
            assert ranked and sid_of(conn, {x[0] for x in ranked}) <= IN_WEEK, sid
            assert sid in sid_of(conn, {x[0] for x in search.rank(conn, q, search.PROD)[0][:1]}), sid
            qv = common.query_embedding(conn, q)
            assert chunk_sid(search.question_leg(conn, qv, search.DEFAULTS | {"doc_ids": ids})) <= IN_WEEK, sid
            assert sid in chunk_sid(search.question_leg(conn, qv, search.DEFAULTS)), sid


def test_allow_all_is_unrestricted(conn):
    every = [i for (i,) in conn.execute("SELECT id FROM documents").fetchall()]
    for q in ("이벤트 경품 발송", "있었던 이벤트들 정리해서 알려줘", "배너 교체"):
        assert web.find(conn, q, every) == web.find(conn, q), q
        assert search.rank(conn, q, search.PROD) == search.rank(conn, q, search.PROD | {"doc_ids": None}), q


# ---- 답변 루프(agent.py): 가짜 claude -p 가 정해 둔 차례대로 MCP 도구를 부르고 답한다 ----

def tool(name, **inp):
    return (name, inp)


def fake_claude(script, sent):
    """claude -p 대신. script: 모델 호출마다 글(str), 도구 호출 목록, 또는 (도구 앞 글, 도구 호출 목록).
    도구는 진짜 claude 처럼 MCP 세션(agent.SESSIONS)으로 부른다. sent 에 명령·환경·질문·도구 결과를 남긴다."""
    import agent
    replies = iter(script)

    async def spawn(cmd, prompt, env):
        url = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["qindex"]["url"]
        sess = agent.SESSIONS[url.rsplit("/", 1)[1]]
        rec = {"cmd": cmd, "env": env, "prompt": prompt, "system": cmd[cmd.index("--system-prompt") + 1], "results": []}
        sent.append(rec)
        yield {"type": "system", "subtype": "init", "model": cmd[cmd.index("--model") + 1]}
        for reply in replies:
            yield {"type": "stream_event", "event": {"type": "message_start"}}
            text, calls = (reply, []) if isinstance(reply, str) else reply if isinstance(reply, tuple) else ("", reply)
            if text:
                yield {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}}
            yield {"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "tool_use" if calls else "end_turn"}}}
            for name, inp in calls:
                out, err = await sess.call(name, inp)
                rec["results"].append({"name": name, "input": inp, "content": out, "is_error": err})
            if not calls:
                break
        else:
            raise RuntimeError("대본이 답 없이 끝났다")
        rec["session"] = str(uuid.uuid4())  # --fork-session: 차례마다 새 세션
        yield {"type": "result", "subtype": "success", "is_error": False, "session_id": rec["session"],
               "usage": {"input_tokens": 1, "output_tokens": 1}}
    return spawn


def chat(client, monkeypatch, message, script, conversation_id=None):
    """script: 호출마다 모델의 응답. claude 에 넘긴 것(sent[0])과 이벤트 목록을 돌려준다."""
    import agent
    sent = []
    monkeypatch.setattr(agent, "spawn", fake_claude(script, sent))
    r = client.post("/api/chat", json={"message": message, "conversation_id": conversation_id})
    assert r.status_code == 200, r.text
    events = []
    for block in r.text.replace("\r\n", "\n").split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        if "event" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    assert not [d for e, d in events if e == "error"], events
    return events, sent[0] if sent else None


def last(events, name):
    return [d for e, d in events if e == name][-1]


@pytest.fixture
def client(conn, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setattr(web, "today", lambda: TODAY)
    return TestClient(web.app, base_url=ORIGIN)


def test_chat_search_then_answer(conn, client, monkeypatch):
    # 모델이 날짜 없이 '저번주' 를 질의에 남겨도 도구가 기간을 풀어 그 주 문서 안에서 찾는다
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-reach-claude")
    ev, sent = chat(client, monkeypatch, "저번주에 있었던 이벤트들 정리해서 알려줘",
                    [[tool("search", query="저번주에 있었던 이벤트들")], "정리했습니다 [1]"])
    assert [(e, d.get("label")) for e, d in ev if e in ("step", "step_done")] == [("step", "검색"), ("step_done", None), ("step", "생각 중")]
    sources = last(ev, "sources")["sources"]
    assert sources and sid_of(conn, {x["document_id"] for x in sources}) <= IN_WEEK
    assert conn.execute("SELECT query FROM searches ORDER BY created_at DESC LIMIT 1").fetchone()[0] == "있었던 이벤트들"
    system = sent["system"]
    assert "오늘은 2026-11-20(금), 한국 시간" in system and "지난주 = 2026-11-09(월) ~ 2026-11-15(일)" in system
    assert "- slack: 소스 1개, 문서 7개" in system and "- slack/test: 7," in system, "연결된 데이터 목록이 프롬프트에 있다"
    # 구독으로만: API 키는 claude 에 넘기지 않는다. 내장 도구·사용자 설정·다른 MCP 는 끄고 qindex 도구만
    assert "ANTHROPIC_API_KEY" not in sent["env"]
    cmd = sent["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "" and "--strict-mcp-config" in cmd and cmd[cmd.index("--setting-sources") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "claude-haiku-5-5" and cmd[cmd.index("--effort") + 1] == "medium"
    assert sent["prompt"] == "저번주에 있었던 이벤트들 정리해서 알려줘"
    result = sent["results"][0]
    assert not result["is_error"] and "(slack/test, 마지막 수정 2026-11-1" in result["content"], "근거에 요일 붙은 날짜"

    done = last(ev, "done")
    assert done["cited"] == [sources[0]["document_id"]] and done["likeable"] is True
    cid = last(ev, "meta")["conversation_id"]
    msg = client.get(f"/api/conversations/{cid}").json()["messages"][-1]
    assert msg["steps"][0]["label"] == "검색" and msg["steps"][0]["done"] and msg["search_query"] == "있었던 이벤트들"
    # 👍: 그 검색이 반환한 인용 문서에 검색 질의를 예상 질문으로 붙인다
    r = client.post(f"/api/messages/{msg['id']}/feedback", json={})
    assert r.status_code == 200 and r.json()["added"] + r.json()["merged"] == 1, r.text
    assert client.get(f"/api/conversations/{cid}").json()["messages"][-1]["liked"]
    assert client.post(f"/api/messages/{msg['id']}/feedback", json={}).status_code == 409

    assert "--resume" not in cmd, "새 대화는 새 세션"


def test_chat_follow_up_resumes_session(conn, client, monkeypatch):
    """후속 질문은 직전 답변의 Claude Code 세션에서 갈라져 이어 묻는다. 근거 번호는 대화 내내 이어진다."""
    ev, first = chat(client, monkeypatch, "저번주 이벤트 알려줘", [[tool("search", query="저번주 이벤트")], "있었어요 [1]"])
    cid = last(ev, "meta")["conversation_id"]
    old = last(ev, "sources")["sources"]
    ev, sent = chat(client, monkeypatch, "더 찾아보고 아까 1번도 다시 봐줘",
                    [[tool("search", query="고객 감사 이벤트"), tool("read_document", n=1)], "새로 [%d], 아까 [1]" % (len(old) + 1)],
                    conversation_id=cid)
    cmd = sent["cmd"]
    assert cmd[cmd.index("--resume") + 1] == first["session"] and "--fork-session" in cmd
    assert sent["prompt"] == "더 찾아보고 아까 1번도 다시 봐줘", "세션이 앞 대화를 안다. 글로 붙이지 않는다"
    new = last(ev, "sources")["sources"]
    assert min(x["n"] for x in [y for y in new if y["n"] > len(old)]) == len(old) + 1, "새 근거는 앞 번호 다음부터"
    assert "전문" in sent["results"][1]["content"] and old[0]["title"] in sent["results"][1]["content"], "앞 차례 번호로 읽는다"
    done = last(ev, "done")
    assert old[0]["document_id"] in done["cited"], "앞 차례 근거를 인용하면 이 답의 근거로 남긴다"
    msg = client.get(f"/api/conversations/{cid}").json()["messages"][-1]
    assert {1, len(old) + 1} <= {x["n"] for x in msg["sources"]}
    # 세 번째 질문은 두 번째 답의 세션에서 갈라진다
    ev, third = chat(client, monkeypatch, "고마워", ["네"], conversation_id=cid)
    assert third["cmd"][third["cmd"].index("--resume") + 1] == sent["session"]


def test_chat_missing_session_falls_back_to_text_history(conn, client, monkeypatch):
    """세션 파일이 없으면(다른 PC·정리됨) 앞 대화를 글로 붙여 새 세션으로 답한다."""
    import agent
    ev, _ = chat(client, monkeypatch, "저번주 이벤트 알려줘 [1]", ["있었어요 [1]"])
    cid = last(ev, "meta")["conversation_id"]
    ok = fake_claude(["첫 번째예요."], [])
    calls = []

    async def spawn(cmd, prompt, env):
        calls.append((cmd, prompt))
        if "--resume" in cmd:
            yield {"type": "result", "subtype": "error_during_execution", "is_error": True, "errors": ["No conversation found with session ID: x"]}
            return
        async for x in ok(cmd, prompt, env):
            yield x
    monkeypatch.setattr(agent, "spawn", spawn)
    r = client.post("/api/chat", json={"message": "그중 첫 번째는?", "conversation_id": cid})
    assert "첫 번째예요" in r.text and "error" not in r.text
    (c1, _), (c2, p2) = calls
    assert "--resume" in c1 and "--resume" not in c2
    assert p2.startswith("앞 대화\n사용자: 저번주 이벤트 알려줘") and "도우미: 있었어요" in p2 and p2.endswith("지금 질문\n그중 첫 번째는?")
    assert "도우미: 있었어요 \n" in p2, "앞 답의 번호는 지운다"


def test_chat_small_talk_has_no_tools(conn, client, monkeypatch):
    ev, sent = chat(client, monkeypatch, "안녕!", ["안녕하세요! 무엇을 찾아 드릴까요?"])
    assert not sent["results"] and not [e for e, _ in ev if e in ("step", "sources")]
    cid = last(ev, "meta")["conversation_id"]
    msg = client.get(f"/api/conversations/{cid}").json()["messages"][-1]
    assert msg["steps"] is None and msg["sources"] == [] and msg["search_query"] is None and not msg["likeable"]
    assert client.post(f"/api/messages/{msg['id']}/feedback", json={}).status_code == 400
    assert client.post("/api/messages/00000000-0000-0000-0000-000000000000/feedback", json={}).status_code == 404


def test_chat_period_without_docs_tells_model(conn, client, monkeypatch):
    ev, sent = chat(client, monkeypatch, "내일 이벤트 정리해줘",
                    [[tool("search", query="이벤트", start="2026-11-21", end="2026-11-21")], "그 날 문서는 없어요."])
    assert "맞는 문서가 없다" in sent["results"][0]["content"] and not [e for e, _ in ev if e == "sources"]


def test_chat_list_read_and_errors(conn, client, monkeypatch):
    ev, sent = chat(client, monkeypatch, "지난주 문서 훑고 첫 문서 읽어줘", [
        [tool("list_documents", start="2026-11-09", end="2026-11-15", source="slack")],
        [tool("read_document", n=1), tool("search", query="x", start="11월 3일"), tool("delete_everything")],
        "다 읽었어요 [1]"])
    listed, read, bad, unknown = sent["results"]
    listed = listed["content"]
    assert listed.index("일요일 밤 고객 감사") < listed.index("지난주 화요일"), "최근 문서부터"
    assert "오타 수정" not in listed and "월요일 새벽" not in listed, "기간 밖 문서는 없다"
    assert "전문" in read["content"] and not read["is_error"]
    assert bad["is_error"] and "YYYY-MM-DD" in bad["content"], "잘못된 입력은 모델에 오류로 돌려준다"
    assert unknown["is_error"] and "없는 도구" in unknown["content"]
    done = last(ev, "done")
    # 목록 훑기로만 인용한 답: 화면이 👍 를 끄고, 눌러도 404 가 아니라 이유를 준다(2026-11-25 시연에서 본 버그)
    assert done["cited"] and done["likeable"] is False
    cid = last(ev, "meta")["conversation_id"]
    msg = client.get(f"/api/conversations/{cid}").json()["messages"][-1]
    assert msg["likeable"] is False
    r = client.post(f"/api/messages/{msg['id']}/feedback", json={})
    assert r.status_code == 400 and "목록" in r.json()["error"]


def test_chat_failed_answer_leaves_no_search_rows(conn, client, monkeypatch):
    # 검색한 뒤 답이 저장되지 않고 끝나면(멈춤·오류) 그 검색 기록을 지운다. 사용자 메시지는 남아 다시 시도할 수 있다
    import agent
    before = conn.execute("SELECT count(*) FROM searches").fetchone()[0]
    monkeypatch.setattr(agent, "spawn", fake_claude([[tool("search", query="이벤트")]], []))  # 대본이 답 없이 끝난다
    r = client.post("/api/chat", json={"message": "이벤트 찾아줘"})
    assert "검색" in r.text and "서버 오류" in r.text, "검색을 한 뒤 실패했다"
    assert conn.execute("SELECT count(*) FROM searches").fetchone()[0] == before
    assert conn.execute("SELECT count(*) FROM messages WHERE role='user' AND content='이벤트 찾아줘'").fetchone()[0] == 1
    assert not agent.SESSIONS, "끝난 답변의 MCP 세션은 닫는다"


def test_chat_claude_error_is_shown(conn, client, monkeypatch):
    """로그인 안 됨·구독 한도처럼 claude 가 오류로 끝나면 그 이유를 화면에 보인다."""
    import agent

    async def spawn(cmd, prompt, env):
        yield {"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"}
    monkeypatch.setattr(agent, "spawn", spawn)
    r = client.post("/api/chat", json={"message": "안녕"})
    assert "Claude Code 오류: Not logged in" in r.text


def test_chat_mcp_connect_failure_is_shown(conn, client, monkeypatch):
    """claude 가 도구(MCP) 연결에 실패하면 도구 없이 답하게 두지 않고 오류로 끝낸다(2026-12-02 <br> 반복 답변)."""
    import agent

    async def spawn(cmd, prompt, env):
        yield {"type": "system", "subtype": "init", "model": "claude-haiku-5-5", "mcp_servers": [{"name": "qindex", "status": "failed"}]}
        yield {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "<br>" * 50}}}
    monkeypatch.setattr(agent, "spawn", spawn)
    r = client.post("/api/chat", json={"message": "저번주에 회사에 있었던 일 알려줘"})
    assert "검색 도구에 연결하지 못했어요" in r.text and "<br>" not in r.text


def test_mcp_listener_is_plain_http_on_loopback(conn):
    """lifespan 이 연 http 포트로 claude 가 MCP 를 부른다(https 인증서를 믿지 않는 claude 버전 대비)."""
    import agent, httpx, web
    from starlette.testclient import TestClient
    with TestClient(web.app, base_url=ORIGIN):
        assert agent.MCP_ORIGIN and agent.MCP_ORIGIN.startswith("http://127.0.0.1:")
        sess = agent.Session(agent.Turn(conn, web.today(), None))
        agent.SESSIONS[sess.token] = sess
        try:
            r = httpx.post(f"{agent.MCP_ORIGIN}/mcp/{sess.token}", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert "search" in r.text
        finally:
            agent.SESSIONS.pop(sess.token, None)
    assert agent.MCP_ORIGIN is None


def test_chat_tool_limit_forces_answer(conn, client, monkeypatch):
    import agent
    script = [[tool("search", query=f"질문 {i}")] for i in range(agent.MAX_CALLS + 1)] + ["끝"]
    ev, sent = chat(client, monkeypatch, "계속 찾아", script)
    res = sent["results"]
    assert res[agent.MAX_CALLS - 1]["content"].endswith(agent.STOP) and not res[agent.MAX_CALLS - 1]["is_error"], "마지막 허용 호출에 알린다"
    assert res[agent.MAX_CALLS] == {"name": "search", "input": {"query": f"질문 {agent.MAX_CALLS}"}, "content": agent.STOP, "is_error": True}
    assert sum(1 for x in res if agent.STOP in x["content"]) == 2 and last(ev, "done")


def test_chat_short_narration_before_tool_is_not_shown(conn, client, monkeypatch):
    ev, _ = chat(client, monkeypatch, "이벤트 찾아줘", [("찾아볼게요.", [tool("search", query="이벤트는 무엇이 있었나?")]), "정리했어요 [1]"])
    assert [d["text"] for e, d in ev if e == "delta"] == ["정리했어요 [1]"] and not [e for e, _ in ev if e == "clear"]
    cid = last(ev, "meta")["conversation_id"]
    assert client.get(f"/api/conversations/{cid}").json()["messages"][-1]["content"] == "정리했어요 [1]"


def test_list_documents_pages_and_says_so(conn, client, monkeypatch):
    ev, sent = chat(client, monkeypatch, "지난주 전부 훑어줘", [
        [tool("list_documents", start="2026-11-09", end="2026-11-15", limit=3)],
        [tool("list_documents", start="2026-11-09", end="2026-11-15", limit=3, offset=3)],
        "다 봤어요 [1]"])
    first, second = (x["content"] for x in sent["results"])
    assert "잘림: 조건에 맞는 문서 4개 중 최근부터 1~3번째. 나머지는 offset=3" in first
    assert "끝까지 봤다" in second and second.count("\n[") == 0 and second.startswith("[4]"), "넷째 문서 하나, 새 번호"
    assert [d["detail"] for e, d in ev if e == "step" and d["label"] != "생각 중"][-1].endswith("3번째부터")


def test_mcp_endpoint_speaks_json_rpc(conn, client):
    """claude -p 가 부르는 /mcp/{token}: 초기화·도구 목록·도구 호출. 모르는 token 은 404."""
    import agent
    sess = agent.Session(agent.Turn(conn, TODAY))
    agent.SESSIONS[sess.token] = sess
    try:
        rpc = lambda m, p=None, i=1: client.post(f"/mcp/{sess.token}", json={"jsonrpc": "2.0", "id": i, "method": m, "params": p or {}})
        init = rpc("initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
        assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"]
        assert client.post(f"/mcp/{sess.token}", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
        assert [t["name"] for t in rpc("tools/list").json()["result"]["tools"]] == ["search", "list_documents", "read_document", "app_tools", "app_run"]
        out = rpc("tools/call", {"name": "list_documents", "arguments": {"start": "2026-11-09", "end": "2026-11-15"}}).json()["result"]
        assert not out["isError"] and "[1]" in out["content"][0]["text"] and sess.turn.steps[0]["label"] == "문서 훑기"
        assert rpc("nope").json()["error"]["code"] == -32601
        assert client.get(f"/mcp/{sess.token}").status_code == 405
    finally:
        agent.SESSIONS.pop(sess.token)
    assert client.post("/mcp/wrong", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 404


def test_hidden_service_not_searched(conn):
    """학습자가 뺀 서비스(connect.HIDDEN)의 문서는 남아 있어도 답변 검색·목록·데이터 소개에 안 나온다."""
    import agent
    assert agent.scope_docs(conn, None, None, None, web.KST, ("slack",)) == []
    assert agent.source_overview(conn, ("slack",)) == "(아직 없음)" and "slack/test" in agent.source_overview(conn)
    assert len(agent.scope_docs(conn, None, None, None, web.KST, ("tiro",))) == len(DOCS)
    assert agent.scope_docs(conn, None, None, None, web.KST) is None


def test_bm25_retries_pg_search_internal_error():
    """pg_search 의 일시 내부 오류는 한 번 다시 한다. 두 번 연속이면 올린다."""
    class Conn:
        def __init__(self, fails):
            self.fails, self.calls = fails, 0

        def execute(self, *a):
            self.calls += 1
            if self.calls <= self.fails:
                raise psycopg.errors.InternalError("bitmap intersection stream claimed twice")
            return SimpleNamespace(fetchall=lambda: [(7,), (9,)])
    c = Conn(1)
    assert search.bm25_leg(c, "질의", search.DEFAULTS) == [7, 9] and c.calls == 2
    with pytest.raises(psycopg.errors.InternalError):
        search.bm25_leg(Conn(2), "질의", search.DEFAULTS)


def test_chat_retry_replaces_unanswered_question(conn, client, monkeypatch):
    """다시 시도: 답 없이 남은 직전 같은 질문을 지우고 다시 받는다. 다른 질문이면 지우지 않는다."""
    ev, _ = chat(client, monkeypatch, "안녕", ["안녕하세요"])
    cid = last(ev, "meta")["conversation_id"]
    conn.execute("INSERT INTO messages(conversation_id, role, content) VALUES (%s, 'user', '멈춘 질문')", (cid,))  # 멈춰서 답이 없다
    r = client.post("/api/chat", json={"message": "멈춘 질문", "conversation_id": cid, "retry": True})
    assert r.status_code == 200
    roles = [(m["role"], m["content"]) for m in client.get(f"/api/conversations/{cid}").json()["messages"]]
    assert roles.count(("user", "멈춘 질문")) == 1, roles
    conn.execute("INSERT INTO messages(conversation_id, role, content) VALUES (%s, 'user', '다른 질문')", (cid,))
    client.post("/api/chat", json={"message": "멈춘 질문", "conversation_id": cid, "retry": True})
    roles = [(m["role"], m["content"]) for m in client.get(f"/api/conversations/{cid}").json()["messages"]]
    assert ("user", "다른 질문") in roles
