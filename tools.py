import asyncio
import email
import imaplib
import logging
import os
import smtplib
import ssl
from email.header import decode_header, make_header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

import httpx
from bs4 import BeautifulSoup
from livekit.agents import RunContext, function_tool
from tavily import AsyncTavilyClient

from security import RateLimiter, UnsafeURL, check_public_url, confirmation_error, is_valid_email, untrusted

log = logging.getLogger("adashi.tools")

_email_limiter = RateLimiter(max_calls=5, window_seconds=300)
_search_limiter = RateLimiter(max_calls=15, window_seconds=300)

EMAIL_TIMEOUT_SECONDS = 20
SEARCH_TIMEOUT_SECONDS = 15
WEBSITE_TIMEOUT_SECONDS = 15
MAX_REDIRECTS = 5
MAX_PAGE_BYTES = 2_000_000
MAX_PAGE_CHARS = 35_000

# smtplib and imaplib skip certificate checks unless handed a context.
_TLS = ssl.create_default_context()

_tavily_client: Optional[AsyncTavilyClient] = None


def get_tavily_client() -> AsyncTavilyClient:
    global _tavily_client
    if _tavily_client is None:
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise ValueError("TAVILY_API_KEY not found in environment")
        _tavily_client = AsyncTavilyClient(api_key=api_key)
    return _tavily_client


def _gmail_credentials() -> tuple[str, str] | None:
    user = os.getenv("GMAIL_USER")
    password = os.getenv("GMAIL_APP_PASSWORD")
    return (user, password) if user and password else None


def _decode(value: str) -> str:
    return str(make_header(decode_header(value)))


def _read_unread_emails_sync(limit: int = 5) -> str:
    creds = _gmail_credentials()
    if not creds:
        return "Failed to read emails: Gmail credentials not configured."

    mail = imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=_TLS, timeout=EMAIL_TIMEOUT_SECONDS)
    try:
        mail.login(*creds)
        mail.select("inbox", readonly=True)
        status, data = mail.search(None, "UNSEEN")
        if status != "OK" or not data[0]:
            return "You have no unread emails."

        ids = data[0].split()
        latest = ids[-limit:]
        lines = []
        for msg_id in latest:
            # Headers only: no bodies or attachments leave the mailbox.
            _, parts = mail.fetch(msg_id, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            for part in parts:
                if isinstance(part, tuple):
                    msg = email.message_from_bytes(part[1])
                    sender = _decode(msg.get("From", "Unknown"))
                    subject = _decode(msg.get("Subject", "No Subject"))
                    lines.append(f"- From: {sender}\n  Subject: {subject}")

        header = f"You have {len(ids)} unread emails. Here are the latest {len(latest)}:"
        return header + "\n" + untrusted("email", "\n".join(lines))
    finally:
        try:
            mail.logout()
        except Exception:
            pass


@function_tool()
async def read_unread_emails(context: RunContext, dummy: str = "") -> str:  # type: ignore
    """
    Connect to the user's Gmail inbox via IMAP and list the sender and subject
    of the most recent unread emails.
    """
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_read_unread_emails_sync, 5),
            timeout=EMAIL_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return "Timed out while reading emails. Please try again."
    except imaplib.IMAP4.error:
        log.warning("IMAP login or command failed")
        return "Could not read emails: the mail server rejected the request."
    except Exception:
        log.exception("Reading emails failed")
        return "Could not read emails right now."


@function_tool()
async def get_weather(context: RunContext, city: str) -> str:  # type: ignore
    """
    Get the current weather for a given city.
    """
    if not city or len(city) > 100:
        return "Invalid city name."

    try:
        response = await asyncio.wait_for(
            get_tavily_client().search(
                query=f"current weather and forecast in {city}",
                search_depth="basic",
                max_results=1,
            ),
            timeout=SEARCH_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return f"Weather lookup timed out for {city}."
    except Exception:
        log.exception("Weather lookup failed")
        return f"An error occurred while retrieving weather for {city}."

    results = response.get("results") or []
    if not results:
        return f"Could not retrieve weather for {city}."
    return f"Weather data for {city}:\n" + untrusted("web", results[0].get("content", ""))


@function_tool()
async def search_web(context: RunContext, query: str) -> str:  # type: ignore
    """
    Search the web using Tavily. Use this to look up facts, news, poetry or
    anything you are not sure about.

    Args:
        query: The search query.
    """
    if not _search_limiter.allow():
        return "Rate limit reached: too many web searches in a short time. Please wait a moment."
    if not query or len(query) > 300:
        return "Invalid search query. Keep it under 300 characters."

    try:
        response = await asyncio.wait_for(
            get_tavily_client().search(query=query, search_depth="advanced", max_results=3),
            timeout=SEARCH_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return "Web search timed out. Please retry with a shorter query."
    except Exception:
        log.exception("Web search failed")
        return "An error occurred while searching the web."

    results = [
        f"Title: {r.get('title', 'No Title')}\nSnippet: {r.get('content', '')}\nLink: {r.get('url', '')}"
        for r in response.get("results", [])
    ]
    log.info("Web search returned %d result(s)", len(results))
    if not results:
        return "No results found."
    return untrusted("web", "\n\n".join(results))


def _send_email_sync(to_email: str, subject: str, message: str, cc_email: Optional[str]) -> str:
    creds = _gmail_credentials()
    if not creds:
        return "Email sending failed: Gmail credentials not configured."
    sender = creds[0]

    msg = MIMEMultipart()
    msg["From"] = sender
    msg["To"] = to_email
    msg["Subject"] = subject
    recipients = [to_email]
    if cc_email:
        msg["Cc"] = cc_email
        recipients.append(cc_email)
    msg.attach(MIMEText(message, "plain"))

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=EMAIL_TIMEOUT_SECONDS) as server:
        server.starttls(context=_TLS)
        server.login(*creds)
        server.sendmail(sender, recipients, msg.as_string())
    return f"Email sent to {to_email}."


@function_tool()
async def send_email(
    context: RunContext,  # type: ignore
    to_email: str,
    subject: str,
    message: str,
    cc_email: Optional[str] = None,
    confirmation: Optional[str] = None,
) -> str:
    """
    Send an email through Gmail. Read the recipient, subject and body back to
    the user and get their approval before calling.

    Args:
        to_email: Recipient email address
        subject: Email subject line
        message: Email body content
        cc_email: Optional CC email address
        confirmation: Required. Must match the configured confirmation phrase.
    """
    refusal = confirmation_error(confirmation, "send email")
    if refusal:
        return refusal
    if not is_valid_email(to_email) or (cc_email and not is_valid_email(cc_email)):
        return "Invalid recipient address."
    if "\r" in subject or "\n" in subject or len(subject) > 200:
        return "Subject must be a single line of at most 200 characters."
    if len(message) > 10_000:
        return "Message too long (max 10,000 characters)."
    if not _email_limiter.allow():
        return "Rate limit reached: too many emails sent recently. Please wait before sending more."

    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_send_email_sync, to_email, subject, message, cc_email),
            timeout=EMAIL_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return "Email send timed out. Please retry."
    except smtplib.SMTPAuthenticationError:
        log.warning("Gmail authentication failed")
        return "Email sending failed: authentication error. Check the Gmail app password."
    except Exception:
        log.exception("Sending email failed")
        return "Email sending failed."
    log.info("Email sent (recipients=%d)", 2 if cc_email else 1)
    return result


async def _fetch_public_html(url: str) -> str:
    """GET a page, re-checking every redirect hop against the SSRF policy."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; AdashiReader/1.0)"}
    async with httpx.AsyncClient(follow_redirects=False, timeout=WEBSITE_TIMEOUT_SECONDS, headers=headers) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await asyncio.to_thread(check_public_url, url)
            async with client.stream("GET", url) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise UnsafeURL("redirect without a Location header")
                    url = str(response.url.join(location))
                    continue
                if response.status_code != 200:
                    raise UnsafeURL(f"server answered {response.status_code}")
                content_type = response.headers.get("content-type", "")
                if not content_type.startswith("text/") and "html" not in content_type and "xml" not in content_type:
                    raise UnsafeURL(f"unsupported content type {content_type or 'unknown'}")

                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) >= MAX_PAGE_BYTES:
                        break
                return bytes(body[:MAX_PAGE_BYTES]).decode(response.encoding or "utf-8", errors="replace")
    raise UnsafeURL("too many redirects")


@function_tool()
async def read_website_content(context: RunContext, url: str) -> str:  # type: ignore
    """
    Read and extract the main text content from a public website URL.
    Use this when the user gives you a link and asks you to read, summarize, or extract information from it.
    """
    if not url or len(url) > 500:
        return "Invalid URL provided."

    try:
        html = await asyncio.wait_for(_fetch_public_html(url), timeout=WEBSITE_TIMEOUT_SECONDS * 2)
    except UnsafeURL as exc:
        return f"Refused to read that URL: {exc}."
    except (asyncio.TimeoutError, httpx.HTTPError) as exc:
        log.warning("Fetching page failed: %s", type(exc).__name__)
        return "Failed to read the URL: the site did not respond in time."

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "aside", "header"]):
        tag.decompose()
    blocks = [t.get_text().strip() for t in soup.find_all(["h1", "h2", "h3", "p", "li"])]
    text = "\n".join(line.strip() for block in blocks for line in block.splitlines() if line.strip())

    if not text:
        return "Failed to extract meaningful text from this URL."
    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + "... [truncated]"
    log.info("Extracted %d characters from page", len(text))
    return untrusted("web", text)
