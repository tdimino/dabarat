"""SQLite-backed version history for markdown files (stdlib only).

Every save is a revertible version. Storage is a single database at
~/.dabarat/versions.db: content-addressed zlib blobs plus a versions table
carrying per-file identity (rename-surviving via aliases), timestamps,
diff stats, labels, pins, and a source tag (save/restore/external/import).

Append-only: restores add versions, nothing is destroyed. No coalescing —
an explicit save is a user-declared checkpoint; identical consecutive
content dedups by hash instead. No automatic pruning (measured-first
policy; pin/label columns exist so future pruning can respect them).

The pre-SQLite shadow git repo at ~/.dabarat/history/ is imported once on
first database creation (for every path recoverable from recents and
tab-session files) and then left untouched as a read-only archive.

Version refs are decimal ids serialized as strings; the API keeps the
historical field name "hash" so clients treat refs as opaque.
"""

import datetime
import difflib
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import zlib
from contextlib import contextmanager

DB_PATH = os.path.expanduser("~/.dabarat/versions.db")
HISTORY_DIR = os.path.expanduser("~/.dabarat/history")  # legacy git archive
MAX_VERSION_BYTES = 10 * 1024 * 1024  # files beyond this are saved, not versioned

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    current_path TEXT UNIQUE NOT NULL,
    created_at_us INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS file_aliases (
    file_id INTEGER NOT NULL REFERENCES files(id),
    path TEXT UNIQUE NOT NULL,
    first_seen_us INTEGER NOT NULL,
    last_seen_us INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blobs (
    hash BLOB PRIMARY KEY,
    codec TEXT NOT NULL DEFAULT 'zlib',
    raw_size INTEGER NOT NULL,
    compressed_content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY,
    file_id INTEGER NOT NULL REFERENCES files(id),
    blob_hash BLOB NOT NULL REFERENCES blobs(hash),
    created_at_us INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'save'
        CHECK (source IN ('save', 'restore', 'external', 'import')),
    added INTEGER NOT NULL DEFAULT 0,
    removed INTEGER NOT NULL DEFAULT 0,
    label TEXT,
    pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    filepath_at_time TEXT
);
CREATE INDEX IF NOT EXISTS idx_versions_file_time
    ON versions(file_id, created_at_us DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_versions_time
    ON versions(created_at_us DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_versions_hash ON versions(blob_hash);
CREATE TABLE IF NOT EXISTS baselines (
    window_key TEXT NOT NULL,
    file_id INTEGER NOT NULL REFERENCES files(id),
    version_id INTEGER NOT NULL REFERENCES versions(id),
    updated_at_us INTEGER NOT NULL,
    PRIMARY KEY (window_key, file_id)
);
"""


_initialized_for = None       # DB_PATH whose schema/journal mode were set up
_init_lock = threading.Lock()


def _schema_present(conn):
    """One sqlite_master probe per connection (~µs) so a versions.db that
    is deleted, replaced, or pre-4b gets its full schema automatically."""
    row = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
        " AND name IN ('versions', 'baselines')"
    ).fetchone()
    return row is not None and row[0] == 2


@contextmanager
def _db():
    """Yield a configured connection; commit open work, always close.

    Autocommit mode (isolation_level=None) — write paths take explicit
    BEGIN IMMEDIATE so the write lock is acquired up front rather than on
    first DML, and reads never open transactions at all.
    """
    os.makedirs(os.path.dirname(DB_PATH), mode=0o700, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        # A backup store must survive power loss, not just process death
        conn.execute("PRAGMA synchronous = FULL")
        # journal_mode is persistent in the file and the schema script is
        # idempotent — both ran on every connection (0.57 ms each, once per
        # browse-dir row). Once per process per DB_PATH is enough; the
        # path is part of the key because harnesses redirect DB_PATH.
        global _initialized_for
        if _initialized_for != DB_PATH or not _schema_present(conn):
            with _init_lock:
                if _initialized_for != DB_PATH or not _schema_present(conn):
                    # WAL lets history reads overlap saves; verify it took
                    # (some filesystems refuse) and fall back to rollback
                    mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                    if mode.lower() != "wal":
                        conn.execute("PRAGMA journal_mode = DELETE")
                    _ensure_db(conn)
                    _initialized_for = DB_PATH
        yield conn
        if conn.in_transaction:
            conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_db(conn):
    fresh = not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='versions'"
    ).fetchone()
    conn.executescript(_SCHEMA)
    if fresh:
        conn.execute("PRAGMA user_version = 1")
    _maybe_import_git(conn)


def _now_us():
    return int(time.time() * 1_000_000)


def _decode(raw):
    return raw.decode("utf-8", errors="replace")


def _diff_stats(old_text, new_text):
    diff = difflib.unified_diff(
        old_text.splitlines(), new_text.splitlines(), lineterm=""
    )
    added = removed = 0
    for line in diff:
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def _file_id(conn, filepath, create=False):
    """Resolve a path to its file identity, following rename aliases."""
    path = os.path.abspath(filepath)
    row = conn.execute(
        "SELECT id FROM files WHERE current_path = ?", (path,)
    ).fetchone()
    if row:
        return row[0]
    row = conn.execute(
        "SELECT file_id FROM file_aliases WHERE path = ?", (path,)
    ).fetchone()
    if row:
        return row[0]
    if not create:
        return None
    now = _now_us()
    cur = conn.execute(
        "INSERT INTO files(current_path, created_at_us) VALUES (?, ?)",
        (path, now),
    )
    conn.execute(
        "INSERT OR IGNORE INTO file_aliases(file_id, path, first_seen_us, last_seen_us)"
        " VALUES (?, ?, ?, ?)",
        (cur.lastrowid, path, now, now),
    )
    return cur.lastrowid


def _latest(conn, file_id):
    return conn.execute(
        "SELECT id, blob_hash FROM versions WHERE file_id = ?"
        " ORDER BY created_at_us DESC, id DESC LIMIT 1",
        (file_id,),
    ).fetchone()


def _blob_text(conn, blob_hash):
    row = conn.execute(
        "SELECT compressed_content FROM blobs WHERE hash = ?", (blob_hash,)
    ).fetchone()
    return _decode(zlib.decompress(row[0])) if row else ""


def _insert_version(conn, file_id, filepath, raw, source, created_at_us=None):
    """Insert a version for raw bytes; dedups against the latest. Returns id."""
    blob_hash = hashlib.sha256(raw).digest()
    latest = _latest(conn, file_id)
    if latest and latest[1] == blob_hash:
        return latest[0]
    old_text = _blob_text(conn, latest[1]) if latest else ""
    added, removed = _diff_stats(old_text, _decode(raw))
    conn.execute(
        "INSERT OR IGNORE INTO blobs(hash, raw_size, compressed_content)"
        " VALUES (?, ?, ?)",
        (blob_hash, len(raw), zlib.compress(raw, 6)),
    )
    cur = conn.execute(
        "INSERT INTO versions(file_id, blob_hash, created_at_us, source,"
        " added, removed, filepath_at_time) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (file_id, blob_hash, created_at_us or _now_us(), source,
         added, removed, os.path.abspath(filepath)),
    )
    return cur.lastrowid


def commit(filepath, content=None, source="save"):
    """Record a version. Returns its ref as a string ('' if skipped).

    When `content` is given it is recorded verbatim — callers that just
    wrote the file pass the exact string so a concurrent save can never be
    misattributed by re-reading the file after the fact.
    """
    if content is not None:
        raw = content.encode("utf-8")
    else:
        with open(filepath, "rb") as f:
            raw = f.read()
    if len(raw) > MAX_VERSION_BYTES:
        return ""
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        file_id = _file_id(conn, filepath, create=True)
        version_id = _insert_version(conn, file_id, filepath, raw, source)
        return str(version_id)


def snapshot_external(filepath, content):
    """Version externally-detected disk content. Never raises; returns
    False when the snapshot could not be stored so the caller can say so —
    "every change is revertible" is an invariant worth a banner."""
    try:
        commit(filepath, content=content, source="external")
        return True
    except Exception as exc:
        print(f"Warning: external change to {os.path.basename(filepath)} "
              f"not snapshotted ({exc.__class__.__name__}: {exc})", file=sys.stderr)
        return False


def set_baseline(filepath, window_key, version_ref=None, content=None):
    """Record the last version a window showed for `filepath` (4b).

    If `version_ref` is omitted/empty, uses the file's latest recorded version
    (creating an initial external snapshot from `content` or disk if none
    exists yet). Never commits orphan `files` rows on failure.
    Returns the recorded version ref as a string, or None.
    """
    window_key = str(window_key or "default")[:128]
    if version_ref == "":
        version_ref = None
    if version_ref is not None:
        try:
            vid_req = int(str(version_ref))
        except (ValueError, TypeError):
            raise ValueError("invalid version ref")
    else:
        vid_req = None

    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        file_id = _file_id(conn, filepath, create=False)
        if vid_req is not None:
            if file_id is None:
                conn.rollback()
                return None
            row = conn.execute(
                "SELECT id FROM versions WHERE id = ? AND file_id = ?",
                (vid_req, file_id),
            ).fetchone()
            if row is None:
                conn.rollback()
                return None
            vid = vid_req
        else:
            latest = _latest(conn, file_id) if file_id is not None else None
            if latest:
                vid = latest[0]
            else:
                if content is not None:
                    raw = content.encode("utf-8")
                elif os.path.isfile(filepath):
                    with open(filepath, "rb") as f:
                        raw = f.read()
                else:
                    conn.rollback()
                    return None
                if len(raw) > MAX_VERSION_BYTES:
                    conn.rollback()
                    return None
                if file_id is None:
                    file_id = _file_id(conn, filepath, create=True)
                vid = _insert_version(conn, file_id, filepath, raw, "external")

        now = _now_us()
        conn.execute(
            "INSERT INTO baselines(window_key, file_id, version_id, updated_at_us)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(window_key, file_id) DO UPDATE SET"
            " version_id = excluded.version_id, updated_at_us = excluded.updated_at_us",
            (window_key, file_id, vid, now),
        )
        return str(vid)


def get_baseline(filepath, window_key):
    """Return the last version `window_key` showed for `filepath`, or None."""
    window_key = str(window_key or "default")[:128]
    with _db() as conn:
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return None
        row = conn.execute(
            "SELECT b.version_id, v.blob_hash, v.created_at_us, b.updated_at_us"
            " FROM baselines b JOIN versions v ON v.id = b.version_id"
            " WHERE b.window_key = ? AND b.file_id = ?",
            (window_key, file_id),
        ).fetchone()
        if row is None:
            return None
        vid, blob_hash, ver_us, upd_us = row
        text = _blob_text(conn, blob_hash)
    stamp = datetime.datetime.fromtimestamp(ver_us / 1e6).astimezone()
    shown = datetime.datetime.fromtimestamp(upd_us / 1e6).astimezone()
    return {
        "hash": str(vid),
        "content": text,
        "date": stamp.isoformat(),
        "shownAt": shown.isoformat(),
    }


def list_versions(filepath, limit=50):
    """Return newest-first [{hash, date, message, added, removed, label, pinned, source}]."""
    with _db() as conn:
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return []
        basename = os.path.basename(filepath)
        rows = conn.execute(
            "SELECT id, created_at_us, source, added, removed, label, pinned"
            " FROM versions WHERE file_id = ?"
            " ORDER BY created_at_us DESC, id DESC LIMIT ?",
            (file_id, limit),
        ).fetchall()
    versions = []
    for vid, us, source, added, removed, label, pinned in rows:
        stamp = datetime.datetime.fromtimestamp(us / 1e6).astimezone()
        versions.append({
            "hash": str(vid),
            "date": stamp.isoformat(),
            "message": f"{basename} | +{added}/-{removed} | "
                       f"{stamp.strftime('%Y-%m-%d %H:%M:%S')}",
            "added": added,
            "removed": removed,
            "label": label,
            "pinned": bool(pinned),
            "source": source,
        })
    return versions


def version_summary(filepath):
    """Version count plus newest version ref, without building row dicts.

    One indexed query instead of list_versions() materializing up to 50
    entries — this runs on every save and every browse-dir row.
    """
    with _db() as conn:
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return 0, None
        count, head = conn.execute(
            "SELECT COUNT(*),"
            " (SELECT id FROM versions WHERE file_id = :fid"
            "  ORDER BY created_at_us DESC, id DESC LIMIT 1)"
            " FROM versions WHERE file_id = :fid",
            {"fid": file_id},
        ).fetchone()
    return count, (str(head) if head is not None else None)


def version_summaries(filepaths):
    """{path: (count, head_ref)} for many files on one connection — the
    browse-dir handler asked version_summary() once per row, paying the
    connection setup per file."""
    out = {}
    if not filepaths:
        return out
    with _db() as conn:
        for fp in filepaths:
            file_id = _file_id(conn, fp)
            if file_id is None:
                out[fp] = (0, None)
                continue
            count, head = conn.execute(
                "SELECT COUNT(*),"
                " (SELECT id FROM versions WHERE file_id = :fid"
                "  ORDER BY created_at_us DESC, id DESC LIMIT 1)"
                " FROM versions WHERE file_id = :fid",
                {"fid": file_id},
            ).fetchone()
            out[fp] = (count, str(head) if head is not None else None)
    return out


def list_recent_versions(limit=50):
    """Return newest-first versions across every file:
    [{hash, path, name, date, added, removed, label, pinned, source}]."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT v.id, v.created_at_us, v.source, v.added, v.removed,"
            " v.label, v.pinned, f.current_path"
            " FROM versions v JOIN files f ON f.id = v.file_id"
            " ORDER BY v.created_at_us DESC, v.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    versions = []
    for vid, us, source, added, removed, label, pinned, path in rows:
        stamp = datetime.datetime.fromtimestamp(us / 1e6).astimezone()
        versions.append({
            "hash": str(vid),
            "path": path,
            "name": os.path.basename(path),
            "date": stamp.isoformat(),
            "added": added,
            "removed": removed,
            "label": label,
            "pinned": bool(pinned),
            "source": source,
        })
    return versions


def _version_ref(ref):
    try:
        return int(ref)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid version ref: {ref!r}")


def get_version_content(filepath, ref):
    """Return content of a version, or None. The version must belong to
    the file — a valid ref for another document is not readable through
    this path."""
    version_id = _version_ref(ref)
    with _db() as conn:
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return None
        row = conn.execute(
            "SELECT b.compressed_content FROM versions v"
            " JOIN blobs b ON b.hash = v.blob_hash"
            " WHERE v.id = ? AND v.file_id = ?",
            (version_id, file_id),
        ).fetchone()
    return _decode(zlib.decompress(row[0])) if row else None


def version_change_summary(filepath, ref, max_changed=2, context=1):
    """Excerpt of what a version changed vs its predecessor.

    Returns {"lines": [...], "truncated": bool} where lines carry
    unified-diff prefixes ('+', '-', ' '), or None when the version does
    not belong to the file. The first version diffs against empty; an
    identical-content version (restore-to-same) yields lines=[].
    """
    version_id = _version_ref(ref)
    with _db() as conn:
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return None
        row = conn.execute(
            "SELECT blob_hash, created_at_us FROM versions"
            " WHERE id = ? AND file_id = ?",
            (version_id, file_id),
        ).fetchone()
        if row is None:
            return None
        blob_hash, created_us = row
        prev = conn.execute(
            "SELECT blob_hash FROM versions WHERE file_id = ?"
            " AND (created_at_us < ? OR (created_at_us = ? AND id < ?))"
            " ORDER BY created_at_us DESC, id DESC LIMIT 1",
            (file_id, created_us, created_us, version_id),
        ).fetchone()
        new_text = _blob_text(conn, blob_hash)
        old_text = _blob_text(conn, prev[0]) if prev else ""
    # Cap the scan — the excerpt only ever needs the first hunk, and
    # diffing a multi-MB document line-by-line is wasted work
    old_lines = old_text.splitlines()[:5000]
    new_lines = new_text.splitlines()[:5000]
    lines = []
    changed = 0
    truncated = False
    for line in difflib.unified_diff(old_lines, new_lines,
                                     lineterm="", n=context):
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("@@"):
            if changed:  # first hunk only
                truncated = True
                break
            continue
        if line.startswith(("+", "-")):
            if changed >= max_changed:
                truncated = True
                break
            changed += 1
        lines.append(line)
    return {"lines": lines, "truncated": truncated}


def restore(filepath, ref):
    """Restore file to a version. Append-only: snapshots current state
    first, replaces atomically, then records the restore as a new version."""
    import tempfile

    content = get_version_content(filepath, ref)
    if content is None:
        return None
    fd, tmp_path = tempfile.mkstemp(
        dir=os.path.dirname(filepath), suffix=".tmp", prefix=".dabarat-"
    )
    try:
        raw = content.encode("utf-8")
        while raw:  # os.write may return a short count under disk pressure
            raw = raw[os.write(fd, raw):]
    finally:
        os.close(fd)
    try:
        if os.path.exists(filepath):
            # mkstemp creates 0600 — carry the document's own mode across
            os.chmod(tmp_path, os.stat(filepath).st_mode)
            # Snapshot as late as possible: an external writer landing
            # between an earlier snapshot and the replace would be lost
            commit(filepath)  # dedups if current state is already recorded
        os.replace(tmp_path, filepath)
    except Exception:
        os.unlink(tmp_path)
        raise
    commit(filepath, content=content, source="restore")
    return content


def record_rename(old_path, new_path):
    """Carry file identity across a rename so history follows the document."""
    old_abs, new_abs = os.path.abspath(old_path), os.path.abspath(new_path)
    now = _now_us()
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        file_id = _file_id(conn, old_abs)
        if file_id is None:
            return
        conn.execute(
            "UPDATE files SET current_path = ? WHERE id = ?", (new_abs, file_id)
        )
        # Retire the old-path alias: a NEW file created at the old path later
        # must get a fresh identity, not inherit this document's history
        # (restore would otherwise overwrite it with unrelated content)
        conn.execute("DELETE FROM file_aliases WHERE path = ?", (old_abs,))
        conn.execute(
            "INSERT INTO file_aliases(file_id, path, first_seen_us, last_seen_us)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(path) DO UPDATE SET file_id = ?, last_seen_us = ?",
            (file_id, new_abs, now, now, file_id, now),
        )


def set_pinned(filepath, ref, pinned):
    """Pin/unpin a version (pinned versions are exempt from future pruning)."""
    version_id = _version_ref(ref)
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return False
        cur = conn.execute(
            "UPDATE versions SET pinned = ? WHERE id = ? AND file_id = ?",
            (1 if pinned else 0, version_id, file_id),
        )
        return cur.rowcount > 0


def set_label(filepath, ref, label):
    """Name a version (empty label clears it)."""
    version_id = _version_ref(ref)
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        file_id = _file_id(conn, filepath)
        if file_id is None:
            return False
        cur = conn.execute(
            "UPDATE versions SET label = ? WHERE id = ? AND file_id = ?",
            (label or None, version_id, file_id),
        )
        return cur.rowcount > 0


# ── Legacy git-repo import ──────────────────────────────────────────────

def _git_candidate_paths():
    """Paths whose legacy histories can be mapped: the git repo tracked
    files under sha256(abspath)[:12]_basename, so recovery requires
    recomputing keys from every path we know about."""
    candidates = set()
    config_dir = os.path.dirname(DB_PATH)
    recent_file = os.path.join(config_dir, "recent.json")
    try:
        with open(recent_file, encoding="utf-8") as f:
            for entry in json.load(f).get("entries", []):
                path = entry.get("path")
                if path:
                    candidates.add(os.path.abspath(path))
    except (OSError, ValueError, AttributeError):
        pass
    instances_dir = os.path.join(config_dir, "instances")
    try:
        for name in os.listdir(instances_dir):
            if not name.endswith(".tabs.json"):
                continue
            try:
                with open(os.path.join(instances_dir, name), encoding="utf-8") as f:
                    for path in json.load(f).get("tabs", []):
                        candidates.add(os.path.abspath(path))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
    except OSError:
        pass
    return candidates


_import_checked = False


def _collect_git_history():
    """Extract (path, [(raw_bytes, created_at_us), ...]) from the legacy repo.

    Pure subprocess I/O — runs with no database lock held. One cat-file
    --batch call streams every revision's content; per-commit `git show`
    subprocesses would stall first launch for seconds on real histories.
    """
    collected = []
    for path in sorted(_git_candidate_paths()):
        key = hashlib.sha256(path.encode()).hexdigest()[:12]
        tracked = f"{key}_{os.path.basename(path)}"
        log = subprocess.run(
            ["git", "log", "--reverse", "--format=%H|%aI", "--", tracked],
            cwd=HISTORY_DIR, capture_output=True, text=True, timeout=30,
        )
        if log.returncode != 0 or not log.stdout.strip():
            continue
        revisions_meta = [tuple(line.split("|", 1))
                          for line in log.stdout.strip().splitlines()
                          if "|" in line]
        if not revisions_meta:
            continue
        batch_input = "".join(f"{h}:{tracked}\n" for h, _ in revisions_meta)
        batch = subprocess.run(
            ["git", "cat-file", "--batch"],
            cwd=HISTORY_DIR, input=batch_input.encode(),
            capture_output=True, timeout=60,
        )
        if batch.returncode != 0:
            continue
        out = batch.stdout
        pos = 0
        revisions = []
        for _, date_iso in revisions_meta:
            nl = out.find(b"\n", pos)
            if nl < 0:
                break
            header = out[pos:nl].split()
            pos = nl + 1
            if len(header) < 3 or header[1] != b"blob":
                # "<sha> missing" carries no body; any other object type
                # does — skip its content or the next header parse corrupts
                if len(header) >= 3:
                    pos += int(header[2]) + 1
                continue
            size = int(header[2])
            raw = out[pos:pos + size]
            pos += size + 1  # trailing newline after each object
            try:
                us = int(datetime.datetime.fromisoformat(date_iso)
                         .timestamp() * 1_000_000)
            except ValueError:
                us = _now_us()
            revisions.append((raw, us))
        # Clamp timestamps monotonically non-decreasing (git author dates can
        # be out of order) and never in the future — _latest() orders by
        # created_at_us, so a stray future date would permanently occupy the
        # head slot and break dedup for every later save
        now = _now_us()
        prev_us = 0
        clamped = []
        for raw, us in revisions:
            us = max(prev_us + 1, min(us, now))
            prev_us = us
            clamped.append((raw, us))
        if clamped:
            collected.append((path, clamped))
    return collected


def _maybe_import_git(conn):
    """One-time, idempotent import of the legacy shadow git repo. The repo
    itself is left untouched as a read-only archive — unmappable paths
    (renamed or forgotten files) remain recoverable there by hand."""
    global _import_checked
    if _import_checked:
        return
    if not os.path.isdir(os.path.join(HISTORY_DIR, ".git")):
        _import_checked = True
        return
    if conn.execute(
        "SELECT 1 FROM meta WHERE key = 'git_import_done'"
    ).fetchone():
        _import_checked = True
        return
    try:
        # Subprocess extraction runs before the write transaction so the
        # database is never locked during multi-second git I/O
        collected = _collect_git_history()
        conn.execute("BEGIN IMMEDIATE")
        # Another process may have finished the import while we collected
        if conn.execute(
            "SELECT 1 FROM meta WHERE key = 'git_import_done'"
        ).fetchone():
            conn.execute("COMMIT")
            return
        for path, revisions in collected:
            file_id = _file_id(conn, path, create=True)
            for raw, us in revisions:
                _insert_version(conn, file_id, path, raw,
                                "import", created_at_us=us)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES ('git_import_done', '1')"
        )
        conn.execute("COMMIT")
    except Exception as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        print(f"Warning: legacy history import failed: {e!r}", file=sys.stderr)
    finally:
        # Never retry within this process — a failing import (corrupt repo,
        # missing git binary) would otherwise tax every history operation
        # with subprocess overhead. A restart retries the idempotent import.
        _import_checked = True
