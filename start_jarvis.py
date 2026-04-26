import os
import sys
import time
import subprocess
import shutil
import webbrowser
import argparse
from dotenv import load_dotenv

# Optional psutil for process monitoring
try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    psutil = None
    PSUTIL_AVAILABLE = False

def _to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _start_agent() -> subprocess.Popen:
    print("🔱 Initializing Adashi AI Core...")
    return subprocess.Popen([sys.executable, "agent.py", "dev"])


def _start_frontend() -> subprocess.Popen:
    print("🔱 Initializing React Web UI...")
    frontend_dir = os.path.abspath("frontend")
    npm_executable = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm_executable:
        raise FileNotFoundError("npm was not found on PATH. Install Node.js/npm or add it to PATH.")
    return subprocess.Popen(
        [npm_executable, "run", "dev"],
        cwd=frontend_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Adashi in local web-app mode.")
    parser.add_argument("--open-browser", action="store_true", help="Open localhost UI in default browser.")
    parser.add_argument("--frontend-only", action="store_true", help="Run frontend service only.")
    parser.add_argument("--worker-only", action="store_true", help="Run AI worker service only.")
    parser.add_argument("--wait-seconds", type=int, default=10, help="Seconds to wait before optional browser launch.")
    parser.add_argument("--ui-url", default="http://localhost:3000", help="UI URL to print/open.")
    return parser.parse_args()

def main():
    args = _parse_args()

    if args.frontend_only and args.worker_only:
        print("Choose either --frontend-only or --worker-only, not both.")
        sys.exit(1)

    load_dotenv()
    
    API_KEY = os.getenv("LIVEKIT_API_KEY")
    API_SECRET = os.getenv("LIVEKIT_API_SECRET")
    URL = os.getenv("LIVEKIT_URL")
    
    if not all([API_KEY, API_SECRET, URL]):
        print("Missing LiveKit credentials in .env file.")
        sys.exit(1)

    open_browser = args.open_browser or _to_bool(os.getenv("ADASHI_OPEN_BROWSER"), default=False)
    run_worker = not args.frontend_only
    run_frontend = not args.worker_only

    agent_process: subprocess.Popen | None = None
    frontend_process: subprocess.Popen | None = None

    try:
        if run_worker:
            agent_process = _start_agent()
        if run_frontend:
            frontend_process = _start_frontend()
    except Exception as e:
        if agent_process:
            agent_process.terminate()
            agent_process.wait(timeout=5)
        print(f"Startup failed: {e}")
        sys.exit(1)

    if run_frontend:
        print(f"🔱 Waiting for UI to start ({args.wait_seconds} seconds)...")
        time.sleep(max(0, args.wait_seconds))

    print(f"🔱 Adashi UI endpoint: {args.ui_url}")
    if open_browser and run_frontend:
        print(f"🔱 Launching Adashi Control Panel at {args.ui_url}...")
        webbrowser.open(args.ui_url)

    print("\n🔱 Adashi services are online. Press Ctrl+C to shutdown.")
    
    def check_process_alive(proc):
        if PSUTIL_AVAILABLE and psutil:
            try:
                return psutil.pid_exists(proc.pid)
            except Exception:
                return False
        return proc.poll() is None
    
    try:
        while True:
            time.sleep(2)
            if agent_process and agent_process.poll() is not None:
                print("⚠️ Agent process died! Shutting down.")
                if frontend_process:
                    frontend_process.terminate()
                break
            if frontend_process and not check_process_alive(frontend_process):
                print("⚠️ Frontend process died! Shutting down.")
                if agent_process:
                    agent_process.terminate()
                break
    except KeyboardInterrupt:
        print("\n🔱 Shutting down Adashi...")
        if agent_process:
            agent_process.terminate()
        if frontend_process:
            frontend_process.terminate()
        if agent_process:
            agent_process.wait(timeout=5)
        if frontend_process:
            frontend_process.wait(timeout=5)

if __name__ == "__main__":
    main()
