#!/usr/bin/env python3
"""CLI entry point for dabarat.

Usage:
  python3 -m dabarat <file.md> [file2.md ...] [--port PORT] [--author NAME]
  python3 -m dabarat --workspace <path.dabarat-workspace>
  python3 -m dabarat --add <file.md> [--port PORT]
  python3 -m dabarat --annotate <file.md> --text "..." --comment "..." [--author NAME]
  python3 -m dabarat --feedback <file.md> [--json] [--include-ai]
  python3 -m dabarat --reply <ID> <file.md> --comment "..." [--author NAME]
  python3 -m dabarat --resolve <ID> <file.md>
  python3 -m dabarat --review <file.md> [--wait] [--timeout SEC] [--json]
  python3 -m dabarat --export-pdf <file.md> [-o output.pdf] [--theme mocha]
                     [--paper letter|a4] [--page-numbers] [--footer]
                     [--footer-title TEXT] [--break-before h1|h2|h1,h2]
                     [--justify|--no-justify] [--no-endnotes]
  --max-instances N   Limit concurrent server instances (default 5)
  --new-window        Always open a fresh instance on a free port (skips the reuse dialog)
  --no-reuse-dialog   Skip the macOS reuse dialog and bind the requested port directly
"""

import atexit
import datetime
import json
import math
import os
import signal
import sys
import threading
import uuid

from . import annotations
from . import bookmarks
from . import feedback
from . import workspace
from .instances import (
    INSTANCE_DIR as _INSTANCE_DIR,
    ensure_instance_dir as _ensure_instance_dir,
    get_open_filepaths as _get_open_filepaths,
    live_instances as _live_instances,
    pid_alive as _pid_alive,
    server_running as _server_running,
)
from .server import PreviewHandler, start

DEFAULT_PORT = int(os.environ.get("DABARAT_DEFAULT_PORT") or 3031)
MAX_INSTANCES = 5


def _migrate_config_dir():
    """One-time migration: ~/.mdpreview/ → ~/.dabarat/"""
    old = os.path.expanduser("~/.mdpreview")
    new = os.path.expanduser("~/.dabarat")
    if not os.path.isdir(old):
        return
    os.makedirs(new, exist_ok=True)
    # Move individual items that don't already exist in new dir
    for name in os.listdir(old):
        src = os.path.join(old, name)
        dst = os.path.join(new, name)
        if not os.path.exists(dst):
            try:
                os.rename(src, dst)
            except OSError:
                import shutil
                try:
                    if os.path.isdir(src):
                        shutil.copytree(src, dst)
                    else:
                        shutil.copy2(src, dst)
                except OSError:
                    pass


def _flag_value(argv, flag, default=""):
    """Safely get the value following a --flag, or return default."""
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return default


def _tab_state_path(port):
    return os.path.join(_INSTANCE_DIR, f"{port}.tabs.json")


_tab_state_lock = threading.Lock()  # orders snapshot→write so stale state never wins
_tab_state_warned = False


def _save_tab_state(port):
    """Persist current tab filepaths for crash recovery (atomic write).

    Snapshot and replace happen under one lock: without it, a delayed
    writer holding an older snapshot could overwrite a newer close and
    resurrect deliberately-closed tabs after a crash.
    """
    global _tab_state_warned
    import tempfile
    _ensure_instance_dir()
    with _tab_state_lock:
        with PreviewHandler._tabs_lock:
            filepaths = [t["filepath"] for t in PreviewHandler._tabs.values()]
        data = {
            "port": port,
            "pid": os.getpid(),
            "started": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "tabs": filepaths,
        }
        try:
            fd, tmp = tempfile.mkstemp(dir=_INSTANCE_DIR, suffix=".tmp", prefix=".tabs-")
            try:
                os.write(fd, json.dumps(data).encode())
            finally:
                os.close(fd)
            os.replace(tmp, _tab_state_path(port))
        except Exception as e:
            if not _tab_state_warned:
                _tab_state_warned = True
                print(
                    f"Warning: cannot persist tab session ({e!r}) — "
                    "crash recovery will not reflect this session",
                    file=sys.stderr,
                )


def _load_tab_state(port):
    """Return surviving tab filepaths from an uncleanly-dead instance, or [].

    Consume-once: the state file is removed after reading so stale state
    can never re-trigger. Entries are validated (string paths, regular
    non-symlink files) and corruption is reported instead of hidden.
    """
    path = _tab_state_path(port)
    if not os.path.lexists(path):
        return []
    paths = []
    try:
        if os.path.islink(path):
            raise ValueError("tab-state file is a symlink")
        with open(path) as f:
            data = json.load(f)
        tabs_list = data.get("tabs") if isinstance(data, dict) else None
        if not isinstance(tabs_list, list):
            raise ValueError("malformed tabs list")
        paths = [
            p for p in tabs_list
            if isinstance(p, str) and os.path.isfile(p) and not os.path.islink(p)
        ]
    except Exception as e:
        print(
            f"Warning: ignoring unreadable tab-session file {path} ({e!r})",
            file=sys.stderr,
        )
        paths = []
    try:
        os.remove(path)
    except OSError:
        pass
    return paths


def _clear_tab_state(port):
    try:
        os.remove(_tab_state_path(port))
    except OSError:
        pass


def _register_instance(port, server=None):
    """Write a PID file for this instance (atomic) and register cleanup."""
    import tempfile
    _ensure_instance_dir()
    pidfile = os.path.join(_INSTANCE_DIR, f"{port}.pid")
    payload = json.dumps({
        "pid": os.getpid(),
        "port": port,
        "started": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    })
    # Atomic write — concurrent _live_instances scans must never read a
    # partial file and clean up a healthy instance
    fd, tmp = tempfile.mkstemp(dir=_INSTANCE_DIR, suffix=".tmp", prefix=".pid-")
    try:
        os.write(fd, payload.encode())
    finally:
        os.close(fd)
    os.replace(tmp, pidfile)

    def _cleanup(*_args):
        try:
            os.remove(pidfile)
        except OSError:
            pass
        _clear_tab_state(port)

    atexit.register(_cleanup)

    def _sigterm_handler(*_args):
        _cleanup()
        if server:
            # shutdown() must not run on the signal-handling (serve_forever)
            # thread — it would deadlock waiting on the serve loop to stop.
            import threading
            threading.Thread(target=server.shutdown, daemon=True).start()
        else:
            sys.exit(0)

    signal.signal(signal.SIGTERM, _sigterm_handler)


def cmd_annotate(argv):
    """Write an annotation directly to the sidecar JSON (no server needed)."""
    _migrate_config_dir()
    idx = argv.index("--annotate")
    if idx + 1 >= len(argv):
        print("Error: --annotate requires a filepath", file=sys.stderr)
        sys.exit(1)
    filepath = os.path.abspath(argv[idx + 1])
    if not os.path.isfile(filepath):
        print(f"Error: file not found: {filepath}", file=sys.stderr)
        sys.exit(1)

    text = _flag_value(argv, "--text")
    comment = _flag_value(argv, "--comment")
    author_name = _flag_value(argv, "--author", "Claude")
    ann_type = _flag_value(argv, "--type", "comment")

    ann = {
        "id": uuid.uuid4().hex[:6],
        "anchor": {"text": text, "heading": "", "offset": 0},
        "author": {
            "name": author_name,
            "type": "ai" if author_name.lower() in ("claude", "ai", "assistant") else "human",
        },
        "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "body": comment,
        "type": ann_type,
        "resolved": False,
        "replies": [],
    }
    snippet_created = None
    try:
        with annotations.locked(filepath):
            if not os.path.isfile(filepath):
                print(f"Error: file not found: {filepath}", file=sys.stderr)
                sys.exit(1)
            data, _ = annotations.read(filepath)
            if ann_type == "bookmark":
                snippet_path = bookmarks.save(
                    anchor_text=text,
                    body=comment,
                    author=author_name,
                    source_file=filepath,
                    ann_id=ann["id"],
                )
                if snippet_path:
                    snippet_created = os.path.basename(snippet_path)
                    ann["bookmarkFile"] = snippet_created
            data["annotations"].append(ann)
            annotations.write(filepath, data)
    except BaseException:
        if snippet_created:
            try:
                bookmarks.delete(ann_id=ann["id"], snippet_filename=snippet_created)
            except Exception:
                pass
        raise

    print(f"\033[38;2;166;227;161m\u2713\033[0m Annotation by {author_name} on \"{text}\"", file=sys.stderr)


def _extract_positional_file(argv, skip_flags):
    """Return explicit `--file` or the first positional argument outside flag value slots."""
    explicit = ""
    positional = ""
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--file":
            if i + 1 < len(argv):
                explicit = os.path.abspath(argv[i + 1])
                i += 2
                continue
        if arg in skip_flags:
            i += 2
            continue
        if arg.startswith("--"):
            i += 1
            continue
        if not positional:
            positional = os.path.abspath(arg)
        i += 1
    return explicit or positional


def _parse_port_arg(port_str):
    try:
        p = int(port_str)
        if not (1 <= p <= 65535):
            raise ValueError("out of range")
        return p
    except ValueError:
        print(f"Error: invalid --port value: {port_str}", file=sys.stderr)
        sys.exit(1)


def cmd_feedback(argv):
    """Print structured review feedback for a document (Markdown or --json)."""
    _migrate_config_dir()
    idx = argv.index("--feedback")
    filepath = ""
    if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
        filepath = os.path.abspath(argv[idx + 1])
    else:
        filepath = _extract_positional_file(argv, {"--file"})
    if not filepath:
        print("Error: --feedback requires a filepath", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(filepath):
        print(f"Error: file not found: {filepath}", file=sys.stderr)
        sys.exit(1)

    include_ai = "--include-ai" in argv
    payload = feedback.build_feedback(filepath, include_ai=include_ai)
    if "--json" in argv:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        sys.stdout.write(feedback.format_markdown(payload))


def cmd_reply(argv):
    """Reply to an existing annotation by id under the cross-process lock."""
    _migrate_config_dir()
    ann_id = _flag_value(argv, "--reply")
    if not ann_id or ann_id.startswith("--"):
        print("Error: --reply requires an annotation ID", file=sys.stderr)
        sys.exit(1)
    filepath = _extract_positional_file(
        argv, {"--reply", "--comment", "--author", "--file"}
    )
    if not filepath:
        print("Error: --reply requires a filepath", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(filepath):
        print(f"Error: file not found: {filepath}", file=sys.stderr)
        sys.exit(1)
    comment = _flag_value(argv, "--comment")
    if not comment:
        print("Error: --reply requires --comment", file=sys.stderr)
        sys.exit(1)
    author_name = _flag_value(argv, "--author", "Claude")
    author = {
        "name": author_name,
        "type": "ai" if author_name.lower() in ("claude", "ai", "assistant") else "human",
    }
    found, _ = annotations.reply_annotation(filepath, ann_id, author=author, body=comment)
    if not found:
        print(f"Error: annotation {ann_id} not found in {filepath}", file=sys.stderr)
        sys.exit(1)
    print(f"\033[38;2;166;227;161m\u2713\033[0m Replied to [{ann_id}] as {author_name}", file=sys.stderr)


def cmd_resolve(argv):
    """Resolve an active annotation by id under the cross-process lock."""
    _migrate_config_dir()
    ann_id = _flag_value(argv, "--resolve")
    if not ann_id or ann_id.startswith("--"):
        print("Error: --resolve requires an annotation ID", file=sys.stderr)
        sys.exit(1)
    filepath = _extract_positional_file(argv, {"--resolve", "--file"})
    if not filepath:
        print("Error: --resolve requires a filepath", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(filepath):
        print(f"Error: file not found: {filepath}", file=sys.stderr)
        sys.exit(1)
    found, _ = annotations.resolve_annotation(filepath, ann_id, force_resolve=True)
    if not found:
        print(f"Error: annotation {ann_id} not found in {filepath}", file=sys.stderr)
        sys.exit(1)
    print(f"\033[38;2;166;227;161m\u2713\033[0m Resolved [{ann_id}]", file=sys.stderr)


def _review_http_json(url, payload=None, timeout=30.0):
    import urllib.error
    import urllib.request
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Origin"] = url.split("/api/")[0]
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"error": raw.decode("utf-8", errors="replace")}


def _ensure_review_server(filepath, explicit_port=None):
    """Find or launch a detached dabarat server for `--review`.

    Always a client: respects `explicit_port` if supplied, otherwise prefers
    an existing instance that already has `filepath` open, otherwise the
    lowest-port live instance, otherwise spawns a detached background server
    with `--no-reuse-dialog` so it can never block on macOS AppleScript.
    """
    import subprocess
    import time

    canon = os.path.realpath(filepath)
    if explicit_port is not None:
        if _server_running(explicit_port):
            return explicit_port
        if _port_listeners(explicit_port):
            # The child would fall back to a free port the caller never
            # learns of, and stay up there after this command gives up
            raise RuntimeError(
                f"port {explicit_port} is in use by another process; "
                "pick a free port or omit --port")
        port = explicit_port
    else:
        live = _live_instances()
        if live:
            for inst_port, _pid in live:
                open_paths = _get_open_filepaths(inst_port, timeout=1.5)
                if any(os.path.realpath(p) == canon for p in open_paths):
                    return inst_port
            return live[0][0]
        port = int(os.environ.get("DABARAT_DEFAULT_PORT") or DEFAULT_PORT)
        if _port_listeners(port):
            port = _find_free_port()

    env = os.environ.copy()
    # The server outlives this command, so its stderr must be a file it can
    # keep writing to. A pipe would close when we exit, and every later
    # warning print in the server would raise BrokenPipeError mid-request.
    log_path = os.path.join(os.path.expanduser("~/.dabarat"), "review-server.log")
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        log = open(log_path, "ab")
        log_start = log.tell()
    except OSError:
        log, log_path, log_start = None, None, 0
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "dabarat", filepath, "--port", str(port), "--no-reuse-dialog"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log if log is not None else subprocess.DEVNULL,
            start_new_session=True,
        )
    finally:
        if log is not None:
            log.close()   # the child holds its own copy of the descriptor
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if _server_running(port, timeout=1):
            return port
        rc = proc.poll()
        if rc is not None:
            err_text = ""
            if log_path:
                try:
                    with open(log_path, "rb") as lf:
                        lf.seek(log_start)
                        err_text = lf.read().decode("utf-8", errors="replace").strip()
                except OSError:
                    pass
            raise RuntimeError(
                f"Detached dabarat server exited early (rc={rc}) on port {port}"
                + (f": {err_text}" if err_text else "")
            )
        time.sleep(0.15)
    raise RuntimeError(f"Detached dabarat server failed to start on port {port}")


def cmd_review(argv):
    """Open a document for review and optionally block until a verdict (4e).

    Exit codes:
      0 — Approve
      3 — Approve with notes (feedback on stdout)
      2 — Changes requested (feedback on stdout AND stderr for Claude Code hooks)
      4 — Dismissed (tab or window closed without a verdict)
      5 — --timeout reached
      6 — Superseded by a newer review of the same file
      1 — Error
    """
    import time
    import urllib.error

    _migrate_config_dir()
    idx = argv.index("--review")
    filepath = ""
    if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
        filepath = os.path.abspath(argv[idx + 1])
    else:
        filepath = _extract_positional_file(argv, {"--timeout", "--port", "--file"})
    if not filepath:
        print("Error: --review requires a filepath", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(filepath):
        print(f"Error: file not found: {filepath}", file=sys.stderr)
        sys.exit(1)

    wait_mode = "--wait" in argv
    as_json = "--json" in argv
    explicit_port = None
    if "--port" in argv:
        port_str = _flag_value(argv, "--port", "")
        if not port_str or port_str.startswith("--"):
            print("Error: --port requires a port number", file=sys.stderr)
            sys.exit(1)
        explicit_port = _parse_port_arg(port_str)
    timeout_sec = None
    if "--timeout" in argv:
        timeout_str = _flag_value(argv, "--timeout", "")
        if not timeout_str or timeout_str.startswith("--"):
            print("Error: --timeout requires a positive number of seconds", file=sys.stderr)
            sys.exit(1)
        try:
            timeout_sec = float(timeout_str)
            if not math.isfinite(timeout_sec) or timeout_sec <= 0:
                raise ValueError("non-positive or non-finite timeout")
        except ValueError:
            print(f"Error: invalid --timeout value: {timeout_str}", file=sys.stderr)
            sys.exit(1)

    try:
        port = _ensure_review_server(filepath, explicit_port=explicit_port)
        base = f"http://127.0.0.1:{port}"
        st, start_resp = _review_http_json(
            base + "/api/review/start",
            {"filepath": filepath, "wait": wait_mode},
            timeout=5.0,
        )
        if st != 200 or not start_resp.get("ok"):
            print(f"Error: failed to start review ({st}): {start_resp}", file=sys.stderr)
            sys.exit(1)
        token = start_resp["token"]
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if not os.environ.get("DABARAT_NO_BROWSER"):
        _activate_chrome()

    if not wait_mode:
        print(f"Review started (token={token}, port={port})", file=sys.stderr)
        sys.exit(0)

    detached = {"done": False}

    def _detach_once():
        if detached["done"]:
            return
        detached["done"] = True
        try:
            _review_http_json(base + "/api/review/detach", {"token": token}, timeout=2.0)
        except Exception:
            pass

    def _on_signal(_signum, _frame):
        _detach_once()
        sys.exit(128 + _signum)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    deadline = (time.monotonic() + timeout_sec) if timeout_sec is not None else None
    while True:
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0:
                _detach_once()
                sys.exit(5)
            chunk = min(20.0, rem)
        else:
            chunk = 20.0

        try:
            st, w = _review_http_json(
                f"{base}/api/review/wait?token={token}&timeout={chunk:.2f}",
                timeout=chunk + 5.0,
            )
        except TimeoutError:
            # Transient socket/sleep timeout: keep waiting if server is still alive
            if _server_running(port, timeout=2):
                continue
            sys.exit(4)
        except (OSError, urllib.error.URLError):
            # Server closed or crashed while waiting -> dismissed
            sys.exit(4)

        if st == 404:
            sys.exit(4)
        if st != 200:
            print(f"Error: review wait failed ({st}): {w}", file=sys.stderr)
            sys.exit(1)

        status = w.get("status")
        if status in ("pending", "deciding"):
            # "deciding" is a verdict mid-write, not an outcome: poll again
            continue
        if status == "dismissed":
            sys.exit(4)
        if status == "superseded":
            sys.exit(6)
        if status == "decided":
            verdict = w.get("verdict") or "none"
            summary = w.get("summary") or ""
            round_num = w.get("round") or 1
            eff_path = w.get("filepath") or filepath
            payload = feedback.build_feedback(
                eff_path, verdict=verdict, summary=summary, round_num=round_num,
            )
            output = (
                json.dumps(payload, indent=2) + "\n"
                if as_json
                else feedback.format_markdown(payload)
            )
            sys.stdout.write(output)
            sys.stdout.flush()
            if verdict == "approved":
                sys.exit(0)
            if verdict == "approved-with-notes":
                sys.exit(3)
            if verdict == "changes-requested":
                # Claude Code hooks pass stderr back to the model on exit 2
                sys.stderr.write(output)
                sys.stderr.flush()
                sys.exit(2)
            sys.exit(1)
        # Unexpected terminal state
        sys.exit(4)


def cmd_add(argv):
    """POST a file to a running server, then exit."""
    import urllib.request

    idx = argv.index("--add")
    if idx + 1 >= len(argv):
        print("Error: --add requires a filepath")
        sys.exit(1)
    filepath = os.path.abspath(argv[idx + 1])
    port = int(_flag_value(argv, "--port", str(DEFAULT_PORT)))

    req_data = json.dumps({"filepath": filepath}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/add",
        data=req_data,
        headers={
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
        },
    )
    try:
        resp = urllib.request.urlopen(req)
        result = json.loads(resp.read())
        print(f"\033[38;2;166;227;161m\u2713\033[0m Added: {result['filename']}")
    except Exception as e:
        print(f"\033[38;2;243;139;168m\u2717\033[0m Failed to add: {e}")
        sys.exit(1)


_CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
]

_VALID_THEMES = ["kaphtor", "kaphtor-day", "plasma", "plasma-light", "ink", "vellum", "mocha", "latte", "rose-pine", "rose-pine-dawn", "tokyo-storm", "tokyo-light"]


def _find_chrome():
    """Return the first available Chrome-family binary path, or None."""
    return next((p for p in _CHROME_PATHS if os.path.exists(p)), None)


def _port_listeners(port):
    """Return PIDs holding a TCP LISTEN on the port, or None if unknowable."""
    import subprocess
    try:
        result = subprocess.run(
            ["lsof", "-nP", f"-tiTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=3,
        )
        return [int(p) for p in result.stdout.strip().split() if p]
    except FileNotFoundError:
        print("Warning: lsof not found — cannot inspect port holders", file=sys.stderr)
        return None
    except Exception:
        return None


def _recorded_pid(port):
    """PID recorded by a previous dabarat instance for this port, or None."""
    try:
        with open(os.path.join(_INSTANCE_DIR, f"{port}.pid")) as f:
            raw = f.read(4096).strip()
        try:
            return int(json.loads(raw)["pid"])
        except Exception:
            return int(raw)
    except Exception:
        return None


def _kill_pids(pids, port):
    """SIGTERM then SIGKILL the given PIDs; clear the port's PID file."""
    import time

    # Graceful first — lets atexit/SIGTERM handlers clean up PID files
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, ValueError):
            pass
    time.sleep(0.5)
    # Escalate for any survivors
    for pid in pids:
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, ValueError):
                pass
    time.sleep(0.3)
    try:
        os.remove(os.path.join(_INSTANCE_DIR, f"{port}.pid"))
    except OSError:
        pass


def _find_free_port():
    """Ask the OS for a free port (same pattern as cmd_export_pdf)."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _kill_zombie_on_port(port):
    """Clear a dead dabarat's listener from the port — never anything else.

    Kills only PIDs matching the PID a previous dabarat recorded for this
    port AND only when the port no longer answers /api/tabs. A responsive
    dabarat or an unidentified holder aborts the launch with an
    explanation instead of being terminated.
    """
    pids = _port_listeners(port)
    if not pids:
        return  # Free — or lsof unavailable, in which case bind() will say so
    if _server_running(port):
        print(f"\033[38;2;243;139;168m✗\033[0m Port {port} is held by a live dabarat instance", file=sys.stderr)
        sys.exit(1)
    recorded = _recorded_pid(port)
    unknown = [p for p in pids if p != recorded]
    if unknown:
        print(f"\033[38;2;243;139;168m✗\033[0m Port {port} is held by non-dabarat process(es): {unknown}", file=sys.stderr)
        print(f"\033[38;2;88;91;112m  Stop that process or launch with --port <other>.\033[0m", file=sys.stderr)
        sys.exit(1)
    _kill_pids(pids, port)


def _applescript_escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _ask_reuse_dialog(already_open, new_files, open_names=None, inst_port=None):
    """Show macOS native dialog asking what to do with a running instance.

    Returns "add", "new_window", or "cancel". Every failure mode maps to a
    non-destructive outcome — the running server is never killed from here.
    """
    import platform
    import subprocess

    if platform.system() != "Darwin":
        return "add"

    parts = []
    if open_names:
        listing = ", ".join(_applescript_escape(n) for n in open_names[:5])
        if len(open_names) > 5:
            listing += f" (+{len(open_names) - 5} more)"
        port_label = f" (:{inst_port})" if inst_port else ""
        parts.append(f"Open{port_label}: {listing}")
    if already_open:
        names = ", ".join(_applescript_escape(os.path.basename(f)) for f in already_open)
        parts.append(f"Already open: {names}")
    if new_files:
        names = ", ".join(_applescript_escape(os.path.basename(f)) for f in new_files)
        parts.append(f"New: {names}")
    msg = "\\n".join(parts) if parts else "Dabarat is already running."

    script = (
        f'display dialog "{msg}" '
        f'with title "Dabarat is already running" '
        f'buttons {{"Cancel", "Open New Window", "Add to Existing"}} '
        f'default button "Add to Existing" '
        f'cancel button "Cancel"'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return "cancel"
        if "Add to Existing" in result.stdout:
            return "add"
        if "Open New Window" in result.stdout:
            return "new_window"
        return "cancel"
    except Exception:
        print("\033[38;2;88;91;112mNote: dialog unavailable — adding to the running instance\033[0m", file=sys.stderr)
        return "add"


def _ask_restore_session(count):
    """Confirm restoring a large crashed session (>20 tabs).

    Returns True to restore. On non-macOS or any dialog failure, restore
    silently — recovery must never discard a session it cannot ask about.
    """
    import platform
    import subprocess

    if platform.system() != "Darwin":
        return True
    script = (
        f'display dialog "Restore {count} tabs from the previous session?" '
        f'with title "Dabarat session recovery" '
        f'buttons {{"Start Fresh", "Restore"}} '
        f'default button "Restore"'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode != 0:
            return True
        return "Start Fresh" not in result.stdout
    except Exception:
        return True


def _ask_window_picker(instances_info, new_files):
    """Show macOS list dialog to choose which window to add files to.

    Returns a port number (int), "new_window", or "cancel".
    """
    import platform
    import subprocess

    if platform.system() != "Darwin":
        return instances_info[0][0] if instances_info else "cancel"

    items = []
    port_map = {}
    for inst_port, _pid, open_names, _paths in instances_info:
        if open_names:
            safe_names = [_applescript_escape(n) for n in open_names[:3]]
            label = f":{inst_port} — {', '.join(safe_names)}"
            if len(open_names) > 3:
                label += f" (+{len(open_names) - 3} more)"
        else:
            label = f":{inst_port} — (empty)"
        items.append(label)
        port_map[label] = inst_port
    items.append("Open New Window")

    new_names = ", ".join(_applescript_escape(os.path.basename(f)) for f in new_files[:3])
    if len(new_files) > 3:
        new_names += f" (+{len(new_files) - 3} more)"
    prompt = f"Add {new_names} to:" if new_names else "Choose a window:"

    item_str = '", "'.join(items)
    script = (
        f'choose from list {{"{item_str}"}} '
        f'with title "Dabarat" '
        f'with prompt "{prompt}" '
        f'default items {{"{items[0]}"}}'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return "cancel"
        chosen = result.stdout.strip()
        if chosen == "false" or not chosen:
            return "cancel"
        if chosen == "Open New Window":
            return "new_window"
        return port_map.get(chosen, "cancel")
    except Exception:
        return instances_info[0][0] if instances_info else "cancel"


def _activate_chrome():
    """Bring Chrome to front after adding tabs to a running instance."""
    import subprocess
    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "Google Chrome" to activate'],
            capture_output=True, timeout=5,
        )
    except Exception:
        pass


def _add_to_running(port, files):
    """Add files to a running server as new tabs."""
    import urllib.request
    added = []
    for fp in files:
        try:
            req_data = json.dumps({"filepath": fp}).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/add",
                data=req_data,
                headers={
                    "Content-Type": "application/json",
                    "Origin": f"http://127.0.0.1:{port}",
                },
            )
            resp = urllib.request.urlopen(req, timeout=3)
            result = json.loads(resp.read())
            label = "already open" if result.get("existing") else "added"
            added.append((result.get("filename", os.path.basename(fp)), label))
        except Exception as e:
            added.append((os.path.basename(fp), f"failed: {e}"))
    return added


def cmd_export_pdf(argv):
    """Export a markdown file to PDF via headless Chrome."""
    import socket
    import subprocess
    import threading
    import time
    import urllib.request

    _migrate_config_dir()

    idx = argv.index("--export-pdf")
    if idx + 1 >= len(argv) or argv[idx + 1].startswith("--"):
        print("Error: --export-pdf requires a filepath")
        sys.exit(1)
    filepath = os.path.abspath(argv[idx + 1])
    if not os.path.isfile(filepath):
        print(f"\033[38;2;243;139;168m\u2717\033[0m File not found: {filepath}")
        sys.exit(1)

    # Parse options
    output = _flag_value(argv, "-o") or _flag_value(argv, "--output")
    theme = _flag_value(argv, "--theme", "mocha")
    if theme not in _VALID_THEMES:
        print(f"\033[38;2;243;139;168m\u2717\033[0m Invalid theme: {theme}", file=sys.stderr)
        print(f"  Valid themes: {', '.join(_VALID_THEMES)}", file=sys.stderr)
        sys.exit(1)

    paper = (_flag_value(argv, "--paper", "letter") or "letter").strip().lower()
    if paper not in ("letter", "a4"):
        print(f"\033[38;2;243;139;168m\u2717\033[0m Invalid paper size: {paper} (expected letter or a4)", file=sys.stderr)
        sys.exit(1)

    page_numbers = ("--page-numbers" in argv) or ("--footer" in argv)
    footer_title = _flag_value(argv, "--footer-title", "")
    if "--footer" in argv and not footer_title:
        footer_title = os.path.splitext(os.path.basename(filepath))[0]
    show_footer = bool(page_numbers or footer_title)
    import dabarat.server as _srv
    break_before = _srv._parse_break_before(_flag_value(argv, "--break-before", ""))
    if break_before is None:
        print("Error: --break-before must be h1, h2, or h1,h2", file=sys.stderr)
        sys.exit(1)
    cfg = _srv._read_config()
    if "--justify" in argv:
        justify = True
    elif "--no-justify" in argv:
        justify = False
    else:
        justify = bool(cfg.get("justify"))
    endnotes = False if "--no-endnotes" in argv else True

    if not output:
        stem = os.path.splitext(filepath)[0]
        output = stem + ".pdf"
    output = os.path.abspath(output)

    # Find Chrome
    chrome = _find_chrome()
    if not chrome:
        print("\033[38;2;243;139;168m\u2717\033[0m Chrome/Chromium not found")
        sys.exit(1)

    # Find a free port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]


    # Start ephemeral server in background thread
    PreviewHandler.add_tab(filepath)
    server = start(port)

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    # Wait for server to be ready
    for _ in range(50):
        if not server_thread.is_alive():
            print("\033[38;2;243;139;168m\u2717\033[0m Server thread terminated unexpectedly")
            sys.exit(1)
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/tabs")
            urllib.request.urlopen(req, timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    else:
        print("\033[38;2;243;139;168m\u2717\033[0m Server failed to start")
        server.shutdown()
        sys.exit(1)

    # Export via CDP (Chrome DevTools Protocol) for reliable margin control
    from .pdf_export import print_to_pdf

    from urllib.parse import quote
    # One date param: the shell reads the FIRST ?date= value, so the user's
    # --date must be the only one (a default-then-override pair silently
    # ignored the flag)
    date = _flag_value(argv, "--date") or datetime.date.today().isoformat()
    url = (
        f"http://127.0.0.1:{port}?theme={theme}&export=1&date={quote(date)}"
        f"&paper={paper}&justify={'1' if justify else '0'}"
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
            output_path=output,
            chrome_path=chrome,
            paper=paper,
            page_numbers=page_numbers,
            footer_title=footer_title,
            theme=theme,
        )
        size_kb = os.path.getsize(output) / 1024
        print(f"\033[38;2;166;227;161m\u2713\033[0m {os.path.basename(output)} ({size_kb:.0f} KB)")
        print(f"\033[38;2;88;91;112m  Theme: {theme} \u00b7 {paper.upper()} \u00b7 {output}\033[0m")
    except Exception as e:
        if os.path.isfile(output):
            try:
                os.remove(output)
            except OSError:
                pass
        print(f"\033[38;2;243;139;168m\u2717\033[0m PDF export failed: {e}")
        sys.exit(1)
    finally:
        server.shutdown()


def cmd_serve(argv):
    """Start the preview server with one or more files."""
    import subprocess
    import webbrowser

    _migrate_config_dir()

    port = int(_flag_value(argv, "--port", str(DEFAULT_PORT)))
    default_author = _flag_value(argv, "--author", "Tom")
    max_inst = int(_flag_value(argv, "--max-instances", str(MAX_INSTANCES)))
    ws_path = _flag_value(argv, "--workspace", "")

    # Collect file paths
    files = []
    skip_next = False
    for i, arg in enumerate(argv[1:], 1):
        if skip_next:
            skip_next = False
            continue
        if arg.startswith("--"):
            if arg in ("--port", "--author", "--max-instances", "--workspace"):
                skip_next = True
            continue
        files.append(os.path.abspath(arg))

    # Load workspace if specified
    if ws_path:
        ws_path = os.path.abspath(ws_path)
        ws_data = workspace.read_workspace(ws_path)
        if ws_data is None:
            print(f"\033[38;2;243;139;168m\u2717\033[0m Invalid workspace: {ws_path}", file=sys.stderr)
            sys.exit(1)
        # Set server-side workspace state
        import dabarat.server as _srv
        _srv._active_workspace_path = ws_path
        _srv._active_workspace = ws_data
        workspace.add_recent(ws_path, ws_data.get("name"))

    # No files: attempt crash recovery from a persisted tab session
    recovered = []
    if not files and not ws_path:
        recovered = _load_tab_state(port)
        if not recovered:
            print("Error: no files specified", file=sys.stderr)
            sys.exit(1)
        # Guard against restoring a runaway session (the 92-tab case) —
        # the state file is already consumed, so Start Fresh just drops it
        if len(recovered) > 20 and not _ask_restore_session(len(recovered)):
            print(f"\033[38;2;88;91;112mPrevious session discarded "
                  f"({len(recovered)} tabs).\033[0m", file=sys.stderr)
            sys.exit(0)

    # Tab reuse: if any instances are running, ask what to do.
    # Every outcome here is non-destructive — running servers are never killed.
    live = _live_instances()
    if "--no-reuse-dialog" in argv:
        if _port_listeners(port):
            port = _find_free_port()
    elif live and files and "--new-window" in argv:
        port = _find_free_port()
        print(f"\033[38;2;88;91;112mOpening new window on port {port}\033[0m", file=sys.stderr)
    elif live and files:
        instances_info = []
        for inst_port, inst_pid in live:
            open_paths = _get_open_filepaths(inst_port)
            open_names = [os.path.basename(p) for p in open_paths]
            instances_info.append((inst_port, inst_pid, open_names, open_paths))

        if len(instances_info) == 1:
            inst_port, inst_pid, open_names, open_paths = instances_info[0]
            already_open = [f for f in files if f in open_paths]
            new_files = [f for f in files if f not in open_paths]
            choice = _ask_reuse_dialog(already_open, new_files, open_names, inst_port)
            target_port = inst_port
        else:
            new_files = files
            choice_port = _ask_window_picker(instances_info, files)
            if choice_port == "cancel":
                choice = "cancel"
                target_port = None
            elif choice_port == "new_window":
                choice = "new_window"
                target_port = None
            else:
                choice = "add"
                target_port = choice_port

        if choice == "add":
            results = _add_to_running(target_port, files)
            for name, status in results:
                icon = "\033[38;2;166;227;161m\u2713\033[0m" if "fail" not in status else "\033[38;2;243;139;168m\u2717\033[0m"
                print(f"{icon} {name} ({status})", file=sys.stderr)
            print(f"\033[38;2;88;91;112mServer already running at http://127.0.0.1:{target_port}\033[0m", file=sys.stderr)
            _activate_chrome()
            sys.exit(0)
        elif choice == "cancel":
            print("\033[38;2;88;91;112mCancelled.\033[0m", file=sys.stderr)
            sys.exit(0)
        else:  # new_window
            port = _find_free_port()
            print(f"\033[38;2;88;91;112mOpening new window on port {port}\033[0m", file=sys.stderr)
    if len(live) >= max_inst:
        print(f"\033[38;2;243;139;168m\u2717 Instance limit reached ({len(live)}/{max_inst})\033[0m", file=sys.stderr)
        for p, pid in sorted(live):
            print(f"  \033[38;2;137;180;250m\u25cf\033[0m http://127.0.0.1:{p}  (pid {pid})", file=sys.stderr)
        print(f"\n\033[38;2;88;91;112mUse --add to open files in an existing instance,", file=sys.stderr)
        print(f"or --max-instances N to raise the limit.\033[0m", file=sys.stderr)
        sys.exit(1)

    _kill_zombie_on_port(port)

    PreviewHandler.default_author = default_author
    for fp in files:
        if os.path.isfile(fp):
            PreviewHandler.add_tab(fp)
        else:
            print(f"Warning: {fp} not found, skipping", file=sys.stderr)

    for fp in recovered:
        PreviewHandler.add_tab(fp)
    if recovered:
        print(f"\033[38;2;166;227;161m✓\033[0m Restored {len(recovered)} tab(s) from previous session", file=sys.stderr)

    if not PreviewHandler._tabs and not ws_path:
        print("Error: no valid files to open", file=sys.stderr)
        sys.exit(1)

    PreviewHandler._max_instances = max_inst
    server = start(port)
    PreviewHandler._server_ref = server
    _register_instance(port, server)

    # Persist the tab session for crash recovery; updated on every add/close/rename
    import dabarat.server as _srv
    _srv._on_tabs_changed = lambda: _save_tab_state(port)
    _save_tab_state(port)

    if PreviewHandler._tabs:
        filenames = [os.path.basename(t["filepath"]) for t in PreviewHandler._tabs.values()]
        print(f"\033[38;2;137;180;250m\U0001f4c4 {', '.join(filenames)}\033[0m", file=sys.stderr)
    elif ws_path:
        ws_name = ws_data.get("name", os.path.basename(ws_path))
        n_folders = len(ws_data.get("folders", []))
        n_files = len(ws_data.get("files", []))
        print(f"\033[38;2;137;180;250m\U0001f4c1 {ws_name} ({n_folders} folders, {n_files} files)\033[0m", file=sys.stderr)
    print(f"\033[38;2;166;227;161m\U0001f310 http://127.0.0.1:{port}\033[0m", file=sys.stderr)
    # `live` (scanned above, before this instance registered) + this one —
    # a second scan would re-pay every sibling probe just to print a count
    inst_count = len(live) + 1
    features = "Live reload \u00b7 Catppuccin \u00b7 Tabs \u00b7 Annotations"
    if ws_path:
        features += " \u00b7 Workspace"
    print(f"\033[38;2;88;91;112m\u26a1 {features} \u00b7 Instance {inst_count}/{max_inst}\033[0m", file=sys.stderr)
    print("\nCtrl+C to stop", file=sys.stderr)

    # Launch in Chrome --app mode (skip when DABARAT_NO_BROWSER=1)
    url = f"http://127.0.0.1:{port}"
    if not os.environ.get("DABARAT_NO_BROWSER"):
        chrome = _find_chrome()
        if chrome:
            subprocess.Popen(
                [chrome, f"--app={url}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            webbrowser.open(url)

    try:
        server.serve_forever()
        # serve_forever returns when /api/shutdown stops the loop; exiting
        # normally unwinds through the atexit cleanup (PID file + tabs.json)
        print("\n\033[38;2;88;91;112mStopped via /api/shutdown.\033[0m", file=sys.stderr)
    except KeyboardInterrupt:
        print("\n\033[38;2;88;91;112mStopped.\033[0m", file=sys.stderr)
    server.server_close()


_MODE_FLAGS = frozenset((
    "--review", "--feedback", "--reply", "--resolve",
    "--annotate", "--add", "--export-pdf",
))
_VALUE_FLAGS = frozenset((
    "--port", "--author", "--max-instances", "--workspace",
    "--text", "--comment", "--type", "--file", "--timeout",
    "-o", "--output", "--theme", "--date", "--paper",
    "--footer-title", "--break-before",
))


def _detect_mode(argv):
    """Scan argv skipping option-value slots so a payload like `--comment "--review"`
    never hijacks subcommand dispatch."""
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg in _MODE_FLAGS:
            return arg
        if arg in _VALUE_FLAGS:
            i += 2
            continue
        i += 1
    return None


def main():
    mode = _detect_mode(sys.argv)
    if mode == "--review":
        cmd_review(sys.argv)
        sys.exit(0)
    if mode == "--feedback":
        cmd_feedback(sys.argv)
        sys.exit(0)
    if mode == "--reply":
        cmd_reply(sys.argv)
        sys.exit(0)
    if mode == "--resolve":
        cmd_resolve(sys.argv)
        sys.exit(0)
    if mode == "--annotate":
        cmd_annotate(sys.argv)
        sys.exit(0)
    if mode == "--add":
        cmd_add(sys.argv)
        sys.exit(0)
    if mode == "--export-pdf":
        cmd_export_pdf(sys.argv)
        sys.exit(0)

    if len(sys.argv) < 2:
        print("Usage:", file=sys.stderr)
        print("  dabarat <file.md> [file2.md ...] [--port PORT] [--author NAME]", file=sys.stderr)
        print("  dabarat --workspace <path.dabarat-workspace> [--port PORT]", file=sys.stderr)
        print("  dabarat --add <file.md> [--port PORT]", file=sys.stderr)
        print("  dabarat --export-pdf <file.md> [-o output.pdf] [--theme mocha]", file=sys.stderr)
        print("          [--paper letter|a4] [--page-numbers] [--footer] [--footer-title TEXT]", file=sys.stderr)
        print("          [--break-before h1|h2|h1,h2] [--justify|--no-justify] [--no-endnotes]", file=sys.stderr)
        print('  dabarat --annotate <file.md> --text "..." --comment "..." [--author NAME]', file=sys.stderr)
        print("  dabarat --feedback <file.md> [--json] [--include-ai]", file=sys.stderr)
        print('  dabarat --reply <ID> <file.md> --comment "..." [--author NAME]', file=sys.stderr)
        print("  dabarat --resolve <ID> <file.md>", file=sys.stderr)
        print("  dabarat --review <file.md> [--wait] [--timeout SEC] [--json]", file=sys.stderr)
        print(f"  --max-instances N  (default {MAX_INSTANCES})", file=sys.stderr)
        sys.exit(1)

    cmd_serve(sys.argv)


if __name__ == "__main__":
    main()
