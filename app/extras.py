"""Optional downloads, made from inside the app when you ask for them.

Fine edges (Lens blur): ViTMatte small redraws the edge around people so
hair and twigs by a head blur properly. It needs PyTorch and transformers
(fine-edges.lock, pinned and hashed, about 99 MB) and the model itself
(Hugging Face hustvl/vitmatte-small-composition-1k, Apache-2.0, 103 MB),
about 470 MB once installed. Everything goes into Application Support
(paths.PACKAGES, paths.SUPPORT/models) and is checked before it's used:
pip checks each library's hash, and each model file is checked here.
Nothing is downloaded until install() is called from the editor.
"""
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request

import paths

LOCK = next((p for p in (os.path.join(paths.ENGINE, "fine-edges.lock"),   # in the app
                         os.path.join(paths.ENGINE, "..", "desktop", "fine-edges.lock"))   # in the repo
             if os.path.exists(p)), "")
MODEL_NAME = "vitmatte-small"
MODEL_URL = "https://huggingface.co/hustvl/vitmatte-small-composition-1k/resolve/main/"
MODEL_FILES = {   # name: (size, sha256)
    "config.json": (837, "ae1006f5a83227048b563b2e60709d4203e432b2276949ebef41a8cfeeeaf45f"),
    "preprocessor_config.json": (284, "0db558038b96a3f5c97e46d4ec8966fcc479e9aa58a391bca60b5094a5f7fee0"),
    "model.safetensors": (103294572, "bda9289db1bb6762d978b42d1c62ae3f34daf7497171a347a1d09657efd788cb"),
}
LIB_BYTES = 99_000_000
MODEL_BYTES = sum(s for s, _ in MODEL_FILES.values())
DOWNLOAD_MB, INSTALLED_MB = 200, 470

_lock = threading.Lock()
_state = {"state": "idle", "progress": 0.0, "message": ""}


def fine_installed():
    """Model folder present and the libraries importable (cheap: no import)."""
    if not paths.model_dir(MODEL_NAME):
        return False
    paths.use_packages()
    return all(importlib.util.find_spec(m) is not None for m in ("torch", "transformers"))


def status():
    with _lock:
        st = dict(_state)
    st.update(installed=fine_installed(), download_mb=DOWNLOAD_MB, installed_mb=INSTALLED_MB,
              can_install=bool(LOCK) and sys.version_info[:2] == (3, 12))
    return {"fine": st}


def _set(**kw):
    with _lock:
        _state.update(kw)


def install(on_done=None):
    """Start the fine-edges download in the background; False if one is running."""
    with _lock:
        if _state["state"] in ("downloading", "installing"):
            return False
        _state.update(state="downloading", progress=0.0, message="Starting…")
    threading.Thread(target=_install, args=(on_done,), daemon=True).start()
    return True


def _install(on_done):
    try:
        if sys.version_info[:2] != (3, 12) or not LOCK:
            raise RuntimeError("The fine-edges download needs the Photo Studio app")
        total = LIB_BYTES + MODEL_BYTES
        if not all(importlib.util.find_spec(m) for m in ("torch", "transformers")):
            _libraries(total)
        if not paths.model_dir(MODEL_NAME):
            _model(LIB_BYTES, total)
        _set(state="installing", progress=1.0, message="Finishing…")
        if on_done:
            on_done()
        _set(state="done", message="Fine edges are on")
    except Exception as e:
        _set(state="error", message=str(e) or "The download didn't finish")


def _libraries(total):
    """pip, with every hash checked, into a fresh folder that replaces
    PACKAGES only once it's complete."""
    part = paths.PACKAGES + ".part"
    shutil.rmtree(part, ignore_errors=True)
    cmd = [sys.executable, "-m", "pip", "install", "--no-deps", "--require-hashes", "--only-binary=:all:",
           "--no-cache-dir", "--disable-pip-version-check", "--progress-bar", "raw",
           "--target", part, "-r", LOCK]
    _set(message="Downloading libraries…")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    done, tail = 0, []
    for line in p.stdout:
        m = re.match(r"Progress (\d+) of (\d+)", line)
        if m:
            n, of = int(m[1]), int(m[2])
            _set(progress=min(done + n, LIB_BYTES) / total)
            if n == of:
                done += of
        else:
            tail = (tail + [line.strip()])[-5:]
            if line.startswith("Installing"):
                _set(state="installing", message="Installing libraries…")
    if p.wait():
        shutil.rmtree(part, ignore_errors=True)
        raise RuntimeError("Couldn't download the libraries: " + " ".join(t for t in tail if t)[-200:])
    shutil.rmtree(paths.PACKAGES, ignore_errors=True)
    os.replace(part, paths.PACKAGES)
    importlib.invalidate_caches()
    _set(state="downloading")


def _model(start, total):
    dest = os.path.join(paths.SUPPORT, "models", MODEL_NAME)
    part = dest + ".part"
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    got = 0
    _set(message="Downloading the fine-edge model…")
    for name, (size, sha) in MODEL_FILES.items():
        h = hashlib.sha256()
        with urllib.request.urlopen(MODEL_URL + name, timeout=60) as r, open(os.path.join(part, name), "wb") as fh:
            while chunk := r.read(1 << 20):
                fh.write(chunk)
                h.update(chunk)
                got += len(chunk)
                _set(progress=min(start + got, total) / total)
        if h.hexdigest() != sha:
            shutil.rmtree(part, ignore_errors=True)
            raise RuntimeError(f"The model file {name} didn't match its checksum")
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(part, dest)
