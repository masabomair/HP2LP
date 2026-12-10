"""Machine-specific paths (Blender, Toolbag) live in local_paths.json (not in git), so the same repo works
on any PC. config.json keeps the shared defaults; local_paths.json overrides them; missing paths are
auto-detected."""
import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL = os.path.join(HERE, "local_paths.json")

BLENDER_PATTERNS = [
    r"C:\Program Files\Blender Foundation\*\blender.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
    r"?:\SteamLibrary\steamapps\common\Blender\blender.exe",
    r"?:\Program Files\Blender Foundation\*\blender.exe",
    r"?:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
]
TOOLBAG_PATTERNS = [
    r"C:\Program Files\Marmoset\Toolbag *\toolbag.exe",
    r"?:\Program Files\Marmoset\Toolbag *\toolbag.exe",
]


def _find(patterns):
    hits = sorted({h for p in patterns for h in glob.glob(p)})
    return hits[-1].replace("\\", "/") if hits else ""


def detect_blender(current=""):
    return current if current and os.path.isfile(current) else (_find(BLENDER_PATTERNS) or current)


def detect_toolbag(current=""):
    return current if current and os.path.isfile(current) else (_find(TOOLBAG_PATTERNS) or current)


def load_local():
    try:
        with open(LOCAL, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_local(blender_path, toolbag_path):
    with open(LOCAL, "w", encoding="utf-8") as f:
        json.dump({"blender_path": blender_path.replace("\\", "/"),
                   "toolbag_path": toolbag_path.replace("\\", "/")}, f, indent=2)


def apply_local(cfg):
    """config.json values <- local_paths.json <- auto-detection (only if the file isn't there)."""
    cfg.update({k: v for k, v in load_local().items() if v})
    cfg["blender_path"] = detect_blender(cfg.get("blender_path", ""))
    cfg["toolbag_path"] = detect_toolbag(cfg.get("toolbag_path", ""))
    return cfg
