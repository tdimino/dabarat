#!/usr/bin/env python3
"""Phase 19 verification — a note is removed only by an explicit delete (V1-V5).

Anchors are captured from the rendered page, so anchor text and raw
markdown disagree wherever the passage carries inline syntax, and they
disagree by design once the passage is rewritten. A note the server can
no longer find in the source must stay in the sidecar; placing it, or
showing it as unanchored, is the client's job.

Private stores via phase12's launch_code; the user's ~/.dabarat is never
touched. No Chrome needed.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from dabarat import pdf_export                                    # noqa: E402
from phase12_instances_tabs import (                              # noqa: E402
    http_json, launch_code, report, wait_http)
import phase12_instances_tabs as p12                              # noqa: E402

PLAIN = "A plain passage with no markup at all."
# What the reader selects on the rendered page for the INLINE source line
INLINE_SRC = "The **server** resolves [relative paths](https://example.com) against the first tab."
INLINE_RENDERED = "The server resolves relative paths against the first tab."
REWRITE = "This sentence will be reworded by an agent."
REMOVE = "This sentence will be removed outright."


def document(*passages: str, tail: str = "") -> str:
    return "# Alpha\n\n" + "\n\n".join(passages) + "\n" + tail


def main() -> int:
    server = None
    try:
        port = pdf_export._find_free_port()
    except Exception as exc:
        report(False, "Harness setup/runtime", str(exc))
        print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
        return 1

    print("Phase 19 — notes survive everything but an explicit delete V1-V5")
    try:
        with tempfile.TemporaryDirectory(
                prefix="dabarat-p19-", ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            doc = work / "alpha.md"
            doc.write_text(document(PLAIN, INLINE_SRC, REWRITE, REMOVE), encoding="utf-8")

            server = subprocess.Popen(
                [sys.executable, "-u", "-c", launch_code(work, work / "instances", None),
                 str(doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")
            _, tab_list = http_json(base + "/api/tabs")
            tab_id = tab_list[0]["id"]

            def annotate(text: str, body: str) -> None:
                status, data = http_json(base + "/api/annotate", {
                    "tab": tab_id,
                    "anchor": {"text": text, "heading": "", "offset": 0},
                    "author": {"name": "harness", "type": "human"},
                    "body": body, "type": "comment"})
                if status != 200 or not data.get("ok"):
                    raise RuntimeError(f"annotate failed: {status} {data}")

            def bodies_after(new_source: str) -> dict:
                """Rewrite the file, let the poll see it, return {body: id}."""
                doc.write_text(new_source, encoding="utf-8")
                http_json(f"{base}/api/content?tab={tab_id}")   # refresh + mark dirty
                _, fetched = http_json(f"{base}/api/annotations?tab={tab_id}")
                return {a["body"]: a["id"] for a in fetched.get("annotations", [])}

            annotate(PLAIN, "plain")
            annotate(INLINE_RENDERED, "inline")
            annotate(REWRITE, "rewrite")
            annotate(REMOVE, "remove")

            # V1 + V2: an edit elsewhere in the file touches neither passage
            got = bodies_after(document(PLAIN, INLINE_SRC, REWRITE, REMOVE,
                                        tail="\nAn unrelated paragraph appended later.\n"))
            report("plain" in got,
                   "V1 note on plain text survives an unrelated edit",
                   f"kept={sorted(got)}")
            report("inline" in got,
                   "V2 note on text with bold and a link survives an unrelated edit",
                   f"kept={sorted(got)}")

            # V3: the annotated sentence is reworded
            got = bodies_after(document(PLAIN, INLINE_SRC,
                                        "An agent has reworded this sentence.", REMOVE))
            report("rewrite" in got,
                   "V3 note survives its passage being reworded",
                   f"kept={sorted(got)}")

            # V4: the annotated sentence is gone
            got = bodies_after(document(PLAIN, INLINE_SRC,
                                        "An agent has reworded this sentence."))
            report("remove" in got,
                   "V4 note survives its passage being removed",
                   f"kept={sorted(got)}")

            # V5: an explicit delete still removes exactly one note
            before = len(got)
            deleted_id = got.get("plain")
            if deleted_id:
                http_json(base + "/api/delete-annotation", {"tab": tab_id, "id": deleted_id})
            _, fetched = http_json(f"{base}/api/annotations?tab={tab_id}")
            left = [a["body"] for a in fetched.get("annotations", [])]
            report("plain" in got and "plain" not in left and len(left) == before - 1,
                   "V5 explicit delete removes that note and no other",
                   f"before={before} after={sorted(left)}")

            # V6 (4c): a stale anchor patch from another window cannot resurrect a deleted note
            _, cinfo = http_json(f"{base}/api/content?tab={tab_id}")
            cur_key = cinfo.get("changeKey", "")
            st_patch, patch_res = http_json(base + "/api/annotations/patch", {
                "tab": tab_id,
                "changeKey": cur_key,
                "patches": {deleted_id: {"pos": 10, "lines": [3, 3], "linesKey": cur_key}},
            })
            _, fetched2 = http_json(f"{base}/api/annotations?tab={tab_id}")
            ids2 = [a["id"] for a in fetched2.get("annotations", [])]
            report(st_patch == 200 and deleted_id not in ids2 and patch_res.get("skipped") == 1,
                   "V6 stale anchor patch cannot restore a deleted note",
                   f"status={st_patch} res={patch_res} present={deleted_id in ids2}")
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
