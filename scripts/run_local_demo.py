"""Start the dashboard, Mailpit, and Mailpit-only worker from one terminal."""

import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
REQUIRED = ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "SUPABASE_DB_URL",
            "ADAPTION_API_KEY", "DASHBOARD_API_TOKEN")


def wait_until_ready(processes):
    endpoints = ("http://127.0.0.1:8025/api/v1/messages", "http://127.0.0.1:5173/api/health")
    local = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 20
    for endpoint in endpoints:
        while time.monotonic() < deadline:
            check_processes(processes)
            try:
                with local.open(endpoint, timeout=1):
                    break
            except (URLError, TimeoutError):
                time.sleep(0.25)
        else:
            raise RuntimeError(f"Timed out waiting for {endpoint}. See the service logs above.")


def check_processes(processes):
    for name, process in processes:
        status = process.poll()
        if status is not None:
            raise RuntimeError(f"{name} exited with status {status}. See the service logs above.")


def stop(processes):
    for _, process in reversed(processes):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _, process in reversed(processes):
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def main():
    settings = dotenv_values(ROOT / ".env")
    missing = [key for key in REQUIRED if not (settings.get(key) or "").strip()]
    if missing:
        raise SystemExit("Fill in these values in .env first: " + ", ".join(missing))
    for command in ("mailpit", "npm"):
        if shutil.which(command) is None:
            raise SystemExit(f"Install {command} and make it available on PATH.")
    if not (FRONTEND / "node_modules" / "vite").is_dir():
        raise SystemExit("Install the frontend dependencies with npm --prefix frontend ci.")
    for port in (1025, 8025, 8000, 5173):
        with socket.socket() as probe:
            probe.settimeout(0.25)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(f"Port {port} is in use. Stop the existing local service before running this launcher.")

    local_env = {key: value for key, value in os.environ.items() if key not in settings}
    backend_env = {**os.environ, **{key: value for key, value in settings.items() if value is not None}}
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    processes = []

    def start(name, command, cwd=ROOT, env=local_env):
        process = subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL)
        processes.append((name, process))

    try:
        start("Mailpit", ["mailpit", "--smtp", "127.0.0.1:1025", "--listen", "127.0.0.1:8025",
                          "--database", str(out / "mailpit-demo.db")])
        start("Dashboard API", [sys.executable, "-m", "uvicorn", "dashboard_api.main:app",
                                "--host", "127.0.0.1", "--port", "8000"], env=backend_env)
        start("Frontend", ["npm", "run", "dev", "--", "--port", "5173", "--strictPort"], cwd=FRONTEND)
        wait_until_ready(processes)
        start("Mailpit worker", [sys.executable, "-m", "scripts.watch_email_forecasts",
                                 "--inbox", "mailpit", "--outbox", "mailpit", "--interval", "5"],
              env=backend_env)
        print("Control Center: http://127.0.0.1:5173/workflow", flush=True)
        print("Mailpit: http://127.0.0.1:8025  ·  Ctrl+C stops all four services.", flush=True)
        while True:
            check_processes(processes)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
    finally:
        stop(processes)


if __name__ == "__main__":
    main()
