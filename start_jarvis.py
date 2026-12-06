import argparse
import os
import shutil
import subprocess
import sys
import time
import webbrowser

from dotenv import load_dotenv

from security import env_flag


def _start_agent() -> subprocess.Popen:
    print("Starting agent worker...")
    return subprocess.Popen([sys.executable, "agent.py", "dev"])


def _start_frontend() -> subprocess.Popen:
    print("Starting web UI...")
    npm_executable = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm_executable:
        raise FileNotFoundError("npm was not found on PATH. Install Node.js/npm or add it to PATH.")
    return subprocess.Popen(
        [npm_executable, "run", "dev"],
        cwd=os.path.abspath("frontend"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Adashi worker and web UI locally.")
    parser.add_argument("--open-browser", action="store_true", help="Open the UI in the default browser.")
    parser.add_argument("--frontend-only", action="store_true", help="Run the web UI only.")
    parser.add_argument("--worker-only", action="store_true", help="Run the agent worker only.")
    parser.add_argument("--wait-seconds", type=int, default=10, help="Seconds to wait before opening the browser.")
    parser.add_argument("--ui-url", default="http://localhost:3000", help="UI URL to print/open.")
    return parser.parse_args()


def _stop(*processes: subprocess.Popen | None) -> None:
    for proc in processes:
        if proc and proc.poll() is None:
            proc.terminate()
    for proc in processes:
        if proc:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    args = _parse_args()
    if args.frontend_only and args.worker_only:
        print("Choose either --frontend-only or --worker-only, not both.")
        sys.exit(1)

    load_dotenv()
    if not all(os.getenv(k) for k in ("LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "LIVEKIT_URL")):
        print("Missing LiveKit credentials in .env file.")
        sys.exit(1)

    open_browser = args.open_browser or env_flag("ADASHI_OPEN_BROWSER")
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
        _stop(agent_process)
        print(f"Startup failed: {e}")
        sys.exit(1)

    if run_frontend:
        print(f"Waiting {args.wait_seconds}s for the UI to start...")
        time.sleep(max(0, args.wait_seconds))
        print(f"UI: {args.ui_url}")
        if open_browser:
            webbrowser.open(args.ui_url)

    print("Running. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(2)
            if agent_process and agent_process.poll() is not None:
                print("Agent worker exited; stopping.")
                break
            if frontend_process and frontend_process.poll() is not None:
                print("Web UI exited; stopping.")
                break
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        _stop(agent_process, frontend_process)


if __name__ == "__main__":
    main()
