import os
from pathlib import Path

files_to_delete = [
    "wakeword_listener.py",
    "discover_mic.py",
    "download_models.py", 
    "delete_ui.py"
]

root = Path(r"c:\Users\adity\OneDrive\Desktop\Adashi")

for filename in files_to_delete:
    file_path = root / filename
    if file_path.exists():
        try:
            file_path.unlink()
            print(f"Deleted: {filename}")
        except Exception as e:
            print(f"Error deleting {filename}: {e}")
    else:
        print(f"Skipped (not found): {filename}")
