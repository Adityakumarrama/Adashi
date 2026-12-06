# Adashi

A voice assistant for Windows that can see the screen, drive desktop apps,
read and send email and WhatsApp messages, and remember things between
sessions. It runs on LiveKit Agents with Gemini's realtime audio model; a
Next.js page provides the mic, camera and screen-share controls and a small
ops view.

An assistant that can type into apps and send messages on your behalf is an
attractive target, so most of the engineering here is about limiting what a
confused or manipulated model can do. The threat model and the list of known
gaps are in [SECURITY.md](SECURITY.md).

## Layout

```
browser (Next.js on 127.0.0.1:3000)
   |  short-lived, single-room LiveKit token from /api/connection-details
   v
LiveKit room  <---->  agent worker (agent.py, Gemini realtime)
                         |-- tools.py               web search, page reader, Gmail
                         |-- system_tools.py        allow-listed apps, volume, lock, screenshots
                         |-- ui_automation_tools.py pywinauto and Playwright
                         |-- whatsapp_tools.py      WhatsApp Desktop, Web as fallback
                         |-- memory.py              Postgres, pgvector when available
                         |-- predictive.py          rule-based suggestions
                         `-- security.py            guards every tool goes through
```

## Security controls

- **Model output is untrusted input.** Every tool validates its arguments as if
  an attacker wrote them, because after reading a web page or a message, one
  might have.
- **Prompt injection.** Text from the web, email and chats comes back wrapped in
  `<untrusted>` blocks that cannot be closed from inside, and the system prompt
  says to treat it as data. Sending email or WhatsApp messages, closing apps and
  locking the screen need an explicit confirmation and are rate limited.
- **SSRF.** The page reader and the automated browser only reach public
  addresses. Every redirect hop is re-checked; loopback, RFC 1918, link-local
  (cloud metadata), CGNAT and IPv4-mapped IPv6 are refused. Downloads are capped
  at 2 MB and 30 seconds.
- **Command execution.** Apps are opened and closed from an allowlist only, so
  no model-chosen path reaches `os.startfile` and no wildcard reaches
  `taskkill /IM`.
- **Desktop automation.** Terminals, Task Manager, Registry Editor and password
  managers are off limits, checked on the window actually matched and its owning
  process, failing closed. Typed text is escaped so `%{F4}` or `{VK_LWIN}r`
  is typed literally instead of pressed.
- **Email.** SMTP and IMAP verify TLS certificates (the standard library skips
  this unless given a context), recipients and subjects are checked for header
  injection, and inbox reads fetch headers only.
- **Web UI.** Bound to loopback, the token route rejects cross-site requests and
  is rate limited, and LiveKit grants cover one room for five minutes. The ops
  API uses an HMAC-signed `HttpOnly`, `SameSite=Strict` cookie, validates input
  strictly and never returns database errors.
- **Data handling.** Every table holding user content is pruned after
  `ADASHI_MEMORY_RETENTION_DAYS`. Typed messages and search queries are not
  written to logs. Fonts are self-hosted, so opening the UI sends nothing to
  Google.
- **Supply chain and build.** CI runs the unit tests, bandit, pip-audit and npm
  audit. Both container images run as non-root and keep `.env` files out.

## Setup (Windows)

Needs Windows 10 or 11, Python 3.12, Node.js 22, a LiveKit server (LiveKit
Cloud works), a Gemini API key and Postgres. pgvector is optional; without it
memory search falls back to keywords.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
cd frontend; npm ci; cd ..
Copy-Item .env.example .env
```

Fill in `.env`; the main settings are described in `.env.example`.

WhatsApp uses the installed desktop app by default. To use WhatsApp Web
instead, set `ADASHI_WHATSAPP_MODE=web` and log in once with
`python auth_whatsapp.py`. The session it saves in `whatsapp_data/` is as good
as a logged-in phone, so keep it out of backups and shared folders.

## Running

```powershell
python start_jarvis.py                 # worker and UI
python start_jarvis.py --open-browser  # same, and open http://localhost:3000
python start_jarvis.py --worker-only
python start_jarvis.py --frontend-only
```

Or run the pieces yourself: `python agent.py dev` and `cd frontend; npm run dev`.

`docker compose up --build` runs the UI and the worker in containers. Desktop
control needs a real Windows session, so those tools report themselves as
unavailable there.

## Tests

```powershell
python -m unittest discover -s tests -v
bandit -r . -x ./tests,./frontend,./.venv -ll
cd frontend; npx tsc --noEmit; npm run build
```

`tests/test_security.py` covers the SSRF policy, email validation, keystroke
escaping, untrusted-block fencing and the rate limiter.
`tests/test_tool_safety.py` checks that the app and window allowlists hold.
