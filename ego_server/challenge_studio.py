"""Read a challenge without treating its multi-file solution as a Python sidecar."""

import sqlite3
from pathlib import Path

from fastapi import HTTPException

from ego.parser import is_stage_file
from ego.runner import check_project_path, include_matches
from ego_server.authoring import contained_path
from ego_server.models import ChallengeStudioDTO, ChallengeWorkspaceDTO, TaskStudioDTO
from ego_server.routers.challenges import _workspace


def _read_sources(folder: Path, name: str, workspace: ChallengeWorkspaceDTO) -> dict[str, str]:
    directory = folder / name
    if not directory.is_dir():
        return {}
    if contained_path(folder, name) != directory:
        raise HTTPException(422, "Каталог проекта должен находиться внутри папки этапа")
    files = {}
    size = 0
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if check_project_path(relative) or not include_matches(relative, workspace.include):
            continue
        if not path.is_file() or any(part.startswith(".") for part in relative.split("/")):
            continue
        if contained_path(directory, relative) != path:
            raise HTTPException(422, "Файл проекта выходит за пределы своего каталога")
        size += path.stat().st_size
        if size > workspace.max_bytes or len(files) >= workspace.max_files:
            raise HTTPException(422, "Файлы проекта превышают лимиты рабочей папки")
        files[relative] = path.read_text(encoding="utf-8")
    return files


def read_stage(
    db: sqlite3.Connection, row: sqlite3.Row, md: Path | None, base: TaskStudioDTO,
) -> TaskStudioDTO:
    if md is None or not is_stage_file(md) or not md.is_file():
        raise HTTPException(404, "Файл этапа не найден в каталоге курса")
    folder = db.execute(
        "SELECT name, workspace_json FROM folders WHERE id=? AND project_id=? AND kind='challenge'",
        (row["folder_id"], row["project_id"]),
    ).fetchone()
    if not folder:
        raise HTTPException(404, "Папка проекта не найдена в каталоге курса")
    workspace = _workspace(folder["workspace_json"])
    tests = md.with_suffix(".tests.py")
    if contained_path(md.parent, tests.name) != tests:
        raise HTTPException(422, "Путь к тестам выходит за пределы папки этапа")
    try:
        project = ChallengeStudioDTO(
            stage=row["challenge_stage"],
            name=folder["name"],
            workspace=workspace,
            starter=_read_sources(md.parent, "starter", workspace),
            solution=_read_sources(md.parent, "solution", workspace),
            stage_solution=_read_sources(md.parent, f"{md.stem}.solution", workspace),
        )
        return base.model_copy(update={
            "markdown": md.read_text(encoding="utf-8"),
            "tests_py": tests.read_text(encoding="utf-8") if tests.is_file() else "",
            "challenge": project,
            "writable": False,
            "read_only_reason": "Этапы и общие файлы проекта доступны для просмотра",
        })
    except (OSError, UnicodeError):
        raise HTTPException(422, "Не удалось прочитать текстовые файлы проекта") from None
