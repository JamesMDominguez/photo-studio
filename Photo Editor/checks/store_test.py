"""Tests for store.py, on throwaway folders (never a real client's data).

  python3 checks/store_test.py

1. A small made-up client: import, read back, renames, deleted and restored
   files, rollback, threads writing at once, re-opening.
2. Each real client's JSON, copied to a temp folder (Originals linked, not
   copied): the import must verify, and every document must read back equal.
"""
import json
import os
import shutil
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import store

ok = True


def check(cond, what):
    global ok
    print(("ok  " if cond else "FAIL") + " store: " + what)
    ok &= bool(cond)


def fake_client(root):
    studio, orig = os.path.join(root, ".studio"), os.path.join(root, "Originals")
    os.makedirs(studio)
    os.makedirs(os.path.join(orig, "sub"))
    for i, n in enumerate(["a.JPG", "b.JPG", "sub/c.JPG"]):
        with open(os.path.join(orig, n), "wb") as fh:
            fh.write(bytes([i]) * 1000 + n.encode())
    docs = {
        "edits.json": {"a.JPG": {"exposure": 10, "masks": [{"name": "Sky", "parts": [{"type": "sky"}]}]}, "sub/c.JPG": {"warmth": -5}},
        "best.json": ["a.JPG", "sub/c.JPG"],
        "groups.json": {"a.JPG": "Couple"},
        "notes.json": {"b.JPG": {"text": "too dark", "when": "2026-10-26 10:00"}},
        "aside.json": {"gone.JPG": {"when": "x", "reasons": ["blurry"]}},
        "cleanup.json": {"when": "x", "photos": {"b.JPG": {"keeper": "a.JPG", "reasons": ["duplicate"]}}, "kept": ["sub/c.JPG"]},
        "people.json": {"people": [{"id": "p1", "count": 2, "cover": ["a.JPG", [0.1, 0.2, 0.3, 0.4]]}],
                        "photos": {"a.JPG": ["p1"]}, "faces": {"a.JPG": [[[0.1, 0.2, 0.3, 0.4], "p1"]]}},
        "names.json": {"p1": {"name": "Mom", "role": "parent"}},
        "client.json": {"due": "2026-11-07"},
        "prepared.json": {"done": True, "when": "x", "scenes": {"1": "shade"}, "photos": ["a.JPG", "b.JPG"]},
        "times.json": {"a.JPG": 100.0, "b.JPG": 200.0, "sub/c.JPG": 300.0},
        "signature.json": [],
    }
    for d, v in docs.items():
        with open(os.path.join(studio, d), "w") as fh:
            json.dump(v, fh)
    with open(os.path.join(studio, "decisions.jsonl"), "w") as fh:
        fh.write(json.dumps({"t": 1, "kind": "best_add", "photo": "a.JPG"}) + "\n")
        fh.write(json.dumps({"t": 2, "kind": "aside", "photo": "b.JPG", "why": ["blurry"]}) + "\n")
    return studio, orig, docs


def made_up():
    tmp = tempfile.mkdtemp(prefix="store-test-")
    try:
        studio, orig, docs = fake_client(tmp)
        counts = store.import_json(studio)
        check(counts["edits.json"] == 2 and counts["decisions.jsonl"] == 2, "import counts")
        check(not os.path.exists(os.path.join(studio, "edits.json")) and
              any(d.startswith("legacy-json-") for d in os.listdir(studio)), "old files moved aside, not deleted")
        st = store.Store(studio)
        check(all(json.dumps(st.get(d), sort_keys=True) == json.dumps(v if d not in store.SETS else sorted(v), sort_keys=True)
                  for d, v in docs.items()), "every document reads back as it was")
        check(st.has("signature.json") and not st.has("flags.json"), "which documents exist")
        check([d["kind"] for d in st.decisions()] == ["best_add", "aside"] and st.decisions()[1]["why"] == ["blurry"], "history")
        st.sync_photos(["a.JPG", "b.JPG", "sub/c.JPG"])
        # Rename a file in Finder: its state follows it.
        os.rename(os.path.join(orig, "a.JPG"), os.path.join(orig, "renamed.JPG"))
        st.sync_photos(["renamed.JPG", "b.JPG", "sub/c.JPG"])
        e = st.get("edits.json")
        check("renamed.JPG" in e and "a.JPG" not in e and "renamed.JPG" in st.get("best.json"), "rename keeps edits and picks")
        check(st.get("cleanup.json")["photos"]["b.JPG"]["keeper"] == "renamed.JPG" and
              st.get("people.json")["people"][0]["cover"][0] == "renamed.JPG", "rename followed inside Clean up and people")
        # Delete a file, then restore it.
        shutil.move(os.path.join(orig, "sub/c.JPG"), os.path.join(tmp, "c.JPG"))
        st.sync_photos(["renamed.JPG", "b.JPG"])
        check("sub/c.JPG" not in [p for _, p in st.photos()] and "sub/c.JPG" in st.get("edits.json"), "deleted: hidden, state kept")
        shutil.move(os.path.join(tmp, "c.JPG"), os.path.join(orig, "sub/c.JPG"))
        st.sync_photos(["renamed.JPG", "b.JPG", "sub/c.JPG"])
        check("sub/c.JPG" in [p for _, p in st.photos()] and st.get("edits.json")["sub/c.JPG"] == {"warmth": -5}, "restored: state back")
        # A failed change leaves nothing behind.
        try:
            with st.tx():
                st.put("groups.json", {"b.JPG": "Kids"})
                raise ValueError("boom")
        except ValueError:
            pass
        check(st.get("groups.json") == {"renamed.JPG": "Couple"}, "rollback on error")
        # Only changed rows count as a change.
        r0 = st.revs().get("edits.json")
        st.put("edits.json", st.get("edits.json"))
        check(st.revs().get("edits.json") == r0, "saving the same thing is not a change")
        st.put("edits.json", {**st.get("edits.json"), "b.JPG": {"exposure": 5}})
        check(st.revs().get("edits.json") == r0 + 1, "a real change bumps the revision")
        # Threads writing at once (update() is read-change-write in one transaction).
        def add(i):
            s2 = store.Store(studio)
            for j in range(20):
                s2.update("notes.json", {}, lambda v: v.__setitem__("b.JPG", {"text": "n", "count": v.get("b.JPG", {}).get("count", 0) + 1}))
        ts = [threading.Thread(target=add, args=(i,)) for i in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        check(st.get("notes.json")["b.JPG"]["count"] == 80, "no lost updates with 4 threads")
        # Opening again doesn't import again.
        check(store.open_store(studio).get("groups.json") == {"renamed.JPG": "Couple"}, "re-open: nothing re-imported")
        # A copy of a file is its own photo.
        shutil.copy(os.path.join(orig, "b.JPG"), os.path.join(orig, "b copy.JPG"))
        st.sync_photos(["renamed.JPG", "b.JPG", "sub/c.JPG", "b copy.JPG"])
        ids = dict((p, i) for i, p in st.photos())
        check(ids["b copy.JPG"] != ids["b.JPG"] and "b.JPG" in st.get("notes.json"), "an identical copy is its own photo")
        # Backup and restore: the backup is one file; a restore brings it back even
        # with newer changes still in studio.db-wal, and keeps what was there.
        bk = os.path.join(tmp, "backups", "studio-day.db")
        store.backup(studio, bk)
        check(os.listdir(os.path.dirname(bk)) == ["studio-day.db"], "a backup is one standalone file")
        st.put("groups.json", {"b.JPG": "Kids"})
        store.restore(studio, bk, os.path.join(tmp, "backups", "before.db"))
        check(store.Store(studio).get("groups.json") == {"renamed.JPG": "Couple"}, "restore brings the backup back")
        import sqlite3
        kept = sqlite3.connect(os.path.join(tmp, "backups", "before.db"))
        check("Kids" in kept.execute("SELECT group_concat(value) FROM photo_docs WHERE doc = 'groups.json'").fetchone()[0] or '', "restore keeps what was there before")
        kept.close()
        try:
            store.restore(studio, bk, bk)
            check(False, "restore never writes over a backup")
        except RuntimeError:
            check(True, "restore never writes over a backup")
    finally:
        shutil.rmtree(tmp)


def real_clients():
    import paths
    clients = paths.CLIENTS
    if not os.path.isdir(clients):
        return
    for idx, name in enumerate(sorted(os.listdir(clients)), 1):
        label = f"client {idx}"
        src = os.path.join(clients, name, ".studio")
        live_db = os.path.join(src, "studio.db")
        legacy = sorted(d for d in os.listdir(src) if d.startswith("legacy-json-")) if os.path.isdir(src) else []
        jsondir = src if store.legacy_files(src) else (os.path.join(src, legacy[-1]) if legacy else None)
        if not jsondir:
            continue
        tmp = tempfile.mkdtemp(prefix="store-real-")
        try:
            studio = os.path.join(tmp, ".studio")
            os.makedirs(studio)
            for d in store.legacy_files(jsondir):
                shutil.copy(os.path.join(jsondir, d), studio)
            os.symlink(os.path.join(clients, name, "Originals"), os.path.join(tmp, "Originals"))
            counts = store.import_json(studio)
            check(True, f"{label}: imported and verified ({sum(counts.values())} entries in {len(counts)} files)")
            if os.path.exists(live_db):   # already moved: the live DB holds every document
                live, copy = store.Store(src), store.Store(studio)
                docs = [d for d in store.DOCUMENTS if copy.has(d)]
                check(all(live.has(d) for d in docs), f"{label}: live database has every moved-aside document")
                # Editing since the move changes some; that's expected, so just say which.
                changed = [d for d in docs if json.dumps(live.get(d), sort_keys=True) != json.dumps(copy.get(d), sort_keys=True)]
                if changed:
                    print(f"     (changed since the move: {', '.join(changed)})")
        except Exception as e:
            check(False, f"{label}: import failed: {e}")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    made_up()
    real_clients()
    sys.exit(0 if ok else 1)
