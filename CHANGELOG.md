# Changelog

All notable changes to Markdown Dabarat.

## [Unreleased] — 2026-12-03

### Kaphtor and Plasma themes
- **Four new themes, twelve in all**—Kaphtor and Kaphtor Day (a printed dictionary: serif headings at regular weight, body one ink tier under them, ink links with a grey rule, mono labels, boxed tables) and Plasma and Plasma Light (a product workspace: one grotesk at two weights, bars on a single ground, neutral selected fills, callout quotes, a floating TOC rail)
- **Kaphtor is the fresh-install default**—a saved theme still wins; PDF export keeps `--theme mocha`
- **Family rules**—each pair carries its own type and chrome under `[data-theme^="…"]` in `typography.css` and the new `theme-families.css`, with glows and halo hovers switched off for these four only
- **Fonts**—both pairs name Neue Haas Grotesk first and fall back to Inter Tight; Inter Tight, IBM Plex Mono and Geist Mono load on first use, and PDF export waits for them
- **Audit**—every colour pair the family rules create is registered; the colour audit, token check, note-colour check and PDF export check run over all twelve themes

## [Unreleased] — 2026-12-02

### Sidecar Integrity, Storage & Agent Review Loop
- **Notes outlive their passage (1a)**—`GET /api/annotations` is strictly read-only; orphan auto-cleanup removed so only an explicit delete removes a note (`phase19_orphans.py`)
- **Cross-process sidecar locking (1g)**—`annotations.locked()` pairs an in-process `RLock` with a bounded cross-process `fcntl.flock` on `.<file>.annotations.lock`, failing loudly as `500 {sidecar: true}` on timeout rather than proceeding unlocked
- **Resolved archive & reopen (1b)**—`GET /api/annotations?include_resolved=1` serves archived notes and `POST /api/reopen` restores a note (active-first write, dropping duplicate ids)
- **Requesting-tab path resolution (1c)**—`POST /api/add` resolves relative paths against the requesting `tab`'s directory instead of the first tab's
- **Bookmark snippet cleanup (1e)**—new bookmarks record their note id in the snippet and `INDEX.md` row and store `bookmarkFile` on the note; deleting a bookmark note removes both while leaving legacy bookmarks and resolve/reopen untouched; bookmark writes reuse the shared cross-process lock-and-replace helper
- **Conditional annotation polls & ghost-tab guard (1i, 1j)**—`GET /api/annotations?since=<changeKey>` short-circuits without reading an unchanged sidecar; ghost tabs (missing source on disk) refuse sidecar writes with `409 {fileMissing: true}` and create no sidecar or lock file
- **Client storage foundations (2c, 4b, 4c)**—`single_keys` whitelisted in `/api/config` and injected into `DABARAT_CONFIG`; SQLite `baselines` table + `GET/POST /api/baseline` track last-shown version per window; anchor schema v2 fields stored verbatim with `POST /api/annotations/patch` (stale `changeKey` → 409, deleted ids skipped, `anchor.text` immutable, no-op patches do not write)
- **Structured feedback & review protocol (4d, 4e, D16)**—shared `dabarat/feedback.py` behind `GET /api/feedback`, `dabarat --feedback [--json]`, `--reply ID`, `--resolve ID`, and `dabarat --review file.md --wait [--timeout]` with full exit-code table (0/2/3/4/5/6/1), detached server launch, auto-tab eviction exemption, heartbeat/dismiss/detach routes, and `cmd_serve` startup banners moved to stderr. Server and CLI only: no browser code calls the review routes yet, so verdicts arrive by `POST /api/review/verdict` and a closed browser window does not end `--wait` (use `--timeout`)
- **PDF export options & Finder polish (4f, 2h)**—Letter/A4 paper sizes, CDP page numbers and title footer, `h1`/`h2` page breaks, justify support, and open-note numbered endnotes across all 8 themes; `Dabarat.app` builds `Dabarat.icns` from `tanit.svg`, discovers running instances from `~/.dabarat/instances/*.pid`, activates tabs, and focuses the running window instead of spawning duplicates
- **Design artifacts & housekeeping**—added `.design-context.md` and lint-clean `DESIGN.md` (`npx @google/design.md lint`), fixed doc drift across `README.md`, `macos/build.sh`, `agent_docs/architecture.md`, `docs/annotations.md`, and `plans/INDEX.md`

## [Unreleased] — 2026-09-07

### Security, Transport & Integrity
- **Rendered Markdown sanitization**—all `marked.parse()` output passes through pinned DOMPurify with SRI and an offline fallback; static files served from a document's folder send `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox` on scriptable types (`html`, `svg`, `xml`, `js`, `*/*+xml`)
- **GET-side site guard & origin-first POSTs**—refuses DNS rebinding (`Host` validation) and cross-site `/api/*` GET requests (`Sec-Fetch-Site`), checks `Origin` before buffering POST bodies, caps bodies at 10 MB
- **HTTP/1.1 keep-alive & transport optimization**—gzip compression (>1400 B), weak ETag/304 on the HTML shell, conditional `/api/content?since=` polls, 5 s hidden-window backoff, lazy inactive tabs, lazy Tiptap and Vibrant.js loading, single-read `/api/browse-dir` with batched version queries and `Server-Timing` headers
- **Annotation sidecar integrity**—per-file locking, atomic writes (`tempfile` + `os.replace`), `.corrupt-<ts>` quarantine with once-per-tab reporting, and guarded JSON 500 error responses on unreadable sidecars

### Design Tokens, Color & Chrome
- **Design token system**—unified radius, z-index, duration, easing, elevation, and font tokens in `theme-variables.css`, guarded by `scripts/verify/phase17_tokens.py` and `scripts/color-audit/audit.py` (zero P0 contrast failures across all 8 themes)
- **Scholar's Codex pigment discipline & light-theme washes**—fixed jobs for tungsten/iron-gall `--home-title` and ochre/cinnabar `h3` rubric; rose/rubric inline-code pill and blue-tinted home ground/tab bar washes across all four light themes; editorial tables (`table.dense` grid past 8 rows or 5 columns) and quotation-style blockquotes
- **Dismissible notes gutter & float column**—notes panel closes at any width (`html.gutter-hidden`), `#float-column` steps left beside an open gutter, compare view gets a labelled Exit button, home rail uses hue-dot rows and a 10.5px metadata floor
- **Accessibility**—`tablist` roving tabindex on tabs, `openDialog` focus trapping and restoration on modals, `rovingList` on home rail and cards, `_menuKeyNav` on dropdowns, and `aria-live` status banner factory

## [Unreleased] — 2026-08-20

### Multi-Instance, Tabs & History
- **Tab management at scale**—batch `POST /api/close-bulk` (Close Others / Close All), `Ctrl+Tab` cycling, middle-click close, searchable overflow menu, poll-resurrection guard, and `DABARAT_MAX_AUTO_TABS` cap (default 30) on hook-pushed auto tabs
- **Instance monitoring**—`dabarat/instances.py` discovery module with parallel sibling probes, `GET /api/instances`, `POST /api/shutdown`, `POST /api/instances/shutdown` proxy, and status-bar instance menu
- **Version history clarity**—panel identity header, `GET /api/version/summary` first-hunk change excerpts, global activity feed, and PDF/EPS figure fallback to same-stem `.svg`/`.png` siblings
- **Color audit remediation**—color-role token layer (`--code-fg`, `--hljs-*`, `--home-*`, `--badge-*-fg`) solving WCAG AA contrast across all 8 themes with an explicit whisper-tier waiver

## [Unreleased] — 2026-07-21

### SQLite Version History, Editing & Session Safety
- **SQLite version store**—content-addressed zlib blobs in `~/.dabarat/versions.db` with WAL mode, rename-surviving file aliases, pin/label support, pre-overwrite external snapshots, and one-time legacy git history import
- **Deterministic TOC navigation**—explicit JS jump controller with generation counters, hash ownership, scroll-spy, and stale-hash cleanup
- **Session & save safety**—JSON PID files with `/api/tabs` liveness checks, flock-serialized Finder helper, crash-recovery tab persistence, ghost tabs for deleted files, edit-mode `/api/mtime` conflict watch with 409 conflict detection, and frontmatter preservation on WYSIWYG saves
- **Justify toggle & Biblical Hebrew**—floating justify toggle persisted to `~/.dabarat/config.json`; on-demand Noto Sans/Serif Hebrew webfonts covering full niqqud and cantillation

## [Unreleased] — 2026-06-29

### WYSIWYG Editor & Footnotes
- **Tiptap/ProseMirror WYSIWYG editor**—replaced textarea edit mode with rich-text editing matching read-mode typography, Link/Image round-trip preservation, and raw-textarea fallback
- **Footnotes & PDF date stamp**—`marked-footnote` support with superscript links and backrefs, CDP render-complete handshake for embedded PDF images, and `.pdf-date` export stamp

## [Unreleased] — 2026-05-01

### PDF Export
- **Proper page margins at page breaks** — `@page` margin changed from `0` to `0.5in 0`, giving every page consistent top/bottom clearance; `#content` vertical padding reduced from `0.6in` to `0.1in` to compensate so total visual margin stays ~0.6in; CDP `preferCSSPageSize: true` defers to CSS as the single source of truth
- **Light-theme export background fix** — export mode forces `--body-bg: #fff` on light themes to prevent grey page artifacts from RGBA base colors

## [Unreleased] — 2026-04-17

### The Scholar's Codex — Ink + Vellum Themes
- **Two new themes rooted in manuscript culture** — theme count 6 → 8, with Ink/Vellum forming a paired dark/light register distinct from the existing Catppuccin (Mocha/Latte), Rosé Pine, and Tokyo Night families
- **Ink (dark)** — parchment text ramp (`#e8e1cd`) on deep ink-navy base (`#181a24` / `#12131e` / `#0a0b14`); tungsten gold (`#c79b4b`) as the ruling signature accent; iron-gall blue as secondary; rubricated ochre for alerts; all accents earthed to ~35-50% saturation to match the medieval pigment register — no candy
- **Vellum (light)** — iron-gall ink (`#262526`) on warm parchment cream (`#faf3df` / `#f4ecd4` / `#ebe2c4`); iron-gall blue (`#3d4d6a`) as the ruling signature with rubricated red-ochre (`#b85a2a`) secondary; `--card-bg: #fffaec` (never pure white — reserved for scholia/inset annotations); companion to Ink via `THEME_PAIRS`
- **Warm-umber shadow exception** — Vellum uses `rgba(70, 48, 20, ...)` shadows instead of the neutral `rgba(0, 0, 0, ...)` used by every other theme; pure-black shadows punch cold holes into the warm parchment base, so the exception is deliberate and documented inline in `theme-variables.css`
- **Four-registry sync** — `THEME_ORDER`, `THEME_META` (family/mode/label), `THEME_PAIRS` (dark↔light toggle), and `SURFACE_COLORS` (base/mantle/crust RGB triples for `applyOpacity()`) all updated in parallel so every code path that iterates themes picks up the new entries

### Command Palette
- **Current-theme name shown in italics** next to "Toggle Dark/Light" and "Next Theme" entries — the palette now tells you which theme you're cycling *from* before you press Enter
- **`sublabel` field accepts `string | () => string`** — when a function, the renderer re-evaluates on every palette open and adds `.palette-sublabel-dynamic` for italic styling; lets any third-party command expose a live status string without re-registering
- **`getActiveThemeLabel()` helper** extracted into `theme.js`, reused at all three call sites (the two palette entries + theme-picker header); dead `typeof THEME_META !== 'undefined'` guards dropped since `theme.js` is always concatenated before `palette.js`

## [Unreleased] — 2026-02-20

### Workspace System
- **`.dabarat-workspace` files** — JSON schema (`version`, `name`, `folders[]`, `files[]`) for VS Code-style multi-root workspaces; readable, git-committable
- **Workspace CRUD** — `workspace.py` module with atomic writes, thread-safe mutations, recent tracking (`~/.dabarat/workspaces.json`, max 10)
- **13 new API endpoints** — workspace GET/POST, open, add-folder, add-file, remove, rename, save-as, browse-folder, browse-file, recent workspaces, file-metadata
- **Multi-root sidebar** — collapsible folder sections with per-entry file lists, pinned files section, `[+]` dropdown menu (Add Folder/File, New/Open Workspace), remove buttons on sections and entries
- **Merged card grid** — fan-out `Promise.all` across folder roots + pinned files; sections with folder name headers, stats, and remove actions
- **Recent workspaces bar** — horizontal card strip on home screen showing previously opened workspaces with folder/file counts and relative timestamps
- **Command palette integration** — 5 workspace commands (New, Open, Add Folder, Add File, Close Workspace); workspace-specific commands hidden when no workspace active
- **CLI `--workspace` flag** — `dabarat --workspace research.dabarat-workspace` loads workspace on startup; allows workspace-only launch (no file args required)
- **macOS native dialogs** — `osascript` for folder picker, file picker, and save-as dialogs
- **Empty state rotating quotes** — 30 curated quotes from Tom di Mino, classical sources (Plato, Heraclitus, Sappho, Thales), Harrison, Gordon, Astour, and Tamarru; cycles every 5 minutes with 300ms opacity crossfade; Cormorant Garamond italic typography

### Home Page Redesign
- **Workspace-driven home page** — TOC sidebar transforms into a directory browser when home screen is active; selecting a folder populates the main area with file cards
- **Enhanced `/api/browse-dir`** — returns rich metadata (word counts, summaries, preview images, annotation/version counts, frontmatter badges) with thread-safe caching
- **Image lightbox** — click any content image to open a sleek overlay with blur backdrop, keyboard navigation (arrows, Escape), and zoom support
- **Image effects** — content images get subtle border, layered shadows, hover lift + glow, zoom cursor; theme-aware Latte overrides
- **Motion One animations** — staggered card entrance, sidebar cascade, card removal animation, view toggle crossfade; progressive enhancement with `if (window.Motion)` guards
- **Wider card layout** — single-column cards at full width, 2-column at 900px+, 3-column at 1600px+; equal-height via flexbox
- **Smart file-type badges** — 10 pattern matchers detect prompt, agent config, plan, spec, readme, architecture, changelog, todo, license, and research files
- **Card description field** — pulls from frontmatter `description` > frontmatter `summary` > server-extracted summary
- **Workspace/Recent toggle** — switch between directory workspace view and recently opened files
- **Focus-visible states** — keyboard accessibility for cards, buttons, sidebar entries

### Typography
- **Inline code color** — changed from `--ctp-red` (pink-red, reads as "error") to sapphire-family via `--code-fg` token; dark themes use bright sapphire, light themes use darkened `#085570`, Rosé Pine dark uses brightened pine `#5aacca`; all 6 themes pass WCAG AA (4.5:1+) on surface0 backgrounds
- **Inline code in headings** — `h1-h6 code` scaled to `0.65em` with tighter padding so code spans don't balloon to heading size

### Light Theme Card Colors
- **`--card-bg` / `--card-bg-rgb` semantic tokens** — dark themes map to `surface0` (unchanged); light themes (Latte, Rosé Pine Dawn, Tokyo Light) map to `#ffffff` so cards float above the page background instead of appearing as heavy grey rectangles
- **6 home.css surfaces updated** — `.home-card`, `.home-action-btn`, card preview fade gradients, `.ws-btn`, `.home-ws-card` all use `var(--card-bg)` instead of `var(--ctp-surface0)`

### Tab Bar
- **Dynamic tab widths** — JS-calculated `clamp(60px, availableWidth/tabCount, 160px)` with Motion animation on grow/shrink; tabs visibly expand when siblings are closed and compress when new tabs are added (browser-like behavior); `flex: 0 0 auto` with explicit pixel widths replaces CSS-only `flex: 1 1 0` which couldn't overcome `overflow-x: auto` on the scroll container; `_recalcTabWidths()` measures fixed children (home/add/overflow buttons), distributes remaining space equally, animates via Motion with `data-closing` guard to prevent resize events from stomping close animations; `window.resize` listener for responsive behavior; double-rAF on initial render for accurate icon font measurement
- **Close button pinned to right edge** — `.tab > span:first-child` gets `flex: 1; min-width: 0` to fill remaining tab width, pushing `.tab-close` (`flex-shrink: 0`) to the right edge—matches Chrome/VS Code behavior where the close [x] is always at the far right regardless of filename length
- **Scroll reset + tighter dead zone** — when all tabs fit after closing/resizing, `_recalcTabWidths()` resets `bar.scrollLeft = 0` so scroll position doesn't get stuck; overflow dead zone reduced from 4px to 1px for more responsive scroll arrow appearance
- **Scroll arrow buttons** — left/right chevron buttons appear at tab bar edges when tabs overflow; click to scroll by 120px; positioned absolute on wrapper at z-index 4; `.visible` class toggle for proper flex centering
- **Dynamic overflow dropdown** — overflow button always rendered in DOM but `display: none` by default; `_updateTabOverflow()` toggles `.visible` class based on actual scroll overflow (`scrollWidth > clientWidth + 1`) rather than hardcoded tab count; when visibility changes, a guarded `requestAnimationFrame` recalc prevents the hidden-element-measurement bug (hidden buttons have `offsetWidth: 0`, inflating available width)
- **Dynamic window title** — `document.title` updates to `filename — dabarat` on tab switch, resets to `dabarat` on home screen

### Background Image
- **Custom background image** — set a background image behind the content area via Settings > Appearance or `Cmd+K` → "Set Background Image"; image renders as a `::after` pseudo-element on `#main-area` with independent opacity so text stays fully legible
- **Auto-opacity on image select** — when selecting a background image at default surface opacity (step 0, alpha 1.0), `setBgImage()` auto-bumps `opacityIndex` to 3 (85% opaque surfaces, 25% image opacity) so the image is immediately visible; previously the image was invisible because fully-opaque surfaces covered the `::after` pseudo at `z-index: 0`; the bumped index persists via `applyOpacity()` → `localStorage`
- **Settings preview indicator** — `.settings-bg-preview` thumbnail gets a sapphire `box-shadow` ring (2px, `var(--ctp-sapphire)`) when an image is active; sapphire chosen over blue for WCAG 3:1 compliance on all themes including Rosé Pine Dawn
- **Opacity integration** — `Cmd+U` cycles background image opacity from 12% to 40% in 6 steps (`BG_IMAGE_OPACITY = [0.12, 0.15, 0.20, 0.25, 0.30, 0.40]`); when no image is set, `Cmd+U` still adjusts background color opacity as before
- **Image controls** — background size (cover/contain/auto), optional blur (0–30px), and a thumbnail preview in settings; click preview to remove
- **Scoped to content area** — TOC sidebar, tab bar, and annotations gutter are unaffected; only `#main-area` gets the background image
- **Reduced motion** — opacity transition disabled when `prefers-reduced-motion` is active
- **Annotations gutter opacity** — `#annotations-gutter` background uses `var(--body-bg)` fallback so it participates in the opacity system

### Home Page Polish
- **Simplified home cards** — removed redundant `home-card-desc` description line, stripped leading H1 from markdown preview (avoids filename duplication), reduced preview height 120→80px, increased grid gap 16→20px
- **Tab overflow handling** — tabs sized dynamically via JS `_recalcTabWidths()` (60–160px) with filename ellipsis; edge fade gradient indicators appear when tabs overflow; auto-scroll to active tab on switch; tab bar wrapped in `#tab-bar-wrapper` for fade positioning
- **Tab bar full-width** — `body.home-active` now clears `margin-right: 0` on both `#main-area` and `#tab-bar`, eliminating the 260px dead zone from the hidden annotations gutter
- **True-center empty state** — `.home-screen` uses flex column layout; `.home-empty` fills remaining space with `flex: 1` + `justify-content: center` for genuine vertical centering
- **Reduced empty state weight** — icon 48→36px, heading 22→18px, opacity 0.4→0.3 for quieter ambient UI
- **Ghost button for empty CTA** — "Open File" in empty state uses transparent background with `--ctp-surface1` border instead of filled blue; hover fills to `--ctp-surface0`
- **No duplicate buttons** — header "Open File" action suppressed in empty state; only the centered CTA appears
- **Sidebar button labels** — Workspace/Recent icon-only buttons now show text labels ("Files", "Recent") for discoverability
- **Segmented toggle** — Files/Recent buttons grouped in a `.ws-toggle` container with shared background, visually distinct from the "Open" action button
- **Button sizing** — sidebar buttons bumped from 10px/4px-padding to 11px/5px-padding with 28px min-height (desktop target per Vercel WIG)
- **Focus progressive pattern** — `.ws-btn` and `.home-open-btn` both follow `:focus` / `:focus-visible` / `:focus:not(:focus-visible)` convention

### Security Fixes
- **XSS prevention** — replaced all inline `onclick` handlers with `data-*` attributes + event delegation (eliminated path injection via HTML entity decoding)
- **Thread-safe browse cache** — `_browse_cache` protected by `threading.Lock()` under `ThreadingHTTPServer`
- **Path traversal defense** — `/api/preview-image` restricted to tab directories and cached browse directories
- **Size-gated extraction** — summary, preview, and image extraction gated behind 1MB file size check

### Layout Fixes
- **Main area flex fill** — `#main-area` gets `flex: 1; min-width: 0` so the tab bar extends to the viewport edge; eliminates white gap in light themes where body background was visible between the tab bar and annotations gutter
- **Tilde path expansion** — `/api/add` now runs `os.path.expanduser()` so `~/path/to/file.md` resolves correctly from the tab input and CLI

### Claude Code Integration
- **dabarat-open hook** — fires on all `.md` writes (not just new files); messages printed to stdout for visible hook feedback; adds tab to running instance or launches new window

### Bug Fixes
- **Lightbox null guards** — all 4 DOM references guarded; close-on-rerender prevents stale index
- **Stale TOC cache** — `_cachedTocContent` cleared unconditionally in `hideHomeScreen()`
- **Motion One selector fix** — animate DOM NodeList references instead of CSS selector strings
- **Cache deletion detection** — `dir_entry_count` added to cache key tuple

### Table Horizontal Scroll
- **`.table-scroll` wrapper** — `render.js` post-processes `content.innerHTML` to wrap every `<table>` in a `<div class="table-scroll">` container (`overflow-x: auto; margin: 1.2em 0; border-radius: 6px`); table's own margin set to 0 so the wrapper controls spacing; skip guard prevents double-wrapping on re-render

### Light Theme Hover Colors
- **`--interactive-hover-bg` / `--interactive-muted-bg` semantic tokens** — dark themes (Mocha, Rosé Pine, Tokyo Storm) map to `var(--ctp-surface1)` / `rgba(var(--ctp-surface1-rgb), 0.85)`; light themes (Latte, Rosé Pine Dawn, Tokyo Light) map to `var(--ctp-crust)` / `rgba(0, 0, 0, 0.06)` so hover states are visible on white `--card-bg` backgrounds
- **4 home.css selectors updated** — `.home-action-btn:hover`, `.home-card-remove`, `.ws-btn:hover`, `.ws-btn:focus` all use new interactive tokens instead of `var(--ctp-surface1)`

### CSS Cleanup
- **Zero hardcoded rgba** — eliminated all `rgba(0,0,0,...)` and `rgba(255,255,255,...)` values across 9 CSS files; all now use `rgba(var(--ctp-*-rgb), alpha)` pattern
- **Removed dual fade** — eliminated redundant `::after` pseudo-element on card preview
- **Removed redundant rule** — duplicate `body.home-active #main-area` margin handled by responsive.css

---

## [0.3.0] — 2026-02-19

### Origin Header Fix
- **CSRF compliance** — added `Origin` header to `--add` and tab reuse POST requests; fixes 403 errors when adding tabs to a running server

---

## [0.2.0] — 2026-02-18

### Modular Architecture
- **JS modularization** — split monolithic `app.js` (1,480 lines) into 12 modules in `static/js/` (~50-520 lines each), concatenated at serve time by `template.py`
- **CSS modularization** — split `styles.css` (2,417 lines) into 11 modules in `static/css/`, concatenated in dependency order
- **Module comment markers** — each module delimited by `/* -- module.js -- */` in the assembled output

### Edit Mode
- **Inline editing** (`Cmd+E`) — textarea-based raw markdown editor with canvas diff gutter
- **Change tracking** — line-by-line Myers diff against saved version; green (add), yellow (change), red (delete) gutter markers
- **Auto-save** — `POST /api/save` with atomic write (`tempfile` + `os.replace`), auto-commits to git version history
- **Tab/Shift+Tab** — indent/outdent with `document.execCommand` (preserves native undo stack)
- **Dirty state** — `beforeunload` guard, status bar indicator, save button highlight

### Diff Engine
- **Side-by-side markdown diff** — `diff.py` using `difflib.SequenceMatcher` with word-level granularity
- **Synchronized scroll** — left/right panels scroll in sync
- **Resizable split** — drag handle between diff panels

### File History
- **Git-backed version history** — `history.py` stores versions in `~/.dabarat/history/` with SHA-256 path keys
- **Version timeline panel** — slide-in panel with vertical timeline, diff stats embedded in commit messages (`+N/-M`)
- **Compare + Restore** — compare any version against current; restore with auto-save of current state first
- **Keyboard navigation** — Up/Down/Enter/R/Escape in timeline panel

### Lineage Navigation
- **Parent/child prompt lineage** — clickable navigation chips for `depends_on` relationships between `.prompt.md` files
- **`{{N}}` variable badge format** — variable count shown in frontmatter indicator bar

### Responsive Layout
- **Three-tier breakpoints** — 1400px (gutter collapse), 900px (TOC auto-collapse), 600px (compact mode)
- **Status bar flex truncation** — filepath truncates with ellipsis, word count and tags flex-shrink
- **Annotations toggle glassmorphism** — `backdrop-filter: blur(8px)` with `@supports` fallback

---

## [0.1.3] — 2026-02-17

### Prompt Engineering Support
- **YAML frontmatter parser** — stdlib-only `parse_yaml_subset()` with `pyyaml` fallback; handles BOM, CRLF, inline lists, block lists, list-of-dicts; mtime-cached
- **Metadata indicator bar** — clickable bar above content showing name, version, type, variable count
- **Metadata popup** — full modal with model, temperature, labels, tags, variables table with types/defaults/descriptions, and `depends_on` list
- **Template variable highlighting** — `{{variable}}` (Mustache) and `${variable}` (shell) slots highlighted as colored pills via DOM TreeWalker; CSS-only tooltips from frontmatter schema
- **Variable manifest panel** — gutter tab listing all variables with fill-in mode and rendered preview overlay
- **6 prompt-specific tags** — `prompt:system`, `prompt:user`, `prompt:assistant`, `prompt:chain`, `prompt:cognitive`, `prompt:tested`
- **3 example `.prompt.md` files** — demonstrating the format with real Aldea content

---

## [0.1.2] — 2026-02-16

### File Tagging System
- **Per-file tagging** — 7 predefined tags (`draft`, `reviewed`, `final`, `important`, `archived`, `research`, `personal`) + custom tags via `#` prefix in command palette
- **Tag persistence** — stored in sidecar JSON alongside annotations
- **Tag pills** — colored pills in palette header, status bar, and tab bar (max 3 dots)
- **Palette metadata header** — filename, path, word count, read time, annotation count, tag pills

### Command Palette
- **`Cmd+K` / `Ctrl+K`** — fuzzy search, keyboard navigation, recent files, extensible command registry
- **macOS Finder integration** — `.app` bundle registers as `.md` handler for Open With
- **Hint badge** — floating `Cmd+K` badge, 5-min visible, reappears after 2-min idle, disappears after 3 uses

### Bug Fixes
- **Palette click handling** — fixed closure bug where click handlers captured `flatIdx` by reference; fixed backdrop eating child clicks
- **Image serving** — added static file serving for images/assets referenced in markdown; directory traversal prevention
- **Hint badge positioning** — moved above status bar (`bottom: 42px`)
- **Recents timing** — deferred seeding until tabs populated

### Tab Reuse
- **Automatic tab reuse** — launching `dabarat file.md` while server is running adds the file as a tab instead of restarting

---

## [0.1.1] — 2026-02-15

### Resizable TOC
- **Drag handle** — right edge of TOC sidebar, 180-500px range, persisted to `localStorage`
- **TOC font sizes** — bumped +1px across all heading levels (h1: 13px, h2: 12px, h3: 11.5px, h4: 11px)
- **CSS custom property** — `--toc-width` drives TOC, main area, and collapse animation

---

## [0.1.0] — 2026-02-15

### Initial Release
- **Zero-dependency** — pure Python 3.10+ stdlib server; no pip, no npm, no build step
- **5 annotation types** — Comment, Question, Suggestion, Important, Bookmark
- **Selection-based carousel** — select text, pick annotation type from floating 5-button UI
- **Threaded replies** — reply to any annotation inline
- **Resolve/archive workflow** — resolved annotations move to `file.md.annotations.resolved.json`
- **Global bookmark index** — `~/.claude/bookmarks/INDEX.md` with per-snippet files
- **Orphan auto-cleanup** — stale anchors removed when text is deleted
- **Catppuccin Mocha/Latte themes** — toggled via status bar
- **Live reload** — 500ms polling detects file changes
- **Multi-tab support** — open multiple `.md` files; cross-file linking
- **Smart text anchoring** — selections span bold, italic, and code nodes
- **CLI annotation** — `--annotate` flag writes directly to sidecar JSON
- **Chrome `--app` mode** — frameless window with fallback to default browser
- **CDN dependencies** — marked.js, highlight.js, Phosphor Icons (cached after first load)
- **Typography** — Cormorant Garamond, DM Sans, Victor Mono
