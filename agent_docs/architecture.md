# Architecture

## Overview

A zero-dependency Python markdown previewer that runs entirely from stdlib. Eight CDN scripts (marked.js, marked-footnote, highlight.js, Phosphor Icons, Twemoji, Vibrant.js, Motion One, Tiptap/ProseMirror) load on first page view and are browser-cached thereafter. Motion One and Tiptap are optional—animations fall back to CSS `@keyframes` and the WYSIWYG editor falls back to a raw textarea if their CDNs are unavailable.

## Data Flow

```
CLI (__main__.py)
  │
  ├─ serve → server.py (PreviewHandler on port 3031)
  │            │
  │            ├─ GET / → template.py assembles HTML shell
  │            │           (inlines 16 JS modules + palette.js + 14 CSS modules)
  │            │
  │            ├─ GET /api/tabs → list open tabs
  │            ├─ GET /api/content → reads .md file, returns content + changeKey + frontmatter
  │            ├─ GET /api/mtime → stat-only probe for edit-mode change detection
  │            ├─ GET /api/annotations → annotations.py loads sidecar JSON
  │            ├─ GET /api/tags → tag array for a tab
  │            ├─ GET /api/config → cross-window preferences (theme, etc.)
  │            ├─ GET /api/recent → recent.py returns recently opened files
  │            ├─ GET /api/browse-dir → enriched directory listing (word counts, summaries,
  │            │                        preview images, annotation/version counts, badges)
  │            ├─ GET /api/preview-image → serves image files from tab/browse directories
  │            ├─ GET /api/versions → history.py lists SQLite-backed version history
  │            ├─ GET /api/version → history.py retrieves content at a specific version
  │            ├─ GET /api/diff → diff.py compares two markdown files
  │            ├─ GET /api/diff-version → diff a specific version against current content
  │            ├─ GET /api/workspace → active workspace JSON
  │            ├─ GET /api/workspaces/recent → recently opened workspaces
  │            ├─ GET /api/file-metadata → enriched metadata for a single file
  │            ├─ POST /api/add → open file as new tab
  │            ├─ POST /api/config → update cross-window preferences
  │            ├─ POST /api/close → close a tab
  │            ├─ POST /api/annotate → annotations.py writes sidecar JSON
  │            │                       (bookmark type also → bookmarks.py → ~/.claude/bookmarks/)
  │            ├─ POST /api/resolve → toggle resolved state, archive to .resolved.json
  │            ├─ POST /api/reply → threaded reply to annotation
  │            ├─ POST /api/delete-annotation → permanently delete annotation
  │            ├─ POST /api/save → snapshot pre-existing state, atomic write, version to history.py
  │            ├─ POST /api/restore → history.py restores file to a previous version
  │            ├─ POST /api/version/pin → toggle pin on a version
  │            ├─ POST /api/version/label → set/clear label on a version
  │            ├─ POST /api/rename → renames file + sidecar files on disk
  │            ├─ POST /api/browse → macOS file picker (osascript)
  │            ├─ POST /api/browse-folder → macOS folder picker
  │            ├─ POST /api/browse-file → macOS file picker (markdown only)
  │            ├─ POST /api/recent/remove → removes a file from recent list
  │            ├─ POST /api/tags → add/remove tags in sidecar JSON
  │            ├─ POST /api/workspace → create/overwrite workspace file
  │            ├─ POST /api/workspace/open → activate a workspace
  │            ├─ POST /api/workspace/close → deactivate workspace
  │            ├─ POST /api/workspace/add-folder → append folder to workspace
  │            ├─ POST /api/workspace/add-file → pin file to workspace
  │            ├─ POST /api/workspace/remove → remove folder/file from workspace
  │            ├─ POST /api/workspace/rename → rename workspace
  │            ├─ POST /api/workspace/save-as → save dialog + create workspace
  │            └─ POST /api/export-pdf → pdf_export.py via headless Chrome CDP
  │
  ├─ --add → HTTP POST to running server's /api/add (tab reuse)
  └─ --annotate → annotations.py direct write (no server needed)
```

## Component Roles

### `__main__.py`
- CLI argument parsing (single-pass mode dispatch + argparse)
- Modes: `serve` (default), `--add` (tab reuse), `--annotate` (CLI write), `--feedback` (structured review export), `--reply` / `--resolve` (CLI note updates), `--review` (`--wait` / `--timeout` verdict protocol), `--export-pdf` (headless Chrome PDF)
- Startup/status banners write to `stderr` so `--feedback` and `--review` stdout stays cleanly pipeable
- Tab reuse detection: tries GET to existing server before starting new one (`--no-reuse-dialog` suppresses AppleScript prompt for automated launches)
- Multi-instance management: enhanced dialog shows open files per window, window picker for multiple instances
- Chrome `--app` mode launch with fallback to `webbrowser.open()`
- JSON PID files with liveness verification, tab-session persistence and crash recovery
- Blocks on `server.serve_forever()` with `KeyboardInterrupt` handler

### `server.py`
- `PreviewHandler(BaseHTTPRequestHandler)` — single handler class
- 61 routes total (24 GET including `/` and static serving, 37 POST)
- Tab management via class dict `_tabs` (protected by `_tabs_lock`) plus monotonic `_activate_seq` for non-destructive tab activation
- Tab IDs are random 8-character hex IDs (`uuid4().hex[:8]`, ephemeral per server process)
- Change detection: `changeKey = f"{st.st_mtime_ns}:{st.st_size}"` (ns-precision mtime + size)
- Content & annotation polling: client fetches `/api/content?since=` and `/api/annotations?since=` every 500ms (5 s hidden) over keep-alive HTTP/1.1; the server answers `{unchanged:true}` or the full body with `changeKey`. Bodies gzip above 1400 B, the shell carries an ETag, `Server-Timing` on the hot endpoints
- Review protocol: `/api/review/{start,wait,heartbeat,dismiss,detach,verdict}` coordinating `--review --wait` with running browser windows
- Edit-mode probes: `/api/mtime` stat-only endpoint with sleep/wake resilience
- Instance discovery (`instances.py`): PID-file scan plus parallel 1 s probes of sibling ports in a thread pool; `<port>.tabs.json` orphans with no `.pid` older than 7 days are swept on every scan
- Inline editing: `/api/save` snapshots pre-existing disk state, writes atomically (tempfile + `os.replace`), versions to SQLite
- Conflict detection: saves carry `baseChangeKey`, server 409s if disk changed, client confirms overwrite
- Version history & baselines: `/api/versions`, `/api/version`, `/api/diff-version`, `/api/version/pin`, `/api/version/label`, `/api/restore`, `/api/baseline` backed by `history.py`
- File management: `/api/rename` (renames file + locked sidecars + version aliases + active reviews), `/api/browse` (macOS file picker)
- Ghost tabs: deleted/moved files serve cached content with `fileMissing: true` and reject sidecar/baseline/verdict writes with 409
- Workspace browsing: `/api/browse-dir` returns enriched directory listings with thread-safe `_browse_cache` + `_browse_cache_lock`
- Preview images: `/api/preview-image` serves images restricted to tab/browse/recent directories
- Cross-window config: `/api/config` GET/POST for `theme`, `justify`, and `single_keys` persisted atomically under lock to `~/.dabarat/config.json`
- Static file serving for assets referenced by markdown content (images, etc.)

### `template.py` (~264 lines)
- Reads `static/` files at import time, inlines them into a single HTML document
- Concatenates 16 JS modules + 14 CSS modules with `/* ── module.js ── */` delimiters
- CDN dependencies: marked.js (markdown), highlight.js (syntax), Phosphor Icons, Twemoji (emoji), Vibrant.js (color extraction), Motion One (animations, optional), Tiptap/ProseMirror (WYSIWYG editing, optional)
- Google Fonts: Cormorant Garamond, DM Sans, Victor Mono
- Lightbox overlay DOM injected into HTML body
- Passes `defaultAuthor` config to JS via `window.DABARAT_CONFIG`

### `annotations.py`
- Sidecar JSON format: `file.md.annotations.json` alongside each document
- Schema: `{ version: 1, tags: [...], annotations: [...], reviews?: [...] }` (anchors support v1 `{text, heading, offset}` and v2 `{v: 2, text, prefix, suffix, headingText, pos, lines, linesKey, placedText}`)
- Cross-process locking (`locked()` / `locked_file()`) with bounded `fcntl.flock` + per-path `RLock` and atomic write-replace; pure reads use fd-coherent snapshots without creating lock files
- No orphan cleanup: a note whose anchor text no longer matches the document stays in the sidecar; only an explicit delete removes it
- Resolve/reopen workflow: moves resolved annotations to `file.md.annotations.resolved.json`; `reopen_annotation()` restores and deduplicates across both files
- `patch_anchors()`: refreshes v2 anchor fields by id under lock without touching `anchor.text` or resurrecting deleted notes
- Tag management: `add_tag()`, `remove_tag()`, `get_tags()` — stored in sidecar JSON `"tags"` array

### `feedback.py`
- Canonical review feedback builder (`build_feedback()`) and Markdown formatter (`format_markdown()`) shared by `dabarat --feedback`, `GET /api/feedback`, and `POST /api/review/verdict`
- Sorts open notes in document order, computes fallback line spans for v1 anchors, labels stale `linesKey` spans `(as of an earlier version)`, filters AI notes by default, and infers review rounds via UTC ISO-8601 comparison

### `bookmarks.py`
- Global persistence to `~/.claude/bookmarks/` under a bounded advisory lock (`INDEX.md` + `snippets/{date}-{slug}.md`)
- Records `bookmarkFile` on the annotation and note id in the snippet/`INDEX.md` so deleting a bookmark removes its snippet and index row while leaving legacy pre-1e bookmarks untouched

### `frontmatter.py`
- Extracts YAML frontmatter delimited by `---` at file start (handles BOM, CRLF)
- Stdlib-only `parse_yaml_subset()` for scalars, inline lists, block lists, list-of-dicts
- Falls back to `pyyaml` (`yaml.safe_load`) if installed
- Mtime-keyed cache: `(filepath, mtime)` → `(frontmatter_dict, body_str)`
- Called by `server.py` in `/api/content` — returns `frontmatter` field alongside `content`

### `pdf_export.py`
- CDP-based PDF export using headless Chrome (`--headless=new --remote-debugging-port`) and a raw stdlib WebSocket client (`socket` + `struct` + `base64`, no library)
- Discovers Chromium-family browsers on macOS (`/Applications/Google Chrome.app`, Brave, Edge, Chromium, Vivaldi)
- WebSocket connection to CDP endpoint for render-complete sentinel handshake + `Page.printToPDF`
- Options: `letter`/`a4` paper sizes, running footer with page numbers and/or title (`displayHeaderFooter`), `h1`/`h2` page breaks, justify, open-note endnotes, and full 8-theme preservation via `?theme=X&export=1` query params
- Called by `__main__.py` via `--export-pdf` flag, or from browser via `Cmd+K` → "Export PDF..."

### `diff.py` (108 lines)
- Side-by-side markdown diff engine using `difflib.SequenceMatcher`
- `prepare_diff()` returns structured block list with insert/delete/change/equal types
- Called by server for `/api/diff` endpoint

### `history.py` (~525 lines)
- SQLite-backed version history stored in `~/.dabarat/versions.db`
- Content-addressed zlib blobs — identical content dedups by SHA-256 hash
- WAL mode with synchronous=FULL, BEGIN IMMEDIATE writes
- Rename-surviving file identity via `files` + `file_aliases` tables
- Source tags: `save`, `restore`, `external`, `import`
- Pin/label columns for user-marked versions
- `snapshot(filepath, content, source)` — records a version with source tag
- `snapshot_external(filepath)` — captures externally-detected changes
- `list_versions(filepath)` — returns version timeline with metadata
- `get_version_content(filepath, version_id)` — retrieves content at a specific version
- `restore(filepath, version_id)` — mode-preserving atomic restore with pre-replace snapshot
- `record_rename(old, new)` — retires old-path alias, carries history forward
- One-time legacy git importer: `cat-file --batch` extraction (~3.2s for 854 commits)

### `recent.py` (~118 lines)
- Recently opened files persisted to `~/.dabarat/recent.json`
- Atomic writes via `tempfile.mkstemp` + `os.replace()`
- Thread-safe with `threading.Lock`
- Max 20 entries, validates file existence and allowed extensions (.md, .markdown, .txt)
- Extracts title from first heading for display
- Metadata extraction helpers used by both `recent.py` and `server.py`'s `/api/browse-dir`:
  - `_extract_word_count(filepath)` — word count from file content
  - `_extract_summary(filepath)` — first non-heading paragraph
  - `_extract_preview(filepath)` — first ~500 chars of content
  - `_extract_preview_image(filepath)` — first image reference in markdown
  - `_count_versions(filepath)` — git commit count from history

## Key Design Decisions

- **Sidecar JSON, never modify source markdown** — annotations live in separate files
- **Polling over WebSocket** — 500ms interval with `since=` short-circuit and keep-alive, simpler than WebSocket for stdlib-only constraint; idle cost is one tiny JSON per tick, no new TCP connection
- **Tab IDs = `uuid4().hex[:8]`** — lightweight ephemeral identifiers per server process (duplicate-path prevention runs under `_tabs_lock`)
- **Notes outlive their passage** — `GET /api/annotations` only reads; anchors come from rendered text and the source is markdown, so the server never judges a note stale, and no poll rewrites the sidecar
- **Single HTML document** — template.py inlines everything, no separate asset requests
- **Event delegation over inline handlers** — `data-*` attributes + `addEventListener` for XSS prevention
- **Progressive enhancement** — Motion One loaded as optional ES module; all call sites guarded with `if (window.Motion)`
- **Thread-safe shared state** — `_tabs_lock`, `_browse_cache_lock`, `recent._lock` protect module-level dicts under `ThreadingHTTPServer`
- **Size-gated metadata extraction** — files under 1MB are read once in the browse-dir handler and the text is handed to the `_extract_*_text` helpers; version counts are one batched `history.version_summaries` query per directory
- **SQLite over git for version history** — content-addressed zlib blobs, WAL mode, rename-surviving identity via aliases, atomic transactions, ~10x faster than subprocess git for large histories
- **Append-only versioning** — no coalescing, no pruning; a save is a checkpoint. Identical content dedups by hash
- **changeKey = mtime_ns + size** — nanosecond-precision mtime catches sub-second rewrites that float mtime equality misses
- **Pre-overwrite snapshots** — `/api/save` snapshots whatever is on disk before writing, so external edits and conflict overwrites are always versioned
