import asyncio
import os

from playwright.async_api import async_playwright


async def auth_whatsapp():
    """Open WhatsApp Web once so the QR code can be scanned.

    The session is stored in ./whatsapp_data. Treat that folder like a
    password: anyone with a copy of it is logged in as you.
    """
    print("WhatsApp Web login: scan the QR code in the browser window.")
    try:
        async with async_playwright() as p:
            user_data_dir = os.path.join(os.getcwd(), "whatsapp_data")
            os.makedirs(user_data_dir, exist_ok=True)

            context = await p.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=False,
                channel="chrome",  # bundled Chromium lacks the codecs WhatsApp needs
            )
            page = await context.new_page()
            await page.goto("https://web.whatsapp.com/")

            # The chat list only renders once login succeeds.
            try:
                await page.wait_for_selector('div[id="pane-side"]', timeout=300_000)
                print("Logged in. Session saved to ./whatsapp_data.")
            except Exception:
                print("Login timed out after 5 minutes.")

            await asyncio.sleep(2)
            await context.close()
    except Exception as e:
        print(f"Could not start the browser: {e}")


if __name__ == "__main__":
    asyncio.run(auth_whatsapp())
