
"""Role-aware RAG retriever over verified MyVote rules and documentation."""

from __future__ import annotations

import logging
import re
import threading
from typing import List

from langchain_core.documents import Document
from langchain_core.vectorstores import InMemoryVectorStore
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config import get_settings
from app.rag.knowledge_docs import VERIFIED_MYVOTE_DOCS

logger = logging.getLogger(__name__)


class VotingKnowledgeRetriever:
    """Indexes verified MyVote docs with Gemini embeddings and keyword fallback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=550,
            chunk_overlap=60,
        )
        self._chunks: List[Document] = self._splitter.split_documents(
            VERIFIED_MYVOTE_DOCS
        )
        self._vector_store: InMemoryVectorStore | None = None
        self._indexed_api_key: str = ""

    def _get_allowed_chunks(self, user_role: str) -> List[Document]:
        if user_role == "admin":
            return self._chunks

        return [
            doc
            for doc in self._chunks
            if doc.metadata.get("role_scope", "all") != "admin"
        ]

    def _ensure_vector_store(self) -> InMemoryVectorStore | None:
        cfg = get_settings()

        if not cfg.is_llm_configured:
            return None

        with self._lock:
            if (
                self._vector_store is not None
                and self._indexed_api_key == cfg.gemini_api_key
            ):
                return self._vector_store

            try:
                embeddings = GoogleGenerativeAIEmbeddings(
                    model=cfg.gemini_embedding_model,
                    google_api_key=cfg.gemini_api_key,
                )

                store = InMemoryVectorStore.from_documents(
                    self._chunks,
                    embeddings,
                )

                self._vector_store = store
                self._indexed_api_key = cfg.gemini_api_key

                return store

            except Exception as exc:
                logger.warning(
                    "Gemini RAG vector indexing unavailable, "
                    "using lexical fallback: %s",
                    exc,
                )
                return None

    def _lexical_retrieve(
        self,
        query: str,
        user_role: str,
        k: int = 3,
    ) -> List[Document]:
        tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
        candidates = self._get_allowed_chunks(user_role)

        scored: List[tuple[int, Document]] = []

        for doc in candidates:
            content_tokens = set(
                re.findall(r"[a-z0-9]+", doc.page_content.lower())
            )
            topic_tokens = set(
                re.findall(
                    r"[a-z0-9]+",
                    str(doc.metadata.get("topic", "")).lower(),
                )
            )

            overlap = (
                len(tokens & content_tokens)
                + 2 * len(tokens & topic_tokens)
            )
            scored.append((overlap, doc))

        scored.sort(key=lambda item: item[0], reverse=True)

        top = [
            doc
            for score, doc in scored[:k]
            if score > 0
        ]

        if not top:
            return candidates[: min(2, len(candidates))]

        return top

    def retrieve(
        self,
        query: str,
        user_role: str = "voter",
        k: int = 3,
    ) -> List[Document]:
        """Retrieve up to k verified documentation chunks allowed for user_role."""

        store = self._ensure_vector_store()

        if store is not None:
            try:
                docs = store.similarity_search(query, k=k + 3)

                filtered = [
                    doc
                    for doc in docs
                    if (
                        user_role == "admin"
                        or doc.metadata.get("role_scope", "all") != "admin"
                    )
                ]

                if filtered:
                    return filtered[:k]

            except Exception as exc:
                logger.warning(
                    "Vector similarity search failed, "
                    "using lexical fallback: %s",
                    exc,
                )

        return self._lexical_retrieve(
            query=query,
            user_role=user_role,
            k=k,
        )


knowledge_retriever = VotingKnowledgeRetriever()
