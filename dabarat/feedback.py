"""Structured feedback export shared by CLI (--feedback, --review) and HTTP (/api/feedback).

One function builds the canonical feedback payload from the sidecar JSON
and source file stat; both Markdown and JSON outputs render from it.
"""

import datetime
import json
import os
import sys

from . import annotations


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _source_key(filepath):
    try:
        st = os.stat(filepath)
        return f"{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return "0:0"


def _display_file(filepath, display_path=None):
    if display_path:
        return display_path
    abs_path = os.path.abspath(filepath)
    try:
        rel = os.path.relpath(abs_path, os.getcwd())
        if not rel.startswith("..") and not os.path.isabs(rel):
            return rel
    except ValueError:
        pass
    return os.path.basename(abs_path)


def _is_ai_author(author):
    if isinstance(author, dict):
        if author.get("type") == "ai":
            return True
        name = str(author.get("name", "")).strip().lower()
        return name in ("claude", "ai", "assistant")
    if isinstance(author, str):
        return author.strip().lower() in ("claude", "ai", "assistant")
    return False


def _author_name(author):
    if isinstance(author, dict):
        return str(author.get("name") or "Unknown")
    if author:
        return str(author)
    return "Unknown"


def _fallback_lines(raw_text, quote):
    """Best-effort 1-based [start, end] line span for v1 anchors without stored lines."""
    if not raw_text or not quote:
        return None, None
    idx = raw_text.find(quote)
    if idx < 0:
        return None, None
    start_line = raw_text.count("\n", 0, idx) + 1
    end_idx = idx + max(0, len(quote) - 1)
    end_line = raw_text.count("\n", 0, end_idx) + 1
    return [start_line, end_line], idx


def _parse_iso_ts(ts):
    """Parse an ISO-8601 timestamp (including trailing 'Z') to UTC datetime, or None."""
    if not ts or not isinstance(ts, str):
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def _ts_le(ts_a, ts_b):
    dt_a = _parse_iso_ts(ts_a)
    dt_b = _parse_iso_ts(ts_b)
    if dt_a is not None and dt_b is not None:
        return dt_a <= dt_b
    return str(ts_a) <= str(ts_b)


def _infer_note_round(ann, reviews, default_round):
    explicit = ann.get("round")
    if _is_int(explicit) and explicit >= 1:
        return explicit
    created = ann.get("created") or ""
    if created and reviews:
        for idx, rev in enumerate(reviews, 1):
            if not isinstance(rev, dict):
                continue
            rev_ts = rev.get("created") or ""
            if rev_ts and _ts_le(created, rev_ts):
                rnum = rev.get("round")
                return rnum if _is_int(rnum) and rnum >= 1 else idx
        last = reviews[-1] if isinstance(reviews[-1], dict) else {}
        last_r = last.get("round")
        return (last_r if _is_int(last_r) and last_r >= 1 else len(reviews)) + 1
    return default_round


def _read_sidecar_for_feedback(abs_path):
    """Read sidecar without quarantining, warning on stderr if corrupt."""
    sc_path = annotations.get_path(abs_path)
    try:
        with open(sc_path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("sidecar root is not an object")
        return data
    except FileNotFoundError:
        return {"version": 1, "annotations": []}
    except ValueError as e:
        print(f"Warning: annotation sidecar {sc_path} did not parse ({e}) — "
              "treating as empty", file=sys.stderr)
        return {"version": 1, "annotations": []}


def build_feedback(
    filepath,
    *,
    verdict=None,
    summary=None,
    round_num=None,
    include_ai=False,
    display_path=None,
    sidecar_data=None,
):
    """Build the canonical feedback dict for `filepath`.

    Used by `dabarat --feedback`, `dabarat --review`, and `GET /api/feedback`.
    Pass `sidecar_data` when the caller already holds `annotations.locked(filepath)`.
    """
    abs_path = os.path.abspath(filepath)
    source_key = _source_key(abs_path)
    data = sidecar_data if isinstance(sidecar_data, dict) else _read_sidecar_for_feedback(abs_path)
    anns = data.get("annotations") if isinstance(data.get("annotations"), list) else []
    reviews = [r for r in (data.get("reviews") or []) if isinstance(r, dict)] if isinstance(data.get("reviews"), list) else []

    latest_review = reviews[-1] if reviews else None
    eff_verdict = verdict
    if eff_verdict is None:
        eff_verdict = (latest_review.get("verdict") if latest_review else None) or "none"
    eff_verdict = (str(eff_verdict).splitlines() or ["none"])[0].strip() or "none"

    eff_summary = summary
    if eff_summary is None:
        eff_summary = (latest_review.get("summary") if latest_review else "") or ""

    if round_num is not None and _is_int(round_num) and round_num >= 1:
        eff_round = int(round_num)
    elif latest_review and _is_int(latest_review.get("round")) and latest_review["round"] >= 1:
        eff_round = latest_review["round"]
    else:
        eff_round = max(1, len(reviews)) if reviews else 1

    raw_text = None
    notes_with_sort = []
    for orig_idx, ann in enumerate(anns):
        if not isinstance(ann, dict):
            continue
        if ann.get("resolved"):
            continue
        author = ann.get("author")
        if not include_ai and _is_ai_author(author):
            continue

        anchor = ann.get("anchor") if isinstance(ann.get("anchor"), dict) else {}
        quote = str(anchor.get("text") or "")
        section = str(anchor.get("headingText") or anchor.get("heading") or "")
        pos = anchor.get("pos") if _is_int(anchor.get("pos")) else None

        stored_lines = anchor.get("lines")
        lines = None
        lines_key = anchor.get("linesKey")
        stale = False

        if (isinstance(stored_lines, (list, tuple))
                and len(stored_lines) == 2
                and all(_is_int(x) and x >= 1 for x in stored_lines)):
            lines = [int(stored_lines[0]), int(stored_lines[1])]
            stale = bool(lines_key != source_key)
        else:
            if raw_text is None and os.path.isfile(abs_path):
                try:
                    with open(abs_path, encoding="utf-8", errors="replace") as f:
                        raw_text = f.read()
                except OSError:
                    raw_text = ""
            fb_lines, fb_pos = _fallback_lines(raw_text, quote)
            if fb_lines is not None:
                lines = fb_lines
                lines_key = source_key
                stale = False
                if pos is None:
                    pos = fb_pos

        replies_out = []
        raw_replies = ann.get("replies") if isinstance(ann.get("replies"), list) else []
        for rep in raw_replies:
            if not isinstance(rep, dict):
                continue
            replies_out.append({
                "author": _author_name(rep.get("author")),
                "body": str(rep.get("body") or ""),
                "created": str(rep.get("created") or ""),
            })

        note_round = _infer_note_round(ann, reviews, eff_round)
        note_obj = {
            "id": str(ann.get("id") or ""),
            "type": str(ann.get("type") or "comment"),
            "author": _author_name(author),
            "lines": lines,
            "linesKey": lines_key,
            "stale": stale,
            "round": note_round,
            "section": section,
            "quote": quote,
            "comment": str(ann.get("body") or ""),
            "replies": replies_out,
        }

        if lines is not None:
            sort_key = (0, lines[0], pos if pos is not None else 10**9, orig_idx)
        elif pos is not None:
            sort_key = (0, 10**9, pos, orig_idx)
        else:
            sort_key = (1, 0, 0, orig_idx)
        notes_with_sort.append((sort_key, note_obj))

    notes_with_sort.sort(key=lambda item: item[0])
    notes = [item[1] for item in notes_with_sort]

    return {
        "verdict": eff_verdict,
        "summary": str(eff_summary),
        "file": _display_file(abs_path, display_path=display_path),
        "sourceKey": source_key,
        "round": eff_round,
        "notes": notes,
    }


def format_markdown(payload):
    """Format a `build_feedback()` dict as the canonical Markdown review report."""
    raw_verdict = str(payload.get("verdict") or "none")
    verdict = (raw_verdict.splitlines() or ["none"])[0].strip() or "none"
    file_label = payload.get("file") or ""
    notes = payload.get("notes") or []
    round_num = payload.get("round") if _is_int(payload.get("round")) else 1
    source_key = payload.get("sourceKey") or "0:0"
    summary = (payload.get("summary") or "").strip()

    n = len(notes)
    note_word = "note" if n == 1 else "notes"
    lines_out = [
        f"verdict: {verdict}",
        f"# Review: {file_label}",
        f"{n} open {note_word} · round {round_num} · source {source_key}",
    ]

    if summary:
        lines_out.append("")
        lines_out.append(f"Summary: {summary}")

    for idx, note in enumerate(notes, 1):
        lines_out.append("")
        nid = note.get("id", "")
        ntype = (note.get("type") or "comment").capitalize()
        author = note.get("author") or "Unknown"
        parts = [f"## {idx}. [{nid}] {ntype}", author]

        span = note.get("lines")
        if isinstance(span, (list, tuple)) and len(span) == 2:
            if span[0] == span[1]:
                span_str = f"line {span[0]}"
            else:
                span_str = f"lines {span[0]}–{span[1]}"
            if note.get("stale"):
                span_str += " (as of an earlier version)"
            parts.append(span_str)

        section = (note.get("section") or "").strip()
        if section:
            parts.append(f"§ {section}")

        note_round = note.get("round")
        if _is_int(note_round) and (round_num > 1 or note_round > 1):
            parts.append(f"round {note_round}")

        lines_out.append(" · ".join(parts))

        quote = note.get("quote") or ""
        if quote:
            for qline in quote.splitlines():
                lines_out.append(f"> {qline}")

        comment = (note.get("comment") or "").strip()
        replies = note.get("replies") or []
        if comment:
            lines_out.append("")
            lines_out.append(comment)
        elif quote and replies:
            lines_out.append("")

        for rep in replies:
            r_author = rep.get("author") or "Unknown"
            r_body_lines = (rep.get("body") or "").strip().splitlines() or [""]
            lines_out.append(f"  ↳ {r_author}: {r_body_lines[0]}")
            for extra in r_body_lines[1:]:
                lines_out.append(f"    {extra}")

    return "\n".join(lines_out) + "\n"
