# SplitPDF

Split a large PDF into per-chapter files using bookmarks, manual page ranges, or automatic text detection.

Works both as a **CLI tool** and as a **web application**.

## Setup

```bash
pip install -r requirements.txt
```

## Web Application

Start the server:

```bash
python app.py
```

Open **http://localhost:5000** in your browser.

1. Drag-and-drop (or browse) your PDF file
2. Pick a detection mode — Bookmarks, Text Detection, or Manual Ranges
3. Click **Split PDF**
4. Download individual chapters or grab everything as a ZIP

## CLI Usage

### Mode 1 — Bookmarks (default)

Uses the PDF's built-in table of contents / bookmarks to determine chapter boundaries.

```bash
python split_pdf.py --input book.pdf --output ./output --mode bookmarks
```

### Mode 2 — Manual page ranges

Provide a JSON file specifying each chapter's title and page range (1-based, inclusive).

```bash
python split_pdf.py --input book.pdf --output ./output --mode ranges --config ranges.json
```

`ranges.json` format:

```json
[
  { "title": "Chapter 1", "start": 1, "end": 42 },
  { "title": "Chapter 2", "start": 43, "end": 100 }
]
```

### Mode 3 — Text detection

Scans every page for headings matching `Chapter <number>` (or `Part <number>`) and splits at those boundaries.

```bash
python split_pdf.py --input book.pdf --output ./output --mode text
```

### Extra flags

| Flag | Description |
|------|-------------|
| `--verbose` / `-v` | Enable debug-level logging |

## Project Structure

```
SpilitPDF/
├── app.py              # Flask web application
├── split_pdf.py        # Core splitting logic + CLI
├── templates/
│   └── index.html      # Web UI (single-page, self-contained)
├── requirements.txt    # Python dependencies
├── ranges.json         # Example config for --mode ranges
└── README.md
```

## Output

Files are written with sequential numbering:

```
output/
  01_Chapter_1.pdf
  02_Chapter_2.pdf
  03_Chapter_3.pdf
  ...
```
