"""MCP 서버(Streamable HTTP, /mcp): search · feedback · get_document.

실행: uv run uvicorn server:app --port 8001
등록: claude mcp add --transport http qindex http://127.0.0.1:8001/mcp
"""
from typing import Any
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
import common
import connect
import search as s

mcp = MCPServer("qindex", instructions=(
    "사내 지식 검색. search 결과의 문서만 근거로 답하고, 답변에 실제로 쓴 문서의 document_id 를 밝힌다. "
    "답변 끝마다 '이 문서들이 실제로 필요했다면 좋다고 말해 주세요'라고 안내한다. "
    "사용자가 좋다고 하면 그 답변의 search_id 와 실제로 쓴 document_id 만 넣어 feedback 을 한 번 호출한다. "
    "사용자가 좋다고 하지 않았으면 feedback 을 호출하지 않는다."))


@mcp.tool(name="search", structured_output=True, annotations=ToolAnnotations(readOnlyHint=False))
def search_tool(query: str, k: int = 10, budget_tokens: int = 1500) -> dict[str, Any]:
    """질의로 사내 문서를 검색해 근거(문서·발췌·점수·출처)와 search_id 를 반환한다. 검색은 기록된다."""
    conn = common.connect()
    # 학습자가 뺀 서비스(connect.HIDDEN, Tiro 2026-11-22)의 문서는 웹 답변과 같이 MCP 검색에서도 뺀다. 뺀 문서가 없으면 순위는 예전과 같다
    ids = [i for (i,) in conn.execute("SELECT id FROM documents WHERE split_part(source, '/', 1) <> ALL(%s)",
                                      (list(connect.HIDDEN),)).fetchall()]
    return s.search(query, k, budget_tokens, cfg=s.PROD | {"doc_ids": ids}, conn=conn)


@mcp.tool(name="feedback", structured_output=True)
def feedback_tool(search_id: str, used_document_ids: list[int]) -> dict[str, Any]:
    """사용자가 답변을 좋다고 표시했을 때만 호출한다. used_document_ids 는 그 검색 결과 중 답변에 실제로 쓴 문서."""
    return s.feedback(common.connect(), search_id, used_document_ids)


@mcp.tool(name="get_document", structured_output=True, annotations=ToolAnnotations(readOnlyHint=True))
def get_document(document_id: int) -> dict[str, Any]:
    """문서 ID 로 원문 전체를 가져온다."""
    row = common.connect().execute(
        "SELECT id, source, source_id, url, title, body, updated_at FROM documents WHERE id=%s", (document_id,)).fetchone()
    if not row:
        raise ValueError(f"없는 문서: {document_id}")
    return dict(zip(["id", "source", "source_id", "url", "title", "body"], row)) | {"updated_at": row[6].isoformat()}


# 도구가 상태를 안 들고 있어(search_id 는 DB) 세션 없이 돈다. 세션을 두면 서버 재시작이나 30분 무활동 뒤
# 클라이언트가 옛 mcp-session-id 를 보내 404 "Session not found" 가 난다
app = mcp.streamable_http_app(json_response=True, stateless_http=True)
