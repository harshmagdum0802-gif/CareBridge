"""Knowledge base, chunking, hybrid retrieval and the index cache."""
from __future__ import annotations

import shutil
import time

import pytest

from app.ai import service
from app.ai.rag import METHOD, RETRIEVAL_FLOOR, CitationBook, KnowledgeBase, get_kb
from app.ai.rag.engine import MAX_CHUNK_WORDS, chunk_document, expand_query, parse_front_matter, tokenize
from app.config import settings

REQUIRED_DOCS = {
    "transitional-care", "medication-reconciliation", "diabetes-discharge", "insulin-hypoglycemia-safety",
    "heart-failure-discharge", "copd-discharge", "chronic-kidney-disease", "fall-risk", "social-determinants",
    "follow-up-call-script", "home-visit-criteria", "teach-back-health-literacy", "high-utilizer-care-management",
    "readmission-risk-model-guide", "reminder-messaging-policy", "polypharmacy-older-adults",
}
CATEGORIES = {"transitions", "medication", "condition", "safety", "social", "communication", "operations"}


def test_knowledge_base_documents_are_complete_and_marked_synthetic():
    docs = service.kb_documents()
    ids = {doc["doc_id"] for doc in docs}
    assert REQUIRED_DOCS <= ids
    assert len(docs) >= 16
    for doc in docs:
        assert doc["category"] in CATEGORIES, doc["doc_id"]
        assert doc["word_count"] >= 400, f"{doc['doc_id']} is too short"
        assert doc["chunk_count"] >= 4
        assert doc["tags"], doc["doc_id"]
        assert "synthetic" in doc["source"].lower() and "not an official guideline" in doc["source"].lower()
        assert doc["updated_at"] and doc["summary"]


def test_stats_and_document_detail():
    stats = service.kb_stats()
    assert stats["documents"] == len(service.kb_documents())
    assert stats["chunks"] > 80 and stats["vocabulary"] > 800
    assert stats["method"] == METHOD
    detail = service.kb_document("home-visit-criteria")
    assert detail["content"].startswith("# Home Visit Criteria")
    assert "---" not in detail["content"][:5]                       # front matter stripped
    assert [chunk["chunk_id"] for chunk in detail["chunks"]] == [f"home-visit-criteria#{i}" for i in
                                                                 range(1, len(detail["chunks"]) + 1)]
    assert any(chunk["section"] == "Who should receive a home visit" for chunk in detail["chunks"])
    with pytest.raises(KeyError):
        service.kb_document("does-not-exist")
    assert {doc["category"] for doc in service.kb_documents("medication")} == {"medication"}


def test_chunks_respect_size_and_keep_heading_path():
    for doc in get_kb().documents():
        ids = [chunk.chunk_id for chunk in doc.chunks]
        assert len(ids) == len(set(ids))
        for chunk in doc.chunks:
            assert len(chunk.text.split()) <= MAX_CHUNK_WORDS + 40, chunk.chunk_id
            assert chunk.section and chunk.doc_title == doc.title
    body = "# Title\n## A\n" + ("word " * 500) + "\n\n" + ("more " * 60) + "\n### Sub\n" + ("text " * 80)
    chunks = chunk_document("demo", "Title", "operations", body)
    assert len(chunks) >= 3
    assert chunks[-1].section == "A > Sub"
    assert all(len(chunk.text.split()) <= MAX_CHUNK_WORDS + 40 for chunk in chunks)


def test_front_matter_parser():
    meta, body = parse_front_matter("---\ntitle: T\ntags: [a b, c]\nupdated: 2026-10-01\n---\n# T\ntext")
    assert meta == {"title": "T", "tags": ["a b", "c"], "updated": "2026-10-01"}
    assert body.startswith("# T")


def test_tokenizer_normalises_variants_and_expands_queries():
    assert tokenize("Hypoglycaemia and HbA1c readmissions") == ["hypoglycemia", "a1c", "readmission"]
    assert tokenize("the of and") == []
    assert "hypoglycemia" in expand_query("low blood sugar after discharge")


@pytest.mark.parametrize("query, expected_doc", [
    ("when is pharmacist medication reconciliation mandatory", "medication-reconciliation"),
    ("who should receive a nurse home visit within 72 hours", "home-visit-criteria"),
    ("daily weight gain heart failure warning signs", "heart-failure-discharge"),
    ("metformin reduced kidney function eGFR", "chronic-kidney-disease"),
    ("what must an SMS reminder never contain", "reminder-messaging-policy"),
    ("how to recognise and treat low blood sugar", "insulin-hypoglycemia-safety"),
    ("patient lives alone with no caregiver and cannot get to appointments", "social-determinants"),
    ("inhaler technique before discharge", "copd-discharge"),
    ("which symptoms need same-day clinician review", "red-flag-escalation"),
    ("how do I do teach-back", "teach-back-health-literacy"),
])
def test_search_finds_the_right_document(query, expected_doc):
    response = service.kb_search(query, k=3)
    assert response["results"], query
    assert response["results"][0]["doc_id"] == expected_doc, [r["chunk_id"] for r in response["results"]]
    assert response["results"][0]["score"] >= RETRIEVAL_FLOOR


def test_search_response_shape_and_scores():
    response = service.kb_search("follow-up call within 48 hours", k=5)
    assert response["method"] == METHOD and response["total_chunks"] == service.kb_stats()["chunks"]
    assert isinstance(response["duration_ms"], int)
    scores = [result["score"] for result in response["results"]]
    assert scores == sorted(scores, reverse=True)
    for result in response["results"]:
        assert set(result) == {"chunk_id", "doc_id", "doc_title", "category", "section", "text", "snippet", "score",
                               "bm25_score", "tfidf_score", "matched_terms"}
        assert 0.0 <= result["score"] <= 1.0
        assert len(result["snippet"]) <= 320 and result["snippet"]
        assert result["bm25_score"] > 0 or result["tfidf_score"] > 0
        assert isinstance(result["matched_terms"], list)
    assert len(service.kb_search("insulin", k=50)["results"]) <= 20          # k is capped


def test_empty_stopword_and_off_topic_queries():
    assert service.kb_search("")["results"] == []
    assert service.kb_search("the and of a")["results"] == []
    for query in ("how do I bake sourdough bread", "football world cup winner", "stock market investment advice"):
        results = service.kb_search(query)["results"]
        assert all(result["score"] < RETRIEVAL_FLOOR for result in results), query


def test_category_filter():
    results = service.kb_search("insulin low blood sugar", k=5, category="medication")["results"]
    assert results and {result["category"] for result in results} == {"medication"}


def test_search_is_fast_once_warm():
    service.kb_search("warm up")
    started = time.perf_counter()
    for query in ("heart failure follow-up", "home visit criteria", "medication reconciliation insulin"):
        get_kb()._search_cache.clear()
        service.kb_search(query)
    assert (time.perf_counter() - started) < 0.5


def test_index_is_cached_and_rebuilt_when_documents_change(tmp_path):
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    for name in ("home-visit-criteria.md", "fall-risk.md"):
        shutil.copy(settings.knowledge_base_dir / name, kb_dir / name)
    cache = tmp_path / "cache" / "index.joblib"

    first = KnowledgeBase(kb_dir, cache_path=cache)
    assert first.stats()["documents"] == 2
    assert cache.is_file() and first.loaded_from_cache is False

    second = KnowledgeBase(kb_dir, cache_path=cache)
    assert second.stats() == first.stats()
    assert second.loaded_from_cache is True
    assert not any("zebrafish" in hit.matched_terms for hit in second.search("zebrafish quarantine protocol"))

    (kb_dir / "new-doc.md").write_text(
        "---\ntitle: Zebrafish Quarantine\ncategory: operations\ntags: [zebrafish]\nsource: synthetic test\n"
        "updated: 2026-11-01\n---\n# Zebrafish Quarantine\n## Protocol\n" + "Zebrafish quarantine protocol lasts two weeks. " * 12,
        encoding="utf-8")
    third = KnowledgeBase(kb_dir, cache_path=cache)
    assert third.loaded_from_cache is False                                   # fingerprint changed
    assert third.stats()["documents"] == 3
    assert third.search("zebrafish quarantine protocol")[0].doc_id == "new-doc"

    # a live instance notices the change too (after its staleness interval)
    second._last_check = 0.0
    assert second.stats()["documents"] == 3


def test_citation_book_numbers_by_first_appearance_and_is_stable():
    hits = get_kb().search("home visit criteria", k=3)
    book = CitationBook()
    text = f"B {book.marker(hits[1])} then A {book.marker(hits[0])} and again {book.marker(hits[1])}."
    resolved = book.resolve(text)
    assert resolved == "B [C1] then A [C2] and again [C1]."
    cited = book.cited(resolved)
    assert [c["id"] for c in cited] == ["C1", "C2"]
    assert cited[0]["chunk_id"] == hits[1].chunk_id and cited[0]["snippet"] == hits[1].snippet
    assert set(cited[0]) == {"id", "doc_id", "doc_title", "section", "chunk_id", "snippet", "score"}
    assert book.strip_unknown("ok [C1] bad [C9]") == "ok [C1] bad "
    assert book.resolve("unknown [[nope#1]] marker").strip() == "unknown marker"
