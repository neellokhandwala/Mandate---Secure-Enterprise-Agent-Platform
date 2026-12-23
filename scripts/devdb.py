"""Native Postgres (with pgvector) for machines without Docker.

Uses the Postgres 16 + pgvector binaries shipped in the `pgserver` wheel. Data lives in .run/pgdata.
Usage: python scripts/devdb.py start|stop|status
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "mandate-common" / "src"))

from mandate_common.settings import get_settings  # noqa: E402

RUN_DIR = ROOT / ".run"
PGDATA = RUN_DIR / "pgdata"
PGLOG = RUN_DIR / "logs" / "postgres.log"


def _bin(name: str) -> str:
    try:
        import pgserver  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - only on Linux without pgserver
        raise SystemExit("pgserver is not installed; use Docker or a local Postgres instead") from exc
    exe = name + (".exe" if os.name == "nt" else "")
    return str(Path(pgserver.__file__).parent / "pginstall" / "bin" / exe)


def _run(args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=check, capture_output=True, text=True)


def is_running() -> bool:
    if not PGDATA.exists():
        return False
    return _run([_bin("pg_ctl"), "status", "-D", str(PGDATA)], check=False).returncode == 0


def start() -> None:
    s = get_settings()
    PGLOG.parent.mkdir(parents=True, exist_ok=True)
    if not (PGDATA / "PG_VERSION").exists():
        pw = s.postgres_password.get_secret_value()
        if not pw:
            raise SystemExit("POSTGRES_PASSWORD must be set in .env")
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".pw") as fh:
            fh.write(pw)
            pwfile = fh.name
        try:
            _run(
                [
                    _bin("initdb"),
                    "-D",
                    str(PGDATA),
                    "-U",
                    s.postgres_superuser,
                    "-E",
                    "UTF8",
                    "--auth=scram-sha-256",
                    f"--pwfile={pwfile}",
                    "--locale=C",
                ]
            )
        finally:
            os.unlink(pwfile)
    if not is_running():
        # No pipes: the postgres child would inherit them and pg_ctl would never appear to finish.
        subprocess.run(
            [
                _bin("pg_ctl"),
                "start",
                "-D",
                str(PGDATA),
                "-l",
                str(PGLOG),
                "-w",
                "-o",
                f"-p {s.postgres_port} -h 127.0.0.1",
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    _ensure_database()
    print(f"postgres running on 127.0.0.1:{s.postgres_port} (data: {PGDATA})")


def _ensure_database() -> None:
    import psycopg

    s = get_settings()
    conninfo = (
        f"host=127.0.0.1 port={s.postgres_port} dbname=postgres user={s.postgres_superuser} "
        f"password={s.postgres_password.get_secret_value()}"
    )
    with psycopg.connect(conninfo, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (s.postgres_db,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{s.postgres_db}"')


def stop() -> None:
    if is_running():
        _run([_bin("pg_ctl"), "stop", "-D", str(PGDATA), "-m", "fast", "-w"])
    print("postgres stopped")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "start":
        start()
    elif cmd == "stop":
        stop()
    else:
        print("running" if is_running() else "stopped")
