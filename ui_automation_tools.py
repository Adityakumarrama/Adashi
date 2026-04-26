import logging
import asyncio
import re
from typing import Optional
from livekit.agents import function_tool, RunContext

try:
    from pywinauto import Desktop, Application
    from pywinauto.findwindows import ElementNotFoundError
    PYWINAUTO_AVAILABLE = True
except ImportError:
    PYWINAUTO_AVAILABLE = False

try:
    from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

_playwright = None
_playwright_browser = None
_playwright_context = None
_playwright_page = None
_playwright_lock = asyncio.Lock()

# Safety Blacklist - Prevent the AI from interacting with sensitive or destructive interfaces
RESTRICTED_WINDOWS = [
    "task manager",
    "command prompt",
    "windows powershell",
    "settings",
    "registry editor",
    "administrator", # Usually catches elevated prompts
]

def is_safe_window(title: str) -> bool:
    title_lower = title.lower()
    for restricted in RESTRICTED_WINDOWS:
        if restricted in title_lower:
            return False
    return True


async def _ensure_browser_page():
    global _playwright, _playwright_browser, _playwright_context, _playwright_page

    if not PLAYWRIGHT_AVAILABLE:
        raise RuntimeError("Browser automation is unavailable — playwright is not installed.")

    async with _playwright_lock:
        if _playwright_page is not None:
            return _playwright_page

        _playwright = await async_playwright().start()
        _playwright_browser = await _playwright.chromium.launch(headless=False)
        _playwright_context = await _playwright_browser.new_context(viewport={"width": 1400, "height": 900})
        _playwright_page = await _playwright_context.new_page()
        return _playwright_page

@function_tool()
async def list_active_windows(context: RunContext, dummy: str = "") -> str: # type: ignore
    """
    List all active, visible window titles currently open on the Windows desktop.
    Use this to find the exact title of an application before inspecting its UI.
    """
    if not PYWINAUTO_AVAILABLE:
        return "UI automation is unavailable — pywinauto is not installed."
        
    def _get_windows():
        windows = Desktop(backend="uia").windows(visible_only=True)
        return [w.window_text() for w in windows if w.window_text()]

    try:
        titles = await asyncio.to_thread(_get_windows)
        if not titles:
            return "No active windows found."
        
        safe_titles = [t for t in titles if is_safe_window(t)]
        
        logging.info(f"Listed {len(safe_titles)} active windows.")
        return "Active Windows:\n- " + "\n- ".join(safe_titles)
    except Exception as e:
        logging.error(f"Error listing windows: {e}")
        return f"Failed to list windows: {str(e)}"


@function_tool()
async def inspect_active_window(context: RunContext, max_elements: int = 60) -> str:  # type: ignore
    """
    Inspect the currently focused window and return visible interactive elements.
    This is the fastest way to understand what is on the user's screen right now.
    """
    if not PYWINAUTO_AVAILABLE:
        return "UI automation is unavailable — pywinauto is not installed."

    def _inspect_active() -> str:
        try:
            win = Desktop(backend="uia").active_window()
            title = win.window_text() or "(untitled window)"

            controls = win.descendants()
            elements = []
            for c in controls:
                try:
                    if not c.is_visible() or not c.is_enabled():
                        continue
                except Exception:
                    continue

                ctype = c.element_info.control_type
                if ctype not in {"Button", "Edit", "MenuItem", "TabItem", "Hyperlink", "ListItem", "TreeItem", "Document"}:
                    continue

                text = c.window_text() or c.element_info.auto_id
                if text:
                    elements.append(f"[{ctype}] {text}")

            seen = set()
            unique = []
            for e in elements:
                if e not in seen:
                    unique.append(e)
                    seen.add(e)

            preview = unique[:max(10, min(max_elements, 120))]
            if not preview:
                return f"Active window: {title}\nNo visible interactive elements were detected."

            return f"Active window: {title}\nVisible interactive elements:\n- " + "\n- ".join(preview)
        except Exception as e:
            return f"Failed to inspect active window: {str(e)}"

    return await asyncio.to_thread(_inspect_active)


@function_tool()
async def inspect_window_ui(context: RunContext, window_title: str) -> str: # type: ignore
    """
    Inspect the UI of a specific window and return a simplified list of interactive elements.
    Args:
        window_title: The exact title of the window (use list_active_windows to find this).
    """
    if not PYWINAUTO_AVAILABLE:
        return "UI automation is unavailable."
        
    if not is_safe_window(window_title):
        return f"Access to '{window_title}' is restricted for safety reasons."

    def _inspect():
        try:
            # Connect to the app based on a fuzzy title match
            app = Application(backend="uia").connect(title_re=f".*{re.escape(window_title)}.*", timeout=2)
            dlg = app.top_window()
            
            # Performance Optimization: Use a single traversal to find all common interactive types
            # instead of calling .descendants() 4 separate times.
            interesting_types = ["Button", "Edit", "TabItem", "MenuItem", "Hyperlink"]
            controls = []
            for ct in interesting_types:
                controls.extend(dlg.descendants(control_type=ct))
                       
            elements = []
            for c in controls:
                # Filter for visible and enabled elements only to reduce noise
                try:
                    if not c.is_visible() or not c.is_enabled():
                        continue
                except Exception:
                    continue

                text = c.window_text()
                # Fallback to Automation ID if text is empty
                if not text:
                    text = c.element_info.auto_id
                if text:
                    elements.append(f"[{c.element_info.control_type}] {text}")
            
            # Deduplicate while preserving order
            seen = set()
            unique_elements = []
            for e in elements:
                if e not in seen:
                    unique_elements.append(e)
                    seen.add(e)
                    
            if not unique_elements:
                return f"Could not find any standard buttons or edit fields in '{window_title}'."
                
            logging.info(f"Inspected UI for '{window_title}'.")
            return f"UI Elements in '{window_title}':\n- " + "\n- ".join(unique_elements[:50])
        except ElementNotFoundError:
            return f"Could not find any window matching '{window_title}'."
        except Exception as e:
            return f"Error connecting to window: {str(e)}"

    return await asyncio.to_thread(_inspect)


@function_tool()
async def interact_with_ui(context: RunContext, window_title: str, control_name: str, action: str, text_input: Optional[str] = None) -> str: # type: ignore
    """
    Perform an action on a specific UI element inside a window.
    Args:
        window_title: The title of the window.
        control_name: The text or name of the control (found via inspect_window_ui).
        action: The action to perform ("click" or "type").
        text_input: The text to type (only applied if action="type").
    """
    if not PYWINAUTO_AVAILABLE:
        return "UI automation is unavailable."
        
    if not is_safe_window(window_title):
        return f"Access to '{window_title}' is restricted for safety reasons."
        
    action = action.lower()
    if action not in ["click", "type"]:
        return "Invalid action. Use 'click' or 'type'."

    def _interact():
        try:
            app = Application(backend="uia").connect(title_re=f".*{re.escape(window_title)}.*", timeout=2)
            dlg = app.top_window()
            
            # Bring window to front
            dlg.set_focus()
            
            # Find the control using fuzzy matching on title or auto_id
            if not control_name:
                # If no control name is provided, target the main window itself
                control = dlg
            else:
                try:
                    # Optimized child window search with strict timeout
                    control = dlg.child_window(title_re=f".*{re.escape(control_name)}.*", control_type="Button")
                    if not control.exists():
                        control = dlg.child_window(title_re=f".*{re.escape(control_name)}.*", control_type="Edit")
                    
                    control.wait("exists", timeout=1.5)
                except Exception:
                    try:
                        control = dlg.child_window(auto_id=control_name)
                        control.wait("exists", timeout=1.0)
                    except Exception:
                        return f"Could not find control '{control_name}' in window '{window_title}'. Try inspecting the UI again."
                
            if action == "click":
                # Try UIA invoke pattern first, fallback to generic click
                try:
                    control.invoke()
                except Exception:
                    control.click_input()
                logging.info(f"Clicked '{control_name}' in '{window_title}'")
                return f"Successfully clicked '{control_name}'."
                
            elif action == "type":
                if not text_input:
                    return "You must provide text_input for the 'type' action."
                control.set_focus()
                
                # Try instant programmatic text injection first to prevent keystroke stutter/lag
                try:
                    if hasattr(control, 'set_text'):
                        control.set_text(text_input)
                    elif hasattr(control, 'set_window_text'):
                        control.set_window_text(text_input)
                    else:
                        raise AttributeError("No instant text method")
                except Exception:
                    # Fallback to emulating physical keystrokes (with pauses to prevent duplicate chars)
                    control.type_keys(text_input, with_spaces=True, set_foreground=False, pause=0.01)
                    
                logging.info(f"Typed into '{control_name}' in '{window_title}'")
                return f"Successfully typed '{text_input}' into '{control_name}'."
                
        except Exception as e:
            return f"Failed to interact with '{control_name}': {str(e)}"

    return await asyncio.to_thread(_interact)


@function_tool()
async def browse_open_url(context: RunContext, url: str) -> str:  # type: ignore
    """
    Open a URL in an automated browser session and wait until the page is ready.
    """
    try:
        page = await _ensure_browser_page()
        target = url.strip()
        if not target.startswith("http://") and not target.startswith("https://"):
            target = "https://" + target

        await page.goto(target, wait_until="domcontentloaded", timeout=30000)
        title = await page.title()
        logging.info(f"Opened URL in automation browser: {target}")
        return f"Opened {target}. Page title: {title}"
    except PlaywrightTimeoutError:
        return f"Timed out while opening {url}."
    except Exception as e:
        return f"Failed to open URL: {str(e)}"


@function_tool()
async def browse_snapshot(context: RunContext, max_chars: int = 3000) -> str:  # type: ignore
    """
    Capture a readable text snapshot of the current automated browser page.
    Use this to let Adashi understand what is visible on a website.
    """
    try:
        page = await _ensure_browser_page()
        title = await page.title()
        url = page.url

        content = await page.evaluate(
            """
            () => {
                const main = document.querySelector('main, article, [role="main"]') || document.body;
                return (main?.innerText || '').replace(/\\s+/g, ' ').trim();
            }
            """
        )

        trimmed = (content or "").strip()
        if not trimmed:
            return f"Page loaded ({title}) but no readable text snapshot was found. URL: {url}"

        if max_chars < 300:
            max_chars = 300
        if max_chars > 12000:
            max_chars = 12000

        return f"Page: {title}\nURL: {url}\nSnapshot:\n{trimmed[:max_chars]}"
    except Exception as e:
        return f"Failed to capture browser snapshot: {str(e)}"


@function_tool()
async def browse_click(context: RunContext, selector: str) -> str:  # type: ignore
    """
    Click an element on the current automated browser page using a CSS selector.
    """
    try:
        page = await _ensure_browser_page()
        await page.click(selector, timeout=10000)
        await page.wait_for_timeout(300)
        return f"Clicked element: {selector}"
    except PlaywrightTimeoutError:
        return f"Could not find clickable element for selector: {selector}"
    except Exception as e:
        return f"Failed to click selector '{selector}': {str(e)}"


@function_tool()
async def browse_type(context: RunContext, selector: str, text: str, press_enter: bool = False) -> str:  # type: ignore
    """
    Type into an input/textarea on the current automated browser page.
    """
    try:
        page = await _ensure_browser_page()
        await page.fill(selector, text, timeout=10000)
        if press_enter:
            await page.press(selector, "Enter", timeout=5000)
        return f"Typed text into {selector}."
    except PlaywrightTimeoutError:
        return f"Could not locate input selector: {selector}"
    except Exception as e:
        return f"Failed to type into '{selector}': {str(e)}"
