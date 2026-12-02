#!/usr/bin/env python3
"""Dabarat's eight themes beside the palettes other Markdown readers ship.

Reads Dabarat's tokens through audit.py (same parser, same contrast maths)
and compares them, role by role, with values copied from the peers' own
stylesheets in ./src/ (downloaded 2026-12-02; each PEERS row names its file).

    python3 scripts/color-audit/peers/compare.py > scripts/color-audit/peers/REPORT.md

Sections: role contrast, rank of each theme among the peers, highlight
legibility and visibility, annotation-type separation under simulated
colour-vision deficiency, drift from the upstream Catppuccin palette.
"""
import json
import math
import re
import sys
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import audit  # noqa: E402

SRC = HERE / "src"


# ── colour helpers ───────────────────────────────────────────────────────

def hx(s):
    """#rgb, #rrggbb, #rrggbbaa → (r, g, b, a)."""
    s = s.lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    a = int(s[6:8], 16) / 255 if len(s) == 8 else 1.0
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), a)


def rgba(r, g, b, a=1.0):
    return (r, g, b, a)


def hsl(h, s, l):
    s, l = s / 100, l / 100
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(h // 60) % 6]
    return (round((r + m) * 255), round((g + m) * 255), round((b + m) * 255), 1.0)


def _lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gam(v):
    v = min(1.0, max(0.0, v))
    return 255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)


oklab, d_ok = audit.oklab, audit.d_ok   # OKLab distance ×100; about 2 is just noticeable


def oklch(L, C, h, a=1.0):
    """oklch() → sRGB (r, g, b, a), clipped to gamut."""
    A, B = C * math.cos(math.radians(h)), C * math.sin(math.radians(h))
    l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3
    m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3
    s = (L - 0.0894841775 * A - 1.2914855480 * B) ** 3
    return (_gam(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
            _gam(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
            _gam(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s), a)


# Machado, Oliveira & Fernandes (2009), severity 1.0, applied in linear RGB.
CVD = {
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritan": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def simulate(rgb, kind):
    lin = [_lin(c) for c in rgb[:3]]
    return tuple(_gam(sum(m * v for m, v in zip(row, lin))) for row in CVD[kind])


def flat(layers):
    return audit.composite([tuple(l) if len(l) == 4 else (*l, 1.0) for l in layers])


# ── peers: values copied from the files in ./src ─────────────────────────
# code = (fg, wash over the page); pre = (fg, block bg); mark = wash over the page.
# None = the stylesheet does not set that role.

W, K = hx("#ffffff"), hx("#000000")
PEERS = [
    dict(name="GitHub", mode="light", src="github-markdown.css", bg=W, text=hx("#1f2328"), muted=hx("#59636e"),
         link=hx("#0969da"), code=(hx("#1f2328"), hx("#818b981f")), pre=(hx("#1f2328"), hx("#f6f8fa")),
         comment=hx("#59636e"), mark=hx("#fff8c5")),
    dict(name="GitHub", mode="dark", src="github-markdown.css", bg=hx("#0d1117"), text=hx("#f0f6fc"), muted=hx("#9198a1"),
         link=hx("#4493f8"), code=(hx("#f0f6fc"), hx("#656c7633")), pre=(hx("#f0f6fc"), hx("#151b23")),
         comment=hx("#9198a1"), mark=hx("#bb800926")),
    dict(name="VS Code preview (Light Modern)", mode="light", src="vscode-light-modern.json, vscode-light-vs.json",
         bg=W, text=hx("#3B3B3B"), muted=None, link=hx("#005FB8"), code=(hx("#3B3B3B"), hx("#0000001F")),
         pre=(hx("#3B3B3B"), hx("#F8F8F8")), comment=hx("#008000"), mark=None),
    dict(name="VS Code preview (Dark Modern)", mode="dark", src="vscode-dark-modern.json, vscode-dark-vs.json",
         bg=hx("#1F1F1F"), text=hx("#CCCCCC"), muted=None, link=hx("#4daafc"), code=(hx("#D0D0D0"), hx("#3C3C3C")),
         pre=(hx("#CCCCCC"), hx("#2B2B2B")), comment=hx("#6A9955"), mark=None),
    dict(name="Typora (GitHub theme)", mode="light", src="typora-github.css", bg=W, text=rgba(51, 51, 51),
         muted=hx("#777777"), link=hx("#4183C4"), code=(rgba(51, 51, 51), hx("#f3f4f4")),
         pre=(rgba(51, 51, 51), hx("#f8f8f8")), comment=None, mark=None),
    dict(name="Typora (Night theme)", mode="dark", src="typora-night.css", bg=hx("#363B40"), text=hx("#b8bfc6"),
         muted=hx("#9DA2A6"), link=hx("#e0e0e0"), code=None, pre=(hx("#b8bfc6"), hx("#333333")),
         comment=None, mark=hx("#D3D40E")),
    # Base greys are in obsidian-colors.md. Which grey serves which role
    # (text base-100, muted base-70, page base-00) and the 0.4 yellow highlight
    # are NOT in that file: they are recalled from Obsidian's app.css.
    dict(name="Obsidian (default) †", mode="light", src="obsidian-colors.md", bg=W, text=hx("#222222"),
         muted=hx("#5c5c5c"), link=hsl(258, 88, 66), code=None, pre=None, comment=None, mark=rgba(255, 208, 0, 0.4)),
    dict(name="Obsidian (default) †", mode="dark", src="obsidian-colors.md", bg=hx("#1c1c1c"), text=hx("#dadada"),
         muted=hx("#b3b3b3"), link=hsl(258, 88, 66), code=None, pre=None, comment=None, mark=rgba(255, 208, 0, 0.4)),
    dict(name="VitePress", mode="light", src="vitepress-vars.css", bg=W, text=hx("#3c3c43"), muted=hx("#67676c"),
         link=hx("#3451b2"), code=(hx("#3451b2"), rgba(142, 150, 170, 0.14)), pre=None, comment=None, mark=None),
    dict(name="VitePress", mode="dark", src="vitepress-vars.css", bg=hx("#1b1b1f"), text=hx("#dfdfd6"),
         muted=hx("#98989f"), link=hx("#a8b1ff"), code=(hx("#a8b1ff"), rgba(101, 117, 133, 0.16)), pre=None,
         comment=None, mark=None),
    dict(name="mdBook (light)", mode="light", src="mdbook-variables.css", bg=W, text=K, muted=None,
         link=hx("#20609f"), code=(hx("#301900"), rgba(0, 0, 0, 0)), pre=None, comment=None, mark=hx("#a2cff5")),
    dict(name="mdBook (navy)", mode="dark", src="mdbook-variables.css", bg=hsl(226, 23, 11), text=hx("#bcbdd0"),
         muted=None, link=hx("#2b79a2"), code=(hx("#c5c8c6"), rgba(0, 0, 0, 0)), pre=None, comment=None,
         mark=hx("#a2cff5")),
    dict(name="MarkText (default)", mode="light", src="marktext-index.css", bg=W, text=hx("#4d4d4d"), muted=None,
         link=None, code=(hx("#4d4d4d"), hx("#d8d8d869")), pre=(hx("#4d4d4d"), rgba(0, 0, 0, 0.03)), comment=None,
         mark=rgba(33, 181, 111, 0.4)),
    dict(name="MarkText (dark)", mode="dark", src="marktext-dark.css", bg=hx("#282828"), text=rgba(255, 255, 255, 0.7),
         muted=None, link=None, code=(rgba(255, 255, 255, 0.7), hx("#424344")), pre=(hx("#f8f8f2"), hx("#424344")),
         comment=None, mark=rgba(102, 177, 255, 0.6)),
    dict(name="MarkText (Catppuccin Mocha)", mode="dark", src="marktext-catppuccin-mocha.css", bg=hx("#1e1e2e"),
         text=hx("#cdd6f4"), muted=None, link=None, code=(hx("#cdd6f4"), hx("#313244")),
         pre=(hx("#cdd6f4"), hx("#313244")), comment=None, mark=rgba(137, 180, 250, 0.6)),
    dict(name="Plannotator (Catppuccin)", mode="dark", src="plannotator-catppuccin.css, plannotator-theme.css",
         bg=hx("#1e1e2e"), text=hx("#cdd6f4"), muted=hx("#a6adc8"), link=hx("#89b4fa"), code=None,
         pre=(hx("#cdd6f4"), hx("#181825")), comment=None, mark=oklch(0.70, 0.18, 60, 0.30)),
    dict(name="Plannotator (Catppuccin)", mode="light", src="plannotator-catppuccin.css, plannotator-theme.css",
         bg=hx("#eff1f5"), text=hx("#4c4f69"), muted=hx("#696c82"), link=hx("#1e66f5"), code=None,
         pre=(hx("#4c4f69"), hx("#e6e9ef")), comment=None, mark=oklch(0.70, 0.20, 60, 0.15)),
    dict(name="Zotero reader (Dark)", mode="dark", src="zotero-defines.js", bg=hx("#2E3440"), text=hx("#D8DEE9"),
         muted=None, link=None, code=None, pre=None, comment=None, mark=None),
    dict(name="Zotero reader (Sepia)", mode="light", src="zotero-defines.js", bg=hx("#F4ECD8"), text=hx("#5B4636"),
         muted=None, link=None, code=None, pre=None, comment=None, mark=None),
    dict(name="Hypothesis (on a white page)", mode="light", src="hypothesis-highlights.scss", bg=W, text=K,
         muted=None, link=None, code=None, pre=None, comment=None, mark=rgba(255, 255, 60, 0.4)),
]

ZOTERO = {"yellow": "#ffd400", "red": "#ff6666", "green": "#5fb236", "blue": "#2ea8e5",
          "purple": "#a28ae5", "magenta": "#e56eee", "orange": "#f19837", "gray": "#aaaaaa"}

ANNOTATION = dict(audit.ANNOTATION_TYPES)   # type → wash alpha


# ── Dabarat rows, resolved through audit.py ──────────────────────────────

def dabarat_rows():
    themes = audit.parse_themes(audit.THEME_CSS.read_text())
    rows = []
    for name in audit.THEMES:
        t = themes[name]
        r = lambda spec: audit.resolve_color(t, spec)  # noqa: E731
        rows.append(dict(
            name=f"Dabarat {name}", mode="light" if name in audit.LIGHT_THEMES else "dark", theme=name, tokens=t,
            src="theme-variables.css", bg=r("var(--ctp-base)"), text=r("var(--ctp-text)"),
            muted=r("var(--ctp-subtext0)"), link=r("var(--ctp-blue)"),
            code=(r("var(--code-fg)"), r("var(--code-bg)")), pre=(r("var(--ctp-text)"), r("var(--ctp-mantle)")),
            comment=r("var(--hljs-comment)"), mark=r("rgba(var(--ann-comment-rgb), 0.25)")))
    return rows


def pair(fg, layers):
    bg = flat(layers)
    fg = flat([(*bg, 1.0), fg])  # translucent ink (MarkText dark) sits on its surface
    return audit.wcag(fg, bg), audit.apca_lc(fg, bg)


def cell(v):
    return "–" if v is None else f"{v[0]:.2f} / {v[1]:.0f}"


def metrics(a):
    bg = a["bg"]
    m = {"body": pair(a["text"], [bg])}
    m["muted"] = pair(a["muted"], [bg]) if a["muted"] else None
    m["link"] = pair(a["link"], [bg]) if a["link"] else None
    m["code"] = pair(a["code"][0], [bg, a["code"][1]]) if a["code"] else None
    m["pre"] = pair(a["pre"][0], [bg, a["pre"][1]]) if a["pre"] else None
    m["comment"] = pair(a["comment"], [bg, a["pre"][1]]) if a["comment"] and a["pre"] else None
    if a["mark"]:
        hl = flat([bg, a["mark"]])
        m["mark_text"] = pair(a["text"], [bg, a["mark"]])
        m["mark_vis"] = (audit.wcag(hl, flat([bg])), d_ok(hl, flat([bg])))
    else:
        m["mark_text"] = m["mark_vis"] = None
    return m


def main():
    dab = dabarat_rows()
    allrows = dab + PEERS
    met = {id(a): metrics(a) for a in allrows}
    out = []
    p = out.append

    p("# Dabarat palettes beside the peers' shipped palettes\n")
    p("Generated by `scripts/color-audit/peers/compare.py`. Cells are WCAG 2 ratio / APCA Lc. "
      "† = role mapping recalled, not read from the fetched file.\n")

    for mode in ("light", "dark"):
        p(f"\n## Role contrast, {mode} palettes\n")
        p("| Palette | Body | Muted | Link | Inline code | Code block | Code comment |")
        p("|---|---|---|---|---|---|---|")
        for a in sorted((a for a in allrows if a["mode"] == mode), key=lambda a: -met[id(a)]["body"][1]):
            m = met[id(a)]
            p(f"| {a['name']} | {cell(m['body'])} | {cell(m['muted'])} | {cell(m['link'])} | "
              f"{cell(m['code'])} | {cell(m['pre'])} | {cell(m['comment'])} |")

    p("\n## Where each Dabarat theme ranks among same-mode peers (1 = highest contrast)\n")
    p("| Theme | Body | Muted | Link | Inline code | Code comment |")
    p("|---|---|---|---|---|---|")
    for a in dab:
        cells = []
        for role in ("body", "muted", "link", "code", "comment"):
            peers = [met[id(b)][role][1] for b in PEERS if b["mode"] == a["mode"] and met[id(b)][role]]
            mine = met[id(a)][role][1]
            cells.append(f"{1 + sum(v > mine for v in peers)} of {len(peers) + 1}")
        p(f"| {a['name']} | " + " | ".join(cells) + " |")

    p("\n## Highlight: text on it, and how far it stands off the page\n")
    p("Text = body ink on the highlight (WCAG / Lc). Stand-off = highlight against the bare page "
      "(WCAG ratio / OKLab distance ×100; about 2 is just noticeable).\n")
    p("| Palette | Highlight | Text on it | Stand-off |")
    p("|---|---|---|---|")
    for a in allrows:
        m = met[id(a)]
        if not m["mark_text"]:
            continue
        label = "comment wash, yellow .25" if "theme" in a else "default highlight"
        p(f"| {a['name']} ({a['mode']}) | {label} | {cell(m['mark_text'])} | "
          f"{m['mark_vis'][0]:.2f} / {m['mark_vis'][1]:.1f} |")

    p("\n## Annotation types: stand-off from the page and from each other\n")
    p("Each cell is OKLab distance ×100. `page` = the faintest type against the bare page; "
      "`pair` = the two types closest to each other, for normal vision and three simulated deficiencies.\n")
    p("| Palette | Faintest vs page | Closest pair (normal) | protan | deutan | tritan |")
    p("|---|---|---|---|---|---|")

    def sep_row(label, bg, washes):
        comp = {k: flat([bg, w]) for k, w in washes.items()}
        base = flat([bg])
        faint = min(comp, key=lambda k: d_ok(comp[k], base))
        cells = [f"{faint} {d_ok(comp[faint], base):.1f}"]
        for kind in (None, "protan", "deutan", "tritan"):
            sim = {k: (simulate(v, kind) if kind else v) for k, v in comp.items()}
            a_, b_ = min(combinations(sim, 2), key=lambda ab: d_ok(sim[ab[0]], sim[ab[1]]))
            cells.append(f"{a_}/{b_} {d_ok(sim[a_], sim[b_]):.1f}")
        p(f"| {label} | " + " | ".join(cells) + " |")

    for a in dab:
        washes = {k: audit.resolve_color(a["tokens"], f"rgba(var(--ann-{k}-rgb), {al})")
                  for k, al in ANNOTATION.items()}
        sep_row(a["name"] + ", wash", a["bg"], washes)
        # The underline rule: solid ink, so it is measured on its own, not over the page
        inks = {k: audit.resolve_color(a["tokens"], f"var(--ann-{k}-ink)") for k in ANNOTATION}
        sep_row(a["name"] + ", underline ink", a["bg"], inks)
    for label, bg in (("Zotero 8 colours at .25 on white", W), ("Zotero 8 colours at .25 on its Dark page", hx("#2E3440"))):
        sep_row(label, bg, {k: (*hx(v)[:3], 0.25) for k, v in ZOTERO.items()})
    for label, bg in (("Zotero first 5 at .25 on white", W),):
        sep_row(label, bg, {k: (*hx(v)[:3], 0.25) for k, v in list(ZOTERO.items())[:5]})

    p("\n## Drift from upstream Catppuccin (`catppuccin-palette.json`)\n")
    up = json.loads((SRC / "catppuccin-palette.json").read_text())
    themes = audit.parse_themes(audit.THEME_CSS.read_text())
    p("| Theme | Token | Upstream | Dabarat | OKLab ×100 |")
    p("|---|---|---|---|---|")
    for flavour in ("mocha", "latte"):
        same = 0
        for tok, v in up[flavour]["colors"].items():
            raw = themes[flavour].get(f"--ctp-{tok}")
            if raw is None or not re.fullmatch(r"#[0-9a-fA-F]{6}", raw.strip()):
                continue
            if raw.strip().lower() == v["hex"].lower():
                same += 1
                continue
            p(f"| {flavour} | {tok} | {v['hex']} | {raw.strip()} | {d_ok(hx(raw.strip()), hx(v['hex'])):.1f} |")
        p(f"| {flavour} | *identical tokens* | {same} | | |")

    p("\n## Sources\n")
    for a in PEERS:
        p(f"- {a['name']} ({a['mode']}): `src/{a['src']}`")
    print("\n".join(out))


if __name__ == "__main__":
    main()
