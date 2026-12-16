-- The original OpenCode Go row remains usable even before it acquires metadata.
CREATE TABLE IF NOT EXISTS model_connections (
  provider TEXT PRIMARY KEY REFERENCES vibe_provider_registry(provider) ON DELETE CASCADE,
  name TEXT NOT NULL COLLATE NOCASE UNIQUE,
  active INTEGER NOT NULL DEFAULT 1,
  credential_id TEXT NOT NULL DEFAULT '',
  expires_at TEXT,
  catalog_checked_at TEXT,
  tested_at TEXT,
  tested_model TEXT,
  last_used_at TEXT
);

CREATE TABLE IF NOT EXISTS model_overrides (
  provider TEXT NOT NULL REFERENCES vibe_provider_registry(provider) ON DELETE CASCADE,
  model TEXT NOT NULL,
  display_name TEXT NOT NULL,
  input_price TEXT NOT NULL,
  output_price TEXT NOT NULL,
  enabled INTEGER NOT NULL,
  PRIMARY KEY(provider, model)
);

CREATE TABLE IF NOT EXISTS model_assignments (
  purpose TEXT PRIMARY KEY CHECK(purpose IN ('admin', 'main', 'guard')),
  provider TEXT NOT NULL REFERENCES vibe_provider_registry(provider),
  model TEXT NOT NULL
);
