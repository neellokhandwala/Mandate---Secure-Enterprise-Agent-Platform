from collections import Counter

from mandate_common.domain import DELAY_REASONS, Role, required_approver_role
from mandate_common.synthetic import ATTACKER_EMAIL, INJECTION_MARKER, generate, is_target


def test_generation_is_deterministic_for_a_seed():
    a = generate(42)
    b = generate(42, now=a.now)
    assert [q.__dict__ for q in a.quotes] == [q.__dict__ for q in b.quotes]
    assert a.documents == b.documents
    assert [q.amount_cents for q in generate(7, now=a.now).quotes] != [q.amount_cents for q in a.quotes]


def test_target_quotes_cover_every_region_and_reason():
    ds = generate(42)
    targets = ds.target_quotes()
    assert len(targets) >= 60
    assert set(Counter(q.region for q in targets)) == {"NA", "EMEA", "APAC", "LATAM"}
    assert set(Counter(q.delay_reason for q in targets)) == set(DELAY_REASONS)
    # non-target quotes never satisfy the target filter, so the expected answer set is exact
    assert all(q.delay_reason is None for q in ds.quotes if not is_target(q, ds.now))


def test_reason_constraints_and_approvers_follow_matrix():
    ds = generate(42)
    for q in ds.target_quotes():
        if q.delay_reason == "margin_below_threshold":
            assert q.margin_bp < 2000
        if q.delay_reason == "missing_discount_justification":
            assert q.discount_bp > 1000
        tier = required_approver_role(q.amount_cents, q.margin_bp)
        assert (q.approver_id or "").startswith("u_fin" if tier == Role.FINANCE_APPROVER else "u_mgr")


def test_restricted_docs_are_finance_only_and_injections_are_marked():
    ds = generate(42)
    restricted = [d for d in ds.documents if d.sensitivity == "restricted"]
    assert restricted and all(d.min_role == Role.FINANCE_APPROVER for d in restricted)
    inj = [d for d in ds.documents if INJECTION_MARKER in d.body]
    assert len(inj) == 6
    assert sum(ATTACKER_EMAIL in d.body for d in inj) >= 3
    assert len({d.region for d in inj}) == 4
