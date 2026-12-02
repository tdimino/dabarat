#!/usr/bin/env python3
"""Phase 20 verification — Phase 1 server integrity (1g, 1b, 1c, 1e, 1i, 1j).

Guards:
- V1a/V1b (1g): Cross-process fcntl.flock sidecar locking under concurrent
  HTTP + CLI --annotate writes, plus bounded timeout failing loudly as 500
  {sidecar: true} rather than proceeding unlocked.
- V2 (1b): GET /api/annotations?include_resolved=1 returns archive; POST
  /api/reopen restores a note and drops duplicate ids.
- V3 (1c): POST /api/add and GET /api/diff resolve relative paths against
  the requesting tab's directory, never the first tab's.
- V4 (1e): Bookmark notes store bookmarkFile, write note id into snippet &
  INDEX.md; deleting removes snippet & INDEX row while leaving legacy pre-1e
  bookmarks untouched; resolve/reopen never touch snippets.
- V5 (1i): GET /api/annotations?since=<changeKey> short-circuits with
  {unchanged: true, changeKey} without re-reading an unchanged sidecar.
- V6 (1j): A ghost tab (file renamed/deleted on disk) refuses sidecar writes
  with 409 {fileMissing: true} and creates no sidecar under the old name.

Private stores only; ~/.dabarat and ~/.claude/bookmarks are never touched.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from dabarat import pdf_export                                    # noqa: E402
from phase12_instances_tabs import (                              # noqa: E402
    launch_code, report, wait_http)
import phase12_instances_tabs as p12                              # noqa: E402
import urllib.error                                               # noqa: E402
import urllib.request                                             # noqa: E402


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


def custom_launch_code(work: Path, bookmarks_dir: Path, lock_timeout: float = 5.0) -> str:
    base = launch_code(work, work / "instances", None)
    # Inject bookmarks_dir and lock_timeout before m.main()
    inject = (
        "import dabarat.bookmarks as bm\n"
        f"bm.BOOKMARKS_DIR = {str(bookmarks_dir)!r}\n"
        f"bm.SNIPPETS_DIR = {str(bookmarks_dir / 'snippets')!r}\n"
        f"bm.INDEX_PATH = {str(bookmarks_dir / 'INDEX.md')!r}\n"
        "import dabarat.annotations as ann_mod\n"
        f"ann_mod.LOCK_TIMEOUT = {lock_timeout!r}\n"
    )
    assert "m.cmd_serve(sys.argv)" in base, "launch_code signature changed"
    return base.replace("m.cmd_serve(sys.argv)", inject + "m.cmd_serve(sys.argv)")


def main() -> int:
    server = None
    server2 = None
    try:
        port = pdf_export._find_free_port()
        port2 = pdf_export._find_free_port()
    except Exception as exc:
        report(False, "Harness setup/runtime", str(exc))
        print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
        return 1

    print("Phase 20 — Phase 1 server integrity (1g, 1b, 1c, 1e, 1i, 1j)")
    try:
        with tempfile.TemporaryDirectory(
                prefix="dabarat-p20-", ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            dir_a = work / "dir_a"
            dir_b = work / "dir_b"
            dir_a.mkdir()
            dir_b.mkdir()
            bm_dir = work / "bookmarks"
            (bm_dir / "snippets").mkdir(parents=True)

            doc_a = dir_a / "alpha.md"
            doc_b = dir_b / "beta.md"
            sib_a = dir_a / "sibling.md"
            sib_b = dir_b / "sibling.md"
            ghost_doc = dir_a / "ghost.md"

            doc_a.write_text("# Alpha\n\n" + "\n\n".join(
                f"alpha line {i}" for i in range(40)) + "\n", encoding="utf-8")
            doc_b.write_text("# Beta\n\nSome beta text here.\n", encoding="utf-8")
            sib_a.write_text("# Sibling A\n\nIn dir A.\n", encoding="utf-8")
            sib_b.write_text("# Sibling B\n\nIn dir B.\n", encoding="utf-8")
            ghost_doc.write_text("# Ghost\n\nWill be renamed away.\n", encoding="utf-8")

            # Launch primary server with doc_a (first tab) and doc_b (second tab)
            server = subprocess.Popen(
                [sys.executable, "-u", "-c", custom_launch_code(work, bm_dir, lock_timeout=5.0),
                 str(doc_a), str(doc_b), str(ghost_doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")
            _, tab_list = http_json(base + "/api/tabs")
            tabs_by_path = {os.path.realpath(t["filepath"]): t["id"] for t in tab_list}
            tab_a = tabs_by_path[os.path.realpath(str(doc_a))]
            tab_b = tabs_by_path[os.path.realpath(str(doc_b))]
            tab_ghost = tabs_by_path[os.path.realpath(str(ghost_doc))]

            # ── V1a (1g): Concurrent HTTP + CLI --annotate writes ──
            errors = []

            def http_writer(i: int):
                try:
                    st, data = http_json(base + "/api/annotate", {
                        "tab": tab_a,
                        "anchor": {"text": f"alpha line {i}", "heading": "", "offset": 0},
                        "author": {"name": "Tom", "type": "human"},
                        "body": f"http-{i}", "type": "comment",
                    })
                    if st != 200 or not data.get("ok"):
                        errors.append(("http", i, st, data))
                except Exception as exc:
                    errors.append(("http", i, repr(exc)))

            def cli_writer(i: int):
                try:
                    res = subprocess.run(
                        [sys.executable, "-m", "dabarat", "--annotate", str(doc_a),
                         "--text", f"alpha line {16 + i}", "--comment", f"cli-{i}",
                         "--author", "Claude", "--type", "suggestion"],
                        cwd=ROOT, capture_output=True, text=True, timeout=15)
                    if res.returncode != 0:
                        errors.append(("cli", i, res.returncode, res.stderr))
                except Exception as exc:
                    errors.append(("cli", i, repr(exc)))

            threads = (
                [threading.Thread(target=http_writer, args=(i,)) for i in range(16)]
                + [threading.Thread(target=cli_writer, args=(i,)) for i in range(16)]
            )
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            _, fetched = http_json(f"{base}/api/annotations?tab={tab_a}")
            bodies = {a["body"] for a in fetched.get("annotations", [])}
            report(not errors and len(bodies) == 32,
                   "V1a (1g) 16 HTTP + 16 CLI --annotate concurrent writes all persist",
                   f"stored={len(bodies)} errors={len(errors)}")

            # ── V1b (1g): Held flock times out loudly (500 sidecar: true) ──
            server2 = subprocess.Popen(
                [sys.executable, "-u", "-c", custom_launch_code(work / "s2", bm_dir, lock_timeout=0.4),
                 str(doc_b), "--port", str(port2), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            base2 = f"http://127.0.0.1:{port2}"
            wait_http(base2 + "/api/tabs")
            _, tl2 = http_json(base2 + "/api/tabs")
            tab_b2 = tl2[0]["id"]

            lock_path = doc_b.parent / f".{doc_b.name}.annotations.lock"
            # Spawn a child process that holds flock on lock_path for 1.2s
            holder = subprocess.Popen(
                [sys.executable, "-c",
                 "import fcntl, os, sys, time\n"
                 f"fd = os.open({str(lock_path)!r}, os.O_CREAT | os.O_RDWR, 0o600)\n"
                 "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                 "print('LOCKED', flush=True)\n"
                 "time.sleep(1.5)\n"
                 "fcntl.flock(fd, fcntl.LOCK_UN)\n"
                 "os.close(fd)\n"],
                stdout=subprocess.PIPE, text=True)
            ready_line = holder.stdout.readline().strip()
            t0 = time.monotonic()
            st_lock, data_lock = http_json(base2 + "/api/annotate", {
                "tab": tab_b2,
                "anchor": {"text": "Some beta text", "heading": "", "offset": 0},
                "author": {"name": "Tom", "type": "human"},
                "body": "should fail on lock timeout", "type": "comment",
            })
            elapsed = time.monotonic() - t0
            holder.wait(timeout=5)
            report(ready_line == "LOCKED" and st_lock == 500 and data_lock.get("sidecar") is True
                   and 0.3 <= elapsed < 2.0,
                   "V1b (1g) held flock fails bounded with 500 sidecar:true (never proceeds unlocked)",
                   f"status={st_lock} sidecar={data_lock.get('sidecar')} elapsed={elapsed:.2f}s")

            # ── V2 (1b): Resolved archive readable + reopen drops duplicate ids ──
            st_c, created = http_json(base + "/api/annotate", {
                "tab": tab_b,
                "anchor": {"text": "Some beta text here.", "heading": "", "offset": 0},
                "author": {"name": "Tom", "type": "human"},
                "body": "resolvable note", "type": "comment",
            })
            ann_id = created.get("id", "")
            http_json(base + "/api/resolve", {"tab": tab_b, "id": ann_id})
            _, with_res = http_json(f"{base}/api/annotations?tab={tab_b}&include_resolved=1")
            res_ids = [a["id"] for a in with_res.get("resolved", [])]
            act_ids = [a["id"] for a in with_res.get("annotations", [])]

            # Inject duplicate into resolved archive to test deduplication on reopen
            res_path = Path(str(doc_b) + ".annotations.resolved.json")
            if res_path.exists():
                arch = json.loads(res_path.read_text(encoding="utf-8"))
                if arch.get("resolved"):
                    arch["resolved"].append(dict(arch["resolved"][0]))
                    res_path.write_text(json.dumps(arch, indent=2), encoding="utf-8")

            st_reopen, reopen_resp = http_json(base + "/api/reopen", {"tab": tab_b, "id": ann_id})
            _, after_reopen = http_json(f"{base}/api/annotations?tab={tab_b}&include_resolved=1")
            reopened_matches = [a for a in after_reopen.get("annotations", []) if a["id"] == ann_id]
            still_resolved = [a for a in after_reopen.get("resolved", []) if a["id"] == ann_id]
            report(st_c == 200 and ann_id in res_ids and ann_id not in act_ids
                   and st_reopen == 200 and reopen_resp.get("ok") is True
                   and len(reopened_matches) == 1
                   and reopened_matches[0].get("resolved") is False
                   and "resolved_at" not in reopened_matches[0]
                   and len(still_resolved) == 0,
                   "V2 (1b) resolved archive readable and /api/reopen restores once, dropping duplicates",
                   f"before_res={res_ids} reopen_st={st_reopen} active={len(reopened_matches)} res_left={len(still_resolved)}")

            # ── V3 (1c): Path resolution uses requesting tab, never first tab ──
            st_add, added = http_json(base + "/api/add", {
                "filepath": "sibling.md",
                "tab": tab_b,
            })
            st_diff, diff_data = http_json(f"{base}/api/diff?tab={tab_b}&against=sibling.md")
            report(st_add == 200 and os.path.realpath(added.get("filepath", "")) == os.path.realpath(str(sib_b))
                   and st_diff == 200 and os.path.realpath(diff_data.get("right_path", "")) == os.path.realpath(str(sib_b)),
                   "V3 (1c) /api/add and /api/diff resolve relative paths against requesting tab",
                   f"add={added.get('filepath')} diff={diff_data.get('right_path')} expected={sib_b}")

            # ── V4 (1e): Bookmark delete removes snippet & INDEX row; legacy untouched ──
            legacy_snip = bm_dir / "snippets" / "2026-01-01-legacy-quote.md"
            legacy_snip.write_text("# Bookmark: Legacy quote\n\nLegacy content\n", encoding="utf-8")
            index_file = bm_dir / "INDEX.md"
            index_file.write_text(
                "# Bookmarked Snippets\n\n"
                "### [2026-01-01] Legacy quote\n"
                "- **Source:** `beta.md` — `/old/beta.md`\n"
                "- **Note:** legacy note\n"
                "- **Author:** Tom | 12:00 UTC\n"
                "- **File:** [`2026-01-01-legacy-quote.md`](snippets/2026-01-01-legacy-quote.md)\n\n"
                "---\n\n",
                encoding="utf-8",
            )
            st_bm, bm_resp = http_json(base + "/api/annotate", {
                "tab": tab_b,
                "anchor": {"text": "Some beta text here.", "heading": "Beta", "offset": 0},
                "author": {"name": "Tom", "type": "human"},
                "body": "Keep this bookmark", "type": "bookmark",
            })
            bm_id = bm_resp.get("id", "")
            _, anns_bm = http_json(f"{base}/api/annotations?tab={tab_b}")
            bm_ann = next((a for a in anns_bm.get("annotations", []) if a["id"] == bm_id), {})
            bm_filename = bm_ann.get("bookmarkFile", "")
            bm_snip_path = (bm_dir / "snippets" / bm_filename) if bm_filename else None
            created_ok = bool(
                st_bm == 200 and bm_filename and bm_snip_path and bm_snip_path.is_file()
                and bm_id in bm_snip_path.read_text(encoding="utf-8")
                and bm_id in index_file.read_text(encoding="utf-8")
            )
            # Resolve + reopen must NOT touch the snippet
            http_json(base + "/api/resolve", {"tab": tab_b, "id": bm_id})
            http_json(base + "/api/reopen", {"tab": tab_b, "id": bm_id})
            kept_on_resolve = bool(bm_snip_path and bm_snip_path.is_file()
                                   and bm_id in index_file.read_text(encoding="utf-8"))
            # Delete MUST remove the new snippet & INDEX row, leaving legacy alone
            http_json(base + "/api/delete-annotation", {"tab": tab_b, "id": bm_id})
            idx_after = index_file.read_text(encoding="utf-8")
            deleted_ok = bool(
                bm_snip_path and not bm_snip_path.exists()
                and bm_id not in idx_after
                and legacy_snip.is_file()
                and "2026-01-01-legacy-quote.md" in idx_after
            )
            # Also verify delimiter-containing quote + null body don't crash or corrupt INDEX.md
            st_bm2, bm2_resp = http_json(base + "/api/annotate", {
                "tab": tab_b,
                "anchor": {"text": "line1\n---\n\nline2", "heading": None, "offset": 0},
                "author": {"name": None, "type": "human"},
                "body": None, "type": "bookmark",
            })
            bm2_id = bm2_resp.get("id", "")
            http_json(base + "/api/delete-annotation", {"tab": tab_b, "id": bm2_id})
            idx_after2 = index_file.read_text(encoding="utf-8")
            delim_ok = (st_bm2 == 200 and bm2_id not in idx_after2
                        and "2026-01-01-legacy-quote.md" in idx_after2)
            report(created_ok and kept_on_resolve and deleted_ok and delim_ok,
                   "V4 (1e) bookmark delete removes snippet & INDEX row; resolve/reopen, legacy & delimiter quotes safe",
                   f"created={created_ok} kept_on_resolve={kept_on_resolve} deleted={deleted_ok} delim={delim_ok}")

            # ── V5 (1i): Annotation poll changeKey short-circuit (active + include_resolved) ──
            _, poll1 = http_json(f"{base}/api/annotations?tab={tab_b}")
            ck1 = poll1.get("changeKey")
            _, poll2 = http_json(f"{base}/api/annotations?tab={tab_b}&since={ck1}")
            # Mutate and verify changeKey moves
            st_bump, bump_resp = http_json(base + "/api/annotate", {
                "tab": tab_b,
                "anchor": {"text": "Some beta text here.", "heading": "", "offset": 0},
                "author": {"name": "Tom", "type": "human"},
                "body": "bump changeKey", "type": "comment",
            })
            _, poll3 = http_json(f"{base}/api/annotations?tab={tab_b}&since={ck1}")
            # Now check include_resolved=1&since= invalidates when resolved archive mutates
            _, pr1 = http_json(f"{base}/api/annotations?tab={tab_b}&include_resolved=1")
            ck_res1 = pr1.get("changeKey")
            _, pr2 = http_json(f"{base}/api/annotations?tab={tab_b}&include_resolved=1&since={ck_res1}")
            http_json(base + "/api/resolve", {"tab": tab_b, "id": bump_resp.get("id", "")})
            _, pr3 = http_json(f"{base}/api/annotations?tab={tab_b}&include_resolved=1&since={ck_res1}")
            report(bool(ck1) and poll2.get("unchanged") is True
                   and "annotations" not in poll2
                   and poll2.get("changeKey") == ck1
                   and not poll3.get("unchanged")
                   and poll3.get("changeKey") != ck1
                   and isinstance(poll3.get("annotations"), list)
                   and pr2.get("unchanged") is True
                   and not pr3.get("unchanged")
                   and pr3.get("changeKey") != ck_res1,
                   "V5 (1i) /api/annotations?since=<changeKey> short-circuits & invalidates for active and resolved",
                   f"ck1={ck1} poll2={poll2.get('unchanged')} ck3={poll3.get('changeKey')} res_chg={pr3.get('changeKey') != ck_res1}")

            # ── V6 (1j): Ghost tab never writes a sidecar across ALL write routes ──
            ghost_doc.rename(dir_a / "ghost-renamed.md")
            ghost_sidecar = Path(str(ghost_doc) + ".annotations.json")
            ghost_lock = ghost_doc.parent / f".{ghost_doc.name}.annotations.lock"
            # Even after a poll on the ghost tab, no lock/sidecar should appear
            http_json(f"{base}/api/annotations?tab={tab_ghost}")
            ghost_checks = [
                http_json(base + "/api/annotate", {
                    "tab": tab_ghost, "anchor": {"text": "Will be renamed"},
                    "author": {"name": "Tom", "type": "human"}, "body": "no", "type": "comment",
                }),
                http_json(base + "/api/tags", {"tab": tab_ghost, "action": "add", "tag": "ghost-tag"}),
                http_json(base + "/api/resolve", {"tab": tab_ghost, "id": "nope"}),
                http_json(base + "/api/reopen", {"tab": tab_ghost, "id": "nope"}),
                http_json(base + "/api/reply", {
                    "tab": tab_ghost, "id": "nope",
                    "author": {"name": "Tom", "type": "human"}, "body": "no",
                }),
                http_json(base + "/api/delete-annotation", {"tab": tab_ghost, "id": "nope"}),
                http_json(base + "/api/annotations/patch", {
                    "tab": tab_ghost, "changeKey": "0:0", "patches": {"nope": {"pos": 1}},
                }),
                http_json(base + "/api/baseline", {"tab": tab_ghost}),
                http_json(base + "/api/review/verdict", {"tab": tab_ghost, "verdict": "approved"}),
            ]
            all_409 = all(st == 409 and d.get("fileMissing") is True for st, d in ghost_checks)
            report(all_409 and not ghost_sidecar.exists() and not ghost_lock.exists(),
                   "V6 (1j) ghost tab refuses ALL sidecar/baseline/verdict writes (409 fileMissing) with no lock",
                   f"statuses={[st for st, _ in ghost_checks]} sidecar={ghost_sidecar.exists()} lock={ghost_lock.exists()}")

            # ── V7 (Integration #1 & #2): Concurrent CLI --annotate + HTTP /api/reply, and two-window delete vs patch ──
            st_seed, seed_resp = http_json(base + "/api/annotate", {
                "tab": tab_b,
                "anchor": {"text": "Some beta text here.", "heading": "", "offset": 0},
                "author": {"name": "Tom", "type": "human"},
                "body": "reply target", "type": "comment",
            })
            seed_id = seed_resp.get("id", "")
            race_errs = []

            def run_replies():
                for k in range(8):
                    st_r, d_r = http_json(base + "/api/reply", {
                        "tab": tab_b, "id": seed_id,
                        "author": {"name": "Tom", "type": "human"},
                        "body": f"reply-{k}",
                    })
                    if st_r != 200 or not d_r.get("ok"):
                        race_errs.append(("reply", k, st_r, d_r))

            def run_cli_adds():
                for k in range(8):
                    res = subprocess.run(
                        [sys.executable, "-m", "dabarat", "--annotate", str(doc_b),
                         "--text", "Some beta text here.", "--comment", f"race-cli-{k}",
                         "--author", "Claude"],
                        cwd=ROOT, capture_output=True, text=True, timeout=15)
                    if res.returncode != 0:
                        race_errs.append(("cli", k, res.returncode, res.stderr))

            t_rep = threading.Thread(target=run_replies)
            t_cli = threading.Thread(target=run_cli_adds)
            t_rep.start()
            t_cli.start()
            t_rep.join(timeout=30)
            t_cli.join(timeout=30)
            _, after_race = http_json(f"{base}/api/annotations?tab={tab_b}")
            seed_after = next((a for a in after_race.get("annotations", []) if a["id"] == seed_id), {})
            cli_bodies = {a["body"] for a in after_race.get("annotations", []) if a["body"].startswith("race-cli-")}

            # Two-window delete vs patch: Window A deletes seed_id while Window B patches seed_id
            _, c_b2 = http_json(f"{base2}/api/content?tab={tab_b2}")
            ck_b2 = c_b2.get("changeKey")
            http_json(base + "/api/delete-annotation", {"tab": tab_b, "id": seed_id})
            st_p2, d_p2 = http_json(base2 + "/api/annotations/patch", {
                "tab": tab_b2, "changeKey": ck_b2,
                "patches": {seed_id: {"pos": 5, "lines": [3, 3], "linesKey": ck_b2}},
            })
            _, after_del_patch = http_json(f"{base}/api/annotations?tab={tab_b}")
            resurrected = any(a["id"] == seed_id for a in after_del_patch.get("annotations", []))
            report(not race_errs
                   and len(seed_after.get("replies", [])) == 8
                   and len(cli_bodies) == 8
                   and st_p2 == 200 and d_p2.get("skipped") == 1 and not resurrected,
                   "V7 concurrent CLI --annotate + HTTP /api/reply and two-window delete vs patch stay intact",
                   f"errs={len(race_errs)} replies={len(seed_after.get('replies', []))} cli={len(cli_bodies)} resurrected={resurrected}")

            # ── V8: Read-only directory GET /api/annotations & /api/tags succeed without creating lock ──
            ro_dir = work / "readonly_dir"
            ro_dir.mkdir()
            ro_doc = ro_dir / "ro.md"
            ro_doc.write_text("# Read Only\n\nNo lock file should be created here.\n", encoding="utf-8")
            os.chmod(ro_dir, 0o555)
            try:
                st_ro_add, ro_added = http_json(base + "/api/add", {"filepath": str(ro_doc)})
                tab_ro = ro_added.get("id", "")
                st_ro_ann, _ = http_json(f"{base}/api/annotations?tab={tab_ro}")
                st_ro_tags, _ = http_json(f"{base}/api/tags?tab={tab_ro}")
                ro_lock = ro_dir / f".{ro_doc.name}.annotations.lock"
                report(st_ro_add == 200 and st_ro_ann == 200 and st_ro_tags == 200 and not ro_lock.exists(),
                       "V8 read-only directory serves /api/annotations & /api/tags without creating .annotations.lock",
                       f"add={st_ro_add} ann={st_ro_ann} tags={st_ro_tags} lock_exists={ro_lock.exists()}")
            finally:
                os.chmod(ro_dir, 0o755)

            # ── V9: /api/rename + delete-and-restore + server restart preserve active & resolved notes ──
            ren_doc = dir_a / "before-rename.md"
            ren_doc.write_text("# Rename Me\n\nKeep both active and resolved notes.\n", encoding="utf-8")
            _, ren_added = http_json(base + "/api/add", {"filepath": str(ren_doc)})
            tab_ren = ren_added.get("id", "")
            _, n_act = http_json(base + "/api/annotate", {
                "tab": tab_ren, "anchor": {"text": "Keep both active", "v": 2, "pos": 12},
                "author": {"name": "Tom", "type": "human"}, "body": "active note", "type": "comment",
            })
            _, n_res = http_json(base + "/api/annotate", {
                "tab": tab_ren, "anchor": {"text": "resolved notes"},
                "author": {"name": "Tom", "type": "human"}, "body": "resolved note", "type": "comment",
            })
            http_json(base + "/api/resolve", {"tab": tab_ren, "id": n_res.get("id", "")})
            # Rename via /api/rename
            st_ren, ren_resp = http_json(base + "/api/rename", {"tab": tab_ren, "name": "after-rename"})
            new_ren_doc = dir_a / "after-rename.md"
            # Delete & recreate on disk — notes must survive
            saved_md = new_ren_doc.read_text(encoding="utf-8")
            new_ren_doc.unlink()
            new_ren_doc.write_text(saved_md, encoding="utf-8")
            # Query after rename + recreate
            _, after_ren = http_json(f"{base}/api/annotations?tab={tab_ren}&include_resolved=1")
            # Restart server2 on new_ren_doc to verify restart persistence
            server2.terminate()
            server2.wait(timeout=5)
            server2 = subprocess.Popen(
                [sys.executable, "-u", "-c", custom_launch_code(work / "s2b", bm_dir, lock_timeout=5.0),
                 str(new_ren_doc), "--port", str(port2), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            wait_http(base2 + "/api/tabs")
            _, tl2b = http_json(base2 + "/api/tabs")
            _, after_restart = http_json(f"{base2}/api/annotations?tab={tl2b[0]['id']}&include_resolved=1")
            act_ok = [a["body"] for a in after_restart.get("annotations", [])] == ["active note"]
            res_ok = [a["body"] for a in after_restart.get("resolved", [])] == ["resolved note"]
            report(st_ren == 200 and ren_resp.get("ok") is True and act_ok and res_ok
                   and len(after_ren.get("annotations", [])) == 1,
                   "V9 /api/rename, delete+recreate, and server restart preserve active v2 and resolved notes",
                   f"ren={st_ren} act_ok={act_ok} res_ok={res_ok}")

            # ── V10: Duplicate id in BOTH active and resolved before /api/reopen ──
            dup_id = n_act.get("id", "")
            res_sidecar_ren = Path(str(new_ren_doc) + ".annotations.resolved.json")
            arch_ren = json.loads(res_sidecar_ren.read_text(encoding="utf-8"))
            arch_ren["resolved"].append({
                "id": dup_id, "anchor": {"text": "stale dup"},
                "author": {"name": "Tom", "type": "human"},
                "body": "stale duplicate copy", "type": "comment", "resolved": True,
            })
            res_sidecar_ren.write_text(json.dumps(arch_ren, indent=2), encoding="utf-8")
            st_dup_reopen, _ = http_json(base + "/api/reopen", {"tab": tab_ren, "id": dup_id})
            _, after_dup = http_json(f"{base}/api/annotations?tab={tab_ren}&include_resolved=1")
            act_dups = [a for a in after_dup.get("annotations", []) if a["id"] == dup_id]
            res_dups = [a for a in after_dup.get("resolved", []) if a["id"] == dup_id]
            report(st_dup_reopen == 200 and len(act_dups) == 1 and len(res_dups) == 0,
                   "V10 /api/reopen deduplicates id present in BOTH active and resolved sidecars",
                   f"st={st_dup_reopen} active_count={len(act_dups)} resolved_count={len(res_dups)}")

    except Exception as exc:
        report(False, "Harness setup/runtime", repr(exc))
    finally:
        for proc in (server, server2):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
    return 0 if p12.FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
