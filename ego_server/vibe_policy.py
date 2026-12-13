"""Per-student behavior for the Cogito Pi client."""

import sqlite3

from pydantic import BaseModel, ConfigDict, Field


class AgentPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    instructions: str = Field(default="", max_length=4_000)
    require_read_approval: bool = False
    allow_edits: bool = True
    allow_skills: bool = True
    allow_docs_mcp: bool = True


def get_agent_policy(db: sqlite3.Connection, student_id: str) -> AgentPolicy:
    row = db.execute(
        "SELECT policy FROM vibe_agent_settings WHERE student_id=?", (student_id,)
    ).fetchone()
    return AgentPolicy.model_validate_json(row["policy"]) if row else AgentPolicy()


def save_agent_policy(db: sqlite3.Connection, student_id: str, policy: AgentPolicy) -> None:
    db.execute(
        "INSERT INTO vibe_agent_settings (student_id, policy) VALUES (?, ?) "
        "ON CONFLICT(student_id) DO UPDATE SET policy=excluded.policy",
        (student_id, policy.model_dump_json()),
    )
    db.commit()
