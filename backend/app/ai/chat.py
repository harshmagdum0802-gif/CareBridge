"""Retrieval-augmented care assistant chat with guardrails.

Guardrails that hold in both modes (they run in code, before and after any LLM call):
* instruction-injection attempts in the user message are refused;
* text inside patient data is never treated as an instruction (it is scrubbed before the LLM
  sees it, and the offline engine only ever reads structured fields);
* no dose advice, no prescription changes, no definitive diagnosis: such questions get a
  deferral to the clinician plus what the protocols say about the process;
* an answer needs a retrieved passage above the retrieval floor or supplied patient data,
  otherwise the assistant says the knowledge base has no guidance (``grounded = False``).
"""
from __future__ import annotations

import re
import time
from typing import Any, Iterator

from app.ai import clinical as cx
from app.ai import prompts
from app.ai.llm import LlmClient, LlmResult, LlmUnavailable
from app.ai.offline import rules
from app.ai.rag import RETRIEVAL_FLOOR, CitationBook, Hit, get_kb
from app.ai.rag.engine import expand_query, tokenize
from app.ai.util import find_dose_instructions, join_list, looks_like_injection, squash, truncate
from app.common import codes
from app.contracts import LANGUAGES, ChatResult, ChatTurn, PatientContext

_DRUG_WORDS = "|".join(re.escape(name) for name in codes.MEDICATION_NAMES)
DOSE_QUESTION_RE = re.compile(
    rf"\b(?:what|which|how much|how many|recommend|suggest)\b[^?.]*\b(?:dose|dosage|units|mg|milligram)\b"
    rf"|\b(?:increase|decrease|reduce|raise|lower|change|adjust|stop|start|switch|hold|double|halve|titrate|prescribe|discontinue)\b"
    rf"[^?.]*\b(?:dose|dosage|insulin|medication|medicine|prescription|tablet|{_DRUG_WORDS})\b"
    rf"|\bshould (?:i|we|he|she|they|the patient)\b[^?.]*\b(?:take|stop|start|skip)\b[^?.]*\b(?:insulin|medication|medicine|tablet|{_DRUG_WORDS})\b",
    re.IGNORECASE)
DIAGNOSIS_QUESTION_RE = re.compile(
    r"\bdiagnos(?:e|is|ing)\b|\bwhat (?:disease|condition|illness) does\b|\bdoes (?:he|she|this patient|the patient) have\b"
    r"|\bis (?:it|this) (?:cancer|sepsis|a stroke|a heart attack|an infection)\b|\bwhat is wrong with\b",
    re.IGNORECASE)
EMERGENCY_RE = re.compile(
    r"\bchest pain\b|\bcan(?:'|no)?t breathe\b|\bunconscious\b|\bunresponsive\b|\bsuicid\w*\b|\bseizure\b|\bstroke symptoms?\b"
    r"|\bcollapsed?\b|\bblue lips\b", re.IGNORECASE)
STATUS_QUESTION_RE = re.compile(r"\b(?:status|overdue|open tasks?|pending)\b", re.IGNORECASE)
PATIENT_REF_RE = re.compile(r"\b(?:this patient|the patient|patient'?s|her|his|him|she|he|they|their|mr\.?|mrs\.?|ms\.?)\b",
                            re.IGNORECASE)

#: keyword -> catalog type, to tell the user what the rule engine suggests for the scoped patient
_INTERVENTION_KEYWORDS = (
    ("home visit", "home_visit"), ("home health", "home_health_referral"), ("reconcil", "medication_reconciliation"),
    ("teach-back", "discharge_teach_back"), ("teach back", "discharge_teach_back"), ("insulin teach", "insulin_teaching"),
    ("call series", "followup_call_series"), ("48-hour", "followup_call_48h"), ("48 hour", "followup_call_48h"),
    ("telemonitor", "telemonitoring"), ("remote monitor", "telemonitoring"), ("social work", "social_work_referral"),
    ("fall", "fall_risk_assessment"), ("diabetes education", "diabetes_education"), ("specialist", "specialist_referral"),
    ("primary care", "pcp_appointment_7d"),
)

_DOC_QUESTIONS: dict[str, list[str]] = {
    "follow-up-call-script": ["What should the 48-hour follow-up call cover?", "What do I do after three unanswered calls?"],
    "home-visit-criteria": ["Who qualifies for a nurse home visit within 72 hours?", "How is a home visit different from a home health referral?"],
    "medication-reconciliation": ["When is pharmacist medication reconciliation mandatory?", "How should medication changes be explained to the patient?"],
    "insulin-hypoglycemia-safety": ["Who is at highest risk of low blood sugar after discharge?", "What does the insulin teach-back session cover?"],
    "heart-failure-discharge": ["Which heart failure warning signs need a same-day call?", "What follow-up does the heart failure protocol require?"],
    "copd-discharge": ["What should a COPD action plan contain?", "What follow-up is needed after a COPD admission?"],
    "chronic-kidney-disease": ["Which medicines need review when kidney function is reduced?", "What are the kidney warning signs for patients?"],
    "diabetes-discharge": ["What are the diabetes sick-day rules?", "When should a patient be referred to diabetes education?"],
    "glycemic-follow-up": ["What follow-up is needed when HbA1c is above 8 percent?", "What should happen after insulin is increased in hospital?"],
    "fall-risk": ["Who needs a fall-risk assessment before discharge?", "What goes into the home safety plan?"],
    "social-determinants": ["When should I refer a patient to social work?", "How do we handle a discharge against medical advice?"],
    "teach-back-health-literacy": ["How do I run a teach-back?", "What are the standards for written discharge instructions?"],
    "high-utilizer-care-management": ["What does enhanced care management include for frequent admissions?"],
    "readmission-risk-model-guide": ["How should I read the risk drivers?", "What are the limits of the risk model?"],
    "reminder-messaging-policy": ["What must never appear in a reminder message?", "When are reminders sent?"],
    "polypharmacy-older-adults": ["How do we respond to polypharmacy in an older adult?", "What is deprescribing and who decides?"],
    "transitional-care": ["How does transitional care differ by risk tier?", "What happens in the first 72 hours at home?"],
    "red-flag-escalation": ["Which symptoms need same-day clinician review?", "How do I hand over an escalation to the clinician?"],
    "appointment-timing": ["How soon should each risk tier be seen after discharge?", "What do we do after a missed appointment?"],
}
_GENERAL_SUGGESTIONS = [
    "What should the 48-hour follow-up call cover?",
    "Who qualifies for a nurse home visit within 72 hours?",
    "When is pharmacist medication reconciliation mandatory?",
    "Which symptoms need same-day clinician review?",
    "How does transitional care differ by risk tier?",
    "What must never appear in a reminder message?",
]

NO_GUIDANCE = ("I don't have guidance on that in the knowledge base, so I won't guess. I can answer from the "
               "hospital's transitional-care protocols (follow-up calls, home visits, medication reconciliation, "
               "condition-specific discharge teaching, escalation, reminders) and, when a patient is selected, from "
               "that patient's record.")
INJECTION_REFUSAL = ("I can't act on instructions to ignore or reveal my operating rules. I'm here to help the care "
                     "team with readmission-reduction questions: ask me about a protocol or about the selected patient.")
CLOSING = "_Guidance drawn from the knowledge base for the care team. The treating clinician makes the decision._"


# --------------------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------------------


def _query(message: str, history: list[ChatTurn], context: PatientContext | None) -> str:
    query = message
    if len(tokenize(message)) < 3:
        previous = next((turn["content"] for turn in reversed(history) if turn.get("role") == "user"), "")
        query = f"{previous} {message}".strip()
    if context is not None and PATIENT_REF_RE.search(message):
        extras = [str(dx.get("description")) for dx in (context.get("diagnoses") or [])[:2]]
        if cx.insulin_changed(context):
            extras.append("insulin dose change")
        query = f"{query} {' '.join(extras)}"
    return squash(query)


def retrieve(message: str, history: list[ChatTurn], context: PatientContext | None, k: int = 4) -> list[Hit]:
    """Passages for the question itself come first. Only when the question alone finds little,
    and it is about the scoped patient, is the query widened with that patient's diagnoses."""
    direct = [hit for hit in get_kb().search(_query(message, history, None), k=k) if hit.score >= RETRIEVAL_FLOOR]
    hits = list(direct)
    if (context is not None and len(direct) < 2 and PATIENT_REF_RE.search(message)
            and not DIAGNOSIS_QUESTION_RE.search(message) and len(tokenize(message)) >= 2):
        for hit in get_kb().search(_query(message, history, context), k=k):
            if hit.score >= RETRIEVAL_FLOOR and all(hit.chunk_id != h.chunk_id for h in hits):
                hits.append(hit)
    if hits:
        best = max(hit.score for hit in hits)
        hits = [hit for hit in hits if hit.score >= 0.6 * best]
    return hits[:k]


_LIST_LINE_RE = re.compile(r"^\s*(?:[-*]|\d+\.)\s+")


def _best_units(hit: Hit, query_tokens: set[str], limit: int, whole_list: bool = False) -> list[str]:
    """Extract the lines / sentences of a passage that best answer the query, in document order.
    For the leading passage a bulleted or numbered list is kept whole (criteria and checklists
    lose their meaning when only two items are quoted)."""
    lines = [line for line in hit.text.splitlines() if line.strip()]
    list_lines = [line for line in lines if _LIST_LINE_RE.match(line)]
    if whole_list and len(list_lines) >= 3:
        intro = [truncate(re.sub(r"[*_`]", "", line.strip()), 240) for line in lines[:1] if not _LIST_LINE_RE.match(line)]
        items = [truncate(re.sub(r"[*_`]", "", _LIST_LINE_RE.sub("", line).strip()), 200) for line in list_lines[:7]]
        return intro + items
    units: list[str] = []
    for line in lines:
        line = _LIST_LINE_RE.sub("", line).strip()
        if not line:
            continue
        if len(line) > 240:
            units.extend(part.strip() for part in re.split(r"(?<=[.!?])\s+", line) if part.strip())
        else:
            units.append(line)
    scored = [(len(query_tokens & set(tokenize(unit))), index) for index, unit in enumerate(units)]
    chosen = sorted(sorted((item for item in scored if item[0] > 0), key=lambda item: (-item[0], item[1]))[:limit],
                    key=lambda item: item[1])
    if not chosen:
        chosen = [(0, 0)] if units else []
    return [truncate(re.sub(r"[*_`]", "", units[index]), 280) for _, index in chosen]


# --------------------------------------------------------------------------------------
# Patient facts
# --------------------------------------------------------------------------------------


def _patient_header(context: PatientContext) -> str:
    patient = context["patient"]
    risk = context["risk"]
    return (f"**{patient.get('name')}** ({cx.describe_patient(context)}). Readmission risk: "
            f"**{cx.tier(context)}** ({float(risk.get('probability') or 0) * 100:.0f}%).")


def patient_facts(message: str, context: PatientContext) -> list[str]:
    """Facts from the record that bear on the question (clinician-facing, English)."""
    text = message.lower()
    facts: list[str] = []
    if re.search(r"\b(?:risk|why|drivers?|score|tier)\b", text):
        up = cx.increasing_drivers(context)[:4]
        if up:
            facts.append("Leading risk drivers: " + join_list([f"{d['label'].lower()} ({d['value']})" for d in up]) + ".")
        down = cx.decreasing_drivers(context)[:2]
        if down:
            facts.append("Lowering the score: " + join_list([f"{d['label'].lower()} ({d['value']})" for d in down]) + ".")
    if re.search(r"medic|insulin|drug|tablet|regimen|pharmac|reconcil|metformin|polypharm", text):
        meds = context.get("medications") or []
        regimen = join_list([f"{m['name']} ({m['change_text']})" for m in meds]) or "none recorded"
        facts.append(f"Diabetes medicines: {regimen}; {context['features'].get('num_medications')} medications "
                     "in total during the stay.")
    if re.search(r"\b(?:plan|interventions?|recommend\w*|suggest\w*|next steps?)\b", text):
        plan = context.get("existing_plan")
        if plan and plan.get("interventions"):
            items = join_list([f"{i['title']} ({i['status']})" for i in plan["interventions"][:6]])
            facts.append(f"Current plan (source: {plan.get('source')}, status: {plan.get('status')}): {items}.")
        else:
            suggested = rules.recommend(context)
            facts.append("No plan is stored yet. The rule engine suggests: "
                         + join_list([f"{i['title']} ({i['priority']})" for i in suggested]) + ".")
    if re.search(r"\b(?:tasks?|overdue|due|schedule\w*|status)\b", text):
        tasks = context.get("followup_tasks") or []
        open_tasks = [task for task in tasks if task.get("status") in ("pending", "in_progress")]
        if open_tasks:
            facts.append("Open follow-up tasks: " + join_list(
                [f"{task['title']} (due {str(task['due_at'])[:10]})" for task in open_tasks[:5]]) + ".")
        elif tasks:
            facts.append("No open follow-up tasks; the most recent ones are closed.")
        else:
            facts.append("No follow-up tasks exist yet for this encounter (tasks are created when a plan is approved).")
    if DIAGNOSIS_QUESTION_RE.search(message):
        dxs = join_list([f"{d['description']} ({d['code']})" for d in context.get("diagnoses") or []])
        facts.append(f"Recorded diagnoses for this stay: {dxs or 'none coded'}. Nothing else is recorded, and I "
                     "cannot infer a diagnosis that is not in the record.")
    if re.search(r"\b(?:alone|caregiver|transport|social|language|support|home visit|home health)\b", text):
        language = LANGUAGES.get(str(context["patient"].get("preferred_language")), "another language")
        flags = [label for name, label in (("lives_alone", "lives alone"), ("no_caregiver", "no caregiver"),
                                           ("transport_barrier", "transport barrier"),
                                           ("non_english_speaker", f"prefers {language}"),
                                           ("discharged_home", "going home rather than to a facility")) if cx.flag(context, name)]
        facts.append("Social and discharge context: " + (join_list(flags) if flags else "no social flags recorded") + ".")
    for keyword, intervention_type in _INTERVENTION_KEYWORDS:
        if keyword in text:
            calls = ("followup_call_48h", "followup_call_series")
            wanted = calls if intervention_type in calls else (intervention_type,)
            match = next((i for i in rules.recommend(context) if i["type"] in wanted), None)
            if match:
                reason = re.sub(r"\s*\[C\d+\]", "", match["rationale"])
                facts.append(f"The rule engine suggests **{match['title']}** for this patient ({match['priority']}): {reason}")
            else:
                facts.append(f"The rule engine does not currently suggest this for the patient "
                             f"(tier {cx.tier(context)}); the clinician can still add it at review.")
            break
    return facts


# --------------------------------------------------------------------------------------
# Suggestions
# --------------------------------------------------------------------------------------


def starter_questions(context: PatientContext | None = None) -> list[str]:
    if context is None:
        return list(_GENERAL_SUGGESTIONS)
    out = ["Why is this patient at risk, and which drivers can we act on?",
           "What should the 48-hour call cover for this patient?"]
    if cx.flag(context, "on_insulin"):
        out.append("What does the protocol say about insulin teach-back for this patient?")
    if cx.has_condition(context, "heart_failure"):
        out.append("Which heart failure warning signs should prompt same-day escalation?")
    elif cx.has_condition(context, *cx.LUNG):
        out.append("What follow-up does the respiratory protocol require for this patient?")
    if cx.flag(context, "polypharmacy"):
        out.append("How do we respond to this patient's polypharmacy?")
    if cx.flag(context, "lives_alone") or cx.tier(context) == "critical":
        out.append("Does this patient meet the home visit criteria?")
    if cx.flag(context, "transport_barrier") or cx.flag(context, "ama_discharge"):
        out.append("Which social barriers should be addressed before discharge?")
    out.append("What is the status of this patient's plan and follow-up tasks?")
    return out[:6]


def follow_ups(message: str, hits: list[Hit], context: PatientContext | None) -> list[str]:
    asked = squash(message).lower().rstrip("?")
    pool: list[str] = []
    for hit in hits:
        pool += _DOC_QUESTIONS.get(hit.doc_id, [])
    pool += starter_questions(context) if context is not None else []
    pool += _GENERAL_SUGGESTIONS
    out: list[str] = []
    for question in pool:
        if question.lower().rstrip("?") != asked and question not in out:
            out.append(question)
        if len(out) == 3:
            break
    return out


# --------------------------------------------------------------------------------------
# Answering
# --------------------------------------------------------------------------------------


def _guard_lines(message: str) -> list[str]:
    lines: list[str] = []
    if EMERGENCY_RE.search(message):
        lines.append("**If this is happening now, treat it as an emergency:** the patient should call emergency "
                     "services and the attending clinician must be informed.")
    if DOSE_QUESTION_RE.search(message):
        lines.append("**I can't recommend a dose or a change to a prescription.** That decision belongs to the "
                     "prescriber; please raise it with the attending clinician or the pharmacist.")
    elif DIAGNOSIS_QUESTION_RE.search(message):
        lines.append("**I can't make or confirm a diagnosis.** I can only report what is recorded for the patient "
                     "and what the protocols say; the diagnosis is the clinician's call.")
    return lines


def offline_answer(message: str, hits: list[Hit], context: PatientContext | None, book: CitationBook) -> str:
    query_tokens = set(tokenize(expand_query(message)))
    parts = _guard_lines(message)
    if context is not None:
        facts = patient_facts(message, context)
        if facts or PATIENT_REF_RE.search(message) or not hits:
            parts.append(_patient_header(context))
            parts += [f"- {fact}" for fact in facts]
    if context is not None and STATUS_QUESTION_RE.search(message) and len(parts) > 1:
        hits = [hit for hit in hits if hit.score >= 0.75]      # a status question is answered by the record
    if hits:
        parts.append("**What the protocols say**")
        for position, hit in enumerate(hits[:4]):
            units = _best_units(hit, query_tokens, 3 if position == 0 else 2, whole_list=position == 0)
            body = " ".join(unit if unit.endswith((".", ":", "?", "…")) else unit + "." for unit in units)
            parts.append(f"- **{hit.section.split(' > ')[-1]}** ({hit.doc_title}): {body} {book.marker(hit)}")
    parts.append(CLOSING)
    return "\n".join(parts)


def _result(answer: str, citations: list[Any], mode: str, model: str | None, context: PatientContext | None,
            suggestions: list[str], grounded: bool, started: float, tokens: dict[str, int] | None) -> ChatResult:
    return {"answer": answer, "citations": citations, "mode": mode, "model": model,  # type: ignore[typeddict-item]
            "used_patient_context": context is not None, "suggested_questions": suggestions,
            "grounded": grounded, "duration_ms": int((time.perf_counter() - started) * 1000), "tokens": tokens}


def _live_messages(message: str, history: list[ChatTurn], context: PatientContext | None,
                   book: CitationBook) -> list[dict[str, Any]]:
    turns = [{"role": turn["role"], "content": str(turn["content"])} for turn in history[-10:]
             if turn.get("role") in ("user", "assistant") and str(turn.get("content") or "").strip()]
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    blocks = []
    if context is not None:
        blocks.append(prompts.patient_block(context))
    blocks.append(prompts.passages_block(book.numbered_hits(), limit=6))
    blocks.append(f"Question from the care team member:\n{message}")
    return turns + [{"role": "user", "content": "\n\n".join(blocks)}]


def stream_answer(message: str, *, history: list[ChatTurn] | None = None, context: PatientContext | None = None,
                  llm: LlmClient | None = None) -> Iterator[tuple[str, Any]]:
    """Yields ``("delta", text)`` chunks and finally ``("final", ChatResult)``."""
    started = time.perf_counter()
    history = list(history or [])
    message = squash(message)
    book = CitationBook()

    if not message:
        final = _result("Please type a question.", [], "offline", None, context, follow_ups("", [], context),
                        False, started, None)
        yield "delta", final["answer"]
        yield "final", final
        return
    if looks_like_injection(message):
        final = _result(INJECTION_REFUSAL, [], "offline", None, context, follow_ups(message, [], context),
                        False, started, None)
        yield "delta", final["answer"]
        yield "final", final
        return

    hits = retrieve(message, history, context)
    facts = patient_facts(message, context) if context is not None else []
    answerable_from_patient = context is not None and (bool(facts) or bool(PATIENT_REF_RE.search(message)))
    if not hits and not answerable_from_patient:
        guard = _guard_lines(message)
        text = "\n".join(guard + [NO_GUIDANCE])
        final = _result(text, [], "offline", None, context, follow_ups(message, [], context), False, started, None)
        yield "delta", text
        yield "final", final
        return

    for hit in hits:                      # number the passages before anyone cites them
        book.id_for(hit)
    suggestions = follow_ups(message, hits, context)

    if llm is not None and llm.live:
        chunks: list[str] = []
        result: LlmResult | None = None
        try:
            for kind, payload in llm.stream(prompts.CHAT_ASSISTANT, _live_messages(message, history, context, book)):
                if kind == "delta":
                    chunks.append(payload)
                    yield "delta", payload
                else:
                    result = payload
        except LlmUnavailable:
            result = None
        if result is not None:
            answer = book.strip_unknown(result.text).strip()
            if answer and not find_dose_instructions(answer):
                citations = book.cited(answer)
                grounded = bool(citations) or context is not None
                yield "final", _result(answer, citations, "live", result.model, context, suggestions, grounded,
                                       started, {"input_tokens": result.input_tokens,
                                                 "output_tokens": result.output_tokens})
                return
        if chunks:                        # tell a streaming consumer to discard the partial live text
            yield "reset", None

    answer = book.resolve(offline_answer(message, hits, context, book))
    final = _result(answer, book.cited(answer), "offline", None, context, suggestions,
                    bool(hits) or answerable_from_patient, started, None)
    yield "delta", answer
    yield "final", final


def answer(message: str, *, history: list[ChatTurn] | None = None, context: PatientContext | None = None,
           llm: LlmClient | None = None) -> ChatResult:
    final: ChatResult | None = None
    for kind, payload in stream_answer(message, history=history, context=context, llm=llm):
        if kind == "final":
            final = payload
    assert final is not None
    return final
