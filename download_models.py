import os
import httpx
import logging

logging.basicConfig(level=logging.INFO)

# Adashi local models directory
MODELS_DIR = os.path.join(os.getcwd(), "models")
os.makedirs(MODELS_DIR, exist_ok=True)

MODEL_URLS = {
    "hey_jarvis_v0.1.onnx": "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/hey_jarvis_v0.1.onnx",
    "melspectrogram.onnx": "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/melspectrogram.onnx",
    "embedding_model.onnx": "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/embedding_model.onnx"
}

async def download_models():
    async with httpx.AsyncClient(follow_redirects=True) as client:
        for name, url in MODEL_URLS.items():
            path = os.path.join(MODELS_DIR, name)
            if os.path.exists(path):
                logging.info(f"Model {name} already exists.")
                continue
                
            logging.info(f"Downloading {name}...")
            try:
                response = await client.get(url)
                response.raise_for_status()
                with open(path, "wb") as f:
                    f.write(response.content)
                logging.info(f"Successfully downloaded {name}.")
            except Exception as e:
                logging.error(f"Failed to download {name}: {e}")

if __name__ == "__main__":
    import asyncio
    asyncio.run(download_models())
