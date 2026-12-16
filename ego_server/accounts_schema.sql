-- No state row means an existing active account with its original tokens.
CREATE TABLE IF NOT EXISTS account_state (
  user_id TEXT PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'blocked', 'archived')),
  reason TEXT NOT NULL DEFAULT '',
  session_version INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  updated_by TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS account_sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  method TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  revoked_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_account_sessions_user ON account_sessions(user_id, expires_at);

-- Re-linking is atomic once OAuth verifies the expected new identity.
CREATE TABLE IF NOT EXISTS account_forgejo_requests (
  approval_id INTEGER PRIMARY KEY REFERENCES forgejo_link_approvals(id) ON DELETE CASCADE,
  previous_subject TEXT,
  approved_by TEXT NOT NULL
);

-- A failed revocation remains retryable after local account archival.
CREATE TABLE IF NOT EXISTS account_key_revocations (
  user_id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK(status IN ('pending', 'failed', 'revoked', 'unconfigured')),
  updated_at TEXT NOT NULL
);
