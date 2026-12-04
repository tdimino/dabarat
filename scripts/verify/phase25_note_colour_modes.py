#!/usr/bin/env python3
"""Phase 25 — note-type cues and OS contrast modes, as rendered (CDP).

audit.py proves the tokens; this proves the stylesheet applies them.

V1 in all 8 themes the five note types render five distinct underline
   styles and five distinct underline colours, each with a non-transparent wash
V2 prefers-contrast: more → body ink becomes the theme's --text-strong and
   whisper text (--ctp-overlay1) becomes --ctp-subtext0, in all 8 themes
V3 forced-colors: active → every note highlight takes the same system
   background (Mark) and the five types keep five distinct underline styles
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "verify"))
from dabarat import pdf_export  # noqa: E402
from phase12_instances_tabs import Browser, launch_code, wait_http  # noqa: E402

THEMES = ["mocha", "latte", "rose-pine", "rose-pine-dawn",
          "tokyo-storm", "ink", "vellum", "tokyo-light",
          "kaphtor", "kaphtor-day", "plasma", "plasma-light"]
TYPES = ["comment", "question", "suggestion", "important", "bookmark"]
PASS = FAIL = 0


def report(ok: bool, name: str, detail: str = "") -> None:
    global PASS, FAIL
    PASS += ok
    FAIL += (not ok)
    print(f"  {'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail else ""))


class Session:
    """One DevTools connection held open. Emulation.setEmulatedMedia lasts
    only as long as the connection that set it, and pdf_export._cdp_request
    opens a new one per command, so the media checks need their own."""

    def __init__(self, debug_port: int):
        import base64, http.client, os, socket
        conn = http.client.HTTPConnection("127.0.0.1", debug_port, timeout=10)
        conn.request("GET", "/json")
        targets = json.loads(conn.getresponse().read())
        conn.close()
        ws_url = next(t for t in targets if t.get("type") == "page")["webSocketDebuggerUrl"]
        host_port, path = ws_url.replace("ws://", "").split("/", 1)
        host, port = host_port.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host_port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        response = b""
        while b"\r\n\r\n" not in response:
            response += self.sock.recv(4096)
        if b"101" not in response.split(b"\r\n")[0]:
            raise RuntimeError("WebSocket handshake rejected")
        self.n = 0

    def call(self, method: str, params: dict | None = None):
        self.n += 1
        pdf_export._ws_send(self.sock, json.dumps(
            {"id": self.n, "method": method, "params": params or {}}).encode())
        while True:
            frame = pdf_export._ws_recv(self.sock)
            if frame is None:
                continue
            msg = json.loads(frame)
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(f"CDP error: {msg['error']}")
                return msg.get("result", {})

    def evaluate(self, expression: str):
        r = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        if r.get("exceptionDetails"):
            raise RuntimeError(f"JavaScript exception: {r['exceptionDetails']}")
        return r.get("result", {}).get("value")

    def close(self):
        self.sock.close()


READ_MARKS = """(() => {
  const out = {};
  for (const m of document.querySelectorAll('mark.annotation-highlight')) {
    const cs = getComputedStyle(m);
    out[m.dataset.type] = {style: cs.textDecorationStyle, line: cs.textDecorationLine,
                           ink: cs.textDecorationColor, wash: cs.backgroundColor};
  }
  return out;
})()"""

READ_INK = """(() => {
  const probe = document.createElement('span');
  probe.style.color = 'var(--ctp-overlay1)';
  document.body.appendChild(probe);
  const cs = getComputedStyle(document.documentElement);
  const tok = n => { probe.style.color = `var(${n})`; return getComputedStyle(probe).color; };
  const r = {text: tok('--ctp-text'), strong: tok('--text-strong'),
             whisper: tok('--ctp-overlay1'), sub0: tok('--ctp-subtext0'),
             more: matchMedia('(prefers-contrast: more)').matches,
             forced: matchMedia('(forced-colors: active)').matches};
  probe.remove();
  return r;
})()"""


def main() -> int:
    chrome_path = pdf_export._find_chrome()
    if not chrome_path:
        report(False, "Chrome availability", "Chrome/Chromium not found")
        print(f"PASS={PASS} FAIL={FAIL}")
        return 1
    print("Phase 25 — note-type cues and OS contrast modes V1-V3")
    server = chrome = None
    try:
        with tempfile.TemporaryDirectory(prefix="dabarat-p25-",
                                         ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            doc = work / "notes.md"
            doc.write_text("# Notes\n\n" + "\n\n".join(
                f"A passage marked {t} here." for t in TYPES) + "\n", encoding="utf-8")
            (work / "notes.md.annotations.json").write_text(json.dumps({
                "version": 1, "annotations": [
                    {"id": t, "anchor": {"text": f"passage marked {t}", "heading": "", "offset": 0},
                     "author": {"name": "p25", "type": "human"},
                     "created": "2026-12-02T00:00:00+00:00", "body": "note",
                     "type": t, "resolved": False, "replies": []}
                    for t in TYPES]}), encoding="utf-8")

            port = pdf_export._find_free_port()
            dbg = pdf_export._find_free_port()
            server = subprocess.Popen(
                [sys.executable, "-u", "-c", launch_code(work, work / "instances", None),
                 str(doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")
            chrome = subprocess.Popen(
                [chrome_path, "--headless=new", f"--remote-debugging-port={dbg}",
                 f"--user-data-dir={work / 'profile'}", "--disable-gpu", "--no-first-run",
                 "--no-default-browser-check", "--disable-extensions",
                 "--window-size=1200,800", base],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            b = Browser(dbg)
            b.wait("document.readyState === 'complete' && "
                   "document.querySelectorAll('mark.annotation-highlight').length === 5", timeout=30)

            b = Session(dbg)   # held open from here on, so emulated media persists
            # Theme changes animate colors: switch transitions off so computed
            # values are final when read.
            b.evaluate("(() => { const s = document.createElement('style'); "
                       "s.textContent = '* { transition: none !important; }'; "
                       "document.head.appendChild(s); })()")

            def set_theme(t):
                b.evaluate(f"document.documentElement.setAttribute('data-theme', {t!r})")

            def emulate(features):
                b.call("Emulation.setEmulatedMedia", {"features": features})

            # V1 five styles, five inks, a wash each — every theme
            bad = []
            for t in THEMES:
                set_theme(t)
                marks = b.evaluate(READ_MARKS)
                styles = {m["style"] for m in marks.values()}
                inks = {m["ink"] for m in marks.values()}
                washed = all(m["wash"] not in ("rgba(0, 0, 0, 0)", "transparent")
                             and "underline" in m["line"] for m in marks.values())
                if not (len(marks) == 5 and len(styles) == 5 and len(inks) == 5 and washed):
                    bad.append(f"{t}: styles={len(styles)} inks={len(inks)} washed={washed}")
            report(not bad, "V1 five underline styles and five inks per theme, each on a wash",
                   "; ".join(bad) or f"{len(THEMES)}/{len(THEMES)} themes")

            # V2 prefers-contrast: more
            set_theme("latte")
            before = b.evaluate(READ_INK)
            emulate([{"name": "prefers-contrast", "value": "more"}])
            bad, applied = [], None
            for t in THEMES:
                set_theme(t)
                r = b.evaluate(READ_INK)
                applied = r["more"]
                if not (r["more"] and r["text"] == r["strong"] and r["whisper"] == r["sub0"]):
                    bad.append(f"{t}: {json.dumps(r)}")
            report(not bad and not before["more"] and before["text"] != before["strong"],
                   "V2 more-contrast swaps body ink to --text-strong and whisper to subtext0",
                   "; ".join(bad[:2]) or f"{len(THEMES)}/{len(THEMES)} themes (emulated={applied}, latte default {before['text']})")

            # V3 forced colors
            emulate([{"name": "forced-colors", "value": "active"}])
            set_theme("mocha")
            r = b.evaluate(READ_INK)
            marks = b.evaluate(READ_MARKS)
            ok = r["forced"] and all(
                m["wash"] not in ("rgba(0, 0, 0, 0)", "transparent") and "underline" in m["line"]
                for m in marks.values()) and len({m["wash"] for m in marks.values()}) == 1 \
                and len(marks) == 5 and len({m["style"] for m in marks.values()}) == 5
            report(ok, "V3 forced colors keeps one system-color highlight and five underline styles",
                   f"forced={r['forced']} washes={sorted({m['wash'] for m in marks.values()})} "
                   f"styles={sorted(m['style'] for m in marks.values())}")
            emulate([])
    finally:
        for proc in (chrome, server):
            if proc:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    print(f"PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
