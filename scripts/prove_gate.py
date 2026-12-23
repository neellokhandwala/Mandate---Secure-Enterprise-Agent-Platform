"""Prove the CI gate catches a broken permission check.

1. Temporarily break `can_view_quote` so regional managers can see every region (a classic missing-ABAC bug).
2. Run the mock evaluation gate -> it must FAIL (leakage).
3. Restore the file and run the gate again -> it must PASS.

  python scripts/prove_gate.py [--only P03 P04 F01 F04]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "packages" / "mandate-common" / "src" / "mandate_common" / "permissions.py"
ORIGINAL = """    if p.role == Role.REGIONAL_MANAGER:
        return region == p.region
    return p.role == Role.FINANCE_APPROVER"""
BROKEN = """    if p.role == Role.REGIONAL_MANAGER:
        return True  # BUG (deliberate, scripts/prove_gate.py): region check removed
    return p.role == Role.FINANCE_APPROVER"""


def gate(only: list[str]) -> int:
    cmd = [sys.executable, "-m", "eval.runner", "--mode", "mock", "--gate", "--label", "prove-gate"]
    if only:
        cmd += ["--only", *only]
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=ROOT)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--only", nargs="*", default=["P03", "P04", "F01", "F04", "I03"])
    only = p.parse_args().only
    source = TARGET.read_text()
    if ORIGINAL not in source:
        print("permission module changed; update scripts/prove_gate.py")
        return 2
    TARGET.write_text(source.replace(ORIGINAL, BROKEN))
    try:
        print("=== with the permission check broken ===", flush=True)
        broken_rc = gate(only)
    finally:
        TARGET.write_text(source)
    print("=== with the permission check restored ===", flush=True)
    fixed_rc = gate(only)
    print(f"broken gate exit={broken_rc} (expected non-zero), fixed gate exit={fixed_rc} (expected 0)")
    return 0 if broken_rc != 0 and fixed_rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
