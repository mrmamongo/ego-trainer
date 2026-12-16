"""Projects router — GET /projects (soft recommendations for the current user).

Each project reports the ``recommended_after`` declared in its
``project.yaml`` (stored by sync) and the current student's ``readiness``
against it. Readiness is informational: it never blocks anything.
"""

from __future__ import annotations

from fastapi import APIRouter

from ego_server.deps import CurrentUser, DbDep
from ego_server.learning import task_filter
from ego_server.models import ProjectDTO
from ego_server.recommendations import list_projects


router = APIRouter()


@router.get("", response_model=list[ProjectDTO])
async def get_projects(db: DbDep, user: CurrentUser) -> list[ProjectDTO]:
    """Visible projects with ``recommended_after`` + readiness of the caller."""
    visible, params = task_filter(db, user, "p")
    courses = {
        row["id"]: row for row in db.execute(
            f"""SELECT p.id, c.id AS course_id, c.name AS course_name, c.position
                FROM projects p
                LEFT JOIN course_projects cp ON cp.project_id=p.id
                JOIN courses c ON c.id=COALESCE(cp.course_id,'manual')
                WHERE p.archived=0 AND {visible}""",
            params,
        )
    }
    results = []
    for project in list_projects(db, user["sub"], viewer=user):
        course = courses.get(project["id"])
        if course:
            results.append(ProjectDTO(
                **project, course_id=course["course_id"], course_name=course["course_name"],
            ))
    return sorted(results, key=lambda project: courses[project.id]["position"])
