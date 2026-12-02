# dabarat

Python package — the core application.

| File | Description |
|------|-------------|
| `__init__.py` | Package metadata (version, author) |
| `__main__.py` | CLI entry point — serve, `--add`, `--annotate`, `--feedback`, `--reply`, `--resolve`, `--review`, `--export-pdf` |
| `server.py` | HTTP server (`PreviewHandler`) and 61 REST API routes |
| `template.py` | HTML shell assembly — inlines JS + CSS from `static/` |
| `annotations.py` | Cross-process locked sidecar JSON I/O, anchor patching, tag management |
| `feedback.py` | Structured review feedback builder & Markdown formatter (CLI + HTTP) |
| `bookmarks.py` | Locked atomic `~/.claude/bookmarks/` persistence + delete cleanup |
| `frontmatter.py` | Stdlib YAML frontmatter parser (with pyyaml fallback) |
| `diff.py` | Side-by-side markdown diff engine (`SequenceMatcher`) |
| `history.py` | SQLite version history & per-window baselines (`~/.dabarat/versions.db`) |
| `recent.py` | Recently opened files + metadata extraction |
| `workspace.py` | Multi-root `.dabarat-workspace` CRUD + recent workspaces |
| `instances.py` | Multi-instance discovery (PID files + sibling HTTP probes) |
| `pdf_export.py` | Headless Chrome CDP PDF export (paper sizes, footers, endnotes) |
| `static/` | Client-side assets — see [static/INDEX.md](static/INDEX.md) |

## Entry Points

- `python3 -m dabarat file.md` — start server + open browser
- `python3 -m dabarat --add file.md` — add tab to running instance
- `python3 -m dabarat --annotate file.md --text "..." --comment "..." --type comment` — CLI annotation
