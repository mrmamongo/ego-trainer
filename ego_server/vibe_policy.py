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


def policy_source(db: sqlite3.Connection, student_id: str) -> dict:
    row = db.execute(
        "SELECT policy FROM vibe_agent_settings WHERE student_id=?", (student_id,)
    ).fetchone()
    profiles = db.execute(
        """SELECT DISTINCT p.id, p.name, p.policy FROM agent_profiles p
           JOIN study_groups g ON g.profile_id=p.id
           JOIN study_members m ON m.group_id=g.id
           WHERE m.student_id=? AND g.archived=0 ORDER BY p.name,p.id""", (student_id,)
    ).fetchall()
    names = [item["name"] for item in profiles]
    if row:
        policy = AgentPolicy.model_validate_json(row["policy"])
    else:
        rules = [AgentPolicy.model_validate_json(item["policy"]) for item in profiles]
        policy = AgentPolicy(
            instructions="\n\n".join(item.instructions for item in rules if item.instructions)[:4000],
            require_read_approval=any(item.require_read_approval for item in rules),
            allow_edits=all(item.allow_edits for item in rules),
            allow_skills=all(item.allow_skills for item in rules),
            allow_docs_mcp=all(item.allow_docs_mcp for item in rules),
        )
    return {"policy": policy, "profiles": names, "personal": row is not None}


def get_agent_policy(db: sqlite3.Connection, student_id: str) -> AgentPolicy:
    return policy_source(db, student_id)["policy"]


def save_agent_policy(db: sqlite3.Connection, student_id: str, policy: AgentPolicy) -> None:
    db.execute(
        "INSERT INTO vibe_agent_settings (student_id, policy) VALUES (?, ?) "
        "ON CONFLICT(student_id) DO UPDATE SET policy=excluded.policy",
        (student_id, policy.model_dump_json()),
    )
    db.commit()
