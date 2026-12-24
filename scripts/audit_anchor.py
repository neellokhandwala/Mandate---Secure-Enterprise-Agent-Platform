"""Audit anchors: keep the audit chain's head hash outside the database.

The hash chain detects edited, deleted or reordered rows, but someone with database superuser rights could
recompute the entire chain. Periodically exporting the head (id + row hash) to storage the database admins cannot
modify (WORM bucket, ticket system, signed email) closes that gap: a rewritten chain no longer matches the anchor.

  python scripts/audit_anchor.py export --dir anchors/     # write anchor-<id>.json for the current head
  python scripts/audit_anchor.py check  --dir anchors/     # verify the chain and every anchor in the directory

Exit code 0 means intact; 1 means tampering or a missing anchored row.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "mandate-common" / "src"))

from mandate_common.audit import verify_rows  # noqa: E402
from mandate_common.settings import get_settings  # noqa: E402


def _rows(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("SELECT * FROM app.audit_log ORDER BY id")).mappings()]


def export_anchor(engine: Engine, directory: Path) -> Path:
    with engine.connect() as conn:
        head = conn.execute(text("SELECT id, row_hash, ts FROM app.audit_log ORDER BY id DESC LIMIT 1")).first()
    if head is None:
        raise SystemExit("audit log is empty; nothing to anchor")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"anchor-{head.id:012d}.json"
    path.write_text(
        json.dumps(
            {
                "id": head.id,
                "row_hash": head.row_hash.strip(),
                "row_ts": head.ts.isoformat(),
                "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def check_anchors(engine: Engine, directory: Path) -> list[str]:
    return check_anchor_rows(_rows(engine), directory)


def check_anchor_rows(rows: list[dict[str, Any]], directory: Path) -> list[str]:
    problems = []
    report = verify_rows(rows)
    if not report.ok:
        problems.append(f"chain broken at row {report.first_bad_id}: {report.reason}")
    by_id = {r["id"]: r["row_hash"].strip() for r in rows}
    for path in sorted(directory.glob("anchor-*.json")):
        anchor = json.loads(path.read_text(encoding="utf-8"))
        current = by_id.get(anchor["id"])
        if current is None:
            problems.append(f"{path.name}: anchored row {anchor['id']} is missing")
        elif current != anchor["row_hash"]:
            problems.append(f"{path.name}: row {anchor['id']} hash differs from the anchor (chain was rewritten)")
    return problems


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["export", "check"])
    p.add_argument("--dir", type=Path, default=ROOT / "anchors")
    a = p.parse_args()
    engine = create_engine(get_settings().admin_db_url)
    try:
        if a.command == "export":
            print(f"wrote {export_anchor(engine, a.dir)}")
            return 0
        problems = check_anchors(engine, a.dir)
        for prob in problems:
            print(f"TAMPERING: {prob}")
        if not problems:
            print(f"audit chain intact and consistent with {len(list(a.dir.glob('anchor-*.json')))} anchor(s)")
        return 1 if problems else 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
