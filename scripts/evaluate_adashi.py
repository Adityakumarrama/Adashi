import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHECKS = [
    {
        "name": "Token endpoint has rate limiting",
        "file": ROOT / "frontend" / "src" / "app" / "api" / "connection-details" / "route.ts",
        "pattern": r"isRateLimited\(",
        "weight": 10,
    },
    {
        "name": "Token endpoint enforces origin policy",
        "file": ROOT / "frontend" / "src" / "app" / "api" / "connection-details" / "route.ts",
        "pattern": r"Cross-origin token request rejected",
        "weight": 10,
    },
    {
        "name": "Destructive action confirmation in system tools",
        "file": ROOT / "system_tools.py",
        "pattern": r"_validate_confirmation\(",
        "weight": 10,
    },
    {
        "name": "Prompt safety guardrails present",
        "file": ROOT / "prompts.py",
        "pattern": r"Safety Guardrails",
        "weight": 10,
    },
    {
        "name": "Tool timeout protection enabled",
        "file": ROOT / "tools.py",
        "pattern": r"asyncio\.wait_for\(",
        "weight": 10,
    },
    {
        "name": "Memory retention policy enabled",
        "file": ROOT / "memory.py",
        "pattern": r"MEMORY_RETENTION_DAYS",
        "weight": 10,
    },
    {
        "name": "Typed message throttling enabled",
        "file": ROOT / "agent.py",
        "pattern": r"MAX_TYPED_MESSAGES_PER_WINDOW",
        "weight": 10,
    },
    {
        "name": "Structured audit events enabled",
        "file": ROOT / "agent.py",
        "pattern": r"_audit_event\(",
        "weight": 10,
    },
    {
        "name": "Realtime model fallback configured",
        "file": ROOT / "agent.py",
        "pattern": r"ADASHI_FALLBACK_REALTIME_MODEL",
        "weight": 10,
    },
    {
        "name": "Frontend can send API access key",
        "file": ROOT / "frontend" / "src" / "app" / "page.tsx",
        "pattern": r"x-adashi-ui-key",
        "weight": 10,
    },
]


def run_check(check: dict) -> dict:
    path = check["file"]
    if not path.exists():
        return {
            "name": check["name"],
            "status": "fail",
            "reason": f"Missing file: {path}",
            "weight": check["weight"],
            "score": 0,
        }

    text = path.read_text(encoding="utf-8", errors="ignore")
    if re.search(check["pattern"], text):
        return {
            "name": check["name"],
            "status": "pass",
            "reason": "Pattern found",
            "weight": check["weight"],
            "score": check["weight"],
        }

    return {
        "name": check["name"],
        "status": "fail",
        "reason": "Pattern not found",
        "weight": check["weight"],
        "score": 0,
    }


def main() -> int:
    results = [run_check(c) for c in CHECKS]
    total = sum(r["score"] for r in results)
    possible = sum(r["weight"] for r in results)
    pct = round((total / possible) * 100, 2) if possible else 0

    payload = {
        "score": pct,
        "passed": sum(1 for r in results if r["status"] == "pass"),
        "failed": sum(1 for r in results if r["status"] == "fail"),
        "checks": results,
    }

    print(json.dumps(payload, indent=2))

    if pct < 80:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
