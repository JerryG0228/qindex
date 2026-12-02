# qindex

qindex는 macOS에서 실행하는 사내 지식 검색 웹 챗봇이다. 내 Composio 계정으로 연결한 Slack·Notion·GitHub·Google Drive는 로컬 ParadeDB에 동기화해 검색하고, 답변은 이 Mac에 로그인한 Claude Code 구독(`claude -p`)으로 만든다.

## 준비물

| 준비물 | 설치 또는 발급 |
| --- | --- |
| Docker Desktop | [Docker Desktop 다운로드](https://www.docker.com/products/docker-desktop) |
| uv | `brew install uv` |
| Node.js 20+ | `brew install node` |
| Claude Code | `npm install -g @anthropic-ai/claude-code` |
| Composio CLI | `curl -fsSL https://composio.dev/install \| sh` |
| Voyage API 키 | [Voyage AI에서 발급](https://dash.voyageai.com) |
| mkcert (선택) | `brew install mkcert` |

## 실행

```bash
git clone https://github.com/JerryG0228/qindex.git   # 비공개 레포: 소유자가 초대한 GitHub 계정만 받을 수 있다
cd qindex
uv sync
./serve.sh --web
```

`serve.sh`는 DB 컨테이너를 켜고 필요하면 운영 DB를 만든 뒤 화면을 빌드해 웹 서버를 띄운다. mkcert를 설치했다면 https://localhost:8002, 없으면 http://127.0.0.1:8002 에 접속한다.

## 처음 사용하기

1. 오른쪽 위 **Claude 로그인**과 **Composio 로그인**에서 각자 쓰는 계정으로 로그인하고, **Voyage 키 등록**에 발급받은 키를 붙여 넣는다(맞는 키인지 한 번 확인하고 저장한다. 터미널의 `VOYAGE_API_KEY` 도 계속 쓸 수 있다).
2. **서비스 연결** 패널에서 Slack·Notion·GitHub·Google Drive의 **연결**을 누르고 계정을 고르거나 새로 연결한다.
3. Linear·Gmail·Discord Bot 같은 서비스는 **+ 서비스 추가**에서 연결한다. 답변에 필요할 때만 읽기 전용 도구로 조회한다.

## 문제가 생기면

- Slack에 ‘받을 채널이 없어요’가 뜨면 연결한 워크스페이스의 채널을 범위에 추가하거나 회사 워크스페이스로 다시 연결한다.
- GitHub 조직 저장소에서 403이 뜨면 조직 관리자에게 Composio 승인을 요청한다.
- Discord 메시지를 읽으려면 **+ 서비스 추가**에서 **Discord Bot**을 연결한다.
- 8002번 포트가 이미 사용 중이면 `lsof -nP -iTCP:8002 -sTCP:LISTEN`으로 해당 프로세스를 찾아 종료한다.

## 테스트

```bash
docker compose up -d
uv run --with pytest pytest -q tests/
```

[상세 문서](docs/details.md) · [서비스 연결 설계](docs/14-composio.md)
