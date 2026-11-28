"""Local retrieval-augmented generation: markdown knowledge base -> heading-aware chunks ->
BM25 + TF-IDF hybrid index with reciprocal rank fusion. No external embedding service."""
from app.ai.rag.citations import CitationBook
from app.ai.rag.engine import METHOD, RETRIEVAL_FLOOR, Hit, KnowledgeBase, get_kb

__all__ = ["CitationBook", "Hit", "KnowledgeBase", "METHOD", "RETRIEVAL_FLOOR", "get_kb"]
