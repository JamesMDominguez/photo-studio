"""Each client's saved state in one SQLite file: .studio/studio.db.

The only code that touches the database. Everything precious (edits, picks,
groups, notes, Set aside, people's names, delivery settings, history) lives
here; rebuildable caches stay as files (see STORAGE_PLAN.md).

The rest of the app reads and writes "documents" with the same names and
shapes the old JSON files had (store.get("best.json", []), store.put(...)), so
the edit math, exports and API answers are unchanged. Underneath:

- Every photo has a stable id from its contents (photo_id()), so renaming or
  moving a file in Originals keeps its edits, picks and notes. A photo whose
  file is gone keeps its state (missing=1) and gets it back if it returns.
- Each put() is one transaction that only writes rows that changed, and bumps
  a revision number (rev:<document>) that the live-update watcher reads.
- PRAGMA user_version is the schema version.

Documents and how they're kept:
  per photo (photo -> value):  edits changed groups flags notes aside starting
                               analysis eyes aesthetics blurcaps
  sets of photos:              best signature suggested
  whole documents:             client names prepared cleanup people
                               (photo names inside them are stored as ids)
  times.json                   photos.taken
  decisions                    log() / decisions() (was decisions.jsonl)
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

SCHEMA_VERSION = 1
PER_PHOTO = ("edits.json", "changed.json", "groups.json", "flags.json", "notes.json", "aside.json",
             "starting.json", "analysis.json", "eyes.json", "aesthetics.json", "blurcaps.json")
SETS = ("best.json", "signature.json", "suggested.json")
WHOLE = ("client.json", "names.json", "prepared.json", "cleanup.json", "people.json")
DOCUMENTS = PER_PHOTO + SETS + WHOLE + ("times.json",)

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE photos (
  id      TEXT PRIMARY KEY,           -- stable, from the file's contents
  path    TEXT NOT NULL UNIQUE,       -- relative to Originals/, '/' separated
  size    INTEGER, mtime REAL,
  taken,                              -- capture time, seconds (was times.json; untyped: kept exactly)
  missing INTEGER NOT NULL DEFAULT 0  -- file gone: state kept, hidden
);
CREATE TABLE photo_docs (doc TEXT NOT NULL, photo_id TEXT NOT NULL REFERENCES photos(id),
  value TEXT NOT NULL, PRIMARY KEY (doc, photo_id));
CREATE TABLE photo_sets (doc TEXT NOT NULL, photo_id TEXT NOT NULL REFERENCES photos(id),
  PRIMARY KEY (doc, photo_id));
CREATE TABLE docs (doc TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, t NOT NULL, kind TEXT NOT NULL,
  photo_id TEXT, extra TEXT);
CREATE INDEX decisions_photo ON decisions(photo_id);
"""


def photo_id(path):
    """Stable id: the file's size and first 256 KB (a JPEG's EXIF, including
    when it was taken, is at the start). Survives renames and moves."""
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        h.update(str(os.fstat(fh.fileno()).st_size).encode())
        h.update(fh.read(256 * 1024))
    return h.hexdigest()[:16]


def _dump(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, studio_dir):
        self.dir = studio_dir
        self.originals = os.path.join(os.path.dirname(studio_dir), "Originals")
        self.db = os.path.join(studio_dir, "studio.db")
        self._local = threading.local()
        self._map_rev = None
        self._ids, self._paths = {}, {}
        self._lock = threading.RLock()   # this process's writers, one at a time
        fresh = not os.path.exists(self.db)
        c = self._conn()
        if fresh or c.execute("PRAGMA user_version").fetchone()[0] == 0:
            with self._lock:   # all or nothing (executescript manages its own transaction)
                if not c.execute("SELECT name FROM sqlite_master WHERE name='meta'").fetchone():
                    c.executescript(f"BEGIN; {SCHEMA} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
        elif c.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
            raise RuntimeError(f"{self.db} is from a newer Photo Studio")

    # --- connection and transactions ------------------------------------
    def _conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.db, timeout=10, isolation_level=None)
            c.execute("PRAGMA journal_mode = WAL")
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("PRAGMA synchronous = NORMAL")
            self._local.c = c
        return c

    @contextmanager
    def tx(self):
        """One write transaction (nested calls join the outer one)."""
        c = self._conn()
        if c.in_transaction:
            yield c
            return
        with self._lock:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise

    def _bump(self, c, name):
        c.execute("INSERT INTO meta VALUES (?, '1') ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1",
                  ("rev:" + name,))

    def checkpoint(self):
        """Fold the write-ahead file (studio.db-wal) into studio.db, so studio.db
        alone holds everything. Done when Photo Studio quits or restarts; waits
        for a save in progress (up to 5 s)."""
        got = self._lock.acquire(timeout=5)
        try:
            c = sqlite3.connect(self.db, timeout=5)
            try:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                c.close()
        finally:
            if got:
                self._lock.release()

    def revs(self):
        """{name: revision} for every document and 'photos'; bumped on each change."""
        return {k[4:]: int(v) for k, v in self._conn().execute("SELECT key, value FROM meta WHERE key LIKE 'rev:%'")}

    # --- photos and their ids -------------------------------------------
    def _load_map(self):
        rev = self._conn().execute("SELECT value FROM meta WHERE key = 'rev:photos'").fetchone()
        if rev != self._map_rev or not self._paths:
            rows = self._conn().execute("SELECT id, path FROM photos").fetchall()
            self._paths = dict(rows)
            self._ids = {p: i for i, p in rows}
            self._map_rev = rev

    def _id(self, c, path, create=True):
        """The id for a photo path, adding the photo if it's new."""
        self._load_map()
        if path in self._ids:
            return self._ids[path]
        if not create:
            return None
        full = os.path.join(self.originals, *path.split("/"))
        if os.path.isfile(full):
            pid = photo_id(full)
            row = c.execute("SELECT path, missing FROM photos WHERE id = ?", (pid,)).fetchone()
            if row and (row[1] or not os.path.isfile(os.path.join(self.originals, *row[0].split("/")))):
                # Renamed or moved: same photo, new path. Its state follows it.
                c.execute("UPDATE photos SET path = ?, missing = 0 WHERE id = ?", (path, pid))
                self._bump(c, "photos")
                self._map_rev = None
                return pid
            n = 2
            base_id = pid
            while row:   # a byte-identical copy at another path: its own photo
                pid = f"{base_id}-{n}"
                n += 1
                row = c.execute("SELECT 1 FROM photos WHERE id = ?", (pid,)).fetchone()
            st = os.stat(full)
            c.execute("INSERT INTO photos (id, path, size, mtime) VALUES (?, ?, ?, ?)", (pid, path, st.st_size, st.st_mtime))
        else:
            # Only known by name (state saved for a file that's gone).
            pid = "name-" + hashlib.sha1(path.encode()).hexdigest()[:16]
            c.execute("INSERT OR IGNORE INTO photos (id, path, missing) VALUES (?, ?, 1)", (pid, path))
        self._bump(c, "photos")
        self._map_rev = None
        self._ids[path], self._paths[pid] = pid, path
        return pid

    def _path(self, pid):
        self._load_map()
        return self._paths.get(pid, pid)

    def sync_photos(self, paths):
        """The photos now in Originals (relative paths). Adds new ones, follows
        renames, marks gone ones missing (keeping their state)."""
        paths = set(paths)
        with self.tx() as c:
            self._load_map()
            for p in sorted(paths - set(self._ids)):
                self._id(c, p)
            self._load_map()
            for pid, p in list(self._paths.items()):
                want = 0 if p in paths else 1
                row = c.execute("SELECT missing FROM photos WHERE id = ?", (pid,)).fetchone()
                if row and row[0] != want:
                    c.execute("UPDATE photos SET missing = ? WHERE id = ?", (want, pid))
                    self._bump(c, "photos")

    def photos(self, include_missing=False):
        """[(id, path)] of the photos in Originals."""
        q = "SELECT id, path FROM photos" + ("" if include_missing else " WHERE missing = 0")
        return self._conn().execute(q).fetchall()

    def id_of(self, path):
        self._load_map()
        return self._ids.get(path)

    # --- documents ------------------------------------------------------
    def has(self, doc):
        """Whether this document was ever saved (the old file existed)."""
        return self._conn().execute("SELECT 1 FROM meta WHERE key = ?", ("has:" + doc,)).fetchone() is not None

    def get(self, doc, default=None):
        """A document in its old JSON shape, or default if never saved."""
        if doc not in DOCUMENTS:
            raise KeyError(doc)
        if not self.has(doc):
            return default
        c = self._conn()
        if doc == "times.json":
            return {self._path(i): t for i, t in c.execute("SELECT id, taken FROM photos WHERE taken IS NOT NULL")}
        if doc in PER_PHOTO:
            return {self._path(i): json.loads(v) for i, v in
                    c.execute("SELECT photo_id, value FROM photo_docs WHERE doc = ?", (doc,))}
        if doc in SETS:
            return sorted(self._path(i) for (i,) in c.execute("SELECT photo_id FROM photo_sets WHERE doc = ?", (doc,)))
        row = c.execute("SELECT value FROM docs WHERE doc = ?", (doc,)).fetchone()
        return self._ids_to_paths(doc, json.loads(row[0])) if row else default

    def put(self, doc, value):
        """Save a whole document (old JSON shape). Only changed rows are written."""
        if doc not in DOCUMENTS:
            raise KeyError(doc)
        with self.tx() as c:
            changed = False
            if not self.has(doc):
                c.execute("INSERT INTO meta VALUES (?, '1')", ("has:" + doc,))
                changed = True
            if doc == "times.json":
                for p, t in value.items():
                    pid = self._id(c, p)
                    cur = c.execute("SELECT taken FROM photos WHERE id = ?", (pid,)).fetchone()[0]
                    if cur != t:
                        c.execute("UPDATE photos SET taken = ? WHERE id = ?", (t, pid))
                        changed = True
            elif doc in PER_PHOTO:
                old = dict(c.execute("SELECT photo_id, value FROM photo_docs WHERE doc = ?", (doc,)))
                new = {self._id(c, p): _dump(v) for p, v in value.items()}
                for pid in old.keys() - new.keys():
                    c.execute("DELETE FROM photo_docs WHERE doc = ? AND photo_id = ?", (doc, pid))
                    changed = True
                for pid, v in new.items():
                    if old.get(pid) != v:
                        c.execute("INSERT OR REPLACE INTO photo_docs VALUES (?, ?, ?)", (doc, pid, v))
                        changed = True
            elif doc in SETS:
                old = {i for (i,) in c.execute("SELECT photo_id FROM photo_sets WHERE doc = ?", (doc,))}
                new = {self._id(c, p) for p in value}
                for pid in old - new:
                    c.execute("DELETE FROM photo_sets WHERE doc = ? AND photo_id = ?", (doc, pid))
                for pid in new - old:
                    c.execute("INSERT INTO photo_sets VALUES (?, ?)", (doc, pid))
                changed |= old != new
            else:
                v = _dump(self._paths_to_ids(c, doc, value))
                row = c.execute("SELECT value FROM docs WHERE doc = ?", (doc,)).fetchone()
                if not row or row[0] != v:
                    c.execute("INSERT OR REPLACE INTO docs VALUES (?, ?)", (doc, v))
                    changed = True
            if changed:
                self._bump(c, doc)

    def update(self, doc, default, fn):
        """Read, change and save a document in one transaction (no lost updates):
        fn(value) changes it in place or returns the new value."""
        with self.tx():
            existed = self.has(doc)
            v = self.get(doc, default)
            before = _dump(v)
            r = fn(v)
            new = v if r is None else r
            if existed or _dump(new) != before:   # nothing to save for a no-op on a new document
                self.put(doc, new)
            return new

    # Photo names inside whole documents are kept as ids.
    def _paths_to_ids(self, c, doc, v):
        return self._convert(doc, v, lambda p: self._id(c, p))

    def _ids_to_paths(self, doc, v):
        return self._convert(doc, v, self._path)

    @staticmethod
    def _convert(doc, v, f):
        if not isinstance(v, dict):
            return v
        v = json.loads(json.dumps(v))
        if doc == "prepared.json" and isinstance(v.get("photos"), list):
            v["photos"] = [f(p) for p in v["photos"]]
        elif doc == "cleanup.json":
            if isinstance(v.get("photos"), dict):
                v["photos"] = {f(p): ({**s, "keeper": f(s["keeper"])} if isinstance(s, dict) and s.get("keeper") else s)
                               for p, s in v["photos"].items()}
            if isinstance(v.get("kept"), list):
                v["kept"] = [f(p) for p in v["kept"]]
        elif doc == "people.json":
            for person in v.get("people", []):
                if isinstance(person.get("cover"), list) and person["cover"]:
                    person["cover"][0] = f(person["cover"][0])
            for key in ("photos", "faces"):
                if isinstance(v.get(key), dict):
                    v[key] = {f(p): x for p, x in v[key].items()}
        return v

    # --- decisions (was decisions.jsonl) --------------------------------
    def log(self, kind, photo=None, t=None, **extra):
        with self.tx() as c:
            c.execute("INSERT INTO decisions (t, kind, photo_id, extra) VALUES (?, ?, ?, ?)",
                      (int(time.time()) if t is None else t, kind, self._id(c, photo) if photo else None,
                       _dump(extra) if extra else None))
            self._bump(c, "decisions")

    def decisions(self):
        out = []
        for t, kind, pid, extra in self._conn().execute("SELECT t, kind, photo_id, extra FROM decisions ORDER BY id"):
            d = {"t": t, "kind": kind, "photo": self._path(pid) if pid else None}
            d.update(json.loads(extra) if extra else {})
            out.append(d)
        return out


# --- moving a client's old JSON files in -------------------------------

def legacy_files(studio_dir):
    """The old data files present in a client's .studio folder."""
    return [d for d in DOCUMENTS + ("decisions.jsonl",) if os.path.exists(os.path.join(studio_dir, d))]


def import_json(studio_dir, dry_run=False):
    """Move a client's JSON files into studio.db. Every document must read back
    exactly as it was in its file before anything moves; then the files go to
    .studio/legacy-json-<date>/ (never deleted). Raises (and leaves no
    database) if anything doesn't match. Returns {document: count}."""
    db = os.path.join(studio_dir, "studio.db")
    if os.path.exists(db):
        raise RuntimeError(f"{db} already exists")
    files = legacy_files(studio_dir)
    original = {}
    for d in files:
        with open(os.path.join(studio_dir, d)) as fh:
            original[d] = [json.loads(l) for l in fh if l.strip()] if d.endswith(".jsonl") else json.load(fh)
    counts = {d: len(v) for d, v in original.items()}
    if dry_run:
        return counts
    try:
        st = Store(studio_dir)
        with st.tx():
            for d in files:
                if d == "decisions.jsonl":
                    for r in original[d]:
                        r = dict(r)
                        st.log(r.pop("kind"), r.pop("photo", None), t=r.pop("t"), **r)
                else:
                    st.put(d, original[d])
        # Verify: everything reads back the same.
        bad = []
        for d in files:
            got = st.decisions() if d == "decisions.jsonl" else st.get(d)
            want = original[d]
            if d in SETS:
                got, want = sorted(got), sorted(want)
            if _dump(got) != _dump(want):
                bad.append(d)
        if bad:
            raise RuntimeError("didn't read back the same: " + ", ".join(bad))
        st._conn().close()
        st._local.c = None
    except BaseException:
        for f in (db, db + "-wal", db + "-shm"):
            if os.path.exists(f):
                os.remove(f)
        raise
    legacy = os.path.join(studio_dir, "legacy-json-" + time.strftime("%Y-%m-%d"))
    os.makedirs(legacy, exist_ok=True)
    for d in files:
        os.replace(os.path.join(studio_dir, d), os.path.join(legacy, d))
    return counts


def open_store(studio_dir):
    """The client's store, moving its old JSON files in the first time."""
    if not os.path.exists(os.path.join(studio_dir, "studio.db")) and legacy_files(studio_dir):
        import_json(studio_dir)
    return Store(studio_dir)


def backup(studio_dir, dest):
    """Copy a client's database to dest with SQLite's own backup (consistent
    even while the app is writing). The copy is one standalone file (no
    -wal/-shm beside it), so it can be moved or kept anywhere."""
    src = sqlite3.connect(os.path.join(studio_dir, "studio.db"), timeout=10)
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        out = sqlite3.connect(dest + ".part")
        try:
            src.backup(out)
            out.execute("PRAGMA journal_mode = DELETE")
        finally:
            out.close()
        for side in ("-wal", "-shm"):   # the copy's own side files (empty by now)
            if os.path.exists(dest + ".part" + side):
                os.remove(dest + ".part" + side)
        os.replace(dest + ".part", dest)
    finally:
        src.close()


def check_backup(path):
    """Why a backup file can't be restored, or None if it's good."""
    try:
        c = sqlite3.connect(path, timeout=10)
        try:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'photos'").fetchone():
                return "it isn't a Photo Studio database"
            if c.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                return "it's from a newer Photo Studio"
            r = c.execute("PRAGMA integrity_check").fetchone()[0]
            return None if r == "ok" else "it's damaged (" + r + ")"
        finally:
            c.close()
    except sqlite3.Error as e:
        return f"it can't be read ({e})"


def restore(studio_dir, src_path, safety):
    """Put a backup back as the client's database, first copying the current
    one to `safety`. Only while Photo Studio is closed.

    SQLite's own copy writes it through the database, so the write-ahead file
    is taken care of. (Copying a backup over studio.db by hand doesn't work:
    a leftover studio.db-wal brings the newer changes back, or damages it.)"""
    why = check_backup(src_path)
    if why:
        raise RuntimeError(f"Can't restore {os.path.basename(src_path)}: {why}")
    if os.path.exists(safety):
        raise RuntimeError(f"{safety} already exists")
    if os.path.exists(os.path.join(studio_dir, "studio.db")):
        backup(studio_dir, safety)
    src = sqlite3.connect(src_path, timeout=10)
    dst = sqlite3.connect(os.path.join(studio_dir, "studio.db"), timeout=10)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode = WAL")
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        dst.close()
        src.close()


if __name__ == "__main__":   # python3 store.py --dry-run CLIENT_FOLDER
    import sys
    dry = "--dry-run" in sys.argv
    for a in [a for a in sys.argv[1:] if not a.startswith("--")]:
        print(a, import_json(os.path.join(a, ".studio"), dry_run=dry))
