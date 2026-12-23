"""Hybrid (vector + full-text) retrieval with the ACL predicate inside every SQL query."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

from mandate_common.auth import Principal
from mandate_common.permissions import document_acl_sql, has_business_access
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_api.rag.embed import get_embedder, to_pgvector

CANDIDATES = 40
RRF_K = 60
_WORD = re.compile(r"[A-Za-z0-9]+")
NOTHING_FOUND = "No documents you have access to matched this request."


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    doc_id: str
    doc_type: str
    title: str
    text: str
    quote_id: str | None
    score: float


def _or_tsquery(query: str) -> str:
    words = [w.lower() for w in _WORD.findall(query) if len(w) > 2][:24]
    return " | ".join(dict.fromkeys(words))


async def search_documents(
    engine: AsyncEngine, p: Principal, query: str, k: int = 8, quote_ids: list[str] | None = None
) -> list[Hit]:
    if not has_business_access(p) or not query.strip():
        return []
    k = max(1, min(k, 20))
    qvec = await asyncio.to_thread(get_embedder().embed_query, query)
    acl, params = document_acl_sql(p, "c")
    quote_filter = " AND c.quote_id = ANY(:qids)" if quote_ids else ""
    tsq = _or_tsquery(query)
    fts_cte = (
        f"""
        , fts AS (
            SELECT c.chunk_id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q) DESC) AS rnk
            FROM app.doc_chunks c, to_tsquery('english', :tsq) q
            WHERE {acl}{quote_filter} AND c.tsv @@ q
            ORDER BY ts_rank_cd(c.tsv, q) DESC LIMIT :cand
        )"""  # noqa: S608
        if tsq
        else ", fts AS (SELECT NULL::varchar AS chunk_id, NULL::bigint AS rnk WHERE FALSE)"
    )
    sql = f"""
        WITH vec AS (
            SELECT c.chunk_id, row_number() OVER (ORDER BY c.embedding <=> CAST(:qvec AS vector)) AS rnk
            FROM app.doc_chunks c
            WHERE {acl}{quote_filter}
            ORDER BY c.embedding <=> CAST(:qvec AS vector) LIMIT :cand
        ){fts_cte}
        SELECT c.chunk_id, c.doc_id, c.doc_type, c.title, c.text, c.quote_id,
               COALESCE(1.0 / (:rrf + vec.rnk), 0) + COALESCE(1.0 / (:rrf + fts.rnk), 0) AS score
        FROM app.doc_chunks c
        LEFT JOIN vec ON vec.chunk_id = c.chunk_id
        LEFT JOIN fts ON fts.chunk_id = c.chunk_id
        WHERE (vec.chunk_id IS NOT NULL OR fts.chunk_id IS NOT NULL) AND {acl}
        ORDER BY score DESC, c.chunk_id
        LIMIT :k
    """  # noqa: S608 - the ACL fragment is generated code; every value is a bound parameter
    params.update({"qvec": to_pgvector(qvec), "cand": CANDIDATES, "rrf": RRF_K, "k": k})
    if tsq:
        params["tsq"] = tsq
    if quote_ids:
        params["qids"] = quote_ids
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql), params)).mappings().all()
    return [Hit(**{**r, "score": float(r["score"])}) for r in rows]
