#!/usr/bin/env python3
"""
split_pdf.py — Split a large PDF into per-chapter files.

Supports three detection modes:
  bookmarks  – use PDF outline / table-of-contents entries
  ranges     – use a user-supplied JSON file with page ranges
  text       – regex-scan every page for "Chapter …" headings

Usable both as a CLI tool and as an importable library (for the web app).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
logging.basicConfig(format=LOG_FORMAT, level=logging.INFO)
log = logging.getLogger("split_pdf")


# ---------------------------------------------------------------------------
# Exceptions (used by both CLI and web layers)
# ---------------------------------------------------------------------------


class SplitPDFError(Exception):
    """Base error for all split-pdf operations."""


class PDFValidationError(SplitPDFError):
    """Raised when the input PDF is missing, corrupt, or empty."""


class NoChaptersFound(SplitPDFError):
    """Raised when no chapter boundaries could be detected."""


class InvalidRangesError(SplitPDFError):
    """Raised when the ranges JSON is malformed."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def clean_filename(name: str) -> str:
    """Remove or replace characters that are unsafe for filenames."""
    name = name.strip()
    name = re.sub(r"[^\w\s\-.]", "", name)
    name = re.sub(r"\s+", "_", name)
    name = re.sub(r"_+", "_", name)
    return name


def ensure_output_dir(path: str | Path) -> Path:
    """Create the output directory (and parents) if it doesn't exist."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def validate_pdf(path: str) -> fitz.Document:
    """Open the PDF and perform basic validation."""
    if not os.path.isfile(path):
        raise PDFValidationError(f"File not found: {path}")
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise PDFValidationError(f"Cannot open PDF ({path}): {exc}") from exc
    if doc.page_count == 0:
        raise PDFValidationError(f"PDF has zero pages: {path}")
    log.info("Opened '%s' — %d pages", path, doc.page_count)
    return doc


def save_chapter(
    src: fitz.Document,
    start: int,
    end: int,
    out_path: Path,
) -> None:
    """Extract pages [start, end) from *src* and write them to *out_path*."""
    dst = fitz.open()
    dst.insert_pdf(src, from_page=start, to_page=end - 1)
    dst.save(str(out_path), deflate=True, garbage=4)
    dst.close()
    page_count = end - start
    log.info("  Saved %s (%d page%s)", out_path.name, page_count, "s" if page_count != 1 else "")


def write_chapters(
    doc: fitz.Document,
    chapters: list[tuple[str, int, int]],
    output_dir: Path,
) -> list[dict]:
    """Write each (name, start_page, end_page) tuple as a separate PDF.

    Returns a list of dicts describing every file written:
        [{"filename": "01_Chapter_1.pdf", "title": "...", "pages": 42}, ...]
    """
    if not chapters:
        raise NoChaptersFound("No chapters detected — nothing to write.")

    total_pages = doc.page_count
    written_pages: set[int] = set()
    results: list[dict] = []

    for idx, (name, start, end) in enumerate(chapters, 1):
        start = max(0, start)
        end = min(end, total_pages)
        if start >= end:
            log.warning("Skipping '%s': invalid range [%d, %d)", name, start, end)
            continue

        safe_name = clean_filename(name)
        filename = f"{idx:02d}_{safe_name}.pdf"
        save_chapter(doc, start, end, output_dir / filename)
        written_pages.update(range(start, end))
        results.append({
            "filename": filename,
            "title": name,
            "pages": end - start,
            "start": start + 1,
            "end": end,
        })

    missing = set(range(total_pages)) - written_pages
    if missing:
        log.warning(
            "%d page(s) not assigned to any chapter (0-indexed): %s",
            len(missing),
            _summarise_pages(sorted(missing)),
        )
    else:
        log.info("All %d pages assigned — no gaps, no duplicates.", total_pages)

    return results


def _summarise_pages(pages: list[int], max_show: int = 20) -> str:
    if len(pages) <= max_show:
        return str(pages)
    return f"{pages[:max_show]}... ({len(pages)} total)"


# ---------------------------------------------------------------------------
# Mode: bookmarks
# ---------------------------------------------------------------------------


def detect_bookmarks(doc: fitz.Document) -> list[tuple[str, int, int]]:
    """Return chapter boundaries from the PDF's built-in TOC."""
    toc = doc.get_toc(simple=True)
    if not toc:
        raise NoChaptersFound("No bookmarks / TOC found in this PDF.")

    log.info("Found %d bookmark entries.", len(toc))
    min_level = min(entry[0] for entry in toc)
    top_entries = [(title.strip(), page) for level, title, page in toc if level == min_level]

    if not top_entries:
        raise NoChaptersFound("Could not derive chapter boundaries from bookmarks.")

    log.info("Using %d top-level bookmark(s) as chapter boundaries.", len(top_entries))

    chapters: list[tuple[str, int, int]] = []
    for i, (title, page_1based) in enumerate(top_entries):
        start = page_1based - 1
        end = top_entries[i + 1][1] - 1 if i + 1 < len(top_entries) else doc.page_count
        chapters.append((title, start, end))
    return chapters


def split_by_bookmarks(doc: fitz.Document, output_dir: Path) -> list[dict]:
    return write_chapters(doc, detect_bookmarks(doc), output_dir)


# ---------------------------------------------------------------------------
# Mode: ranges (JSON)
# ---------------------------------------------------------------------------


def parse_ranges(data: list[dict]) -> list[tuple[str, int, int]]:
    """Validate and convert raw range dicts to (title, start_0, end_exclusive_0)."""
    if not isinstance(data, list) or not data:
        raise InvalidRangesError("Ranges must be a non-empty JSON array.")

    chapters: list[tuple[str, int, int]] = []
    for entry in data:
        for key in ("title", "start", "end"):
            if key not in entry:
                raise InvalidRangesError(
                    f"Each range entry must have 'title', 'start', 'end'. Got: {entry}"
                )
        if not isinstance(entry["start"], int) or not isinstance(entry["end"], int):
            raise InvalidRangesError(f"'start' and 'end' must be integers. Got: {entry}")
        if entry["start"] > entry["end"]:
            raise InvalidRangesError(f"'start' > 'end' in entry: {entry}")
        chapters.append((entry["title"], entry["start"] - 1, entry["end"]))
    return chapters


def load_ranges(config_path: str) -> list[dict]:
    """Load ranges from a JSON file on disk."""
    if not os.path.isfile(config_path):
        raise InvalidRangesError(f"Ranges config not found: {config_path}")
    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise InvalidRangesError(f"Invalid JSON in {config_path}: {exc}") from exc
    return data


def split_by_ranges(doc: fitz.Document, config_path: str, output_dir: Path) -> list[dict]:
    raw = load_ranges(config_path)
    log.info("Loaded %d range(s) from '%s'.", len(raw), config_path)
    return write_chapters(doc, parse_ranges(raw), output_dir)


def split_by_ranges_data(doc: fitz.Document, data: list[dict], output_dir: Path) -> list[dict]:
    """Same as split_by_ranges but accepts already-parsed JSON data."""
    log.info("Using %d range(s) supplied via web.", len(data))
    return write_chapters(doc, parse_ranges(data), output_dir)


# ---------------------------------------------------------------------------
# Mode: text (regex chapter detection)
# ---------------------------------------------------------------------------

CHAPTER_PATTERNS: list[re.Pattern] = [
    re.compile(
        r"^\s*(?:CHAPTER|Chapter|chapter)\s+"
        r"(\d+|[IVXLCDM]+|[ivxlcdm]+)"
        r"(?:\s*[:.\-–—]\s*(.+))?$",
        re.MULTILINE,
    ),
    re.compile(
        r"^\s*(?:PART|Part|part)\s+"
        r"(\d+|[IVXLCDM]+|[ivxlcdm]+)"
        r"(?:\s*[:.\-–—]\s*(.+))?$",
        re.MULTILINE,
    ),
]


def detect_text_chapters(doc: fitz.Document) -> list[tuple[str, int, int]]:
    """Scan every page for chapter headings and return chapter boundaries."""
    hits: list[tuple[str, int]] = []
    total = doc.page_count
    report_every = max(1, total // 20)

    log.info("Scanning %d pages for chapter headings…", total)
    t0 = time.time()

    for page_num in range(total):
        if page_num % report_every == 0:
            log.info("  progress: page %d / %d", page_num + 1, total)

        page = doc.load_page(page_num)
        text = page.get_text("text")
        if not text:
            continue

        header = text[:500]
        for pattern in CHAPTER_PATTERNS:
            m = pattern.search(header)
            if m:
                number_part = m.group(1)
                subtitle = (m.group(2) or "").strip()
                title = f"Chapter_{number_part}_{subtitle}" if subtitle else f"Chapter_{number_part}"
                hits.append((title, page_num))
                break

    elapsed = time.time() - t0
    log.info("Text scan complete in %.1fs — found %d chapter heading(s).", elapsed, len(hits))

    if not hits:
        raise NoChaptersFound("No chapter headings detected in text.")

    chapters: list[tuple[str, int, int]] = []
    for i, (title, start) in enumerate(hits):
        end = hits[i + 1][1] if i + 1 < len(hits) else doc.page_count
        chapters.append((title, start, end))
    return chapters


def split_by_text(doc: fitz.Document, output_dir: Path) -> list[dict]:
    return write_chapters(doc, detect_text_chapters(doc), output_dir)


# ---------------------------------------------------------------------------
# High-level API (used by web app)
# ---------------------------------------------------------------------------


def process_pdf(
    pdf_path: str,
    output_dir: str | Path,
    mode: str = "bookmarks",
    ranges_data: Optional[list[dict]] = None,
    ranges_path: Optional[str] = None,
) -> list[dict]:
    """One-call entry point.  Returns list of chapter info dicts."""
    doc = validate_pdf(pdf_path)
    out = ensure_output_dir(output_dir)
    log.info("Mode: %s", mode)
    t0 = time.time()

    try:
        if mode == "bookmarks":
            results = split_by_bookmarks(doc, out)
        elif mode == "ranges":
            if ranges_data:
                results = split_by_ranges_data(doc, ranges_data, out)
            elif ranges_path:
                results = split_by_ranges(doc, ranges_path, out)
            else:
                raise InvalidRangesError("Ranges mode requires either ranges_data or ranges_path.")
        elif mode == "text":
            results = split_by_text(doc, out)
        else:
            raise SplitPDFError(f"Unknown mode: {mode}")
    finally:
        doc.close()

    log.info("Done in %.2fs. Output → %s", time.time() - t0, Path(out).resolve())
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Split a large PDF into per-chapter files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python split_pdf.py --input book.pdf --output ./output --mode bookmarks\n"
            "  python split_pdf.py --input book.pdf --output ./output --mode ranges --config ranges.json\n"
            "  python split_pdf.py --input book.pdf --output ./output --mode text\n"
        ),
    )
    parser.add_argument("--input", "-i", required=True, help="Path to the source PDF file.")
    parser.add_argument("--output", "-o", default="./output", help="Directory for the split chapter PDFs (default: ./output).")
    parser.add_argument("--mode", "-m", choices=["bookmarks", "ranges", "text"], default="bookmarks", help="Chapter detection mode (default: bookmarks).")
    parser.add_argument("--config", "-c", default=None, help="Path to ranges.json (required when --mode ranges).")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug-level logging.")
    return parser


def main(argv: Optional[list[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    if args.mode == "ranges" and not args.config:
        parser.error("--config is required when --mode is 'ranges'.")

    try:
        process_pdf(
            pdf_path=args.input,
            output_dir=args.output,
            mode=args.mode,
            ranges_path=args.config,
        )
    except SplitPDFError as exc:
        log.error("%s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
