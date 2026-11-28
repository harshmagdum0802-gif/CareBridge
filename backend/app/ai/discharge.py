"""Plain-language discharge summary ("going-home plan") in seven languages.

Offline: composed from the per-language phrasebook, driven by the patient's diagnoses,
medications, flags and plan. Live: written by the LLM, then validated (seven sections, every
medicine listed, no doses, no risk numbers, right language); a failed validation falls back to
the phrasebook version, which is labelled offline.
"""
from __future__ import annotations

from typing import Any

from app.ai import clinical as cx
from app.ai import prompts
from app.ai.i18n import days_text, join_and, language_name, looks_like_language, normalize_language, t
from app.ai.llm import LlmClient, LlmResult, LlmUnavailable
from app.ai.offline import rules
from app.ai.rag import RETRIEVAL_FLOOR, CitationBook, get_kb
from app.ai.rag.citations import strip_markers
from app.ai.util import RISK_NUMBER_RE, find_dose_instructions, join_list, now_iso, readability
from app.contracts import (DischargeSummaryDraft, PatientContext, SummaryMedication, SummarySection)

SECTION_KEYS = ("why_in_hospital", "what_we_did", "medications", "self_care", "warning_signs",
                "appointments", "contacts")
_HEADINGS = {"why_in_hospital": "h_why", "what_we_did": "h_did", "medications": "h_meds",
             "self_care": "h_self", "warning_signs": "h_warn", "appointments": "h_appt", "contacts": "h_contact"}
_ACTIVE_PLAN_STATUSES = {"proposed", "approved", "in_progress", "completed"}


# --------------------------------------------------------------------------------------
# Content selection (language independent: lists of phrase keys)
# --------------------------------------------------------------------------------------


def plan_types(context: PatientContext, interventions: list[dict[str, Any]] | None = None) -> set[str]:
    """Intervention types the summary should mention: the given plan, else the newest stored
    plan, else what the rule engine would propose."""
    if interventions is not None:
        return {str(item["type"]) for item in interventions}
    existing = context.get("existing_plan")
    if existing and existing.get("status") not in ("rejected",):
        types = {str(item["type"]) for item in existing.get("interventions") or []
                 if item.get("status") in _ACTIVE_PLAN_STATUSES}
        if types:
            return types
    return {item["type"] for item in rules.recommend(context)}


def _uses_hypo_drug(context: PatientContext) -> bool:
    return cx.flag(context, "on_insulin") or bool(cx.on_sulfonylurea(context))


def warning_keys(context: PatientContext, limit: int = 5) -> list[str]:
    """Condition-specific warning-sign keys, interleaved so every condition gets a place."""
    groups: list[list[str]] = []
    conds = cx.conditions(context)
    for cond in conds:
        if cond == "heart_failure":
            groups.append(["w_heart_weight", "w_heart_breath", "w_heart_swelling"])
        elif cond in ("heart_attack", "heart_disease"):
            groups.append(["w_heart_breath", "w_heart_swelling"])
        elif cond == "copd":
            groups.append(["w_lung_breath", "w_lung_sputum", "w_fever"])
        elif cond in ("pneumonia", "breathing"):
            groups.append(["w_lung_breath", "w_fever", "w_lung_sputum"])
        elif cond == "diabetes":
            groups.append(["w_sugar_high"])
        elif cond in ("kidney", "urinary"):
            groups.append(["w_kidney_urine", "w_kidney_swelling"] if cond == "kidney" else ["w_fever", "w_kidney_urine"])
        elif cond in ("wound", "injury", "bone_joint"):
            operated = int(context["features"].get("num_procedures") or 0) >= 1
            groups.append(["w_wound", "w_fall"] if cond != "bone_joint" or operated else ["w_fall"])
        elif cond == "stroke":
            groups.append(["w_stroke", "w_fall"])
        elif cond == "infection":
            groups.append(["w_fever"])
    if _uses_hypo_drug(context):
        groups.insert(min(1, len(groups)), ["w_sugar_low"])
    elif cx.med_names(context) and "diabetes" not in conds:
        groups.append(["w_sugar_high"])
    if cx.age(context) >= 75:
        groups.append(["w_fall"])
    out: list[str] = []
    depth = 0
    while len(out) < limit and any(depth < len(group) for group in groups):
        for group in groups:
            if depth < len(group) and group[depth] not in out and len(out) < limit:
                out.append(group[depth])
        depth += 1
    for filler in ("w_fever", "w_meds"):
        if len(out) < 3 and filler not in out:
            out.append(filler)
    return out


def self_care_keys(context: PatientContext, limit: int = 8) -> list[str]:
    keys: list[str] = []
    conds = cx.conditions(context)
    if "heart_failure" in conds:
        keys += ["self_weight", "self_salt"]
    elif any(c in conds for c in ("heart_attack", "heart_disease", "hypertension", "stroke")):
        keys.append("self_salt")
    if "diabetes" in conds or cx.med_names(context):
        keys.append("self_sugar_check")
        if _uses_hypo_drug(context):
            keys += ["self_meals", "self_sweet"]
        keys.append("self_feet")
    if any(c in conds for c in ("copd", "breathing")):
        keys.append("self_inhaler")
    if any(c in conds for c in cx.LUNG):
        keys.append("self_smoke")
    if "kidney" in conds:
        keys.append("self_kidney")
    if any(c in conds for c in ("wound", "injury")) or (
            "bone_joint" in conds and int(context["features"].get("num_procedures") or 0) >= 1):
        keys.append("self_wound")
    if any(c in conds for c in ("injury", "bone_joint", "stroke")) or cx.age(context) >= 75:
        keys.append("self_falls")
    if cx.flag(context, "lives_alone"):
        keys.append("self_help")
    keys = list(dict.fromkeys(keys))[: max(0, limit - 2)]
    return keys + ["self_food", "self_rest"]


def appointment_items(context: PatientContext, language: str, types: set[str]) -> list[str]:
    items: list[str] = []
    if "followup_call_series" in types:
        items.append(t(language, "appt_calls"))
    elif "followup_call_48h" in types or cx.tier_rank(context) >= 1:
        items.append(t(language, "appt_call"))
    if "home_visit" in types:
        items.append(t(language, "appt_home_visit"))
    if "pcp_appointment_7d" in types:
        items.append(t(language, "appt_pcp7"))
    else:
        items.append(t(language, "appt_pcp14"))
    spec = cx.specialist_key(context)
    if "specialist_referral" in types and spec:
        items.append(t(language, "appt_spec", clinic=t(language, f"clinic_{spec}")))
    if "medication_review_call" in types:
        items.append(t(language, "appt_pharm"))
    if "diabetes_education" in types:
        items.append(t(language, "appt_educ"))
    items.append(t(language, "appt_confirm"))
    if cx.flag(context, "transport_barrier"):
        items.append(t(language, "appt_transport"))
    return items


def medication_lines(context: PatientContext, language: str) -> list[SummaryMedication]:
    out: list[SummaryMedication] = []
    suffix = {"Up": "up", "Down": "down", "Steady": "steady"}
    for med in context.get("medications") or []:
        status = str(med.get("status") or "Steady")
        name = str(med.get("name"))
        if name == "insulin":
            instruction = t(language, f"insulin_{suffix.get(status, 'steady')}")
        else:
            instruction = t(language, f"med_{suffix.get(status, 'steady')}", drug=name)
        out.append({"name": name, "instruction": instruction,
                    "status": status if status in suffix else "Steady"})  # type: ignore[typeddict-item]
    return out


# --------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------


def rebuild_plain_text(draft: DischargeSummaryDraft) -> str:
    """Printable patient document. Pure formatting, safe to call after a human edit."""
    lines: list[str] = []
    title = str(draft.get("title") or "")
    lines.append(title.upper() if title.isascii() else title)
    lines.append("=" * max(8, min(60, len(title))))
    if draft.get("greeting"):
        lines += ["", str(draft["greeting"])]
    for section in draft.get("sections") or []:
        lines += ["", str(section.get("heading") or ""), "-" * max(4, min(60, len(str(section.get("heading") or ""))))]
        if section.get("body"):
            lines.append(str(section["body"]))
        if section.get("key") == "medications":
            for med in draft.get("medications") or []:
                lines.append(f"- {med['name']}: {med['instruction']}")
        for item in section.get("items") or []:
            lines.append(f"- {item}")
    if draft.get("disclaimer"):
        lines += ["", str(draft["disclaimer"])]
    return "\n".join(lines).strip() + "\n"


def patient_text(draft: DischargeSummaryDraft) -> str:
    """All patient-facing text of a draft (for safety checks)."""
    parts = [str(draft.get("title") or ""), str(draft.get("greeting") or "")]
    for section in draft.get("sections") or []:
        parts += [str(section.get("heading") or ""), str(section.get("body") or "")]
        parts += [str(item) for item in section.get("items") or []]
    parts += [str(med.get("instruction") or "") for med in draft.get("medications") or []]
    return "\n".join(part for part in parts if part)


def _sentences_for_readability(draft: DischargeSummaryDraft) -> str:
    """Body sentences and bullet items as separate sentences (bullets have no full stop)."""
    parts: list[str] = []
    for section in draft.get("sections") or []:
        if section.get("body"):
            parts.append(str(section["body"]))
        parts += [str(item).rstrip(".।") + "." for item in section.get("items") or []]
    parts += [str(med.get("instruction") or "") for med in draft.get("medications") or []]
    return "\n".join(parts)


def measure(draft: DischargeSummaryDraft) -> dict[str, Any]:
    return readability(_sentences_for_readability(draft), str(draft.get("language") or "en"))


def clinician_summary(context: PatientContext, language: str, evidence: str = "") -> str:
    patient, enc, f, risk = context["patient"], context["encounter"], context["features"], context["risk"]
    dxs = context.get("diagnoses") or []
    gender = str(patient.get("gender") or "")[:1].upper()
    primary = f"{dxs[0]['description']} ({dxs[0]['code']})" if dxs else "no coded primary diagnosis"
    secondary = join_list([f"{d['description']} ({d['code']})" for d in dxs[1:]])
    regimen = join_list([f"{m['name']} ({m['change_text']})" for m in context.get("medications") or []]) \
        or "no diabetes medicines recorded"
    drivers = join_list([f"{d['label'].lower()} ({d['value']})" for d in cx.increasing_drivers(context)[:3]])
    status = "Inpatient, discharge planned" if cx.is_inpatient(context) else f"Discharged {enc.get('discharge_date') or ''}".strip()
    parts = [
        f"{cx.age(context)}{gender} admitted ({enc.get('admission_type')}, via {str(enc.get('admission_source') or '').lower()}) "
        f"to {enc.get('department')} with {primary}" + (f"; secondary: {secondary}." if secondary else "."),
        f"Length of stay {enc.get('length_of_stay')} days; {f.get('num_procedures')} procedure(s), "
        f"{f.get('num_lab_procedures')} lab tests, {f.get('num_medications')} medications administered.",
        f"HbA1c: {f.get('a1c_result')}; max serum glucose: {f.get('max_glu_serum')}.",
        f"Diabetes regimen at discharge: {regimen}.",
        f"{status}. Disposition: {enc.get('discharge_disposition')}.",
        f"Readmission risk: {cx.tier(context)} ({float(risk.get('probability') or 0) * 100:.0f}%, "
        f"{float(risk.get('percentile') or 0):.0f}th percentile)" + (f"; leading drivers: {drivers}." if drivers else "."),
    ]
    social = [label for name, label in (("lives_alone", "lives alone"), ("no_caregiver", "no caregiver"),
                                        ("transport_barrier", "transport barrier")) if cx.flag(context, name)]
    if social:
        parts.append(f"Social screening: {join_list(social)}.")
    parts.append(f"Patient document language: {language_name(language)}.")
    if evidence:
        parts.append(f"Guidance used for the patient instructions: {evidence}")
    return " ".join(parts)


# --------------------------------------------------------------------------------------
# Offline (phrasebook) writer
# --------------------------------------------------------------------------------------


def _evidence_markers(context: PatientContext, book: CitationBook) -> str:
    queries = ["standards for written discharge instructions plain language teach-back"]
    conds = cx.conditions(context)
    if "heart_failure" in conds:
        queries.append("heart failure daily weight and warning signs")
    elif any(c in conds for c in cx.HEART):
        queries.append("heart discharge warning signs breathlessness chest pain")
    if any(c in conds for c in cx.LUNG):
        queries.append("COPD pneumonia action plan warning signs inhaler")
    if _uses_hypo_drug(context):
        queries.append("recognising and treating low blood sugar insulin")
    elif "diabetes" in conds or cx.med_names(context):
        queries.append("diabetes survival skills before discharge hyperglycemia warning signs")
    if "kidney" in conds:
        queries.append("chronic kidney disease warning signs sick-day guidance")
    if any(c in conds for c in ("injury", "wound", "bone_joint")):
        queries.append("after a fracture or surgery wound warning signs home safety")
    markers: list[str] = []
    for query in queries[:5]:
        hits = [hit for hit in get_kb().search(query, k=1) if hit.score >= RETRIEVAL_FLOOR]
        if hits:
            marker = book.marker(hits[0])
            if marker not in markers:
                markers.append(marker)
    return " ".join(markers)


def draft_offline(context: PatientContext, language: str, reading_level: str, book: CitationBook,
                  interventions: list[dict[str, Any]] | None = None) -> DischargeSummaryDraft:
    """Phrasebook summary. ``clinician_summary`` still holds citation markers: call ``finalize``."""
    language = normalize_language(language)
    simple = reading_level != "standard"
    f = context["features"]
    care = context.get("care_team") or {}
    phone = str(care.get("callback_phone") or "")
    hospital = str(care.get("hospital_name") or "")
    conds = cx.conditions(context)
    days = days_text(language, int(f.get("time_in_hospital") or context["encounter"].get("length_of_stay") or 1))
    types = plan_types(context, interventions)

    # 1. why
    named = [c for c in conds if c != "general"]
    if conds and conds[0] != "general":
        why = [t(language, "why_stay", days=days, condition=t(language, f"cond_{conds[0]}"))]
        others = [t(language, f"cond_{c}") for c in named[1:3]]
    else:
        why = [t(language, "why_stay_general", days=days)]
        others = [t(language, f"cond_{c}") for c in named[:2]]
    if others:
        why.append(t(language, "why_also", conditions=join_and(language, others)))
    why.append(t(language, "why_home" if cx.flag(context, "discharged_home") else "why_next"))

    # 2. what we did
    did = [t(language, "did_tests")]
    procedures = int(f.get("num_procedures") or 0)
    if procedures == 1:
        did.append(t(language, "did_proc_one"))
    elif procedures > 1:
        did.append(t(language, "did_proc_many", n=procedures))
    meds = medication_lines(context, language)
    if any(med["status"] in ("Up", "Down") for med in meds) or f.get("med_change"):
        did.append(t(language, "did_meds_changed"))
    elif meds:
        did.append(t(language, "did_meds_same"))
    if str(f.get("a1c_result")) in (">7", ">8"):
        did.append(t(language, "did_a1c_high"))
    if cx.flag(context, "long_stay"):
        did.append(t(language, "did_long"))

    # 3. medicines
    med_items = [] if meds else [t(language, "med_none")]
    med_items += [t(language, "med_others"), t(language, "med_dont_stop"), t(language, "med_bring")]

    # 4. self care, 5. warning signs
    care_items = [t(language, key) for key in self_care_keys(context, 7 if simple else 10)]
    warn = [t(language, key) for key in warning_keys(context, 5 if simple else 6)]
    if not simple:
        warn.append(t(language, "w_meds"))
    warn += [t(language, "w_worse"), t(language, "w_emergency")]

    # 7. contacts
    contacts = [t(language, "contact_call", hospital=hospital, phone=phone)]
    if care.get("coordinator_name"):
        contacts.append(t(language, "contact_coord", name=care["coordinator_name"]))
    if care.get("clinician_name"):
        contacts.append(t(language, "contact_doctor", name=care["clinician_name"]))
    contacts.append(t(language, "contact_any"))

    bodies: dict[str, tuple[str, list[str]]] = {
        "why_in_hospital": (" ".join(why), []),
        "what_we_did": (" ".join(did), []),
        "medications": (t(language, "med_intro"), med_items),
        "self_care": ("", care_items),
        "warning_signs": (t(language, "warn_intro", phone=phone), warn),
        "appointments": ("", appointment_items(context, language, types)),
        "contacts": ("", contacts),
    }
    sections: list[SummarySection] = [
        {"key": key, "heading": t(language, _HEADINGS[key]), "body": bodies[key][0],  # type: ignore[typeddict-item]
         "items": bodies[key][1]} for key in SECTION_KEYS]

    draft: DischargeSummaryDraft = {
        "language": language,  # type: ignore[typeddict-item]
        "language_name": language_name(language),
        "reading_level": "standard" if not simple else "simple",
        "title": t(language, "title"),
        "greeting": t(language, "greeting", name=context["patient"].get("first_name") or context["patient"].get("name") or ""),
        "sections": sections, "medications": meds, "warning_signs": list(warn),
        "clinician_summary": clinician_summary(context, language, _evidence_markers(context, book)),
        "plain_text": "", "citations": [], "mode": "offline", "model": None,
        "translation_method": "none" if language == "en" else "template_phrasebook",
        "disclaimer": t(language, "disclaimer"), "generated_at": now_iso(),
    }
    return draft


def finalize(draft: DischargeSummaryDraft, book: CitationBook) -> DischargeSummaryDraft:
    """Resolve citation markers, attach citations, render plain text and readability."""
    draft["clinician_summary"] = book.resolve(draft["clinician_summary"])
    draft["citations"] = book.cited(draft["clinician_summary"])
    stats = measure(draft)
    draft["readability"] = stats  # type: ignore[typeddict-unknown-key]
    if stats.get("grade_level") is not None:
        note = (f" Readability of the patient text: Flesch-Kincaid grade {stats['grade_level']}, "
                f"{stats['avg_sentence_words']} words per sentence (target: grade 6 or below).")
    else:
        note = (f" Readability of the patient text: {stats['avg_sentence_words']} words per sentence "
                "(grade formulas apply to English only).")
    if "Readability of the patient text" not in draft["clinician_summary"]:
        draft["clinician_summary"] += note
    draft["plain_text"] = rebuild_plain_text(draft)
    return draft


# --------------------------------------------------------------------------------------
# Live writer
# --------------------------------------------------------------------------------------


def _validate_live(data: Any, context: PatientContext, language: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    sections_in = data.get("sections")
    if not isinstance(sections_in, list):
        raise ValueError("missing sections")
    by_key = {str(s.get("key")): s for s in sections_in if isinstance(s, dict)}
    missing = [key for key in SECTION_KEYS if key not in by_key]
    if missing:
        raise ValueError(f"missing sections: {', '.join(missing)}")
    sections: list[dict[str, Any]] = []
    for key in SECTION_KEYS:
        raw = by_key[key]
        items = [strip_markers(str(item)).strip() for item in (raw.get("items") or []) if str(item).strip()]
        sections.append({"key": key, "heading": str(raw.get("heading") or t(language, _HEADINGS[key])).strip(),
                         "body": strip_markers(str(raw.get("body") or "")).strip(), "items": items})
        if not sections[-1]["body"] and not items:
            raise ValueError(f"section {key} is empty")
    given = {str(m.get("name")).lower(): m for m in (data.get("medications") or []) if isinstance(m, dict)}
    fallback = {m["name"]: m for m in medication_lines(context, language)}
    meds: list[dict[str, Any]] = []
    for med in context.get("medications") or []:
        name = str(med["name"])
        instruction = str((given.get(name.lower()) or {}).get("instruction") or "").strip()
        meds.append({"name": name, "status": med["status"],
                     "instruction": strip_markers(instruction) or fallback[name]["instruction"]})
    result = {"title": str(data.get("title") or t(language, "title")).strip(),
              "greeting": str(data.get("greeting") or "").strip(), "sections": sections, "medications": meds}
    text = "\n".join([result["title"], result["greeting"]]
                     + [f"{s['body']}\n" + "\n".join(s["items"]) for s in sections]
                     + [m["instruction"] for m in meds])
    doses = find_dose_instructions(text)
    if doses:
        raise ValueError(f"contains dose instructions ({', '.join(doses[:3])})")
    if RISK_NUMBER_RE.search(text):
        raise ValueError("contains risk numbers or percentages")
    if not looks_like_language(text, language):
        raise ValueError(f"text is not in the requested language ({language})")
    return result


def write_live(llm: LlmClient, context: PatientContext, language: str, reading_level: str, book: CitationBook,
               base: DischargeSummaryDraft, interventions: list[dict[str, Any]] | None = None
               ) -> tuple[DischargeSummaryDraft, LlmResult]:
    """LLM-written summary built on top of the offline draft's frame. Raises LlmUnavailable."""
    plan_lines = [f"- {item.get('title')} (day {item.get('due_in_days')})" for item in (interventions or [])]
    user = "\n\n".join([
        prompts.language_line(language),
        f"Reading level: {'sixth grade, very short sentences' if reading_level != 'standard' else 'eighth grade, short sentences'}.",
        prompts.patient_block(context, include_plan=interventions is None),
        "<draft>\nPlanned follow-up for this patient:\n" + ("\n".join(plan_lines) or "(use the existing plan in the patient data)") + "\n</draft>",
        prompts.passages_block(book.numbered_hits(), limit=8),
        "Write the going-home plan now.",
    ])
    data, result = llm.complete_json(prompts.DISCHARGE_WRITER, user, effort="medium",
                                     max_tokens=max(8000, llm_tokens() * 2),
                                     validate=lambda value: _validate_live(value, context, language))
    draft: DischargeSummaryDraft = dict(base)  # type: ignore[assignment]
    draft["title"] = data["title"]
    draft["greeting"] = data["greeting"] or base["greeting"]
    draft["sections"] = data["sections"]
    draft["medications"] = data["medications"]
    warning = next(section for section in data["sections"] if section["key"] == "warning_signs")
    draft["warning_signs"] = list(warning["items"])
    draft["mode"] = "live"
    draft["model"] = result.model
    draft["translation_method"] = "none" if language == "en" else "llm"
    draft["generated_at"] = now_iso()
    return draft, result


def llm_tokens() -> int:
    from app.config import settings

    return int(settings.llm_max_tokens)


def compose(context: PatientContext, language: str, reading_level: str, llm: LlmClient | None,
            book: CitationBook, interventions: list[dict[str, Any]] | None = None, *,
            number_first: bool = False) -> tuple[DischargeSummaryDraft, LlmResult | None, str | None]:
    """Draft with unresolved citation markers (safe to call on a worker thread when
    ``number_first`` is false). Returns (draft, llm result or None, error or None)."""
    language = normalize_language(language)
    base = draft_offline(context, language, reading_level, book, interventions)
    if llm is None or not llm.live:
        return base, None, None
    try:
        if number_first:        # stand-alone call: give the evidence ids before the model sees it
            base["clinician_summary"] = book.resolve(base["clinician_summary"])
        draft, result = write_live(llm, context, language, reading_level, book, base, interventions)
        return draft, result, None
    except LlmUnavailable as exc:
        return base, None, str(exc)


def generate(context: PatientContext, language: str = "en", *, reading_level: str = "simple",
             llm: LlmClient | None = None, book: CitationBook | None = None,
             interventions: list[dict[str, Any]] | None = None
             ) -> tuple[DischargeSummaryDraft, LlmResult | None, str | None]:
    """Stand-alone generation. Never raises for LLM failures (falls back to the phrasebook)."""
    book = book or CitationBook()
    draft, result, error = compose(context, language, reading_level, llm, book, interventions, number_first=True)
    return finalize(draft, book), result, error
