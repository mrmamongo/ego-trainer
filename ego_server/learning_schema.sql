CREATE TABLE IF NOT EXISTS admin_events (
    id INTEGER PRIMARY KEY,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    kind TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_events_entity ON admin_events(entity_id,id);

CREATE TABLE IF NOT EXISTS deployment_events (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    previous_image TEXT NOT NULL,
    image TEXT NOT NULL,
    projects TEXT NOT NULL,
    vsix TEXT,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL,
    restricted INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1
);
INSERT OR IGNORE INTO courses(id,name,position) VALUES
    ('manual','Ручной кодинг',1), ('vibe','Вайбкодинг',2);

CREATE TABLE IF NOT EXISTS course_projects (
    project_id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id)
);
INSERT OR IGNORE INTO course_projects(project_id,course_id) VALUES ('agent-network','vibe');

CREATE TABLE IF NOT EXISTS agent_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    policy TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS study_groups (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL COLLATE NOCASE,
    mentor_id TEXT REFERENCES students(id) ON DELETE SET NULL,
    profile_id TEXT REFERENCES agent_profiles(id) ON DELETE SET NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS study_members (
    group_id TEXT NOT NULL REFERENCES study_groups(id) ON DELETE CASCADE,
    student_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, student_id)
);
CREATE INDEX IF NOT EXISTS idx_study_student ON study_members(student_id);
CREATE TABLE IF NOT EXISTS course_grants (
    id TEXT PRIMARY KEY,
    student_id TEXT REFERENCES students(id) ON DELETE CASCADE,
    group_id TEXT REFERENCES study_groups(id) ON DELETE CASCADE,
    course_id TEXT NOT NULL REFERENCES courses(id),
    project_id TEXT,
    folder_id TEXT,
    starts TEXT,
    ends TEXT,
    revoked INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    CHECK ((student_id IS NULL) <> (group_id IS NULL)),
    CHECK ((project_id IS NULL) = (folder_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS active_course_grant
    ON course_grants(COALESCE(student_id,''),COALESCE(group_id,''),course_id,
                     COALESCE(project_id,''),COALESCE(folder_id,'')) WHERE revoked=0;

CREATE TABLE IF NOT EXISTS ai_adjustments (
    student_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    amount INTEGER NOT NULL,
    actor_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(student_id,request_id)
);
CREATE TABLE IF NOT EXISTS collab_expiry (
    room_id TEXT PRIMARY KEY REFERENCES collab_share_rooms(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS collab_history (
    id INTEGER PRIMARY KEY,
    room TEXT NOT NULL,
    text TEXT NOT NULL,
    saved_at TEXT NOT NULL
);
