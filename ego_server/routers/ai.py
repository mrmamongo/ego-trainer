"""Student tutoring and admin controls. Identity always comes from the JWT."""

import csv
import io
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from ego_server import ai
from ego_server.admin_audit import audit
from ego_server.ai_config import AISettings, public_settings, save_settings
from ego_server.ai_models import (
    AccessUpdate,
    AIAccount,
    CreditRequest,
    MessageRequest,
    SessionCreate,
)
from ego_server.deps import CurrentUser, DbDep, require_role
from ego_server.learning import require_task_access


router = APIRouter()
admin_router = APIRouter(dependencies=[Depends(require_role("admin"))])


@admin_router.get("/settings")
async def get_config(db: DbDep):
    return public_settings(db)


@admin_router.put("/settings")
async def put_config(body: AISettings, db: DbDep, user: CurrentUser):
    result = save_settings(db, body)
    audit(db, user["sub"], "Настройки тьютора", "Сервис", "ai", {
        "enabled": body.enabled, "main": body.main.model, "guard": body.guard.model,
        "max_context_tokens": body.max_context_tokens, "max_reply_tokens": body.max_reply_tokens,
        "main_output_tokens": body.main.max_output_tokens,
        "guard_output_tokens": body.guard.max_output_tokens,
    })
    db.commit()
    return result


@router.get("/me", response_model=AIAccount)
async def get_access(db: DbDep, user: CurrentUser):
    return ai.account(db, user["sub"])


@router.post("/sessions")
def create_session(body: SessionCreate, db: DbDep, user: CurrentUser):
    require_task_access(db, user, body.task_id)
    return ai.create_session(db, user["sub"], body)


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, db: DbDep, user: CurrentUser):
    return ai.session_view(db, user["sub"], session_id)


@router.post("/sessions/{session_id}/messages")
async def send_message(session_id: str, body: MessageRequest, db: DbDep, user: CurrentUser):
    session = ai.owned_session(db, user["sub"], session_id)
    require_task_access(db, user, session["task_id"])
    return await ai.send_message(db, user["sub"], session_id, body)


@router.get("/submissions")
async def get_submissions(db: DbDep, user: CurrentUser):
    return ai.submission_views(db, user["sub"])


@admin_router.get("/students/{student_id}", response_model=AIAccount)
async def get_student_access(student_id: str, db: DbDep):
    return ai.account(db, student_id)


@admin_router.put("/students/{student_id}", response_model=AIAccount)
async def update_access(student_id: str, body: AccessUpdate, db: DbDep, user: CurrentUser):
    ai.account(db, student_id)
    db.execute(
        """INSERT INTO ai_accounts (student_id, enabled, defense_required) VALUES (?, ?, ?)
        ON CONFLICT(student_id) DO UPDATE SET enabled = excluded.enabled,
        defense_required = excluded.defense_required""",
        (student_id, int(body.enabled), int(body.defense_required)),
    )
    audit(db, user["sub"], "Доступ к тьютору", "Пользователь", student_id, body.model_dump())
    db.commit()
    return ai.account(db, student_id)


@admin_router.post("/students/{student_id}/credits", response_model=AIAccount)
async def add_credit(student_id: str, body: CreditRequest, db: DbDep, user: CurrentUser):
    ai.account(db, student_id)
    amount = int(body.amount_usd * 1_000_000)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR IGNORE INTO ai_accounts (student_id) VALUES (?)", (student_id,))
        existing = db.execute(
            "SELECT amount FROM ai_credits WHERE student_id = ? AND request_id = ?",
            (student_id, body.request_id),
        ).fetchone()
        if existing and existing["amount"] != amount:
            raise HTTPException(
                409, "Этот идентификатор пополнения уже использован с другой суммой"
            )
        if not existing:
            db.execute(
                "INSERT INTO ai_credits VALUES (?, ?, ?, ?, ?)",
                (student_id, body.request_id, amount, user["sub"], ai.now()),
            )
            db.execute(
                "UPDATE ai_accounts SET balance = balance + ? WHERE student_id = ?",
                (amount, student_id),
            )
            audit(db, user["sub"], "Пополнение", "Пользователь", student_id,
                  {"amount_usd": str(body.amount_usd), "request_id": body.request_id})
        db.commit()
    except Exception:
        db.rollback()
        raise
    return ai.account(db, student_id)


@admin_router.get("/students/{student_id}/usage")
async def get_usage(student_id: str, db: DbDep):
    ai.account(db, student_id)
    rows = db.execute(
        "SELECT * FROM ai_usage WHERE student_id = ? ORDER BY id DESC LIMIT 100", (student_id,)
    ).fetchall()
    return [{**dict(row), "cost_usd": ai.money(row["cost"])} for row in rows]


class Adjustment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    amount_usd: Decimal = Field(ge=-10000, le=10000, decimal_places=6)
    request_id: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=500)


@admin_router.post("/students/{student_id}/adjustments", response_model=AIAccount)
def adjust(student_id: str, body: Adjustment, db: DbDep, user: CurrentUser):
    amount = int(body.amount_usd * 1_000_000)
    if not amount:
        raise HTTPException(422, "Сумма должна отличаться от нуля")
    ai.account(db, student_id)
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT amount, reason FROM ai_adjustments WHERE student_id=? AND request_id=?",
            (student_id, body.request_id),
        ).fetchone()
        if previous:
            if tuple(previous) != (amount, body.reason):
                raise HTTPException(409, "Эта корректировка уже проведена с другими параметрами")
        else:
            db.execute("INSERT OR IGNORE INTO ai_accounts(student_id) VALUES (?)", (student_id,))
            if not db.execute(
                "UPDATE ai_accounts SET balance=balance+? WHERE student_id=? AND balance+?>=reserved",
                (amount, student_id, amount),
            ).rowcount:
                raise HTTPException(409, "Сумма превышает доступный остаток с учётом резерва")
            db.execute(
                "INSERT INTO ai_adjustments VALUES (?,?,?,?,?,?)",
                (student_id, body.request_id, amount, user["sub"], body.reason, ai.now()),
            )
            audit(db, user["sub"], "Корректировка", "Пользователь", student_id, body.model_dump())
    return ai.account(db, student_id)


@admin_router.get("/ledger")
def ledger(db: DbDep, student_id: str = "", model: str = "", start: date | None = None,
           end: date | None = None, offset: int = 0, export_csv: bool = False):
    if offset < 0 or (start and end and end < start):
        raise HTTPException(422, "Проверь период и смещение")
    cursor = db.execute(
        """WITH entries AS (
            SELECT student_id, request_id, amount, actor_id, created_at, 'Пополнение' AS purpose,
                   '' AS model, '' AS reason, 0 AS input_tokens, 0 AS output_tokens, 0 AS estimated,
                   'credit' AS kind FROM ai_credits
            UNION ALL
            SELECT student_id, request_id, amount, actor_id, created_at, 'Корректировка',
                   '', reason, 0, 0, 0, 'adjustment' FROM ai_adjustments
            UNION ALL
            SELECT student_id, request_id, -cost, NULL, created_at, purpose,
                   model, outcome, input_tokens, output_tokens, estimated, 'usage' FROM ai_usage
        ) SELECT e.*, s.username, a.username AS actor FROM entries e
          JOIN students s ON s.id=e.student_id LEFT JOIN students a ON a.id=e.actor_id
          WHERE (?='' OR e.student_id=?) AND (?='' OR e.model=?)
            AND (? IS NULL OR date(e.created_at)>=?) AND (? IS NULL OR date(e.created_at)<=?)
          ORDER BY e.created_at DESC,e.student_id,e.request_id,kind,purpose,model LIMIT ? OFFSET ?""",
        (student_id, student_id, model, model, start, start, end, end,
         -1 if export_csv else 501, 0 if export_csv else offset),
    )
    if export_csv:
        # A single query gives all matching rows from one snapshot even during a new charge.
        output = io.StringIO(newline="")
        output.write("\ufeff")
        writer = csv.writer(output)
        writer.writerow(["Дата", "Пользователь", "Операция", "Модель", "Вход", "Выход",
                         "USD", "Оценка", "Основание", "Автор"])

        def safe_cell(value):
            if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                return "'" + value
            return value

        for row in cursor:
            writer.writerow([
                row["created_at"], safe_cell(row["username"]), safe_cell(row["purpose"]),
                safe_cell(row["model"]), row["input_tokens"], row["output_tokens"],
                ai.money(row["amount"]), "да" if row["estimated"] else "нет",
                safe_cell(row["reason"]), safe_cell(row["actor"]),
            ])
        return Response(output.getvalue(), media_type="text/csv", headers={
            "Content-Disposition": 'attachment; filename="cogito-ai.csv"', "Cache-Control": "no-store",
        })
    rows = cursor.fetchall()
    return {
        "rows": [dict(row, usd=ai.money(row["amount"])) for row in rows[:500]],
        "more": len(rows) > 500,
    }


@admin_router.get("/students/{student_id}/submissions")
async def get_student_submissions(student_id: str, db: DbDep):
    ai.account(db, student_id)
    return ai.submission_views(db, student_id)
