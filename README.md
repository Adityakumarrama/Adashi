# Adashi

A voice assistant for Windows that sees a shared screen or camera, reads and
drives desktop apps, reads and sends email and WhatsApp messages, and
remembers things between sessions. It
runs on LiveKit Agents with Gemini's realtime audio model; a Next.js page
provides the mic, camera and screen-share controls and a small ops view.

An assistant that can type into apps and send messages on your behalf is an
attractive target, so most of the engineering here is about limiting what a
confused or manipulated model can do. The threat model and the list of known
gaps are in [SECURITY.md](SECURITY.md).

## What it can do

You talk to it through the browser mic, or type in the web page, and it
answers by voice. Gemini's native audio model handles speech in and out, so
there is no separate speech-to-text or text-to-speech step. It speaks Hinglish
by default. Each item below is one or more tools the model can call.

**Conversation**
- Realtime voice, plus a text box for typed messages.
- Two personas: a sarcastic default and a calmer "executive" mode for work
  questions. `ADASHI_VOICE_STYLE` picks the voice profile (`executive`,
  `calm`, `roaster`, `concise`).
- Drops the jokes and keeps answers short when you sound rushed ("urgent",
  "deadline", "no time"). This is a keyword check, not sentiment analysis.

**Web and research**
- Web search through Tavily, and current weather for a city.
- Reads a web page and summarises it, for example to brief you on a company
  from its own site and recent news.

**Email (Gmail)**
- Reads the sender and subject of unread mail. Message bodies are not fetched.
- Sends email, with an optional CC, after you confirm.

**WhatsApp**
- Sends a message to a contact after you confirm.
- Reads unread chats and the recent history of one chat.
- Works through the WhatsApp Desktop app, or WhatsApp Web as a fallback.

**Windows control**
- Opens and closes apps from a fixed list: browsers, Office, Teams, VS Code,
  terminals, Spotify, Discord, VLC, WhatsApp, Settings and a few more
  (`APP_MAP` in `system_tools.py`).
- Volume, screen brightness and screen lock.
- Reports CPU, RAM, disk and battery.
- Takes a screenshot of the whole screen or the active window and saves it to
  `Pictures\Screenshots`.

**Seeing the screen**
- While you share your screen or camera from the web page, the model gets a
  frame about once a second as you talk (0.3 fps when you are quiet), so it
  can comment on code, a document or a video you have open. Nothing is sent
  until you share; `ADASHI_VIDEO_INPUT=0` turns it off entirely.

**Working inside other apps**
- Lists open windows and reads the controls of a window (buttons, fields,
  labels) through Windows UI Automation. Clicks and typing go through this,
  not through the video, which lags a little.
- Clicks a control or types into a field in another app, by name.
- Drives its own Chromium window through Playwright: open a page, read its
  text, click, type.

**Memory**
- Saves things you ask it to remember and recalls them later, by meaning when
  pgvector is installed and by keyword otherwise.
- Searches past conversations, and loads the last few turns when a session
  starts so it picks up where you left off.
- Keeps structured entries (facts, preferences, goals, tasks, relationships)
  and can merge duplicate memories.

**Routines and suggestions**
- "Morning briefing": unread mail, the weather, then opens the browser and
  editor.
- "Lock down": signs off and locks the screen.
- Every two minutes it looks at recent requests for intents such as "open my
  calendar" or "reply to this". A suggestion that is low risk and at least 90%
  confident runs on its own (opening an allowed app, or saving a draft reply
  to memory). Everything else waits in the dashboard for you to accept or
  dismiss.

**Ops dashboard**
- Tool success rate, p95 latency and recent failures from the worker's event
  log, pending suggestions, and a skill registry with on/off switches.

**Not there yet**
- The skill switches are stored, but tools do not check them yet.
- Desktop control needs a signed-in Windows session. In Docker those tools
  report themselves as unavailable.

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
  written to logs. Screen and camera frames go to Gemini only while you share;
  Adashi does not store them. LiveKit's session recording is switched off, so
  audio, transcripts and logs are not uploaded to LiveKit Cloud. Fonts are self-hosted, so opening the UI sends nothing to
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
