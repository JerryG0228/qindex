#!/usr/bin/env bash
# qindex 서버 켜기: 웹 챗봇(8002) + MCP(8001). 둘 다 127.0.0.1 에만 연다.
#
#   ./serve.sh          둘 다
#   ./serve.sh --web    웹 챗봇만  https://localhost:8002 (인증서·mkcert 가 없으면 http://127.0.0.1:8002)
#   ./serve.sh --mcp    MCP 만     http://127.0.0.1:8001/mcp
#
# Ctrl+C 로 같이 끈다. DB 는 QI_DSN(기본 qi_live, 없으면 qi_company, 둘 다 없으면 빈 qi_live 를 만든다). DB 컨테이너가 꺼져 있으면 켠다.
# 인증서: ~/.config/qindex/tls/ 에 없으면 mkcert 로 만든다. 시스템 신뢰 저장소(mkcert -install)는 건드리지 않는다.
set -euo pipefail
cd "$(dirname "$0")"

web=1 mcp=1
case "${1:-}" in
  "") ;;
  --web) mcp=0 ;;
  --mcp) web=0 ;;
  -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "모르는 옵션: $1 (--web, --mcp, --help)" >&2; exit 64 ;;
esac

if ! docker ps --format '{{.Names}}' | grep -qx qindex-db-1; then
  echo "DB 컨테이너 켜는 중 (qindex-db-1)"
  docker compose up -d
  for _ in $(seq 20); do docker exec qindex-db-1 pg_isready -U qi -q && break; sleep 0.5; done
fi

# 운영 DB: 커넥터가 쓰는 qi_live(qi_company 를 TEMPLATE 로 복제). 없으면 지금처럼 평가 고정본 qi_company
if [ -z "${QI_DSN:-}" ]; then
  has() { docker exec qindex-db-1 psql -U qi -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname='$1'" | grep -qx 1; }
  if has qi_live; then
    db=qi_live
  elif has qi_company; then
    db=qi_company
    echo "qi_live 가 없어 qi_company 로 띄운다(동기화 꺼짐). 만드는 법: README '서비스 연결'" >&2
  else  # 처음 받은 PC: 빈 운영 DB 를 만든다. 서비스를 연결하면 동기화가 채운다
    echo "빈 운영 DB qi_live 만드는 중"
    docker exec qindex-db-1 createdb -U qi qi_live
    docker exec -i qindex-db-1 psql -q -U qi -d qi_live < schema.sql
    db=qi_live
  fi
  export QI_DSN="postgresql://qi:qi@127.0.0.1:5435/$db"
fi

busy() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }
for p in $([ $web = 1 ] && echo 8002) $([ $mcp = 1 ] && echo 8001); do
  if busy "$p"; then echo "포트 $p 를 이미 쓰는 프로세스가 있다: lsof -nP -iTCP:$p -sTCP:LISTEN" >&2; exit 1; fi
done

tls=0
if [ $web = 1 ]; then
  # 답변은 이 Mac 에 로그인한 Claude Code(claude -p, 구독)로 한다. API 키는 쓰지 않는다
  command -v claude >/dev/null || { echo "claude(Claude Code)가 없다. 설치하고 터미널에서 claude 로 한 번 로그인한다" >&2; exit 1; }
  [ -n "${VOYAGE_API_KEY:-}" ] || [ -f "${QI_CONFIG_DIR:-$HOME/.config/qindex}/voyage.json" ] || echo "Voyage 키가 없다: 웹 오른쪽 위 'Voyage 키 등록'에서 넣는다(검색 임베딩·재순위)" >&2
  # 화면 소스가 빌드보다 새로우면 다시 빌드한다(옛 화면을 띄우지 않게)
  if [ ! -d web/dist ] || [ -n "$(find web/src web/index.html -newer web/dist/index.html -print -quit 2>/dev/null)" ]; then
    echo "화면 빌드 중 (web/dist 없음 또는 오래됨)"
    (cd web && { [ -d node_modules ] || npm install; } && npm run build)
  fi
  certdir=~/.config/qindex/tls
  cert="$certdir/localhost.pem" key="$certdir/localhost-key.pem"
  if { [ ! -f "$cert" ] || [ ! -f "$key" ]; } && command -v mkcert >/dev/null; then
    mkdir -p "$certdir" && chmod 700 "$certdir"
    mkcert -cert-file "$cert" -key-file "$key" localhost
    chmod 600 "$key"
    echo "브라우저 경고를 없애려면 직접 한 번: mkcert -install (시스템 신뢰 저장소에 로컬 CA 를 넣는다)"
  fi
  if [ -f "$cert" ] && [ -f "$key" ]; then
    tls=1
    export QI_ORIGIN="${QI_ORIGIN:-https://localhost:8002}"
  else
    export QI_ORIGIN=http://127.0.0.1:8002
    echo "인증서도 mkcert 도 없어 http://127.0.0.1:8002 로 띄운다(https 로 띄우려면 brew install mkcert 뒤 다시)" >&2
  fi
fi

pids=""  # macOS 기본 bash 3.2: 빈 배열·wait -n 이 없어 문자열로 둔다
trap 'kill $pids 2>/dev/null; wait 2>/dev/null' INT TERM EXIT
if [ $mcp = 1 ]; then
  uv run uvicorn server:app --host 127.0.0.1 --port 8001 --log-level warning & pids="$pids $!"
  echo "MCP   http://127.0.0.1:8001/mcp"
fi
if [ $web = 1 ]; then
  if [ $tls = 1 ]; then
    uv run uvicorn web:app --host 127.0.0.1 --port 8002 --log-level warning --ssl-certfile "$cert" --ssl-keyfile "$key" &
  else
    uv run uvicorn web:app --host 127.0.0.1 --port 8002 --log-level warning &
  fi
  pids="$pids $!"
  echo "웹    $QI_ORIGIN"
fi
echo "DB    ${QI_DSN##*/}   (Ctrl+C 로 끄기)"
# 하나라도 죽으면 나머지도 끈다(trap)
while for p in $pids; do kill -0 "$p" 2>/dev/null || exit 1; done; do sleep 1; done
