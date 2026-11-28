CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_search;

CREATE TABLE documents (
  id          serial PRIMARY KEY,
  source      text NOT NULL,
  source_id   text NOT NULL,
  url         text,
  title       text,
  body        text NOT NULL,
  updated_at  timestamptz NOT NULL,
  author      text,
  created_at  timestamptz,
  parent_id   text,
  reactions   int   NOT NULL DEFAULT 0,
  metadata    jsonb NOT NULL DEFAULT '{}',
  UNIQUE (source, source_id)
);

-- 모든 청크를 임베딩한다. 선별은 예상 질문 생성에만 건다(C5 결정, 2026-10-16).
-- 선별 점수(n_chars, novelty)를 저장해 두면 통과율 격자 점마다 재적재 없이 WHERE 로 거른다.
CREATE TABLE chunks (
  id            serial PRIMARY KEY,
  document_id   int NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  ord           int NOT NULL,
  body          text NOT NULL,
  content_hash  text NOT NULL,
  n_chars       int NOT NULL,
  max_idf       real,                 -- 청크 토큰 중 최대 IDF. >= theta 면 희소 토큰 보유
  novelty       real,                 -- 1 - 가장 비슷한 다른 청크와의 코사인. C5 선별 점수
  embedding     vector(1024),         -- voyage-4-lite, input_type=document
  gen_tokens    int,                  -- 질문 생성 LLM 입력+출력 토큰. NULL = 아직 생성 안 함
  UNIQUE (document_id, ord)
);
-- ponytail: 벡터 인덱스 없음(정확 kNN 순차 스캔). 수천 청크·수만 질문까지는 ms 단위이고,
-- 실험 조건마다 WHERE 필터를 걸어도 결과가 덜 차지 않는다. 규모가 커지면 HNSW + hnsw.iterative_scan.
CREATE INDEX chunks_bm25 ON chunks USING paradedb (id, (body::pdb.lindera(korean)),
  (body::pdb.ngram(2,2,'positions=true','alias=body_bigram'))) WITH (key_field='id');

-- 예상 질문. 생성 질문과 사용자 질의 write-back 이 같은 테이블에 같은 벡터 공간(input_type=query)으로 들어간다.
CREATE TABLE questions (
  id            serial PRIMARY KEY,
  chunk_id      int NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
  text          text NOT NULL,
  embedding     vector(1024) NOT NULL,
  provenance    text NOT NULL CHECK (provenance IN ('generated', 'user_feedback')),
  run           text,                 -- write-back 격리. NULL = 운영, 아니면 그 실험 조건에서만 보인다
  embed_tokens  int NOT NULL DEFAULT 0, -- 이 질문 임베딩 토큰(배치 토큰을 글자 수 비율로 나눈 값)
  dup_count     int NOT NULL DEFAULT 0, -- 근접 중복 질의가 다시 들어온 횟수
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX questions_chunk ON questions (chunk_id);

CREATE TABLE searches (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  query       text NOT NULL,
  run         text,
  results     jsonb NOT NULL,        -- [{document_id, chunk_id}] 반환 순서
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE feedback (
  search_id          uuid PRIMARY KEY REFERENCES searches(id) ON DELETE CASCADE,
  used_document_ids  int[] NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE idf (
  term  text PRIMARY KEY,
  df    int NOT NULL,
  idf   real NOT NULL
);

CREATE TABLE embedding_cache (
  content_hash text PRIMARY KEY,
  embedding    vector(1024) NOT NULL
);

CREATE TABLE counters (
  name  text PRIMARY KEY,
  value bigint NOT NULL DEFAULT 0
);

-- 웹 챗봇(web.py) 대화 기록. 👍 여부는 따로 두지 않고 feedback(search_id) 로 본다
CREATE TABLE IF NOT EXISTS conversations (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title       text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id  uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role             text NOT NULL CHECK (role IN ('user', 'assistant')),
  content          text NOT NULL,
  search_query     text,                -- assistant: 검색에 쓴 질의(대화 맥락으로 다시 쓴 것)
  search_id        uuid REFERENCES searches(id) ON DELETE SET NULL,
  sources          jsonb,               -- assistant: 답변에 넘긴 근거 [{n, document_id, title, source, url, updated_at, excerpt}]
  cited            int[],               -- assistant: 답변이 [n] 으로 인용한 document_id
  usage            jsonb,
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages (conversation_id, created_at);
