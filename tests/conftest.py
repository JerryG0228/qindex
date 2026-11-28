"""qindex 테스트 공통. 모듈 import 전에 환경을 고정해 실제 설정 폴더·회사 DB·유료 API 에 닿지 않게 한다."""
import os, sys, tempfile
from pathlib import Path

QINDEX = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(QINDEX))

TEST_DB = "qi_test_connect"
os.environ["QI_CONFIG_DIR"] = tempfile.mkdtemp(prefix="qi-config-")  # ~/.config/qindex 대신
os.environ["QI_DSN"] = f"postgresql://qi:qi@127.0.0.1:5435/{TEST_DB}"  # common.DSN 은 import 때 읽는다
os.environ["QI_ORIGIN"] = "https://localhost:8002"
for k in ("VOYAGE_API_KEY", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)  # 가짜 임베딩이 빠진 경로가 있으면 과금 대신 실패하게
os.environ["QI_LIVE_DIR"] = tempfile.mkdtemp(prefix="qi-live-")  # snapshot/live(회사 Slack 원본) 대신
# 바깥 명령·서버는 시험마다 가짜로 바꾼다. 빠뜨린 시험이 실제 claude(구독 사용량)·Composio 계정에 닿지 않게
os.environ |= {"QI_CLAUDE": "/nonexistent/qi-test-claude",
               # Composio: 로그인 안 된 빈 폴더·가짜 명령·닿지 않는 주소. 실제 ~/.composio 계정을 읽지 않는다(test_composio 가 가짜 서버로 바꾼다)
               "QI_COMPOSIO_DIR": tempfile.mkdtemp(prefix="qi-composio-"), "QI_COMPOSIO": "/nonexistent/qi-test-composio",
               "COMPOSIO_BASE": "http://127.0.0.1:9"}

ADMIN = "postgresql://qi:qi@127.0.0.1:5435/postgres"
ORIGIN = "https://localhost:8002"


def fake_embed(conn, texts, input_type, counter):
    """Voyage 대신: 해시한 토큰 묶음 벡터라 순위가 의미 있다."""
    import hashlib
    import numpy as np
    import common
    assert common.DSN.endswith("/" + TEST_DB) and TEST_DB not in ("qi_company", "qi_live")
    out = []
    for t in texts:
        v = np.zeros(1024, dtype=np.float32)
        v[0] = 0.01
        for tok in common.tokenize(t):
            v[1 + int(hashlib.md5(tok.encode()).hexdigest(), 16) % 1023] += 1
        out.append((v / np.linalg.norm(v)).tolist())
    return out, [len(t) for t in texts]
