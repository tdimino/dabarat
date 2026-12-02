---
title: "feat: Dabarat server side—annotation integrity, storage, feedback CLI, review protocol, PDF, Finder"
type: feat
status: active
date: 2026-12-02
project: /Users/tomdimino/Desktop/Programming/dabarat
sibling: docs/plans/2026-12-02-002-feat-frontend-reading-controls-plan.md
---

# Dabarat server side—annotation integrity, storage, feedback CLI, review protocol, PDF, Finder

## Overview

The server, storage, CLI, PDF and macOS half of a review of Dabarat at `ee7297b` (2026-09-07). The front-end half (keyboard controls, reading surface, note placement, block patching, verdict bar) was split out to plan 002, `docs/plans/2026-12-02-002-feat-frontend-reading-controls-plan.md`. Item IDs are shared between the two files; an item with a half in each is marked.

What remains here, in order:

1. **Stop losing notes.** The server permanently deleted any annotation whose anchor was not an exact substring of the raw Markdown. Fixed 2026-12-02 (1a). The sidecar still has no protection against two processes writing it.
2. **Make stored state trustworthy.** Resolve is one-way, bookmark snippets are orphaned on delete, paths resolve against the wrong tab.
3. **Close the loop with the agent.** The reader can annotate an agent-written document but cannot hand the annotations back in a form the agent can act on.
4. **Export and launch.** PDF has one paper size and no page numbers; every Finder open spawns a new window.

Each numbered item is sized to ship alone.

## What exists today

Sources: repo research¹, earlier plans², flow review. *(inferred)* marks an effect read in code but not reproduced.

### Server-side defects

| # | Defect | Evidence |
|---|---|---|
| D1 | Notes were deleted when their anchor text was not an exact substring of the source. **Fixed 2026-12-02**; `scripts/verify/phase19_orphans.py` failed 3 of 5 before and passes after. | `dabarat/annotations.py`, `dabarat/server.py` |
| D3 | Resolve is one-way. Resolved notes move to `.annotations.resolved.json`, which nothing reads back. Resolve writes the archive before the active list. | `server.py:1425-1437` |
| D4 | The server resolves a bare file name from the palette against the first tab's folder. | `server.py:1169-1174` |
| D7 | Deleting a bookmark note leaves its snippet in `~/.claude/bookmarks/`; neither the snippet nor its INDEX row records the note id. Bookmark writes are neither atomic nor locked. | `bookmarks.py:46-97` |
| D11 | Every Finder open spawns a new app window instead of focusing the running one; the helper hard-codes port 3031; the app has no icon. | `macos/build.sh:82`, `:132-210` |
| D14 | The sidecar lock is a `threading.RLock` and holds inside one process only, but every window is its own server process and `--annotate` is another. | `annotations.py:36-54`, `__main__.py:228` |
| D15 | Annotations are re-read from disk every 500 ms with no change-key short-circuit, unlike the content poll. | `static/js/polling.js:250-284` |
| D16 | `cmd_serve` prints startup banners to stdout, which would pollute any output a script parses. | `__main__.py:779-795` |
| D17 | After a rename in one instance, another instance's ghost tab creates a fresh sidecar under the old name. *(inferred)* | flow review |

### Gaps

- **Review.** No way to export open notes for an agent, no way for the agent to reply to or resolve a note, no verdict.
- **PDF.** Letter only, no page numbers, header or footer; ignores the justify preference; only macOS Chrome paths are searched.
- **Housekeeping.** No `DESIGN.md` or `.design-context.md`, both required for UI projects by the Programming-level `CLAUDE.md`. `CHANGELOG.md` stops at 2026-05-01. `plans/INDEX.md` lists plan 012 as in progress. `macos/build.sh` tells users to run `pip install -e .`, which `CLAUDE.md` says breaks Finder. Docs describe tab IDs as SHA-256 of the path; they are `uuid4().hex[:8]` (`server.py:175`). `README.md:47` claims lightbox zoom.

### Decisions that stand

- Stdlib-only Python; no pip dependencies.
- The source Markdown is never modified by annotation.
- Only an explicit delete removes a note (2026-12-02).
- Server handlers never index `self._tabs` directly; every shared module-level dict sits under a lock.
- Every change is revertible through the version store.

## Proposed solution

### Track 1—Integrity

| ID | Change | Cost |
|---|---|---|
| 1a | **Never delete a note the reader did not delete** (server half). **Done 2026-12-02**: `GET /api/annotations` only reads; `cleanup_orphans` and the `annotations_dirty` flag are gone. The Unanchored group is in plan 002. | done |
| 1g | **Lock the sidecar across processes.** `annotations.locked()` takes an `fcntl.flock` on a lock file as well as the in-process lock. Fixes D14. | S |
| 1b | Resolved notes become readable (server half): `GET /api/annotations` can return the archive, and a reopen route moves a note back, dropping duplicate ids. Fixes D3. | S |
| 1c | Path resolution uses the requesting tab (server half): open and compare resolve against the tab named in the request, never the first tab. Fixes D4. | S |
| 1e | Bookmark delete removes the snippet. New bookmarks write the note id into the snippet and its INDEX row, and the note stores its snippet filename; existing snippets are left alone, and resolve or reopen never touches a snippet. Bookmark writes reuse the sidecar's lock-and-replace helper. Fixes D7. | S |
| 1i | Give the annotation poll a change key (`st_mtime_ns:size` of the sidecar) so an unchanged sidecar answers without a read. Fixes D15. | S |
| 1j | A ghost tab never writes a sidecar. Fixes D17 after reproduction. | S |

### Track 2—Controls (server and macOS halves)

| ID | Change | Cost |
|---|---|---|
| 2c | `single_keys` whitelisted in `/api/config` and stored in `~/.dabarat/config.json`, so the switch applies in every window. | S |
| 2h | Finder opens focus the running window and add a tab; the helper reads the port from the instance registry. App icon built from `tanit.svg`. Fixes D11. | S–M |

### Track 4—Review loop

| ID | Change | Cost |
|---|---|---|
| 4b | Baseline for "what changed" (server half): record the last version each window showed per file, served from the version store. | S |
| 4c | **Anchor schema v2** (storage half): accept and preserve the v2 fields, and add a patch-by-id route for anchor refreshes. Matching is in plan 002. Builds on 1g. | S |
| 4d | **Feedback export.** `dabarat --feedback file.md [--json]` prints open notes in document order: note id, type, author, source line span, section, quoted text, comment, replies. `dabarat --reply ID` and `--resolve ID` let the agent answer. One server function serves the CLI and the palette. | M |
| 4e | **Review mode** (protocol half). `dabarat --review file.md --wait` brings the document forward and blocks until a verdict is chosen, then prints the 4d feedback and exits with a code per verdict. The verdict bar is in plan 002. Depends on 4d. | L |
| 4f | PDF options: page numbers and a title footer, A4 or Letter, break before `h1`/`h2`, honour justify, and open notes printed as endnotes with numbered markers. | M |

### Later

CriticMarkup export of suggestions; moving tabs between windows (deferred in the 2026-08-19 plan); Chrome discovery beyond macOS paths.

## Technical approach

### Anchor schema v2, as stored (4c)

```json
{
  "anchor": {
    "v": 2,
    "text": "the server resolves it against the first tab's folder",
    "prefix": "They send only file.name; ",
    "suffix": " (server.py:1169-1174).",
    "headingText": "Weak points",
    "pos": 10432,
    "lines": [142, 143],
    "linesKey": "1764698580000000000:48211",
    "placedText": null
  }
}
```

- The server stores these fields and never interprets `text`, `prefix`, `suffix` or `pos`; the client measures and matches them (plan 002).
- **`text` is the quote as the reader selected it and is never rewritten** by any route.
- `lines` is the source line span of the enclosing block and `linesKey` the file change key it was measured against. The feedback export reads both and labels a span "as of an earlier version" when the key no longer matches. The server needs no Markdown parser.
- A v1 anchor (`{text, heading, offset: 0}`) is valid forever. A sidecar may hold both versions.
- `--annotate` keeps writing v1; the client upgrades the note the first time it places it.

**Patch-by-id route.** A window refreshes `pos`, `lines`, `linesKey` and `placedText` through one route, under the cross-process lock (1g). Ids no longer in the sidecar are skipped, so a stale window cannot bring back a deleted note. A patch whose change key is not the file's current one is rejected. A patch that changes nothing does not write.

### Feedback format (4d)

```markdown
verdict: changes-requested
# Review: plans/2026-12-02-example.md
3 open notes · round 2 · source 1764698580000000000:48211

Summary: the phase order is right; the defaults are not.

## 1. [a3f9] Suggestion · Tom · lines 142–143 · § Weak points
> the server resolves it against the first tab's folder

Resolve against the tab that sent the request.

## 2. [c71e] Question · Tom · line 201 (as of an earlier version) · § Phases
> ships behind a setting

Which default?
  ↳ Claude: off until 2c lands.
```

The first stdout line is always `verdict: <word>` (`none` for a bare `--feedback`). `--json` emits `{verdict, summary, file, sourceKey, round, notes: [{id, type, author, lines, linesKey, section, quote, comment, replies}]}`. Everything else, including the startup banners of D16, goes to stderr. `--reply ID --comment "…"` and `--resolve ID` are the agent's way back; `--annotate` remains for new notes from the agent. "Open notes" excludes the agent's own notes and marks which round each belongs to.

### Review mode (4e)

| Exit | Meaning |
|---|---|
| 0 | Approve |
| 3 | Approve with notes (feedback on stdout) |
| 2 | Changes requested (feedback on stdout and stderr, since Claude Code hooks pass stderr to the model on exit 2) |
| 4 | Dismissed: tab or window closed without a verdict |
| 5 | `--timeout` reached |
| 6 | Superseded by a newer review of the same file |
| 1 | Error |

- **The waiting CLI is always a client.** If no server is running it starts a detached one, so a verdict or a killed agent never takes the window and its other tabs down. It skips the AppleScript reuse dialog, which would block an agent with nobody at the screen, and prefers the instance that already has the file.
- **Bringing the tab forward.** `/api/add` has no focus signal today; `/api/tabs` gains an "activate, review pending" flag. The tab is exempt from auto-tab eviction (`server.py:183-187`) until the review ends. Review state keyed by tab id goes through the locked tab helpers; tab ids are random and lost on restart, so the review token, not the tab id, identifies a review.
- **Knowing the window closed.** Hidden windows send no requests (`polling.js:116-119`), so silence proves nothing. The server accepts a heartbeat and a `pagehide` beacon while a review is pending; a tab closed through `/api/close` counts as dismissed, as do `Cmd+W` and `Cmd+Q`.
- **Concurrency.** Each invocation carries a review token. A newer review of the same file supersedes the older, whose waiter exits 6.
- **Agent killed.** The pending review ends when the waiter disconnects, and a verdict chosen afterwards is saved to `reviews[]` in the sidecar for a later `--feedback`.
- **Validation.** Request changes needs a note or a summary; the server enforces what the bar enforces.

### PDF (4f)

Page numbers and the title footer use CDP `Page.printToPDF` with `displayHeaderFooter` and a footer template; the present `@page { margin: 0.5in 0 }` and `preferCSSPageSize` arrangement stays, with the bottom margin widened only when a footer is on. Paper size and break rules are CSS, passed as query parameters beside `?export=1` and `?justify=1`. Endnotes are rendered by the export page from the sidecar: a numbered marker at each placed note, a "Notes" section at the end, unplaced notes listed last with their quote.

## Implementation phases

Each line is one task and one commit, with its regression net. Tasks touching more than three files are split before work starts.

**Phase 0—Prerequisites**
- [x] `.design-context.md` via `/shape` and `DESIGN.md` via `/design-md`, derived from `agent_docs/color-system.md` and `agent_docs/ui-chrome.md`; `npx @google/design.md lint` passes. Gates plan 002.
- [x] Doc drift: `README.md:47`, `macos/build.sh` install line, tab-ID description, `plans/INDEX.md`, `CHANGELOG.md` through September.

**Phase 1—Integrity**
- [x] 1a, server half: `scripts/verify/phase19_orphans.py` first, failing; then stop the deletion in `annotations.py` and `server.py`.
- [x] 1g: cross-process lock, with a check that runs `--annotate` against a serving instance in a loop and counts notes.
- [x] 1b, 1c, 1e, 1i, 1j, each with its own failing check first.

**Phase 2—Storage for the client** (2c, 4b, 4c)
- [x] `single_keys` in config; last-shown version per window; v2 anchor fields and the patch-by-id route. Extend phase 19: a stale patch cannot restore a deleted note.

**Phase 3—Feedback** (4d)
- [x] One feedback function; `--feedback`, `--json`, `--reply`, `--resolve`; banners to stderr.

**Phase 4—Review protocol** (4e)
- [x] Confirm current Claude Code hook behaviour for a blocking command first (decision 3).
- [x] Review token, activate flag, heartbeat and verdict routes; `--wait`, `--timeout`; exit-code table as a check.

**Phase 5—Export and launch** (4f, 2h)
- [x] 4f: PDF options (A4/Letter, page numbers & title footer, break before `h1`/`h2`, justify, open-note endnotes) across all 8 themes.
- [x] 2h: Finder helper reads instance registry, focuses running window, activates tab, builds `Dabarat.icns` from `tanit.svg`.

## Alternatives considered

- **Mark orphans server-side and keep auto-cleanup behind a setting.** Rejected: a setting that deletes the reader's writing has no good default, and the Unanchored group gives a one-click delete.
- **File watching instead of polling.** `kqueue` or `watchdog` would cut latency, but polling already short-circuits on `mtime_ns:size`, the stdlib has no portable watcher, and block patching (plan 002) removes the cost that made polling feel heavy. 1i gives the annotation poll the same short-circuit.
- **A Markdown parser on the server for line spans.** Would let `--feedback` compute spans with no window open, at the cost of the stdlib-only rule or a second parser to keep in step with marked. The client-measured `lines` with `linesKey` is honest about staleness instead.
- **Adopting Plannotator.** It owns the plan-approval hook well⁵, but it has no themes, history, workspaces or sidecar format, and Dabarat's `--annotate` channel and plan hook already exist. Its feedback format is the part worth taking.

## System-wide impact

- **Error propagation.** Sidecar OSErrors already surface through `_dispatch_guarded` as a `sidecar: true` 500; the new routes (reopen, patch-by-id, verdict) join `_SIDECAR_ROUTES`. A `flock` that cannot be taken within a bound fails the request; it never proceeds unlocked.
- **State lifecycle.** 1a changed the sidecar from self-pruning to append-until-deleted; notes already deleted are not recoverable. An older Dabarat reading a v2 sidecar ignores unknown anchor keys. Two windows on one file are two processes, so anchor refreshes depend on 1g and the patch-by-id rule. Resolve writes the archive before the active list, so Reopen drops duplicate ids.
- **API surface parity.** Feedback is reachable three ways (CLI, palette, verdict) and comes from one server function. `--annotate`, `--reply` and `--resolve` go through the same locked helpers as the HTTP routes.
- **Integration scenarios.**
  1. `--annotate` in a loop against a serving instance while a window posts replies: no note or reply is lost.
  2. Window A deletes a note; window B, still holding it, sends an anchor patch: the note stays deleted.
  3. `dabarat --review plan.md --wait` from an agent with no server running; the reader adds two notes and chooses Request changes; the agent receives both with line spans and exit code 2, and the window stays open.
  4. The agent is killed mid-review; the reader chooses a verdict anyway; a later `--feedback` returns it.
  5. `--feedback` on a file with frontmatter, run after the file changed with no window open: spans are labelled "as of an earlier version".

## Acceptance criteria

### Functional
- [x] The note count is unchanged when a passage is rewritten or removed (`phase19_orphans.py` V1–V5).
- [x] The note count is also unchanged across: file deleted and restored, file renamed, server restart, concurrent `--annotate` write, write from a second instance, resolve then reopen (`phase20_server_integrity.py` V1–V10).
- [x] A resolved note can be fetched and reopened through the API (`phase20_server_integrity.py` V2, V10).
- [x] Open and compare work for a tab whose folder differs from the first tab's (`phase20_server_integrity.py` V3).
- [x] Deleting a bookmark note created after 1e removes its snippet and INDEX row (`phase20_server_integrity.py` V4).
- [x] An unchanged sidecar is not re-read by the annotation poll (`phase20_server_integrity.py` V5).
- [x] `dabarat --feedback` on a file with frontmatter reports line spans that match `sed -n` on the source, and marks stale ones (`phase22_feedback_cli.py` V1–V5).
- [x] `--review --wait` returns each exit code in the table under the matching scenario, and its first stdout line is `verdict: <word>`; nothing else reaches stdout but the feedback (`phase23_review_protocol.py` V1–V11).
- [x] PDF export produces page numbers, A4 and Letter, and an endnotes section, in all eight themes (`phase24_export_and_launch.py` V1–V3).
- [x] Opening a second file from Finder adds a tab to the running window (`phase24_export_and_launch.py` V4).

### Quality gates
- [x] Each defect fix begins with a check that fails before it.
- [x] Reinstall, restart every instance and confirm the served bundle from `cd ~` before calling a change verified.

## Risks

| Risk | Mitigation |
|---|---|
| `flock` behaves differently on network or synced folders. | Bound the wait, fail loudly, keep the atomic replace; note the limit in `server-internals.md`. |
| A blocking `--wait` does not fit current Claude Code hooks. | 4d stands alone; confirmed current Claude Code hooks block on exit code 2 and feed stderr directly to Claude as model context (verified 2026-12-02). |
| Line spans go stale between measurement and export. | `linesKey`, the "earlier version" label, and a re-place of every note when a verdict is chosen. |
| The sidecar grows without bound on a heavily rewritten document. | Bulk delete in the Unanchored group (plan 002); no automatic pruning. |
| Detached server started by `--review` outlives its purpose. | It is an ordinary instance: visible in the instance menu, subject to the instance cap. |

## Decisions for Tom

1. **Orphan policy (1a).** Taken 2026-12-02: keep everything.
2. **Verdict vocabulary (4e).** Approve, Approve with notes, Request changes.
3. **Blocking review (4e).** The survey reports that Plannotator stopped blocking on recent Claude Code versions; this was not checked here. 4d is useful with or without a blocking `--wait`, so 4e is confirmed against current hook behaviour before it is built.
4. **Order.** Phase 1, then Phase 2 (which unblocks plan 002's anchor work), then Phase 3.

## Documentation plan

- `agent_docs/server-internals.md`: cross-process lock, patch-by-id, review state.
- `agent_docs/api-reference.md`: reopen, anchor patch, feedback and review routes.
- `README.md`: review workflow, `--feedback`, `--review`.
- `CHANGELOG.md`: brought current, then one entry per shipped item.

## Sources

**Internal**
1. Repo research, 2026-12-02: `.subdaimon-output/repo-research.md`.
2. Earlier plans and rules: `CLAUDE.md`; `agent_docs/server-internals.md`; `docs/plans/2026-08-19-001-feat-instances-tabs-history-contrast-plan.md`; `docs/plans/2026-09-06-001-refactor-aesthetic-color-optimization-plan.md`; `plans/INDEX.md`.
3. Comparable-apps survey, 2026-12-02: `.subdaimon-output/comparable-apps-survey.md`.

**External**
4. Hypothesis, W3C Web Annotation Data Model: https://www.w3.org/TR/annotation-model/
5. Plannotator: https://github.com/backnotprop/plannotator · https://docs.plannotator.ai/open-source/workflows/annotations-and-feedback · https://docs.plannotator.ai/open-source/reference/external-annotations
13. Typora export: https://docs.typora.io/guide/export · Marked 2 export settings: https://marked2app.com/help/Settings_Export.html

Source numbers match plan 002; 6–12, 14 and 15 are cited only there.
