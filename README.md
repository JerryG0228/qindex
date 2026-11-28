# qindex — 예상 질문 색인 + 피드백 write-back

사내 지식 검색 웹 챗봇. 내 Composio 계정으로 Slack·Notion·GitHub·Google Drive 를 연결해 받아 두고 검색하며, Composio 에 연결한 다른 서비스(Linear·Gmail·Discord 등)는 답변 중에 그때그때 읽는다. 답변은 내 PC 에 로그인한 Claude Code(구독)가 만든다.

## 처음 실행하기 (다른 PC 에서 clone 받아 쓰기)

macOS 기준. 회사 데이터·키는 레포에 없다. 각자 자기 계정(Claude·Composio·Voyage)으로 쓴다.

### 1. 준비물

| 무엇 | 왜 | 설치 |
| --- | --- | --- |
| Docker Desktop | 검색 DB(ParadeDB) | https://www.docker.com/products/docker-desktop |
| uv | Python 3.12·패키지 | `brew install uv` |
| Node.js 20+ | 웹 화면 빌드 | `brew install node` |
| Claude Code | 답변 생성(내 구독, API 키 안 씀) | `npm install -g @anthropic-ai/claude-code` |
| Composio CLI | 서비스 연결(내 Composio 계정) | `curl -fsSL https://composio.dev/install \| sh` |
| Voyage AI 키 | 임베딩·재순위(검색) | https://dash.voyageai.com 에서 발급(무료 한도 있음) |
| mkcert (선택) | https://localhost 로 띄우기 | `brew install mkcert` |

### 2. 받고 켜기

```bash
git clone https://github.com/JerryG0228/qindex.git   # 비공개 레포: 소유자가 초대한 GitHub 계정만 받을 수 있다
cd qindex
uv sync
echo 'export VOYAGE_API_KEY=발급받은키' >> ~/.zshrc && source ~/.zshrc
./serve.sh --web
```

`serve.sh` 가 알아서 한다: DB 컨테이너 켜기(127.0.0.1:5435), 처음이면 빈 운영 DB `qi_live` 만들기, 화면 빌드(`web/dist`), 웹 서버 켜기.
mkcert 가 있으면 https://localhost:8002, 없으면 http://127.0.0.1:8002 로 뜬다. 끌 때는 Ctrl+C.

### 3. 화면에서 로그인·연결

1. 오른쪽 위 **Claude 로그인**: 브라우저에서 claude.ai 로그인을 마친다(터미널에서 `claude` 로 미리 로그인해 둬도 된다).
2. 오른쪽 위 **Composio 로그인**: Composio 화면에서 로그인(없으면 무료 가입).
3. **서비스 연결** 패널
   - Slack·Notion·GitHub·Google Drive 카드의 **연결**: Composio 에 있는 계정을 고르거나 **새 계정 연결**로 승인한다. 연결되면 바로 받아 오고, 서버가 켜져 있는 동안 3시간마다 새 내용을 받는다.
   - GitHub 은 설정에서 받을 저장소를, Drive 는 폴더(기본 내 드라이브 전체)를 고른다. Slack 은 기본 채널 목록(`export.CHANNELS`, 원래 회사 채널) + 설정의 범위에 넣은 채널을 받는다. 다른 워크스페이스면 범위에 그 워크스페이스 채널을 넣는다.
   - **+ 서비스 추가**: Composio 서비스(Linear·Gmail·Jira·Discord Bot 등)를 검색해 연결한다. 이 서비스들은 받아 두지 않고, 답변이 필요할 때 읽기 전용 도구로 읽는다(보내기·고치기 안 함).
4. 질문한다. 예: "저번주에 팀에서 무슨 일 있었어?", "Linear 에 최근 이슈 뭐 있어?"

### 4. 문제가 생기면

- `claude(Claude Code)가 없다`: Claude Code 를 설치하고 터미널에서 `claude` 로 한 번 로그인.
- 포트를 이미 쓴다: `lsof -nP -iTCP:8002 -sTCP:LISTEN` 으로 찾은 프로세스를 끈다.
- 동기화 실패 문구는 카드에 그대로 보인다. 예: Slack `받을 채널이 없어요` = 연결한 워크스페이스에 기본 채널이 없다 → 회사 워크스페이스로 다시 연결하거나 범위에 채널을 넣는다. GitHub `조직이 외부 앱 접근을 막아` = 조직 관리자가 Composio 를 승인해야 그 저장소를 받는다(나머지는 받는다).
- Discord 메시지를 읽게 하려면 Discord(내 계정)가 아니라 **Discord Bot** 을 서비스 추가에서 연결한다.

### 5. 테스트

```bash
docker compose up -d
uv run --with pytest pytest -q tests/     # 가짜 Composio·가짜 서비스 종단 간(qi_test_connect DB 를 만들고 지운다). 실제 계정에 닿지 않는다
```

설계: `docs/14-composio.md`(서비스 연결). 아래는 연구·평가용 내용이다(회사 스냅샷·평가 데이터는 이 레포에 없다).

## 실행 (연구·평가용)

```bash
cd qindex
docker compose up -d                      # ParadeDB 127.0.0.1:5435, schema.sql 자동 적용
uv sync
export VOYAGE_API_KEY=...                 # 청크·질문·질의 임베딩, 운영 재순위(rerank-3)
uv run python ingest.py                   # data/*/*.txt → 청크 → IDF·선별 입력 → 전체 청크 임베딩
uv run python generate.py --dry-run       # 예상 질문 생성 비용 추정 (API 호출 없음)
uv run python generate.py --scope all     # 실험용: 전체 생성 후 s_select 로 거름. 키 없으면 claude -p(구독)
uv run python search.py "질의"             # CLI 검색 (search_id 포함 JSON)
uv run uvicorn server:app --port 8001     # MCP /mcp: search · feedback · get_document
uv run python search.py                   # 순수 함수 self-check
uv run python generate.py --self-check
uv run python export.py --self-check      # Slack 원본 파서·비밀 가리기
uv run python check.py                    # DB 종단 점검(피드백 검증·run 격리·근접 중복). 흔적은 지운다
```

Claude Code 등록: `claude mcp add --transport http qindex http://127.0.0.1:8001/mcp`

## 회사 Slack·Tiro 스냅샷

토큰 없이 Claude Code 의 Slack·Tiro MCP 를 헤드리스 `claude -p`(Haiku)로 불러 원본을 `snapshot/raw/`에 얼린다. 대리 코퍼스(`qi` DB)와 섞이지 않게 `qi_company` DB 에 넣는다.

```bash
uv run python export.py --dry-run          # 채널별 페이지·메시지·스레드 수, 마지막 메시지 시각, 답글 수 불일치
uv run python export.py --budget 35        # Slack 26개 채널(2026-07-19 ~ 10-17 UTC) + Tiro 노트 전부(~10-17). 끊겨도 이어서
docker exec qindex-db-1 createdb -U qi qi_company && docker exec -i qindex-db-1 psql -U qi -d qi_company < schema.sql
export QI_DSN=postgresql://qi:qi@127.0.0.1:5435/qi_company
uv run python ingest.py --snapshot         # Slack: 스레드 1개 = 문서, 나머지는 채널·날짜마다 1개. Tiro: 노트 1개 = 문서
uv run python generate.py --scope all
uv run uvicorn server:app --port 8001     # 같은 QI_DSN 으로 띄우면 MCP 가 회사 데이터를 검색한다
```

- 문서의 `source`는 `slack/<채널>`, `tiro/<폴더>`(폴더 없으면 워크스페이스)다. 운영 소스 상한 5는 그 단위마다 문서 수로 걸린다(웹 근거처럼 한 문서의 청크가 여럿 들어도 문서 하나로 센다).
- Tiro 문서 본문은 요약 + 생성 문서다. 둘 다 없으면 전사로 대신한다. 전사는 원본에만 두고 페르소나에 쓴다. Tiro 위키는 노트에서 만든 파생물이라 받지 않는다.
- 인자는 스크립트가 정한다. 돌아온 tool_use 입력이 요청과 다르면 버린다. cursor 와 스레드 목록도 원본에서 뽑는다.
- `snapshot/`에는 회사 원본이 그대로 있다(API 키 포함). 권한 700, 공유 금지. 문서로 만들 때 키·토큰·비밀번호처럼 보이는 문자열을 `[REDACTED]`로 가린다.
- 알림 봇(Sentinel·Sentry·Riido)은 사람이 답한 스레드만 남기고, 외부인 정보를 올리는 봇(신청서·진단 응답·고객 채팅·Tally)은 뺀다(`export.NOISE`, `export.PII`).
- 창 시작 전에 시작된 스레드는 창 안에 답글이 있어도 빠진다.

## 검색 흐름

질의 → [문서 벡터 경로 | 예상 질문 경로 | BM25 경로] → 벡터 두 경로에 유사도 하한 → 가중 RRF → 청크→문서 max → (운영) 재순위 → 소스 상한 → 토큰 예산 → 결과 + `search_id`

- 재순위(`search.PROD`, 2026-11-18 검색 대결 우승 A-rerank3-meta, test R@5 0.742 → 0.864): 융합 상위 50 문서의 후보 청크를 Voyage `rerank-3` 으로 다시 매긴다. 입력은 `제목 (작성일)` + 청크 본문. 문서 점수는 청크 max, 대표 청크는 argmax. `per_doc=False`(웹 근거)면 청크 행을 재순위 점수 순으로 낸다. 실측 검색당 약 2만 토큰, 지연 +약 370ms(중앙), LLM 호출 0.
- 재순위 실패: 운영(`run` 없음)은 한 번만 부르고(타임아웃 10초) 키 없음·429·타임아웃이면 stderr 경고 뒤 융합 순서로 낸다. 평가(`run` 있음)는 최대 6분 재시도하고 그래도 실패하면 예외로 멈춘다(융합 순서가 조용히 섞이면 측정이 틀린다).

- 질문 경로: 질문을 `top_n × q_fetch_mult`개 가져와 청크마다 최고 유사도 하나만 남긴다(max).
- write-back: `feedback(search_id, used_document_ids)`. 그 검색이 반환한 문서만 받고, 검색당 한 번만 받는다. 같은 청크에 코사인 0.95 이상인 질문이 있으면 새 행 없이 `dup_count`만 올린다.
- 실험 조건은 `search.CONDITIONS`(A~G)와 `search.s_select(점수, 통과율, seed)`다. 조건마다 `run`이 따로 있어 운영 write-back(`run=None`)과 다른 조건의 write-back이 보이지 않는다. 평가 조건은 소스 상한을 끈다(`per_source_cap=0`).

| 조건 | 경로 | write-back (평가 하네스가 수행) |
| --- | --- | --- |
| A | 문서 벡터만 | 없음 |
| B | 문서 벡터 + 질문(전체) | 없음 |
| S | B, 생성 질문은 점수(length·novelty·random) 상위 통과율 청크만 | 없음 |
| C | B | 매 검색 뒤 `write_back(search_id, 반환 문서 전부)` |
| D | B | 판정자가 좋다고 하면 `feedback(search_id, 쓴 문서)` |
| E | BM25만 | 없음 (풀 보강) |
| F | 운영 구성: 문서 벡터 + 질문 + BM25 | 없음 |
| G | F 에서 질문 경로만 뺌 | 없음 |

C5 격자: `length`(기준선)·`novelty`(1 - 최근접 청크 코사인, `ingest.py`가 적재 때마다 다시 잼)·`random`(seed 3개, 대조군) × 통과율 25/50/75%. 100% 는 B 와 같다.

운영 기본값(cfg 없음)은 세 경로를 모두 쓴다. 실험 A·B는 확정한 골격대로 BM25를 뺐다.

## 평가 하네스 (`eval.py`)

`QI_DSN=…/qi_company` 로 단계마다 돌린다. 산출물은 `eval/`(권한 700, 회사 데이터 파생물이라 공유 금지). LLM 은 `claude -p` 구독, 누적 사용량은 `eval/cost.jsonl`, `--budget` 을 넘으면 멈춘다.

```bash
uv run python eval.py personas            # Slack 작성 메시지 상위 5명 → 페르소나 카드(Sonnet). Tiro 는 참석자 메일로 잇는다
uv run python eval.py queries             # 사람마다 90일을 8시기로 나눠 시기당 질의 5개 (활동 요약 Haiku → 질의 Sonnet)
uv run python eval.py filter              # 생성 질문과 코사인 ≥ 0.95 제거 → eval/log.jsonl 고정, 시간순 앞 절반 dev / 뒤 절반 test
uv run python eval.py replay              # 조건 22개(A~G + C5 격자 15개). --override '{"w_q":0.25,"floor_q":0.5}' --tag tuned 로 튜닝값을 따로. --conds D 로 D 만 따로(LLM 때문에 느림)
uv run python eval.py probe               # main 재생 뒤: 질의를 다시 친 것처럼 바꿔 쓴 탐침(C2·C3 기전 시험)
uv run python eval.py replay --set probe  # 탐침은 eval-A~E 최종 상태에 순위만. write-back·삭제 없음
uv run python eval.py judge [--set probe] # 조건마다 상위 10 문서 합집합을 섞어 Sonnet 이 0/1/2 판정
uv run python eval.py report [--set probe]
uv run python eval.py human-sample        # 사람 라벨 표본 188쌍: Sonnet 등급별 40쌍 + tuned B·D 상위 5가 다른 쌍 → eval/human/
uv run python label.py                    # 블라인드 판정 화면 http://127.0.0.1:8790 (← 2 · ↓ 1 · → 0, ↑ 이전). 판정마다 바로 저장
uv run python eval.py human-report        # Sonnet–사람 일치도(가중·이진 κ, 정밀도·재현율, 층화 부트스트랩), C2 사람 라벨 재채점
O='{"w_q": 0.25, "floor_q": 0.5}'
uv run python eval.py synth               # 청크 240개(출처 비율, novelty 위 절반) → 사실형 질문·짧은 답(Opus) → eval/synth/log.jsonl
uv run python eval.py replay --set synth --tag tuned --override "$O"   # A/B/E/F/G 순위만. write-back·삭제 없음
uv run python eval.py judge --set synth --tag tuned --override "$O"
uv run python eval.py synth-report --tag tuned   # 정답 문서 R@5(판정 없음), 자연 질의와 조건 순서 비교, Sonnet 판정자 재현율
uv run python eval.py answer --set synth  # 웹 챗봇과 같은 검색·프롬프트·모델(Haiku 5.5)로 답변 → Sonnet 정답 채점. --set main 은 자연 질의 400개(답함·근거 충실도)
uv run python eval.py answer-report --set synth  # 정답 문자열 포함 vs Sonnet 2점 일치도(κ)
uv run python eval.py scope --set synth  # LLM 호출 없음. 근거 범위(앞 400자·청크 전체·이웃·문서 창·문서당 제한 해제) × K 마다 답이 근거에 보이는 비율·토큰
uv run python eval.py answer --set synth --scope multi --tag multi-k8 --tokens 30000 --budget 95  # 근거 구성을 바꾼 답변 → eval/synth/answers-<tag>.jsonl (기준선 answers.jsonl 은 tag 없이만 쓴다)
uv run python eval.py answer-report --set synth --tag multi-k8 --vs ""  # 기준선과 짝지은 차이(부트스트랩)
uv run python eval.py answer --set synth --scope multi --tokens 30000 --prompt p1 --tag multi-k8-p1  # 시스템 프롬프트 변형(p1 단정형·p2 인용형, 문구 고정). --prompt 를 주면 --tag 필수
uv run python eval.py rejudge --set synth --tag multi-k8  # 답변은 그대로 두고 Sonnet 채점만 다시 → eval/synth/rejudge-<tag>.jsonl, 채점자 재검사 일치도(혼동표·κ·2점 여부 바뀐 비율)
uv run python eval.py fact --set synth --tag multi-k8  # 답변은 그대로 두고 "결론이 정답과 같은 사실인가"만 Sonnet 채점 → eval/synth/fact-<tag>.jsonl, fact 비율·grade × fact 교차표
uv run python eval.py fact-report --set synth --tag multi-k8 --vs multi-k8-p0b  # LLM 호출 없음. 두 실행 사이 fact 가 바뀐 비율(부트스트랩)·둘 다 false·둘 다 grade<2 인데 true
uv run python eval.py verify --step items|draft|judge|recheck|report --part pilot  # 동일 초안 검증·수정(eval/discussion/verify-prereg.md). 결과는 eval/verify/
# 본실험 순서(수정 1): draft --part all(test 200 한 번에) → items·judge·recheck·report --part first → 통과하면 --part second, report --part all
```

- synth: 정답 문서를 생성 과정에서 안다. 질문 색인과 같은 "청크 → LLM 질문" 과정이라 B−A·F−G 는 질문 색인 쪽으로 기운다(C1 근거로 쓰지 않는다). `split` 은 그 청크 생성 질문과 코사인 < 0.85 면 strict.
- 판정자 재현율은 정답 문서의 답 문자열이 판정 화면(풀 청크 앞 1,200자)에 보인 질의만 센다. 판정자 정밀도는 못 잰다.

- D: 답변자(Haiku, 클라이언트 LLM 대역)가 패킷으로 답하고 쓴 문서를 고른다. 판정자(Sonnet)가 질문+답변만 보고 👍 를 주면 `feedback`.
- main `replay` 는 시작할 때 그 조건의 `eval-*` write-back 을 지운다. probe 를 다 만들기 전에 C·D 를 다시 돌리지 않는다.
- 자연 로그에서는 같은 요구가 거의 다시 나오지 않는다(test 질의 중 앞선 질의와 코사인 ≥ 0.8 이 0/100). 그래서 C2·C3 는 빈도(main)와 기전(probe) 두 부분으로 본다.

## 서버 켜기 (`serve.sh`)

```bash
./serve.sh          # 웹 챗봇(8002) + MCP(8001)
./serve.sh --web    # 웹만
./serve.sh --mcp    # MCP 만
```

DB 컨테이너가 꺼져 있으면 켜고, `web/dist` 가 없거나 화면 소스보다 오래됐으면 빌드한다. `QI_DSN` 기본값은 운영 DB `qi_live`(없으면 평가 고정본 `qi_company`, 동기화 꺼짐). 웹은 `~/.config/qindex/tls/` 인증서로 `https://localhost:8002` 에 뜬다. 인증서가 없으면 `mkcert -cert-file … -key-file … localhost` 로 만든다(`mkcert -install` 은 하지 않는다. 브라우저 경고를 없애려면 직접 한 번 실행). mkcert 도 없으면 `http://127.0.0.1:8002` 로 뜨고 서비스 연결만 꺼진다. Ctrl+C 로 같이 끄고, 하나가 죽으면 나머지도 끈다. 포트를 이미 쓰고 있으면 켜지 않고 알려 준다.

## 웹 챗봇 (`web.py` + `web/`)

내 Mac(127.0.0.1)에서만 연다. 화면은 Vite + React + Tailwind v4, UI 는 두 shadcn 레지스트리에서 가져왔다: Beautiful UI(토큰 `foundation.css`, Thinking·Streaming Text·Context Cards·Chat 모양) + Obsidian UI(raised-button·sonner·tooltip·scroll-area·kbd·spinner).

```bash
cd qindex/web && npm install && npm run build            # web/dist
cd .. && QI_DSN=postgresql://qi:qi@127.0.0.1:5435/qi_company \
  uv run uvicorn web:app --host 127.0.0.1 --port 8002    # http://127.0.0.1:8002
cd web && npm run dev                                      # 화면 고칠 때: 5173, /api 는 8002 로 프록시
uv run python web.py                                       # 순수 함수 self-check
```

- 답변 모델은 입력창에서 Haiku 5.5(기본)·Sonnet 5.5·Opus 5.5 중 고른다(`web.py` `MODELS`). API 키 없이 이 Mac 에 로그인한 Claude Code 를 `claude -p` 로 불러 각자의 구독 한도로 답한다(2026-11-25, `agent.py`). 각자 자기 PC 에서 qindex 를 띄우고 터미널에서 `claude` 로 한 번 로그인해 둔다. `claude -p` 는 내장 도구·사용자 설정(훅·CLAUDE.md)·다른 MCP 를 끄고, qindex 도구(search·list_documents·read_document)만 `/mcp/{token}`(답변마다 일회용)으로 부른다. `ANTHROPIC_API_KEY` 가 환경에 있어도 넘기지 않는다(넘기면 API 과금). 후속 질문은 직전 답변의 Claude Code 세션을 `--resume … --fork-session` 으로 이어 묻는다(세션 ID 는 `messages.usage.session`). 앞 차례 검색 결과까지 기억하고 캐시에서 읽으며, 근거 번호는 대화 내내 이어진다. 세션 파일은 `~/.claude/projects/-Users-…-config-qindex-claude/` 에 쌓이고 회사 문서 발췌가 들어 있다(공유 금지). 세션 파일이 없으면 앞 대화 6개를 글로 붙여 새로 연다. effort 는 Haiku `medium`, Sonnet·Opus `low`. 답한 모델은 `messages.usage.model` 에 남고 답변 아래에 표시된다. 로그인 안 됨·구독 한도는 화면에 "Claude Code 오류: …" 로 보인다.
- 흐름(2026-11-22부터, `agent.py`, `docs/13-agent-chat.md`): 모델이 도구를 골라 쓰고 답한다. `search`(자연어 질문 한 문장 + 기간·소스, 엔진은 그대로 `web.find`: `search.PROD | {"per_doc": False}` 청크 순위 상위 8개, 4,000 토큰), `list_documents`(기간·소스 안 문서를 날짜순으로, "저번주에 무슨 일" 류), `read_document`(번호 문서 전문). 잡담·일반 지식은 도구 없이 답한다. 호출 최대 6번, 마지막은 도구를 꺼서 반드시 답으로 끝난다. 번호 `[n]` 은 한 답변 안에서 이어지고, 연결된 소스 목록·오늘 날짜·이번 주/지난주/이번 달 구간이 시스템 프롬프트에 들어간다. 단계(검색·훑기·읽기)는 SSE `step`/`step_done` 으로 화면에 보이고 `messages.usage.steps` 에 남는다. 예전 한 번 검색 경로의 `web.SYSTEM`·`web.evidence`·`web.find` 는 평가(`eval.py`)가 그대로 쓴다. MCP `search` 는 문서 단위(문서당 대표 청크 앞 400자) 그대로다.
- 기간(`docs/12-time-aware-chat.md`): 모델은 `search`·`list_documents` 에 날짜를 직접 준다. 날짜 없이 질의에 기간 낱말을 남기면 그 질의의 한국어 기간 표현(오늘·어제·그저께·내일, 이번주·저번주·저저번주, 이번달·지난달, 올해·작년, 최근/지난 N일·N주·N개월, `YYYY-MM-DD`·`M월 D일`·`M월`·`M/D`. 표는 `web.PERIODS`)을 KST 날짜 구간으로 읽는다. 정규식이라 LLM 호출은 늘지 않는다. 구간이 있으면 작성일이나 수정일이 그 안인 문서만 `search.rank(..., {"doc_ids": …})` 로 찾는다(세 경로 모두 LIMIT 전에 거르고, 재순위·소스 상한은 그대로). 기간 낱말은 검색·기록·👍 예상 질문에서 뺀다. 그 기간 문서가 없으면 도구 결과로 "맞는 문서가 없다" 를 돌려주고 모델이 기간을 넓힐지 정한다. 예전 답변(11-22 전)의 구간은 `messages.usage.period` 에 남아 있다. MCP `search` 는 기간을 모른다.
- 👍 = 검색마다 `feedback(search_id, 그 검색이 반환한 인용 문서)`(한 트랜잭션, `messages.usage.searches`). 붙는 예상 질문은 모델이 쓴 검색 질의(자연어 질문)다. 한 문서의 청크가 여럿이면 순위가 가장 높은 청크에 붙는다. 운영 데이터(`run` NULL)에 쌓인다.
- 대화 기록은 `conversations`·`messages` 테이블(schema.sql 끝). 기존 DB 에는 그 부분만 `psql` 로 적용한다.
- 답변 중 멈추거나 창을 바꾸면 그 답변은 저장되지 않는다(사용자 질문만 남는다).
- 다른 사이트의 요청은 Host 검사(`TrustedHostMiddleware`)와 JSON 본문 요구로 막는다.

## 서비스 연결 + 동기화 (`connect.py`)

웹 오른쪽 위 "Composio" 버튼과 "서비스 연결" 패널. 학습자 본인의 Composio 계정으로 Slack·Notion·GitHub·Google Drive 를 연결한다(2026-11-27, 설계 `docs/14-composio.md`). 예전 연결 경로(직접 등록 OAuth·Notion·Tiro 동적 등록·Discord 봇·Claude Code Slack·gh 기기 로그인·claude.ai Drive, `docs/09`·`docs/10`)는 코드째 지웠다(2026-11-28). 그 연결 기록은 서버가 지워 "연결 안 됨"으로 보이고(범위는 남는다), 받은 문서·커서는 DB 에 남아 Composio 로 다시 연결하면 이어 받는다. Tiro·Discord 는 연결 수단이 없고 받아 둔 문서는 답변 검색에서 뺀다(`connect.HIDDEN`).

1. **Composio 로그인**: 버튼이 수정하지 않은 `composio login` 을 띄운다(대시보드 주소 → 승인). 키는 `~/.composio/user_data.json` 에만 있고 이 앱은 저장하지 않는다. 로그아웃은 `composio logout -y`(터미널 CLI 도 풀린다).
2. **연결**: 카드의 "연결" → Composio 에 이미 연결해 둔 그 서비스 계정(워크스페이스·계정 이름)을 고르거나, "새 계정 연결" → Composio 연결 화면(`connect.composio.dev`)에서 승인 → `/?connect=<서비스>` 로 돌아오면 연결되고 바로 첫 동기화. 승인은 10분 안에, 취소·시간 초과면 만들다 만 Composio 계정을 지운다.
3. **동기화**: REST 커넥터(`connectors/slack.py`·`notion.py`·`github.py`·`gdrive.py`) 그대로, HTTP 만 `connectors/composio.py` 의 `Transport` 가 Composio proxy(`/api/v3.1/tools/execute/proxy`)로 보낸다. 서비스 토큰은 Composio 가 쥔다.

```bash
./serve.sh --web                                   # https://localhost:8002 → 오른쪽 위 Composio 로그인 → 서비스 연결
uv run python ingest.py --connector notion         # CLI 동기화(웹 버튼과 같은 connect.sync). QI_DSN 이 qi_live 여야 한다
uv run --with pytest pytest -q tests/             # 가짜 Composio·가짜 서비스 종단 간(qi_test_connect 를 만들고 지운다)
```

- DB: 커넥터는 `qi_live` 에만 쓴다. `qi_company` 는 보고서 평가 고정본. 동기화 = 받기 → upsert → 청크 → IDF → 임베딩 → novelty, 한 번에 하나(DB advisory lock).
- `connections.json`(600): 서비스별 `kind: "composio"`·Composio 계정 id·계정·워크스페이스·범위·마지막 동기화(API 호출 수 `calls`)·`reauth`. 토큰·키는 없다.
- 커서: Slack·Notion·GitHub·Drive 는 `<서비스>`. 처음 Composio 로 받을 때 예전 경로 커서(`slack:claude-code`(pending 은 버림)·`notion:dcr`·`gdrive:claude-ai`)에서 이어 받아 같은 메시지를 두 번 받지 않는다. Notion 은 소스(`notion/<워크스페이스>`)·ID 가 같아 같은 페이지를 덮어쓴다.
- Slack: 예전 Claude Code 경로와 문서 단위가 다르다(스레드·최상위 메시지 1개 = 문서, 예전엔 스레드 + 채널·날짜 묶음). 예전 문서는 그대로 두고 이어진 자리부터 새 단위로 쌓는다. 채널은 동의한 26개(`export.CHANNELS`) + 범위. **회사 워크스페이스 계정으로 연결해야 한다**(학습자 Composio 의 기존 Slack 은 KORIN 워크스페이스라 고르지 말 것).
- GitHub: 범위가 없으면 최근 push 한 저장소 5개. 조직이 외부 OAuth 앱을 막아 두면(실측 `addiction-company-dev`) 403 이고, 조직 관리자가 Composio 를 승인해야 받는다(패널에 그 문구).
- Google Drive: 범위가 없으면 `root`(내 드라이브 전체, 내가 소유한 파일을 한 번에 찾는다). Google 문서·시트·슬라이드·텍스트만, PDF·Office 는 건너뛴다(예전 claude.ai 경로는 읽었다).
- 자동 동기화: 웹 서버가 켜져 있는 동안 3시간마다(`connect.AUTO_INTERVAL`) "모두 동기화". 모든 호출이 Composio 사용량(무료 요금제 한 달 1만~2만 회)에 들어가 15분에서 늘렸다. 패널을 열 때 Composio 에서 만료·삭제된 연결을 "다시 연결 필요"로 바꾼다.
- 끊기: 이 화면에서 새로 승인한 계정은 Composio 에서도 지우고, 이미 있던 계정을 고른 것은 Composio 에 남긴다(터미널 CLI 등 다른 곳도 쓴다).
- 소스 이름: `slack/<채널>`, `notion/<워크스페이스>`, `github/<owner/repo>`, `gdrive`, (`tiro/…`, `discord/…`). `metadata.connector` 를 단다. 같은 `source_id` 의 스냅샷 문서는 덮어쓰지 않는다.
- 예상 질문 생성은 동기화에 넣지 않는다(`generate.py` 를 따로).

## 아직 없는 것

- 사람 라벨 표본(판정자 일치도): 2026-10-26 사용자가 18/188 쌍에서 중단하기로 함.
- 경로별 하한 값: 기본 0(꺼짐). 운영(MCP·웹)은 `search.PROD`(평가에서 고른 F@tuned + rerank-3 재순위).
