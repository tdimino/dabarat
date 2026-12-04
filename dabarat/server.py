"""HTTP server — serves the HTML shell and API endpoints."""

import datetime
import gzip
import hashlib
import http.server
import json
import mimetypes
import os
import select
import socket
import sys
import threading
import time
import uuid
from urllib.parse import urlparse, parse_qs, unquote

from . import annotations
from . import bookmarks
from . import feedback
from . import frontmatter
from . import history
from . import recent
from . import workspace
from .template import get_html

# Ceiling on hook-pushed (auto=True) tabs per window; user-opened tabs
# are not counted. Env var is case-insensitive per house convention.
MAX_AUTO_TABS = int(
    os.environ.get("DABARAT_MAX_AUTO_TABS")
    or os.environ.get("dabarat_max_auto_tabs")
    or 30)


# Content types a browser will render as a document with script enabled.
# Anything served from a document's folder on the app origin with one of
# these types gets `Content-Security-Policy: sandbox` (see _scriptable_type).
_SANDBOXED_STATIC_TYPES = frozenset((
    "text/html", "application/xhtml+xml", "image/svg+xml",
    "text/xml", "application/xml", "text/javascript", "application/javascript",
))


def _scriptable_type(ctype):
    """True for the exact set above plus the open-ended `*/*+xml` family
    (rss, atom, xslt, kml, gpx, mathml…): browsers render every +xml type
    as an XML document, and an XHTML-namespaced <script> island inside
    one runs on the origin just like notes.html would."""
    return ctype in _SANDBOXED_STATIC_TYPES or ctype.endswith("+xml")


_browse_cache = {}  # keyed by (dirpath, ((name, mtime_ns, size), ...)) → response dict
_browse_cache_lock = threading.Lock()
_partial_noted = set()       # browse-dir paths already warned about (once each)
_sidecar_warned = set()      # request paths already warned about (once each)
_sidecar_warned_lock = threading.Lock()


def _note_partial(path, exc):
    """A browse-dir row that could not be fully read counts into the
    response's `partial` and is named once on stderr — never silent."""
    with _sidecar_warned_lock:
        if path in _partial_noted:
            return
        _partial_noted.add(path)
    print(f"Warning: browse-dir could not read {path}: {exc!r}", file=sys.stderr)
_BROWSE_CACHE_MAX = 20

_active_workspace_path = None  # Path to the active .dabarat-workspace file
_active_workspace = None       # Parsed workspace dict (or None)
_workspace_lock = threading.Lock()

_reviews = {}                  # review_token → review state dict (4e)
_reviews_lock = threading.Lock()
_VALID_VERDICTS = frozenset(("approved", "approved-with-notes", "changes-requested"))
_REVIEW_LIVE = ("pending", "deciding")   # statuses a waiter keeps waiting through
_REVIEW_TERMINAL_TTL = 60.0   # seconds to retain decided/dismissed/superseded tokens
_REVIEW_DETACHED_MAX = 64      # cap on retained detached reviews
_REVIEW_UNWATCHED_TTL = 12 * 3600.0   # no waiter and no browser heartbeat ever: detach
_REVIEW_HEARTBEAT_TTL = 90.0   # seconds after last browser heartbeat before assuming crash
_REVIEW_WAITER_GRACE = 10.0    # seconds between /api/review/wait polls before detaching


def _clean_str(val):
    """Return val if it is a str without NUL bytes, else None."""
    if isinstance(val, str) and "\x00" not in val:
        return val
    return None


def _parse_break_before(raw):
    """Validate comma-separated heading levels (h1, h2). Returns normalized str or None on invalid."""
    if not raw:
        return ""
    parts = [p.strip().lower() for p in str(raw).split(",") if p.strip()]
    if not parts or any(p not in ("h1", "h2") for p in parts):
        return None
    return ",".join(dict.fromkeys(parts))

_on_tabs_changed = None  # Optional callback wired by __main__ — fires after tab add/close/rename
_tabs_changed_warned = False

# Transport: bodies above this many bytes are gzipped when the client
# accepts it (below it the gzip header costs more than it saves); the
# compressed shell is memoized by ETag so a reload costs no CPU.
_GZIP_MIN_BYTES = 1400
_BODY_MAX_BYTES = 10 * 1024 * 1024   # POST body cap; larger → 413 + close, never read


class _BodyTooLarge(ValueError):
    """Content-Length above _BODY_MAX_BYTES (raised before any read)."""
_gz_cache = {}          # etag → gzip bytes (shell only)
_gz_cache_lock = threading.Lock()
_GZ_CACHE_MAX = 8

_CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".dabarat", "config.json")
_VALID_THEMES = {
    'kaphtor', 'kaphtor-day', 'plasma', 'plasma-light',
    'ink', 'vellum', 'mocha', 'latte',
    'rose-pine', 'rose-pine-dawn', 'tokyo-storm', 'tokyo-light', '_custom',
}


def _read_config():
    try:
        with open(_CONFIG_PATH) as f:
            data = json.loads(f.read(8192))
            return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _write_config(data):
    import tempfile
    config_dir = os.path.dirname(_CONFIG_PATH)
    os.makedirs(config_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=config_dir, suffix=".json")
    try:
        os.write(fd, json.dumps(data, indent=2).encode())
        os.close(fd)
        os.replace(tmp, _CONFIG_PATH)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _notify_tabs_changed():
    global _tabs_changed_warned
    cb = _on_tabs_changed
    if cb:
        try:
            cb()
        except Exception as e:
            # Never break a request over persistence, but say so once —
            # a silently dead callback means crash recovery quietly stopped
            if not _tabs_changed_warned:
                _tabs_changed_warned = True
                import sys
                print(f"Warning: tab-state persistence failing ({e!r})", file=sys.stderr)


class PreviewHandler(http.server.BaseHTTPRequestHandler):
    # Keep-alive: the client polls twice a second per window, so HTTP/1.0's
    # connection-per-request meant a new socket and thread every 250 ms.
    # Every body path emits Content-Length (via _send_bytes) so the
    # connection can be reused; an idle socket times out after 30 s and
    # the handler thread exits (daemon threads, non-blocking server_close).
    protocol_version = "HTTP/1.1"
    timeout = 30

    _tabs = {}
    _tabs_lock = threading.Lock()
    # Monotonic counter for non-destructive tab activation (2h). Seeded from
    # the clock so a restarted server starts above anything the previous
    # process handed out: a window that outlives the restart keeps its old
    # high-water mark and would otherwise ignore the next N activations.
    _activate_seq = time.time_ns() // 1_000_000
    _file_write_lock = threading.Lock()  # serializes save/restore/rename check-then-write
    default_author = "Tom"
    _server_port = 3031
    _server_ref = None      # set by cmd_serve — enables /api/shutdown
    _max_instances = 5      # set by cmd_serve from --max-instances

    def log_message(self, format, *args):
        pass

    @classmethod
    def get_or_create_tab(cls, filepath, auto=False):
        """Return (tab_id, existing). Dup-check and insert share one lock
        acquisition, so concurrent adds of the same path cannot create
        duplicate tabs. Content is populated afterward via _refresh_tab
        (fd-coherent read).

        `auto=True` marks a tab pushed by automation (Claude Code hooks)
        rather than opened by the user. Auto tabs are capped at
        MAX_AUTO_TABS — oldest evicted first — so a long-lived window
        cannot accrete hundreds of unrequested files. A user save clears
        the flag (see _update_tab_content); user-opened tabs are never
        evicted."""
        canon = os.path.realpath(filepath)
        # Lock order: `_tabs_lock` and `_reviews_lock` are never held together.
        # Snapshot the review-protected paths before taking `_tabs_lock`.
        protected = cls._pending_review_paths() if auto else set()
        with cls._tabs_lock:
            for tid, t in cls._tabs.items():
                if os.path.realpath(t["filepath"]) == canon:
                    if not auto:
                        t["auto"] = False
                    return tid, True
            tab_id = uuid.uuid4().hex[:8]
            cls._tabs[tab_id] = {
                "filepath": filepath,
                "content": "",
                "mtime": 0,
                "change_key": None,
                "auto": bool(auto),
            }
            if auto:
                # dict preserves insertion order, so the first auto tabs
                # are the oldest; tabs with a pending review are exempt (4e)
                auto_ids = [
                    i for i, t in cls._tabs.items()
                    if t.get("auto") and os.path.realpath(t["filepath"]) not in protected
                ]
                for victim in auto_ids[:max(0, len(auto_ids) - MAX_AUTO_TABS)]:
                    del cls._tabs[victim]
        snap = cls._refresh_tab(tab_id) or {}
        # Track in recent files
        try:
            recent.add_entry(filepath, content=snap.get("content", ""))
        except Exception:
            pass
        _notify_tabs_changed()
        return tab_id, False

    @classmethod
    def add_tab(cls, filepath):
        return cls.get_or_create_tab(filepath)[0]

    @classmethod
    def _tab_filepath(cls, tab_id):
        """Thread-safe filepath lookup. Returns None if the tab is gone."""
        with cls._tabs_lock:
            tab = cls._tabs.get(tab_id)
            return tab["filepath"] if tab else None

    @classmethod
    def _activate_tab(cls, tab_id):
        """Mark a tab as the one windows should switch to. Returns its new
        activation number, or 0 if the tab is gone."""
        with cls._tabs_lock:
            tab = cls._tabs.get(tab_id)
            if tab is None:
                return 0
            cls._activate_seq += 1
            tab["activate_seq"] = cls._activate_seq
            return cls._activate_seq

    @classmethod
    def _remove_tabs(cls, pick):
        """Close the tabs `pick(open_ids)` names, under one lock acquisition.
        Returns the closed tabs' filepaths."""
        with cls._tabs_lock:
            closed = []
            for t in pick(list(cls._tabs)):
                tab = cls._tabs.pop(t, None) if isinstance(t, str) else None
                if tab is not None:
                    closed.append(tab["filepath"])
            return closed

    @classmethod
    def _tab_dirs(cls):
        """Thread-safe snapshot of open-tab directories."""
        with cls._tabs_lock:
            return [os.path.dirname(t["filepath"]) for t in cls._tabs.values()]

    @staticmethod
    def _expire_and_prune_reviews_locked():
        """Expire stale pending reviews (crashed browser or vanished waiter)
        and prune old terminal/detached records. Caller holds `_reviews_lock`."""
        now = time.monotonic()
        terminal_del = []
        detached_tokens = []
        for tok, r in _reviews.items():
            st = r.get("status")
            if st == "pending":
                hb = r.get("last_heartbeat")
                if hb is not None and (now - hb) > _REVIEW_HEARTBEAT_TTL:
                    r["status"] = "dismissed"
                    r["activate_pending"] = False
                    r["ended_at"] = now
                    r["event"].set()
                    continue
                wd = r.get("wait_deadline")
                if (r.get("wait_mode") and not r.get("waiter_active")
                        and wd is not None and now > wd):
                    r["status"] = "detached"
                    r["waiter_connected"] = False
                    r["activate_pending"] = False
                    r["ended_at"] = now
                    r["event"].set()
                    continue
                # Started without --wait and never seen by a browser: stop
                # holding the tab (eviction exemption, activate flag). Detached,
                # not dismissed, so a late verdict still persists.
                if (not r.get("wait_mode") and hb is None
                        and (now - r.get("created", now)) > _REVIEW_UNWATCHED_TTL):
                    r["status"] = "detached"
                    r["activate_pending"] = False
                    r["ended_at"] = now
                    r["event"].set()
                    continue
            elif st in ("decided", "dismissed", "superseded"):
                ended = r.get("ended_at") or r.get("created", now)
                if (now - ended) > _REVIEW_TERMINAL_TTL:
                    terminal_del.append(tok)
            elif st == "detached":
                detached_tokens.append((r.get("ended_at") or r.get("created", now), tok))
        for tok in terminal_del:
            _reviews.pop(tok, None)
        if len(detached_tokens) > _REVIEW_DETACHED_MAX:
            detached_tokens.sort()
            for _, tok in detached_tokens[:len(detached_tokens) - _REVIEW_DETACHED_MAX]:
                _reviews.pop(tok, None)

    @classmethod
    def _pending_review_paths(cls):
        """Set of canonical filepaths currently holding a pending review (4e)."""
        with _reviews_lock:
            cls._expire_and_prune_reviews_locked()
            return {
                os.path.realpath(r["filepath"])
                for r in _reviews.values()
                if r.get("status") in _REVIEW_LIVE
            }

    @classmethod
    def _pending_review_for_path(cls, filepath):
        """Return (token, activate_pending, round) for a pending review, or None."""
        target = os.path.realpath(filepath)
        with _reviews_lock:
            cls._expire_and_prune_reviews_locked()
            for tok, r in _reviews.items():
                if r.get("status") == "pending" and os.path.realpath(r["filepath"]) == target:
                    return tok, bool(r.get("activate_pending")), r.get("round", 1)
        return None

    @staticmethod
    def _dismiss_reviews_for_paths(paths=None, dismiss_all=False):
        """Mark matching pending reviews as dismissed and wake their waiters."""
        targets = {os.path.realpath(p) for p in (paths or [])}
        now = time.monotonic()
        count = 0
        with _reviews_lock:
            for r in _reviews.values():
                if r.get("status") != "pending":
                    continue
                if dismiss_all or os.path.realpath(r["filepath"]) in targets:
                    r["status"] = "dismissed"
                    r["activate_pending"] = False
                    r["ended_at"] = now
                    r["event"].set()
                    count += 1
        return count

    @classmethod
    def _update_tab_content(cls, tab_id, content, filepath, st=None):
        """Write-back the tab cache after a successful save/restore.

        Pass `st` (an os.stat_result of exactly the bytes written — e.g.
        fstat of the temp file before os.replace, since rename preserves
        inode metadata) to guarantee content and change_key describe the
        same version. Without it, falls back to a path stat; on stat
        failure the previous cache metadata is kept rather than fabricated.
        Returns (mtime, change_key).
        """
        if st is None:
            try:
                st = os.stat(filepath)
            except Exception:
                st = None
        with cls._tabs_lock:
            tab = cls._tabs.get(tab_id)
            if st is not None:
                mtime, change_key = st.st_mtime, f"{st.st_mtime_ns}:{st.st_size}"
            elif tab:
                mtime, change_key = tab["mtime"], tab.get("change_key", "0:0")
            else:
                mtime, change_key = 0, "0:0"
            if tab:
                tab["content"] = content
                tab["mtime"] = mtime
                tab["change_key"] = change_key
                tab["auto"] = False  # the user saved it — it is theirs now
        return mtime, change_key

    @classmethod
    def _refresh_tab(cls, tab_id):
        """Re-read the file into the tab cache if it changed on disk.

        Change detection uses st_mtime_ns + size (float mtime equality can
        miss sub-second rewrites). File I/O runs outside the lock; the
        write-back re-checks the tab still exists. Returns a snapshot dict
        of the tab, or None if the tab is gone.
        """
        with cls._tabs_lock:
            tab = cls._tabs.get(tab_id)
            if tab is None:
                return None
            filepath = tab["filepath"]
            change_key = tab.get("change_key")
        file_missing = False
        file_error = None
        try:
            # fstat + read from one descriptor so content and change_key
            # always describe the same file version (a concurrent atomic
            # replace between stat and read would otherwise tear them)
            with open(filepath) as f:
                st = os.fstat(f.fileno())
                new_key = f"{st.st_mtime_ns}:{st.st_size}"
                content = f.read() if new_key != change_key else None
            if content is not None:
                with cls._tabs_lock:
                    tab = cls._tabs.get(tab_id)
                    if tab is None:
                        return None
                    # Generation guard: only write back over the key we
                    # observed — a concurrent refresh that already stored
                    # a different (possibly newer) version wins
                    if tab.get("change_key") == change_key:
                        tab["content"] = content
                        tab["mtime"] = st.st_mtime
                        tab["change_key"] = new_key
                        accepted = True
                    else:
                        # A concurrent refresh/save superseded this read —
                        # versioning the stale content would create a phantom
                        # entry timestamped after the version that replaced it
                        accepted = False
                # Externally-changed content becomes a version the moment
                # polling observes it — every change to an open file is
                # revertible no matter who wrote it (dedups by hash)
                if accepted:
                    ok = history.snapshot_external(filepath, content)
                    with cls._tabs_lock:
                        tab = cls._tabs.get(tab_id)
                        if tab is not None and not ok:
                            tab["snapshot_failed"] = True
        except FileNotFoundError:
            # Deleted/moved underneath us — keep serving the cached content
            # (a save can recreate the file) but tell the client
            file_missing = True
        except Exception as e:
            # PermissionError, UnicodeDecodeError, IsADirectoryError, … —
            # cached content still serves, but masking this as "no change"
            # would let the user edit over external changes unknowingly
            file_error = e.__class__.__name__
        with cls._tabs_lock:
            tab = cls._tabs.get(tab_id)
            if tab is None:
                return None
            snap = dict(tab)
        snap["file_missing"] = file_missing
        snap["file_error"] = file_error
        return snap

    def _read_body(self):
        """Consume the request body. Raises ValueError on a malformed,
        negative, or chunked body and _BodyTooLarge above the cap; the
        caller answers 400/413 and closes the socket rather than reading
        (under keep-alive an unread body would be parsed as the next
        request line, and reading it would let a foreign page make this
        thread allocate the whole thing). Only runs after _check_origin."""
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("chunked bodies unsupported")
        length = int(self.headers.get("Content-Length", 0))
        if length < 0:
            raise ValueError("negative Content-Length")
        if not length:
            return {}
        if length > _BODY_MAX_BYTES:
            raise _BodyTooLarge(length)
        try:
            parsed = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, ValueError):
            return {}
        if not isinstance(parsed, dict):
            raise ValueError("JSON object required")
        return parsed

    def _accepts_gzip(self):
        ae = self.headers.get("Accept-Encoding", "")
        return any(tok.strip().split(";")[0] == "gzip" for tok in ae.split(","))

    def _send_bytes(self, status, ctype, data, cache_control="no-cache",
                    etag=None, extra_headers=None):
        """The one body-emitting path for JSON and the HTML shell.

        Always sets Content-Length (keep-alive needs it) and
        Vary: Accept-Encoding; gzips bodies above _GZIP_MIN_BYTES when the
        client accepts it. Binary static files and preview images have
        their own handlers — already-compressed bytes must not come
        through here.
        """
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        if etag:
            self.send_header("ETag", etag)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Vary", "Accept-Encoding")
        if len(data) > _GZIP_MIN_BYTES and self._accepts_gzip():
            gz = None
            if etag:
                with _gz_cache_lock:
                    gz = _gz_cache.get(etag)
            if gz is None:
                # mtime=0 keeps the output deterministic for a given input
                gz = gzip.compress(data, compresslevel=5, mtime=0)
                if etag:
                    with _gz_cache_lock:
                        if len(_gz_cache) >= _GZ_CACHE_MAX:
                            _gz_cache.pop(next(iter(_gz_cache)))
                        _gz_cache[etag] = gz
            data = gz
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self._headers_sent = True
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json_response(self, data, status=200, extra_headers=None):
        self._send_bytes(status, "application/json",
                         json.dumps(data, default=str).encode(),
                         extra_headers=extra_headers)

    @staticmethod
    def _timing(t0, name="total"):
        """Server-Timing header value — the project's first perf signal
        (DevTools → Network → Timing shows it; not asserted by any net)."""
        return {"Server-Timing": f"{name};dur={(time.perf_counter() - t0) * 1000:.2f}"}

    def _check_origin(self):
        """Reject POST/PUT/DELETE from foreign origins (CSRF protection)."""
        if self.command in ("POST", "PUT", "DELETE"):
            origin = self.headers.get("Origin", "")
            port = self._server_port
            allowed = {
                f"http://localhost:{port}",
                f"http://127.0.0.1:{port}",
            }
            if port == 80:
                allowed |= {"http://localhost", "http://127.0.0.1"}
            if not origin or origin not in allowed:
                # Runs BEFORE the body is read: a foreign page must not be
                # able to make this thread buffer its payload. The unread
                # body would desync a reused socket, so close it — the
                # Connection header also flips close_connection.
                self._json_response(
                    {"error": "origin header required" if not origin else "forbidden"},
                    403, extra_headers={"Connection": "close"})
                return False
        return True

    def _check_get_site(self):
        """GET counterpart of _check_origin. The server binds 127.0.0.1, so
        a Host that is not ours means DNS rebinding (evil.example resolving
        to 127.0.0.1 — the browser still sends Host: evil.example:port) and
        every GET body would be readable cross-origin. A request a foreign
        page makes with fetch()/<img> carries Sec-Fetch-Site: cross-site;
        for /api/* that is refused outright (an opaque no-cors fetch of
        /api/browse-dir used to widen the preview-image allowlist), for
        the shell and static files only non-navigations are refused so a
        link from elsewhere into a document still opens. Clients that
        send no Host (HTTP/1.0 tools) or no Sec-Fetch-* (non-browsers)
        pass — neither can be forged from a browser."""
        port = self._server_port
        host = self.headers.get("Host", "")
        ours = [f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"]
        if port == 80:
            ours += ["127.0.0.1", "localhost", "[::1]"]  # browsers omit :80
        if host and host not in ours:
            self._json_response({"error": "bad host"}, 400,
                                extra_headers={"Connection": "close"})
            return False
        site = self.headers.get("Sec-Fetch-Site", "")
        if site and site not in ("same-origin", "none"):
            is_api = urlparse(self.path).path.startswith("/api/")
            if is_api or self.headers.get("Sec-Fetch-Mode") != "navigate":
                self._json_response({"error": "forbidden"}, 403)
                return False
        return True

    # Routes whose handlers read or write a sidecar and answer only at their
    # end. annotations._read_json lets EACCES/EIO propagate by design (a
    # read-modify-write that treated them as "empty" would wipe the file),
    # so these get a JSON 500 instead of a dropped connection and a
    # traceback per 500 ms poll.
    _SIDECAR_ROUTES = frozenset((
        "/api/annotations", "/api/annotations/patch", "/api/feedback",
        "/api/review/start", "/api/review/verdict",
        "/api/tags", "/api/annotate", "/api/resolve", "/api/reopen",
        "/api/reply", "/api/delete-annotation",
    ))

    def _live_tab_filepath(self, tab_id):
        """Return filepath for a tab whose source file still exists on disk.
        Writes a 404 (unknown tab) or 409 {fileMissing: true} (ghost tab)
        response and returns None otherwise — a ghost tab never writes a
        sidecar under the old filename (1j)."""
        if not isinstance(tab_id, str) or not tab_id:
            self._json_response({"error": "tab not found"}, 404)
            return None
        filepath = self._tab_filepath(tab_id)
        if not filepath:
            self._json_response({"error": "tab not found"}, 404)
            return None
        if not os.path.isfile(filepath):
            self._json_response({
                "error": "file missing on disk",
                "fileMissing": True,
            }, 409)
            return None
        return filepath

    def do_GET(self):
        self._headers_sent = False
        self._dispatch_guarded(self._do_GET)

    def do_POST(self):
        self._headers_sent = False
        self._dispatch_guarded(self._do_POST)

    def _dispatch_guarded(self, handler):
        try:
            handler()
        except OSError as e:
            path = urlparse(self.path).path
            if (self._headers_sent
                    or path not in self._SIDECAR_ROUTES
                    or isinstance(e, ConnectionError)
                    or (isinstance(e, TimeoutError) and not isinstance(e, annotations.LockTimeoutError))):
                raise
            detail = f"{e.__class__.__name__}: {e.strerror or e}"
            with _sidecar_warned_lock:
                first = path not in _sidecar_warned
                _sidecar_warned.add(path)
            if first:
                print(f"Warning: annotation sidecar unavailable for {path}: "
                      f"{detail} ({e.filename})", file=sys.stderr)
            self._json_response({"error": detail, "sidecar": True}, 500)

    def _do_GET(self):
        if not self._check_get_site():
            return
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if parsed.path == "/api/content":
            t0 = time.perf_counter()
            tab_id = params.get("tab", [None])[0]
            since = params.get("since", [None])[0]
            tab = self._refresh_tab(tab_id) if tab_id else None
            if tab:
                change_key = tab.get("change_key", "0:0")
                # Conditional poll: the client sends the changeKey it holds;
                # an unchanged file answers with a few bytes instead of the
                # whole document. Ghost/error flags still ride along so the
                # client keeps applying them. 200 + JSON rather than 304 —
                # a 304 has no body and res.json() would count as a failure.
                if since is not None and since == change_key:
                    response = {"unchanged": True, "changeKey": change_key}
                else:
                    # content is always the raw file (the editor round-trips
                    # it); body is the frontmatter-stripped markdown for
                    # rendering. Parse from the snapshot itself — a separate
                    # file read could return a different version
                    fm, body = frontmatter.parse_frontmatter_text(tab["content"])
                    response = {
                        "content": tab["content"],
                        "frontmatter": fm,
                        "mtime": tab["mtime"],
                        "changeKey": change_key,
                    }
                    if fm:
                        response["body"] = body
                if tab.get("file_missing"):
                    response["fileMissing"] = True
                if tab.get("file_error"):
                    response["fileError"] = tab["file_error"]
                if tab.get("snapshot_failed"):
                    # Reported once per failure, then cleared
                    response["snapshotFailed"] = True
                    with self._tabs_lock:
                        live = self._tabs.get(tab_id)
                        if live is not None:
                            live.pop("snapshot_failed", None)
                self._json_response(response, extra_headers=self._timing(t0))
            else:
                self._json_response({"error": "tab not found"}, 404)

        elif parsed.path == "/api/mtime":
            # Lightweight change probe (stat only, no file read) — used by
            # edit mode to watch for external modifications while full
            # content polling is paused
            tab_id = params.get("tab", [None])[0]
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            try:
                st = os.stat(filepath)
                self._json_response({
                    "changeKey": f"{st.st_mtime_ns}:{st.st_size}",
                    "fileMissing": False,
                })
            except FileNotFoundError:
                self._json_response({"changeKey": "", "fileMissing": True})
            except Exception as e:
                # Not missing, but not statable either (permissions, broken
                # symlink) — say which, don't masquerade as "no change"
                self._json_response({
                    "changeKey": "",
                    "fileMissing": False,
                    "statError": e.__class__.__name__,
                })

        elif parsed.path == "/api/tabs":
            # Strictly read-only: non-browser probes (instances.py, open-helper)
            # must never consume tab activation. Browser polls track the
            # monotonic `activateSeq` counter instead of popping state.
            with self._tabs_lock:
                snapshot = [
                    (tid, t["filepath"], t.get("activate_seq", 0))
                    for tid, t in self._tabs.items()
                ]
            tabs_list = []
            for tid, fp, act_seq in snapshot:
                item = {
                    "id": tid,
                    "filename": os.path.basename(fp),
                    "filepath": fp,
                }
                if act_seq:
                    item["activateSeq"] = act_seq
                pending = self._pending_review_for_path(fp)
                if pending is not None:
                    tok, act, rnum = pending
                    item["reviewPending"] = True
                    item["reviewToken"] = tok
                    item["reviewRound"] = rnum
                    if act:
                        item["activate"] = True
                tabs_list.append(item)
            self._json_response(tabs_list)

        elif parsed.path == "/api/review/wait":
            token = params.get("token", [None])[0]
            if not token:
                self._json_response({"error": "token required"}, 400)
                return
            try:
                wait_sec = float(params.get("timeout", ["20"])[0])
            except ValueError:
                wait_sec = 20.0
            wait_sec = max(0.05, min(wait_sec, 25.0))
            with _reviews_lock:
                self._expire_and_prune_reviews_locked()
                rev = _reviews.get(token)
                if rev is None:
                    self._json_response({"error": "review not found"}, 404)
                    return
                ev = rev["event"]
                cur_status = rev["status"]
                # "deciding" is a verdict mid-write: it either lands as
                # "decided" or falls back to "pending", so the waiter keeps
                # waiting through it and never reports it as an outcome
                if cur_status in _REVIEW_LIVE:
                    rev["waiter_active"] = True
                    rev["wait_deadline"] = None
            peer_gone = False
            if cur_status in _REVIEW_LIVE:
                deadline = time.monotonic() + wait_sec
                while True:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    ev.wait(timeout=min(0.25, rem))
                    with _reviews_lock:
                        self._expire_and_prune_reviews_locked()
                        if rev["status"] not in _REVIEW_LIVE:
                            break
                    # Detect abrupt client disconnect (e.g. SIGKILL) via non-blocking peek
                    try:
                        rlist, _, _ = select.select([self.connection], [], [], 0)
                        if rlist:
                            peek = self.connection.recv(1, socket.MSG_PEEK)
                            if peek == b"":
                                peer_gone = True
                                break
                    except OSError:
                        peer_gone = True
                        break
            with _reviews_lock:
                rev["waiter_active"] = False
                if peer_gone and rev["status"] == "pending":
                    rev["status"] = "detached"
                    rev["waiter_connected"] = False
                    rev["activate_pending"] = False
                    rev["ended_at"] = time.monotonic()
                    rev["event"].set()
                elif rev["status"] in _REVIEW_LIVE:
                    rev["wait_deadline"] = time.monotonic() + _REVIEW_WAITER_GRACE
                snap = {
                    "token": token,
                    # A chunk that ends mid-write reports "pending": poll again
                    "status": "pending" if rev["status"] == "deciding" else rev["status"],
                    "verdict": rev.get("verdict"),
                    "summary": rev.get("summary", ""),
                    "round": rev.get("round", 1),
                    "filepath": rev["filepath"],
                }
            if peer_gone:
                return
            try:
                self._json_response(snap)
            except ConnectionError:
                with _reviews_lock:
                    if rev["status"] == "pending":
                        rev["status"] = "detached"
                        rev["waiter_connected"] = False
                        rev["activate_pending"] = False
                        rev["ended_at"] = time.monotonic()
                        rev["event"].set()
                raise

        elif parsed.path == "/api/instances":
            # Self tabs come from memory — never self-probe over HTTP.
            # Sibling probes run in parallel (instances.discover_instances)
            # but still cost one 1 s timeout when a sibling is dead, so
            # this endpoint stays off the 2s polling hot path by design.
            from . import instances as _instances
            with self._tabs_lock:
                self_paths = [t["filepath"] for t in self._tabs.values()]
            self._json_response({
                "instances": _instances.discover_instances(
                    self._server_port, self_paths),
                "maxInstances": self._max_instances,
            })

        elif parsed.path == "/api/annotations":
            tab_id = params.get("tab", [None])[0]
            since = params.get("since", [None])[0]
            include_resolved = params.get("include_resolved", [""])[0].lower() in ("1", "true", "yes")
            # The content poll refreshed this tab a moment ago — reuse the
            # cached snapshot instead of a second stat+read per tick
            tab = None
            if tab_id:
                with self._tabs_lock:
                    t = self._tabs.get(tab_id)
                    tab = dict(t) if t else None
            if tab:
                filepath = tab["filepath"]
                ck = annotations.change_key(filepath, include_resolved=include_resolved)
                if since is not None and since == ck and not annotations.has_corrupt_notice(filepath):
                    self._json_response({"unchanged": True, "changeKey": ck})
                    return
                # Fd-coherent snapshot: annotations, optional resolved archive,
                # and changeKey always describe the exact same file versions.
                snap = annotations.read_snapshot(filepath, include_resolved=include_resolved)
                response = {
                    "annotations": snap["annotations"],
                    "mtime": snap["mtime"],
                    "changeKey": snap["changeKey"],
                }
                if include_resolved:
                    response["resolved"] = snap["resolved"]
                backup = annotations.pop_corrupt_notice(filepath)
                if backup:
                    response["corruptBackup"] = backup
                self._json_response(response)
            else:
                self._json_response({"error": "tab not found"}, 404)

        elif parsed.path == "/api/feedback":
            tab_id = params.get("tab", [None])[0]
            include_ai = params.get("include_ai", [""])[0].lower() in ("1", "true", "yes")
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            payload = feedback.build_feedback(filepath, include_ai=include_ai)
            payload["markdown"] = feedback.format_markdown(payload)
            self._json_response(payload)

        elif parsed.path == "/api/tags":
            tab_id = params.get("tab", [None])[0]
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if filepath:
                tags = annotations.read_tags(filepath)
                self._json_response({"tags": tags})
            else:
                self._json_response({"error": "tab not found"}, 404)

        elif parsed.path == "/api/recent":
            try:
                entries = recent.load()
                self._json_response({"entries": entries})
            except Exception as e:
                self._json_response({"entries": [], "error": str(e)})

        elif parsed.path == "/api/config":
            self._json_response(_read_config())

        elif parsed.path == "/api/workspace":
            with _workspace_lock:
                if _active_workspace is not None:
                    self._json_response({
                        "workspace": _active_workspace,
                        "path": _active_workspace_path,
                    })
                else:
                    self._json_response({"workspace": None, "path": None})

        elif parsed.path == "/api/workspaces/recent":
            try:
                entries = workspace.load_recent()
                self._json_response({"workspaces": entries})
            except Exception as e:
                self._json_response({"workspaces": [], "error": str(e)})

        elif parsed.path == "/api/file-metadata":
            file_path = params.get("path", [None])[0]
            if not file_path or not os.path.isfile(file_path):
                self._json_response({"error": "file not found"}, 404)
                return
            file_path = os.path.abspath(file_path)
            entry = {"path": file_path, "name": os.path.basename(file_path)}
            try:
                st = os.stat(file_path)
                entry["size"] = st.st_size
                entry["mtime"] = st.st_mtime
            except Exception:
                pass
            # Listing-style endpoint (home cards, arbitrary path, no tab):
            # never quarantine from here — nothing would pop the notice
            try:
                tags = annotations.read_tags(file_path, quarantine=False)
                if tags:
                    entry["tags"] = tags
            except Exception:
                pass
            try:
                ann_data, _ = annotations.read(file_path, quarantine=False)
                ac = len(ann_data.get("annotations", []))
                if ac:
                    entry["annotationCount"] = ac
            except Exception:
                pass
            try:
                fm, _ = frontmatter.get_frontmatter(file_path)
                if fm:
                    badges = {}
                    for k in ("type", "model", "version", "status", "description", "summary"):
                        if k in fm:
                            badges[k] = str(fm[k])
                    if badges:
                        entry["badges"] = badges
            except Exception:
                pass
            file_small = entry.get("size", 0) < 1024 * 1024
            if file_small:
                try:
                    wc = recent._extract_word_count(file_path)
                    if wc:
                        entry["wordCount"] = wc
                except Exception:
                    pass
                try:
                    s = recent._extract_summary(file_path)
                    if s:
                        entry["summary"] = s
                except Exception:
                    pass
                try:
                    p = recent._extract_preview(file_path)
                    if p:
                        entry["preview"] = p
                except Exception:
                    pass
                try:
                    img = recent._extract_preview_image(file_path)
                    if img:
                        entry["previewImage"] = img
                except Exception:
                    pass
            try:
                vc, head = recent._version_info(file_path)
                if vc:
                    entry["versionCount"] = vc
                    entry["headVersion"] = head
            except Exception:
                pass
            self._json_response(entry)

        elif parsed.path == "/api/browse-dir":
            t0 = time.perf_counter()
            dir_path = params.get("path", [None])[0]
            if not dir_path:
                dir_path = os.path.expanduser("~")
            dir_path = os.path.abspath(dir_path)
            if not os.path.isdir(dir_path):
                self._json_response({"error": "not a directory"}, 404)
                return
            try:
                md_exts = {".md", ".markdown", ".txt", ".mdown", ".mkd"}

                # One listing + one stat per entry feeds both the cache key
                # and the rows. The key is the sorted (name, mtime_ns, size)
                # tuple: the old (path, max float mtime, count) missed
                # same-second rewrites and size-only changes.
                listing = []
                for name in os.listdir(dir_path):
                    if name.startswith("."):
                        continue
                    full = os.path.join(dir_path, name)
                    try:
                        st = os.stat(full)
                    except OSError:
                        continue
                    listing.append((name, full, st))
                listing.sort(key=lambda e: e[0].lower())
                cache_key = (dir_path, tuple((n, st.st_mtime_ns, st.st_size) for n, _, st in listing))
                with _browse_cache_lock:
                    cached = _browse_cache.get(cache_key)
                if cached is not None:
                    self._json_response(cached, extra_headers=self._timing(t0))
                    return

                entries = []
                total_words = 0
                file_count = 0
                partial = 0          # per-file extraction failures, reported once
                file_paths = []      # for the batched version lookup
                for name, full, st in listing:
                    if os.path.isdir(full):
                        md_count = 0
                        try:
                            for sub in os.listdir(full):
                                if not sub.startswith("."):
                                    _, se = os.path.splitext(sub)
                                    if se.lower() in md_exts:
                                        md_count += 1
                                    if md_count >= 99:
                                        break
                        except Exception as e:
                            partial += 1
                            _note_partial(full, e)
                        entries.append({"name": name, "type": "dir", "path": full, "mdCount": md_count})
                        continue
                    _, ext = os.path.splitext(name)
                    if ext.lower() not in md_exts:
                        continue
                    entry = {"name": name, "type": "file", "path": full,
                             "size": st.st_size, "mtime": st.st_mtime}
                    file_count += 1
                    file_paths.append(full)
                    # Tags + annotation count from one sidecar read
                    try:
                        ann_data, _ = annotations.read(full, quarantine=False)
                        tags = ann_data.get("tags", [])
                        if tags:
                            entry["tags"] = tags
                        ac = len(ann_data.get("annotations", []))
                        if ac:
                            entry["annotationCount"] = ac
                    except Exception as e:
                        partial += 1
                        _note_partial(full, e)
                    # Rich metadata: one read per small file, every extractor
                    # works on the text in hand (recent._extract_*_text)
                    text = None
                    if st.st_size < 1024 * 1024:
                        try:
                            with open(full, encoding="utf-8", errors="ignore") as f:
                                text = f.read()
                        except Exception as e:
                            partial += 1
                            _note_partial(full, e)
                    if text is not None:
                        try:
                            fm, _ = frontmatter.parse_frontmatter_text(text)
                            if fm:
                                badges = {}
                                for k in ("type", "model", "version", "status", "description", "summary"):
                                    if k in fm:
                                        badges[k] = str(fm[k])
                                if badges:
                                    entry["badges"] = badges
                        except Exception as e:
                            partial += 1
                            _note_partial(full, e)
                        try:
                            wc = recent._extract_word_count_text(text)
                            if wc:
                                entry["wordCount"] = wc
                                total_words += wc
                            s_ = recent._extract_summary_text(text)
                            if s_:
                                entry["summary"] = s_
                            p_ = recent._extract_preview_text(text)
                            if p_:
                                entry["preview"] = p_
                            img = recent._extract_preview_image(full, text=text)
                            if img:
                                entry["previewImage"] = img
                        except Exception as e:
                            partial += 1
                            _note_partial(full, e)
                    entries.append(entry)

                # Version counts: one SQLite connection for the directory,
                # not one per row (recent._version_info opened its own)
                if file_paths:
                    try:
                        summaries = history.version_summaries(file_paths)
                    except Exception as e:
                        summaries = {}
                        partial += 1
                        print(f"Warning: version lookup failed for {dir_path}: {e!r}",
                              file=sys.stderr)
                    for entry in entries:
                        if entry.get("type") != "file":
                            continue
                        vc, head = summaries.get(entry["path"], (0, None))
                        if vc:
                            entry["versionCount"] = vc
                            entry["headVersion"] = head

                result = {
                    "path": dir_path,
                    "parent": os.path.dirname(dir_path) if dir_path != "/" else None,
                    "dirname": os.path.basename(dir_path) or dir_path,
                    "stats": {"fileCount": file_count, "totalWords": total_words},
                    "entries": entries,
                }
                if partial:
                    result["partial"] = partial
                # Cache result (bounded, thread-safe)
                with _browse_cache_lock:
                    if len(_browse_cache) >= _BROWSE_CACHE_MAX:
                        try:
                            oldest = next(iter(_browse_cache))
                            del _browse_cache[oldest]
                        except StopIteration:
                            pass
                    _browse_cache[cache_key] = result
                self._json_response(result, extra_headers=self._timing(t0))
            except PermissionError:
                self._json_response({"error": "permission denied"}, 403)
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/baseline":
            tab_id = params.get("tab", [None])[0]
            window_key = str(params.get("window", [None])[0] or f"port:{self._server_port}")[:128]
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            try:
                baseline = history.get_baseline(filepath, window_key)
                if baseline is None:
                    self._json_response({"hash": None, "content": None, "window": window_key})
                else:
                    baseline["window"] = window_key
                    self._json_response(baseline)
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/versions/recent":
            try:
                limit = max(1, min(int(params.get("limit", ["50"])[0]), 50))
            except ValueError:
                limit = 50
            try:
                versions = history.list_recent_versions(limit)
                self._json_response({"versions": versions})
            except Exception as e:
                self._json_response({"versions": [], "error": str(e)})

        elif parsed.path == "/api/versions":
            tab_id = params.get("tab", [None])[0]
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if filepath:
                try:
                    versions = history.list_versions(filepath)
                    self._json_response({"versions": versions})
                except Exception as e:
                    self._json_response({"versions": [], "error": str(e)})
            else:
                self._json_response({"error": "tab not found"}, 404)

        elif parsed.path == "/api/version/summary":
            # Lazy first-change excerpt for a timeline row's expander
            tab_id = params.get("tab", [None])[0]
            commit_hash = params.get("hash", [None])[0]
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            if not commit_hash:
                self._json_response({"error": "hash required"}, 400)
                return
            try:
                summary = history.version_change_summary(filepath, commit_hash)
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)
                return
            except Exception as e:
                self._json_response({"error": str(e)}, 500)
                return
            if summary is None:
                self._json_response({"error": "version not found"}, 404)
            else:
                self._json_response(summary)

        elif parsed.path == "/api/version":
            tab_id = params.get("tab", [None])[0]
            commit_hash = params.get("hash", [None])[0]
            filepath = self._tab_filepath(tab_id) if tab_id else None
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            if not commit_hash:
                self._json_response({"error": "hash required"}, 400)
                return
            try:
                content = history.get_version_content(filepath, commit_hash)
                if content is not None:
                    self._json_response({"content": content})
                else:
                    self._json_response({"error": "version not found"}, 404)
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)

        elif parsed.path == "/api/diff":
            tab_id = params.get("tab", [None])[0]
            against = params.get("against", [None])[0]
            tab = self._refresh_tab(tab_id) if tab_id else None
            if not tab:
                self._json_response({"error": "tab not found"}, 404)
                return
            if not against:
                self._json_response({"error": "against path required"}, 400)
                return
            # Resolve relative paths from the tab's directory
            against_path = against
            if not os.path.isabs(against_path):
                base_dir = os.path.dirname(tab["filepath"])
                against_path = os.path.join(base_dir, against_path)
            against_path = os.path.abspath(against_path)
            # Restrict to markdown/text files in open tab directories
            _, ext = os.path.splitext(against_path)
            if ext.lower() not in {".md", ".markdown", ".txt", ".mdown", ".mkd"}:
                self._json_response({"error": "only markdown files allowed"}, 400)
                return
            tab_dirs = self._tab_dirs()
            if not any(against_path.startswith(d + os.sep) or against_path == os.path.join(d, os.path.basename(against_path)) for d in tab_dirs):
                self._json_response({"error": "path outside allowed directories"}, 403)
                return
            if not os.path.isfile(against_path):
                self._json_response({"error": "file not found: " + against_path}, 404)
                return
            left_content = tab["content"]
            try:
                with open(against_path, encoding="utf-8") as f:
                    right_content = f.read()
            except Exception as e:
                self._json_response({"error": str(e)}, 500)
                return
            from . import diff
            result = diff.prepare_diff(left_content, right_content)
            result["left_path"] = tab["filepath"]
            result["right_path"] = against_path
            result["left_filename"] = os.path.basename(tab["filepath"])
            result["right_filename"] = os.path.basename(against_path)
            self._json_response(result)

        elif parsed.path == "/api/diff-version":
            # Diff a historical version (left) against current content (right)
            tab_id = params.get("tab", [None])[0]
            ref = params.get("hash", [None])[0]
            label = params.get("label", [None])[0]
            tab = self._refresh_tab(tab_id) if tab_id else None
            if not tab:
                self._json_response({"error": "tab not found"}, 404)
                return
            if not ref:
                self._json_response({"error": "hash required"}, 400)
                return
            try:
                version_content = history.get_version_content(tab["filepath"], ref)
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)
                return
            if version_content is None:
                self._json_response({"error": "version not found"}, 404)
                return
            from . import diff
            result = diff.prepare_diff(version_content, tab["content"])
            result["left_filename"] = label or f"Version {ref}"
            result["right_filename"] = os.path.basename(tab["filepath"]) + " (current)"
            self._json_response(result)

        elif parsed.path == "/api/preview-image":
            # Serve images referenced in home screen cards
            img_path = params.get("path", [None])[0]
            if not img_path or not os.path.isabs(img_path):
                self.send_error(400)
                return
            img_path = os.path.normpath(img_path)
            if not os.path.isfile(img_path):
                self.send_error(404)
                return
            # Restrict to directories of open tabs, cached browse dirs, and
            # recent files — home cards reference recent entries whose
            # tabs are long closed, and the server itself emitted those
            # previewImage paths via recent._extract_preview_image
            tab_dirs = self._tab_dirs()
            with _browse_cache_lock:
                browse_dirs = [k[0] for k in _browse_cache]
            try:
                recent_dirs = [os.path.dirname(e["path"])
                               for e in recent.load() if e.get("path")]
            except Exception:
                recent_dirs = []
            allowed_dirs = tab_dirs + browse_dirs + recent_dirs
            if not any(img_path.startswith(d + os.sep) for d in allowed_dirs):
                self.send_error(403)
                return
            ctype, _ = mimetypes.guess_type(img_path)
            if not ctype or not ctype.startswith("image/"):
                self.send_error(403)
                return
            try:
                with open(img_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=3600")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                # image/* includes image/svg+xml; a same-origin navigation
                # to this URL would otherwise render the SVG as a scripted
                # document. CSP on an image response leaves <img> intact.
                if _scriptable_type(ctype):
                    self.send_header("Content-Security-Policy", "sandbox")
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                self.send_error(500)
            return

        elif parsed.path != "/" and parsed.path != "":
            # Try to serve static files relative to open tab directories
            rel_path = unquote(parsed.path.lstrip("/"))
            served = False
            for tab_dir in self._tab_dirs():
                candidate = os.path.normpath(os.path.join(tab_dir, rel_path))
                # Prevent directory traversal
                if not candidate.startswith(tab_dir + os.sep):
                    continue
                # An <img> asking for a PDF/EPS figure (Pandoc convention)
                # gets the same-stem SVG/PNG sibling. Gated on the browser's
                # Sec-Fetch-Dest so a [link](doc.pdf) still opens the PDF.
                if self.headers.get("Sec-Fetch-Dest") == "image":
                    candidate = recent.browser_image_path(candidate)
                if os.path.isfile(candidate):
                    ctype, _ = mimetypes.guess_type(candidate)
                    if not ctype:
                        ctype = "application/octet-stream"
                    try:
                        with open(candidate, "rb") as f:
                            data = f.read()
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Cache-Control", "public, max-age=60")
                        # Files from a document's folder are served on the
                        # app's origin: never let the browser sniff them
                        # into something scriptable, and render the types
                        # that can carry script in an opaque sandbox so a
                        # hostile notes.html / diagram.svg cannot reach the
                        # file API. Images, fonts, and PDFs are unaffected.
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("X-Frame-Options", "DENY")
                        if _scriptable_type(ctype):
                            self.send_header("Content-Security-Policy", "sandbox")
                        self.end_headers()
                        self.wfile.write(data)
                        served = True
                    except Exception:
                        pass
                    break
            if not served:
                # Fall through to HTML shell
                self._serve_html_shell()

        else:
            self._serve_html_shell()

    def _serve_html_shell(self):
        with self._tabs_lock:
            first_tab = next(iter(self._tabs.values()), None)
            first_file = first_tab["filepath"] if first_tab else ""
        title = os.path.basename(first_file) if first_file else "dabarat"
        cfg = _read_config()
        sk_cfg = cfg.get("single_keys")
        html = get_html(title=title, default_author=self.default_author,
                        server_theme=cfg.get("theme", ""),
                        server_justify=bool(cfg.get("justify")),
                        server_single_keys=True if sk_cfg is None else bool(sk_cfg),
                        port=self._server_port)
        data = html.encode()
        # Weak ETag of the rendered shell (title/theme/port are baked in,
        # so the bundle alone is not enough). ?theme= and ?export= are read
        # client-side, so one validator across query strings is correct.
        # no-cache = always revalidate; a reload costs one 304 round trip.
        etag = 'W/"%s"' % hashlib.sha1(data).hexdigest()[:16]
        inm = self.headers.get("If-None-Match", "")
        candidates = set()
        for c in inm.split(","):
            c = c.strip()
            candidates.add(c[2:] if c.startswith("W/") else c)
        if inm and etag[2:] in candidates:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            return
        self._send_bytes(200, "text/html; charset=utf-8", data,
                         cache_control="no-cache", etag=etag)

    def _do_POST(self):
        global _active_workspace, _active_workspace_path
        parsed = urlparse(self.path)
        # Origin first (it closes the socket on failure, so the unread
        # body can never be parsed as the next request), then the body
        if not self._check_origin():
            return
        try:
            body = self._read_body()
        except _BodyTooLarge:
            self._json_response({"error": "body too large"}, 413,
                                extra_headers={"Connection": "close"})
            return
        except ValueError:
            self._json_response({"error": "bad request body"}, 400,
                                extra_headers={"Connection": "close"})
            return

        if parsed.path == "/api/add":
            raw_fp = _clean_str(body.get("filepath", ""))
            if not raw_fp:
                self._json_response({"error": "filepath required"}, 400)
                return
            filepath = os.path.expanduser(raw_fp)
            if not os.path.isabs(filepath):
                req_tab = body.get("tab") or body.get("fromTab")
                base_dir = None
                if req_tab is not None:
                    req_tab_str = _clean_str(req_tab)
                    req_fp = self._tab_filepath(req_tab_str) if req_tab_str else None
                    if not req_fp:
                        self._json_response({"error": "tab not found"}, 404)
                        return
                    base_dir = os.path.dirname(req_fp)
                else:
                    with self._tabs_lock:
                        first_tab = next(iter(self._tabs.values()), None)
                        base_dir = os.path.dirname(first_tab["filepath"]) if first_tab else None
                if base_dir:
                    filepath = os.path.join(base_dir, filepath)
            filepath = os.path.abspath(filepath)

            if not os.path.isfile(filepath):
                self._json_response({"error": f"file not found: {filepath}"}, 400)
                return

            tab_id, existing = self.get_or_create_tab(
                filepath, auto=bool(body.get("auto")))
            act_seq = self._activate_tab(tab_id) if body.get("activate") else 0
            response = {
                "id": tab_id,
                "filename": os.path.basename(filepath),
                "filepath": filepath,
            }
            if act_seq:
                response["activateSeq"] = act_seq
            if existing:
                response["existing"] = True
            self._json_response(response)

        elif parsed.path == "/api/config":
            updates = {}
            if "theme" in body:
                theme = body.get("theme")
                if not isinstance(theme, str) or theme not in _VALID_THEMES:
                    self._json_response({"error": "unknown theme"}, 400)
                    return
                updates["theme"] = theme
            if "justify" in body:
                justify = body.get("justify")
                if not isinstance(justify, bool):
                    self._json_response({"error": "justify must be a boolean"}, 400)
                    return
                updates["justify"] = justify
            if "single_keys" in body:
                single_keys = body.get("single_keys")
                if not isinstance(single_keys, bool):
                    self._json_response({"error": "single_keys must be a boolean"}, 400)
                    return
                updates["single_keys"] = single_keys
            try:
                cfg_lock = os.path.join(os.path.dirname(_CONFIG_PATH) or ".", ".config.lock")
                with annotations.locked_file(cfg_lock):
                    cfg = _read_config()
                    cfg.update(updates)
                    _write_config(cfg)
                self._json_response({"ok": True})
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/close":
            tab_id = body.get("id", "")
            closed_paths = self._remove_tabs(lambda open_ids: [tab_id])
            if closed_paths:
                self._dismiss_reviews_for_paths(closed_paths)
                _notify_tabs_changed()
                self._json_response({"ok": True})
            else:
                self._json_response({"error": "tab not found"}, 404)

        elif parsed.path == "/api/close-bulk":
            # One lock acquisition and one tabs.json write for the whole
            # batch — closing 92 tabs must not fire 92 persistence writes
            mode = body.get("mode", "all")
            if mode not in ("all", "others", "ids"):
                self._json_response({"error": "mode must be all|others|ids"}, 400)
                return
            keep = set(body.get("keep") or [])
            ids = body.get("ids") or []
            if mode == "ids":
                closed_paths = self._remove_tabs(lambda open_ids: ids)
            else:
                # "all" and "others" differ only in the keep list
                closed_paths = self._remove_tabs(
                    lambda open_ids: [t for t in open_ids if t not in keep])
            if closed_paths:
                self._dismiss_reviews_for_paths(closed_paths)
                _notify_tabs_changed()
            self._json_response({"ok": True, "closed": len(closed_paths)})

        elif parsed.path == "/api/shutdown":
            server = type(self)._server_ref
            if server is None:
                self._json_response({"error": "shutdown unavailable"}, 501)
                return
            self._dismiss_reviews_for_paths(dismiss_all=True)
            self._json_response({"ok": True})

            def _shutdown_later():
                # Let the response flush before stopping serve_forever;
                # cmd_serve then unwinds through atexit cleanup (PID file
                # + tabs.json removal)
                time.sleep(0.2)
                server.shutdown()
            threading.Thread(target=_shutdown_later, daemon=True).start()

        elif parsed.path == "/api/instances/shutdown":
            # Proxy: the browser only ever talks to its own server. A
            # cross-port fetch would fail both the sibling's strict Origin
            # check and CORS preflight — urllib is not a browser and may
            # set the sibling's own Origin, so no CSRF relaxation needed.
            import urllib.request
            target = body.get("port")
            if not isinstance(target, int) or not (1 <= target <= 65535):
                self._json_response({"error": "port (int) required"}, 400)
                return
            if target == self._server_port:
                self._json_response(
                    {"error": "use /api/shutdown for this instance"}, 400)
                return
            req = urllib.request.Request(
                f"http://127.0.0.1:{target}/api/shutdown",
                data=b"{}",
                headers={
                    "Content-Type": "application/json",
                    "Origin": f"http://127.0.0.1:{target}",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=3) as resp:
                    result = json.loads(resp.read())
                self._json_response({"ok": bool(result.get("ok")),
                                     "port": target})
            except Exception as e:
                self._json_response(
                    {"error": f"shutdown of :{target} failed: {e}"}, 502)

        elif parsed.path == "/api/rename":
            tab_id = body.get("tab", "")
            new_name = body.get("name", "").strip()
            old_path = self._tab_filepath(tab_id)
            if not old_path:
                self._json_response({"error": "tab not found"}, 404)
                return
            if not new_name:
                self._json_response({"error": "name required"}, 400)
                return
            if "/" in new_name or "\\" in new_name:
                self._json_response({"error": "name cannot contain path separators"}, 400)
                return
            if not new_name.endswith(".md"):
                new_name += ".md"

            new_path = os.path.join(os.path.dirname(old_path), new_name)

            if new_path == old_path:
                self._json_response({"ok": True, "filepath": old_path, "filename": os.path.basename(old_path)})
                return
            if os.path.exists(new_path):
                self._json_response({"error": f"file already exists: {new_name}"}, 409)
                return

            try:
                with self._file_write_lock:
                    # Serialize with concurrent sidecar writers on old_path so
                    # an in-flight --annotate or sibling window cannot write
                    # an orphan sidecar under the old filename
                    old_canon = os.path.realpath(old_path)
                    with annotations.locked(old_path):
                        os.rename(old_path, new_path)
                        for suffix in [".annotations.json", ".annotations.resolved.json"]:
                            old_sc = old_path + suffix
                            new_sc = new_path + suffix
                            if os.path.exists(old_sc):
                                os.rename(old_sc, new_sc)
                    with self._tabs_lock:
                        if tab_id in self._tabs:
                            self._tabs[tab_id]["filepath"] = new_path
                    with _reviews_lock:
                        for rev in _reviews.values():
                            if os.path.realpath(rev["filepath"]) == old_canon:
                                rev["filepath"] = new_path
                    # History follows the document across renames
                    try:
                        history.record_rename(old_path, new_path)
                    except Exception as e:
                        print(f"Warning: history rename tracking failed for "
                              f"{old_path} -> {new_path}: {e!r}", file=sys.stderr)
                _notify_tabs_changed()
                self._json_response({"ok": True, "filepath": new_path, "filename": new_name})
            except OSError as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/browse":
            import platform
            import subprocess as sp
            if platform.system() != "Darwin":
                self._json_response({"error": "file browser only on macOS"}, 501)
                return
            script = (
                'set f to choose file of type {"md", "markdown", "txt"} '
                'with prompt "Choose a Markdown file"\n'
                'return POSIX path of f'
            )
            try:
                result = sp.run(
                    ["osascript", "-e", script],
                    capture_output=True, text=True, timeout=60,
                )
                if result.returncode == 0 and result.stdout.strip():
                    self._json_response({"filepath": result.stdout.strip()})
                else:
                    self._json_response({"cancelled": True})
            except Exception:
                self._json_response({"cancelled": True})

        elif parsed.path == "/api/annotate":
            tab_id = body.get("tab", "")
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            snippet_created = None
            try:
                with annotations.locked(filepath):
                    if not os.path.isfile(filepath):
                        self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                        return
                    data, _ = annotations.read(filepath)

                    ann = {
                        "id": uuid.uuid4().hex[:6],
                        "anchor": body.get("anchor") if isinstance(body.get("anchor"), dict) else {},
                        "author": body.get("author") if isinstance(body.get("author"), dict) else {},
                        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "body": body.get("body") or "",
                        "type": body.get("type") or "comment",
                        "resolved": False,
                        "replies": [],
                    }
                    # Save bookmarks to global ~/.claude/bookmarks/ and record
                    # snippet filename on the note so delete can clean it up (1e)
                    if ann["type"] == "bookmark":
                        try:
                            anchor = ann["anchor"]
                            author = ann["author"]
                            snippet_path = bookmarks.save(
                                anchor_text=anchor.get("text", ""),
                                body=ann["body"],
                                author=author.get("name", "Unknown"),
                                source_file=filepath,
                                ann_id=ann["id"],
                                heading=anchor.get("heading", "") or anchor.get("headingText", ""),
                            )
                            if snippet_path:
                                snippet_created = os.path.basename(snippet_path)
                                ann["bookmarkFile"] = snippet_created
                        except Exception as bm_err:
                            print(f"Warning: bookmark save failed for {ann['id']}: {bm_err!r}",
                                  file=sys.stderr)

                    data["annotations"].append(ann)
                    annotations.write(filepath, data)
            except BaseException:
                if snippet_created:
                    try:
                        bookmarks.delete(ann_id=ann["id"], snippet_filename=snippet_created)
                    except Exception:
                        pass
                raise

            self._json_response({"ok": True, "id": ann["id"]})

        elif parsed.path == "/api/resolve":
            tab_id = body.get("tab", "")
            ann_id = _clean_str(body.get("id", "")) or ""
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            try:
                annotations.resolve_annotation(filepath, ann_id, require_live=True)
            except FileNotFoundError:
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            self._json_response({"ok": True})

        elif parsed.path == "/api/reopen":
            tab_id = body.get("tab", "")
            ann_id = _clean_str(body.get("id", "")) or ""
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            try:
                found, note = annotations.reopen_annotation(filepath, ann_id, require_live=True)
            except FileNotFoundError:
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            if not found:
                self._json_response({"error": "annotation not found"}, 404)
                return
            self._json_response({"ok": True, "annotation": note})

        elif parsed.path == "/api/reply":
            tab_id = body.get("tab", "")
            ann_id = _clean_str(body.get("id", "")) or ""
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            try:
                annotations.reply_annotation(
                    filepath, ann_id,
                    author=body.get("author") if isinstance(body.get("author"), dict) else {},
                    body=body.get("body") or "",
                    require_live=True,
                )
            except FileNotFoundError:
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            self._json_response({"ok": True})

        elif parsed.path == "/api/annotations/patch":
            tab_id = body.get("tab", "")
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            req_key = _clean_str(body.get("changeKey"))
            patches = body.get("patches")
            if not req_key:
                self._json_response({"error": "changeKey required"}, 400)
                return
            if patches is None:
                self._json_response({"error": "patches required"}, 400)
                return
            try:
                res = annotations.patch_anchors(
                    filepath, patches,
                    expected_source_key=req_key,
                    require_live=True,
                )
            except FileNotFoundError:
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)
                return
            if res.get("stale"):
                self._json_response({
                    "error": "stale changeKey",
                    "currentChangeKey": res.get("currentChangeKey"),
                }, 409)
                return
            self._json_response(res)

        elif parsed.path == "/api/review/start":
            raw_fp = body.get("filepath", "")
            tab_id = body.get("tab", "")
            filepath = ""
            if raw_fp:
                clean_fp = _clean_str(raw_fp)
                if not clean_fp:
                    self._json_response({"error": "invalid filepath"}, 400)
                    return
                filepath = clean_fp
            elif tab_id:
                clean_tab = _clean_str(tab_id)
                filepath = self._tab_filepath(clean_tab) if clean_tab else ""
            if not filepath:
                self._json_response({"error": "filepath or tab required"}, 400)
                return
            filepath = os.path.abspath(os.path.expanduser(filepath))
            if not os.path.isfile(filepath):
                self._json_response({"error": f"file not found: {filepath}"}, 404)
                return
            wait_mode = bool(body.get("wait", True))
            token = uuid.uuid4().hex[:12]
            canon = os.path.realpath(filepath)
            data, _ = annotations.read(filepath, quarantine=False)
            raw_reviews = data.get("reviews")
            prior_reviews = raw_reviews if isinstance(raw_reviews, list) else []
            round_num = len(prior_reviews) + 1
            now = time.monotonic()
            with _reviews_lock:
                self._expire_and_prune_reviews_locked()
                for prev in _reviews.values():
                    if prev.get("status") in ("pending", "detached") and os.path.realpath(prev["filepath"]) == canon:
                        prev["status"] = "superseded"
                        prev["activate_pending"] = False
                        prev["ended_at"] = now
                        prev["event"].set()
                _reviews[token] = {
                    "token": token,
                    "filepath": filepath,
                    "tab_id": "",
                    "status": "pending",
                    "verdict": None,
                    "summary": "",
                    "round": round_num,
                    "created": now,
                    "ended_at": None,
                    "last_heartbeat": None,
                    "wait_mode": wait_mode,
                    "waiter_active": False,
                    "waiter_connected": wait_mode,
                    "wait_deadline": (now + _REVIEW_WAITER_GRACE) if wait_mode else None,
                    "activate_pending": True,
                    "event": threading.Event(),
                }
            # Register tab after review token is live (so auto-tab eviction
            # never evicts it) and clear auto flag on existing tabs
            tab_id, _ = self.get_or_create_tab(filepath, auto=False)
            self._activate_tab(tab_id)
            with _reviews_lock:
                if token in _reviews:
                    _reviews[token]["tab_id"] = tab_id
            self._json_response({
                "ok": True,
                "token": token,
                "tab": tab_id,
                "filepath": filepath,
                "round": round_num,
            })

        elif parsed.path == "/api/review/heartbeat":
            token = _clean_str(body.get("token", "")) or ""
            tab_id = _clean_str(body.get("tab", "")) or ""
            target_fp = self._tab_filepath(tab_id) if (not token and tab_id) else None
            with _reviews_lock:
                self._expire_and_prune_reviews_locked()
                rev = _reviews.get(token) if token else None
                if rev is None and target_fp:
                    canon = os.path.realpath(target_fp)
                    for r in _reviews.values():
                        if r.get("status") == "pending" and os.path.realpath(r["filepath"]) == canon:
                            rev = r
                            break
                if rev is None:
                    self._json_response({"error": "review not found"}, 404)
                    return
                rev["last_heartbeat"] = time.monotonic()
                rev["activate_pending"] = False
                status_val = rev["status"]
            self._json_response({"ok": True, "status": status_val})

        elif parsed.path == "/api/review/dismiss":
            token = _clean_str(body.get("token", "")) or ""
            tab_id = _clean_str(body.get("tab", "")) or ""
            dismiss_all = bool(body.get("all"))
            count = 0
            now = time.monotonic()
            if dismiss_all:
                count = self._dismiss_reviews_for_paths(dismiss_all=True)
            elif token:
                with _reviews_lock:
                    rev = _reviews.get(token)
                    if rev and rev.get("status") == "pending":
                        rev["status"] = "dismissed"
                        rev["activate_pending"] = False
                        rev["ended_at"] = now
                        rev["event"].set()
                        count = 1
            elif tab_id:
                fp = self._tab_filepath(tab_id)
                if fp:
                    count = self._dismiss_reviews_for_paths([fp])
            self._json_response({"ok": True, "dismissed": count})

        elif parsed.path == "/api/review/detach":
            token = _clean_str(body.get("token", "")) or ""
            now = time.monotonic()
            with _reviews_lock:
                rev = _reviews.get(token) if token else None
                if rev and rev.get("status") == "pending":
                    rev["status"] = "detached"
                    rev["waiter_connected"] = False
                    rev["activate_pending"] = False
                    rev["ended_at"] = now
                    rev["event"].set()
            self._json_response({"ok": True})

        elif parsed.path == "/api/review/verdict":
            token = _clean_str(body.get("token", "")) or ""
            tab_id = _clean_str(body.get("tab", "")) or ""
            raw_verdict = body.get("verdict")
            verdict = raw_verdict.strip().lower() if isinstance(raw_verdict, str) else ""
            raw_summary = body.get("summary")
            summary = raw_summary.strip() if isinstance(raw_summary, str) else ""
            if verdict not in _VALID_VERDICTS:
                self._json_response({
                    "error": f"verdict must be one of {sorted(_VALID_VERDICTS)}"
                }, 400)
                return

            rev = None
            prev_status = None
            filepath = None
            # Tab lookup takes `_tabs_lock`: do it before `_reviews_lock`
            # (the two are never held together)
            fp_lookup = self._tab_filepath(tab_id) if (not token and tab_id) else None
            with _reviews_lock:
                self._expire_and_prune_reviews_locked()
                if token:
                    rev = _reviews.get(token)
                elif tab_id:
                    if fp_lookup:
                        canon_lookup = os.path.realpath(fp_lookup)
                        for r in _reviews.values():
                            if r.get("status") == "pending" and os.path.realpath(r["filepath"]) == canon_lookup:
                                rev = r
                                break
                if rev is not None:
                    cur_st = rev.get("status")
                    if cur_st == "superseded":
                        self._json_response({"error": "review superseded"}, 409)
                        return
                    if cur_st in ("decided", "dismissed", "deciding"):
                        self._json_response({"error": f"review already {cur_st}"}, 409)
                        return
                    prev_status = cur_st
                    rev["status"] = "deciding"
                    filepath = rev["filepath"]

            def _restore_rev():
                if rev is not None and prev_status is not None:
                    with _reviews_lock:
                        if rev.get("status") == "deciding":
                            rev["status"] = prev_status

            if not filepath and tab_id:
                filepath = self._live_tab_filepath(tab_id)
                if not filepath:
                    _restore_rev()
                    return
            if not filepath:
                _restore_rev()
                self._json_response({"error": "review or tab not found"}, 404)
                return
            if not os.path.isfile(filepath):
                _restore_rev()
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return

            try:
                with annotations.locked(filepath):
                    if not os.path.isfile(filepath):
                        _restore_rev()
                        self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                        return
                    data, _ = annotations.read(filepath)
                    pre_fb = feedback.build_feedback(filepath, sidecar_data=data)
                    if verdict in ("changes-requested", "approved-with-notes"):
                        if not summary and len(pre_fb.get("notes", [])) == 0:
                            _restore_rev()
                            self._json_response({
                                "error": f"{verdict} requires at least one open note or a summary"
                            }, 400)
                            return

                    if not isinstance(data.get("reviews"), list):
                        data["reviews"] = []
                    reviews_list = data["reviews"]
                    round_num = len(reviews_list) + 1
                    reviews_list.append({
                        "token": (rev["token"] if rev else token) or uuid.uuid4().hex[:12],
                        "round": round_num,
                        "verdict": verdict,
                        "summary": summary,
                        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "sourceKey": pre_fb.get("sourceKey", "0:0"),
                        "openNoteCount": len(pre_fb.get("notes", [])),
                    })
                    annotations.write(filepath, data)
                    final_fb = feedback.build_feedback(
                        filepath, verdict=verdict, summary=summary,
                        round_num=round_num, sidecar_data=data,
                    )
            except BaseException:
                _restore_rev()
                raise

            if rev is not None:
                with _reviews_lock:
                    rev["status"] = "decided"
                    rev["verdict"] = verdict
                    rev["summary"] = summary
                    rev["round"] = round_num
                    rev["activate_pending"] = False
                    rev["ended_at"] = time.monotonic()
                    rev["event"].set()

            self._json_response({
                "ok": True,
                "verdict": verdict,
                "round": round_num,
                "feedback": final_fb,
                "markdown": feedback.format_markdown(final_fb),
            })

        elif parsed.path == "/api/baseline":
            tab_id = _clean_str(body.get("tab", "")) or ""
            raw_win = body.get("window")
            window_key = str(raw_win if raw_win else f"port:{self._server_port}")[:128]
            version_ref = body.get("hash") or None
            tab = self._refresh_tab(tab_id) if tab_id else None
            if not tab:
                self._json_response({"error": "tab not found"}, 404)
                return
            if tab.get("file_missing"):
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            content_arg = tab.get("content") if tab.get("change_key") is not None else None
            try:
                vid = history.set_baseline(
                    tab["filepath"], window_key,
                    version_ref=version_ref,
                    content=content_arg,
                )
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)
                return
            except Exception as e:
                self._json_response({"error": str(e)}, 500)
                return
            if vid is None:
                self._json_response({"error": "version not found"}, 404)
                return
            self._json_response({"ok": True, "hash": vid, "window": window_key})

        elif parsed.path == "/api/delete-annotation":
            tab_id = body.get("tab", "")
            ann_id = _clean_str(body.get("id", "")) or ""
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            try:
                removed = annotations.delete_annotation(filepath, ann_id, require_live=True)
            except FileNotFoundError:
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            if removed and removed.get("type") == "bookmark" and removed.get("bookmarkFile"):
                try:
                    bookmarks.delete(
                        ann_id=removed["id"],
                        snippet_filename=removed["bookmarkFile"],
                    )
                except Exception as e:
                    print(f"Warning: bookmark cleanup failed for {ann_id}: {e!r}",
                          file=sys.stderr)
            self._json_response({"ok": True})

        elif parsed.path == "/api/save":
            tab_id = body.get("tab", "")
            content = body.get("content")
            filepath = self._tab_filepath(tab_id)
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            if content is None:
                self._json_response({"error": "content required"}, 400)
                return
            if len(content) > 10 * 1024 * 1024:  # 10 MB limit
                self._json_response({"error": "content too large"}, 413)
                return
            try:
                import tempfile
                base_change_key = body.get("baseChangeKey")
                with self._file_write_lock:
                    # Optimistic-concurrency check runs inside the write lock,
                    # immediately before the replace, so concurrent saves with
                    # the same base key cannot both pass
                    if base_change_key:
                        try:
                            st_now = os.stat(filepath)
                            current_key = f"{st_now.st_mtime_ns}:{st_now.st_size}"
                            if current_key != base_change_key:
                                self._json_response({
                                    "error": "conflict",
                                    "message": "File was modified externally since you started editing.",
                                    "currentChangeKey": current_key,
                                }, 409)
                                return
                        except FileNotFoundError:
                            # Deleted underneath us — deletion may be deliberate,
                            # so recreation needs explicit consent (409; the
                            # client confirms and retries without the key)
                            self._json_response({
                                "error": "conflict",
                                "message": "File was deleted on disk. Save again to recreate it.",
                                "fileMissing": True,
                            }, 409)
                            return
                    # Snapshot whatever is on disk before we overwrite it:
                    # external edits (and forced conflict overwrites, which
                    # arrive without baseChangeKey) never passed through
                    # /api/save, so this is their only chance to be versioned.
                    # commit() dedups against its last copy, so this no-ops
                    # on the common path where disk state is already recorded.
                    pre_snapshot_failed = False
                    try:
                        if os.path.exists(filepath):
                            history.commit(filepath, source="external")
                    except Exception as snap_err:
                        # The save itself still proceeds — the user's intent
                        # to save wins — but the loss must not be silent
                        pre_snapshot_failed = True
                        print(f"Warning: pre-save snapshot failed for "
                              f"{filepath}: {snap_err!r}", file=sys.stderr)
                    dir_name = os.path.dirname(filepath)
                    fd, tmp_path = tempfile.mkstemp(
                        dir=dir_name, suffix=".tmp", prefix=".dabarat-"
                    )
                    try:
                        os.write(fd, content.encode("utf-8"))
                        # fstat the bytes we wrote — rename preserves inode
                        # metadata, so this is exactly the post-replace stat
                        st_written = os.fstat(fd)
                    finally:
                        os.close(fd)
                    os.replace(tmp_path, filepath)
                    mtime, change_key = self._update_tab_content(
                        tab_id, content, filepath, st=st_written
                    )
                    # Version the exact content we just wrote, inside the
                    # write lock so concurrent saves keep history ordering
                    version_hash = ""
                    backed_up = False
                    try:
                        version_hash = history.commit(filepath, content=content)
                        # commit returns '' when versioning was skipped
                        # (oversized content) — that is not a backup
                        backed_up = bool(version_hash)
                    except Exception as commit_err:
                        print(f"Warning: version commit failed for "
                              f"{filepath}: {commit_err!r}", file=sys.stderr)
                # Metadata enrichment re-reads the file and queries SQLite —
                # no integrity stake, so it runs outside the write lock
                try:
                    recent.touch_entry(filepath, content=content)
                except Exception as touch_err:
                    print(f"Warning: recent-entry refresh failed for "
                          f"{filepath}: {touch_err!r}", file=sys.stderr)
                self._json_response({
                    "ok": True,
                    "mtime": mtime,
                    "changeKey": change_key,
                    "version": version_hash,
                    "backedUp": backed_up,
                    "preSnapshotFailed": pre_snapshot_failed,
                })
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/restore":
            tab_id = body.get("tab", "")
            commit_hash = body.get("hash", "")
            filepath = self._tab_filepath(tab_id)
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            if not commit_hash:
                self._json_response({"error": "hash required"}, 400)
                return
            try:
                with self._file_write_lock:
                    content = history.restore(filepath, commit_hash)
                    if content is not None:
                        mtime, change_key = self._update_tab_content(tab_id, content, filepath)
                if content is not None:
                    self._json_response({
                        "ok": True,
                        "content": content,
                        "mtime": mtime,
                        "changeKey": change_key,
                    })
                else:
                    self._json_response({"error": "version not found"}, 404)
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/version/pin":
            tab_id = body.get("tab", "")
            ref = body.get("hash", "")
            filepath = self._tab_filepath(tab_id)
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            try:
                ok = history.set_pinned(filepath, ref, bool(body.get("pinned")))
                self._json_response({"ok": ok} if ok
                                    else {"error": "version not found"},
                                    200 if ok else 404)
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)

        elif parsed.path == "/api/version/label":
            tab_id = body.get("tab", "")
            ref = body.get("hash", "")
            filepath = self._tab_filepath(tab_id)
            if not filepath:
                self._json_response({"error": "tab not found"}, 404)
                return
            try:
                label = str(body.get("label") or "")[:120]
                ok = history.set_label(filepath, ref, label)
                self._json_response({"ok": ok} if ok
                                    else {"error": "version not found"},
                                    200 if ok else 404)
            except ValueError as e:
                self._json_response({"error": str(e)}, 400)

        elif parsed.path == "/api/recent/remove":
            filepath = body.get("path", "")
            if not filepath:
                self._json_response({"error": "path required"}, 400)
                return
            try:
                recent.remove_entry(filepath)
                self._json_response({"ok": True})
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/tags":
            tab_id = body.get("tab", "")
            tag = (_clean_str(body.get("tag", "")) or "").strip()
            action = body.get("action", "add")
            filepath = self._live_tab_filepath(tab_id)
            if not filepath:
                return
            if not tag:
                self._json_response({"error": "tag required"}, 400)
                return
            try:
                if action == "remove":
                    tags = annotations.remove_tag(filepath, tag, require_live=True)
                else:
                    tags = annotations.add_tag(filepath, tag, require_live=True)
            except FileNotFoundError:
                self._json_response({"error": "file missing on disk", "fileMissing": True}, 409)
                return
            self._json_response({"ok": True, "tags": tags})

        # ── Workspace endpoints ───────────────────────────────────

        elif parsed.path == "/api/workspace":
            # Create or overwrite a .dabarat-workspace file
            ws_path = body.get("path", "")
            ws_data = body.get("data")
            if not ws_path:
                self._json_response({"error": "path required"}, 400)
                return
            ws_path = os.path.abspath(os.path.expanduser(ws_path))
            if not ws_path.endswith(workspace.WORKSPACE_EXT):
                ws_path += workspace.WORKSPACE_EXT
            try:
                if ws_data:
                    workspace.write_workspace(ws_path, ws_data)
                    result = workspace.read_workspace(ws_path)
                else:
                    name = body.get("name", "Untitled")
                    folders = body.get("folders", [])
                    files = body.get("files", [])
                    result = workspace.create_workspace(ws_path, name, folders, files)
                with _workspace_lock:
                    _active_workspace_path = ws_path
                    _active_workspace = result
                self._json_response({"workspace": result, "path": ws_path})
            except Exception as e:
                self._json_response({"error": str(e)}, 500)

        elif parsed.path == "/api/workspace/open":
            ws_path = body.get("path", "")
            if not ws_path:
                self._json_response({"error": "path required"}, 400)
                return
            ws_path = os.path.abspath(os.path.expanduser(ws_path))
            data = workspace.read_workspace(ws_path)
            if data is None:
                self._json_response({"error": "invalid workspace file"}, 400)
                return
            workspace.add_recent(ws_path, data.get("name"))
            with _workspace_lock:
                _active_workspace_path = ws_path
                _active_workspace = data
            self._json_response({"workspace": data, "path": ws_path})

        elif parsed.path == "/api/workspace/close":
            with _workspace_lock:
                _active_workspace_path = None
                _active_workspace = None
            self._json_response({"ok": True})

        elif parsed.path == "/api/workspace/add-folder":
            folder_path = body.get("path", "")
            name = body.get("name")
            if not folder_path:
                self._json_response({"error": "path required"}, 400)
                return
            folder_path = os.path.abspath(os.path.expanduser(folder_path))
            if not os.path.isdir(folder_path):
                self._json_response({"error": "not a directory"}, 400)
                return
            with _workspace_lock:
                if not _active_workspace_path:
                    self._json_response({"error": "no active workspace"}, 400)
                    return
                data = workspace.add_folder(_active_workspace_path, folder_path, name)
                if data is None:
                    self._json_response({"error": "workspace file invalid"}, 500)
                    return
                _active_workspace = data
            self._json_response({"workspace": data, "path": _active_workspace_path})

        elif parsed.path == "/api/workspace/add-file":
            file_path = body.get("path", "")
            if not file_path:
                self._json_response({"error": "path required"}, 400)
                return
            file_path = os.path.abspath(os.path.expanduser(file_path))
            if not os.path.isfile(file_path):
                self._json_response({"error": "file not found"}, 400)
                return
            with _workspace_lock:
                if not _active_workspace_path:
                    self._json_response({"error": "no active workspace"}, 400)
                    return
                data = workspace.add_file(_active_workspace_path, file_path)
                if data is None:
                    self._json_response({"error": "workspace file invalid"}, 500)
                    return
                _active_workspace = data
            self._json_response({"workspace": data, "path": _active_workspace_path})

        elif parsed.path == "/api/workspace/remove":
            entry_path = body.get("path", "")
            entry_type = body.get("type", "folder")
            if not entry_path:
                self._json_response({"error": "path required"}, 400)
                return
            entry_path = os.path.abspath(os.path.expanduser(entry_path))
            with _workspace_lock:
                if not _active_workspace_path:
                    self._json_response({"error": "no active workspace"}, 400)
                    return
                data = workspace.remove_entry(_active_workspace_path, entry_path, entry_type)
                if data is None:
                    self._json_response({"error": "workspace file invalid"}, 500)
                    return
                _active_workspace = data
            self._json_response({"workspace": data, "path": _active_workspace_path})

        elif parsed.path == "/api/workspace/rename":
            new_name = body.get("name", "").strip()
            if not new_name:
                self._json_response({"error": "name required"}, 400)
                return
            with _workspace_lock:
                if not _active_workspace_path:
                    self._json_response({"error": "no active workspace"}, 400)
                    return
                data = workspace.rename_workspace(_active_workspace_path, new_name)
                if data is None:
                    self._json_response({"error": "workspace file invalid"}, 500)
                    return
                _active_workspace = data
                workspace.add_recent(_active_workspace_path, new_name)
            self._json_response({"workspace": data, "path": _active_workspace_path})

        elif parsed.path == "/api/browse-folder":
            import platform
            import subprocess as sp
            if platform.system() != "Darwin":
                self._json_response({"error": "folder browser only on macOS"}, 501)
                return
            script = (
                'set f to choose folder with prompt "Add folder to workspace"\n'
                'return POSIX path of f'
            )
            try:
                result = sp.run(
                    ["osascript", "-e", script],
                    capture_output=True, text=True, timeout=60,
                )
                if result.returncode == 0 and result.stdout.strip():
                    folder = result.stdout.strip().rstrip("/")
                    self._json_response({"folderpath": folder})
                else:
                    self._json_response({"cancelled": True})
            except Exception:
                self._json_response({"cancelled": True})

        elif parsed.path == "/api/workspace/save-as":
            import platform
            import subprocess as sp
            if platform.system() != "Darwin":
                self._json_response({"error": "save dialog only on macOS"}, 501)
                return
            name = body.get("name", "Untitled")
            # Sanitize: strip characters that could break AppleScript string literal
            safe_name = name.replace('"', '').replace('\\', '').replace('\n', '')[:128]
            script = (
                'set f to choose file name with prompt '
                '"Save workspace as" default name '
                f'"{safe_name}{workspace.WORKSPACE_EXT}"\n'
                'return POSIX path of f'
            )
            try:
                result = sp.run(
                    ["osascript", "-e", script],
                    capture_output=True, text=True, timeout=60,
                )
                if result.returncode == 0 and result.stdout.strip():
                    filepath = result.stdout.strip()
                    if not filepath.endswith(workspace.WORKSPACE_EXT):
                        filepath += workspace.WORKSPACE_EXT
                    self._json_response({"filepath": filepath})
                else:
                    self._json_response({"cancelled": True})
            except Exception:
                self._json_response({"cancelled": True})

        elif parsed.path == "/api/browse-file":
            import platform
            import subprocess as sp
            if platform.system() != "Darwin":
                self._json_response({"error": "file browser only on macOS"}, 501)
                return
            script = (
                'set f to choose file with prompt "Add file to workspace"\n'
                'return POSIX path of f'
            )
            try:
                result = sp.run(
                    ["osascript", "-e", script],
                    capture_output=True, text=True, timeout=60,
                )
                if result.returncode == 0 and result.stdout.strip():
                    self._json_response({"filepath": result.stdout.strip()})
                else:
                    self._json_response({"cancelled": True})
            except Exception:
                self._json_response({"cancelled": True})

        elif parsed.path == "/api/export-pdf":
            import platform
            import subprocess as sp
            _valid_themes = _VALID_THEMES - {"_custom"}

            tab_id = body.get("tab", "")
            theme = body.get("theme", "")
            if theme and theme not in _valid_themes:
                self._json_response({"error": "invalid theme"}, 400)
                return

            with self._tabs_lock:
                if tab_id and tab_id in self._tabs:
                    target_id = tab_id
                elif self._tabs:
                    target_id = next(iter(self._tabs))
                else:
                    self._json_response({"error": "no tabs open"}, 400)
                    return
                tab = self._tabs[target_id]

            md_path = tab["filepath"]
            base_name = os.path.splitext(os.path.basename(md_path))[0]
            safe_name = base_name.replace('"', '_').replace('\\', '_').replace('\n', '').replace('\r', '')[:128]

            paper = str(body.get("paper") or "letter").strip().lower()
            if paper not in ("letter", "a4"):
                self._json_response({"error": "paper must be letter or a4"}, 400)
                return
            break_before = _parse_break_before(body.get("breakBefore", ""))
            if break_before is None:
                self._json_response({"error": "breakBefore must be h1, h2, or h1,h2"}, 400)
                return

            # macOS save dialog for output path
            output_path = ""
            if platform.system() == "Darwin":
                script = (
                    f'set f to choose file name default name "{safe_name}.pdf" '
                    f'with prompt "Export PDF"\n'
                    f'return POSIX path of f'
                )
                try:
                    result = sp.run(
                        ["osascript", "-e", script],
                        capture_output=True, text=True, timeout=60,
                    )
                    if result.returncode == 0 and result.stdout.strip():
                        output_path = result.stdout.strip()
                        if not output_path.endswith(".pdf"):
                            output_path += ".pdf"
                    else:
                        self._json_response({"cancelled": True})
                        return
                except Exception as e:
                    self._json_response({"error": f"Save dialog failed: {e}"}, 500)
                    return

            if not output_path:
                output_path = os.path.join(
                    os.path.dirname(md_path),
                    f"{base_name}.pdf",
                )

            # Find Chrome
            from .pdf_export import print_to_pdf
            from urllib.parse import quote

            footer_flag = bool(body.get("footer", False))
            page_numbers = bool(body["pageNumbers"]) if "pageNumbers" in body else footer_flag
            footer_title = str(body.get("footerTitle") or "")
            if footer_flag and not footer_title:
                footer_title = base_name
            show_footer = bool(footer_flag or page_numbers or footer_title)
            cfg = _read_config()
            justify = bool(body["justify"]) if "justify" in body else bool(cfg.get("justify"))
            endnotes = bool(body.get("endnotes", True))

            port = self._server_port
            eff_theme = theme or cfg.get("theme", "mocha") or "mocha"
            if eff_theme not in _valid_themes:
                eff_theme = "mocha"
            export_date = datetime.date.today().isoformat()
            url = (
                f"http://127.0.0.1:{port}?export=1&tab={target_id}&theme={eff_theme}"
                f"&date={export_date}&paper={paper}"
                f"&justify={'1' if justify else '0'}"
            )
            if show_footer:
                url += "&footer=1"
            if break_before:
                url += f"&break={quote(break_before)}"
            if endnotes:
                url += "&endnotes=1"

            try:
                print_to_pdf(
                    page_url=url,
                    output_path=output_path,
                    paper=paper,
                    page_numbers=page_numbers,
                    footer_title=footer_title,
                    theme=eff_theme,
                )
                self._json_response({
                    "ok": True,
                    "path": output_path,
                    "filename": os.path.basename(output_path),
                })
            except Exception as e:
                if os.path.isfile(output_path):
                    try:
                        os.remove(output_path)
                    except OSError:
                        pass
                self._json_response({"error": str(e)}, 500)

        else:
            self.send_error(404)


class _Server(http.server.ThreadingHTTPServer):
    # Keep-alive handler threads sit in rfile.readline() on an idle browser
    # socket; ThreadingHTTPServer's default block_on_close=True would make
    # server_close() join every one of them (up to the 30 s handler
    # timeout) after /api/shutdown. They are daemon threads — let process
    # exit reap them.
    daemon_threads = True
    block_on_close = False


def start(port, handler_class=PreviewHandler):
    """Create and return a ThreadingHTTPServer bound to localhost:port."""
    handler_class._server_port = port
    return _Server(("127.0.0.1", port), handler_class)
