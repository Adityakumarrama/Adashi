import asyncio
import os
import logging
from playwright.async_api import async_playwright

async def auth_whatsapp():
    """
    Utility script to authenticate WhatsApp Web manually.
    Run this script once to scan the QR code and save the session.
    """
    logging.basicConfig(level=logging.INFO)
    print("\n--- Adashi WhatsApp Authenticator ---")
    print("Launching Chromium in visible mode. Please scan the QR code to log in.")
    
    try:
        async with async_playwright() as p:
            user_data_dir = os.path.join(os.getcwd(), "whatsapp_data")
            if not os.path.exists(user_data_dir):
                os.makedirs(user_data_dir)
                
            # Launch in non-headless mode for QR scan
            context = await p.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=False,
                channel="chrome" # Ensure media support by using local Chrome
            )
            
            page = await context.new_page()
            await page.goto("https://web.whatsapp.com/")
            
            print("Waiting for you to scan the QR code...")
            
            # Wait for the chat list side panel (indicates login success)
            try:
                await page.wait_for_selector('div[id="pane-side"]', timeout=300000) # 5 min timeout
                print("\nSUCCESS: WhatsApp authenticated successfully!")
                print("Session saved to 'whatsapp_data' folder.")
            except Exception as timeout_e:
                print("\nTIMEOUT: Interactive login took too long or failed.")
            
            await asyncio.sleep(2) # Brief pause
            await context.close()
            
    except Exception as e:
        print(f"\nERROR: Could not initialize browser automation: {e}")

if __name__ == "__main__":
    asyncio.run(auth_whatsapp())
