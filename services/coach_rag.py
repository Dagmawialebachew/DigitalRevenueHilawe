"""
Coach Hilawe Hybrid Vector + Lexical RAG Engine.
Uses LangChain-style Document / Retriever / Pipeline abstractions backed by
Gemini embeddings (`gemini-embedding-001`) + cosine similarity (NumPy-accelerated
when available, pure-Python math fallback) + lexical tag scoring.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

import aiohttp

try:
    import numpy as np  # type: ignore
except Exception:
    np = None  # type: ignore

from config import settings

logger = logging.getLogger("COACH_RAG")

KB_PATH = Path(__file__).resolve().parent / "coach_rag_kb.json"
EMB_PATH = Path(__file__).resolve().parent / "coach_rag_embeddings.json"
EMBED_MODEL = "gemini-embedding-001"


@dataclass(frozen=True)
class CoachDocument:
    """LangChain-compatible Document structure for RAG retrieval."""
    id: str
    page_content: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def scope(self) -> str:
        return str(self.metadata.get("scope", "shared"))

    @property
    def title(self) -> str:
        return str(self.metadata.get("title", self.id))

    @property
    def tags(self) -> List[str]:
        return list(self.metadata.get("tags") or [])


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower().strip())


def _l2_normalize_list(vec: Sequence[float]) -> List[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        return [0.0 for _ in vec]
    return [float(v) / norm for v in vec]


class CoachHybridRetriever:
    """Hybrid dense vector + lexical retriever with strict scope isolation."""

    def __init__(self, kb_path: Path = KB_PATH, emb_path: Path = EMB_PATH) -> None:
        self.kb_path = kb_path
        self.emb_path = emb_path
        self.documents: List[CoachDocument] = []
        self._vectors: List[List[float]] = []
        self._np_matrix: Any = None
        self._dim: int = 0
        self._load()

    def _load(self) -> None:
        if not self.kb_path.exists():
            logger.warning("RAG KB file missing at %s", self.kb_path)
            return

        raw = json.loads(self.kb_path.read_text(encoding="utf-8"))
        self.documents = [
            CoachDocument(
                id=str(item["id"]),
                page_content=str(item["content"]),
                metadata={
                    "scope": str(item.get("scope", "shared")),
                    "title": str(item.get("title", item["id"])),
                    "tags": list(item.get("tags") or []),
                },
            )
            for item in raw
        ]

        if self.emb_path.exists():
            try:
                payload = json.loads(self.emb_path.read_text(encoding="utf-8"))
                emb_ids = [str(x) for x in payload.get("ids", [])]
                vecs = payload.get("embeddings", [])
                if emb_ids == [d.id for d in self.documents] and len(vecs) == len(self.documents) and vecs:
                    self._vectors = [_l2_normalize_list(v) for v in vecs]
                    self._dim = len(self._vectors[0])
                    if np is not None:
                        self._np_matrix = np.asarray(self._vectors, dtype=np.float32)
                else:
                    logger.warning("RAG embeddings out of sync with KB; falling back to lexical scoring.")
            except Exception as exc:
                logger.warning("Failed to load RAG embeddings from %s: %s", self.emb_path, exc)

    def _lexical_scores(self, query: str) -> List[float]:
        q = _normalize_text(query)
        q_tokens = {tok for tok in re.findall(r"[\w\u1200-\u137F]{2,}", q)}
        scores: List[float] = [0.0] * len(self.documents)
        if not q:
            return scores

        for i, doc in enumerate(self.documents):
            hit_score = 0.0
            for tag in doc.tags:
                t = tag.lower().strip()
                if t and t in q:
                    hit_score += 2.0 if len(t) >= 4 else 1.2
            doc_text = _normalize_text(doc.title + " " + doc.page_content)
            for tok in q_tokens:
                if tok in doc_text:
                    hit_score += 0.45
            scores[i] = hit_score

        max_val = max(scores) if scores else 0.0
        if max_val > 0.0:
            scores = [s / max_val for s in scores]
        return scores

    def _cosine_scores(self, query_vec: Sequence[float]) -> List[float]:
        if not self._vectors:
            return [0.0] * len(self.documents)
        if np is not None and self._np_matrix is not None:
            qv = np.asarray(query_vec, dtype=np.float32)
            sims = np.clip(self._np_matrix @ qv, 0.0, 1.0)
            return [float(x) for x in sims.tolist()]
        out: List[float] = []
        for dv in self._vectors:
            dot = sum(a * b for a, b in zip(dv, query_vec))
            out.append(max(0.0, min(1.0, dot)))
        return out

    async def _embed_query(self, query: str) -> Optional[List[float]]:
        api_key = settings.GEMINI_API_KEY
        if not api_key or not self._vectors:
            return None

        import time
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{EMBED_MODEL}:embedContent?key={api_key}"
        payload = {
            "model": f"models/{EMBED_MODEL}",
            "content": {"parts": [{"text": query}]},
        }
        timeout = aiohttp.ClientTimeout(total=2.5)
        t0 = time.monotonic()
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, json=payload, headers={"Content-Type": "application/json"}) as resp:
                    elapsed_ms = int((time.monotonic() - t0) * 1000)
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    vec = data["embedding"]["values"]
                    if len(vec) != self._dim:
                        return None
                    try:
                        from services.ai_usage import schedule_ai_usage_log
                        schedule_ai_usage_log(
                            feature="rag_embed",
                            model=EMBED_MODEL,
                            fallback_text=query,
                            latency_ms=elapsed_ms,
                            status="ok",
                        )
                    except Exception:
                        pass
                    return _l2_normalize_list(vec)
        except (asyncio.TimeoutError, aiohttp.ClientError, KeyError, ValueError):
            return None
        except Exception as exc:
            logger.debug("RAG embedding fallback triggered: %s", exc)
            return None

    async def aget_relevant_documents(
        self,
        query: str,
        *,
        allowed_scopes: Optional[Set[str]] = None,
        k: int = 4,
        query_vec: Optional[Sequence[float]] = None,
    ) -> List[CoachDocument]:
        if not self.documents:
            return []

        lexical = self._lexical_scores(query)
        q_vec = list(query_vec) if query_vec is not None else None
        if q_vec is None and self._vectors:
            q_vec = await self._embed_query(query)

        if q_vec is not None and self._vectors and len(q_vec) == self._dim:
            cosine = self._cosine_scores(q_vec)
            combined = [0.72 * c + 0.28 * l for c, l in zip(cosine, lexical)]
        else:
            combined = lexical

        ranked = sorted(range(len(self.documents)), key=lambda i: combined[i], reverse=True)
        selected: List[CoachDocument] = []
        for idx in ranked:
            doc = self.documents[idx]
            if allowed_scopes is not None and doc.scope not in allowed_scopes:
                continue
            selected.append(doc)
            if len(selected) >= k:
                break
        return selected

    def format_context(self, docs: Iterable[CoachDocument]) -> str:
        blocks = []
        for doc in docs:
            blocks.append(f"[{doc.title}]\n{doc.page_content}")
        return "\n\n".join(blocks)


class CoachRAGPipeline:
    """Runnable RAG context builder matching LangChain's Retriever -> Prompt pipeline."""

    def __init__(self, retriever: Optional[CoachHybridRetriever] = None) -> None:
        self.retriever = retriever or CoachHybridRetriever()

    @staticmethod
    def resolve_scopes(
        *,
        is_meal_plan_request: bool,
        is_home_workout_request: bool,
        is_paid_member: bool,
        is_paid_issue: bool,
    ) -> Set[str]:
        if is_meal_plan_request:
            return {"meal_plan", "shared"}
        if is_paid_issue:
            return {"shared", "paid_member"}
        if is_paid_member:
            return {"workout", "shared", "paid_member"}
        if is_home_workout_request:
            return {"workout", "shared", "meal_plan"}
        return {"workout", "shared", "workout_sales"}

    async def ainvoke(
        self,
        query: str,
        *,
        is_meal_plan_request: bool = False,
        is_home_workout_request: bool = False,
        is_paid_member: bool = False,
        is_paid_issue: bool = False,
        k: int = 4,
        query_vec: Optional[Sequence[float]] = None,
    ) -> str:
        scopes = self.resolve_scopes(
            is_meal_plan_request=is_meal_plan_request,
            is_home_workout_request=is_home_workout_request,
            is_paid_member=is_paid_member,
            is_paid_issue=is_paid_issue,
        )
        docs = await self.retriever.aget_relevant_documents(
            query,
            allowed_scopes=scopes,
            k=k,
            query_vec=query_vec,
        )
        return self.retriever.format_context(docs)


_default_pipeline: Optional[CoachRAGPipeline] = None


def get_coach_rag_pipeline() -> CoachRAGPipeline:
    global _default_pipeline
    if _default_pipeline is None:
        _default_pipeline = CoachRAGPipeline()
    return _default_pipeline
