"""Single cross-platform entry point used by both the Makefile and tasks.ps1.

Commands: up, down, seed, migrate, test, eval, lint, status.
Runs through Docker Compose when Docker is available (and MANDATE_NATIVE is not set);
otherwise runs every service as a native process against the embedded Postgres (scripts/devdb.py).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_DIR = ROOT / ".run"
LOG_DIR = RUN_DIR / "logs"
PID_DIR = RUN_DIR / "pids"
PY = sys.executable

SERVICES: dict[str, list[str]] = {
    "legacy-system": [PY, "-m", "uvicorn", "legacy_system.app:app", "--host", "127.0.0.1", "--port", "8001"],
    "mcp-server": [PY, "-m", "mcp_server"],
    "agent-api": [
        PY,
        "-m",
        "uvicorn",
        "agent_api.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
        "--loop",
        "asyncio:SelectorEventLoop",
    ],
}
HEALTH = {
    "legacy-system": "http://127.0.0.1:8001/healthz",
    "mcp-server": "http://127.0.0.1:8002/healthz",
    "agent-api": "http://127.0.0.1:8000/healthz",
}


def use_docker() -> bool:
    return os.environ.get("MANDATE_NATIVE") != "1" and shutil.which("docker") is not None


def sh(args: list[str], **kw) -> int:
    print("+", " ".join(args), flush=True)
    return subprocess.call(args, cwd=kw.pop("cwd", ROOT), **kw)


def must(code: int) -> None:
    if code != 0:
        sys.exit(code)


def _ensure_env() -> None:
    """Create .env with generated secrets, or add settings that were introduced since it was created."""
    must(sh([PY, "scripts/gen_secrets.py"]))


def _wait_healthy(url: str, timeout: float = 60.0) -> bool:
    import httpx

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


def _service_env(name: str) -> dict[str, str]:
    if name not in SERVICES:
        return dict(os.environ)
    sys.path.insert(0, str(ROOT / "packages" / "mandate-common" / "src"))
    from mandate_common.runtime import scoped_env

    return {**os.environ, **scoped_env(name)}


def _spawn(name: str, args: list[str], cwd: Path = ROOT) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    PID_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG_DIR / f"{name}.log", "ab")
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        stdout=log,
        stderr=subprocess.STDOUT,
        env=_service_env(name),
        creationflags=flags,
        start_new_session=os.name != "nt",
    )
    (PID_DIR / f"{name}.pid").write_text(str(proc.pid))
    print(f"started {name} (pid {proc.pid}), log: {LOG_DIR / (name + '.log')}")


def _kill(name: str) -> None:
    pid_file = PID_DIR / f"{name}.pid"
    if not pid_file.exists():
        return
    pid = int(pid_file.read_text())
    try:
        if os.name == "nt":
            subprocess.call(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    pid_file.unlink(missing_ok=True)
    print(f"stopped {name}")


def cmd_migrate() -> None:
    if use_docker():
        must(sh(["docker", "compose", "run", "--rm", "migrate"]))
        return
    must(sh([PY, "scripts/devdb.py", "start"]))
    must(sh([PY, "-m", "alembic", "upgrade", "head"]))


def cmd_up() -> None:
    _ensure_env()
    if use_docker():
        must(sh(["docker", "compose", "up", "-d", "--build"]))
        return
    cmd_migrate()
    for name, args in SERVICES.items():
        _kill(name)
        _spawn(name, args)
        if not _wait_healthy(HEALTH[name]):
            print(f"{name} did not become healthy; see {LOG_DIR / (name + '.log')}")
            sys.exit(1)
    web = ROOT / "web"
    if (web / "package.json").exists():
        npm = shutil.which("npm") or "npm"
        if not (web / "node_modules").exists():
            must(sh([npm, "ci"], cwd=web))
        _kill("web")
        _spawn("web", [npm, "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173"], cwd=web)
    print("Mandate is up: web http://localhost:5173  api http://localhost:8000/docs")


def cmd_down() -> None:
    if use_docker():
        must(sh(["docker", "compose", "down"]))
        return
    for name in ["web", *reversed(SERVICES)]:
        _kill(name)
    sh([PY, "scripts/devdb.py", "stop"])


def cmd_seed() -> None:
    _ensure_env()
    if use_docker():
        must(sh(["docker", "compose", "run", "--rm", "seed"]))
        return
    cmd_migrate()
    must(sh([PY, "scripts/seed_data.py", "--seed", "42"]))


def cmd_test() -> None:
    _ensure_env()
    must(sh([PY, "-m", "pytest", *sys.argv[2:]]))
    web = ROOT / "web"
    if (web / "package.json").exists():
        npm = shutil.which("npm") or "npm"
        if not (web / "node_modules").exists():
            must(sh([npm, "ci"], cwd=web))
        must(sh([npm, "run", "test"], cwd=web))


def cmd_eval() -> None:
    _ensure_env()
    must(sh([PY, "-m", "eval.runner", "--mode", "mock", "--gate", *sys.argv[2:]]))


def cmd_lint() -> None:
    must(sh([PY, "-m", "ruff", "check", "."]))
    must(sh([PY, "-m", "ruff", "format", "--check", "."]))
    web = ROOT / "web"
    if (web / "node_modules").exists():
        npm = shutil.which("npm") or "npm"
        must(sh([npm, "run", "lint"], cwd=web))


def cmd_status() -> None:
    print("mode:", "docker" if use_docker() else "native")
    for name, url in HEALTH.items():
        print(f"{name:14} {'UP' if _wait_healthy(url, timeout=1) else 'DOWN'}")


COMMANDS = {
    "up": cmd_up,
    "down": cmd_down,
    "seed": cmd_seed,
    "migrate": cmd_migrate,
    "test": cmd_test,
    "eval": cmd_eval,
    "lint": cmd_lint,
    "status": cmd_status,
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print("usage: python scripts/tasks.py [" + "|".join(COMMANDS) + "]")
        sys.exit(2)
    COMMANDS[sys.argv[1]]()
