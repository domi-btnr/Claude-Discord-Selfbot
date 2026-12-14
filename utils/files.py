"""Text extraction for non-image attachments (PDF and plain text files)."""

from __future__ import annotations

import io
import logging

from pypdf import PdfReader

log = logging.getLogger(__name__)
# pypdf logs every malformed object of broken files.
logging.getLogger("pypdf").setLevel(logging.ERROR)

MAX_FILE_CHARS = 40_000
MAX_PDF_PAGES = 50

TEXT_EXTENSIONS = (
    ".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".log", ".xml", ".html", ".htm",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".srt", ".vtt", ".diff", ".patch",
    ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".css", ".scss", ".sh", ".bash", ".ps1",
    ".sql", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php",
    ".swift", ".lua", ".r", ".dart", ".vue", ".svelte", ".gradle", ".properties",
)
TEXT_CONTENT_TYPES = ("application/json", "application/xml", "application/x-yaml")


def file_kind(filename: str, content_type: str | None) -> str | None:
    """'pdf', 'text' or None if the file cannot be read."""
    name = filename.lower()
    content_type = (content_type or "").split(";")[0].strip().lower()
    if name.endswith(".pdf") or content_type == "application/pdf":
        return "pdf"
    if (
        name.endswith(TEXT_EXTENSIONS)
        or content_type.startswith("text/")
        or content_type in TEXT_CONTENT_TYPES
    ):
        return "text"
    return None


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n[… cut off after {limit} characters]"


def _text(raw: bytes) -> str | None:
    if b"\x00" in raw[:4096]:
        return None  # binary despite the name
    return raw.decode("utf-8-sig", errors="replace")


def _pdf(raw: bytes) -> str | None:
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted and not reader.decrypt(""):
        return "[Password-protected PDF, no text available]"
    total = len(reader.pages)
    parts: list[str] = []
    has_text = False
    for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        text = (page.extract_text() or "").strip()
        has_text = has_text or bool(text)
        parts.append(f"--- Page {number} ---\n{text or '[no text on this page]'}")
    if total > MAX_PDF_PAGES:
        parts.append(f"[… {total - MAX_PDF_PAGES} more pages not read]")
    if not has_text:
        return f"[PDF with {total} page(s) but no text, probably scanned images]"
    return "\n".join(parts)


def pdf_page_count(raw: bytes) -> int | None:
    """Pages of a readable PDF; None if it is broken or password-protected."""
    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted and not reader.decrypt(""):
            return None
        return len(reader.pages)
    except Exception:  # pypdf raises many different errors on broken files
        return None


def extract_text(raw: bytes, kind: str, limit: int = MAX_FILE_CHARS) -> str | None:
    """The file's text, shortened to ``limit``; None if it cannot be read."""
    try:
        text = _pdf(raw) if kind == "pdf" else _text(raw)
    except Exception as exc:  # pypdf raises many different errors on broken files
        log.warning("Could not read a %s file: %s", kind, type(exc).__name__)
        return None
    return _cut(text, limit) if text is not None else None
