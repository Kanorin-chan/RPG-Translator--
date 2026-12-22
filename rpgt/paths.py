"""Where things live. ROOT is the folder holding run-ui.bat; user files stay there."""
import os
import subprocess
import sys

PACKAGE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PACKAGE)

CONFIG_PATH = os.path.join(ROOT, "config.json")
EXAMPLE_CONFIG_PATH = os.path.join(ROOT, "config.example.json")
GLOSSARY_PATH = os.path.join(ROOT, "glossary.json")

DATA_DIR = os.path.join(ROOT, "data")            # runtime files: caches and logs
UNITY_DIR = os.path.join(ROOT, "unity-kits")     # BepInEx downloads and prebuilt XUnity kits
DOWNLOADS_DIR = os.path.join(UNITY_DIR, "downloads")


def open_path(path):
    """Open a folder or file in the desktop shell (the one place that knows how)."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
