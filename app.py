#!/usr/bin/env python3
"""
app.py — Flask web application for SplitPDF.

Upload a PDF, split it by chapters, download individual files or a ZIP.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
import zipfile
from pathlib import Path

from flask import (
    Flask,
    jsonify,
    render_template,
    request,
    send_file,
    send_from_directory,
)

from split_pdf import (
    InvalidRangesError,
    NoChaptersFound,
    PDFValidationError,
    SplitPDFError,
    process_pdf,
)

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024 * 1024  # 2 GB upload limit

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
JOBS_DIR = BASE_DIR / "jobs"

UPLOAD_DIR.mkdir(exist_ok=True)
JOBS_DIR.mkdir(exist_ok=True)

log = logging.getLogger("split_pdf.web")

# ---------------------------------------------------------------------------
# Routes — pages
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# Routes — API
# ---------------------------------------------------------------------------


@app.route("/api/split", methods=["POST"])
def api_split():
    """Accept a PDF upload, split it, return chapter metadata."""
    if "pdf" not in request.files:
        return jsonify({"error": "No PDF file uploaded."}), 400

    pdf_file = request.files["pdf"]
    if not pdf_file.filename or not pdf_file.filename.lower().endswith(".pdf"):
        return jsonify({"error": "File must be a .pdf"}), 400

    mode = request.form.get("mode", "bookmarks")
    if mode not in ("bookmarks", "ranges", "text"):
        return jsonify({"error": f"Invalid mode: {mode}"}), 400

    # Parse optional ranges JSON
    ranges_data = None
    if mode == "ranges":
        ranges_file = request.files.get("ranges")
        ranges_text = request.form.get("ranges_json", "").strip()
        if ranges_file and ranges_file.filename:
            try:
                ranges_data = json.load(ranges_file)
            except json.JSONDecodeError as exc:
                return jsonify({"error": f"Invalid ranges JSON file: {exc}"}), 400
        elif ranges_text:
            try:
                ranges_data = json.loads(ranges_text)
            except json.JSONDecodeError as exc:
                return jsonify({"error": f"Invalid ranges JSON: {exc}"}), 400
        else:
            return jsonify({"error": "Ranges mode requires a JSON config."}), 400

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_output = job_dir / "output"
    job_output.mkdir(parents=True)

    pdf_path = job_dir / "input.pdf"
    pdf_file.save(str(pdf_path))
    log.info("Job %s — saved upload (%s) to %s", job_id, pdf_file.filename, pdf_path)

    try:
        results = process_pdf(
            pdf_path=str(pdf_path),
            output_dir=str(job_output),
            mode=mode,
            ranges_data=ranges_data,
        )
    except (PDFValidationError, NoChaptersFound, InvalidRangesError) as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify({"error": str(exc)}), 422
    except SplitPDFError as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify({"error": str(exc)}), 500

    # Remove the uploaded input to save disk space
    pdf_path.unlink(missing_ok=True)

    total_pages = sum(r["pages"] for r in results)
    return jsonify({
        "job_id": job_id,
        "chapters": results,
        "total_chapters": len(results),
        "total_pages": total_pages,
    })


@app.route("/api/download/<job_id>/<filename>")
def api_download_file(job_id: str, filename: str):
    """Download a single chapter PDF."""
    safe_dir = (JOBS_DIR / job_id / "output").resolve()
    if not safe_dir.is_dir():
        return jsonify({"error": "Job not found or expired."}), 404
    return send_from_directory(str(safe_dir), filename, as_attachment=True)


@app.route("/api/download-zip/<job_id>")
def api_download_zip(job_id: str):
    """Download all chapter PDFs as a single ZIP archive."""
    job_output = (JOBS_DIR / job_id / "output").resolve()
    if not job_output.is_dir():
        return jsonify({"error": "Job not found or expired."}), 404

    zip_path = JOBS_DIR / job_id / "chapters.zip"
    if not zip_path.exists():
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for pdf in sorted(job_output.glob("*.pdf")):
                zf.write(pdf, pdf.name)

    return send_file(str(zip_path), as_attachment=True, download_name="chapters.zip")


@app.route("/api/cleanup/<job_id>", methods=["DELETE"])
def api_cleanup(job_id: str):
    """Delete a job's files from disk."""
    job_dir = (JOBS_DIR / job_id).resolve()
    if job_dir.is_dir() and str(job_dir).startswith(str(JOBS_DIR)):
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify({"status": "deleted"})
    return jsonify({"status": "not_found"}), 404


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
