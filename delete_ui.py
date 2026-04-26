import shutil
import os
from pathlib import Path

def cleanup():
    root = Path.cwd()
    ui_dir = root / "adashi-ui"
    setup_script = root / "setup_ui.py"

    print("Cleaning up Web UI...")

    if ui_dir.exists():
        try:
            shutil.rmtree(ui_dir)
            print(f"Deleted directory: {ui_dir}")
        except Exception as e:
            print(f"Error deleting {ui_dir}: {e}")
            print("Note: If a development server is running, please stop it first.")
    else:
        print("Directory adashi-ui not found.")

    if setup_script.exists():
        try:
            setup_script.unlink()
            print(f"Deleted file: {setup_script}")
        except Exception as e:
            print(f"Error deleting {setup_script}: {e}")
    else:
        print("File setup_ui.py not found.")

if __name__ == "__main__":
    cleanup()
