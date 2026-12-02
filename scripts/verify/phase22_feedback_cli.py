#!/usr/bin/env python3
"""Phase 22 verification — Phase 3 feedback CLI, HTTP parity, and D16 stderr banners.

Guards:
- V1 (4d): `dabarat --feedback file.md` on a file with frontmatter prints
  `verdict: none` on stdout line 1, orders open notes in document order,
  excludes AI notes, and reports line spans matching `sed -n`.
- V2 (4d): After editing the file with no window open, stale spans are marked
  `(as of an earlier version)` and `--json` emits the exact structured schema.
- V3 (4d): `dabarat --reply ID` and `dabarat --resolve ID` update the sidecar
  under the cross-process lock; `GET /api/feedback?tab=` matches CLI output.
- V4 (D16): `cmd_serve` writes startup banners to stderr, keeping stdout empty.

Private stores only; ~/.dabarat is never touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from dabarat import pdf_export                                    # noqa: E402
from phase12_instances_tabs import launch_code, report, wait_http  # noqa: E402
import phase12_instances_tabs as p12                              # noqa: E402


def http_json(url: str, payload=None, timeout: float = 10.0):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Origin"] = url.split("/api/")[0]
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", errors="replace")}


def main() -> int:
    server = None
    try:
        port = pdf_export._find_free_port()
    except Exception as exc:
        report(False, "Harness setup/runtime", str(exc))
        print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
        return 1

    print("Phase 22 — Phase 3 feedback export, --reply/--resolve, and D16 stderr banners")
    try:
        with tempfile.TemporaryDirectory(
                prefix="dabarat-p22-", ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            # Every child here resolves ~/.dabarat and ~/.claude from HOME:
            # point it at the temp dir so the real stores are never written
            (work / "home").mkdir()
            os.environ["HOME"] = str(work / "home")
            doc = work / "plan.md"
            content = (
                "---\n"
                "title: Example Plan\n"
                "status: active\n"
                "---\n"
                "\n"
                "# Example Plan\n"
                "\n"
                "## Weak points\n"
                "\n"
                "The server resolves relative paths\n"
                "against the first tab's folder.\n"
                "\n"
                "## Phases\n"
                "\n"
                "Single-key mode ships behind a setting.\n"
            )
            doc.write_text(content, encoding="utf-8")
            st = doc.stat()
            source_key = f"{st.st_mtime_ns}:{st.st_size}"

            # Lines 10-11 are "The server resolves..." and line 15 is "Single-key mode..."
            sed_10_11 = subprocess.run(
                ["sed", "-n", "10,11p", str(doc)], capture_output=True, text=True
            ).stdout.strip()
            sed_15 = subprocess.run(
                ["sed", "-n", "15p", str(doc)], capture_output=True, text=True
            ).stdout.strip()

            # Write sidecar with notes out of document order + one v1 anchor (no lines) + one AI note
            sidecar = Path(str(doc) + ".annotations.json")
            sidecar.write_text(json.dumps({
                "version": 1,
                "annotations": [
                    {
                        "id": "c71e",
                        "anchor": {
                            "v": 2,
                            "text": "ships behind a setting",
                            "prefix": "Single-key mode ",
                            "suffix": ".",
                            "headingText": "Phases",
                            "pos": 140,
                            "lines": [15, 15],
                            "linesKey": source_key,
                            "placedText": None,
                        },
                        "author": {"name": "Tom", "type": "human"},
                        "created": "2026-12-02T10:00:00+00:00",
                        "body": "Which default?",
                        "type": "question",
                        "resolved": False,
                        "replies": [],
                    },
                    {
                        "id": "v1fb",
                        "anchor": {
                            "text": "Weak points",
                            "heading": "Weak points",
                            "offset": 0,
                        },
                        "author": {"name": "Tom", "type": "human"},
                        "created": "2026-12-02T10:00:15+00:00",
                        "body": "Fallback line span check.",
                        "type": "comment",
                        "resolved": False,
                        "replies": [],
                    },
                    {
                        "id": "a3f9",
                        "anchor": {
                            "v": 2,
                            "text": "against the first tab's folder",
                            "prefix": "The server resolves relative paths\n",
                            "suffix": ".",
                            "headingText": "Weak points",
                            "pos": 60,
                            "lines": [10, 11],
                            "linesKey": source_key,
                            "placedText": None,
                        },
                        "author": {"name": "Tom", "type": "human"},
                        "created": "2026-12-02T10:01:00+00:00",
                        "body": "Resolve against the requesting tab.",
                        "type": "suggestion",
                        "resolved": False,
                        "replies": [],
                    },
                    {
                        "id": "ai01",
                        "anchor": {
                            "v": 2,
                            "text": "Example Plan",
                            "headingText": "Example Plan",
                            "pos": 2,
                            "lines": [6, 6],
                            "linesKey": source_key,
                        },
                        "author": {"name": "Claude", "type": "ai"},
                        "created": "2026-12-02T10:02:00+00:00",
                        "body": "Agent internal note",
                        "type": "comment",
                        "resolved": False,
                        "replies": [],
                    },
                ],
            }, indent=2), encoding="utf-8")

            # ── V1: --feedback markdown format, document order, sed-n (v2 + v1 fallback), AI filter ──
            r1 = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc)],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            r1_ai = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc), "--include-ai"],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            out1 = r1.stdout
            lines1 = out1.splitlines()
            pos_v1fb = out1.find("[v1fb]")
            pos_a3f9 = out1.find("[a3f9]")
            pos_c71e = out1.find("[c71e]")
            sed_8 = subprocess.run(
                ["sed", "-n", "8p", str(doc)], capture_output=True, text=True
            ).stdout.strip()
            report(r1.returncode == 0
                   and bool(lines1) and lines1[0] == "verdict: none"
                   and "3 open notes" in out1
                   and pos_v1fb > 0 and pos_a3f9 > pos_v1fb and pos_c71e > pos_a3f9
                   and "line 8" in out1 and "Weak points" in sed_8
                   and "lines 10–11" in out1 and "against the first tab's folder" in sed_10_11
                   and "line 15" in out1 and "ships behind a setting" in sed_15
                   and "§ Weak points" in out1 and "§ Phases" in out1
                   and "[ai01]" not in out1
                   and "[ai01]" in r1_ai.stdout
                   and "as of an earlier version" not in out1,
                   "V1 (4d) --feedback emits verdict:none, doc order, v1 fallback & v2 sed-n spans, --include-ai",
                   f"rc={r1.returncode} first={lines1[0] if lines1 else ''!r} order={pos_v1fb}<{pos_a3f9}<{pos_c71e}")

            # ── V2: File edited externally -> stale spans, Z vs +00:00 round inference, Summary, --json ──
            # Add a round-1 review with JS `Z` timestamp (before a3f9's +00:00 timestamp -> a3f9 is round 2!)
            sc_data = json.loads(sidecar.read_text(encoding="utf-8"))
            sc_data["reviews"] = [{
                "round": 1,
                "verdict": "changes-requested",
                "summary": "Needs cleanup.",
                "created": "2026-12-02T10:00:30Z",
            }]
            sidecar.write_text(json.dumps(sc_data, indent=2), encoding="utf-8")

            doc.write_text(content + "\nAppended after review.\n", encoding="utf-8")
            r2_md = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc)],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            r2_js = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            try:
                parsed = json.loads(r2_js.stdout)
            except Exception:
                parsed = {}
            req_top = {"verdict", "summary", "file", "sourceKey", "round", "notes"}
            req_note = {"id", "type", "author", "lines", "linesKey", "section", "quote", "comment", "replies"}
            notes = parsed.get("notes") or []
            report(r2_md.returncode == 0
                   and "(as of an earlier version)" in r2_md.stdout
                   and "Summary: Needs cleanup." in r2_md.stdout
                   and "· round 2" in r2_md.stdout
                   and r2_js.returncode == 0
                   and req_top.issubset(parsed.keys())
                   and len(notes) == 3
                   and req_note.issubset(notes[0].keys())
                   and [n["id"] for n in notes] == ["v1fb", "a3f9", "c71e"]
                   and parsed.get("verdict") == "changes-requested"
                   and parsed.get("sourceKey") != source_key,
                   "V2 (4d) stale spans, Summary, ISO-8601 Z/+00:00 round inference, and --json schema",
                   f"md_rc={r2_md.returncode} js_rc={r2_js.returncode} has_r2={'· round 2' in r2_md.stdout}")

            # ── V3: --reply, HTTP /api/feedback parity, --resolve ──
            r_rep = subprocess.run(
                [sys.executable, "-m", "dabarat", "--reply", "c71e", str(doc),
                 "--comment", "Off until 2c lands.", "--author", "Claude"],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            r_fb_after_rep = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc)],
                cwd=ROOT, capture_output=True, text=True, timeout=10)

            # Start server with separate stdout/stderr pipes to test both HTTP parity and D16!
            server = subprocess.Popen(
                [sys.executable, "-u", "-c", launch_code(work, work / "instances", None),
                 str(doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")
            _, tl = http_json(base + "/api/tabs")
            tab_id = tl[0]["id"]
            st_fb, http_fb = http_json(f"{base}/api/feedback?tab={tab_id}")

            r_res = subprocess.run(
                [sys.executable, "-m", "dabarat", "--resolve", "a3f9", str(doc)],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            r_fb_after_res = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            try:
                after_res_notes = json.loads(r_fb_after_res.stdout).get("notes", [])
            except Exception:
                after_res_notes = []

            report(r_rep.returncode == 0
                   and "↳ Claude: Off until 2c lands." in r_fb_after_rep.stdout
                   and st_fb == 200
                   and http_fb.get("markdown", "").strip() == r_fb_after_rep.stdout.strip()
                   and r_res.returncode == 0
                   and [n["id"] for n in after_res_notes] == ["v1fb", "c71e"],
                   "V3 (4d) --reply, --resolve, and GET /api/feedback share one server function",
                   f"rep_rc={r_rep.returncode} http_st={st_fb} res_rc={r_res.returncode} left={[n['id'] for n in after_res_notes]}")

            # ── V4 (D16): cmd_serve banners go to stderr, stdout is completely empty ──
            http_json(base + "/api/shutdown", {})
            stdout_data, stderr_data = server.communicate(timeout=10)
            report(stdout_data == "" and "http://127.0.0.1:" in stderr_data,
                   "V4 (D16) cmd_serve prints banners to stderr, leaving stdout completely clean",
                   f"stdout_len={len(stdout_data)} stderr_has_url={'http://127.0.0.1:' in stderr_data}")

            # ── V5: Flag-value quoting safety (--comment "--review" does not hijack dispatch) ──
            r_flag = subprocess.run(
                [sys.executable, "-m", "dabarat", "--annotate", str(doc),
                 "--text", "Example Plan", "--comment", "--review", "--author", "Tom"],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            r_fb_flag = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=10)
            try:
                flag_notes = json.loads(r_fb_flag.stdout).get("notes", [])
            except Exception:
                flag_notes = []
            report(r_flag.returncode == 0
                   and any(n.get("comment") == "--review" for n in flag_notes),
                   "V5 CLI mode dispatch skips flag values (--comment '--review' does not trigger review mode)",
                   f"rc={r_flag.returncode} comments={[n.get('comment') for n in flag_notes]}")

    except Exception as exc:
        report(False, "Harness setup/runtime", repr(exc))
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()

    print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
    return 0 if p12.FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
