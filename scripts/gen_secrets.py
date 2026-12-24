"""Create or update .env from .env.example with freshly generated secrets.

  python scripts/gen_secrets.py            # create .env, or add settings that are missing from an existing .env
  python scripts/gen_secrets.py --rotate-jwt  # new signing key; the old public key stays valid for verification

Every `change-me...` placeholder becomes a random value; JWT_PRIVATE_KEY / JWT_PUBLIC_KEY become a new Ed25519
keypair. Existing values in .env are never overwritten (except by --rotate-jwt). Secrets are never printed.
"""

from __future__ import annotations

import argparse
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "mandate-common" / "src"))

from mandate_common.auth import generate_keypair  # noqa: E402

LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")


def parse(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for line in text.splitlines() if (m := LINE.match(line.strip()))}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--env", type=Path, default=ROOT / ".env")
    p.add_argument("--rotate-jwt", action="store_true")
    args = p.parse_args()

    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    existing_text = args.env.read_text(encoding="utf-8") if args.env.exists() else ""
    existing = parse(existing_text)
    private, public = generate_keypair()

    def fresh(key: str, value: str) -> str:
        if key == "JWT_PRIVATE_KEY":
            return private
        if key == "JWT_PUBLIC_KEY":
            return public
        if value.startswith("change-me"):
            return secrets.token_urlsafe(32)
        return value

    if not existing_text:
        out = [
            f"{m.group(1)}={fresh(m.group(1), m.group(2))}" if (m := LINE.match(line.strip())) else line
            for line in template.splitlines()
        ]
        args.env.write_text("\n".join(out) + "\n", encoding="utf-8")
        print(f"created {args.env} with generated secrets")
        return 0

    lines = existing_text.splitlines()
    added = []
    for key, value in parse(template).items():
        if key not in existing:
            lines.append(f"{key}={fresh(key, value)}")
            added.append(key)
    if args.rotate_jwt:
        old_public = existing.get("JWT_PUBLIC_KEY", "")
        previous = ",".join(x for x in [existing.get("JWT_PREVIOUS_PUBLIC_KEYS", ""), old_public] if x)
        updates = {"JWT_PRIVATE_KEY": private, "JWT_PUBLIC_KEY": public, "JWT_PREVIOUS_PUBLIC_KEYS": previous}
        lines = [
            f"{m.group(1)}={updates[m.group(1)]}" if (m := LINE.match(ln)) and m.group(1) in updates else ln
            for ln in lines
        ]
        added.append("rotated JWT signing key")
    args.env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"updated {args.env}: {', '.join(added) if added else 'nothing to add'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
