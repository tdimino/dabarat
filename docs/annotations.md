# Annotations

## Types

| Type | Icon | Purpose |
|------|------|---------|
| Comment | `ph-chat-circle` | General notes |
| Question | `ph-question` | Questions for the author |
| Suggestion | `ph-lightbulb` | Proposed changes |
| Important | `ph-warning` | Flagged passages |
| Bookmark | `ph-bookmark-simple` | Persisted to `~/.claude/bookmarks/` |

## Schema

Annotations are stored in sidecar JSON files (`file.md.annotations.json`) alongside each document. The original markdown is never modified.

```json
{
  "version": 1,
  "tags": ["draft", "research"],
  "annotations": [
    {
      "id": "a1b2c3",
      "anchor": {
        "v": 2,
        "text": "selected passage",
        "prefix": "text before ",
        "suffix": " text after",
        "headingText": "Section Title",
        "pos": 142,
        "lines": [10, 11],
        "linesKey": "1764698580000000000:48211",
        "placedText": null
      },
      "author": { "name": "Tom", "type": "human" },
      "created": "2026-12-02T12:00:00+00:00",
      "body": "This needs revision.",
      "type": "comment",
      "resolved": false,
      "replies": []
    }
  ],
  "reviews": [
    {
      "round": 1,
      "verdict": "changes-requested",
      "summary": "Clarify section two.",
      "created": "2026-12-02T12:05:00+00:00"
    }
  ]
}
```
Legacy v1 anchors (`{ "text", "heading", "offset" }`) remain valid alongside v2 anchors. All sidecar mutations run under a bounded cross-process advisory lock (`.<file>.annotations.lock`) with atomic write-replace.

## Workflow

- **Create**: Select text in the preview, pick an annotation type from the floating carousel
- **Reply**: Click the reply icon on any annotation bubble (or `dabarat --reply ID file.md --comment "..."`)
- **Resolve / Reopen**: Click the checkmark to archive (or `dabarat --resolve ID file.md`); resolved annotations move to `file.md.annotations.resolved.json` and can be restored via `POST /api/reopen`
- **Notes outlive their passage**: Only an explicit delete removes a note—annotations whose anchor text no longer matches the source stay in the sidecar until deleted
- **Feedback & Review**: Run `dabarat --feedback file.md [--json]` to export open notes with source line spans, or `dabarat --review file.md --wait` to block until a verdict is submitted

## Bookmarks

When an annotation has type `bookmark`, it is additionally persisted globally:

- **Index**: `~/.claude/bookmarks/INDEX.md` — most-recent-first listing
- **Snippets**: `~/.claude/bookmarks/snippets/{date}-{slug}.md` — individual bookmark files

## Tags

Tags are stored in the sidecar JSON `"tags"` array alongside annotations.

**Predefined tags**: `draft`, `reviewed`, `final`, `important`, `archived`, `research`, `personal`

**Prompt-specific tags**: `prompt:system`, `prompt:user`, `prompt:assistant`, `prompt:chain`, `prompt:cognitive`, `prompt:tested`

**Custom tags**: Type `#` in the command palette search field to create any tag. Tags appear as colored pills in the palette header, status bar, and tab bar.

## CLI Annotation

Write annotations without a browser:

```bash
dabarat --annotate document.md \
  --text "some passage" \
  --comment "This needs revision" \
  --type suggestion \
  --author "Claude"
```
