"""Course organization, cohorts, grants and shared Pi behavior profiles."""

import json
import sqlite3
from datetime import date
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ego_server.admin_audit import audit
from ego_server.deps import DbDep, require_role
from ego_server.vibe_policy import AgentPolicy, policy_source


router = APIRouter()
Admin = Annotated[dict, Depends(require_role("admin"))]
Instructor = Annotated[dict, Depends(require_role("admin", "mentor"))]


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str | None = None
    revision: int = Field(default=0, ge=0)


class Course(Revision):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    position: int = Field(default=1, ge=0, le=9999)
    restricted: bool = False
    archived: bool = False


class Cohort(Revision):
    name: str = Field(min_length=1, max_length=100)
    mentor_id: str | None = None
    profile_id: str | None = None
    archived: bool = False
    members: list[str] = Field(default_factory=list, max_length=5000)
    transfer_from: str | None = None


class Placement(BaseModel):
    project_id: str
    course_id: str
    previous_course_id: str


class Grant(Revision):
    student_id: str | None = None
    group_id: str | None = None
    course_id: str
    project_id: str | None = None
    folder_id: str | None = None
    starts: date | None = None
    ends: date | None = None
    revoked: bool = False


class Profile(Revision):
    name: str = Field(min_length=1, max_length=100)
    policy: AgentPolicy


def _require(db, table, identity, role=None):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (identity,)).fetchone()
    if not row or (role and row["role"] != role):
        raise HTTPException(422, "Выбранная запись недоступна. Обнови данные.")
    return row


def _save(db, actor, table, kind, body, values):
    key = body.id or uuid4().hex
    previous = None
    try:
        if body.id:
            previous = _require(db, table, key)
            fields = ", ".join(f"{name}=?" for name in values)
            changed = db.execute(
                f"UPDATE {table} SET {fields}, revision=revision+1 WHERE id=? AND revision=?",
                (*values.values(), key, body.revision),
            )
            if not changed.rowcount:
                raise HTTPException(409, "Запись изменилась. Обнови данные и повтори сохранение.")
        else:
            placeholders = ",".join("?" for _ in values)
            db.execute(
                f"INSERT INTO {table}(id,{','.join(values)}) VALUES (?,{placeholders})",
                (key, *values.values()),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Такое имя или назначение уже существует.") from None
    before = {name: previous[name] for name in values} if previous is not None else {}
    audit(
        db,
        actor["sub"],
        "Изменение" if previous else "Создание",
        kind,
        key,
        {"before": before, "after": values},
    )
    return key


@router.get("/learning")
def overview(db: DbDep, user: Instructor):
    admin = user["role"] == "admin"
    groups = [
        dict(row, members=[])
        for row in db.execute("SELECT * FROM study_groups ORDER BY name")
        if admin or (row["mentor_id"] == user["sub"] and not row["archived"])
    ]
    by_id = {group["id"]: group for group in groups}
    for row in db.execute(
        "SELECT m.* FROM study_members m JOIN students s ON s.id=m.student_id WHERE s.role='student'"
    ):
        if row["group_id"] in by_id:
            by_id[row["group_id"]]["members"].append(row["student_id"])
    scope = {student for group in groups for student in group["members"]}
    people = [
        dict(row)
        for row in db.execute("SELECT id,username,role FROM students ORDER BY username")
        if admin or row["id"] in scope or row["id"] == user["sub"]
    ]
    grants = [
        dict(row)
        for row in db.execute("SELECT * FROM course_grants ORDER BY rowid DESC")
        if admin or row["group_id"] in by_id or row["student_id"] in scope
    ]
    return {
        "people": people,
        "groups": groups,
        "grants": grants,
        "courses": [
            dict(row) for row in db.execute("SELECT * FROM courses ORDER BY position,name")
        ],
        "projects": [
            dict(row)
            for row in db.execute(
                """SELECT p.id,p.name,COALESCE(cp.course_id,'manual') AS course_id
               FROM projects p LEFT JOIN course_projects cp ON p.id=cp.project_id
               WHERE p.archived=0 ORDER BY p."order", p.id"""
            )
        ],
        "challenges": [
            dict(row)
            for row in db.execute(
                "SELECT id,project_id,name FROM folders WHERE kind='challenge' ORDER BY name"
            )
        ],
        "profiles": [
            dict(row, policy=json.loads(row["policy"]))
            for row in db.execute("SELECT * FROM agent_profiles ORDER BY name")
        ]
        if admin
        else [],
    }


@router.put("/learning/courses")
def save_course(body: Course, db: DbDep, user: Admin):
    with db:
        db.execute("BEGIN IMMEDIATE")
        key = _save(db, user, "courses", "Курс", body, body.model_dump(exclude={"id", "revision"}))
    return {"id": key}


@router.put("/learning/placement")
def move_project(body: Placement, db: DbDep, user: Admin):
    with db:
        db.execute("BEGIN IMMEDIATE")
        _require(db, "projects", body.project_id)
        _require(db, "courses", body.course_id)
        row = db.execute(
            "SELECT course_id FROM course_projects WHERE project_id=?", (body.project_id,)
        ).fetchone()
        if (row[0] if row else "manual") != body.previous_course_id:
            raise HTTPException(409, "Проект уже переместили. Обнови данные.")
        db.execute(
            "INSERT INTO course_projects(project_id,course_id) VALUES (?,?) "
            "ON CONFLICT(project_id) DO UPDATE SET course_id=excluded.course_id",
            (body.project_id, body.course_id),
        )
        db.execute(
            "UPDATE course_grants SET course_id=?, revision=revision+1 WHERE project_id=?",
            (body.course_id, body.project_id),
        )
        audit(db, user["sub"], "Перенос", "Проект", body.project_id, body.model_dump())
    return {"id": body.project_id}


@router.put("/learning/groups")
def save_group(body: Cohort, db: DbDep, user: Admin):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if body.mentor_id:
            _require(db, "students", body.mentor_id, "mentor")
        if body.profile_id:
            _require(db, "agent_profiles", body.profile_id)
        members = set(body.members)
        eligible = {row[0] for row in db.execute("SELECT id FROM students WHERE role='student'")}
        if members - eligible:
            raise HTTPException(422, "В группу можно добавить только учеников.")
        key = _save(
            db,
            user,
            "study_groups",
            "Группа",
            body,
            body.model_dump(
                exclude={"id", "revision", "members", "transfer_from"},
            ),
        )
        old = {
            row[0]
            for row in db.execute("SELECT student_id FROM study_members WHERE group_id=?", (key,))
        }
        if body.transfer_from:
            _require(db, "study_groups", body.transfer_from)
            if body.transfer_from == key:
                raise HTTPException(422, "Выбери другую исходную группу.")
            db.executemany(
                "DELETE FROM study_members WHERE group_id=? AND student_id=?",
                [(body.transfer_from, student) for student in members - old],
            )
            db.execute(
                "UPDATE study_groups SET revision=revision+1 WHERE id=?", (body.transfer_from,)
            )
        db.execute("DELETE FROM study_members WHERE group_id=?", (key,))
        db.executemany(
            "INSERT INTO study_members(group_id,student_id) VALUES (?,?)",
            [(key, student) for student in sorted(members)],
        )
        if members != old:
            audit(
                db,
                user["sub"],
                "Состав группы",
                "Группа",
                key,
                {
                    "added": sorted(members - old),
                    "removed": sorted(old - members),
                    "transfer_from": body.transfer_from,
                },
            )
    return {"id": key}


@router.put("/learning/grants")
def save_grant(body: Grant, db: DbDep, user: Admin):
    if (
        (body.student_id is None) == (body.group_id is None)
        or (body.project_id is None) != (body.folder_id is None)
        or "" in (body.student_id, body.group_id, body.project_id, body.folder_id)
    ):
        raise HTTPException(422, "Проверь получателя и выбранный челлендж.")
    if body.starts and body.ends and body.ends < body.starts:
        raise HTTPException(422, "Дата окончания раньше даты начала.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        _require(db, "courses", body.course_id)
        if body.group_id:
            _require(db, "study_groups", body.group_id)
        else:
            _require(db, "students", body.student_id, "student")
        if (
            body.folder_id
            and not db.execute(
                """SELECT 1 FROM folders f LEFT JOIN course_projects cp ON cp.project_id=f.project_id
               WHERE f.kind='challenge' AND f.id=? AND f.project_id=?
                 AND COALESCE(cp.course_id,'manual')=?""",
                (body.folder_id, body.project_id, body.course_id),
            ).fetchone()
        ):
            raise HTTPException(422, "Челлендж не входит в этот курс.")
        key = _save(
            db,
            user,
            "course_grants",
            "Назначение",
            body,
            body.model_dump(mode="json", exclude={"id", "revision"}),
        )
    return {"id": key}


@router.put("/learning/profiles")
def save_profile(body: Profile, db: DbDep, user: Admin):
    with db:
        db.execute("BEGIN IMMEDIATE")
        key = _save(
            db,
            user,
            "agent_profiles",
            "Профиль Pi",
            body,
            {
                "name": body.name,
                "policy": body.policy.model_dump_json(),
            },
        )
    return {"id": key}


@router.get("/learning/students/{student_id}/policy")
def current_policy(student_id: str, db: DbDep, user: Admin):
    _require(db, "students", student_id, "student")
    return policy_source(db, student_id)


@router.delete("/learning/students/{student_id}/policy")
def inherit_policy(student_id: str, db: DbDep, user: Admin):
    _require(db, "students", student_id, "student")
    with db:
        db.execute("DELETE FROM vibe_agent_settings WHERE student_id=?", (student_id,))
        audit(db, user["sub"], "Возврат к групповым настройкам Pi", "Пользователь", student_id)
    return policy_source(db, student_id)
