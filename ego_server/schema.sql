-- Ego server schema (SQLite).
-- See docs/adr/0001-platform-architecture.md (D7, D8, D10)
-- and docs/adr/0016-tasks-content-repository.md (D16.6 catalog).
-- Idempotent: all statements use IF NOT EXISTS.

-- === Catalog (ADR-0016 D16.6) ===

-- Учебный курс / трек (один «продукт» контента)
CREATE TABLE IF NOT EXISTS projects (
  id           TEXT PRIMARY KEY,           -- 'junior-core' (стабильный id = path slug)
  name         TEXT NOT NULL,
  description  TEXT NOT NULL DEFAULT '',
  version      TEXT NOT NULL DEFAULT '1.0.0',  -- SemVer релиза курса (пакет)
  "order"      INTEGER NOT NULL DEFAULT 0,     -- UI sort (quoted: reserved word)
  default_locale TEXT NOT NULL DEFAULT 'ru',
  tags         TEXT NOT NULL DEFAULT '[]', -- JSON array as text
  version_policy TEXT NOT NULL DEFAULT 'declare',  -- declare | auto_minor
  archived     INTEGER NOT NULL DEFAULT 0,
  recommended_after TEXT,                  -- JSON {project,min_passed,min_per_kind,note} | NULL
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);

-- Тематический блок внутри проекта (бывш. block_*)
CREATE TABLE IF NOT EXISTS folders (
  id           TEXT NOT NULL,              -- 'block_f_simple' (slug директории)
  project_id   TEXT NOT NULL,              -- FK -> projects.id
  code         TEXT NOT NULL,              -- 'F', '1', 'A' (короткий код блока)
  name         TEXT NOT NULL,
  description  TEXT NOT NULL DEFAULT '',
  "order"      INTEGER NOT NULL DEFAULT 0, -- 'order' reserved in some SQL dialects
  level        TEXT,                       -- easy | medium | hard (nullable)
  kind         TEXT NOT NULL DEFAULT 'tasks',  -- 'tasks' | 'challenge' (ADR-0018)
  workspace_json TEXT,                     -- JSON {entry,include,max_files,max_bytes} | NULL
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  PRIMARY KEY (id, project_id)
);

-- Канонический контент задач (meta, контент в git .md)
CREATE TABLE IF NOT EXISTS tasks (
  id           TEXT PRIMARY KEY,           -- 'F1', '1.5', 'A', etc.
  block        TEXT NOT NULL,              -- 'F', '1', 'A', ... (legacy: = folder.code)
  slug         TEXT NOT NULL,              -- 'block_f_simple' (legacy: = folder.id)
  task_id      TEXT NOT NULL,              -- 'F1', '1.5' (= id, duplicated for API)
  title        TEXT NOT NULL,
  level        TEXT NOT NULL,              -- 'easy' | 'medium' | 'hard'
  tags         TEXT NOT NULL DEFAULT '[]', -- JSON array as text
  version      TEXT NOT NULL,              -- SemVer: '1.0.0'
  content_hash TEXT NOT NULL,              -- sha256(statement+stub+solution)
  breaking     INTEGER NOT NULL DEFAULT 0, -- 0/1, последнее изменение breaking?
  md_path      TEXT NOT NULL,              -- относительный путь к .md в git-репо сервера
  folder_id    TEXT,                       -- FK -> folders.id (nullable for legacy)
  project_id   TEXT,                       -- FK -> projects.id (nullable for legacy)
  theory       TEXT NOT NULL DEFAULT '[]', -- JSON array of lesson ids (ordered)
  challenge_stage INTEGER,                 -- 1..N for a challenge stage, NULL otherwise
  archived     INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL,              -- ISO 8601
  updated_at   TEXT NOT NULL,
  UNIQUE(block, task_id)
);

-- Теория («карточка» перед задачами): lesson_*.md в папке проекта
CREATE TABLE IF NOT EXISTS lessons (
  id           TEXT PRIMARY KEY,           -- уникален в рамках всего content-repo
  project_id   TEXT NOT NULL,              -- FK -> projects.id
  folder_id    TEXT NOT NULL,              -- FK -> folders.id (внутри project_id)
  title        TEXT NOT NULL DEFAULT '',
  "order"      INTEGER NOT NULL DEFAULT 0, -- сортировка внутри папки
  version      TEXT NOT NULL DEFAULT '1.0.0',  -- информационная (без SemVer-гейта)
  content_hash TEXT NOT NULL,              -- sha256(meta + body_md)
  body_md      TEXT NOT NULL DEFAULT '',   -- markdown без frontmatter
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);

-- История версий (для отката и объяснимости прогресса)
CREATE TABLE IF NOT EXISTS task_versions (
  task_id      TEXT NOT NULL,              -- FK на tasks.id (без FK в SQLite для простоты)
  version      TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  breaking     INTEGER NOT NULL DEFAULT 0,
  md_path      TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  PRIMARY KEY (task_id, version)
);

-- Студенты
CREATE TABLE IF NOT EXISTS students (
  id            TEXT PRIMARY KEY,          -- UUID
  username      TEXT NOT NULL UNIQUE,
  role          TEXT NOT NULL,             -- 'student' | 'mentor' | 'admin'
  password_hash TEXT NOT NULL,             -- bcrypt
  created_at    TEXT NOT NULL,
  last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS vibe_agent_settings (
  student_id TEXT PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
  policy     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vibe_provider_registry (
  provider           TEXT PRIMARY KEY,
  credential         TEXT NOT NULL,
  catalog            TEXT NOT NULL,
  revision           INTEGER NOT NULL,
  key_pending        INTEGER NOT NULL DEFAULT 1,
  gateway_scope      TEXT,
  gateway_key_id     TEXT,
  applied_models     TEXT NOT NULL DEFAULT '[]'
);

-- Stable external identity; names/emails never implicitly link local accounts.
CREATE TABLE IF NOT EXISTS external_identities (
  issuer        TEXT NOT NULL,
  subject       TEXT NOT NULL,
  user_id       TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  remote_username TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  PRIMARY KEY (issuer, subject),
  UNIQUE (issuer, user_id)
);

-- Operator-approved, one-time username link. This table stores no provider tokens.
-- Completed rows remain as an audit record, including the verified subject.
CREATE TABLE IF NOT EXISTS forgejo_link_approvals (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  issuer         TEXT NOT NULL,
  username       TEXT NOT NULL,
  user_id        TEXT NOT NULL,
  created_at     TEXT NOT NULL,
  expires_at     INTEGER NOT NULL,
  status         TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'consumed', 'expired')),
  consumed_at    TEXT,
  subject        TEXT,
  CHECK (
    (status = 'pending' AND consumed_at IS NULL AND subject IS NULL)
    OR (status = 'consumed' AND consumed_at IS NOT NULL AND subject IS NOT NULL)
    OR (status = 'expired' AND consumed_at IS NULL AND subject IS NULL)
  )
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_forgejo_link_pending_username
  ON forgejo_link_approvals(issuer, username) WHERE status = 'pending';
CREATE UNIQUE INDEX IF NOT EXISTS idx_forgejo_link_pending_user
  ON forgejo_link_approvals(issuer, user_id) WHERE status = 'pending';

-- Five-minute OAuth handoff. Provider tokens are never stored here.
CREATE TABLE IF NOT EXISTS oauth_flows (
  state_hash    TEXT PRIMARY KEY,
  issuer        TEXT NOT NULL,
  client_id     TEXT NOT NULL,
  redirect_uri  TEXT NOT NULL,
  verifier      TEXT NOT NULL,
  challenge     TEXT NOT NULL,
  browser_hash  TEXT,
  callback_port INTEGER,
  callback_uri  TEXT,
  ticket_hash   TEXT,
  phase         TEXT NOT NULL DEFAULT 'pending',
  user_id       TEXT REFERENCES students(id) ON DELETE CASCADE,
  expires_at    INTEGER NOT NULL
);

-- Short-lived, browser-bound PKCE handoff to the Cogito editor extension.
CREATE TABLE IF NOT EXISTS editor_login_flows (
  state_hash    TEXT PRIMARY KEY,
  challenge     TEXT NOT NULL,
  callback_uri  TEXT NOT NULL,
  browser_hash  TEXT,
  ticket_hash   TEXT,
  phase         TEXT NOT NULL DEFAULT 'pending' CHECK (phase IN ('pending', 'browser', 'ready')),
  user_id       TEXT REFERENCES students(id) ON DELETE CASCADE,
  expires_at    INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_editor_login_expires ON editor_login_flows(expires_at);

CREATE TABLE IF NOT EXISTS mentor_grants (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_id      TEXT NOT NULL,
  user_id       TEXT NOT NULL,
  created_at    TEXT NOT NULL
);

-- Прогресс (per-version — решено для конкретной версии задачи)
CREATE TABLE IF NOT EXISTS progress (
  student_id   TEXT NOT NULL,
  task_id      TEXT NOT NULL,
  version      TEXT NOT NULL,              -- на какой версии задачи сдавал
  status       TEXT NOT NULL,              -- 'new' | 'partial' | 'passed' | 'stale'
  attempts     INTEGER NOT NULL DEFAULT 0,
  passed_tests INTEGER NOT NULL DEFAULT 0,
  total_tests  INTEGER NOT NULL DEFAULT 0,
  last_run_at  TEXT,
  PRIMARY KEY (student_id, task_id, version)
);

-- Логи прогонов (для ментора)
CREATE TABLE IF NOT EXISTS runs (
  id            TEXT PRIMARY KEY,          -- UUID
  student_id    TEXT NOT NULL,
  task_id       TEXT NOT NULL,
  version       TEXT NOT NULL,
  solution_hash TEXT NOT NULL,             -- sha256 решения студента
  status        TEXT NOT NULL,             -- 'passed' | 'failed' | 'error' | 'timeout'
  log           TEXT NOT NULL,             -- stdout/stderr, обрезано (например, до 8KB)
  files_json    TEXT,                      -- ADR-0018: {путь: код} челленджа | NULL
  created_at    TEXT NOT NULL
);

-- === Sync log (ADR-0016 D16.2) ===
-- Каждый запуск sync-tasks (cron/manual) пишет строку сюда.
CREATE TABLE IF NOT EXISTS sync_log (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at    TEXT NOT NULL,               -- ISO 8601
  finished_at   TEXT,                        -- NULL пока идёт sync
  source        TEXT NOT NULL,               -- 'manual' | 'cron' | 'startup'
  repo_url      TEXT NOT NULL DEFAULT '',    -- что синкали (file:// path или git URL)
  git_sha       TEXT,                        -- revision content-repo (PR 2: git; PR 1: NULL)
  status        TEXT NOT NULL DEFAULT 'running',  -- running | success | failed | partial
  added         INTEGER NOT NULL DEFAULT 0,  -- new tasks inserted
  updated       INTEGER NOT NULL DEFAULT 0,  -- existing tasks updated
  skipped       INTEGER NOT NULL DEFAULT 0,  -- unchanged (content_hash match)
  errors        INTEGER NOT NULL DEFAULT 0,  -- parse/upsert failures
  error_details TEXT NOT NULL DEFAULT ''     -- multiline: per-task errors
);

CREATE INDEX IF NOT EXISTS idx_progress_student ON progress(student_id);
CREATE INDEX IF NOT EXISTS idx_progress_task ON progress(task_id);
CREATE INDEX IF NOT EXISTS idx_runs_student ON runs(student_id);
CREATE INDEX IF NOT EXISTS idx_runs_task ON runs(task_id);
CREATE INDEX IF NOT EXISTS idx_tasks_block ON tasks(block);
CREATE INDEX IF NOT EXISTS idx_tasks_folder ON tasks(folder_id);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);

CREATE TABLE IF NOT EXISTS service_settings (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  revision INTEGER NOT NULL,
  config_json TEXT NOT NULL,
  api_key_encrypted TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  updated_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_chat_sessions (
  id TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_owner ON admin_chat_sessions(owner_id, updated_at);

CREATE TABLE IF NOT EXISTS admin_chat_messages (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES admin_chat_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'complete',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_messages ON admin_chat_messages(session_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_active ON admin_chat_messages(session_id)
  WHERE status = 'streaming';

CREATE TABLE IF NOT EXISTS admin_chat_proposals (
  id TEXT PRIMARY KEY,
  message_id TEXT NOT NULL REFERENCES admin_chat_messages(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_folders_project ON folders(project_id);
CREATE INDEX IF NOT EXISTS idx_lessons_project ON lessons(project_id);
CREATE INDEX IF NOT EXISTS idx_lessons_folder ON lessons(folder_id);
CREATE INDEX IF NOT EXISTS idx_sync_log_started ON sync_log(started_at);

-- === Collaborative editing (ADR-0017) ===
-- Idle-room snapshots of Yjs docs (draft layer; canonical content stays in git).
CREATE TABLE IF NOT EXISTS collab_snapshots (
  room       TEXT PRIMARY KEY,           -- 'scenario:taskId:fileKey'
  ystate     BLOB NOT NULL,              -- Y.encode_state_as_update
  text       TEXT NOT NULL DEFAULT '',   -- plain text mirror (debug/API)
  updated_at TEXT NOT NULL
);

-- Link-shared collab rooms: join by unguessable id only (no listing).
CREATE TABLE IF NOT EXISTS collab_share_rooms (
  id         TEXT PRIMARY KEY,           -- secrets.token_urlsafe(12)-style
  task_id    TEXT NOT NULL,              -- task the room was created for
  title      TEXT NOT NULL DEFAULT '',   -- optional human label
  created_by TEXT NOT NULL,              -- students.id of the creator
  active     INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  closed_at  TEXT
);
