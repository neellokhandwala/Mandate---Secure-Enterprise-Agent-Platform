"""The SQL ACL predicate used by RAG must agree with the Python predicate for every user and document."""

from __future__ import annotations

import pytest
from mandate_common.auth import Principal
from mandate_common.domain import Role
from mandate_common.permissions import can_view_document, document_acl_sql
from sqlalchemy import text

pytestmark = pytest.mark.integration

RANKED_DOCS = """
SELECT * FROM (
  SELECT d.*, CASE d.min_role WHEN 'sales_rep' THEN 1 WHEN 'regional_manager' THEN 2
                              WHEN 'finance_approver' THEN 3 ELSE 99 END AS min_role_rank
  FROM app.documents d) c
"""


def test_sql_and_python_acl_agree_for_every_seeded_user(admin_engine, dataset, settings):
    with admin_engine.connect() as conn:
        docs = conn.execute(text(RANKED_DOCS)).mappings().all()
        assert len(docs) == len(dataset.documents)
        for u in dataset.users:
            p = Principal(sub=u.user_id, role=Role(u.role), region=u.region, tenant_id=settings.tenant_id)
            where, params = document_acl_sql(p)
            via_sql = {r[0] for r in conn.execute(text(f"SELECT doc_id FROM ({RANKED_DOCS}) c WHERE {where}"), params)}  # noqa: S608
            via_py = {
                d["doc_id"]
                for d in docs
                if can_view_document(
                    p,
                    region=d["region"],
                    min_role=d["min_role"],
                    sensitivity=d["sensitivity"],
                    owner_id=d["owner_id"],
                    tenant_id=d["tenant_id"],
                )
            }
            assert via_sql == via_py, u.user_id
            if p.role in (Role.AUDITOR, Role.ADMIN):
                assert via_sql == set()
            else:
                assert via_sql  # every business user sees at least the policies
            restricted = {d["doc_id"] for d in docs if d["sensitivity"] == "restricted"}
            assert bool(via_sql & restricted) is (p.role == Role.FINANCE_APPROVER)
