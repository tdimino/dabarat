#!/usr/bin/env python3
"""Phase 21 verification — Phase 2 client storage (2c, 4b, 4c).

Guards:
- V1 (2c): `single_keys` whitelisted in GET/POST /api/config (boolean validation,
  persisted to config.json, injected into window.DABARAT_CONFIG.singleKeys).
- V2 (4b): Last-shown version baseline per window + file via GET/POST /api/baseline,
  backed by SQLite version store (survives rename and tracks per-window independently).
- V3 (4c): Anchor v2 fields stored verbatim on POST /api/annotate; v1 anchors remain valid.
- V4 (4c): POST /api/annotations/patch updates pos/lines/linesKey/placedText under lock,
  NEVER rewrites anchor.text, rejects stale changeKey with 409, skips deleted note ids
  (cannot resurrect deleted notes), and does NOT write the sidecar on a no-op patch.

Private stores only; ~/.dabarat is never touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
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


def http_text(url: str, timeout: float = 10.0):
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", errors="replace")


def launch_with_config(work: Path) -> str:
    base = launch_code(work, work / "instances", None)
    inject = (
        "import dabarat.server as srv\n"
        f"srv._CONFIG_PATH = {str(work / 'config.json')!r}\n"
    )
    assert "m.cmd_serve(sys.argv)" in base
    return base.replace("m.cmd_serve(sys.argv)", inject + "m.cmd_serve(sys.argv)")


def main() -> int:
    server = None
    try:
        port = pdf_export._find_free_port()
    except Exception as exc:
        report(False, "Harness setup/runtime", str(exc))
        print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
        return 1

    print("Phase 21 — Phase 2 client storage (2c, 4b, 4c)")
    try:
        with tempfile.TemporaryDirectory(
                prefix="dabarat-p21-", ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            doc = work / "doc.md"
            doc.write_text("# Doc\n\nOriginal paragraph one.\n\nParagraph two.\n", encoding="utf-8")
            sidecar = Path(str(doc) + ".annotations.json")

            server = subprocess.Popen(
                [sys.executable, "-u", "-c", launch_with_config(work),
                 str(doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")
            _, tab_list = http_json(base + "/api/tabs")
            tab_id = tab_list[0]["id"]

            # ── V1 (2c): single_keys default true, whitelist, null/type validation, shell injection ──
            _, cfg_default = http_json(base + "/api/config")
            _, shell_default = http_text(base + "/")
            st_bad, _ = http_json(base + "/api/config", {"single_keys": "yes"})
            st_null1, _ = http_json(base + "/api/config", {"single_keys": None})
            st_null2, _ = http_json(base + "/api/config", {"justify": None})
            st_set, _ = http_json(base + "/api/config", {"single_keys": False})
            _, cfg = http_json(base + "/api/config")
            _, shell = http_text(base + "/")
            report(cfg_default.get("single_keys", True) is True
                   and "singleKeys: true" in shell_default
                   and st_bad == 400 and st_null1 == 400 and st_null2 == 400
                   and st_set == 200
                   and cfg.get("single_keys") is False
                   and "singleKeys: false" in shell,
                   "V1 (2c) single_keys defaults true in shell, rejects non-bool/null, persists & injects in shell",
                   f"def_cfg={cfg_default} bad={st_bad}/{st_null1}/{st_null2} set={st_set} cfg={cfg}")

            # ── V2 (4b): Last-shown version baseline per window + file (survives rename) ──
            _, b_empty = http_json(f"{base}/api/baseline?tab={tab_id}")
            st_bset, b_set = http_json(base + "/api/baseline", {"tab": tab_id})
            v1_hash = b_set.get("hash")
            # Edit the file externally and refresh so a newer version exists
            doc.write_text("# Doc\n\nRevised paragraph one.\n\nParagraph two.\n", encoding="utf-8")
            _, content_resp = http_json(f"{base}/api/content?tab={tab_id}")
            cur_key = content_resp.get("changeKey")
            _, b_got = http_json(f"{base}/api/baseline?tab={tab_id}")
            # A second window key starts with no baseline of its own
            _, b_win2 = http_json(f"{base}/api/baseline?tab={tab_id}&window=win-other")
            # Rename file via /api/rename and verify baseline survives rename!
            st_ren, _ = http_json(base + "/api/rename", {"tab": tab_id, "name": "doc-renamed"})
            _, b_after_ren = http_json(f"{base}/api/baseline?tab={tab_id}")
            # Rename back so remaining checks use `doc` / `sidecar`
            http_json(base + "/api/rename", {"tab": tab_id, "name": "doc"})
            _, content_resp2 = http_json(f"{base}/api/content?tab={tab_id}")
            cur_key = content_resp2.get("changeKey")
            report(b_empty.get("hash") is None
                   and st_bset == 200 and bool(v1_hash)
                   and b_got.get("hash") == v1_hash
                   and "Original paragraph one." in (b_got.get("content") or "")
                   and b_win2.get("hash") is None
                   and st_ren == 200
                   and b_after_ren.get("hash") == v1_hash
                   and "Original paragraph one." in (b_after_ren.get("content") or ""),
                   "V2 (4b) /api/baseline records & serves last-shown version per window and survives rename",
                   f"v1={v1_hash} got={b_got.get('hash')} after_ren={b_after_ren.get('hash')} win2={b_win2.get('hash')}")

            # ── V3 (4c): Anchor v2 schema preserved alongside v1 ──
            v2_anchor = {
                "v": 2,
                "text": "Revised paragraph one.",
                "prefix": "# Doc\n\n",
                "suffix": "\n\nParagraph two.",
                "headingText": "Doc",
                "pos": 7,
                "lines": [3, 3],
                "linesKey": cur_key,
                "placedText": None,
            }
            st_a1, a1 = http_json(base + "/api/annotate", {
                "tab": tab_id, "anchor": v2_anchor,
                "author": {"name": "Tom", "type": "human"},
                "body": "v2 note", "type": "comment",
            })
            st_a2, a2 = http_json(base + "/api/annotate", {
                "tab": tab_id,
                "anchor": {"text": "Paragraph two.", "heading": "", "offset": 0},
                "author": {"name": "Claude", "type": "ai"},
                "body": "v1 note", "type": "suggestion",
            })
            _, anns = http_json(f"{base}/api/annotations?tab={tab_id}")
            by_id = {a["id"]: a for a in anns.get("annotations", [])}
            id1, id2 = a1.get("id"), a2.get("id")
            stored_v2 = by_id.get(id1, {}).get("anchor", {})
            report(st_a1 == 200 and st_a2 == 200
                   and stored_v2 == v2_anchor
                   and by_id.get(id2, {}).get("anchor", {}).get("text") == "Paragraph two.",
                   "V3 (4c) anchor v2 fields stored verbatim alongside v1",
                   f"stored_v2_keys={sorted(stored_v2)}")

            # ── V4 (4c): Patch-by-id rules (update, text immutable, stale key 409, no-resurrect, no-op no write) ──
            # 4a: Stale changeKey rejected with 409
            st_stale, d_stale = http_json(base + "/api/annotations/patch", {
                "tab": tab_id,
                "changeKey": "0:0",
                "patches": {id1: {"pos": 99}},
            })
            # 4b: Delete id2, then patch both id1 (attempting to mutate text!) and deleted id2
            http_json(base + "/api/delete-annotation", {"tab": tab_id, "id": id2})
            st_patch, d_patch = http_json(base + "/api/annotations/patch", {
                "tab": tab_id,
                "changeKey": cur_key,
                "patches": {
                    id1: {
                        "text": "ATTEMPTED OVERWRITE",
                        "pos": 12,
                        "lines": [3, 4],
                        "linesKey": cur_key,
                        "placedText": "Revised paragraph one (fuzzy)",
                    },
                    id2: {"pos": 44, "lines": [5, 5], "linesKey": cur_key},
                },
            })
            _, after_p = http_json(f"{base}/api/annotations?tab={tab_id}")
            after_ids = [a["id"] for a in after_p.get("annotations", [])]
            patched_anc = next((a["anchor"] for a in after_p.get("annotations", []) if a["id"] == id1), {})

            # 4c: Identical no-op patch must NOT rewrite sidecar
            before_mtime = sidecar.stat().st_mtime_ns
            time.sleep(0.05)
            st_noop, d_noop = http_json(base + "/api/annotations/patch", {
                "tab": tab_id,
                "changeKey": cur_key,
                "patches": {
                    id1: {
                        "pos": 12,
                        "lines": [3, 4],
                        "linesKey": cur_key,
                        "placedText": "Revised paragraph one (fuzzy)",
                    },
                },
            })
            after_mtime = sidecar.stat().st_mtime_ns
            report(st_stale == 409
                   and st_patch == 200 and d_patch.get("updated") == 1 and d_patch.get("skipped") == 1
                   and id2 not in after_ids
                   and patched_anc.get("text") == "Revised paragraph one."
                   and patched_anc.get("pos") == 12
                   and patched_anc.get("lines") == [3, 4]
                   and patched_anc.get("placedText") == "Revised paragraph one (fuzzy)"
                   and st_noop == 200 and d_noop.get("written") is False
                   and after_mtime == before_mtime,
                   "V4 (4c) patch-by-id rejects stale key, skips deleted ids, never rewrites text, no-ops without write",
                   f"stale={st_stale} patch={d_patch} text={patched_anc.get('text')!r} noop_write={after_mtime != before_mtime}")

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
