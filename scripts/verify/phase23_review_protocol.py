#!/usr/bin/env python3
"""Phase 23 verification — Phase 4 review protocol (4e).

Guards every exit code and lifecycle rule in plan 001:
- V1: Exit 0 (Approve), /api/tabs activate + reviewPending flags, heartbeat ack.
- V2: Exit 3 (Approve with notes), 400 validation when empty.
- V3: Exit 2 (Changes requested), 400 validation when empty, feedback on stdout AND stderr.
- V4: Exit 4 (Dismissed) on tab close (/api/close) and pagehide beacon (/api/review/dismiss).
- V5: Exit 5 (--timeout reached).
- V6: Exit 6 (Superseded by a newer review of the same file).
- V7: Exit 1 (Error — missing file).
- V8: Agent killed mid-review -> verdict chosen afterwards saves to sidecar reviews[]
      and is returned by a later `dabarat --feedback`.
- V9: Tab under pending review is exempt from auto-tab eviction.
- V10: With no server running, `--review --wait` starts a detached server automatically
       and leaves it running after verdict.

Private stores only; ~/.dabarat is never touched.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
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


def cli_env(inst_dir: Path, work: Path) -> dict:
    env = os.environ.copy()
    env["DABARAT_INSTANCE_DIR"] = str(inst_dir)
    env["DABARAT_NO_BROWSER"] = "1"
    return env


def wait_pending_token(base: str, filepath: Path, timeout: float = 8.0, exclude: set | None = None):
    exclude = exclude or set()
    target = os.path.realpath(str(filepath))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st, tabs = http_json(base + "/api/tabs")
        if st == 200 and isinstance(tabs, list):
            for t in tabs:
                if (os.path.realpath(t.get("filepath", "")) == target
                        and t.get("reviewPending")
                        and t.get("reviewToken")
                        and t["reviewToken"] not in exclude):
                    return t
        time.sleep(0.08)
    return None


def main() -> int:
    server = None
    detached_port = None
    try:
        port = pdf_export._find_free_port()
        port_detached = pdf_export._find_free_port()
    except Exception as exc:
        report(False, "Harness setup/runtime", str(exc))
        print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
        return 1

    print("Phase 23 — Phase 4 review protocol (4e) V1-V10")
    try:
        with tempfile.TemporaryDirectory(
                prefix="dabarat-p23-", ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            inst_dir = work / "instances"
            inst_dir.mkdir()
            doc = work / "review-target.md"
            doc.write_text("# Plan\n\nParagraph for review.\n", encoding="utf-8")
            env = cli_env(inst_dir, work)

            server = subprocess.Popen(
                [sys.executable, "-u", "-c", launch_code(work, inst_dir, None),
                 str(doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")

            # ── V1: Exit 0 (Approve) + /api/tabs activate/reviewPending + heartbeat ──
            p1 = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            tab_info = wait_pending_token(base, doc)
            token1 = tab_info["reviewToken"] if tab_info else None
            act_before = tab_info.get("activate") if tab_info else False
            if token1:
                http_json(base + "/api/review/heartbeat", {"token": token1})
                _, tabs_after_hb = http_json(base + "/api/tabs")
                t_after_hb = next((t for t in tabs_after_hb if t.get("reviewToken") == token1), None)
                act_after = bool(t_after_hb.get("activate", False)) if t_after_hb else True
                http_json(base + "/api/review/verdict", {
                    "token": token1, "verdict": "approved", "summary": "Looks great.",
                })
            else:
                act_after = True
            out1, err1 = p1.communicate(timeout=10)
            first1 = out1.splitlines()[0] if out1.splitlines() else ""
            # Server must still be alive
            st_alive, _ = http_json(base + "/api/tabs")
            report(p1.returncode == 0 and first1 == "verdict: approved"
                   and act_before is True and act_after is False and st_alive == 200,
                   "V1 Exit 0 (approved), activate flag cleared on heartbeat, window stays open",
                   f"rc={p1.returncode} first={first1!r} act={act_before}->{act_after}")

            # ── V2: Exit 3 (Approve with notes) + empty validation ──
            p2 = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti2 = wait_pending_token(base, doc, exclude={token1} if token1 else set())
            token2 = ti2["reviewToken"] if ti2 else None
            st_bad2 = 0
            if token2:
                # 0 notes and no summary -> 400
                st_bad2, _ = http_json(base + "/api/review/verdict", {
                    "token": token2, "verdict": "approved-with-notes", "summary": "",
                })
                http_json(base + "/api/annotate", {
                    "tab": ti2["id"],
                    "anchor": {"text": "Paragraph for review.", "heading": "", "offset": 0},
                    "author": {"name": "Tom", "type": "human"},
                    "body": "Minor nit here.", "type": "comment",
                })
                http_json(base + "/api/review/verdict", {
                    "token": token2, "verdict": "approved-with-notes",
                })
            out2, err2 = p2.communicate(timeout=10)
            first2 = out2.splitlines()[0] if out2.splitlines() else ""
            report(st_bad2 == 400 and p2.returncode == 3
                   and first2 == "verdict: approved-with-notes"
                   and "Minor nit here." in out2,
                   "V2 Exit 3 (approved-with-notes) with validation and notes on stdout",
                   f"bad={st_bad2} rc={p2.returncode} first={first2!r}")

            # ── V3: Exit 2 (Changes requested) -> validation + stdout AND stderr ──
            # First resolve existing note so we can test empty changes-requested validation
            _, cur_anns = http_json(f"{base}/api/annotations?tab={ti2['id']}" if ti2 else base + "/api/tabs")
            for a in (cur_anns.get("annotations", []) if isinstance(cur_anns, dict) else []):
                http_json(base + "/api/resolve", {"tab": ti2["id"], "id": a["id"]})

            p3 = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti3 = wait_pending_token(base, doc, exclude={token1, token2})
            token3 = ti3["reviewToken"] if ti3 else None
            st_bad3 = 0
            if token3:
                st_bad3, _ = http_json(base + "/api/review/verdict", {
                    "token": token3, "verdict": "changes-requested", "summary": "   ",
                })
                http_json(base + "/api/annotate", {
                    "tab": ti3["id"],
                    "anchor": {"text": "Paragraph for review.", "heading": "", "offset": 0},
                    "author": {"name": "Tom", "type": "human"},
                    "body": "Fix the defaults.", "type": "suggestion",
                })
                http_json(base + "/api/review/verdict", {
                    "token": token3, "verdict": "changes-requested",
                    "summary": "Defaults need work.",
                })
            out3, err3 = p3.communicate(timeout=10)
            first3 = out3.splitlines()[0] if out3.splitlines() else ""
            report(st_bad3 == 400 and p3.returncode == 2
                   and first3 == "verdict: changes-requested"
                   and "Fix the defaults." in out3
                   and "verdict: changes-requested" in err3
                   and "Fix the defaults." in err3,
                   "V3 Exit 2 (changes-requested) validates non-empty and prints feedback to stdout & stderr",
                   f"bad={st_bad3} rc={p3.returncode} in_out={'Fix the defaults.' in out3} in_err={'Fix the defaults.' in err3}")

            # ── V4: Exit 4 (Dismissed) via beacon AND via /api/close (stdout empty) ──
            p4a = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti4a = wait_pending_token(base, doc, exclude={token1, token2, token3})
            if ti4a:
                http_json(base + "/api/review/dismiss", {"token": ti4a["reviewToken"]})
            out4a, _ = p4a.communicate(timeout=10)

            p4b = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti4b = wait_pending_token(base, doc, exclude={token1, token2, token3, ti4a["reviewToken"] if ti4a else ""})
            if ti4b:
                http_json(base + "/api/close", {"id": ti4b["id"]})
            out4b, _ = p4b.communicate(timeout=10)
            report(p4a.returncode == 4 and p4b.returncode == 4 and out4a == "" and out4b == "",
                   "V4 Exit 4 (dismissed) on /api/review/dismiss beacon and /api/close with empty stdout",
                   f"beacon_rc={p4a.returncode} close_rc={p4b.returncode} out={len(out4a)}/{len(out4b)}")

            # ── V5: Exit 5 (--timeout, stdout empty) ──
            t0 = time.monotonic()
            r5 = subprocess.run(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait", "--timeout", "0.6"],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
            dt5 = time.monotonic() - t0
            report(r5.returncode == 5 and r5.stdout == "" and 0.4 <= dt5 < 4.0,
                   "V5 Exit 5 when --timeout expires (stdout empty)",
                   f"rc={r5.returncode} elapsed={dt5:.2f}s out={r5.stdout!r}")

            # ── V6: Exit 6 (Superseded by newer review of same file, stdout empty) ──
            p6a = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti6a = wait_pending_token(base, doc)
            p6b = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti6b = wait_pending_token(base, doc, exclude={ti6a["reviewToken"]} if ti6a else set())
            out6a, _ = p6a.communicate(timeout=10)
            if ti6b:
                http_json(base + "/api/review/verdict", {
                    "token": ti6b["reviewToken"], "verdict": "approved",
                })
            p6b.communicate(timeout=10)
            report(p6a.returncode == 6 and out6a == "" and p6b.returncode == 0,
                   "V6 Exit 6 when superseded by a newer review of the same file (stdout empty)",
                   f"old_rc={p6a.returncode} new_rc={p6b.returncode} out6a={out6a!r}")

            # ── V7: Exit 1 (Error — missing file) ──
            r7 = subprocess.run(
                [sys.executable, "-m", "dabarat", "--review", str(work / "missing.md"), "--wait"],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
            report(r7.returncode == 1 and r7.stdout == "" and bool(r7.stderr.strip()),
                   "V7 Exit 1 on error with empty stdout and stderr diagnostic",
                   f"rc={r7.returncode} stdout={r7.stdout!r}")

            # ── V8: Agent SIGKILL'd mid-review -> reviewPending clears, later verdict still persists ──
            p8 = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti8 = wait_pending_token(base, doc)
            token8 = ti8["reviewToken"] if ti8 else None
            # Give the CLI a moment to enter /api/review/wait before abrupt SIGKILL
            time.sleep(0.25)
            p8.send_signal(signal.SIGKILL)
            p8.communicate(timeout=10)
            # Poll /api/tabs up to 3s for abrupt-EOF detach to clear reviewPending
            cleared = False
            dl_cl = time.monotonic() + 3.0
            while time.monotonic() < dl_cl:
                _, t_now = http_json(base + "/api/tabs")
                t_doc = next((t for t in t_now if os.path.realpath(t.get("filepath", "")) == os.path.realpath(str(doc))), {})
                if not t_doc.get("reviewPending"):
                    cleared = True
                    break
                time.sleep(0.1)
            # Reader submits verdict AFTER agent died
            st_v8 = 0
            if token8:
                st_v8, _ = http_json(base + "/api/review/verdict", {
                    "token": token8,
                    "verdict": "changes-requested",
                    "summary": "Chosen after agent exited.",
                })
            r8_fb = subprocess.run(
                [sys.executable, "-m", "dabarat", "--feedback", str(doc)],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
            report(cleared and st_v8 == 200
                   and r8_fb.returncode == 0
                   and r8_fb.stdout.startswith("verdict: changes-requested\n")
                   and "Chosen after agent exited." in r8_fb.stdout,
                   "V8 SIGKILL'd agent clears reviewPending; later verdict still persists for --feedback",
                   f"cleared={cleared} verdict_st={st_v8} fb_first={r8_fb.stdout.splitlines()[0] if r8_fb.stdout else ''!r}")

            # ── V9: Tab under review exempt from auto-tab eviction (and older auto-0 IS evicted) ──
            evict_doc = work / "evict-protected.md"
            evict_doc.write_text("# Protected\n", encoding="utf-8")
            http_json(base + "/api/add", {"filepath": str(evict_doc), "auto": True})
            st_rs, rs_data = http_json(base + "/api/review/start", {"filepath": str(evict_doc)})
            # Push 35 auto tabs to exceed MAX_AUTO_TABS (30)
            for i in range(35):
                af = work / f"auto-{i}.md"
                af.write_text(f"# Auto {i}\n", encoding="utf-8")
                http_json(base + "/api/add", {"filepath": str(af), "auto": True})
            _, tabs_after_evict = http_json(base + "/api/tabs")
            paths_after = {os.path.realpath(t["filepath"]) for t in tabs_after_evict}
            if rs_data.get("token"):
                http_json(base + "/api/review/dismiss", {"token": rs_data["token"]})
            auto0_evicted = os.path.realpath(str(work / "auto-0.md")) not in paths_after
            report(st_rs == 200 and os.path.realpath(str(evict_doc)) in paths_after and auto0_evicted,
                   "V9 tab with pending review is exempt from auto-tab eviction while auto-0 is evicted",
                   f"protected_open={os.path.realpath(str(evict_doc)) in paths_after} auto0_evicted={auto0_evicted}")

            # ── V10 (Integration Scenario #3): No server -> detached launch, 2 notes, changes-requested -> exit 2 ──
            iso_inst = work / "isolated_instances"
            iso_inst.mkdir()
            iso_env = cli_env(iso_inst, work)
            iso_env["DABARAT_DEFAULT_PORT"] = str(port_detached)
            scen3_doc = work / "scen3-plan.md"
            scen3_doc.write_text(
                "# Integration Scenario 3\n\n"
                "## Section Alpha\n\n"
                "Alpha sentence needing a fix.\n\n"
                "## Section Beta\n\n"
                "Beta sentence with a question.\n",
                encoding="utf-8",
            )
            p10 = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(scen3_doc), "--wait"],
                cwd=ROOT, env=iso_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            base_det = f"http://127.0.0.1:{port_detached}"
            det_ready = False
            try:
                wait_http(base_det + "/api/tabs", timeout=10.0)
                det_ready = True
                detached_port = port_detached
            except Exception:
                det_ready = False
            ti10 = wait_pending_token(base_det, scen3_doc) if det_ready else None
            if ti10:
                http_json(base_det + "/api/annotate", {
                    "tab": ti10["id"],
                    "anchor": {"text": "Alpha sentence needing a fix.", "heading": "Section Alpha", "offset": 0},
                    "author": {"name": "Tom", "type": "human"},
                    "body": "Rewrite alpha cleanly.", "type": "suggestion",
                })
                http_json(base_det + "/api/annotate", {
                    "tab": ti10["id"],
                    "anchor": {"text": "Beta sentence with a question.", "heading": "Section Beta", "offset": 0},
                    "author": {"name": "Tom", "type": "human"},
                    "body": "Clarify beta?", "type": "question",
                })
                http_json(base_det + "/api/review/verdict", {
                    "token": ti10["reviewToken"],
                    "verdict": "changes-requested",
                    "summary": "Two items to address.",
                })
            out10, err10 = p10.communicate(timeout=12)
            st_still, _ = http_json(base_det + "/api/tabs") if det_ready else (0, {})
            report(det_ready and p10.returncode == 2
                   and out10.startswith("verdict: changes-requested\n")
                   and "Rewrite alpha cleanly." in out10 and "Clarify beta?" in out10
                   and "line 5" in out10 and "line 9" in out10
                   and "Rewrite alpha cleanly." in err10 and "Clarify beta?" in err10
                   and st_still == 200,
                   "V10 (Integration #3) cold --review --wait launches server, returns exit 2 with 2 notes & line spans, server stays open",
                   f"det_ready={det_ready} rc={p10.returncode} still_alive={st_still == 200}")

            # ── V11: Double-submit verdict -> 409; rename during review + tab-only verdict wakes waiter ──
            ren_rev_doc = work / "rename-during-review.md"
            ren_rev_doc.write_text("# Rename During Review\n\nBody text.\n", encoding="utf-8")
            p11 = subprocess.Popen(
                [sys.executable, "-m", "dabarat", "--review", str(ren_rev_doc), "--wait"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ti11 = wait_pending_token(base, ren_rev_doc)
            tok11 = ti11["reviewToken"] if ti11 else None
            st_ren11 = st_v11 = st_dup11 = 0
            if ti11:
                st_ren11, _ = http_json(base + "/api/rename", {"tab": ti11["id"], "name": "renamed-mid-review"})
                # Submit verdict by tab id ONLY (no token!)
                st_v11, _ = http_json(base + "/api/review/verdict", {
                    "tab": ti11["id"], "verdict": "approved",
                })
                # Second verdict for same token must 409
                st_dup11, _ = http_json(base + "/api/review/verdict", {
                    "token": tok11, "verdict": "approved",
                })
            out11, _ = p11.communicate(timeout=10)
            report(st_ren11 == 200 and st_v11 == 200 and st_dup11 == 409
                   and p11.returncode == 0
                   and out11.startswith("verdict: approved\n")
                   and "renamed-mid-review.md" in out11,
                   "V11 rename mid-review + tab-only verdict wakes waiter on new path; double-submit returns 409",
                   f"ren={st_ren11} v1={st_v11} dup={st_dup11} rc={p11.returncode}")

    except Exception as exc:
        report(False, "Harness setup/runtime", repr(exc))
    finally:
        if detached_port is not None:
            try:
                http_json(f"http://127.0.0.1:{detached_port}/api/shutdown", {})
            except Exception:
                pass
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
