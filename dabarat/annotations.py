"""Sidecar JSON I/O for margin annotations.

Integrity (2026-09-06 / 2026-12-02): every write is atomic (tempfile +
os.replace) and every read-modify-write runs under a per-file lock that
combines an in-process RLock with a cross-process fcntl.flock on a
hidden sibling lock file (.<file>.annotations.lock). Multiple windows
and CLI commands (--annotate, --reply, --resolve) therefore serialize
cleanly instead of clobbering each other. A lock that cannot be taken
within LOCK_TIMEOUT raises LockTimeoutError (a TimeoutError / OSError
subclass) so the request fails loudly rather than proceeding unlocked.

Pure reads of a single sidecar never create lock files: atomic os.replace
guarantees a direct open+fstat+json.load sees either the complete old
sidecar or the complete new one, so browsing read-only directories or
unannotated files leaves zero lock dotfiles behind.

A sidecar that fails to parse is set aside as `<sidecar>.corrupt-<ts>`
instead of being read as empty and then overwritten; the notice is
surfaced once to the client.

Nothing here removes a note because its anchor stopped matching the
document: anchors are taken from rendered text, the source is markdown,
and a note the reader wrote outlives the passage it was written on.
"""

import datetime
import errno
import fcntl
import json
import os
import stat
import sys
import tempfile
import threading
import time
from contextlib import contextmanager


class LockTimeoutError(TimeoutError):
    """Raised when a sidecar/bookmark cross-process lock times out."""


_locks = {}                      # canon lock_path → RLock
_locks_guard = threading.Lock()
_thread_flocks = threading.local()   # per-thread dict: canon lock_path → [fd, depth]
_corrupt_notices = {}            # filepath → backup path (consumed by the server)
_corrupt_lock = threading.Lock()
UNQUARANTINED = "unquarantined"  # notice value when the corrupt file could not be moved

LOCK_TIMEOUT = float(os.environ.get("DABARAT_LOCK_TIMEOUT") or 5.0)
_LOCK_POLL_INTERVAL = 0.02


def _thread_held_map():
    held = getattr(_thread_flocks, "held", None)
    if held is None:
        held = {}
        _thread_flocks.held = held
    return held


def _canon_lock_path(lock_path):
    """Canonicalize the parent directory (handling macOS /var -> /private/var
    aliases so one thread cannot self-deadlock on aliased paths) while keeping
    the basename unresolved so O_NOFOLLOW still refuses symlink lock files."""
    abs_lock = os.path.abspath(lock_path)
    parent = os.path.dirname(abs_lock) or "."
    base = os.path.basename(abs_lock)
    return os.path.join(os.path.realpath(parent), base)


def get_path(filepath):
    """Return the sidecar annotation path for a markdown file."""
    return filepath + ".annotations.json"


def get_resolved_path(filepath):
    """Return the resolved archive path for a markdown file."""
    return filepath + ".annotations.resolved.json"


def get_lock_path(filepath):
    """Return the hidden cross-process lock file path for a markdown file."""
    abs_path = os.path.abspath(filepath)
    directory = os.path.dirname(abs_path) or "."
    basename = os.path.basename(abs_path)
    return _canon_lock_path(os.path.join(directory, f".{basename}.annotations.lock"))


def _lock_for(canon_lock):
    with _locks_guard:
        lock = _locks.get(canon_lock)
        if lock is None:
            lock = _locks[canon_lock] = threading.RLock()
        return lock


@contextmanager
def locked_file(lock_path, timeout=None):
    """Hold an in-process RLock + cross-process fcntl.flock on `lock_path`.

    Re-entrant per thread: nested calls on the same canonical path bump a
    counter without re-opening or re-flocking. Bounded by `timeout` across
    BOTH the in-process RLock and cross-process flock (defaults to
    LOCK_TIMEOUT); raises LockTimeoutError if the lock cannot be acquired
    in time — callers never proceed unlocked.
    """
    canon_lock = _canon_lock_path(lock_path)
    limit = LOCK_TIMEOUT if timeout is None else max(0.0, float(timeout))
    deadline = time.monotonic() + limit
    rlock = _lock_for(canon_lock)

    acquired = rlock.acquire(timeout=limit)
    if not acquired:
        raise LockTimeoutError(
            errno.ETIMEDOUT,
            f"Timed out after {limit:.2f}s waiting for lock",
            canon_lock,
        )

    held = _thread_held_map()
    existing = held.get(canon_lock)
    if existing is not None:
        existing[1] += 1
        try:
            yield
        finally:
            existing[1] -= 1
            rlock.release()
        return

    fd = None
    try:
        parent = os.path.dirname(canon_lock)
        if parent:
            os.makedirs(parent, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(canon_lock, flags, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "Lock path is not a regular file", canon_lock)

        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockTimeoutError(
                        errno.ETIMEDOUT,
                        f"Timed out after {limit:.2f}s waiting for lock",
                        canon_lock,
                    )
                time.sleep(min(_LOCK_POLL_INTERVAL, max(0.0, deadline - time.monotonic())))
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    if time.monotonic() >= deadline:
                        raise LockTimeoutError(
                            errno.ETIMEDOUT,
                            f"Timed out after {limit:.2f}s waiting for lock",
                            canon_lock,
                        )
                    time.sleep(min(_LOCK_POLL_INTERVAL, max(0.0, deadline - time.monotonic())))
                else:
                    raise
    except BaseException:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        rlock.release()
        raise

    held[canon_lock] = [fd, 1]
    try:
        yield
    finally:
        entry = held.pop(canon_lock, None)
        if entry is not None:
            try:
                fcntl.flock(entry[0], fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(entry[0])
            except OSError:
                pass
        rlock.release()


@contextmanager
def locked(filepath, timeout=None):
    """Hold the sidecar lock across a read-modify-write. Re-entrant, so
    read()/write() inside the block take it again without deadlocking."""
    with locked_file(get_lock_path(filepath), timeout=timeout):
        yield


def atomic_write_text(path, text, prefix=".ann-", suffix=".tmp"):
    """Write UTF-8 text atomically via sibling tempfile + os.replace."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=prefix, suffix=suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _stat_key(path):
    """Return 'mtime_ns:size' for `path`, or '0:0' when missing.
    Non-ENOENT OSErrors propagate so unreadable sidecars still surface."""
    try:
        st = os.stat(path)
        return f"{st.st_mtime_ns}:{st.st_size}"
    except FileNotFoundError:
        return "0:0"


def change_key(filepath, include_resolved=False):
    """Stat-only change key for the annotation sidecar (and optional archive)."""
    active_key = _stat_key(get_path(filepath))
    if not include_resolved:
        return active_key
    resolved_key = _stat_key(get_resolved_path(filepath))
    return f"{active_key}|{resolved_key}"


def has_corrupt_notice(filepath):
    """True when an unconsumed quarantine notice is pending for `filepath`."""
    with _corrupt_lock:
        return filepath in _corrupt_notices


def _quarantine(path):
    """Move a sidecar that no longer parses out of the way, keeping it."""
    backup = f"{path}.corrupt-{int(time.time())}"
    try:
        os.replace(path, backup)
    except OSError as e:
        print(f"Warning: annotation sidecar {path} did not parse and could not "
              f"be set aside ({e.strerror or e}) — serving it as empty; fix or "
              f"remove the file", file=sys.stderr)
        return None
    print(f"Warning: annotation sidecar {path} did not parse — kept as "
          f"{os.path.basename(backup)}", file=sys.stderr)
    return backup


def pop_corrupt_notice(filepath):
    """Backup path of a sidecar quarantined since the last call, or None."""
    with _corrupt_lock:
        return _corrupt_notices.pop(filepath, None)


def _read_json_fd(path, default):
    """Open + fstat + json.load from one descriptor (never torn).
    Returns (data, mtime, change_key). Raises ValueError on corrupt JSON
    and propagates non-ENOENT OSErrors."""
    try:
        with open(path, encoding="utf-8") as f:
            st = os.fstat(f.fileno())
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("sidecar root is not an object")
        return data, st.st_mtime, f"{st.st_mtime_ns}:{st.st_size}"
    except FileNotFoundError:
        return dict(default), 0, "0:0"


def _read_json(path, default, *, notice_key=None, quarantine=True, lock_filepath=None):
    """Parse a sidecar with fd-coherent changeKey. Missing -> default without
    creating any lock file. Corrupt JSON -> if `quarantine` is set (and the
    source file exists when `lock_filepath` is given), acquire lock, re-check,
    move aside, and record notice. Any non-ENOENT OSError propagates."""
    try:
        return _read_json_fd(path, default)
    except ValueError:
        if not quarantine:
            return dict(default), 0, "0:0"
        # Ghost tabs never rename or create lock files
        if lock_filepath is not None and not os.path.isfile(lock_filepath):
            return dict(default), 0, "0:0"
        if lock_filepath is not None:
            try:
                with locked(lock_filepath):
                    # Re-check under lock in case another process just replaced it
                    try:
                        return _read_json_fd(path, default)
                    except ValueError:
                        backup = _quarantine(path)
                        with _corrupt_lock:
                            _corrupt_notices[notice_key or path] = backup or UNQUARANTINED
                        return dict(default), 0, _stat_key(path)
            except LockTimeoutError:
                # Someone else holds the lock and may be mid-write: never
                # move the file from under them. (LockTimeoutError is an
                # OSError, so it must be caught before the branch below.)
                raise
            except OSError:
                # Read-only directory: cannot create lock or quarantine
                backup = _quarantine(path)
                with _corrupt_lock:
                    _corrupt_notices[notice_key or path] = backup or UNQUARANTINED
                return dict(default), 0, _stat_key(path)
        backup = _quarantine(path)
        with _corrupt_lock:
            _corrupt_notices[notice_key or path] = backup or UNQUARANTINED
        return dict(default), 0, _stat_key(path)


def _write_json(path, data):
    atomic_write_text(path, json.dumps(data, indent=2), prefix=".ann-", suffix=".tmp")


def _ensure_live(filepath, require_live):
    if require_live and not os.path.isfile(filepath):
        raise FileNotFoundError(errno.ENOENT, "file missing on disk", filepath)


def read(filepath, quarantine=True):
    """Read annotations for a file. Returns (data_dict, mtime).

    Pure reads never create `.annotations.lock` files (writes land atomically
    via os.replace, so direct open+fstat+parse is safe even in read-only dirs
    and never litters unannotated repos). Corrupt files only take the lock
    when quarantining on a live document.
    """
    default = {"version": 1, "annotations": []}
    sc_path = get_path(filepath)
    data, mtime, _ck = _read_json(
        sc_path, default,
        notice_key=filepath,
        quarantine=quarantine,
        lock_filepath=filepath if quarantine else None,
    )
    if not isinstance(data.get("annotations"), list):
        data["annotations"] = []
    return data, mtime


def read_resolved(filepath, quarantine=True):
    """Read resolved annotations archive. Returns data_dict."""
    default = {"version": 1, "resolved": []}
    res_path = get_resolved_path(filepath)
    data, _mtime, _ck = _read_json(
        res_path, default,
        notice_key=filepath,
        quarantine=quarantine,
        lock_filepath=filepath if quarantine else None,
    )
    if not isinstance(data.get("resolved"), list):
        data["resolved"] = []
    return data


def read_snapshot(filepath, include_resolved=False, quarantine=True):
    """Read annotations (and optionally resolved archive) with an fd-coherent
    changeKey so the response can never pair stale notes with a newer key.

    When `include_resolved=True` and at least one sidecar exists on a live
    file, both files are read under one `locked(filepath)` so a concurrent
    resolve/reopen cannot tear active vs. archived notes.
    """
    sc_path = get_path(filepath)
    res_path = get_resolved_path(filepath)
    default_act = {"version": 1, "annotations": []}
    default_res = {"version": 1, "resolved": []}

    if not include_resolved:
        data, mtime, act_ck = _read_json(
            sc_path, default_act,
            notice_key=filepath,
            quarantine=quarantine,
            lock_filepath=filepath if quarantine else None,
        )
        if not isinstance(data.get("annotations"), list):
            data["annotations"] = []
        return {
            "annotations": data["annotations"],
            "mtime": mtime,
            "changeKey": act_ck,
        }

    # Neither sidecar exists -> empty snapshot without creating a lock file
    if not os.path.exists(sc_path) and not os.path.exists(res_path):
        return {
            "annotations": [],
            "resolved": [],
            "mtime": 0,
            "changeKey": "0:0|0:0",
        }

    def _read_both():
        data, mtime, act_ck = _read_json(
            sc_path, default_act,
            notice_key=filepath, quarantine=quarantine,
            lock_filepath=None,
        )
        arch, _, res_ck = _read_json(
            res_path, default_res,
            notice_key=filepath, quarantine=quarantine,
            lock_filepath=None,
        )
        if not isinstance(data.get("annotations"), list):
            data["annotations"] = []
        if not isinstance(arch.get("resolved"), list):
            arch["resolved"] = []
        return {
            "annotations": data["annotations"],
            "resolved": arch["resolved"],
            "mtime": mtime,
            "changeKey": f"{act_ck}|{res_ck}",
        }

    if os.path.isfile(filepath):
        try:
            with locked(filepath):
                return _read_both()
        except PermissionError:
            # Read-only directory: fall back to unlocked fd-coherent reads
            return _read_both()
    return _read_both()


def write(filepath, data):
    """Write annotations to the sidecar JSON file (atomic, locked)."""
    with locked(filepath):
        _write_json(get_path(filepath), data)


def write_resolved(filepath, data):
    """Write resolved archive to the sidecar JSON file (atomic, locked)."""
    with locked(filepath):
        _write_json(get_resolved_path(filepath), data)


def resolve_annotation(filepath, ann_id, *, force_resolve=False, require_live=False):
    """Resolve an active annotation (moving it to the archive), or unresolve
    if it is marked resolved inside the active list (unless `force_resolve` is
    True, e.g. CLI `--resolve`). Returns (found, note)."""
    with locked(filepath):
        _ensure_live(filepath, require_live)
        data, _ = read(filepath)
        target = None
        for ann in data["annotations"]:
            if ann.get("id") == ann_id:
                target = ann
                break
        if target is None:
            return False, None

        was_resolved = target.get("resolved", False)
        if not was_resolved or force_resolve:
            target["resolved"] = True
            target.setdefault("resolved_at", datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat())
            archive = read_resolved(filepath)
            archive["resolved"] = [
                a for a in archive["resolved"] if a.get("id") != ann_id
            ]
            archive["resolved"].append(target)
            write_resolved(filepath, archive)
            data["annotations"] = [
                a for a in data["annotations"] if a.get("id") != ann_id
            ]
        else:
            target["resolved"] = False
            target.pop("resolved_at", None)

        write(filepath, data)
        return True, target


def reopen_annotation(filepath, ann_id, *, require_live=False):
    """Move a resolved annotation from the archive back to the active list,
    dropping duplicate ids across both files. Writes the active list before
    the archive so a crash mid-operation never loses the note.
    Returns (found, note)."""
    with locked(filepath):
        _ensure_live(filepath, require_live)
        data, _ = read(filepath)
        archive = read_resolved(filepath)

        archived_matches = [
            a for a in archive["resolved"] if a.get("id") == ann_id
        ]
        active_matches = [
            a for a in data["annotations"] if a.get("id") == ann_id
        ]

        if not archived_matches and not active_matches:
            return False, None

        if active_matches:
            note = active_matches[-1]
            note["resolved"] = False
            note.pop("resolved_at", None)
            deduped = []
            seen = False
            for a in data["annotations"]:
                if a.get("id") == ann_id:
                    if not seen:
                        deduped.append(note)
                        seen = True
                else:
                    deduped.append(a)
            data["annotations"] = deduped
        else:
            note = dict(archived_matches[-1])
            note["resolved"] = False
            note.pop("resolved_at", None)
            data["annotations"].append(note)

        # Write active first, then prune all copies of ann_id from archive
        write(filepath, data)
        if archived_matches:
            archive["resolved"] = [
                a for a in archive["resolved"] if a.get("id") != ann_id
            ]
            write_resolved(filepath, archive)
        return True, note


def reply_annotation(filepath, ann_id, author, body, *, require_live=False):
    """Append a threaded reply to an active annotation. Returns (found, reply)."""
    with locked(filepath):
        _ensure_live(filepath, require_live)
        data, _ = read(filepath)
        for ann in data["annotations"]:
            if ann.get("id") == ann_id:
                reply = {
                    "author": author,
                    "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "body": body,
                }
                ann.setdefault("replies", []).append(reply)
                write(filepath, data)
                return True, reply
        return False, None


_PATCHABLE_ANCHOR_FIELDS = frozenset((
    "v", "prefix", "suffix", "headingText",
    "pos", "lines", "linesKey", "placedText",
))


def patch_anchors(filepath, patches, *, expected_source_key=None, require_live=False):
    """Refresh v2 anchor fields by annotation id under the cross-process lock (4c).

    `patches` may be a dict `{ann_id: {field: value, ...}}` or a list of
    `{"id": ann_id, ...}` dicts.
    Rules:
    - If `expected_source_key` is given, the source file is stat'd INSIDE the
      lock; a mismatch returns `{"ok": False, "stale": True, "currentChangeKey": ...}`.
    - Ids not currently present in the sidecar are skipped (a stale window
      cannot resurrect a deleted note).
    - `anchor.text` is NEVER modified.
    - If nothing actually changed, the sidecar is not rewritten.
    """
    if isinstance(patches, list):
        patch_map = {}
        for item in patches:
            if isinstance(item, dict) and item.get("id"):
                aid = str(item["id"])
                patch_map[aid] = {k: v for k, v in item.items() if k != "id"}
    elif isinstance(patches, dict):
        patch_map = {str(k): v for k, v in patches.items() if isinstance(v, dict)}
    else:
        raise ValueError("patches must be an object or array")

    with locked(filepath):
        _ensure_live(filepath, require_live)
        if expected_source_key is not None:
            st = os.stat(filepath)
            current_key = f"{st.st_mtime_ns}:{st.st_size}"
            if expected_source_key != current_key:
                return {
                    "ok": False,
                    "stale": True,
                    "currentChangeKey": current_key,
                }

        if not patch_map:
            return {
                "ok": True,
                "updated": 0,
                "skipped": 0,
                "written": False,
                "changeKey": change_key(filepath),
            }

        data, _ = read(filepath)
        by_id = {a.get("id"): a for a in data["annotations"] if isinstance(a, dict)}
        updated = 0
        skipped = 0
        changed = False

        for aid, fields in patch_map.items():
            ann = by_id.get(aid)
            if ann is None:
                skipped += 1
                continue
            anchor = ann.get("anchor")
            if not isinstance(anchor, dict):
                anchor = {}
                ann["anchor"] = anchor
            note_changed = False
            for k, v in fields.items():
                if k not in _PATCHABLE_ANCHOR_FIELDS:
                    continue
                if anchor.get(k) != v or k not in anchor:
                    anchor[k] = v
                    note_changed = True
            if note_changed:
                updated += 1
                changed = True

        if changed:
            write(filepath, data)
        return {
            "ok": True,
            "updated": updated,
            "skipped": skipped,
            "written": changed,
            "changeKey": change_key(filepath),
        }


def delete_annotation(filepath, ann_id, *, require_live=False):
    """Permanently delete an annotation by id (dropping any duplicate copies).
    Returns the removed note dict or None."""
    with locked(filepath):
        _ensure_live(filepath, require_live)
        data, _ = read(filepath)
        removed = None
        kept = []
        for ann in data["annotations"]:
            if ann.get("id") == ann_id:
                if removed is None:
                    removed = ann
            else:
                kept.append(ann)
        if removed is not None:
            data["annotations"] = kept
            write(filepath, data)
        return removed


def read_tags(filepath, quarantine=True):
    """Read tags for a file. Returns list of tag strings."""
    data, _ = read(filepath, quarantine=quarantine)
    return data.get("tags", [])


def add_tag(filepath, tag, *, require_live=False):
    """Add a tag to a file. Returns updated tag list."""
    with locked(filepath):
        _ensure_live(filepath, require_live)
        data, _ = read(filepath)
        tags = data.get("tags", [])
        tag = tag.strip().lower()
        if tag and tag not in tags:
            tags.append(tag)
            data["tags"] = tags
            write(filepath, data)
        return tags


def remove_tag(filepath, tag, *, require_live=False):
    """Remove a tag from a file. Returns updated tag list."""
    with locked(filepath):
        _ensure_live(filepath, require_live)
        data, _ = read(filepath)
        tags = data.get("tags", [])
        tag = tag.strip().lower()
        tags = [t for t in tags if t != tag]
        data["tags"] = tags
        write(filepath, data)
        return tags
