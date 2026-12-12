"""What the Artifacts viewer pane may show of a file artifact, and how hage web serves it.

The viewer comes from the stored media type. A file with no media type, or one the table does
not name, is text when its first bytes are UTF-8 with no NUL byte: Python's table has no type
for many source files (`.go`, `.toml`) and a wrong one for some (`.ts` is `video/mp2t`).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The image a Markdown file may show, by the suffix of its real path; not the OS mime table.
IMAGE_SUFFIXES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}
# The types the pane draws as a picture; an SVG only ever in an <img>, never as a page.
IMAGES = set(IMAGE_SUFFIXES.values())
# Text types outside `text/*`.
TEXT_TYPES = {
    "application/json",
    "application/xml",
    "application/yaml",
    "application/toml",
    "application/javascript",
    "application/x-sh",
    "application/x-sql",
    "application/x-python",
}
SNIFF = 8192
# The viewers that show a file's text, read through `artifacts.file`.
TEXTUAL = ("markdown", "html", "text")
# The most text `artifacts.file` reads, whatever the setting: the setting's own maximum.
TEXT_LIMIT_MB = 100


@dataclass(frozen=True)
class FileView:
    path: str
    viewer: str | None
    exists: bool
    size: int | None
    modified: float | None


def served_as(viewer: str | None, media_type: str | None) -> str | None:
    """The type hage web's keyed URL sends a viewer's bytes as; None: not served there, as the
    textual viewers read their text through `artifacts.file`."""
    if viewer == "image":
        return media_type
    return "application/pdf" if viewer == "pdf" else None


def image_beside(markdown_path: str, rel: str) -> tuple[str, str] | None:
    """The real path and media type of the image `rel` names in the folder of a Markdown file,
    or None: no `..`, no absolute path, no symlink out of that folder, image types only."""
    if not rel or rel.startswith("/") or "\\" in rel or "\0" in rel:
        return None
    if ".." in rel.split("/"):
        return None
    folder = Path(markdown_path).parent.resolve()
    target = (folder / rel).resolve()
    media = IMAGE_SUFFIXES.get(target.suffix.lower())
    if media is None or not target.is_relative_to(folder) or not target.is_file():
        return None
    return str(target), media


def _looks_like_text(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(SNIFF)
    except OSError:
        return False
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        # A cut in the middle of a character at the end of the sample is still text.
        return exc.start >= len(head) - 3 and exc.reason == "unexpected end of data"
    return True


def viewer_of(path: str, media_type: str | None) -> str | None:
    """markdown, html, text, image, pdf, or None (no viewer: only Open)."""
    media = (media_type or "").lower()
    if media == "text/markdown":
        return "markdown"
    if media == "text/html":
        return "html"
    if media in IMAGES:
        return "image"
    if media == "application/pdf":
        return "pdf"
    if media.startswith("text/") or media in TEXT_TYPES:
        return "text"
    if media.startswith(("image/", "audio/", "video/")) and media != "video/mp2t":
        return None
    return "text" if _looks_like_text(path) else None


def look(path: str, media_type: str | None) -> FileView:
    try:
        st = os.stat(path)
    except OSError:
        return FileView(path, None, False, None, None)
    if not os.path.isfile(path):
        return FileView(path, None, True, st.st_size, st.st_mtime)
    return FileView(path, viewer_of(path, media_type), True, st.st_size, st.st_mtime)


def read_text(path: str, limit: int) -> str:
    """At most `limit` bytes, as text; a bad byte shows as U+FFFD."""
    with open(path, "rb") as f:
        return f.read(limit).decode("utf-8", errors="replace")


def describe(view: FileView) -> dict[str, Any]:
    return {
        "path": view.path,
        "viewer": view.viewer,
        "exists": view.exists,
        "size": view.size,
        "modifiedAt": view.modified,
    }
