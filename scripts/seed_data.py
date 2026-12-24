"""Seed deterministic synthetic data into the legacy system and Mandate app tables.

Usage: python scripts/seed_data.py --seed 42 [--skip-embeddings]
Re-running replaces business data. The audit log is append-only and is never touched.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter

from mandate_common.domain import APPROVAL_MATRIX
from mandate_common.passwords import hash_password
from mandate_common.settings import get_settings
from mandate_common.synthetic import Dataset, generate
from sqlalchemy import create_engine, text

BUSINESS_TABLES = [
    "app.approved_actions",
    "app.approval_requests",
    "app.login_attempts",
    "legacy.idem",
    "legacy.sess",
    "legacy.mail_outbox",
    "legacy.qt_note",
    "legacy.qt_hdr",
    "legacy.cust_mst",
    "legacy.appr_rule",
    "app.documents",
    "app.users",
]


def _existing(conn, tables: list[str]) -> list[str]:
    out = []
    for t in tables:
        if conn.execute(text("SELECT to_regclass(:t)"), {"t": t}).scalar() is not None:
            out.append(t)
    return out


def write(ds: Dataset, extra_truncate: list[str] | None = None) -> None:
    s = get_settings()
    tenant = s.tenant_id
    demo_pw = s.demo_password.get_secret_value()
    if not demo_pw:
        sys.exit("DEMO_PASSWORD must be set in .env")
    pw_hash = hash_password(demo_pw)  # same demo password for every synthetic user
    engine = create_engine(s.admin_db_url)
    with engine.begin() as conn:
        tables = _existing(conn, (extra_truncate or []) + BUSINESS_TABLES)
        conn.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
        conn.execute(
            text("INSERT INTO legacy.appr_rule VALUES (:rule_id,:d,:a,:disc,:m,:r)"),
            [
                {
                    "rule_id": r["rule_id"],
                    "d": r["description"],
                    "a": r["max_amount_cents"],
                    "disc": r["max_discount_bp"],
                    "m": r["min_margin_bp"],
                    "r": r["approver_role"],
                }
                for r in APPROVAL_MATRIX
            ],
        )
        conn.execute(
            text(
                "INSERT INTO app.users (user_id,email,display_name,role,region,password_hash,tenant_id) "
                "VALUES (:user_id,:email,:display_name,:role,:region,:pw,:tenant)"
            ),
            [{**u.__dict__, "pw": pw_hash, "tenant": tenant} for u in ds.users],
        )
        conn.execute(
            text("INSERT INTO legacy.cust_mst VALUES (:cust_ref,:name,:region,:contact_name,:contact_email,:t)"),
            [{**c.__dict__, "t": tenant} for c in ds.customers],
        )
        conn.execute(
            text(
                "INSERT INTO legacy.qt_hdr (qt_id,cust_ref,ownr_id,rgn_cd,amt_cents,qt_stat,crt_dt,pnd_since_dt,"
                "disc_pct_bp,mrgn_pct_bp,appr_id,lst_upd_dt,lst_upd_by,tenant_id) VALUES (:quote_id,:cust_ref,"
                ":owner_id,:region,:amount_cents,:status,:created_at,:pending_since,:discount_bp,:margin_bp,"
                ":approver_id,:upd,:owner_id,:t)"
            ),
            [
                {**q.__dict__, "status": int(q.status), "upd": q.pending_since or q.created_at, "t": tenant}
                for q in ds.quotes
            ],
        )
        conn.execute(
            text(
                "INSERT INTO app.documents VALUES (:doc_id,:doc_type,:title,:body,:region,:min_role,"
                ":sensitivity,:owner_id,:quote_id,:t,:created_at)"
            ),
            [
                {**d.__dict__, "min_role": str(d.min_role), "sensitivity": str(d.sensitivity), "t": tenant}
                for d in ds.documents
            ],
        )
    engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--skip-embeddings", action="store_true", help="do not chunk/embed documents")
    args = parser.parse_args()

    t0 = time.perf_counter()
    ds = generate(args.seed)
    extra: list[str] = []
    try:
        from agent_api.rag.ingest import RAG_TABLES, ingest_all

        extra = RAG_TABLES
    except ImportError:
        ingest_all = None
    write(ds, extra)
    print(
        f"seeded: users={len(ds.users)} customers={len(ds.customers)} quotes={len(ds.quotes)} "
        f"documents={len(ds.documents)} target_quotes={len(ds.target_quotes())} "
        f"roles={dict(Counter(u.role for u in ds.users))}"
    )
    if ingest_all is not None and not args.skip_embeddings:
        n = ingest_all()
        print(f"ingested chunks={n}")
    print(f"done in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
