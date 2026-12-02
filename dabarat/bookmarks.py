"""Global Claude Code bookmarks — saves markdown snippets to ~/.claude/bookmarks/."""

import datetime
import os
import re

from . import annotations

BOOKMARKS_DIR = os.path.expanduser("~/.claude/bookmarks")
SNIPPETS_DIR = os.path.join(BOOKMARKS_DIR, "snippets")
INDEX_PATH = os.path.join(BOOKMARKS_DIR, "INDEX.md")


def _ensure_dirs():
    os.makedirs(SNIPPETS_DIR, exist_ok=True)
    index_dir = os.path.dirname(INDEX_PATH)
    if index_dir:
        os.makedirs(index_dir, exist_ok=True)


def _lock_path():
    base_dir = os.path.dirname(INDEX_PATH) or BOOKMARKS_DIR
    return os.path.join(base_dir, ".bookmarks.lock")


def _slugify(text, max_len=40):
    slug = re.sub(r"[^\w\s-]", "", (text or "").lower().strip())
    slug = re.sub(r"[\s_-]+", "-", slug)
    return slug[:max_len].rstrip("-")


def _one_line(text, max_len):
    cleaned = " ".join((text or "").splitlines()).strip()
    if len(cleaned) > max_len:
        return cleaned[:max_len] + "..."
    return cleaned


def save(*, anchor_text, body, author, source_file, ann_id, heading=""):
    """Save a bookmark snippet and update the global index (locked & atomic).

    Records `ann_id` in both the snippet file and its INDEX.md row so a
    subsequent explicit delete of the bookmark note can remove both cleanly.
    Cleans up the snippet if INDEX.md update fails.
    Returns the path to the created snippet file.
    """
    anchor_text = anchor_text or ""
    body = body or ""
    author = author or "Unknown"
    heading = heading or ""
    _ensure_dirs()

    with annotations.locked_file(_lock_path()):
        now = datetime.datetime.now(datetime.timezone.utc)
        date_str = now.strftime("%Y-%m-%d")
        time_str = now.strftime("%H:%M UTC")
        slug = _slugify(anchor_text[:60]) or ann_id
        filename = f"{date_str}-{slug}.md"
        snippet_path = os.path.join(SNIPPETS_DIR, filename)

        # Deduplicate filename if needed
        counter = 1
        while os.path.exists(snippet_path):
            filename = f"{date_str}-{slug}-{counter}.md"
            snippet_path = os.path.join(SNIPPETS_DIR, filename)
            counter += 1

        # Write snippet file atomically
        source_basename = os.path.basename(source_file)
        heading_line = f"**Section:** {heading}\n" if heading else ""
        title_preview = _one_line(anchor_text, 80)
        snippet_content = f"""# Bookmark: {title_preview}

**Source:** `{source_file}`
**Author:** {author}
**Date:** {date_str} {time_str}
**Note ID:** `{ann_id}`
{heading_line}
## Snippet

> {anchor_text}

## Note

{body}
"""
        annotations.atomic_write_text(snippet_path, snippet_content, prefix=".bm-")

        # Update INDEX.md atomically; roll back snippet if index write fails
        try:
            _update_index(
                filename=filename,
                anchor_text=anchor_text,
                body=body,
                author=author,
                source_basename=source_basename,
                source_file=source_file,
                date_str=date_str,
                time_str=time_str,
                ann_id=ann_id,
            )
        except BaseException:
            try:
                os.unlink(snippet_path)
            except OSError:
                pass
            raise

    return snippet_path


def _update_index(*, filename, anchor_text, body, author, source_basename,
                  source_file, date_str, time_str, ann_id):
    """Prepend a new entry to INDEX.md (most recent first)."""
    header = "# Bookmarked Snippets\n\n"

    snippet_preview = _one_line(anchor_text, 80)
    note_preview = _one_line(body, 60)

    entry = (
        f"### [{date_str}] {snippet_preview}\n"
        f"- **Source:** `{source_basename}` — `{source_file}`\n"
        f"- **Note:** {note_preview}\n"
        f"- **Author:** {author} | {time_str}\n"
        f"- **Note ID:** `{ann_id}`\n"
        f"- **File:** [`{filename}`](snippets/{filename})\n\n"
        f"---\n\n"
    )

    existing = ""
    if os.path.exists(INDEX_PATH):
        with open(INDEX_PATH, encoding="utf-8") as f:
            existing = f.read().replace("\r\n", "\n")

    # Strip existing header if present
    if existing.startswith(header):
        existing = existing[len(header):]

    annotations.atomic_write_text(INDEX_PATH, header + entry + existing, prefix=".bm-")


def delete(*, ann_id, snippet_filename):
    """Remove a bookmark's snippet file and its INDEX.md row (locked & atomic).

    Only deletes bookmarks that recorded their snippet filename and note id;
    legacy snippets without a recorded note id are left untouched.
    """
    if not ann_id or not snippet_filename:
        return False
    # Guard against path traversal in stored filename
    if os.path.basename(snippet_filename) != snippet_filename or snippet_filename in (".", ".."):
        return False

    _ensure_dirs()
    removed_any = False
    with annotations.locked_file(_lock_path()):
        snippet_path = os.path.join(SNIPPETS_DIR, snippet_filename)
        if os.path.isfile(snippet_path):
            try:
                os.unlink(snippet_path)
                removed_any = True
            except FileNotFoundError:
                pass

        if os.path.isfile(INDEX_PATH):
            with open(INDEX_PATH, encoding="utf-8") as f:
                content = f.read().replace("\r\n", "\n")
            header = "# Bookmarked Snippets\n\n"
            has_header = content.startswith(header)
            body = content[len(header):] if has_header else content
            marker = f"- **Note ID:** `{ann_id}`"
            # Split cleanly on horizontal rule separators (tolerating 1+ trailing newlines)
            raw_blocks = re.split(r"\n---\n+", body)
            kept_blocks = []
            index_changed = False
            for blk in raw_blocks:
                stripped = blk.strip()
                if not stripped:
                    continue
                if marker in blk:
                    index_changed = True
                    removed_any = True
                    continue
                kept_blocks.append(stripped)
            if index_changed:
                new_body = "".join(b + "\n\n---\n\n" for b in kept_blocks)
                new_content = (header + new_body) if has_header else new_body
                annotations.atomic_write_text(INDEX_PATH, new_content, prefix=".bm-")

    return removed_any
