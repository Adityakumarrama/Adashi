# Security

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting (Security tab, "Report a
vulnerability") instead of a public issue.

## What needs protecting

- The Windows session the worker runs in: open apps, and anything reachable by
  clicking and typing.
- The Gmail and WhatsApp accounts it can read from and send as.
- Conversation history and memories in Postgres.
- API keys and the WhatsApp session on disk.

## Trust boundaries

1. **Browser to Next.js.** Anyone who can load the UI can mint a LiveKit token
   and talk to the agent. There are no user accounts; network reachability is
   the access control.
2. **Model to tools.** Tool arguments come from the model, and the model reads
   content written by strangers (web pages, emails, chats). Arguments are
   treated as untrusted.
3. **Tools to the outside world.** Outbound HTTP, SMTP/IMAP, WhatsApp.

## Threats and mitigations

| Threat | Mitigation | Code |
| --- | --- | --- |
| Indirect prompt injection asks the model to message someone or leak data | Third-party text fenced in `<untrusted>` blocks; prompt rule; confirmation and rate limits on sends | `security.untrusted`, `prompts.py`, `tools.send_email`, `whatsapp_tools.send_whatsapp_message` |
| Instructions on a shared screen (a web page, a chat) steer the model | Prompt rule treats on-screen text like `<untrusted>` text; the same confirmation and rate limits on sends | `prompts.py`, `agent.py` |
| SSRF to cloud metadata, the router, or this app's own API | http(s) only, public addresses only, every redirect re-checked, no credentials in URLs, size and time caps; Playwright navigation guard | `security.check_public_url`, `tools._fetch_public_html`, `ui_automation_tools._block_private_navigation` |
| Running an arbitrary program through "open app" | Allowlist; unknown names are refused | `system_tools.APP_MAP` |
| Killing every process with `taskkill /IM *` | Only allow-listed `.exe` names reach `taskkill` | `system_tools.close_application` |
| Keystroke injection through pywinauto (`{VK_LWIN}r`, `%{F4}`) | Special characters escaped before `send_keys` / `type_keys` | `security.literal_keys` |
| Fuzzy title match lands on a terminal or password manager | Check the resolved window's title and owning process; fail closed | `ui_automation_tools._is_restricted` |
| Email header injection (extra `Bcc:`) | One bare address per field; single-line subject | `security.is_valid_email`, `tools.send_email` |
| SMTP/IMAP interception | Certificate verification via `ssl.create_default_context()` | `tools._TLS` |
| Selector injection in WhatsApp Web search | Contact name JSON-quoted inside selectors | `whatsapp_tools._open_chat_by_contact` |
| Token minting from another site or the LAN | Loopback binding; Origin and Sec-Fetch checks; rate limit; one-room grant, 5-minute TTL, no metadata rights | `api/connection-details/route.ts`, `package.json`, `docker-compose.yml` |
| Tampering with the ops API | HMAC-signed cookie with a domain-separated key, `SameSite=Strict`, strict body validation, generic errors | `lib/apiSecurity.ts`, `api/ops/*` |
| Model changes another user's suggested action by guessing an id | Updates scoped to the caller's `user_id` | `memory.set_predicted_action_status` |
| `%` and `_` in memory search widening the match | Escaped LIKE pattern | `memory._like_pattern` |
| Keeping personal data forever | All content tables pruned after the retention window | `memory.RETENTION_TABLES` |
| Call audio, transcripts and logs copied to LiveKit Cloud | Session recording off (`record=False`), which LiveKit enables by default | `agent.py` |
| Secrets or message text in logs | Typed messages and search queries are not logged; failures are logged by type | `agent.py`, `tools.py` |
| Known-vulnerable dependencies | pip-audit and npm audit in CI; Next.js at 15.5.29 or later | `.github/workflows/ci.yml` |
| A compromised container | Both images run as non-root; `.dockerignore` keeps `.env` files out | `Dockerfile.worker`, `frontend/Dockerfile` |

## Known gaps

These are deliberate trade-offs or open work, listed so nobody mistakes the
controls above for more than they are.

- **The confirmation phrase comes from the model.** It stops the model acting
  on its own initiative, but an injection that also tells it to pass
  `confirmation="CONFIRM"` gets through. The proper fix is out-of-band approval:
  the worker publishes the pending action to the UI and waits for a button
  press over the data channel.
- **DNS rebinding.** The URL check resolves the name, then the HTTP client
  resolves it again. Pinning the checked address in the transport would close
  this.
- **Browser sub-resources.** The Playwright guard covers navigations, not the
  images and scripts a page loads.
- **Rate limiting** on the token route is in-process and keyed on
  `X-Forwarded-For`, which a client controls when no proxy sets it.
- **No user accounts.** Anyone who can reach the UI is the user. Keep it on
  loopback, or put an authenticating proxy in front before exposing it.
- **Shared screens leave the machine.** Whatever is visible while you share,
  notifications and password fields included, goes to Google as frames. Share
  one window rather than the whole screen, or set `ADASHI_VIDEO_INPUT=0`.
  Screen text cannot be fenced like web text, so the prompt rule is the only
  guard against instructions shown on screen.
- **Secrets at rest.** `.env` and `whatsapp_data/` are plain files. Rely on the
  Windows account and BitLocker to protect them.
- **PostCSS advisory.** `npm audit` reports a high-severity PostCSS issue
  bundled inside Next.js 15. It only processes this repo's own CSS at build
  time; clearing it needs the Next.js 16 upgrade.
