import logging
import os
import smtplib
import asyncio
from email.mime.multipart import MIMEMultipart  
from email.mime.text import MIMEText
from typing import Optional
import imaplib
import email
from email.header import decode_header

from livekit.agents import function_tool, RunContext
import httpx
from tavily import AsyncTavilyClient
from bs4 import BeautifulSoup
import time as _time
from collections import defaultdict

# ── Rate Limiter ──────────────────────────────────────────────────────
class RateLimiter:
    """Simple per-tool rate limiter to prevent runaway LLM tool calls."""
    def __init__(self, max_calls: int, window_seconds: int):
        self.max_calls = max_calls
        self.window = window_seconds
        self._calls: list[float] = []

    def check(self) -> bool:
        """Returns True if the call is allowed, False if rate limited."""
        now = _time.time()
        self._calls = [t for t in self._calls if now - t < self.window]
        if len(self._calls) >= self.max_calls:
            return False
        self._calls.append(now)
        return True

# Rate limiters: email (5 per 5 min), search (15 per 5 min)
_email_limiter = RateLimiter(max_calls=5, window_seconds=300)
_search_limiter = RateLimiter(max_calls=15, window_seconds=300)

EMAIL_TIMEOUT_SECONDS = 20
SEARCH_TIMEOUT_SECONDS = 15
WEBSITE_TIMEOUT_SECONDS = 15

# Global Tavily Client for connection pooling optimization
_tavily_client: Optional[AsyncTavilyClient] = None

def get_tavily_client() -> AsyncTavilyClient:
    global _tavily_client
    if _tavily_client is None:
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise ValueError("TAVILY_API_KEY not found in environment")
        _tavily_client = AsyncTavilyClient(api_key=api_key)
    return _tavily_client

def _read_unread_emails_sync(limit: int = 5) -> str:
    # Gmail IMAP configuration
    imap_server = "imap.gmail.com"
    
    gmail_user = os.getenv("GMAIL_USER")
    gmail_password = os.getenv("GMAIL_APP_PASSWORD")
    
    if not gmail_user or not gmail_password:
        logging.error("Gmail credentials not found.")
        return "Failed to read emails: Gmail credentials not configured."
        
    try:
        mail = imaplib.IMAP4_SSL(imap_server)
        mail.login(gmail_user, gmail_password)
        mail.select("inbox", readonly=True)  # Prevent marking emails as read
        
        status, messages = mail.search(None, "UNSEEN")
        if status != "OK" or not messages[0]:
            return "You have no unread emails."
            
        email_ids = messages[0].split()
        # Get the latest ones up to the limit
        latest_ids = email_ids[-limit:]
        
        result_text = f"You have {len(email_ids)} unread emails. Here are the latest {len(latest_ids)}:\n"
        
        for idx in latest_ids:
            res, msg_data = mail.fetch(idx, "(RFC822)")
            for response_part in msg_data:
                if isinstance(response_part, tuple):
                    msg = email.message_from_bytes(response_part[1])
                    
                    # Decode subject
                    subject, encoding = decode_header(msg.get("Subject", "No Subject"))[0]
                    if isinstance(subject, bytes):
                        subject = subject.decode(encoding if encoding else "utf-8")
                        
                    # Decode sender
                    from_header, from_encoding = decode_header(msg.get("From", "Unknown"))[0]
                    if isinstance(from_header, bytes):
                        from_header = from_header.decode(from_encoding if from_encoding else "utf-8")
                        
                    result_text += f"- From: {from_header}\n  Subject: {subject}\n\n"
                    
        mail.close()
        mail.logout()
        return result_text
    except Exception as e:
        logging.error(f"Error reading emails: {e}")
        return f"An error occurred while reading emails: {e}"

@function_tool()
async def read_unread_emails(context: RunContext, dummy: str = "") -> str: # type: ignore
    """
    Connect to the user's Gmail inbox via IMAP and retrieve a list of the most recent unread emails.
    Use this to give the user a summary of their unread mail.
    """
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_read_unread_emails_sync, 5),
            timeout=EMAIL_TIMEOUT_SECONDS,
        )
        return result
    except asyncio.TimeoutError:
        return "Timed out while reading emails. Please try again."
    except Exception as e:
        return f"Failed to read emails: {e}"

@function_tool()
async def get_weather(
    context: RunContext,  # type: ignore
    city: str) -> str:
    """
    Get the current weather for a given city.
    """
    if not city or len(city) > 100:
        return "Invalid city name."

    try:
        client = get_tavily_client()
        response = await asyncio.wait_for(
            client.search(
                query=f"current weather and forecast in {city}",
                search_depth="basic",
                max_results=1,
            ),
            timeout=SEARCH_TIMEOUT_SECONDS,
        )
        if response.get('results'):
            content = response['results'][0].get('content', '')
            logging.info(f"Weather for {city}: {content}")
            return f"Weather data for {city}: {content}"
        return f"Could not retrieve weather for {city}."
    except asyncio.TimeoutError:
        return f"Weather lookup timed out for {city}."
    except Exception as e:
        logging.error(f"Error retrieving weather for {city}: {e}")
        return f"An error occurred while retrieving weather for {city}." 

@function_tool()
async def search_web(
    context: RunContext,  # type: ignore
    query: str
) -> str:
    """
    Search the web using Tavily AI Search.
    Use this aggressively to look up facts, news, lyrics, poetry, or anything you don't know perfectly.
    Args:
        query: The search query.
    """
    if not _search_limiter.check():
        return "Rate limit reached: Too many web searches in a short time. Please wait a moment."

    if not query or len(query) > 300:
        return "Invalid search query. Keep it under 300 characters."

    try:
        client = get_tavily_client()

        response = await asyncio.wait_for(
            client.search(
                query=query,
                search_depth="advanced",
                max_results=3,
            ),
            timeout=SEARCH_TIMEOUT_SECONDS,
        )
        
        results = []
        for r in response.get('results', []):
            results.append(f"Title: {r.get('title', 'No Title')}\nSnippet: {r.get('content', 'No Content')}\nLink: {r.get('url', '')}")
            
        formatted_results = "\n\n".join(results)
        # Avoid console encoding crashes on Windows by not logging large multilingual payloads.
        logging.info("Search complete for '%s' with %d result(s).", query, len(results))
        
        if not formatted_results:
            return "No results found."
        return formatted_results
    except asyncio.TimeoutError:
        return "Web search timed out. Please retry with a shorter query."
    except Exception as e:
        logging.error(f"Error searching the web for '{query}': {e}")
        return f"An error occurred while searching the web for '{query}'."    

def _send_email_sync(to_email: str, subject: str, message: str, cc_email: Optional[str] = None) -> str:
    # Gmail SMTP configuration
    smtp_server = "smtp.gmail.com"
    smtp_port = 587
    
    # Get credentials from environment variables
    gmail_user = os.getenv("GMAIL_USER")
    gmail_password = os.getenv("GMAIL_APP_PASSWORD")  # Use App Password, not regular password
    
    if not gmail_user or not gmail_password:
        logging.error("Gmail credentials not found in environment variables")
        return "Email sending failed: Gmail credentials not configured."
    
    # Create message
    msg = MIMEMultipart()
    msg['From'] = gmail_user
    msg['To'] = to_email
    msg['Subject'] = subject
    
    # Add CC if provided
    recipients = [to_email]
    if cc_email:
        msg['Cc'] = cc_email
        recipients.append(cc_email)
    
    # Attach message body
    msg.attach(MIMEText(message, 'plain'))
    
    # Connect to Gmail SMTP server
    server = smtplib.SMTP(smtp_server, smtp_port)
    try:
        server.starttls()  # Enable TLS encryption
        server.login(gmail_user, gmail_password)
        
        # Send email
        text = msg.as_string()
        server.sendmail(gmail_user, recipients, text)
        return f"Email sent successfully to {to_email}"
    finally:
        server.quit()


@function_tool()    
async def send_email(
    context: RunContext,  # type: ignore
    to_email: str,
    subject: str,
    message: str,
    cc_email: Optional[str] = None
) -> str:
    """
    Send an email through Gmail.
    
    Args:
        to_email: Recipient email address
        subject: Email subject line
        message: Email body content
        cc_email: Optional CC email address
    """
    if not _email_limiter.check():
        return "Rate limit reached: Too many emails sent recently. Please wait before sending more."

    if len(subject) > 200:
        return "Subject too long (max 200 characters)."
    if len(message) > 10000:
        return "Message too long (max 10,000 characters)."

    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(_send_email_sync, to_email, subject, message, cc_email),
            timeout=EMAIL_TIMEOUT_SECONDS,
        )
        logging.info(result)
        return result
    except asyncio.TimeoutError:
        return "Email send timed out. Please retry."
    except smtplib.SMTPAuthenticationError:
        logging.error("Gmail authentication failed")
        return "Email sending failed: Authentication error. Please check your Gmail credentials."
    except smtplib.SMTPException as e:
        logging.error(f"SMTP error occurred: {e}")
        return f"Email sending failed: SMTP error - {str(e)}"
    except Exception as e:
        logging.error(f"Error sending email: {e}")
        return f"An error occurred while sending email: {str(e)}"



@function_tool()
async def read_website_content(
    context: RunContext,  # type: ignore
    url: str
) -> str:
    """
    Read and extract the main text content from a specific website URL or link.
    Use this when the user gives you a link and asks you to read, summarize, or extract information from it.
    """
    if not url or len(url) > 500:
        return "Invalid URL provided."

    try:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
            response = await client.get(url, headers=headers, timeout=WEBSITE_TIMEOUT_SECONDS)
            if response.status_code != 200:
                return f"Failed to retrieve URL. Status code: {response.status_code}"
                
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Remove noise
            for tag in soup(['script', 'style', 'nav', 'footer', 'aside', 'header']):
                tag.decompose()
                
            # Focus on text-rich content
            # Strategy: Extract text from main blocks and paragraphs
            content_blocks = []
            for tag in soup.find_all(['h1', 'h2', 'h3', 'p', 'li']):
                text = tag.get_text().strip()
                if text:
                    content_blocks.append(text)
            
            text = "\n\n".join(content_blocks)
            
            # Clean up excessive whitespace
            text = "\n".join([line.strip() for line in text.splitlines() if line.strip()])
            
            # Truncate to avoid context window overflow
            max_chars = 35000 
            if len(text) > max_chars:
                text = text[:max_chars] + "... [Content truncated for length]"
            
            if not text.strip():
                return "Failed to extract meaningful text from this URL."
                
            logging.info(f"Scraped {len(text)} characters from {url} using BeautifulSoup")
            return text
    except Exception as e:
        logging.error(f"Error reading URL {url}: {e}")
        return f"Failed to read the URL: {str(e)}"