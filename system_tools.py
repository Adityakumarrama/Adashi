import logging
import os
import subprocess
import ctypes
import datetime
import difflib
from livekit.agents import function_tool, RunContext
from typing import Optional
import asyncio

REQUIRE_CONFIRMATION = os.getenv("ADASHI_REQUIRE_CONFIRMATION", "1").lower() in {"1", "true", "yes", "on"}
CONFIRM_PHRASE = os.getenv("ADASHI_CONFIRM_PHRASE", "CONFIRM")
ALLOW_WHATSAPP_WEB_FALLBACK = os.getenv("ADASHI_ALLOW_WHATSAPP_WEB_FALLBACK", "0").lower() in {"1", "true", "yes", "on"}


def _validate_confirmation(confirmation: Optional[str], action_name: str) -> Optional[str]:
    if not REQUIRE_CONFIRMATION:
        return None
    if confirmation != CONFIRM_PHRASE:
        return (
            f"Safety check: '{action_name}' requires explicit confirmation. "
            f"Repeat the tool call with confirmation='{CONFIRM_PHRASE}'."
        )
    return None

# ── Optional dependency imports ──────────────────────────────────────
try:
    import pyautogui
    from pywinauto import Desktop
    pyautogui.FAILSAFE = False  # Disable fail-safe for headless/server use
    PYAUTOGUI_AVAILABLE = True
except ImportError:
    PYAUTOGUI_AVAILABLE = False

try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False

try:
    import screen_brightness_control as sbc
    SBC_AVAILABLE = True
except ImportError:
    SBC_AVAILABLE = False


# ── Windows app name → executable mapping ────────────────────────────
APP_MAP = {
    # Browsers
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "firefox": "firefox.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "brave": "brave.exe",
    
    # Utilities
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "file explorer": "explorer.exe",
    "explorer": "explorer.exe",
    "task manager": "taskmgr.exe",
    "paint": "mspaint.exe",
    "snipping tool": "snippingtool.exe",
    
    # Office / Work
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "outlook": "outlook.exe",
    "teams": "msteams.exe",
    "vs code": "code.exe",
    "vscode": "code.exe",
    
    # Terminals
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "terminal": "wt.exe",
    
    # Media/Social
    "spotify": "spotify.exe",
    "youtube music": "https://music.youtube.com/",
    "yt music": "https://music.youtube.com/",
    "discord": "discord.exe",
    "vlc": "vlc.exe",
    "whatsapp": "whatsapp.exe",
    
    # Windows Settings (URI schemes)
    "settings": "ms-settings:",
    "store": "ms-windows-store:",
}


def _open_whatsapp_desktop() -> tuple[bool, str]:
    """Try common and discovered WhatsApp Desktop launch targets on Windows."""

    discovered_app_id = ""
    try:
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "$app = Get-StartApps | Where-Object { $_.Name -like '*WhatsApp*' } | Select-Object -First 1 AppID; if ($app) { $app.AppID }",
            ],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        discovered_app_id = (result.stdout or "").strip()
    except Exception:
        discovered_app_id = ""

    candidates = []
    if discovered_app_id:
        candidates.append(f"shell:AppsFolder\\{discovered_app_id}")

    candidates.extend([
        # Microsoft Store package moniker (common default)
        "shell:AppsFolder\\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
        # Protocol handler for desktop app, when registered
        "whatsapp:",
        # Classic/local install path
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "WhatsApp", "WhatsApp.exe"),
    ])

    for target in candidates:
        try:
            if target.endswith("WhatsApp.exe") and not os.path.exists(target):
                continue

            if target.startswith("shell:AppsFolder"):
                # Explorer launch is more reliable for Store app identifiers.
                subprocess.Popen(
                    ["explorer.exe", target],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                os.startfile(target)

            return True, target
        except Exception:
            continue

    return False, ""


# ═══════════════════════════════════════════════════════════════════════
#  1. OPEN APPLICATION
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def open_application(
    context: RunContext,  # type: ignore
    app_name: str,
) -> str:
    """
    Open an application on the user's Windows computer by name.

    Args:
        app_name: The name of the application to open (e.g. "Chrome", "Notepad", "Calculator", "Spotify").
    """
    try:
        app_key = app_name.lower().strip()

        if app_key in {"whatsapp", "whats app", "whatsapp desktop", "whatsapp app"}:
            opened, target = _open_whatsapp_desktop()
            if opened:
                logging.info(f"Opened application: {app_name} ({target})")
                return "Successfully opened WhatsApp Desktop."

            if ALLOW_WHATSAPP_WEB_FALLBACK:
                os.startfile("https://web.whatsapp.com/")
                logging.info("Opened WhatsApp Web fallback after desktop launch attempts failed.")
                return "WhatsApp Desktop wasn't launchable, so I opened WhatsApp Web as fallback."

            return (
                "Could not launch WhatsApp Desktop. "
                "Web fallback is disabled. Enable ADASHI_ALLOW_WHATSAPP_WEB_FALLBACK=1 to allow browser fallback."
            )

        executable = APP_MAP.get(app_key)

        if not executable:
            # Fuzzy match for existing mappings
            matches = difflib.get_close_matches(app_key, APP_MAP.keys(), n=1, cutoff=0.6)
            if matches:
                suggested = matches[0]
                return f"I couldn't find an application named '{app_name}'. Did you mean '{suggested}'? Try asking to open '{suggested}' instead."
            
            # If no fuzzy match, try to use the name as the executable directly
            executable = app_key

        # Uses native Windows ShellExecute bindings to search App Paths registry perfectly
        os.startfile(executable)

        logging.info(f"Opened application: {app_name} ({executable})")
        return f"Successfully opened {app_name}."
    except Exception as e:
        logging.error(f"Error opening {app_name}: {e}")
        return f"Failed to open {app_name}: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  2. CLOSE APPLICATION
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def close_application(
    context: RunContext,  # type: ignore
    app_name: str,
    confirmation: Optional[str] = None,
) -> str:
    """
    Close a running application on the user's Windows computer.

    Args:
        app_name: The name of the application to close (e.g. "Chrome", "Notepad").
        confirmation: Required for safety. Must match configured confirmation phrase.
    """
    confirmation_error = _validate_confirmation(confirmation, "close application")
    if confirmation_error:
        return confirmation_error

    try:
        app_key = app_name.lower().strip()
        executable = APP_MAP.get(app_key, app_key)

        # Ensure .exe extension for taskkill
        if not executable.endswith(".exe"):
            executable += ".exe"

        process = await asyncio.create_subprocess_exec(
            "taskkill", "/F", "/IM", executable,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        stdout, stderr = await process.communicate()

        if process.returncode == 0:
            logging.info(f"Closed application: {app_name}")
            return f"Successfully closed {app_name}."
        else:
            return f"Could not close {app_name}. It may not be running."
    except Exception as e:
        logging.error(f"Error closing {app_name}: {e}")
        return f"Failed to close {app_name}: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  3. TAKE SCREENSHOT
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def take_screenshot(
    context: RunContext, dummy: str = "" # type: ignore
) -> str:
    """
    Take a screenshot of the user's entire screen and save it to the Pictures/Screenshots folder.
    """
    if not PYAUTOGUI_AVAILABLE:
        return "Screenshot feature is unavailable — pyautogui is not installed."

    try:
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshots_dir = os.path.join(
            os.path.expanduser("~"), "Pictures", "Screenshots"
        )
        os.makedirs(screenshots_dir, exist_ok=True)
        filepath = os.path.join(screenshots_dir, f"adashi_{timestamp}.png")

        screenshot = await asyncio.to_thread(pyautogui.screenshot)
        await asyncio.to_thread(screenshot.save, filepath)

        logging.info(f"Screenshot saved: {filepath}")
        return f"Screenshot captured and saved to {filepath}."
    except Exception as e:
        logging.error(f"Error taking screenshot: {e}")
        return f"Failed to take screenshot: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  3.1. GET FOCUSED WINDOW SCREENSHOT
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def get_focused_window_screenshot(
    context: RunContext, dummy: str = "" # type: ignore
) -> str:
    """
    Take a high-quality screenshot of ONLY the currently active/focused window.
    Use this when you need to read small text or UI elements in a specific app (like VS Code or a browser).
    """
    if not PYAUTOGUI_AVAILABLE:
        return "Screenshot feature is unavailable — dependencies not installed."

    try:
        # Use pywinauto to find the active window
        active_window = await asyncio.to_thread(lambda: Desktop(backend="uia").active_window())
        if not active_window:
            return "Could not identify an active window."
            
        rect = await asyncio.to_thread(active_window.rectangle)
        
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshots_dir = os.path.join(
            os.path.expanduser("~"), "Pictures", "Screenshots"
        )
        os.makedirs(screenshots_dir, exist_ok=True)
        filepath = os.path.join(screenshots_dir, f"focused_{timestamp}.png")

        # Capture only the region of the active window
        screenshot = await asyncio.to_thread(pyautogui.screenshot, region=(rect.left, rect.top, rect.width(), rect.height()))
        await asyncio.to_thread(screenshot.save, filepath)

        logging.info(f"Focused screenshot saved: {filepath}")
        return f"Captured focused screenshot of the active window and saved to {filepath}."
    except Exception as e:
        logging.error(f"Error taking focused screenshot: {e}")
        return f"Failed to take focused screenshot: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  4. CONTROL VOLUME
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def control_volume(
    context: RunContext,  # type: ignore
    action: str,
) -> str:
    """
    Control the system volume on the user's Windows computer.

    Args:
        action: What to do — "up" (increase ~10%), "down" (decrease ~10%),
                "mute" (toggle mute), "max" (set to 100%), or "min" (set to 0%).
    """
    if not PYAUTOGUI_AVAILABLE:
        return "Volume control is unavailable — pyautogui is not installed."

    try:
        action = action.lower().strip()

        if action == "up":
            await asyncio.to_thread(lambda: [pyautogui.press("volumeup") for _ in range(5)])
            return "Volume increased by ~10%."

        elif action == "down":
            await asyncio.to_thread(lambda: [pyautogui.press("volumedown") for _ in range(5)])
            return "Volume decreased by ~10%."

        elif action == "mute":
            await asyncio.to_thread(pyautogui.press, "volumemute")
            return "Volume muted (or unmuted if already muted)."

        elif action == "max":
            await asyncio.to_thread(lambda: [pyautogui.press("volumeup") for _ in range(50)])
            return "Volume set to maximum."

        elif action == "min":
            await asyncio.to_thread(lambda: [pyautogui.press("volumedown") for _ in range(50)])
            return "Volume set to minimum."

        else:
            return "Invalid action. Use: 'up', 'down', 'mute', 'max', or 'min'."

    except Exception as e:
        logging.error(f"Error controlling volume: {e}")
        return f"Failed to control volume: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  5. SYSTEM INFO
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def get_system_info(
    context: RunContext, dummy: str = "" # type: ignore
) -> str:
    """
    Get current system information: CPU usage, RAM usage, disk usage, and battery status.
    """
    if not PSUTIL_AVAILABLE:
        return "System info is unavailable — psutil is not installed."

    try:
        # CPU
        cpu_percent = psutil.cpu_percent(interval=1)
        cpu_count = psutil.cpu_count(logical=True)
        cpu_freq = psutil.cpu_freq()
        freq_str = f" @ {cpu_freq.current:.0f} MHz" if cpu_freq else ""

        # RAM
        ram = psutil.virtual_memory()
        ram_total = round(ram.total / (1024 ** 3), 1)
        ram_used = round(ram.used / (1024 ** 3), 1)

        # Disk (main drive)
        disk = psutil.disk_usage("C:\\")
        disk_total = round(disk.total / (1024 ** 3), 1)
        disk_free = round(disk.free / (1024 ** 3), 1)

        # Battery
        battery = psutil.sensors_battery()
        if battery:
            plug = "Plugged In" if battery.power_plugged else "On Battery"
            battery_str = f"Battery: {battery.percent}% ({plug})"
        else:
            battery_str = "Battery: N/A (Desktop)"

        info = (
            f"CPU: {cpu_percent}% used, {cpu_count} cores{freq_str} | "
            f"RAM: {ram_used}/{ram_total} GB ({ram.percent}%) | "
            f"Disk C: {disk_free} GB free of {disk_total} GB | "
            f"{battery_str}"
        )

        logging.info(f"System info retrieved")
        return info

    except Exception as e:
        logging.error(f"Error getting system info: {e}")
        return f"Failed to get system info: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  6. LOCK SCREEN
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def lock_screen(
    context: RunContext, dummy: str = "", confirmation: Optional[str] = None # type: ignore
) -> str:
    """
    Lock the user's Windows computer screen immediately.
    """
    confirmation_error = _validate_confirmation(confirmation, "lock screen")
    if confirmation_error:
        return confirmation_error

    try:
        ctypes.windll.user32.LockWorkStation()
        logging.info("Screen locked by Adashi")
        return "Your screen has been locked."
    except Exception as e:
        logging.error(f"Error locking screen: {e}")
        return f"Failed to lock screen: {str(e)}"


# ═══════════════════════════════════════════════════════════════════════
#  7. SCREEN BRIGHTNESS
# ═══════════════════════════════════════════════════════════════════════
@function_tool()
async def control_brightness(
    context: RunContext,  # type: ignore
    level: int,
) -> str:
    """
    Set the screen brightness on a Windows laptop or desktop monitor.

    Args:
        level: Brightness percentage from 0 (darkest) to 100 (brightest).
    """
    if not SBC_AVAILABLE:
        return "Brightness control is unavailable — screen-brightness-control is not installed."

    try:
        if not 0 <= level <= 100:
            return "Brightness must be between 0 and 100."

        # SBC handles both laptop (WMI) and desktop (VCP/DDC) automatically
        await asyncio.to_thread(sbc.set_brightness, level)
        
        logging.info(f"Brightness set to {level}% on all supported monitors.")
        return f"Screen brightness set to {level}%."

    except Exception as e:
        logging.error(f"Error setting brightness: {e}")
        return f"Could not set brightness: {str(e)}. This feature requires a monitor that supports DDC/CI or WMI."
