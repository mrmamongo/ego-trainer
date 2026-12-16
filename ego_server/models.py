"""Pydantic DTOs for API request/response bodies.

Бизнес-логика и полные модели — в задаче ego-trainer-bmh.2 (Auth) и далее.
Тут только минимальные схемы, чтобы роутеры компилировались.
"""

from datetime import date

from pydantic import BaseModel, Field, model_serializer


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    role: str = Field(default="student", pattern="^(student|mentor|admin)$")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    username: str
    user_id: str


class MeResponse(BaseModel):
    user_id: str
    username: str
    role: str


class TaskMeta(BaseModel):
    """Метаданные задачи (без контента — контент в git .md).

    Catalog fields (``project_*`` / ``folder_*`` / ``theory``) are additive:
    old clients ignore them, legacy tasks without a project get ``None``/``0``.
    """

    id: str
    block: str
    slug: str
    task_id: str
    title: str
    level: str
    tags: list[str] = Field(default_factory=list)
    version: str
    content_hash: str
    breaking: bool = False
    md_path: str
    project_id: str | None = None
    project_name: str | None = None
    project_order: int = 0
    folder_id: str | None = None
    folder_name: str | None = None
    folder_order: int = 0
    theory: list[str] = Field(default_factory=list)


class TaskFull(TaskMeta):
    """Задача с контентом (отдаётся по GET /tasks/<id>)."""

    statement_md: str
    stub_py: str
    solution_py: str


class LessonMeta(BaseModel):
    """Теория (карточка ``lesson_*.md``) без тела.

    ``block`` = ``folder.code`` — то же значение, что ``TaskMeta.block``
    для задач этой папки.
    """

    id: str
    project_id: str | None = None
    folder_id: str | None = None
    block: str
    title: str
    order: int = 0
    version: str = "1.0.0"
    content_hash: str


class LessonFull(LessonMeta):
    """Теория с markdown-телом (отдаётся по GET /lessons/<id>)."""

    body_md: str


class ProgressPush(BaseModel):
    """Push прогресса от студента."""

    task_id: str
    version: str
    solution_hash: str
    status: str  # 'passed' | 'failed' | 'error' | 'timeout'
    log: str
    passed_tests: int = 0
    total_tests: int = 0


class ProgressRow(BaseModel):
    student_id: str
    solution_hash: str | None = None
    effective_version: str | None = None
    credited: bool | None = None
    review_status: str | None = None
    manual_credit: bool = False
    defense_required: bool | None = None
    review_comment: str | None = None
    task_id: str
    version: str
    status: str
    attempts: int
    passed_tests: int
    total_tests: int
    last_run_at: str | None = None


class ProgressActivityDay(BaseModel):
    date: date
    checks: int = Field(ge=1)


class ProgressActivity(BaseModel):
    """Inclusive UTC date bounds with entries only for days with saved checks."""

    start_date: date
    end_date: date
    days: list[ProgressActivityDay]


class CheckRequest(BaseModel):
    """Request body for POST /check — run checker server-side.

    Exactly one of ``student_code`` (an ordinary single-file task) or
    ``files`` (``{path: source}`` of a challenge stage, ADR-0018 D18.5) is
    sent; the router answers 422 with a Russian message otherwise.
    """

    task_id: str
    student_code: str | None = None
    files: dict[str, str] | None = None


class RunCodeRequest(BaseModel):
    """Request body for POST /run — execute code in the sandbox (IDE Run)."""

    code: str


class RunCodeResponse(BaseModel):
    """Response from POST /run — raw sandbox output."""

    stdout: str
    stderr: str
    returncode: int
    timed_out: bool = False
    blocked_import: str | None = None


class TestResultDTO(BaseModel):
    """One test result in a CheckResponse.

    ``stage`` / ``stage_title`` are set for a challenge stage check (the
    stage whose tests produced the row) and stay ``None``/``""`` for an
    ordinary single-file task, where they are left out of the payload so the
    old response shape is unchanged.
    """

    description: str
    passed: bool
    expected_repr: str
    actual_repr: str | None = None
    error: str | None = None
    stage: int | None = None
    stage_title: str = ""

    @model_serializer(mode="wrap")
    def _omit_empty_stage(self, handler):
        """Leave ``stage``/``stage_title`` out unless the row belongs to a stage."""
        data = handler(self)
        if data.get("stage") is None:
            data.pop("stage", None)
            data.pop("stage_title", None)
        return data


class CheckResponse(BaseModel):
    """Response from POST /check — full check result."""

    task_id: str
    version: str
    status: str  # passed | partial | failed | error | timeout | no_tests
    passed_tests: int
    total_tests: int
    solution_hash: str
    results: list[TestResultDTO] = Field(default_factory=list)
    log: str  # human-readable summary
    understanding: dict | None = None  # Separate from deterministic test results.


class Hint(BaseModel):
    """One progressive hint for a task."""

    level: int
    title: str
    content: str


class HintsResponse(BaseModel):
    """Progressive hints for a task (rules → example → signature)."""

    task_id: str
    hints: list[Hint] = Field(default_factory=list)


# === Multi-file challenges (ADR-0018 D18.5) ===


class ChallengeWorkspaceDTO(BaseModel):
    """File rules of a challenge project (``folder.yaml`` → ``workspace``).

    ``entry`` is what the black-box run starts; ``include`` lists the files
    the extension collects from the student's folder; ``max_files`` /
    ``max_bytes`` cap one submission. Defaults match ``ego.runner``.
    """

    entry: str = "main.py"
    include: list[str] = Field(default_factory=lambda: ["*.py"])
    max_files: int = 20
    max_bytes: int = 200000


class ChallengeStageDTO(BaseModel):
    """One stage of a challenge: the stage task + the student's progress.

    ``id`` is a task id (``tasks.challenge_stage`` is its 1-based number),
    ``status`` is the caller's progress on that task version — ``new`` when
    it was never checked — and ``current`` is where a first start begins
    (stage 1, or the first stage that is not passed yet).
    """

    id: str
    title: str
    number: int
    order: int = 0
    level: str = "easy"
    version: str
    status: str = "new"
    passed_tests: int = 0
    total_tests: int = 0
    current: bool = False


class ChallengeDTO(BaseModel):
    """One challenge folder (GET /challenges/<folder_id>)."""

    id: str
    project_id: str
    code: str
    name: str
    description: str = ""
    order: int = 0
    level: str | None = None
    theory: list[str] = Field(default_factory=list)
    workspace: ChallengeWorkspaceDTO
    stages: list[ChallengeStageDTO] = Field(default_factory=list)
    starter: dict[str, str] = Field(default_factory=dict)


# === Content-repo sync (ADR-0016) ===


class SyncTasksRequest(BaseModel):
    """Request body for POST /admin/sync-tasks (PR 1: local path only)."""

    path: str  # local filesystem path or file:// URL
    source: str = Field(default="manual", pattern="^(manual|cron|startup)$")
    expected_plan: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class SyncResultDTO(BaseModel):
    """Result of one sync run."""

    log_id: int
    status: str  # success | partial | failed
    added: int
    updated: int
    skipped: int
    errors: int
    error_details: str = ""
    started_at: str
    finished_at: str = ""
    git_sha: str | None = None
    repo_url: str = ""
    lessons_added: int = 0
    lessons_updated: int = 0
    lessons_deleted: int = 0


class SyncLogRow(BaseModel):
    """One row from sync_log (GET /admin/sync/log)."""

    id: int
    started_at: str
    finished_at: str | None = None
    source: str
    repo_url: str = ""
    git_sha: str | None = None
    status: str
    added: int
    updated: int
    skipped: int
    errors: int
    error_details: str = ""


# === Admin panel ===


class StudentSummaryDTO(BaseModel):
    """Summary of one student for the admin panel (GET /admin/students)."""

    student_id: str
    username: str
    role: str
    tasks_total: int
    tasks_passed: int
    tasks_partial: int
    tasks_failed: int
    tasks_defense: int = 0
    last_activity: str | None = None


class CreateUserRequest(BaseModel):
    """Request body for POST /admin/users (create user)."""

    username: str
    password: str
    role: str = Field(pattern="^(student|mentor|admin)$")


class UpdateRoleRequest(BaseModel):
    """Request body for PUT /admin/users/<id>/role."""

    role: str = Field(pattern="^(student|mentor|admin)$")


class ResetPasswordRequest(BaseModel):
    """Request body for PUT /admin/users/<id>/password."""

    password: str = Field(min_length=1)


class OverviewCounts(BaseModel):
    """Row counts for the overview snapshot (GET /admin/overview)."""

    projects: int
    folders: int
    tasks: int
    students: int


class OverviewDTO(BaseModel):
    """Aggregate snapshot for GET /admin/overview (mentor/admin only).

    ``server`` is a stable status string (currently always ``"ok"`` — the
    endpoint itself would not be reachable if the server were down).
    Counts reflect the current DB state. ``latest_sync`` is the most recent
    ``sync_log`` row or ``None`` when no sync has ever run.
    """

    server: str = "ok"
    counts: OverviewCounts
    latest_sync: SyncLogRow | None = None


# === Catalog browse (GET /admin/catalog) ===


class CatalogTaskDTO(BaseModel):
    """One task in the catalog hierarchy (GET /admin/catalog).

    Only columns that exist on the ``tasks`` table are exposed — no
    invented schema. ``breaking`` is normalised to a bool from the 0/1 int.
    """

    id: str
    task_id: str
    title: str
    block: str
    slug: str
    level: str
    version: str
    breaking: bool = False
    md_path: str
    challenge_stage: int | None = None
    folder_id: str | None = None
    project_id: str | None = None


class CatalogFolderDTO(BaseModel):
    """One folder in the catalog hierarchy (GET /admin/catalog)."""

    id: str
    project_id: str
    code: str
    name: str
    order: int
    level: str | None = None
    tasks: list[CatalogTaskDTO] = Field(default_factory=list)


class CatalogProjectDTO(BaseModel):
    """One project in the catalog hierarchy (GET /admin/catalog)."""

    id: str
    name: str
    order: int
    version: str
    folders: list[CatalogFolderDTO] = Field(default_factory=list)


class CatalogDTO(BaseModel):
    """Full catalog hierarchy for GET /admin/catalog (mentor/admin only).

    ``projects`` is ordered by (``order``, ``id``); folders by
    (``order``, ``id``); tasks by (``task_id``, ``id``). When ``q`` is
    supplied, unmatched leaves are pruned but ancestors of matches are
    retained. An empty DB yields ``{"projects": []}``.
    """

    projects: list[CatalogProjectDTO] = Field(default_factory=list)


# === Task Studio read (GET /admin/tasks/{task_id}/studio) ===


class ChallengeStudioDTO(BaseModel):
    """Teacher-only project sources for a read-only challenge stage."""

    stage: int
    name: str
    workspace: ChallengeWorkspaceDTO
    starter: dict[str, str]
    solution: dict[str, str]
    stage_solution: dict[str, str]


class TaskStudioDTO(BaseModel):
    """Canonical task content for the Task Studio read view.

    Content (``markdown`` / ``solution_py`` / ``tests_py``) is read
    directly from the configured local content-repo root — never from
    SQLite blobs. ``writable`` is ``False`` with a concise
    ``read_only_reason`` when the repo is unconfigured/non-local/
    missing/unwritable, or when any resolved task/sidecar path escapes
    the canonical root via ``..`` or a symlink. When content cannot be
    read safely, the string fields are empty and only the DB identity
    metadata is returned.

    ``content_etag`` is a deterministic lowercase SHA-256 over the
    tagged, length-delimited exact bytes AND existence/missing state
    of all three canonical files (``.md``, ``.solution.py``,
    ``.tests.py``). It is returned whenever all three paths are safely
    resolved and readable (a missing optional ``.tests.py`` is encoded
    as an explicit missing state, not an error). It is empty when any
    path escapes the root or content cannot be read safely. Clients
    must send it back as ``expected_content_etag`` on validate/save
    for optimistic concurrency.
    """

    task_id: str
    version: str
    md_path: str
    markdown: str = ""
    solution_py: str = ""
    tests_py: str = ""
    content_etag: str = ""
    version_policy: str | None = None
    writable: bool = False
    read_only_reason: str = ""
    challenge: ChallengeStudioDTO | None = None


# === Task Studio validate (POST /admin/tasks/{task_id}/studio/validate) ===


class StudioValidateRequest(BaseModel):
    """Request body for POST /admin/tasks/{task_id}/studio/validate.

    The candidate is validated entirely in-memory — no canonical files are
    modified. ``expected_version`` must match the current DB version of the
    task and ``expected_content_etag`` must match the deterministic SHA-256
    over the current canonical files' exact bytes + existence state
    (optimistic concurrency); a mismatch on either yields 409.
    """

    expected_version: str
    expected_content_etag: str
    markdown: str  # full .md including YAML frontmatter
    solution_py: str
    tests_py: str = ""


class StudioValidateResponse(BaseModel):
    """Success response for POST /admin/tasks/{task_id}/studio/validate.

    Returned only when the candidate passes all validation checks. The
    canonical files are guaranteed byte-identical (validation never writes
    to the content repo — the candidate is parsed from a temp directory).
    """

    valid: bool = True
    task_id: str
    current_version: str
    candidate_version: str
    content_changed: bool
    version_policy: str


# === Task Studio save (PUT /admin/tasks/{task_id}/studio) ===


class StudioSaveRequest(StudioValidateRequest):
    """Request body for PUT /admin/tasks/{task_id}/studio.

    Identical typed candidate fields as :class:`StudioValidateRequest`:
    ``expected_version``, ``expected_content_etag``, ``markdown``,
    ``solution_py``, ``tests_py``. The same validation checks run
    before any canonical file is touched.
    """


class StudioSaveResponse(BaseModel):
    """Success response for PUT /admin/tasks/{task_id}/studio.

    Returned only after the candidate passes validation, canonical files
    are replaced (each ``os.replace`` is per-file atomic; in-process
    exceptions attempt best-effort restoration; a process/host crash can
    leave the three files in a mixed state), and the subsequent
    ``sync_from_path`` run succeeds with zero errors. ``new_version`` is
    the task version now stored in the DB (which equals the candidate
    version when content changed, or the unchanged current version when
    nothing changed). ``content_etag`` is the new deterministic etag over
    the post-save canonical files' exact bytes + existence state, for the
    UI to send on the next request. ``sync`` carries the sync counts from
    the post-save re-sync.
    """

    task_id: str
    new_version: str
    content_etag: str = ""
    sync: SyncResultDTO


# === Projects + soft recommendations (GET /projects) ===


class RecommendedAfterDTO(BaseModel):
    """Soft prerequisite declared in ``project.yaml`` (never enforced)."""

    project: str
    min_passed: int = 0
    min_per_kind: int | None = None
    note: str = ""


class ReadinessDTO(BaseModel):
    """Current student's progress against a :class:`RecommendedAfterDTO`.

    ``passed``/``required`` count passed tasks in ``recommended_after.project``.
    ``per_kind`` holds passed counts for each kind tag under ``min_per_kind``
    (empty when the recommendation has no ``min_per_kind``).
    """

    met: bool
    passed: int
    required: int
    per_kind: dict[str, int] = Field(default_factory=dict)


class ProjectDTO(BaseModel):
    """One row of GET /projects for the logged-in user."""

    id: str
    name: str
    course_id: str | None = None
    course_name: str | None = None
    order: int = 0
    recommended_after: RecommendedAfterDTO | None = None
    readiness: ReadinessDTO | None = None


# === Exam breakdown (GET /progress/{student}/breakdown) ===


class KindCountDTO(BaseModel):
    """Passed/total tasks with one tag."""

    passed: int = 0
    total: int = 0


class BreakdownDTO(BaseModel):
    """Per-tag breakdown of one project (``?project=<id>``).

    ``kinds`` always has ``bug``/``modify``/``new`` keys; ``tags`` holds
    every other tag present on the project's tasks. A passed task counts
    in every tag it carries. Without ``project`` (or for an unknown id)
    all of the user's visible tasks are counted and ``project`` is ``None``.
    """

    project: str | None = None
    kinds: dict[str, KindCountDTO] = Field(default_factory=dict)
    tags: dict[str, KindCountDTO] = Field(default_factory=dict)
