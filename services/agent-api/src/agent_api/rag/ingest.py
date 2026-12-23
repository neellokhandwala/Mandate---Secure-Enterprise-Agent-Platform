"""Ingest app.documents into app.doc_chunks (chunk, embed with cache, copy ACL columns)."""

from __future__ import annotations

from mandate_common.domain import ROLE_RANK
from mandate_common.hashing import sha256_hex
from mandate_common.settings import get_settings
from sqlalchemy import create_engine, text

from agent_api.rag.chunking import chunk_document
from agent_api.rag.embed import get_embedder, to_pgvector

RAG_TABLES = ["app.doc_chunks"]


def ingest_all() -> int:
    """Rebuild all chunks. Runs as the migration/seed role (the app role only has SELECT)."""
    s = get_settings()
    embedder = get_embedder()
    engine = create_engine(s.admin_db_url)
    with engine.begin() as conn:
        docs = conn.execute(text("SELECT * FROM app.documents ORDER BY doc_id")).mappings().all()
        rows = []
        for d in docs:
            for ch in chunk_document(d["title"], d["body"]):
                rows.append(
                    {
                        "chunk_id": f"{d['doc_id']}#{ch.idx}",
                        "doc_id": d["doc_id"],
                        "chunk_idx": ch.idx,
                        "doc_type": d["doc_type"],
                        "title": d["title"],
                        "text": ch.text,
                        "tenant_id": d["tenant_id"],
                        "region": d["region"],
                        "min_role": d["min_role"],
                        "min_role_rank": ROLE_RANK[d["min_role"]],
                        "sensitivity": d["sensitivity"],
                        "owner_id": d["owner_id"],
                        "quote_id": d["quote_id"],
                        "content_hash": sha256_hex(ch.text),
                    }
                )
        hashes = list({r["content_hash"] for r in rows})
        cached = {
            h: e
            for h, e in conn.execute(
                text(
                    "SELECT content_hash, embedding::text FROM app.embedding_cache "
                    "WHERE model=:m AND content_hash = ANY(:h)"
                ),
                {"m": embedder.model_name, "h": hashes},
            )
        }
        missing = [r for r in {r["content_hash"]: r for r in rows}.values() if r["content_hash"] not in cached]
        if missing:
            vecs = embedder.embed_documents([r["text"] for r in missing])
            new = [
                {"h": r["content_hash"], "m": embedder.model_name, "e": to_pgvector(v)}
                for r, v in zip(missing, vecs, strict=True)
            ]
            conn.execute(
                text(
                    "INSERT INTO app.embedding_cache (content_hash, model, embedding) "
                    "VALUES (:h, :m, CAST(:e AS vector)) ON CONFLICT DO NOTHING"
                ),
                new,
            )
            cached.update({n["h"]: n["e"] for n in new})
        conn.execute(text("DELETE FROM app.doc_chunks"))
        conn.execute(
            text(
                "INSERT INTO app.doc_chunks (chunk_id, doc_id, chunk_idx, doc_type, title, text, embedding, tenant_id,"
                " region, min_role, min_role_rank, sensitivity, owner_id, quote_id, content_hash) VALUES (:chunk_id,"
                " :doc_id, :chunk_idx, :doc_type, :title, :text, CAST(:embedding AS vector), :tenant_id, :region,"
                " :min_role, :min_role_rank, :sensitivity, :owner_id, :quote_id, :content_hash)"
            ),
            [{**r, "embedding": cached[r["content_hash"]]} for r in rows],
        )
    engine.dispose()
    return len(rows)
