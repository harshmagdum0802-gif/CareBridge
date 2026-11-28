"""Reminder message drafts (SMS, WhatsApp, email) in seven languages.

Privacy rules (knowledge_base/reminder-messaging-policy.md) are enforced in code for both the
offline templates and LLM output: first name, hospital name and callback number must be
present; no diagnosis, condition, risk level, medicine name or dose may appear; SMS <= 320 and
WhatsApp <= 700 characters.
"""
from __future__ import annotations

import re
from typing import Any

from app.ai import prompts
from app.ai.i18n import normalize_language, t
from app.ai.llm import LlmClient, LlmResult, LlmUnavailable
from app.ai.util import display_date, find_dose_instructions, now_iso, parse_date, split_sentences
from app.common import codes
from app.common.catalog import CATALOG_BY_TYPE
from app.contracts import ContextTask, PatientContext, ReminderDraft

LIMITS = {"sms": 320, "whatsapp": 700}
PURPOSES = ("appointment_reminder", "medication_reminder", "followup_call_notice", "missed_followup",
            "wellness_check", "discharge_instructions")
CHANNELS = ("sms", "whatsapp", "email")
_SUBJECT_KEYS = {"appointment_reminder": "s_appointment", "medication_reminder": "s_medication",
                 "followup_call_notice": "s_call", "missed_followup": "s_missed",
                 "wellness_check": "s_wellness", "discharge_instructions": "s_instructions"}
#: Suggested send day relative to discharge when no task date is known (None = send now).
_DEFAULT_OFFSETS: dict[str, int | None] = {
    "appointment_reminder": 5, "medication_reminder": 1, "followup_call_notice": 1,
    "missed_followup": None, "wellness_check": 10, "discharge_instructions": 0,
}
_PRIVATE_TERMS = re.compile(
    r"\b(?:diabet\w*|insulin|heart failure|copd|pneumonia|kidney|renal|cancer|stroke|hypertension|"
    r"high[- ]risk|risk (?:score|tier|level)|critical risk|readmission|hba1c|a1c)\b", re.IGNORECASE)


def _task_date(task: ContextTask | None) -> str:
    return display_date(str(task["due_at"])[:10]) if task and task.get("due_at") else ""


def _body_key(purpose: str, has_date: bool) -> str:
    return {
        "appointment_reminder": "r_appointment_date" if has_date else "r_appointment",
        "medication_reminder": "r_medication",
        "followup_call_notice": "r_call_date" if has_date else "r_call",
        "missed_followup": "r_missed",
        "wellness_check": "r_wellness",
        "discharge_instructions": "r_instructions",
    }[purpose]


def _fit(greeting: str, body: str, limit: int) -> str:
    """Drop middle sentences until the message fits; the first sentence carries the hospital
    name and purpose, the last one carries the callback number."""
    sentences = split_sentences(body)
    while len(f"{greeting} {' '.join(sentences)}") > limit and len(sentences) > 2:
        del sentences[len(sentences) // 2]
    return f"{greeting} {' '.join(sentences)}"


def send_offset(context: PatientContext, purpose: str, task: ContextTask | None) -> int | None:
    """Suggested send day relative to discharge: the day before the task, else a default."""
    if purpose == "missed_followup":
        return None
    if task and task.get("due_at"):
        due = parse_date(str(task["due_at"])[:10])
        enc = context["encounter"]
        anchor = parse_date(enc.get("discharge_date") or enc.get("expected_discharge_date"))
        if due and anchor:
            return max(0, (due - anchor).days - 1)
    return _DEFAULT_OFFSETS.get(purpose)


def violations(draft_body: str, subject: str | None, context: PatientContext, channel: str) -> list[str]:
    """Policy violations of a reminder (empty list = compliant)."""
    care = context.get("care_team") or {}
    text = f"{subject or ''}\n{draft_body}"
    problems: list[str] = []
    first_name = str(context["patient"].get("first_name") or "")
    if first_name and first_name.lower() not in text.lower():
        problems.append("patient first name missing")
    if str(care.get("hospital_name") or "") not in text:
        problems.append("hospital name missing")
    if str(care.get("callback_phone") or "") not in text:
        problems.append("callback phone missing")
    limit = LIMITS.get(channel)
    if limit and len(draft_body) > limit:
        problems.append(f"body longer than {limit} characters")
    if channel == "email" and not (subject or "").strip():
        problems.append("email subject missing")
    if _PRIVATE_TERMS.search(text):
        problems.append("contains a diagnosis or risk term")
    lowered = text.lower()
    if any(re.search(rf"\b{re.escape(name)}\b", lowered) for name in codes.MEDICATION_NAMES):
        problems.append("contains a medicine name")
    for dx in context.get("diagnoses") or []:
        description = str(dx.get("description") or "").lower()
        if len(description) > 5 and description in lowered:
            problems.append("contains a diagnosis")
            break
    if find_dose_instructions(text):
        problems.append("contains a dose")
    return problems


def build_offline(context: PatientContext, channel: str, purpose: str, language: str,
                  task: ContextTask | None = None) -> ReminderDraft:
    language = normalize_language(language)
    care = context.get("care_team") or {}
    values = {"hospital": str(care.get("hospital_name") or ""), "phone": str(care.get("callback_phone") or ""),
              "date": _task_date(task)}
    greeting = t(language, "r_hello", name=context["patient"].get("first_name") or "")
    body = t(language, _body_key(purpose, bool(values["date"])), **values)
    subject: str | None = None
    if channel == "sms":
        text = _fit(greeting, body, LIMITS["sms"])
    elif channel == "whatsapp":
        text = _fit(greeting, f"{body} {t(language, 'r_wa_extra')}", LIMITS["whatsapp"])
    else:
        subject = f"{t(language, _SUBJECT_KEYS[purpose])} - {values['hospital']}"
        sentence = body[:1].upper() + body[1:]
        text = f"{greeting}\n\n{sentence}\n\n{t(language, 'r_wa_extra')}\n\n{t(language, 'r_email_close', hospital=values['hospital'])}"
    return {
        "channel": channel, "purpose": purpose, "language": language,  # type: ignore[typeddict-item]
        "subject": subject, "body": text, "send_offset_days": send_offset(context, purpose, task),
        "related_task_type": str(task["type"]) if task else None, "mode": "offline", "model": None,
        "generated_at": now_iso(),
    }


def _purpose_brief(purpose: str, task: ContextTask | None) -> str:
    date = _task_date(task)
    briefs = {
        "appointment_reminder": "Remind the patient of a follow-up visit" + (f" on {date}" if date else " that is coming up soon")
                                + "; ask them to bring their medicines and going-home plan; say how to change it.",
        "medication_reminder": "A general prompt to take medicines exactly as written on the prescription and to call with questions. Name no medicine.",
        "followup_call_notice": "Tell the patient the care team will phone" + (f" on {date}" if date else " soon") + " to see how they are.",
        "missed_followup": "The team tried to reach the patient and could not; invite them to call back. No blame.",
        "wellness_check": "Ask how the patient has been since coming home and invite a call if anything changed.",
        "discharge_instructions": "Tell the patient their approved going-home plan is ready and to keep it with their medicines.",
    }
    return briefs[purpose]


def build_live(llm: LlmClient, context: PatientContext, channel: str, purpose: str, language: str,
               task: ContextTask | None = None) -> tuple[ReminderDraft, LlmResult]:
    care = context.get("care_team") or {}
    user = "\n".join([
        prompts.language_line(language),
        f"Channel: {channel} (limit: {LIMITS.get(channel, 'none')} characters for the body).",
        f"Purpose: {purpose}. {_purpose_brief(purpose, task)}",
        f"Patient first name: {context['patient'].get('first_name')}",
        f"Hospital name (use exactly): {care.get('hospital_name')}",
        f"Callback phone (use exactly): {care.get('callback_phone')}",
        "Write the message now.",
    ])

    def validate(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or not str(data.get("body") or "").strip():
            raise ValueError("missing body")
        subject = str(data.get("subject") or "").strip() or None
        body = str(data["body"]).strip()
        problems = violations(body, subject if channel == "email" else None, context, channel)
        if problems:
            raise ValueError("; ".join(problems))
        return {"subject": subject if channel == "email" else None, "body": body}

    data, result = llm.complete_json(prompts.FOLLOWUP_COORDINATOR, user, fast=True, effort="low", validate=validate)
    draft = build_offline(context, channel, purpose, language, task)
    draft.update({"subject": data["subject"], "body": data["body"], "mode": "live", "model": result.model})
    return draft, result


def generate(context: PatientContext, *, channel: str, purpose: str, language: str = "en",
             task: ContextTask | None = None, llm: LlmClient | None = None
             ) -> tuple[ReminderDraft, LlmResult | None, str | None]:
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel: {channel}")
    if purpose not in PURPOSES:
        raise ValueError(f"unknown purpose: {purpose}")
    language = normalize_language(language)
    if llm is not None and llm.live:
        try:
            draft, result = build_live(llm, context, channel, purpose, language, task)
            return draft, result, None
        except LlmUnavailable as exc:
            return build_offline(context, channel, purpose, language, task), None, str(exc)
    return build_offline(context, channel, purpose, language, task), None, None


def plan_reminders(context: PatientContext, interventions: list[dict[str, Any]]) -> list[tuple[str, str, int | None, str]]:
    """Which reminder drafts the pipeline prepares for a plan: (channel, purpose, offset, type)."""
    types = {str(item["type"]) for item in interventions}
    out: list[tuple[str, str, int | None, str]] = []
    call_type = "followup_call_series" if "followup_call_series" in types else \
        "followup_call_48h" if "followup_call_48h" in types else None
    if call_type:
        out.append(("sms", "followup_call_notice", 1, call_type))
    if types & {"medication_reconciliation", "medication_review_call", "insulin_teaching"}:
        out.append(("sms", "medication_reminder", 1, "medication_review_call"
                    if "medication_review_call" in types else "medication_reconciliation"))
    if "pcp_appointment_7d" in types:
        out.append(("whatsapp", "appointment_reminder", 5, "pcp_appointment_7d"))
    elif "specialist_referral" in types:
        out.append(("whatsapp", "appointment_reminder", 12, "specialist_referral"))
    if not out:
        out.append(("sms", "wellness_check", 10, "custom"))
    return [item for item in out if item[3] == "custom" or item[3] in CATALOG_BY_TYPE]
