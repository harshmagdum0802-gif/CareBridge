"""Plain-language discharge summaries and reminder drafts in all seven languages (offline)."""
from __future__ import annotations

import re
import string

import pytest

from app.ai import reminders, service
from app.ai.i18n import PHRASES, looks_like_language, script_share
from app.ai.util import RISK_NUMBER_RE, find_dose_instructions, readability
from app.contracts import LANGUAGES

SECTION_KEYS = ["why_in_hospital", "what_we_did", "medications", "self_care", "warning_signs", "appointments", "contacts"]
DRAFT_KEYS = {"language", "language_name", "reading_level", "title", "greeting", "sections", "medications",
              "warning_signs", "clinician_summary", "plain_text", "citations", "mode", "model", "translation_method",
              "disclaimer", "generated_at"}


def test_phrasebooks_have_identical_keys_and_placeholders():
    reference = PHRASES["en"]
    formatter = string.Formatter()
    for language, table in PHRASES.items():
        assert set(table) == set(reference), f"{language}: {set(table) ^ set(reference)}"
        for key, template in table.items():
            fields = {name for _, name, _, _ in formatter.parse(template) if name}
            expected = {name for _, name, _, _ in formatter.parse(reference[key]) if name}
            assert fields == expected, f"{language}.{key}: {fields} != {expected}"
            assert template.strip(), f"{language}.{key} is empty"
    assert set(PHRASES) == set(LANGUAGES)


def test_non_english_phrasebooks_are_really_translated():
    for language in ("hi", "mr", "ta", "te", "bn"):
        table = PHRASES[language]
        prose = " ".join(value for key, value in table.items())
        assert script_share(prose, language) > 0.9, language
    spanish = PHRASES["es"]
    same = [key for key, value in spanish.items() if value == PHRASES["en"][key]]
    assert same == []


@pytest.mark.parametrize("language", list(LANGUAGES))
def test_discharge_summary_in_every_language(critical, language):
    draft = service.generate_discharge_summary(critical, language)
    assert DRAFT_KEYS <= set(draft)
    assert draft["language"] == language and draft["language_name"] == LANGUAGES[language]
    assert draft["mode"] == "offline" and draft["model"] is None
    assert draft["translation_method"] == ("none" if language == "en" else "template_phrasebook")
    assert [section["key"] for section in draft["sections"]] == SECTION_KEYS
    for section in draft["sections"]:
        assert section["heading"] and (section["body"] or section["items"])
    assert [(m["name"], m["status"]) for m in draft["medications"]] == [("insulin", "Up"), ("metformin", "Steady")]
    assert all(m["instruction"] for m in draft["medications"])
    warning_section = next(s for s in draft["sections"] if s["key"] == "warning_signs")
    assert draft["warning_signs"] == warning_section["items"] and 5 <= len(draft["warning_signs"]) <= 8

    text = draft["plain_text"]
    assert draft["title"] in text or draft["title"].upper() in text
    assert draft["disclaimer"] and draft["disclaimer"] in text
    assert "insulin" in text and "metformin" in text                 # drug names stay in Latin script
    assert "+91 20 5550 0100" in text and "CareBridge General Hospital" in text
    assert "Asha" in draft["greeting"]
    assert not find_dose_instructions(text)
    assert not RISK_NUMBER_RE.search(text)
    assert "critical" not in text.lower() and "[C" not in text and "[[" not in text
    assert looks_like_language(text, language)
    if language not in ("en", "es"):
        assert script_share(text, language) > 0.6

    # clinician summary is English, cites evidence, and reports readability
    assert draft["clinician_summary"].startswith("74F admitted")
    assert draft["citations"] and all(f"[{c['id']}]" in draft["clinician_summary"] for c in draft["citations"])
    assert "Readability of the patient text" in draft["clinician_summary"]
    assert draft["readability"]["target_met"] is True


def test_english_summary_is_condition_specific_and_readable(critical, low):
    draft = service.generate_discharge_summary(critical, "en")
    text = draft["plain_text"]
    assert "heart failure (your heart is not pumping as well as it should)" in text
    assert "You gain more than 1 kg in a day or 2 kg in a week" in draft["warning_signs"]
    assert any("low sugar" in sign for sign in draft["warning_signs"])
    assert "Call emergency services" in draft["warning_signs"][-1]
    assert "A nurse will visit you at home within 3 days." in text          # from the rule plan (home visit)
    assert "Your insulin dose was raised in hospital" in text
    stats = draft["readability"]
    assert stats["grade_level"] <= 6.9 and stats["avg_sentence_words"] <= 16

    other = service.generate_discharge_summary(low, "en")
    assert "No diabetes medicines are listed for you." in other["plain_text"]
    assert other["medications"] == []
    assert "kg" not in " ".join(other["warning_signs"])                    # no heart-failure signs for this patient


def test_rebuild_plain_text_reflects_human_edits(critical):
    draft = service.generate_discharge_summary(critical, "en")
    draft["sections"][3]["items"].append("Walk to the garden gate and back twice a day.")
    draft["medications"][1]["instruction"] = "Keep taking metformin with your evening meal as written on your prescription."
    text = service.rebuild_plain_text(draft)
    assert "Walk to the garden gate and back twice a day." in text
    assert "- metformin: Keep taking metformin with your evening meal" in text
    assert draft["disclaimer"] in text


def test_readability_helper():
    easy = service.readability("Take your pills. Call us if you feel sick. Rest every day.", "en")
    hard = service.readability("Notwithstanding the aforementioned pharmacological considerations, comprehensive "
                               "interdisciplinary reconciliation necessitates systematic verification procedures "
                               "encompassing multiple institutional documentation repositories.", "en")
    assert easy["grade_level"] < 4 and easy["target_met"] is True
    assert hard["grade_level"] > 12 and hard["target_met"] is False
    hindi = readability("हर दवा पर्ची के अनुसार लें। कोई सवाल हो तो फ़ोन करें।", "hi")
    assert hindi["grade_level"] is None and hindi["sentences"] == 2 and hindi["words"] == 12


@pytest.mark.parametrize("language", list(LANGUAGES))
def test_reminders_follow_the_messaging_policy(critical, language):
    for channel in reminders.CHANNELS:
        for purpose in reminders.PURPOSES:
            draft = service.generate_reminder(critical, channel=channel, purpose=purpose, language=language)
            assert set(draft) == {"channel", "purpose", "language", "subject", "body", "send_offset_days",
                                  "related_task_type", "mode", "model", "generated_at"}
            assert (draft["channel"], draft["purpose"], draft["language"]) == (channel, purpose, language)
            assert draft["mode"] == "offline" and draft["model"] is None
            body = draft["body"]
            assert "Asha" in body and "CareBridge General Hospital" in body and "+91 20 5550 0100" in body
            if channel == "sms":
                assert len(body) <= 320, (language, purpose, len(body))
                assert draft["subject"] is None
            elif channel == "whatsapp":
                assert len(body) <= 700
            else:
                assert draft["subject"] and "CareBridge General Hospital" in draft["subject"]
            assert reminders.violations(body, draft["subject"], critical, channel) == []
            assert not re.search(r"heart failure|diabet|kidney|insulin|metformin|critical|risk", body, re.IGNORECASE)
            assert looks_like_language(body, language)


def test_reminder_uses_the_task_date_and_offset(copd):
    task = {"id": 1, "type": "followup_call_48h", "title": "Follow-up phone call", "due_at": "2026-11-27T09:00:00Z",
            "status": "pending", "outcome": None}
    draft = service.generate_reminder(copd, channel="sms", purpose="followup_call_notice", language="hi", task=task)
    assert "27 Nov 2026" in draft["body"]
    assert draft["related_task_type"] == "followup_call_48h"
    assert draft["send_offset_days"] == 1                               # the day before the call (discharged 25 Nov)
    assert service.generate_reminder(copd, channel="sms", purpose="missed_followup")["send_offset_days"] is None
    with pytest.raises(ValueError):
        service.generate_reminder(copd, channel="fax", purpose="missed_followup")  # type: ignore[arg-type]


def test_policy_checker_catches_violations(critical):
    bad = "Hello Asha, your heart failure check at CareBridge General Hospital is due. Take 20 units of insulin. Call +91 20 5550 0100."
    problems = reminders.violations(bad, None, critical, "sms")
    assert "contains a diagnosis or risk term" in problems and "contains a dose" in problems
    assert "contains a medicine name" in problems
    assert "callback phone missing" in reminders.violations("Hello Asha from CareBridge General Hospital", None, critical, "sms")
