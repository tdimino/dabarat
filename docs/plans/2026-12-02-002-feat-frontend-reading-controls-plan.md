---
title: "feat: Dabarat front end—keyboard controls, reading surface, note placement, block patching"
type: feat
status: active
date: 2026-12-02
project: /Users/tomdimino/Desktop/Programming/dabarat
sibling: docs/plans/2026-12-02-001-feat-review-loop-reading-controls-plan.md
---

# Dabarat front end—keyboard controls, reading surface, note placement, block patching

The front-end half of the 2026-12-02 review, split out of plan 001. Everything here lives in `dabarat/static/` (JS and CSS modules, `palette.js`) and `template.py`. Server, storage, CLI, PDF and macOS work stays in plan 001; item IDs are shared between the two files, and where an item has a half in each, the server half is named under **Needs from the server**.

Before any item here is built, the Programming-level `CLAUDE.md` requires `.design-context.md` (via `/shape`) and `DESIGN.md` (via `/design-md`); both are Phase 0 of plan 001.

## What exists today

Sources: repo research¹, earlier plans², comparable-apps survey³. *(inferred)* marks an effect read in code but not reproduced.

### Front-end defects

| # | Defect | Evidence |
|---|---|---|
| D2 | Every anchor is saved with `offset: 0`, so a note on a repeated phrase attaches to the first occurrence. | `static/js/annotations.js:712` |
| D3 | The client's resolved styling and Unresolve button are unreachable, because nothing shows archived notes. | repo research §5¹ |
| D4 | Palette "Open File…" and "Compare with…" send only the file name. | `static/palette.js:1334` |
| D5 | Relative `.md` links resolve against the first tab's folder; `file.md#section` links are not caught. | `static/js/tabs.js:984` |
| D6 | Heading slugs are ASCII-only with a global index suffix. Hebrew and Greek headings become `-0`, `-1`, and inserting a heading shifts every anchor below it. | `static/js/utils.js:2-4` |
| D8 | The reply form places an unescaped annotation id into `innerHTML`. | `annotations.js:513` |
| D9 | Saving from the editor may strip or escape raw HTML, because Tiptap runs with `html: false`. *(inferred)* | repo research §5¹ |
| D10 | A live-reload re-render can move the reader: scroll position is restored on tab switch only. *(inferred)* | `static/js/render.js:273-392` |
| D12 | Note placement is unreliable: `found` is computed before highlights are re-applied (`annotations.js:399` against `:545`), `render()` never calls `renderAnnotations`, and the gutter cache key is id plus resolved, so a reply from another window never appears. | flow review |
| D13 | A half-typed reply is wiped whenever the gutter re-renders (`list.innerHTML` cleared). | `annotations.js:388`, `:509-513` |

### Gaps

- **Controls.** No shortcut overlay (flagged P3 in the 2026-08-19 critique, still open). No single-key reading keys. No keyboard path from a selection to a note. `Escape` is handled by about nine separate listeners, some of which fire together. Resize handles are mouse-only. No tab drag-reorder. Shortcut hints on 6 palette commands only.
- **Reading surface.** `--measure: 900px` gives about 788 px of text at 15 px DM Sans, roughly 100–110 characters per line, and it does not scale with the font control. Interface text uses 19 distinct sizes, with 8–9.5 px used about 35 times, none of which follow the font control. No footnote popovers, no code-block copy button, no GitHub alerts, no Mermaid, no math, no text-direction handling, no follow-system light/dark. The lightbox has no zoom although `README.md:47` claims it. Seventeen native `confirm`/`alert`/`prompt` dialogs sit beside the themed ones.
- **Review.** No marker for what changed on reload. No next/previous note, no filter by type or author. Since 2026-12-02 the server keeps notes whose passage changed; the gutter has no place for them yet.
- **Home.** No search, filter or sort over the cards.

### Decisions that stand

- Signature chrome (glassmorphic float buttons, halo hovers, rails, micro-glows) stays. Visual changes ship one at a time with a screenshot.
- Whisper-tier contrast waivers stay. No raw colour outside `theme-variables.css`. All four light themes appear in every override group.
- No toasts. Save feedback is a pulse and a version chip; confirmations use `_showStatusBanner`.
- The right edge is the time axis: history panel and annotation gutter are mutually exclusive; open the gutter through `revealGutter()`.
- The tab bar is a depth ladder; the blue top rule on the active tab was tried and rejected.
- No spacing tokens (2026-09-06).
- CDN libraries pinned with SRI and loaded on first use; no build step.
- No inline `onclick`; every `marked.parse` result through `sanitizeHtml()`; Motion One calls guarded; menus reuse `_menuKeyNav`; `scrollIntoView` is banned in `render.js`.

## What comparable apps do

Fifteen conventions ranked for this tool and this reader³; **E** marks one users expect, **D** one that would set Dabarat apart. Ranks 2 and 13 are server-side and live in plan 001.

| Rank | Convention | Exemplar | Kind | Cost |
|---|---|---|---|---|
| 1 | Anchor by quote plus context, fuzzy re-anchor, keep what cannot be placed in an Unanchored section | Hypothesis⁴ | E | M |
| 3 | Mark what changed on reload: first-change marker, jump key, tint on changed blocks | Marked 2⁶ | D | S–M |
| 4 | Footnote popovers on hover and focus | Quarto⁷, Zettlr, Gwern | E | S |
| 5 | `?` overlay and reading keys, with a switch to disable single-key shortcuts | Marked 2⁶, GitHub⁸, mdBook | E | S |
| 6 | GitHub alerts, Mermaid, KaTeX | GitHub | E | S–M |
| 7 | Weighted per-paragraph text direction with a front-matter override | GitHub; Obsidian 1.6 as the warning⁹ | E | S |
| 8 | Scroll restore anchored on content, with DOM patching instead of replacement | Marked 2.5, mdviewer | E | S–M |
| 9 | Next/previous note, filter by type, above/below counts, reopen | Hypothesis, Google Docs | E | M |
| 10 | Code-block copy button, language label, wrap toggle shown only when the block scrolls | Docusaurus¹⁰ | E | S |
| 11 | Follow-system light/dark between a chosen pair; arrow-key theme preview | VS Code¹¹ | E | S |
| 12 | Paragraph cursor for mouse-free review | Readwise Reader¹² | D | M |
| 14 | TOC type-to-filter; numbered bookmarks | Marked 2⁶ | D | S |
| 15 | CriticMarkup rendering in Markup / Original / Edited views | Marked 2, MultiMarkdown | D | M |

Two notes on fit. Obsidian 1.6 set direction from the first strong character, and an English line opening with a Hebrew word flipped right-to-left⁹; Dabarat's documents are exactly that case, so detection must weigh the whole block. WCAG 2.1.4 requires that single-character shortcuts can be turned off or remapped¹⁴; Hypothesis avoids the problem by making its annotation keys live only while text is selected.

## Proposed solution

### Track 1—Integrity (client halves)

| ID | Change | Cost |
|---|---|---|
| 1h | **One placement pass.** One pass places every note, then draws the gutter groups; it runs after each content render and each sidecar change, includes placement state and reply count in the cache key, and updates the list in place by note id so a half-typed reply survives. Fixes D12, D13. | M |
| 1a | **Unanchored group** (client half; the server half shipped 2026-12-02). Unplaced notes collect in a collapsed **Unanchored (n)** group at the foot of the gutter with their quote struck through, a per-note Delete, a bulk Delete, and "attach to selection". Depends on 1h. | S |
| 1b | Resolved notes become readable: a "Resolved (n)" disclosure in the gutter, with Reopen. Fixes D3. | S |
| 1c | Palette Open and Compare send a full path from the native picker, or the active tab's id for the server to resolve against; relative links send the linking tab's id; `file.md#section` opens the file and scrolls. Fixes D4, D5. | S |
| 1d | Unicode-aware slugs, de-duplicated per slug text and not by global index. Stored `anchor.heading` values keep resolving through a fallback to the old scheme. Fixes D6. | S |
| 1e | Escape the id at `annotations.js:513`. Fixes D8. | S |
| 1f | Reproduce D9. If confirmed, the editor warns before opening a document that contains raw HTML and offers read-only. | S |

### Track 2—Controls

| ID | Change | Cost |
|---|---|---|
| 2a | **One keymap table.** A single registry of `{id, keys, scope, label, when, run}` feeds the dispatcher, the `?` overlay and the palette's shortcut hints. One layered dismiss stack replaces the nine `Escape` listeners: each open surface pushes itself, `Escape` pops the top. All nine move in one change, because some already fire together (`annotations.js:116`, `:735`; `lightbox.js:112`). | M |
| 2b | `?` overlay generated from the registry, grouped by scope, filterable by typing. | S |
| 2c | Reading keys, inactive in inputs and the editor: `j`/`k` line, `g g`/`G` ends, `[`/`]` previous/next heading, `n`/`N` next/previous note, `e` first change (4b), `f` TOC filter (2i). `Space` stays with the browser, which already pages and activates focused controls; find stays on the app window's native `Cmd+F`. One switch turns single-key shortcuts off in every window. Depends on 2a. | S |
| 2d | Annotate from the keyboard. With text selected in the document: `c` comment, `q` question, `s` suggestion, `b` bookmark. Without the mouse a selection cannot be made in a read-only page, so "Annotate current block" (`Cmd+Shift+M`, also in the palette) opens the note form on the block at the top of the viewport or the one last reached with `[`/`]`; it works with single-key shortcuts off. Depends on 2a. | S |
| 2e | Note navigation and filtering: filter chips by type and author in the gutter header, a count of notes above and below the viewport on the gutter's edge. | M |
| 2f | Back/forward through visited locations (`Cmd+[`, `Cmd+]`), covering TOC jumps, link follows and tab switches. | S |
| 2g | Home search: a filter field over the cards by name, path and tag, with sort by modified or name. No animation on the filter path. | S |
| 2i | TOC filter: `f` focuses a type-to-filter field over the outline, matching anywhere in the heading; `Enter` jumps when one remains. | S |

### Track 3—Reading surface

| ID | Change | Cost |
|---|---|---|
| 3a | **Measure in characters.** `--measure` becomes a `ch` value so line length follows the font control, with three widths (narrow about 66, default about 76, wide about 92 characters) stepped from Settings and the keyboard. Tables, code and images may exceed the text measure up to the old 900 px. | S |
| 3b | **Interface type scale.** The 19 interface sizes collapse to five steps in `rem` on one `--chrome-size` token, with an 11 px floor. Colour and weight carry the whisper tier; size no longer does. | M |
| 3c | Footnote popovers on hover and keyboard focus, positioned in the text column, dismissed through the 2a stack. The jump-to-footnote link remains. | S |
| 3d | Code-block chrome: copy button, language label, wrap toggle rendered only when the block overflows. Revealed on hover and `:focus-within`. | S |
| 3e | GitHub alerts (`> [!NOTE]` and four siblings) as a marked extension styled from badge tokens. Mermaid and KaTeX loaded on first use like the Hebrew fonts, Mermaid themed from tokens and re-rendered on theme change. Closes plans 007 and 011. | M |
| 3f | Text direction: each block gets `dir` from the share of strong RTL characters, inline runs of the other direction are isolated, and front matter `dir:` overrides. | S |
| 3g | Follow-system appearance: a third state on the dark/light switch that tracks `prefers-color-scheme` through the existing `THEME_PAIRS` registry. | S |
| 3h | Lightbox zoom and pan (wheel, pinch, double-click, `+`/`-`/`0`). Makes `README.md:47` true; closes plan 012. | S |
| 3i | The 17 native dialogs move to the themed dialog, with the same focus containment and `_menuKeyNav`. | S |
| 3j | Wide tables scroll inside their own container with the header row pinned. | S |

### Track 4—Review loop (client halves)

| ID | Change | Cost |
|---|---|---|
| 4a | **Patch the document instead of replacing it.** The full render and `sanitizeHtml()` pass stay as they are; the result is built off-screen and its top-level blocks are compared with the live ones by content hash. Unchanged blocks keep their nodes; changed, added and removed blocks are swapped. Highlighting and emoji run on swapped blocks only; notes are matched against the whole document every time and re-wrapped only where their placement changed. The first kept block at or above the top of the viewport is the scroll anchor. Fixes D10. | M |
| 4b | **What changed.** Measured against the last version this window showed for the file, so a tab switch or relaunch still has a baseline. Changed blocks take a tint that stays until visited; a marker sits at the first; `e` jumps to it; "mark seen" clears. Above about 60% changed, a "rewritten" banner replaces the tints. The status bar's last-updated chip gains a count that opens the existing compare view against the same baseline. Depends on 4a. | M |
| 4c | **Anchor matching** (client half of schema v2). Capture quote, 32 characters of context either side, a position hint and heading text. Score every candidate, exact ones included, against context and position. A note whose placement differs from the quote the reader selected, or whose context disagrees, shows a "text changed" chip with the original quote and an Accept action. Fixes D2; builds on 1h. | M |
| 4d | Palette command "Copy feedback for agent", which copies what the server's feedback function returns. | S |
| 4e | **Verdict bar** for review mode: Approve, Approve with notes, Request changes, and a summary field; a marker on the tab under review. Rules below. | M |

### Track 5—Colour against the peers

Measured 2026-12-02 by `scripts/color-audit/peers/compare.py`, which resolves Dabarat's tokens through `audit.py` and sets them beside values copied from the peers' own stylesheets (`scripts/color-audit/peers/src/`, 20 palettes from GitHub, VS Code, Typora, Obsidian, VitePress, mdBook, MarkText, Plannotator, Zotero and Hypothesis). Full tables: `scripts/color-audit/peers/REPORT.md`. Contrast is WCAG 2 ratio and APCA Lc; colour distance is OKLab ×100, where about 2 is just noticeable.

**Where Dabarat already leads.** The existing audit holds: 0 P0, 0 P1.

| Role | Dabarat, all 8 themes | Peers |
|---|---|---|
| Link on page | 5.22–10.37 : 1, none under 4.5 | Typora GitHub 3.99, Obsidian 4.26†, Plannotator Latte 4.34 and mdBook navy 3.64 fall under 4.5 |
| Comment in a code block | 5.09–5.21 : 1 | VS Code Dark Modern 4.25, GitHub 5.74–5.94 |
| Body ink on a note highlight | 5.35–10.87 : 1 | MarkText dark 3.07, Obsidian dark 4.16† |
| Highlight against the page, light | 7.2–10.5 | GitHub 7.1, Hypothesis 9.9, Plannotator 5.6 |
| Highlight against the page, dark | 14.2–19.3 | GitHub 8.5, Plannotator 16.5 |

† Obsidian's base greys come from its published variable table; which grey serves which role, and its highlight, are recalled from its app stylesheet and were not read this session.

**Where it trails or breaks.**

| ID | Finding | Evidence | Change | Cost |
|---|---|---|---|---|
| 5a | **Rosé Pine shows five note types in three colours** (new defect D18). Question and Suggestion are the same foam (`--ctp-blue` and `--ctp-green` are both `#9ccfd8`); Comment and Important are the same gold (`--ctp-yellow` and `--ctp-peach` are both `#f6c177`), in Rosé Pine and in Dawn. | Distance 0.0 between the two washes. `audit.py` already reports these accent collisions as P2 but does not connect them to note types. | Note colours move to role tokens `--ann-comment`, `--ann-question`, `--ann-suggestion`, `--ann-important`, `--ann-bookmark`, aliasing today's accents and overridden where two coincide (Rosé Pine has pine, iris, love, gold and foam to draw on). | S |
| 5b | **Colour alone does not tell the types apart in any theme.** The closest two washes sit 1.2–2.6 apart in normal vision, and under simulated deuteranopia below 1.0 in seven themes (Ink 1.5). The highlight carries no second cue: `border-bottom: none`. | Vellum has seven pairs under 3; Tokyo Light four. The solid accents are 4.4–10.8 apart, four times the washes. Zotero's eight colours at the same alpha fare no better (0.2–0.5 under simulation), so this is the genre's weakness, not a regression. | A 2 px bottom rule in the solid role colour with a distinct line style per type (solid, dotted, dashed, double, wavy), as Plannotator does with rule and strike-through. The gutter bubble keeps its icon. | S |
| 5c | **The audit cannot see 5a or 5b.** It checks text on each wash, never wash against wash or wash against page. | — | Move the separation maths from `compare.py` into `audit.py`: every pair of note-type washes at least 3 apart in normal vision, the rule colours at least 3 apart under protan and deutan simulation, every wash at least 5 from the page. P1 on failure. | S |
| 5d | **Inline code ranks last among the peers in every theme.** Peers set near-body ink on a grey slab; Dabarat sets coloured ink on a wash. All eight still pass 4.5 : 1. | Ink 5.08 : 1 (Lc 41) and Vellum 5.13 (Lc 66), against GitHub 13.96–14.47 and VitePress 6.23–7.17. | Decision 5 below. If taken: `solve.py` walks `--code-fg` lighter on Ink and darker on Vellum, hue held, to about 6.5 : 1. | S |
| 5e | **Body ink is soft in the four imported palettes.** Latte Lc 79, Tokyo Light 81, Dawn 83, Tokyo Storm 72, against a peer median near 95 (light) and 80 (dark). Ink, Vellum, Mocha and Rosé Pine sit at or above the peer median. | Latte's ink is upstream's exact value; Plannotator's Catppuccin scores the same 7.06 : 1. APCA's guidance for body text is Lc 90 preferred, 75 minimum (quoted from memory; APCA is not a normative standard). Only Tokyo Storm falls under 75. | Keep the upstream inks by default. Add a `prefers-contrast: more` block that deepens `--ctp-text` and lifts the whisper tier to 4.5 : 1 in every theme. | S |
| 5f | **No answer to forced colours.** Windows High Contrast drops background washes, so every note highlight and the change tint would vanish. Neither Dabarat nor any fetched peer stylesheet mentions `forced-colors` or `prefers-contrast`. | `grep` over `static/` and over `peers/src/`. | A `forced-colors: active` block: highlights fall back to `Mark`/`MarkText`, the 5b rule to `Highlight`. | S |
| 5g | One Mocha token drifts from upstream without a note: `--ctp-sky` is `#89dcfe`, upstream `#89dceb`. Latte's four changes are documented darkenings; Plannotator made the same kind of fix to its Latte muted ink. | `catppuccin-palette.json`; 25 of 26 Mocha tokens identical, 22 of 26 Latte. | Confirm it is deliberate and comment it, or restore upstream. | S |

### Later

Sidenotes on wide windows when the gutter is closed; Readwise-style paragraph cursor; CriticMarkup views; numbered bookmarks; a minimap with note ticks; tab drag-reorder; "copy link to quote".

## Technical approach

### Keymap registry (2a)

```js
// static/js/keymap.js
KEYMAP.register({
  id: 'note.next', keys: 'n', scope: 'reading',
  label: 'Next note', when: () => !isTyping() && singleKeysEnabled(),
  run: () => focusNote(+1)
});
```

- **Dispatch.** One listener on `window` in the capture phase; a handled key calls `stopImmediatePropagation`. Other shortcuts move into the table one module at a time, the old listener deleted in the same change that registers its replacement.
- **Precedence.** The focused surface's keys, then selection keys (only for a selection inside `#content`), then reading keys. An open modal blocks everything but its own keys and those flagged global. This settles `c`, which is "compare" on a focused history row and "comment" on a selection.
- **Dismiss stack.** Supports removal from the middle (outside click, mode exit, hover popovers), and a surface may consume `Escape` itself before it is popped (the palette's tag and settings modes).
- **Layouts.** Tom types Hebrew and Greek. Letters match on `event.code`, punctuation on `event.key`; on a Hebrew layout `event.key` for the J key is ח. `Dead` keys, keyCode 229 and anything during IME composition are ignored. The overlay labels keys from `navigator.keyboard.getLayoutMap()`.
- **Chord.** `g g` has a 1 s window; any other key cancels it and runs normally. `G` matches code plus Shift, so Caps Lock does not trigger it.
- **Switch.** The single-key switch is read from `/api/config`, since `localStorage` is separate per port. It covers reading keys, the 2d selection keys and `?`; the palette and modifier shortcuts remain.

### Anchor matching (4c)

The stored shape is defined in plan 001 (`anchor.v`, `text`, `prefix`, `suffix`, `headingText`, `pos`, `lines`, `linesKey`, `placedText`). The client's part:

- `text`, `prefix`, `suffix` and `pos` are measured in the rendered document's text after the normalization step that follows `buildTextIndex()` (`annotations.js:162`, `:203`).
- **`text` is the quote as the reader selected it and is never rewritten.** When a note is placed on different wording, that wording goes in `placedText`; Accept on the chip copies it into `text`.
- A v1 anchor (`{text, heading, offset: 0}`) is valid input forever, and gains the v2 fields the first time it is placed. Quotes written by `--annotate` have inline Markdown stripped before matching, since `**x**` never matches rendered text.
- **Matching.** Following Hypothesis⁴: collect exact occurrences and, failing those, approximate ones within a bounded error budget; score every candidate by quote, prefix, suffix and distance from `pos`; accept the best above a threshold. An exact match whose context disagrees still shows the chip, and a quote under about 15 characters is accepted only with matching context, so a short phrase that survives elsewhere after its passage is deleted does not capture the note silently.
- **Cost.** Total matching time per render is capped; a note that ran out of time is "pending", not Unanchored, and "could not place at this version" is remembered per note so 200 unplaced notes do not stall each streamed write. The matcher is small enough to write locally¹⁵; a CDN copy with SRI is the alternative.
- **Writing back.** A window sends refreshed `pos`, `lines`, `linesKey` and `placedText` only when the content has been stable for about 2 s (agents write files in pieces, and the poll catches halves), only while visible, and never from a timed-out match.

### Block patching (4a)

```
poll → changed content
  → marked.parse → sanitizeHtml          (unchanged; CLAUDE.md rule holds)
  → build detached tree
  → for each top-level block: hash pristine outerHTML
  → align new hashes against live hashes (longest common subsequence)
  → keep matched nodes, swap the rest
  → hljs / twemoji on swapped nodes only
  → place all notes against the whole document; re-wrap those that moved
  → restore scroll to the anchor block + intra-block offset
  → emit changedBlocks → 4b
```

- **Hash before line numbers.** The pristine hash is stored beside each live node, because annotation wrapping and highlighting mutate the live HTML, and it is taken before `data-src-line` is set. Inserting one line renumbers every block below it; with the attribute inside the hash, all of them would swap and tint. Kept blocks have the attribute updated in place.
- **Line numbers include frontmatter.** `render()` parses `tabBody()`, the body with frontmatter stripped (`render.js:267-269`), so the renderer hook adds the frontmatter's line count. The sanitizer must allow `data-src-line`. The first task of 4a is a spike confirming that marked 15 exposes token positions for every block type including footnotes, run on a file with frontmatter; if it does not, each block's lines are found by locating its raw text in the source.
- **Hold while the reader is busy.** A swap destroys a selection and invalidates a half-captured anchor, so patches wait while there is a selection inside `#content`, a mouse button is down or the note form is open, for at most about 10 s. Captured anchors carry the change key they were taken at.
- **Scroll.** `html { scroll-behavior: smooth }` (`base-layout.css:5`) would animate a scripted restore, and Chromium's own `overflow-anchor` also corrects for kept nodes. Restore with instant behaviour and turn `overflow-anchor` off on `#content`, or rely on it alone; the spike decides. The restore and the `e` and `n`/`N` jumps use the TOC's scripted scroll, never `scrollIntoView`. A reader at the end of the document follows the new end.
- **Marks.** Per window, accumulated across streamed writes, cleared by visiting or "mark seen", never on a timer. Footnote renumbering must not tint paragraphs whose own text did not change.
- **Consumers.** TOC rebuild, heading ids, the lightbox image list, scroll spy and word count assumed a fresh DOM; each is driven from the swapped-block set or rebuilt explicitly.
- **Fallback.** Compare view and editor keep full replacement. Any failure in patching falls back to full replacement and logs once.

### Verdict bar (4e)

- Approve with notes is disabled at zero open notes. Request changes needs a note or a summary. Approving with notes still open asks once.
- Choosing a verdict re-places every note first, so the line spans sent are fresh.
- Confirmation uses `_showStatusBanner`. The review opens the gutter through `revealGutter()`.
- While a review is pending the window keeps a heartbeat when hidden (hidden windows send no requests today, `polling.js:116-119`) and sends a beacon on `pagehide`.
- Reviews of different files get one bar per tab and a marker on the tab.

### Needs from the server

Each is specified in plan 001; nothing here is built before its counterpart.

| Client item | Server counterpart |
|---|---|
| 1b Resolved disclosure, Reopen | Read the resolved archive; a reopen route that drops duplicate ids |
| 1c Path resolution | Resolve against the requesting tab's folder |
| 2c Single-key switch | `single_keys` whitelisted in `/api/config` |
| 4b Baseline for "what changed" | Last version shown per file, from the version store |
| 4c Anchor write-back | Patch-by-id route under the cross-process lock (1g) |
| 4d Copy feedback | The one feedback function behind the CLI |
| 4e Verdict bar | Review token, "activate, review pending" flag on `/api/tabs`, heartbeat and verdict routes |

## Implementation phases

Each line is one task and one commit. Tasks touching more than three files are split before work starts.

**Phase A—Placement** (1h → 1a client half → 1b, 1d, 1e, 1f)

**Phase B—Keyboard** (2a → 2b → 2c → 2d, 2i)
- [ ] `static/js/keymap.js`, the capture-phase dispatcher and the dismiss stack; all nine `Escape` handlers in this change, other listeners module by module after.
- [ ] `?` overlay; palette hints read the registry.
- [ ] Reading keys and the single-key switch; keyboard annotate; TOC filter.

**Phase C—Patch and anchor** (4a → 4b → 4c)
- [ ] Spike: marked token positions to `data-src-line`, on a file with frontmatter.
- [ ] Block patching in `render.js`; phase 7 (TOC) and phase 16 (annotation integrity) stay green.
- [ ] Change tint, marker and `e`.
- [ ] Anchor matching; extend phase 19 with rewrite cases driven over CDP.

**Phase D—Reading surface** (Track 3, any order, one screenshot each)
- [ ] 3a, 3b first (largest visible effect), then 3c–3j.

**Phase E—Review surfaces** (2e, 2f, 2g, 4d palette command, 4e verdict bar)

**Phase F—Colour against the peers** (5c → 5a → 5b → 5f, 5e; 5d and 5g after their decisions)
- [x] 5c first: `annotation_findings` in `audit.py` landed failing with 7 P1 (Rosé Pine, Dawn, both Tokyo themes), then passed after 5a. As built it gates the inks at 5 apart, the washes at 1 apart and each wash at 5 from the page; the washes are not held to 3 apart, because the underline is the designed cue and no palette reaches that at .20 alpha.
- [x] 5a role tokens `--ann-<type>-rgb` and `--ann-<type>-ink`, with overrides in Rosé Pine, Dawn, Tokyo Storm and Tokyo Light. Dawn's Suggestion is pine turned to green, the one value outside its palette.
- [x] 5b underline per type (solid, dotted, dashed, double, wavy) in the type's ink; `shots.py` gained a `notes-<theme>.png` state, since the static matrix loads in export mode and draws no highlights.
- [x] 5f forced-colours fallback and 5e `prefers-contrast: more` with a `--text-strong` per theme, both audited by rows in `USED_PAIRS`. `scripts/verify/phase25_note_colour_modes.py` reads the computed styles under Chrome's emulation of each mode in all eight themes; it caught the comment highlight keeping its author wash under forced colours, fixed in the same change.
- [x] 5d Ink inline code lifted to 6.56 : 1, hue held; other themes unchanged. 5g Mocha sky restored to upstream `#89dceb` (no rationale for the old value in history or docs).

**Colour rule for every phase.** Tracks 1 and 4 add colour too: the struck-through quote, the "text changed" chip, the change tint and marker, the verdict bar. Each new colour-and-surface pair is registered in `USED_PAIRS` in `scripts/color-audit/audit.py`, each override group names all four light themes, `phase17_tokens.py` passes, and each ships with its screenshot from `scripts/color-audit/shots.py`.

## Alternatives considered

- **Anchor against the source instead of the rendered text.** Line-and-column anchors survive rendering differences, but the reader selects rendered text, and mapping a rendered selection back through inline syntax needs a source map marked does not provide. Rendered-text anchors with a block-level line span cover the agent's need at a fraction of the work.
- **Per-token rendering with `marked.lexer` and keyed tokens.** Finer-grained than comparing rendered blocks, but footnotes and reference links are resolved across tokens, so rendering tokens singly breaks them. Comparing the sanitized output keeps the pipeline intact.
- **A build step and a framework.** Would tidy sixteen global-sharing modules. Rejected: zero-dependency install is the product, and none of the proposals needs it.

## Acceptance criteria

### Functional
- [ ] A note whose passage is deleted while a short phrase from it survives elsewhere is not placed there without the "text changed" chip.
- [ ] A note on the third of three identical phrases is on the third after reload.
- [ ] A half-typed reply survives a sidecar change from another window.
- [ ] Unplaced notes appear under Unanchored with their quote; none disappears from the gutter.
- [ ] Hebrew and Greek headings have readable slugs that do not change when another heading is inserted.
- [ ] No `keydown` listener on `document` or `window` exists outside `keymap.js`; element-level handlers and Tiptap are on a named allowlist; the `?` overlay lists every registry entry.
- [ ] A scripted key sequence over CDP opens a document, moves to a heading, runs "Annotate current block", types a note, steps to it with `n`, replies and resolves, with no pointer events.
- [ ] Single-key shortcuts do not fire in any input, textarea, contenteditable, the editor, the palette, or during IME composition; with the switch off they do not fire at all. On a Hebrew layout the J key still scrolls.
- [ ] After a live update, the first kept block at or above the top of the viewport is within 2 px of where it was.
- [ ] A document with a Hebrew heading and an English paragraph opening with a Hebrew word: the heading is right-to-left, the paragraph stays left-to-right.
- [ ] Mermaid, KaTeX and GitHub alerts render in all eight themes.

### Non-functional
- [ ] Default line length is 70–80 characters at every font size from 11 to 22 px.
- [ ] No interface text under 11 px.
- [ ] `scripts/color-audit/audit.py` exits 0 on P0; `phase17_tokens.py` passes; all four light themes named in every new override group.
- [ ] On a 5,000-line document, a `MutationObserver` counts exactly one replaced block for an edit inside a line and one added block for an inserted line.
- [ ] Popovers, overlay and dialogs are focus-contained, dismiss with `Escape`, and respect reduced motion.

### Quality gates
- [ ] Each defect fix begins with a check that fails before it.
- [ ] Each visual change ships alone with a screenshot.
- [ ] Reinstall, restart every instance and confirm the served bundle from `cd ~` before calling a change verified.

## Risks

| Risk | Mitigation |
|---|---|
| Block patching breaks a consumer that assumed a fresh DOM. | Full-replacement fallback; phases 7 and 16 as nets; ship 4a alone. |
| Approximate matching attaches a note to the wrong passage. | Conservative threshold, the "text changed" chip showing the original quote, and Unanchored as the default when unsure. |
| Slug change breaks stored `anchor.heading` values and persisted TOC state. | Fallback lookup by the old scheme; no rewrite of stored values. |
| Single-key shortcuts collide with the editor, palette or find field. | One `isTyping()` gate in the registry; selection gating for annotate keys; the off switch. |
| Marked 15 does not expose source positions for every block type. | Spike before 4a; fallback named above. |
| Narrower measure changes the look of every document at once. | Three widths with the old width retained as "wide"; screenshot matrix before merge. |
| The interface type scale disturbs the whisper tier. | Size floor only; colour tokens and waivers untouched. |

## Decisions for Tom

1. **Default measure (3a).** About 76 characters, with the present width kept as "wide". Recommended.
2. **Single-key reading keys (2c).** On by default with an off switch. Recommended; off-by-default is the conservative alternative.
3. **Order.** Phase A, then B, then C. Phase D items can be taken singly at any point.
4. **Second cue on note highlights (5b).** A 2 px styled rule under every highlight changes the look of every annotated document. Recommended, since no theme separates the five types by wash alone; the alternative is to fix only the Rosé Pine collision (5a) and accept that type is read from the gutter icon.
5. **Inline code ink (5d).** Leave the rubric as settled on 2026-09-06 (passes 4.5 : 1, last among peers), or lift Ink and Vellum to about 6.5 : 1 with the hue held. Recommended: lift Ink only, where Lc 41 is the lowest reading-surface value in the app.
6. **Mocha `--ctp-sky` (5g).** Deliberate, or restore upstream `#89dceb`.

## Documentation plan

- `CLAUDE.md`: the keymap registry as the only place to bind a key; the patch-render contract.
- `agent_docs/client-architecture.md`: `keymap.js`, block patching, note placement.
- `agent_docs/ui-chrome.md`: overlay, popovers, verdict bar, Unanchored group.
- `README.md`: shortcuts table generated from the registry.

## Sources

**Internal**
1. Repo research, 2026-12-02: `.subdaimon-output/repo-research.md`.
2. Earlier plans and rules: `CLAUDE.md`; `agent_docs/color-system.md`; `agent_docs/ui-chrome.md`; `docs/plans/2026-08-19-001-feat-instances-tabs-history-contrast-plan.md`; `docs/plans/2026-09-06-001-refactor-aesthetic-color-optimization-plan.md`; `plans/INDEX.md` (plans 007, 011, 012).
3. Comparable-apps survey, 2026-12-02: `.subdaimon-output/comparable-apps-survey.md` (30 apps, full source list in its §13).
3a. Peer colour comparison, 2026-12-02: `scripts/color-audit/peers/compare.py`, its output `scripts/color-audit/peers/REPORT.md`, and the peers' stylesheets as downloaded in `scripts/color-audit/peers/src/` (each palette's file is named in the report's Sources list).

**External**
4. Hypothesis client, `src/annotator/anchoring/match-quote.ts`: https://github.com/hypothesis/client · unanchored annotations: https://web.hypothes.is/help/what-are-unanchored-annotations/
6. Marked 2 shortcuts and interface: https://marked2app.com/help/Keyboard_Shortcuts.html · https://marked2app.com/help/Interface_Features.html
7. Quarto HTML basics: https://quarto.org/docs/output-formats/html-basics.html
8. GitHub keyboard shortcuts: https://docs.github.com/en/get-started/accessibility/keyboard-shortcuts
9. Obsidian 1.6.2 changelog and the RTL regression thread: https://obsidian.md/changelog/2024-06-07-desktop-v1.6.2/ · https://forum.obsidian.md/t/option-to-revert-to-old-rtl-formatting-after-1-6-2-update/84627
10. Docusaurus code blocks: https://docusaurus.io/docs/markdown-features/code-blocks
11. VS Code themes: https://code.visualstudio.com/docs/configure/themes
12. Readwise Reader: https://docs.readwise.io/reader/docs/faqs/highlights-tags-notes · https://docs.readwise.io/reader/docs/faqs/appearance
14. WCAG 2.1.4 Character Key Shortcuts: https://www.w3.org/WAI/WCAG22/Understanding/character-key-shortcuts.html
15. approx-string-match: https://github.com/robertknight/approx-string-match-js

Source numbers match plan 001; 5 and 13 are cited only there.
