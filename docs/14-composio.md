# 14. Composio 로 서비스 연결

## 무엇을 하고 왜 하는가

서비스 연결을 학습자 본인의 Composio 계정으로 한다. 학습자 요청(/goal)은 Claude 계정처럼 Composio 로그인·로그아웃·상태를 웹에서 보고, 여러 서비스를 쉽게 연결하고, 연결되면 지금처럼 동기화하는 것이었다. 예전 연결 방식은 없어져도 된다고 했고, 11-28 에 지웠다(아래 이력).

Composio 에 연결한 서비스는 두 갈래로 쓴다. Slack·Notion·GitHub·Drive 넷은 받아 두고 동기화한다. 그 밖에 Composio 에 연결한 서비스는 "응답 만들 때 활용만" 한다. 예를 들어 Discord 를 연결해 두면 Discord 가 필요한 질문에 Discord 도구를 쓴다.

이 문서가 `docs/10` 의 Slack·Notion·GitHub·Drive 결정을 대체한다.

## 동작

### Composio 계정 로그인

계정은 이 Mac 의 `composio login` 이다. 웹 버튼은 수정하지 않은 CLI(`login --no-wait` → 주소, `login --poll` → 승인 대기, `whoami`, `logout -y`)를 띄운다. Claude 로그인 버튼과 같은 모양이고(`connect.start_account_login`), API 키를 붙여넣는 것보다 클릭이 적다.

API 는 user API key 와 "나로 연결" 프로젝트로 부른다. `x-user-api-key`·`x-org-id` 로 `POST /api/v3.1/org/consumer/project/resolve` 를 불러 프로젝트·사용자 id 를 얻는다. 이 API 는 공개 문서에 없고 CLI 0.6.4 바이너리에서 찾았다(`shortcut:` 주석, 한 곳). 나머지(계정 목록·`connected_accounts/link`·`auth_configs`·`tools/execute/proxy`)는 문서 그대로다.

### 패널의 서비스 목록

패널 아래에 "Composio 에 연결된 서비스"가 있다. Composio 의 연결 계정 전부를 서비스별로 보여 주고, 쓸 수 있는 계정 수를 적고, 만료된 것에는 "다시 연결"을 띄운다(`connect.composio_services`, `GET /api/composio/services`).

목록에 없는 서비스는 패널 위 "서비스 추가" 버튼의 팝오버에서 찾는다. Composio 서비스 검색(`GET /api/composio/toolkits?q=`)은 Composio 관리 OAuth 가 있는 것만 보여 준다. 고른 서비스를 연결하면 Composio 연결 화면으로 갔다가 `/?connect=<서비스>` 로 돌아온다(`POST /api/composio/link`).

함정 하나: Composio `/toolkits` 의 `deprecated` 는 참/거짓이 아니라 객체라서, 이것으로 거르면 모두 빠진다.

### 연결

연결은 이미 있는 계정을 고르거나 새 계정을 만드는 것 중 하나다. Composio 에 이미 있는 계정은 이름(Slack 워크스페이스, Notion 워크스페이스, GitHub 로그인, Drive 이메일)과 함께 보여 주고 한 번에 고른다. 첫 계정을 자동으로 쓰지 않는데, 학습자 Composio 의 Slack 이 KORIN 워크스페이스였기 때문이다. 동기화 서비스의 계정은 지금처럼 패널에서 고른다.

새 계정은 Composio 관리 앱으로 연결 주소를 만들고(auth config 가 없으면 만든다) 이 탭이 그 주소로 간다.

### 동기화

동기화는 REST 커넥터에 proxy Transport 를 끼워서 한다. 커넥터 코드는 그대로 두고, httpx `transport` 하나가 요청을 proxy 로 바꾸고 응답(상태·헤더·본문)을 되살린다. 그래서 GitHub `Link` 페이지 넘김, 429 `Retry-After`, Notion-Version 헤더가 그대로 돈다. Drive 만 REST 커넥터를 새로 썼다(`connectors/gdrive.py`).

처음 받을 때는 예전 경로 커서에서 시작해 중복을 막는다. Notion 실측에서 14 페이지가 모두 같은 소스·ID 라 문서 수는 1,775 그대로였다.

사용량을 줄이려고 자동 동기화를 15분에서 3시간으로 늘렸다. Drive `root` 는 폴더를 걷지 않는다(실측 76 → 1 호출). 동기화마다 API 호출 수를 `last_sync.calls` 로 보인다.

### 답변 중 실시간 조회

답변을 만드는 `agent.py` 에 도구 두 개가 있다. `app_tools` 는 서비스의 읽기 전용 도구를 찾고(`GET /tools?tags=readOnlyHint`), `app_run` 은 그 도구를 실행한다(`POST /tools/execute/{slug}`). 실행 전에 도구 정의를 다시 읽어 `readOnlyHint` 가 없으면 막는다. 모델이 쓰기 도구 이름을 지어내도 여기서 걸린다.

계정은 동기화 서비스면 패널에서 고른 것, 아니면 가장 최근의 쓸 수 있는 것을 쓴다. 시스템 프롬프트에 서비스 목록이 들어가고, 결과에는 [n] 대신 서비스 이름을 밝힌다. 결과는 `export.scrub` 를 거쳐 12,000자까지 넣는다.

도구가 없을 때를 위해 프롬프트에 "도구가 없으면 Discord Bot 같은 연결을 서비스 추가에서 하라고 안내" 한 줄을 넣었다. Composio `discord`(사용자 OAuth)의 읽기 도구 21개에는 채널 메시지 읽기가 없고, `discordbot` 에 `LIST_MESSAGES`·`SEARCH_GUILD_MESSAGES` 가 있기 때문이다.

### 못 읽는 채널·저장소 건너뛰기

범위 하나(채널·저장소·폴더)를 못 읽으면(403·404·channel_not_found·not_in_channel) 그것만 건너뛰고 경고로 알린다(`Connector.incremental`, 커서는 그대로). 전부 못 읽으면 실패다. Slack 이 전부 channel_not_found 면 "회사 워크스페이스로 연결" 안내를 띄운다.

## 실측

2026-11-27, 학습자 Composio 계정으로 확인한 것:

- proxy: GitHub `/user`·`/user/repos`(Link 헤더 있음), Slack `auth.test`, Notion `search`·`users/me`, Drive `files`·`export`(text/plain 문자열) 모두 200.
- 운영 웹(qi_live)에서 Notion 을 "zoo의 Notion" 계정으로 연결했다. 동기화는 14문서·90호출·오류 없음이었고 문서 수는 그대로였다.
- 새 계정 연결은 Composio 연결 화면에서 GitHub 계정 선택 화면까지 가는 것을 확인했다. 취소하면 만들다 만 계정이 지워진다.
- GitHub `addiction-company-dev` 저장소는 403 이다(조직 OAuth 앱 제한). 개인 저장소는 된다.
- 학습자 Composio 의 Slack(KORIN)은 동의한 26개 채널을 못 본다(`channel_not_found`). 회사 워크스페이스로 새 계정을 연결해야 하고, 워크스페이스가 앱 설치 승인을 요구하면 관리자 승인이 필요할 수 있다.

2026-11-28 에 확인한 것:

- "Linear 에 최근 이슈 뭐 있어?" → 도구 찾기(Linear · list issues) → LINEAR_LIST_LINEAR_ISSUES → 이슈 5개 표. LINEAR_CREATE_LINEAR_ISSUE·GMAIL_SEND_EMAIL 은 막혔다.
- Discord 질문이 안 풀린 원인은 도구였다(위 "답변 중 실시간 조회"). 모델의 "메시지를 읽을 수 없다"는 답은 맞았다.
- 못 읽는 범위 건너뛰기: GitHub 는 성공했다(막힌 조직 저장소 1개 건너뜀). Slack(KORIN)은 받을 채널이 없다는 안내가 떴다.

## 한계

- Slack 문서 단위가 예전(Claude Code 경로·스냅샷)과 다르다. 예전 문서는 남기고 이어서 새 단위로 쌓는다.
- Drive 는 PDF·Office 를 읽지 않는다.
- `project/resolve` 가 바뀌면 `connectors/composio.py` 한 곳을 고친다.
- Composio 관리 OAuth 는 Composio 연결 페이지(`connect.composio.dev`)를 거친다. `initiate()` 로 서비스 승인 화면에 바로 가는 길은 관리 OAuth 에서 막혔다(docs.composio.dev, white-labeling·migrating-initiate-to-link). 그 페이지를 없애려면 서비스마다 OAuth 앱을 직접 등록해야 해서 하지 않았다.
- 실시간 조회도 Composio 사용량에 든다(질문마다 도구 찾기·실행 몇 번).
- Discord 처럼 사용자 OAuth 로는 메시지를 못 읽는 서비스는 그 서비스가 주는 읽기 도구만큼만 답한다.
- Tiro·Discord 를 받아 두는(동기화) 연결은 없다. 예전에 받아 둔 문서는 `connect.HIDDEN` 으로 답변·MCP 검색에서 계속 뺀다. Discord 는 '서비스 추가'로 Composio 에 연결하면 답변이 실시간으로 읽는다(메시지는 Discord Bot).

## 이력

**2026-11-27 Composio 도입.** 위 설계로 서비스 연결을 Composio 계정으로 바꿨다. 수정 전 코드: `arena/snapshot-2026-11-27-pre-composio/`.

**2026-11-28 예전 연결 코드 삭제.** 학습자 요청: "Composio 에 서비스 연결하는 걸 우리 웹에서 할 수 있게 하고, 되면 기존 서비스 연결 기능은 빼라". 웹에서 연결하는 흐름(연결 → Composio 에 있는 계정 고르기 또는 새 계정 연결)은 11-27 부터 있었다. 화면이 헷갈렸던 이유는 예전 방식의 연결 기록이 빨간 "연결 방식이 바뀌었습니다"로 남아 있었기 때문이다. 수정 전 코드: `qindex/arena/snapshot-2026-11-28-pre-legacy-removal/`, 설정 백업 `~/.config/qindex/connections.json.bak-2026-11-28-pre-legacy-removal`.

- 지운 것: 직접 등록 OAuth·동적 등록(DCR)·API 키·앱 값 붙여넣기·토큰 갱신(`connect.begin/finish/exchange/fresh/set_app/set_api_key`), `/oauth/<p>/start·callback`, Tiro·Discord 등록, `connectors/{tiro,discord,mcp,slack_claude,drive_claude}.py`, 그 시험(`test_connect_e2e.py`·`test_one_click.py`). Claude 로그인 시험은 `test_composio.py` 로 옮겼다.
- 예전 기록: `connect.drop_retired()` 가 kind 가 composio 가 아닌 기록을 지운다(범위는 남긴다). 받은 문서·커서는 DB 에 남고 Composio 로 다시 연결하면 이어 받는다.

**2026-11-28 Composio 에 연결된 서비스 전부 + 답변의 실시간 조회.** 학습자 요청: "서비스 리스트를 Composio 랑 똑같이 하고, 없으면 우리 웹에서 Composio 연결 기능으로 연결되게". 패널 아래 "Composio 에 연결된 서비스" 목록과 `app_tools`·`app_run` 을 넣었다.

**2026-11-28 이어서.** "서비스 추가"를 패널 위 버튼 + 팝오버 검색으로 옮겼다. Discord 안내 한 줄을 프롬프트에 더했고, 못 읽는 범위만 건너뛰도록 바꿨다.
