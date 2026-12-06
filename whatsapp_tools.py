import asyncio
import json
import logging
import os
import re
import time
from typing import Optional

from livekit.agents import RunContext, function_tool
from playwright.async_api import BrowserContext, Page, async_playwright

from security import RateLimiter, confirmation_error, env_flag, literal_keys, untrusted
from system_tools import open_whatsapp_desktop

log = logging.getLogger("adashi.whatsapp")

try:
    from pywinauto import Desktop
    from pywinauto.keyboard import send_keys
    PYWINAUTO_AVAILABLE = True
except Exception:
    PYWINAUTO_AVAILABLE = False

_whatsapp_page: Page | None = None
_whatsapp_context: BrowserContext | None = None
_whatsapp_engine = None
_whatsapp_lock = asyncio.Lock()
_send_limiter = RateLimiter(max_calls=10, window_seconds=300)
MAX_MESSAGE_LENGTH = 4096
MAX_CONTACT_LENGTH = 100

WA_SHORT_TIMEOUT_MS = 5000
WA_MED_TIMEOUT_MS = 10000

WA_MODE = os.getenv("ADASHI_WHATSAPP_MODE", "desktop").lower().strip()
WA_ALLOW_WEB_FALLBACK = env_flag("ADASHI_ALLOW_WHATSAPP_WEB_FALLBACK")

WA_DESKTOP_OPEN_TIMEOUT_S = int(os.getenv("ADASHI_WHATSAPP_DESKTOP_OPEN_TIMEOUT_S", "15"))
WA_DESKTOP_PROFILE_PATH = os.getenv(
    "ADASHI_WHATSAPP_DESKTOP_PROFILE_PATH",
    os.path.join(os.getcwd(), "whatsapp_data", "desktop_uia_profile.json"),
)

WA_UNREAD_PATTERNS = [
    re.compile(r"\bunread\b", re.IGNORECASE),
    re.compile(r"\(\d+\)$"),
    re.compile(r"\b\d+\s*new\b", re.IGNORECASE),
]

_desktop_profile: dict | None = None

WA_SEARCH_SELECTORS = [
    'div[contenteditable="true"][data-tab="3"]',
    'div[role="textbox"][contenteditable="true"][title*="Search"]',
    'div[role="textbox"][contenteditable="true"][aria-label*="Search"]',
    'div[role="textbox"][contenteditable="true"][aria-label*="search"]',
]

WA_MESSAGE_SELECTORS = [
    'div[contenteditable="true"][data-tab="10"]',
    'footer div[role="textbox"][contenteditable="true"]',
    'div[contenteditable="true"][aria-label*="message"]',
    'div[contenteditable="true"][aria-label*="Message"]',
    'div[contenteditable="true"][data-lexical-editor="true"]',
]

WA_UNREAD_ROW_SELECTORS = [
    '#pane-side div[role="listitem"]:has(span[aria-label*="unread"])',
    '#pane-side div[role="listitem"]:has(span[data-testid="icon-unread-count"])',
]


def _desktop_should_be_primary() -> bool:
    return WA_MODE in {"desktop", "native", "desktop-only", "auto"}


def _safe_name(value: str | None) -> str:
    return (value or "").strip()


def _control_signature(ctrl) -> dict:
    info = getattr(ctrl, "element_info", None)
    return {
        "control_type": _safe_name(getattr(info, "control_type", "")),
        "automation_id": _safe_name(getattr(info, "automation_id", "")),
        "class_name": _safe_name(getattr(info, "class_name", "")),
        "name": _safe_name(getattr(info, "name", "")),
    }


def _match_score(ctrl, sig: dict) -> int:
    c = _control_signature(ctrl)
    score = 0
    if sig.get("control_type") and c.get("control_type") == sig.get("control_type"):
        score += 4
    if sig.get("automation_id") and c.get("automation_id") == sig.get("automation_id"):
        score += 5
    if sig.get("class_name") and c.get("class_name") == sig.get("class_name"):
        score += 3
    if sig.get("name") and c.get("name") == sig.get("name"):
        score += 2
    return score


def _load_desktop_profile() -> dict | None:
    global _desktop_profile
    if _desktop_profile is not None:
        return _desktop_profile
    try:
        if os.path.exists(WA_DESKTOP_PROFILE_PATH):
            with open(WA_DESKTOP_PROFILE_PATH, "r", encoding="utf-8") as fh:
                _desktop_profile = json.load(fh)
                return _desktop_profile
    except Exception:
        pass
    return None


def _save_desktop_profile(profile: dict) -> None:
    global _desktop_profile
    try:
        os.makedirs(os.path.dirname(WA_DESKTOP_PROFILE_PATH), exist_ok=True)
        with open(WA_DESKTOP_PROFILE_PATH, "w", encoding="utf-8") as fh:
            json.dump(profile, fh, indent=2)
        _desktop_profile = profile
    except Exception as e:
        log.warning(f"Failed to save WhatsApp desktop profile: {e}")


def _find_by_signature(win, sig: dict | None):
    if not sig:
        return None
    try:
        ctype = sig.get("control_type") or None
        candidates = win.descendants(control_type=ctype) if ctype else win.descendants()
    except Exception:
        return None

    best = None
    best_score = 0
    for c in candidates:
        try:
            if not c.is_visible():
                continue
        except Exception:
            continue
        score = _match_score(c, sig)
        if score > best_score:
            best = c
            best_score = score
    return best if best_score >= 4 else None


def _desktop_get_search_box_sync(win):
    profile = _load_desktop_profile() or {}
    search_sig = (profile.get("search_box") or {}) if isinstance(profile, dict) else {}
    control = _find_by_signature(win, search_sig)
    if control is not None:
        return control

    try:
        edits = [e for e in win.descendants(control_type="Edit") if e.is_visible()]
    except Exception:
        edits = []

    for edit in edits:
        try:
            name = _safe_name(edit.window_text()).lower()
        except Exception:
            name = ""
        if "search" in name or "find" in name:
            return edit

    return edits[0] if edits else None


def _desktop_get_window_sync(timeout_s: int = WA_DESKTOP_OPEN_TIMEOUT_S):
    if not PYWINAUTO_AVAILABLE:
        return None

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            windows = Desktop(backend="uia").windows(title_re=".*WhatsApp.*")
            visible = [w for w in windows if w.is_visible()]
            if visible:
                win = visible[0]
                win.set_focus()
                return win
        except Exception:
            pass
        time.sleep(0.35)
    return None


def _desktop_select_chat_sync(win, contact_name: str) -> tuple[bool, str]:
    try:
        win.set_focus()
        search_box = _desktop_get_search_box_sync(win)
        if search_box is not None:
            search_box.click_input()
        else:
            send_keys("^f")
            time.sleep(0.2)

        send_keys("^a{BACKSPACE}")
        time.sleep(0.15)
        send_keys(literal_keys(contact_name), with_spaces=True, pause=0.01)
        time.sleep(0.3)

        try:
            list_items = [li for li in win.descendants(control_type="ListItem") if li.is_visible()]
            wanted = contact_name.casefold()
            for item in list_items:
                text = _safe_name(item.window_text())
                if text and wanted in text.casefold():
                    item.click_input()
                    time.sleep(0.35)
                    return True, ""
        except Exception:
            pass

        send_keys("{ENTER}")
        time.sleep(0.4)
        return True, ""
    except Exception as e:
        return False, f"Failed to select chat '{contact_name}' in desktop app: {e}"


def _desktop_get_message_box_sync(win):
    profile = _load_desktop_profile() or {}
    compose_sig = (profile.get("compose_box") or {}) if isinstance(profile, dict) else {}
    control = _find_by_signature(win, compose_sig)
    if control is not None:
        return control

    try:
        edits = [e for e in win.descendants(control_type="Edit") if e.is_visible()]
        if not edits:
            return None

        # Prefer visible edit controls that are clearly not the global search box.
        non_search_edits = []
        for edit in edits:
            try:
                name = _safe_name(edit.window_text()).lower()
            except Exception:
                name = ""
            if "search" in name or "find" in name:
                continue
            non_search_edits.append(edit)

        if non_search_edits:
            return non_search_edits[-1]

        return None
    except Exception:
        return None


def _desktop_send_message_sync(contact_name: str, message: str) -> tuple[bool, str]:
    opened, used = open_whatsapp_desktop()
    if not opened:
        return False, "Could not launch WhatsApp Desktop targets."

    win = _desktop_get_window_sync()
    if not win:
        return False, "WhatsApp Desktop did not become available."

    ok, reason = _desktop_select_chat_sync(win, contact_name)
    if not ok:
        return False, reason

    try:
        box = _desktop_get_message_box_sync(win)
        if box is not None:
            box.click_input()
        else:
            # Some WhatsApp Desktop builds do not expose compose as an Edit control.
            # Click the lower message-compose region as a fallback.
            try:
                rect = win.rectangle()
                x = int((rect.left + rect.right) / 2)
                y = int(rect.bottom - 60)
                win.click_input(coords=(x, y))
            except Exception:
                win.set_focus()

        send_keys(literal_keys(message), with_spaces=True, pause=0.005)
        send_keys("{ENTER}")
        return True, f"desktop_target={used}"
    except Exception as e:
        return False, f"Failed to type/send in WhatsApp Desktop (error={e})"


def _desktop_extract_recent_lines_sync(win, limit: int) -> list[str]:
    texts: list[str] = []
    try:
        controls = win.descendants(control_type="Text")
        for c in controls:
            try:
                t = (c.window_text() or "").strip()
            except Exception:
                t = ""
            if not t:
                continue
            if t.lower() in {"search", "type a message", "whatsapp"}:
                continue
            texts.append(t)
    except Exception:
        return []

    # De-duplicate while preserving order to avoid repeated UI labels.
    deduped: list[str] = []
    seen = set()
    for t in texts:
        key = t.casefold()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(t)

    if limit <= 0:
        return deduped
    return deduped[-limit:]


def _desktop_get_chat_history_sync(contact_name: str, limit: int) -> tuple[bool, list[str] | str]:
    opened, _ = open_whatsapp_desktop()
    if not opened:
        return False, "Could not launch WhatsApp Desktop targets."

    win = _desktop_get_window_sync()
    if not win:
        return False, "WhatsApp Desktop did not become available."

    ok, reason = _desktop_select_chat_sync(win, contact_name)
    if not ok:
        return False, reason

    lines = _desktop_extract_recent_lines_sync(win, limit)
    if not lines:
        return False, f"No readable desktop chat lines found for '{contact_name}'."
    return True, lines


def _is_unread_chat_item_name(name: str) -> bool:
    if not name:
        return False
    for pattern in WA_UNREAD_PATTERNS:
        if pattern.search(name):
            return True
    return False


def _desktop_read_unread_sync(max_chats: int = 5) -> list[dict]:
    opened, _ = open_whatsapp_desktop()
    if not opened:
        return []

    win = _desktop_get_window_sync()
    if not win:
        return []

    results: list[dict] = []
    try:
        profile = _load_desktop_profile() or {}
        chat_list_sig = (profile.get("chat_list") or {}) if isinstance(profile, dict) else {}
        chat_list = _find_by_signature(win, chat_list_sig)
        if chat_list is not None:
            items = [i for i in chat_list.descendants(control_type="ListItem") if i.is_visible()]
        else:
            items = [i for i in win.descendants(control_type="ListItem") if i.is_visible()]

        if not items:
            # Fallback: choose the list with the highest number of list items.
            lists = [l for l in win.descendants(control_type="List") if l.is_visible()]
            best = None
            best_count = -1
            for lst in lists:
                try:
                    c = len(lst.descendants(control_type="ListItem"))
                except Exception:
                    c = 0
                if c > best_count:
                    best_count = c
                    best = lst
            if best is not None:
                items = [i for i in best.descendants(control_type="ListItem") if i.is_visible()]
    except Exception:
        return []

    unread_items = []
    for item in items:
        try:
            name = (item.window_text() or "").strip()
        except Exception:
            name = ""
        if _is_unread_chat_item_name(name):
            unread_items.append((item, name))

    for item, name in unread_items[:max_chats]:
        try:
            item.click_input()
            time.sleep(0.35)
            lines = _desktop_extract_recent_lines_sync(win, 1)
            latest = lines[-1] if lines else "(message text unavailable)"
            sender = name.split("\n")[0] if name else "Unknown"
            results.append({"sender": sender, "message": latest})
        except Exception:
            continue

    return results


def _desktop_calibrate_sync(force: bool = False) -> tuple[bool, str]:
    if not PYWINAUTO_AVAILABLE:
        return False, "pywinauto is not available in the environment."

    existing = _load_desktop_profile()
    if existing and not force:
        return True, "Desktop profile already exists."

    opened, used = open_whatsapp_desktop()
    if not opened:
        return False, "Could not launch WhatsApp Desktop targets for calibration."

    win = _desktop_get_window_sync()
    if not win:
        return False, "WhatsApp Desktop window not available for calibration."

    try:
        edits = [e for e in win.descendants(control_type="Edit") if e.is_visible()]
    except Exception:
        edits = []

    search_box = None
    compose_box = None

    for edit in edits:
        try:
            name = _safe_name(edit.window_text()).lower()
        except Exception:
            name = ""

        if search_box is None and ("search" in name or "find" in name):
            search_box = edit
        if "message" in name or "type" in name:
            compose_box = edit

    if search_box is None and edits:
        search_box = edits[0]

    chat_list = None
    max_items = -1
    try:
        lists = [l for l in win.descendants(control_type="List") if l.is_visible()]
    except Exception:
        lists = []

    for lst in lists:
        try:
            count = len(lst.descendants(control_type="ListItem"))
        except Exception:
            count = 0
        if count > max_items:
            max_items = count
            chat_list = lst

    # Try to open any chat so compose controls become visible, then detect compose box.
    try:
        if chat_list is not None:
            chat_items = [i for i in chat_list.descendants(control_type="ListItem") if i.is_visible()]
            if chat_items:
                chat_items[0].click_input()
                time.sleep(0.45)
    except Exception:
        pass

    if compose_box is None:
        compose_box = _desktop_get_message_box_sync(win)

    profile = {
        "created_at": int(time.time()),
        "launch_target": used,
        "window": _control_signature(win),
        "search_box": _control_signature(search_box) if search_box is not None else {},
        "compose_box": _control_signature(compose_box) if compose_box is not None else {},
        "chat_list": _control_signature(chat_list) if chat_list is not None else {},
    }
    _save_desktop_profile(profile)
    return True, "Desktop WhatsApp UI calibration completed and saved."


def _describe_control(ctrl) -> dict:
    if ctrl is None:
        return {
            "found": False,
            "signature": {},
            "window_text": "",
            "rectangle": "",
        }

    rect_text = ""
    try:
        rect_text = str(ctrl.rectangle())
    except Exception:
        rect_text = ""

    text = ""
    try:
        text = _safe_name(ctrl.window_text())
    except Exception:
        text = ""

    return {
        "found": True,
        "signature": _control_signature(ctrl),
        "window_text": text,
        "rectangle": rect_text,
    }


def _desktop_collect_diagnostics_sync() -> tuple[bool, dict | str]:
    if not PYWINAUTO_AVAILABLE:
        return False, "pywinauto is not available in the environment."

    opened, used = open_whatsapp_desktop()
    if not opened:
        return False, "Could not launch WhatsApp Desktop targets for diagnostics."

    win = _desktop_get_window_sync()
    if not win:
        return False, "WhatsApp Desktop window not available for diagnostics."

    profile = _load_desktop_profile() or {}
    search_ctrl = _desktop_get_search_box_sync(win)
    compose_ctrl = _desktop_get_message_box_sync(win)

    chat_list_sig = (profile.get("chat_list") or {}) if isinstance(profile, dict) else {}
    chat_list_ctrl = _find_by_signature(win, chat_list_sig) if chat_list_sig else None
    if chat_list_ctrl is None:
        try:
            lists = [l for l in win.descendants(control_type="List") if l.is_visible()]
            best = None
            best_count = -1
            for lst in lists:
                try:
                    count = len(lst.descendants(control_type="ListItem"))
                except Exception:
                    count = 0
                if count > best_count:
                    best_count = count
                    best = lst
            chat_list_ctrl = best
        except Exception:
            chat_list_ctrl = None

    chat_item_count = 0
    try:
        if chat_list_ctrl is not None:
            chat_item_count = len(chat_list_ctrl.descendants(control_type="ListItem"))
    except Exception:
        chat_item_count = 0

    payload = {
        "launch_target": used,
        "profile_path": WA_DESKTOP_PROFILE_PATH,
        "profile_loaded": bool(profile),
        "window": _describe_control(win),
        "matched_search_box": _describe_control(search_ctrl),
        "matched_compose_box": _describe_control(compose_ctrl),
        "matched_chat_list": _describe_control(chat_list_ctrl),
        "matched_chat_list_item_count": chat_item_count,
    }
    return True, payload


@function_tool()
async def calibrate_whatsapp_desktop_ui(context: RunContext, force: bool = False) -> str:  # type: ignore
    """
    Calibrate WhatsApp Desktop UI controls for pywinauto automation.

    Args:
        force: If True, regenerate profile even when one already exists.
    """
    ok, message = await asyncio.to_thread(_desktop_calibrate_sync, force)
    return message if ok else f"Calibration failed: {message}"


@function_tool()
async def diagnose_whatsapp_desktop_ui(context: RunContext, dummy: str = "") -> str:  # type: ignore
    """
    Inspect current WhatsApp Desktop UI matches used by pywinauto automation.
    Returns control signatures for window, search box, compose box, and chat list.
    """
    ok, payload = await asyncio.to_thread(_desktop_collect_diagnostics_sync)
    if not ok:
        return f"Desktop UI diagnostics failed: {payload}"
    return json.dumps(payload, indent=2)


async def _is_page_alive() -> bool:
    """Check if the current WhatsApp page/context is still usable."""
    global _whatsapp_page, _whatsapp_context
    if _whatsapp_page is None or _whatsapp_context is None:
        return False
    try:
        # A lightweight probe: if the page is closed this will throw
        await _whatsapp_page.evaluate("() => document.title")
        return True
    except Exception:
        return False


async def _recover_page_from_context() -> Page | None:
    """Try to recover an already-open WhatsApp page from persistent context."""
    global _whatsapp_page, _whatsapp_context
    if _whatsapp_context is None:
        return None

    try:
        for p in _whatsapp_context.pages:
            if p.is_closed():
                continue
            url = p.url or ""
            if "web.whatsapp.com" in url:
                _whatsapp_page = p
                return _whatsapp_page

        # No WhatsApp tab found, reuse context by opening one tab.
        _whatsapp_page = await _whatsapp_context.new_page()
        await _whatsapp_page.goto("https://web.whatsapp.com/")
        await _whatsapp_page.wait_for_selector('div[id="pane-side"]', timeout=WA_MED_TIMEOUT_MS)
        return _whatsapp_page
    except Exception:
        return None


async def _cleanup_whatsapp():
    """Safely tear down stale Playwright resources."""
    global _whatsapp_page, _whatsapp_context, _whatsapp_engine
    log.warning("Cleaning up stale WhatsApp browser resources...")
    _whatsapp_page = None
    try:
        if _whatsapp_context:
            await _whatsapp_context.close()
    except Exception:
        pass
    _whatsapp_context = None
    try:
        if _whatsapp_engine:
            await _whatsapp_engine.stop()
    except Exception:
        pass
    _whatsapp_engine = None

async def _ensure_whatsapp() -> Page | None:
    """Ensure a live WhatsApp page exists, reconnecting if needed."""
    global _whatsapp_page
    if await _is_page_alive():
        return _whatsapp_page

    recovered = await _recover_page_from_context()
    if recovered and await _is_page_alive():
        return recovered

    # Page is dead or missing: clean up and reinitialize
    await _cleanup_whatsapp()
    return await init_whatsapp()


async def _find_first_visible(page: Page, selectors: list[str], timeout_ms: int = WA_SHORT_TIMEOUT_MS):
    """Find the first visible locator from a list of CSS selectors."""
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            await loc.wait_for(state="visible", timeout=timeout_ms)
            return loc
        except Exception:
            continue
    return None


async def _clear_editable(page: Page, locator) -> None:
    """Reliably clear contenteditable fields across WhatsApp UI variants."""
    await locator.click(timeout=WA_SHORT_TIMEOUT_MS)
    try:
        await locator.fill("", timeout=WA_SHORT_TIMEOUT_MS)
        return
    except Exception:
        pass

    # Keyboard fallback when fill/clear is flaky on contenteditable.
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")


async def _open_chat_by_contact(page: Page, contact_name: str) -> tuple[bool, str]:
    """Search and open a chat by name. Several selectors are tried because WhatsApp Web markup changes often."""
    search_box = await _find_first_visible(page, WA_SEARCH_SELECTORS)
    if not search_box:
        return False, "Failed to locate WhatsApp search input."

    await _clear_editable(page, search_box)
    await search_box.fill(contact_name, timeout=WA_SHORT_TIMEOUT_MS)
    await page.wait_for_timeout(900)

    # Click the exact result rather than pressing Enter, which can pick a
    # stale chat. The name is quoted so it cannot break out of the selector.
    quoted = json.dumps(contact_name)
    candidate_selectors = [
        f"span[title={quoted}]",
        f"div[title={quoted}]",
        f'#pane-side div[role="listitem"]:has-text({quoted})',
    ]

    for sel in candidate_selectors:
        try:
            candidate = page.locator(sel).first
            await candidate.wait_for(state="visible", timeout=WA_SHORT_TIMEOUT_MS)
            await candidate.click(timeout=WA_SHORT_TIMEOUT_MS)
            await page.wait_for_timeout(600)
            return True, ""
        except Exception:
            continue

    try:
        await search_box.press("Enter", timeout=WA_SHORT_TIMEOUT_MS)
        await page.wait_for_timeout(700)
        return True, ""
    except Exception:
        return False, f"Could not find contact: {contact_name}"


async def init_whatsapp():
    """Initialize Playwright and open WhatsApp Web with persistent storage."""
    global _whatsapp_page, _whatsapp_context, _whatsapp_engine
    if _whatsapp_page and await _is_page_alive():
        return _whatsapp_page

    # If there are stale resources, clean them up first
    if _whatsapp_page or _whatsapp_context or _whatsapp_engine:
        await _cleanup_whatsapp()

    try:
        # Run playwright async
        _whatsapp_engine = await async_playwright().start()
        user_data_dir = os.path.join(os.getcwd(), "whatsapp_data")
        
        # Launch persistent context
        # Headless=False required for first-time QR scan. After auth, session persists.
        _whatsapp_context = await _whatsapp_engine.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            headless=False, 
            channel="chrome"  # Use installed Google Chrome to avoid playwright's media limitations
        )
        
        # Reuse existing WhatsApp tab when possible.
        existing = await _recover_page_from_context()
        if existing:
            _whatsapp_page = existing
            log.info("WhatsApp Web context recovered.")
            return _whatsapp_page

        _whatsapp_page = await _whatsapp_context.new_page()
        await _whatsapp_page.goto("https://web.whatsapp.com/")
        log.info("WhatsApp Web opened. Waiting for login/QR scan...")
        
        # Wait up to 60 seconds for the chat list side panel (indicates successful login)
        await _whatsapp_page.wait_for_selector('div[id="pane-side"]', timeout=60000)
        log.info("WhatsApp Web authenticated!")
        return _whatsapp_page
    except Exception as e:
        log.error(f"Failed to initialize WhatsApp Web: {e}")
        await _cleanup_whatsapp()
        return None


@function_tool()
async def send_whatsapp_message(
    context: RunContext,  # type: ignore
    contact_name: str,
    message: str,
    confirmation: Optional[str] = None,
) -> str:
    """
    Send a WhatsApp message to a contact or group. Use it only when the user
    dictates a message; read it back and get their approval before calling.
    Args:
        contact_name: The exact name of the contact as saved in the phone.
        message: The text message to send.
        confirmation: Required. Must match the configured confirmation phrase.
    """
    global _whatsapp_page
    refusal = confirmation_error(confirmation, "send WhatsApp message")
    if refusal:
        return refusal
    contact_name = contact_name.strip()
    if not contact_name or len(contact_name) > MAX_CONTACT_LENGTH:
        return "Invalid contact name."
    if not message or len(message) > MAX_MESSAGE_LENGTH:
        return f"Message must be 1 to {MAX_MESSAGE_LENGTH} characters."
    if not _send_limiter.allow():
        return "Rate limit reached: too many WhatsApp messages sent recently."

    async with _whatsapp_lock:
        if _desktop_should_be_primary() and PYWINAUTO_AVAILABLE:
            await asyncio.to_thread(_desktop_calibrate_sync, False)
            ok, detail = await asyncio.to_thread(_desktop_send_message_sync, contact_name, message)
            if ok:
                log.info(f"Sent WhatsApp desktop message to {contact_name}")
                return f"Successfully sent WhatsApp desktop message to {contact_name}."

            if not WA_ALLOW_WEB_FALLBACK and WA_MODE != "web":
                return f"Desktop WhatsApp send failed: {detail}"

            log.warning(f"Desktop WhatsApp send failed, using web fallback: {detail}")

        _whatsapp_page = await _ensure_whatsapp()
        if not _whatsapp_page:
            return "Failed to connect to WhatsApp."

        try:
            opened, reason = await _open_chat_by_contact(_whatsapp_page, contact_name)
            if not opened:
                return reason

            # Type message
            message_box = await _find_first_visible(_whatsapp_page, WA_MESSAGE_SELECTORS)
            if not message_box:
                return "Failed to locate WhatsApp message input box."

            await message_box.click(timeout=WA_SHORT_TIMEOUT_MS)
            await message_box.fill(message, timeout=WA_SHORT_TIMEOUT_MS)
            await _whatsapp_page.wait_for_timeout(300)
            
            # Press Enter to send
            await message_box.press("Enter", timeout=WA_SHORT_TIMEOUT_MS)
            log.info(f"Sent WhatsApp message to {contact_name}")
            
            # Press Escape to close chat and reset search
            await _whatsapp_page.keyboard.press("Escape")
            return f"Successfully sent WhatsApp message to {contact_name}."
        except Exception as e:
            log.error(f"Error sending WhatsApp: {e}")
            # If the error is due to a closed page, mark for reconnect next time
            if "closed" in str(e).lower():
                await _cleanup_whatsapp()
            return f"Failed to send message: {str(e)}"


async def check_new_messages():
    """Background task to check for unread messages."""
    global _whatsapp_page
    async with _whatsapp_lock:
        if not await _is_page_alive():
            return []

        new_messages = []
        try:
            unread_chat_rows = None
            unread_count = 0
            for sel in WA_UNREAD_ROW_SELECTORS:
                rows = _whatsapp_page.locator(sel)
                count = await rows.count()
                if count > 0:
                    unread_chat_rows = rows
                    unread_count = count
                    break

            if unread_chat_rows is None or unread_count == 0:
                return []

            for i in range(min(unread_count, 5)):  # Limit to top 5 to avoid long hangs
                try:
                    row = unread_chat_rows.nth(i)
                    await row.click(timeout=WA_SHORT_TIMEOUT_MS)
                    await _whatsapp_page.wait_for_timeout(600)
                    
                    header = _whatsapp_page.locator('header')
                    sender_element = header.locator('span[dir="auto"]').first
                    sender = await sender_element.inner_text() if await sender_element.count() > 0 else "Unknown"
                    
                    # Fetch only the truly NEW messages in this chat
                    messages = await _whatsapp_page.locator('div.message-in span.selectable-text').all()
                    if messages:
                        latest_msg = await messages[-1].inner_text()
                        new_messages.append({"sender": sender, "message": latest_msg})
                    
                    await _whatsapp_page.keyboard.press("Escape")
                except Exception as inner_e:
                    log.error(f"Error parsing unread chat: {inner_e}")
                    continue
        except Exception as e:
            if "closed" in str(e).lower():
                await _cleanup_whatsapp()
            
        return new_messages

@function_tool()
async def get_chat_history(context: RunContext, contact_name: str, limit: int = 5) -> str:
    """
    Search for a contact and read their recent message history (including already read ones).
    Args:
        contact_name: The name of the contact.
        limit: Number of recent messages to retrieve.
    """
    global _whatsapp_page
    async with _whatsapp_lock:
        if _desktop_should_be_primary() and PYWINAUTO_AVAILABLE:
            await asyncio.to_thread(_desktop_calibrate_sync, False)
            ok, lines_or_err = await asyncio.to_thread(_desktop_get_chat_history_sync, contact_name, limit)
            if ok:
                lines = lines_or_err if isinstance(lines_or_err, list) else []
                formatted = "\n".join(f"[{contact_name}]: {line}" for line in lines)
                return f"Recent desktop history with {contact_name}:\n" + untrusted("whatsapp", formatted)

            if not WA_ALLOW_WEB_FALLBACK and WA_MODE != "web":
                return f"Desktop WhatsApp history failed: {lines_or_err}"

            log.warning(f"Desktop chat history failed, using web fallback: {lines_or_err}")

        _whatsapp_page = await _ensure_whatsapp()
        if not _whatsapp_page:
            return "Failed to connect to WhatsApp."

        try:
            # 1. Search for contact and open chat
            opened, reason = await _open_chat_by_contact(_whatsapp_page, contact_name)
            if not opened:
                return reason

            # 2. Get message elements
            # Both incoming (.message-in) and outgoing (.message-out)
            msg_selector = 'div[class*="message-in"], div[class*="message-out"]'
            message_elements = await _whatsapp_page.locator(msg_selector).all()
            
            if not message_elements:
                return f"No messages found in the chat with '{contact_name}'."

            # Take the last 'limit' messages
            recent_elements = message_elements[-limit:]
            history = []
            
            for el in recent_elements:
                try:
                    role = "You" if "message-out" in (await el.get_attribute("class") or "") else contact_name
                    text_el = el.locator('span.selectable-text')
                    if await text_el.count() > 0:
                        content = await text_el.first.inner_text()
                        history.append(f"[{role}]: {content}")
                except Exception:
                    continue

            await _whatsapp_page.keyboard.press("Escape")
            
            if not history:
                return f"Could not extract text from messages in '{contact_name}'."
                
            return f"Recent history with {contact_name}:\n" + untrusted("whatsapp", "\n".join(history))
            
        except Exception as e:
            if "closed" in str(e).lower():
                await _cleanup_whatsapp()
            try:
                if _whatsapp_page:
                    await _whatsapp_page.keyboard.press("Escape")
            except Exception:
                pass
            return f"Failed to retrieve history for {contact_name}: {str(e)}"

@function_tool()
async def read_whatsapp_messages(context: RunContext, dummy: str = "") -> str:  # type: ignore
    """
    Check WhatsApp for any new, unread messages.
    Use this when the user asks you to "check my WhatsApp" or "read my messages".
    """
    global _whatsapp_page
    async with _whatsapp_lock:
        if _desktop_should_be_primary() and PYWINAUTO_AVAILABLE:
            await asyncio.to_thread(_desktop_calibrate_sync, False)
            messages = await asyncio.to_thread(_desktop_read_unread_sync, 5)
            if messages:
                return "Here are your unread WhatsApp desktop messages:\n" + _format_unread(messages)

            if not WA_ALLOW_WEB_FALLBACK and WA_MODE != "web":
                return "No unread WhatsApp desktop messages found (or desktop unread scan is unavailable)."

        _whatsapp_page = await _ensure_whatsapp()
    if not _whatsapp_page:
        return "Failed to connect to WhatsApp."
        
    messages = await check_new_messages()
    if not messages:
        return "You have no new unread messages on WhatsApp."
        
    return "Here are your unread WhatsApp messages:\n" + _format_unread(messages)


def _format_unread(messages: list[dict]) -> str:
    return untrusted("whatsapp", "\n".join(f"- From {m['sender']}: {m['message']}" for m in messages))
