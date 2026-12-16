-- Historical checks stay untouched. Old runs may have no corresponding snapshot.
CREATE TABLE IF NOT EXISTS review_test_snapshots (
  digest TEXT PRIMARY KEY,
  payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_run_details (
  run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
  source TEXT NOT NULL CHECK (source IN ('server', 'push')),
  student_code TEXT,
  tests_digest TEXT REFERENCES review_test_snapshots(digest),
  passed_tests INTEGER NOT NULL,
  total_tests INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS review_decisions (
  id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  actor_id TEXT NOT NULL,
  actor_name TEXT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('credit', 'return', 'redefend', 'undo')),
  reason TEXT NOT NULL,
  undo_of INTEGER UNIQUE REFERENCES review_decisions(id) ON DELETE CASCADE,
  previous_understanding TEXT,
  previous_evidence TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_rechecks (
  id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  actor_id TEXT NOT NULL,
  actor_name TEXT NOT NULL,
  status TEXT NOT NULL,
  passed_tests INTEGER NOT NULL,
  total_tests INTEGER NOT NULL,
  log TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_progress ON runs(student_id, task_id, version, created_at, id);
CREATE INDEX IF NOT EXISTS idx_review_decisions_run ON review_decisions(run_id, id);
CREATE INDEX IF NOT EXISTS idx_review_rechecks_run ON review_rechecks(run_id, id);
