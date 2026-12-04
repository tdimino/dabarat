<p align="center">
  <img src="tanit.svg" alt="Tanit" width="120">
</p>

# Dabarat

AI-native markdown previewer with annotations, bookmarks, and live reload. Zero dependencies.

![Dark theme overview](screenshots/01-dark-full.png)

## Features

- **Live-reload preview**—500ms polling detects file changes automatically
- **Light on the wire**—HTTP/1.1 keep-alive, gzip, and an ETag on the shell; polls send `since=<changeKey>` and get a one-line reply when nothing moved; hidden windows back off to 5s; inactive tabs load on first activation, not at startup
- **Keyboard and screen-reader access**—the tab strip is a real `tablist` (arrow keys, Home/End, Delete to close), dialogs and the palette trap and return focus, landmarks (`main`/`article`/`aside`) throughout, status banners announce via `aria-live`
- **Hostile markdown stays inert**—every render passes through DOMPurify (pinned, SRI-checked, with an offline fallback), files served from a document's folder are `nosniff` and anything a browser would script (html, svg, xml) renders sandboxed, and cross-site GETs to the API are refused alongside the existing POST origin check
- **Multi-tab support**—open multiple `.md` files; cross-file linking via `--add`
- **Tab management at scale**—Close Others / Close All (confirmed), `Ctrl+Tab` cycling (`Cmd+Opt+←/→` fallback), middle-click close, and a searchable overflow menu with per-row close for 90-tab sessions. Tabs pushed by automation (`/api/add` with `auto: true`, as the Claude Code plan hook does) are capped at `DABARAT_MAX_AUTO_TABS` (30) so a long-lived window never silts up
- **Tab reuse with window picker**—launching a new file while the server is running shows a dialog with currently open files; when multiple windows are running, pick which window to add to
- **Instance monitoring**—status-bar port indicator with a sibling-count badge; its dropdown lists every running window's open files with Focus and Shut Down actions
- **5 annotation types**—Comment, Question, Suggestion, Important, Bookmark, each with its own highlight colour and underline style (solid, dotted, dashed, double, wavy), so types read apart without relying on colour
- **OS contrast settings**—"Increase contrast" deepens body and secondary text in every theme; Windows forced colours keeps highlights and their underlines
- **Selection-based carousel**—select any text, pick an annotation type from the floating UI
- **Dismissible notes panel**—the × in the panel header hides it at any window width (remembered across reloads) and the floating Notes button brings it back; the Edit/History/Justify floats sit beside the panel, never on top of it
- **Threaded replies**—reply to any annotation inline
- **Resolve/archive workflow**—resolved annotations move to a separate archive file
- **Global bookmark index**—bookmarks persist to `~/.claude/bookmarks/` with an `INDEX.md` and per-snippet files
- **Notes outlive their passage**—when anchored text is rewritten or deleted, its annotations stay in the sidecar until you delete them
- **Sidecar integrity**—annotation writes are locked and atomic (tempfile + rename); a sidecar that fails to parse is quarantined as `.corrupt-<ts>` and reported, never silently overwritten
- **12 themes with cross-window persistence**—6 dark (Kaphtor, Plasma, Ink, Mocha, Rosé Pine, Tokyo Storm) + 6 light (Kaphtor Day, Plasma Light, Vellum, Latte, Rosé Pine Dawn, Tokyo Light), toggled in the status bar or settings panel. Kaphtor, the default on a fresh install, is a printed dictionary: serif headings at regular weight, ink links with a grey rule, mono labels. Plasma is a product workspace: one grotesk at two weights, a single ground, a floating rail. Both pairs name Neue Haas Grotesk first and fall back to Inter Tight. Theme choice persists to `~/.dabarat/config.json` so new windows on different ports inherit the same theme. Ink and Vellum are *The Scholar's Codex* pair: parchment-and-iron-gall register with tungsten gold and rubricated red-ochre signature accents. Every theme is contrast-audited (WCAG AA) by `scripts/color-audit/`—zero failures across all 12, enforced by a color-role token layer. Light themes carry accent washes instead of grey slabs: a blue-tinted home ground and tab bar, and a rose inline-code pill.
- **Resizable TOC sidebar**—drag the right edge to adjust width (persisted across sessions)
- **Deterministic TOC navigation**—clicks always jump (even re-clicks on the same heading), with scroll-spy highlighting, deep-link `#hash` support, and stale-hash cleanup across tabs and re-renders
- **Justified text mode**—floating mauve button toggles `text-align: justify` with auto-hyphenation on paragraphs and list items (headings, code, and tables untouched). Also via command palette. Preference persists across reloads and windows via localStorage and `~/.dabarat/config.json`
- **Full biblical Hebrew rendering**—Noto Sans/Serif Hebrew fallback fonts cover the complete niqqud and cantillation range (including rarities like qamats qatan U+05C7) in every context: body, headings, blockquotes, and italics. Downloaded only when a page actually contains Hebrew
- **Conflict-safe editing**—saves carry a change key; external modifications during edit mode surface a reload banner instead of silently clobbering, deleted files 409 before recreation, and sleep/wake cycles no longer trigger false "server unreachable" warnings
- **Crash recovery**—tab sessions persist per port; an unclean exit restores your open tabs on the next launch (sessions over 20 tabs ask first), and a live server is never killed by a second launch
- **Ghost tabs**—deleted or moved files keep serving cached content with a dimmed strikethrough tab and status banner; saving recreates the file
- **Switchable emoji styles**—Twitter (Twemoji), OpenMoji, Google Noto Color Emoji, or native OS emoji
- **Command palette**—`Cmd+K` / `Ctrl+K` for quick access to commands, tabs, and recent files
- **File tagging**—predefined + custom tags as colored pills in palette header, status bar, and tab bar
- **Prompt engineering support**—`.prompt.md` files with YAML frontmatter render metadata indicator bars and variable highlighting. The frontmatter dialog (click the bar, or Enter on it) lays every field out as a color-coded key/value grid—nested objects as inset sub-grids, arrays as pills, URLs as links—with full keyboard and screen-reader support
- **PDF figures**—`![fig](tree.pdf){width=100%}` (the Pandoc/LaTeX idiom) previews via the same-stem `.svg`/`.png` sibling, in the document and on home cards; plain `[links](doc.pdf)` still open the PDF
- **WYSIWYG editing**—`Cmd+Shift+E` or click the floating pencil button to edit in a rich-text Tiptap/ProseMirror surface with full visual parity to read mode (matched typography, font sizing, and line height). Bold, italic, headings, lists, task lists, tables, code blocks, blockquotes, links, and images—all rendered inline. Links and images survive edit-save round-trips (Link extension with autolink + linkOnPaste, Image extension). Saves to clean markdown via tiptap-markdown. Falls back to raw textarea if CDN is unavailable
- **Footnotes**—`[^ref]` syntax renders as superscript numbered links with a compact footnote section at the bottom (via `marked-footnote`). Auto-numbered, with backref arrows. Preserved through WYSIWYG editing round-trips
- **Side-by-side diff**—compare any two markdown files with word-level granularity, synchronized scroll; leave with the header's **Exit compare** button or `Esc`
- **Version history**—SQLite-backed timeline (`~/.dabarat/versions.db`) where every save and external edit is versioned automatically. Content-addressed zlib blobs with rename-surviving file identity. Pin, label, compare any version against current via `Cmd+Shift+H` or command palette, one-click restore. The panel names its file (or "Activity" for the all-files timeline), and each row expands to an excerpt of the first changed lines. Day separators, source badges, delegated event handling. Legacy git history imported once on first run
- **Workspace system**—VS Code-style `.dabarat-workspace` files with multi-root folders and pinned files
- **Image lightbox**—click any content image for overlay with blur backdrop and keyboard nav
- **Motion One animations**—staggered card entrance, sidebar cascade, view transitions; progressive enhancement
- **Agent review loop**—export structured feedback with `dabarat --feedback file.md [--json]`, reply or resolve notes from the CLI (`--reply ID`, `--resolve ID`), or block on a reader verdict with `dabarat --review file.md --wait` (exit codes 0 Approve, 3 Approve with notes, 2 Changes requested with feedback on stdout and stderr, 4 Dismissed, 5 Timeout, 6 Superseded). The verdict buttons are not in the window yet: until they ship, a verdict is a `POST /api/review/verdict`, closing the tab in the app dismisses, and closing the browser window does not end the wait—pass `--timeout` when an agent blocks on it
- **PDF export**—CLI or browser (`Cmd+K` → "Export PDF...") via headless Chrome CDP with theme preservation, Letter/A4 paper sizes, page numbers and title footer, `h1`/`h2` page breaks, justify support, and open annotations printed as numbered endnotes
- **Finder integration (macOS)**—`Dabarat.app` registers as default `.md` handler with a Tanit icon, discovers running instances via the instance registry, adds tabs, and focuses the existing window

## Quick Start

```bash
python3 -m dabarat document.md
```

Opens in Chrome `--app` mode (falls back to default browser). No install, no build step, no dependencies.

```bash
# Multiple files
python3 -m dabarat file1.md file2.md

# Tab reuse—if the server is already running, new files open as tabs automatically
python3 -m dabarat another-file.md

# Open a workspace (multi-root folders + pinned files)
python3 -m dabarat --workspace research.dabarat-workspace

# Custom port and author
python3 -m dabarat document.md --port 8080 --author "Alice"

# Annotate from CLI (no browser needed)
python3 -m dabarat --annotate document.md \
  --text "some passage" --comment "This needs revision" --type suggestion
```

## Screenshots

### Annotation Panel

![Light theme with TOC sidebar, annotations panel, and background image](screenshots/03-annotations.png)

*Catppuccin Latte with background image, TOC sidebar, and annotation panel. Select any text to leave a note—each annotation is anchored to a specific passage with author, timestamp, and type badge.*

### Light Theme—Workspace with Smart Badges

![Light theme workspace showing Recent Files with smart badges and directory browser](screenshots/02-light-workspace.png)

*Workspace home in Catppuccin Latte. Recent Files view with smart badges (plan, readme, changelog, agent config), markdown previews, word counts, and directory browser sidebar.*

### Workspace Home with Quotes

![Workspace home screen with empty state quote and background image](screenshots/05-workspace-home.png)

*Empty workspace home with curated quotes cycling every 5 minutes. Background image visible through semi-transparent surfaces. Directory browser in the sidebar.*

## How It's Different

| Feature | Dabarat | markdown-annotations-svelte | md-review | Specmark |
|---------|---------|---------------------------|-----------|----------|
| Dependencies | **0** (Python stdlib) | Svelte + npm ecosystem | Node.js + npm | Web service |
| Annotation types | 5 (comment, question, suggestion, flag, bookmark) | Comments only | Inline comments | AI feedback |
| Themes | 12 (6 dark + 6 light, incl. Ink/Vellum scholar pair) | Basic | Terminal | Web UI |
| Live reload | Yes (500ms) | No | No | N/A |
| Multi-tab | Yes | No | Yes | No |
| Threaded replies | Yes | No | No | No |
| Bookmark persistence | Global index | No | No | No |
| Tab reuse + window picker | Yes (multi-instance) | No | No | No |
| Multi-root workspaces | Yes (.dabarat-workspace) | No | No | No |
| WYSIWYG editing | Yes (Tiptap) | No | No | No |
| Cross-file links | Yes | No | No | No |
| Last updated | 2026 | 2020 (abandoned) | 2026 | 2026 |

### Why this exists

Most markdown annotation tools either require a heavy framework (Svelte, React, Electron) or operate only in the terminal. This tool is:

- **Zero-dependency**—pure Python stdlib server. No npm, no pip install, no build step.
- **Modular**—13 Python modules + 16 JS modules + 14 CSS modules, concatenated at serve time into a single HTML document. Radius, z-index, elevation, duration, easing, and font stacks are tokens in `theme-variables.css`; regression scripts in `scripts/verify/` guard navigation, transport, tokens, sidecar integrity, review protocol, and PDF export.
- **AI-native**—built for Claude Code workflows. Annotate from CLI, bookmark to `~/.claude/`.
- **Beautiful**—Catppuccin theming with Cormorant Garamond, DM Sans, and Victor Mono typography. Motion One animations for staggered card entrance, sidebar cascade, and view transitions.

CDN scripts load in two tiers. marked.js, marked-footnote, highlight.js, Phosphor Icons, Twemoji, and Motion One load on first page view (pinned versions with subresource-integrity hashes) and are cached by the browser. Tiptap (first edit-mode entry), Vibrant.js (the image-theme command), and the Noto Hebrew fonts (first document containing Hebrew) load on demand. Motion One and Tiptap are optional—animations fall back to CSS `@keyframes` and the WYSIWYG editor falls back to a raw textarea if their CDNs are unavailable. Once each tier has loaded once, the tool works offline; a feature you never triggered while online fetches its script the first time you use it.

## CLI Reference

```
dabarat <file.md> [file2.md ...] [OPTIONS]
dabarat --workspace <path.dabarat-workspace> [OPTIONS]

Options:
  --port PORT            Server port (default: 3031)
  --author NAME          Default annotation author name (default: "Tom")
  --workspace FILE       Open a .dabarat-workspace file
  --max-instances N      Limit concurrent server instances (default: 5)
  --add FILE             Add a file to a running server instance
  --export-pdf FILE      Export to PDF via headless Chrome [-o out.pdf] [--theme mocha]
                           [--paper letter|a4] [--page-numbers] [--footer] [--footer-title TEXT]
                           [--break-before h1|h2|h1,h2] [--justify|--no-justify] [--endnotes|--no-endnotes]
  --annotate FILE        Write an annotation to sidecar JSON (no server)
    --text TEXT            Anchor text to annotate
    --comment TEXT         Annotation body
    --type TYPE            comment | question | suggestion | important | bookmark
    --author NAME          Author name (default: "Claude")
  --feedback FILE        Print open review notes in document order [--json] [--include-ai]
  --reply ID FILE        Reply to an annotation (--comment TEXT [--author NAME])
  --resolve ID FILE      Archive an active annotation by id
  --review FILE          Open document for review [--wait] [--timeout SEC] [--json]
```

## Finder Integration (macOS)

```bash
cd macos && bash build.sh      # Build Dabarat.app → ~/Applications/
brew install duti               # One-time
duti -s com.minoanmystery.dabarat .md all   # Set as default
```

See [docs/finder-integration.md](docs/finder-integration.md) for details.

## Documentation

| Document | Description |
|----------|-------------|
| [docs/annotations.md](docs/annotations.md) | Schema, types, workflow, tags, CLI usage |
| [docs/command-palette.md](docs/command-palette.md) | Commands, tag mode, custom registration |
| [docs/workspaces.md](docs/workspaces.md) | Schema, creation, management, home page |
| [docs/finder-integration.md](docs/finder-integration.md) | macOS .app bundle, default handler, troubleshooting |
| [docs/color-audit-2026-08.md](docs/color-audit-2026-08.md) | Contrast audit: methodology, findings, role-token remediation |
| [docs/backstory.md](docs/backstory.md) | Name etymology: D-B-R root, Lady of the Labyrinth |
| [docs/ecosystem.md](docs/ecosystem.md) | The ~/.claude/ directory and Claude Code integration |

## Architecture

```
dabarat/
├── __main__.py          # CLI entry point (serve, add, annotate, feedback, reply, resolve, review, export-pdf)
├── server.py            # HTTP server + 61 REST API routes
├── template.py          # HTML shell assembly (inlines 16 JS + 14 CSS modules)
├── pdf_export.py        # CDP-based PDF export (stdlib WebSocket, paper/footer/endnotes)
├── annotations.py       # Cross-process locked sidecar JSON I/O + anchor patching + tags
├── feedback.py          # Structured review feedback builder & Markdown formatter
├── bookmarks.py         # Global ~/.claude/bookmarks/ persistence + delete cleanup
├── frontmatter.py       # YAML frontmatter parser (stdlib, pyyaml fallback)
├── diff.py              # Side-by-side markdown diff engine (SequenceMatcher)
├── history.py           # SQLite-backed version history & per-window baselines (~/.dabarat/versions.db)
├── recent.py            # Recently opened files + metadata extraction
├── workspace.py         # .dabarat-workspace CRUD + recent workspaces
├── instances.py         # Multi-instance discovery (PID files + sibling probes)
└── static/
    ├── js/              # 16 modules concatenated in dependency order
    ├── css/             # 14 modules concatenated in dependency order
    └── palette.js       # Command palette + tag mode (Cmd+K)

macos/
├── build.sh             # Builds Dabarat.app droplet + squircle Dabarat.icns from tanit.svg
├── Info.plist           # UTI declarations, bundle metadata, NSAppleEventsUsageDescription
└── INDEX.md
```

**Data flow:** `__main__.py` → `server.py` → `template.py` assembles a single HTML document (all JS/CSS inlined) → client renders markdown via marked.js → annotations round-trip through `server.py` ↔ `annotations.py` sidecar JSON. Bookmarks persist via `bookmarks.py` → `~/.claude/bookmarks/`. Edit mode saves via `/api/save` (snapshots pre-existing disk state, atomic write, versions to `history.py` SQLite store).

## Origins

Where the name comes from: the Semitic root D-B-R, Plassmann's four-stage model, and the Lady of the Labyrinth. See [**docs/backstory.md**](docs/backstory.md).

## Companion Projects

Dabarat is part of the [Claudius](https://github.com/tdimino/claudius) ecosystem:

| Project | Description |
|---------|-------------|
| [claude-code-minoan](https://github.com/tdimino/claude-code-minoan) | Skill/agent/hook framework for Claude Code |
| [claudicle](https://github.com/tdimino/claudicle) | 4-layer soul agent framework for AI personalities |

## License

MIT
