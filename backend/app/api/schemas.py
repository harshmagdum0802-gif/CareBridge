"""Pydantic request bodies (API contract). Responses are plain dicts built by the services.

Optional fields default to None and are read with `model_dump(exclude_unset=True)`, so the
services can tell "omitted" (unchanged) from an explicit null.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["en", "hi", "mr", "ta", "te", "bn", "es"]
RiskTier = Literal["low", "moderate", "high", "critical"]
OwnerRole = Literal["coordinator", "clinician", "pharmacist", "nurse", "social_worker"]
Priority = Literal["urgent", "high", "routine"]
TaskChannel = Literal["phone", "in_person", "video", "internal", "message"]
TaskStatus = Literal["pending", "in_progress", "completed", "missed", "cancelled"]
TaskOutcome = Literal["reached_stable", "reached_issue_resolved", "escalated_to_clinician", "no_answer", "declined",
                      "readmitted", "appointment_booked", "completed_other"]
ReminderChannel = Literal["sms", "whatsapp", "email"]
ReminderPurpose = Literal["appointment_reminder", "medication_reminder", "followup_call_notice", "missed_followup",
                          "wellness_check", "discharge_instructions"]


class Body(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    def given(self) -> dict[str, Any]:
        """Only the fields the client actually sent."""
        return self.model_dump(exclude_unset=True)


# ---- patients and encounters ---------------------------------------------------------------------------

class PatientCreate(Body):
    first_name: str | None = Field(default=None, max_length=60)
    last_name: str | None = Field(default=None, max_length=60)
    age: int
    gender: str
    race: str | None = None
    preferred_language: Language | None = None
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    lives_alone: bool | None = None
    has_caregiver: bool | None = None
    transport_barrier: bool | None = None
    department: str | None = None
    status: Literal["inpatient", "discharged"] | None = None
    admit_date: str | None = None
    expected_discharge_date: str | None = None
    discharge_date: str | None = None
    coordinator_id: int | None = None
    features: dict[str, Any]

    def given(self) -> dict[str, Any]:
        return {key: value for key, value in self.model_dump(exclude_unset=True).items() if value is not None}


class PatientPatch(Body):
    first_name: str | None = Field(default=None, max_length=60)
    last_name: str | None = Field(default=None, max_length=60)
    preferred_language: Language | None = None
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    lives_alone: bool | None = None
    has_caregiver: bool | None = None
    transport_barrier: bool | None = None


class EncounterUpdate(Body):
    features: dict[str, Any] | None = None
    coordinator_id: int | None = None
    clinician_id: int | None = None
    expected_discharge_date: str | None = None
    department: str | None = None
    patient: PatientPatch | None = None


class DischargeRequest(Body):
    discharge_date: str | None = None
    discharge_disposition_id: int | None = None


class OutcomeRequest(Body):
    outcome: Literal["readmitted_30d", "not_readmitted"]
    readmitted_at: str | None = None
    notes: str | None = Field(default=None, max_length=2000)


# ---- risk ------------------------------------------------------------------------------------------------

class WhatIfRequest(Body):
    encounter_id: int | None = None
    features: dict[str, Any] | None = None
    overrides: dict[str, Any]


class ScoreRequest(Body):
    features: dict[str, Any]


# ---- worklist, plans, reviews --------------------------------------------------------------------------------

class AssignRequest(Body):
    encounter_ids: list[int] = Field(min_length=1, max_length=500)
    coordinator_id: int | None = None


class InterventionCreate(Body):
    type: str
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    rationale: str | None = Field(default=None, max_length=2000)
    priority: Priority | None = None
    owner_role: OwnerRole | None = None
    due_in_days: int | None = Field(default=None, ge=0, le=90)
    assigned_to: int | None = None


class InterventionUpdate(Body):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    rationale: str | None = Field(default=None, max_length=2000)
    priority: Priority | None = None
    owner_role: OwnerRole | None = None
    due_in_days: int | None = Field(default=None, ge=0, le=90)
    assigned_to: int | None = None
    status: Literal["proposed", "approved", "in_progress", "completed", "cancelled", "rejected"] | None = None
    outcome_notes: str | None = Field(default=None, max_length=2000)


class ReviewDecisionRequest(Body):
    target_type: Literal["risk_flag", "plan", "discharge_summary"]
    target_id: int
    decision: Literal["approve", "modify", "reject"]
    notes: str | None = Field(default=None, max_length=4000)
    modifications: dict[str, Any] | None = None


# ---- follow-ups and reminders -----------------------------------------------------------------------------------

class FollowupCreate(Body):
    encounter_id: int
    intervention_id: int | None = None
    type: str | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    channel: TaskChannel | None = None
    owner_role: OwnerRole | None = None
    assigned_to: int | None = None
    due_at: str
    notes: str | None = Field(default=None, max_length=2000)


class FollowupUpdate(Body):
    status: TaskStatus | None = None
    outcome: TaskOutcome | None = None
    outcome_notes: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)
    due_at: str | None = None
    assigned_to: int | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ReminderGenerateRequest(Body):
    encounter_id: int
    channel: ReminderChannel
    purpose: ReminderPurpose
    language: Language | None = None
    task_id: int | None = None


class ReminderUpdate(Body):
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=5000)
    scheduled_for: str | None = None
    status: Literal["cancelled"] | None = None


class RunDueRequest(Body):
    within_hours: int | None = Field(default=None, ge=1, le=24 * 14)


# ---- discharge summaries, agents, chat, capacity ---------------------------------------------------------------------

class DischargeSummaryGenerateRequest(Body):
    language: Language | None = None
    reading_level: Literal["simple", "standard"] | None = None


class DischargeSummaryUpdate(Body):
    title: str | None = Field(default=None, max_length=300)
    greeting: str | None = Field(default=None, max_length=300)
    sections: list[dict[str, Any]] | None = None
    medications: list[dict[str, Any]] | None = None


class AgentRunRequest(Body):
    encounter_id: int
    language: Language | None = None
    force_offline: bool | None = None


class ChatRequest(Body):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = None
    encounter_id: int | None = None


class CapacityParams(Body):
    department: str | None = None
    horizon_days: float | None = None
    coverage: float | None = None
    relative_risk_reduction: float | None = None
    target_tiers: list[RiskTier] | None = None
    avg_readmission_los_days: float | None = None
    cost_per_bed_day: float | None = None
    intervention_cost_per_patient: float | None = None
