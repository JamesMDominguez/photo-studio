"""Where Photo Studio keeps things. Every module asks here instead of working
it out from its own location, so the same code runs from the repo or from
inside Photo Studio.app.

  ENGINE    this code (the repo's app folder, or the app's Resources/engine)
  DATA      your work: ~/Pictures/Photo Studio (or $PHOTO_STUDIO_DATA)
              Clients/<client>/   Originals, Exports, .studio (studio.db + cache)
              taste.json          what Photo Studio has learned from your choices
              Backups/            daily database copies (unless set elsewhere)
  SUPPORT   the app's own files: ~/Library/Application Support/Photo Studio
              settings.json       e.g. {"backups": "~/Desktop/Photo Studio Backups"}
              studio.json         which client was open last
              models/             downloaded models (fine edges)
              packages/           downloaded Python libraries (fine edges)
  BIN       the small Swift tools (ENGINE/bin)

Models are looked for in ENGINE/models (built into the app) and SUPPORT/models
(downloaded), in that order.
"""
import json
import os
import sys

ENGINE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(ENGINE, "bin")
DATA = os.path.expanduser(os.environ.get("PHOTO_STUDIO_DATA") or "~/Pictures/Photo Studio")
SUPPORT = os.path.expanduser(os.environ.get("PHOTO_STUDIO_SUPPORT") or "~/Library/Application Support/Photo Studio")
CLIENTS = os.path.join(DATA, "Clients")
TASTE = os.path.join(DATA, "taste.json")
LAST_OPEN = os.path.join(SUPPORT, "studio.json")
SETTINGS = os.path.join(SUPPORT, "settings.json")
PACKAGES = os.path.join(SUPPORT, "packages")
MODEL_DIRS = (os.path.join(ENGINE, "models"), os.path.join(SUPPORT, "models"))


def setting(key, default=None):
    try:
        with open(SETTINGS) as fh:
            return json.load(fh).get(key, default)
    except (OSError, ValueError):
        return default


def save_setting(key, value):
    """Set one setting (None removes it, so its default applies again)."""
    try:
        with open(SETTINGS) as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    if value is None:
        d.pop(key, None)
    else:
        d[key] = value
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(d, fh, indent=1)
    os.replace(tmp, SETTINGS)


def backups():
    """Where daily database copies go: the "backups" setting, else DATA/Backups."""
    return os.path.expanduser(setting("backups") or os.path.join(DATA, "Backups"))


def model(name):
    """A Core ML model by name ('DepthAnythingV2SmallF16'): the path to give the
    Swift tools (they use the compiled .mlmodelc beside it when present), or
    None if it isn't installed."""
    for d in MODEL_DIRS:
        p = os.path.join(d, name + ".mlpackage")
        if os.path.exists(p) or os.path.exists(os.path.join(d, name + ".mlmodelc")):
            return p
    return None


def model_dir(name):
    """A model folder by name ('vitmatte-small'), or None."""
    for d in MODEL_DIRS:
        p = os.path.join(d, name)
        if os.path.isdir(p):
            return p
    return None


def use_packages():
    """Make downloaded Python libraries (fine edges) importable."""
    if os.path.isdir(PACKAGES) and PACKAGES not in sys.path:
        sys.path.append(PACKAGES)


for d in (CLIENTS, SUPPORT):
    os.makedirs(d, exist_ok=True)
