"""Staff directory. There is no login: the acting user comes from the X-User-Id header."""
from __future__ import annotations

import sqlite3
from typing import Any

from app.services.errors import NotFound

SYSTEM_ACTOR: dict[str, Any] = {"id": None, "name": "System", "role": "system", "initials": "SY"}

#: Seeded staff (ARCHITECTURE section 4): 4 clinicians, 5 coordinators, 2 pharmacists, 2 nurses,
#: 1 social worker, 1 admin. Ids are assigned in this order, so user 1 is a clinician.
STAFF: tuple[tuple[str, str, str, str | None], ...] = (
    ("Dr. Meera Iyer", "clinician", "Attending Physician, Cardiology", "Cardiology"),
    ("Dr. Arjun Rao", "clinician", "Attending Physician, Internal Medicine", "Internal Medicine"),
    ("Dr. Sofia Martinez", "clinician", "Attending Physician, Endocrinology", "Endocrinology"),
    ("Dr. Kavita Deshmukh", "clinician", "Attending Surgeon", "General Surgery"),
    ("Rahul Menon", "coordinator", "Care Coordinator", "Cardiology"),
    ("Priya Nair", "coordinator", "Senior Care Coordinator", "Cardiology"),
    ("Anita Joshi", "coordinator", "Care Coordinator", "Internal Medicine"),
    ("Daniel Okafor", "coordinator", "Care Coordinator", "Endocrinology"),
    ("Lakshmi Reddy", "coordinator", "Care Coordinator", "Orthopedics"),
    ("Vikram Shah", "pharmacist", "Clinical Pharmacist", None),
    ("Grace Thomas", "pharmacist", "Clinical Pharmacist", None),
    ("Sunita Pillai", "nurse", "Transitional Care Nurse", None),
    ("Imran Sheikh", "nurse", "Diabetes Nurse Educator", None),
    ("Neha Banerjee", "social_worker", "Medical Social Worker", None),
    ("Sam Carter", "admin", "Quality and Operations Lead", None),
)

#: Which clinician attends and which coordinators cover each department (synthetic).
DEPARTMENT_CLINICIAN: dict[str, int] = {
    "Cardiology": 1, "Pulmonology": 2, "Internal Medicine": 2, "Neurology": 2, "Psychiatry": 2,
    "Endocrinology": 3, "Nephrology & Urology": 3, "Oncology": 3,
    "Gastroenterology": 4, "Orthopedics": 4, "General Surgery": 4, "Obstetrics & Gynecology": 4,
}
DEPARTMENT_COORDINATORS: dict[str, tuple[int, ...]] = {
    "Cardiology": (5, 6), "Pulmonology": (7, 6), "Internal Medicine": (7,), "Neurology": (7, 9),
    "Psychiatry": (7,), "Endocrinology": (8,), "Nephrology & Urology": (8, 5), "Oncology": (8,),
    "Gastroenterology": (9, 8), "Orthopedics": (9,), "General Surgery": (9, 5), "Obstetrics & Gynecology": (9,),
}


def _initials(name: str) -> str:
    parts = [part for part in name.replace("Dr. ", "").split() if part]
    return (parts[0][0] + parts[-1][0]).upper() if parts else "??"


def seed_staff(conn: sqlite3.Connection) -> None:
    for name, role, title, department in STAFF:
        handle = name.replace("Dr. ", "").lower().replace(" ", ".")
        conn.execute(
            "INSERT INTO users (name, role, title, department, email, initials, active) VALUES (?,?,?,?,?,?,1)",
            (name, role, title, department, f"{handle}@carebridge.example.org", _initials(name)),
        )
    conn_cache = getattr(conn, "cache", None)
    if conn_cache is not None:
        conn_cache.pop("users", None)


def directory(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    """All users keyed by id, cached on the connection."""
    cache = getattr(conn, "cache", None)
    if cache is not None and "users" in cache:
        return cache["users"]
    rows = conn.execute("SELECT id, name, role, title, department, email, initials FROM users ORDER BY id").fetchall()
    result = {row["id"]: dict(row) for row in rows}
    if cache is not None:
        cache["users"] = result
    return result


def list_users(conn: sqlite3.Connection, role: str | None = None) -> list[dict[str, Any]]:
    return [user for user in directory(conn).values() if role is None or user["role"] == role]


def get(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    user = directory(conn).get(user_id)
    if user is None:
        raise NotFound(f"User {user_id} not found")
    return user


def resolve(conn: sqlite3.Connection, user_id: int | None) -> dict[str, Any]:
    """Header value -> user. Missing or unknown ids fall back to user 1 (a clinician)."""
    users = directory(conn)
    if user_id is not None and user_id in users:
        return users[user_id]
    if 1 in users:
        return users[1]
    return {"id": 1, "name": "Demo Clinician", "role": "clinician", "title": "Clinician", "department": None,
            "email": "demo@carebridge.example.org", "initials": "DC"}


def ref(conn: sqlite3.Connection, user_id: int | None) -> dict[str, Any] | None:
    if user_id is None:
        return None
    user = directory(conn).get(user_id)
    if user is None:
        return None
    return {"id": user["id"], "name": user["name"], "role": user["role"], "initials": user["initials"]}


def require_exists(conn: sqlite3.Connection, user_id: int | None, field: str = "user_id") -> None:
    from app.services.errors import ValidationFailed

    if user_id is not None and user_id not in directory(conn):
        raise ValidationFailed({field: f"user {user_id} does not exist"})


def by_role(conn: sqlite3.Connection, role: str) -> list[int]:
    return [user["id"] for user in directory(conn).values() if user["role"] == role]


def pick_for_role(conn: sqlite3.Connection, role: str, encounter: Any) -> int | None:
    """Default assignee for a task or intervention owned by `role` on this encounter."""
    if role == "coordinator":
        return encounter["coordinator_id"]
    if role == "clinician":
        return encounter["clinician_id"]
    candidates = by_role(conn, role)
    if not candidates:
        return None
    return candidates[int(encounter["id"]) % len(candidates)]
