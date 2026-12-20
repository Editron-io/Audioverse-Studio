from pathlib import Path
import os

APP_NAME = "AudioVerse"
APP_VERSION = "1.3.0"
BASE_DIR = Path(__file__).resolve().parent.parent
USER_DATA = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
LIBRARY_FILE = USER_DATA / "library.json"
SETTINGS_FILE = USER_DATA / "settings.json"
PROJECTS_DIR = USER_DATA / "projects"
GENERATED_DIR = USER_DATA / "generated"
FFMPEG_NAME = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

for p in (USER_DATA, PROJECTS_DIR, GENERATED_DIR):
    p.mkdir(parents=True, exist_ok=True)
