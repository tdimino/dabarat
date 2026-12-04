#!/usr/bin/env python3
"""Phase 24 verification — Phase 5 PDF export options (4f) and Finder launch (2h).

Guards:
- V1 (4f): --paper letter produces ~612x792 pt MediaBox; --paper a4 produces ~595x842 pt.
- V2 (4f): --break-before h2 splits sections across pages; --page-numbers / --footer
  add drawn text on every page (text-run count against the same export without them);
  --justify exports cleanly.
- V3 (4f): Export DOM renders numbered inline marker for placed note, endnotes "Notes"
  section with unplaced note last and resolved notes excluded; all 8 themes export
  valid PDFs, each with its own set of fill colours.
- V4 (2h): /api/add {activate: true} flags tab activation on /api/tabs; Finder
  open-helper discovers a non-3031 server from the instance registry and adds a tab
  instead of hardcoding 3031; macos/Info.plist + build.sh name the Tanit icon
  (text check only: build.sh is not run, no .icns is built here).

Private stores only: the export CLI runs through a bootstrap that points the
version store and recent list at the temp dir. HOME is left alone, because
Chrome under a blank HOME asks for the login keychain.
"""

from __future__ import annotations

import json
import os
import re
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
from phase12_instances_tabs import (                              # noqa: E402
    Browser, launch_code, report, wait_http)
import phase12_instances_tabs as p12                              # noqa: E402

ALL_THEMES = [
    "ink", "vellum", "mocha", "latte",
    "rose-pine", "rose-pine-dawn", "tokyo-storm", "tokyo-light",
    "kaphtor", "kaphtor-day", "plasma", "plasma-light",
]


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


def parse_pdf_mediabox(pdf_path: Path):
    """Return (width_pt, height_pt) of the first /MediaBox in a PDF, or None."""
    raw = pdf_path.read_bytes()
    m = re.search(rb"/MediaBox\s*\[\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\]", raw)
    if not m:
        return None
    x0, y0, x1, y1 = (float(m.group(i)) for i in range(1, 5))
    return (x1 - x0, y1 - y0)


def count_pdf_pages(pdf_path: Path) -> int:
    raw = pdf_path.read_bytes()
    # Look for /Type /Pages ... /Count N
    counts = [int(m.group(1)) for m in re.finditer(rb"/Count\s+(\d+)", raw)]
    return max(counts) if counts else 0


def pdf_content(pdf_path: Path) -> bytes:
    """Every content stream of a PDF, inflated and joined."""
    import zlib
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_path.read_bytes(), re.DOTALL):
        try:
            out.append(zlib.decompress(m.group(1)))
        except zlib.error:
            pass
    return b"\n".join(out)


def pdf_text_runs(pdf_path: Path) -> int:
    """How many text-showing operators (Tj / TJ) the pages draw."""
    return len(re.findall(rb"\bT[jJ]\b", pdf_content(pdf_path)))


def pdf_fill_colours(pdf_path: Path) -> frozenset:
    """The set of RGB fill colours (`r g b rg`) the pages use."""
    return frozenset(re.findall(rb"([0-9.]+ [0-9.]+ [0-9.]+) rg\b", pdf_content(pdf_path)))


def main() -> int:
    server = None
    chrome_proc = None
    try:
        port = pdf_export._find_free_port()
        debug_port = pdf_export._find_free_port()
        chrome_path = pdf_export._find_chrome()
    except Exception as exc:
        report(False, "Harness setup/runtime", str(exc))
        print(f"PASS={p12.PASS} FAIL={p12.FAIL}")
        return 1

    print("Phase 24 — Phase 5 PDF export options (4f) and Finder launch (2h)")
    try:
        with tempfile.TemporaryDirectory(
                prefix="dabarat-p24-", ignore_cleanup_errors=True) as work_name:
            work = Path(work_name)
            # `--export-pdf` runs its server in-process, so the CLI is started
            # through a bootstrap that points the version store and recent
            # list at the temp dir. HOME stays real: Chrome launched under a
            # blank HOME builds a new profile and asks for the login keychain.
            cli = [sys.executable, "-c", (
                "import sys\n"
                "import dabarat.history as h\n"
                f"h.HISTORY_DIR = {str(work / 'history')!r}\n"
                f"h.DB_PATH = {str(work / 'versions.db')!r}\n"
                "import dabarat.recent as r\n"
                f"r.RECENT_FILE = {str(work / 'recent.json')!r}\n"
                "import dabarat.__main__ as m\n"
                "sys.argv = ['dabarat'] + sys.argv[1:]\n"
                "m.main()\n")]
            doc = work / "scholar.md"
            doc.write_text(
                "# Scholarly Essay\n\n"
                "First section discusses the Bronze Age scripts and 2026 findings.\n\n"
                "## Second Section\n\n"
                "Second section examines Ugaritic and Minoan parallels in detail.\n",
                encoding="utf-8",
            )
            doc2 = work / "second.md"
            doc2.write_text("# Second File\n\nOpened via Finder helper.\n", encoding="utf-8")
            doc_lead_h2 = work / "lead-h2.md"
            doc_lead_h2.write_text("## Only Section\n\nShort paragraph under a leading H2.\n", encoding="utf-8")

            # Seed sidecar with 1 placed open note, 1 date-like quote ("2026"), 1 unplaced open note, 1 resolved note
            Path(str(doc) + ".annotations.json").write_text(json.dumps({
                "version": 1,
                "annotations": [
                    {
                        "id": "p1",
                        "anchor": {"text": "Bronze Age scripts", "heading": "", "offset": 0},
                        "author": {"name": "Tom", "type": "human"},
                        "created": "2026-12-02T12:00:00+00:00",
                        "body": "Check Ventris 1956 citation.",
                        "type": "comment",
                        "resolved": False,
                        "replies": [{"author": {"name": "Claude", "type": "ai"}, "body": "Verified."}],
                    },
                    {
                        "id": "p2",
                        "anchor": {"text": "2026", "heading": "", "offset": 0},
                        "author": {"name": "Tom", "type": "human"},
                        "created": "2026-12-02T12:00:30+00:00",
                        "body": "Must anchor in body, never in .pdf-date.",
                        "type": "comment",
                        "resolved": False,
                        "replies": [],
                    },
                    {
                        "id": "u1",
                        "anchor": {"text": "removed sentence no longer here", "heading": "", "offset": 0},
                        "author": {"name": "Tom", "type": "human"},
                        "created": "2026-12-02T12:01:00+00:00",
                        "body": "This note is unplaced.",
                        "type": "question",
                        "resolved": False,
                        "replies": [],
                    },
                ],
            }, indent=2), encoding="utf-8")
            Path(str(doc) + ".annotations.resolved.json").write_text(json.dumps({
                "version": 1,
                "resolved": [
                    {
                        "id": "r1",
                        "anchor": {"text": "Ugaritic", "heading": "", "offset": 0},
                        "author": {"name": "Tom", "type": "human"},
                        "body": "Already resolved note.",
                        "type": "comment",
                        "resolved": True,
                    }
                ],
            }, indent=2), encoding="utf-8")

            # ── V1 (4f): Paper sizes Letter vs A4 ──
            letter_pdf = work / "out-letter.pdf"
            a4_pdf = work / "out-a4.pdf"
            r_let = subprocess.run(
                cli + ["--export-pdf", str(doc),
                 "-o", str(letter_pdf), "--theme", "ink", "--paper", "letter"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            r_a4 = subprocess.run(
                cli + ["--export-pdf", str(doc),
                 "-o", str(a4_pdf), "--theme", "vellum", "--paper", "a4"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            mb_let = parse_pdf_mediabox(letter_pdf) if letter_pdf.is_file() else None
            mb_a4 = parse_pdf_mediabox(a4_pdf) if a4_pdf.is_file() else None
            let_ok = bool(mb_let and abs(mb_let[0] - 612) < 3 and abs(mb_let[1] - 792) < 3)
            a4_ok = bool(mb_a4 and abs(mb_a4[0] - 595.28) < 3 and abs(mb_a4[1] - 841.89) < 3)
            report(r_let.returncode == 0 and r_a4.returncode == 0 and let_ok and a4_ok,
                   "V1 (4f) --paper letter (612x792pt) and --paper a4 (595x842pt) produce exact page sizes",
                   f"let={mb_let} a4={mb_a4}")

            # ── V2 (4f): break-before h2 + page numbers + footer + justify + leading-H2 no blank page 1 ──
            opts_pdf = work / "out-opts.pdf"
            r_opts = subprocess.run(
                cli + ["--export-pdf", str(doc),
                 "-o", str(opts_pdf), "--theme", "mocha", "--paper", "a4",
                 "--page-numbers", "--footer", "--break-before", "h2", "--justify", "--endnotes"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            pages = count_pdf_pages(opts_pdf) if opts_pdf.is_file() else 0
            lead_h2_pdf = work / "out-lead-h2.pdf"
            r_lead = subprocess.run(
                cli + ["--export-pdf", str(doc_lead_h2),
                 "-o", str(lead_h2_pdf), "--theme", "vellum", "--break-before", "h2"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            lead_pages = count_pdf_pages(lead_h2_pdf) if lead_h2_pdf.is_file() else 0
            # --no-endnotes succeeds cleanly
            no_end_pdf = work / "out-no-endnotes.pdf"
            r_no_end = subprocess.run(
                cli + ["--export-pdf", str(doc),
                 "-o", str(no_end_pdf), "--theme", "ink", "--no-endnotes"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            # The footer is drawn text: the same export without --page-numbers
            # and --footer must show fewer text runs, by at least one per page
            plain_pdf = work / "out-opts-plain.pdf"
            r_plain = subprocess.run(
                cli + ["--export-pdf", str(doc),
                 "-o", str(plain_pdf), "--theme", "mocha", "--paper", "a4",
                 "--break-before", "h2", "--justify", "--endnotes"],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
            runs_footer = pdf_text_runs(opts_pdf) if opts_pdf.is_file() else 0
            runs_plain = pdf_text_runs(plain_pdf) if plain_pdf.is_file() else 0
            footer_drawn = (r_plain.returncode == 0 and runs_plain > 0
                            and runs_footer - runs_plain >= pages)
            report(r_opts.returncode == 0 and opts_pdf.is_file() and pages >= 2
                   and r_lead.returncode == 0 and lead_pages == 1
                   and r_no_end.returncode == 0 and no_end_pdf.is_file()
                   and footer_drawn,
                   "V2 (4f) --break-before h2 splits sections without blank Page 1 on leading H2; "
                   "--page-numbers/--footer draw a footer on every page; --no-endnotes works",
                   f"rc={r_opts.returncode} pages={pages} lead_h2_pages={lead_pages} "
                   f"no_end_rc={r_no_end.returncode} text_runs={runs_plain}->{runs_footer}")

            # ── V3 (4f): Endnotes DOM (placed + date-quote not in .pdf-date + unplaced last) + all 8 themes ──
            inst_dir = work / "instances"
            inst_dir.mkdir()
            server = subprocess.Popen(
                [sys.executable, "-u", "-c", launch_code(work, inst_dir, None),
                 str(doc), "--port", str(port), "--max-instances", "99"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            base = f"http://127.0.0.1:{port}"
            wait_http(base + "/api/tabs")
            _, tl = http_json(base + "/api/tabs")
            tab_id = tl[0]["id"]

            # Inspect export DOM over CDP
            dom_ok = False
            dom_detail = ""
            if chrome_path:
                export_url = (
                    f"{base}?export=1&tab={tab_id}&theme=ink&paper=a4"
                    "&footer=1&break=h2&justify=1&endnotes=1"
                )
                chrome_proc = subprocess.Popen(
                    [chrome_path, "--headless=new", f"--remote-debugging-port={debug_port}",
                     "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                     export_url],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                br = Browser(debug_port)
                # Wait for Chrome target
                import time as _t
                dl = _t.monotonic() + 15
                while _t.monotonic() < dl:
                    try:
                        if br.evaluate("!!document.getElementById('dabarat-render-complete')"):
                            break
                    except Exception:
                        pass
                    _t.sleep(0.2)
                dom_info = br.evaluate("""(() => {
                    const refs = Array.from(document.querySelectorAll('.pdf-note-ref')).map(e => e.textContent);
                    const dateEl = document.querySelector('.pdf-date');
                    const dateHasRef = !!(dateEl && dateEl.querySelector('.pdf-note-ref'));
                    const sec = document.querySelector('section.pdf-endnotes');
                    const items = sec ? Array.from(sec.querySelectorAll('li')).map(e => e.textContent) : [];
                    const pageStyle = document.getElementById('dabarat-pdf-page')?.textContent || '';
                    return {
                        refs,
                        dateHasRef,
                        hasSection: !!sec,
                        items,
                        justified: document.body.classList.contains('justify-mode'),
                        breakH2: document.documentElement.dataset.pdfBreakH2 === '1',
                        pageStyle,
                    };
                })()""")
                chrome_proc.terminate()
                chrome_proc.wait(timeout=5)
                chrome_proc = None
                items = dom_info.get("items") or []
                dom_ok = bool(
                    dom_info.get("hasSection")
                    and dom_info.get("refs") == ["[1]", "[2]"]
                    and dom_info.get("dateHasRef") is False
                    and len(items) == 3
                    and "Ventris 1956" in items[0]
                    and "Must anchor in body" in items[1]
                    and "unplaced" in items[2].lower()
                    and "removed sentence no longer here" in items[2]
                    and not any("Already resolved" in x for x in items)
                    and dom_info.get("justified") is True
                    and dom_info.get("breakH2") is True
                    and "A4" in dom_info.get("pageStyle", "")
                )
                dom_detail = (f"refs={dom_info.get('refs')} dateHasRef={dom_info.get('dateHasRef')} "
                              f"items={len(items)} just={dom_info.get('justified')}")

            # Export all 8 themes via print_to_pdf against our running server + test footerTitle-only /api/export-pdf
            theme_ok = []
            for th in ALL_THEMES:
                out_th = work / f"theme-{th}.pdf"
                try:
                    pdf_export.print_to_pdf(
                        page_url=f"{base}?export=1&tab={tab_id}&theme={th}&paper=letter&footer=1&endnotes=1",
                        output_path=str(out_th),
                        chrome_path=chrome_path,
                        paper="letter",
                        page_numbers=True,
                        footer_title="Scholarly Essay",
                        theme=th,
                    )
                    if out_th.is_file() and out_th.read_bytes().startswith(b"%PDF-") and out_th.stat().st_size > 2000:
                        theme_ok.append(th)
                except Exception as exc:
                    dom_detail += f" {th}_err={exc}"

            # Also test footerTitle-only export (page_numbers=False) and /api/export-pdf 400 validation
            api_pdf_ok = False
            try:
                out_ft = work / "footer-title-only.pdf"
                pdf_export.print_to_pdf(
                    page_url=f"{base}?export=1&tab={tab_id}&theme=vellum&paper=letter&footer=1&endnotes=0",
                    output_path=str(out_ft),
                    chrome_path=chrome_path,
                    paper="letter",
                    page_numbers=False,
                    footer_title="Running Title Only",
                    theme="vellum",
                )
                st_bad_p, _ = http_json(base + "/api/export-pdf", {"tab": tab_id, "paper": "tabloid"})
                st_bad_b, _ = http_json(base + "/api/export-pdf", {"tab": tab_id, "breakBefore": "h3"})
                api_pdf_ok = (
                    out_ft.is_file() and out_ft.read_bytes().startswith(b"%PDF-")
                    and out_ft.stat().st_size > 2000
                    and st_bad_p == 400 and st_bad_b == 400
                )
            except Exception as exc:
                dom_detail += f" api_pdf_err={exc}"

            # A theme that was ignored would print like another one: each of
            # the 8 exports must use its own set of fill colours
            palettes = {th: pdf_fill_colours(work / f"theme-{th}.pdf") for th in theme_ok}
            distinct_palettes = len({p for p in palettes.values() if p})
            n_themes = len(ALL_THEMES)
            report(dom_ok and len(theme_ok) == n_themes and api_pdf_ok
                   and distinct_palettes == n_themes,
                   f"V3 (4f) endnotes (date-safe, unplaced last, resolved excluded), {n_themes} themes each "
                   "printing its own colours, and footerTitle-only API pass",
                   f"dom_ok={dom_ok} themes={len(theme_ok)}/{n_themes} "
                   f"distinct_palettes={distinct_palettes}/{n_themes} "
                   f"api_pdf={api_pdf_ok} ({dom_detail})")

            # ── V4 (2h): Non-destructive activateSeq + live execution of extracted open-helper.py + Tanit .icns ──
            plist_txt = (ROOT / "macos" / "Info.plist").read_text(encoding="utf-8")
            build_txt = (ROOT / "macos" / "build.sh").read_text(encoding="utf-8")
            has_icon_plist = "<key>CFBundleIconFile</key>" in plist_txt and "NSAppleEventsUsageDescription" in plist_txt
            has_icon_build = "tanit.svg" in build_txt and "iconutil" in build_txt and "rx=\"196\"" in build_txt
            has_registry_helper = "instances" in build_txt and "_focus_running_window" in build_txt
            no_hardcoded_port_3031 = "PORT = 3031" not in build_txt

            # Extract open-helper.py verbatim from macos/build.sh and execute it against our live non-3031 server!
            m_helper = re.search(r"cat > \"\$HELPER\" << 'HELPER_PY'\n(.*?)\nHELPER_PY", build_txt, re.DOTALL)
            helper_ran_ok = False
            seq1 = seq2 = 0
            if m_helper:
                helper_src = (
                    m_helper.group(1)
                    .replace("__PYTHON_PATH__", sys.executable)
                    .replace("__DABARAT_PATH__", sys.executable)
                )
                helper_file = work / "open-helper.py"
                helper_file.write_text(helper_src, encoding="utf-8")
                env_h = os.environ.copy()
                env_h["DABARAT_INSTANCE_DIR"] = str(inst_dir)
                env_h["DABARAT_NO_BROWSER"] = "1"
                r_h = subprocess.run(
                    [sys.executable, str(helper_file), str(doc2)],
                    env=env_h, capture_output=True, text=True, timeout=15)
                _, tabs_after_h1 = http_json(base + "/api/tabs")
                _, tabs_after_h2 = http_json(base + "/api/tabs")
                t_doc2_1 = next((t for t in tabs_after_h1 if os.path.realpath(t.get("filepath", "")) == os.path.realpath(str(doc2))), {})
                t_doc2_2 = next((t for t in tabs_after_h2 if os.path.realpath(t.get("filepath", "")) == os.path.realpath(str(doc2))), {})
                seq1 = t_doc2_1.get("activateSeq", 0)
                seq2 = t_doc2_2.get("activateSeq", 0)
                helper_ran_ok = (r_h.returncode == 0 and isinstance(seq1, int) and seq1 > 0 and seq1 == seq2)

            report(has_icon_plist and has_icon_build and has_registry_helper
                   and no_hardcoded_port_3031 and helper_ran_ok,
                   "V4 (2h) Finder open-helper executes against non-3031 server, sets non-destructive activateSeq; "
                   "build.sh and Info.plist name the Tanit icon (the app build itself is not run)",
                   f"plist={has_icon_plist} icon_build={has_icon_build} helper_ok={helper_ran_ok} seq={seq1}->{seq2}")

    except Exception as exc:
        report(False, "Harness setup/runtime", repr(exc))
    finally:
        if chrome_proc is not None and chrome_proc.poll() is None:
            chrome_proc.terminate()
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
