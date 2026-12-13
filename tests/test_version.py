import json
from pathlib import Path

from src.version import VERSION


def test_backend_version_matches_the_desktop_app():
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    assert VERSION == config["version"]
