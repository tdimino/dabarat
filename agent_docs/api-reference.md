# API Reference

All endpoints served by `server.py:PreviewHandler`. 61 routes total (24 GET including `/` and static serving, 37 POST).

## Transport

HTTP/1.1 with keep-alive (30 s idle timeout). Every response body carries `Content-Length` and `Vary: Accept-Encoding`; bodies over 1400 bytes are gzipped when the client sends `Accept-Encoding: gzip` (`/api/preview-image` and the static fallback are never compressed). `GET /` carries a weak `ETag` (sha1 of the rendered shell) with `Cache-Control: no-cache` — `If-None-Match` yields an empty 304. `/api/content` and `/api/browse-dir` add `Server-Timing: total;dur=<ms>`. Regression: `scripts/verify/phase15_transport.py`.

## GET Endpoints

### `GET /`
Returns the full HTML shell (assembled by `template.py`). All JS and CSS are inlined.

### `GET /api/tabs`
Returns JSON array of open tabs. Strictly read-only (never mutates server state). Optional fields appear when a tab was activated (`activateSeq`) or has an active review (`reviewPending`, `reviewToken`, `reviewRound`, `activate`).
```json
[
  {
    "id": "abc123",
    "filepath": "/path/to/file.md",
    "filename": "file.md",
    "activateSeq": 3,
    "reviewPending": true,
    "reviewToken": "a1b2c3d4e5f6",
    "reviewRound": 1,
    "activate": true
  }
]
```

### `GET /api/content?tab={id}[&since={changeKey}]`
Returns markdown content and change metadata for a tab. With `since` equal to the tab's current `changeKey` the reply is the short form `{ "unchanged": true, "changeKey": "…", "fileMissing"?: true, "fileError"?: "…", "snapshotFailed"?: true }` (200 + JSON, never 304 — ghost-state and snapshot flags always ride along).
```json
{
  "content": "---\ntitle: Doc\n---\n\n# Hello\n...",
  "body": "# Hello\n...",
  "frontmatter": { "title": "Doc" },
  "mtime": 1708099200.0,
  "changeKey": "1708099200123456789:3200",
  "fileMissing": true
}
```
`content` is always the raw file (the editor round-trips it). `body` (frontmatter-stripped, for rendering) is present only when frontmatter exists — both derive from the same content snapshot. `changeKey` is `st_mtime_ns:size` captured via `fstat` of the descriptor that read the content (never torn). `fileMissing: true` appears when the file was deleted/moved; `fileError: "<ExceptionName>"` when it exists but cannot be read (permissions, encoding). Cached content is still served in both cases. `snapshotFailed: true` means an externally-detected change could not be written to version history — reported once per failure, then cleared (a later failure reports again). Client polls every 500 ms with `since=`, 5 s while the window is hidden.

### `GET /api/mtime?tab={id}`
Stat-only change probe — no file read. Used by edit mode to watch for external modifications while full polling is paused.
```json
{ "changeKey": "1708099200123456789:3200", "fileMissing": false }
```
A stat failure that isn't deletion reports `statError: "<ExceptionName>"` instead of masquerading as no-change.

### `GET /api/annotations?tab={id}[&since={changeKey}][&include_resolved=1]`
Loads annotations from sidecar JSON. Read-only: a note whose anchor no longer matches the document is returned like any other, and no poll rewrites the sidecar. When `since` matches the sidecar's current `changeKey` (`st_mtime_ns:size`, or `active|resolved` when `include_resolved=1`) and no corrupt notice is pending, answers `{ "unchanged": true, "changeKey": "..." }` without reading the file. When `include_resolved=1`, also returns `"resolved": [...]` from `.annotations.resolved.json`.
```json
{
  "annotations": [{ "id": "...", "anchor": {...}, "author": {...}, "body": "...", "type": "comment", "resolved": false, "replies": [] }],
  "resolved": [],
  "mtime": 1708099200.0,
  "changeKey": "1708099200123456789:512",
  "corruptBackup": "/path/doc.md.annotations.json.corrupt-1788721217"
}
```
`corruptBackup` appears once after an unparseable sidecar was quarantined (the next write starts a fresh file; the quarantined copy is never touched).

### `GET /api/feedback?tab={id}[&include_ai=1]`
Returns structured review feedback for the tab's document from `dabarat/feedback.py` (identical to `dabarat --feedback`), plus a pre-rendered `"markdown"` string (used by CLI, verdict responses, and plan 002's palette command).
```json
{
  "verdict": "none",
  "summary": "",
  "file": "plan.md",
  "sourceKey": "1764698580000000000:48211",
  "round": 1,
  "notes": [{ "id": "a3f9", "type": "suggestion", "author": "Tom", "lines": [10, 11], "linesKey": "...", "stale": false, "round": 1, "section": "Weak points", "quote": "...", "comment": "...", "replies": [] }],
  "markdown": "verdict: none\n# Review: plan.md\n..."
}
```

### `GET /api/baseline?tab={id}[&window={key}]`
Returns the last version shown by `window` (defaults to `port:<port>`) for the tab's file, served from SQLite `versions.db`. Returns `{ "hash": null, "content": null, "window": "..." }` if no baseline has been recorded yet.

### `GET /api/review/wait?token={token}[&timeout={seconds}]`
Long-polls (up to 25 s per request) until review `token` leaves `pending` status (`decided`, `dismissed`, `superseded`, `detached`). Used by `dabarat --review --wait`.

### `GET /api/tags?tab={id}`
Returns tags array for a tab.
```json
{ "tags": ["draft", "research"] }
```

### `GET /api/recent`
Returns recently opened files list (max 20).
```json
{ "entries": [{ "path": "/path/to/file.md", "title": "My Document", "opened": "2026-02-18T..." }] }
```

### `GET /api/config`
Returns user config from `~/.dabarat/config.json`. Empty object `{}` if no config exists.
```json
{ "theme": "ink" }
```

### `GET /api/instances`
Returns all live dabarat instances on this machine (via `instances.discover_instances()` — PID files in `~/.dabarat/instances/` plus parallel 1 s HTTP probes of siblings). The self row's tabs come from in-memory `self._tabs` under lock, never a self-probe. Sorted by port, self first.
```json
{
  "instances": [
    { "port": 3031, "pid": 4242, "started": "2026-08-19T...", "isSelf": true,
      "tabs": [{ "filename": "file.md", "filepath": "/path/file.md" }] }
  ],
  "maxInstances": 5
}
```

### `GET /api/versions?tab={id}`
Returns SQLite-backed version history for a tab's file. Content-addressed zlib blobs with rename-surviving file identity.
```json
{ "versions": [{ "hash": "42", "date": "2026-02-18T...", "source": "save", "pinned": false, "label": null }] }
```

### `GET /api/version?tab={id}&hash={version_id}`
Returns file content at a specific version. Version refs are decimal IDs serialized under the legacy `"hash"` field.
```json
{ "content": "# Hello\n..." }
```

### `GET /api/diff-version?tab={id}&hash={version_id}`
Returns a side-by-side diff of a specific version against the current file content.
```json
{ "blocks": [{ "type": "change", "left": "old line", "right": "new line" }] }
```

### `GET /api/version/summary?tab={id}&hash={version_id}`
Returns a compact change excerpt for a version — the changed lines of the first hunk of a unified diff against its predecessor (first versions diff against empty). Backed by `history.version_change_summary()`: at most 2 changed lines plus 1 context line, 5000-line scan cap per side. 400 on a malformed ref, 404 when the version is missing.
```json
{ "lines": ["-old line", "+new line", " context line"], "truncated": false }
```
Lines carry unified-diff prefixes (`+`/`-`/` `); an identical-content version (restore-to-same) yields `lines: []`.

### `GET /api/versions/recent`
Returns the global activity feed — most recent versions across all files in the store, for the home screen and the panel's Activity mode.
```json
{ "versions": [{ "hash": "42", "date": "2026-02-18T...", "source": "save", "filepath": "/path/file.md", "filename": "file.md" }] }
```

### `GET /api/browse-dir?path={dir}`
Returns enriched directory listing with rich metadata for workspace cards. Results are cached in-memory with thread-safe locking; the key is `(dir_path, sorted (name, mtime_ns, size) tuples)` so same-second and size-only rewrites invalidate. Each file under 1 MB is read once; version counts come from a single batched `history.version_summaries` query.
```json
{
  "path": "/absolute/path",
  "parent": "/parent",
  "stats": { "fileCount": 12, "totalWords": 24600 },
  "entries": [
    {
      "type": "file",
      "name": "README.md",
      "path": "/absolute/path/README.md",
      "size": 3200,
      "mtime": 1708099200.0,
      "wordCount": 3200,
      "annotationCount": 4,
      "versionCount": 12,
      "headVersion": "412",
      "tags": ["draft"],
      "badges": { "type": "docs", "model": "opus-4.5" },
      "summary": "Zero-dependency Python markdown previewer...",
      "preview": "# Markdown Dabarat\n\nZero-dependency...",
      "previewImage": "/path/to/image.png"
    }
  ]
}
```
Metadata extraction (word count, summary, preview, image) gated behind 1MB file size check. A top-level `partial: <n>` counts per-file extraction failures (unreadable file, bad frontmatter, version lookup) — the listing is still returned.

### `GET /api/workspace`
Returns the active workspace object and its disk path, or `null` values if no workspace is active.
```json
{
  "workspace": {
    "version": "1.0",
    "name": "My Research",
    "folders": [{ "path": "/abs/path", "name": "Sources" }],
    "files": [{ "path": "/abs/path/README.md" }]
  },
  "path": "/abs/path/research.dabarat-workspace"
}
```

### `GET /api/workspaces/recent`
Returns recently opened workspaces (max 10).
```json
{
  "workspaces": [
    { "path": "/path/to/research.dabarat-workspace", "name": "Research", "lastOpened": "2026-02-20T..." }
  ]
}
```

### `GET /api/file-metadata?path={absolute_path}`
Returns enriched metadata for a single file (used for pinned workspace files).
```json
{
  "name": "README.md",
  "path": "/abs/path/README.md",
  "size": 3200,
  "mtime": 1708099200.0,
  "wordCount": 3200,
  "summary": "Zero-dependency Python...",
  "preview": "# Markdown Dabarat\n...",
  "badges": { "type": "docs" },
  "annotationCount": 4,
  "tags": ["draft"]
}
```
Metadata extraction gated behind 1MB file size check.

### `GET /api/preview-image?path={absolute_path}`
Serves image files for workspace card previews. Restricted to directories of open tabs, directories in the browse cache, and directories of recent-file entries (home cards reference files whose tabs are closed). Non-image MIME types are refused (403); a PDF figure reference is already resolved to its `.svg`/`.png` sibling upstream by `recent.browser_image_path()`.
```json
// Returns raw image bytes with correct Content-Type
```

### `GET /api/diff?tab={id}&against={path}`
Returns structured diff between current tab content and another file.
```json
{ "blocks": [...], "stats": { "added": 5, "deleted": 2, "changed": 3 }, "left_filename": "a.md", "right_filename": "b.md" }
```

### `GET /{path}`
Serves static files relative to the directories of open tabs. Used for images referenced in markdown. When the request carries `Sec-Fetch-Dest: image` (an `<img>` fetch) and the path is a `.pdf`/`.eps`, the same-stem `.svg`/`.png`/`.jpg`/`.webp` sibling is served instead; any other fetch of the same path returns the PDF bytes.

## POST Endpoints

### `POST /api/add`
Opens a file as a new tab. When `filepath` is relative and `tab` (or `fromTab`) is provided, resolves against THAT tab's directory (never silently falling back to the first tab; 404 if unknown). `auto: true` marks the tab as automation-pushed (hooks); auto tabs are capped at `MAX_AUTO_TABS` (env `DABARAT_MAX_AUTO_TABS`, default 30), oldest evicted on insert (tabs under pending review are exempt). `activate: true` advances the server's monotonic `activateSeq` counter on that tab (read non-destructively via `GET /api/tabs`) so running windows switch to it once.
```json
// Request
{ "filepath": "other-file.md", "tab": "abc123", "auto": false, "activate": false }
// Response
{ "id": "abc123", "filepath": "/absolute/path/other-file.md", "filename": "other-file.md", "activateSeq": 3 }
```

### `POST /api/close`
Closes a tab by ID.
```json
{ "id": "abc123" }
```

### `POST /api/close-bulk`
Closes tabs in one batch — `_tabs_lock` is held once for the whole operation and `_notify_tabs_changed()` fires once (one `tabs.json` write regardless of tab count). Modes: `"all"` (optionally sparing `keep`), `"others"` (spares `keep`), `"ids"` (closes exactly `ids`).
```json
// Request
{ "mode": "others", "keep": ["abc123"] }
// Response
{ "ok": true, "closed": 14 }
```
The client (`_closeBulk`) snapshots its tab state before the request and restores it on any non-2xx response or network failure, surfacing a `role="status"` banner — a server process older than this endpoint answers 404, and without the restore the 2s poll would silently resurrect every tab.

### `POST /api/rename`
Renames a tab's file on disk. Also renames sidecar annotation files.
```json
// Request
{ "tab": "abc123", "name": "new-name.md" }
// Response
{ "ok": true, "filepath": "/absolute/path/new-name.md", "filename": "new-name.md" }
```

### `POST /api/browse`
Opens macOS native file picker (osascript). Returns selected filepath or `cancelled: true`.
```json
{ "filepath": "/Users/tom/docs/file.md" }
```

### `POST /api/annotate`
Creates a new annotation. If type is `bookmark`, also persists to `~/.claude/bookmarks/`.
```json
{
  "tab": "abc123",
  "anchor": { "text": "selected passage", "heading": "section-id", "offset": 0 },
  "author": { "name": "Tom", "type": "human" },
  "body": "This needs revision.",
  "type": "comment"
}
```
Types: `comment`, `question`, `suggestion`, `important`, `bookmark`

### `POST /api/resolve`
Toggles resolved state (returns 409 `fileMissing` on ghost tabs). Resolved annotations are archived to `file.md.annotations.resolved.json`.
```json
{ "tab": "abc123", "id": "annotation-id" }
```

### `POST /api/reopen`
Moves a resolved annotation from `.annotations.resolved.json` back into the active sidecar, dropping duplicate ids across both files (writes active first, then archive). Returns 409 on ghost tabs, 404 if not found.
```json
// Request
{ "tab": "abc123", "id": "annotation-id" }
// Response
{ "ok": true, "annotation": { "id": "annotation-id", "resolved": false } }
```

### `POST /api/annotations/patch`
Refreshes v2 anchor fields (`v`, `prefix`, `suffix`, `headingText`, `pos`, `lines`, `linesKey`, `placedText`) by annotation id under the cross-process lock. Rejects stale `changeKey` with 409, skips deleted note ids (cannot resurrect deleted notes), never modifies `anchor.text`, and skips writing the sidecar if nothing changed.
```json
// Request
{ "tab": "abc123", "changeKey": "1764698580000000000:48211", "patches": { "a3f9": { "pos": 10432, "lines": [142, 143], "linesKey": "1764698580000000000:48211", "placedText": null } } }
// Response
{ "ok": true, "updated": 1, "skipped": 0, "written": true, "changeKey": "..." }
```

### `POST /api/baseline`
Records the last-shown version for a window + file in SQLite (`versions.db`). Defaults to the file's latest version (creating one if none exists yet).
```json
// Request
{ "tab": "abc123", "hash": "42", "window": "port:3031" }
// Response
{ "ok": true, "hash": "42", "window": "port:3031" }
```

### Review Protocol Endpoints (`POST /api/review/*`)
- **`POST /api/review/start`** `{ "filepath": "/abs/doc.md" }` (or `{ "tab": "..." }`): opens/reuses tab, supersedes any prior pending review for the same file (waiter exits 6), returns `{ "ok": true, "token": "...", "tab": "...", "round": 1 }`.
- **`POST /api/review/verdict`** `{ "token"?: "...", "tab"?: "...", "verdict": "approved"|"approved-with-notes"|"changes-requested", "summary"?: "..." }`: validates non-empty notes or summary for `changes-requested` / `approved-with-notes` (400), persists verdict to `reviews[]` in the sidecar (even if the CLI waiter detached), wakes waiter, and returns feedback + markdown.
- **`POST /api/review/heartbeat`** `{ "token": "..." }`: records browser liveness and clears the tab's `activate` flag.
- **`POST /api/review/dismiss`** `{ "token"?: "...", "tab"?: "...", "all"?: true }`: marks pending review(s) dismissed (waiter exits 4); accepts `sendBeacon` on `pagehide`.
- **`POST /api/review/detach`** `{ "token": "..." }`: marks pending review detached when a waiting CLI exits/times out.

### `POST /api/reply`
Adds a threaded reply to an existing annotation.
```json
{
  "tab": "abc123",
  "id": "annotation-id",
  "author": { "name": "Claude", "type": "ai" },
  "body": "Good point, I'll revise."
}
```

### `POST /api/delete-annotation`
Permanently deletes an annotation.
```json
{ "tab": "abc123", "id": "annotation-id" }
```

### `POST /api/save`
Saves edited content to file (atomic write via tempfile + `os.replace`). Snapshots pre-existing disk state and records a new version in SQLite version history (`~/.dabarat/versions.db`).
```json
// Request
{ "tab": "abc123", "content": "# Updated content\n...", "baseChangeKey": "1708099200123456789:3200" }
// Response
{ "ok": true, "mtime": 1708099200.0, "changeKey": "1708099201987654321:3210", "version": "42" }
```
Max content size: 10 MB. `baseChangeKey` is optional optimistic concurrency: when present and the file on disk no longer matches, the server answers `409 { "error": "conflict", "message": "...", "currentChangeKey": "..." }`; when the file was deleted the 409 carries `fileMissing: true` (recreation requires the client's explicit confirm). Retry without `baseChangeKey` to force-overwrite/recreate. The check-then-write runs under a server-side write lock shared with `/api/restore` and `/api/rename`, and the returned `changeKey` is the `fstat` of the exact bytes written.

### `POST /api/restore`
Restores file to a previous SQLite version.
```json
// Request
{ "tab": "abc123", "hash": "42" }
// Response
{ "ok": true, "content": "# Restored content\n...", "mtime": 1708099200.0, "changeKey": "1708099200123456789:3200" }
```

### `POST /api/version/pin`
Toggles the pinned state on a version.
```json
{ "tab": "abc123", "hash": "42" }
```

### `POST /api/version/label`
Sets or clears a label on a version.
```json
{ "tab": "abc123", "hash": "42", "label": "before refactor" }
```

### `POST /api/config`
Updates user config in `~/.dabarat/config.json`. Merges with existing config (atomic write via tempfile + `os.replace`). Accepts `theme` (validated against the 8 themes + `_custom`), `justify` (boolean), and `single_keys` (boolean); invalid values return 400.
```json
// Request
{ "theme": "ink", "justify": false, "single_keys": true }
// Response
{ "ok": true }
```

### `POST /api/recent/remove`
Removes a file from the recent files list.
```json
// Request
{ "path": "/absolute/path/to/file.md" }
// Response
{ "ok": true }
```

### `POST /api/tags`
Adds or removes a tag for a file.
```json
{ "tab": "abc123", "action": "add", "tag": "draft" }
{ "tab": "abc123", "action": "remove", "tag": "draft" }
```

## Workspace Endpoints

### `POST /api/workspace`
Creates or overwrites a `.dabarat-workspace` file. Sets active workspace server-side.
```json
// Request
{ "path": "/abs/path/research.dabarat-workspace", "data": { "version": "1.0", "name": "Research", "folders": [], "files": [] } }
// Response
{ "ok": true, "path": "/abs/path/research.dabarat-workspace" }
```

### `POST /api/workspace/open`
Reads, validates, and activates a workspace. Adds to recent list.
```json
// Request
{ "path": "/abs/path/research.dabarat-workspace" }
// Response — workspace JSON
{ "version": "1.0", "name": "Research", "folders": [...], "files": [...] }
```

### `POST /api/workspace/close`
Deactivates the current workspace. Clears server-side state.
```json
// Response
{ "ok": true }
```

### `POST /api/workspace/add-folder`
Appends a folder to the active workspace. Writes back to disk.
```json
// Request
{ "path": "/abs/folder/path", "name": "Optional Label" }
// Response — updated workspace JSON
```

### `POST /api/workspace/add-file`
Appends a pinned file to the active workspace. Writes back to disk.
```json
// Request
{ "path": "/abs/path/file.md" }
// Response — updated workspace JSON
```

### `POST /api/workspace/remove`
Removes a folder or file entry from the active workspace. Writes back to disk.
```json
// Request
{ "path": "/abs/path", "type": "folder" }  // or "file"
// Response — updated workspace JSON
```

### `POST /api/workspace/rename`
Renames the active workspace. Writes back to disk.
```json
// Request
{ "name": "New Name" }
// Response — updated workspace JSON
```

### `POST /api/workspace/save-as`
Opens macOS native save dialog, creates a new `.dabarat-workspace` file. Activates it.
```json
// Request
{ "name": "Research" }
// Response
{ "filepath": "/chosen/path/Research.dabarat-workspace" }
```

### `POST /api/browse-folder`
Opens macOS native folder picker dialog.
```json
// Response
{ "folderpath": "/Users/tom/Documents/sources" }
```

### `POST /api/browse-file`
Opens macOS native file picker dialog (restricted to markdown files).
```json
// Response
{ "filepath": "/Users/tom/Documents/README.md" }
```

### `POST /api/export-pdf`
Exports the active tab as a PDF via headless Chrome. Opens macOS save dialog for output path. Preserves the active theme and supports paper size, page numbers/title footer, heading page breaks, justify, and open-note endnotes.
```json
// Request (all fields optional)
{
  "tab": "abc123",
  "theme": "mocha",
  "paper": "letter",
  "pageNumbers": false,
  "footer": false,
  "footerTitle": "",
  "breakBefore": "h2",
  "justify": false,
  "endnotes": true
}

// Response (success)
{ "ok": true, "path": "/Users/tom/Documents/README.pdf", "filename": "README.pdf" }

// Response (cancelled by user)
{ "cancelled": true }

// Response (error)
{ "error": "Chrome not found" }
```
Requires Chrome/Chromium installed. Uses headless Chrome CDP (`Page.printToPDF` over WebSocket) with a render-complete sentinel handshake so JS rendering and images finish before printing. Timeout: 30s per phase.

## Instance Endpoints

### `POST /api/shutdown`
Gracefully shuts down this instance. Responds `{"ok": true}` first, then a daemon thread sleeps ~200ms (letting the response flush) and calls `server.shutdown()`. `serve_forever` unwinds through the normal exit path — PID file and `tabs.json` are cleaned up.
```json
{ "ok": true }
```

### `POST /api/instances/shutdown`
Shuts down a sibling instance by port — a server-to-server proxy, since a browser cross-port fetch would fail the sibling's strict Origin check. Validates the port (integer, 1–65535, not self), then makes a urllib POST to the sibling's `/api/shutdown` with header `Origin: http://127.0.0.1:{port}`. No CSRF relaxation and no CORS anywhere. 502 when the sibling is unreachable.
```json
// Request
{ "port": 3032 }
// Response
{ "ok": true }
```
