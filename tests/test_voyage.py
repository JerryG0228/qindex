"""웹 오른쪽 위 Voyage 키: 시험 통과한 키만 저장(600), 바로 적용, 응답에 키를 내보내지 않음. 실제 Voyage 에 닿지 않는다."""
import os

import pytest
import voyageai

from conftest import ORIGIN

import common, connect  # noqa: E402

GOOD, BAD = "pa-good-fake-key-1234567890", "pa-bad-fake-key-0987654321"


class FakeClient:
    def __init__(self, api_key=None, **kw):
        self.key = api_key

    def embed(self, *a, **kw):
        if self.key != GOOD:
            raise voyageai.error.AuthenticationError(f"invalid key {self.key}")


@pytest.fixture
def client(monkeypatch):
    from starlette.testclient import TestClient
    import web
    monkeypatch.setattr(voyageai, "Client", FakeClient)
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    yield TestClient(web.app, base_url=ORIGIN)
    (connect.config_dir() / common.VOYAGE_FILE).unlink(missing_ok=True)
    os.environ.pop("VOYAGE_API_KEY", None)


def test_voyage_key(client):
    c, f = client, connect.config_dir() / common.VOYAGE_FILE
    assert c.get("/api/voyage").json() == {"set": False, "source": None}
    assert c.post("/api/voyage", content='{"key":"x"}').status_code == 415  # JSON 본문만
    assert c.post("/api/voyage", json={"key": "짧음"}).status_code == 400
    r = c.post("/api/voyage", json={"key": BAD})
    assert r.status_code == 400 and BAD not in r.text and not f.exists()  # 틀린 키는 저장 안 하고 오류에 키를 싣지 않는다
    r = c.post("/api/voyage", json={"key": f" {GOOD} "})
    assert r.json() == {"set": True, "source": "web"} and GOOD not in r.text
    assert os.environ["VOYAGE_API_KEY"] == GOOD and f.stat().st_mode & 0o077 == 0
    os.environ.pop("VOYAGE_API_KEY")
    common.load_voyage_key()  # 서버를 다시 켜도(import) 저장한 키를 쓴다
    assert os.environ["VOYAGE_API_KEY"] == GOOD
    assert c.delete("/api/voyage").json() == {"set": False, "source": None} and not f.exists()


def test_embed_without_key_fails_fast(monkeypatch):
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="Voyage"):
        common.embed(None, ["x"], "query", "q")
