---
name: Dabarat
version: "2.0"
description: Multi-theme scholarly Markdown previewer, annotator, and agent-review surface (8 WCAG AA themes anchored by The Scholar's Codex Ink/Vellum pair).
colors:
  primary: "#c79b4b"
  secondary: "#8aa2c4"
  accent: "#d47a56"
  background: "#181a24"
  surface: "#12131e"
  surfaceElevated: "#21222f"
  crust: "#0a0b14"
  text: "#e8e1cd"
  textMuted: "#a39d8c"
  border: "#2c2e40"
  success: "#6a9672"
  warning: "#c79b4b"
  error: "#d0676d"
  vellumBackground: "#faf3df"
  vellumSurface: "#f4ecd4"
  vellumCard: "#fffaec"
  vellumText: "#262526"
  vellumPrimary: "#3d4d6a"
  vellumAccent: "#a63a3a"
  mochaBackground: "#1e1e2e"
  mochaPrimary: "#89b4fa"
  latteBackground: "#eff1f5"
  lattePrimary: "#1a5cd7"
typography:
  display:
    fontFamily: "'Cormorant Garamond', 'Noto Serif Hebrew', Georgia, serif"
    fontSize: "2em"
    fontWeight: 700
    lineHeight: 1.25
  heading:
    fontFamily: "'Cormorant Garamond', 'Noto Serif Hebrew', Georgia, serif"
    fontSize: "1.5em"
    fontWeight: 600
    lineHeight: 1.25
  body:
    fontFamily: "'DM Sans', 'Noto Sans Hebrew', -apple-system, BlinkMacSystemFont, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.65
  mono:
    fontFamily: "'Victor Mono', 'Fira Code', monospace"
    fontSize: "0.82em"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  xs: "3px"
  sm: "4px"
  md: "6px"
  lg: "8px"
  xl: "10px"
  xxl: "12px"
  pill: "999px"
---

# Dabarat Design System

## 1. Visual Theme & Atmosphere

Dabarat is a scholarly, manuscript-inspired Markdown reader and annotation workbench built for long reading sessions and iterative human–agent review. It ships eight complete themes in four dark/light pairs—**Ink & Vellum** (*The Scholar's Codex*), **Catppuccin Mocha & Latte**, **Rosé Pine & Rosé Pine Dawn**, and **Tokyo Night Storm & Tokyo Light**—all sharing one semantic CSS custom-property vocabulary (`--ctp-*` plus role tokens) audited against WCAG AA by `scripts/color-audit/audit.py`.

The signature Ink/Vellum pair trades saturated developer neon for an earthed medieval pigment register: parchment-white ink (`#e8e1cd`) on deep lamp-lit navy (`#181a24`) for Ink, and iron-gall ink (`#262526`) on warm cream parchment (`#faf3df`) for Vellum. Pigments have fixed jobs: tungsten gold (`#c79b4b`) and iron-gall blue (`#3d4d6a`) mark the home title, rubricated ochre (`#d47a56`) and cinnabar (`#a63a3a`) mark the `h3` rubric and Vellum inline code, while functional interaction marks (selection, active TOC row, focus rings) remain calm blue across all eight themes.

**Key Characteristics:**
- Eight WCAG AA-verified themes (4 dark, 4 light) switching atomically via `html[data-theme]`
- Editorial serif display (`Cormorant Garamond`) paired with humanist sans body (`DM Sans`), cursive-italic monospace (`Victor Mono`), and on-demand Biblical Hebrew fallbacks (`Noto Serif Hebrew`, `Noto Sans Hebrew`)
- Glassmorphic right-edge floating controls with halo-glow hover, mutually exclusive right-hand panels (annotations gutter and version timeline), and a depth-ladder tab bar
- Zero-build vanilla CSS token system enforced by `scripts/verify/phase17_tokens.py`

## 2. Color Palette & Roles

Every raw hex lives exclusively in `dabarat/static/css/theme-variables.css`. Feature modules consume `--ctp-*` variables, `rgba(var(--ctp-*-rgb), alpha)` washes, and solved role tokens. Below are the flagship Scholar's Codex (Ink & Vellum) and Catppuccin (Mocha & Latte) registers.

### Background Surfaces
- **Ink Base (`--ctp-base`)** (`#181a24`, `{colors.background}`): Primary document canvas in Ink dark mode
- **Ink Mantle (`--ctp-mantle`)** (`#12131e`, `{colors.surface}`): TOC sidebar, editor toolbar, code blocks, and inactive tabs
- **Ink Card / Surface0 (`--card-bg`)** (`#21222f`, `{colors.surfaceElevated}`): Home cards, menus, annotation bubbles, and elevated pills
- **Ink Crust (`--ctp-crust`)** (`#0a0b14`, `{colors.crust}`): Status bar and tab bar well
- **Vellum Base (`--ctp-base`)** (`#faf3df`, `{colors.vellumBackground}`): Warm parchment reading surface (not pure white)
- **Vellum Mantle (`--ctp-mantle`)** (`#f4ecd4`, `{colors.vellumSurface}`): Sidebar, editor toolbar, and code blocks on Vellum
- **Vellum Card (`--card-bg`)** (`#fffaec`, `{colors.vellumCard}`): Elevated parchment card and scholia surface
- **Mocha Base (`--ctp-base`)** (`#1e1e2e`, `{colors.mochaBackground}`): Default Catppuccin dark document canvas
- **Latte Base (`--ctp-base`)** (`#eff1f5`, `{colors.latteBackground}`): Catppuccin light document canvas (paired with `#ffffff` `--card-bg`)

### Text & Content
- **Ink Primary Text (`--ctp-text`)** (`#e8e1cd`, `{colors.text}`): Parchment off-white body prose on Ink
- **Ink Muted / Subtext0 (`--ctp-subtext0`)** (`#a39d8c`, `{colors.textMuted}`): Secondary metadata, timestamps, captions
- **Vellum Primary Text (`--ctp-text`)** (`#262526`, `{colors.vellumText}`): Iron-gall near-black prose on Vellum
- **Home Metadata (`--home-meta`)** (`#99928a` Ink / `#605c4a` Vellum): Paths, timestamps, word counts, status-bar labels (solved ≥ 4.5:1 on base, card, crust, and home wash)
- **Home Controls (`--home-control`)** (`#999385` Ink / `#605c4b` Vellum): Interactive chrome labels, tab names, sidebar actions

### Brand & Accent
- **Tungsten Gold (`--home-title` / `--ctp-yellow`)** (`#c79b4b`, `{colors.primary}`): Ink signature title pigment and attention-hue for dirty/pending user edits
- **Iron-Gall Blue (`--ctp-blue`)** (`#8aa2c4` Ink `{colors.secondary}` / `#3d4d6a` Vellum `{colors.vellumPrimary}` / `#89b4fa` Mocha `{colors.mochaPrimary}` / `#1a5cd7` Latte `{colors.lattePrimary}`): Links, active TOC indicator, focus rings, interactive accents
- **Rubricated Ochre / Cinnabar (`--h3-color`)** (`#d47a56` Ink `{colors.accent}` / `#a63a3a` Vellum `{colors.vellumAccent}`): Single `h3` rubric accent and Vellum inline code ink
- **Border Hairline (`--ctp-surface1`)** (`#2c2e40`, `{colors.border}`): Structural dividers, `.btn` outlines, blockquote vertical rules

### Status & Attention Semantics
- **Success / Verdigris (`--ctp-green` / `--stat-add`)** (`#6a9672`, `{colors.success}`): Connected live-reload dot, added diff lines, approved verdict
- **Pending Work (`--ctp-yellow` / `--stat-chg`)** (`#c79b4b`, `{colors.warning}`): Unsaved editor dirty state, modified diff lines, warning banners
- **Provenance / External (`--external-badge-fg`)** (`#d77955` Ink / `#8a3303` Vellum): Sibling instance counts, unseen external-change dots (deliberately distinct from yellow pending-work hue)
- **Error / Sealing Wax (`--stat-del` / `--ctp-red` / `--badge-red-fg`)** (`#d0676d` `--stat-del` `{colors.error}`, `#b04a52` `--ctp-red`, `#e87c81` `--badge-red-fg` on Ink): Deleted diff lines, sealing-wax alerts, required-var badges, and unreadable sidecar or conflict error banners

## 3. Typography Rules

### Font Family
- **Display / Headings (`--font-serif`)**: `'Cormorant Garamond', 'Noto Serif Hebrew', Georgia, serif`
- **Body / UI (`--font-sans`)**: `'DM Sans', 'Noto Sans Hebrew', -apple-system, BlinkMacSystemFont, sans-serif`
- **Monospace (`--font-mono`)**: `'Victor Mono', 'Fira Code', monospace`
- **Hebrew Support**: `Noto Serif Hebrew` and `Noto Sans Hebrew` inject lazily via `#dabarat-hebrew-fonts` on first `/[\u0590-\u05FF]/` detection, covering full Biblical Hebrew niqqud and cantillation.

### Hierarchy

| Role | Font | Size | Weight | Line Height | Letter Spacing | Notes |
|------|------|------|--------|-------------|----------------|-------|
| Heading 1 | Cormorant Garamond | 2em | 700 | 1.25 | -0.02em | Subtle `--ctp-surface0` bottom rule |
| Heading 2 | Cormorant Garamond | 1.5em | 600 | 1.25 | -0.01em | Section divider; TOC primary anchor |
| Heading 3 | DM Sans | 1.2em | 600 | 1.25 | -0.01em | Rubric accent (`--h3-color`); audited ≥ 4.5:1 |
| Heading 4 | DM Sans | 1.05em | 600 (700 Scholar's Codex) | 1.25 | -0.01em | Tonal `--ctp-text` on Ink & Vellum |
| Body Prose | DM Sans | 15px (`--base-size`) | 400 | 1.65 | 0 | Scales 11–22px via `A-/A+` |
| Inline & Block Code | Victor Mono | 0.82em | 400 | 1.50 | 0 | Rose/rubric wash on light themes (`--code-bg`) |
| UI Control / Status | DM Sans / Victor Mono | 11px | 500 | 1.30 | 0.01em | `tabular-nums` on stats, timestamps, counts |

## 4. Component Stylings

### Buttons

**Secondary Pill (`.btn` — Shared Recipe)**
- Background: `{colors.surfaceElevated}` (`--card-bg`)
- Text: `{colors.text}` (`--home-control`)
- Border: `1px solid` `{colors.border}` (`--ctp-surface1`)
- Padding: `5px 10px`
- Radius: `{rounded.md}` (`--radius-md`)
- Hover: `--interactive-muted-bg` background shift
- Focus: `2px solid` `{colors.secondary}` (`:focus-visible` outline)
- Active: `transform: scale(0.96)`
- Disabled: `opacity: 0.55`

**Primary Action (`.ann-btn-primary`)**
- Background: `{colors.secondary}` (`--ctp-blue`)
- Text: `{colors.crust}` (`--ctp-crust`)
- Padding: `6px 14px`
- Radius: `{rounded.md}` (`--radius-md`)
- Border: `none`
- Hover: `filter: brightness(1.08)`

**Glassmorphic Float Button (`#float-column button`)**
- Background: `rgba(var(--ctp-mantle-rgb), 0.78)` with `backdrop-filter: blur(8px)`
- Text / Icon: `{colors.textMuted}` (`--home-control`)
- Border: `1px solid` `{colors.border}`
- Radius: `{rounded.pill}` (`--radius-pill`, 34×34px circle)
- Hover: halo glow (`rgba(var(--ctp-*-rgb), 0.25)`), `scale(1.08)`, expands `.float-btn-label` pill

### Cards & Containers
- **Home Card (`.home-card`)**: Background `{colors.surfaceElevated}` (`--card-bg`, `#fffaec` on Vellum, `#ffffff` on Latte/Dawn/Tokyo Light), `1px solid var(--card-border)`, radius `{rounded.lg}` (`8px`), 2px top accent strip keyed to file kind or `--home-title`.
- **Annotation Bubble (`.annotation-bubble`)**: Background `{colors.surfaceElevated}`, left border keyed to note type, radius `{rounded.lg}` (`8px`), elevation `--elevation-1`.
- **Blockquotes**: Upright `{colors.text}` body ink, `2px solid` `{colors.border}` left rule, no background fill, no blanket italic.
- **Tables**: Editorial by default (authored header casing, `{colors.surface}` sticky `thead`, horizontal rules only); `table.dense` (>8 rows or >5 cols) adds cell grid, `--row-even-bg` zebra, and `--row-hover-bg`.

### Inputs & Forms
- **Text Inputs & Textareas**: Background `{colors.surface}`, text `{colors.text}`, border `1px solid` `{colors.border}`, radius `{rounded.md}` (`6px`), focus ring `{colors.secondary}`.
- **Command Palette (`Cmd+K`)**: Centered modal on `{colors.surfaceElevated}`, `border: 1px solid` `{colors.border}`, radius `{rounded.xxl}` (`12px`), shadow `--elevation-2`, `aria-modal="true"` with `openDialog` focus trap.

### Badges & Pills
- **Tag & Metadata Pills (`.tag-pill`, `.pmc-label`)**: Accent wash `rgba(var(--ctp-<hue>-rgb), 0.15)` with solved `--badge-<hue>-fg` foreground text (≥ 4.5:1 on card, base, and surface0), radius `{rounded.pill}`.

### Navigation
- **Tab Bar (`#tab-bar`)**: Dark themes form a depth ladder (`crust` track → `mantle` inactive tab → `surface0` hover → `base` active tab, no top accent rule). Light themes paint a subtle blue wash over `--body-bg` with transparent inactive tabs and lifted `base` active tab. `role="tablist"` with roving `tabindex`.
- **TOC Sidebar (`#toc`)**: Resizable left rail on `{colors.surface}` (`--ctp-mantle`), `--toc-link` items, `--toc-active-bg` active highlight, `80px` `--toc-heading-offset`.

## 5. Layout Principles

### Spacing System
- Base unit: `4px` (implicit rhythm; no spacing CSS custom properties by 2026-09-06 decision)
- Common steps: `4px`, `6px`, `8px`, `12px`, `16px`, `20px`, `24px`, `32px`
- Sidebar width: `260px` default (`--toc-width`, drag-resizable 180–500px); annotations gutter: `280px` native column above `1400px`

### Grid & Container
- Prose measure: `--measure: 900px` shared identically by read mode, Tiptap WYSIWYG editor, frontmatter bar, and variables panel (plan 002 introduces character-based `ch` measure steps)
- Home card grid: `1` column (<900px), `2` columns (900–1599px), `3` columns (≥1600px), `20px` gap, equal-height stretched rows

### Whitespace Philosophy
- Reading-first calm: sidebars and right-edge gutter collapse cleanly so the document auto-centers with zero dead margin.
- Surface stepping replaces heavy borders: `crust` → `mantle` → `base` → `card-bg` defines structure without visual noise.

### Border Radius Scale
- `--radius-xs` (`3px`): micro inline pills, kbd chips
- `--radius-sm` (`4px`): sidebar rows, dense controls
- `--radius-md` (`6px`): `.btn`, inputs, toolbar buttons
- `--radius-lg` (`8px`): home cards, annotation bubbles, menus
- `--radius-xl` (`10px`): popovers, banners
- `--radius-2xl` (`12px`): command palette, frontmatter modal
- `--radius-pill` (`999px`): tags, float buttons, switches

## 6. Depth & Elevation

Z-index layers are named tokens (`--z-toc: 10`, `--z-panel: 15`, `--z-float: 25`, `--z-status: 30`, `--z-menu: 100`, `--z-banner: 300`, `--z-palette: 500`, `--z-modal: 1000`, `--z-lightbox: 1100`, `--z-overlay: 1200`).

| Level | Treatment | Use |
|-------|-----------|-----|
| Flat (0) | No shadow; `{colors.background}` (`--ctp-base`) or `{colors.surface}` (`--ctp-mantle`) | Document canvas, TOC rail, status bar |
| Surface (1) | `{colors.surfaceElevated}` (`--card-bg`) + `1px solid var(--card-border)` | Home cards, inline callouts, inset panels |
| Elevated (`--elevation-1`) | `0 2px 4px -1px rgba(0,0,0,0.22), 0 1px 2px -1px rgba(0,0,0,0.14)` on Ink (Mocha: `0.18`/`0.12`, Vellum: warm umber `rgba(70,48,20,…)`) | Dropdown menus, annotation bubbles, floating carousel |
| Modal (`--elevation-2`) | `0 12px 24px -8px rgba(0,0,0,0.32), 0 6px 12px -4px rgba(0,0,0,0.18), 0 2px 4px -1px rgba(0,0,0,0.12)` on Ink (Mocha: `0.28`/`0.16`/`0.10`, Vellum: umber) | Command palette, frontmatter modal, status banners, lightbox |

## 7. Do's and Don'ts

### Do
- Use `rgba(var(--ctp-*-rgb), alpha)` and role tokens (`--code-fg`, `--home-meta`, `--badge-*-fg`, `--elevation-1/2`) everywhere outside `theme-variables.css`.
- List all four light themes (`latte`, `vellum`, `rose-pine-dawn`, `tokyo-light`) together in every `[data-theme]` override block.
- Register every new foreground+surface pair in `USED_PAIRS` inside `scripts/color-audit/audit.py` and verify zero P0s plus `phase17_tokens.py`.
- Keep hover-revealed controls mirrored on `:focus-within` and `:focus-visible`, and guard every Motion One call with `if (window.Motion && !_prefersReducedMotion)`.
- Route status notices and errors through `_showStatusBanner()` with `role="status"` or `role="alert"`.

### Don't
- Don't write raw hexes, named colors, raw px radii, z-index ≥ 10, literal transition durations, `transition: all`, or neutral `rgba()` box-shadows in feature CSS modules.
- Don't use `--ctp-surface1` as a hover background on `--card-bg` (invisible on white light-theme cards)—use `--interactive-hover-bg` or `--interactive-muted-bg`.
- Don't replace Vellum's warm umber shadows (`rgba(70, 48, 20, …)`) or `#fffaec` card surface with neutral black shadows or `#ffffff`.
- Don't add inline `onclick` attributes to dynamically built HTML or assign `marked.parse()` output to `innerHTML` without `sanitizeHtml()`.
- Don't strip signature chrome effects (glassmorphic floats, halo hovers, frontmatter indicator glow) or introduce toast popups.

## 8. Responsive Behavior

### Breakpoints
| Name | Width | Key Changes |
|------|-------|-------------|
| Narrow | `< 900px` | TOC auto-collapses to slide-over overlay (`#toc-restore` shown); home cards stack to 1 column; annotations gutter operates as dismissible overlay |
| Medium | `900px – 1400px` | TOC pinned left rail; home cards render 2-column grid; annotations gutter remains overlay; `#float-column` sits at `right: 14px` |
| Wide | `> 1400px` | Annotations gutter docks as native right column (toggleable via `html.gutter-hidden`); `#float-column` steps left to `right: 294px` when gutter is visible |
| Ultrawide | `≥ 1600px` | Home card grid expands to 3 columns; prose column stays centered at `--measure` |

### Touch Targets
- Standard toolbar and pill controls maintain ≥ 28px minimum height (`32px` on editor toolbar, `34×34px` on float buttons).
- Tab close buttons, overflow list rows, and menu items carry explicit padding and keyboard focus indicators.

### Collapsing Strategy
- **Left rail:** collapses via `Cmd+\` or `< 900px` matchMedia without overwriting saved `dabarat-toc-collapsed` preference; `#content` auto-centers.
- **Right gutter:** native column above `1400px`, overlay below `1400px`; both close through `dismissGutter()` and reopen through `revealGutter()`.
- **Print / PDF:** all navigation chrome, floats, gutter, and overlays hide under `@media print`; `#content` expands full width with theme-preserving backgrounds (`#fff` on Latte/Dawn/Tokyo Light, parchment `--ctp-base` on Vellum).

## 9. Agent Prompt Guide

### Quick Color Reference
- **Primary / Signature (Ink / Vellum):** `#c79b4b` (`{colors.primary}`) / `#3d4d6a` (`{colors.vellumPrimary}`)
- **Interactive Accent (Ink / Mocha / Latte):** `#8aa2c4` (`{colors.secondary}`) / `#89b4fa` (`{colors.mochaPrimary}`) / `#1a5cd7` (`{colors.lattePrimary}`)
- **Rubric Accent (Ink / Vellum):** `#d47a56` (`{colors.accent}`) / `#a63a3a` (`{colors.vellumAccent}`)
- **Page Background (Ink / Vellum / Mocha / Latte):** `#181a24` (`{colors.background}`) / `#faf3df` (`{colors.vellumBackground}`) / `#1e1e2e` (`{colors.mochaBackground}`) / `#eff1f5` (`{colors.latteBackground}`)
- **Panel / Rail Surface (Ink / Vellum):** `#12131e` (`{colors.surface}`) / `#f4ecd4` (`{colors.vellumSurface}`)
- **Elevated Card Surface (Ink / Vellum):** `#21222f` (`{colors.surfaceElevated}`) / `#fffaec` (`{colors.vellumCard}`)
- **Status Bar / Crust (Ink):** `#0a0b14` (`{colors.crust}`)
- **Primary Text (Ink / Vellum):** `#e8e1cd` (`{colors.text}`) / `#262526` (`{colors.vellumText}`)
- **Muted Text (Ink):** `#a39d8c` (`{colors.textMuted}`)
- **Border Hairline (Ink):** `#2c2e40` (`{colors.border}`)
- **Semantic Status (Success / Warning / Error):** `#6a9672` (`{colors.success}`) / `#c79b4b` (`{colors.warning}`) / `#d0676d` (`{colors.error}`)

### Quick Typography & Radius Reference
- **Display / Headings:** `'Cormorant Garamond', 'Noto Serif Hebrew', Georgia, serif`
- **Body / UI:** `'DM Sans', 'Noto Sans Hebrew', sans-serif` (`15px`, `line-height: 1.65`)
- **Code:** `'Victor Mono', 'Fira Code', monospace` (`0.82em`)
- **Radii:** `3px` (`xs`), `4px` (`sm`), `6px` (`md`), `8px` (`lg`), `10px` (`xl`), `12px` (`2xl`), `999px` (`pill`)
- **Validation Gates:** `npx @google/design.md lint DESIGN.md`, `python3 scripts/color-audit/audit.py`, `python3 scripts/verify/phase17_tokens.py`
