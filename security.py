"""Guards shared by every tool the model can call.

The model is not a trusted caller. Anything it reads (web pages, email,
WhatsApp messages) can carry instructions, so each tool assumes its arguments
may come from an attacker and keeps the damage of a hijacked call small.
"""
import ipaddress
import os
import re
import socket
import time
from collections import deque
from urllib.parse import urlsplit


def env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


CONFIRM_PHRASE = os.getenv("ADASHI_CONFIRM_PHRASE", "CONFIRM")
REQUIRE_CONFIRMATION = env_flag("ADASHI_REQUIRE_CONFIRMATION", True)
ALLOW_PRIVATE_URLS = env_flag("ADASHI_ALLOW_PRIVATE_URLS", False)


def confirmation_error(confirmation: str | None, action: str) -> str | None:
    """Refusal text unless the call carries the confirm phrase, else None.

    The phrase is passed by the model, so this only stops it from acting on
    its own initiative. It is not a defence against a model that has been
    told to pass it; see SECURITY.md.
    """
    if not REQUIRE_CONFIRMATION or confirmation == CONFIRM_PHRASE:
        return None
    return (
        f"'{action}' needs the user's explicit go-ahead. Ask them first, then "
        f"repeat the call with confirmation='{CONFIRM_PHRASE}'."
    )


class RateLimiter:
    """Sliding-window cap on how often one tool may fire."""

    def __init__(self, max_calls: int, window_seconds: float):
        self.max_calls = max_calls
        self.window = window_seconds
        self._calls: deque[float] = deque()

    def allow(self) -> bool:
        now = time.monotonic()
        while self._calls and now - self._calls[0] >= self.window:
            self._calls.popleft()
        if len(self._calls) >= self.max_calls:
            return False
        self._calls.append(now)
        return True


class UnsafeURL(ValueError):
    pass


def check_public_url(url: str) -> str:
    """Return the URL if it targets a public http(s) host, else raise UnsafeURL.

    Blocks the usual SSRF targets: loopback, RFC 1918, link-local (cloud
    metadata at 169.254.169.254), CGNAT, multicast and reserved ranges. Every
    address the name resolves to is checked, so a name with one public and
    one private record is refused. Numeric tricks like http://2130706433/
    resolve to 127.0.0.1 and are caught the same way.
    """
    # NOTE: the name is resolved here and again by the HTTP client, so a
    # DNS-rebinding server can swap answers in between. Pin the checked IP in
    # the transport if the agent ever runs next to sensitive internal services.
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise UnsafeURL("only http and https URLs are allowed")
    if not parts.hostname:
        raise UnsafeURL("URL has no host")
    if parts.username or parts.password:
        raise UnsafeURL("credentials inside URLs are not allowed")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURL("invalid port") from exc
    if ALLOW_PRIVATE_URLS:
        return url

    try:
        infos = socket.getaddrinfo(parts.hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeURL(f"cannot resolve {parts.hostname}") from exc

    for *_, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UnsafeURL(f"{parts.hostname} resolves to a non-public address")
    return url


_EMAIL_RE = re.compile(r"[^@\s<>,;\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def is_valid_email(address: str) -> bool:
    """One bare address: no display name, no list, nothing that breaks a header."""
    return bool(address) and len(address) <= 254 and _EMAIL_RE.fullmatch(address) is not None


def untrusted(source: str, text: str) -> str:
    """Fence third-party text so the system prompt can tell data from orders."""
    body = re.sub(r"</?untrusted", "[untrusted", text, flags=re.IGNORECASE)
    return f'<untrusted source="{source}">\n{body}\n</untrusted>'


_SEND_KEYS_SPECIAL = re.compile(r"([+^%~(){}])")


def literal_keys(text: str) -> str:
    """Escape text for pywinauto send_keys/type_keys so it is typed, not run.

    Unescaped, "%{F4}" closes the window and "{VK_LWIN}r" opens the Run box:
    keystroke injection from whatever text the model was handed.
    """
    return _SEND_KEYS_SPECIAL.sub(r"{\1}", text)
