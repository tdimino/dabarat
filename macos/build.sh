#!/bin/bash
# Build Dabarat.app — an AppleScript droplet that opens .md files in Dabarat
# Handles Finder double-click, drag-and-drop, and "Open With" via Apple Events
# Installs to ~/Applications/ and registers with Launch Services
#
# Usage: bash macos/build.sh

set -euo pipefail

APPLET_SRC=""
ICON_TMP=""
trap 'rm -rf "${APPLET_SRC:-}" "${ICON_TMP:-}"' EXIT

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_NAME="Dabarat"
APP_DIR="$HOME/Applications/${APP_NAME}.app"
BUNDLE_ID="com.minoanmystery.dabarat"

# ── Python discovery: find the real (non-shim) Python + dabarat binary
# LaunchServices strips PATH — pyenv shims won't work, we need absolute paths
PYTHON_PATH=""
DABARAT_PATH=""

# Strategy 1: pyenv versions (most likely for dev install)
for pyenv_bin in "$HOME/.pyenv/versions"/*/bin; do
    candidate="$pyenv_bin/dabarat"
    if [ -x "$candidate" ]; then
        DABARAT_PATH="$candidate"
        PYTHON_PATH="$(readlink -f "$pyenv_bin/python3" 2>/dev/null || echo "$pyenv_bin/python3")"
        break
    fi
done

# Strategy 2: Homebrew locations
if [ -z "$DABARAT_PATH" ]; then
    for loc in /opt/homebrew/bin /usr/local/bin; do
        if [ -x "$loc/dabarat" ]; then
            DABARAT_PATH="$loc/dabarat"
            PYTHON_PATH=$(head -1 "$DABARAT_PATH" | sed 's|^#!||')
            break
        fi
    done
fi

if [ -z "$DABARAT_PATH" ]; then
    echo "ERROR: dabarat not found. Run: uv pip install . from the repo root"
    exit 1
fi

echo "Building ${APP_NAME}.app..."
echo "  Repo:    $REPO_DIR"
echo "  Python:  $PYTHON_PATH"
echo "  Dabarat: $DABARAT_PATH"
echo "  Target:  $APP_DIR"
echo ""

# ── Clean previous install
if [ -d "$APP_DIR" ]; then
    echo "  Removing existing app..."
    rm -rf "$APP_DIR"
fi
mkdir -p "$HOME/Applications"

# ── Step 1: Write the Python open-helper (single-quoted heredoc avoids shell expansion)
HELPER_DIR="$HOME/.dabarat"
mkdir -p "$HELPER_DIR"
HELPER="$HELPER_DIR/open-helper.py"

cat > "$HELPER" << 'HELPER_PY'
#!/usr/bin/env python3
"""Dabarat open helper — invoked by Dabarat.app on file open events.

Discovers running dabarat instances from ~/.dabarat/instances/*.pid, adds
files as activated tabs, and focuses the running window instead of spawning
a duplicate window. Falls back to launching a new server when none is live.

Baked paths (set at build time by macos/build.sh):
  PYTHON  = __PYTHON_PATH__
  DABARAT = __DABARAT_PATH__
"""
import fcntl
import json
import os
import stat as statmod
import subprocess
import sys
import time
import urllib.request

INSTANCE_DIR = os.path.normpath(os.environ.get(
    "DABARAT_INSTANCE_DIR",
    os.path.expanduser("~/.dabarat/instances"),
))
PYTHON = "__PYTHON_PATH__"
DABARAT = "__DABARAT_PATH__"


def _show_error(msg):
    escaped = (
        str(msg)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r\n", "\n")
        .replace("\n", "\\n")
    )
    script = (
        f'display dialog "{escaped}" with title "Dabarat" '
        'buttons {"OK"} default button "OK" with icon stop'
    )
    try:
        subprocess.run(["osascript", "-e", script], timeout=10)
    except Exception:
        pass


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _get_tabs(port, timeout=1.0):
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/tabs")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


def _discover_live_instances():
    """Return [(port, open_filepaths)] sorted numerically by port."""
    if not os.path.isdir(INSTANCE_DIR):
        return []
    live = []
    for name in os.listdir(INSTANCE_DIR):
        if not name.endswith(".pid"):
            continue
        try:
            port = int(name[:-len(".pid")])
        except ValueError:
            continue
        pid_path = os.path.join(INSTANCE_DIR, name)
        try:
            with open(pid_path, encoding="utf-8") as f:
                raw = f.read(4096).strip()
            try:
                pid = int(json.loads(raw)["pid"])
            except Exception:
                pid = int(raw)
            if pid <= 1 or not _pid_alive(pid):
                continue
        except Exception:
            continue
        tabs = _get_tabs(port)
        if tabs is not None:
            live.append((port, [t.get("filepath", "") for t in tabs]))
    live.sort(key=lambda item: item[0])
    return live


def _choose_target_port(live, files):
    """Prefer an instance that already has one of the requested files open, else first live."""
    targets = {os.path.realpath(f) for f in files}
    for port, open_paths in live:
        if any(os.path.realpath(p) in targets for p in open_paths if p):
            return port
    return live[0][0]


def _add_to_server(port, filepath, activate=False):
    """POST to /api/add and return the tab id (or None on failure)."""
    try:
        payload = {"filepath": filepath}
        if activate:
            payload["activate"] = True
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/add",
            data=data,
            headers={
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{port}",
            },
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            out = json.loads(resp.read().decode())
            return out.get("id")
    except Exception:
        return None


_CHROMIUM_APPS = [
    "Google Chrome",
    "Brave Browser",
    "Microsoft Edge",
    "Vivaldi",
    "Chromium",
]

_CHROMIUM_BINS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]


def _focus_running_window(port):
    """Focus the existing browser window and tab showing 127.0.0.1:<port>.
    Returns True if a matching window was found and focused."""
    if os.environ.get("DABARAT_NO_BROWSER"):
        return True
    p_ip = f"http://127.0.0.1:{port}"
    p_lh = f"http://localhost:{port}"
    for app_name in _CHROMIUM_APPS:
        script = f'''
tell application "System Events"
    if not (exists process "{app_name}") then return "not-running"
end tell
tell application "{app_name}"
    repeat with w in windows
        set ti to 0
        repeat with t in tabs of w
            set ti to ti + 1
            try
                set u to URL of t
                if u is "{p_ip}" or u starts with "{p_ip}/" or u starts with "{p_ip}?" or u is "{p_lh}" or u starts with "{p_lh}/" or u starts with "{p_lh}?" then
                    set active tab index of w to ti
                    set index of w to 1
                    activate
                    return "focused"
                end if
            end try
        end repeat
    end repeat
end tell
return "not-found"
'''
        try:
            res = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True, timeout=5,
            )
            if res.returncode == 0 and "focused" in res.stdout:
                return True
        except Exception:
            continue
    return False


def _surface_browser(url):
    """Open a Chromium --app=URL window only when no window exists for this port."""
    if os.environ.get("DABARAT_NO_BROWSER"):
        return
    for chromium in _CHROMIUM_BINS:
        if not os.path.isfile(chromium):
            continue
        try:
            subprocess.Popen(
                [chromium, f"--app={url}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return
        except Exception:
            continue
    try:
        subprocess.Popen(
            ["/usr/bin/open", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def main():
    files = [os.path.abspath(a) for a in sys.argv[1:]]
    if not files:
        sys.exit(0)

    if not os.path.isfile(DABARAT):
        _show_error(
            "Dabarat is not installed.\n\n"
            "Run: uv pip install . from the dabarat repo,\n"
            "then re-run: bash macos/build.sh"
        )
        sys.exit(1)

    # Serialize concurrent Finder opens with a bounded advisory flock
    lock_dir = os.path.dirname(INSTANCE_DIR) or "."
    lock_path = os.path.join(lock_dir, "open-helper.lock")
    os.makedirs(lock_dir, exist_ok=True)
    lock_fd = None
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        info = os.fstat(lock_fd)
        if not statmod.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            os.close(lock_fd)
            lock_fd = None
    except OSError:
        lock_fd = None
    if lock_fd is not None:
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (IOError, OSError):
                time.sleep(0.25)

    try:
        live = _discover_live_instances()
        if live:
            target_port = _choose_target_port(live, files)
            last_id = None
            for idx, f in enumerate(files):
                tid = _add_to_server(target_port, f, activate=(idx == len(files) - 1))
                if tid:
                    last_id = tid
            if not _focus_running_window(target_port):
                url = (
                    f"http://127.0.0.1:{target_port}/?tab={last_id}"
                    if last_id else f"http://127.0.0.1:{target_port}/"
                )
                _surface_browser(url)
        else:
            # Cold launch: suppress dabarat's own browser spawn so open-helper
            # is the single window opener (eliminates duplicate-window race).
            env = os.environ.copy()
            env["PATH"] = os.path.dirname(PYTHON) + ":" + env.get("PATH", "")
            env["DABARAT_NO_BROWSER"] = "1"
            try:
                subprocess.Popen(
                    [DABARAT, "--no-reuse-dialog"] + files,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as exc:
                _show_error(f"Failed to start Dabarat:\n{exc}")
                sys.exit(1)

            for _ in range(40):
                time.sleep(0.25)
                started = _discover_live_instances()
                if started:
                    new_port = started[0][0]
                    _surface_browser(f"http://127.0.0.1:{new_port}/")
                    break
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass


if __name__ == "__main__":
    main()
HELPER_PY

"$PYTHON_PATH" - "$HELPER" "$PYTHON_PATH" "$DABARAT_PATH" << 'SUBST_PY'
import sys
helper, py_path, dab_path = sys.argv[1:4]
with open(helper, encoding="utf-8") as f:
    src = f.read()
src = src.replace("__PYTHON_PATH__", py_path).replace("__DABARAT_PATH__", dab_path)
with open(helper, "w", encoding="utf-8") as f:
    f.write(src)
SUBST_PY

chmod +x "$HELPER"
echo "  Helper written: $HELPER"

# ── Step 2: Write the AppleScript source
# "on open" handler makes osacompile produce a "droplet" binary
APPLET_SRC=$(mktemp /tmp/dabarat-XXXXX.applescript)
cat > "$APPLET_SRC" << 'APPLESCRIPT'
-- Dabarat.app — opens .md files in the Dabarat markdown previewer
-- Receives files from Finder double-click, drag-and-drop, and "Open With"

on open theFiles
    set filePaths to {}
    repeat with f in theFiles
        set p to POSIX path of f
        if p ends with ".md" or p ends with ".markdown" or p ends with ".mdown" or p ends with ".mkd" then
            set end of filePaths to p
        end if
    end repeat

    if (count of filePaths) is 0 then return

    set argStr to ""
    repeat with p in filePaths
        set argStr to argStr & " " & quoted form of p
    end repeat

    set helperPath to POSIX path of (path to home folder) & ".dabarat/open-helper.py"

    try
        do shell script "/bin/bash -c " & quoted form of ("nohup " & quoted form of helperPath & argStr & " >> ~/.dabarat/open.log 2>&1 &")
    on error errMsg
        display dialog "Dabarat could not open the file(s)." & return & return & errMsg ¬
            with title "Dabarat" buttons {"OK"} default button "OK" with icon stop
    end try
end open

on run
    display dialog "Dabarat opens Markdown files." & return & return & ¬
        "Double-click a .md file, or drag files onto this app icon." ¬
        with title "Dabarat" buttons {"OK"} default button "OK"
end run
APPLESCRIPT

# ── Step 3: Compile into .app bundle
echo "  Compiling AppleScript droplet..."
osacompile -o "$APP_DIR" "$APPLET_SRC"
rm -f "$APPLET_SRC"
APPLET_SRC=""

# Verify osacompile produced "droplet" (matches Info.plist CFBundleExecutable)
BINARY_NAME=$(ls "$APP_DIR/Contents/MacOS/" 2>/dev/null | head -1)
if [ "$BINARY_NAME" != "droplet" ]; then
    echo "  WARNING: Expected binary 'droplet', found '$BINARY_NAME'"
fi

# ── Step 3b: Build Dabarat.icns app icon from tanit.svg (macOS squircle framing)
TANIT_SVG="$REPO_DIR/tanit.svg"
ICON_BUILT=0
if [ -f "$TANIT_SVG" ] && command -v rsvg-convert >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICON_TMP=$(mktemp -d /tmp/dabarat-icon-XXXXX)
    ICONSET_DIR="$ICON_TMP/Dabarat.iconset"
    FRAMED_SVG="$ICON_TMP/tanit-framed.svg"
    mkdir -p "$ICONSET_DIR" "$APP_DIR/Contents/Resources"
    "$PYTHON_PATH" - "$TANIT_SVG" "$FRAMED_SVG" << 'ICON_PY'
import re, sys
src_path, out_path = sys.argv[1:3]
with open(src_path, encoding="utf-8") as f:
    svg = f.read()
# Extract outer <svg ...> namespaces and inner SVG content
m = re.search(r"<svg\b([^>]*)>(.*)</svg>", svg, re.DOTALL)
attrs = m.group(1) if m else ""
inner = m.group(2) if m else svg
extra_ns = " ".join(re.findall(r'xmlns:[a-zA-Z0-9_-]+="[^"]+"', attrs))
ns_part = (" " + extra_ns) if extra_ns else ""
# macOS HIG icon canvas: 1024x1024 transparent frame with 864x864 rx=196 squircle
framed = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    f'<svg xmlns="http://www.w3.org/2000/svg"{ns_part} '
    'width="1024" height="1024" viewBox="0 0 1024 1024">\n'
    '  <rect x="80" y="80" width="864" height="864" rx="196" fill="#181a24"/>\n'
    '  <svg x="122" y="122" width="780" height="780" viewBox="-150 -80 1000 1000">\n'
    f'{inner}\n'
    '  </svg>\n'
    '</svg>\n'
)
with open(out_path, "w", encoding="utf-8") as f:
    f.write(framed)
ICON_PY
    for sz in 16 32 128 256 512; do
        sz2=$((sz * 2))
        rsvg-convert -w "$sz" -h "$sz" "$FRAMED_SVG" -o "$ICONSET_DIR/icon_${sz}x${sz}.png"
        rsvg-convert -w "$sz2" -h "$sz2" "$FRAMED_SVG" -o "$ICONSET_DIR/icon_${sz}x${sz}@2x.png"
    done
    iconutil -c icns "$ICONSET_DIR" -o "$APP_DIR/Contents/Resources/Dabarat.icns"
    rm -rf "$ICON_TMP"
    ICON_TMP=""
    ICON_BUILT=1
    echo "  App icon built from tanit.svg → Dabarat.icns (macOS squircle)"
else
    echo "  WARNING: Skipping icon build (need tanit.svg, rsvg-convert, and iconutil)"
fi

# ── Step 4: Overlay our Info.plist (osacompile generates a generic one)
cp "$SCRIPT_DIR/Info.plist" "$APP_DIR/Contents/"
if [ "$ICON_BUILT" -eq 0 ] && [ -x /usr/libexec/PlistBuddy ]; then
    /usr/libexec/PlistBuddy -c "Delete :CFBundleIconFile" "$APP_DIR/Contents/Info.plist" 2>/dev/null || true
    echo "  Info.plist installed (Owner rank, net.daringfireball.markdown UTI, default droplet icon)"
else
    echo "  Info.plist installed (Owner rank, net.daringfireball.markdown UTI, Dabarat.icns)"
fi

# ── Step 5: Clear quarantine attribute (prevents Gatekeeper "unidentified developer" dialog)
xattr -cr "$APP_DIR" 2>/dev/null || true

# ── Step 5b: Re-sign the bundle
# osacompile signs with the original (generic) Info.plist. Overlaying ours in
# Step 4 invalidates that seal ("Info.plist=not bound"), and on macOS 15+ this
# makes the droplet hang silently on `do shell script` under TCC. Re-apply an
# ad-hoc signature so the Info.plist is bound to the seal.
if codesign --force --deep --sign - "$APP_DIR"; then
    echo "  Re-signed bundle (ad-hoc, Info.plist bound)"
else
    echo "  WARNING: codesign failed — Dabarat.app may fail TCC/LaunchServices checks" >&2
fi

# ── Step 6: Register with Launch Services
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [ -x "$LSREGISTER" ]; then
    "$LSREGISTER" -f "$APP_DIR" 2>/dev/null || true
    echo "  Registered with Launch Services"
fi

echo ""
echo -e "\033[38;2;166;227;161m✓ ${APP_NAME}.app installed to ~/Applications/\033[0m"
echo ""
echo "To set as default .md handler:"
echo ""
echo "  Option A — CLI (requires duti):"
echo "    brew install duti"
echo "    duti -s ${BUNDLE_ID} .md all"
echo ""
echo "  Option B — Finder:"
echo "    Right-click any .md file → Get Info → Open With →"
echo "    Select '${APP_NAME}' → click 'Change All...'"
echo ""
echo "Test:"
echo "  open -a '${APP_NAME}' README.md"
