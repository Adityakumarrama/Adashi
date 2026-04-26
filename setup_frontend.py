import os
import subprocess
import sys
from dotenv import dotenv_values

def main():
    print("🔱 Adashi Frontend Setup Protocol Initiated 🔱\n")
    
    # 1. Clone the repository
    frontend_dir = os.path.abspath("frontend")
    if not os.path.exists(frontend_dir):
        print(f"[*] Cloning agent-starter-react into {frontend_dir}...")
        result = subprocess.run([
            "git",
            "clone",
            "https://github.com/livekit-examples/agent-starter-react.git",
            "frontend",
        ])
        if result.returncode != 0:
            print("[!] Error cloning repository. Ensure 'git' is installed.")
            sys.exit(1)
    else:
        print("[*] Frontend directory already exists. Skipping clone.")

    # 2. Extract keys from primary .env
    env_path = ".env"
    if not os.path.exists(env_path):
        print("[!] No .env file found in Adashi root. Aborting.")
        sys.exit(1)
        
    print("[*] Linking Adashi neural credentials to frontend...")
    env_values = dotenv_values(env_path)
    
    url = env_values.get("LIVEKIT_URL", "")
    key = env_values.get("LIVEKIT_API_KEY", "")
    secret = env_values.get("LIVEKIT_API_SECRET", "")

    # 3. Write .env.local
    env_local_path = os.path.join(frontend_dir, ".env.local")
    with open(env_local_path, "w") as f:
        f.write(f"LIVEKIT_API_KEY={key}\n")
        f.write(f"LIVEKIT_API_SECRET={secret}\n")
        f.write(f"NEXT_PUBLIC_LIVEKIT_URL={url}\n")
        
    print("[*] Credentials linked successfully.")

    # 4. Install NPM dependencies
    print("[*] Installing React/Node dependencies (this may take a minute)...")
    try:
        result = subprocess.run(["npm", "install"], cwd=frontend_dir)
        if result.returncode != 0:
            print("[!] failed to run npm install.")
    except Exception as e:
        print(f"[!] NPM installation failed. Is Node.js installed? {e}")
        sys.exit(1)

    print("\n🔱 Frontend Setup Complete! 🔱")
    print("To launch your new Adashi UI, open a new terminal in the 'frontend' folder and run:")
    print("  npm run dev")
    print("Then open http://localhost:3000 in your browser.")

if __name__ == "__main__":
    main()
