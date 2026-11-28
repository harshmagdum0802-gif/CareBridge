"""Knowledge-base loading, heading-aware chunking and hybrid retrieval.

Pipeline
--------
1. Every ``knowledge_base/*.md`` file is parsed (YAML-style front matter + markdown body).
2. The body is split at ``##`` / ``###`` headings. Sections longer than ``MAX_CHUNK_WORDS`` are
   split at paragraph / list boundaries; very short sections are merged into their neighbour.
   The heading path is kept as the chunk's ``section`` so citations can name it.
3. Two sparse indexes are built with scikit-learn: a BM25-weighted term matrix and a
   TF-IDF (1-2 gram, sub-linear tf) matrix for cosine similarity.
4. A query is normalised and expanded (clinical synonyms), scored by both indexes, and the two
   rankings are fused with reciprocal rank fusion (RRF). The reported ``score`` (0..1) is the
   fused rank scaled by an absolute match-quality term, so that it can be compared with
   ``RETRIEVAL_FLOOR`` ("is there anything relevant at all?").
5. The built index is cached on disk and rebuilt automatically when any document changes.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer

from app.ai.util import split_sentences, squash, truncate
from app.config import settings

log = logging.getLogger(__name__)

METHOD = "hybrid (BM25 + TF-IDF cosine, reciprocal rank fusion)"
INDEX_VERSION = 10
MIN_CHUNK_WORDS = 45
TARGET_CHUNK_WORDS = 170
MAX_CHUNK_WORDS = 220
BM25_K1 = 1.5
BM25_B = 0.75
RRF_K = 60
_INTRO_SECTIONS = frozenset({"Overview", "Purpose", "Purpose and scope"})
#: Below this hybrid score a passage is not considered evidence (chat refuses, no citation).
RETRIEVAL_FLOOR = 0.25
CACHE_PATH = Path(__file__).resolve().parents[1] / ".cache" / "kb_index.joblib"
_STALE_CHECK_SECONDS = 3.0

# --------------------------------------------------------------------------------------
# Tokenisation
# --------------------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset("""
a about above after again all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has
have having he her here hers him his how i if in into is it its itself just me more most my no
nor not of off on once only or other our ours out over own same she should so some such than
that the their theirs them then there these they this those through to too under until up very
was we were what when where which while who whom why will with would you your yours yourself
may must shall might one two per via etc eg ie using use used please tell say says said
patient patients
""".split())

#: Spelling variants, inflections and lay synonyms mapped to one index term.
_CANON = {
    "hypoglycaemia": "hypoglycemia", "hypoglycaemic": "hypoglycemia", "hypoglycemic": "hypoglycemia",
    "hypo": "hypoglycemia", "hyperglycaemia": "hyperglycemia", "glycaemic": "glycemic",
    "hba1c": "a1c", "haemoglobin": "hemoglobin", "utiliser": "utilizer", "utilisation": "utilization",
    "medicine": "medication", "medicines": "medication", "med": "medication", "drug": "medication",
    "tablet": "medication", "prescription": "prescription", "readmitted": "readmission",
    "readmit": "readmission", "rehospitalization": "readmission", "rehospitalisation": "readmission",
    "admitted": "admission", "admit": "admission", "hospitalization": "admission",
    "hospitalisation": "admission", "discharged": "discharge", "discharging": "discharge",
    "monitoring": "monitor", "monitored": "monitor", "calling": "call", "called": "call",
    "phoned": "phone", "telephone": "phone", "visiting": "visit", "visited": "visit",
    "falling": "fall", "fallen": "fall", "fell": "fall", "teaching": "teach", "taught": "teach",
    "renal": "kidney", "nephrology": "kidney", "cardiac": "heart", "cardiology": "heart",
    "pulmonary": "lung", "pulmonology": "lung", "respiratory": "lung", "breathing": "breath",
    "breathless": "breath", "breathlessness": "breath", "dyspnea": "breath", "dyspnoea": "breath",
    "elderly": "older", "geriatric": "older", "frail": "frailty", "carer": "caregiver",
    "transportation": "transport", "followup": "follow", "appointments": "appointment",
    "reconcile": "reconciliation", "reconciled": "reconciliation", "sugar": "glucose",
    "escalate": "escalation", "escalated": "escalation", "educator": "education",
    "educate": "education", "weighing": "weight", "weigh": "weight", "swollen": "swelling",
    "deprescribe": "deprescribing", "dosing": "dose", "dosage": "dose", "inhalers": "inhaler",
    "reminders": "reminder", "messages": "message", "messaging": "message", "texts": "sms",
    "text": "sms", "polypharmacy": "polypharmacy", "copd": "copd", "ckd": "kidney",
    "chf": "heart", "hf": "heart", "dm": "diabetes", "diabetic": "diabetes", "t2dm": "diabetes",
    "ed": "emergency", "er": "emergency", "pcp": "primary", "gp": "primary", "ama": "against",
    "sdoh": "social", "lives": "live", "living": "live", "alone": "alone",
}


def _stem(token: str) -> str:
    if token in _CANON:
        return _CANON[token]
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif token.endswith("sses"):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    return _CANON.get(token, token)


def tokenize(text: str) -> list[str]:
    """Lower-case, split on non-alphanumerics, drop stop words, normalise variants."""
    out: list[str] = []
    for raw in _TOKEN_RE.findall((text or "").lower()):
        if raw in STOPWORDS or (len(raw) == 1 and not raw.isdigit()):
            continue
        token = _stem(raw)
        if token and token not in STOPWORDS:
            out.append(token)
    return out


#: Phrase-level query expansion: when the phrase occurs in a query, the extra terms are appended.
QUERY_EXPANSIONS: tuple[tuple[str, str], ...] = (
    ("low blood sugar", "hypoglycemia insulin sulfonylurea"),
    ("high blood sugar", "hyperglycemia a1c glycemic control"),
    ("blood sugar", "glucose monitoring"),
    ("a1c", "hba1c glycemic control diabetes education"),
    ("water tablet", "diuretic heart failure fluid"),
    ("heart failure", "daily weight fluid salt breathlessness"),
    ("copd", "inhaler technique breathlessness sputum"),
    ("pneumonia", "respiratory fever antibiotic"),
    ("kidney", "chronic kidney disease eGFR renal dosing"),
    ("lives alone", "caregiver home visit social"),
    ("live alone", "caregiver home visit social"),
    ("no caregiver", "lives alone social work home visit"),
    ("transport", "transportation barrier appointment social work"),
    ("too many medic", "polypharmacy reconciliation"),
    ("many medic", "polypharmacy reconciliation deprescribing"),
    ("pill", "medication adherence organiser"),
    ("48 hour", "follow-up call within 48 hours"),
    ("48-hour", "follow-up call within 48 hours"),
    ("phone call", "follow-up call script"),
    ("call cover", "call structure identity symptoms medicines appointments teach-back condition-specific questions"),
    ("ask on the call", "call structure symptoms medicines appointments condition-specific questions"),
    ("call script", "call structure identity symptoms medicines appointments teach-back"),
    ("no answer", "failed attempts voicemail missed"),
    ("frequent", "prior admissions high utilizer call series"),
    ("readmi", "readmission transitional care follow-up"),
    ("against medical advice", "left AMA social work early call"),
    ("teach back", "teach-back method health literacy explain demonstrate"),
    ("teach-back", "teach-back method health literacy explain demonstrate"),
    ("high risk", "reading the risk drivers modifiable fixed drivers risk tiers"),
    ("at risk", "reading the risk drivers modifiable fixed drivers risk tiers"),
    ("reading level", "plain language sixth grade teach-back"),
    ("interpreter", "preferred language health literacy"),
    ("emergency", "red flag escalation emergency services"),
    ("escalat", "red flag same-day clinician review"),
    ("warning sign", "red flags call us emergency"),
    ("fall", "fall risk home safety mobility"),
    ("fracture", "fall risk orthopedic wound mobility"),
    ("wound", "surgical wound infection redness fever"),
    ("insulin", "hypoglycemia teach-back injection glucose monitoring"),
    ("sulfonylurea", "hypoglycemia older adults"),
    ("metformin", "kidney function eGFR renal dosing"),
    ("sms", "reminder message privacy"),
    ("whatsapp", "reminder message privacy"),
    ("reminder", "message privacy appointment"),
    ("risk score", "risk model probability drivers tiers"),
    ("driver", "risk model modifiable fixed drivers"),
    ("override", "clinician review risk flag tier"),
    ("home visit", "nurse home visit criteria 72 hours"),
    ("home health", "home health referral skilled nursing"),
    ("appointment", "timely follow-up primary care within 7 days"),
    ("specialist", "specialist follow-up within 14 days"),
    ("sick day", "sick-day rules illness fluids"),
    ("deprescrib", "polypharmacy medication review older adults"),
)


def expand_query(query: str) -> str:
    lowered = (query or "").lower()
    extras = [extra for phrase, extra in QUERY_EXPANSIONS if phrase in lowered]
    return f"{query} {' '.join(extras)}" if extras else query


# --------------------------------------------------------------------------------------
# Documents and chunks
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    doc_title: str
    category: str
    section: str
    text: str


@dataclass
class Document:
    doc_id: str
    title: str
    category: str
    tags: list[str]
    source: str
    updated: str
    body: str
    summary: str
    word_count: int
    chunks: list[Chunk] = field(default_factory=list)


@dataclass(frozen=True)
class Hit:
    """One retrieved passage (maps one-to-one to contracts.KbSearchResult)."""

    chunk_id: str
    doc_id: str
    doc_title: str
    category: str
    section: str
    text: str
    snippet: str
    score: float
    bm25_score: float
    tfidf_score: float
    matched_terms: tuple[str, ...]

    def as_result(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id, "doc_id": self.doc_id, "doc_title": self.doc_title,
            "category": self.category, "section": self.section, "text": self.text,
            "snippet": self.snippet, "score": self.score, "bm25_score": self.bm25_score,
            "tfidf_score": self.tfidf_score, "matched_terms": list(self.matched_terms),
        }


_FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*?)\s*$")


def parse_front_matter(raw: str) -> tuple[dict[str, Any], str]:
    """Minimal YAML subset: ``key: value`` lines and ``[a, b]`` inline lists."""
    match = _FRONT_MATTER_RE.match(raw)
    if not match:
        return {}, raw
    meta: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key.strip()] = [item.strip().strip("'\"") for item in value[1:-1].split(",") if item.strip()]
        else:
            meta[key.strip()] = value.strip("'\"")
    return meta, raw[match.end():]


def _word_count(text: str) -> int:
    return len(text.split())


def _split_long(text: str) -> list[str]:
    """Split an over-long section at paragraph / list-item boundaries into ~TARGET-sized pieces."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    units: list[str] = []
    for block in blocks:
        if _word_count(block) > MAX_CHUNK_WORDS:
            lines = [line for line in block.splitlines() if line.strip()]
            pieces_of_block = lines if len(lines) > 1 else split_sentences(block)
            for piece in pieces_of_block:
                tokens = piece.split()
                if len(tokens) > MAX_CHUNK_WORDS:      # no usable boundary: fall back to word windows
                    units.extend(" ".join(tokens[start:start + TARGET_CHUNK_WORDS])
                                 for start in range(0, len(tokens), TARGET_CHUNK_WORDS))
                else:
                    units.append(piece)
        else:
            units.append(block)
    pieces: list[str] = []
    current: list[str] = []
    count = 0
    for unit in units:
        unit_words = _word_count(unit)
        if current and count + unit_words > TARGET_CHUNK_WORDS:
            pieces.append("\n".join(current))
            current, count = [], 0
        current.append(unit)
        count += unit_words
    if current:
        if pieces and count < MIN_CHUNK_WORDS:
            pieces[-1] = pieces[-1] + "\n" + "\n".join(current)
        else:
            pieces.append("\n".join(current))
    return pieces


def chunk_document(doc_id: str, title: str, category: str, body: str) -> list[Chunk]:
    """Heading-aware chunking. ``section`` is the heading path below the document title."""
    sections: list[tuple[str, list[str]]] = []
    path: dict[int, str] = {}
    current_lines: list[str] = []
    current_section = "Overview"

    def flush() -> None:
        text = "\n".join(current_lines).strip()
        if text:
            sections.append((current_section, [text]))

    for line in body.splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            flush()
            current_lines = []
            level = len(heading.group(1))
            if level == 1:
                path = {}
                current_section = "Overview"
                continue
            path = {lvl: name for lvl, name in path.items() if lvl < level}
            path[level] = heading.group(2).strip()
            current_section = " > ".join(path[lvl] for lvl in sorted(path))
        else:
            current_lines.append(line)
    flush()

    pieces: list[tuple[str, str]] = []
    for section, texts in sections:
        text = texts[0]
        if _word_count(text) > MAX_CHUNK_WORDS:
            pieces.extend((section, part) for part in _split_long(text))
        else:
            pieces.append((section, text))

    # Merge fragments that are too short to stand alone into the previous piece.
    merged: list[tuple[str, str]] = []
    for section, text in pieces:
        if merged and _word_count(text) < MIN_CHUNK_WORDS and \
                _word_count(merged[-1][1]) + _word_count(text) <= MAX_CHUNK_WORDS:
            prev_section, prev_text = merged[-1]
            label = section.split(" > ")[-1]
            merged[-1] = (prev_section, f"{prev_text}\n{label}: {text}")
        else:
            merged.append((section, text))

    return [
        Chunk(chunk_id=f"{doc_id}#{index}", doc_id=doc_id, doc_title=title, category=category,
              section=section, text=text.strip())
        for index, (section, text) in enumerate(merged, start=1)
    ]


def _plain(text: str) -> str:
    """Markdown -> readable single-line text (for snippets)."""
    text = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_`#]", "", text)
    return squash(text)


def load_document(path: Path) -> Document:
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_front_matter(raw)
    doc_id = path.stem
    title = str(meta.get("title") or doc_id.replace("-", " ").title())
    category = str(meta.get("category") or "operations")
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [tag.strip() for tag in tags.split(",") if tag.strip()]
    body = body.strip()
    chunks = chunk_document(doc_id, title, category, body)
    first = next((chunk.text for chunk in chunks), "")
    summary = truncate(" ".join(split_sentences(_plain(first))[:2]), 260)
    return Document(
        doc_id=doc_id, title=title, category=category, tags=list(tags),
        source=str(meta.get("source") or "Synthetic demo reference material"),
        updated=str(meta.get("updated") or ""), body=body, summary=summary,
        word_count=_word_count(body), chunks=chunks,
    )


# --------------------------------------------------------------------------------------
# Index
# --------------------------------------------------------------------------------------


@dataclass
class _Index:
    fingerprint: str
    documents: dict[str, Document]
    chunks: list[Chunk]
    bm25_vocab: dict[str, int]
    bm25_matrix: Any            # csc matrix (chunks x terms), BM25 weights
    bm25_idf: np.ndarray
    tfidf_vectorizer: TfidfVectorizer | None
    tfidf_matrix: Any           # csr matrix (chunks x features), L2-normalised rows
    chunk_tokens: list[frozenset[str]]
    title_tokens: list[frozenset[str]]      # tokens of the parent document's title, per chunk
    vocabulary_size: int
    built_at: float


def _fingerprint(paths: list[Path]) -> str:
    digest = hashlib.sha256(f"v{INDEX_VERSION}".encode())
    for path in paths:
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _signature(paths: list[Path]) -> tuple[tuple[str, int, int], ...]:
    out = []
    for path in paths:
        try:
            stat = path.stat()
            out.append((path.name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            continue
    return tuple(out)


def _index_text(doc: Document, chunk: Chunk) -> str:
    # Title and section are repeated so heading matches weigh more than body matches.
    return f"{doc.title}. {chunk.section}. {chunk.section}. {' '.join(doc.tags)}. {chunk.text}"


def _build_index(documents: list[Document], fingerprint: str) -> _Index:
    chunks = [chunk for doc in documents for chunk in doc.chunks]
    by_id = {doc.doc_id: doc for doc in documents}
    if not chunks:
        return _Index(fingerprint, by_id, [], {}, sparse.csc_matrix((0, 0)), np.zeros(0), None,
                      sparse.csr_matrix((0, 0)), [], [], 0, time.time())
    texts = [_index_text(by_id[chunk.doc_id], chunk) for chunk in chunks]

    counter = CountVectorizer(tokenizer=tokenize, lowercase=False, token_pattern=None)
    tf = counter.fit_transform(texts).astype(np.float64).tocsr()
    n_docs = tf.shape[0]
    doc_len = np.asarray(tf.sum(axis=1)).ravel()
    avg_len = float(doc_len.mean()) or 1.0
    df = np.asarray((tf > 0).sum(axis=0)).ravel()
    idf = np.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
    coo = tf.tocoo()
    norm = BM25_K1 * (1.0 - BM25_B + BM25_B * doc_len[coo.row] / avg_len)
    weights = idf[coo.col] * coo.data * (BM25_K1 + 1.0) / (coo.data + norm)
    bm25 = sparse.csc_matrix((weights, (coo.row, coo.col)), shape=tf.shape)

    tfidf = TfidfVectorizer(tokenizer=tokenize, lowercase=False, token_pattern=None,
                            ngram_range=(1, 2), sublinear_tf=True, norm="l2")
    tfidf_matrix = tfidf.fit_transform(texts).tocsr()

    return _Index(
        fingerprint=fingerprint, documents=by_id, chunks=chunks,
        bm25_vocab={term: int(col) for term, col in counter.vocabulary_.items()},
        bm25_matrix=bm25, bm25_idf=idf, tfidf_vectorizer=tfidf, tfidf_matrix=tfidf_matrix,
        chunk_tokens=[frozenset(tokenize(text)) for text in texts],
        title_tokens=[frozenset(tokenize(chunk.doc_title)) for chunk in chunks],
        vocabulary_size=len(counter.vocabulary_), built_at=time.time(),
    )


class KnowledgeBase:
    """Thread-safe, lazily built, disk-cached hybrid index over ``knowledge_base/*.md``."""

    def __init__(self, directory: Path | None = None, cache_path: Path | None = CACHE_PATH) -> None:
        self.directory = Path(directory) if directory else settings.knowledge_base_dir
        self.cache_path = cache_path
        self._lock = threading.RLock()
        self._index: _Index | None = None
        self._signature: tuple[tuple[str, int, int], ...] = ()
        self._last_check = 0.0
        self.loaded_from_cache = False
        self._search_cache: dict[tuple[str, int, str | None, bool], list[Hit]] = {}

    # ---- loading -----------------------------------------------------------------------
    def _paths(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted(path for path in self.directory.glob("*.md") if path.is_file())

    def _ensure(self) -> _Index:
        index = self._index
        now = time.monotonic()
        if index is not None and now - self._last_check < _STALE_CHECK_SECONDS:
            return index
        with self._lock:
            paths = self._paths()
            signature = _signature(paths)
            self._last_check = time.monotonic()
            if self._index is not None and signature == self._signature:
                return self._index
            self._index = self._load(paths)
            self._signature = signature
            self._search_cache = {}
            return self._index

    def _load(self, paths: list[Path]) -> _Index:
        fingerprint = _fingerprint(paths)
        cached = self._read_cache(fingerprint)
        if cached is not None:
            self.loaded_from_cache = True
            return cached
        self.loaded_from_cache = False
        documents = []
        for path in paths:
            try:
                documents.append(load_document(path))
            except Exception as exc:  # a broken document must not take the whole index down
                log.warning("Knowledge-base document %s skipped: %s", path.name, exc)
        index = _build_index(documents, fingerprint)
        self._write_cache(index)
        return index

    def _read_cache(self, fingerprint: str) -> _Index | None:
        if not self.cache_path or not self.cache_path.is_file():
            return None
        try:
            cached = joblib.load(self.cache_path)
        except Exception as exc:
            log.info("Knowledge-base cache unreadable, rebuilding: %s", exc)
            return None
        if isinstance(cached, _Index) and cached.fingerprint == fingerprint:
            return cached
        return None

    def _write_cache(self, index: _Index) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(f".tmp{threading.get_ident()}")
            joblib.dump(index, tmp, compress=3)
            tmp.replace(self.cache_path)
        except Exception as exc:
            log.info("Knowledge-base cache not written: %s", exc)

    def reload(self) -> None:
        with self._lock:
            self._index = None
            self._signature = ()
            self._last_check = 0.0
        self._ensure()

    # ---- catalogue ---------------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        index = self._ensure()
        return {"documents": len(index.documents), "chunks": len(index.chunks),
                "vocabulary": index.vocabulary_size, "method": METHOD}

    def documents(self, category: str | None = None) -> list[Document]:
        index = self._ensure()
        docs = sorted(index.documents.values(), key=lambda doc: doc.title.lower())
        if category:
            docs = [doc for doc in docs if doc.category.lower() == category.lower()]
        return docs

    def document(self, doc_id: str) -> Document:
        index = self._ensure()
        if doc_id not in index.documents:
            raise KeyError(doc_id)
        return index.documents[doc_id]

    def chunk(self, chunk_id: str) -> Chunk | None:
        index = self._ensure()
        return next((chunk for chunk in index.chunks if chunk.chunk_id == chunk_id), None)

    # ---- search ------------------------------------------------------------------------
    def search(self, query: str, k: int = 5, category: str | None = None,
               expand: bool = True) -> list[Hit]:
        """Hybrid search. Returns at most ``k`` hits, best first. Empty or stop-word-only
        queries return ``[]``."""
        index = self._ensure()
        query = squash(query)
        k = max(1, min(int(k), 50))
        key = (query.lower(), k, category.lower() if category else None, expand)
        cached = self._search_cache.get(key)
        if cached is not None:
            return list(cached)
        hits = self._search(index, query, k, category, expand)
        if len(self._search_cache) > 2000:
            self._search_cache = {}
        self._search_cache[key] = hits
        return list(hits)

    def _search(self, index: _Index, query: str, k: int, category: str | None,
                expand: bool) -> list[Hit]:
        base_tokens = tokenize(query)
        if not base_tokens or not index.chunks:
            return []
        full_query = expand_query(query) if expand else query
        tokens = tokenize(full_query)
        base_set = set(base_tokens)
        n_chunks = len(index.chunks)

        # --- BM25 -----------------------------------------------------------------------
        bm25 = np.zeros(n_chunks)
        max_idf = float(index.bm25_idf.max()) if index.bm25_idf.size else 1.0
        ideal = 0.0
        for token in dict.fromkeys(tokens):
            weight = 1.0 if token in base_set else 0.4     # expansion terms count less
            col = index.bm25_vocab.get(token)
            if col is None:
                if token in base_set:
                    ideal += max_idf * (BM25_K1 + 1.0)      # unknown words lower the coverage
                continue
            bm25 += weight * np.asarray(index.bm25_matrix[:, col].todense()).ravel()
            ideal += weight * float(index.bm25_idf[col]) * (BM25_K1 + 1.0)
        coverage = bm25 / ideal if ideal > 0 else bm25
        # Share of the user's own terms the knowledge base knows at all. Out-of-vocabulary words
        # do not appear in the TF-IDF query vector, so the cosine term is scaled by this share.
        known_share = sum(1 for token in base_set if token in index.bm25_vocab) / len(base_set)

        # --- TF-IDF cosine ----------------------------------------------------------------
        assert index.tfidf_vectorizer is not None
        qvec = index.tfidf_vectorizer.transform([full_query])
        cosine = np.asarray((index.tfidf_matrix @ qvec.T).todense()).ravel()

        mask = np.ones(n_chunks, dtype=bool)
        if category:
            mask = np.array([chunk.category.lower() == category.lower() for chunk in index.chunks])
        candidates = np.flatnonzero(mask & ((bm25 > 0) | (cosine > 0)))
        if candidates.size == 0:
            return []

        # --- reciprocal rank fusion -------------------------------------------------------
        def ranks(values: np.ndarray) -> dict[int, int]:
            order = candidates[np.argsort(-values[candidates], kind="stable")]
            return {int(idx): rank for rank, idx in enumerate(order, start=1) if values[idx] > 0}

        bm25_rank, cos_rank = ranks(bm25), ranks(cosine)
        best_rrf = 2.0 / (RRF_K + 1)
        scored: list[tuple[float, float, int]] = []
        for idx in candidates:
            idx = int(idx)
            rrf = 0.0
            if idx in bm25_rank:
                rrf += 1.0 / (RRF_K + bm25_rank[idx])
            if idx in cos_rank:
                rrf += 1.0 / (RRF_K + cos_rank[idx])
            quality = (0.55 * min(1.0, float(coverage[idx]) / 0.45)
                       + 0.45 * known_share * min(1.0, float(cosine[idx]) / 0.30))
            score = quality * (0.55 + 0.45 * rrf / best_rrf)
            if index.chunks[idx].section in _INTRO_SECTIONS:
                score *= 0.9          # introductions are less actionable than the sections below them
            # A document whose title is about the question outranks one that mentions it in passing.
            score *= 1.0 + 0.12 * len(base_set & index.title_tokens[idx]) / len(base_set)
            scored.append((score, rrf, idx))
        scored.sort(key=lambda item: (-item[0], -item[1], item[2]))

        hits: list[Hit] = []
        for score, _rrf, idx in scored[:k]:
            chunk = index.chunks[idx]
            matched = sorted(base_set & index.chunk_tokens[idx])
            hits.append(Hit(
                chunk_id=chunk.chunk_id, doc_id=chunk.doc_id, doc_title=chunk.doc_title,
                category=chunk.category, section=chunk.section, text=chunk.text,
                snippet=make_snippet(chunk.text, set(tokens)),
                score=round(float(min(1.0, score)), 4), bm25_score=round(float(bm25[idx]), 4),
                tfidf_score=round(float(cosine[idx]), 4), matched_terms=tuple(matched),
            ))
        return hits

    def multi_search(self, queries: list[str], k: int = 4, limit: int = 12) -> list[Hit]:
        """Run several queries and return the de-duplicated union. Results are interleaved
        (best hit of every query first, then the second-best hits, ...) so that the top of the
        list covers every information need instead of one dominant topic."""
        per_query = [self.search(query, k=k) for query in queries]
        best: dict[str, Hit] = {}
        order: list[str] = []
        for depth in range(k):
            for hits in per_query:
                if depth >= len(hits):
                    continue
                hit = hits[depth]
                if hit.chunk_id not in best:
                    order.append(hit.chunk_id)
                    best[hit.chunk_id] = hit
                elif hit.score > best[hit.chunk_id].score:
                    best[hit.chunk_id] = hit
        return [best[chunk_id] for chunk_id in order][:limit]


def make_snippet(text: str, query_tokens: set[str], limit: int = 320) -> str:
    """<= ``limit`` characters centred on the sentence that best matches the query."""
    units = [unit for unit in (_plain(part) for part in re.split(r"\n+|(?<=[.!?])\s+", text)) if unit]
    if not units:
        return ""
    overlaps = [len(query_tokens & set(tokenize(unit))) for unit in units]
    best = max(range(len(units)), key=lambda i: (overlaps[i], -i))
    snippet = units[best]
    left, right = best - 1, best + 1
    while len(snippet) < limit * 0.7 and (left >= 0 or right < len(units)):
        if right < len(units) and len(snippet) + len(units[right]) + 1 <= limit:
            snippet = f"{snippet} {units[right]}"
            right += 1
        elif left >= 0 and len(snippet) + len(units[left]) + 1 <= limit:
            snippet = f"{units[left]} {snippet}"
            left -= 1
        else:
            break
    return truncate(snippet, limit)


_KB: KnowledgeBase | None = None
_KB_LOCK = threading.Lock()


def get_kb() -> KnowledgeBase:
    """Process-wide knowledge base (lazy)."""
    global _KB
    if _KB is None:
        with _KB_LOCK:
            if _KB is None:
                _KB = KnowledgeBase()
    return _KB
